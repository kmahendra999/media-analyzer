<p align="center">
  <img src="docs/banner.svg" alt="Media Analyzer: a local-first AI media library" width="100%">
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-backend-009688?logo=fastapi&logoColor=white">
  <img alt="React + TypeScript" src="https://img.shields.io/badge/React-TypeScript-3178C6?logo=react&logoColor=white">
  <img alt="Ollama" src="https://img.shields.io/badge/Ollama-local%20models-222222">
  <img alt="Runs offline" src="https://img.shields.io/badge/runs-100%25%20on%20your%20machine-3ecfb8">
</p>

# Media Analyzer

A local-first media library that understands what is in your photos, videos, recordings and
documents, and lets you search all of them in plain language. Every model runs on your own
machine; nothing is uploaded.

Media Analyzer uses many small specialist models instead of one large one.

![The library view with photos, a video, audio recordings and a document](docs/screenshots/library.png)

<p align="center"><sub>All screenshots show the synthetic files in <code>samples/</code>.</sub></p>

## How it works

```mermaid
flowchart LR
    files["Your files<br/>photos, video, audio, documents"]
    subgraph app["Media Analyzer, on your computer"]
        direction LR
        worker["Analysis queue"]
        models["Specialist models<br/>vision, speech, faces,<br/>speakers, embeddings"]
        db[("SQLite library<br/>text, vectors, tags")]
        api["FastAPI server"]
        ui["React UI<br/>127.0.0.1:8765"]
        worker --> models --> db
        db <--> api <--> ui
    end
    dest["Backup destinations<br/>folder, drive, SFTP, S3"]
    files -- "read in place,<br/>never modified" --> worker
    api -- "storage workflows" --> dest
```

## Run it

Requirements: Python 3.11+, Node 20+, `ffmpeg`, and [Ollama](https://ollama.com) with a
vision-capable model pulled (default `qwen3.5:4b`).

```bash
./run.sh
```

Then open <http://127.0.0.1:8765>. The first run installs dependencies and builds the UI; the first
analysis downloads the embedding and speaker models (about 900 MB) into `data/models/`.

Click **Add media** and point it at a folder (try `samples/`). Files are analyzed where they are:
nothing is copied, moved or modified. Removing an item from the library never deletes the file.

## What it does

| | Model | Runs via |
|---|---|---|
| Image and scene descriptions, tags, text in images (OCR) | `qwen3.5:4b` | Ollama |
| Summaries, topic and place tags, transcript translation | `qwen3.5:4b` | Ollama |
| Speech to text, language detection | Whisper `small` | faster-whisper |
| Who speaks when | pyannote segmentation 3.0 + ERes2Net | sherpa-onnx |
| Face detection and recognition, grouped into people | `buffalo_l` | insightface |
| Search by meaning across all text (multilingual) | MiniLM-L12 multilingual | fastembed (ONNX) |
| Search by what is pictured | CLIP ViT-B/32 | fastembed (ONNX) |
| Scene cuts, dominant colours, technical quality score, EXIF | classical image processing | OpenCV, Pillow |

Each kind of file takes its own route through the models:

```mermaid
flowchart TD
    f(["New file"]) --> k{"Kind?"}
    k -- photo --> p1["Thumbnail, EXIF,<br/>colours, quality"] --> p2["Faces"] --> p3["Description, tags, OCR"]
    k -- video --> v1["Scene cuts<br/>and keyframes"] --> v2["Faces and scene<br/>descriptions"] --> v3["Transcript<br/>and speakers"]
    k -- audio --> a1["Waveform"] --> a2["Transcript<br/>and speakers"]
    k -- document --> d1["Extract text, or read<br/>scanned pages with vision"]
    p3 --> e["Text and image embeddings"]
    v3 --> s["Summary, topic<br/>and place tags"]
    a2 --> s
    d1 --> s
    s --> e
    e --> done(["Searchable"])
```

### Search

Type what you remember. Results say why they matched and, for video and audio, open at the
matching moment.

![Search results for "people talking about dyeing cloth" showing two recordings and why each matched](docs/screenshots/search.png)

```mermaid
flowchart LR
    q(["Your query"]) --> t["Text meaning<br/>MiniLM embeddings"]
    q --> c["What is pictured<br/>CLIP"]
    q --> w["Exact word hits"]
    q --> n["Named people"]
    t --> fuse{{"Fused score"}}
    c --> fuse
    w -- boost --> fuse
    n -- boost --> fuse
    fuse --> r(["Ranked results<br/>with the reason for each match"])
```

### A tour

| | |
|---|---|
| **Video**: scene strip, per-scene descriptions, subtitles, click-to-seek transcript with speakers | **Audio**: waveform, transcript with speakers, summary |
| ![Video detail view](docs/screenshots/video.png) | ![Audio detail view](docs/screenshots/audio.png) |

**Photos** get face boxes, a description, tags, the text in the image, camera settings, colours
and a quality score:

![Photo detail view of a market sign with its description, tags and dominant colours](docs/screenshots/photo.png)

**Documents**: PDF, text and Markdown; scanned PDFs are read with the vision model.

**Connections** is a graph of people, places and topics that appear together:

![Connections graph of places and topics](docs/screenshots/connections.png)

Also:

- **People**: name a face once and every appearance is found; merge duplicates.
- Ratings, colour labels, notes and your own tags, all searchable.
- **Storage**: a node-based editor for backups and transfers (see below).

If Ollama is not running, analysis still completes with everything else (faces, transcripts,
visual search); the item is marked *partly analyzed* and can be retried.

## Storage workflows

The **Storage** view is a canvas. Drag nodes onto it and connect them left to right:

![Storage canvas with a library node feeding an encrypted archive and a USB stick, with run history below](docs/screenshots/storage.png)

| Node | Role |
|---|---|
| Media library | Source: everything Media Analyzer has indexed, as originals or as thumbnails/previews |
| Folder | Source or destination: any folder on this machine, including network shares |
| External drive | Source or destination on a removable disk. Refuses to run unless the drive is actually mounted, so an unplugged disk never turns into a copy onto the system disk |
| SFTP server | Source or destination over SSH. The server's host key is recorded on first contact and must never change |
| Cloud storage | Source or destination in any S3-compatible bucket (AWS, Backblaze B2, Cloudflare R2, MinIO…) |
| Filter | Lets only some files through: by kind, file type, age, size, or (for library items) rating, colour label and tags |
| Compression | zstd, per file (`.zst`). Reverse direction unpacks |
| Encryption | AES-256-GCM, key derived from a passphrase with scrypt (`.enc`). Reverse direction unlocks |

A storage node with incoming connections receives files; one with outgoing connections offers
what it holds to the next node, so chains like *Library → Encryption → Cloud* and
*Cloud → Decryption → Folder* (a restore) use the same pieces.

```mermaid
flowchart LR
    subgraph backup["Backup"]
        direction LR
        L[("Media library")] --> F["Filter"] --> Z["Compression<br/>zstd"] --> E["Encryption<br/>AES-256-GCM"] --> C[("Cloud storage")]
    end
    subgraph restore["Restore"]
        direction LR
        C2[("Cloud storage")] --> D["Decryption"] --> U["Unpack"] --> O[("Folder")]
    end
```

- Runs are incremental: a file is copied again only when its size or modification time changed,
  or its processing settings did. "Copy everything again" is in the Run menu.
- Nothing is ever deleted at a destination, and every file is written under a temporary name
  and renamed only when complete.
- **Verify** re-reads every file at the destinations and compares it with the checksum recorded
  when it was written.
- Schedules: on demand, every N minutes/hours, daily at a time, or whenever the external drive
  is plugged in. They only fire while Media Analyzer is running.
- Encrypted files can also be opened without Media Analyzer:
  `backend/.venv/bin/python -m media_analyzer.storage.vault decrypt photo.jpg.enc photo.jpg`

Passwords, keys and passphrases are stored in the local database so scheduled runs can use
them; they are never sent back to the browser.

## Configuration

Environment variables, all optional:

| Variable | Default | |
|---|---|---|
| `MEDIA_ANALYZER_PORT` | `8765` | Port for `run.sh` |
| `MEDIA_ANALYZER_DATA` | `./data` | Database, thumbnails, downloaded models |
| `MEDIA_ANALYZER_VISION_MODEL` / `MEDIA_ANALYZER_TEXT_MODEL` | `qwen3.5:4b` | Any Ollama model; the vision one must accept images |
| `MEDIA_ANALYZER_WHISPER_MODEL` | `small` | e.g. `large-v3-turbo` for better accuracy, slower |
| `MEDIA_ANALYZER_MAX_SCENE_DESCRIPTIONS` | `6` | Keyframes per video that get a written description |
| `MEDIA_ANALYZER_FACE_THRESHOLD` | `0.42` | Lower groups faces more eagerly |
| `MEDIA_ANALYZER_SPEAKER_THRESHOLD` | `0.6` | Higher merges similar voices into one speaker |
| `MEDIA_ANALYZER_THREADS` | up to 12 | CPU threads per model |

## Layout

```
backend/media_analyzer/
  main.py       HTTP API, serves the built UI
  worker.py     background analysis queue
  pipeline.py   per-file analysis for image / video / audio / document
  models.py     model wrappers (embeddings, faces, speech, speakers, Ollama)
  search.py     query fusion and ranking
  storage/      backup workflows: engine.py (graph execution), backends.py (folder, drive,
                SFTP, S3), vault.py (encryption), transforms.py (compression, filter), api.py
  av.py         ffmpeg helpers: probing, scene cuts, keyframes, waveform
  imaging.py    thumbnails, EXIF, colours, quality
  db.py         SQLite schema
frontend/src/   React + TypeScript UI
samples/        small synthetic files for trying it out
```

Where the code lives, by lines:

```mermaid
pie showData
    "Library UI (React)" : 2476
    "Storage engine and backends" : 1563
    "Storage UI (React)" : 1471
    "Analysis pipeline and models" : 1222
    "API, database, config" : 779
```

For UI development, run `npm run dev` in `frontend/` (port 5173, proxies `/api` to the backend).

## Not built yet

Compared with the product that inspired it: no multi-device sync or sharing, no encryption of
the library itself (only of backups), no map view, no mobile apps, no sound-event classification.
Backups never delete anything, so a destination is a growing archive rather than a mirror. The server binds to `127.0.0.1` and has no login, so do not expose it to a network
as it is.

The quality score is a heuristic (sharpness, exposure, contrast, resolution), not an aesthetic
judgement. Speaker separation and face grouping thresholds were tuned on a small test set and may
need adjusting for your material.
