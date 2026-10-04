"""Streaming compression, and the file filter used by the Filter node."""
from collections.abc import Iterable, Iterator
from datetime import datetime, timedelta
from pathlib import Path

import zstandard

from .. import config

SUFFIX = ".zst"
LEVELS = {"fast": 1, "balanced": 3, "small": 10}


def compress(chunks: Iterable[bytes], level: str = "balanced") -> Iterator[bytes]:
    c = zstandard.ZstdCompressor(level=LEVELS.get(level, 3)).compressobj()
    for piece in chunks:
        if out := c.compress(piece):
            yield out
    if out := c.flush():
        yield out


def decompress(chunks: Iterable[bytes]) -> Iterator[bytes]:
    d = zstandard.ZstdDecompressor().decompressobj()
    for piece in chunks:
        if out := d.decompress(piece):
            yield out
    if out := d.flush():
        yield out


def _csv(value) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip().lower() for v in value if str(v).strip()]
    return [v.strip().lower() for v in str(value or "").split(",") if v.strip()]


def matches(cfg: dict, rel: str, size: int | None, mtime: float | None, meta: dict) -> bool:
    """Does a file pass the Filter node? `meta` carries library metadata when the file came from the library.

    Rating, label and tag rules need that metadata; files from plain folders don't carry any, so
    those rules exclude them.
    """
    ext = "." + rel.rsplit(".", 1)[-1].lower() if "." in rel.rsplit("/", 1)[-1] else ""
    kinds = _csv(cfg.get("kinds"))
    if kinds:
        kind = meta.get("kind") or config.kind_for(Path(rel))
        if kind not in kinds:
            return False
    exts = _csv(cfg.get("extensions"))
    if exts and ext not in {e if e.startswith(".") else "." + e for e in exts}:
        return False
    min_rating = int(cfg.get("min_rating") or 0)
    if min_rating and int(meta.get("rating") or 0) < min_rating:
        return False
    labels = _csv(cfg.get("labels"))
    if labels and (meta.get("color_label") or "") not in labels:
        return False
    tags = _csv(cfg.get("tags"))
    if tags and not set(tags) & {t.lower() for t in meta.get("tags", [])}:
        return False
    days = cfg.get("newer_than_days")
    if days:
        stamp = meta.get("date")
        when = datetime.fromisoformat(stamp) if stamp else (datetime.fromtimestamp(mtime) if mtime else None)
        if when is None or when < datetime.now() - timedelta(days=float(days)):
            return False
    if size is not None:
        lo, hi = cfg.get("min_size_mb"), cfg.get("max_size_mb")
        if lo and size < float(lo) * 1024 * 1024:
            return False
        if hi and size > float(hi) * 1024 * 1024:
            return False
    return True
