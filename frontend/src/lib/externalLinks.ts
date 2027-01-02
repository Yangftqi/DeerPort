/** Platform-agnostic external link, plugin-registered URI builder, and visual cover fallback helpers. */

import type { NodeSummary, PlatformSpecItem } from "@/lib/api";

export interface ExternalRefValue {
  platform: string;
  id: string;
  url?: string;
}

export interface ResolvedPlatformLaunch {
  platform_key: string;
  display_name: string;
  provider_plugin_id: string;
  uri: string;
  label: string;
}

export type GalleryAspect = "landscape" | "portrait";

const FORBIDDEN_SCHEMES = new Set([
  "javascript",
  "data",
  "vbscript",
  "file",
  "blob",
  "about",
  "cmd",
]);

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

function matchPlatformSpec(
  ext: ExternalRefValue,
  platforms: PlatformSpecItem[]
): PlatformSpecItem | null {
  const target = ext.platform.toLowerCase();
  for (const spec of platforms) {
    if (spec.platform_key.toLowerCase() !== target) continue;
    try {
      const re = new RegExp(`^(?:${spec.id_pattern})$`);
      if (!re.test(ext.id)) return null;
    } catch {
      return null;
    }
    return spec;
  }
  return null;
}

/** Validate a URI against http(s) or the allowed_schemes declared by a registered platform plugin. */
export function isAllowedProtocolUri(uri: string, allowedSchemes: string[]): boolean {
  const trimmed = uri.trim();
  if (!trimmed || /[\r\n\0]/.test(trimmed)) return false;
  const idx = trimmed.indexOf("://");
  if (idx <= 0) return false;
  const scheme = trimmed.slice(0, idx).toLowerCase();
  if (FORBIDDEN_SCHEMES.has(scheme)) return false;
  if (scheme === "http" || scheme === "https") {
    try {
      const u = new URL(trimmed);
      return Boolean(u.host);
    } catch {
      return false;
    }
  }
  return allowedSchemes.some((s) => s.toLowerCase() === scheme);
}

/** Resolve a platform launch URI strictly from currently enabled platform adapter plugins. */
export function resolvePlatformLaunch(
  ext: ExternalRefValue | null,
  platforms: PlatformSpecItem[]
): ResolvedPlatformLaunch | null {
  if (!ext || platforms.length === 0) return null;
  const spec = matchPlatformSpec(ext, platforms);
  if (!spec || !spec.launch_uri_template) return null;
  const uri = spec.launch_uri_template.replace("{id}", ext.id);
  if (!isAllowedProtocolUri(uri, spec.allowed_schemes)) return null;
  return {
    platform_key: spec.platform_key,
    display_name: spec.display_name,
    provider_plugin_id: spec.provider_plugin_id,
    uri,
    label: spec.launch_label || `通过 ${spec.display_name} 启动`,
  };
}

/** Return a validated http/https external URL (or plugin-declared store_url_template fallback). */
export function getSafeExternalHttpUrl(
  ext: ExternalRefValue | null,
  platforms: PlatformSpecItem[] = []
): string | null {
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
  const spec = matchPlatformSpec(ext, platforms);
  if (spec?.store_url_template) {
    const candidate = spec.store_url_template.replace("{id}", ext.id);
    try {
      const parsed = new URL(candidate);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.toString();
      }
    } catch {
      return null;
    }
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
