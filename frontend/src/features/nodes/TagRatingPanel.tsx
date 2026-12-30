import React, { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Star, X } from "lucide-react";
import { api, type TagItem } from "@/lib/api";
import { Badge, Button, Card, Input } from "@/components/ui/primitives";

const SCORES = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10] as const;

interface TagRatingPanelProps {
  nodeId: string;
  tags: TagItem[];
  averageRating: number | null;
  ratedCount: number;
}

export function TagRatingPanel({
  nodeId,
  tags,
  averageRating,
  ratedCount,
}: TagRatingPanelProps) {
  const queryClient = useQueryClient();
  const [newTagName, setNewTagName] = useState("");
  const [newRating, setNewRating] = useState<string>("");
  const [selectedCategoryId, setSelectedCategoryId] = useState<string>("");

  const categoriesQuery = useQuery({
    queryKey: ["tag-categories"],
    queryFn: api.listTagCategories,
  });

  const allTagsQuery = useQuery({
    queryKey: ["tags"],
    queryFn: api.listTags,
  });

  const upsertMutation = useMutation({
    mutationFn: (body: { name: string; rating: number | null; category_id?: string | null }) =>
      api.upsertNodeTagRating(nodeId, body),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["node", nodeId] });
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
      queryClient.invalidateQueries({ queryKey: ["tags"] });
    },
  });

  const removeMutation = useMutation({
    mutationFn: (tagId: string) => api.removeNodeTag(nodeId, tagId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["node", nodeId] });
      queryClient.invalidateQueries({ queryKey: ["nodes"] });
    },
  });

  const handleAddTag = (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = newTagName.trim();
    if (!cleaned) return;
    const parsedRating = newRating ? Number(newRating) : null;
    upsertMutation.mutate(
      {
        name: cleaned,
        rating: parsedRating,
        category_id: selectedCategoryId || null,
      },
      {
        onSuccess: () => {
          setNewTagName("");
          setNewRating("");
        },
      }
    );
  };

  const existingNames = new Set(tags.map((t) => t.name.toLowerCase()));
  const suggestions = (allTagsQuery.data?.items ?? [])
    .filter((t) => !existingNames.has(t.name.toLowerCase()))
    .slice(0, 8);

  return (
    <Card className="p-4 space-y-3.5">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-slate-900 inline-flex items-center gap-1.5">
          <Star className="h-4 w-4 text-amber-500 fill-amber-400" />
          标签与维度评分
        </h2>
        {averageRating !== null ? (
          <Badge tone="amber">
            均分 {averageRating.toFixed(1)} / 10（{ratedCount} 项）
          </Badge>
        ) : (
          <span className="text-[11px] text-slate-400">尚未打分</span>
        )}
      </div>

      {/* Existing Tags with 1..10 Interactive Rating Bar */}
      {tags.length === 0 ? (
        <p className="text-xs text-slate-500">
          暂无标签。添加标签后可为每个标签单独评 1~10 分（如「剧情 9」「音乐 10」）。
        </p>
      ) : (
        <div className="space-y-2.5">
          {tags.map((tag) => {
            const accent = tag.category_color || "#6366f1";
            return (
              <div
                key={tag.id}
                className="rounded-lg border border-slate-200 bg-slate-50/70 p-2.5 space-y-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 min-w-0">
                    <span
                      className="h-2.5 w-2.5 rounded-full shrink-0"
                      style={{ backgroundColor: accent }}
                    />
                    <span className="text-xs font-semibold text-slate-800 truncate">
                      #{tag.name}
                    </span>
                    {tag.category_name && (
                      <span className="text-[10px] text-slate-500 bg-white border border-slate-200 rounded px-1.5 py-0.5">
                        {tag.category_name}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {tag.rating != null && (
                      <button
                        type="button"
                        onClick={() =>
                          upsertMutation.mutate({ name: tag.name, rating: null })
                        }
                        className="text-[11px] text-slate-400 hover:text-slate-700 cursor-pointer"
                        title="清除此标签评分"
                      >
                        清分
                      </button>
                    )}
                    <button
                      type="button"
                      aria-label={`移除标签 ${tag.name}`}
                      onClick={() => removeMutation.mutate(tag.id)}
                      className="text-slate-400 hover:text-rose-600 cursor-pointer"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>

                {/* 1~10 Clickable Scale */}
                <div className="grid grid-cols-10 gap-1" role="group" aria-label={`${tag.name} 评分`}>
                  {SCORES.map((score) => {
                    const active = tag.rating === score;
                    const filled = tag.rating != null && score <= tag.rating;
                    return (
                      <button
                        key={score}
                        type="button"
                        disabled={upsertMutation.isPending}
                        onClick={() =>
                          upsertMutation.mutate({
                            name: tag.name,
                            rating: active ? null : score,
                          })
                        }
                        className={`h-6 rounded text-[11px] font-semibold transition cursor-pointer ${
                          active
                            ? "bg-amber-500 text-white shadow-xs ring-1 ring-amber-600"
                            : filled
                              ? "bg-amber-100 text-amber-800 hover:bg-amber-200"
                              : "bg-white text-slate-500 border border-slate-200 hover:border-amber-300 hover:text-amber-700"
                        }`}
                      >
                        {score}
                      </button>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Add New Tag + Optional Score */}
      <form onSubmit={handleAddTag} className="space-y-2 pt-2 border-t border-slate-100">
        <div className="flex gap-1.5">
          <Input
            className="text-xs"
            placeholder="输入标签名，如：音乐 / 剧情 / 氛围"
            value={newTagName}
            onChange={(e) => setNewTagName(e.target.value)}
          />
          <select
            aria-label="初始评分"
            className="rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs text-slate-700 shrink-0"
            value={newRating}
            onChange={(e) => setNewRating(e.target.value)}
          >
            <option value="">不打分</option>
            {SCORES.map((s) => (
              <option key={s} value={String(s)}>
                {s} 分
              </option>
            ))}
          </select>
        </div>
        <div className="flex gap-1.5">
          <select
            aria-label="标签分类"
            className="flex-1 rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-xs text-slate-700"
            value={selectedCategoryId}
            onChange={(e) => setSelectedCategoryId(e.target.value)}
          >
            <option value="">默认无分类</option>
            {(categoriesQuery.data?.items ?? []).map((cat) => (
              <option key={cat.id} value={cat.id}>
                {cat.name}
              </option>
            ))}
          </select>
          <Button type="submit" size="sm" disabled={!newTagName.trim() || upsertMutation.isPending}>
            <Plus className="h-3.5 w-3.5" /> 添加
          </Button>
        </div>
      </form>

      {suggestions.length > 0 && (
        <div className="flex flex-wrap gap-1 pt-1">
          {suggestions.map((s) => (
            <button
              key={s.id}
              type="button"
              onClick={() => upsertMutation.mutate({ name: s.name, rating: null })}
              className="rounded-full bg-slate-100 hover:bg-indigo-50 hover:text-indigo-700 px-2 py-0.5 text-[11px] text-slate-600 cursor-pointer transition"
            >
              + #{s.name}
            </button>
          ))}
        </div>
      )}
    </Card>
  );
}
