import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  ArrowLeft,
  Download,
  ExternalLink,
  Link2,
  Save,
  Trash2,
  Upload,
} from "lucide-react";
import { api, ApiError, type FieldSchemaSpec, type ResourceItem } from "@/lib/api";
import { formatBytes } from "@/lib/utils";
import { Badge, Button, Card, Input, Textarea } from "@/components/ui/primitives";
import { TagRatingPanel } from "@/features/nodes/TagRatingPanel";

export function NodeDetailPage() {
  const { nodeId = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [title, setTitle] = useState("");
  const [summary, setSummary] = useState("");
  const [markdownBody, setMarkdownBody] = useState("");
  const [lifecycleState, setLifecycleState] = useState<"active" | "inbox" | "archived">("active");
  const [propsDraft, setPropsDraft] = useState<Record<string, unknown>>({});
  const [previewMode, setPreviewMode] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Manual link creation
  const [targetNodeId, setTargetNodeId] = useState("");
  const [relationType, setRelationType] = useState("related");

  // Delete resource confirmation modal
  const [deleteTarget, setDeleteTarget] = useState<{
    resource: ResourceItem;
    sharedCount: number;
    referencing: Array<{ id: string; title: string }>;
  } | null>(null);
  const [deletePhysical, setDeletePhysical] = useState(false);

  const nodeQuery = useQuery({
    queryKey: ["node", nodeId],
    queryFn: () => api.getNode(nodeId),
    enabled: Boolean(nodeId),
  });

  const schemasQuery = useQuery({
    queryKey: ["schemas"],
    queryFn: api.listSchemas,
  });

  const allNodesQuery = useQuery({
    queryKey: ["nodes-picker"],
    queryFn: () => api.listNodes({ lifecycle_state: "all", page_size: 100 }),
  });

  const node = nodeQuery.data;

  useEffect(() => {
    if (!node) return;
    setTitle(node.title);
    setSummary(node.summary);
    setMarkdownBody(node.markdown_body);
    setLifecycleState(node.lifecycle_state);
    setPropsDraft(node.properties || {});
  }, [node]);

  const currentSchema = (schemasQuery.data?.items ?? []).find(
    (s) => s.type_key === node?.type_key
  );

  const saveMutation = useMutation({
    mutationFn: () =>
      api.updateNode(nodeId, {
        title: title.trim(),
        summary,
        markdown_body: markdownBody,
        lifecycle_state: lifecycleState,
        properties: propsDraft,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["node", nodeId] });
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
      setErrorMsg(null);
      setStatusMsg("已保存并同步双链与全文索引");
      setTimeout(() => setStatusMsg(null), 2500);
    },
    onError: (err) => {
      setErrorMsg(err instanceof ApiError ? err.message : "保存失败");
    },
  });

  const uploadMutation = useMutation({
    mutationFn: (file: File) => api.uploadResource(file, nodeId, "primary"),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["node", nodeId] });
      setStatusMsg("文件已上传至 Vault 并完成哈希去重");
      setTimeout(() => setStatusMsg(null), 2500);
    },
    onError: (err) => setErrorMsg(err instanceof ApiError ? err.message : "上传失败"),
  });

  const linkMutation = useMutation({
    mutationFn: () =>
      api.createLink({
        source_node_id: nodeId,
        target_node_id: targetNodeId,
        relation_type: relationType.trim() || "related",
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["node", nodeId] });
      setTargetNodeId("");
    },
  });

  const deleteNodeMutation = useMutation({
    mutationFn: () => api.deleteNode(nodeId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
      navigate("/");
    },
  });

  const openDeletePreview = async (res: ResourceItem) => {
    const preview = await api.previewDeleteResource(res.id);
    setDeletePhysical(false);
    setDeleteTarget({
      resource: res,
      sharedCount: preview.shared_node_count,
      referencing: preview.referencing_nodes,
    });
  };

  const confirmDeleteResource = async () => {
    if (!deleteTarget) return;
    await api.deleteResource(deleteTarget.resource.id, {
      delete_physical_file: deletePhysical,
      confirmed: true,
      acknowledge_shared: deleteTarget.sharedCount > 1,
    });
    setDeleteTarget(null);
    queryClient.invalidateQueries({ queryKey: ["node", nodeId] });
  };

  if (nodeQuery.isLoading) {
    return <Card className="p-8 text-center text-sm text-slate-500">加载节点详情中...</Card>;
  }
  if (!node) {
    return <Card className="p-8 text-center text-sm text-rose-600">未找到该节点</Card>;
  }

  const renderFieldInput = (key: string, spec: FieldSchemaSpec) => {
    const val = propsDraft[key];
    const label = spec.label || key;
    if (spec.type === "enum") {
      return (
        <div key={key} className="space-y-1">
          <label className="text-xs font-medium text-slate-600">{label}</label>
          <select
            className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm"
            value={typeof val === "string" ? val : ""}
            onChange={(e) => {
              const v = e.target.value;
              setPropsDraft((prev) => {
                const next = { ...prev };
                if (!v) delete next[key];
                else next[key] = v;
                return next;
              });
            }}
          >
            <option value="">（未设置）</option>
            {(spec.options ?? []).map((opt) => (
              <option key={opt} value={opt}>
                {opt}
              </option>
            ))}
          </select>
        </div>
      );
    }
    if (spec.type === "rating" || spec.type === "number") {
      return (
        <div key={key} className="space-y-1">
          <label className="text-xs font-medium text-slate-600">
            {label}
            {spec.type === "rating" ? ` (${spec.min ?? 1}~${spec.max ?? 10})` : ""}
          </label>
          <Input
            type="number"
            step={spec.type === "rating" ? "0.5" : "any"}
            min={spec.min}
            max={spec.max}
            value={val !== undefined && val !== null ? String(val) : ""}
            onChange={(e) => {
              const raw = e.target.value;
              setPropsDraft((prev) => {
                const next = { ...prev };
                if (!raw) delete next[key];
                else next[key] = Number(raw);
                return next;
              });
            }}
          />
        </div>
      );
    }
    if (spec.type === "date") {
      return (
        <div key={key} className="space-y-1">
          <label className="text-xs font-medium text-slate-600">{label}</label>
          <Input
            type="date"
            value={typeof val === "string" ? val.slice(0, 10) : ""}
            onChange={(e) => {
              const v = e.target.value;
              setPropsDraft((prev) => {
                const next = { ...prev };
                if (!v) delete next[key];
                else next[key] = v;
                return next;
              });
            }}
          />
        </div>
      );
    }
    if (spec.type === "text") {
      return (
        <div key={key} className="space-y-1">
          <label className="text-xs font-medium text-slate-600">{label}</label>
          <Input
            value={typeof val === "string" ? val : ""}
            onChange={(e) => {
              const v = e.target.value;
              setPropsDraft((prev) => {
                const next = { ...prev };
                if (!v) delete next[key];
                else next[key] = v;
                return next;
              });
            }}
          />
        </div>
      );
    }
    return null;
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link
          to="/"
          className="inline-flex items-center gap-1.5 text-sm text-slate-600 hover:text-slate-900"
        >
          <ArrowLeft className="h-4 w-4" /> 返回节点库
        </Link>
        <div className="flex items-center gap-2">
          <Button
            variant="danger"
            size="sm"
            onClick={() => {
              if (window.confirm("确认删除此节点（不删除磁盘文件）？")) {
                deleteNodeMutation.mutate();
              }
            }}
          >
            <Trash2 className="h-3.5 w-3.5" /> 删除节点
          </Button>
          <Button size="sm" onClick={() => saveMutation.mutate()} disabled={saveMutation.isPending}>
            <Save className="h-3.5 w-3.5" />
            {saveMutation.isPending ? "保存中..." : "保存更改"}
          </Button>
        </div>
      </div>

      {statusMsg && (
        <div className="rounded-lg bg-emerald-50 border border-emerald-200 px-3 py-2 text-xs text-emerald-700">
          {statusMsg}
        </div>
      )}
      {errorMsg && (
        <div className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700">
          {errorMsg}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        {/* Main Column: Title, Markdown, Media */}
        <div className="lg:col-span-2 space-y-4">
          <Card className="p-5 space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone="indigo">{node.type_key}</Badge>
              <select
                className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-xs"
                value={lifecycleState}
                onChange={(e) =>
                  setLifecycleState(e.target.value as "active" | "inbox" | "archived")
                }
              >
                <option value="active">active（正式库）</option>
                <option value="inbox">inbox（暂存收件箱）</option>
                <option value="archived">archived（已归档）</option>
              </select>
            </div>
            <Input
              className="text-lg font-bold"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
            <Input
              placeholder="节点简介"
              value={summary}
              onChange={(e) => setSummary(e.target.value)}
            />

            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-slate-600">
                  Markdown 正文（支持 [[目标节点]] 双链自动同步）
                </span>
                <div className="flex gap-1">
                  <Button
                    type="button"
                    size="sm"
                    variant={!previewMode ? "primary" : "ghost"}
                    onClick={() => setPreviewMode(false)}
                  >
                    编辑
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant={previewMode ? "primary" : "ghost"}
                    onClick={() => setPreviewMode(true)}
                  >
                    预览
                  </Button>
                </div>
              </div>
              {previewMode ? (
                <div className="prose prose-sm max-w-none rounded-lg border border-slate-200 bg-slate-50/50 p-4 min-h-40">
                  <ReactMarkdown remarkPlugins={[remarkGfm]}>
                    {markdownBody || "*暂无正文*"}
                  </ReactMarkdown>
                </div>
              ) : (
                <Textarea
                  rows={10}
                  value={markdownBody}
                  onChange={(e) => setMarkdownBody(e.target.value)}
                  placeholder="支持 Markdown 与 [[目标节点标题|关系]] 语法..."
                />
              )}
            </div>
          </Card>

          {/* Media & Attachments */}
          <Card className="p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-900">
                挂载资源与在线流式预览 ({node.resources.length})
              </h2>
              <label className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-700 cursor-pointer">
                <Upload className="h-3.5 w-3.5" />
                {uploadMutation.isPending ? "上传中..." : "网页上传到 Vault"}
                <input
                  type="file"
                  className="hidden"
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    if (file) uploadMutation.mutate(file);
                    e.target.value = "";
                  }}
                />
              </label>
            </div>

            {node.resources.length === 0 ? (
              <p className="text-xs text-slate-500">
                暂无挂载文件。可以直接上传到托管 Vault，或在设置页扫描本地 Library Root 挂载。
              </p>
            ) : (
              <div className="space-y-3">
                {node.resources.map((res) => {
                  const streamUrl = `/api/v1/resources/${res.id}/stream`;
                  return (
                    <div
                      key={res.id}
                      className="rounded-lg border border-slate-200 p-3 space-y-2.5 bg-slate-50/40"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="space-y-0.5">
                          <div className="text-sm font-medium text-slate-900">
                            {res.display_name}
                          </div>
                          <div className="flex flex-wrap gap-1.5 text-[11px] text-slate-500">
                            <Badge tone={res.storage_mode === "managed" ? "indigo" : "emerald"}>
                              {res.storage_mode}
                            </Badge>
                            <span>{res.mime_type}</span>
                            <span>{formatBytes(res.size_bytes)}</span>
                          </div>
                        </div>
                        <div className="flex items-center gap-1.5">
                          <a
                            href={`${streamUrl}?download=1`}
                            className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2 py-1 text-xs text-slate-700 hover:bg-slate-50"
                          >
                            <Download className="h-3 w-3" /> 下载
                          </a>
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => api.hostOpenResource(res.id).catch(() => {})}
                            title="仅宿主机本机访问可用"
                          >
                            <ExternalLink className="h-3 w-3" /> 本机打开
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            className="text-rose-600"
                            onClick={() => openDeletePreview(res)}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </Button>
                        </div>
                      </div>

                      {/* Inline Stream Previews */}
                      {res.mime_type.startsWith("image/") && (
                        <img
                          src={res.has_thumbnail ? `/api/v1/resources/${res.id}/thumbnail` : streamUrl}
                          alt={res.display_name}
                          className="max-h-72 rounded-lg border border-slate-200 object-contain bg-white"
                        />
                      )}
                      {res.mime_type.startsWith("audio/") && (
                        <audio controls className="w-full" src={streamUrl} />
                      )}
                      {res.mime_type.startsWith("video/") && (
                        <video controls className="w-full max-h-80 rounded-lg bg-black" src={streamUrl} />
                      )}
                      {res.mime_type === "application/pdf" && (
                        <iframe
                          title={res.display_name}
                          src={streamUrl}
                          className="h-80 w-full rounded-lg border border-slate-200 bg-white"
                        />
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </Card>
        </div>

        {/* Side Column: Tag Ratings, Dynamic Properties, Bidirectional Links */}
        <div className="space-y-4">
          <TagRatingPanel
            nodeId={node.id}
            tags={node.tags}
            averageRating={node.average_tag_rating}
            ratedCount={node.rated_tag_count}
          />

          <Card className="p-4 space-y-3">
            <h2 className="text-sm font-semibold text-slate-900">
              动态结构化属性 ({currentSchema?.display_name ?? node.type_key})
            </h2>
            {currentSchema ? (
              <div className="space-y-3">
                {Object.entries(currentSchema.fields_schema).map(([k, spec]) =>
                  renderFieldInput(k, spec)
                )}
              </div>
            ) : (
              <p className="text-xs text-slate-500">无已定义属性字段</p>
            )}
          </Card>

          <Card className="p-4 space-y-3">
            <h2 className="text-sm font-semibold text-slate-900 inline-flex items-center gap-1.5">
              <Link2 className="h-4 w-4 text-indigo-600" /> 双向链接
            </h2>

            <div className="space-y-1.5">
              <p className="text-xs font-medium text-slate-500">
                出链 ({node.outgoing_links.length})
              </p>
              {node.outgoing_links.length === 0 ? (
                <p className="text-xs text-slate-400">暂无出链</p>
              ) : (
                node.outgoing_links.map((lk) => (
                  <div
                    key={lk.id}
                    className="flex items-center justify-between gap-2 rounded-lg bg-slate-50 px-2.5 py-1.5 text-xs"
                  >
                    <Link
                      to={`/nodes/${lk.target_node_id}`}
                      className="text-indigo-600 hover:underline truncate"
                    >
                      → {lk.target_title}
                    </Link>
                    <Badge tone="slate">{lk.relation_type}</Badge>
                  </div>
                ))
              )}
            </div>

            <div className="space-y-1.5 pt-2 border-t border-slate-100">
              <p className="text-xs font-medium text-slate-500">
                反向链接 ({node.incoming_links.length})
              </p>
              {node.incoming_links.length === 0 ? (
                <p className="text-xs text-slate-400">暂无反链</p>
              ) : (
                node.incoming_links.map((lk) => (
                  <div
                    key={lk.id}
                    className="flex items-center justify-between gap-2 rounded-lg bg-indigo-50/50 px-2.5 py-1.5 text-xs"
                  >
                    <Link
                      to={`/nodes/${lk.source_node_id}`}
                      className="text-indigo-700 hover:underline truncate"
                    >
                      ← {lk.source_title}
                    </Link>
                    <Badge tone="indigo">{lk.relation_type}</Badge>
                  </div>
                ))
              )}
            </div>

            <div className="space-y-2 pt-2 border-t border-slate-100">
              <p className="text-xs font-medium text-slate-600">添加显式双链</p>
              <select
                className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                value={targetNodeId}
                onChange={(e) => setTargetNodeId(e.target.value)}
              >
                <option value="">选择目标节点...</option>
                {(allNodesQuery.data?.items ?? [])
                  .filter((n) => n.id !== nodeId)
                  .map((n) => (
                    <option key={n.id} value={n.id}>
                      {n.title} ({n.type_key})
                    </option>
                  ))}
              </select>
              <div className="flex gap-2">
                <Input
                  className="text-xs"
                  placeholder="关系类型，如 ost_of / review_of"
                  value={relationType}
                  onChange={(e) => setRelationType(e.target.value)}
                />
                <Button
                  size="sm"
                  disabled={!targetNodeId || linkMutation.isPending}
                  onClick={() => linkMutation.mutate()}
                >
                  添加
                </Button>
              </div>
            </div>
          </Card>
        </div>
      </div>

      {/* Safe Resource Delete Confirmation Dialog */}
      {deleteTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
          <Card className="w-full max-w-md p-5 space-y-4">
            <h3 className="text-base font-semibold text-slate-900">安全删除确认</h3>
            <p className="text-xs text-slate-600">
              目标资源：<strong>{deleteTarget.resource.display_name}</strong>（被{" "}
              {deleteTarget.sharedCount} 个节点引用）
            </p>
            <label className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50/60 p-3 text-xs text-rose-800 cursor-pointer">
              <input
                type="checkbox"
                checked={deletePhysical}
                onChange={(e) => setDeletePhysical(e.target.checked)}
                className="mt-0.5"
              />
              <span>同时将物理文件移入安全回收站（取消勾选则仅移除索引，保留原文件）</span>
            </label>
            <div className="flex justify-end gap-2">
              <Button variant="outline" size="sm" onClick={() => setDeleteTarget(null)}>
                取消
              </Button>
              <Button variant="danger" size="sm" onClick={confirmDeleteResource}>
                确认执行
              </Button>
            </div>
          </Card>
        </div>
      )}
    </div>
  );
}
