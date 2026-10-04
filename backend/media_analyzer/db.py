"""SQLite storage. One connection per thread, autocommit, WAL."""
import sqlite3
import threading

from . import config

_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS media(
  id INTEGER PRIMARY KEY,
  path TEXT UNIQUE NOT NULL,
  filename TEXT NOT NULL,
  kind TEXT NOT NULL,
  size INTEGER,
  mtime REAL,
  width INTEGER,
  height INTEGER,
  duration REAL,
  taken_at TEXT,
  added_at REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  stage TEXT,
  error TEXT,
  description TEXT,
  summary TEXT,
  ocr_text TEXT,
  language TEXT,
  quality REAL,
  exif TEXT,
  colors TEXT,
  meta TEXT,
  rating INTEGER NOT NULL DEFAULT 0,
  color_label TEXT,
  notes TEXT NOT NULL DEFAULT '',
  has_proxy INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS media_status ON media(status);

CREATE TABLE IF NOT EXISTS tags(
  id INTEGER PRIMARY KEY,
  name TEXT UNIQUE NOT NULL,
  kind TEXT NOT NULL DEFAULT 'tag'
);
CREATE TABLE IF NOT EXISTS media_tags(
  media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
  source TEXT NOT NULL DEFAULT 'ai',
  PRIMARY KEY(media_id, tag_id)
);

CREATE TABLE IF NOT EXISTS people(
  id INTEGER PRIMARY KEY,
  name TEXT
);
CREATE TABLE IF NOT EXISTS faces(
  id INTEGER PRIMARY KEY,
  media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  person_id INTEGER REFERENCES people(id) ON DELETE SET NULL,
  t REAL,
  x REAL, y REAL, w REAL, h REAL,
  score REAL,
  vec BLOB
);
CREATE INDEX IF NOT EXISTS faces_media ON faces(media_id);
CREATE INDEX IF NOT EXISTS faces_person ON faces(person_id);

CREATE TABLE IF NOT EXISTS scenes(
  id INTEGER PRIMARY KEY,
  media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,
  start REAL NOT NULL,
  end REAL NOT NULL,
  color TEXT,
  description TEXT
);
CREATE INDEX IF NOT EXISTS scenes_media ON scenes(media_id);

CREATE TABLE IF NOT EXISTS segments(
  id INTEGER PRIMARY KEY,
  media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,
  start REAL NOT NULL,
  end REAL NOT NULL,
  speaker TEXT,
  text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS segments_media ON segments(media_id);
CREATE TABLE IF NOT EXISTS translations(
  segment_id INTEGER NOT NULL REFERENCES segments(id) ON DELETE CASCADE,
  lang TEXT NOT NULL,
  text TEXT NOT NULL,
  PRIMARY KEY(segment_id, lang)
);

-- Text passages with their embedding (descriptions, transcripts, OCR, documents).
CREATE TABLE IF NOT EXISTS chunks(
  id INTEGER PRIMARY KEY,
  media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  source TEXT NOT NULL,
  start REAL,
  text TEXT NOT NULL,
  vec BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_media ON chunks(media_id);

-- Image-space embeddings (photos and video keyframes).
CREATE TABLE IF NOT EXISTS visuals(
  id INTEGER PRIMARY KEY,
  media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  start REAL,
  vec BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS visuals_media ON visuals(media_id);

CREATE TABLE IF NOT EXISTS roots(
  id INTEGER PRIMARY KEY,
  path TEXT UNIQUE NOT NULL,
  added_at REAL NOT NULL
);

-- Storage workflows: a graph of sources, processing steps and destinations, plus their runs.
CREATE TABLE IF NOT EXISTS workflows(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  graph TEXT NOT NULL,
  schedule TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL,
  last_run_at REAL
);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY,
  workflow_id INTEGER NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
  kind TEXT NOT NULL DEFAULT 'backup',
  trigger TEXT NOT NULL DEFAULT 'manual',
  status TEXT NOT NULL,
  started_at REAL NOT NULL,
  finished_at REAL,
  progress TEXT,
  log TEXT,
  summary TEXT
);
CREATE INDEX IF NOT EXISTS runs_workflow ON runs(workflow_id);
-- What each destination holds, for incremental runs and for verification.
CREATE TABLE IF NOT EXISTS backup_state(
  workflow_id INTEGER NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
  node_id TEXT NOT NULL,
  rel TEXT NOT NULL,
  fingerprint TEXT NOT NULL,
  sha256 TEXT,
  size INTEGER,
  written_at REAL NOT NULL,
  PRIMARY KEY(workflow_id, node_id, rel)
);
"""


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        c = sqlite3.connect(config.DB_PATH, timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute("PRAGMA foreign_keys=ON")
        _local.conn = c
    return c


def init() -> None:
    conn().executescript(SCHEMA)
    # Anything interrupted mid-analysis goes back in the queue.
    run("UPDATE media SET status='pending', stage=NULL WHERE status='processing'")


def rows(sql: str, params=()) -> list[dict]:
    return [dict(r) for r in conn().execute(sql, params).fetchall()]


def row(sql: str, params=()) -> dict | None:
    r = conn().execute(sql, params).fetchone()
    return dict(r) if r else None


def value(sql: str, params=()):
    r = conn().execute(sql, params).fetchone()
    return r[0] if r else None


def run(sql: str, params=()) -> sqlite3.Cursor:
    return conn().execute(sql, params)


def many(sql: str, seq) -> None:
    conn().executemany(sql, seq)
