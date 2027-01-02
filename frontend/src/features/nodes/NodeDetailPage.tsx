import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  ArrowLeft,
  Download,
  ExternalLink,
  FolderOpen,
  Image as ImageIcon,
  Link2,
  Play,
  Plus,
  Save,
  Sparkles,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { api, ApiError, type FieldSchemaSpec, type LaunchTargetItem, type ResourceItem } from "@/lib/api";
import {
  getSafeExternalHttpUrl,
  isExecutableResource,
  parseExternalRef,
  resolvePlatformLaunch,
} from "@/lib/externalLinks";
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
  const [isDirty, setIsDirty] = useState(false);
  const syncedNodeIdRef = useRef<string | null>(null);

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

  // Local LibraryRoot file mount modal
  const [showMountModal, setShowMountModal] = useState(false);
  const [selectedRootId, setSelectedRootId] = useState("");
  const [browsePath, setBrowsePath] = useState("");
  const [browseOffset, setBrowseOffset] = useState(0);
  const [mountRole, setMountRole] = useState("primary");
  const [mountError, setMountError] = useState<string | null>(null);

  // Executable launch confirmation modal
  const [execConfirmTarget, setExecConfirmTarget] = useState<ResourceItem | null>(null);

  // Custom external URI launch target form
  const [newLtLabel, setNewLtLabel] = useState("");
  const [newLtUri, setNewLtUri] = useState("");

  // String list draft inputs keyed by field name
  const [listItemDrafts, setListItemDrafts] = useState<Record<string, string>>({});

  const authStatusQuery = useQuery({
    queryKey: ["auth-status"],
    queryFn: api.getAuthStatus,
  });

  const rootsQuery = useQuery({
    queryKey: ["library-roots"],
    queryFn: api.listRoots,
    enabled: showMountModal,
  });

  const browseQuery = useQuery({
    queryKey: ["browse-root", selectedRootId, browsePath, browseOffset],
    queryFn: () => api.browseRoot(selectedRootId, browsePath, 200, browseOffset),
    enabled: showMountModal && Boolean(selectedRootId),
  });

  const hostOpenAvailable = Boolean(authStatusQuery.data?.host_open_available);

  const nodeQuery = useQuery({
    queryKey: ["node", nodeId],
    queryFn: () => api.getNode(nodeId),
    enabled: Boolean(nodeId),
  });

  const schemasQuery = useQuery({
    queryKey: ["schemas"],
    queryFn: api.listSchemas,
  });

  const platformsQuery = useQuery({
    queryKey: ["platforms"],
    queryFn: api.listPlatforms,
  });

  const allNodesQuery = useQuery({
    queryKey: ["nodes-picker"],
    queryFn: () => api.listNodes({ lifecycle_state: "all", page_size: 100 }),
  });

  const node = nodeQuery.data;

  useEffect(() => {
    if (!node) return;
    const switchedNode = syncedNodeIdRef.current !== node.id;
    if (!switchedNode && isDirty) return;
    syncedNodeIdRef.current = node.id;
    setTitle(node.title);
    setSummary(node.summary);
    setMarkdownBody(node.markdown_body);
    setLifecycleState(node.lifecycle_state);
    setPropsDraft(node.properties || {});
    if (switchedNode) {
      setIsDirty(false);
      setNewLtLabel("");
      setNewLtUri("");
    }
  }, [node, isDirty]);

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
      setIsDirty(false);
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

  const linkLocalMutation = useMutation({
    mutationFn: (relPath: string) =>
      api.linkLocalFile({
        root_id: selectedRootId,
        rel_path: relPath,
        node_id: nodeId,
        role: mountRole,
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["node", nodeId] });
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
      setShowMountModal(false);
      setMountError(null);
      setErrorMsg(null);
      setStatusMsg("已从本地白名单目录挂载文件");
      setTimeout(() => setStatusMsg(null), 2500);
    },
    onError: (err) => {
      const msg = err instanceof ApiError ? err.message : "本地挂载失败";
      setMountError(msg);
      setErrorMsg(msg);
    },
  });

  const setVisualsMutation = useMutation({
    mutationFn: (body: Parameters<typeof api.setNodeVisuals>[1]) =>
      api.setNodeVisuals(nodeId, body),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["node", nodeId] });
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
      setErrorMsg(null);
      setStatusMsg("视觉资产设置已更新");
      setTimeout(() => setStatusMsg(null), 2000);
    },
    onError: (err) => setErrorMsg(err instanceof ApiError ? err.message : "更新视觉资产失败"),
  });

  const handleHostOpen = async (res: ResourceItem, revealInFolder = false) => {
    try {
      await api.hostOpenResource(res.id, revealInFolder);
      setErrorMsg(null);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "本机打开失败");
    }
  };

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

  const createLaunchTargetMutation = useMutation({
    mutationFn: (body: Parameters<typeof api.createLaunchTarget>[1]) =>
      api.createLaunchTarget(nodeId, body),
    onSuccess: (_data, vars) => {
      if (vars.target_type === "external_uri") {
        setNewLtLabel("");
        setNewLtUri("");
      }
      setErrorMsg(null);
      setStatusMsg("启动目标已更新");
      queryClient.invalidateQueries({ queryKey: ["node", nodeId] });
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
    },
    onError: (err) => setErrorMsg(err instanceof ApiError ? err.message : "设置启动目标失败"),
  });

  const setDefaultLaunchMutation = useMutation({
    mutationFn: (args: { targetId?: string | null; clear?: boolean }) =>
      api.updateNode(
        nodeId,
        args.clear
          ? { clear_default_launch_target: true }
          : { default_launch_target_id: args.targetId ?? null }
      ),
    onSuccess: () => {
      setErrorMsg(null);
      setStatusMsg("默认启动项已更新");
      queryClient.invalidateQueries({ queryKey: ["node", nodeId] });
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
    },
    onError: (err) => setErrorMsg(err instanceof ApiError ? err.message : "切换默认启动项失败"),
  });

  const deleteLaunchTargetMutation = useMutation({
    mutationFn: (targetId: string) => api.deleteLaunchTarget(nodeId, targetId),
    onSuccess: () => {
      setErrorMsg(null);
      queryClient.invalidateQueries({ queryKey: ["node", nodeId] });
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
    },
    onError: (err) => setErrorMsg(err instanceof ApiError ? err.message : "删除启动目标失败"),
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

  const updatePropsDraft = (
    updater: (prev: Record<string, unknown>) => Record<string, unknown>
  ) => {
    setIsDirty(true);
    setPropsDraft(updater);
  };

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
              updatePropsDraft((prev) => {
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
              updatePropsDraft((prev) => {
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
              updatePropsDraft((prev) => {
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
              updatePropsDraft((prev) => {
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
    if (spec.type === "boolean") {
      return (
        <label key={key} className="flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
          <input
            type="checkbox"
            checked={Boolean(val)}
            onChange={(e) => {
              const checked = e.target.checked;
              updatePropsDraft((prev) => ({ ...prev, [key]: checked }));
            }}
          />
          <span>{label}</span>
        </label>
      );
    }
    if (spec.type === "external_id") {
      const obj =
        val && typeof val === "object" ? (val as Record<string, unknown>) : {};
      const platform = typeof obj.platform === "string" ? obj.platform : "";
      const extId =
        typeof obj.id === "string" || typeof obj.id === "number" ? String(obj.id) : "";
      const extUrl = typeof obj.url === "string" ? obj.url : "";

      const updateExt = (patch: Partial<{ platform: string; id: string; url: string }>) => {
        const nextPlatform = patch.platform ?? platform;
        const nextId = patch.id ?? extId;
        const nextUrl = patch.url ?? extUrl;
        updatePropsDraft((prev) => {
          const next = { ...prev };
          if (!nextPlatform.trim() && !nextId.trim() && !nextUrl.trim()) {
            delete next[key];
          } else {
            const payload: Record<string, string> = {
              platform: nextPlatform,
              id: nextId,
            };
            if (nextUrl.trim()) payload.url = nextUrl;
            next[key] = payload;
          }
          return next;
        });
      };

      return (
        <div key={key} className="space-y-1.5 rounded-lg border border-slate-200 p-2.5 bg-slate-50/50">
          <label className="text-xs font-medium text-slate-600">{label}</label>
          <div className="grid grid-cols-2 gap-1.5">
            <Input
              className="text-xs"
              placeholder="平台 (如 steam)"
              value={platform}
              onChange={(e) => updateExt({ platform: e.target.value })}
            />
            <Input
              className="text-xs"
              placeholder="外部 ID (如 294100)"
              value={extId}
              onChange={(e) => updateExt({ id: e.target.value })}
            />
          </div>
          <Input
            className="text-xs"
            placeholder="商店/来源链接 (仅支持 http/https)"
            value={extUrl}
            onChange={(e) => updateExt({ url: e.target.value })}
          />
        </div>
      );
    }
    if (spec.type === "string_list") {
      const items = Array.isArray(val) ? val.filter((v): v is string => typeof v === "string") : [];
      const draftVal = listItemDrafts[key] ?? "";
      const addItem = () => {
        const cleaned = draftVal.trim();
        if (!cleaned) return;
        const nextList = Array.from(new Set([...items, cleaned]));
        updatePropsDraft((prev) => ({ ...prev, [key]: nextList }));
        setListItemDrafts((prev) => ({ ...prev, [key]: "" }));
      };
      return (
        <div key={key} className="space-y-1.5">
          <label className="text-xs font-medium text-slate-600">{label}</label>
          <div className="flex flex-wrap gap-1">
            {items.map((item) => (
              <span
                key={item}
                className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-700"
              >
                {item}
                <button
                  type="button"
                  onClick={() => {
                    const nextList = items.filter((x) => x !== item);
                    updatePropsDraft((prev) => {
                      const next = { ...prev };
                      if (nextList.length === 0) delete next[key];
                      else next[key] = nextList;
                      return next;
                    });
                  }}
                  className="text-slate-400 hover:text-rose-600 cursor-pointer"
                  aria-label={`移除 ${item}`}
                >
                  <X className="h-3 w-3" />
                </button>
              </span>
            ))}
          </div>
          <div className="flex gap-1.5">
            <Input
              className="text-xs"
              placeholder={`添加${label}条目...`}
              value={draftVal}
              onChange={(e) =>
                setListItemDrafts((prev) => ({ ...prev, [key]: e.target.value }))
              }
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  addItem();
                }
              }}
            />
            <Button type="button" size="sm" variant="outline" onClick={addItem}>
              <Plus className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      );
    }
    return null;
  };

  const handleSetResourceAsDefaultLauncher = (res: ResourceItem) => {
    const existing = (node?.launch_targets ?? []).find(
      (lt) => lt.target_type === "linked_executable" && lt.resource_id === res.id && lt.id
    );
    if (existing?.id) {
      setDefaultLaunchMutation.mutate({ targetId: existing.id });
    } else {
      createLaunchTargetMutation.mutate({
        target_type: "linked_executable",
        label: res.display_name,
        resource_id: res.id,
        set_as_default: true,
      });
    }
  };

  const extRef = parseExternalRef(propsDraft);
  const platforms = platformsQuery.data?.items ?? [];
  const effectiveDefaultLaunch: LaunchTargetItem | null | undefined = node.default_launch_target;
  const fallbackPlatformLaunch =
    effectiveDefaultLaunch === undefined ? resolvePlatformLaunch(extRef, platforms) : null;
  const safeStoreUrl = getSafeExternalHttpUrl(extRef, platforms);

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
          <Card className="overflow-hidden">
            {(node.cover_resource_id || node.cover_portrait_resource_id) && (
              <div className="relative h-44 w-full bg-slate-100 border-b border-slate-100 overflow-hidden">
                <img
                  src={`/api/v1/resources/${node.cover_resource_id ?? node.cover_portrait_resource_id}/stream`}
                  alt={`${node.title} 封面`}
                  className="h-full w-full object-cover object-center"
                />
                <div className="absolute bottom-2 right-2 flex gap-1.5">
                  {node.cover_resource_id && <Badge tone="indigo">横版封面</Badge>}
                  {node.cover_portrait_resource_id && <Badge tone="emerald">竖版封面</Badge>}
                </div>
              </div>
            )}
            <div className="p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone="indigo">{node.type_key}</Badge>
                  <select
                    className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-xs"
                    value={lifecycleState}
                    onChange={(e) => {
                      setIsDirty(true);
                      setLifecycleState(e.target.value as "active" | "inbox" | "archived");
                    }}
                  >
                    <option value="active">active（正式库）</option>
                    <option value="inbox">inbox（暂存收件箱）</option>
                    <option value="archived">archived（已归档）</option>
                  </select>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {effectiveDefaultLaunch ? (
                    !effectiveDefaultLaunch.available ? (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled
                        title={effectiveDefaultLaunch.unavailable_reason ?? "当前默认启动项不可用"}
                      >
                        <Play className="h-3.5 w-3.5" /> {effectiveDefaultLaunch.label}（不可用）
                      </Button>
                    ) : effectiveDefaultLaunch.target_type === "external_uri" &&
                      effectiveDefaultLaunch.uri ? (
                      <a
                        href={effectiveDefaultLaunch.uri}
                        title={effectiveDefaultLaunch.label}
                        className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-700"
                      >
                        <Play className="h-3.5 w-3.5" /> {effectiveDefaultLaunch.label}
                      </a>
                    ) : effectiveDefaultLaunch.target_type === "linked_executable" &&
                      effectiveDefaultLaunch.resource_id ? (
                      <Button
                        size="sm"
                        disabled={!hostOpenAvailable}
                        title={
                          hostOpenAvailable
                            ? `启动: ${effectiveDefaultLaunch.label}`
                            : "仅限宿主机本机启动"
                        }
                        onClick={() => {
                          const targetRes = node.resources.find(
                            (r) => r.id === effectiveDefaultLaunch.resource_id
                          );
                          if (targetRes) setExecConfirmTarget(targetRes);
                        }}
                      >
                        <Play className="h-3.5 w-3.5" /> 启动: {effectiveDefaultLaunch.label}
                      </Button>
                    ) : null
                  ) : fallbackPlatformLaunch ? (
                    <a
                      href={fallbackPlatformLaunch.uri}
                      title={fallbackPlatformLaunch.label}
                      className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-700"
                    >
                      <Play className="h-3.5 w-3.5" /> {fallbackPlatformLaunch.label}
                    </a>
                  ) : null}
                  {safeStoreUrl && (
                    <a
                      href={safeStoreUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
                    >
                      <ExternalLink className="h-3.5 w-3.5" /> 外部页面
                    </a>
                  )}
                </div>
              </div>

              <div className="flex items-center gap-3">
                {node.icon_resource_id && (
                  <img
                    src={`/api/v1/resources/${node.icon_resource_id}/stream`}
                    alt={`${node.title} 图标`}
                    className="h-10 w-10 shrink-0 rounded-lg border border-slate-200 bg-white object-contain p-0.5 shadow-xs"
                  />
                )}
                <Input
                  className="text-lg font-bold"
                  value={title}
                  onChange={(e) => {
                    setIsDirty(true);
                    setTitle(e.target.value);
                  }}
                />
              </div>
              <Input
                placeholder="节点简介"
                value={summary}
                onChange={(e) => {
                  setIsDirty(true);
                  setSummary(e.target.value);
                }}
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
                  onChange={(e) => {
                    setIsDirty(true);
                    setMarkdownBody(e.target.value);
                  }}
                  placeholder="支持 Markdown 与 [[目标节点标题|关系]] 语法..."
                />
              )}
            </div>
            </div>
          </Card>

          {/* Media & Attachments */}
          <Card className="p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-slate-900">
                挂载资源与在线流式预览 ({node.resources.length})
              </h2>
              <div className="flex items-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    setBrowsePath("");
                    setBrowseOffset(0);
                    setMountError(null);
                    setShowMountModal(true);
                  }}
                >
                  <FolderOpen className="h-3.5 w-3.5" /> 从本地库挂载
                </Button>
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
            </div>

            {node.resources.length === 0 ? (
              <p className="text-xs text-slate-500">
                暂无挂载文件。可以直接上传到托管 Vault，或点击「从本地库挂载」选择白名单目录内的本地文件。
              </p>
            ) : (
              <div className="space-y-3">
                {node.resources.map((res) => {
                  const streamUrl = `/api/v1/resources/${res.id}/stream`;
                  const isImg = res.mime_type.startsWith("image/");
                  const isExe = isExecutableResource(res);
                  const isLandscapeCover = node.cover_resource_id === res.id;
                  const isPortraitCover = node.cover_portrait_resource_id === res.id;
                  const isNodeIcon = node.icon_resource_id === res.id;
                  const canDirectHostOpen =
                    hostOpenAvailable && !(res.storage_mode === "managed" && isExe);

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
                            {res.role && <Badge tone="slate">{res.role}</Badge>}
                          </div>
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          {isImg && (
                            <>
                              <Button
                                size="sm"
                                variant={isLandscapeCover ? "primary" : "outline"}
                                disabled={setVisualsMutation.isPending}
                                onClick={() =>
                                  setVisualsMutation.mutate(
                                    isLandscapeCover
                                      ? { clear_cover: true }
                                      : { cover_resource_id: res.id }
                                  )
                                }
                              >
                                <ImageIcon className="h-3 w-3" />
                                {isLandscapeCover ? "已设横版封面" : "设为横版封面"}
                              </Button>
                              <Button
                                size="sm"
                                variant={isPortraitCover ? "primary" : "outline"}
                                disabled={setVisualsMutation.isPending}
                                onClick={() =>
                                  setVisualsMutation.mutate(
                                    isPortraitCover
                                      ? { clear_cover_portrait: true }
                                      : { cover_portrait_resource_id: res.id }
                                  )
                                }
                              >
                                <ImageIcon className="h-3 w-3" />
                                {isPortraitCover ? "已设竖版封面" : "设为竖版封面"}
                              </Button>
                              <Button
                                size="sm"
                                variant={isNodeIcon ? "primary" : "outline"}
                                disabled={setVisualsMutation.isPending}
                                onClick={() =>
                                  setVisualsMutation.mutate(
                                    isNodeIcon
                                      ? { clear_icon: true }
                                      : { icon_resource_id: res.id }
                                  )
                                }
                              >
                                <Sparkles className="h-3 w-3" />
                                {isNodeIcon ? "已设图标" : "设为图标"}
                              </Button>
                            </>
                          )}
                          <a
                            href={`${streamUrl}?download=1`}
                            className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-2 py-1 text-xs text-slate-700 hover:bg-slate-50"
                          >
                            <Download className="h-3 w-3" /> 下载
                          </a>
                          {res.storage_mode === "linked" && isExe && (
                            <Button
                              size="sm"
                              variant={
                                effectiveDefaultLaunch?.target_type === "linked_executable" &&
                                effectiveDefaultLaunch.resource_id === res.id
                                  ? "primary"
                                  : "outline"
                              }
                              disabled={
                                createLaunchTargetMutation.isPending ||
                                setDefaultLaunchMutation.isPending
                              }
                              onClick={() => handleSetResourceAsDefaultLauncher(res)}
                            >
                              <Play className="h-3 w-3" />
                              {effectiveDefaultLaunch?.target_type === "linked_executable" &&
                              effectiveDefaultLaunch.resource_id === res.id
                                ? "默认启动"
                                : "设为默认启动"}
                            </Button>
                          )}
                          {hostOpenAvailable &&
                            (canDirectHostOpen ? (
                              <Button
                                size="sm"
                                variant={isExe ? "primary" : "outline"}
                                onClick={() => {
                                  if (isExe) setExecConfirmTarget(res);
                                  else void handleHostOpen(res, false);
                                }}
                                title="仅宿主机本机访问可用"
                              >
                                {isExe ? (
                                  <>
                                    <Play className="h-3 w-3" /> 本机启动
                                  </>
                                ) : (
                                  <>
                                    <ExternalLink className="h-3 w-3" /> 本机打开
                                  </>
                                )}
                              </Button>
                            ) : (
                              <Button
                                size="sm"
                                variant="outline"
                                onClick={() => void handleHostOpen(res, true)}
                                title="托管可执行文件禁止直接运行，仅支持在文件夹中定位"
                              >
                                <FolderOpen className="h-3 w-3" /> 定位文件夹
                              </Button>
                            ))}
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

        {/* Side Column: Launch Targets, Tag Ratings, Dynamic Properties, Bidirectional Links */}
        <div className="space-y-4">
          <Card className="p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-slate-900">默认启动项与启动目标</h2>
              {node.default_launch_target_id && (
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={setDefaultLaunchMutation.isPending}
                  onClick={() => setDefaultLaunchMutation.mutate({ clear: true })}
                >
                  恢复默认回退
                </Button>
              )}
            </div>
            {(node.launch_targets ?? []).length === 0 ? (
              <p className="text-xs text-slate-500">
                暂未配置自定义启动项。在左侧为本地 `.exe` / 第三方启动器点击「设为默认启动」，或下方添加协议/网页入口。
              </p>
            ) : (
              <div className="space-y-2">
                {(node.launch_targets ?? []).map((lt) => (
                  <div
                    key={lt.id ?? lt.label}
                    className="rounded-lg border border-slate-200 p-2.5 text-xs space-y-1 bg-slate-50/50"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                        <span className="font-medium text-slate-900 truncate">{lt.label}</span>
                        {lt.is_default && <Badge tone="indigo">默认</Badge>}
                        {!lt.available && <Badge tone="rose">不可用</Badge>}
                      </div>
                      <div className="flex items-center gap-1 shrink-0">
                        {lt.id && !lt.is_default && (
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={setDefaultLaunchMutation.isPending}
                            onClick={() => setDefaultLaunchMutation.mutate({ targetId: lt.id })}
                          >
                            设为默认
                          </Button>
                        )}
                        {lt.id && (
                          <Button
                            size="sm"
                            variant="ghost"
                            className="text-rose-600"
                            disabled={deleteLaunchTargetMutation.isPending}
                            onClick={() => deleteLaunchTargetMutation.mutate(lt.id!)}
                          >
                            <Trash2 className="h-3 w-3" />
                          </Button>
                        )}
                      </div>
                    </div>
                    <p className="text-[11px] text-slate-500 break-all">
                      {lt.target_type === "linked_executable"
                        ? lt.normalized_rel_path ?? lt.display_name
                        : lt.uri}
                    </p>
                    {!lt.available && lt.unavailable_reason && (
                      <p className="text-[11px] text-rose-600">{lt.unavailable_reason}</p>
                    )}
                  </div>
                ))}
              </div>
            )}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (!newLtLabel.trim() || !newLtUri.trim()) return;
                createLaunchTargetMutation.mutate({
                  target_type: "external_uri",
                  label: newLtLabel.trim(),
                  uri: newLtUri.trim(),
                  set_as_default: true,
                });
              }}
              className="space-y-1.5 border-t border-slate-100 pt-2.5"
            >
              <Input
                className="text-xs"
                placeholder="自定义入口名称，如：官网 / 平台启动"
                value={newLtLabel}
                onChange={(e) => setNewLtLabel(e.target.value)}
              />
              <div className="flex gap-1.5">
                <Input
                  className="text-xs"
                  placeholder="https://... 或已启用平台协议 URI"
                  value={newLtUri}
                  onChange={(e) => setNewLtUri(e.target.value)}
                />
                <Button
                  type="submit"
                  size="sm"
                  variant="outline"
                  disabled={createLaunchTargetMutation.isPending}
                >
                  添加
                </Button>
              </div>
            </form>
          </Card>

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

      {/* Local LibraryRoot Mount Modal */}
      {showMountModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
          <Card className="w-full max-w-xl p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-semibold text-slate-900">从本地白名单目录挂载文件</h3>
              <button
                type="button"
                onClick={() => setShowMountModal(false)}
                className="text-slate-400 hover:text-slate-700 cursor-pointer"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            {mountError && (
              <div className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700">
                {mountError}
              </div>
            )}
            {rootsQuery.isError && (
              <div className="flex items-center justify-between rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700">
                <span>
                  加载白名单目录失败：
                  {rootsQuery.error instanceof ApiError ? rootsQuery.error.message : "请重试"}
                </span>
                <Button size="sm" variant="outline" onClick={() => void rootsQuery.refetch()}>
                  重试
                </Button>
              </div>
            )}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <select
                className="rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs"
                value={selectedRootId}
                onChange={(e) => {
                  setSelectedRootId(e.target.value);
                  setBrowsePath("");
                  setBrowseOffset(0);
                  setMountError(null);
                }}
              >
                <option value="">选择已配置的 Library Root...</option>
                {(rootsQuery.data?.items ?? [])
                  .filter((r) => r.enabled)
                  .map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name} {r.online ? "" : "(离线)"}
                    </option>
                  ))}
              </select>
              <select
                className="rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs"
                value={mountRole}
                onChange={(e) => setMountRole(e.target.value)}
              >
                <option value="primary">角色：主文件 / 可执行程序 (primary)</option>
                <option value="attachment">角色：附件 (attachment)</option>
                <option value="cover_landscape">角色：横版封面 (cover_landscape)</option>
                <option value="cover_portrait">角色：竖版封面 (cover_portrait)</option>
                <option value="icon">角色：独立图标 (icon)</option>
              </select>
            </div>

            {selectedRootId && (
              <div className="space-y-2">
                <div className="flex items-center justify-between text-xs text-slate-500">
                  <span className="truncate">当前路径：/{browsePath}</span>
                  {browsePath && (
                    <button
                      type="button"
                      onClick={() => {
                        const parts = browsePath.split("/").filter(Boolean);
                        parts.pop();
                        setBrowsePath(parts.join("/"));
                        setBrowseOffset(0);
                      }}
                      className="text-indigo-600 hover:underline cursor-pointer"
                    >
                      返回上级
                    </button>
                  )}
                </div>
                <div className="max-h-72 overflow-y-auto rounded-lg border border-slate-200 divide-y divide-slate-100">
                  {browseQuery.isLoading ? (
                    <div className="p-4 text-xs text-slate-500 text-center">加载目录中...</div>
                  ) : browseQuery.isError ? (
                    <div className="p-4 text-xs text-rose-700 text-center space-y-2">
                      <p>
                        读取目录失败：
                        {browseQuery.error instanceof ApiError
                          ? browseQuery.error.message
                          : "目录不可访问或已离线"}
                      </p>
                      <Button size="sm" variant="outline" onClick={() => void browseQuery.refetch()}>
                        重试
                      </Button>
                    </div>
                  ) : (browseQuery.data?.entries ?? []).length === 0 ? (
                    <div className="p-4 text-xs text-slate-400 text-center">空目录</div>
                  ) : (
                    (browseQuery.data?.entries ?? []).map((entry) => (
                      <div
                        key={entry.rel_path}
                        className="flex items-center justify-between gap-2 px-3 py-2 text-xs hover:bg-slate-50"
                      >
                        <button
                          type="button"
                          onClick={() => {
                            if (entry.is_dir) {
                              setBrowsePath(entry.rel_path);
                              setBrowseOffset(0);
                            }
                          }}
                          className={`truncate text-left ${
                            entry.is_dir
                              ? "font-medium text-indigo-700 hover:underline cursor-pointer"
                              : "text-slate-700"
                          }`}
                        >
                          {entry.is_dir ? `📁 ${entry.name}` : `📄 ${entry.name}`}
                        </button>
                        {!entry.is_dir && (
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={linkLocalMutation.isPending}
                            onClick={() => linkLocalMutation.mutate(entry.rel_path)}
                          >
                            挂载
                          </Button>
                        )}
                      </div>
                    ))
                  )}
                </div>
                {browseQuery.data && (browseQuery.data.truncated || browseOffset > 0) && (
                  <div className="flex items-center justify-between text-xs text-slate-500 pt-1">
                    <span>
                      显示 {browseOffset + 1}–{browseOffset + browseQuery.data.entries.length} / 共{" "}
                      {browseQuery.data.total_entries} 项
                    </span>
                    <div className="flex gap-1.5">
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={browseOffset <= 0}
                        onClick={() => setBrowseOffset((prev) => Math.max(0, prev - 200))}
                      >
                        上一页
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={!browseQuery.data.truncated || browseQuery.data.next_offset == null}
                        onClick={() => {
                          if (browseQuery.data?.next_offset != null) {
                            setBrowseOffset(browseQuery.data.next_offset);
                          }
                        }}
                      >
                        下一页
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            )}
          </Card>
        </div>
      )}

      {/* Executable Host Launch Confirmation Dialog */}
      {execConfirmTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
          <Card className="w-full max-w-md p-5 space-y-4">
            <h3 className="text-base font-semibold text-slate-900">确认本机启动可执行文件</h3>
            <div className="space-y-1 rounded-lg border border-amber-200 bg-amber-50/70 p-3 text-xs text-amber-900">
              <p>
                文件名：<strong>{execConfirmTarget.display_name}</strong>
              </p>
              <p className="break-all">
                相对路径：<code>{execConfirmTarget.normalized_rel_path}</code>
              </p>
              <p className="pt-1 text-amber-800">
                仅在你确认该本地白名单文件可信时执行。此操作仅在宿主机本机回环访问下生效。
              </p>
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="outline" size="sm" onClick={() => setExecConfirmTarget(null)}>
                取消
              </Button>
              <Button
                size="sm"
                onClick={() => {
                  const target = execConfirmTarget;
                  setExecConfirmTarget(null);
                  void handleHostOpen(target, false);
                }}
              >
                <Play className="h-3.5 w-3.5" /> 确认启动
              </Button>
            </div>
          </Card>
        </div>
      )}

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
