"""Analysis pipeline: turns one file into descriptions, transcripts, faces and embeddings.

Each stage degrades on its own. If the language model is down, a photo still gets
its thumbnail, colours, faces and visual embedding, and the gap is recorded as a
warning on the item rather than failing it.
"""
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from . import av, config, db, imaging, models, search

IMAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "description": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "visible_text": {"type": "string"},
    },
    "required": ["description", "tags", "visible_text"],
}
SCENE_SCHEMA = {
    "type": "object",
    "properties": {"description": {"type": "string"}},
    "required": ["description"],
}
SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "places": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "tags", "places"],
}

IMAGE_PROMPT = (
    "You are cataloguing a photo for a searchable media archive.\n"
    "description: 2-4 factual sentences covering the subjects, what they are doing, the setting and the mood.\n"
    "tags: 6-12 short lowercase keywords.\n"
    "visible_text: any legible text in the image, transcribed exactly. Empty string if there is none.\n"
    "Describe only what is visible. Never guess the names of people."
)
SCENE_PROMPT = (
    "This is a frame from a video. In 1-2 factual sentences, describe what is shown: "
    "subjects, action and setting. Never guess the names of people."
)


class Job:
    def __init__(self, media_id: int):
        self.id = media_id
        self.warnings: list[str] = []

    def stage(self, text: str) -> None:
        db.run("UPDATE media SET stage=? WHERE id=?", (text, self.id))

    def set(self, **fields) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        db.run(f"UPDATE media SET {cols} WHERE id=?", (*fields.values(), self.id))

    def warn(self, what: str, err: Exception) -> None:
        self.warnings.append(f"{what}: {err}")


# --- shared building blocks -------------------------------------------------

def _clean_tags(names) -> list[str]:
    seen, out = set(), []
    for n in names or []:
        n = re.sub(r"\s+", " ", str(n)).strip(" .,#").lower()
        if 1 < len(n) <= 40 and n not in seen:
            seen.add(n)
            out.append(n)
    return out[:16]


def add_tags(media_id: int, names, kind: str = "tag", source: str = "ai") -> None:
    for name in _clean_tags(names):
        db.run("INSERT OR IGNORE INTO tags(name, kind) VALUES(?, ?)", (name, kind))
        if kind == "place":
            db.run("UPDATE tags SET kind='place' WHERE name=?", (name,))
        tag_id = db.value("SELECT id FROM tags WHERE name=?", (name,))
        db.run("INSERT OR IGNORE INTO media_tags(media_id, tag_id, source) VALUES(?,?,?)", (media_id, tag_id, source))


def _add_chunks(job: Job, items: list[tuple[str, float | None, str]]) -> None:
    items = [(s, t, x.strip()) for s, t, x in items if x and x.strip()]
    if not items:
        return
    vecs = models.embed_texts([x for _, _, x in items])
    db.many(
        "INSERT INTO chunks(media_id, source, start, text, vec) VALUES(?,?,?,?,?)",
        [(job.id, s, t, x, v.tobytes()) for (s, t, x), v in zip(items, vecs)],
    )


def _add_visuals(job: Job, images: list[Image.Image], starts: list[float | None]) -> None:
    vecs = models.clip_images(images)
    db.many(
        "INSERT INTO visuals(media_id, start, vec) VALUES(?,?,?)",
        [(job.id, t, v.tobytes()) for t, v in zip(starts, vecs)],
    )


class PersonMatcher:
    """Assigns each new face to the closest known person, or starts a new one."""

    def __init__(self):
        self.sums: dict[int, np.ndarray] = {}
        for r in db.rows("SELECT person_id, vec FROM faces WHERE person_id IS NOT NULL"):
            v = np.frombuffer(r["vec"], dtype=np.float32)
            self.sums[r["person_id"]] = self.sums.get(r["person_id"], 0) + v

    def assign(self, vec: np.ndarray) -> int:
        best, best_sim = None, config.FACE_MATCH_THRESHOLD
        for pid, total in self.sums.items():
            sim = float(total @ vec / max(np.linalg.norm(total), 1e-9))
            if sim > best_sim:
                best, best_sim = pid, sim
        if best is None:
            best = db.run("INSERT INTO people(name) VALUES(NULL)").lastrowid
        self.sums[best] = self.sums.get(best, 0) + vec
        return best


def _add_faces(job: Job, img: Image.Image, matcher: PersonMatcher, t: float | None = None) -> int:
    faces = models.detect_faces(imaging.to_bgr(img))
    for f in faces:
        person = matcher.assign(f["vec"])
        face_id = db.run(
            "INSERT INTO faces(media_id, person_id, t, x, y, w, h, score, vec) VALUES(?,?,?,?,?,?,?,?,?)",
            (job.id, person, t, f["x"], f["y"], f["w"], f["h"], f["score"], f["vec"].tobytes()),
        ).lastrowid
        imaging.crop_face(img, f, config.FACES_DIR / f"{face_id}.webp")
    return len(faces)


def _excerpt(text: str, limit: int = 9000) -> str:
    """Beginning, middle and end of a long text, so a summary reflects all of it."""
    if len(text) <= limit:
        return text
    part = limit // 3
    mid = len(text) // 2
    return f"{text[:part]}\n[...]\n{text[mid - part // 2 : mid + part // 2]}\n[...]\n{text[-part:]}"


def _summarize(job: Job, what: str, material: str) -> None:
    if len(material.strip()) < 40:
        return
    prompt = (
        f"You are cataloguing {what} for a searchable media archive.\n"
        "summary: 3-5 factual sentences on what it is about.\n"
        "tags: 6-12 short lowercase topic keywords.\n"
        "places: named locations that are mentioned or shown (empty list if none).\n"
        "Use only the material below and answer in English.\n\n" + _excerpt(material)
    )
    try:
        out = models.chat_json(config.TEXT_MODEL, prompt, SUMMARY_SCHEMA)
    except models.ModelUnavailable as e:
        job.warn("Summary skipped", e)
        return
    summary = str(out.get("summary", "")).strip()
    job.set(summary=summary)
    add_tags(job.id, out.get("tags"))
    add_tags(job.id, out.get("places"), kind="place")
    _add_chunks(job, [("summary", None, summary)])


def _transcribe(job: Job, path: Path) -> str:
    """Speech to text. Returns the transcript as `[mm:ss] text` lines."""
    audio = av.speech_audio(path)
    segments, language = models.transcribe(
        audio, on_progress=lambda p: job.stage(f"Transcribing speech {round(p * 100)}%")
    )
    if not segments:
        return ""
    job.set(language=language)

    job.stage("Separating speakers")
    try:
        turns = models.diarize(audio)
    except Exception as e:
        job.warn("Speaker labels skipped", e)
        turns = []
    names: dict[int, str] = {}  # numbered in order of first appearance
    for s in segments:
        overlap: dict[int, float] = {}
        for a, b, who in turns:
            shared = min(b, s["end"]) - max(a, s["start"])
            if shared > 0:
                overlap[who] = overlap.get(who, 0.0) + shared
        s["speaker"] = None
        if overlap:
            who = max(overlap, key=overlap.get)
            s["speaker"] = names.setdefault(who, f"Speaker {len(names) + 1}")
    db.many(
        "INSERT INTO segments(media_id, idx, start, end, speaker, text) VALUES(?,?,?,?,?,?)",
        [(job.id, i, s["start"], s["end"], s["speaker"], s["text"]) for i, s in enumerate(segments)],
    )
    # Group neighbouring lines into passages big enough to carry meaning for search.
    passages, buf, start = [], [], None
    for s in segments:
        if start is None:
            start = s["start"]
        buf.append(s["text"])
        if sum(len(b) for b in buf) >= 140 or s["end"] - start >= 15:
            passages.append(("transcript", start, " ".join(buf)))
            buf, start = [], None
    if buf:
        passages.append(("transcript", start, " ".join(buf)))
    _add_chunks(job, passages)
    return "\n".join(
        f"[{int(s['start'] // 60):02d}:{int(s['start'] % 60):02d}] "
        + (f"{s['speaker']}: " if s["speaker"] else "") + s["text"]
        for s in segments
    )


def _file_date(path: Path, created: str | None = None) -> str:
    if created:
        try:
            return datetime.fromisoformat(created.replace("Z", "+00:00")).strftime("%Y-%m-%dT%H:%M:%S")
        except ValueError:
            pass
    return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%dT%H:%M:%S")


# --- per-kind pipelines -----------------------------------------------------

def _image(job: Job, path: Path) -> None:
    job.stage("Reading image")
    img = imaging.load(path)
    exif = imaging.exif(path)
    job.set(
        width=img.width, height=img.height, exif=json.dumps(exif),
        taken_at=exif.get("taken_at") or _file_date(path),
        colors=json.dumps(imaging.dominant_colors(img)),
        quality=imaging.quality(img)["score"],
    )
    imaging.save_webp(img, config.THUMBS_DIR / f"{job.id}.webp", 640)
    if path.suffix.lower() not in config.WEB_IMAGE_EXT:
        imaging.save_webp(img, config.PREVIEWS_DIR / f"{job.id}.webp", 2400, quality=88)

    job.stage("Finding faces")
    try:
        _add_faces(job, img, PersonMatcher())
    except Exception as e:  # a broken model install should not block the rest
        job.warn("Face detection skipped", e)

    job.stage("Indexing visually")
    _add_visuals(job, [img], [None])

    job.stage("Describing image")
    try:
        out = models.chat_json(config.VISION_MODEL, IMAGE_PROMPT, IMAGE_SCHEMA, images=[imaging.to_b64_jpeg(img)])
    except models.ModelUnavailable as e:
        job.warn("Description skipped", e)
        return
    description = str(out.get("description", "")).strip()
    ocr = str(out.get("visible_text", "")).strip()
    if len(ocr) < 3:
        ocr = ""
    job.set(description=description, ocr_text=ocr)
    add_tags(job.id, out.get("tags"))
    _add_chunks(job, [("description", None, description), ("text in image", None, ocr)])


def _video(job: Job, path: Path) -> None:
    job.stage("Reading video")
    info = av.probe(path)
    duration = info.get("duration") or 0
    if not info.get("has_video") or duration <= 0:
        raise av.MediaError("No video stream found")
    job.set(width=info.get("width"), height=info.get("height"), duration=duration,
            taken_at=_file_date(path, info.get("created")))
    meta = {k: info.get(k) for k in ("video_codec", "audio_codec", "fps", "bitrate", "has_audio")}

    job.stage("Detecting scenes")
    scenes = av.detect_scenes(path, duration)
    scene_dir = config.SCENES_DIR / str(job.id)
    scene_dir.mkdir(parents=True, exist_ok=True)
    frames: list[Image.Image] = []
    times: list[float] = []
    kept: list[tuple[float, float]] = []
    for a, b in scenes:
        t = (a + b) / 2
        dest = scene_dir / f"{len(kept)}.jpg"
        try:
            av.grab_frame(path, t, dest)
            frames.append(imaging.load(dest))
        except Exception:
            dest.unlink(missing_ok=True)
            continue
        times.append(t)
        kept.append((a, b))
    if not frames:
        raise av.MediaError("Could not read any frame")
    db.many(
        "INSERT INTO scenes(media_id, idx, start, end, color) VALUES(?,?,?,?,?)",
        [(job.id, i, a, b, imaging.mean_color(frames[i])) for i, (a, b) in enumerate(kept)],
    )
    longest = max(range(len(kept)), key=lambda i: kept[i][1] - kept[i][0])
    imaging.save_webp(frames[longest], config.THUMBS_DIR / f"{job.id}.webp", 640)
    sample = frames[:: max(1, len(frames) // 5)][:5]
    job.set(
        quality=round(float(np.mean([imaging.quality(f)["score"] for f in sample])), 1),
        colors=json.dumps(imaging.dominant_colors(frames[longest])),
    )

    job.stage("Finding faces")
    try:
        matcher = PersonMatcher()
        for f, t in zip(frames, times):
            _add_faces(job, f, matcher, t)
    except Exception as e:
        job.warn("Face detection skipped", e)

    job.stage("Indexing visually")
    _add_visuals(job, frames, times)

    # Describe a spread of scenes; each description costs seconds of CPU time.
    n = min(len(frames), config.MAX_SCENE_DESCRIPTIONS)
    picks = sorted({round(i * (len(frames) - 1) / max(1, n - 1)) for i in range(n)})
    described: list[tuple[float, str]] = []
    for k, i in enumerate(picks):
        job.stage(f"Describing scenes {k + 1}/{len(picks)}")
        try:
            out = models.chat_json(config.VISION_MODEL, SCENE_PROMPT, SCENE_SCHEMA,
                                   images=[imaging.to_b64_jpeg(frames[i], 768)], max_tokens=200)
        except models.ModelUnavailable as e:
            job.warn("Scene descriptions skipped", e)
            break
        text = str(out.get("description", "")).strip()
        if text:
            db.run("UPDATE scenes SET description=? WHERE media_id=? AND idx=?", (text, job.id, i))
            described.append((kept[i][0], text))
    _add_chunks(job, [("scene", t, text) for t, text in described])

    transcript = ""
    if info.get("has_audio"):
        job.stage("Transcribing speech")
        try:
            transcript = _transcribe(job, path)
        except Exception as e:
            job.warn("Transcription skipped", e)

    job.stage("Summarising")
    material = ""
    if described:
        material += "Scenes:\n" + "\n".join(f"[{int(t // 60):02d}:{int(t % 60):02d}] {d}" for t, d in described)
    if transcript:
        material += "\n\nTranscript:\n" + transcript
    _summarize(job, "a video", material)

    if av.needs_proxy(path, info):
        job.stage("Creating playable preview")
        try:
            av.make_proxy(path, config.PROXIES_DIR / f"{job.id}.mp4")
            job.set(has_proxy=1)
        except av.MediaError as e:
            job.warn("Preview copy failed", e)
    job.set(meta=json.dumps(meta))


def _audio(job: Job, path: Path) -> None:
    job.stage("Reading audio")
    info = av.probe(path)
    if not info.get("has_audio"):
        raise av.MediaError("No audio stream found")
    peaks = av.waveform(path)
    job.set(duration=info.get("duration"), taken_at=_file_date(path, info.get("created")))
    if peaks:
        imaging.waveform_thumb(peaks, config.THUMBS_DIR / f"{job.id}.webp")
    meta = {k: info.get(k) for k in ("audio_codec", "sample_rate", "channels", "bitrate")}
    meta["peaks"] = peaks
    job.set(meta=json.dumps(meta))

    job.stage("Transcribing speech")
    transcript = ""
    try:
        transcript = _transcribe(job, path)
    except Exception as e:
        job.warn("Transcription skipped", e)
    if transcript:
        job.stage("Summarising")
        _summarize(job, "an audio recording", "Transcript:\n" + transcript)


def _text_thumb(text: str, dest: Path) -> None:
    img = Image.new("RGB", (480, 640), "#f4f1ea")
    draw = ImageDraw.Draw(img)
    y = 28
    for line in text.splitlines():
        line = line.strip()
        while line and y < 610:
            draw.text((28, y), line[:62], fill="#2b2f33")
            line = line[62:]
            y += 16
        if y >= 610:
            break
    img.save(dest, "WEBP", quality=85)


def _document(job: Job, path: Path) -> None:
    job.stage("Reading document")
    meta: dict = {}
    if path.suffix.lower() == ".pdf":
        import pymupdf as fitz

        with fitz.open(path) as doc:
            meta["pages"] = doc.page_count
            pages = [p.get_text().strip() for p in doc]
            pix = doc[0].get_pixmap(dpi=72)
            first = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            imaging.save_webp(first, config.THUMBS_DIR / f"{job.id}.webp", 640)
            text = "\n\n".join(p for p in pages if p)
            if len(text) < 50:
                # Scanned pages carry no text layer; read the first few with the vision model.
                job.stage("Reading scanned pages")
                read = []
                for page in list(doc)[:3]:
                    pm = page.get_pixmap(dpi=110)
                    im = Image.frombytes("RGB", (pm.width, pm.height), pm.samples)
                    try:
                        out = models.chat_json(config.VISION_MODEL, IMAGE_PROMPT, IMAGE_SCHEMA,
                                               images=[imaging.to_b64_jpeg(im, 1280)], max_tokens=1200)
                        read.append(str(out.get("visible_text", "")).strip())
                    except models.ModelUnavailable as e:
                        job.warn("Scanned text skipped", e)
                        break
                text = "\n\n".join(r for r in read if r)
                meta["scanned"] = True
    else:
        text = path.read_bytes()[:2_000_000].decode("utf-8", errors="replace")
        _text_thumb(text, config.THUMBS_DIR / f"{job.id}.webp")
    job.set(taken_at=_file_date(path), ocr_text=text[:200_000], meta=json.dumps(meta))

    job.stage("Indexing text")
    passages, buf = [], ""
    for para in re.split(r"\n\s*\n", text):
        para = re.sub(r"\s+", " ", para).strip()
        if not para:
            continue
        while len(para) > 900:
            passages.append(para[:900])
            para = para[900:]
        if len(buf) + len(para) > 700 and buf:
            passages.append(buf)
            buf = ""
        buf = f"{buf} {para}".strip()
    if buf:
        passages.append(buf)
    _add_chunks(job, [("document", None, p) for p in passages[:300]])

    job.stage("Summarising")
    _summarize(job, "a document", text)


# --- entry points -----------------------------------------------------------

def clear_derived(media_id: int, keep_user_tags: bool = True) -> None:
    for f in db.rows("SELECT id FROM faces WHERE media_id=?", (media_id,)):
        (config.FACES_DIR / f"{f['id']}.webp").unlink(missing_ok=True)
    for table in ("faces", "scenes", "segments", "chunks", "visuals"):
        db.run(f"DELETE FROM {table} WHERE media_id=?", (media_id,))
    db.run(
        "DELETE FROM media_tags WHERE media_id=?" + (" AND source='ai'" if keep_user_tags else ""), (media_id,)
    )
    shutil.rmtree(config.SCENES_DIR / str(media_id), ignore_errors=True)
    for d, ext in ((config.THUMBS_DIR, "webp"), (config.PREVIEWS_DIR, "webp"), (config.PROXIES_DIR, "mp4")):
        (d / f"{media_id}.{ext}").unlink(missing_ok=True)
    prune()


def prune() -> None:
    """Drop unnamed people and tags that no longer point at anything."""
    db.run("DELETE FROM people WHERE name IS NULL AND id NOT IN (SELECT person_id FROM faces WHERE person_id IS NOT NULL)")
    db.run("DELETE FROM tags WHERE id NOT IN (SELECT tag_id FROM media_tags)")


def index_user_text(media_id: int) -> None:
    """Tags and notes are searchable in their own right; refresh them whenever they change."""
    db.run("DELETE FROM chunks WHERE media_id=? AND source IN ('tags', 'notes')", (media_id,))
    tags = [r["name"] for r in db.rows(
        "SELECT t.name FROM tags t JOIN media_tags mt ON mt.tag_id=t.id WHERE mt.media_id=?", (media_id,))]
    notes = db.value("SELECT notes FROM media WHERE id=?", (media_id,)) or ""
    _add_chunks(Job(media_id), [("tags", None, ", ".join(tags)), ("notes", None, notes)])
    search.invalidate()


def process(media_id: int) -> None:
    m = db.row("SELECT * FROM media WHERE id=?", (media_id,))
    if not m:
        return
    path = Path(m["path"])
    if not path.is_file():
        raise av.MediaError("The original file is no longer at this location")
    clear_derived(media_id)
    job = Job(media_id)
    job.set(description=None, summary=None, ocr_text=None, language=None, has_proxy=0,
            size=path.stat().st_size, mtime=path.stat().st_mtime)
    try:
        {"image": _image, "video": _video, "audio": _audio, "document": _document}[m["kind"]](job, path)
        index_user_text(media_id)
    finally:
        if job.warnings:
            meta = json.loads(db.value("SELECT meta FROM media WHERE id=?", (media_id,)) or "{}")
            meta["warnings"] = job.warnings
            job.set(meta=json.dumps(meta))
        search.invalidate()
