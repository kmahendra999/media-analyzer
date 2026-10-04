"""HTTP routes for storage workflows, and the scheduler that runs them unattended."""
import copy
import json
import os
import secrets
import threading
import time
from datetime import datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import db
from . import backends, engine
from .backends import StorageError

router = APIRouter(prefix="/api/storage")

# Secrets never leave the server: they go out as a mask and come back as the same mask when unchanged.
SECRET_FIELDS = {"sftp": ("password",), "s3": ("secret_key",), "encrypt": ("passphrase",)}
MASK = "•" * 8


def _mask(graph: dict) -> dict:
    graph = copy.deepcopy(graph)
    for n in graph.get("nodes", []):
        cfg = n.get("config") or {}
        for f in SECRET_FIELDS.get(n.get("type"), ()):
            if cfg.get(f):
                cfg[f] = MASK
    return graph


def _merge_secrets(new: dict, old: dict) -> dict:
    previous = {n.get("id"): n for n in old.get("nodes", [])}
    for n in new.get("nodes", []):
        cfg = n.setdefault("config", {})
        before = (previous.get(n.get("id")) or {}).get("config") or {}
        for f in SECRET_FIELDS.get(n.get("type"), ()):
            if cfg.get(f) == MASK:
                cfg[f] = before.get(f, "")
        if n.get("type") == "encrypt":
            # A new passphrase gets a new key id, so already-encrypted files are written again.
            if cfg.get("passphrase") and cfg.get("passphrase") == before.get("passphrase") and before.get("key_id"):
                cfg["key_id"] = before["key_id"]
            else:
                cfg["key_id"] = secrets.token_hex(4)
    return new


def _workflow_or_404(workflow_id: int) -> dict:
    wf = db.row("SELECT * FROM workflows WHERE id=?", (workflow_id,))
    if not wf:
        raise HTTPException(404, "No such workflow")
    return wf


def _run_brief(r: dict) -> dict:
    return {
        "id": r["id"], "workflow_id": r["workflow_id"], "kind": r["kind"], "trigger": r["trigger"],
        "status": r["status"], "started_at": r["started_at"], "finished_at": r["finished_at"],
        "summary": json.loads(r["summary"] or "{}"),
    }


def _last_run(workflow_id: int) -> dict | None:
    r = db.row("SELECT * FROM runs WHERE workflow_id=? ORDER BY id DESC LIMIT 1", (workflow_id,))
    return _run_brief(r) if r else None


def _workflow_out(wf: dict) -> dict:
    graph = json.loads(wf["graph"])
    running = engine.active(wf["id"])
    return {
        "id": wf["id"], "name": wf["name"], "graph": _mask(graph),
        "schedule": json.loads(wf["schedule"] or "null") or {"kind": "manual"},
        "issues": engine.validate(graph), "updated_at": wf["updated_at"],
        "last_run": _last_run(wf["id"]),
        "running_run_id": running.id if running else None,
    }


# --- workflows ---------------------------------------------------------------

@router.get("/workflows")
def list_workflows():
    out = []
    for wf in db.rows("SELECT * FROM workflows ORDER BY name COLLATE NOCASE"):
        running = engine.active(wf["id"])
        out.append({"id": wf["id"], "name": wf["name"], "updated_at": wf["updated_at"],
                    "schedule": json.loads(wf["schedule"] or "null") or {"kind": "manual"},
                    "last_run": _last_run(wf["id"]), "running_run_id": running.id if running else None})
    return out


class WorkflowBody(BaseModel):
    name: str | None = None
    graph: dict | None = None
    schedule: dict | None = None


@router.post("/workflows")
def create_workflow(body: WorkflowBody):
    n = db.value("SELECT COUNT(*) FROM workflows") + 1
    name = (body.name or "").strip() or f"Backup {n}"
    now = time.time()
    wid = db.run("INSERT INTO workflows(name, graph, schedule, created_at, updated_at) VALUES(?,?,?,?,?)",
                 (name[:80], json.dumps(body.graph or {"nodes": [], "edges": []}), json.dumps({"kind": "manual"}), now, now)).lastrowid
    return _workflow_out(_workflow_or_404(wid))


@router.get("/workflows/{workflow_id}")
def get_workflow(workflow_id: int):
    return _workflow_out(_workflow_or_404(workflow_id))


@router.put("/workflows/{workflow_id}")
def save_workflow(workflow_id: int, body: WorkflowBody):
    wf = _workflow_or_404(workflow_id)
    sent = body.model_dump(exclude_unset=True)
    if "name" in sent and (body.name or "").strip():
        db.run("UPDATE workflows SET name=? WHERE id=?", (body.name.strip()[:80], workflow_id))
    if "graph" in sent and body.graph is not None:
        graph = _merge_secrets(copy.deepcopy(body.graph), json.loads(wf["graph"]))
        db.run("UPDATE workflows SET graph=? WHERE id=?", (json.dumps(graph), workflow_id))
    if "schedule" in sent and body.schedule is not None:
        db.run("UPDATE workflows SET schedule=? WHERE id=?", (json.dumps(_clean_schedule(body.schedule)), workflow_id))
    db.run("UPDATE workflows SET updated_at=? WHERE id=?", (time.time(), workflow_id))
    return _workflow_out(_workflow_or_404(workflow_id))


def _clean_schedule(s: dict) -> dict:
    kind = s.get("kind") if s.get("kind") in ("manual", "interval", "daily", "on_connect") else "manual"
    out = {"kind": kind}
    if kind == "interval":
        out["every_minutes"] = max(5, min(7 * 24 * 60, int(s.get("every_minutes") or 60)))
    if kind == "daily":
        at = str(s.get("at") or "02:00")
        try:
            hh, mm = (int(x) for x in at.split(":"))
            out["at"] = f"{hh % 24:02d}:{mm % 60:02d}"
        except ValueError:
            out["at"] = "02:00"
    return out


@router.delete("/workflows/{workflow_id}")
def delete_workflow(workflow_id: int):
    _workflow_or_404(workflow_id)
    if engine.active(workflow_id):
        raise HTTPException(409, "Stop the running backup first")
    db.run("DELETE FROM workflows WHERE id=?", (workflow_id,))
    return {"ok": True}


# --- runs ----------------------------------------------------------------------

class RunBody(BaseModel):
    full: bool = False


@router.post("/workflows/{workflow_id}/run")
def run_workflow(workflow_id: int, body: RunBody | None = None):
    _workflow_or_404(workflow_id)
    try:
        return {"run_id": engine.start(workflow_id, "backup", full=bool(body and body.full))}
    except engine.RunError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/workflows/{workflow_id}/verify")
def verify_workflow(workflow_id: int):
    _workflow_or_404(workflow_id)
    try:
        return {"run_id": engine.start(workflow_id, "verify")}
    except engine.RunError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/workflows/{workflow_id}/runs")
def list_runs(workflow_id: int, limit: int = 30):
    return [_run_brief(r) for r in db.rows(
        "SELECT * FROM runs WHERE workflow_id=? ORDER BY id DESC LIMIT ?", (workflow_id, limit))]


@router.get("/runs/{run_id}")
def get_run(run_id: int):
    r = db.row("SELECT * FROM runs WHERE id=?", (run_id,))
    if not r:
        raise HTTPException(404, "No such run")
    live = engine.active(r["workflow_id"])
    if live and live.id == run_id:
        progress, log, summary, status = live.progress, live.lines, live.summary, live.status
    else:
        progress, log, summary, status = (json.loads(r["progress"] or "{}"), json.loads(r["log"] or "[]"),
                                          json.loads(r["summary"] or "{}"), r["status"])
    return {**_run_brief(r), "status": status, "progress": progress, "log": log, "summary": summary}


@router.post("/runs/{run_id}/cancel")
def cancel_run(run_id: int):
    if not engine.cancel(run_id):
        raise HTTPException(409, "That run is not in progress")
    return {"ok": True}


# --- helpers for the editor ------------------------------------------------------

@router.get("/drives")
def drives():
    return backends.detect_drives()


class TestBody(BaseModel):
    node: dict


@router.post("/workflows/{workflow_id}/test")
def test_node(workflow_id: int, body: TestBody):
    """Try to reach a storage node with the settings as currently entered."""
    wf = _workflow_or_404(workflow_id)
    graph = _merge_secrets({"nodes": [copy.deepcopy(body.node)]}, json.loads(wf["graph"]))
    node = graph["nodes"][0]
    if node.get("type") not in engine.STORAGE:
        raise HTTPException(400, "Only storage nodes can be tested")
    try:
        be = backends.make(node["type"], node.get("config") or {})
        be.check()
        try:
            count = 0
            for count, _ in enumerate(be.list(), 1):
                if count >= 1000:
                    break
        finally:
            be.close()
    except StorageError as e:
        return {"ok": False, "message": str(e)}
    out = {"ok": True, "message": f"Connected. {count}{'+' if count >= 1000 else ''} files there."}
    if getattr(be, "fingerprint", None):
        out["host_fingerprint"] = be.fingerprint
    return out


# --- scheduler -----------------------------------------------------------------

_stop = threading.Event()
_connected: dict[int, bool] = {}


def _due(wf: dict, schedule: dict, now: float) -> bool:
    kind = schedule.get("kind", "manual")
    last = wf["last_run_at"]
    if kind == "interval":
        return last is None or now - last >= int(schedule.get("every_minutes") or 60) * 60
    if kind == "daily":
        hh, mm = (int(x) for x in schedule.get("at", "02:00").split(":"))
        today_at = datetime.now().replace(hour=hh, minute=mm, second=0, microsecond=0).timestamp()
        return now >= today_at and (last is None or last < today_at)
    if kind == "on_connect":
        mounts = [(n.get("config") or {}).get("mount") for n in json.loads(wf["graph"]).get("nodes", [])
                  if n.get("type") == "drive"]
        mounts = [m for m in mounts if m]
        if not mounts:
            return False
        connected = all(os.path.ismount(os.path.expanduser(m)) for m in mounts)
        was = _connected.get(wf["id"])
        _connected[wf["id"]] = connected
        # Only a drive that has just appeared triggers a run, never one that was already there.
        return connected and was is False
    return False


def _tick() -> None:
    now = time.time()
    for wf in db.rows("SELECT * FROM workflows WHERE schedule IS NOT NULL"):
        schedule = json.loads(wf["schedule"] or "null") or {}
        if schedule.get("kind", "manual") == "manual" or engine.active(wf["id"]):
            continue
        try:
            if _due(wf, schedule, now):
                engine.start(wf["id"], "backup", trigger="schedule")
        except (engine.RunError, ValueError):
            continue


def _loop() -> None:
    while not _stop.is_set():
        try:
            _tick()
        except Exception:  # noqa: BLE001 - the scheduler must survive anything
            import traceback

            traceback.print_exc()
        _stop.wait(15)


def start_scheduler() -> None:
    _stop.clear()
    threading.Thread(target=_loop, name="media-analyzer-scheduler", daemon=True).start()


def stop_scheduler() -> None:
    _stop.set()
