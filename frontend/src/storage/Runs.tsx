import { useEffect, useRef, useState } from "react";
import { fmtSize, type RunBrief, type RunDetail, storage } from "../api";
import { Icon } from "../icons";

const STATUS_LABEL: Record<string, string> = {
  running: "Running",
  done: "Completed",
  done_with_errors: "Completed with problems",
  failed: "Failed",
  cancelled: "Cancelled",
};

export function describeRun(r: RunBrief): string {
  const s = r.summary;
  if (r.status === "failed" && s.error) return s.error;
  if (r.kind === "verify") {
    if (s.ok == null) return "";
    const problems = [s.missing ? `${s.missing} missing` : "", s.changed ? `${s.changed} changed` : ""].filter(Boolean);
    return problems.length ? `${s.ok} intact, ${problems.join(", ")}` : `All ${s.ok} files intact`;
  }
  if (s.copied == null) return "";
  return `${s.copied} copied (${fmtSize(s.bytes ?? 0) || "0 B"}), ${s.skipped ?? 0} unchanged${s.failed ? `, ${s.failed} failed` : ""}`;
}

export function when(ts: number): string {
  const d = new Date(ts * 1000);
  const today = new Date();
  const sameDay = d.toDateString() === today.toDateString();
  return sameDay
    ? d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString(undefined, { month: "short", day: "numeric" }) + " " + d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

function duration(r: RunBrief): string {
  const end = r.finished_at ?? Date.now() / 1000;
  const s = Math.max(0, Math.round(end - r.started_at));
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

export function RunsPanel({
  runs,
  liveRun,
  onCancel,
}: {
  runs: RunBrief[];
  liveRun: RunDetail | null;
  onCancel: (id: number) => void;
}) {
  const [open, setOpen] = useState(true);
  const [picked, setPicked] = useState<number | null>(null);
  const [detail, setDetail] = useState<RunDetail | null>(null);
  const logRef = useRef<HTMLPreElement>(null);

  const shownId = picked ?? liveRun?.id ?? runs[0]?.id ?? null;

  useEffect(() => {
    if (shownId == null) {
      setDetail(null);
      return;
    }
    if (liveRun && liveRun.id === shownId) {
      setDetail(liveRun);
      return;
    }
    storage.runDetail(shownId).then(setDetail, () => setDetail(null));
  }, [shownId, liveRun]);

  useEffect(() => {
    const el = logRef.current;
    if (el && detail?.status === "running") el.scrollTop = el.scrollHeight;
  }, [detail?.log.length, detail?.status]);

  return (
    <section className={`runs ${open ? "" : "closed"}`}>
      <header>
        <button className="runs-toggle" onClick={() => setOpen(!open)} aria-expanded={open}>
          <span className={`chev ${open ? "down" : ""}`}>
            <Icon name="chevron" size={14} />
          </span>
          History
          {liveRun && <span className="pill pill-live"><span className="spinner" /> {liveRun.kind === "verify" ? "verifying" : "backing up"}</span>}
        </button>
        {runs.length > 0 && !liveRun && <span className="muted small">Last run {when(runs[0].started_at)}: {describeRun(runs[0]) || STATUS_LABEL[runs[0].status]}</span>}
      </header>
      {open && (
        <div className="runs-body">
          <ul className="runs-list">
            {runs.length === 0 && <li className="muted small pad">Nothing has run yet.</li>}
            {runs.map((r) => (
              <li key={r.id}>
                <button className={r.id === shownId ? "on" : ""} onClick={() => setPicked(r.id)}>
                  <span className={`run-dot st-${r.status}`} />
                  <span className="run-main">
                    <span>
                      {r.kind === "verify" ? "Verify" : "Backup"} · {when(r.started_at)}
                      {r.trigger === "schedule" && <span className="muted"> · scheduled</span>}
                    </span>
                    <span className="muted small ellipsis">{describeRun(r) || STATUS_LABEL[r.status]}</span>
                  </span>
                  <span className="muted small">{duration(r)}</span>
                </button>
              </li>
            ))}
          </ul>
          <div className="runs-detail">
            {detail ? (
              <>
                <div className="runs-detail-head">
                  <strong>{STATUS_LABEL[detail.status]}</strong>
                  <span className="muted small">{describeRun(detail)}</span>
                  <span className="spacer" />
                  {detail.status === "running" && (
                    <button className="btn" onClick={() => onCancel(detail.id)}>
                      <Icon name="stop" size={14} /> Stop
                    </button>
                  )}
                </div>
                <pre ref={logRef} className="runs-log">{detail.log.join("\n") || "…"}</pre>
              </>
            ) : (
              <div className="muted small pad">Select a run to see what it did.</div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
