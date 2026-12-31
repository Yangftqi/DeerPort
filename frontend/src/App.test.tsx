import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { formatBytes } from "@/lib/utils";
import { SchemaFormRenderer } from "@/plugins/SchemaFormRenderer";
import { LoginPage } from "@/features/auth/LoginPage";
import { TagRatingPanel } from "@/features/nodes/TagRatingPanel";
import { InboxPage } from "@/features/inbox/InboxPage";
import { api, ApiError } from "@/lib/api";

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
});
