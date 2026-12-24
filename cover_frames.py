"""Local FFmpeg frame extractor for MP4 cover selection in Kadr Studio."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import uuid
from pathlib import Path

_EXTRACT_LOCK = threading.Lock()

KNOWN_FFMPEG_DIRS = (
    Path(r"C:\ffmpeg\bin"),
    Path.home() / "AppData" / "Local" / "Microsoft" / "WinGet" / "Links",
)
DURATION_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)?$")
DEFAULT_FRAME_COUNT = 6
MAX_FRAME_COUNT = 8


def resolve_ffmpeg_pair() -> tuple[str | None, str | None]:
    """Return (ffmpeg_path, ffprobe_path) using env var, PATH, or known local dirs."""
    candidates: list[tuple[Path, Path]] = []
    env_bin = os.environ.get("FFMPEG_BIN", "").strip()
    if env_bin:
        p = Path(env_bin)
        base = p if p.is_dir() else p.parent
        candidates.append((base / "ffmpeg.exe", base / "ffprobe.exe"))
        candidates.append((base / "ffmpeg", base / "ffprobe"))

    which_ff = shutil.which("ffmpeg")
    if which_ff:
        which_fp = shutil.which("ffprobe")
        if which_fp:
            return which_ff, which_fp
        candidates.append((Path(which_ff), Path(which_ff).with_name("ffprobe.exe")))

    for d in KNOWN_FFMPEG_DIRS:
        candidates.append((d / "ffmpeg.exe", d / "ffprobe.exe"))

    for ff, fp in candidates:
        if ff.is_file() and fp.is_file():
            return str(ff), str(fp)
    return None, None


def probe_duration(video_path: Path, ffprobe: str) -> float:
    """Return video duration in seconds via ffprobe."""
    cmd = [
        ffprobe, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(video_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=False)
    out = (res.stdout or "").strip()
    if res.returncode != 0 or not DURATION_RE.fullmatch(out):
        raise ValueError("Не удалось определить длительность MP4 через ffprobe.")
    dur = float(out)
    if dur <= 0:
        raise ValueError("Длительность видео должна быть больше 0 с.")
    return dur


def format_mmss(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    return f"{total // 60:02d}:{total % 60:02d}"


def frame_timestamps(duration: float, count: int) -> list[float]:
    """Spread frame timestamps across [10%, 88%] to skip black intros/outros."""
    count = max(1, min(MAX_FRAME_COUNT, int(count)))
    if duration < 1.2 or count == 1:
        return [round(max(0.0, duration * 0.5), 2)]
    start = duration * 0.10
    end = duration * 0.88
    step = (end - start) / (count - 1)
    return [round(start + step * i, 2) for i in range(count)]


def frames_dir(media_dir: Path, job_id: str) -> Path:
    return Path(media_dir) / ".frames" / job_id


def cleanup_frames(media_dir: Path, job_id: str) -> None:
    target = frames_dir(media_dir, job_id)
    if target.is_dir():
        shutil.rmtree(target, ignore_errors=True)


def extract_cover_frames(media_dir: Path, job_id: str, video_name: str,
                         count: int = DEFAULT_FRAME_COUNT, refresh: bool = False) -> dict:
    """Extract evenly spaced JPEG preview frames for a draft's MP4."""
    video_path = Path(media_dir) / video_name
    if not video_path.is_file() or video_path.stat().st_size == 0:
        raise ValueError("Файл MP4 не найден на диске.")

    ff, fp = resolve_ffmpeg_pair()
    if not ff or not fp:
        return {
            "available": False,
            "error": "FFmpeg не найден на этом компьютере. Укажите FFMPEG_BIN или загрузите обложку вручную.",
            "frames": [],
        }

    count = max(1, min(MAX_FRAME_COUNT, int(count)))
    with _EXTRACT_LOCK:
        out_dir = frames_dir(media_dir, job_id)
        marker = out_dir / ".source"
        src_sig = f"{video_name}:{video_path.stat().st_size}:{count}"

        if not refresh and marker.is_file() and marker.read_text(encoding="utf-8", errors="ignore") == src_sig:
            meta_lines = (out_dir / ".times").read_text(encoding="utf-8", errors="ignore").splitlines() if (out_dir / ".times").is_file() else []
            cached = []
            for idx, raw_t in enumerate(meta_lines):
                img = out_dir / f"frame_{idx}.jpg"
                if img.is_file() and img.stat().st_size > 0:
                    t = float(raw_t)
                    cached.append({
                        "index": idx,
                        "time_sec": t,
                        "label": format_mmss(t),
                        "url": f"/api/drafts/{job_id}/frame/{idx}?v={int(img.stat().st_mtime)}",
                    })
            if cached:
                return {"available": True, "cached": True, "frames": cached}

        duration = probe_duration(video_path, fp)
        times = frame_timestamps(duration, count)
        if out_dir.is_dir():
            shutil.rmtree(out_dir, ignore_errors=True)
        out_dir.mkdir(parents=True, exist_ok=True)

        frames = []
        saved_times = []
        for idx, t in enumerate(times):
            dst = out_dir / f"frame_{idx}.jpg"
            cmd = [
                ff, "-y", "-hide_banner", "-loglevel", "error",
                "-ss", f"{t:.2f}", "-i", str(video_path),
                "-frames:v", "1", "-vf", "scale='min(720,iw)':-2",
                "-q:v", "3", str(dst),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
            if res.returncode == 0 and dst.is_file() and dst.stat().st_size > 0:
                new_idx = len(frames)
                if idx != new_idx:
                    final_dst = out_dir / f"frame_{new_idx}.jpg"
                    dst.rename(final_dst)
                    dst = final_dst
                saved_times.append(f"{t:.2f}")
                frames.append({
                    "index": new_idx,
                    "time_sec": t,
                    "label": format_mmss(t),
                    "url": f"/api/drafts/{job_id}/frame/{new_idx}?v={int(dst.stat().st_mtime)}",
                })

        if not frames:
            raise ValueError("FFmpeg не смог извлечь кадры из MP4.")

        (out_dir / ".times").write_text("\n".join(saved_times), encoding="utf-8")
        marker.write_text(src_sig, encoding="utf-8")
        return {"available": True, "cached": False, "duration_sec": round(duration, 2), "frames": frames}


def frame_file_path(media_dir: Path, job_id: str, index: int) -> Path:
    if not (0 <= index < MAX_FRAME_COUNT):
        raise ValueError("Некорректный номер кадра.")
    path = frames_dir(media_dir, job_id) / f"frame_{index}.jpg"
    if not path.is_file() or path.stat().st_size == 0:
        raise FileNotFoundError("Кадр не найден. Сначала нажмите «Подобрать из MP4».")
    return path


def copy_frame_to_cover(media_dir: Path, job_id: str, index: int) -> str:
    """Copy a previously extracted JPEG frame into a unique cover file for this draft."""
    src = frame_file_path(media_dir, job_id, index)
    dst_name = f"{job_id}-{uuid.uuid4().hex}.jpg"
    dst = Path(media_dir) / dst_name
    shutil.copy2(src, dst)
    return dst_name
