import { forceCenter, forceCollide, forceLink, forceManyBody, forceSimulation, type SimulationNodeDatum } from "d3-force";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, type GraphData } from "./api";

type Node = GraphData["nodes"][number] & SimulationNodeDatum;
interface Link {
  source: Node;
  target: Node;
  weight: number;
}

const radius = (n: Node) => 7 + Math.min(16, Math.sqrt(n.count) * 3.5);

export function Graph({
  refreshKey,
  onTag,
  onPerson,
}: {
  refreshKey: number;
  onTag: (tag: string) => void;
  onPerson: (id: number, label: string) => void;
}) {
  const [data, setData] = useState<GraphData | null>(null);
  const [error, setError] = useState("");
  const [, setTick] = useState(0);
  const [hover, setHover] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 900, h: 600 });
  const drag = useRef<{ node: Node; moved: boolean; x: number; y: number } | null>(null);

  // Positions survive a data refresh, so the picture doesn't jump while analysis adds to it.
  const positions = useRef(new Map<string, { x: number; y: number }>());
  const lastJson = useRef("");

  useEffect(() => {
    api.graph().then(
      (g) => {
        const j = JSON.stringify(g);
        if (j === lastJson.current) return;
        lastJson.current = j;
        setData(g);
      },
      (e: Error) => setError(e.message),
    );
  }, [refreshKey]);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setSize({ w: el.clientWidth, h: el.clientHeight }));
    ro.observe(el);
    return () => ro.disconnect();
  }, [data]);

  const { nodes, links } = useMemo(() => {
    const nodes: Node[] = (data?.nodes ?? []).map((n) => ({ ...n, ...positions.current.get(n.id) }));
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const links: Link[] = (data?.edges ?? [])
      .filter((e) => byId.has(e.source) && byId.has(e.target))
      .map((e) => ({ source: byId.get(e.source)!, target: byId.get(e.target)!, weight: e.weight }));
    return { nodes, links };
  }, [data]);

  useEffect(() => {
    if (nodes.length === 0) return;
    const sim = forceSimulation(nodes)
      .force("link", forceLink<Node, Link>(links).distance(80))
      .force("charge", forceManyBody().strength(-320).distanceMax(420))
      .force("center", forceCenter(size.w / 2, size.h / 2))
      .force("collide", forceCollide<Node>().radius((n) => radius(n) + 14))
      .on("tick", () => {
        // Keep every node, and its label, inside the visible area.
        for (const n of nodes) {
          const r = radius(n);
          n.x = Math.max(r + 40, Math.min(size.w - r - 40, n.x ?? 0));
          n.y = Math.max(r + 40, Math.min(size.h - r - 24, n.y ?? 0));
          positions.current.set(n.id, { x: n.x, y: n.y });
        }
        setTick((t) => t + 1);
      });
    return () => {
      sim.stop();
    };
  }, [nodes, links, size.w, size.h]);

  if (error) return <div className="empty">{error}</div>;
  if (!data) return <div className="empty"><span className="spinner" /></div>;
  if (nodes.length === 0) {
    return (
      <div className="empty">
        <h2>Nothing to connect yet</h2>
        <p>Once media is analyzed, the people, places and topics it contains are linked here.</p>
      </div>
    );
  }

  const near = new Set<string>();
  if (hover) {
    near.add(hover);
    for (const l of links) {
      if (l.source.id === hover) near.add(l.target.id);
      if (l.target.id === hover) near.add(l.source.id);
    }
  }
  const open = (n: Node) => (n.type === "person" ? onPerson(Number(n.ref), n.label) : onTag(String(n.ref)));

  return (
    <div className="graph" ref={box}>
      <div className="graph-legend">
        <span><i className="dot node-person" /> People</span>
        <span><i className="dot node-place" /> Places</span>
        <span><i className="dot node-tag" /> Topics</span>
        <span className="muted">A line means they appear in the same item. Click a node to see its media.</span>
      </div>
      <svg
        width={size.w}
        height={size.h}
        onPointerMove={(e) => {
          const d = drag.current;
          if (!d) return;
          // A press that barely moves is a click, not a drag.
          if (!d.moved && Math.hypot(e.clientX - d.x, e.clientY - d.y) < 5) return;
          const r = e.currentTarget.getBoundingClientRect();
          d.node.fx = e.clientX - r.left;
          d.node.fy = e.clientY - r.top;
          d.node.x = d.node.fx;
          d.node.y = d.node.fy;
          d.moved = true;
          setTick((t) => t + 1);
        }}
        onPointerUp={() => {
          const d = drag.current;
          drag.current = null;
          if (d && !d.moved) open(d.node);
        }}
        onPointerLeave={() => {
          drag.current = null;
        }}
      >
        {links.map((l, i) => (
          <line
            key={i}
            x1={l.source.x}
            y1={l.source.y}
            x2={l.target.x}
            y2={l.target.y}
            className={hover && (l.source.id === hover || l.target.id === hover) ? "edge edge-on" : "edge"}
            strokeWidth={Math.min(4, 0.6 + l.weight * 0.6)}
          />
        ))}
        {nodes.map((n) => (
          <g
            key={n.id}
            transform={`translate(${n.x ?? 0},${n.y ?? 0})`}
            className={`node node-${n.type} ${hover && !near.has(n.id) ? "dim" : ""}`}
            onPointerDown={(e) => {
              drag.current = { node: n, moved: false, x: e.clientX, y: e.clientY };
            }}
            onPointerEnter={() => setHover(n.id)}
            onPointerLeave={() => setHover(null)}
            role="button"
            tabIndex={0}
            onKeyDown={(e) => e.key === "Enter" && open(n)}
            aria-label={`${n.label}, ${n.count} items`}
          >
            <circle r={radius(n)} />
            <text y={radius(n) + 13} textAnchor="middle">
              {n.label}
            </text>
          </g>
        ))}
      </svg>
    </div>
  );
}
