import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { formatBytes } from "@/lib/utils";
import { SchemaFormRenderer } from "@/plugins/SchemaFormRenderer";
import { LoginPage } from "@/features/auth/LoginPage";
import { TagRatingPanel } from "@/features/nodes/TagRatingPanel";
import { InboxPage } from "@/features/inbox/InboxPage";
import { NodesPage } from "@/features/nodes/NodesPage";
import { NodeDetailPage } from "@/features/nodes/NodeDetailPage";
import { api, ApiError } from "@/lib/api";
import {
  buildSteamLaunchUri,
  getSafeExternalHttpUrl,
  isExecutableResource,
  resolveCardCoverId,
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

  it("enforces Steam protocol whitelist, http/https external URL safety, and cover fallback without icon", () => {
    expect(buildSteamLaunchUri({ platform: "steam", id: "294100" })).toBe(
      "steam://rungameid/294100"
    );
    expect(buildSteamLaunchUri({ platform: "steam", id: "294100/evil" })).toBeNull();
    expect(buildSteamLaunchUri({ platform: "gog", id: "294100" })).toBeNull();

    expect(
      getSafeExternalHttpUrl({
        platform: "steam",
        id: "294100",
        url: "javascript:alert(1)",
      })
    ).toBeNull();
    expect(
      getSafeExternalHttpUrl({
        platform: "steam",
        id: "294100",
        url: "steam://rungameid/294100",
      })
    ).toBeNull();
    expect(getSafeExternalHttpUrl({ platform: "steam", id: "294100" })).toBe(
      "https://store.steampowered.com/app/294100/"
    );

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
    vi.spyOn(api, "listSchemas").mockResolvedValue({ items: [] });
    vi.spyOn(api, "listTags").mockResolvedValue({
      items: [
        { id: "t1", name: "4X", slug: "4x", category_id: null },
        { id: "t2", name: "沙盒", slug: "沙盒", category_id: null },
      ],
    });
    vi.spyOn(api, "listNodes").mockResolvedValue({
      items: [
        {
          id: "n-rim",
          type_key: "item",
          title: "RimWorld",
          summary: "Colony sim",
          properties: { external_ref: { platform: "steam", id: "294100" } },
          lifecycle_state: "active",
          cover_resource_id: "res-land",
          cover_portrait_resource_id: "res-port",
          icon_resource_id: "res-icon",
          tags: [],
          average_tag_rating: 9.5,
          rated_tag_count: 1,
          resource_count: 3,
          link_count: 0,
          created_at_utc: "2027-01-01T00:00:00Z",
          updated_at_utc: "2027-01-01T00:00:00Z",
        },
      ],
      total: 1,
      page: 1,
      page_size: 30,
      has_more: false,
    });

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

    // Re-select #4X filter so we verify active filters propagate across Gallery -> Table -> Graph
    fireEvent.click(screen.getByRole("button", { name: "#4X" }));

    // Switching to Table view renders high-density table with RimWorld row and unclipped column menu
    fireEvent.click(screen.getByRole("button", { name: /表格/ }));
    expect(await screen.findByText(/高密度表格视图/)).toBeInTheDocument();
    expect(screen.getByText("RimWorld")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /自定义列/ }));
    expect(screen.getByLabelText("更新时间")).toBeInTheDocument();
    // Clicking "更新" header keeps sort="updated_desc" (never switches to created_desc)
    fireEvent.click(screen.getByRole("button", { name: /更新/ }));
    expect(screen.getByRole("button", { name: /更新/ })).toHaveAttribute("aria-pressed", "true");

    // Switching to Graph view queries GET /api/v1/graph with the active #4X tag filter preserved
    const graphSpy = vi.spyOn(api, "getGraph").mockResolvedValue({
      nodes: [
        {
          id: "n-rim",
          title: "RimWorld",
          type_key: "item",
          lifecycle_state: "active",
          icon_resource_id: "res-icon",
          cover_resource_id: "res-land",
          average_tag_rating: 9.5,
          degree: 0,
        },
      ],
      edges: [],
      truncated: false,
      total_matched: 1,
      center_node_id: null,
      depth: 1,
    });
    fireEvent.click(screen.getByRole("button", { name: /图谱/ }));
    expect(await screen.findByText(/关系图谱（1 节点 \/ 0 双链）/)).toBeInTheDocument();
    expect(graphSpy).toHaveBeenCalledWith(
      expect.objectContaining({ tag: "4X", lifecycle_state: "active" })
    );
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
});
