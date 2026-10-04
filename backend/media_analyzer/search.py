"""Natural-language search across every media type.

Two signals are fused per item: how well the query matches its text (descriptions,
transcripts, OCR, documents) and how well it matches what is actually pictured
(CLIP on photos and video keyframes). Exact word hits and named people add a boost.
"""
import re
import threading

import numpy as np

from . import db, models

_lock = threading.Lock()
_index: dict | None = None

# Cosine similarities are mapped onto 0..1 between "unrelated" and "clearly about this".
TEXT_FLOOR, TEXT_CEIL = 0.22, 0.62
CLIP_FLOOR, CLIP_CEIL = 0.21, 0.30
MIN_SCORE = 0.28
RELATIVE_CUTOFF = 0.45


def invalidate() -> None:
    global _index
    _index = None


def _load() -> dict:
    global _index
    with _lock:
        if _index is None:
            chunks = db.rows("SELECT media_id, source, start, text, vec FROM chunks")
            visuals = db.rows("SELECT media_id, start, vec FROM visuals")
            _index = {
                "chunks": chunks,
                "text": np.stack([np.frombuffer(c["vec"], np.float32) for c in chunks]) if chunks else None,
                "visuals": visuals,
                "clip": np.stack([np.frombuffer(v["vec"], np.float32) for v in visuals]) if visuals else None,
            }
        return _index


def _scale(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    return np.clip((x - lo) / (hi - lo), 0.0, 1.0)


def _snippet(text: str, terms: list[str], width: int = 180) -> str:
    low = text.lower()
    pos = min((low.find(t) for t in terms if t in low), default=0)
    start = max(0, pos - width // 3)
    out = text[start : start + width].strip()
    return ("…" if start else "") + out + ("…" if start + width < len(text) else "")


def search(query: str) -> list[dict]:
    """Ranked matches: [{media_id, score, source, snippet, start}]."""
    query = query.strip()
    if not query:
        return []
    idx = _load()
    terms = [t for t in re.findall(r"\w+", query.lower()) if len(t) >= 3]
    best: dict[int, dict] = {}

    # People named in the query pull their media up.
    remainder = query.lower()
    for p in db.rows("SELECT id, name FROM people WHERE name IS NOT NULL AND name != ''"):
        name = p["name"].lower()
        if name in remainder:
            remainder = remainder.replace(name, " ")
            for r in db.rows("SELECT media_id, MIN(t) AS t FROM faces WHERE person_id=? GROUP BY media_id", (p["id"],)):
                best[r["media_id"]] = {"text": 0.0, "visual": 0.0, "bonus": 0.6, "source": "person",
                                       "snippet": p["name"], "start": r["t"]}
    only_people = bool(best) and not re.sub(r"\W+", "", remainder)

    if idx["text"] is not None and not only_people:
        sims = _scale(idx["text"] @ models.embed_texts([query])[0], TEXT_FLOOR, TEXT_CEIL)
        for i, c in enumerate(idx["chunks"]):
            score = float(sims[i])
            if terms:
                low = c["text"].lower()
                hit = sum(t in low for t in terms) / len(terms)
                score += 0.35 * hit if hit == 1 else 0.12 * hit
            if score <= 0:
                continue
            cur = best.setdefault(c["media_id"], {"text": 0.0, "visual": 0.0, "bonus": 0.0})
            if score > cur["text"]:
                cur.update(text=score, t_source=c["source"], t_snippet=_snippet(c["text"], terms), t_start=c["start"])

    if idx["clip"] is not None and not only_people:
        sims = _scale(idx["clip"] @ models.clip_text(query), CLIP_FLOOR, CLIP_CEIL)
        for i, v in enumerate(idx["visuals"]):
            score = float(sims[i])
            if score <= 0:
                continue
            cur = best.setdefault(v["media_id"], {"text": 0.0, "visual": 0.0, "bonus": 0.0})
            if score > cur["visual"]:
                cur.update(visual=score, v_start=v["start"])

    if terms and not only_people:
        for m in db.rows("SELECT id, filename FROM media"):
            low = m["filename"].lower()
            if all(t in low for t in terms):
                best.setdefault(m["id"], {"text": 0.0, "visual": 0.0, "bonus": 0.0})["bonus"] += 0.4

    results = []
    for media_id, b in best.items():
        hi, lo = max(b["text"], b["visual"]), min(b["text"], b["visual"])
        score = min(1.0, hi) + 0.2 * lo + b["bonus"]
        if score < MIN_SCORE:
            continue
        if b["text"] >= b["visual"] and b["text"] > 0:
            source, snippet, start = b["t_source"], b["t_snippet"], b["t_start"]
        elif b["visual"] > 0:
            source, snippet, start = "visual", "", b.get("v_start")
        else:
            source, snippet, start = b.get("source", "filename"), b.get("snippet", ""), b.get("start")
        results.append({"media_id": media_id, "score": round(score, 3), "source": source,
                        "snippet": snippet, "start": start})
    results.sort(key=lambda r: -r["score"])
    # When something matches strongly, far weaker hits are noise; when nothing does, keep the weak ones.
    if results:
        floor = RELATIVE_CUTOFF * results[0]["score"]
        results = [r for r in results if r["score"] >= floor]
    return results
