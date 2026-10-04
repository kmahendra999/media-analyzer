"""HTTP API and static frontend."""
import json
import mimetypes
import os
import shutil
import threading
import time
from contextlib import asynccontextmanager
from itertools import combinations
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, db, models, pipeline, search, worker
from .storage import api as storage_api
from .storage import engine as storage_engine

LANGUAGES = {
    "en": "English", "de": "German", "fr": "French", "es": "Spanish", "it": "Italian", "pt": "Portuguese",
    "nl": "Dutch", "pl": "Polish", "tr": "Turkish", "hi": "Hindi", "ar": "Arabic", "ja": "Japanese",
    "zh": "Chinese", "ko": "Korean", "ru": "Russian", "uk": "Ukrainian",
}
COLOR_LABELS = {"red", "yellow", "green", "blue", "purple"}


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    storage_engine.recover()
    worker.start()
    storage_api.start_scheduler()
    yield
    storage_api.stop_scheduler()
    worker.stop()


app = FastAPI(title=config.APP_NAME, lifespan=lifespan)
app.include_router(storage_api.router)


# --- helpers ----------------------------------------------------------------

def _media_or_404(media_id: int) -> dict:
    m = db.row("SELECT * FROM media WHERE id=?", (media_id,))
    if not m:
        raise HTTPException(404, "No such item")
    return m


def _quality_label(score: float | None) -> str | None:
    if score is None:
        return None
    return "Excellent" if score >= 75 else "Good" if score >= 55 else "Fair" if score >= 35 else "Poor"


def _brief(m: dict) -> dict:
    return {
        "id": m["id"], "kind": m["kind"], "filename": m["filename"], "status": m["status"], "stage": m["stage"],
        "error": m["error"], "width": m["width"], "height": m["height"], "duration": m["duration"],
        "size": m["size"], "date": m["taken_at"], "added_at": m["added_at"], "rating": m["rating"],
        "color_label": m["color_label"], "quality": m["quality"], "quality_label": _quality_label(m["quality"]),
        "has_thumb": (config.THUMBS_DIR / f"{m['id']}.webp").exists(),
        "blurb": (m["description"] or m["summary"] or "")[:160],
    }


def _register(path: Path) -> bool:
    """Add a file to the library queue. Returns False if it was already known."""
    kind = config.kind_for(path)
    if not kind:
        return False
    st = path.stat()
    cur = db.run(
        "INSERT OR IGNORE INTO media(path, filename, kind, size, mtime, added_at) VALUES(?,?,?,?,?,?)",
        (str(path), path.name, kind, st.st_size, st.st_mtime, time.time()),
    )
    return cur.rowcount > 0


# --- library ----------------------------------------------------------------

@app.get("/api/status")
def status():
    counts = {r["status"]: r["n"] for r in db.rows("SELECT status, COUNT(*) AS n FROM media GROUP BY status")}
    kinds = {r["kind"]: r["n"] for r in db.rows("SELECT kind, COUNT(*) AS n FROM media GROUP BY kind")}
    cur = worker.current
    if cur:
        cur = {**cur, "stage": db.value("SELECT stage FROM media WHERE id=?", (cur["id"],))}
    return {
        "app": config.APP_NAME,
        "total": sum(counts.values()),
        "pending": counts.get("pending", 0) + counts.get("processing", 0),
        "errors": counts.get("error", 0),
        "kinds": kinds,
        "current": cur,
        "people": db.value("SELECT COUNT(*) FROM people"),
        "language_model_ready": models.ollama_available(),
        "backup": storage_engine.active_summary(),
        "models": {
            "vision": config.VISION_MODEL, "text": config.TEXT_MODEL, "speech": f"whisper-{config.WHISPER_MODEL}",
            "text_search": config.TEXT_EMBED_MODEL, "visual_search": "clip-ViT-B-32", "faces": config.FACE_MODEL, "speakers": "pyannote-segmentation-3.0 + eres2net",
        },
        "languages": LANGUAGES,
    }


@app.get("/api/media")
def list_media(q: str = "", kind: str = "", tag: str = "", person: int = 0, rating: int = 0, label: str = "",
               sort: str = "added", limit: int = 600, offset: int = 0):
    where, params = [], []
    if kind:
        where.append("m.kind=?")
        params.append(kind)
    if tag:
        where.append("m.id IN (SELECT mt.media_id FROM media_tags mt JOIN tags t ON t.id=mt.tag_id WHERE t.name=?)")
        params.append(tag)
    if person:
        where.append("m.id IN (SELECT media_id FROM faces WHERE person_id=?)")
        params.append(person)
    if rating:
        where.append("m.rating>=?")
        params.append(rating)
    if label:
        where.append("m.color_label=?")
        params.append(label)
    order = {
        "added": "m.added_at DESC, m.id DESC", "date": "m.taken_at DESC, m.id DESC",
        "name": "m.filename COLLATE NOCASE", "rating": "m.rating DESC, m.id DESC",
        "quality": "m.quality DESC, m.id DESC",
    }.get(sort, "m.added_at DESC, m.id DESC")
    sql = "SELECT m.* FROM media m" + (" WHERE " + " AND ".join(where) if where else "") + f" ORDER BY {order}"
    items = db.rows(sql, params)

    if q.strip():
        by_id = {m["id"]: m for m in items}
        out = []
        for hit in search.search(q):
            m = by_id.get(hit["media_id"])
            if m:
                out.append({**_brief(m), "match": {k: hit[k] for k in ("score", "source", "snippet", "start")}})
        return {"total": len(out), "items": out[offset : offset + limit]}
    return {"total": len(items), "items": [_brief(m) for m in items[offset : offset + limit]]}


@app.get("/api/media/{media_id}")
def media_detail(media_id: int, lang: str = ""):
    m = _media_or_404(media_id)
    meta = json.loads(m["meta"] or "{}")
    faces = db.rows(
        "SELECT f.id, f.person_id, p.name AS person_name, f.t, f.x, f.y, f.w, f.h, f.score "
        "FROM faces f LEFT JOIN people p ON p.id=f.person_id WHERE f.media_id=? ORDER BY f.t, f.x", (media_id,))
    people: dict[int, dict] = {}
    for f in faces:
        if f["person_id"] and f["person_id"] not in people:
            people[f["person_id"]] = {"id": f["person_id"], "name": f["person_name"], "face_id": f["id"], "t": f["t"]}
    segments = db.rows(
        "SELECT s.id, s.idx, s.start, s.end, s.speaker, s.text, t.text AS translation FROM segments s "
        "LEFT JOIN translations t ON t.segment_id=s.id AND t.lang=? WHERE s.media_id=? ORDER BY s.idx",
        (lang, media_id))
    path = Path(m["path"])
    return {
        **_brief(m),
        "path": m["path"],
        "missing": not path.is_file(),
        "description": m["description"], "summary": m["summary"], "ocr_text": m["ocr_text"],
        "language": m["language"], "notes": m["notes"],
        "exif": json.loads(m["exif"] or "{}"),
        "colors": json.loads(m["colors"] or "[]"),
        "meta": {k: v for k, v in meta.items() if k not in ("peaks", "warnings")},
        "peaks": meta.get("peaks") or [],
        "warnings": meta.get("warnings") or [],
        "tags": db.rows(
            "SELECT t.name, t.kind, mt.source FROM tags t JOIN media_tags mt ON mt.tag_id=t.id "
            "WHERE mt.media_id=? ORDER BY t.kind DESC, mt.rowid", (media_id,)),
        "faces": faces,
        "people": list(people.values()),
        "scenes": db.rows("SELECT idx, start, end, color, description FROM scenes WHERE media_id=? ORDER BY idx", (media_id,)),
        "segments": segments,
        "translating": (media_id, lang) in _translating,
    }


class MediaPatch(BaseModel):
    rating: int | None = None
    color_label: str | None = None
    notes: str | None = None


@app.patch("/api/media/{media_id}")
def patch_media(media_id: int, body: MediaPatch):
    _media_or_404(media_id)
    sent = body.model_dump(exclude_unset=True)
    if "rating" in sent:
        db.run("UPDATE media SET rating=? WHERE id=?", (max(0, min(5, sent["rating"] or 0)), media_id))
    if "color_label" in sent:
        label = sent["color_label"] if sent["color_label"] in COLOR_LABELS else None
        db.run("UPDATE media SET color_label=? WHERE id=?", (label, media_id))
    if "notes" in sent:
        db.run("UPDATE media SET notes=? WHERE id=?", ((sent["notes"] or "")[:20000], media_id))
        pipeline.index_user_text(media_id)
    return {"ok": True}


class TagBody(BaseModel):
    name: str


@app.post("/api/media/{media_id}/tags")
def add_tag(media_id: int, body: TagBody):
    _media_or_404(media_id)
    pipeline.add_tags(media_id, [body.name], source="user")
    pipeline.index_user_text(media_id)
    return {"ok": True}


@app.delete("/api/media/{media_id}/tags/{name}")
def remove_tag(media_id: int, name: str):
    db.run("DELETE FROM media_tags WHERE media_id=? AND tag_id=(SELECT id FROM tags WHERE name=?)", (media_id, name))
    pipeline.prune()
    pipeline.index_user_text(media_id)
    return {"ok": True}


@app.post("/api/media/{media_id}/reanalyze")
def reanalyze(media_id: int):
    _media_or_404(media_id)
    db.run("UPDATE media SET status='pending', stage=NULL, error=NULL WHERE id=?", (media_id,))
    return {"ok": True}


@app.delete("/api/media/{media_id}")
def remove_media(media_id: int):
    """Forget an item. The original file is never touched."""
    _media_or_404(media_id)
    pipeline.clear_derived(media_id, keep_user_tags=False)
    db.run("DELETE FROM media WHERE id=?", (media_id,))
    pipeline.prune()
    search.invalidate()
    return {"ok": True}


# --- files ------------------------------------------------------------------

def _file(path: Path, **kw) -> FileResponse:
    if not path.is_file():
        raise HTTPException(404, "File not found")
    return FileResponse(path, **kw)


@app.get("/api/media/{media_id}/file")
def media_file(media_id: int):
    """What the viewer plays: the original, or a converted copy the browser can decode."""
    m = _media_or_404(media_id)
    path = Path(m["path"])
    if m["kind"] == "video" and m["has_proxy"]:
        return _file(config.PROXIES_DIR / f"{media_id}.mp4", media_type="video/mp4")
    if m["kind"] == "image" and path.suffix.lower() not in config.WEB_IMAGE_EXT:
        return _file(config.PREVIEWS_DIR / f"{media_id}.webp", media_type="image/webp")
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if path.suffix.lower() in (".txt", ".md"):
        media_type = "text/plain; charset=utf-8"
    return _file(path, media_type=media_type, content_disposition_type="inline", filename=path.name)


@app.get("/api/media/{media_id}/thumb")
def media_thumb(media_id: int):
    return _file(config.THUMBS_DIR / f"{media_id}.webp", media_type="image/webp")


@app.get("/api/media/{media_id}/scene/{idx}")
def scene_frame(media_id: int, idx: int):
    return _file(config.SCENES_DIR / str(media_id) / f"{idx}.jpg", media_type="image/jpeg")


@app.get("/api/faces/{face_id}")
def face_crop(face_id: int):
    return _file(config.FACES_DIR / f"{face_id}.webp", media_type="image/webp")


def _vtt_time(t: float) -> str:
    return f"{int(t // 3600):02d}:{int(t % 3600 // 60):02d}:{t % 60:06.3f}"


@app.get("/api/media/{media_id}/subtitles.vtt")
def subtitles(media_id: int, lang: str = ""):
    segs = db.rows(
        "SELECT s.start, s.end, COALESCE(t.text, s.text) AS text FROM segments s "
        "LEFT JOIN translations t ON t.segment_id=s.id AND t.lang=? WHERE s.media_id=? ORDER BY s.idx",
        (lang, media_id))
    body = "WEBVTT\n\n" + "\n".join(f"{_vtt_time(s['start'])} --> {_vtt_time(s['end'])}\n{s['text']}\n" for s in segs)
    return PlainTextResponse(body, media_type="text/vtt")


# --- translation ------------------------------------------------------------

_translating: set[tuple[int, str]] = set()
LINES_SCHEMA = {
    "type": "object",
    "properties": {"lines": {"type": "array", "items": {"type": "string"}}},
    "required": ["lines"],
}


def _translate(media_id: int, lang: str) -> None:
    try:
        todo = db.rows(
            "SELECT s.id, s.text FROM segments s WHERE s.media_id=? AND s.id NOT IN "
            "(SELECT segment_id FROM translations WHERE lang=?) ORDER BY s.idx", (media_id, lang))
        target = LANGUAGES[lang]
        for i in range(0, len(todo), 12):
            batch = todo[i : i + 12]
            prompt = (
                f"Translate each numbered line into {target}. Return exactly {len(batch)} lines in the same order, "
                "translations only, without the numbers.\n\n"
                + "\n".join(f"{n + 1}. {s['text']}" for n, s in enumerate(batch))
            )
            lines = models.chat_json(config.TEXT_MODEL, prompt, LINES_SCHEMA, max_tokens=1500).get("lines", [])
            if len(lines) != len(batch):
                # The model merged or split lines; redo this batch one line at a time to keep timings aligned.
                lines = [
                    " ".join(models.chat_json(
                        config.TEXT_MODEL, f"Translate into {target}. Return one line.\n\n{s['text']}",
                        LINES_SCHEMA, max_tokens=300).get("lines", []))
                    for s in batch
                ]
            db.many("INSERT OR REPLACE INTO translations(segment_id, lang, text) VALUES(?,?,?)",
                    [(s["id"], lang, str(t).strip()) for s, t in zip(batch, lines)])
    except models.ModelUnavailable:
        pass  # partial translations stay; the client can ask again
    finally:
        _translating.discard((media_id, lang))


class TranslateBody(BaseModel):
    lang: str


@app.post("/api/media/{media_id}/translate")
def translate(media_id: int, body: TranslateBody):
    _media_or_404(media_id)
    if body.lang not in LANGUAGES:
        raise HTTPException(400, "Unsupported language")
    if not models.ollama_available():
        raise HTTPException(503, "The local language model is not running, so translation is unavailable.")
    key = (media_id, body.lang)
    if key not in _translating:
        _translating.add(key)
        threading.Thread(target=_translate, args=key, daemon=True).start()
    return {"ok": True}


# --- import -----------------------------------------------------------------

class FolderBody(BaseModel):
    path: str


@app.post("/api/import/folder")
def import_folder(body: FolderBody):
    """Index a folder where it is. Nothing is copied or moved."""
    root = Path(body.path).expanduser().resolve()
    if not root.is_dir():
        raise HTTPException(400, "That folder does not exist on this machine")
    added = known = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and Path(dirpath, d).resolve() != config.DATA_DIR]
        for name in sorted(filenames):
            p = Path(dirpath, name)
            if name.startswith(".") or not config.kind_for(p):
                continue
            try:
                if _register(p):
                    added += 1
                else:
                    known += 1
            except OSError:
                continue
    db.run("INSERT OR IGNORE INTO roots(path, added_at) VALUES(?,?)", (str(root), time.time()))
    return {"added": added, "already_known": known}


@app.post("/api/import/upload")
def import_upload(files: list[UploadFile]):
    added, rejected = 0, []
    for f in files:
        name = Path(f.filename or "file").name
        if not config.kind_for(Path(name)):
            rejected.append(name)
            continue
        dest = config.INBOX_DIR / name
        n = 1
        while dest.exists():
            dest = config.INBOX_DIR / f"{Path(name).stem}-{n}{Path(name).suffix}"
            n += 1
        with dest.open("wb") as out:
            shutil.copyfileobj(f.file, out)
        added += _register(dest)
    return {"added": added, "rejected": rejected}


@app.get("/api/browse")
def browse(path: str = ""):
    """Folder picker for the import dialog (the browser cannot see server paths itself)."""
    p = Path(path).expanduser().resolve() if path else Path.home()
    if not p.is_dir():
        raise HTTPException(400, "Not a folder")
    dirs, media = [], 0
    try:
        for entry in sorted(p.iterdir(), key=lambda e: e.name.lower()):
            if entry.name.startswith("."):
                continue
            if entry.is_dir():
                dirs.append({"name": entry.name, "path": str(entry)})
            elif config.kind_for(entry):
                media += 1
    except PermissionError:
        raise HTTPException(403, "No permission to read that folder")
    return {"path": str(p), "parent": str(p.parent) if p.parent != p else None, "dirs": dirs, "media_here": media}


# --- people, tags, graph ----------------------------------------------------

def _person_label(p: dict) -> str:
    return p["name"] or f"Person {p['id']}"


@app.get("/api/people")
def list_people():
    people = db.rows(
        "SELECT p.id, p.name, COUNT(DISTINCT f.media_id) AS media_count, COUNT(f.id) AS face_count, "
        "(SELECT id FROM faces WHERE person_id=p.id ORDER BY score * w DESC LIMIT 1) AS face_id "
        "FROM people p JOIN faces f ON f.person_id=p.id GROUP BY p.id ORDER BY media_count DESC, face_count DESC")
    return [{**p, "label": _person_label(p)} for p in people]


class PersonPatch(BaseModel):
    name: str


@app.patch("/api/people/{person_id}")
def rename_person(person_id: int, body: PersonPatch):
    db.run("UPDATE people SET name=? WHERE id=?", (body.name.strip()[:80] or None, person_id))
    return {"ok": True}


class MergeBody(BaseModel):
    into: int


@app.post("/api/people/{person_id}/merge")
def merge_person(person_id: int, body: MergeBody):
    if person_id == body.into or not db.row("SELECT id FROM people WHERE id=?", (body.into,)):
        raise HTTPException(400, "Pick a different person to merge into")
    db.run("UPDATE faces SET person_id=? WHERE person_id=?", (body.into, person_id))
    db.run("DELETE FROM people WHERE id=?", (person_id,))
    return {"ok": True}


@app.get("/api/tags")
def list_tags():
    return db.rows(
        "SELECT t.name, t.kind, COUNT(*) AS count FROM tags t JOIN media_tags mt ON mt.tag_id=t.id "
        "GROUP BY t.id ORDER BY count DESC, t.name LIMIT 300")


@app.get("/api/graph")
def graph(max_tags: int = 48):
    """People, places and topics as nodes; an edge means they appear in the same item."""
    nodes: dict[str, dict] = {}
    per_media: dict[int, set[str]] = {}
    for p in db.rows(
        "SELECT p.id, p.name, COUNT(DISTINCT f.media_id) AS n FROM people p JOIN faces f ON f.person_id=p.id GROUP BY p.id"):
        nodes[f"person:{p['id']}"] = {"id": f"person:{p['id']}", "type": "person", "label": _person_label(p),
                                      "count": p["n"], "ref": p["id"]}
    for r in db.rows("SELECT DISTINCT media_id, person_id FROM faces WHERE person_id IS NOT NULL"):
        per_media.setdefault(r["media_id"], set()).add(f"person:{r['person_id']}")
    top = db.rows(
        "SELECT t.id, t.name, t.kind, COUNT(*) AS n FROM tags t JOIN media_tags mt ON mt.tag_id=t.id "
        "GROUP BY t.id ORDER BY (t.kind='place') DESC, n DESC, t.name LIMIT ?", (max_tags,))
    tag_ids = {t["id"]: f"{t['kind']}:{t['name']}" for t in top}
    for t in top:
        nodes[tag_ids[t["id"]]] = {"id": tag_ids[t["id"]], "type": t["kind"], "label": t["name"], "count": t["n"],
                                   "ref": t["name"]}
    for r in db.rows("SELECT media_id, tag_id FROM media_tags"):
        if r["tag_id"] in tag_ids:
            per_media.setdefault(r["media_id"], set()).add(tag_ids[r["tag_id"]])
    weights: dict[tuple[str, str], int] = {}
    for ents in per_media.values():
        for a, b in combinations(sorted(ents), 2):
            weights[(a, b)] = weights.get((a, b), 0) + 1
    # Every pair in an item co-occurs, which draws a hairball. Keep each node's strongest few links.
    ranked = sorted(weights.items(), key=lambda kv: -kv[1])
    kept: dict[tuple[str, str], int] = {}
    degree: dict[str, int] = {}
    for (a, b), w in ranked:
        if degree.get(a, 0) < 3 or degree.get(b, 0) < 3:
            kept[(a, b)] = w
            degree[a] = degree.get(a, 0) + 1
            degree[b] = degree.get(b, 0) + 1
    return {"nodes": list(nodes.values()),
            "edges": [{"source": a, "target": b, "weight": w} for (a, b), w in kept.items()]}


# --- frontend ---------------------------------------------------------------

if config.FRONTEND_DIST.is_dir():
    app.mount("/", StaticFiles(directory=config.FRONTEND_DIST, html=True), name="frontend")
