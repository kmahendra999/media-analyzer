"""Lazy-loaded local models. Nothing here talks to anything but localhost."""
import json
import tarfile
import threading

import httpx
import numpy as np

from . import config

_lock = threading.Lock()
_cache: dict[str, object] = {}


def _get(name: str, factory):
    obj = _cache.get(name)
    if obj is None:
        with _lock:
            obj = _cache.get(name)
            if obj is None:
                obj = factory()
                _cache[name] = obj
    return obj


def _normalize(m: np.ndarray) -> np.ndarray:
    m = np.asarray(m, dtype=np.float32)
    if m.ndim == 1:
        m = m[None, :]
    return m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-9)


# --- embeddings ------------------------------------------------------------

def _text_embedder():
    from fastembed import TextEmbedding

    return TextEmbedding(config.TEXT_EMBED_MODEL, cache_dir=str(config.MODELS_DIR), threads=config.CPU_THREADS)


def _clip_text():
    from fastembed import TextEmbedding

    return TextEmbedding(config.CLIP_TEXT_MODEL, cache_dir=str(config.MODELS_DIR), threads=config.CPU_THREADS)


def _clip_vision():
    from fastembed import ImageEmbedding

    return ImageEmbedding(config.CLIP_VISION_MODEL, cache_dir=str(config.MODELS_DIR), threads=config.CPU_THREADS)


def embed_texts(texts: list[str]) -> np.ndarray:
    """Sentence embeddings for passages and queries (same multilingual space)."""
    if not texts:
        return np.zeros((0, 384), dtype=np.float32)
    return _normalize(np.array(list(_get("text", _text_embedder).embed(texts, batch_size=32))))


def clip_images(images: list) -> np.ndarray:
    """CLIP embeddings for PIL images or image paths."""
    if not images:
        return np.zeros((0, 512), dtype=np.float32)
    return _normalize(np.array(list(_get("clip_vision", _clip_vision).embed(images, batch_size=16))))


def clip_text(text: str) -> np.ndarray:
    return _normalize(np.array(list(_get("clip_text", _clip_text).embed([text]))))[0]


# --- faces -----------------------------------------------------------------

def _face_app():
    from insightface.app import FaceAnalysis

    app = FaceAnalysis(
        name=config.FACE_MODEL,
        allowed_modules=["detection", "recognition"],
        providers=["CPUExecutionProvider"],
    )
    app.prepare(ctx_id=-1, det_size=(640, 640))
    return app


def detect_faces(bgr: np.ndarray) -> list[dict]:
    """Faces as normalised boxes (0..1) with a unit-length identity embedding."""
    h, w = bgr.shape[:2]
    app = _get("faces", _face_app)
    found, pad_x, pad_y = app.get(bgr), 0, 0
    if not found:
        # The detector misses faces that fill the whole frame (tight portraits); retry with a margin.
        pad_x, pad_y = w // 2, h // 2
        found = app.get(np.pad(bgr, ((pad_y, pad_y), (pad_x, pad_x), (0, 0)), mode="edge"))
    out = []
    for f in found:
        x1, y1, x2, y2 = [float(v) for v in f.bbox]
        x1, x2, y1, y2 = x1 - pad_x, x2 - pad_x, y1 - pad_y, y2 - pad_y
        x1, y1, x2, y2 = max(0.0, x1), max(0.0, y1), min(float(w), x2), min(float(h), y2)
        if f.det_score < 0.6 or (x2 - x1) < 36 or (y2 - y1) < 36:
            continue
        out.append(
            {
                "x": x1 / w, "y": y1 / h, "w": (x2 - x1) / w, "h": (y2 - y1) / h,
                "score": float(f.det_score),
                "vec": _normalize(f.normed_embedding)[0],
            }
        )
    return out


# --- speech ----------------------------------------------------------------

def _whisper():
    from faster_whisper import WhisperModel

    return WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8", cpu_threads=config.CPU_THREADS)


def transcribe(audio: np.ndarray, on_progress=None) -> tuple[list[dict], str | None]:
    """`audio` is 16 kHz mono float32 in -1..1."""
    segments, info = _get("whisper", _whisper).transcribe(audio, vad_filter=True, beam_size=3)
    out = []
    for s in segments:
        text = s.text.strip()
        if text:
            out.append({"start": float(s.start), "end": float(s.end), "text": text})
        if on_progress and info.duration:
            on_progress(min(1.0, s.end / info.duration))
    return out, (info.language if out else None)


# --- speaker separation -----------------------------------------------------

_DIARIZATION_RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
_SEGMENTATION_URL = f"{_DIARIZATION_RELEASES}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2"
_EMBEDDING_URL = f"{_DIARIZATION_RELEASES}/speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"


def _download(url: str, dest) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    with httpx.stream("GET", url, follow_redirects=True, timeout=120) as r:
        r.raise_for_status()
        with tmp.open("wb") as f:
            for block in r.iter_bytes(1 << 20):
                f.write(block)
    tmp.replace(dest)


def _diarizer():
    import sherpa_onnx

    folder = config.MODELS_DIR / "diarization"
    folder.mkdir(parents=True, exist_ok=True)
    segmentation, embedding = folder / "segmentation.onnx", folder / "embedding.onnx"
    if not segmentation.exists():
        archive = folder / "segmentation.tar.bz2"
        _download(_SEGMENTATION_URL, archive)
        with tarfile.open(archive) as tar:
            member = next(m for m in tar.getmembers() if m.name.endswith("/model.onnx"))
            with tar.extractfile(member) as src, segmentation.open("wb") as out:
                out.write(src.read())
        archive.unlink()
    if not embedding.exists():
        _download(_EMBEDDING_URL, embedding)
    threads = min(4, config.CPU_THREADS)
    cfg = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(segmentation)),
            num_threads=threads,
        ),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(embedding), num_threads=threads),
        clustering=sherpa_onnx.FastClusteringConfig(num_clusters=-1, threshold=config.SPEAKER_THRESHOLD),
        min_duration_on=0.3,
        min_duration_off=0.5,
    )
    return sherpa_onnx.OfflineSpeakerDiarization(cfg)


def diarize(audio: np.ndarray) -> list[tuple[float, float, int]]:
    """Who speaks when: (start, end, speaker index) for 16 kHz mono float32 audio."""
    result = _get("diarizer", _diarizer).process(audio).sort_by_start_time()
    return [(float(r.start), float(r.end), int(r.speaker)) for r in result]


# --- vision / language model (Ollama) --------------------------------------

class ModelUnavailable(RuntimeError):
    pass


def ollama_available() -> bool:
    try:
        return httpx.get(f"{config.OLLAMA_URL}/api/version", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def chat_json(model: str, prompt: str, schema: dict, images: list[str] | None = None, max_tokens: int = 700) -> dict:
    """One structured-output request. `images` are base64-encoded JPEGs."""
    message = {"role": "user", "content": prompt}
    if images:
        message["images"] = images
    try:
        r = httpx.post(
            f"{config.OLLAMA_URL}/api/chat",
            json={
                "model": model,
                "stream": False,
                "think": False,
                "format": schema,
                "options": {"temperature": 0.2, "num_predict": max_tokens, "num_ctx": 8192},
                "messages": [message],
            },
            timeout=900,
        )
        r.raise_for_status()
        return json.loads(r.json()["message"]["content"])
    except (httpx.HTTPError, KeyError, json.JSONDecodeError) as e:
        raise ModelUnavailable(f"{model}: {e}") from e
