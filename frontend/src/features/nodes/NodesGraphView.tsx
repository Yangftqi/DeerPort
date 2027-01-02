import React, { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Crosshair, ExternalLink, RotateCcw } from "lucide-react";
import type { GraphNodeItem, GraphResponse } from "@/lib/api";
import { Badge, Button, Card } from "@/components/ui/primitives";

const TYPE_COLORS: Record<string, string> = {
  item: "#4f46e5",
  media: "#059669",
  note: "#d97706",
};

interface SimNode extends GraphNodeItem {
  x: number;
  y: number;
  vx: number;
  vy: number;
}

function colorForType(typeKey: string): string {
  if (TYPE_COLORS[typeKey]) return TYPE_COLORS[typeKey];
  let hash = 0;
  for (let i = 0; i < typeKey.length; i++) {
    hash = (hash * 31 + typeKey.charCodeAt(i)) % 360;
  }
  return `hsl(${hash}, 62%, 48%)`;
}

export function NodesGraphView({
  graph,
  loading,
  centerNodeId,
  depth,
  onFocusNode,
  onDepthChange,
}: {
  graph?: GraphResponse;
  loading: boolean;
  centerNodeId: string | null;
  depth: number;
  onFocusNode: (nodeId: string | null) => void;
  onDepthChange: (nextDepth: number) => void;
}) {
  const navigate = useNavigate();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [selectedNode, setSelectedNode] = useState<GraphNodeItem | null>(null);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [iconsLoadedTick, setIconsLoadedTick] = useState(0);

  // Camera transform (pan + zoom)
  const camRef = useRef({ x: 0, y: 0, scale: 1 });
  const dragRef = useRef<{ dragging: boolean; startX: number; startY: number; moved: boolean }>({
    dragging: false,
    startX: 0,
    startY: 0,
    moved: false,
  });
  const simNodesRef = useRef<SimNode[]>([]);
  const iconImagesRef = useRef<Map<string, HTMLImageElement>>(new Map());

  const nodes = graph?.nodes ?? [];
  const edges = graph?.edges ?? [];

  // Build adjacency map for 1-hop hover highlight
  const neighborMap = useMemo(() => {
    const map = new Map<string, Set<string>>();
    for (const e of edges) {
      if (!map.has(e.source)) map.set(e.source, new Set());
      if (!map.has(e.target)) map.set(e.target, new Set());
      map.get(e.source)!.add(e.target);
      map.get(e.target)!.add(e.source);
    }
    return map;
  }, [edges]);

  // Preload independent node icon images and trigger canvas redraw when uncached icons finish loading
  useEffect(() => {
    let active = true;
    const cache = iconImagesRef.current;
    const attached: HTMLImageElement[] = [];
    for (const n of nodes) {
      if (!n.icon_resource_id) continue;
      let img = cache.get(n.icon_resource_id);
      if (!img) {
        img = new Image();
        img.onload = () => {
          if (active) setIconsLoadedTick((t) => t + 1);
        };
        img.src = `/api/v1/resources/${n.icon_resource_id}/stream`;
        cache.set(n.icon_resource_id, img);
        attached.push(img);
      } else if (!img.complete) {
        img.onload = () => {
          if (active) setIconsLoadedTick((t) => t + 1);
        };
        attached.push(img);
      }
    }
    return () => {
      active = false;
      for (const img of attached) {
        img.onload = null;
      }
    };
  }, [nodes]);

  // Run deterministic lightweight force-directed layout whenever graph data changes
  useEffect(() => {
    const count = nodes.length;
    const radius = Math.max(120, Math.min(260, count * 16));
    const sim: SimNode[] = nodes.map((n, i) => {
      const angle = (2 * Math.PI * i) / Math.max(count, 1);
      const isCenter = centerNodeId && n.id === centerNodeId;
      return {
        ...n,
        x: isCenter ? 0 : Math.cos(angle) * radius,
        y: isCenter ? 0 : Math.sin(angle) * radius,
        vx: 0,
        vy: 0,
      };
    });
    const byId = new Map(sim.map((n) => [n.id, n]));

    // 80 synchronous damped iterations settle small-to-medium graphs cleanly without jank
    const iterations = Math.min(90, count > 120 ? 45 : 80);
    for (let step = 0; step < iterations; step++) {
      for (let i = 0; i < sim.length; i++) {
        const a = sim[i];
        // Mild gravity toward origin
        a.vx -= a.x * 0.008;
        a.vy -= a.y * 0.008;
        for (let j = i + 1; j < sim.length; j++) {
          const b = sim[j];
          const dx = b.x - a.x;
          const dy = b.y - a.y;
          const distSq = dx * dx + dy * dy + 25;
          const force = 2600 / distSq;
          const dist = Math.sqrt(distSq);
          const fx = (dx / dist) * force;
          const fy = (dy / dist) * force;
          a.vx -= fx;
          a.vy -= fy;
          b.vx += fx;
          b.vy += fy;
        }
      }
      for (const e of edges) {
        const s = byId.get(e.source);
        const t = byId.get(e.target);
        if (!s || !t) continue;
        const dx = t.x - s.x;
        const dy = t.y - s.y;
        const dist = Math.sqrt(dx * dx + dy * dy) || 1;
        const desired = 115;
        const pull = (dist - desired) * 0.04;
        const fx = (dx / dist) * pull;
        const fy = (dy / dist) * pull;
        s.vx += fx;
        s.vy += fy;
        t.vx -= fx;
        t.vy -= fy;
      }
      for (const n of sim) {
        if (centerNodeId && n.id === centerNodeId) {
          n.x = 0;
          n.y = 0;
          continue;
        }
        n.vx *= 0.82;
        n.vy *= 0.82;
        n.x += n.vx;
        n.y += n.vy;
      }
    }
    simNodesRef.current = sim;
    camRef.current = { x: 0, y: 0, scale: 1 };
    setSelectedNode((prev) =>
      prev && byId.has(prev.id) ? byId.get(prev.id) ?? null : null
    );
  }, [nodes, edges, centerNodeId]);

  // Draw canvas
  const draw = () => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const width = canvas.width;
    const height = canvas.height;
    const cam = camRef.current;
    const sim = simNodesRef.current;
    const byId = new Map(sim.map((n) => [n.id, n]));
    const activeFocus = hoveredId ?? selectedNode?.id ?? null;
    const activeNeighbors = activeFocus ? neighborMap.get(activeFocus) ?? new Set() : null;

    ctx.clearRect(0, 0, width, height);
    ctx.save();
    ctx.translate(width / 2 + cam.x, height / 2 + cam.y);
    ctx.scale(cam.scale, cam.scale);

    // Draw edges + relation_type labels
    for (const e of edges) {
      const s = byId.get(e.source);
      const t = byId.get(e.target);
      if (!s || !t) continue;
      const highlighted =
        !activeFocus || e.source === activeFocus || e.target === activeFocus;
      ctx.beginPath();
      ctx.moveTo(s.x, s.y);
      ctx.lineTo(t.x, t.y);
      ctx.strokeStyle = highlighted ? "#6366f1" : "#cbd5e1";
      ctx.lineWidth = highlighted ? 1.8 : 1;
      ctx.globalAlpha = highlighted ? 0.85 : 0.35;
      ctx.stroke();

      if (highlighted && e.relation_type) {
        const mx = (s.x + t.x) / 2;
        const my = (s.y + t.y) / 2;
        ctx.font = "10px system-ui, sans-serif";
        ctx.fillStyle = "#475569";
        ctx.textAlign = "center";
        ctx.fillText(e.relation_type, mx, my - 4);
      }
    }

    // Draw nodes
    for (const n of sim) {
      const isHighlighted =
        !activeFocus || n.id === activeFocus || Boolean(activeNeighbors?.has(n.id));
      const r = Math.min(24, 13 + Math.min(n.degree, 8) * 1.2);

      ctx.globalAlpha = isHighlighted ? 1 : 0.25;
      ctx.beginPath();
      ctx.arc(n.x, n.y, r, 0, Math.PI * 2);
      ctx.fillStyle = colorForType(n.type_key);
      ctx.fill();
      ctx.lineWidth = n.id === selectedNode?.id || n.id === centerNodeId ? 3 : 1.5;
      ctx.strokeStyle = n.id === selectedNode?.id ? "#0f172a" : "#ffffff";
      ctx.stroke();

      if (n.icon_resource_id) {
        const img = iconImagesRef.current.get(n.icon_resource_id);
        if (img && img.complete && img.naturalWidth > 0) {
          ctx.save();
          ctx.beginPath();
          ctx.arc(n.x, n.y, r - 2, 0, Math.PI * 2);
          ctx.clip();
          ctx.drawImage(img, n.x - (r - 2), n.y - (r - 2), (r - 2) * 2, (r - 2) * 2);
          ctx.restore();
        }
      }

      ctx.font = "11px system-ui, sans-serif";
      ctx.fillStyle = "#0f172a";
      ctx.textAlign = "center";
      const label = n.title.length > 18 ? `${n.title.slice(0, 17)}…` : n.title;
      ctx.fillText(label, n.x, n.y + r + 13);
    }

    ctx.restore();
  };

  useEffect(() => {
    void iconsLoadedTick;
    draw();
  });

  const screenToWorld = (clientX: number, clientY: number) => {
    const canvas = canvasRef.current;
    if (!canvas) return { wx: 0, wy: 0 };
    const rect = canvas.getBoundingClientRect();
    const sx = ((clientX - rect.left) / rect.width) * canvas.width;
    const sy = ((clientY - rect.top) / rect.height) * canvas.height;
    const cam = camRef.current;
    return {
      wx: (sx - canvas.width / 2 - cam.x) / cam.scale,
      wy: (sy - canvas.height / 2 - cam.y) / cam.scale,
    };
  };

  const hitTestNode = (clientX: number, clientY: number): SimNode | null => {
    const { wx, wy } = screenToWorld(clientX, clientY);
    for (let i = simNodesRef.current.length - 1; i >= 0; i--) {
      const n = simNodesRef.current[i];
      const r = Math.min(24, 13 + Math.min(n.degree, 8) * 1.2) + 4;
      const dx = wx - n.x;
      const dy = wy - n.y;
      if (dx * dx + dy * dy <= r * r) return n;
    }
    return null;
  };

  const handleWheel = (e: React.WheelEvent<HTMLCanvasElement>) => {
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.12 : 0.89;
    camRef.current.scale = Math.min(3, Math.max(0.35, camRef.current.scale * factor));
    draw();
  };

  const handleMouseDown = (e: React.MouseEvent<HTMLCanvasElement>) => {
    dragRef.current = { dragging: true, startX: e.clientX, startY: e.clientY, moved: false };
  };

  const handleMouseMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    if (dragRef.current.dragging) {
      const dx = e.clientX - dragRef.current.startX;
      const dy = e.clientY - dragRef.current.startY;
      if (Math.abs(dx) > 3 || Math.abs(dy) > 3) dragRef.current.moved = true;
      camRef.current.x += dx;
      camRef.current.y += dy;
      dragRef.current.startX = e.clientX;
      dragRef.current.startY = e.clientY;
      draw();
      return;
    }
    const hit = hitTestNode(e.clientX, e.clientY);
    const nextHover = hit?.id ?? null;
    if (nextHover !== hoveredId) setHoveredId(nextHover);
  };

  const handleMouseUp = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const wasMoved = dragRef.current.moved;
    dragRef.current.dragging = false;
    if (!wasMoved) {
      const hit = hitTestNode(e.clientX, e.clientY);
      setSelectedNode(hit);
    }
  };

  return (
    <Card className="overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 border-b border-slate-100 bg-slate-50/70 text-xs">
        <div className="flex items-center gap-2 text-slate-600">
          <span>
            关系图谱（{nodes.length} 节点 / {edges.length} 双链）
          </span>
          {graph?.truncated && (
            <Badge tone="amber">仅展示前 {nodes.length} / {graph.total_matched} 个节点</Badge>
          )}
          {centerNodeId && (
            <Badge tone="indigo">局部聚焦 ({depth} 跳)</Badge>
          )}
        </div>
        <div className="flex items-center gap-2">
          {centerNodeId && (
            <>
              <select
                aria-label="局部聚焦跳数"
                className="rounded-md border border-slate-200 bg-white px-2 py-1 text-xs"
                value={depth}
                onChange={(e) => onDepthChange(Number(e.target.value))}
              >
                <option value={1}>1 跳邻居</option>
                <option value={2}>2 跳邻居</option>
              </select>
              <Button size="sm" variant="outline" onClick={() => onFocusNode(null)}>
                <RotateCcw className="h-3 w-3" /> 退出聚焦
              </Button>
            </>
          )}
        </div>
      </div>

      <div className="relative bg-slate-50/40">
        {loading ? (
          <div className="h-[480px] flex items-center justify-center text-xs text-slate-500">
            加载双链关系图谱中...
          </div>
        ) : nodes.length === 0 ? (
          <div className="h-[420px] flex items-center justify-center text-xs text-slate-500">
            当前筛选条件下暂无可展示的节点图谱
          </div>
        ) : (
          <canvas
            ref={canvasRef}
            width={960}
            height={520}
            onWheel={handleWheel}
            onMouseDown={handleMouseDown}
            onMouseMove={handleMouseMove}
            onMouseUp={handleMouseUp}
            onMouseLeave={() => {
              dragRef.current.dragging = false;
              setHoveredId(null);
            }}
            className="w-full h-[480px] block cursor-grab active:cursor-grabbing"
          />
        )}

        {selectedNode && (
          <div className="absolute bottom-3 left-3 max-w-xs rounded-xl border border-slate-200 bg-white/95 backdrop-blur p-3 shadow-lg space-y-2 text-xs">
            <div className="flex items-center gap-2">
              {selectedNode.icon_resource_id && (
                <img
                  src={`/api/v1/resources/${selectedNode.icon_resource_id}/stream`}
                  alt=""
                  className="h-6 w-6 rounded border border-slate-200 object-contain"
                />
              )}
              <div className="min-w-0">
                <div className="font-semibold text-slate-900 truncate">{selectedNode.title}</div>
                <div className="flex items-center gap-1.5 text-[11px] text-slate-500">
                  <Badge tone="indigo">{selectedNode.type_key}</Badge>
                  <span>度 {selectedNode.degree}</span>
                  {selectedNode.average_tag_rating !== null && (
                    <span>★ {selectedNode.average_tag_rating.toFixed(1)}</span>
                  )}
                </div>
              </div>
            </div>
            <div className="flex gap-1.5">
              <Button
                size="sm"
                variant="primary"
                onClick={() => navigate(`/nodes/${selectedNode.id}`)}
              >
                <ExternalLink className="h-3 w-3" /> 查看详情
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => onFocusNode(selectedNode.id)}
              >
                <Crosshair className="h-3 w-3" /> 局部聚焦
              </Button>
            </div>
          </div>
        )}
      </div>
    </Card>
  );
}
