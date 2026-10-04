"""Runtime configuration. Every value can be overridden with an environment variable."""
import os
from pathlib import Path

APP_NAME = "Media Analyzer"

REPO_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("MEDIA_ANALYZER_DATA", REPO_DIR / "data")).resolve()
FRONTEND_DIST = REPO_DIR / "frontend" / "dist"

DB_PATH = DATA_DIR / "library.db"
THUMBS_DIR = DATA_DIR / "thumbs"
PREVIEWS_DIR = DATA_DIR / "previews"
SCENES_DIR = DATA_DIR / "scenes"
FACES_DIR = DATA_DIR / "faces"
PROXIES_DIR = DATA_DIR / "proxies"
INBOX_DIR = DATA_DIR / "inbox"
MODELS_DIR = DATA_DIR / "models"

for _d in (DATA_DIR, THUMBS_DIR, PREVIEWS_DIR, SCENES_DIR, FACES_DIR, PROXIES_DIR, INBOX_DIR, MODELS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# Vision + language model, served by a local Ollama instance.
OLLAMA_URL = os.environ.get("MEDIA_ANALYZER_OLLAMA_URL", "http://127.0.0.1:11434")
VISION_MODEL = os.environ.get("MEDIA_ANALYZER_VISION_MODEL", "qwen3.5:4b")
TEXT_MODEL = os.environ.get("MEDIA_ANALYZER_TEXT_MODEL", "qwen3.5:4b")

# Speech-to-text (faster-whisper model name or local path).
WHISPER_MODEL = os.environ.get("MEDIA_ANALYZER_WHISPER_MODEL", "small")

# Embedding models (ONNX, run in-process through fastembed).
TEXT_EMBED_MODEL = os.environ.get(
    "MEDIA_ANALYZER_TEXT_EMBED_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
)
CLIP_VISION_MODEL = "Qdrant/clip-ViT-B-32-vision"
CLIP_TEXT_MODEL = "Qdrant/clip-ViT-B-32-text"

# Face detection + recognition (insightface model pack).
FACE_MODEL = os.environ.get("MEDIA_ANALYZER_FACE_MODEL", "buffalo_l")
FACE_MATCH_THRESHOLD = float(os.environ.get("MEDIA_ANALYZER_FACE_THRESHOLD", "0.42"))

# Speaker separation: higher merges similar voices into one speaker, lower splits them apart.
SPEAKER_THRESHOLD = float(os.environ.get("MEDIA_ANALYZER_SPEAKER_THRESHOLD", "0.6"))

CPU_THREADS = int(os.environ.get("MEDIA_ANALYZER_THREADS", str(min(12, os.cpu_count() or 4))))

# Video analysis limits. Describing a keyframe is the slowest step on CPU,
# so only a spread of scenes gets a written description; all get embeddings.
MAX_SCENES = int(os.environ.get("MEDIA_ANALYZER_MAX_SCENES", "48"))
MAX_SCENE_DESCRIPTIONS = int(os.environ.get("MEDIA_ANALYZER_MAX_SCENE_DESCRIPTIONS", "6"))

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpg", ".mpeg", ".mts"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}
DOC_EXT = {".pdf", ".txt", ".md"}

# Formats a browser can show without a converted preview / proxy.
WEB_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
WEB_VIDEO_CODECS = {"h264", "vp8", "vp9", "av1"}
WEB_VIDEO_EXT = {".mp4", ".webm", ".mov", ".m4v"}


def kind_for(path: Path) -> str | None:
    ext = path.suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    if ext in AUDIO_EXT:
        return "audio"
    if ext in DOC_EXT:
        return "document"
    return None
