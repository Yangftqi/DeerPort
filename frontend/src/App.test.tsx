import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { formatBytes } from "@/lib/utils";
import { SchemaFormRenderer } from "@/plugins/SchemaFormRenderer";
import { LoginPage } from "@/features/auth/LoginPage";
import { TagRatingPanel } from "@/features/nodes/TagRatingPanel";
import { AppShell } from "@/app/App";
import { InboxPage } from "@/features/inbox/InboxPage";
import { SettingsPage } from "@/features/settings/SettingsPage";
import { NodesPage } from "@/features/nodes/NodesPage";
import { NodeDetailPage } from "@/features/nodes/NodeDetailPage";
import { api, ApiError } from "@/lib/api";
import {
  getSafeExternalHttpUrl,
  isExecutableResource,
  resolveCardCoverId,
  resolvePlatformLaunch,
} from "@/lib/externalLinks";
import { streamSsePost, type SseEvent } from "@/lib/sse";

describe("DeerPort Phase 1 Frontend Units", () => {
  it("formats byte sizes cleanly", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(1024)).toBe("1.00 KB");
    expect(formatBytes(5 * 1024 * 1024)).toBe("5.00 MB");
  });

  it("renders JSON Schema plugin config form and submits updated values", () => {
    const onSubmit = vi.fn();
    render(
      <SchemaFormRenderer
        schema={{
          type: "object",
          properties: {
            auto_extract_thumbnail: {
              type: "boolean",
              title: "自动提取图片缩略图",
              default: true,
            },
            max_files_per_scan: {
              type: "integer",
              title: "单次扫描最大文件数",
              default: 200,
            },
          },
        }}
        value={{ auto_extract_thumbnail: true, max_files_per_scan: 100 }}
        onSubmit={onSubmit}
      />
    );

    expect(screen.getByText("自动提取图片缩略图")).toBeInTheDocument();
    const numInput = screen.getByDisplayValue("100");
    fireEvent.change(numInput, { target: { value: "250" } });
    fireEvent.click(screen.getByRole("button", { name: "保存配置" }));

    expect(onSubmit).toHaveBeenCalledWith({
      auto_extract_thumbnail: true,
      max_files_per_scan: 250,
    });
  });

  it("validates mismatched passcodes on first-time setup", () => {
    render(
      <LoginPage initialized={false} lanMode={false} onAuthenticated={vi.fn()} />
    );

    expect(screen.getByText("Local-First 本地优先")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("设置口令"), { target: { value: "abcd1234" } });
    fireEvent.change(screen.getByLabelText("确认口令"), { target: { value: "different" } });
    fireEvent.click(screen.getByRole("button", { name: /初始化口令并进入/ }));

    expect(screen.getByText("两次输入的口令不一致")).toBeInTheDocument();
  });

  it("renders per-tag 1-10 rating scale and calls upsertNodeTagRating on click", async () => {
    const spy = vi.spyOn(api, "upsertNodeTagRating").mockResolvedValue({} as never);
    vi.spyOn(api, "listTagCategories").mockResolvedValue({ items: [] });
    vi.spyOn(api, "listTags").mockResolvedValue({ items: [] });

    const qc = new QueryClient();
    render(
      <QueryClientProvider client={qc}>
        <TagRatingPanel
          nodeId="node-1"
          averageRating={9}
          ratedCount={1}
          tags={[
            {
              id: "t1",
              name: "音乐",
              slug: "音乐",
              category_id: null,
              category_name: "视听维度",
              category_color: "#f59e0b",
              rating: 9,
            },
          ]}
        />
      </QueryClientProvider>
    );

    expect(screen.getByText("均分 9.0 / 10（1 项）")).toBeInTheDocument();
    expect(screen.getByText("#音乐")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "10" }));
    await waitFor(() => {
      expect(spy).toHaveBeenCalledWith("node-1", { name: "音乐", rating: 10 });
    });
  });

  it("clears stale rollback conflict card when a later rollback fails with non-conflict error", async () => {
    vi.spyOn(api, "listProposals").mockResolvedValue({ items: [] });
    vi.spyOn(api, "listNodes").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 100,
      has_more: false,
    });
    vi.spyOn(api, "listAuditLogs").mockResolvedValue({
      items: [
        {
          id: "audit-a",
          actor_type: "user",
          actor_id: "owner",
          action: "node.create",
          entity_type: "node",
          entity_id: "node-a",
          before_snapshot: null,
          after_snapshot: { title: "A" },
          proposal_id: null,
          created_at_utc: "2026-12-31T00:00:00Z",
        },
        {
          id: "audit-b",
          actor_type: "user",
          actor_id: "owner",
          action: "node.update",
          entity_type: "node",
          entity_id: "node-b",
          before_snapshot: { summary: "old" },
          after_snapshot: { summary: "new" },
          proposal_id: null,
          created_at_utc: "2026-12-31T00:01:00Z",
        },
      ],
    });

    const rbSpy = vi
      .spyOn(api, "rollbackAuditLog")
      .mockRejectedValueOnce(
        new ApiError(409, "ROLLBACK_CONFLICT", "Node A edited after creation", {
          entity_id: "node-a",
          destructive_delete: true,
          conflicts: [{ field: "title" }],
        })
      )
      .mockRejectedValueOnce(new ApiError(404, "NOT_FOUND", "Node B no longer exists"));

    const qc = new QueryClient();
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <InboxPage />
        </MemoryRouter>
      </QueryClientProvider>
    );

    fireEvent.click(await screen.findByRole("button", { name: /审计与回滚/ }));
    const buttons = await screen.findAllByRole("button", { name: /一键回滚/ });

    // Click A -> shows destructive conflict card for node-a / audit-a
    fireEvent.click(buttons[0]);
    expect(await screen.findByText(/目标实体：node-a · 审计记录：audit-a/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "确认强制删除节点" })).toBeInTheDocument();

    // Click B (fails 404) -> old node-a confirmation card MUST disappear and error banner appears
    fireEvent.click(buttons[1]);
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "确认强制删除节点" })).not.toBeInTheDocument();
    });
    expect(screen.getByText(/回滚失败：Node B no longer exists/)).toBeInTheDocument();
    expect(rbSpy).toHaveBeenCalledTimes(2);
  });

  it("resolves platform launches strictly from active plugin specs, enforces URL safety, and preserves cover fallback", () => {
    const steamSpec = {
      platform_key: "steam",
      display_name: "Steam",
      provider_plugin_id: "deerport.builtin.steam-local-importer",
      allowed_schemes: ["steam"],
      launch_uri_template: "steam://rungameid/{id}",
      store_url_template: "https://store.steampowered.com/app/{id}/",
      id_pattern: "^[0-9]+$",
      launch_label: "通过 Steam 启动",
    };
    const gogSpec = {
      platform_key: "gog",
      display_name: "GOG Galaxy",
      provider_plugin_id: "community.gog-adapter",
      allowed_schemes: ["goggalaxy"],
      launch_uri_template: "goggalaxy://openGameView/{id}",
      store_url_template: "https://www.gog.com/game/{id}",
      id_pattern: "^[0-9]+$",
      launch_label: "通过 GOG 启动",
    };

    expect(resolvePlatformLaunch({ platform: "steam", id: "294100" }, [steamSpec])?.uri).toBe(
      "steam://rungameid/294100"
    );
    expect(resolvePlatformLaunch({ platform: "steam", id: "294100/evil" }, [steamSpec])).toBeNull();
    // S2-R1-1: Unanchored id_pattern "[0-9]+" must enforce full-string matching (rejecting "294100abc")
    const unanchoredSpec = { ...steamSpec, id_pattern: "[0-9]+" };
    expect(resolvePlatformLaunch({ platform: "steam", id: "294100" }, [unanchoredSpec])?.uri).toBe(
      "steam://rungameid/294100"
    );
    expect(resolvePlatformLaunch({ platform: "steam", id: "294100abc" }, [unanchoredSpec])).toBeNull();
    // When Steam plugin is disabled (not in active platforms), Steam launch resolves to null
    expect(resolvePlatformLaunch({ platform: "steam", id: "294100" }, [gogSpec])).toBeNull();
    // Any other enabled platform adapter plugin works identically without core hardcoding
    expect(resolvePlatformLaunch({ platform: "gog", id: "12345" }, [gogSpec])?.uri).toBe(
      "goggalaxy://openGameView/12345"
    );

    expect(
      getSafeExternalHttpUrl(
        {
          platform: "steam",
          id: "294100",
          url: "javascript:alert(1)",
        },
        [steamSpec]
      )
    ).toBeNull();
    expect(
      getSafeExternalHttpUrl(
        {
          platform: "steam",
          id: "294100",
          url: "steam://rungameid/294100",
        },
        [steamSpec]
      )
    ).toBeNull();
    expect(getSafeExternalHttpUrl({ platform: "steam", id: "294100" }, [steamSpec])).toBe(
      "https://store.steampowered.com/app/294100/"
    );
    // Without active Steam platform spec, no hardcoded Steam store fallback is synthesized
    expect(getSafeExternalHttpUrl({ platform: "steam", id: "294100" }, [])).toBeNull();

    expect(
      resolveCardCoverId(
        { cover_resource_id: "land-1", cover_portrait_resource_id: "port-1" },
        "landscape"
      )
    ).toBe("land-1");
    expect(
      resolveCardCoverId(
        { cover_resource_id: "land-1", cover_portrait_resource_id: "port-1" },
        "portrait"
      )
    ).toBe("port-1");
    expect(
      resolveCardCoverId(
        { cover_resource_id: "land-1", cover_portrait_resource_id: null },
        "portrait"
      )
    ).toBe("land-1");
    expect(
      resolveCardCoverId(
        { cover_resource_id: null, cover_portrait_resource_id: null },
        "landscape"
      )
    ).toBeNull();
  });

  it("keeps tag filter clear button fixed in place (zero shift) and renders dual cover + independent icon", async () => {
    vi.spyOn(api, "getAuthStatus").mockResolvedValue({
      initialized: true,
      authenticated: true,
      lan_mode: false,
      host_open_available: true,
      available_scopes: [],
      actor: null,
    });
    vi.spyOn(api, "listSchemas").mockResolvedValue({ items: [] });
    vi.spyOn(api, "listPlatforms").mockResolvedValue({
      items: [
        {
          platform_key: "steam",
          display_name: "Steam",
          provider_plugin_id: "deerport.builtin.steam-local-importer",
          allowed_schemes: ["steam"],
          launch_uri_template: "steam://rungameid/{id}",
          store_url_template: "https://store.steampowered.com/app/{id}/",
          id_pattern: "^[0-9]+$",
          launch_label: "通过 Steam 启动",
        },
      ],
    });
    vi.spyOn(api, "listTags").mockResolvedValue({
      items: [
        { id: "t1", name: "4X", slug: "4x", category_id: null },
        { id: "t2", name: "沙盒", slug: "沙盒", category_id: null },
      ],
    });
    const rimworldNode = {
      id: "n-rim",
      type_key: "item",
      title: "RimWorld",
      summary: "Colony sim",
      properties: { external_ref: { platform: "steam", id: "294100" } },
      lifecycle_state: "active" as const,
      cover_resource_id: "res-land",
      cover_portrait_resource_id: "res-port",
      icon_resource_id: "res-icon",
      default_launch_target_id: "lt-rimsort",
      default_launch_target: {
        id: "lt-rimsort",
        node_id: "n-rim",
        target_type: "linked_executable" as const,
        label: "RimSort.exe",
        resource_id: "res-rimsort",
        display_name: "RimSort.exe",
        normalized_rel_path: "RimSort/RimSort.exe",
        root_name: "Tools",
        uri: null,
        platform_key: null,
        provider_plugin_id: null,
        sort_order: 0,
        is_default: true,
        is_fallback: false,
        available: true,
        unavailable_reason: null,
        created_at_utc: "2027-01-01T00:00:00Z",
        updated_at_utc: "2027-01-01T00:00:00Z",
      },
      tags: [],
      average_tag_rating: 9.5,
      rated_tag_count: 1,
      resource_count: 3,
      link_count: 0,
      created_at_utc: "2027-01-01T00:00:00Z",
      updated_at_utc: "2027-01-01T00:00:00Z",
    };
    const otherNode = {
      id: "n-other",
      type_key: "item",
      title: "Unfiltered Tool",
      summary: "Utility app",
      properties: {},
      lifecycle_state: "active" as const,
      cover_resource_id: null,
      cover_portrait_resource_id: null,
      icon_resource_id: null,
      default_launch_target_id: "lt-disabled",
      default_launch_target: {
        id: "lt-disabled",
        node_id: "n-other",
        target_type: "external_uri" as const,
        label: "Disabled Plugin Launcher",
        resource_id: null,
        display_name: null,
        normalized_rel_path: null,
        root_name: null,
        uri: "steam://rungameid/10",
        platform_key: "steam",
        provider_plugin_id: "deerport.builtin.steam-local-importer",
        sort_order: 0,
        is_default: true,
        is_fallback: false,
        available: false,
        unavailable_reason: "提供方平台插件已停用",
        created_at_utc: "2027-01-01T00:00:00Z",
        updated_at_utc: "2027-01-01T00:00:00Z",
      },
      tags: [],
      average_tag_rating: null,
      rated_tag_count: 0,
      resource_count: 0,
      link_count: 0,
      created_at_utc: "2027-01-01T00:00:00Z",
      updated_at_utc: "2027-01-01T00:00:00Z",
    };
    const listNodesSpy = vi.spyOn(api, "listNodes").mockImplementation(async (params) => {
      const items = params.tag === "4X" ? [rimworldNode] : [rimworldNode, otherNode];
      return {
        items,
        total: items.length,
        page: 1,
        page_size: 30,
        has_more: false,
      };
    });

    // Stale localStorage "graph" value safely falls back to Gallery and Graph tab is absent
    window.localStorage.setItem("deerport.nodes_view_mode", "graph");

    const qc = new QueryClient();
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <NodesPage />
        </MemoryRouter>
      </QueryClientProvider>
    );

    // Wait for tags and card to render
    const tagBtn = await screen.findByRole("button", { name: "#4X" });
    expect(screen.queryByRole("button", { name: /图谱/ })).not.toBeInTheDocument();
    expect(window.localStorage.getItem("deerport.nodes_view_mode")).toBe("gallery");
    const clearBtnBefore = screen.getByRole("button", { name: "标签筛选（当前未选中）" });
    expect(clearBtnBefore).toBeDisabled();
    expect(screen.queryByText("清除标签")).not.toBeInTheDocument();

    // Select #4X -> leftmost TagIcon becomes active clear button, no dynamic "清除标签" pill appears
    fireEvent.click(tagBtn);
    const clearBtnActive = screen.getByRole("button", { name: "清除当前标签筛选" });
    expect(clearBtnActive).toBeEnabled();
    expect(screen.queryByText("清除标签")).not.toBeInTheDocument();

    // Clicking fixed icon button clears tag filter
    fireEvent.click(clearBtnActive);
    expect(screen.getByRole("button", { name: "标签筛选（当前未选中）" })).toBeDisabled();

    // Distinct cover image and top-left independent icon both render
    expect(screen.getByAltText("RimWorld 封面")).toHaveAttribute(
      "src",
      "/api/v1/resources/res-land/stream"
    );
    expect(screen.getByAltText("RimWorld 图标")).toHaveAttribute(
      "src",
      "/api/v1/resources/res-icon/stream"
    );

    // Switching to portrait aspect swaps cover image to portrait resource
    fireEvent.click(screen.getByRole("button", { name: /竖版/ }));
    expect(screen.getByAltText("RimWorld 封面")).toHaveAttribute(
      "src",
      "/api/v1/resources/res-port/stream"
    );

    // Re-select #4X filter so we verify active filters propagate across Gallery <-> Table
    fireEvent.click(screen.getByRole("button", { name: "#4X" }));
    await waitFor(() => {
      expect(screen.queryByText("Unfiltered Tool")).not.toBeInTheDocument();
    });
    expect(listNodesSpy).toHaveBeenCalledWith(expect.objectContaining({ tag: "4X" }));

    // Switching to Table view preserves #4X filter and renders filtered RimWorld row + column menu
    fireEvent.click(screen.getByRole("button", { name: /表格/ }));
    expect(await screen.findByText(/高密度表格视图/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "清除当前标签筛选" })).toBeEnabled();
    expect(screen.getByText("RimWorld")).toBeInTheDocument();
    expect(screen.queryByText("Unfiltered Tool")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /自定义列/ }));
    expect(screen.getByLabelText("更新时间")).toBeInTheDocument();
    // Clicking "更新" header keeps sort="updated_desc" (never switches to created_desc)
    fireEvent.click(screen.getByRole("button", { name: /更新/ }));
    expect(screen.getByRole("button", { name: /更新/ })).toHaveAttribute("aria-pressed", "true");

    // Switching back from Table to Gallery preserves #4X filter and filtered Gallery cards
    fireEvent.click(screen.getByRole("button", { name: /画廊/ }));
    expect(await screen.findByAltText("RimWorld 封面")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "清除当前标签筛选" })).toBeEnabled();
    expect(screen.queryByText("Unfiltered Tool")).not.toBeInTheDocument();

    // Custom linked_executable default launch button opens confirmation dialog and invokes hostOpenResource
    const hostOpenSpy = vi
      .spyOn(api, "hostOpenResource")
      .mockResolvedValue({ status: "opened" });
    fireEvent.click(screen.getByRole("button", { name: /启动/ }));
    expect(await screen.findByText("确认启动本地默认启动项")).toBeInTheDocument();
    expect(screen.getByText(/Tools\/RimSort\/RimSort\.exe/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /确认启动/ }));
    await waitFor(() => {
      expect(hostOpenSpy).toHaveBeenCalledWith("res-rimsort", false);
    });

    // Clearing #4X brings back Unfiltered Tool whose unavailable default launch button is disabled
    fireEvent.click(screen.getByRole("button", { name: "清除当前标签筛选" }));
    const disabledLaunchBtn = await screen.findByRole("button", { name: /不可用/ });
    expect(disabledLaunchBtn).toBeDisabled();
    expect(disabledLaunchBtn).toHaveAttribute("title", "提供方平台插件已停用");
  });

  it("preserves unsaved NodeDetailPage draft across visual update refetch and guards managed vs linked executables", async () => {
    expect(isExecutableResource({ display_name: "tool.scr" })).toBe(true);
    expect(isExecutableResource({ display_name: "legacy.com" })).toBe(true);
    expect(
      isExecutableResource({ display_name: "renamed", normalized_rel_path: "bin/run.bat" })
    ).toBe(true);

    let coverId: string | null = null;
    vi.spyOn(api, "getAuthStatus").mockResolvedValue({
      initialized: true,
      authenticated: true,
      lan_mode: false,
      host_open_available: true,
      available_scopes: [],
      actor: null,
    });
    vi.spyOn(api, "listSchemas").mockResolvedValue({ items: [] });
    vi.spyOn(api, "listPlatforms").mockResolvedValue({ items: [] });
    vi.spyOn(api, "listNodes").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 100,
      has_more: false,
    });
    vi.spyOn(api, "listTagCategories").mockResolvedValue({ items: [] });
    vi.spyOn(api, "listTags").mockResolvedValue({ items: [] });
    vi.spyOn(api, "getNode").mockImplementation(async () => ({
      id: "node-detail-1",
      type_key: "item",
      title: "Original Title",
      summary: "Summary",
      markdown_body: "Initial body",
      properties: {},
      lifecycle_state: "active",
      cover_resource_id: coverId,
      cover_portrait_resource_id: null,
      icon_resource_id: null,
      tags: [],
      average_tag_rating: null,
      rated_tag_count: 0,
      resource_count: 3,
      link_count: 0,
      outgoing_links: [],
      incoming_links: [],
      resources: [
        {
          id: "r-img",
          storage_mode: "managed",
          root_id: null,
          normalized_rel_path: "vault/aa/bb/img",
          display_name: "poster.png",
          sha256: "abc",
          mime_type: "image/png",
          size_bytes: 1200,
          availability: "available",
          parsed_metadata: {},
          has_thumbnail: false,
          is_executable: false,
          created_at_utc: "2027-01-01T00:00:00Z",
        },
        {
          id: "r-managed-exe",
          storage_mode: "managed",
          root_id: null,
          normalized_rel_path: "vault/aa/bb/exe",
          display_name: "dropper.scr",
          sha256: "def",
          mime_type: "application/octet-stream",
          size_bytes: 2048,
          availability: "available",
          parsed_metadata: {},
          has_thumbnail: false,
          is_executable: true,
          created_at_utc: "2027-01-01T00:00:00Z",
        },
        {
          id: "r-linked-exe",
          storage_mode: "linked",
          root_id: "root-1",
          normalized_rel_path: "Game/start.exe",
          display_name: "start.exe",
          sha256: "ghi",
          mime_type: "application/octet-stream",
          size_bytes: 4096,
          availability: "available",
          parsed_metadata: {},
          has_thumbnail: false,
          is_executable: true,
          created_at_utc: "2027-01-01T00:00:00Z",
        },
      ],
      created_at_utc: "2027-01-01T00:00:00Z",
      updated_at_utc: "2027-01-01T00:00:00Z",
    }));
    vi.spyOn(api, "setNodeVisuals").mockImplementation(async () => {
      coverId = "r-img";
      return (await api.getNode("node-detail-1"));
    });

    const qc = new QueryClient();
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/nodes/node-detail-1"]}>
          <Routes>
            <Route path="/nodes/:nodeId" element={<NodeDetailPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    );

    const textarea = await screen.findByDisplayValue("Initial body");
    fireEvent.change(textarea, { target: { value: "Unsaved user notes!" } });

    // Trigger set cover -> causes refetch; unsaved Markdown MUST survive!
    fireEvent.click(screen.getByRole("button", { name: "设为横版封面" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "已设横版封面" })).toBeInTheDocument();
    });
    expect(screen.getByDisplayValue("Unsaved user notes!")).toBeInTheDocument();

    // Managed executable (.scr) shows ONLY "定位文件夹", while linked executable shows "本机启动" with confirmation dialog
    expect(screen.getByRole("button", { name: /定位文件夹/ })).toBeInTheDocument();
    const launchBtn = screen.getByRole("button", { name: /本机启动/ });
    fireEvent.click(launchBtn);
    expect(await screen.findByText("确认本机启动可执行文件")).toBeInTheDocument();
    expect(screen.getByText("Game/start.exe")).toBeInTheDocument();
  });

  it("streams POST SSE frames across split UTF-8/chunk boundaries and handles errors", async () => {
    const encoder = new TextEncoder();
    const fullPayload = encoder.encode(
      'event: token\ndata: {"text":"你好，星辉"}\n\nevent: done\ndata: {"session_id":"s1","staged_proposals":["p1"]}\n\n'
    );
    // Deliberately split mid-UTF8 byte sequence & mid-frame
    const chunks = [
      fullPayload.slice(0, 26),
      fullPayload.slice(26, 42),
      fullPayload.slice(42),
    ];
    let idx = 0;
    const stream = new ReadableStream<Uint8Array>({
      pull(controller) {
        if (idx < chunks.length) {
          controller.enqueue(chunks[idx++]);
        } else {
          controller.close();
        }
      },
    });
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(stream, {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        })
      );

    const received: SseEvent[] = [];
    await streamSsePost({
      url: "/api/v1/copilot/chat",
      body: { message: "hi" },
      onEvent: (evt) => received.push(evt),
    });

    expect(received).toHaveLength(2);
    expect(received[0]).toEqual({ event: "token", data: { text: "你好，星辉" } });
    expect(received[1]).toEqual({
      event: "done",
      data: { session_id: "s1", staged_proposals: ["p1"] },
    });

    // Non-2xx JSON error throws extracted message
    fetchSpy.mockResolvedValueOnce(
      new Response(JSON.stringify({ message: "LLM not configured" }), {
        status: 422,
        headers: { "Content-Type": "application/json" },
      })
    );
    await expect(
      streamSsePost({ url: "/api/v1/copilot/chat", body: { message: "hi" }, onEvent: vi.fn() })
    ).rejects.toThrow("LLM not configured");

    // AbortController cancellation surfaces AbortError cleanly
    const abortCtrl = new AbortController();
    fetchSpy.mockImplementationOnce(
      (_input, init) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => {
            const abortErr = new Error("Aborted");
            abortErr.name = "AbortError";
            reject(abortErr);
          });
          abortCtrl.abort();
        })
    );
    await expect(
      streamSsePost({
        url: "/api/v1/copilot/chat",
        body: { message: "hi" },
        signal: abortCtrl.signal,
        onEvent: vi.fn(),
      })
    ).rejects.toMatchObject({ name: "AbortError" });
    fetchSpy.mockRestore();
  });

  it("renders plugin package preflight with python_inproc warning, safe uninstall, declarative --dp-* CSS injection, and Inbox previews", async () => {
    vi.spyOn(api, "listRoots").mockResolvedValue({ items: [] });
    vi.spyOn(api, "listTokens").mockResolvedValue({ items: [] });
    vi.spyOn(api, "listTagCategories").mockResolvedValue({ items: [] });
    vi.spyOn(api, "listLlmProviders").mockResolvedValue({ items: [] });
    vi.spyOn(api, "listLlmRoutes").mockResolvedValue({ items: [] });
    vi.spyOn(api, "listPlugins").mockResolvedValue({
      items: [
        {
          plugin_id: "deerport.builtin.steam-local-importer",
          name: "Steam Local Importer",
          version: "1.0.0",
          description: "Builtin Steam plugin",
          categories: ["external_library", "launch_provider"],
          runtime: "python_inproc",
          builtin: true,
          source_type: "builtin",
          enabled: true,
          status: "loaded",
          error: null,
          permissions: ["fs:read_library_roots"],
          capabilities: [],
          platform_specs: [],
          config_schema: {},
          config: {},
          ui_slots: [],
        },
        {
          plugin_id: "community.ocean.theme",
          name: "Ocean Theme",
          version: "1.0.0",
          description: "Declarative Ocean CSS tokens",
          categories: ["appearance"],
          runtime: "declarative",
          builtin: false,
          source_type: "user_installed",
          enabled: true,
          status: "loaded",
          error: null,
          permissions: [],
          capabilities: [],
          platform_specs: [],
          config_schema: {},
          config: {},
          ui_slots: [],
        },
      ],
      dead_letters: [],
    });

    const inspectSpy = vi.spyOn(api, "inspectPluginPackage").mockResolvedValue({
      staging_id: "a".repeat(32),
      plugin_id: "community.py.tool",
      name: "Community Py Tool",
      version: "1.2.0",
      description: "Executes Python",
      categories: ["automation_hook"],
      runtime: "python_inproc",
      permissions: ["nodes:read"],
      package_sha256: "b".repeat(64),
      content_sha256: "c".repeat(64),
      file_count: 3,
      contains_executable_code: true,
      host_privilege_warning: "Runs inside host Python process with full host privileges.",
      operation: "install",
      existing_version: null,
    });
    const installSpy = vi.spyOn(api, "installPluginPackage").mockResolvedValue({
      operation: "install",
      cleanup_pending: false,
      plugin: {
        plugin_id: "community.py.tool",
        name: "Community Py Tool",
        version: "1.2.0",
        description: "Executes Python",
        categories: ["automation_hook"],
        runtime: "python_inproc",
        builtin: false,
        enabled: true,
        status: "loaded",
        error: null,
        permissions: ["nodes:read"],
        capabilities: [],
        platform_specs: [],
        config_schema: {},
        config: {},
        ui_slots: [],
      },
    });
    const uninstallSpy = vi.spyOn(api, "uninstallPlugin").mockResolvedValue({
      uninstalled_plugin_id: "community.ocean.theme",
      trash_entry: "community.ocean.theme_20270102",
    });

    const qc = new QueryClient();
    const { unmount } = render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <SettingsPage />
        </MemoryRouter>
      </QueryClientProvider>
    );

    fireEvent.click(await screen.findByRole("button", { name: /插件内核/ }));
    expect(await screen.findByText("Ocean Theme")).toBeInTheDocument();

    // Builtin plugin must NOT render delete button; user plugin renders safe uninstall
    expect(screen.queryByRole("button", { name: "移除插件 Steam Local Importer" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "移除插件 Ocean Theme" }));
    fireEvent.click(await screen.findByRole("button", { name: "确认移入回收站" }));
    await waitFor(() => expect(uninstallSpy).toHaveBeenCalledWith("community.ocean.theme"));

    // Upload .dpplugin -> displays full 64-char SHA-256 + python_inproc warning -> failed next upload clears stale preflight
    const fileInput = screen.getByLabelText("导入插件包");
    const fakePkg = new File(["zip"], "tool.dpplugin", { type: "application/octet-stream" });
    fireEvent.change(fileInput, { target: { files: [fakePkg] } });
    await waitFor(() => expect(inspectSpy).toHaveBeenCalled());
    expect(await screen.findByText(/高危权限警示/)).toBeInTheDocument();
    expect(screen.getByText(/Runs inside host Python process/)).toBeInTheDocument();
    expect(screen.getByText(`SHA-256: ${"b".repeat(64)}`)).toBeInTheDocument();

    // Selecting a broken package clears the previous preflight confirmation immediately
    inspectSpy.mockRejectedValueOnce(new ApiError(400, "PLUGIN_CHECKSUMS_MISSING", "缺少 checksums.json"));
    const badPkg = new File(["bad"], "broken.dpplugin", { type: "application/octet-stream" });
    fireEvent.change(fileInput, { target: { files: [badPkg] } });
    expect(await screen.findByText("缺少 checksums.json")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "确认安装" })).not.toBeInTheDocument();

    // Re-upload valid package & confirm install
    fireEvent.change(fileInput, { target: { files: [fakePkg] } });
    fireEvent.click(await screen.findByRole("button", { name: "确认安装" }));
    await waitFor(() =>
      expect(installSpy).toHaveBeenCalledWith({
        staging_id: "a".repeat(32),
        package_sha256: "b".repeat(64),
        enable_after_install: true,
      })
    );
    unmount();

    // AppShell injects active --dp-* CSS tokens and cleans them up on unmount
    vi.spyOn(api, "listProposals").mockResolvedValue({
      items: [
        {
          id: "p-vis",
          action_type: "attach_vault_resource",
          target_node_id: "n1",
          payload: {},
          diff_preview: {
            attach_vault_resource: {
              preview_resource_id: "res-img-1",
              display_name: "rj_cover.png",
              role: "cover_landscape",
              auto_bind_visual: true,
              source_url: "https://img.example.org/rj.png",
            },
          },
          status: "pending",
          source_actor: "mcp:agent",
          rationale: "Official cover",
          created_at_utc: "2027-01-02T00:00:00Z",
          reviewed_at_utc: null,
        },
        {
          id: "p-plug",
          action_type: "install_plugin",
          target_node_id: null,
          payload: {},
          diff_preview: {
            install_plugin: {
              plugin_id: "community.py.tool",
              name: "Community Py Tool",
              version: "1.2.0",
              runtime: "python_inproc",
              operation: "install",
              permissions: ["nodes:read"],
              package_sha256: "d".repeat(64),
              host_privilege_warning: "Executes Python in host process.",
            },
          },
          status: "pending",
          source_actor: "mcp:agent",
          rationale: "Install helper",
          created_at_utc: "2027-01-02T00:00:00Z",
          reviewed_at_utc: null,
        },
      ],
    });
    vi.spyOn(api, "listNodes").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 100,
      has_more: false,
    });
    vi.spyOn(api, "listAuditLogs").mockResolvedValue({ items: [] });
    vi.spyOn(api, "getActiveAppearance").mockResolvedValue({
      active_themes: [{ plugin_id: "community.ocean.theme", theme_id: "ocean", display_name: "Ocean", token_count: 1 }],
      tokens: { "--dp-accent": "#0ea5e9", "--evil-ignored": "red" },
    });

    const qc2 = new QueryClient();
    const shell = render(
      <QueryClientProvider client={qc2}>
        <MemoryRouter initialEntries={["/inbox"]}>
          <AppShell lanMode={false} />
        </MemoryRouter>
      </QueryClientProvider>
    );

    await waitFor(() => {
      expect(document.documentElement.style.getPropertyValue("--dp-accent")).toBe("#0ea5e9");
    });
    expect(document.documentElement.style.getPropertyValue("--evil-ignored")).toBe("");
    // Inbox renders rich visual preview image & high-risk plugin warning
    expect(await screen.findByAltText("rj_cover.png")).toHaveAttribute(
      "src",
      "/api/v1/resources/res-img-1/stream"
    );
    expect(screen.getByText("Executes Python in host process.")).toBeInTheDocument();

    shell.unmount();
    expect(document.documentElement.style.getPropertyValue("--dp-accent")).toBe("");
  });
});
