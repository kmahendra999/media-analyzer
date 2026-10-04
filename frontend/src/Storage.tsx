import { useCallback, useEffect, useRef, useState } from "react";
import {
  type Graph,
  type GraphNode,
  type Issue,
  type NodeProgress,
  type NodeType,
  type RunBrief,
  type RunDetail,
  type Schedule,
  storage,
  type Workflow,
  type WorkflowBrief,
} from "./api";
import { Icon } from "./icons";
import { Canvas, DRAG_TYPE, type Selection } from "./storage/Canvas";
import { Inspector } from "./storage/Inspector";
import { GROUPS, makeNode, NODE_SPECS, NODE_W } from "./storage/nodes";
import { RunsPanel } from "./storage/Runs";

const EMPTY: Graph = { nodes: [], edges: [] };
const LAST_KEY = "media-analyzer.storage.last";

function scheduleLabel(s: Schedule): string {
  if (s.kind === "interval") {
    const m = s.every_minutes ?? 60;
    return m % 1440 === 0 ? `Every ${m / 1440} day${m > 1440 ? "s" : ""}` : m % 60 === 0 ? `Every ${m / 60} h` : `Every ${m} min`;
  }
  if (s.kind === "daily") return `Daily at ${s.at ?? "02:00"}`;
  if (s.kind === "on_connect") return "When the drive is plugged in";
  return "Run manually";
}

export function Storage() {
  const [list, setList] = useState<WorkflowBrief[] | null>(null);
  const [wf, setWf] = useState<Workflow | null>(null);
  const [graph, setGraph] = useState<Graph>(EMPTY);
  const [name, setName] = useState("");
  const [schedule, setSchedule] = useState<Schedule>({ kind: "manual" });
  const [issues, setIssues] = useState<Issue[]>([]);
  const [selected, setSelected] = useState<Selection>(null);
  const [runs, setRuns] = useState<RunBrief[]>([]);
  const [liveId, setLiveId] = useState<number | null>(null);
  const [live, setLive] = useState<RunDetail | null>(null);
  const [lastProgress, setLastProgress] = useState<Record<string, NodeProgress> | null>(null);
  const [saveState, setSaveState] = useState<"saved" | "dirty" | "saving" | "error">("saved");
  const [flash, setFlash] = useState("");
  const [menu, setMenu] = useState<"run" | "schedule" | "more" | "issues" | null>(null);
  const [error, setError] = useState("");
  const edits = useRef(0);
  const flashTimer = useRef<number | undefined>(undefined);

  const say = useCallback((msg: string) => {
    setFlash(msg);
    window.clearTimeout(flashTimer.current);
    flashTimer.current = window.setTimeout(() => setFlash(""), 3500);
  }, []);

  const refreshList = useCallback(() => storage.list().then(setList, (e: Error) => setError(e.message)), []);

  const open = useCallback(
    async (id: number) => {
      try {
        const w = await storage.get(id);
        setWf(w);
        setGraph(w.graph);
        setName(w.name);
        setSchedule(w.schedule);
        setIssues(w.issues);
        setSelected(null);
        setSaveState("saved");
        setLive(null);
        setLiveId(w.running_run_id);
        setLastProgress(null);
        localStorage.setItem(LAST_KEY, String(id));
        const rs = await storage.runs(id);
        setRuns(rs);
        if (!w.running_run_id && rs[0]) storage.runDetail(rs[0].id).then((d) => setLastProgress(d.progress), () => undefined);
      } catch (e) {
        setError((e as Error).message);
      }
    },
    [],
  );

  useEffect(() => {
    storage.list().then(
      (l) => {
        setList(l);
        const last = Number(localStorage.getItem(LAST_KEY));
        const pick = l.find((w) => w.id === last) ?? l[0];
        if (pick) void open(pick.id);
      },
      (e: Error) => setError(e.message),
    );
  }, [open]);

  // --- editing + autosave ---

  const edit = (g: Graph) => {
    setGraph(g);
    edits.current += 1;
    setSaveState("dirty");
  };

  useEffect(() => {
    if (!wf || saveState !== "dirty") return;
    const mine = edits.current;
    const t = window.setTimeout(async () => {
      setSaveState("saving");
      try {
        const saved = await storage.save(wf.id, { graph, name: name.trim() || undefined });
        setIssues(saved.issues);
        setSaveState(edits.current === mine ? "saved" : "dirty");
        setList((l) => l?.map((w) => (w.id === wf.id ? { ...w, name: saved.name } : w)) ?? l);
      } catch (e) {
        setSaveState("error");
        say(`Couldn't save: ${(e as Error).message}`);
      }
    }, 600);
    return () => window.clearTimeout(t);
  }, [graph, name, saveState, wf, say]);

  const rename = (n: string) => {
    setName(n);
    edits.current += 1;
    setSaveState("dirty");
  };

  const addNode = (type: NodeType) => {
    const xs = graph.nodes.map((n) => n.x);
    const x = xs.length ? Math.max(...xs) + NODE_W + 60 : 80;
    const y = graph.nodes.length ? Math.min(...graph.nodes.map((n) => n.y)) : 80;
    const node = makeNode(type, x, y);
    edit({ ...graph, nodes: [...graph.nodes, node] });
    setSelected({ kind: "node", id: node.id });
  };

  const updateNode = (node: GraphNode) => edit({ ...graph, nodes: graph.nodes.map((n) => (n.id === node.id ? node : n)) });

  const deleteSelection = useCallback(() => {
    if (!selected) return;
    if (selected.kind === "node") {
      edit({
        nodes: graph.nodes.filter((n) => n.id !== selected.id),
        edges: graph.edges.filter((e) => e.from !== selected.id && e.to !== selected.id),
      });
    } else {
      edit({ ...graph, edges: graph.edges.filter((e) => e.id !== selected.id) });
    }
    setSelected(null);
  }, [graph, selected]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) || el.isContentEditable) return;
      if (e.key === "Delete" || e.key === "Backspace") {
        e.preventDefault();
        deleteSelection();
      }
      if (e.key === "Escape") {
        setSelected(null);
        setMenu(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [deleteSelection]);

  // --- runs ---

  useEffect(() => {
    if (liveId == null) return;
    let stop = false;
    const tick = async () => {
      try {
        const d = await storage.runDetail(liveId);
        if (stop) return;
        setLive(d);
        if (d.status !== "running") {
          setLive(null);
          setLiveId(null);
          setLastProgress(d.progress);
          if (wf) storage.runs(wf.id).then(setRuns, () => undefined);
          void refreshList();
        }
      } catch {
        if (!stop) {
          setLive(null);
          setLiveId(null);
        }
      }
    };
    void tick();
    const t = window.setInterval(tick, 1000);
    return () => {
      stop = true;
      window.clearInterval(t);
    };
  }, [liveId, wf, refreshList]);

  // Runs can also start on a schedule; notice them while this workflow is open.
  useEffect(() => {
    if (!wf || liveId != null) return;
    const t = window.setInterval(async () => {
      try {
        const l = await storage.list();
        setList(l);
        const mine = l.find((w) => w.id === wf.id);
        if (mine?.running_run_id) {
          setLiveId(mine.running_run_id);
          storage.runs(wf.id).then(setRuns, () => undefined);
        }
      } catch {
        /* the next tick will try again */
      }
    }, 3000);
    return () => window.clearInterval(t);
  }, [wf, liveId]);

  const startRun = async (full = false) => {
    if (!wf) return;
    setMenu(null);
    try {
      const { run_id } = await storage.run(wf.id, full);
      setLiveId(run_id);
      storage.runs(wf.id).then(setRuns, () => undefined);
    } catch (e) {
      say((e as Error).message);
    }
  };

  const startVerify = async () => {
    if (!wf) return;
    try {
      const { run_id } = await storage.verify(wf.id);
      setLiveId(run_id);
      storage.runs(wf.id).then(setRuns, () => undefined);
    } catch (e) {
      say((e as Error).message);
    }
  };

  const cancelRun = (id: number) => storage.cancel(id).catch((e: Error) => say(e.message));

  const saveSchedule = async (s: Schedule) => {
    if (!wf) return;
    setSchedule(s);
    try {
      const saved = await storage.save(wf.id, { schedule: s });
      setSchedule(saved.schedule);
      void refreshList();
    } catch (e) {
      say((e as Error).message);
    }
  };

  const createWorkflow = async () => {
    setMenu(null);
    try {
      const w = await storage.create();
      await refreshList();
      await open(w.id);
    } catch (e) {
      say((e as Error).message);
    }
  };

  const deleteWorkflow = async () => {
    if (!wf) return;
    setMenu(null);
    if (!window.confirm(`Delete “${name}”?\n\nFiles already copied to its destinations are left as they are.`)) return;
    try {
      await storage.remove(wf.id);
      const l = await storage.list();
      setList(l);
      setWf(null);
      setGraph(EMPTY);
      setRuns([]);
      if (l[0]) void open(l[0].id);
    } catch (e) {
      say((e as Error).message);
    }
  };

  // --- render ---

  if (error) {
    return (
      <div className="empty">
        <h2>Can't load storage workflows</h2>
        <p>{error}</p>
      </div>
    );
  }
  if (list === null) return <div className="empty"><span className="spinner" /></div>;

  if (list.length === 0 || !wf) {
    return (
      <div className="empty storage-intro">
        <Icon name="storage" size={36} />
        <h2>Back up and move your media with a workflow</h2>
        <p>
          Connect sources to destinations on a canvas: your library or any folder on one side, an external drive, a server
          or cloud storage on the other, with encryption, compression and filters in between. Runs are incremental and
          never delete anything at the destination.
        </p>
        <button className="btn btn-primary" onClick={createWorkflow}>
          <Icon name="plus" size={16} /> Create a workflow
        </button>
      </div>
    );
  }

  const errors = issues.filter((i) => i.level === "error");
  const selectedNode = selected?.kind === "node" ? graph.nodes.find((n) => n.id === selected.id) : undefined;
  const progress = live?.progress ?? lastProgress;
  const hasDrive = graph.nodes.some((n) => n.type === "drive");

  return (
    <div className="storage" onClick={() => menu && setMenu(null)}>
      <div className="storage-bar">
        <select className="wf-select" value={wf.id} onChange={(e) => open(Number(e.target.value))} aria-label="Workflow">
          {list.map((w) => (
            <option key={w.id} value={w.id}>
              {w.name}
            </option>
          ))}
        </select>
        <input className="wf-name" value={name} onChange={(e) => rename(e.target.value)} aria-label="Workflow name" />
        <span className={`save-state ${saveState}`}>
          {saveState === "saved" ? "Saved" : saveState === "error" ? "Not saved" : "Saving…"}
        </span>
        <span className="spacer" />

        {issues.length > 0 && (
          <span className="menu-anchor">
            <button
              className={`btn ${errors.length ? "btn-issue" : ""}`}
              onClick={(e) => {
                e.stopPropagation();
                setMenu(menu === "issues" ? null : "issues");
              }}
            >
              <Icon name="warn" size={15} />
              {errors.length ? `${errors.length} to fix` : `${issues.length} note${issues.length > 1 ? "s" : ""}`}
            </button>
            {menu === "issues" && (
              <ul className="menu issues-menu" onClick={(e) => e.stopPropagation()}>
                {issues.map((i, n) => (
                  <li key={n} className={`level-${i.level}`}>
                    <button
                      onClick={() => {
                        if (i.node) setSelected({ kind: "node", id: i.node });
                        setMenu(null);
                      }}
                    >
                      {i.message}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </span>
        )}

        <span className="menu-anchor">
          <button
            className="btn"
            onClick={(e) => {
              e.stopPropagation();
              setMenu(menu === "schedule" ? null : "schedule");
            }}
            title="Schedule"
          >
            <Icon name="clock" size={15} /> {scheduleLabel(schedule)}
          </button>
          {menu === "schedule" && (
            <div className="menu schedule-menu" onClick={(e) => e.stopPropagation()}>
              <label className="radio">
                <input type="radio" checked={schedule.kind === "manual"} onChange={() => saveSchedule({ kind: "manual" })} />
                <span>Only when I press Run</span>
              </label>
              <label className="radio">
                <input type="radio" checked={schedule.kind === "interval"} onChange={() => saveSchedule({ kind: "interval", every_minutes: schedule.every_minutes ?? 360 })} />
                <span>
                  Every{" "}
                  <select
                    value={schedule.every_minutes ?? 360}
                    disabled={schedule.kind !== "interval"}
                    onChange={(e) => saveSchedule({ kind: "interval", every_minutes: Number(e.target.value) })}
                  >
                    <option value={15}>15 minutes</option>
                    <option value={60}>hour</option>
                    <option value={360}>6 hours</option>
                    <option value={720}>12 hours</option>
                    <option value={1440}>day</option>
                    <option value={10080}>week</option>
                  </select>
                </span>
              </label>
              <label className="radio">
                <input type="radio" checked={schedule.kind === "daily"} onChange={() => saveSchedule({ kind: "daily", at: schedule.at ?? "02:00" })} />
                <span>
                  Daily at{" "}
                  <input type="time" value={schedule.at ?? "02:00"} disabled={schedule.kind !== "daily"} onChange={(e) => saveSchedule({ kind: "daily", at: e.target.value })} />
                </span>
              </label>
              <label className={`radio ${hasDrive ? "" : "disabled"}`}>
                <input type="radio" checked={schedule.kind === "on_connect"} disabled={!hasDrive} onChange={() => saveSchedule({ kind: "on_connect" })} />
                <span>
                  Whenever the external drive is plugged in
                  {!hasDrive && <small>Add an external drive node to use this.</small>}
                </span>
              </label>
              <p className="muted small">Scheduled runs happen while Media Analyzer is open. A missed daily run is caught up at the next start.</p>
            </div>
          )}
        </span>

        <button className="btn" onClick={startVerify} disabled={!!liveId || runs.length === 0} title="Re-read every file at the destinations and compare it with what was written">
          <Icon name="shield" size={15} /> Verify
        </button>

        {liveId ? (
          <button className="btn btn-primary" onClick={() => cancelRun(liveId)}>
            <Icon name="stop" size={15} /> Stop
          </button>
        ) : (
          <span className="menu-anchor split">
            <button className="btn btn-primary" onClick={() => startRun(false)} disabled={errors.length > 0} title={errors.length ? "Fix the problems first" : "Copy new and changed files"}>
              <Icon name="play" size={14} fill /> Run now
            </button>
            <button
              className="btn btn-primary split-arrow"
              aria-label="More run options"
              disabled={errors.length > 0}
              onClick={(e) => {
                e.stopPropagation();
                setMenu(menu === "run" ? null : "run");
              }}
            >
              <span className="chev down"><Icon name="chevron" size={13} /></span>
            </button>
            {menu === "run" && (
              <ul className="menu" onClick={(e) => e.stopPropagation()}>
                <li><button onClick={() => startRun(true)}>Copy everything again<small>Ignore what was copied before. Use after changing a passphrase or if a destination was emptied.</small></button></li>
              </ul>
            )}
          </span>
        )}

        <span className="menu-anchor">
          <button
            className="icon-btn"
            aria-label="More"
            onClick={(e) => {
              e.stopPropagation();
              setMenu(menu === "more" ? null : "more");
            }}
          >
            <Icon name="more" size={16} />
          </button>
          {menu === "more" && (
            <ul className="menu menu-right" onClick={(e) => e.stopPropagation()}>
              <li><button onClick={createWorkflow}>New workflow</button></li>
              <li><button className="danger" onClick={deleteWorkflow}>Delete this workflow</button></li>
            </ul>
          )}
        </span>
      </div>

      <div className="storage-main">
        <aside className="palette">
          {GROUPS.map((g) => (
            <section key={g}>
              <h3>{g}</h3>
              {(Object.keys(NODE_SPECS) as NodeType[])
                .filter((t) => NODE_SPECS[t].group === g)
                .map((t) => (
                  <button
                    key={t}
                    className={`palette-item group-${g.toLowerCase()}`}
                    draggable
                    onDragStart={(e) => {
                      e.dataTransfer.setData(DRAG_TYPE, t);
                      e.dataTransfer.effectAllowed = "copy";
                    }}
                    onClick={() => addNode(t)}
                    title={NODE_SPECS[t].hint}
                  >
                    <span className="snode-icon">
                      <Icon name={NODE_SPECS[t].icon} size={18} />
                    </span>
                    <span>
                      <span className="palette-label">{NODE_SPECS[t].label}</span>
                      <span className="muted small">{NODE_SPECS[t].hint}</span>
                    </span>
                  </button>
                ))}
            </section>
          ))}
          <p className="muted small palette-note">Nothing is ever deleted at a destination. Runs copy only new and changed files.</p>
        </aside>

        <div className="canvas-wrap">
          <Canvas graph={graph} selected={selected} progress={progress} issues={issues} onChange={edit} onSelect={setSelected} onFlash={say} />
          {flash && <div className="flash">{flash}</div>}
        </div>

        {selectedNode && (
          <Inspector
            key={selectedNode.id}
            workflowId={wf.id}
            node={selectedNode}
            issues={issues.filter((i) => i.node === selectedNode.id)}
            onChange={updateNode}
            onDelete={deleteSelection}
          />
        )}
      </div>

      <RunsPanel runs={runs} liveRun={live} onCancel={cancelRun} />
    </div>
  );
}

