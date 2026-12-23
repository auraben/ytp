from __future__ import annotations

import json
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.downloader import DownloadError, store
from app.library import MIME_TYPES, library
from app.youtube_api import (
    API_CATALOG,
    YOUTUBE_FORMATS,
    channel_details,
    channel_section,
    download_request_for,
    fetch_comments,
    playlist_page,
    search_page,
    search_suggestions,
    video_details,
)

router = APIRouter()


class TagsRequest(BaseModel):
    tags: list[str] = Field(default_factory=list)


class PlaybackRequest(BaseModel):
    format: str
    position: float


class YoutubeDownloadRequest(BaseModel):
    format: str = "video-best"
    force: bool = False


def _http_error(exc: DownloadError, expired_status: int = 404) -> HTTPException:
    message = str(exc)
    if "expired" in message.lower() or "not found" in message.lower():
        return HTTPException(status_code=expired_status, detail=message)
    if "too long" in message.lower() or "valid" in message.lower() or "unknown format" in message.lower():
        return HTTPException(status_code=400, detail=message)
    return HTTPException(status_code=502, detail=message)


@router.get("/api")
@router.get("/api/youtube")
def list_apis() -> dict[str, Any]:
    youtube = [item for item in API_CATALOG if item["path"].startswith("/api/youtube") or item["path"] in {"/api/search", "/api/info", "/api/download", "/api/jobs/{job_id}", "/api/jobs/{job_id}/file"}]
    return {
        "name": "yt-down-py",
        "auth": {"header": "Authorization: Bearer or X-Api-Key", "health": "GET /api/health is public"},
        "endpoints": API_CATALOG,
        "youtube": youtube,
    }


@router.get("/api/youtube/search")
def youtube_search(
    q: str = Query("", max_length=200),
    cursor: str | None = None,
    type: str = Query("all"),
    duration: str = Query("all"),
    uploadDate: str = Query("all"),
    limit: int = Query(20, ge=1, le=50),
) -> dict[str, Any]:
    try:
        page = search_page(
            q,
            cursor=cursor,
            content_type=type,
            duration=duration,
            upload_date=uploadDate,
            limit=limit,
        )
    except DownloadError as exc:
        raise _http_error(exc) from exc
    return {"cursor": page["cursor"], "estimated": page["estimated"], "items": page["items"]}


@router.get("/api/youtube/suggestions")
def youtube_suggestions(q: str = Query("", max_length=100)) -> dict[str, Any]:
    try:
        return {"suggestions": search_suggestions(q)}
    except DownloadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/youtube/videos/{video_id}")
def youtube_video(video_id: str) -> dict[str, Any]:
    try:
        return video_details(video_id)
    except DownloadError as exc:
        raise _http_error(exc, expired_status=502) from exc


@router.get("/api/youtube/videos/{video_id}/comments")
def youtube_comments(video_id: str, cursor: str | None = None) -> dict[str, Any]:
    try:
        return fetch_comments(video_id, cursor=cursor)
    except DownloadError as exc:
        raise _http_error(exc) from exc


@router.get("/api/youtube/videos/{video_id}/post")
def youtube_post(video_id: str) -> dict[str, Any]:
    return {"post": library.post_for_video(video_id), "downloads": library.downloads_for_video(video_id)}


@router.patch("/api/youtube/videos/{video_id}/tags")
def youtube_tags(video_id: str, payload: TagsRequest) -> dict[str, Any]:
    tags = library.update_tags(video_id, payload.tags)
    return {"ok": True, "tags": tags}


@router.patch("/api/youtube/videos/{video_id}/playback")
def youtube_playback(video_id: str, payload: PlaybackRequest) -> dict[str, Any]:
    if payload.format not in YOUTUBE_FORMATS and not payload.format.startswith(("video-", "audio-", "format-")):
        raise HTTPException(status_code=400, detail="Valid format is required.")
    updated = library.update_playback(video_id, payload.format, payload.position)
    if not updated:
        raise HTTPException(status_code=404, detail="Download not found.")
    return {
        "ok": True,
        "format": payload.format,
        "playback_position": updated.get("playback_position") or 0,
        "updated_on": updated.get("playback_updated_on"),
    }


@router.delete("/api/youtube/videos/{video_id}/downloads/{fmt}")
def youtube_delete_format(video_id: str, fmt: str) -> dict[str, Any]:
    removed = library.delete_format(video_id, fmt)
    if not removed:
        raise HTTPException(status_code=404, detail="Download not found.")
    return {"ok": True, "removed": removed}


@router.get("/api/youtube/downloads")
def youtube_downloads(page: int = Query(1, ge=1), limit: int = Query(20, ge=1, le=100)) -> dict[str, Any]:
    return library.list_groups(page=page, limit=limit)


@router.get("/api/youtube/downloaded-ids")
def youtube_downloaded_ids() -> dict[str, Any]:
    return {"ids": library.downloaded_ids()}


@router.get("/api/youtube/file/{entry_id}/download")
def youtube_file(entry_id: str) -> FileResponse:
    path = library.file_path(entry_id)
    entry = library.get(entry_id)
    if path is None and entry is None:
        try:
            path = store.file_path(entry_id)
            status = store.get(entry_id)
            filename = status.filename or path.name
        except DownloadError as exc:
            raise HTTPException(status_code=404, detail="Download not found.") from exc
    elif path is None:
        raise HTTPException(status_code=404, detail="File not found.")
    else:
        filename = (entry or {}).get("filename") or path.name
    return FileResponse(
        path,
        filename=filename,
        media_type=MIME_TYPES.get(path.suffix.lower(), "application/octet-stream"),
    )


@router.post("/api/youtube/videos/{video_id}/download")
def youtube_download(video_id: str, payload: YoutubeDownloadRequest):
    fmt = payload.format or "video-best"
    if fmt not in YOUTUBE_FORMATS:
        raise HTTPException(
            status_code=400,
            detail=f'Unknown format "{fmt}". Valid: {", ".join(sorted(YOUTUBE_FORMATS))}',
        )
    existing = library.find(video_id, fmt)
    if existing and library.file_exists(existing) and not payload.force:
        return JSONResponse({"post": library.post_for_video(video_id), "format": fmt, "skipped": True})
    if existing and payload.force:
        library.delete_format(video_id, fmt)
    try:
        request = download_request_for(video_id, fmt)
        job = store.create(request, library_format=fmt)
    except DownloadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    def events():
        yield json.dumps(
            {
                "type": "progress",
                "format": fmt,
                "percent": 0,
                "message": f"Starting {fmt} download…",
                "job_id": job.job_id,
            }
        ) + "\n"
        while True:
            try:
                status = store.get(job.job_id)
            except DownloadError as exc:
                yield json.dumps({"type": "error", "format": fmt, "error": str(exc), "job_id": job.job_id}) + "\n"
                return
            if status.status == "error":
                yield json.dumps(
                    {"type": "error", "format": fmt, "error": status.error or "YouTube download failed.", "job_id": job.job_id}
                ) + "\n"
                return
            if status.status == "finished":
                yield json.dumps(
                    {
                        "type": "complete",
                        "format": fmt,
                        "percent": 100,
                        "job_id": job.job_id,
                        "post": library.post_for_video(video_id),
                    }
                ) + "\n"
                return
            yield json.dumps(
                {
                    "type": "progress",
                    "format": fmt,
                    "percent": status.progress,
                    "message": status.status,
                    "job_id": job.job_id,
                }
            ) + "\n"
            time.sleep(0.4)

    return StreamingResponse(events(), media_type="application/x-ndjson")


@router.get("/api/youtube/playlists/{playlist_id}")
def youtube_playlist(playlist_id: str, cursor: str | None = None) -> dict[str, Any]:
    try:
        return playlist_page(playlist_id, cursor=cursor)
    except DownloadError as exc:
        raise _http_error(exc) from exc


@router.get("/api/youtube/channels/{channel_id}")
def youtube_channel(channel_id: str) -> dict[str, Any]:
    try:
        return channel_details(channel_id)
    except DownloadError as exc:
        raise _http_error(exc, expired_status=502) from exc


@router.get("/api/youtube/channels/{channel_id}/sections/{section}")
def youtube_channel_section(
    channel_id: str,
    section: str,
    cursor: str | None = None,
    sort: str = Query("latest"),
) -> dict[str, Any]:
    try:
        return channel_section(channel_id, section, cursor=cursor, sort=sort)
    except DownloadError as exc:
        if "not found" in str(exc).lower():
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raise _http_error(exc) from exc
