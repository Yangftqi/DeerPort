import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Link2, Paperclip, Plus, Search, Star, Tag as TagIcon, X } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { Badge, Button, Card, Input, Textarea } from "@/components/ui/primitives";

export function NodesPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [q, setQ] = useState("");
  const [selectedType, setSelectedType] = useState<string>("");
  const [selectedTag, setSelectedTag] = useState<string>("");
  const [lifecycle, setLifecycle] = useState<string>("active");
  const [sort, setSort] = useState<string>("updated_desc");
  const [ratingMin, setRatingMin] = useState<string>("");
  const [ratingMax, setRatingMax] = useState<string>("");

  const [showCreate, setShowCreate] = useState(false);
  const [newTitle, setNewTitle] = useState("");
  const [newTypeKey, setNewTypeKey] = useState("item");
  const [newSummary, setNewSummary] = useState("");
  const [newBody, setNewBody] = useState("");
  const [newTags, setNewTags] = useState("");
  const [createError, setCreateError] = useState<string | null>(null);

  const schemasQuery = useQuery({
    queryKey: ["schemas"],
    queryFn: api.listSchemas,
  });

  const tagsQuery = useQuery({
    queryKey: ["tags"],
    queryFn: api.listTags,
  });

  const nodesQuery = useQuery({
    queryKey: [
      "nodes",
      {
        q,
        type_key: selectedType,
        lifecycle_state: lifecycle,
        tag: selectedTag,
        rating_min: ratingMin,
        rating_max: ratingMax,
        sort,
      },
    ],
    queryFn: () =>
      api.listNodes({
        q: q.trim() || undefined,
        type_key: selectedType || undefined,
        lifecycle_state: lifecycle,
        tag: selectedTag || undefined,
        rating_min: ratingMin ? Number(ratingMin) : undefined,
        rating_max: ratingMax ? Number(ratingMax) : undefined,
        sort,
      }),
  });

  const createMutation = useMutation({
    mutationFn: () =>
      api.createNode({
        type_key: newTypeKey,
        title: newTitle.trim(),
        summary: newSummary.trim(),
        markdown_body: newBody,
        tags: newTags
          .split(",")
          .map((t) => t.trim())
          .filter(Boolean),
      }),
    onSuccess: (created) => {
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
      queryClient.invalidateQueries({ queryKey: ["tags"] });
      setShowCreate(false);
      setNewTitle("");
      setNewSummary("");
      setNewBody("");
      setNewTags("");
      setCreateError(null);
      navigate(`/nodes/${created.id}`);
    },
    onError: (err) => {
      setCreateError(err instanceof ApiError ? err.message : "创建节点失败");
    },
  });

  const schemas = schemasQuery.data?.items ?? [];
  const tags = tagsQuery.data?.items ?? [];
  const nodes = nodesQuery.data?.items ?? [];

  const handleCreateSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTitle.trim()) return;
    createMutation.mutate();
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-bold text-slate-900">节点资产库</h1>
          <p className="text-xs text-slate-500">
            通用节点 · 自定义 Schema · 双向链接 · 双轨本地/托管资源
          </p>
        </div>
        <Button onClick={() => setShowCreate(true)}>
          <Plus className="h-4 w-4" />
          新建节点
        </Button>
      </div>

      {/* Search & Filter Bar */}
      <Card className="p-3.5 space-y-3">
        <div className="flex flex-col sm:flex-row gap-2.5">
          <div className="relative flex-1">
            <Search className="h-4 w-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <Input
              className="pl-9"
              placeholder="全文搜索标题、简介、Markdown 正文或动态属性（FTS5）..."
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </div>
          <select
            aria-label="生命周期筛选"
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800"
            value={lifecycle}
            onChange={(e) => setLifecycle(e.target.value)}
          >
            <option value="active">正式库 (active)</option>
            <option value="inbox">暂存区 (inbox)</option>
            <option value="archived">归档 (archived)</option>
            <option value="all">全部状态</option>
          </select>
          <select
            aria-label="排序方式"
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800"
            value={sort}
            onChange={(e) => setSort(e.target.value)}
          >
            <option value="updated_desc">最近更新</option>
            <option value="rating_desc">标签均分最高</option>
            <option value="created_desc">最新创建</option>
            <option value="title_asc">标题 A-Z</option>
          </select>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
          <span className="inline-flex items-center gap-1 font-medium">
            <Star className="h-3.5 w-3.5 text-amber-500" /> 标签评分筛选：
          </span>
          <select
            aria-label="最低评分"
            className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs"
            value={ratingMin}
            onChange={(e) => setRatingMin(e.target.value)}
          >
            <option value="">最低不限</option>
            {[1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((s) => (
              <option key={s} value={String(s)}>
                ≥ {s} 分
              </option>
            ))}
          </select>
          <span>~</span>
          <select
            aria-label="最高评分"
            className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs"
            value={ratingMax}
            onChange={(e) => setRatingMax(e.target.value)}
          >
            <option value="">最高不限</option>
            {[1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((s) => (
              <option key={s} value={String(s)}>
                ≤ {s} 分
              </option>
            ))}
          </select>
          {(ratingMin || ratingMax) && (
            <button
              type="button"
              onClick={() => {
                setRatingMin("");
                setRatingMax("");
              }}
              className="text-rose-600 hover:underline cursor-pointer"
            >
              清空评分筛选
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => setSelectedType("")}
            className={`rounded-full px-2.5 py-1 text-xs font-medium cursor-pointer transition ${
              selectedType === ""
                ? "bg-slate-900 text-white"
                : "bg-slate-100 text-slate-700 hover:bg-slate-200"
            }`}
          >
            全部类型
          </button>
          {schemas.map((s) => (
            <button
              key={s.type_key}
              type="button"
              onClick={() => setSelectedType(s.type_key)}
              className={`rounded-full px-2.5 py-1 text-xs font-medium cursor-pointer transition ${
                selectedType === s.type_key
                  ? "bg-indigo-600 text-white"
                  : "bg-slate-100 text-slate-700 hover:bg-slate-200"
              }`}
            >
              {s.display_name} ({s.type_key})
            </button>
          ))}
        </div>

        {tags.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 pt-1 border-t border-slate-100">
            <TagIcon className="h-3.5 w-3.5 text-slate-400 mr-1" />
            {selectedTag && (
              <button
                type="button"
                onClick={() => setSelectedTag("")}
                className="inline-flex items-center gap-1 rounded-full bg-rose-50 px-2 py-0.5 text-xs text-rose-700 cursor-pointer"
              >
                清除标签 <X className="h-3 w-3" />
              </button>
            )}
            {tags.slice(0, 20).map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setSelectedTag(selectedTag === t.name ? "" : t.name)}
                className={`rounded-full px-2 py-0.5 text-xs cursor-pointer transition ${
                  selectedTag === t.name
                    ? "bg-emerald-600 text-white"
                    : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                }`}
              >
                #{t.name}
              </button>
            ))}
          </div>
        )}
      </Card>

      {/* Gallery Grid */}
      {nodesQuery.isLoading ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {[1, 2, 3].map((i) => (
            <Card key={i} className="h-44 animate-pulse bg-slate-100" />
          ))}
        </div>
      ) : nodes.length === 0 ? (
        <Card className="p-10 text-center space-y-2">
          <p className="text-sm font-medium text-slate-700">当前筛选条件下还没有节点</p>
          <p className="text-xs text-slate-500">
            点击右上角「新建节点」，或到「设置 → 插件」扫描本地白名单目录自动入库。
          </p>
        </Card>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {nodes.map((node) => (
            <Card
              key={node.id}
              onClick={() => navigate(`/nodes/${node.id}`)}
              className="group cursor-pointer overflow-hidden transition hover:border-indigo-300 hover:shadow-md flex flex-col justify-between"
            >
              <div className="p-4 space-y-2.5">
                <div className="flex items-start justify-between gap-2">
                  <Badge tone="indigo">{node.type_key}</Badge>
                  <div className="flex items-center gap-1.5">
                    {node.average_tag_rating !== null && (
                      <Badge tone="amber">
                        <Star className="h-3 w-3 fill-amber-500 text-amber-500" />
                        {node.average_tag_rating.toFixed(1)}
                      </Badge>
                    )}
                    {node.lifecycle_state !== "active" && (
                      <Badge tone={node.lifecycle_state === "inbox" ? "amber" : "slate"}>
                        {node.lifecycle_state}
                      </Badge>
                    )}
                  </div>
                </div>
                <h2 className="text-base font-semibold text-slate-900 group-hover:text-indigo-600 line-clamp-2">
                  {node.title}
                </h2>
                {node.summary && (
                  <p className="text-xs text-slate-600 line-clamp-3">{node.summary}</p>
                )}
                {node.tags.length > 0 && (
                  <div className="flex flex-wrap gap-1 pt-1">
                    {node.tags.slice(0, 5).map((t) => (
                      <span
                        key={t.id}
                        className="inline-flex items-center gap-1 rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-700"
                        style={
                          t.category_color
                            ? { borderLeft: `3px solid ${t.category_color}` }
                            : undefined
                        }
                      >
                        #{t.name}
                        {t.rating != null && (
                          <strong className="text-amber-600">{t.rating}</strong>
                        )}
                      </span>
                    ))}
                  </div>
                )}
              </div>
              <div className="border-t border-slate-100 px-4 py-2.5 flex items-center justify-between text-xs text-slate-500 bg-slate-50/50">
                <span className="inline-flex items-center gap-3">
                  <span className="inline-flex items-center gap-1">
                    <Paperclip className="h-3.5 w-3.5" /> {node.resource_count}
                  </span>
                  <span className="inline-flex items-center gap-1">
                    <Link2 className="h-3.5 w-3.5" /> {node.link_count}
                  </span>
                </span>
                <span>{new Date(node.updated_at_utc).toLocaleDateString()}</span>
              </div>
            </Card>
          ))}
        </div>
      )}

      {/* Create Modal */}
      {showCreate && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
          <Card className="w-full max-w-lg p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-semibold text-slate-900">新建节点</h2>
              <button
                type="button"
                onClick={() => setShowCreate(false)}
                className="text-slate-400 hover:text-slate-700 cursor-pointer"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <form onSubmit={handleCreateSubmit} className="space-y-3">
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div className="sm:col-span-2 space-y-1">
                  <label className="text-xs font-medium text-slate-600">标题</label>
                  <Input
                    required
                    placeholder="作品名、笔记标题或资产名称"
                    value={newTitle}
                    onChange={(e) => setNewTitle(e.target.value)}
                  />
                </div>
                <div className="space-y-1">
                  <label className="text-xs font-medium text-slate-600">节点类型</label>
                  <select
                    className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm"
                    value={newTypeKey}
                    onChange={(e) => setNewTypeKey(e.target.value)}
                  >
                    {schemas.map((s) => (
                      <option key={s.type_key} value={s.type_key}>
                        {s.display_name}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-600">简介</label>
                <Input
                  placeholder="一句话摘要"
                  value={newSummary}
                  onChange={(e) => setNewSummary(e.target.value)}
                />
              </div>
              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-600">
                  Markdown 正文（支持 [[目标节点]] 或 [[目标节点|关系]] 双链）
                </label>
                <Textarea
                  rows={4}
                  placeholder="写下你的评价或笔记，支持 [[双链引用]]..."
                  value={newBody}
                  onChange={(e) => setNewBody(e.target.value)}
                />
              </div>
              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-600">标签（逗号分隔）</label>
                <Input
                  placeholder="例如：科幻, 必看, OST"
                  value={newTags}
                  onChange={(e) => setNewTags(e.target.value)}
                />
              </div>
              {createError && (
                <p className="text-xs text-rose-600">{createError}</p>
              )}
              <div className="flex justify-end gap-2 pt-2">
                <Button type="button" variant="outline" onClick={() => setShowCreate(false)}>
                  取消
                </Button>
                <Button type="submit" disabled={createMutation.isPending}>
                  {createMutation.isPending ? "创建中..." : "创建并打开"}
                </Button>
              </div>
            </form>
          </Card>
        </div>
      )}
    </div>
  );
}
