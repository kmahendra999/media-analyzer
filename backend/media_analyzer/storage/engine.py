"""Runs a storage workflow: a graph of sources, processing steps and destinations.

Files flow along the edges. A storage node that has incoming edges receives files; one with
outgoing edges offers whatever it holds to the next node. Processing nodes transform the stream.
Nothing is ever deleted at a destination, and a file is only written once completely.
"""
import json
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from pathlib import Path

import zstandard

from .. import config, db
from . import backends, transforms, vault
from .backends import Entry, StorageError

STORAGE = {"folder", "drive", "sftp", "s3"}
PROCESS = {"filter", "compress", "encrypt"}
SOURCE_ONLY = {"library"}
TYPES = STORAGE | PROCESS | SOURCE_ONLY

LOG_LIMIT = 4000


class Cancelled(Exception):
    pass


class RunError(RuntimeError):
    pass


@dataclass
class Item:
    rel: str
    size: int | None
    mtime: float | None
    fingerprint: str
    chunks: Callable[[], Iterator[bytes]]
    meta: dict = field(default_factory=dict)


# --- graph -------------------------------------------------------------------

def _parts(graph: dict):
    nodes = {n["id"]: n for n in graph.get("nodes", []) if isinstance(n, dict) and n.get("id")}
    edges = [e for e in graph.get("edges", [])
             if isinstance(e, dict) and e.get("from") in nodes and e.get("to") in nodes and e["from"] != e["to"]]
    incoming: dict[str, list[str]] = {nid: [] for nid in nodes}
    outgoing: dict[str, list[str]] = {nid: [] for nid in nodes}
    for e in edges:
        outgoing[e["from"]].append(e["to"])
        incoming[e["to"]].append(e["from"])
    return nodes, edges, incoming, outgoing


def _order(nodes: dict, incoming: dict, outgoing: dict) -> list[str] | None:
    """Topological order, left-to-right for ties. None if there is a cycle."""
    pending = {nid: len(incoming[nid]) for nid in nodes}
    pos = lambda nid: (nodes[nid].get("x", 0), nodes[nid].get("y", 0))
    ready = sorted((nid for nid, n in pending.items() if n == 0), key=pos)
    out = []
    while ready:
        nid = ready.pop(0)
        out.append(nid)
        for nxt in outgoing[nid]:
            pending[nxt] -= 1
            if pending[nxt] == 0:
                ready.append(nxt)
                ready.sort(key=pos)
    return out if len(out) == len(nodes) else None


def _ancestors(nid: str, incoming: dict) -> set[str]:
    seen, stack = set(), list(incoming[nid])
    while stack:
        cur = stack.pop()
        if cur not in seen:
            seen.add(cur)
            stack.extend(incoming[cur])
    return seen


def _local_root(node: dict) -> Path | None:
    cfg = node.get("config") or {}
    try:
        if node.get("type") == "folder" and (cfg.get("path") or "").strip():
            return Path(cfg["path"]).expanduser().resolve()
        if node.get("type") == "drive" and (cfg.get("mount") or "").strip():
            return backends.DriveBackend(cfg["mount"], cfg.get("folder") or "").root
    except (StorageError, OSError):
        return None
    return None


def validate(graph: dict) -> list[dict]:
    """Problems that stop a run (error) or deserve a look (warning)."""
    issues: list[dict] = []
    err = lambda node, msg: issues.append({"node": node, "level": "error", "message": msg})
    warn = lambda node, msg: issues.append({"node": node, "level": "warning", "message": msg})
    nodes, edges, incoming, outgoing = _parts(graph)
    if not nodes:
        err(None, "Add a source and a destination to get started")
        return issues

    for nid, n in nodes.items():
        t, cfg = n.get("type"), n.get("config") or {}
        if t not in TYPES:
            err(nid, f"Unknown node type {t!r}")
            continue
        if t in SOURCE_ONLY and incoming[nid]:
            err(nid, "The media library can only send files, not receive them")
        if t in PROCESS:
            if not incoming[nid]:
                err(nid, "Nothing is connected to its input")
            if not outgoing[nid]:
                err(nid, "Its output isn't connected to anything")
        if t in STORAGE | SOURCE_ONLY and not incoming[nid] and not outgoing[nid]:
            warn(nid, "Not connected to anything")
        if t == "folder" and not (cfg.get("path") or "").strip():
            err(nid, "Choose a folder")
        if t == "drive" and not (cfg.get("mount") or "").strip():
            err(nid, "Choose a drive")
        if t == "sftp":
            if not (cfg.get("host") or "").strip() or not (cfg.get("username") or "").strip():
                err(nid, "Enter the server address and user name")
            elif not cfg.get("password") and not (cfg.get("key_path") or "").strip():
                err(nid, "Enter a password or the path to a private key")
        if t == "s3":
            if not (cfg.get("bucket") or "").strip():
                err(nid, "Enter the bucket name")
            elif bool((cfg.get("access_key") or "").strip()) != bool(cfg.get("secret_key")):
                err(nid, "Enter both the access key and the secret key, or neither")
        if t == "encrypt" and (cfg.get("mode") or "encrypt") == "encrypt" and len(cfg.get("passphrase") or "") < 8:
            err(nid, "Set a passphrase of at least 8 characters")
        if t == "encrypt" and (cfg.get("mode") or "encrypt") == "decrypt" and not cfg.get("passphrase"):
            err(nid, "Enter the passphrase the files were encrypted with")

    if _order(nodes, incoming, outgoing) is None:
        err(None, "The connections form a loop")
        return issues

    destinations = [nid for nid, n in nodes.items() if n.get("type") in STORAGE and incoming[nid]]
    if not destinations:
        err(None, "Connect a source to the storage node that should receive the files")

    # A destination inside its own source (or the other way round) would copy itself forever.
    for dest in destinations:
        d_root = _local_root(nodes[dest])
        if d_root is None:
            continue
        for src in _ancestors(dest, incoming):
            s_root = _local_root(nodes[src])
            if s_root is None:
                continue
            if d_root == s_root or d_root.is_relative_to(s_root) or s_root.is_relative_to(d_root):
                err(dest, f"This folder overlaps with the source folder {s_root}")
    return issues


# --- runs --------------------------------------------------------------------

_active: dict[int, "Run"] = {}
_lock = threading.Lock()


class Run:
    def __init__(self, run_id: int, workflow_id: int, graph: dict, kind: str = "backup", full: bool = False):
        self.id = run_id
        self.workflow_id = workflow_id
        self.graph = graph
        self.kind = kind
        self.full = full
        self.cancel = threading.Event()
        self.status = "running"
        self.progress: dict[str, dict] = {}
        self.lines: list[str] = []
        self.summary: dict = {}
        self.started = time.time()
        self._flushed = 0.0
        self._open: list = []

    # -- bookkeeping --

    def log(self, msg: str) -> None:
        if len(self.lines) < LOG_LIMIT:
            self.lines.append(f"{datetime.now():%H:%M:%S}  {msg}")
        elif len(self.lines) == LOG_LIMIT:
            self.lines.append("… log truncated")

    def node(self, nid: str, **fields) -> None:
        self.progress.setdefault(nid, {"status": "waiting", "copied": 0, "skipped": 0, "failed": 0,
                                       "bytes": 0, "done_files": 0, "total_files": 0, "total_bytes": 0}).update(fields)

    def flush(self, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._flushed < 1.0:
            return
        self._flushed = now
        db.run("UPDATE runs SET status=?, progress=?, log=?, summary=? WHERE id=?",
               (self.status, json.dumps(self.progress), json.dumps(self.lines), json.dumps(self.summary), self.id))

    def check_cancel(self) -> None:
        if self.cancel.is_set():
            raise Cancelled()

    def percent(self) -> int | None:
        total = sum(p.get("total_files", 0) for p in self.progress.values())
        done = sum(p.get("done_files", 0) + p.get("failed", 0) for p in self.progress.values())
        return round(100 * done / total) if total else None

    # -- entry point --

    def execute(self) -> None:
        try:
            self._verify() if self.kind == "verify" else self._backup()
        except Cancelled:
            self.status = "cancelled"
            self.log("Cancelled")
        except (RunError, StorageError) as e:
            self.status = "failed"
            self.log(f"Failed: {e}")
            self.summary["error"] = str(e)
        except Exception as e:  # noqa: BLE001 - whatever happens, the run must end in a known state
            traceback.print_exc()
            self.status = "failed"
            self.log(f"Failed: {e}")
            self.summary["error"] = str(e)
        finally:
            for be in self._open:
                be.close()
            for p in self.progress.values():
                if p["status"] in ("waiting", "running"):
                    p["status"] = "skipped" if self.status != "running" else "done"
            self.summary["seconds"] = round(time.time() - self.started, 1)
            db.run("UPDATE runs SET finished_at=? WHERE id=?", (time.time(), self.id))
            self.flush(force=True)
            with _lock:
                _active.pop(self.workflow_id, None)

    # -- backup --

    def _backup(self) -> None:
        problems = [i["message"] for i in validate(self.graph) if i["level"] == "error"]
        if problems:
            raise RunError("The workflow isn't ready: " + "; ".join(problems))
        nodes, _, incoming, outgoing = _parts(self.graph)
        order = _order(nodes, incoming, outgoing) or []
        for nid in order:
            self.node(nid)
        outputs: dict[str, list[Item]] = {}
        failed: set[str] = set()

        for nid in order:
            n = nodes[nid]
            t, cfg = n["type"], n.get("config") or {}
            label = _label(n)
            if any(u in failed for u in incoming[nid]):
                self.node(nid, status="skipped", message="Skipped because an earlier step failed")
                failed.add(nid)
                continue
            self.node(nid, status="running")
            self.flush()
            try:
                items = self._merge([outputs[u] for u in incoming[nid]], nid)
                if t == "library":
                    outputs[nid] = list(self._library_items(cfg, nid))
                elif t in STORAGE:
                    be = backends.make(t, cfg)
                    be.check()
                    self._open.append(be)
                    if incoming[nid]:
                        self._transfer(nid, label, be, items)
                    outputs[nid] = [self._entry_item(be, e) for e in be.list()] if outgoing[nid] else []
                elif t == "filter":
                    outputs[nid] = [it for it in items if transforms.matches(cfg, it.rel, it.size, it.mtime, it.meta)]
                    self.log(f"{label}: {len(outputs[nid])} of {len(items)} files pass")
                elif t == "compress":
                    outputs[nid] = self._compress(cfg, items, nid)
                elif t == "encrypt":
                    outputs[nid] = self._encrypt(cfg, items, nid)
                p = self.progress[nid]
                if p["status"] == "running":
                    p["status"] = "warning" if p["failed"] else "done"
                p["listed"] = len(outputs[nid])
            except Cancelled:
                raise
            except (StorageError, vault.VaultError, OSError, zstandard.ZstdError) as e:
                self.node(nid, status="error", message=str(e))
                self.log(f"{label}: {e}")
                failed.add(nid)
            self.flush()

        copied = sum(p["copied"] for p in self.progress.values())
        skipped = sum(p["skipped"] for p in self.progress.values())
        failures = sum(p["failed"] for p in self.progress.values())
        total_bytes = sum(p["bytes"] for p in self.progress.values())
        self.summary.update(copied=copied, skipped=skipped, failed=failures, bytes=total_bytes)
        errors = failures or any(p["status"] == "error" for p in self.progress.values())
        self.status = "done_with_errors" if errors else "done"
        self.log(f"Finished: {copied} copied, {skipped} unchanged, {failures} failed, {_human(total_bytes)} written")

    def _merge(self, lists: list[list[Item]], nid: str) -> list[Item]:
        seen: dict[str, Item] = {}
        clashes = 0
        for items in lists:
            for it in items:
                if it.rel in seen:
                    clashes += 1
                else:
                    seen[it.rel] = it
        if clashes:
            self.log(f"{_label_id(self.graph, nid)}: {clashes} files had the same name as another; the first was kept")
        return list(seen.values())

    def _entry_item(self, be, e: Entry) -> Item:
        return Item(e.rel, e.size, e.mtime, f"{e.size}:{int(e.mtime or 0)}", partial(be.read, e.rel))

    def _library_items(self, cfg: dict, nid: str) -> Iterator[Item]:
        content = cfg.get("content") or "originals"
        roots = sorted((Path(r["path"]) for r in db.rows("SELECT path FROM roots")), key=lambda p: -len(str(p)))
        tags: dict[int, list[str]] = {}
        for r in db.rows("SELECT mt.media_id, t.name FROM media_tags mt JOIN tags t ON t.id=mt.tag_id"):
            tags.setdefault(r["media_id"], []).append(r["name"])
        missing = 0
        for m in db.rows("SELECT id, path, filename, kind, rating, color_label, taken_at, has_proxy FROM media ORDER BY id"):
            p = Path(m["path"])
            rel = _library_rel(p, roots)
            meta = {"kind": m["kind"], "rating": m["rating"], "color_label": m["color_label"],
                    "tags": tags.get(m["id"], []), "date": m["taken_at"]}
            if content == "previews":
                src, rel = _preview_for(m, rel)
                if src is None:
                    continue
            else:
                src = p
            if not src.is_file():
                missing += 1
                continue
            st = src.stat()
            yield Item(rel, st.st_size, st.st_mtime, f"{st.st_size}:{int(st.st_mtime)}", partial(backends.read_file, src), meta)
        if missing:
            self.node(nid, message=f"{missing} files are no longer where the library last saw them")
            self.log(f"Media library: {missing} files are missing from disk and were skipped")

    def _transfer(self, nid: str, label: str, be, items: list[Item]) -> None:
        state = {r["rel"]: r["fingerprint"] for r in db.rows(
            "SELECT rel, fingerprint FROM backup_state WHERE workflow_id=? AND node_id=?", (self.workflow_id, nid))}
        todo: list[Item] = []
        skipped = 0
        for it in items:
            unchanged = state.get(it.rel) == it.fingerprint
            if not self.full and unchanged and (not be.local or be.exists(it.rel)):
                skipped += 1
            else:
                todo.append(it)
        self.node(nid, skipped=skipped, total_files=len(todo), total_bytes=sum(it.size or 0 for it in todo))
        self.log(f"{label}: {len(todo)} files to copy, {skipped} already up to date")
        p = self.progress[nid]
        for it in todo:
            self.check_cancel()
            p["current"] = it.rel
            counter = backends.Counter(_cancellable(it.chunks(), self.cancel))
            try:
                be.write(it.rel, counter, it.mtime)
            except Cancelled:
                raise
            except (StorageError, OSError, vault.VaultError, zstandard.ZstdError) as e:
                p["failed"] += 1
                self.log(f"{label}: {it.rel} failed: {e}")
                self.flush()
                continue
            db.run("INSERT OR REPLACE INTO backup_state(workflow_id, node_id, rel, fingerprint, sha256, size, written_at) "
                   "VALUES(?,?,?,?,?,?,?)", (self.workflow_id, nid, it.rel, it.fingerprint, counter.sha256, counter.size, time.time()))
            p["copied"] += 1
            p["done_files"] += 1
            p["bytes"] += counter.size
            self.flush()
        p.pop("current", None)
        self.log(f"{label}: {p['copied']} copied ({_human(p['bytes'])}), {p['failed']} failed")

    def _compress(self, cfg: dict, items: list[Item], nid: str) -> list[Item]:
        out, passed = [], 0
        level = cfg.get("level") or "balanced"
        if (cfg.get("mode") or "compress") == "compress":
            for it in items:
                out.append(Item(it.rel + transforms.SUFFIX, None, it.mtime, f"{it.fingerprint}|zst",
                                partial(_apply, transforms.compress, it, level=level), it.meta))
        else:
            for it in items:
                if it.rel.endswith(transforms.SUFFIX):
                    out.append(Item(it.rel[: -len(transforms.SUFFIX)], None, it.mtime, f"{it.fingerprint}|unzst",
                                    partial(_apply, transforms.decompress, it), it.meta))
                else:
                    passed += 1
                    out.append(it)
        if passed:
            self.node(nid, message=f"{passed} files were not compressed and were passed through unchanged")
        return out

    def _encrypt(self, cfg: dict, items: list[Item], nid: str) -> list[Item]:
        out, passed = [], 0
        passphrase = cfg.get("passphrase") or ""
        if (cfg.get("mode") or "encrypt") == "encrypt":
            key_id = cfg.get("key_id") or ""
            for it in items:
                out.append(Item(it.rel + vault.SUFFIX, None, it.mtime, f"{it.fingerprint}|enc:{key_id}",
                                partial(_apply, vault.encrypt, it, passphrase), it.meta))
        else:
            for it in items:
                if it.rel.endswith(vault.SUFFIX):
                    out.append(Item(it.rel[: -len(vault.SUFFIX)], None, it.mtime, f"{it.fingerprint}|dec",
                                    partial(_apply, vault.decrypt, it, passphrase), it.meta))
                else:
                    passed += 1
                    out.append(it)
        if passed:
            self.node(nid, message=f"{passed} files were not encrypted and were passed through unchanged")
        return out

    # -- verify --

    def _verify(self) -> None:
        nodes, _, incoming, _ = _parts(self.graph)
        checked = [nid for nid, n in nodes.items() if n.get("type") in STORAGE and incoming[nid]]
        if not checked:
            raise RunError("There is no destination to verify")
        ok = missing = changed = 0
        for nid in checked:
            n = nodes[nid]
            label = _label(n)
            rows = db.rows("SELECT rel, sha256, size FROM backup_state WHERE workflow_id=? AND node_id=? ORDER BY rel",
                           (self.workflow_id, nid))
            self.node(nid, status="running", total_files=len(rows))
            self.flush()
            if not rows:
                self.node(nid, status="done", message="Nothing has been backed up here yet")
                continue
            try:
                be = backends.make(n["type"], n.get("config") or {})
                be.check()
                self._open.append(be)
            except StorageError as e:
                self.node(nid, status="error", message=str(e))
                self.log(f"{label}: {e}")
                continue
            p = self.progress[nid]
            bad = 0
            for r in rows:
                self.check_cancel()
                p["current"] = r["rel"]
                if not be.exists(r["rel"]):
                    missing += 1
                    bad += 1
                    self.log(f"{label}: missing: {r['rel']}")
                elif backends.sha256_of(_cancellable(be.read(r["rel"]), self.cancel)) != r["sha256"]:
                    changed += 1
                    bad += 1
                    self.log(f"{label}: content differs from what was written: {r['rel']}")
                else:
                    ok += 1
                p["done_files"] += 1
                self.flush()
            p.pop("current", None)
            p["status"] = "warning" if bad else "done"
            p["message"] = f"{len(rows) - bad} of {len(rows)} files intact" if bad else f"All {len(rows)} files intact"
            self.log(f"{label}: {p['message']}")
        self.summary.update(ok=ok, missing=missing, changed=changed)
        self.status = "done_with_errors" if missing or changed else "done"


# --- helpers -------------------------------------------------------------------

def _apply(fn, it: Item, *args, **kw) -> Iterator[bytes]:
    return fn(it.chunks(), *args, **kw)


def _cancellable(chunks: Iterator[bytes], cancel: threading.Event) -> Iterator[bytes]:
    for piece in chunks:
        if cancel.is_set():
            raise Cancelled()
        yield piece


def _label(n: dict) -> str:
    cfg = n.get("config") or {}
    t = n.get("type")
    if n.get("title"):
        return n["title"]
    if t == "folder":
        return Path(cfg.get("path") or "Folder").name or str(cfg.get("path"))
    if t == "drive":
        return f"Drive {Path(cfg.get('mount') or '').name or cfg.get('mount')}"
    if t == "sftp":
        return f"SFTP {cfg.get('host') or ''}".strip()
    if t == "s3":
        return f"Cloud {cfg.get('bucket') or ''}".strip()
    return {"library": "Media library", "filter": "Filter", "compress": "Compression", "encrypt": "Encryption"}.get(t, t)


def _label_id(graph: dict, nid: str) -> str:
    for n in graph.get("nodes", []):
        if n.get("id") == nid:
            return _label(n)
    return nid


def _human(n: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    x = float(n)
    while x >= 1024 and i < len(units) - 1:
        x /= 1024
        i += 1
    return f"{x:.1f} {units[i]}" if i else f"{int(x)} B"


def _library_rel(path: Path, roots: list[Path]) -> str:
    for root in roots:
        if path.is_relative_to(root):
            return f"{root.name}/{path.relative_to(root).as_posix()}"
    return backends.safe_rel(path.as_posix())


def _preview_for(m: dict, rel: str) -> tuple[Path | None, str]:
    """The lightweight stand-in for a library item, and the name it should get."""
    stem = rel.rsplit(".", 1)[0] if "." in rel.rsplit("/", 1)[-1] else rel
    thumb = config.THUMBS_DIR / f"{m['id']}.webp"
    if m["kind"] == "video" and m["has_proxy"]:
        return config.PROXIES_DIR / f"{m['id']}.mp4", f"{stem}.mp4"
    if m["kind"] in ("image", "video"):
        return (thumb, f"{stem}.webp") if thumb.exists() else (None, rel)
    return Path(m["path"]), rel


# --- starting and tracking runs ------------------------------------------------

def start(workflow_id: int, kind: str = "backup", full: bool = False, trigger: str = "manual") -> int:
    wf = db.row("SELECT id, graph FROM workflows WHERE id=?", (workflow_id,))
    if not wf:
        raise RunError("No such workflow")
    with _lock:
        if workflow_id in _active:
            raise RunError("This workflow is already running")
        run_id = db.run(
            "INSERT INTO runs(workflow_id, kind, trigger, status, started_at, progress, log, summary) VALUES(?,?,?,?,?,?,?,?)",
            (workflow_id, kind, trigger, "running", time.time(), "{}", "[]", "{}"),
        ).lastrowid
        db.run("UPDATE workflows SET last_run_at=? WHERE id=?", (time.time(), workflow_id))
        run = Run(run_id, workflow_id, json.loads(wf["graph"]), kind, full)
        _active[workflow_id] = run
    threading.Thread(target=run.execute, name=f"media-analyzer-storage-{run_id}", daemon=True).start()
    return run_id


def cancel(run_id: int) -> bool:
    with _lock:
        for run in _active.values():
            if run.id == run_id:
                run.cancel.set()
                return True
    return False


def active(workflow_id: int) -> "Run | None":
    return _active.get(workflow_id)


def active_summary() -> dict | None:
    with _lock:
        run = next(iter(_active.values()), None)
    if not run:
        return None
    name = db.value("SELECT name FROM workflows WHERE id=?", (run.workflow_id,))
    return {"run_id": run.id, "workflow_id": run.workflow_id, "name": name, "kind": run.kind, "percent": run.percent()}


def recover() -> None:
    """Runs left 'running' by a previous process never finished."""
    db.run("UPDATE runs SET status='failed', finished_at=COALESCE(finished_at, started_at), "
           "summary=json_set(COALESCE(summary,'{}'), '$.error', 'Interrupted: Media Analyzer was stopped while this run was in progress') "
           "WHERE status='running'")
