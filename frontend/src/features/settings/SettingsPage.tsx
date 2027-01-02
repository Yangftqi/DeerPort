import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Bot,
  Download,
  FolderOpen,
  KeyRound,
  PackagePlus,
  Play,
  Puzzle,
  Tags,
  Trash2,
  Upload,
} from "lucide-react";
import { api, ApiError, type PluginCategory, type PluginPreflightResult } from "@/lib/api";
import { Badge, Button, Card, Input } from "@/components/ui/primitives";
import { SchemaFormRenderer } from "@/plugins/SchemaFormRenderer";

const PLUGIN_CATEGORY_LABELS: Record<PluginCategory, string> = {
  appearance: "外观",
  external_library: "外部库",
  launch_provider: "打开方式",
  media_adapter: "媒体解析",
  metadata_scraper: "元数据刮削",
  automation_hook: "自动化",
};

const ALL_PLUGIN_CATEGORIES: PluginCategory[] = [
  "appearance",
  "external_library",
  "launch_provider",
  "media_adapter",
  "metadata_scraper",
  "automation_hook",
];

const ALL_SCOPES = [
  "read:nodes",
  "read:resources",
  "write:proposals",
  "write:direct",
  "admin:plugins",
  "admin:system",
];

export function SettingsPage() {
  const queryClient = useQueryClient();
  const [section, setSection] = useState<"roots" | "tokens" | "llm" | "plugins" | "tags">("roots");
  const [pluginCategoryFilter, setPluginCategoryFilter] = useState<string>("all");

  // Plugin package management state
  const [preflight, setPreflight] = useState<PluginPreflightResult | null>(null);
  const [enableAfterInstall, setEnableAfterInstall] = useState(true);
  const [pluginMsg, setPluginMsg] = useState<string | null>(null);
  const [pluginErr, setPluginErr] = useState<string | null>(null);
  const [confirmUninstallId, setConfirmUninstallId] = useState<string | null>(null);
  const [showScaffoldForm, setShowScaffoldForm] = useState(false);
  const [scPluginId, setScPluginId] = useState("community.my-plugin");
  const [scName, setScName] = useState("");
  const [scCategory, setScCategory] = useState<PluginCategory>("appearance");

  // BYOK LLM provider form
  const [editingLlmId, setEditingLlmId] = useState<string | null>(null);
  const [llmName, setLlmName] = useState("");
  const [llmType, setLlmType] = useState<"openai_compatible" | "gemini" | "ollama">(
    "openai_compatible"
  );
  const [llmBaseUrl, setLlmBaseUrl] = useState("");
  const [llmApiKey, setLlmApiKey] = useState("");
  const [llmModel, setLlmModel] = useState("");
  const [llmStatusMsg, setLlmStatusMsg] = useState<string | null>(null);
  const [llmErrorMsg, setLlmErrorMsg] = useState<string | null>(null);

  const resetLlmForm = () => {
    setEditingLlmId(null);
    setLlmName("");
    setLlmBaseUrl("");
    setLlmApiKey("");
    setLlmModel("");
  };

  // Tag category form
  const [catName, setCatName] = useState("");
  const [catColor, setCatColor] = useState("#6366f1");

  // Library root form
  const [rootName, setRootName] = useState("");
  const [rootPath, setRootPath] = useState("");
  const [rootError, setRootError] = useState<string | null>(null);
  const [scanResult, setScanResult] = useState<string | null>(null);

  // Token form
  const [tokenName, setTokenName] = useState("");
  const [selectedScopes, setSelectedScopes] = useState<string[]>([
    "read:nodes",
    "read:resources",
    "write:proposals",
  ]);
  const [freshRawToken, setFreshRawToken] = useState<string | null>(null);

  const rootsQuery = useQuery({ queryKey: ["roots"], queryFn: api.listRoots });
  const tokensQuery = useQuery({ queryKey: ["tokens"], queryFn: api.listTokens });
  const pluginsQuery = useQuery({ queryKey: ["plugins"], queryFn: () => api.listPlugins() });
  const tagCategoriesQuery = useQuery({
    queryKey: ["tag-categories"],
    queryFn: api.listTagCategories,
  });
  const llmProvidersQuery = useQuery({
    queryKey: ["llm-providers"],
    queryFn: api.listLlmProviders,
  });
  const llmRoutesQuery = useQuery({
    queryKey: ["llm-routes"],
    queryFn: api.listLlmRoutes,
  });

  const createCategoryMutation = useMutation({
    mutationFn: () => api.createTagCategory({ name: catName.trim(), color: catColor }),
    onSuccess: () => {
      setCatName("");
      queryClient.invalidateQueries({ queryKey: ["tag-categories"] });
    },
  });

  const deleteCategoryMutation = useMutation({
    mutationFn: (id: string) => api.deleteTagCategory(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["tag-categories"] }),
  });

  const addRootMutation = useMutation({
    mutationFn: () => api.addRoot({ name: rootName.trim(), abs_path: rootPath.trim() }),
    onSuccess: () => {
      setRootName("");
      setRootPath("");
      setRootError(null);
      queryClient.invalidateQueries({ queryKey: ["roots"] });
    },
    onError: (err) => setRootError(err instanceof ApiError ? err.message : "添加目录失败"),
  });

  const deleteRootMutation = useMutation({
    mutationFn: (id: string) => api.deleteRoot(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["roots"] }),
  });

  const runImporterMutation = useMutation({
    mutationFn: (args: {
      pluginId: string;
      capabilityId: string;
      capabilityTitle: string;
      rootId: string;
    }) =>
      api.runImporter(args.pluginId, args.capabilityId, {
        root_id: args.rootId,
      }),
    onSuccess: (res, vars) => {
      const created = Number(res.created_count ?? res.scanned_count ?? 0);
      const skipped = Number(res.skipped_existing ?? 0);
      const detail =
        skipped > 0
          ? `新增 ${created} 条草稿，跳过已存在 ${skipped} 条`
          : `新增 ${created} 条暂存草稿至收件箱`;
      setRootError(null);
      setScanResult(`${vars.capabilityTitle}完成：${detail}`);
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
      queryClient.invalidateQueries({ queryKey: ["proposals"] });
    },
    onError: (err, vars) => {
      setScanResult(null);
      setRootError(
        err instanceof ApiError ? err.message : `${vars.capabilityTitle}执行失败`
      );
    },
  });

  const saveLlmMutation = useMutation({
    mutationFn: () => {
      if (editingLlmId) {
        const body: Parameters<typeof api.updateLlmProvider>[1] = {
          name: llmName.trim(),
          default_model: llmModel.trim(),
        };
        if (llmBaseUrl.trim()) body.base_url = llmBaseUrl.trim();
        if (llmApiKey.trim()) body.api_key = llmApiKey.trim();
        return api.updateLlmProvider(editingLlmId, body);
      }
      return api.createLlmProvider({
        name: llmName.trim(),
        provider_type: llmType,
        base_url: llmBaseUrl.trim() || undefined,
        api_key: llmApiKey.trim() || undefined,
        default_model: llmModel.trim(),
      });
    },
    onMutate: () => {
      setLlmStatusMsg(null);
      setLlmErrorMsg(null);
    },
    onSuccess: () => {
      const wasEdit = Boolean(editingLlmId);
      resetLlmForm();
      setLlmErrorMsg(null);
      setLlmStatusMsg(wasEdit ? "模型 Provider 已更新" : "模型 Provider 已加密保存");
      queryClient.invalidateQueries({ queryKey: ["llm-providers"] });
      queryClient.invalidateQueries({ queryKey: ["llm-routes"] });
    },
    onError: (err) => {
      setLlmStatusMsg(null);
      setLlmErrorMsg(err instanceof ApiError ? err.message : "保存 Provider 失败");
    },
  });

  const deleteLlmMutation = useMutation({
    mutationFn: (id: string) => api.deleteLlmProvider(id),
    onMutate: () => {
      setLlmStatusMsg(null);
      setLlmErrorMsg(null);
    },
    onSuccess: (_data, deletedId) => {
      if (editingLlmId === deletedId) resetLlmForm();
      setLlmStatusMsg("已删除模型 Provider");
      queryClient.invalidateQueries({ queryKey: ["llm-providers"] });
      queryClient.invalidateQueries({ queryKey: ["llm-routes"] });
    },
    onError: (err) => {
      setLlmStatusMsg(null);
      setLlmErrorMsg(err instanceof ApiError ? err.message : "删除 Provider 失败");
    },
  });

  const testLlmMutation = useMutation({
    mutationFn: (id: string) => api.testLlmProvider(id),
    onMutate: () => {
      setLlmStatusMsg(null);
      setLlmErrorMsg(null);
    },
    onSuccess: (res) => {
      setLlmErrorMsg(null);
      setLlmStatusMsg(`连通测试成功 (${res.model})：${res.reply_preview || "OK"}`);
    },
    onError: (err) => {
      setLlmStatusMsg(null);
      setLlmErrorMsg(err instanceof ApiError ? err.message : "连通测试失败");
    },
  });

  const upsertRouteMutation = useMutation({
    mutationFn: (args: { taskType: string; providerId: string | null; modelName?: string }) =>
      api.upsertLlmRoute(args.taskType, {
        provider_id: args.providerId,
        model_name: args.modelName ?? "",
      }),
    onMutate: () => {
      setLlmStatusMsg(null);
      setLlmErrorMsg(null);
    },
    onSuccess: () => {
      setLlmErrorMsg(null);
      setLlmStatusMsg("任务路由已更新");
      queryClient.invalidateQueries({ queryKey: ["llm-routes"] });
    },
    onError: (err) => {
      setLlmStatusMsg(null);
      setLlmErrorMsg(err instanceof ApiError ? err.message : "更新任务路由失败");
    },
  });

  const createTokenMutation = useMutation({
    mutationFn: () => api.createToken({ name: tokenName.trim(), scopes: selectedScopes }),
    onSuccess: (created) => {
      setTokenName("");
      setFreshRawToken(created.raw_token ?? null);
      queryClient.invalidateQueries({ queryKey: ["tokens"] });
    },
  });

  const revokeTokenMutation = useMutation({
    mutationFn: (id: string) => api.revokeToken(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["tokens"] }),
  });

  const updatePluginMutation = useMutation({
    mutationFn: (args: {
      pluginId: string;
      enabled?: boolean;
      config?: Record<string, unknown>;
    }) => api.updatePlugin(args.pluginId, { enabled: args.enabled, config: args.config }),
    onSuccess: () => {
      setPluginErr(null);
      queryClient.invalidateQueries({ queryKey: ["plugins"] });
      queryClient.invalidateQueries({ queryKey: ["platforms"] });
      queryClient.invalidateQueries({ queryKey: ["appearance-active"] });
    },
    onError: (err) => setPluginErr(err instanceof ApiError ? err.message : "更新插件失败"),
  });

  const inspectPluginMutation = useMutation({
    mutationFn: (file: File) => api.inspectPluginPackage(file),
    onMutate: () => {
      setPreflight(null);
      setPluginMsg(null);
      setPluginErr(null);
    },
    onSuccess: (res) => {
      setPreflight(res);
      setEnableAfterInstall(true);
    },
    onError: (err) => setPluginErr(err instanceof ApiError ? err.message : "插件包预检失败"),
  });

  const installPluginMutation = useMutation({
    mutationFn: (pf: PluginPreflightResult) =>
      api.installPluginPackage({
        staging_id: pf.staging_id,
        package_sha256: pf.package_sha256,
        enable_after_install: enableAfterInstall,
      }),
    onSuccess: (res) => {
      setPreflight(null);
      setPluginErr(null);
      setPluginMsg(
        `已${res.operation === "upgrade" ? "覆盖升级" : "安装"}插件「${res.plugin.name}」v${res.plugin.version}`
      );
      queryClient.invalidateQueries({ queryKey: ["plugins"] });
      queryClient.invalidateQueries({ queryKey: ["platforms"] });
      queryClient.invalidateQueries({ queryKey: ["appearance-active"] });
    },
    onError: (err) => setPluginErr(err instanceof ApiError ? err.message : "安装插件失败"),
  });

  const uninstallPluginMutation = useMutation({
    mutationFn: (pluginId: string) => api.uninstallPlugin(pluginId),
    onSuccess: (res) => {
      setConfirmUninstallId(null);
      setPluginErr(null);
      setPluginMsg(`已将插件 ${res.uninstalled_plugin_id} 安全移入回收站`);
      queryClient.invalidateQueries({ queryKey: ["plugins"] });
      queryClient.invalidateQueries({ queryKey: ["platforms"] });
      queryClient.invalidateQueries({ queryKey: ["appearance-active"] });
    },
    onError: (err) => setPluginErr(err instanceof ApiError ? err.message : "移除插件失败"),
  });

  const triggerBlobDownload = (blob: Blob, filename: string) => {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  };

  const handleExportPlugin = async (pluginId: string) => {
    setPluginMsg(null);
    setPluginErr(null);
    try {
      const { blob, filename } = await api.exportPluginBlob(pluginId);
      triggerBlobDownload(blob, filename);
      setPluginMsg(`已导出插件包 ${filename}`);
    } catch (err) {
      setPluginErr(err instanceof ApiError ? err.message : "导出插件包失败");
    }
  };

  const handleGenerateScaffold = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!scPluginId.trim() || !scName.trim()) return;
    setPluginMsg(null);
    setPluginErr(null);
    try {
      const { blob, filename } = await api.scaffoldPluginBlob({
        plugin_id: scPluginId.trim(),
        name: scName.trim(),
        category: scCategory,
      });
      triggerBlobDownload(blob, filename);
      setPluginMsg(`已生成标准骨架包 ${filename}（含 checksums.json）`);
      setShowScaffoldForm(false);
    } catch (err) {
      setPluginErr(err instanceof ApiError ? err.message : "生成骨架包失败");
    }
  };

  const allPlugins = pluginsQuery.data?.items ?? [];
  const activeImporters = allPlugins
    .filter((pl) => pl.enabled && pl.status === "loaded")
    .flatMap((pl) =>
      pl.capabilities
        .filter((cap) => cap.type === "importer")
        .map((cap) => ({
          pluginId: pl.plugin_id,
          capabilityId: cap.id,
          title: cap.title || `${pl.name} (${cap.id})`,
        }))
    );
  const filteredPlugins =
    pluginCategoryFilter === "all"
      ? allPlugins
      : allPlugins.filter((pl) =>
          (pl.categories ?? []).includes(pluginCategoryFilter as PluginCategory)
        );

  const toggleScope = (scope: string) => {
    setSelectedScopes((prev) =>
      prev.includes(scope) ? prev.filter((s) => s !== scope) : [...prev, scope]
    );
  };

  const handleAddRoot = (e: React.FormEvent) => {
    e.preventDefault();
    if (!rootName.trim() || !rootPath.trim()) return;
    addRootMutation.mutate();
  };

  const handleCreateToken = (e: React.FormEvent) => {
    e.preventDefault();
    if (!tokenName.trim() || selectedScopes.length === 0) return;
    createTokenMutation.mutate();
  };

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-bold text-slate-900">系统与扩展设置</h1>
        <p className="text-xs text-slate-500">
          配置本地白名单媒体根目录、局域网/MCP 分权 API Token 以及插件内核状态。
        </p>
      </div>

      <div className="flex flex-wrap gap-2 border-b border-slate-200 pb-2">
        <Button
          size="sm"
          variant={section === "roots" ? "primary" : "ghost"}
          onClick={() => setSection("roots")}
        >
          <FolderOpen className="h-3.5 w-3.5" /> 媒体根目录
        </Button>
        <Button
          size="sm"
          variant={section === "tokens" ? "primary" : "ghost"}
          onClick={() => setSection("tokens")}
        >
          <KeyRound className="h-3.5 w-3.5" /> API Token 与 MCP
        </Button>
        <Button
          size="sm"
          variant={section === "llm" ? "primary" : "ghost"}
          onClick={() => setSection("llm")}
        >
          <Bot className="h-3.5 w-3.5" /> AI 模型 (BYOK)
        </Button>
        <Button
          size="sm"
          variant={section === "plugins" ? "primary" : "ghost"}
          onClick={() => setSection("plugins")}
        >
          <Puzzle className="h-3.5 w-3.5" /> 插件内核
        </Button>
        <Button
          size="sm"
          variant={section === "tags" ? "primary" : "ghost"}
          onClick={() => setSection("tags")}
        >
          <Tags className="h-3.5 w-3.5" /> 标签分类
        </Button>
      </div>

      {section === "roots" && (
        <div className="space-y-4">
          <Card className="p-4 space-y-3">
            <h2 className="text-sm font-semibold text-slate-900">添加宿主机 Library Root 白名单</h2>
            <form onSubmit={handleAddRoot} className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
              <Input
                placeholder="名称，如：游戏与影音库"
                value={rootName}
                onChange={(e) => setRootName(e.target.value)}
              />
              <Input
                placeholder="宿主机绝对路径，如 D:\Media"
                value={rootPath}
                onChange={(e) => setRootPath(e.target.value)}
              />
              <Button type="submit" disabled={addRootMutation.isPending}>
                添加白名单目录
              </Button>
            </form>
            {rootError && <p className="text-xs text-rose-600">{rootError}</p>}
            {scanResult && <p className="text-xs text-emerald-700">{scanResult}</p>}
          </Card>

          <div className="space-y-2.5">
            {(rootsQuery.data?.items ?? []).map((root) => (
              <Card key={root.id} className="p-4 flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-medium text-slate-900">{root.name}</span>
                  <Badge tone={root.online ? "emerald" : "rose"}>
                    {root.online ? "在线" : "离线"}
                  </Badge>
                </div>
                <div className="flex flex-wrap gap-2">
                  {activeImporters.map((imp) => (
                    <Button
                      key={`${imp.pluginId}:${imp.capabilityId}`}
                      size="sm"
                      variant="outline"
                      disabled={runImporterMutation.isPending}
                      onClick={() =>
                        runImporterMutation.mutate({
                          pluginId: imp.pluginId,
                          capabilityId: imp.capabilityId,
                          capabilityTitle: imp.title,
                          rootId: root.id,
                        })
                      }
                    >
                      <Play className="h-3.5 w-3.5" /> {imp.title}
                    </Button>
                  ))}
                  <Button
                    size="sm"
                    variant="ghost"
                    className="text-rose-600"
                    onClick={() => deleteRootMutation.mutate(root.id)}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </Card>
            ))}
          </div>
        </div>
      )}

      {section === "tokens" && (
        <div className="space-y-4">
          <Card className="p-4 space-y-3">
            <h2 className="text-sm font-semibold text-slate-900">创建分权 API Token（供局域网 MCP / 脚本接入）</h2>
            <form onSubmit={handleCreateToken} className="space-y-3">
              <Input
                placeholder="Token 备注名，如：Claude Desktop / 局域网 Agent"
                value={tokenName}
                onChange={(e) => setTokenName(e.target.value)}
              />
              <div className="flex flex-wrap gap-2">
                {ALL_SCOPES.map((sc) => (
                  <label
                    key={sc}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 py-1 text-xs cursor-pointer"
                  >
                    <input
                      type="checkbox"
                      checked={selectedScopes.includes(sc)}
                      onChange={() => toggleScope(sc)}
                    />
                    {sc}
                  </label>
                ))}
              </div>
              <Button type="submit" size="sm" disabled={createTokenMutation.isPending}>
                生成 Token
              </Button>
            </form>
            {freshRawToken && (
              <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 space-y-1 text-xs">
                <p className="font-semibold text-amber-900">
                  请立即复制保存（明文仅展示一次）：
                </p>
                <code className="block break-all rounded bg-white p-2 text-slate-900 border border-amber-200">
                  {freshRawToken}
                </code>
                <p className="text-amber-800 pt-1">
                  Streamable HTTP MCP 端点：<code>{window.location.origin}/mcp</code>（Header：
                  <code>Authorization: Bearer &lt;token&gt;</code>）
                </p>
              </div>
            )}
          </Card>

          <div className="space-y-2.5">
            {(tokensQuery.data?.items ?? []).map((tk) => (
              <Card key={tk.id} className="p-3.5 flex flex-wrap items-center justify-between gap-2">
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium text-slate-900">{tk.name}</span>
                    <code className="text-xs text-slate-500">{tk.token_prefix}…</code>
                    {tk.revoked_at_utc && <Badge tone="rose">已吊销</Badge>}
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {tk.scopes.map((s) => (
                      <Badge key={s} tone="slate">
                        {s}
                      </Badge>
                    ))}
                  </div>
                </div>
                {!tk.revoked_at_utc && (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => revokeTokenMutation.mutate(tk.id)}
                  >
                    吊销
                  </Button>
                )}
              </Card>
            ))}
          </div>
        </div>
      )}

      {section === "llm" && (
        <div className="space-y-4">
          <Card className="p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-slate-900">
                {editingLlmId
                  ? "编辑 BYOK 模型 Provider（留空 API Key 则保留原密钥）"
                  : "添加 BYOK 模型 Provider（API Key 本地加密存储，绝不回传明文）"}
              </h2>
              {editingLlmId && (
                <Button size="sm" variant="ghost" onClick={resetLlmForm}>
                  取消编辑
                </Button>
              )}
            </div>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (llmName.trim() && llmModel.trim()) saveLlmMutation.mutate();
              }}
              className="grid grid-cols-1 sm:grid-cols-2 gap-2.5"
            >
              <Input
                placeholder="名称，如：Local Ollama / OpenAI / Gemini"
                value={llmName}
                onChange={(e) => setLlmName(e.target.value)}
              />
              <select
                className="rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm disabled:bg-slate-100"
                value={llmType}
                disabled={Boolean(editingLlmId)}
                onChange={(e) =>
                  setLlmType(e.target.value as "openai_compatible" | "gemini" | "ollama")
                }
              >
                <option value="openai_compatible">OpenAI 兼容协议</option>
                <option value="gemini">Google Gemini 原生协议</option>
                <option value="ollama">本地 Ollama（离线免 Key）</option>
              </select>
              <Input
                placeholder="默认模型名，如：gpt-4o-mini / gemini-2.5-flash / qwen2.5"
                value={llmModel}
                onChange={(e) => setLlmModel(e.target.value)}
              />
              <Input
                placeholder="Base URL（可选，留空使用协议默认地址）"
                value={llmBaseUrl}
                onChange={(e) => setLlmBaseUrl(e.target.value)}
              />
              <Input
                type="password"
                placeholder={
                  editingLlmId
                    ? "新 API Key（留空保持原密钥不变）"
                    : llmType === "ollama"
                    ? "API Key（Ollama 通常留空）"
                    : "API Key"
                }
                value={llmApiKey}
                onChange={(e) => setLlmApiKey(e.target.value)}
              />
              <Button type="submit" disabled={saveLlmMutation.isPending}>
                {editingLlmId ? "更新 Provider" : "保存 Provider"}
              </Button>
            </form>
            {llmStatusMsg && <p className="text-xs text-emerald-700">{llmStatusMsg}</p>}
            {llmErrorMsg && <p className="text-xs text-rose-600">{llmErrorMsg}</p>}
          </Card>

          <div className="space-y-2">
            {(llmProvidersQuery.data?.items ?? []).map((pv) => (
              <Card key={pv.id} className="p-3.5 flex flex-wrap items-center justify-between gap-2">
                <div className="space-y-0.5">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium text-slate-900">{pv.name}</span>
                    <Badge tone="indigo">{pv.provider_type}</Badge>
                    <Badge tone="slate">{pv.default_model}</Badge>
                    {pv.api_key_masked && (
                      <code className="text-[11px] text-slate-500">{pv.api_key_masked}</code>
                    )}
                  </div>
                  <p className="text-[11px] text-slate-500">{pv.base_url}</p>
                </div>
                <div className="flex gap-1.5">
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      setEditingLlmId(pv.id);
                      setLlmName(pv.name);
                      setLlmType(pv.provider_type);
                      setLlmBaseUrl(pv.base_url);
                      setLlmModel(pv.default_model);
                      setLlmApiKey("");
                      setLlmStatusMsg(null);
                      setLlmErrorMsg(null);
                    }}
                  >
                    编辑
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={testLlmMutation.isPending}
                    onClick={() => testLlmMutation.mutate(pv.id)}
                  >
                    连通测试
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="text-rose-600"
                    onClick={() => deleteLlmMutation.mutate(pv.id)}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </Card>
            ))}
          </div>

          <Card className="p-4 space-y-3">
            <h2 className="text-sm font-semibold text-slate-900">按任务场景路由分配</h2>
            <div className="space-y-2">
              {(llmRoutesQuery.data?.items ?? []).map((rt) => (
                <div
                  key={rt.task_type}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 p-2.5 text-xs"
                >
                  <span className="font-medium text-slate-800">{rt.task_type}</span>
                  <select
                    className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs"
                    value={rt.provider_id ?? ""}
                    onChange={(e) =>
                      upsertRouteMutation.mutate({
                        taskType: rt.task_type,
                        providerId: e.target.value || null,
                      })
                    }
                  >
                    <option value="">（自动选择首个可用 Provider）</option>
                    {(llmProvidersQuery.data?.items ?? []).map((pv) => (
                      <option key={pv.id} value={pv.id}>
                        {pv.name} ({pv.default_model})
                      </option>
                    ))}
                  </select>
                </div>
              ))}
            </div>
          </Card>
        </div>
      )}

      {section === "plugins" && (
        <div className="space-y-4">
          <Card className="p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-slate-900">插件包导入、导出与骨架生成</h2>
                <p className="text-[11px] text-slate-500">
                  支持标准 <code>.dpplugin</code> / <code>.zip</code> 归档（强制 <code>checksums.json</code> 校验与不可变暂存预检）。
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <label className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 cursor-pointer">
                  <Upload className="h-3.5 w-3.5" />
                  {inspectPluginMutation.isPending ? "预检中..." : "导入插件包 (.dpplugin)"}
                  <input
                    type="file"
                    accept=".dpplugin,.zip"
                    aria-label="导入插件包"
                    className="hidden"
                    disabled={inspectPluginMutation.isPending || installPluginMutation.isPending}
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) inspectPluginMutation.mutate(f);
                      e.target.value = "";
                    }}
                  />
                </label>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => setShowScaffoldForm((v) => !v)}
                >
                  <PackagePlus className="h-3.5 w-3.5" /> 生成插件骨架
                </Button>
              </div>
            </div>

            {showScaffoldForm && (
              <form
                onSubmit={handleGenerateScaffold}
                className="grid gap-2 sm:grid-cols-4 border-t border-slate-100 pt-3"
              >
                <Input
                  placeholder="plugin_id，如 community.my-theme"
                  value={scPluginId}
                  onChange={(e) => setScPluginId(e.target.value)}
                />
                <Input
                  placeholder="插件名称，如 暗夜星空主题"
                  value={scName}
                  onChange={(e) => setScName(e.target.value)}
                />
                <select
                  aria-label="骨架分类"
                  className="rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-xs"
                  value={scCategory}
                  onChange={(e) => setScCategory(e.target.value as PluginCategory)}
                >
                  {ALL_PLUGIN_CATEGORIES.map((cat) => (
                    <option key={cat} value={cat}>
                      {PLUGIN_CATEGORY_LABELS[cat]}
                    </option>
                  ))}
                </select>
                <Button type="submit" size="sm">
                  下载 .dpplugin 骨架
                </Button>
              </form>
            )}

            {pluginMsg && (
              <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-700">
                {pluginMsg}
              </div>
            )}
            {pluginErr && (
              <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                {pluginErr}
              </div>
            )}

            {preflight && (
              <div
                className="rounded-lg border border-indigo-200 bg-indigo-50/50 p-3.5 space-y-2.5"
                role="region"
                aria-label="插件预检确认"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold text-slate-900">
                      {preflight.name} ({preflight.plugin_id})
                    </span>
                    <Badge tone="indigo">v{preflight.version}</Badge>
                    <Badge tone={preflight.operation === "upgrade" ? "amber" : "emerald"}>
                      {preflight.operation === "upgrade"
                        ? `覆盖升级 (v${preflight.existing_version ?? "?"} -> v${preflight.version})`
                        : "全新安装"}
                    </Badge>
                    <Badge tone="slate">
                      {preflight.runtime === "declarative" ? "纯声明式" : "宿主机 Python 扩展"}
                    </Badge>
                  </div>
                  <code className="text-[11px] text-slate-600 break-all">
                    SHA-256: {preflight.package_sha256}
                  </code>
                </div>

                {preflight.contains_executable_code && (
                  <div className="flex items-start gap-2 rounded-lg border border-rose-300 bg-rose-50 px-3 py-2 text-xs text-rose-800">
                    <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5 text-rose-600" />
                    <div>
                      <p className="font-semibold">高危权限警示：宿主机原生 Python 进程权限</p>
                      <p>
                        {preflight.host_privilege_warning ||
                          "该插件包含 Python 代码，批准启用后将以 DeerPort 宿主机同进程权限运行，请仅安装完全信任来源的插件包。"}
                      </p>
                    </div>
                  </div>
                )}

                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
                  <div>
                    文件数：{preflight.file_count} · 声明权限：
                    {preflight.permissions.length > 0 ? preflight.permissions.join(", ") : "无"}
                  </div>
                  <label className="inline-flex items-center gap-1.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={enableAfterInstall}
                      onChange={(e) => setEnableAfterInstall(e.target.checked)}
                      className="h-3.5 w-3.5 accent-indigo-600"
                    />
                    安装后立即启用
                  </label>
                </div>

                <div className="flex justify-end gap-2">
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => setPreflight(null)}
                    disabled={installPluginMutation.isPending}
                  >
                    取消
                  </Button>
                  <Button
                    size="sm"
                    onClick={() => installPluginMutation.mutate(preflight)}
                    disabled={installPluginMutation.isPending}
                  >
                    {installPluginMutation.isPending ? "安装中..." : "确认安装"}
                  </Button>
                </div>
              </div>
            )}
          </Card>

          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="插件分类筛选">
            <button
              type="button"
              onClick={() => setPluginCategoryFilter("all")}
              aria-pressed={pluginCategoryFilter === "all"}
              className={`rounded-full px-3 py-1 text-xs cursor-pointer transition ${
                pluginCategoryFilter === "all"
                  ? "bg-slate-900 text-white"
                  : "bg-slate-100 text-slate-700 hover:bg-slate-200"
              }`}
            >
              全部分类 ({allPlugins.length})
            </button>
            {ALL_PLUGIN_CATEGORIES.map((cat) => (
              <button
                key={cat}
                type="button"
                onClick={() => setPluginCategoryFilter(cat)}
                aria-pressed={pluginCategoryFilter === cat}
                className={`rounded-full px-3 py-1 text-xs cursor-pointer transition ${
                  pluginCategoryFilter === cat
                    ? "bg-indigo-600 text-white"
                    : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                }`}
              >
                {PLUGIN_CATEGORY_LABELS[cat]}
              </button>
            ))}
          </div>

          {filteredPlugins.length === 0 ? (
            <Card className="p-6 text-center text-xs text-slate-500">
              当前分类下暂无已安装插件。
            </Card>
          ) : (
            filteredPlugins.map((pl) => (
              <Card key={pl.plugin_id} className="p-4 space-y-3">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-sm font-semibold text-slate-900">{pl.name}</h3>
                      <Badge tone={pl.status === "loaded" ? "emerald" : "amber"}>
                        {pl.status}
                      </Badge>
                      <Badge tone="slate">v{pl.version}</Badge>
                      <Badge tone="indigo">
                        {pl.runtime === "declarative" ? "纯声明式" : pl.runtime}
                      </Badge>
                      <Badge tone="slate">{pl.builtin ? "内置" : "用户安装"}</Badge>
                      {(pl.categories ?? []).map((cat) => (
                        <Badge key={cat} tone="indigo">
                          {PLUGIN_CATEGORY_LABELS[cat] ?? cat}
                        </Badge>
                      ))}
                    </div>
                    <p className="text-xs text-slate-500">{pl.description}</p>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => handleExportPlugin(pl.plugin_id)}
                      title="导出标准 .dpplugin 归档"
                    >
                      <Download className="h-3.5 w-3.5" /> 导出
                    </Button>
                    <Button
                      size="sm"
                      variant={pl.enabled ? "outline" : "primary"}
                      onClick={() =>
                        updatePluginMutation.mutate({
                          pluginId: pl.plugin_id,
                          enabled: !pl.enabled,
                        })
                      }
                    >
                      {pl.enabled ? "停用" : "启用"}
                    </Button>
                    {!pl.builtin && (
                      confirmUninstallId === pl.plugin_id ? (
                        <>
                          <Button
                            size="sm"
                            variant="danger"
                            disabled={uninstallPluginMutation.isPending}
                            onClick={() => uninstallPluginMutation.mutate(pl.plugin_id)}
                          >
                            确认移入回收站
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => setConfirmUninstallId(null)}
                          >
                            取消
                          </Button>
                        </>
                      ) : (
                        <Button
                          size="sm"
                          variant="ghost"
                          className="text-rose-600"
                          aria-label={`移除插件 ${pl.name}`}
                          onClick={() => setConfirmUninstallId(pl.plugin_id)}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </Button>
                      )
                    )}
                  </div>
                </div>
                <div className="border-t border-slate-100 pt-3">
                  <SchemaFormRenderer
                    schema={pl.config_schema}
                    value={pl.config}
                    saving={updatePluginMutation.isPending}
                    onSubmit={(cfg) =>
                      updatePluginMutation.mutate({ pluginId: pl.plugin_id, config: cfg })
                    }
                  />
                </div>
              </Card>
            ))
          )}
        </div>
      )}

      {section === "tags" && (
        <div className="space-y-4">
          <Card className="p-4 space-y-3">
            <h2 className="text-sm font-semibold text-slate-900">新建标签分类（配合 1~10 分维度评分）</h2>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (catName.trim()) createCategoryMutation.mutate();
              }}
              className="flex flex-wrap gap-2.5 items-center"
            >
              <Input
                className="flex-1 min-w-44"
                placeholder="分类名称，如：视听维度 / 玩法体验 / 情绪氛围"
                value={catName}
                onChange={(e) => setCatName(e.target.value)}
              />
              <input
                type="color"
                aria-label="分类颜色"
                value={catColor}
                onChange={(e) => setCatColor(e.target.value)}
                className="h-9 w-12 rounded-lg border border-slate-300 bg-white p-1 cursor-pointer"
              />
              <Button type="submit" size="sm" disabled={createCategoryMutation.isPending}>
                添加分类
              </Button>
            </form>
          </Card>

          <div className="space-y-2">
            {(tagCategoriesQuery.data?.items ?? []).map((cat) => (
              <Card key={cat.id} className="p-3.5 flex items-center justify-between gap-2">
                <div className="flex items-center gap-2.5">
                  <span
                    className="h-3.5 w-3.5 rounded-full"
                    style={{ backgroundColor: cat.color }}
                  />
                  <span className="text-sm font-medium text-slate-900">{cat.name}</span>
                  <Badge tone="slate">{cat.tag_count} 个标签</Badge>
                </div>
                <Button
                  size="sm"
                  variant="ghost"
                  className="text-rose-600"
                  onClick={() => deleteCategoryMutation.mutate(cat.id)}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </Button>
              </Card>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
