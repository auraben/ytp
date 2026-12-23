from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DOWNLOAD_DIR = Path(__file__).resolve().parent.parent / "downloads"
LIBRARY_FILE = DOWNLOAD_DIR / "library.json"

FORMAT_LABELS = {
    "video-best": "Best video",
    "video-1080p": "1080p HD",
    "video-720p": "720p HD",
    "video-480p": "480p",
    "video-360p": "360p",
    "audio-mp3": "Audio MP3",
    "audio-m4a": "Audio M4A",
    "audio-opus": "Audio Opus",
    "audio-wav": "Audio WAV",
    "audio-best": "Best audio",
}

MIME_TYPES = {
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".opus": "audio/ogg",
    ".wav": "audio/wav",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def library_format_for(mode: str, audio_format: str | None = None, format_id: str | None = None) -> str:
    if mode == "audio":
        return f"audio-{audio_format or 'mp3'}"
    if mode == "format" and format_id:
        return f"format-{format_id}"
    return "video-best"


class DownloadLibrary:
    """Durable record of finished downloads so other apps can list and fetch them."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or LIBRARY_FILE
        self._lock = threading.Lock()
        DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

    def _empty(self) -> dict[str, Any]:
        return {"entries": [], "videos": {}}

    def _read(self) -> dict[str, Any]:
        if not self.path.is_file():
            return self._empty()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return self._empty()
        if not isinstance(payload, dict):
            return self._empty()
        payload.setdefault("entries", [])
        payload.setdefault("videos", {})
        return payload

    def _write(self, payload: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def record(self, entry: dict[str, Any]) -> dict[str, Any]:
        video_id = str(entry.get("video_id") or "").strip()
        fmt = str(entry.get("format") or "video-best")
        now = _now()
        stored = {
            "id": entry["id"],
            "video_id": video_id,
            "title": entry.get("title") or video_id or "download",
            "format": fmt,
            "label": FORMAT_LABELS.get(fmt, fmt),
            "filename": entry.get("filename"),
            "filepath": entry.get("filepath"),
            "filesize": entry.get("filesize"),
            "mime_type": entry.get("mime_type") or MIME_TYPES.get(Path(str(entry.get("filepath") or "")).suffix.lower()),
            "duration_seconds": entry.get("duration_seconds") or 0,
            "thumbnail": entry.get("thumbnail") or (f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg" if video_id else None),
            "channel": entry.get("channel") or "",
            "created_at": entry.get("created_at") or now,
            "updated_at": now,
            "playback_position": 0,
            "playback_updated_on": None,
        }
        with self._lock:
            payload = self._read()
            payload["entries"] = [
                item
                for item in payload["entries"]
                if not (item.get("video_id") == video_id and item.get("format") == fmt)
            ]
            payload["entries"].append(stored)
            video = payload["videos"].setdefault(video_id, {"tags": [], "title": stored["title"]})
            video["title"] = stored["title"]
            video["thumbnail"] = stored["thumbnail"]
            video["duration_seconds"] = stored["duration_seconds"]
            video["updated_at"] = now
            self._write(payload)
        return stored

    def entries(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._read()["entries"])

    def get(self, entry_id: str) -> dict[str, Any] | None:
        with self._lock:
            for item in self._read()["entries"]:
                if item.get("id") == entry_id:
                    return dict(item)
        return None

    def find(self, video_id: str, fmt: str) -> dict[str, Any] | None:
        with self._lock:
            for item in self._read()["entries"]:
                if item.get("video_id") == video_id and item.get("format") == fmt:
                    return dict(item)
        return None

    def for_video(self, video_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._read()["entries"] if item.get("video_id") == video_id]

    def video_meta(self, video_id: str) -> dict[str, Any]:
        with self._lock:
            return dict(self._read()["videos"].get(video_id) or {"tags": []})

    def file_path(self, entry_id: str) -> Path | None:
        entry = self.get(entry_id)
        if not entry or not entry.get("filepath"):
            return None
        path = Path(str(entry["filepath"])).resolve()
        root = DOWNLOAD_DIR.resolve()
        if not path.is_file() or root not in path.parents:
            return None
        return path

    def file_exists(self, entry: dict[str, Any] | None) -> bool:
        if not entry or not entry.get("filepath"):
            return False
        path = Path(str(entry["filepath"]))
        return path.is_file()

    def downloaded_ids(self) -> list[str]:
        ids: list[str] = []
        seen: set[str] = set()
        for item in self.entries():
            video_id = str(item.get("video_id") or "")
            if video_id and video_id not in seen and self.file_exists(item):
                seen.add(video_id)
                ids.append(video_id)
        return ids

    def list_groups(self, page: int = 1, limit: int = 20) -> dict[str, Any]:
        page = max(1, page)
        limit = min(100, max(1, limit))
        groups: dict[str, dict[str, Any]] = {}
        videos = {}
        with self._lock:
            payload = self._read()
            videos = payload["videos"]
            entries = list(payload["entries"])
        for item in entries:
            video_id = str(item.get("video_id") or item.get("id"))
            group = groups.get(video_id)
            if group is None:
                meta = videos.get(video_id) or {}
                group = {
                    "id": item.get("id"),
                    "name": item.get("title") or video_id,
                    "video_id": video_id,
                    "category": video_id,
                    "tags": list(meta.get("tags") or []),
                    "created_at": item.get("created_at"),
                    "updated_at": item.get("updated_at"),
                    "thumbnail": item.get("thumbnail"),
                    "thumbnail_url": item.get("thumbnail"),
                    "duration_seconds": item.get("duration_seconds") or 0,
                    "formats": [],
                }
                groups[video_id] = group
            exists = self.file_exists(item)
            group["formats"].append(
                {
                    "id": item.get("id"),
                    "sub_type": item.get("format"),
                    "label": item.get("label") or FORMAT_LABELS.get(str(item.get("format")), item.get("format")),
                    "size": item.get("filesize"),
                    "source_url": f"/api/youtube/file/{item.get('id')}/download",
                    "stored_name": item.get("filename"),
                    "mime_type": item.get("mime_type"),
                    "file_exists": exists,
                    "file_missing": not exists,
                    "playback_position": item.get("playback_position") or 0,
                    "playback_updated_on": item.get("playback_updated_on"),
                    "created_at": item.get("created_at"),
                    "updated_at": item.get("updated_at"),
                }
            )
            if str(item.get("updated_at") or "") > str(group.get("updated_at") or ""):
                group["updated_at"] = item.get("updated_at")
                group["name"] = item.get("title") or group["name"]
                group["id"] = item.get("id")
            if str(item.get("created_at") or "") < str(group.get("created_at") or item.get("created_at") or ""):
                group["created_at"] = item.get("created_at")
        items = sorted(groups.values(), key=lambda row: str(row.get("updated_at") or ""), reverse=True)
        total = len(items)
        offset = (page - 1) * limit
        page_items = items[offset : offset + limit]
        for item in page_items:
            item["file_missing"] = any(fmt.get("file_missing") for fmt in item["formats"])
        return {"items": page_items, "total": total, "hasMore": offset + limit < total}

    def downloads_for_video(self, video_id: str) -> list[dict[str, Any]]:
        rows = []
        for item in self.for_video(video_id):
            exists = self.file_exists(item)
            rows.append(
                {
                    "id": item.get("id"),
                    "format": item.get("format"),
                    "label": item.get("label") or FORMAT_LABELS.get(str(item.get("format")), item.get("format")),
                    "source_url": f"/api/youtube/file/{item.get('id')}/download",
                    "mime_type": item.get("mime_type"),
                    "file_size": item.get("filesize"),
                    "file_exists": exists,
                    "file_missing": not exists,
                    "playback_position": item.get("playback_position") or 0,
                    "playback_updated_on": item.get("playback_updated_on"),
                    "updated_at": item.get("updated_at"),
                }
            )
        return rows

    def post_for_video(self, video_id: str) -> dict[str, Any] | None:
        rows = self.for_video(video_id)
        if not rows:
            return None
        latest = max(rows, key=lambda item: str(item.get("updated_at") or ""))
        meta = self.video_meta(video_id)
        exists = self.file_exists(latest)
        return {
            "id": latest.get("id"),
            "name": latest.get("title") or video_id,
            "video_id": video_id,
            "sub_type": latest.get("format"),
            "source_url": f"/api/youtube/file/{latest.get('id')}/download",
            "mime_type": latest.get("mime_type"),
            "size": latest.get("filesize"),
            "tags": list(meta.get("tags") or []),
            "file_exists": exists,
            "file_missing": not exists,
            "created_at": latest.get("created_at"),
            "updated_at": latest.get("updated_at"),
        }

    def update_tags(self, video_id: str, tags: list[str]) -> list[str]:
        cleaned = [str(tag).strip() for tag in tags if str(tag).strip()]
        with self._lock:
            payload = self._read()
            video = payload["videos"].setdefault(video_id, {"tags": []})
            video["tags"] = cleaned
            video["updated_at"] = _now()
            self._write(payload)
        return cleaned

    def update_playback(self, video_id: str, fmt: str, position: float) -> dict[str, Any] | None:
        now = _now()
        with self._lock:
            payload = self._read()
            updated = None
            for item in payload["entries"]:
                if item.get("video_id") == video_id and item.get("format") == fmt:
                    item["playback_position"] = position
                    item["playback_updated_on"] = now
                    item["updated_at"] = now
                    updated = dict(item)
                    break
            if updated:
                self._write(payload)
            return updated

    def delete_format(self, video_id: str, fmt: str) -> dict[str, Any] | None:
        with self._lock:
            payload = self._read()
            kept = []
            removed = None
            for item in payload["entries"]:
                if item.get("video_id") == video_id and item.get("format") == fmt:
                    removed = item
                else:
                    kept.append(item)
            if not removed:
                return None
            payload["entries"] = kept
            if not any(item.get("video_id") == video_id for item in kept):
                payload["videos"].pop(video_id, None)
            self._write(payload)
        filepath = removed.get("filepath")
        if filepath:
            Path(str(filepath)).unlink(missing_ok=True)
        return removed


library = DownloadLibrary()


def stale_partial(path: Path, cutoff: float) -> bool:
    return path.is_file() and path.suffix in {".part", ".ytdl"} and path.stat().st_mtime < cutoff


def now_ts() -> float:
    return time.time()
