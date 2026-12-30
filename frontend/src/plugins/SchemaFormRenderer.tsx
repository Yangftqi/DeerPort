import React, { useState, useEffect } from "react";
import { Button, Input } from "@/components/ui/primitives";

interface JsonSchemaProperty {
  type?: string;
  title?: string;
  description?: string;
  default?: unknown;
  items?: { type?: string };
  minimum?: number;
  maximum?: number;
}

interface SchemaFormProps {
  schema: Record<string, unknown>;
  value: Record<string, unknown>;
  onSubmit: (nextConfig: Record<string, unknown>) => void;
  saving?: boolean;
}

/** Declarative JSON Schema form renderer for plugin settings and Phase 1 ui_slots. */
export function SchemaFormRenderer({ schema, value, onSubmit, saving }: SchemaFormProps) {
  const propsDef = (schema.properties ?? {}) as Record<string, JsonSchemaProperty>;
  const [draft, setDraft] = useState<Record<string, unknown>>(value);

  useEffect(() => {
    setDraft(value);
  }, [value]);

  const keys = Object.keys(propsDef);
  if (keys.length === 0) {
    return <p className="text-xs text-slate-500">该插件无额外可配置项。</p>;
  }

  const handleSave = (e: React.FormEvent) => {
    e.preventDefault();
    onSubmit(draft);
  };

  return (
    <form onSubmit={handleSave} className="space-y-3">
      {keys.map((key) => {
        const spec = propsDef[key];
        const label = spec.title || key;
        const current = draft[key] ?? spec.default;

        if (spec.type === "boolean") {
          return (
            <label key={key} className="flex items-center justify-between gap-3 rounded-lg bg-slate-50 px-3 py-2">
              <span className="text-sm text-slate-700">{label}</span>
              <input
                type="checkbox"
                checked={Boolean(current)}
                onChange={(e) => setDraft((prev) => ({ ...prev, [key]: e.target.checked }))}
                className="h-4 w-4 accent-indigo-600"
              />
            </label>
          );
        }

        if (spec.type === "integer" || spec.type === "number") {
          return (
            <div key={key} className="space-y-1">
              <label className="text-xs font-medium text-slate-600">{label}</label>
              <Input
                type="number"
                min={spec.minimum}
                max={spec.maximum}
                value={current !== undefined && current !== null ? String(current) : ""}
                onChange={(e) => {
                  const num =
                    spec.type === "integer"
                      ? parseInt(e.target.value, 10)
                      : parseFloat(e.target.value);
                  setDraft((prev) => ({ ...prev, [key]: Number.isNaN(num) ? spec.default : num }));
                }}
              />
            </div>
          );
        }

        if (spec.type === "array" && spec.items?.type === "string") {
          const textVal = Array.isArray(current) ? current.join(", ") : "";
          return (
            <div key={key} className="space-y-1">
              <label className="text-xs font-medium text-slate-600">
                {label}（逗号分隔）
              </label>
              <Input
                value={textVal}
                onChange={(e) =>
                  setDraft((prev) => ({
                    ...prev,
                    [key]: e.target.value
                      .split(",")
                      .map((s) => s.trim())
                      .filter(Boolean),
                  }))
                }
              />
            </div>
          );
        }

        return (
          <div key={key} className="space-y-1">
            <label className="text-xs font-medium text-slate-600">{label}</label>
            <Input
              value={current !== undefined && current !== null ? String(current) : ""}
              onChange={(e) => setDraft((prev) => ({ ...prev, [key]: e.target.value }))}
            />
          </div>
        );
      })}
      <div className="pt-1">
        <Button type="submit" size="sm" disabled={saving}>
          {saving ? "保存中..." : "保存配置"}
        </Button>
      </div>
    </form>
  );
}

/** Reserved sandboxed iframe slot host (Phase 1 contract, Phase 3 full plugin views). */
export function PluginUiSlotHost({
  title,
  entryUrl,
}: {
  title: string;
  entryUrl: string;
}) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white overflow-hidden">
      <div className="border-b border-slate-100 px-3 py-2 text-xs font-medium text-slate-600">
        {title}
      </div>
      <iframe
        title={title}
        src={entryUrl}
        sandbox="allow-scripts"
        className="h-64 w-full border-0"
      />
    </div>
  );
}
