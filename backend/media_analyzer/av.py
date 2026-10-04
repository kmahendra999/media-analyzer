"""Audio/video helpers built on ffmpeg and ffprobe."""
import json
import subprocess
from pathlib import Path

import cv2
import numpy as np

from . import config


class MediaError(RuntimeError):
    pass


def _ffmpeg(args: list[str], capture: bool = False) -> bytes:
    p = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args],
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    if p.returncode != 0:
        raise MediaError(p.stderr.decode(errors="replace").strip()[-400:] or "ffmpeg failed")
    return p.stdout or b""


def probe(path: str | Path) -> dict:
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True,
    )
    if p.returncode != 0:
        raise MediaError(p.stderr.decode(errors="replace").strip()[-400:] or "ffprobe failed")
    data = json.loads(p.stdout)
    fmt = data.get("format", {})
    video = next(
        (s for s in data.get("streams", []) if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")),
        None,
    )
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    info: dict = {
        "duration": float(fmt.get("duration") or 0) or None,
        "bitrate": int(fmt["bit_rate"]) if fmt.get("bit_rate") else None,
        "container": fmt.get("format_name"),
        "created": (fmt.get("tags") or {}).get("creation_time"),
        "has_audio": audio is not None,
        "has_video": video is not None,
    }
    if video:
        w, h = int(video.get("width") or 0), int(video.get("height") or 0)
        rotation = 0
        for sd in video.get("side_data_list", []) or []:
            if "rotation" in sd:
                rotation = int(sd["rotation"])
        if abs(rotation) in (90, 270):
            w, h = h, w
        num, _, den = (video.get("avg_frame_rate") or "0/1").partition("/")
        fps = float(num) / float(den) if float(den or 0) else None
        info.update(width=w, height=h, video_codec=video.get("codec_name"), fps=round(fps, 2) if fps else None)
    if audio:
        info.update(
            audio_codec=audio.get("codec_name"),
            sample_rate=int(audio["sample_rate"]) if audio.get("sample_rate") else None,
            channels=audio.get("channels"),
        )
    return info


def speech_audio(path: str | Path) -> np.ndarray:
    """16 kHz mono float32 samples, the input speech models expect."""
    raw = _ffmpeg(["-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture=True)
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def waveform(path: str | Path, bins: int = 480) -> list[float]:
    raw = _ffmpeg(["-i", str(path), "-vn", "-ac", "1", "-ar", "4000", "-f", "s16le", "-"], capture=True)
    pcm = np.abs(np.frombuffer(raw, dtype=np.int16).astype(np.float32))
    if pcm.size == 0:
        return []
    edges = np.linspace(0, pcm.size, bins + 1, dtype=np.int64)
    peaks = np.array([pcm[a:b].max() if b > a else 0.0 for a, b in zip(edges[:-1], edges[1:])])
    top = float(peaks.max()) or 1.0
    return [round(float(p / top), 3) for p in peaks]


def grab_frame(path: str | Path, t: float, dest: Path, width: int = 960) -> None:
    _ffmpeg(["-ss", f"{max(0.0, t):.3f}", "-i", str(path), "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "3", str(dest)])


def make_proxy(path: str | Path, dest: Path) -> None:
    """Browser-playable 720p H.264 copy for formats a browser can't decode."""
    _ffmpeg([
        "-i", str(path), "-vf", "scale=-2:'min(720,ih)'", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(dest),
    ])


def needs_proxy(path: Path, info: dict) -> bool:
    return path.suffix.lower() not in config.WEB_VIDEO_EXT or info.get("video_codec") not in config.WEB_VIDEO_CODECS


def _sample_frames(path: str | Path, duration: float, max_frames: int = 1500) -> tuple[np.ndarray, float]:
    """Tiny frames at a steady rate (at most one per second) for cut detection."""
    w, h = 96, 54
    fps = min(1.0, max_frames / max(duration, 1.0))
    raw = _ffmpeg(
        ["-i", str(path), "-an", "-vf", f"fps={fps:.5f},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
        capture=True,
    )
    n = len(raw) // (w * h * 3)
    return np.frombuffer(raw[: n * w * h * 3], dtype=np.uint8).reshape(n, h, w, 3), fps


def detect_scenes(path: str | Path, duration: float) -> list[tuple[float, float]]:
    """Split a video at hard cuts, then subdivide long takes so every stretch gets a keyframe."""
    frames, fps = _sample_frames(path, duration)
    cuts: list[float] = []
    if len(frames) > 2:
        hists = []
        for f in frames:
            hsv = cv2.cvtColor(f, cv2.COLOR_BGR2HSV)
            hist = cv2.calcHist([hsv], [0, 1, 2], None, [8, 4, 4], [0, 180, 0, 256, 0, 256]).ravel()
            hists.append(hist / max(hist.sum(), 1.0))
        hists = np.array(hists)
        diff = 0.5 * np.abs(hists[1:] - hists[:-1]).sum(axis=1)
        # A cut must stand well clear of the clip's ordinary frame-to-frame motion.
        threshold = min(0.6, max(0.3, 3 * float(np.percentile(diff, 75)) + 0.1))
        candidates = sorted(((float(d), i + 1) for i, d in enumerate(diff) if d > threshold), reverse=True)
        chosen: list[int] = []
        min_gap = max(1, round(2 * fps))
        for _, i in candidates:
            if len(chosen) >= config.MAX_SCENES - 1:
                break
            if all(abs(i - j) >= min_gap for j in chosen):
                chosen.append(i)
        cuts = sorted(i / fps for i in chosen)

    bounds = [0.0, *[c for c in cuts if 0.5 < c < duration - 0.5], duration]
    scenes = [(a, b) for a, b in zip(bounds[:-1], bounds[1:]) if b - a > 0.2]
    # Long single takes (interviews, lectures) are split so search and the scene strip have something to show.
    while len(scenes) < config.MAX_SCENES:
        longest = max(range(len(scenes)), key=lambda i: scenes[i][1] - scenes[i][0])
        a, b = scenes[longest]
        if b - a <= 90:
            break
        scenes[longest : longest + 1] = [(a, (a + b) / 2), ((a + b) / 2, b)]
    return scenes or [(0.0, duration)]
