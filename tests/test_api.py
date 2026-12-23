from unittest.mock import patch

from fastapi.testclient import TestClient

from app.auth import SECRET_KEY
from app.main import app
from app.models import AudioFormat, JobStatus, SearchResult, VideoFormat, VideoInfo

client = TestClient(app)
KEYS = {"X-Api-Key": SECRET_KEY}

SAMPLE_INFO = VideoInfo(
    id="dQw4w9WgXcQ",
    title="Sample Video",
    url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    thumbnail="https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
    duration=212,
    duration_string="3:32",
    uploader="Sample Channel",
    view_count=100,
    description="Sample description",
    video_formats=[
        VideoFormat(
            format_id="137",
            ext="mp4",
            resolution="1080p",
            height=1080,
            fps=30,
            vcodec="avc1",
            acodec="none",
            has_audio=False,
        )
    ],
    audio_formats=[
        AudioFormat(format_id="140", ext="m4a", abr=128, acodec="mp4a"),
    ],
)


def test_health() -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert "ffmpeg" in payload


def test_index_serves_frontend() -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "YouTube Downloader" in response.text
    assert "Search, URL, or video ID" in response.text
    assert 'id="search-results"' in response.text
    assert 'href="/search"' in response.text
    assert 'id="quick-kind"' in response.text
    assert 'id="quick-download"' in response.text
    assert 'id="progress-card"' in response.text
    assert response.text.index('id="progress-card"') < response.text.index('class="page"')


def test_info_accepts_video_id() -> None:
    with patch("app.main.fetch_video_info", return_value=SAMPLE_INFO) as mocked:
        response = client.post("/api/info", json={"url": "dQw4w9WgXcQ"}, headers=KEYS)

    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == "dQw4w9WgXcQ"
    assert payload["video_formats"][0]["resolution"] == "1080p"
    assert payload["audio_formats"][0]["format_id"] == "140"
    mocked.assert_called_once_with("dQw4w9WgXcQ")


def test_info_rejects_non_youtube_url() -> None:
    response = client.post("/api/info", json={"url": "https://example.com/video"}, headers=KEYS)
    assert response.status_code == 400
    assert "YouTube" in response.json()["detail"]


def test_download_best_starts_job() -> None:
    job = JobStatus(job_id="job-best", status="queued", mode="best")
    with patch("app.main.store.create", return_value=job) as mocked:
        response = client.post("/api/download", json={"url": "dQw4w9WgXcQ", "mode": "best"}, headers=KEYS)

    assert response.status_code == 200
    payload = response.json()
    assert payload["job_id"] == "job-best"
    assert payload["mode"] == "best"
    assert payload["status"] == "queued"
    mocked.assert_called_once()


def test_download_format_requires_format_id() -> None:
    response = client.post("/api/download", json={"url": "dQw4w9WgXcQ", "mode": "format"}, headers=KEYS)
    assert response.status_code == 400
    assert "format_id" in response.json()["detail"]


def test_download_audio_accepts_url() -> None:
    job = JobStatus(job_id="job-audio", status="queued", mode="audio")
    with patch("app.main.store.create", return_value=job) as mocked:
        response = client.post(
            "/api/download",
            headers=KEYS,
            json={
                "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "mode": "audio",
                "audio_format": "mp3",
                "audio_quality": "192",
            },
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["mode"] == "audio"
    assert payload["job_id"] == "job-audio"
    request = mocked.call_args.args[0]
    assert request.mode == "audio"
    assert request.audio_format == "mp3"


def test_unknown_job_returns_404() -> None:
    response = client.get("/api/jobs/does-not-exist", headers=KEYS)
    assert response.status_code == 404


def test_api_requires_secret_key() -> None:
    guest = TestClient(app)
    missing = guest.post("/api/info", json={"url": "dQw4w9WgXcQ"})
    assert missing.status_code == 401

    wrong = guest.post(
        "/api/info",
        json={"url": "dQw4w9WgXcQ"},
        headers={"X-Api-Key": "wrong-secret-key"},
    )
    assert wrong.status_code == 401

    bearer = guest.post(
        "/api/info",
        json={"url": "https://example.com/video"},
        headers={"Authorization": f"Bearer {SECRET_KEY}"},
    )
    assert bearer.status_code == 400
    assert "YouTube" in bearer.json()["detail"]


def test_browser_session_can_call_api_without_keys() -> None:
    browser = TestClient(app)
    page = browser.get("/")
    assert page.status_code == 200
    assert "ytd_ui" in page.cookies
    with patch("app.main.fetch_video_info", return_value=SAMPLE_INFO):
        response = browser.post("/api/info", json={"url": "dQw4w9WgXcQ"})
    assert response.status_code == 200
    assert response.json()["id"] == "dQw4w9WgXcQ"


def test_search_returns_videos() -> None:
    found = [
        SearchResult(
            id="dQw4w9WgXcQ",
            title="Sample Video",
            url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            uploader="Sample Channel",
            duration=212,
            duration_string="3:32",
        )
    ]
    with patch("app.main.search_videos", return_value=found) as mocked:
        response = client.get("/api/search", params={"q": "sample song", "limit": 5}, headers=KEYS)

    assert response.status_code == 200
    payload = response.json()
    assert payload["query"] == "sample song"
    assert payload["results"][0]["id"] == "dQw4w9WgXcQ"
    mocked.assert_called_once_with("sample song", 5)
