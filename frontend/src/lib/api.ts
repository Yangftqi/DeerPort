/** Typed REST API client for DeerPort v2 (HttpOnly session cookie). */

export class ApiError extends Error {
  status: number;
  code: string;
  details: Record<string, unknown>;

  constructor(
    status: number,
    code: string,
    message: string,
    details: Record<string, unknown> = {}
  ) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (!(init.body instanceof FormData) && init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const res = await fetch(path, {
    ...init,
    credentials: "include",
    headers,
  });
  if (res.status === 204) {
    return undefined as T;
  }
  const text = await res.text();
  let data: Record<string, unknown> = {};
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { message: text };
    }
  }
  if (!res.ok) {
    throw new ApiError(
      res.status,
      String(data.code ?? "HTTP_ERROR"),
      String(data.message ?? data.detail ?? res.statusText),
      (data.details as Record<string, unknown>) ?? {}
    );
  }
  return data as T;
}

// --- Types ---

export interface AuthStatus {
  initialized: boolean;
  authenticated: boolean;
  lan_mode: boolean;
  host_open_available?: boolean;
  available_scopes: string[];
  actor: { actor_type: string; actor_id: string; scopes: string[] } | null;
}

export interface ApiTokenItem {
  id: string;
  name: string;
  token_prefix: string;
  scopes: string[];
  expires_at_utc: string | null;
  revoked_at_utc: string | null;
  last_used_at_utc: string | null;
  created_at_utc: string;
  raw_token?: string;
}

export interface FieldSchemaSpec {
  type:
    | "text"
    | "number"
    | "boolean"
    | "date"
    | "enum"
    | "rating"
    | "multi_rating"
    | "external_id"
    | "string_list"
    | "json";
  label?: string;
  required?: boolean;
  options?: string[];
  min?: number;
  max?: number;
}

export interface NodeTypeSchemaItem {
  type_key: string;
  display_name: string;
  icon: string;
  owner_plugin: string | null;
  fields_schema: Record<string, FieldSchemaSpec>;
  is_builtin: boolean;
  updated_at_utc: string;
}

export interface TagCategoryItem {
  id: string;
  name: string;
  color: string;
  sort_order: number;
  tag_count: number;
}

export interface TagItem {
  id: string;
  name: string;
  slug: string;
  category_id: string | null;
  category_name?: string | null;
  category_color?: string | null;
  rating?: number | null;
}

export interface NodeLinkItem {
  id: string;
  source_node_id: string;
  source_title: string;
  target_node_id: string;
  target_title: string;
  relation_type: string;
  metadata: Record<string, unknown>;
  origin: string;
  created_at_utc: string;
}

export interface ResourceItem {
  id: string;
  storage_mode: "linked" | "managed";
  root_id: string | null;
  normalized_rel_path: string;
  display_name: string;
  sha256: string;
  mime_type: string;
  size_bytes: number;
  availability: string;
  parsed_metadata: Record<string, unknown>;
  has_thumbnail: boolean;
  is_executable?: boolean;
  role?: string;
  sort_order?: number;
  deduplicated?: boolean;
  inbox_node_id?: string | null;
  created_at_utc: string;
}

export interface NodeSummary {
  id: string;
  type_key: string;
  title: string;
  summary: string;
  properties: Record<string, unknown>;
  lifecycle_state: "inbox" | "active" | "archived";
  cover_resource_id: string | null;
  cover_portrait_resource_id: string | null;
  icon_resource_id: string | null;
  tags: TagItem[];
  average_tag_rating: number | null;
  rated_tag_count: number;
  resource_count: number;
  link_count: number;
  created_at_utc: string;
  updated_at_utc: string;
}

export interface NodeDetail extends NodeSummary {
  markdown_body: string;
  outgoing_links: NodeLinkItem[];
  incoming_links: NodeLinkItem[];
  resources: ResourceItem[];
}

export interface ProposalItem {
  id: string;
  action_type: string;
  target_node_id: string | null;
  payload: Record<string, unknown>;
  diff_preview: Record<string, unknown>;
  status: "pending" | "approved" | "rejected";
  source_actor: string;
  rationale: string;
  created_at_utc: string;
  reviewed_at_utc: string | null;
}

export interface AuditLogItem {
  id: string;
  actor_type: string;
  actor_id: string;
  action: string;
  entity_type: string;
  entity_id: string;
  before_snapshot: Record<string, unknown> | null;
  after_snapshot: Record<string, unknown> | null;
  proposal_id: string | null;
  created_at_utc: string;
}

export interface LibraryRootItem {
  id: string;
  name: string;
  enabled: boolean;
  online: boolean;
  created_at_utc: string;
}

export interface PluginItem {
  plugin_id: string;
  name: string;
  version: string;
  description: string;
  runtime: string;
  builtin: boolean;
  enabled: boolean;
  status: string;
  error: string | null;
  permissions: string[];
  capabilities: Array<{ type: string; id: string; title: string; description?: string }>;
  config_schema: Record<string, unknown>;
  config: Record<string, unknown>;
  ui_slots: Array<{
    slot: string;
    mode: "json_schema" | "sandbox_iframe";
    title: string;
    entry_url?: string | null;
    schema_def?: Record<string, unknown>;
  }>;
}

export interface LlmProviderItem {
  id: string;
  name: string;
  provider_type: "openai_compatible" | "gemini" | "ollama";
  base_url: string;
  has_api_key: boolean;
  api_key_masked: string | null;
  default_model: string;
  timeout_seconds: number;
  enabled: boolean;
  created_at_utc: string;
  updated_at_utc: string;
}

export interface LlmRouteItem {
  task_type: "copilot_chat" | "fast_extract" | "vision_caption";
  provider_id: string | null;
  model_name: string;
  max_tokens: number;
  temperature: number;
  updated_at_utc: string | null;
}

export interface CopilotSessionItem {
  id: string;
  title: string;
  created_at_utc: string;
  updated_at_utc: string;
}

export interface CopilotMessageItem {
  id: string;
  session_id: string;
  role: "user" | "assistant";
  content: string;
  tool_trace: Array<{
    id: string;
    name: string;
    arguments: Record<string, unknown>;
    result_summary?: { mode?: string | null; error?: string | null };
  }>;
  referenced_node_id: string | null;
  created_at_utc: string;
}

export interface GraphNodeItem {
  id: string;
  title: string;
  type_key: string;
  lifecycle_state: "inbox" | "active" | "archived";
  icon_resource_id: string | null;
  cover_resource_id: string | null;
  average_tag_rating: number | null;
  degree: number;
}

export interface GraphEdgeItem {
  id: string;
  source: string;
  target: string;
  relation_type: string;
  origin: string;
}

export interface GraphResponse {
  nodes: GraphNodeItem[];
  edges: GraphEdgeItem[];
  truncated: boolean;
  total_matched: number;
  center_node_id: string | null;
  depth: number;
}

// --- API Methods ---

export const api = {
  // Auth
  getAuthStatus: () => request<AuthStatus>("/api/v1/auth/status"),
  setupPasscode: (passcode: string) =>
    request<{ initialized: boolean; authenticated: boolean }>("/api/v1/auth/setup", {
      method: "POST",
      body: JSON.stringify({ passcode }),
    }),
  login: (passcode: string) =>
    request<{ authenticated: boolean }>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ passcode }),
    }),
  logout: () => request<{ authenticated: boolean }>("/api/v1/auth/logout", { method: "POST" }),
  listTokens: () => request<{ items: ApiTokenItem[] }>("/api/v1/auth/tokens"),
  createToken: (body: { name: string; scopes: string[]; expires_in_days?: number | null }) =>
    request<ApiTokenItem>("/api/v1/auth/tokens", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  revokeToken: (tokenId: string) =>
    request<ApiTokenItem>(`/api/v1/auth/tokens/${tokenId}`, { method: "DELETE" }),

  // Schemas & Tags
  listSchemas: () => request<{ items: NodeTypeSchemaItem[] }>("/api/v1/schemas"),
  upsertSchema: (body: {
    type_key: string;
    display_name: string;
    icon: string;
    fields_schema: Record<string, FieldSchemaSpec>;
  }) =>
    request<NodeTypeSchemaItem>("/api/v1/schemas", {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  listTagCategories: () => request<{ items: TagCategoryItem[] }>("/api/v1/tags/categories"),
  createTagCategory: (body: { name: string; color?: string; sort_order?: number }) =>
    request<TagCategoryItem>("/api/v1/tags/categories", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  deleteTagCategory: (categoryId: string) =>
    request<void>(`/api/v1/tags/categories/${categoryId}`, { method: "DELETE" }),
  listTags: () => request<{ items: TagItem[] }>("/api/v1/tags"),

  // Nodes & Links
  listNodes: (params: {
    q?: string;
    type_key?: string;
    lifecycle_state?: string;
    tag?: string;
    rating_min?: number;
    rating_max?: number;
    sort?: string;
    page?: number;
    page_size?: number;
  }) => {
    const qs = new URLSearchParams();
    if (params.q) qs.set("q", params.q);
    if (params.type_key) qs.set("type_key", params.type_key);
    if (params.lifecycle_state) qs.set("lifecycle_state", params.lifecycle_state);
    if (params.tag) qs.set("tag", params.tag);
    if (params.rating_min !== undefined) qs.set("rating_min", String(params.rating_min));
    if (params.rating_max !== undefined) qs.set("rating_max", String(params.rating_max));
    if (params.sort) qs.set("sort", params.sort);
    if (params.page) qs.set("page", String(params.page));
    if (params.page_size) qs.set("page_size", String(params.page_size));
    return request<{
      items: NodeSummary[];
      total: number;
      page: number;
      page_size: number;
      has_more: boolean;
    }>(`/api/v1/nodes?${qs.toString()}`);
  },
  getGraph: (params: {
    q?: string;
    type_key?: string;
    lifecycle_state?: string;
    tag?: string;
    rating_min?: number;
    rating_max?: number;
    center_node_id?: string | null;
    depth?: number;
    max_nodes?: number;
  }) => {
    const qs = new URLSearchParams();
    if (params.q) qs.set("q", params.q);
    if (params.type_key) qs.set("type_key", params.type_key);
    if (params.lifecycle_state) qs.set("lifecycle_state", params.lifecycle_state);
    if (params.tag) qs.set("tag", params.tag);
    if (params.rating_min !== undefined) qs.set("rating_min", String(params.rating_min));
    if (params.rating_max !== undefined) qs.set("rating_max", String(params.rating_max));
    if (params.center_node_id) qs.set("center_node_id", params.center_node_id);
    if (params.depth) qs.set("depth", String(params.depth));
    if (params.max_nodes) qs.set("max_nodes", String(params.max_nodes));
    return request<GraphResponse>(`/api/v1/graph?${qs.toString()}`);
  },
  getNode: (nodeId: string) => request<NodeDetail>(`/api/v1/nodes/${nodeId}`),
  createNode: (body: {
    type_key: string;
    title: string;
    summary?: string;
    markdown_body?: string;
    properties?: Record<string, unknown>;
    lifecycle_state?: string;
    tags?: string[];
  }) =>
    request<NodeDetail>("/api/v1/nodes", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateNode: (
    nodeId: string,
    body: {
      title?: string;
      summary?: string;
      markdown_body?: string;
      properties?: Record<string, unknown>;
      merge_properties?: boolean;
      lifecycle_state?: string;
      tags?: string[];
      cover_resource_id?: string | null;
      clear_cover?: boolean;
      cover_portrait_resource_id?: string | null;
      clear_cover_portrait?: boolean;
      icon_resource_id?: string | null;
      clear_icon?: boolean;
    }
  ) =>
    request<NodeDetail>(`/api/v1/nodes/${nodeId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  setNodeVisuals: (
    nodeId: string,
    body: {
      cover_resource_id?: string | null;
      clear_cover?: boolean;
      cover_portrait_resource_id?: string | null;
      clear_cover_portrait?: boolean;
      icon_resource_id?: string | null;
      clear_icon?: boolean;
    }
  ) =>
    request<NodeDetail>(`/api/v1/nodes/${nodeId}/visuals`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  deleteNode: (nodeId: string) =>
    request<void>(`/api/v1/nodes/${nodeId}`, { method: "DELETE" }),
  upsertNodeTagRating: (
    nodeId: string,
    body: { name: string; rating?: number | null; category_id?: string | null }
  ) =>
    request<NodeDetail>(`/api/v1/nodes/${nodeId}/tags`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  removeNodeTag: (nodeId: string, tagId: string) =>
    request<NodeDetail>(`/api/v1/nodes/${nodeId}/tags/${tagId}`, {
      method: "DELETE",
    }),
  createLink: (body: {
    source_node_id: string;
    target_node_id: string;
    relation_type: string;
  }) =>
    request<NodeLinkItem>("/api/v1/links", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  deleteLink: (linkId: string) =>
    request<void>(`/api/v1/links/${linkId}`, { method: "DELETE" }),

  // Roots & Resources
  listRoots: () => request<{ items: LibraryRootItem[] }>("/api/v1/roots"),
  addRoot: (body: { name: string; abs_path: string }) =>
    request<LibraryRootItem>("/api/v1/roots", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  deleteRoot: (rootId: string) =>
    request<void>(`/api/v1/roots/${rootId}`, { method: "DELETE" }),
  browseRoot: (rootId: string, relPath = "", limit = 200, offset = 0) =>
    request<{
      root_id: string;
      root_name: string;
      rel_path: string;
      offset: number;
      next_offset: number | null;
      total_entries: number;
      truncated: boolean;
      entries: Array<{
        name: string;
        rel_path: string;
        is_dir: boolean;
        size_bytes: number;
        mime_type: string | null;
      }>;
    }>(
      `/api/v1/roots/${rootId}/browse?rel_path=${encodeURIComponent(relPath)}&limit=${limit}&offset=${offset}`
    ),
  detachResource: (resourceId: string, nodeId: string) =>
    request<void>(`/api/v1/resources/${resourceId}/nodes/${nodeId}`, {
      method: "DELETE",
    }),
  uploadResource: (file: File, nodeId?: string, role = "primary") => {
    const fd = new FormData();
    fd.append("file", file);
    if (nodeId) fd.append("node_id", nodeId);
    fd.append("role", role);
    return request<ResourceItem>("/api/v1/resources/upload", {
      method: "POST",
      body: fd,
    });
  },
  linkLocalFile: (body: { root_id: string; rel_path: string; node_id?: string; role?: string }) =>
    request<ResourceItem>("/api/v1/resources/link", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  previewDeleteResource: (resourceId: string) =>
    request<{
      resource_id: string;
      display_name: string;
      storage_mode: string;
      size_bytes: number;
      shared_node_count: number;
      referencing_nodes: Array<{ id: string; title: string }>;
    }>(`/api/v1/resources/${resourceId}/delete/preview`, { method: "POST" }),
  deleteResource: (
    resourceId: string,
    body: { delete_physical_file: boolean; confirmed: boolean; acknowledge_shared?: boolean }
  ) =>
    request<{ deleted_resource_id: string; physical_deleted: boolean; trash_location: string | null }>(
      `/api/v1/resources/${resourceId}/delete`,
      { method: "POST", body: JSON.stringify(body) }
    ),
  hostOpenResource: (resourceId: string, revealInFolder = false) =>
    request<{ status: string }>(`/api/v1/resources/${resourceId}/host-open`, {
      method: "POST",
      body: JSON.stringify({ reveal_in_folder: revealInFolder }),
    }),

  // Proposals & Audit
  listProposals: (status = "pending") =>
    request<{ items: ProposalItem[] }>(`/api/v1/proposals?status=${encodeURIComponent(status)}`),
  approveProposal: (proposalId: string) =>
    request<ProposalItem>(`/api/v1/proposals/${proposalId}/approve`, { method: "POST" }),
  batchApproveProposals: (proposalIds: string[]) =>
    request<{ approved: string[]; failed: Array<{ proposal_id: string; error: string }> }>(
      "/api/v1/proposals/batch-approve",
      { method: "POST", body: JSON.stringify({ proposal_ids: proposalIds }) }
    ),
  rejectProposal: (proposalId: string) =>
    request<ProposalItem>(`/api/v1/proposals/${proposalId}/reject`, { method: "POST" }),
  listAuditLogs: (limit = 40) =>
    request<{ items: AuditLogItem[] }>(`/api/v1/audit-logs?limit=${limit}`),
  rollbackAuditLog: (auditId: string, force = false) =>
    request<Record<string, unknown>>(
      `/api/v1/audit-logs/${auditId}/rollback${force ? "?force=true" : ""}`,
      { method: "POST" }
    ),

  // Plugins
  listPlugins: () =>
    request<{
      items: PluginItem[];
      dead_letters: Array<{
        event_name: string;
        plugin_id: string;
        error: string;
        timestamp_utc: string;
      }>;
    }>("/api/v1/plugins"),
  updatePlugin: (pluginId: string, body: { enabled?: boolean; config?: Record<string, unknown> }) =>
    request<PluginItem>(`/api/v1/plugins/${pluginId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  runImporter: (pluginId: string, capabilityId: string, params: Record<string, unknown>) =>
    request<Record<string, unknown>>(
      `/api/v1/plugins/${pluginId}/importers/${capabilityId}/run`,
      { method: "POST", body: JSON.stringify({ params }) }
    ),

  // BYOK LLM Providers, Routes & Copilot
  listLlmProviders: () => request<{ items: LlmProviderItem[] }>("/api/v1/llm/providers"),
  createLlmProvider: (body: {
    name: string;
    provider_type: "openai_compatible" | "gemini" | "ollama";
    base_url?: string | null;
    api_key?: string | null;
    default_model: string;
    timeout_seconds?: number;
    enabled?: boolean;
  }) =>
    request<LlmProviderItem>("/api/v1/llm/providers", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateLlmProvider: (
    providerId: string,
    body: {
      name?: string;
      base_url?: string;
      api_key?: string;
      clear_api_key?: boolean;
      default_model?: string;
      timeout_seconds?: number;
      enabled?: boolean;
    }
  ) =>
    request<LlmProviderItem>(`/api/v1/llm/providers/${providerId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  deleteLlmProvider: (providerId: string) =>
    request<void>(`/api/v1/llm/providers/${providerId}`, { method: "DELETE" }),
  testLlmProvider: (providerId: string) =>
    request<{ ok: boolean; provider_id: string; model: string; reply_preview: string }>(
      `/api/v1/llm/providers/${providerId}/test`,
      { method: "POST" }
    ),
  listLlmRoutes: () => request<{ items: LlmRouteItem[] }>("/api/v1/llm/routes"),
  upsertLlmRoute: (
    taskType: string,
    body: {
      provider_id: string | null;
      model_name?: string;
      max_tokens?: number;
      temperature?: number;
    }
  ) =>
    request<LlmRouteItem>(`/api/v1/llm/routes/${encodeURIComponent(taskType)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  listCopilotSessions: () =>
    request<{ items: CopilotSessionItem[] }>("/api/v1/copilot/sessions"),
  getCopilotMessages: (sessionId: string) =>
    request<{ items: CopilotMessageItem[] }>(
      `/api/v1/copilot/sessions/${sessionId}/messages`
    ),
  deleteCopilotSession: (sessionId: string) =>
    request<void>(`/api/v1/copilot/sessions/${sessionId}`, { method: "DELETE" }),
};
