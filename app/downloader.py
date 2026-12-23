from __future__ import annotations

import os
import platform
import re
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import yt_dlp

from app.library import MIME_TYPES, library, library_format_for, stale_partial
from app.models import AudioFormat, DownloadRequest, JobStatus, SearchResult, VideoFormat, VideoInfo

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DOWNLOAD_DIR = PROJECT_ROOT / "downloads"
VENDOR_FFMPEG_DIR = PROJECT_ROOT / "vendor" / "ffmpeg"


def vendored_ffmpeg_dir() -> Path | None:
    """Return the project-local ffmpeg folder for this platform, if it is bundled."""
    machine = platform.machine().lower()
    if machine in {"x86_64", "amd64"}:
        arch = "x86_64"
    elif machine in {"aarch64", "arm64"}:
        arch = "arm64"
    else:
        arch = machine
    candidate = VENDOR_FFMPEG_DIR / f"{platform.system().lower()}-{arch}"
    ffmpeg = candidate / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if ffmpeg.is_file() and os.access(ffmpeg, os.X_OK):
        return candidate
    return None


FFMPEG_DIR = vendored_ffmpeg_dir()
if FFMPEG_DIR is not None:
    os.environ["PATH"] = str(FFMPEG_DIR) + os.pathsep + os.environ.get("PATH", "")
JOB_TTL_SECONDS = 60 * 60
MAX_WORKERS = 2
# YouTube DASH is many fragments. Downloading them together is much faster than one at a time.
CONCURRENT_FRAGMENTS = 16
# 4K is several times larger than 1080p. The main button stays at 1080p; higher versions stay in the list.
BEST_VIDEO_FORMAT = "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best"


def base_ydl_opts() -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "concurrent_fragment_downloads": CONCURRENT_FRAGMENTS,
        "retries": 10,
        "fragment_retries": 10,
        "buffersize": 16 * 1024 * 1024,
    }
    if FFMPEG_DIR is not None:
        opts["ffmpeg_location"] = str(FFMPEG_DIR)
    return opts


class DownloadError(Exception):
    pass


def normalize_youtube_input(value: str) -> tuple[str, str]:
    """Return (canonical watch URL, video id) from a URL or bare video ID."""
    raw = (value or "").strip()
    if not raw:
        raise DownloadError("Provide a YouTube URL or video ID.")

    if VIDEO_ID_RE.fullmatch(raw):
        return f"https://www.youtube.com/watch?v={raw}", raw

    candidate = raw if "://" in raw else f"https://{raw}"
    parsed = urlparse(candidate)
    host = (parsed.hostname or "").lower()
    if host not in YOUTUBE_HOSTS:
        raise DownloadError("Only YouTube URLs and video IDs are supported.")

    video_id = ""
    if host in {"youtu.be", "www.youtu.be"}:
        video_id = parsed.path.strip("/").split("/")[0]
    else:
        query_id = parse_qs(parsed.query).get("v", [""])[0]
        if query_id:
            video_id = query_id
        else:
            parts = [part for part in parsed.path.split("/") if part]
            if len(parts) >= 2 and parts[0] in {"embed", "shorts", "live", "v"}:
                video_id = parts[1]

    if not VIDEO_ID_RE.fullmatch(video_id):
        raise DownloadError("Could not find a valid YouTube video ID.")

    return f"https://www.youtube.com/watch?v={video_id}", video_id


def _filesize(fmt: dict[str, Any]) -> int | None:
    size = fmt.get("filesize") or fmt.get("filesize_approx")
    return int(size) if size else None


def _is_video_format(fmt: dict[str, Any]) -> bool:
    vcodec = fmt.get("vcodec")
    return bool(vcodec and vcodec != "none")


def _is_audio_only(fmt: dict[str, Any]) -> bool:
    vcodec = fmt.get("vcodec")
    acodec = fmt.get("acodec")
    return (not vcodec or vcodec == "none") and bool(acodec and acodec != "none")


def _resolution_label(fmt: dict[str, Any]) -> str:
    height = fmt.get("height")
    fps = fmt.get("fps")
    if height:
        label = f"{height}p"
        if fps and fps >= 50:
            label += str(int(fps))
        return label
    return fmt.get("format_note") or fmt.get("resolution") or "unknown"


def _pick_video_formats(formats: list[dict[str, Any]]) -> list[VideoFormat]:
    chosen: dict[tuple[Any, ...], dict[str, Any]] = {}
    for fmt in formats:
        if not _is_video_format(fmt):
            continue
        if fmt.get("ext") in {"mhtml", "none"}:
            continue
        key = (
            fmt.get("height") or 0,
            int(fmt.get("fps") or 0),
            fmt.get("ext") or "",
        )
        current = chosen.get(key)
        if current is None or (fmt.get("tbr") or 0) > (current.get("tbr") or 0):
            chosen[key] = fmt

    items = []
    for fmt in chosen.values():
        acodec = fmt.get("acodec")
        items.append(
            VideoFormat(
                format_id=str(fmt.get("format_id")),
                ext=fmt.get("ext") or "mp4",
                resolution=_resolution_label(fmt),
                height=fmt.get("height"),
                fps=fmt.get("fps"),
                vcodec=fmt.get("vcodec"),
                acodec=acodec,
                filesize=_filesize(fmt),
                tbr=fmt.get("tbr"),
                note=fmt.get("format_note"),
                has_audio=bool(acodec and acodec != "none"),
            )
        )
    items.sort(key=lambda item: (item.height or 0, item.fps or 0, item.tbr or 0), reverse=True)
    return items


def _pick_audio_formats(formats: list[dict[str, Any]]) -> list[AudioFormat]:
    chosen: dict[tuple[Any, ...], dict[str, Any]] = {}
    for fmt in formats:
        if not _is_audio_only(fmt):
            continue
        key = (fmt.get("ext") or "", round(fmt.get("abr") or 0))
        current = chosen.get(key)
        if current is None or (fmt.get("abr") or 0) > (current.get("abr") or 0):
            chosen[key] = fmt

    items = [
        AudioFormat(
            format_id=str(fmt.get("format_id")),
            ext=fmt.get("ext") or "m4a",
            abr=fmt.get("abr"),
            acodec=fmt.get("acodec"),
            filesize=_filesize(fmt),
            note=fmt.get("format_note"),
        )
        for fmt in chosen.values()
    ]
    items.sort(key=lambda item: item.abr or 0, reverse=True)
    return items


def _duration_string(seconds: int | None) -> str | None:
    if seconds is None:
        return None
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def search_videos(query: str, limit: int = 8) -> list[SearchResult]:
    text = (query or "").strip()
    if not text:
        raise DownloadError("Enter a search query.")
    if len(text) > 200:
        raise DownloadError("Search query is too long.")
    count = min(max(int(limit), 1), 20)
    opts = {**base_ydl_opts(), "extract_flat": "in_playlist", "skip_download": True}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(f"ytsearch{count}:{text}", download=False)
    except yt_dlp.utils.DownloadError as exc:
        raise DownloadError(str(exc)) from exc

    results: list[SearchResult] = []
    for entry in (info or {}).get("entries") or []:
        if not entry:
            continue
        video_id = str(entry.get("id") or "")
        if not VIDEO_ID_RE.fullmatch(video_id):
            continue
        duration = entry.get("duration")
        duration_int = int(duration) if duration else None
        results.append(
            SearchResult(
                id=video_id,
                title=entry.get("title") or "Untitled",
                url=entry.get("url") or entry.get("webpage_url") or f"https://www.youtube.com/watch?v={video_id}",
                thumbnail=f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
                duration=duration_int,
                duration_string=entry.get("duration_string") or _duration_string(duration_int),
                uploader=entry.get("uploader") or entry.get("channel") or entry.get("playlist_uploader"),
                view_count=entry.get("view_count"),
            )
        )
    return results


def fetch_video_info(value: str) -> VideoInfo:
    url, video_id = normalize_youtube_input(value)
    opts = {**base_ydl_opts(), "skip_download": True}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as exc:
        raise DownloadError(str(exc)) from exc

    if not info:
        raise DownloadError("No video information was returned.")
    if info.get("_type") == "playlist":
        entries = info.get("entries") or []
        info = next((entry for entry in entries if entry), None)
        if not info:
            raise DownloadError("Playlists are not supported. Paste a single video URL or ID.")

    formats = info.get("formats") or []
    duration = info.get("duration")
    return VideoInfo(
        id=info.get("id") or video_id,
        title=info.get("title") or "Untitled",
        url=url,
        thumbnail=info.get("thumbnail"),
        duration=int(duration) if duration else None,
        duration_string=info.get("duration_string"),
        uploader=info.get("uploader") or info.get("channel"),
        view_count=info.get("view_count"),
        description=(info.get("description") or "")[:400] or None,
        video_formats=_pick_video_formats(formats),
        audio_formats=_pick_audio_formats(formats),
    )


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^\w\s.-]", "", name, flags=re.UNICODE).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return (cleaned or "download")[:120]


class JobStore:
    def __init__(self) -> None:
        DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=MAX_WORKERS)

    def create(self, request: DownloadRequest, library_format: str | None = None) -> JobStatus:
        url, video_id = normalize_youtube_input(request.url)
        if request.mode == "format" and not request.format_id:
            raise DownloadError("format_id is required when mode is 'format'.")

        self._cleanup()
        job_id = uuid.uuid4().hex
        job = {
            "job_id": job_id,
            "status": "queued",
            "progress": 0.0,
            "speed": None,
            "eta": None,
            "filename": None,
            "filepath": None,
            "filesize": None,
            "error": None,
            "title": None,
            "mode": request.mode,
            "created_at": time.time(),
            "url": url,
            "video_id": video_id,
            "library_format": library_format
            or library_format_for(request.mode, request.audio_format, request.format_id),
            "duration_seconds": None,
            "thumbnail": None,
            "channel": None,
        }
        with self._lock:
            self._jobs[job_id] = job
        self._executor.submit(self._run, job_id, request, url)
        return self.get(job_id)

    def get(self, job_id: str) -> JobStatus:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                raise DownloadError("Job not found.")
            return JobStatus(
                job_id=job["job_id"],
                status=job["status"],
                progress=job["progress"],
                speed=job["speed"],
                eta=job["eta"],
                filename=job["filename"],
                filesize=job["filesize"],
                error=job["error"],
                title=job["title"],
                mode=job["mode"],
            )

    def file_path(self, job_id: str) -> Path:
        with self._lock:
            job = self._jobs.get(job_id)
            path = Path(job["filepath"]) if job and job.get("filepath") else None
            finished = bool(job and job["status"] == "finished" and job.get("filepath"))
        if not finished:
            saved = library.file_path(job_id)
            if saved:
                return saved
            if not job:
                raise DownloadError("Job not found.")
            raise DownloadError("File is not ready.")
        resolved = path.resolve()
        download_root = DOWNLOAD_DIR.resolve()
        if not resolved.is_file() or download_root not in resolved.parents:
            saved = library.file_path(job_id)
            if saved:
                return saved
            raise DownloadError("Downloaded file is missing.")
        return path

    def _update(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job:
                job.update(fields)

    def _cleanup(self) -> None:
        cutoff = time.time() - JOB_TTL_SECONDS
        stale: list[str] = []
        with self._lock:
            for job_id, job in self._jobs.items():
                if job["created_at"] < cutoff:
                    stale.append(job_id)
            for job_id in stale:
                self._jobs.pop(job_id)
        # Finished media stays in the download library. Only drop incomplete leftovers.
        for leftover in DOWNLOAD_DIR.glob("*"):
            if stale_partial(leftover, cutoff):
                leftover.unlink(missing_ok=True)

    def _run(self, job_id: str, request: DownloadRequest, url: str) -> None:
        self._update(job_id, status="downloading")
        outtmpl = str(DOWNLOAD_DIR / f"{job_id}.%(ext)s")

        def hook(data: dict[str, Any]) -> None:
            status = data.get("status")
            if status == "downloading":
                total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
                downloaded = data.get("downloaded_bytes") or 0
                progress = (downloaded / total * 100) if total else 0.0
                speed = data.get("_speed_str")
                eta = data.get("eta")
                self._update(
                    job_id,
                    status="downloading",
                    progress=round(min(progress, 99.0), 1),
                    speed=speed.strip() if isinstance(speed, str) else None,
                    eta=int(eta) if eta is not None else None,
                )
            elif status == "finished":
                self._update(job_id, status="processing", progress=99.0, speed=None, eta=None)

        opts: dict[str, Any] = {
            **base_ydl_opts(),
            "outtmpl": outtmpl,
            "progress_hooks": [hook],
            "noprogress": True,
            "restrictfilenames": False,
        }

        if request.mode == "audio":
            opts["format"] = "bestaudio/best"
            if request.audio_format != "best":
                opts["postprocessors"] = [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": request.audio_format,
                        "preferredquality": request.audio_quality,
                    }
                ]
        elif request.mode == "format":
            format_id = request.format_id or ""
            opts["format"] = f"{format_id}+bestaudio/{format_id}/best"
            opts["merge_output_format"] = "mp4"
        else:
            opts["format"] = BEST_VIDEO_FORMAT
            opts["merge_output_format"] = "mp4"

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
            title = (info or {}).get("title") or "download"
            filepath = self._resolve_output(job_id)
            ext = filepath.suffix.lstrip(".") or "bin"
            filename = f"{_safe_filename(title)}.{ext}"
            duration = (info or {}).get("duration")
            thumbnail = (info or {}).get("thumbnail")
            channel = (info or {}).get("channel") or (info or {}).get("uploader")
            filesize = filepath.stat().st_size
            self._update(
                job_id,
                status="finished",
                progress=100.0,
                title=title,
                filename=filename,
                filepath=str(filepath),
                filesize=filesize,
                speed=None,
                eta=None,
                duration_seconds=int(duration) if duration else None,
                thumbnail=thumbnail,
                channel=channel,
            )
            with self._lock:
                job = dict(self._jobs.get(job_id) or {})
            library.record(
                {
                    "id": job_id,
                    "video_id": job.get("video_id"),
                    "title": title,
                    "format": job.get("library_format") or "video-best",
                    "filename": filename,
                    "filepath": str(filepath),
                    "filesize": filesize,
                    "mime_type": MIME_TYPES.get(filepath.suffix.lower()),
                    "duration_seconds": int(duration) if duration else 0,
                    "thumbnail": thumbnail,
                    "channel": channel,
                }
            )
        except Exception as exc:  # noqa: BLE001 - surface yt-dlp/ffmpeg failures to the client
            self._update(job_id, status="error", error=str(exc), progress=0.0)

    def _resolve_output(self, job_id: str) -> Path:
        matches = sorted(DOWNLOAD_DIR.glob(f"{job_id}.*"), key=lambda path: path.stat().st_mtime, reverse=True)
        files = [path for path in matches if path.is_file() and path.suffix not in {".part", ".ytdl"}]
        if not files:
            raise DownloadError("Download finished but no output file was found.")
        preferred = [path for path in files if path.suffix.lower() in {".mp4", ".mp3", ".m4a", ".opus", ".wav", ".webm", ".mkv"}]
        chosen = preferred[0] if preferred else files[0]
        for extra in files:
            if extra != chosen:
                extra.unlink(missing_ok=True)
        return chosen


store = JobStore()


def ffmpeg_available() -> bool:
    if FFMPEG_DIR is not None:
        return True
    return shutil.which("ffmpeg") is not None
