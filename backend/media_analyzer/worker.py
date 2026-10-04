"""Background analysis queue. One item at a time: the models already use every core."""
import threading
import time
import traceback

from . import db, pipeline

_thread: threading.Thread | None = None
_stop = threading.Event()
current: dict | None = None


def _loop() -> None:
    global current
    while not _stop.is_set():
        m = db.row("SELECT id, filename FROM media WHERE status='pending' ORDER BY id LIMIT 1")
        if not m:
            current = None
            _stop.wait(1.0)
            continue
        current = {"id": m["id"], "filename": m["filename"], "started": time.time()}
        db.run("UPDATE media SET status='processing', stage='Starting', error=NULL WHERE id=?", (m["id"],))
        try:
            pipeline.process(m["id"])
            db.run("UPDATE media SET status='done', stage=NULL WHERE id=? AND status='processing'", (m["id"],))
        except Exception as e:
            traceback.print_exc()
            db.run("UPDATE media SET status='error', stage=NULL, error=? WHERE id=?", (str(e)[:500], m["id"]))
    current = None


def start() -> None:
    global _thread
    if _thread is None or not _thread.is_alive():
        _stop.clear()
        _thread = threading.Thread(target=_loop, name="media-analyzer-worker", daemon=True)
        _thread.start()


def stop() -> None:
    _stop.set()
