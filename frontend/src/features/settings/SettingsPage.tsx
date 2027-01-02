import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, FolderOpen, Gamepad2, KeyRound, Play, Puzzle, Tags, Trash2 } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { Badge, Button, Card, Input } from "@/components/ui/primitives";
import { SchemaFormRenderer } from "@/plugins/SchemaFormRenderer";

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
  const pluginsQuery = useQuery({ queryKey: ["plugins"], queryFn: api.listPlugins });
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

  const scanRootMutation = useMutation({
    mutationFn: (rootId: string) =>
      api.runImporter("deerport.builtin.local-media-kit", "local_dir_scanner", {
        root_id: rootId,
      }),
    onSuccess: (res) => {
      setScanResult(`扫描完成：新增 ${String(res.scanned_count ?? 0)} 条暂存草稿至收件箱`);
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
    },
  });

  const steamImportMutation = useMutation({
    mutationFn: (rootId: string) =>
      api.runImporter("deerport.builtin.steam-local-importer", "steam_library_importer", {
        root_id: rootId,
      }),
    onSuccess: (res) => {
      setScanResult(
        `Steam 离线导入完成：新增 ${String(res.created_count ?? 0)} 款游戏草稿，跳过已存在 ${String(
          res.skipped_existing ?? 0
        )} 款`
      );
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
      queryClient.invalidateQueries({ queryKey: ["proposals"] });
    },
    onError: (err) => setRootError(err instanceof ApiError ? err.message : "Steam 导入失败"),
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
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["plugins"] }),
  });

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
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={scanRootMutation.isPending}
                    onClick={() => scanRootMutation.mutate(root.id)}
                  >
                    <Play className="h-3.5 w-3.5" /> 扫描入暂存箱
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={steamImportMutation.isPending}
                    onClick={() => steamImportMutation.mutate(root.id)}
                  >
                    <Gamepad2 className="h-3.5 w-3.5" /> Steam 离线导入
                  </Button>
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
          {(pluginsQuery.data?.items ?? []).map((pl) => (
            <Card key={pl.plugin_id} className="p-4 space-y-3">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <h3 className="text-sm font-semibold text-slate-900">{pl.name}</h3>
                    <Badge tone={pl.status === "loaded" ? "emerald" : "amber"}>
                      {pl.status}
                    </Badge>
                    <Badge tone="slate">v{pl.version}</Badge>
                    <Badge tone="indigo">{pl.runtime}</Badge>
                  </div>
                  <p className="text-xs text-slate-500">{pl.description}</p>
                </div>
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
          ))}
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
