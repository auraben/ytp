from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.security import APIKeyHeader
from fastapi.staticfiles import StaticFiles

from app.auth import SECRET_KEY, UI_COOKIE, UI_SESSION, require_access
from app.downloader import DownloadError, fetch_video_info, ffmpeg_available, search_videos, store
from app.models import DownloadRequest, JobStatus, LookupRequest, SearchResponse, VideoInfo
from app.youtube_api import item_from_search_result
from app.youtube_routes import router as youtube_router

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"

api_key_header = APIKeyHeader(name="X-Api-Key", auto_error=False)

app = FastAPI(
    title="YouTube Downloader",
    description=(
        "Search, list, look up, and download YouTube videos and audio. "
        "Catalog routes live under /api/youtube. "
        "Other applications send the secret key as Authorization: Bearer or X-Api-Key."
    ),
    version="1.0.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

protected = APIRouter(dependencies=[Depends(require_access)])


@app.get("/api/health")
def health() -> dict[str, str | bool]:
    return {"status": "ok", "ffmpeg": ffmpeg_available(), "auth": bool(SECRET_KEY)}


@protected.get("/api/search", response_model=SearchResponse)
def search(
    q: str = Query(..., min_length=1, max_length=200),
    limit: int = Query(8, ge=1, le=20),
    _api_key: str | None = Depends(api_key_header),
) -> SearchResponse:
    try:
        results = search_videos(q, limit)
        items = [item_from_search_result(result) for result in results]
        return SearchResponse(
            query=q.strip(),
            results=results,
            items=items,
            cursor=None,
            estimated=len(items),
        )
    except DownloadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@protected.post("/api/info", response_model=VideoInfo)
def video_info(
    payload: LookupRequest,
    _api_key: str | None = Depends(api_key_header),
) -> VideoInfo:
    try:
        return fetch_video_info(payload.url)
    except DownloadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@protected.post("/api/download", response_model=JobStatus)
def start_download(
    payload: DownloadRequest,
    _api_key: str | None = Depends(api_key_header),
) -> JobStatus:
    try:
        return store.create(payload)
    except DownloadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@protected.get("/api/jobs/{job_id}", response_model=JobStatus)
def job_status(job_id: str) -> JobStatus:
    try:
        return store.get(job_id)
    except DownloadError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@protected.get("/api/jobs/{job_id}/file")
def job_file(job_id: str) -> FileResponse:
    try:
        path = store.file_path(job_id)
        status = store.get(job_id)
    except DownloadError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    media_types = {
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".mkv": "video/x-matroska",
        ".mp3": "audio/mpeg",
        ".m4a": "audio/mp4",
        ".opus": "audio/ogg",
        ".wav": "audio/wav",
    }
    return FileResponse(
        path,
        filename=status.filename or path.name,
        media_type=media_types.get(path.suffix.lower(), "application/octet-stream"),
    )


protected.include_router(youtube_router)
app.include_router(protected)


def _page(name: str) -> FileResponse:
    response = FileResponse(STATIC_DIR / name)
    response.set_cookie(
        key=UI_COOKIE,
        value=UI_SESSION,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return response


@app.get("/")
def index() -> FileResponse:
    return _page("index.html")


@app.get("/search")
def search_page() -> FileResponse:
    return _page("search.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
