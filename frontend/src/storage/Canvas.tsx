import { useCallback, useEffect, useRef, useState } from "react";
import type { Graph, GraphNode, Issue, NodeProgress, NodeType } from "../api";
import { Icon } from "../icons";
import { createsCycle, makeNode, NODE_H, NODE_SPECS, NODE_W, nodeTitle } from "./nodes";

export type Selection = { kind: "node" | "edge"; id: string } | null;

interface View {
  x: number;
  y: number;
  k: number;
}

interface Props {
  graph: Graph;
  selected: Selection;
  progress: Record<string, NodeProgress> | null;
  issues: Issue[];
  onChange: (g: Graph) => void;
  onSelect: (s: Selection) => void;
  onFlash: (msg: string) => void;
}

const DRAG_TYPE = "application/x-media-analyzer-node";

function edgePath(a: GraphNode, b: GraphNode): string {
  const x1 = a.x + NODE_W;
  const y1 = a.y + NODE_H / 2;
  const x2 = b.x;
  const y2 = b.y + NODE_H / 2;
  const dx = Math.max(48, Math.abs(x2 - x1) / 2);
  return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
}

export function Canvas({ graph, selected, progress, issues, onChange, onSelect, onFlash }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const [view, setView] = useState<View>({ x: 80, y: 80, k: 1 });
  const viewRef = useRef(view);
  viewRef.current = view;
  const fitted = useRef(false);
  const drag = useRef<
    | { kind: "pan"; sx: number; sy: number; vx: number; vy: number; moved: boolean }
    | { kind: "node"; id: string; sx: number; sy: number; nx: number; ny: number; moved: boolean }
    | { kind: "connect"; from: string }
    | null
  >(null);
  const [connecting, setConnecting] = useState<{ from: string; x: number; y: number } | null>(null);
  const [hoverTarget, setHoverTarget] = useState<string | null>(null);

  const toCanvas = useCallback((clientX: number, clientY: number) => {
    const r = box.current!.getBoundingClientRect();
    const v = viewRef.current;
    return { x: (clientX - r.left - v.x) / v.k, y: (clientY - r.top - v.y) / v.k };
  }, []);

  const fit = useCallback(() => {
    const el = box.current;
    if (!el || graph.nodes.length === 0) return;
    const xs = graph.nodes.map((n) => n.x);
    const ys = graph.nodes.map((n) => n.y);
    const minX = Math.min(...xs) - 40;
    const minY = Math.min(...ys) - 40;
    const w = Math.max(...xs) + NODE_W + 40 - minX;
    const h = Math.max(...ys) + NODE_H + 40 - minY;
    const k = Math.min(1.25, Math.max(0.3, Math.min(el.clientWidth / w, el.clientHeight / h)));
    setView({ k, x: (el.clientWidth - w * k) / 2 - minX * k, y: (el.clientHeight - h * k) / 2 - minY * k });
  }, [graph.nodes]);

  // Fit the first time a workflow with nodes is shown.
  useEffect(() => {
    if (!fitted.current && graph.nodes.length > 0) {
      fitted.current = true;
      fit();
    }
  }, [graph.nodes.length, fit]);

  const zoomAt = (clientX: number, clientY: number, factor: number) => {
    const r = box.current!.getBoundingClientRect();
    const px = clientX - r.left;
    const py = clientY - r.top;
    setView((v) => {
      const k = Math.min(2.5, Math.max(0.25, v.k * factor));
      return { k, x: px - ((px - v.x) * k) / v.k, y: py - ((py - v.y) * k) / v.k };
    });
  };

  const onWheel = (e: React.WheelEvent) => {
    e.preventDefault();
    if (e.ctrlKey || e.metaKey || !e.shiftKey) zoomAt(e.clientX, e.clientY, Math.exp(-e.deltaY * 0.0015));
    else setView((v) => ({ ...v, x: v.x - e.deltaY, y: v.y }));
  };

  // Wheel listeners added by React are passive; a native one is needed to stop the page scrolling.
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const stop = (e: WheelEvent) => e.preventDefault();
    el.addEventListener("wheel", stop, { passive: false });
    return () => el.removeEventListener("wheel", stop);
  }, []);

  const finishConnect = (from: string, clientX: number, clientY: number) => {
    const target = document.elementFromPoint(clientX, clientY)?.closest<HTMLElement>("[data-node]")?.dataset.node;
    if (!target || target === from) return;
    const to = graph.nodes.find((n) => n.id === target);
    if (!to || !NODE_SPECS[to.type].hasIn) {
      onFlash(`${to ? nodeTitle(to) : "That"} can't receive files`);
      return;
    }
    if (graph.edges.some((e) => e.from === from && e.to === target)) return;
    if (createsCycle(graph.edges, from, target)) {
      onFlash("That connection would make a loop");
      return;
    }
    const id = `e-${Math.random().toString(36).slice(2, 8)}`;
    onChange({ ...graph, edges: [...graph.edges, { id, from, to: target }] });
    onSelect({ kind: "edge", id });
  };

  const onPointerDown = (e: React.PointerEvent) => {
    if (e.button !== 0) return;
    const target = e.target as HTMLElement;
    if (target.closest(".canvas-controls")) return; // the zoom buttons handle their own clicks
    const port = target.closest<HTMLElement>("[data-port='out']");
    const nodeEl = target.closest<HTMLElement>("[data-node]");
    const edgeEl = target.closest<HTMLElement>("[data-edge]");
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    if (port) {
      const from = port.dataset.node!;
      drag.current = { kind: "connect", from };
      const p = toCanvas(e.clientX, e.clientY);
      setConnecting({ from, x: p.x, y: p.y });
    } else if (nodeEl) {
      const id = nodeEl.dataset.node!;
      const n = graph.nodes.find((x) => x.id === id)!;
      drag.current = { kind: "node", id, sx: e.clientX, sy: e.clientY, nx: n.x, ny: n.y, moved: false };
      onSelect({ kind: "node", id });
    } else if (edgeEl) {
      onSelect({ kind: "edge", id: edgeEl.dataset.edge! });
      drag.current = null;
    } else {
      drag.current = { kind: "pan", sx: e.clientX, sy: e.clientY, vx: view.x, vy: view.y, moved: false };
    }
  };

  const onPointerMove = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    if (d.kind === "pan") {
      if (!d.moved && Math.hypot(e.clientX - d.sx, e.clientY - d.sy) < 3) return;
      d.moved = true;
      setView((v) => ({ ...v, x: d.vx + e.clientX - d.sx, y: d.vy + e.clientY - d.sy }));
    } else if (d.kind === "node") {
      if (!d.moved && Math.hypot(e.clientX - d.sx, e.clientY - d.sy) < 3) return;
      d.moved = true;
      const k = viewRef.current.k;
      const x = Math.round(d.nx + (e.clientX - d.sx) / k);
      const y = Math.round(d.ny + (e.clientY - d.sy) / k);
      onChange({ ...graph, nodes: graph.nodes.map((n) => (n.id === d.id ? { ...n, x, y } : n)) });
    } else if (d.kind === "connect") {
      const p = toCanvas(e.clientX, e.clientY);
      setConnecting({ from: d.from, x: p.x, y: p.y });
      const over = document.elementFromPoint(e.clientX, e.clientY)?.closest<HTMLElement>("[data-node]")?.dataset.node ?? null;
      setHoverTarget(over && over !== d.from ? over : null);
    }
  };

  const onPointerUp = (e: React.PointerEvent) => {
    const d = drag.current;
    drag.current = null;
    if (!d) return;
    if (d.kind === "pan" && !d.moved) onSelect(null);
    if (d.kind === "connect") {
      setConnecting(null);
      setHoverTarget(null);
      finishConnect(d.from, e.clientX, e.clientY);
    }
  };

  const onDrop = (e: React.DragEvent) => {
    const type = e.dataTransfer.getData(DRAG_TYPE) as NodeType;
    if (!type || !NODE_SPECS[type]) return;
    e.preventDefault();
    const p = toCanvas(e.clientX, e.clientY);
    const node = makeNode(type, p.x - NODE_W / 2, p.y - NODE_H / 2);
    onChange({ ...graph, nodes: [...graph.nodes, node] });
    onSelect({ kind: "node", id: node.id });
  };

  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  const issueFor = (id: string) => issues.filter((i) => i.node === id);
  const from = connecting ? byId.get(connecting.from) : null;

  return (
    <div
      ref={box}
      className={`canvas ${connecting ? "connecting" : ""}`}
      style={{ backgroundSize: `${24 * view.k}px ${24 * view.k}px`, backgroundPosition: `${view.x}px ${view.y}px` }}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onWheel={onWheel}
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes(DRAG_TYPE)) e.preventDefault();
      }}
      onDrop={onDrop}
    >
      <div className="canvas-layer" style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.k})` }}>
        <svg className="edges" width="1" height="1">
          {graph.edges.map((e) => {
            const a = byId.get(e.from);
            const b = byId.get(e.to);
            if (!a || !b) return null;
            const d = edgePath(a, b);
            const on = selected?.kind === "edge" && selected.id === e.id;
            return (
              <g key={e.id} data-edge={e.id} className={`edge ${on ? "on" : ""}`}>
                <path className="edge-hit" d={d} />
                <path className="edge-line" d={d} />
              </g>
            );
          })}
          {from && connecting && (
            <path
              className="edge-line edge-temp"
              d={`M ${from.x + NODE_W} ${from.y + NODE_H / 2} C ${from.x + NODE_W + 60} ${from.y + NODE_H / 2}, ${connecting.x - 60} ${connecting.y}, ${connecting.x} ${connecting.y}`}
            />
          )}
        </svg>
        {graph.nodes.map((n) => {
          const spec = NODE_SPECS[n.type];
          const p = progress?.[n.id];
          const nodeIssues = issueFor(n.id);
          const worst = nodeIssues.find((i) => i.level === "error") ?? nodeIssues[0];
          const pct = p?.status === "running" && p.total_files ? Math.round((100 * (p.done_files + p.failed)) / p.total_files) : null;
          const on = selected?.kind === "node" && selected.id === n.id;
          const target = hoverTarget === n.id;
          return (
            <div
              key={n.id}
              className={`snode group-${spec.group.toLowerCase()} ${on ? "on" : ""} ${target ? (spec.hasIn ? "target-ok" : "target-no") : ""}`}
              style={{ left: n.x, top: n.y, width: NODE_W, height: NODE_H }}
              data-node={n.id}
              title={p?.message ?? worst?.message ?? spec.hint}
            >
              {spec.hasIn && <span className="port port-in" data-port="in" data-node={n.id} />}
              <span className="snode-icon">
                <Icon name={spec.icon} size={20} />
              </span>
              <span className="snode-text">
                <span className="snode-title ellipsis">{nodeTitle(n)}</span>
                <span className="snode-sub ellipsis">{spec.summary(n.config)}</span>
              </span>
              {spec.hasOut && <span className="port port-out" data-port="out" data-node={n.id} />}
              {worst && (
                <span className={`snode-issue level-${worst.level}`} title={worst.message}>
                  <Icon name="warn" size={12} />
                </span>
              )}
              <span className={`snode-dot st-${p?.status ?? "none"}`} />
              {pct != null && (
                <span className="snode-bar">
                  <span style={{ width: `${pct}%` }} />
                </span>
              )}
            </div>
          );
        })}
      </div>
      {graph.nodes.length === 0 && (
        <div className="canvas-empty">
          <p>Drag a node from the left onto the canvas, or click one to add it.</p>
          <p className="muted small">Connect the right-hand dot of a source to a storage node that should receive its files.</p>
        </div>
      )}
      <div className="canvas-controls">
        <button className="icon-btn" onClick={() => zoomAt(box.current!.clientWidth / 2, box.current!.clientHeight / 2, 1.2)} aria-label="Zoom in">
          <Icon name="plus" size={15} />
        </button>
        <button className="icon-btn" onClick={() => zoomAt(box.current!.clientWidth / 2, box.current!.clientHeight / 2, 1 / 1.2)} aria-label="Zoom out">
          <svg width="15" height="15" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="1.7" fill="none" strokeLinecap="round"><path d="M5 12h14" /></svg>
        </button>
        <button className="icon-btn" onClick={fit} aria-label="Fit to view" title="Fit to view">
          <Icon name="fit" size={15} />
        </button>
      </div>
    </div>
  );
}

export { DRAG_TYPE };
