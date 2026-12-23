from typing import Literal

from pydantic import BaseModel, Field


class SearchResult(BaseModel):
    id: str
    title: str
    url: str
    thumbnail: str | None = None
    duration: int | None = None
    duration_string: str | None = None
    uploader: str | None = None
    view_count: int | None = None


class SearchResponse(BaseModel):
    query: str
    results: list[SearchResult]
    items: list[dict] = Field(default_factory=list)
    cursor: str | None = None
    estimated: int = 0


class LookupRequest(BaseModel):
    url: str = Field(..., min_length=1, description="YouTube URL or 11-character video ID")


class DownloadRequest(BaseModel):
    url: str = Field(..., min_length=1, description="YouTube URL or 11-character video ID")
    mode: Literal["best", "format", "audio"] = "best"
    format_id: str | None = Field(
        default=None,
        description="yt-dlp format id when mode is 'format'",
    )
    audio_format: Literal["mp3", "m4a", "opus", "wav", "best"] = "mp3"
    audio_quality: str = Field(default="192", description="Audio bitrate in kbps for lossy formats")


class VideoFormat(BaseModel):
    format_id: str
    ext: str
    resolution: str
    height: int | None = None
    fps: float | None = None
    vcodec: str | None = None
    acodec: str | None = None
    filesize: int | None = None
    tbr: float | None = None
    note: str | None = None
    has_audio: bool = False


class AudioFormat(BaseModel):
    format_id: str
    ext: str
    abr: float | None = None
    acodec: str | None = None
    filesize: int | None = None
    note: str | None = None


class VideoInfo(BaseModel):
    id: str
    title: str
    url: str
    thumbnail: str | None = None
    duration: int | None = None
    duration_string: str | None = None
    uploader: str | None = None
    view_count: int | None = None
    description: str | None = None
    video_formats: list[VideoFormat]
    audio_formats: list[AudioFormat]


class JobStatus(BaseModel):
    job_id: str
    status: Literal["queued", "downloading", "processing", "finished", "error"]
    progress: float = 0.0
    speed: str | None = None
    eta: int | None = None
    filename: str | None = None
    filesize: int | None = None
    error: str | None = None
    title: str | None = None
    mode: str | None = None
