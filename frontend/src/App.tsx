import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Filters, KIND_LABEL, type Kind, type MediaBrief, type Status } from "./api";
import { DetailView } from "./Detail";
import { Graph } from "./Graph";
import { Icon } from "./icons";
import { ImportDialog } from "./ImportDialog";
import { type Layout, Library } from "./Library";
import { People } from "./People";
import { Storage } from "./Storage";

type View = "library" | "people" | "graph" | "storage";

const EMPTY: Filters = { q: "", kind: "", tag: "", person: 0, personLabel: "", sort: "added" };
const KINDS: Kind[] = ["image", "video", "audio", "document"];

export function App() {
  const [view, setView] = useState<View>("library");
  const [filters, setFilters] = useState<Filters>(EMPTY);
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<MediaBrief[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [status, setStatus] = useState<Status | null>(null);
  const [open, setOpen] = useState<{ id: number; seekTo: number | null } | null>(null);
  const [layout, setLayout] = useState<Layout>("grid");
  const [size, setSize] = useState(220);
  const [importing, setImporting] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const request = useRef(0);

  const loadItems = useCallback(() => {
    const mine = ++request.current;
    api.list(filters).then(
      (r) => {
        if (mine !== request.current) return; // a newer request is already on its way
        setItems(r.items);
        setError("");
        setLoading(false);
      },
      (e: Error) => {
        if (mine !== request.current) return;
        setError(e.message);
        setLoading(false);
      },
    );
  }, [filters]);

  useEffect(() => {
    setLoading(true);
    loadItems();
  }, [loadItems]);

  // Poll the analysis queue; refresh what is on screen whenever it moves.
  const signature = useRef("");
  const finished = useRef("");
  useEffect(() => {
    const tick = () =>
      api.status().then(
        (s) => {
          setStatus(s);
          const sig = `${s.total}:${s.pending}:${s.errors}:${s.current?.id}:${s.current?.stage}`;
          if (signature.current && sig !== signature.current) loadItems();
          signature.current = sig;
          // People and connections only change when an item finishes, not at every stage.
          const done = `${s.total}:${s.pending}:${s.people}`;
          if (finished.current && done !== finished.current) setRefreshKey((k) => k + 1);
          finished.current = done;
        },
        () => setStatus(null),
      );
    void tick();
    const t = setInterval(tick, 2500);
    return () => clearInterval(t);
  }, [loadItems]);

  const showLibrary = (patch: Partial<Filters>) => {
    setFilters({ ...EMPTY, sort: filters.sort, ...patch });
    setQuery(patch.q ?? "");
    setOpen(null);
    setView("library");
  };

  const filtered = Boolean(filters.q || filters.kind || filters.tag || filters.person);
  const queue = status?.pending ?? 0;

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo" aria-hidden="true" />
          {status?.app ?? "Media Analyzer"}
        </div>
        <nav aria-label="Views">
          {(
            [
              ["library", "grid", "Library"],
              ["people", "people", "People"],
              ["graph", "graph", "Connections"],
              ["storage", "storage", "Storage"],
            ] as const
          ).map(([v, icon, label]) => (
            <button key={v} className={view === v ? "on" : ""} onClick={() => setView(v)} aria-current={view === v}>
              <Icon name={icon} size={16} /> {label}
            </button>
          ))}
        </nav>
        <form
          className="search"
          role="search"
          onSubmit={(e) => {
            e.preventDefault();
            setFilters({ ...filters, q: query.trim() });
            setView("library");
          }}
        >
          <Icon name="search" size={16} />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Describe what you're looking for…"
            aria-label="Search your media"
          />
          {(query || filters.q) && (
            <button
              type="button"
              className="icon-btn small-btn"
              aria-label="Clear search"
              onClick={() => {
                setQuery("");
                setFilters({ ...filters, q: "" });
              }}
            >
              <Icon name="close" size={14} />
            </button>
          )}
        </form>
        <button className="btn btn-primary" onClick={() => setImporting(true)}>
          <Icon name="plus" size={16} /> Add media
        </button>
      </header>

      {view === "library" && (
        <div className="toolbar">
          <div className="seg" role="group" aria-label="Media type">
            <button className={filters.kind === "" ? "on" : ""} onClick={() => setFilters({ ...filters, kind: "" })}>
              All <span className="count">{status?.total ?? ""}</span>
            </button>
            {KINDS.map((k) => (
              <button key={k} className={filters.kind === k ? "on" : ""} onClick={() => setFilters({ ...filters, kind: k })}>
                {KIND_LABEL[k]} <span className="count">{status?.kinds[k] ?? 0}</span>
              </button>
            ))}
          </div>
          {filters.tag && (
            <span className="chip chip-filter">
              Tag: {filters.tag}
              <button className="chip-x" onClick={() => setFilters({ ...filters, tag: "" })} aria-label="Clear tag filter">×</button>
            </span>
          )}
          {filters.person > 0 && (
            <span className="chip chip-filter">
              Person: {filters.personLabel}
              <button className="chip-x" onClick={() => setFilters({ ...filters, person: 0, personLabel: "" })} aria-label="Clear person filter">×</button>
            </span>
          )}
          <span className="spacer" />
          {!filters.q && (
            <label className="select-label">
              <span className="muted small">Sort</span>
              <select value={filters.sort} onChange={(e) => setFilters({ ...filters, sort: e.target.value })}>
                <option value="added">Recently added</option>
                <option value="date">Date taken</option>
                <option value="name">Name</option>
                <option value="rating">Rating</option>
                <option value="quality">Quality</option>
              </select>
            </label>
          )}
          {layout !== "list" && (
            <input
              type="range"
              min={140}
              max={380}
              value={size}
              onChange={(e) => setSize(Number(e.target.value))}
              aria-label="Thumbnail size"
            />
          )}
          <div className="seg" role="group" aria-label="Layout">
            {(["grid", "list", "timeline"] as const).map((l) => (
              <button key={l} className={layout === l ? "on" : ""} onClick={() => setLayout(l)} aria-label={`${l} layout`} title={`${l[0].toUpperCase()}${l.slice(1)}`}>
                <Icon name={l} size={16} />
              </button>
            ))}
          </div>
        </div>
      )}

      <main className={`content ${view === "storage" ? "content-flush" : ""}`}>
        {view === "library" &&
          (error ? (
            <div className="empty">
              <h2>Can't reach the library</h2>
              <p>{error}</p>
              <button className="btn" onClick={loadItems}>Try again</button>
            </div>
          ) : loading && items.length === 0 ? (
            <div className="empty"><span className="spinner" /></div>
          ) : items.length === 0 ? (
            filtered ? (
              <div className="empty">
                <h2>Nothing matched</h2>
                <p>
                  {filters.q
                    ? "Try describing it another way, or remove a filter. Items still being analyzed are not searchable yet."
                    : "No items fit these filters."}
                </p>
                <button className="btn" onClick={() => showLibrary({})}>Show everything</button>
              </div>
            ) : (
              <div className="empty">
                <h2>Your library is empty</h2>
                <p>Add a folder of photos, videos, recordings or documents. Everything is analyzed on this computer.</p>
                <button className="btn btn-primary" onClick={() => setImporting(true)}>
                  <Icon name="plus" size={16} /> Add media
                </button>
              </div>
            )
          ) : (
            <>
              {filters.q && (
                <p className="result-count">
                  {items.length} {items.length === 1 ? "result" : "results"} for “{filters.q}”, best match first
                </p>
              )}
              <Library
                items={items}
                layout={layout}
                size={size}
                onOpen={(m) => setOpen({ id: m.id, seekTo: m.match?.start ?? null })}
              />
            </>
          ))}
        {view === "people" && <People refreshKey={refreshKey} onShow={(id, label) => showLibrary({ person: id, personLabel: label })} />}
        {view === "graph" && (
          <Graph
            refreshKey={refreshKey}
            onTag={(tag) => showLibrary({ tag })}
            onPerson={(id, label) => showLibrary({ person: id, personLabel: label })}
          />
        )}
        {view === "storage" && <Storage />}
      </main>

      <footer className="statusbar">
        {status === null ? (
          <span className="warn-text"><Icon name="warn" size={14} /> Not connected to the Media Analyzer service</span>
        ) : queue > 0 ? (
          <span>
            <span className="spinner" /> Analyzing {status.current?.filename ?? "…"}
            {status.current?.stage ? ` · ${status.current.stage}` : ""}
            {queue > 1 ? ` · ${queue - 1} waiting` : ""}
          </span>
        ) : (
          <span className="muted">{status.total} items · everything analyzed</span>
        )}
        {status && status.errors > 0 && (
          <span className="warn-text">{status.errors} could not be analyzed</span>
        )}
        {status?.backup && view !== "storage" && (
          <button className="link-plain" onClick={() => setView("storage")}>
            <span className="spinner" /> {status.backup.kind === "verify" ? "Verifying" : "Backing up"} “{status.backup.name}”
            {status.backup.percent != null ? ` · ${status.backup.percent}%` : ""}
          </button>
        )}
        {status && !status.language_model_ready && (
          <span className="warn-text">
            <Icon name="warn" size={14} /> Local language model is not running: descriptions, summaries and translation are paused
          </span>
        )}
        <span className="spacer" />
        <span className="muted">Runs entirely on this computer</span>
      </footer>

      {open && (
        <DetailView
          id={open.id}
          seekTo={open.seekTo}
          ids={items.map((m) => m.id)}
          languages={status?.languages ?? {}}
          onClose={() => setOpen(null)}
          onNavigate={(id) => setOpen({ id, seekTo: items.find((m) => m.id === id)?.match?.start ?? null })}
          onFilterTag={(tag) => showLibrary({ tag })}
          onFilterPerson={(id, label) => showLibrary({ person: id, personLabel: label })}
          onChanged={loadItems}
        />
      )}
      {importing && <ImportDialog onClose={() => setImporting(false)} onImported={loadItems} />}
    </div>
  );
}
