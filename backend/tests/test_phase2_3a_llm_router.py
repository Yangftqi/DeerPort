"""Phase 2.3a-1 tests: 0004 migration, atomic Fernet encryption, partial-prefix error redaction, stream error handling, Gemini thoughtSignature, and Ollama native tool protocol."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from deerport.infra.crypto import decrypt_secret, encrypt_secret
from deerport.services.llm_router import LlmRouterService


def test_alembic_0004_empty_upgrade(tmp_path: Path):
    backend_dir = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["DEERPORT_DATA_DIR"] = str(tmp_path / "m0004")
    env["PYTHONPATH"] = str(backend_dir / "src")
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(backend_dir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}"


def test_crypto_atomic_key_file_and_corrupt_empty_key_rejection(tmp_path: Path):
    ct = encrypt_secret(tmp_path, "my-secret-123456")
    assert "my-secret-123456" not in ct
    assert decrypt_secret(tmp_path, ct) == "my-secret-123456"

    # Empty or trailing-junk/corrupt existing key file must raise explicit ValueError without overwriting
    bad_dir = tmp_path / "bad_key_dir"
    bad_dir.mkdir()
    (bad_dir / ".llm_key").write_bytes(b"")
    with pytest.raises(ValueError, match="empty/corrupt"):
        encrypt_secret(bad_dir, "secret")

    junk_dir = tmp_path / "junk_key_dir"
    junk_dir.mkdir()
    valid_bytes = (tmp_path / ".llm_key").read_bytes()
    corrupt_bytes = valid_bytes + b"!!!"
    (junk_dir / ".llm_key").write_bytes(corrupt_bytes)
    with pytest.raises(ValueError, match="corrupt|invalid base64"):
        encrypt_secret(junk_dir, "secret")
    # Must NEVER overwrite the existing corrupt file
    assert (junk_dir / ".llm_key").read_bytes() == corrupt_bytes


def test_byok_redaction_for_full_boundary_and_partial_prefix_echoes_plus_stream_errors(
    owner_client: TestClient, monkeypatch
):
    secret_key = "sk-boundary-secret-token-9876543210"
    created = owner_client.post(
        "/api/v1/llm/providers",
        json={
            "name": "MyOpenAI",
            "provider_type": "openai_compatible",
            "base_url": "https://api.example.com/v1",
            "api_key": secret_key,
            "default_model": "gpt-4o-mini",
        },
    )
    assert created.status_code == 201, created.text
    pv = created.json()
    assert pv["has_api_key"] is True
    assert pv["api_key_masked"] == "****3210"
    assert secret_key not in created.text

    # 1. HTTP 500 echoing partial 16-char prefix & 7-char prefix MUST NOT leak any prefix tail
    partial_16 = secret_key[:16]
    partial_7 = secret_key[:7]
    err_text = f"Upstream rejected request containing {partial_16} and {partial_7}"

    monkeypatch.setattr(
        LlmRouterService,
        "_make_async_client",
        lambda self, timeout_seconds: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(status_code=500, text=err_text))
        ),
    )
    r_500 = owner_client.post(f"/api/v1/llm/providers/{pv['id']}/test")
    assert r_500.status_code == 422
    assert partial_16 not in r_500.text
    assert partial_16[8:] not in r_500.text
    assert partial_7 not in r_500.text

    # 2. HTTP 401 returns fixed safe message without raw upstream body
    monkeypatch.setattr(
        LlmRouterService,
        "_make_async_client",
        lambda self, timeout_seconds: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(status_code=401, text=f"Invalid key: {secret_key}")
            )
        ),
    )
    r_401 = owner_client.post(f"/api/v1/llm/providers/{pv['id']}/test")
    assert r_401.status_code == 422
    assert secret_key not in r_401.text
    assert "401" in r_401.text

    # 3. HTTP 200 in-stream error object MUST fail connectivity test (never ok: true)
    sse_err = 'data: {"error": {"message": "model_not_found"}}\n\n'
    monkeypatch.setattr(
        LlmRouterService,
        "_make_async_client",
        lambda self, timeout_seconds: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    status_code=200,
                    headers={"Content-Type": "text/event-stream"},
                    text=sse_err,
                )
            )
        ),
    )
    r_stream_err = owner_client.post(f"/api/v1/llm/providers/{pv['id']}/test")
    assert r_stream_err.status_code == 422
    assert "model_not_found" in r_stream_err.text

    # 4. Empty HTTP 200 stream MUST fail connectivity test
    monkeypatch.setattr(
        LlmRouterService,
        "_make_async_client",
        lambda self, timeout_seconds: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    status_code=200,
                    headers={"Content-Type": "text/event-stream"},
                    text="data: [DONE]\n\n",
                )
            )
        ),
    )
    r_empty = owner_client.post(f"/api/v1/llm/providers/{pv['id']}/test")
    assert r_empty.status_code == 422


@pytest.mark.asyncio
async def test_gemini_thought_signature_roundtrip_and_ollama_native_object_args(
    owner_client: TestClient, monkeypatch
):
    router = owner_client.app.state.container.llm_router
    db = owner_client.app.state.container.db

    # 1. Gemini 2-turn streaming test verifying thoughtSignature is captured and sent back verbatim
    gem_pv = owner_client.post(
        "/api/v1/llm/providers",
        json={
            "name": "Gem3",
            "provider_type": "gemini",
            "api_key": "AIza-fake-gemini-key",
            "default_model": "gemini-3-flash",
        },
    ).json()

    gem_requests: list[tuple[str, dict, str | None]] = []

    def _mock_gemini(request: httpx.Request) -> httpx.Response:
        gem_requests.append(
            (str(request.url), json.loads(request.content.decode("utf-8")), request.headers.get("x-goog-api-key"))
        )
        if len(gem_requests) == 1:
            sse = (
                "data: "
                + json.dumps(
                    {
                        "candidates": [
                            {
                                "content": {
                                    "parts": [
                                        {
                                            "functionCall": {"name": "list_tags", "args": {}},
                                            "thoughtSignature": "sig-abc-999",
                                        }
                                    ]
                                }
                            }
                        ]
                    }
                )
                + "\n\n"
            )
            return httpx.Response(status_code=200, text=sse)

        sse = (
            "data: "
            + json.dumps({"candidates": [{"content": {"parts": [{"text": "Done!"}]}}]})
            + "\n\n"
        )
        return httpx.Response(status_code=200, text=sse)

    monkeypatch.setattr(
        LlmRouterService,
        "_make_async_client",
        lambda self, timeout_seconds: httpx.AsyncClient(transport=httpx.MockTransport(_mock_gemini)),
    )

    with db.session() as session:
        from deerport.infra.models import LlmProvider

        prov_row = session.get(LlmProvider, gem_pv["id"])
        assert prov_row is not None

    turn1 = await router.complete_chat(
        prov_row,
        model=prov_row.default_model,
        messages=[{"role": "user", "content": "List tags"}],
        tools=[{"name": "list_tags", "description": "List tags", "parameters": {"type": "object", "properties": {}}}],
    )
    assert turn1["tool_calls"][0]["thought_signature"] == "sig-abc-999"
    assert "AIza" not in gem_requests[0][0]  # API key sent in header, NEVER in URL!
    assert gem_requests[0][2] == "AIza-fake-gemini-key"

    # Turn 2 replays assistant tool_call with thought_signature
    turn2 = await router.complete_chat(
        prov_row,
        model=prov_row.default_model,
        messages=[
            {"role": "user", "content": "List tags"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": turn1["tool_calls"][0]["id"],
                        "type": "function",
                        "function": {"name": "list_tags", "arguments": "{}"},
                        "thought_signature": turn1["tool_calls"][0]["thought_signature"],
                    }
                ],
            },
            {"role": "tool", "name": "list_tags", "content": '{"tags": []}'},
        ],
    )
    assert turn2["content"] == "Done!"
    model_parts = gem_requests[1][1]["contents"][1]["parts"]
    assert model_parts[0]["thoughtSignature"] == "sig-abc-999"

    # 2. Ollama native message conversion verifies JSON object arguments and tool_name
    oll_msgs = router._to_ollama_messages(
        [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"function": {"name": "search_nodes", "arguments": '{"q": "RimWorld"}'}}
                ],
            },
            {"role": "tool", "name": "search_nodes", "content": '{"total": 1}'},
        ]
    )
    assert oll_msgs[0]["tool_calls"][0]["function"]["arguments"] == {"q": "RimWorld"}
    assert oll_msgs[1]["tool_name"] == "search_nodes"

    # 3. Non-string protocol fields across OpenAI, Gemini, and Ollama MUST fail test_provider (never ok: true)
    oll_pv = owner_client.post(
        "/api/v1/llm/providers",
        json={"name": "BadOllama", "provider_type": "ollama", "default_model": "qwen2.5"},
    ).json()
    oa_pv = owner_client.post(
        "/api/v1/llm/providers",
        json={
            "name": "BadOpenAI",
            "provider_type": "openai_compatible",
            "base_url": "https://bad.example.com/v1",
            "default_model": "gpt-test",
        },
    ).json()

    # Ollama non-string content dict
    monkeypatch.setattr(
        LlmRouterService,
        "_make_async_client",
        lambda self, timeout_seconds: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    status_code=200,
                    text=json.dumps({"message": {"content": {"error": "unavailable"}}}) + "\n",
                )
            )
        ),
    )
    assert owner_client.post(f"/api/v1/llm/providers/{oll_pv['id']}/test").status_code == 422

    # OpenAI non-string delta.content
    monkeypatch.setattr(
        LlmRouterService,
        "_make_async_client",
        lambda self, timeout_seconds: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    status_code=200,
                    headers={"Content-Type": "text/event-stream"},
                    text='data: {"choices": [{"delta": {"content": ["not-a-str"]}}]}\n\n',
                )
            )
        ),
    )
    assert owner_client.post(f"/api/v1/llm/providers/{oa_pv['id']}/test").status_code == 422

    # Gemini non-string part.text
    monkeypatch.setattr(
        LlmRouterService,
        "_make_async_client",
        lambda self, timeout_seconds: httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    status_code=200,
                    text='data: {"candidates": [{"content": {"parts": [{"text": {"nested": 1}}]}}]}\n\n',
                )
            )
        ),
    )
    assert owner_client.post(f"/api/v1/llm/providers/{gem_pv['id']}/test").status_code == 422
