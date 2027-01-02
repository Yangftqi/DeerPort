"""BYOK multi-model LLM router supporting streaming OpenAI-compatible, native Gemini, and local Ollama."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncGenerator
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from deerport.config import Settings
from deerport.domain.errors import ConflictError, NotFoundError, ValidationError
from deerport.infra.crypto import decrypt_secret, encrypt_secret, secret_last4
from deerport.infra.models import LlmProvider, LlmRoute, utc_now

VALID_PROVIDER_TYPES = frozenset({"openai_compatible", "gemini", "ollama"})
VALID_TASK_TYPES = ("copilot_chat", "fast_extract", "vision_caption")

DEFAULT_BASE_URLS = {
    "openai_compatible": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "ollama": "http://127.0.0.1:11434",
}


def _serialize_dt(value: Any) -> str | None:
    if value is None:
        return None
    iso = value.isoformat()
    return iso[:-6] + "Z" if iso.endswith("+00:00") else iso


def _validate_base_url(raw_url: str) -> str:
    cleaned = raw_url.strip().rstrip("/")
    try:
        parsed = urlsplit(cleaned)
        host = parsed.hostname
        _ = parsed.port
    except ValueError as exc:
        raise ValidationError("Invalid provider base_url") from exc
    if parsed.scheme.lower() not in ("http", "https") or not host:
        raise ValidationError("Provider base_url must be a valid http:// or https:// URL")
    return cleaned


def _safe_error_excerpt(
    raw_text: str,
    secret: str | None,
    *,
    status_code: int | None = None,
    max_chars: int = 300,
) -> str:
    """Redact full and partial echoed API key prefixes BEFORE truncating upstream error text."""
    if status_code in (401, 403):
        return f"Upstream rejected credentials (HTTP {status_code})"
    sanitized = raw_text
    if secret:
        trimmed = secret.strip()
        if trimmed:
            sanitized = sanitized.replace(trimmed, "[REDACTED]")
            # Scrub all contiguous prefixes of length >= 6 (longest-first so partial echoes never leave tails)
            min_prefix = min(len(trimmed), 6)
            for prefix_len in range(len(trimmed) - 1, min_prefix - 1, -1):
                prefix = trimmed[:prefix_len]
                if prefix in sanitized:
                    sanitized = sanitized.replace(prefix, "[REDACTED]")
    if len(sanitized) > max_chars:
        return sanitized[:max_chars] + "..."
    return sanitized


def _extract_protocol_text(value: Any, *, field_label: str) -> str:
    """Ensure upstream text fields are genuine strings (or null); reject non-protocol objects/lists."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValidationError(
            f"Upstream protocol error: expected string for {field_label}",
            code="LLM_UPSTREAM_ERROR",
        )
    return value


def _parse_json_object(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        try:
            loaded = json.loads(raw)
            return loaded if isinstance(loaded, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


class LlmRouterService:
    """Manages encrypted BYOK providers, task routing, and incremental streaming chat completions."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    # --- Provider CRUD ---

    def list_providers(self, session: Session) -> list[dict[str, Any]]:
        rows = session.scalars(select(LlmProvider).order_by(LlmProvider.name.asc())).all()
        return [self.serialize_provider(r) for r in rows]

    def create_provider(
        self,
        session: Session,
        *,
        name: str,
        provider_type: str,
        base_url: str | None = None,
        api_key: str | None = None,
        default_model: str,
        timeout_seconds: int = 60,
        enabled: bool = True,
    ) -> dict[str, Any]:
        cleaned_name = name.strip()
        if not cleaned_name:
            raise ValidationError("Provider name must not be empty")
        ptype = provider_type.strip().lower()
        if ptype not in VALID_PROVIDER_TYPES:
            raise ValidationError(
                f"Unsupported provider_type '{provider_type}'",
                details={"allowed": sorted(VALID_PROVIDER_TYPES)},
            )
        model = default_model.strip()
        if not model:
            raise ValidationError("default_model must not be empty")

        url = _validate_base_url(base_url or DEFAULT_BASE_URLS[ptype])
        existing = session.scalars(
            select(LlmProvider).where(LlmProvider.name == cleaned_name)
        ).first()
        if existing is not None:
            raise ConflictError(f"LLM provider '{cleaned_name}' already exists")

        encrypted: str | None = None
        last4: str | None = None
        if api_key and api_key.strip():
            raw_key = api_key.strip()
            encrypted = encrypt_secret(self.settings.resolved_data_dir(), raw_key)
            last4 = secret_last4(raw_key)

        row = LlmProvider(
            name=cleaned_name,
            provider_type=ptype,
            base_url=url,
            api_key_encrypted=encrypted,
            api_key_last4=last4,
            default_model=model,
            timeout_seconds=min(max(int(timeout_seconds), 5), 300),
            enabled=enabled,
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        return self.serialize_provider(row)

    def update_provider(
        self,
        session: Session,
        provider_id: str,
        *,
        name: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        clear_api_key: bool = False,
        default_model: str | None = None,
        timeout_seconds: int | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any]:
        row = session.get(LlmProvider, provider_id)
        if row is None:
            raise NotFoundError(f"LLM provider '{provider_id}' not found")
        if name is not None:
            cleaned = name.strip()
            if not cleaned:
                raise ValidationError("Provider name must not be empty")
            conflict = session.scalars(
                select(LlmProvider).where(
                    LlmProvider.name == cleaned, LlmProvider.id != provider_id
                )
            ).first()
            if conflict is not None:
                raise ConflictError(f"LLM provider '{cleaned}' already exists")
            row.name = cleaned
        if base_url is not None:
            row.base_url = _validate_base_url(base_url)
        if clear_api_key:
            row.api_key_encrypted = None
            row.api_key_last4 = None
        elif api_key is not None and api_key.strip():
            raw_key = api_key.strip()
            row.api_key_encrypted = encrypt_secret(self.settings.resolved_data_dir(), raw_key)
            row.api_key_last4 = secret_last4(raw_key)
        if default_model is not None:
            cleaned_model = default_model.strip()
            if not cleaned_model:
                raise ValidationError("default_model must not be empty")
            row.default_model = cleaned_model
        if timeout_seconds is not None:
            row.timeout_seconds = min(max(int(timeout_seconds), 5), 300)
        if enabled is not None:
            row.enabled = enabled
        row.updated_at_utc = utc_now()
        session.commit()
        session.refresh(row)
        return self.serialize_provider(row)

    def delete_provider(self, session: Session, provider_id: str) -> None:
        row = session.get(LlmProvider, provider_id)
        if row is None:
            raise NotFoundError(f"LLM provider '{provider_id}' not found")
        session.delete(row)
        session.commit()

    def serialize_provider(self, row: LlmProvider) -> dict[str, Any]:
        """Never returns plaintext or encrypted API key material."""
        return {
            "id": row.id,
            "name": row.name,
            "provider_type": row.provider_type,
            "base_url": row.base_url,
            "has_api_key": bool(row.api_key_encrypted),
            "api_key_masked": f"****{row.api_key_last4}" if row.api_key_last4 else None,
            "default_model": row.default_model,
            "timeout_seconds": row.timeout_seconds,
            "enabled": row.enabled,
            "created_at_utc": _serialize_dt(row.created_at_utc),
            "updated_at_utc": _serialize_dt(row.updated_at_utc),
        }

    # --- Task Routes ---

    def list_routes(self, session: Session) -> list[dict[str, Any]]:
        existing = {r.task_type: r for r in session.scalars(select(LlmRoute)).all()}
        out: list[dict[str, Any]] = []
        for task_type in VALID_TASK_TYPES:
            row = existing.get(task_type)
            out.append(
                {
                    "task_type": task_type,
                    "provider_id": row.provider_id if row else None,
                    "model_name": row.model_name if row else "",
                    "max_tokens": row.max_tokens if row else 2048,
                    "temperature": row.temperature if row else 0.4,
                    "updated_at_utc": _serialize_dt(row.updated_at_utc) if row else None,
                }
            )
        return out

    def upsert_route(
        self,
        session: Session,
        *,
        task_type: str,
        provider_id: str | None,
        model_name: str = "",
        max_tokens: int = 2048,
        temperature: float = 0.4,
    ) -> dict[str, Any]:
        if task_type not in VALID_TASK_TYPES:
            raise ValidationError(
                f"Unsupported task_type '{task_type}'",
                details={"allowed": list(VALID_TASK_TYPES)},
            )
        if provider_id is not None and session.get(LlmProvider, provider_id) is None:
            raise NotFoundError(f"LLM provider '{provider_id}' not found")
        row = session.get(LlmRoute, task_type)
        if row is None:
            row = LlmRoute(
                task_type=task_type,
                provider_id=provider_id,
                model_name=model_name.strip(),
                max_tokens=min(max(int(max_tokens), 64), 32768),
                temperature=min(max(float(temperature), 0.0), 2.0),
            )
            session.add(row)
        else:
            row.provider_id = provider_id
            row.model_name = model_name.strip()
            row.max_tokens = min(max(int(max_tokens), 64), 32768)
            row.temperature = min(max(float(temperature), 0.0), 2.0)
            row.updated_at_utc = utc_now()
        session.commit()
        session.refresh(row)
        return {
            "task_type": row.task_type,
            "provider_id": row.provider_id,
            "model_name": row.model_name,
            "max_tokens": row.max_tokens,
            "temperature": row.temperature,
            "updated_at_utc": _serialize_dt(row.updated_at_utc),
        }

    def resolve_task_target(
        self, session: Session, task_type: str
    ) -> tuple[LlmProvider, str, int, float]:
        route = session.get(LlmRoute, task_type)
        provider: LlmProvider | None = None
        if route and route.provider_id:
            provider = session.get(LlmProvider, route.provider_id)
        if provider is None:
            provider = session.scalars(
                select(LlmProvider)
                .where(LlmProvider.enabled.is_(True))
                .order_by(LlmProvider.created_at_utc.asc())
            ).first()
        if provider is None or not provider.enabled:
            raise ValidationError(
                f"No enabled LLM provider configured for task '{task_type}'. "
                "Please add and route a provider in Settings -> AI Models.",
                code="LLM_NOT_CONFIGURED",
            )
        model = (route.model_name if route and route.model_name else provider.default_model).strip()
        max_tokens = route.max_tokens if route else 2048
        temperature = route.temperature if route else 0.4
        return provider, model, max_tokens, temperature

    def _decrypt_api_key(self, provider: LlmProvider) -> str | None:
        if not provider.api_key_encrypted:
            return None
        return decrypt_secret(self.settings.resolved_data_dir(), provider.api_key_encrypted)

    def _make_async_client(self, timeout_seconds: int) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=httpx.Timeout(float(timeout_seconds)))

    # --- Incremental Streaming Chat Execution ---

    async def stream_chat_completion(
        self,
        provider: LlmProvider,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.4,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Yield incremental {'type': 'token', 'text': ...} events followed by {'type': 'finish', 'content': ..., 'tool_calls': [...]}."""
        api_key = self._decrypt_api_key(provider)
        try:
            async with self._make_async_client(provider.timeout_seconds) as client:
                if provider.provider_type == "openai_compatible":
                    async for ev in self._stream_openai_compatible(
                        client,
                        provider.base_url,
                        api_key,
                        model=model,
                        messages=messages,
                        tools=tools,
                        max_tokens=max_tokens,
                        temperature=temperature,
                    ):
                        yield ev
                    return
                if provider.provider_type == "gemini":
                    async for ev in self._stream_gemini(
                        client,
                        provider.base_url,
                        api_key,
                        model=model,
                        messages=messages,
                        tools=tools,
                        max_tokens=max_tokens,
                        temperature=temperature,
                    ):
                        yield ev
                    return
                if provider.provider_type == "ollama":
                    async for ev in self._stream_ollama(
                        client,
                        provider.base_url,
                        api_key,
                        model=model,
                        messages=messages,
                        tools=tools,
                        max_tokens=max_tokens,
                        temperature=temperature,
                    ):
                        yield ev
                    return
                raise ValidationError(f"Unsupported provider_type '{provider.provider_type}'")
        except httpx.HTTPError as exc:
            safe_msg = _safe_error_excerpt(str(exc), api_key)
            raise ValidationError(
                f"LLM provider request failed: {safe_msg}",
                code="LLM_UPSTREAM_ERROR",
            ) from exc

    async def complete_chat(
        self,
        provider: LlmProvider,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 2048,
        temperature: float = 0.4,
    ) -> dict[str, Any]:
        """Convenience non-streaming wrapper collecting incremental events into {content, tool_calls}."""
        content_parts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        async for ev in self.stream_chat_completion(
            provider,
            model=model,
            messages=messages,
            tools=tools,
            max_tokens=max_tokens,
            temperature=temperature,
        ):
            if ev["type"] == "token":
                content_parts.append(ev["text"])
            elif ev["type"] == "finish":
                tool_calls = ev.get("tool_calls") or []
                if ev.get("content") and not content_parts:
                    content_parts.append(ev["content"])
        return {"content": "".join(content_parts), "tool_calls": tool_calls}

    async def test_provider(self, session: Session, provider_id: str) -> dict[str, Any]:
        provider = session.get(LlmProvider, provider_id)
        if provider is None:
            raise NotFoundError(f"LLM provider '{provider_id}' not found")
        res = await self.complete_chat(
            provider,
            model=provider.default_model,
            messages=[{"role": "user", "content": "Reply with OK."}],
            max_tokens=32,
            temperature=0.0,
        )
        reply = (res.get("content") or "").strip()
        if not reply:
            raise ValidationError(
                "LLM provider returned an empty response during connectivity test",
                code="LLM_UPSTREAM_ERROR",
            )
        return {
            "ok": True,
            "provider_id": provider.id,
            "model": provider.default_model,
            "reply_preview": reply[:120],
        }

    # --- Provider Protocol Streaming Adapters ---

    async def _stream_openai_compatible(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        api_key: str | None,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        max_tokens: int,
        temperature: float,
    ) -> AsyncGenerator[dict[str, Any], None]:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": True,
        }
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t["description"],
                        "parameters": t["parameters"],
                    },
                }
                for t in tools
            ]

        text_parts: list[str] = []
        tc_accum: dict[int, dict[str, str]] = {}
        saw_valid_payload = False

        async with client.stream(
            "POST", f"{base_url}/chat/completions", headers=headers, json=payload
        ) as resp:
            if resp.status_code >= 400:
                err_body = (await resp.aread()).decode("utf-8", errors="replace")
                raise ValidationError(
                    f"Upstream OpenAI-compatible HTTP {resp.status_code}: "
                    f"{_safe_error_excerpt(err_body, api_key, status_code=resp.status_code)}",
                    code="LLM_UPSTREAM_ERROR",
                )
            ctype = (resp.headers.get("content-type") or "").lower()
            if "application/json" in ctype and "text/event-stream" not in ctype:
                raw_json = (await resp.aread()).decode("utf-8", errors="replace")
                try:
                    body = json.loads(raw_json)
                except json.JSONDecodeError as exc:
                    raise ValidationError(
                        "Upstream OpenAI-compatible returned invalid JSON",
                        code="LLM_UPSTREAM_ERROR",
                    ) from exc
                if not isinstance(body, dict):
                    raise ValidationError(
                        "Upstream OpenAI-compatible returned non-object JSON",
                        code="LLM_UPSTREAM_ERROR",
                    )
                if body.get("error"):
                    raise ValidationError(
                        f"Upstream OpenAI-compatible error: "
                        f"{_safe_error_excerpt(json.dumps(body['error'], ensure_ascii=False), api_key)}",
                        code="LLM_UPSTREAM_ERROR",
                    )
                choices = body.get("choices")
                if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                    raise ValidationError(
                        "Upstream OpenAI-compatible response contained no valid choices",
                        code="LLM_UPSTREAM_ERROR",
                    )
                msg = choices[0].get("message")
                if not isinstance(msg, dict):
                    raise ValidationError(
                        "Upstream OpenAI-compatible response missing message object",
                        code="LLM_UPSTREAM_ERROR",
                    )
                txt = _extract_protocol_text(msg.get("content"), field_label="message.content")
                if txt:
                    text_parts.append(txt)
                    yield {"type": "token", "text": txt}
                tcs = [
                    {
                        "id": tc.get("id") or f"tc_{uuid.uuid4().hex[:8]}",
                        "name": str((tc.get("function") or {}).get("name", "")),
                        "arguments": _parse_json_object((tc.get("function") or {}).get("arguments")),
                    }
                    for tc in (msg.get("tool_calls") or [])
                    if isinstance(tc, dict)
                ]
                yield {"type": "finish", "content": "".join(text_parts), "tool_calls": tcs}
                return

            async for line in resp.aiter_lines():
                stripped = line.strip()
                if not stripped.startswith("data:"):
                    continue
                raw = stripped[5:].strip()
                if not raw or raw == "[DONE]":
                    continue
                try:
                    chunk = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(chunk, dict):
                    continue
                if chunk.get("error"):
                    raise ValidationError(
                        f"Upstream OpenAI-compatible stream error: "
                        f"{_safe_error_excerpt(json.dumps(chunk['error'], ensure_ascii=False), api_key)}",
                        code="LLM_UPSTREAM_ERROR",
                    )
                choices = chunk.get("choices")
                if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                    continue
                saw_valid_payload = True
                delta = choices[0].get("delta") or {}
                if not isinstance(delta, dict):
                    raise ValidationError(
                        "Upstream OpenAI-compatible stream delta is not an object",
                        code="LLM_UPSTREAM_ERROR",
                    )
                piece = _extract_protocol_text(delta.get("content"), field_label="delta.content")
                if piece:
                    text_parts.append(piece)
                    yield {"type": "token", "text": piece}
                for tc_delta in delta.get("tool_calls") or []:
                    idx = int(tc_delta.get("index", 0))
                    entry = tc_accum.setdefault(
                        idx, {"id": f"tc_{uuid.uuid4().hex[:8]}", "name": "", "arguments": ""}
                    )
                    if tc_delta.get("id"):
                        entry["id"] = str(tc_delta["id"])
                    fn = tc_delta.get("function") or {}
                    if fn.get("name"):
                        entry["name"] += str(fn["name"])
                    if fn.get("arguments"):
                        entry["arguments"] += str(fn["arguments"])

        if not saw_valid_payload:
            raise ValidationError(
                "Upstream OpenAI-compatible stream ended without valid choices",
                code="LLM_UPSTREAM_ERROR",
            )

        tool_calls = [
            {
                "id": entry["id"],
                "name": entry["name"],
                "arguments": _parse_json_object(entry["arguments"]),
            }
            for _, entry in sorted(tc_accum.items())
            if entry["name"]
        ]
        yield {"type": "finish", "content": "".join(text_parts), "tool_calls": tool_calls}

    async def _stream_gemini(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        api_key: str | None,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        max_tokens: int,
        temperature: float,
    ) -> AsyncGenerator[dict[str, Any], None]:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if api_key:
            headers["x-goog-api-key"] = api_key

        system_parts: list[dict[str, str]] = []
        contents: list[dict[str, Any]] = []
        for m in messages:
            role = m.get("role")
            if role == "system":
                system_parts.append({"text": str(m.get("content", ""))})
            elif role == "user":
                contents.append({"role": "user", "parts": [{"text": str(m.get("content", ""))}]})
            elif role == "assistant":
                parts: list[dict[str, Any]] = []
                if m.get("content"):
                    parts.append({"text": str(m["content"])})
                for tc in m.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    part_obj: dict[str, Any] = {
                        "functionCall": {
                            "name": fn.get("name"),
                            "args": _parse_json_object(fn.get("arguments")),
                        }
                    }
                    if tc.get("thought_signature") is not None:
                        part_obj["thoughtSignature"] = tc["thought_signature"]
                    parts.append(part_obj)
                if parts:
                    contents.append({"role": "model", "parts": parts})
            elif role == "tool":
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": m.get("name", "tool"),
                                    "response": {"result": m.get("content", "")},
                                }
                            }
                        ],
                    }
                )

        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "maxOutputTokens": max_tokens,
                "temperature": temperature,
            },
        }
        if system_parts:
            payload["systemInstruction"] = {"parts": system_parts}
        if tools:
            payload["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": t["name"],
                            "description": t["description"],
                            "parameters": t["parameters"],
                        }
                        for t in tools
                    ]
                }
            ]

        text_parts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        saw_valid_payload = False
        url = f"{base_url}/models/{model}:streamGenerateContent?alt=sse"

        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            if resp.status_code >= 400:
                err_body = (await resp.aread()).decode("utf-8", errors="replace")
                raise ValidationError(
                    f"Upstream Gemini HTTP {resp.status_code}: "
                    f"{_safe_error_excerpt(err_body, api_key, status_code=resp.status_code)}",
                    code="LLM_UPSTREAM_ERROR",
                )
            async for line in resp.aiter_lines():
                stripped = line.strip()
                if not stripped.startswith("data:"):
                    continue
                raw = stripped[5:].strip()
                if not raw:
                    continue
                try:
                    chunk = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if not isinstance(chunk, dict):
                    continue
                if chunk.get("error"):
                    raise ValidationError(
                        f"Upstream Gemini stream error: "
                        f"{_safe_error_excerpt(json.dumps(chunk['error'], ensure_ascii=False), api_key)}",
                        code="LLM_UPSTREAM_ERROR",
                    )
                candidates = chunk.get("candidates")
                if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], dict):
                    continue
                saw_valid_payload = True
                content_obj = candidates[0].get("content") or {}
                parts = content_obj.get("parts") if isinstance(content_obj, dict) else []
                if not isinstance(parts, list):
                    continue
                for part in parts:
                    if not isinstance(part, dict):
                        continue
                    if "text" in part:
                        piece = _extract_protocol_text(part.get("text"), field_label="part.text")
                        if piece:
                            text_parts.append(piece)
                            yield {"type": "token", "text": piece}
                    if part.get("functionCall"):
                        fc = part["functionCall"]
                        tc_entry: dict[str, Any] = {
                            "id": f"gem_{uuid.uuid4().hex[:8]}",
                            "name": str(fc.get("name", "")),
                            "arguments": _parse_json_object(fc.get("args")),
                        }
                        if part.get("thoughtSignature") is not None:
                            tc_entry["thought_signature"] = part["thoughtSignature"]
                        tool_calls.append(tc_entry)

        if not saw_valid_payload:
            raise ValidationError(
                "Upstream Gemini stream ended without valid candidates",
                code="LLM_UPSTREAM_ERROR",
            )

        yield {"type": "finish", "content": "".join(text_parts), "tool_calls": tool_calls}

    @staticmethod
    def _to_ollama_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Convert internal OpenAI-shaped messages into native Ollama /api/chat schema (object arguments)."""
        out: list[dict[str, Any]] = []
        for m in messages:
            role = m.get("role")
            if role == "assistant" and m.get("tool_calls"):
                native_tcs = []
                for tc in m["tool_calls"]:
                    fn = tc.get("function") or {}
                    native_tcs.append(
                        {
                            "function": {
                                "name": str(fn.get("name", "")),
                                "arguments": _parse_json_object(fn.get("arguments")),
                            }
                        }
                    )
                out.append(
                    {
                        "role": "assistant",
                        "content": str(m.get("content") or ""),
                        "tool_calls": native_tcs,
                    }
                )
            elif role == "tool":
                out.append(
                    {
                        "role": "tool",
                        "content": str(m.get("content") or ""),
                        "tool_name": str(m.get("name") or "tool"),
                    }
                )
            else:
                out.append({"role": role, "content": str(m.get("content") or "")})
        return out

    async def _stream_ollama(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        api_key: str | None,
        *,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        max_tokens: int,
        temperature: float,
    ) -> AsyncGenerator[dict[str, Any], None]:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload: dict[str, Any] = {
            "model": model,
            "messages": self._to_ollama_messages(messages),
            "stream": True,
            "options": {"num_predict": max_tokens, "temperature": temperature},
        }
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t["description"],
                        "parameters": t["parameters"],
                    },
                }
                for t in tools
            ]

        text_parts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        saw_valid_payload = False

        async with client.stream(
            "POST", f"{base_url}/api/chat", headers=headers, json=payload
        ) as resp:
            if resp.status_code >= 400:
                err_body = (await resp.aread()).decode("utf-8", errors="replace")
                raise ValidationError(
                    f"Upstream Ollama HTTP {resp.status_code}: "
                    f"{_safe_error_excerpt(err_body, api_key, status_code=resp.status_code)}",
                    code="LLM_UPSTREAM_ERROR",
                )
            async for line in resp.aiter_lines():
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    chunk = json.loads(stripped)
                except json.JSONDecodeError:
                    continue
                if isinstance(chunk, dict) and chunk.get("error"):
                    raise ValidationError(
                        f"Upstream Ollama stream error: "
                        f"{_safe_error_excerpt(str(chunk['error']), api_key)}",
                        code="LLM_UPSTREAM_ERROR",
                    )
                msg = chunk.get("message") if isinstance(chunk, dict) else None
                if not isinstance(msg, dict):
                    continue
                saw_valid_payload = True
                piece = _extract_protocol_text(msg.get("content"), field_label="message.content")
                if piece:
                    text_parts.append(piece)
                    yield {"type": "token", "text": piece}
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    tool_calls.append(
                        {
                            "id": f"oll_{uuid.uuid4().hex[:8]}",
                            "name": str(fn.get("name", "")),
                            "arguments": _parse_json_object(fn.get("arguments")),
                        }
                    )

        if not saw_valid_payload:
            raise ValidationError(
                "Upstream Ollama stream ended without valid message frames",
                code="LLM_UPSTREAM_ERROR",
            )

        yield {"type": "finish", "content": "".join(text_parts), "tool_calls": tool_calls}
