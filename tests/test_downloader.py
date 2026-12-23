import pytest

from app.downloader import (
    BEST_VIDEO_FORMAT,
    CONCURRENT_FRAGMENTS,
    DownloadError,
    JobStore,
    _pick_audio_formats,
    _pick_video_formats,
    base_ydl_opts,
    normalize_youtube_input,
)
from app.models import DownloadRequest


@pytest.mark.parametrize(
    ("value", "video_id"),
    [
        ("dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://youtu.be/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("youtube.com/embed/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PLtest", "dQw4w9WgXcQ"),
        ("  jNQXAC9IVRw  ", "jNQXAC9IVRw"),
    ],
)
def test_normalize_youtube_input_accepts_url_or_video_id(value: str, video_id: str) -> None:
    url, parsed_id = normalize_youtube_input(value)
    assert parsed_id == video_id
    assert url == f"https://www.youtube.com/watch?v={video_id}"


@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        "not-an-id",
        "https://example.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/watch?v=short",
        "https://www.youtube.com/playlist?list=PLtest",
    ],
)
def test_normalize_youtube_input_rejects_invalid_values(value: str) -> None:
    with pytest.raises(DownloadError):
        normalize_youtube_input(value)


def test_pick_video_formats_keeps_highest_bitrate_per_resolution() -> None:
    formats = [
        {"format_id": "18", "ext": "mp4", "height": 360, "fps": 30, "vcodec": "avc1", "acodec": "mp4a", "tbr": 500},
        {"format_id": "134", "ext": "mp4", "height": 360, "fps": 30, "vcodec": "avc1", "acodec": "none", "tbr": 400},
        {"format_id": "230", "ext": "mp4", "height": 240, "fps": 15, "vcodec": "avc1", "acodec": "none", "tbr": 200},
        {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a", "abr": 128},
        {"format_id": "sb0", "ext": "mhtml", "vcodec": "none", "acodec": "none"},
    ]

    picked = _pick_video_formats(formats)

    assert [item.format_id for item in picked] == ["18", "230"]
    assert picked[0].resolution == "360p"
    assert picked[0].has_audio is True
    assert picked[1].has_audio is False


def test_pick_audio_formats_keeps_audio_only_streams() -> None:
    formats = [
        {"format_id": "18", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a", "abr": 96},
        {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a", "abr": 128, "filesize": 1000},
        {"format_id": "251", "ext": "webm", "vcodec": "none", "acodec": "opus", "abr": 160},
        {"format_id": "250", "ext": "webm", "vcodec": "none", "acodec": "opus", "abr": 70},
    ]

    picked = _pick_audio_formats(formats)

    assert [item.format_id for item in picked] == ["251", "140", "250"]
    assert picked[1].filesize == 1000


def test_best_video_stays_at_1080p_and_downloads_fragments_together() -> None:
    opts = base_ydl_opts()
    assert opts["concurrent_fragment_downloads"] == CONCURRENT_FRAGMENTS
    assert "height<=1080" in BEST_VIDEO_FORMAT


def test_download_requires_format_id_for_specific_version() -> None:
    store = JobStore()
    request = DownloadRequest(url="dQw4w9WgXcQ", mode="format")

    with pytest.raises(DownloadError, match="format_id is required"):
        store.create(request)
