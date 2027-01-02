/** Controlled external link, Steam protocol URI builder, and visual cover fallback helpers. */

import type { NodeSummary } from "@/lib/api";

export interface ExternalRefValue {
  platform: string;
  id: string;
  url?: string;
}

export type GalleryAspect = "landscape" | "portrait";

const EXECUTABLE_EXTS = new Set([
  ".exe",
  ".bat",
  ".cmd",
  ".com",
  ".scr",
  ".ps1",
  ".msi",
  ".msp",
  ".msc",
  ".lnk",
  ".pif",
  ".hta",
  ".vbs",
  ".vbe",
  ".wsf",
  ".wsh",
  ".jar",
  ".sh",
  ".appimage",
  ".command",
]);

export function isExecutableFilename(name: string): boolean {
  const dot = name.lastIndexOf(".");
  if (dot < 0) return false;
  return EXECUTABLE_EXTS.has(name.slice(dot).toLowerCase());
}

export function isExecutableResource(res: {
  display_name: string;
  normalized_rel_path?: string;
  is_executable?: boolean;
}): boolean {
  if (typeof res.is_executable === "boolean") {
    return res.is_executable;
  }
  return (
    isExecutableFilename(res.display_name) ||
    (Boolean(res.normalized_rel_path) && isExecutableFilename(res.normalized_rel_path!))
  );
}

export function parseExternalRef(
  properties: Record<string, unknown> | undefined
): ExternalRefValue | null {
  const raw = properties?.external_ref;
  if (!raw || typeof raw !== "object") return null;
  const obj = raw as Record<string, unknown>;
  const platform = typeof obj.platform === "string" ? obj.platform.trim() : "";
  const id =
    typeof obj.id === "string" || typeof obj.id === "number"
      ? String(obj.id).trim()
      : "";
  if (!platform || !id) return null;
  const url = typeof obj.url === "string" ? obj.url.trim() : undefined;
  return { platform, id, url: url || undefined };
}

/** Build a controlled steam://rungameid/<digits> launch URI only for verified Steam numeric AppIDs. */
export function buildSteamLaunchUri(ext: ExternalRefValue | null): string | null {
  if (!ext) return null;
  if (ext.platform.toLowerCase() !== "steam") return null;
  if (!/^\d+$/.test(ext.id)) return null;
  return `steam://rungameid/${ext.id}`;
}

/** Return a validated http/https external URL (or default Steam store page for numeric Steam AppIDs). */
export function getSafeExternalHttpUrl(ext: ExternalRefValue | null): string | null {
  if (!ext) return null;
  if (ext.url) {
    try {
      const parsed = new URL(ext.url);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.toString();
      }
    } catch {
      return null;
    }
    return null;
  }
  if (ext.platform.toLowerCase() === "steam" && /^\d+$/.test(ext.id)) {
    return `https://store.steampowered.com/app/${ext.id}/`;
  }
  return null;
}

/** Resolve card cover resource ID by aspect preference; never falls back to independent icon_resource_id. */
export function resolveCardCoverId(
  node: Pick<NodeSummary, "cover_resource_id" | "cover_portrait_resource_id">,
  aspect: GalleryAspect
): string | null {
  if (aspect === "portrait") {
    return node.cover_portrait_resource_id ?? node.cover_resource_id ?? null;
  }
  return node.cover_resource_id ?? node.cover_portrait_resource_id ?? null;
}
