"""Fetch a stream URL with yt-dlp and cut a segment with ffmpeg."""

import os
import re
import subprocess
import uuid
from pathlib import Path

import yt_dlp

CLIP_DIR = Path(os.getenv("CLIP_DIR", "/tmp/clips"))
CLIP_DIR.mkdir(parents=True, exist_ok=True)

MAX_HEIGHT = int(os.getenv("MAX_HEIGHT", "480"))
MAX_DURATION = int(os.getenv("MAX_DURATION", "600"))
MIN_DURATION = 2

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

BASE_OPTS = {
    "quiet": True,
    "no_warnings": True,
    "noplaylist": True,
    "socket_timeout": 40,
    "retries": 3,
    "http_headers": {"User-Agent": UA},
}

COOKIE_FILE = Path("/tmp/cookies.txt")


class ClipError(Exception):
    pass


def _opts():
    opts = dict(BASE_OPTS)
    if COOKIE_FILE.exists() and COOKIE_FILE.stat().st_size > 0:
        opts["cookiefile"] = str(COOKIE_FILE)
    return opts


def _extract(url):
    """Return info dict; retry without impersonation if unsupported."""
    try:
        with yt_dlp.YoutubeDL({**_opts(), "impersonate": "chrome"}) as ydl:
            return ydl.extract_info(url, download=False)
    except Exception:
        with yt_dlp.YoutubeDL(_opts()) as ydl:
            return ydl.extract_info(url, download=False)


def _pick_source(info):
    """Prefer a progressive mp4, fall back to the best HLS manifest."""
    formats = [f for f in (info.get("formats") or []) if f.get("url")]
    if not formats:
        raise ClipError("এই লিংক থেকে কোনো স্ট্রিম পাওয়া যায়নি।")

    progressive = [
        f
        for f in formats
        if f.get("vcodec") not in (None, "none")
        and f.get("acodec") not in (None, "none")
        and (f.get("height") or 0) <= MAX_HEIGHT
        and str(f.get("protocol", "")).startswith("http")
    ]
    if progressive:
        best = max(progressive, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
        return best["url"], (best.get("height") or 0)

    hls = [f for f in formats if "m3u8" in str(f.get("protocol", ""))]
    if hls:
        best = max(hls, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
        return best["url"], (best.get("height") or 0)

    video = [f for f in formats if f.get("vcodec") not in (None, "none")]
    if video:
        best = max(video, key=lambda f: (f.get("height") or 0, f.get("tbr") or 0))
        return best["url"], (best.get("height") or 0)

    raise ClipError("চলার মতো ফরম্যাট পাওয়া যায়নি।")


def meta(url):
    info = _extract(url)
    return {
        "title": (info.get("title") or "শিরোনাম নেই")[:160],
        "duration": int(info.get("duration") or 0),
        "thumb": info.get("thumbnail") or "",
        "uploader": (info.get("uploader") or "")[:80],
    }


def _run_ffmpeg(args, duration, on_progress):
    proc = subprocess.Popen(
        args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    for line in proc.stdout:
        match = re.match(r"out_time_ms=(\d+)", line.strip())
        if match and duration > 0:
            done = int(match.group(1)) / 1_000_000
            on_progress(min(97, 25 + int(done / duration * 70)))
    _, err = proc.communicate()
    if proc.returncode != 0:
        raise ClipError((err or "ffmpeg ব্যর্থ").strip().splitlines()[-1][:200])


def create_clip(url, start, end, on_progress=lambda p: None):
    start, end = float(start), float(end)
    if start < 0:
        raise ClipError("শুরু সময় ঋণাত্মক হতে পারে না।")
    if end - start < MIN_DURATION:
        raise ClipError("ক্লিপ কমপক্ষে %d সেকেন্ড হতে হবে।" % MIN_DURATION)
    if end - start > MAX_DURATION:
        raise ClipError("সর্বোচ্চ %d সেকেন্ডের ক্লিপ বানানো যাবে।" % MAX_DURATION)

    on_progress(8)
    info = _extract(url)
    total = int(info.get("duration") or 0)
    if total and start >= total:
        raise ClipError("ভিডিওটি মাত্র %d সেকেন্ডের।" % total)
    if total:
        end = min(end, total)

    on_progress(20)
    source, _height = _pick_source(info)
    duration = end - start

    clip_id = uuid.uuid4().hex[:12]
    target = CLIP_DIR / ("%s.mp4" % clip_id)
    base = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostats",
            "-progress", "pipe:1", "-ss", "%.2f" % start, "-to", "%.2f" % end,
            "-i", source, "-y"]

    try:
        _run_ffmpeg(base + ["-c", "copy", "-movflags", "+faststart", str(target)],
                    duration, on_progress)
    except ClipError:
        on_progress(25)
        _run_ffmpeg(
            base + [
                "-vf", "scale=-2:'min(ih,%d)'" % MAX_HEIGHT,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "27",
                "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
                str(target),
            ],
            duration, on_progress,
        )

    if not target.exists() or target.stat().st_size < 1024:
        raise ClipError("ফাইল তৈরি হয়নি।")

    on_progress(100)
    return {"id": clip_id, "file": str(target), "size": target.stat().st_size,
            "start": start, "end": end, "title": (info.get("title") or "")[:120]}


def cleanup(max_age_seconds=3600):
    import time

    now = time.time()
    for path in CLIP_DIR.glob("*.mp4"):
        try:
            if now - path.stat().st_mtime > max_age_seconds:
                path.unlink()
        except OSError:
            pass
