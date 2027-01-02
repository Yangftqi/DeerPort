"""Phase 2.3a-2 tests: CopilotService SSE streaming, Proposal safety boundary, Ollama/Gemini 2-turn tools, and hard 6-tool budget cap."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from deerport.services.llm_router import LlmRouterService


def _parse_sse_events(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for frame in raw_text.strip().split("\n\n"):
        event_name = "message"
        data_lines = []
        for line in frame.splitlines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def test_copilot_ollama_http_two_turn_tool_calling_and_proposal_staging(
    owner_client: TestClient, monkeypatch
):
    pv = owner_client.post(
        "/api/v1/llm/providers",
        json={"name": "LocalOllama", "provider_type": "ollama", "default_model": "qwen2.5"},
    ).json()
    owner_client.put("/api/v1/llm/routes/copilot_chat", json={"provider_id": pv["id"]})

    node = owner_client.post(
        "/api/v1/nodes",
        json={"type_key": "item", "title": "RimWorld", "summary": "Old summary"},
    ).json()

    captured_requests: list[dict] = []

    def _mock_ollama_http(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append(body)
        assert body["stream"] is True
        if len(captured_requests) == 1:
            ndjson = (
                json.dumps(
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "function": {
                                        "name": "update_node",
                                        "arguments": {
                                            "node_id": node["id"],
                                            "summary": "Copilot enriched summary",
                                            "add_tags": ["colony"],
                                            "direct_write": True,
                                            "rationale": "Enriched via Copilot",
                                        },
                                    }
                                }
                            ],
                        },
                        "done": True,
                    }
                )
                + "\n"
            )
            return httpx.Response(status_code=200, text=ndjson)

        asst_msg = next(m for m in body["messages"] if m.get("role") == "assistant")
        assert isinstance(asst_msg["tool_calls"][0]["function"]["arguments"], dict)
        tool_msg = next(m for m in body["messages"] if m.get("role") == "tool")
        assert tool_msg["tool_name"] == "update_node"
        ndjson = (
            json.dumps({"message": {"role": "assistant", "content": "已生成"}, "done": False})
            + "\n"
            + json.dumps({"message": {"role": "assistant", "content": "更新提案。"}, "done": True})
            + "\n"
        )
        return httpx.Response(status_code=200, text=ndjson)

    monkeypatch.setattr(
        LlmRouterService,
        "_make_async_client",
        lambda self, timeout_seconds: httpx.AsyncClient(
            transport=httpx.MockTransport(_mock_ollama_http)
        ),
    )

    resp = owner_client.post(
        "/api/v1/copilot/chat",
        json={"message": "帮我润色一下简介", "referenced_node_id": node["id"]},
    )
    assert resp.status_code == 200
    assert "text/event-stream" in resp.headers["content-type"]

    events = _parse_sse_events(resp.text)
    assert len(captured_requests) == 2
    assert [d["text"] for name, d in events if name == "token"] == ["已生成", "更新提案。"]
    done_payload = next(d for name, d in events if name == "done")
    assert len(done_payload["staged_proposals"]) == 1

    # Active node MUST NOT be mutated before user approves Proposal
    assert owner_client.get(f"/api/v1/nodes/{node['id']}").json()["summary"] == "Old summary"

    # Session & messages persisted cleanly
    msgs = owner_client.get(
        f"/api/v1/copilot/sessions/{done_payload['session_id']}/messages"
    ).json()["items"]
    assert len(msgs) == 2
    assert msgs[1]["content"] == "已生成更新提案。"
    assert len(msgs[1]["tool_trace"]) == 1


@pytest.mark.asyncio
async def test_copilot_incremental_streaming_and_hard_six_tool_cap_even_with_override(
    owner_client: TestClient, monkeypatch
):
    pv = owner_client.post(
        "/api/v1/llm/providers",
        json={
            "name": "StreamProvider",
            "provider_type": "openai_compatible",
            "base_url": "https://stream.example.com/v1",
            "default_model": "gpt-test",
        },
    ).json()
    owner_client.put("/api/v1/llm/routes/copilot_chat", json={"provider_id": pv["id"]})

    # 1. Pauseable upstream proves first SSE token arrives BEFORE upstream closes
    gate = asyncio.Event()
    upstream_finished = False

    async def _pauseable_stream(self, provider, **kwargs):
        nonlocal upstream_finished
        yield {"type": "token", "text": "FIRST_CHUNK"}
        await gate.wait()
        yield {"type": "token", "text": "_SECOND_CHUNK"}
        upstream_finished = True
        yield {"type": "finish", "content": "FIRST_CHUNK_SECOND_CHUNK", "tool_calls": []}

    monkeypatch.setattr(LlmRouterService, "stream_chat_completion", _pauseable_stream)
    copilot = owner_client.app.state.container.copilot_service
    gen = copilot.stream_chat(message="Hello stream")
    first_frame = await anext(gen)
    assert "FIRST_CHUNK" in first_frame
    assert upstream_finished is False
    gate.set()
    remaining = [frame async for frame in gen]
    assert any("_SECOND_CHUNK" in f for f in remaining)
    assert any("event: done" in f for f in remaining)

    # 2. Explicit max_tool_steps=12 with 7 parallel calls MUST still cap strictly at 6 executions
    executed_count = 0
    orig_exec = copilot._execute_tool

    def _counting_exec(name: str, args: dict):
        nonlocal executed_count
        executed_count += 1
        return orig_exec(name, args)

    monkeypatch.setattr(copilot, "_execute_tool", _counting_exec)
    turn_num = 0
    turn2_snapshot: dict = {}

    async def _parallel_seven_tools(self, provider, *, messages, tools=None, **kwargs):
        nonlocal turn_num
        turn_num += 1
        if turn_num == 1 and tools is not None:
            yield {
                "type": "finish",
                "content": "",
                "tool_calls": [
                    {"id": f"p_{i}", "name": "list_tags", "arguments": {}} for i in range(7)
                ],
            }
            return
        turn2_snapshot["tools"] = tools
        turn2_snapshot["messages"] = list(messages)
        yield {"type": "token", "text": "Capped summary"}
        yield {"type": "finish", "content": "Capped summary", "tool_calls": []}

    monkeypatch.setattr(LlmRouterService, "stream_chat_completion", _parallel_seven_tools)
    frames = [
        frame async for frame in copilot.stream_chat(message="Parallel 7", max_tool_steps=12)
    ]
    assert executed_count == 6
    assert turn_num == 2
    assert turn2_snapshot["tools"] is None
    tool_msgs = [m for m in turn2_snapshot["messages"] if m.get("role") == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == [f"p_{i}" for i in range(7)]
    assert "budget exhausted" in tool_msgs[6]["content"].lower()
    assert any("Capped summary" in f for f in frames)
    assert any("event: done" in f for f in frames)


def test_copilot_gemini_session_resume_preserves_thought_signature_and_tool_pairs(
    owner_client: TestClient, monkeypatch
):
    gem = owner_client.post(
        "/api/v1/llm/providers",
        json={
            "name": "GemSession",
            "provider_type": "gemini",
            "api_key": "AIza-fake-key-12345",
            "default_model": "gemini-3-flash",
        },
    ).json()
    owner_client.put("/api/v1/llm/routes/copilot_chat", json={"provider_id": gem["id"]})

    gem_bodies: list[dict] = []

    def _mock_gem_http(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        gem_bodies.append(body)
        if len(gem_bodies) == 1:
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
                                            "thoughtSignature": "sig-persist-777",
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
            + json.dumps(
                {"candidates": [{"content": {"parts": [{"text": f"Reply #{len(gem_bodies)}"}]}}]}
            )
            + "\n\n"
        )
        return httpx.Response(status_code=200, text=sse)

    monkeypatch.setattr(
        LlmRouterService,
        "_make_async_client",
        lambda self, timeout_seconds: httpx.AsyncClient(
            transport=httpx.MockTransport(_mock_gem_http)
        ),
    )

    # Request 1: triggers signed tool call & persists session
    r1 = owner_client.post("/api/v1/copilot/chat", json={"message": "Check my tags"})
    assert r1.status_code == 200
    ev1 = _parse_sse_events(r1.text)
    session_id = next(d["session_id"] for n, d in ev1 if n == "done")

    # Public message list hides internal replay marker
    public_msgs = owner_client.get(
        f"/api/v1/copilot/sessions/{session_id}/messages"
    ).json()["items"]
    assert all(not item.get("_internal") for m in public_msgs for item in m["tool_trace"])

    # Request 2 on SAME session_id: upstream payload MUST replay thoughtSignature + functionResponse
    r2 = owner_client.post(
        "/api/v1/copilot/chat",
        json={"session_id": session_id, "message": "Follow up question"},
    )
    assert r2.status_code == 200
    assert len(gem_bodies) == 3
    follow_up_contents = gem_bodies[2]["contents"]
    sig_parts = [
        p
        for c in follow_up_contents
        for p in (c.get("parts") or [])
        if p.get("thoughtSignature") == "sig-persist-777"
    ]
    fn_resp_parts = [
        p
        for c in follow_up_contents
        for p in (c.get("parts") or [])
        if "functionResponse" in p and p["functionResponse"]["name"] == "list_tags"
    ]
    assert len(sig_parts) == 1
    assert len(fn_resp_parts) == 1
