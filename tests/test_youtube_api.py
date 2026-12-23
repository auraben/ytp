from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.auth import SECRET_KEY
from app.library import DownloadLibrary
from app.main import app
from app.youtube_api import compact_number, item_from_search_result, normalize_entry
from app.models import SearchResult

client = TestClient(app)
KEYS = {"Authorization": f"Bearer {SECRET_KEY}"}

SEARCH_ITEM = {
    "id": "dQw4w9WgXcQ",
    "type": "video",
    "title": "Sample Video",
    "channel": "Sample Channel",
    "channel_id": "UC123",
    "channel_url": "https://www.youtube.com/channel/UC123",
    "published": "",
    "views": 100,
    "views_text": "100",
    "likes": None,
    "likes_text": "",
    "subtitle": "Sample Channel | 100 views",
    "duration": "3:32",
    "duration_seconds": 212,
    "thumbnail": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
    "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
}


def test_api_catalog_lists_youtube_routes() -> None:
    response = client.get("/api/youtube", headers=KEYS)
    assert response.status_code == 200
    payload = response.json()
    paths = {item["path"] for item in payload["endpoints"]}
    assert "/api/youtube/search" in paths
    assert "/api/youtube/suggestions" in paths
    assert "/api/youtube/videos/{id}" in paths
    assert "/api/youtube/downloads" in paths
    assert "/api/youtube/playlists/{id}" in paths
    assert "/api/youtube/channels/{id}" in paths
    assert "/api/search" in paths


def test_youtube_routes_require_keys() -> None:
    guest = TestClient(app)
    response = guest.get("/api/youtube/search", params={"q": "lofi"})
    assert response.status_code == 401


def test_youtube_search_returns_items_and_cursor() -> None:
    page = {"cursor": "next-page", "estimated": 1, "items": [SEARCH_ITEM], "query": "sample"}
    with patch("app.youtube_routes.search_page", return_value=page) as mocked:
        response = client.get(
            "/api/youtube/search",
            params={"q": "sample", "type": "video", "duration": "all", "uploadDate": "all"},
            headers=KEYS,
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["items"][0]["id"] == "dQw4w9WgXcQ"
    assert payload["cursor"] == "next-page"
    mocked.assert_called_once()


def test_search_page_serves_html() -> None:
    browser = TestClient(app)
    response = browser.get("/search", params={"q": "lofi"})
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "YouTube Search" in response.text
    assert 'id="search-results"' in response.text
    assert 'id="search-query"' in response.text
    assert 'id="filter-type"' in response.text
    assert "ytd_ui" in response.cookies


def test_youtube_search_cursor_does_not_require_query() -> None:
    page = {"cursor": None, "estimated": 1, "items": [SEARCH_ITEM], "query": "sample"}
    with patch("app.youtube_routes.search_page", return_value=page) as mocked:
        response = client.get("/api/youtube/search", params={"cursor": "abc"}, headers=KEYS)
    assert response.status_code == 200
    assert mocked.call_args.kwargs["cursor"] == "abc"


def test_youtube_suggestions() -> None:
    with patch("app.youtube_routes.search_suggestions", return_value=["lofi hip hop", "lofi beats"]):
        response = client.get("/api/youtube/suggestions", params={"q": "lofi"}, headers=KEYS)
    assert response.status_code == 200
    assert response.json()["suggestions"] == ["lofi hip hop", "lofi beats"]


def test_youtube_video_details() -> None:
    details = {
        "video": {"id": "dQw4w9WgXcQ", "title": "Sample Video", "type": "video"},
        "post": None,
        "tags": [],
        "downloads": [],
        "suggestions": [SEARCH_ITEM],
        "comments": [],
        "comments_cursor": None,
        "info": None,
    }
    with patch("app.youtube_routes.video_details", return_value=details):
        response = client.get("/api/youtube/videos/dQw4w9WgXcQ", headers=KEYS)
    assert response.status_code == 200
    payload = response.json()
    assert payload["video"]["id"] == "dQw4w9WgXcQ"
    assert "suggestions" in payload
    assert "comments" in payload


def test_youtube_playlist_and_channel() -> None:
    playlist = {
        "info": {"id": "PLtest", "title": "Sample Playlist"},
        "items": [SEARCH_ITEM],
        "cursor": None,
    }
    channel = {
        "channel": {"id": "UC123", "title": "Sample Channel"},
        "videos": {"latest": [SEARCH_ITEM], "popular": [], "oldest": [], "cursors": {}},
        "shorts": [],
        "live": [],
        "playlists": [],
        "cursors": {},
    }
    with patch("app.youtube_routes.playlist_page", return_value=playlist):
        playlist_response = client.get("/api/youtube/playlists/PLtest", headers=KEYS)
    with patch("app.youtube_routes.channel_details", return_value=channel):
        channel_response = client.get("/api/youtube/channels/UC123", headers=KEYS)
    assert playlist_response.status_code == 200
    assert playlist_response.json()["items"][0]["id"] == "dQw4w9WgXcQ"
    assert channel_response.status_code == 200
    assert channel_response.json()["channel"]["id"] == "UC123"


def test_library_list_tags_and_ids(tmp_path: Path) -> None:
    store = DownloadLibrary(tmp_path / "library.json")
    media = tmp_path / "job1.mp4"
    media.write_bytes(b"video")
    store.record(
        {
            "id": "job1",
            "video_id": "dQw4w9WgXcQ",
            "title": "Sample Video",
            "format": "video-best",
            "filename": "Sample Video.mp4",
            "filepath": str(media),
            "filesize": 5,
            "duration_seconds": 212,
        }
    )
    listed = store.list_groups()
    assert listed["total"] == 1
    assert listed["items"][0]["video_id"] == "dQw4w9WgXcQ"
    assert listed["items"][0]["formats"][0]["sub_type"] == "video-best"
    assert store.downloaded_ids() == ["dQw4w9WgXcQ"]
    assert store.update_tags("dQw4w9WgXcQ", ["music", "sample"]) == ["music", "sample"]
    playback = store.update_playback("dQw4w9WgXcQ", "video-best", 12.5)
    assert playback is not None
    assert playback["playback_position"] == 12.5
    removed = store.delete_format("dQw4w9WgXcQ", "video-best")
    assert removed is not None
    assert store.list_groups()["total"] == 0
    assert not media.exists()


def test_downloads_endpoint_uses_library() -> None:
    listed = {"items": [], "total": 0, "hasMore": False}
    with patch("app.youtube_routes.library.list_groups", return_value=listed):
        response = client.get("/api/youtube/downloads", headers=KEYS)
    assert response.status_code == 200
    assert response.json()["items"] == []
    with patch("app.youtube_routes.library.downloaded_ids", return_value=["dQw4w9WgXcQ"]):
        ids = client.get("/api/youtube/downloaded-ids", headers=KEYS)
    assert ids.json()["ids"] == ["dQw4w9WgXcQ"]


def test_normalize_entry_and_search_item() -> None:
    item = normalize_entry(
        {
            "id": "dQw4w9WgXcQ",
            "title": "Sample Video",
            "channel": "Sample Channel",
            "duration": 212,
            "view_count": 1500,
        }
    )
    assert item is not None
    assert item["type"] == "video"
    assert item["duration"] == "3:32"
    assert item["views_text"] == "1.5K"
    mapped = item_from_search_result(
        SearchResult(
            id="dQw4w9WgXcQ",
            title="Sample Video",
            url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            uploader="Sample Channel",
            duration=212,
            duration_string="3:32",
            view_count=1500,
        )
    )
    assert mapped["channel"] == "Sample Channel"
    assert compact_number(2_000_000) == "2M"


def test_legacy_search_also_returns_items() -> None:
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
    with patch("app.main.search_videos", return_value=found):
        response = client.get("/api/search", params={"q": "sample song", "limit": 5}, headers=KEYS)
    assert response.status_code == 200
    payload = response.json()
    assert payload["results"][0]["id"] == "dQw4w9WgXcQ"
    assert payload["items"][0]["id"] == "dQw4w9WgXcQ"
    assert payload["items"][0]["channel"] == "Sample Channel"
