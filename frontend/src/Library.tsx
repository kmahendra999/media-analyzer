import { fmtDate, fmtTime, type MediaBrief, thumbUrl } from "./api";
import { Icon } from "./icons";

export type Layout = "grid" | "list" | "timeline";

const MATCH_LABEL: Record<string, string> = {
  visual: "Looks like your search",
  transcript: "Said",
  scene: "Shown",
  description: "Description",
  summary: "Summary",
  "text in image": "Text in image",
  document: "In the text",
  tags: "Tags",
  notes: "Your notes",
  person: "Person",
  filename: "File name",
};

function matchLine(m: MediaBrief): string | null {
  if (!m.match) return null;
  const { source, snippet, start } = m.match;
  const at = start != null ? ` at ${fmtTime(start)}` : "";
  const label = MATCH_LABEL[source] ?? source;
  return snippet ? `${label}${at}: ${snippet}` : `${label}${at}`;
}

function Thumb({ m }: { m: MediaBrief }) {
  const busy = m.status === "pending" || m.status === "processing";
  return (
    <div className={`thumb kind-${m.kind}`}>
      {m.has_thumb ? (
        <img src={thumbUrl(m)} alt="" loading="lazy" />
      ) : (
        <div className="thumb-empty">
          <Icon name={m.kind} size={30} />
        </div>
      )}
      <span className="badge kind-badge" title={m.kind}>
        <Icon name={m.kind} size={13} />
        {m.duration ? fmtTime(m.duration) : null}
      </span>
      {m.color_label && <span className={`label-dot label-${m.color_label}`} title={`${m.color_label} label`} />}
      {busy && (
        <div className="thumb-busy">
          <span className="spinner" />
          <span>{m.status === "processing" ? (m.stage ?? "Analyzing") : "Waiting"}</span>
        </div>
      )}
      {m.status === "error" && (
        <div className="thumb-busy thumb-error" title={m.error ?? ""}>
          <Icon name="warn" />
          <span>Could not analyze</span>
        </div>
      )}
    </div>
  );
}

function Stars({ n }: { n: number }) {
  if (!n) return null;
  return (
    <span className="stars-inline" aria-label={`${n} of 5 stars`}>
      {"★".repeat(n)}
    </span>
  );
}

function Card({ m, onOpen }: { m: MediaBrief; onOpen: (m: MediaBrief) => void }) {
  const line = matchLine(m);
  return (
    <button className="card" onClick={() => onOpen(m)}>
      <Thumb m={m} />
      <div className="card-body">
        <div className="card-title">
          <span className="ellipsis">{m.filename}</span>
          <Stars n={m.rating} />
        </div>
        {line && <div className="card-match">{line}</div>}
      </div>
    </button>
  );
}

function monthKey(m: MediaBrief): string {
  const d = m.date ? new Date(m.date) : null;
  return d && !isNaN(d.getTime())
    ? d.toLocaleDateString(undefined, { year: "numeric", month: "long" })
    : "Undated";
}

export function Library({
  items,
  layout,
  size,
  onOpen,
}: {
  items: MediaBrief[];
  layout: Layout;
  size: number;
  onOpen: (m: MediaBrief) => void;
}) {
  const style = { "--card": `${size}px` } as React.CSSProperties;

  if (layout === "list") {
    return (
      <div className="list">
        <div className="list-row list-head">
          <span />
          <span>Name</span>
          <span>Date</span>
          <span>Length / size</span>
          <span>Quality</span>
          <span>About</span>
        </div>
        {items.map((m) => (
          <button key={m.id} className="list-row" onClick={() => onOpen(m)}>
            <Thumb m={m} />
            <span className="list-name">
              <span className="ellipsis">{m.filename}</span>
              <Stars n={m.rating} />
            </span>
            <span className="muted">{fmtDate(m.date)}</span>
            <span className="muted">
              {m.duration ? fmtTime(m.duration) : m.width ? `${m.width}×${m.height}` : ""}
            </span>
            <span>{m.quality_label && <span className={`pill q-${m.quality_label.toLowerCase()}`}>{m.quality_label}</span>}</span>
            <span className="muted clamp-2">{matchLine(m) ?? m.blurb}</span>
          </button>
        ))}
      </div>
    );
  }

  if (layout === "timeline") {
    const sorted = [...items].sort((a, b) => (b.date ?? "").localeCompare(a.date ?? ""));
    const groups: { key: string; items: MediaBrief[] }[] = [];
    for (const m of sorted) {
      const key = monthKey(m);
      const last = groups[groups.length - 1];
      if (last && last.key === key) last.items.push(m);
      else groups.push({ key, items: [m] });
    }
    return (
      <div className="timeline">
        {groups.map((g) => (
          <section key={g.key}>
            <h2 className="timeline-head">
              {g.key} <span className="muted">{g.items.length}</span>
            </h2>
            <div className="grid" style={style}>
              {g.items.map((m) => (
                <Card key={m.id} m={m} onOpen={onOpen} />
              ))}
            </div>
          </section>
        ))}
      </div>
    );
  }

  return (
    <div className="grid" style={style}>
      {items.map((m) => (
        <Card key={m.id} m={m} onOpen={onOpen} />
      ))}
    </div>
  );
}
