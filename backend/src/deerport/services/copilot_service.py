"""Web AI Copilot service streaming SSE events and reusing unified ToolRegistry under safe proposal scope."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from deerport.domain.errors import AppError, NotFoundError
from deerport.infra.db import Database
from deerport.infra.models import CopilotMessage, CopilotSession, utc_now
from deerport.mcp.tool_registry import ToolRegistry
from deerport.services.auth_service import Principal
from deerport.services.llm_router import LlmRouterService
from deerport.services.node_service import NodeService

MAX_COPILOT_TOOL_STEPS = 6

# Fixed safe principal for built-in Web Copilot: NEVER granted write:direct by default
COPILOT_SAFE_PRINCIPAL = Principal(
    actor_type="token",
    actor_id="web-copilot",
    scopes=frozenset({"read:nodes", "read:resources", "write:proposals"}),
    token_name="web-copilot",
)

COPILOT_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "search_nodes",
        "description": "Search nodes in the user's DeerPort library by text, type, lifecycle_state, tag, or rating.",
        "parameters": {
            "type": "object",
            "properties": {
                "q": {"type": "string"},
                "type_key": {"type": "string"},
                "lifecycle_state": {"type": "string", "default": "active"},
                "tag": {"type": "string"},
                "page_size": {"type": "integer", "default": 15},
            },
        },
    },
    {
        "name": "get_node_detail",
        "description": "Get full detail of a node including markdown body, properties, tags, links, and resources.",
        "parameters": {
            "type": "object",
            "properties": {"node_id": {"type": "string"}},
            "required": ["node_id"],
        },
    },
    {
        "name": "list_node_types",
        "description": "List registered NodeTypeSchemas and their field definitions.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "list_tags",
        "description": "List tag categories and tags in the library.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "list_pending_proposals",
        "description": "List pending AI proposals awaiting review in the inbox.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "create_node",
        "description": "Stage a new node draft in the user's Inbox for review.",
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "type_key": {"type": "string", "default": "item"},
                "summary": {"type": "string"},
                "markdown_body": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "rationale": {"type": "string"},
            },
            "required": ["title"],
        },
    },
    {
        "name": "update_node",
        "description": "Propose an update (summary, markdown, properties, tags) to an existing node via Inbox Proposal.",
        "parameters": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string"},
                "title": {"type": "string"},
                "summary": {"type": "string"},
                "markdown_body": {"type": "string"},
                "add_tags": {"type": "array", "items": {"type": "string"}},
                "rationale": {"type": "string"},
            },
            "required": ["node_id"],
        },
    },
    {
        "name": "link_nodes",
        "description": "Propose a bidirectional semantic link between two nodes via Inbox Proposal.",
        "parameters": {
            "type": "object",
            "properties": {
                "source_node_id": {"type": "string"},
                "target_node_id": {"type": "string"},
                "relation_type": {"type": "string", "default": "related"},
                "rationale": {"type": "string"},
            },
            "required": ["source_node_id", "target_node_id"],
        },
    },
]


def _sse_frame(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


def _serialize_dt(value: Any) -> str | None:
    if value is None:
        return None
    iso = value.isoformat()
    return iso[:-6] + "Z" if iso.endswith("+00:00") else iso


class CopilotService:
    """Orchestrates persistent Copilot chat sessions and SSE tool-calling streams."""

    def __init__(
        self,
        *,
        db: Database,
        llm_router: LlmRouterService,
        tool_registry: ToolRegistry,
        node_service: NodeService,
    ) -> None:
        self.db = db
        self.llm_router = llm_router
        self.tool_registry = tool_registry
        self.node_service = node_service

    def list_sessions(self, session: Session, *, limit: int = 30) -> list[dict[str, Any]]:
        rows = session.scalars(
            select(CopilotSession)
            .order_by(CopilotSession.updated_at_utc.desc())
            .limit(min(max(limit, 1), 100))
        ).all()
        return [
            {
                "id": r.id,
                "title": r.title,
                "created_at_utc": _serialize_dt(r.created_at_utc),
                "updated_at_utc": _serialize_dt(r.updated_at_utc),
            }
            for r in rows
        ]

    def get_session_messages(self, session: Session, session_id: str) -> list[dict[str, Any]]:
        if session.get(CopilotSession, session_id) is None:
            raise NotFoundError(f"Copilot session '{session_id}' not found")
        rows = session.scalars(
            select(CopilotMessage)
            .where(CopilotMessage.session_id == session_id)
            .order_by(CopilotMessage.created_at_utc.asc())
        ).all()
        return [
            {
                "id": m.id,
                "session_id": m.session_id,
                "role": m.role,
                "content": m.content,
                "tool_trace": [
                    item
                    for item in (m.tool_trace_json or [])
                    if isinstance(item, dict) and not item.get("_internal")
                ],
                "referenced_node_id": m.referenced_node_id,
                "created_at_utc": _serialize_dt(m.created_at_utc),
            }
            for m in rows
        ]

    def delete_session(self, session: Session, session_id: str) -> None:
        row = session.get(CopilotSession, session_id)
        if row is None:
            raise NotFoundError(f"Copilot session '{session_id}' not found")
        session.delete(row)
        session.commit()

    def _execute_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        # Force direct_write=False so Web Copilot always respects Inbox/Proposal boundary
        safe_args = dict(args or {})
        safe_args.pop("direct_write", None)
        p = COPILOT_SAFE_PRINCIPAL
        try:
            if name == "search_nodes":
                return self.tool_registry.search_nodes(
                    p,
                    q=safe_args.get("q"),
                    type_key=safe_args.get("type_key"),
                    lifecycle_state=safe_args.get("lifecycle_state", "active"),
                    tag=safe_args.get("tag"),
                    page_size=int(safe_args.get("page_size", 15)),
                )
            if name == "get_node_detail":
                return self.tool_registry.get_node_detail(p, node_id=str(safe_args["node_id"]))
            if name == "list_node_types":
                return self.tool_registry.list_node_types(p)
            if name == "list_tags":
                return self.tool_registry.list_tags(p)
            if name == "list_pending_proposals":
                return self.tool_registry.list_pending_proposals(p)
            if name == "create_node":
                return self.tool_registry.create_node(
                    p,
                    title=str(safe_args["title"]),
                    type_key=str(safe_args.get("type_key", "item")),
                    summary=str(safe_args.get("summary", "")),
                    markdown_body=str(safe_args.get("markdown_body", "")),
                    tags=safe_args.get("tags"),
                    rationale=str(safe_args.get("rationale", "Web Copilot suggestion")),
                    direct_write=False,
                )
            if name == "update_node":
                return self.tool_registry.update_node(
                    p,
                    node_id=str(safe_args["node_id"]),
                    title=safe_args.get("title"),
                    summary=safe_args.get("summary"),
                    markdown_body=safe_args.get("markdown_body"),
                    add_tags=safe_args.get("add_tags"),
                    rationale=str(safe_args.get("rationale", "Web Copilot suggestion")),
                    direct_write=False,
                )
            if name == "link_nodes":
                return self.tool_registry.link_nodes(
                    p,
                    source_node_id=str(safe_args["source_node_id"]),
                    target_node_id=str(safe_args["target_node_id"]),
                    relation_type=str(safe_args.get("relation_type", "related")),
                    rationale=str(safe_args.get("rationale", "Web Copilot link suggestion")),
                    direct_write=False,
                )
            return {"error": f"Unknown tool '{name}'"}
        except (AppError, KeyError, ValueError, TypeError) as exc:
            return {"error": str(exc)}

    async def stream_chat(
        self,
        *,
        message: str,
        session_id: str | None = None,
        referenced_node_id: str | None = None,
        max_tool_steps: int = MAX_COPILOT_TOOL_STEPS,
    ) -> AsyncGenerator[str, None]:
        cleaned_msg = message.strip()
        if not cleaned_msg:
            yield _sse_frame("error", {"code": "EMPTY_MESSAGE", "message": "Message cannot be empty"})
            return

        # Resolve provider + create/load session & history
        try:
            with self.db.session() as session:
                provider, model, max_tokens, temperature = self.llm_router.resolve_task_target(
                    session, "copilot_chat"
                )
                if session_id:
                    chat_sess = session.get(CopilotSession, session_id)
                    if chat_sess is None:
                        raise NotFoundError(f"Copilot session '{session_id}' not found")
                else:
                    chat_sess = CopilotSession(title=cleaned_msg[:60])
                    session.add(chat_sess)
                    session.flush()
                active_session_id = chat_sess.id

                history_rows = session.scalars(
                    select(CopilotMessage)
                    .where(CopilotMessage.session_id == active_session_id)
                    .order_by(CopilotMessage.created_at_utc.asc())
                ).all()

                ref_context = ""
                if referenced_node_id:
                    try:
                        detail = self.node_service.get_node_detail(session, referenced_node_id)
                        ref_context = (
                            f"\n\n[Currently Referenced Node]\n"
                            f"- id: {detail['id']}\n"
                            f"- title: {detail['title']} ({detail['type_key']})\n"
                            f"- summary: {detail['summary']}\n"
                            f"- tags: {[t['name'] for t in detail['tags']]}\n"
                            f"- markdown_excerpt: {(detail.get('markdown_body') or '')[:800]}"
                        )
                    except NotFoundError:
                        referenced_node_id = None

                user_row = CopilotMessage(
                    session_id=active_session_id,
                    role="user",
                    content=cleaned_msg,
                    tool_trace_json=[],
                    referenced_node_id=referenced_node_id,
                )
                session.add(user_row)
                chat_sess.updated_at_utc = utc_now()
                session.commit()
        except AppError as exc:
            yield _sse_frame("error", {"code": exc.code, "message": exc.message})
            return

        system_prompt = (
            "You are DeerPort's built-in local-first AI Copilot. "
            "Help the user search their library, analyze tastes, discover bidirectional links, "
            "and refine notes. Any write action creates an Inbox draft or pending Proposal for user approval."
            + ref_context
        )
        llm_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for h in history_rows[-12:]:
            if h.role == "assistant":
                replay_entries = [
                    item
                    for item in (h.tool_trace_json or [])
                    if isinstance(item, dict) and item.get("_internal") == "replay_messages"
                ]
                for entry in replay_entries:
                    for rm in entry.get("messages") or []:
                        if isinstance(rm, dict) and rm.get("role"):
                            llm_messages.append(rm)
            llm_messages.append({"role": h.role, "content": h.content})
        llm_messages.append({"role": "user", "content": cleaned_msg})

        tool_trace: list[dict[str, Any]] = []
        replay_messages: list[dict[str, Any]] = []
        staged_proposals: list[str] = []
        staged_drafts: list[str] = []
        streamed_text_parts: list[str] = []
        capped_steps = min(max(int(max_tool_steps), 1), MAX_COPILOT_TOOL_STEPS)
        executed_tools = 0
        budget_exhausted = False

        try:
            for _turn in range(capped_steps + 2):
                allow_tools = executed_tools < capped_steps and not budget_exhausted
                turn_content_parts: list[str] = []
                tool_calls: list[dict[str, Any]] = []

                async for ev in self.llm_router.stream_chat_completion(
                    provider,
                    model=model,
                    messages=llm_messages,
                    tools=COPILOT_TOOL_SCHEMAS if allow_tools else None,
                    max_tokens=max_tokens,
                    temperature=temperature,
                ):
                    if ev["type"] == "token" and ev.get("text"):
                        piece = str(ev["text"])
                        turn_content_parts.append(piece)
                        streamed_text_parts.append(piece)
                        yield _sse_frame("token", {"text": piece})
                    elif ev["type"] == "finish":
                        tool_calls = ev.get("tool_calls") or []
                        if ev.get("content") and not turn_content_parts:
                            piece = str(ev["content"])
                            turn_content_parts.append(piece)
                            streamed_text_parts.append(piece)
                            yield _sse_frame("token", {"text": piece})

                content_text = "".join(turn_content_parts)
                if not tool_calls or not allow_tools:
                    if not streamed_text_parts and (tool_calls or budget_exhausted):
                        fallback_msg = (
                            "已达到单轮最大工具调用上限，请查看上方工具执行结果或继续追问。"
                        )
                        streamed_text_parts.append(fallback_msg)
                        yield _sse_frame("token", {"text": fallback_msg})
                    break

                # Append assistant tool-call turn for next iteration and session replay
                asst_tc_msg = {
                    "role": "assistant",
                    "content": content_text,
                    "tool_calls": [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": json.dumps(tc["arguments"], ensure_ascii=False),
                            },
                            **(
                                {"thought_signature": tc["thought_signature"]}
                                if tc.get("thought_signature") is not None
                                else {}
                            ),
                        }
                        for tc in tool_calls
                    ],
                }
                llm_messages.append(asst_tc_msg)
                replay_messages.append(asst_tc_msg)

                for tc in tool_calls:
                    if executed_tools >= capped_steps:
                        budget_exhausted = True
                        skipped_res = {
                            "error": f"Tool execution budget exhausted (limit={capped_steps})"
                        }
                        skipped_tool_msg = {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "name": tc["name"],
                            "content": json.dumps(skipped_res, ensure_ascii=False),
                        }
                        llm_messages.append(skipped_tool_msg)
                        replay_messages.append(skipped_tool_msg)
                        continue

                    executed_tools += 1
                    yield _sse_frame(
                        "tool_call",
                        {"id": tc["id"], "name": tc["name"], "arguments": tc["arguments"]},
                    )
                    result = self._execute_tool(tc["name"], tc["arguments"])
                    if isinstance(result, dict):
                        if result.get("mode") == "proposal_staged" and isinstance(
                            result.get("proposal"), dict
                        ):
                            staged_proposals.append(str(result["proposal"]["id"]))
                        elif result.get("mode") == "inbox_draft" and isinstance(
                            result.get("node"), dict
                        ):
                            staged_drafts.append(str(result["node"]["id"]))

                    trace_item = {
                        "id": tc["id"],
                        "name": tc["name"],
                        "arguments": tc["arguments"],
                        "result_summary": {
                            "mode": result.get("mode") if isinstance(result, dict) else None,
                            "error": result.get("error") if isinstance(result, dict) else None,
                        },
                    }
                    tool_trace.append(trace_item)
                    yield _sse_frame("tool_result", trace_item)

                    tool_resp_msg = {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "name": tc["name"],
                        "content": json.dumps(result, ensure_ascii=False, default=str)[:4000],
                    }
                    llm_messages.append(tool_resp_msg)
                    replay_messages.append(tool_resp_msg)

            final_content = "".join(streamed_text_parts)
            stored_trace = list(tool_trace)
            if replay_messages:
                stored_trace.append(
                    {"_internal": "replay_messages", "messages": replay_messages}
                )

            with self.db.session() as session:
                asst_row = CopilotMessage(
                    session_id=active_session_id,
                    role="assistant",
                    content=final_content,
                    tool_trace_json=stored_trace,
                    referenced_node_id=referenced_node_id,
                )
                session.add(asst_row)
                chat_sess = session.get(CopilotSession, active_session_id)
                if chat_sess is not None:
                    chat_sess.updated_at_utc = utc_now()
                session.commit()
                msg_id = asst_row.id

            yield _sse_frame(
                "done",
                {
                    "session_id": active_session_id,
                    "message_id": msg_id,
                    "staged_proposals": staged_proposals,
                    "staged_drafts": staged_drafts,
                },
            )
        except AppError as exc:
            yield _sse_frame("error", {"code": exc.code, "message": exc.message})
        except Exception as exc:
            yield _sse_frame("error", {"code": "COPILOT_INTERNAL_ERROR", "message": str(exc)})
