import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { ArrowUpDown, Columns3, Link2, Paperclip, Play, Star } from "lucide-react";
import type {
  LaunchTargetItem,
  NodeSummary,
  NodeTypeSchemaItem,
  PlatformSpecItem,
} from "@/lib/api";
import { parseExternalRef, resolvePlatformLaunch } from "@/lib/externalLinks";
import { Badge, Card } from "@/components/ui/primitives";

const TABLE_COLS_KEY = "deerport.table_columns";

type TableColKey = "type" | "rating" | "tags" | "props" | "counts" | "updated";

const DEFAULT_COLS: Record<TableColKey, boolean> = {
  type: true,
  rating: true,
  tags: true,
  props: true,
  counts: true,
  updated: true,
};

function loadCols(): Record<TableColKey, boolean> {
  try {
    const raw = window.localStorage.getItem(TABLE_COLS_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      return { ...DEFAULT_COLS, ...parsed };
    }
  } catch {
    // ignore storage errors
  }
  return DEFAULT_COLS;
}

function summarizeProps(node: NodeSummary, schema?: NodeTypeSchemaItem): string {
  const props = node.properties || {};
  const keys = schema
    ? Object.keys(schema.fields_schema).slice(0, 3)
    : ["category", "creator", "media_kind", "status"];
  const parts: string[] = [];
  for (const k of keys) {
    const v = props[k];
    if (v === undefined || v === null || v === "") continue;
    if (typeof v === "object") {
      const obj = v as Record<string, unknown>;
      if (obj.platform && obj.id) parts.push(`${String(obj.platform)}:${String(obj.id)}`);
    } else {
      parts.push(String(v));
    }
  }
  return parts.join(" · ") || "—";
}

export function NodesTableView({
  nodes,
  selectedSchema,
  platforms = [],
  hostOpenAvailable = false,
  onRequestExecLaunch,
  sort,
  onSortChange,
}: {
  nodes: NodeSummary[];
  selectedSchema?: NodeTypeSchemaItem;
  platforms?: PlatformSpecItem[];
  hostOpenAvailable?: boolean;
  onRequestExecLaunch?: (target: LaunchTargetItem) => void;
  sort: string;
  onSortChange: (nextSort: string) => void;
}) {
  const navigate = useNavigate();
  const [cols, setCols] = useState<Record<TableColKey, boolean>>(loadCols);
  const [showColMenu, setShowColMenu] = useState(false);

  const toggleCol = (key: TableColKey) => {
    setCols((prev) => {
      const next = { ...prev, [key]: !prev[key] };
      try {
        window.localStorage.setItem(TABLE_COLS_KEY, JSON.stringify(next));
      } catch {
        // ignore
      }
      return next;
    });
  };

  return (
    <Card className="overflow-visible">
      <div className="flex items-center justify-between px-4 py-2.5 border-b border-slate-100 bg-slate-50/70 rounded-t-xl text-xs">
        <span className="text-slate-600">高密度表格视图（共 {nodes.length} 条）</span>
        <div className="relative">
          <button
            type="button"
            onClick={() => setShowColMenu((v) => !v)}
            className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-slate-700 hover:bg-slate-50 cursor-pointer"
          >
            <Columns3 className="h-3.5 w-3.5" /> 自定义列
          </button>
          {showColMenu && (
            <div className="absolute right-0 mt-1 z-20 w-40 rounded-lg border border-slate-200 bg-white p-2 shadow-lg space-y-1">
              {(
                [
                  ["type", "类型"],
                  ["rating", "标签均分"],
                  ["tags", "标签"],
                  ["props", "动态属性"],
                  ["counts", "资源/双链"],
                  ["updated", "更新时间"],
                ] as Array<[TableColKey, string]>
              ).map(([key, label]) => (
                <label key={key} className="flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={cols[key]}
                    onChange={() => toggleCol(key)}
                  />
                  {label}
                </label>
              ))}
            </div>
          )}
        </div>
      </div>

      <div className="overflow-x-auto rounded-b-xl">
        <table className="w-full text-left text-xs border-collapse">
          <thead className="bg-slate-50 text-slate-500 border-b border-slate-200">
            <tr>
              <th className="px-3 py-2 font-medium">
                <button
                  type="button"
                  onClick={() => onSortChange("title_asc")}
                  aria-pressed={sort === "title_asc"}
                  className={`inline-flex items-center gap-1 cursor-pointer ${
                    sort === "title_asc"
                      ? "text-indigo-600 font-semibold"
                      : "hover:text-slate-900"
                  }`}
                >
                  名称 <ArrowUpDown className="h-3 w-3" />
                </button>
              </th>
              {cols.type && <th className="px-3 py-2 font-medium">类型</th>}
              {cols.rating && (
                <th className="px-3 py-2 font-medium">
                  <button
                    type="button"
                    onClick={() => onSortChange("rating_desc")}
                    aria-pressed={sort === "rating_desc"}
                    className={`inline-flex items-center gap-1 cursor-pointer ${
                      sort === "rating_desc"
                        ? "text-indigo-600 font-semibold"
                        : "hover:text-slate-900"
                    }`}
                  >
                    均分 <ArrowUpDown className="h-3 w-3" />
                  </button>
                </th>
              )}
              {cols.tags && <th className="px-3 py-2 font-medium">标签</th>}
              {cols.props && (
                <th className="px-3 py-2 font-medium">
                  {selectedSchema ? `${selectedSchema.display_name}属性` : "关键属性"}
                </th>
              )}
              {cols.counts && <th className="px-3 py-2 font-medium">资源/双链</th>}
              {cols.updated && (
                <th className="px-3 py-2 font-medium">
                  <button
                    type="button"
                    onClick={() => onSortChange("updated_desc")}
                    aria-pressed={sort === "updated_desc"}
                    className={`inline-flex items-center gap-1 cursor-pointer ${
                      sort === "updated_desc"
                        ? "text-indigo-600 font-semibold"
                        : "hover:text-slate-900"
                    }`}
                  >
                    更新 <ArrowUpDown className="h-3 w-3" />
                  </button>
                </th>
              )}
              <th className="px-3 py-2 font-medium text-right">快捷</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {nodes.map((node) => {
              const effectiveLaunch = node.default_launch_target;
              const fallbackPlatformLaunch =
                effectiveLaunch === undefined
                  ? resolvePlatformLaunch(parseExternalRef(node.properties), platforms)
                  : null;
              const visualId = node.icon_resource_id ?? node.cover_resource_id;
              return (
                <tr
                  key={node.id}
                  onClick={() => navigate(`/nodes/${node.id}`)}
                  className="hover:bg-indigo-50/40 cursor-pointer transition"
                >
                  <td className="px-3 py-2.5">
                    <div className="flex items-center gap-2 min-w-44">
                      {visualId && (
                        <img
                          src={`/api/v1/resources/${visualId}/stream`}
                          alt=""
                          loading="lazy"
                          className={`h-6 w-6 shrink-0 rounded border border-slate-200 bg-white ${
                            node.icon_resource_id ? "object-contain" : "object-cover"
                          }`}
                        />
                      )}
                      <div className="min-w-0">
                        <div className="font-medium text-slate-900 truncate max-w-64">
                          {node.title}
                        </div>
                        {node.summary && (
                          <div className="text-[11px] text-slate-500 truncate max-w-64">
                            {node.summary}
                          </div>
                        )}
                      </div>
                    </div>
                  </td>
                  {cols.type && (
                    <td className="px-3 py-2.5 whitespace-nowrap">
                      <Badge tone="indigo">{node.type_key}</Badge>
                    </td>
                  )}
                  {cols.rating && (
                    <td className="px-3 py-2.5 whitespace-nowrap">
                      {node.average_tag_rating !== null ? (
                        <span className="inline-flex items-center gap-0.5 font-medium text-amber-700">
                          <Star className="h-3 w-3 fill-amber-500 text-amber-500" />
                          {node.average_tag_rating.toFixed(1)}
                        </span>
                      ) : (
                        <span className="text-slate-400">—</span>
                      )}
                    </td>
                  )}
                  {cols.tags && (
                    <td className="px-3 py-2.5">
                      <div className="flex flex-wrap gap-1 max-w-56">
                        {node.tags.slice(0, 4).map((t) => (
                          <span
                            key={t.id}
                            className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-700"
                          >
                            #{t.name}
                          </span>
                        ))}
                      </div>
                    </td>
                  )}
                  {cols.props && (
                    <td className="px-3 py-2.5 text-slate-600 max-w-48 truncate">
                      {summarizeProps(node, selectedSchema)}
                    </td>
                  )}
                  {cols.counts && (
                    <td className="px-3 py-2.5 whitespace-nowrap text-slate-500">
                      <span className="inline-flex items-center gap-2">
                        <span className="inline-flex items-center gap-0.5">
                          <Paperclip className="h-3 w-3" /> {node.resource_count}
                        </span>
                        <span className="inline-flex items-center gap-0.5">
                          <Link2 className="h-3 w-3" /> {node.link_count}
                        </span>
                      </span>
                    </td>
                  )}
                  {cols.updated && (
                    <td className="px-3 py-2.5 whitespace-nowrap text-slate-500">
                      {new Date(node.updated_at_utc).toLocaleDateString()}
                    </td>
                  )}
                  <td
                    className="px-3 py-2.5 whitespace-nowrap text-right"
                    onClick={(e) => e.stopPropagation()}
                  >
                    {effectiveLaunch ? (
                      !effectiveLaunch.available ? (
                        <button
                          type="button"
                          disabled
                          title={effectiveLaunch.unavailable_reason ?? "启动目标不可用"}
                          className="inline-flex items-center gap-1 rounded bg-slate-100 px-2 py-1 text-[11px] font-medium text-slate-400 cursor-not-allowed"
                        >
                          <Play className="h-3 w-3" /> 不可用
                        </button>
                      ) : effectiveLaunch.target_type === "external_uri" && effectiveLaunch.uri ? (
                        <a
                          href={effectiveLaunch.uri}
                          title={effectiveLaunch.label}
                          className="inline-flex items-center gap-1 rounded bg-indigo-50 px-2 py-1 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100"
                        >
                          <Play className="h-3 w-3" /> {effectiveLaunch.label}
                        </a>
                      ) : effectiveLaunch.target_type === "linked_executable" &&
                        effectiveLaunch.resource_id ? (
                        <button
                          type="button"
                          disabled={!hostOpenAvailable}
                          title={
                            hostOpenAvailable
                              ? `启动: ${effectiveLaunch.label}`
                              : "仅限宿主机本机启动"
                          }
                          onClick={() => onRequestExecLaunch?.(effectiveLaunch)}
                          className={`inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] font-medium ${
                            hostOpenAvailable
                              ? "bg-indigo-50 text-indigo-700 hover:bg-indigo-100 cursor-pointer"
                              : "bg-slate-100 text-slate-400 cursor-not-allowed"
                          }`}
                        >
                          <Play className="h-3 w-3" /> {effectiveLaunch.label}
                        </button>
                      ) : (
                        <span className="text-slate-300">—</span>
                      )
                    ) : fallbackPlatformLaunch ? (
                      <a
                        href={fallbackPlatformLaunch.uri}
                        title={fallbackPlatformLaunch.label}
                        className="inline-flex items-center gap-1 rounded bg-indigo-50 px-2 py-1 text-[11px] font-medium text-indigo-700 hover:bg-indigo-100"
                      >
                        <Play className="h-3 w-3" /> {fallbackPlatformLaunch.display_name}
                      </a>
                    ) : (
                      <span className="text-slate-300">—</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
