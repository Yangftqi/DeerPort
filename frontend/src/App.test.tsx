import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { formatBytes } from "@/lib/utils";
import { SchemaFormRenderer } from "@/plugins/SchemaFormRenderer";
import { LoginPage } from "@/features/auth/LoginPage";
import { TagRatingPanel } from "@/features/nodes/TagRatingPanel";
import { api } from "@/lib/api";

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
});
