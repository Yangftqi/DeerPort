import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Check, CheckCheck, History, Inbox, RotateCcw, X } from "lucide-react";
import { api } from "@/lib/api";
import { Badge, Button, Card } from "@/components/ui/primitives";

export function InboxPage() {
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<"proposals" | "drafts" | "audit">("proposals");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);

  const proposalsQuery = useQuery({
    queryKey: ["proposals", "pending"],
    queryFn: () => api.listProposals("pending"),
  });

  const draftsQuery = useQuery({
    queryKey: ["nodes", { lifecycle_state: "inbox" }],
    queryFn: () => api.listNodes({ lifecycle_state: "inbox", page_size: 100 }),
  });

  const auditQuery = useQuery({
    queryKey: ["audit-logs"],
    queryFn: () => api.listAuditLogs(50),
  });

  const approveOne = useMutation({
    mutationFn: (id: string) => api.approveProposal(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["proposals"] });
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
      queryClient.invalidateQueries({ queryKey: ["audit-logs"] });
    },
  });

  const batchApprove = useMutation({
    mutationFn: (ids: string[]) => api.batchApproveProposals(ids),
    onSuccess: () => {
      setSelectedIds([]);
      queryClient.invalidateQueries({ queryKey: ["proposals"] });
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
      queryClient.invalidateQueries({ queryKey: ["audit-logs"] });
    },
  });

  const rejectOne = useMutation({
    mutationFn: (id: string) => api.rejectProposal(id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["proposals"] });
      queryClient.invalidateQueries({ queryKey: ["audit-logs"] });
    },
  });

  const promoteDraft = useMutation({
    mutationFn: (nodeId: string) => api.updateNode(nodeId, { lifecycle_state: "active" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
      queryClient.invalidateQueries({ queryKey: ["audit-logs"] });
    },
  });

  const rollbackMutation = useMutation({
    mutationFn: (auditId: string) => api.rollbackAuditLog(auditId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
      queryClient.invalidateQueries({ queryKey: ["audit-logs"] });
    },
  });

  const proposals = proposalsQuery.data?.items ?? [];
  const drafts = draftsQuery.data?.items ?? [];
  const auditLogs = auditQuery.data?.items ?? [];

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900 inline-flex items-center gap-2">
            <Inbox className="h-5 w-5 text-indigo-600" />
            暂存收件箱与提案审批台
          </h1>
          <p className="text-xs text-slate-500">
            所有外部 MCP、自动化扫描和插件写入默认先落入此处，经你确认后进入正式库，并支持审计回滚。
          </p>
        </div>
        {tab === "proposals" && selectedIds.length > 0 && (
          <Button
            size="sm"
            onClick={() => batchApprove.mutate(selectedIds)}
            disabled={batchApprove.isPending}
          >
            <CheckCheck className="h-4 w-4" /> 批量批准 ({selectedIds.length})
          </Button>
        )}
      </div>

      <div className="flex gap-2 border-b border-slate-200 pb-2">
        <Button
          size="sm"
          variant={tab === "proposals" ? "primary" : "ghost"}
          onClick={() => setTab("proposals")}
        >
          待审提案 ({proposals.length})
        </Button>
        <Button
          size="sm"
          variant={tab === "drafts" ? "primary" : "ghost"}
          onClick={() => setTab("drafts")}
        >
          暂存节点草稿 ({drafts.length})
        </Button>
        <Button
          size="sm"
          variant={tab === "audit" ? "primary" : "ghost"}
          onClick={() => setTab("audit")}
        >
          <History className="h-3.5 w-3.5" /> 审计与回滚 ({auditLogs.length})
        </Button>
      </div>

      {tab === "proposals" && (
        <div className="space-y-3">
          {proposals.length === 0 ? (
            <Card className="p-8 text-center text-sm text-slate-500">
              当前没有待审批的变更提案
            </Card>
          ) : (
            proposals.map((prop) => (
              <Card key={prop.id} className="p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={selectedIds.includes(prop.id)}
                      onChange={() => toggleSelect(prop.id)}
                      className="h-4 w-4 accent-indigo-600"
                    />
                    <Badge tone="amber">{prop.action_type}</Badge>
                    <span className="text-xs text-slate-500">来源：{prop.source_actor}</span>
                    {prop.target_node_id && (
                      <Link
                        to={`/nodes/${prop.target_node_id}`}
                        className="text-xs text-indigo-600 hover:underline"
                      >
                        查看目标节点
                      </Link>
                    )}
                  </div>
                  <div className="flex gap-1.5">
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => rejectOne.mutate(prop.id)}
                    >
                      <X className="h-3.5 w-3.5" /> 驳回
                    </Button>
                    <Button size="sm" onClick={() => approveOne.mutate(prop.id)}>
                      <Check className="h-3.5 w-3.5" /> 批准生效
                    </Button>
                  </div>
                </div>
                {prop.rationale && (
                  <p className="text-xs text-slate-700 bg-slate-50 rounded-lg px-3 py-2">
                    理由：{prop.rationale}
                  </p>
                )}
                <pre className="overflow-x-auto rounded-lg bg-slate-900 p-3 text-xs text-slate-100">
                  {JSON.stringify(prop.diff_preview, null, 2)}
                </pre>
              </Card>
            ))
          )}
        </div>
      )}

      {tab === "drafts" && (
        <div className="space-y-3">
          {drafts.length === 0 ? (
            <Card className="p-8 text-center text-sm text-slate-500">
              暂存收件箱里没有待转正的节点草稿
            </Card>
          ) : (
            drafts.map((node) => (
              <Card key={node.id} className="p-4 flex flex-wrap items-center justify-between gap-3">
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <Badge tone="indigo">{node.type_key}</Badge>
                    <Link
                      to={`/nodes/${node.id}`}
                      className="text-sm font-semibold text-slate-900 hover:text-indigo-600"
                    >
                      {node.title}
                    </Link>
                  </div>
                  {node.summary && <p className="text-xs text-slate-500">{node.summary}</p>}
                </div>
                <div className="flex gap-2">
                  <Link
                    to={`/nodes/${node.id}`}
                    className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs text-slate-700 hover:bg-slate-50"
                  >
                    检查详情
                  </Link>
                  <Button size="sm" onClick={() => promoteDraft.mutate(node.id)}>
                    <Check className="h-3.5 w-3.5" /> 转正入库
                  </Button>
                </div>
              </Card>
            ))
          )}
        </div>
      )}

      {tab === "audit" && (
        <div className="space-y-2.5">
          {auditLogs.map((log) => {
            const canRollback =
              (log.entity_type === "node" &&
                (log.action === "node.update" || log.action === "node.create")) ||
              (log.entity_type === "node_link" && log.action === "link.create");
            return (
              <Card key={log.id} className="p-3.5 flex flex-wrap items-center justify-between gap-2">
                <div className="space-y-0.5 text-xs">
                  <div className="flex items-center gap-2">
                    <Badge tone="slate">{log.action}</Badge>
                    <span className="font-medium text-slate-800">
                      {log.actor_type}:{log.actor_id}
                    </span>
                    <span className="text-slate-400">
                      {new Date(log.created_at_utc).toLocaleString()}
                    </span>
                  </div>
                  <p className="text-slate-500">
                    实体：{log.entity_type} ({log.entity_id})
                  </p>
                </div>
                {canRollback && (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => rollbackMutation.mutate(log.id)}
                  >
                    <RotateCcw className="h-3.5 w-3.5" /> 一键回滚
                  </Button>
                )}
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
