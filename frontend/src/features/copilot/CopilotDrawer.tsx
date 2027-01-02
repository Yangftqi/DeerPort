import React, { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useLocation } from "react-router-dom";
import {
  Bot,
  Inbox,
  Link2,
  Plus,
  Send,
  Square,
  Wrench,
  X,
} from "lucide-react";
import { api, type CopilotMessageItem } from "@/lib/api";
import { streamSsePost } from "@/lib/sse";
import { Badge, Button, Input } from "@/components/ui/primitives";

interface LiveToolTrace {
  id: string;
  name: string;
  arguments: Record<string, unknown>;
  result_summary?: { mode?: string | null; error?: string | null };
}

export function CopilotDrawer({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const location = useLocation();
  const queryClient = useQueryClient();

  const nodeRouteMatch = location.pathname.match(/^\/nodes\/([^/]+)$/);
  const currentNodeId = nodeRouteMatch ? nodeRouteMatch[1] : null;

  const [sessionId, setSessionId] = useState<string | null>(null);
  const [attachCurrentNode, setAttachCurrentNode] = useState(true);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [liveAssistantText, setLiveAssistantText] = useState("");
  const [liveTools, setLiveTools] = useState<LiveToolTrace[]>([]);
  const [pendingUserText, setPendingUserText] = useState<string | null>(null);
  const [stagedCount, setStagedCount] = useState(0);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const activeReqIdRef = useRef(0);

  const sessionsQuery = useQuery({
    queryKey: ["copilot-sessions"],
    queryFn: api.listCopilotSessions,
    enabled: open,
  });

  const messagesQuery = useQuery({
    queryKey: ["copilot-messages", sessionId],
    queryFn: () => api.getCopilotMessages(sessionId!),
    enabled: open && Boolean(sessionId),
  });

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  if (!open) return null;

  const messages: CopilotMessageItem[] = messagesQuery.data?.items ?? [];

  const handleStop = () => {
    activeReqIdRef.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
    setStreaming(false);
    setPendingUserText(null);
    setLiveAssistantText("");
    setLiveTools([]);
  };

  const handleSwitchSession = (nextSessionId: string | null) => {
    handleStop();
    setErrorMsg(null);
    setStagedCount(0);
    setSessionId(nextSessionId);
  };

  const handleSend = async (e: React.FormEvent) => {
    e.preventDefault();
    const text = input.trim();
    if (!text || streaming) return;

    const reqId = ++activeReqIdRef.current;
    const controller = new AbortController();
    abortRef.current = controller;
    setInput("");
    setPendingUserText(text);
    setLiveAssistantText("");
    setLiveTools([]);
    setStagedCount(0);
    setErrorMsg(null);
    setStreaming(true);

    try {
      await streamSsePost({
        url: "/api/v1/copilot/chat",
        body: {
          message: text,
          session_id: sessionId,
          referenced_node_id: attachCurrentNode && currentNodeId ? currentNodeId : null,
        },
        signal: controller.signal,
        onEvent: (evt) => {
          if (activeReqIdRef.current !== reqId) return;
          if (evt.event === "token" && typeof evt.data.text === "string") {
            setLiveAssistantText((prev) => prev + evt.data.text);
          } else if (evt.event === "tool_call") {
            setLiveTools((prev) => [
              ...prev,
              {
                id: String(evt.data.id ?? prev.length),
                name: String(evt.data.name ?? "tool"),
                arguments: (evt.data.arguments as Record<string, unknown>) ?? {},
              },
            ]);
          } else if (evt.event === "tool_result") {
            const tid = String(evt.data.id ?? "");
            setLiveTools((prev) =>
              prev.map((item) =>
                item.id === tid
                  ? {
                      ...item,
                      result_summary: evt.data.result_summary as LiveToolTrace["result_summary"],
                    }
                  : item
              )
            );
          } else if (evt.event === "error") {
            setErrorMsg(String(evt.data.message ?? "AI 副驾返回错误"));
          } else if (evt.event === "done") {
            const nextSession =
              typeof evt.data.session_id === "string" ? evt.data.session_id : sessionId;
            if (nextSession) setSessionId(nextSession);
            const props = Array.isArray(evt.data.staged_proposals)
              ? evt.data.staged_proposals.length
              : 0;
            const drafts = Array.isArray(evt.data.staged_drafts)
              ? evt.data.staged_drafts.length
              : 0;
            setStagedCount(props + drafts);
            queryClient.invalidateQueries({ queryKey: ["copilot-sessions"] });
            if (nextSession) {
              queryClient.invalidateQueries({ queryKey: ["copilot-messages", nextSession] });
            }
            if (props + drafts > 0) {
              queryClient.invalidateQueries({ queryKey: ["proposals"] });
              queryClient.invalidateQueries({ queryKey: ["nodes"] });
            }
          }
        },
      });
    } catch (err) {
      if (activeReqIdRef.current !== reqId) return;
      if ((err as Error)?.name !== "AbortError") {
        setErrorMsg(err instanceof Error ? err.message : "流式对话中断");
      }
    } finally {
      if (activeReqIdRef.current === reqId) {
        abortRef.current = null;
        setStreaming(false);
        setPendingUserText(null);
        setLiveAssistantText("");
        setLiveTools([]);
      }
    }
  };

  return (
    <div className="fixed inset-y-0 right-0 z-50 w-full sm:w-[420px] bg-white border-l border-slate-200 shadow-xl flex flex-col">
      <div className="flex items-center justify-between px-4 py-3 border-b border-slate-200">
        <div className="flex items-center gap-2">
          <Bot className="h-4 w-4 text-indigo-600" />
          <h2 className="text-sm font-semibold text-slate-900">AI 副驾 (Copilot)</h2>
          <Badge tone="slate">提案安全模式</Badge>
        </div>
        <div className="flex items-center gap-1">
          <Button
            size="sm"
            variant="ghost"
            onClick={() => handleSwitchSession(null)}
            title="新建会话"
          >
            <Plus className="h-4 w-4" />
          </Button>
          <button
            type="button"
            onClick={onClose}
            className="p-1 text-slate-400 hover:text-slate-700 cursor-pointer"
            aria-label="关闭 AI 副驾"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Session selector */}
      {(sessionsQuery.data?.items ?? []).length > 0 && (
        <div className="px-4 py-2 border-b border-slate-100 bg-slate-50/70">
          <select
            aria-label="切换副驾会话"
            className="w-full rounded-md border border-slate-200 bg-white px-2 py-1 text-xs text-slate-700"
            value={sessionId ?? ""}
            onChange={(e) => handleSwitchSession(e.target.value || null)}
          >
            <option value="">＋ 新对话</option>
            {(sessionsQuery.data?.items ?? []).map((s) => (
              <option key={s.id} value={s.id}>
                {s.title}
              </option>
            ))}
          </select>
        </div>
      )}

      {/* Messages area */}
      <div className="flex-1 overflow-y-auto p-4 space-y-3 text-xs">
        {messages.length === 0 && !pendingUserText && (
          <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-slate-600 space-y-1.5">
            <p className="font-medium text-slate-800">内置本地优先 AI 副驾</p>
            <p>
              可直接检索你的节点库、归纳偏好、推荐双链或辅助润色评测；所有写入均默认进入「收件箱」等待你的审批。
            </p>
            <p className="text-[11px] text-slate-500">
              首次使用请先前往「设置 → AI 模型 (BYOK)」配置 OpenAI 兼容 / Gemini / 本地 Ollama。
            </p>
          </div>
        )}

        {messages.map((m) => (
          <div
            key={m.id}
            className={`rounded-xl px-3 py-2.5 space-y-1.5 ${
              m.role === "user"
                ? "bg-indigo-600 text-white ml-8"
                : "bg-slate-100 text-slate-800 mr-6"
            }`}
          >
            {m.tool_trace && m.tool_trace.length > 0 && (
              <details className="rounded bg-white/80 px-2 py-1 text-[11px] text-slate-600 border border-slate-200">
                <summary className="cursor-pointer inline-flex items-center gap-1 font-medium">
                  <Wrench className="h-3 w-3" /> 工具调用记录 ({m.tool_trace.length})
                </summary>
                <div className="mt-1 space-y-1">
                  {m.tool_trace.map((t) => (
                    <div key={t.id} className="truncate">
                      <code>{t.name}</code>{" "}
                      {t.result_summary?.mode ? `→ ${t.result_summary.mode}` : ""}
                      {t.result_summary?.error ? ` (${t.result_summary.error})` : ""}
                    </div>
                  ))}
                </div>
              </details>
            )}
            <div className="whitespace-pre-wrap leading-relaxed">{m.content}</div>
          </div>
        ))}

        {pendingUserText && (
          <div className="rounded-xl px-3 py-2.5 bg-indigo-600 text-white ml-8 whitespace-pre-wrap">
            {pendingUserText}
          </div>
        )}

        {streaming && (
          <div className="rounded-xl px-3 py-2.5 bg-slate-100 text-slate-800 mr-6 space-y-2">
            {liveTools.length > 0 && (
              <div className="flex flex-wrap gap-1">
                {liveTools.map((t) => (
                  <Badge key={t.id} tone="indigo">
                    <Wrench className="h-2.5 w-2.5" /> {t.name}
                  </Badge>
                ))}
              </div>
            )}
            <div className="whitespace-pre-wrap leading-relaxed">
              {liveAssistantText || "思考与调用工具中..."}
            </div>
          </div>
        )}

        {stagedCount > 0 && (
          <div className="flex items-center justify-between rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-emerald-800">
            <span>已生成 {stagedCount} 条待审草稿/提案</span>
            <Link
              to="/inbox"
              onClick={onClose}
              className="inline-flex items-center gap-1 font-medium text-emerald-700 hover:underline"
            >
              <Inbox className="h-3.5 w-3.5" /> 去收件箱审批
            </Link>
          </div>
        )}

        {errorMsg && (
          <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-rose-700">
            {errorMsg}
          </div>
        )}
      </div>

      {/* Input footer */}
      <form onSubmit={handleSend} className="p-3 border-t border-slate-200 space-y-2">
        {currentNodeId && (
          <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-600 cursor-pointer">
            <input
              type="checkbox"
              checked={attachCurrentNode}
              onChange={(e) => setAttachCurrentNode(e.target.checked)}
            />
            <Link2 className="h-3 w-3 text-indigo-500" /> 引用当前打开节点作为上下文
          </label>
        )}
        <div className="flex gap-2">
          <Input
            className="text-xs"
            placeholder="询问库内资产、寻找双链或润色评测..."
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={streaming}
          />
          {streaming ? (
            <Button type="button" size="sm" variant="danger" onClick={handleStop} title="停止生成">
              <Square className="h-3.5 w-3.5" />
            </Button>
          ) : (
            <Button type="submit" size="sm" disabled={!input.trim()}>
              <Send className="h-3.5 w-3.5" />
            </Button>
          )}
        </div>
      </form>
    </div>
  );
}
