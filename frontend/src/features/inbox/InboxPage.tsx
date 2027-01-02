import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { AlertTriangle, Check, CheckCheck, History, Inbox, RotateCcw, Upload, X } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { Badge, Button, Card } from "@/components/ui/primitives";

export function InboxPage() {
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<"proposals" | "drafts" | "audit">("proposals");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const rollbackReqIdRef = useRef(0);
  const [rollbackConflict, setRollbackConflict] = useState<{
    auditId: string;
    entityId: string;
    message: string;
    destructiveDelete: boolean;
    conflicts: Array<Record<string, unknown>>;
  } | null>(null);
  const [rollbackError, setRollbackError] = useState<string | null>(null);
  const [uploadMsg, setUploadMsg] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);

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
      queryClient.invalidateQueries({ queryKey: ["plugins"] });
      queryClient.invalidateQueries({ queryKey: ["platforms"] });
      queryClient.invalidateQueries({ queryKey: ["appearance-active"] });
    },
  });

  const batchApprove = useMutation({
    mutationFn: (ids: string[]) => api.batchApproveProposals(ids),
    onSuccess: () => {
      setSelectedIds([]);
      queryClient.invalidateQueries({ queryKey: ["proposals"] });
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
      queryClient.invalidateQueries({ queryKey: ["audit-logs"] });
      queryClient.invalidateQueries({ queryKey: ["plugins"] });
      queryClient.invalidateQueries({ queryKey: ["platforms"] });
      queryClient.invalidateQueries({ queryKey: ["appearance-active"] });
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
    mutationFn: (args: {
      auditId: string;
      entityId: string;
      force?: boolean;
      reqId: number;
    }) => api.rollbackAuditLog(args.auditId, Boolean(args.force)),
    onMutate: () => {
      // Immediately clear stale confirmation state when starting any new rollback
      setRollbackConflict(null);
      setRollbackError(null);
    },
    onSuccess: (_data, vars) => {
      if (vars.reqId !== rollbackReqIdRef.current) return;
      setRollbackConflict(null);
      setRollbackError(null);
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
      queryClient.invalidateQueries({ queryKey: ["audit-logs"] });
    },
    onError: (err, vars) => {
      if (vars.reqId !== rollbackReqIdRef.current) return;
      if (err instanceof ApiError && err.code === "ROLLBACK_CONFLICT") {
        setRollbackConflict({
          auditId: vars.auditId,
          entityId: String(err.details.entity_id ?? vars.entityId),
          message: err.message,
          destructiveDelete: Boolean(err.details.destructive_delete),
          conflicts: Array.isArray(err.details.conflicts)
            ? (err.details.conflicts as Array<Record<string, unknown>>)
            : [],
        });
      } else {
        setRollbackConflict(null);
        setRollbackError(
          err instanceof Error ? `回滚失败：${err.message}` : "回滚失败，请稍后重试"
        );
      }
    },
  });

  const triggerRollback = (auditId: string, entityId: string, force = false) => {
    const reqId = ++rollbackReqIdRef.current;
    rollbackMutation.mutate({ auditId, entityId, force, reqId });
  };

  const standaloneUploadMutation = useMutation({
    mutationFn: (file: File) => api.uploadResource(file),
    onMutate: () => {
      setUploadMsg(null);
      setUploadError(null);
    },
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
      setUploadMsg(
        res.inbox_node_id
          ? `已上传 ${res.display_name} 并生成待审草稿`
          : `已上传 ${res.display_name}${res.deduplicated ? "（命中 Vault 内容去重）" : ""}`
      );
      setTimeout(() => setUploadMsg(null), 3500);
    },
    onError: (err) => {
      setUploadError(
        err instanceof Error ? `上传失败：${err.message}` : "上传失败，请检查文件或权限"
      );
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
        <div className="flex items-center gap-2">
          <label
            className={`inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 ${
              standaloneUploadMutation.isPending
                ? "opacity-60 cursor-not-allowed"
                : "cursor-pointer"
            }`}
          >
            <Upload className="h-3.5 w-3.5" />
            {standaloneUploadMutation.isPending ? "上传中..." : "独立上传入收件箱"}
            <input
              type="file"
              className="hidden"
              disabled={standaloneUploadMutation.isPending}
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) standaloneUploadMutation.mutate(file);
                e.target.value = "";
              }}
            />
          </label>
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
      </div>

      {uploadMsg && (
        <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
          {uploadMsg}
        </div>
      )}

      {uploadError && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
          {uploadError}
        </div>
      )}

      {rollbackError && (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
          {rollbackError}
        </div>
      )}

      {rollbackConflict && (
        <Card className="p-4 border-amber-300 bg-amber-50/70 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <div className="space-y-1">
              <p className="text-xs font-semibold text-amber-900">
                回滚已安全拦截（检测到后续编辑冲突）：{rollbackConflict.message}
              </p>
              <p className="text-[11px] text-amber-800">
                目标实体：{rollbackConflict.entityId} · 审计记录：{rollbackConflict.auditId}
              </p>
              {rollbackConflict.destructiveDelete && (
                <p className="text-xs font-semibold text-rose-700">
                  警告：强制执行此操作将直接删除整个节点（{rollbackConflict.entityId}）及其后续修改内容！
                </p>
              )}
            </div>
            <div className="flex gap-1.5">
              <Button
                size="sm"
                variant="outline"
                disabled={rollbackMutation.isPending}
                onClick={() => setRollbackConflict(null)}
              >
                取消
              </Button>
              <Button
                size="sm"
                variant="danger"
                disabled={rollbackMutation.isPending}
                onClick={() =>
                  triggerRollback(rollbackConflict.auditId, rollbackConflict.entityId, true)
                }
              >
                {rollbackConflict.destructiveDelete ? "确认强制删除节点" : "强制覆盖回滚"}
              </Button>
            </div>
          </div>
          {rollbackConflict.conflicts.length > 0 && (
            <pre className="overflow-x-auto rounded bg-white p-2.5 text-[11px] text-slate-800 border border-amber-200">
              {JSON.stringify(rollbackConflict.conflicts, null, 2)}
            </pre>
          )}
        </Card>
      )}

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

                {/* Rich preview for single-step visual attachment proposals */}
                {(prop.action_type === "attach_vault_resource" ||
                  prop.action_type === "attach_resource") &&
                  (() => {
                    const info = (prop.diff_preview?.[prop.action_type] ?? {}) as Record<
                      string,
                      unknown
                    >;
                    const previewId =
                      typeof info.preview_resource_id === "string"
                        ? info.preview_resource_id
                        : null;
                    return (
                      <div className="flex flex-wrap items-center gap-3 rounded-lg border border-indigo-100 bg-indigo-50/40 p-3 text-xs">
                        {previewId && (
                          <img
                            src={`/api/v1/resources/${previewId}/stream`}
                            alt={String(info.display_name ?? "资源预览")}
                            className="h-16 w-24 rounded-md border border-slate-200 object-cover bg-white"
                          />
                        )}
                        <div className="space-y-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-semibold text-slate-900">
                              {String(info.display_name ?? info.rel_path ?? "资源挂载")}
                            </span>
                            <Badge tone="indigo">槽位：{String(info.role ?? "attachment")}</Badge>
                            {Boolean(info.auto_bind_visual) && (
                              <Badge tone="emerald">一步自动绑定</Badge>
                            )}
                            {Boolean(info.overwrite_visual) && (
                              <Badge tone="amber">覆盖现有槽位</Badge>
                            )}
                          </div>
                          {typeof info.source_url === "string" && info.source_url && (
                            <p className="text-[11px] text-slate-500 break-all">
                              来源：{info.source_url}
                            </p>
                          )}
                        </div>
                      </div>
                    );
                  })()}

                {/* Rich preview & host privilege warning for high-risk plugin proposals */}
                {(prop.action_type === "install_plugin" ||
                  prop.action_type === "toggle_plugin") &&
                  (() => {
                    const info = (prop.diff_preview?.[prop.action_type] ?? {}) as Record<
                      string,
                      unknown
                    >;
                    const warning =
                      typeof info.host_privilege_warning === "string"
                        ? info.host_privilege_warning
                        : null;
                    const perms = Array.isArray(info.permissions)
                      ? (info.permissions as string[])
                      : [];
                    return (
                      <div className="space-y-2 rounded-lg border border-amber-200 bg-amber-50/50 p-3 text-xs">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-slate-900">
                            {String(info.name ?? info.plugin_id ?? "插件操作")} (
                            {String(info.plugin_id ?? "")})
                          </span>
                          {typeof info.version === "string" && (
                            <Badge tone="slate">v{info.version}</Badge>
                          )}
                          <Badge tone="indigo">{String(info.runtime ?? "unknown")}</Badge>
                          {prop.action_type === "install_plugin" ? (
                            <Badge tone="amber">
                              {info.operation === "upgrade" ? "覆盖升级" : "全新安装"}
                            </Badge>
                          ) : (
                            <Badge tone={info.enabled ? "emerald" : "slate"}>
                              {info.enabled ? "请求启用" : "请求停用"}
                            </Badge>
                          )}
                        </div>
                        <p className="text-[11px] text-slate-600 break-all">
                          声明权限：{perms.length > 0 ? perms.join(", ") : "无"}
                          {typeof info.package_sha256 === "string" &&
                            ` · 包 SHA-256: ${info.package_sha256}`}
                          {typeof info.installed_content_sha256 === "string" &&
                            ` · 内容摘要: ${info.installed_content_sha256}`}
                        </p>
                        {warning && (
                          <div className="flex items-start gap-2 rounded-md border border-rose-300 bg-rose-50 px-2.5 py-2 text-rose-800">
                            <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5 text-rose-600" />
                            <span>{warning}</span>
                          </div>
                        )}
                      </div>
                    );
                  })()}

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
                    disabled={rollbackMutation.isPending}
                    onClick={() => triggerRollback(log.id, log.entity_id, false)}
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
