from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.error import URLError
from urllib.parse import quote, quote_plus
from urllib.request import Request, urlopen

import yt_dlp

from app.cursors import cursors
from app.downloader import (
    VIDEO_ID_RE,
    DownloadError,
    _duration_string,
    base_ydl_opts,
    fetch_video_info,
    search_videos,
)
from app.library import library
from app.models import DownloadRequest, VideoInfo

PLAYLIST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{2,}$")
CHANNEL_ID_RE = re.compile(r"^(UC[\w-]{20,}|@[\w.-]{2,}|[\w.-]{2,})$")

SEARCH_TYPES = {"all", "video", "shorts", "channel", "playlist", "live"}
SEARCH_DURATIONS = {"all", "under_three_mins", "three_to_twenty_mins", "over_twenty_mins"}
SEARCH_UPLOAD_DATES = {"all", "today", "week", "month", "year"}

# YouTube search protobuf filters. Combined filters are applied after fetch when needed.
SEARCH_SP = {
    ("video", "all", "all"): "EgIQAQ%3D%3D",
    ("channel", "all", "all"): "EgIQAg%3D%3D",
    ("playlist", "all", "all"): "EgIQAw%3D%3D",
    ("live", "all", "all"): "EgJAAQ%3D%3D",
    ("shorts", "all", "all"): "EgIQCQ%3D%3D",
    ("all", "under_three_mins", "all"): "EgIYAQ%3D%3D",
    ("all", "over_twenty_mins", "all"): "EgIYAg%3D%3D",
    ("all", "three_to_twenty_mins", "all"): "EgIYAw%3D%3D",
    ("all", "all", "today"): "EgIIAQ%3D%3D",
    ("all", "all", "week"): "EgIIAw%3D%3D",
    ("all", "all", "month"): "EgIIBA%3D%3D",
    ("all", "all", "year"): "EgIIBQ%3D%3D",
}

CHANNEL_SECTIONS = {
    "videos": {"path": "videos", "limit": 12},
    "shorts": {"path": "shorts", "limit": 12},
    "live": {"path": "streams", "limit": 8},
    "playlists": {"path": "playlists", "limit": 8},
}

YOUTUBE_FORMATS = {
    "video-best",
    "video-1080p",
    "video-720p",
    "video-480p",
    "video-360p",
    "audio-mp3",
    "audio-m4a",
    "audio-opus",
}


def catalog_ydl_opts(**extra: Any) -> dict[str, Any]:
    opts = {
        **base_ydl_opts(),
        "noplaylist": False,
        "extract_flat": "in_playlist",
        "skip_download": True,
    }
    opts.update(extra)
    return opts


def compact_number(value: Any) -> str:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return ""
    if num <= 0:
        return ""
    if num >= 1_000_000_000:
        digits = 0 if num >= 10_000_000_000 else 1
        return f"{num / 1_000_000_000:.{digits}f}".replace(".0", "") + "B"
    if num >= 1_000_000:
        digits = 0 if num >= 10_000_000 else 1
        return f"{num / 1_000_000:.{digits}f}".replace(".0", "") + "M"
    if num >= 1_000:
        digits = 0 if num >= 10_000 else 1
        return f"{num / 1_000:.{digits}f}".replace(".0", "") + "K"
    return str(int(round(num)))


def _int(value: Any) -> int | None:
    try:
        if value is None or value == "":
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _thumbnail(entry: dict[str, Any], video_id: str = "") -> str:
    thumb = entry.get("thumbnail")
    if isinstance(thumb, str) and thumb:
        return thumb
    thumbs = entry.get("thumbnails") or []
    if thumbs:
        last = thumbs[-1]
        if isinstance(last, dict) and last.get("url"):
            return str(last["url"])
        if isinstance(last, str):
            return last
    if video_id and VIDEO_ID_RE.fullmatch(video_id):
        return f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
    return ""


def _channel_fields(entry: dict[str, Any]) -> tuple[str, str, str]:
    channel = str(entry.get("channel") or entry.get("uploader") or entry.get("playlist_uploader") or "")
    channel_id = str(entry.get("channel_id") or entry.get("uploader_id") or "")
    channel_url = str(entry.get("channel_url") or entry.get("uploader_url") or "")
    if channel_id and not channel_url:
        channel_url = f"https://www.youtube.com/channel/{channel_id}"
    return channel, channel_id, channel_url


def normalize_entry(entry: dict[str, Any] | None) -> dict[str, Any] | None:
    if not entry:
        return None
    entry_id = str(entry.get("id") or "")
    ie_key = str(entry.get("ie_key") or entry.get("_type") or "")
    url = str(entry.get("url") or entry.get("webpage_url") or "")
    duration = _int(entry.get("duration"))
    views = _int(entry.get("view_count"))
    channel, channel_id, channel_url = _channel_fields(entry)
    title = str(entry.get("title") or "Untitled")

    is_playlist = (
        ie_key in {"YoutubeTab", "YoutubePlaylist"}
        or entry.get("_type") == "playlist"
        or "list=" in url
        or (entry_id and not VIDEO_ID_RE.fullmatch(entry_id) and entry_id.startswith(("PL", "UU", "OL", "RD", "LL")))
    )
    is_channel = (
        ie_key == "YoutubeTab" and "/channel/" in url
    ) or entry.get("_type") == "channel" or (entry_id.startswith("UC") and len(entry_id) >= 22 and not VIDEO_ID_RE.fullmatch(entry_id))

    if is_channel and not VIDEO_ID_RE.fullmatch(entry_id):
        return {
            "id": entry_id or channel_id,
            "type": "channel",
            "title": title if title != "Untitled" else channel or "Channel",
            "channel": channel or title,
            "channel_id": entry_id or channel_id,
            "channel_url": channel_url or (f"https://www.youtube.com/channel/{entry_id}" if entry_id else ""),
            "subtitle": " | ".join(part for part in [channel or title] if part),
            "duration": "",
            "thumbnail": _thumbnail(entry),
            "url": url or (f"https://www.youtube.com/channel/{entry_id}" if entry_id else "https://www.youtube.com"),
        }

    if is_playlist and not VIDEO_ID_RE.fullmatch(entry_id):
        playlist_id = entry_id
        if "list=" in url:
            playlist_id = url.split("list=", 1)[1].split("&", 1)[0] or playlist_id
        return {
            "id": playlist_id,
            "type": "playlist",
            "title": title,
            "channel": channel,
            "channel_id": channel_id,
            "channel_url": channel_url,
            "subtitle": " | ".join(part for part in [channel, str(entry.get("playlist_count") or "")] if part),
            "duration": "",
            "thumbnail": _thumbnail(entry),
            "url": f"https://www.youtube.com/playlist?list={playlist_id}" if playlist_id else url,
        }

    if not VIDEO_ID_RE.fullmatch(entry_id):
        if "watch?v=" in url:
            entry_id = url.split("watch?v=", 1)[1][:11]
        elif "/shorts/" in url:
            entry_id = url.split("/shorts/", 1)[1][:11]
    if not VIDEO_ID_RE.fullmatch(entry_id):
        return None

    live = bool(entry.get("is_live") or entry.get("live_status") in {"is_live", "is_upcoming"})
    short = (not live) and (
        "/shorts/" in url
        or str(entry.get("media_type") or "") == "short"
        or (duration is not None and 0 < duration <= 60)
    )
    item_type = "live" if live else "shorts" if short else "video"
    duration_text = entry.get("duration_string") or _duration_string(duration) or ""
    views_text = compact_number(views)
    published = str(entry.get("upload_date") or entry.get("release_date") or "")
    return {
        "id": entry_id,
        "type": item_type,
        "title": title,
        "channel": channel,
        "channel_id": channel_id,
        "channel_url": channel_url,
        "published": published,
        "views": views,
        "views_text": views_text,
        "likes": None,
        "likes_text": "",
        "subtitle": " | ".join(
            part for part in [channel, f"{views_text} views" if views_text else "", published] if part
        ),
        "duration": "" if item_type == "shorts" else duration_text,
        "duration_seconds": duration,
        "thumbnail": _thumbnail(entry, entry_id),
        "url": (
            f"https://www.youtube.com/shorts/{entry_id}"
            if item_type == "shorts"
            else f"https://www.youtube.com/watch?v={entry_id}"
        ),
        "upload_timestamp": entry.get("timestamp") or entry.get("release_timestamp"),
    }


def item_from_search_result(result: Any) -> dict[str, Any]:
    duration = result.duration
    views = result.view_count
    views_text = compact_number(views)
    channel = result.uploader or ""
    return {
        "id": result.id,
        "type": "video",
        "title": result.title,
        "channel": channel,
        "channel_id": "",
        "channel_url": "",
        "published": "",
        "views": views,
        "views_text": views_text,
        "likes": None,
        "likes_text": "",
        "subtitle": " | ".join(part for part in [channel, f"{views_text} views" if views_text else ""] if part),
        "duration": result.duration_string or _duration_string(duration) or "",
        "duration_seconds": duration,
        "thumbnail": result.thumbnail or f"https://i.ytimg.com/vi/{result.id}/hqdefault.jpg",
        "url": result.url,
    }


def _extract(url: str, opts: dict[str, Any]) -> dict[str, Any]:
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as exc:
        raise DownloadError(str(exc)) from exc
    if not info:
        raise DownloadError("YouTube returned no data.")
    return info


def _entries(info: dict[str, Any]) -> list[dict[str, Any]]:
    raw = info.get("entries")
    if raw is None:
        return [info]
    return [entry for entry in raw if entry]


def _matches_filters(item: dict[str, Any], content_type: str, duration: str, upload_date: str) -> bool:
    item_type = item.get("type")
    if content_type == "video" and item_type not in {"video", "live"}:
        return False
    if content_type == "shorts" and item_type != "shorts":
        return False
    if content_type == "live" and item_type != "live":
        return False
    if content_type == "channel" and item_type != "channel":
        return False
    if content_type == "playlist" and item_type != "playlist":
        return False
    seconds = item.get("duration_seconds")
    if duration != "all" and isinstance(seconds, int):
        if duration == "under_three_mins" and seconds >= 180:
            return False
        if duration == "three_to_twenty_mins" and not (180 <= seconds <= 1200):
            return False
        if duration == "over_twenty_mins" and seconds <= 1200:
            return False
    return True


def _search_url(query: str, content_type: str, duration: str, upload_date: str) -> str:
    sp = SEARCH_SP.get((content_type, duration, upload_date))
    if not sp and content_type != "all":
        sp = SEARCH_SP.get((content_type, "all", "all"))
    elif not sp and duration != "all":
        sp = SEARCH_SP.get(("all", duration, "all"))
    elif not sp and upload_date != "all":
        sp = SEARCH_SP.get(("all", "all", upload_date))
    url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"
    if sp:
        url += f"&sp={sp}"
    return url


def search_page(
    query: str = "",
    *,
    cursor: str | None = None,
    content_type: str = "all",
    duration: str = "all",
    upload_date: str = "all",
    limit: int = 20,
) -> dict[str, Any]:
    offset = 0
    if cursor:
        stored = cursors.get(cursor)
        if not stored or stored.get("kind") != "search":
            raise DownloadError("Search page expired.")
        query = stored["query"]
        content_type = stored["type"]
        duration = stored["duration"]
        upload_date = stored["upload_date"]
        offset = int(stored["offset"])
        limit = int(stored.get("limit") or limit)
    else:
        query = (query or "").strip()
        if not query:
            return {"cursor": None, "estimated": 0, "items": []}
        if len(query) > 200:
            raise DownloadError("Search query is too long. Use 200 characters or fewer.")

    content_type = content_type if content_type in SEARCH_TYPES else "all"
    duration = duration if duration in SEARCH_DURATIONS else "all"
    upload_date = upload_date if upload_date in SEARCH_UPLOAD_DATES else "all"
    limit = min(max(int(limit), 1), 50)
    fetch_count = min(offset + limit + 10, 80)

    items: list[dict[str, Any]] = []
    try:
        info = _extract(
            _search_url(query, content_type, duration, upload_date),
            catalog_ydl_opts(playlistend=fetch_count),
        )
        for entry in _entries(info):
            item = normalize_entry(entry)
            if item and _matches_filters(item, content_type, duration, upload_date):
                items.append(item)
    except DownloadError:
        # Fall back to the existing ytsearch path used by the downloader UI.
        if content_type not in {"all", "video"}:
            raise
        fallback = search_videos(query, min(fetch_count, 20))
        items = [item_from_search_result(result) for result in fallback]
        items = [item for item in items if _matches_filters(item, content_type, duration, upload_date)]

    page = items[offset : offset + limit]
    next_cursor = None
    if len(items) > offset + limit:
        next_cursor = cursors.put(
            {
                "kind": "search",
                "query": query,
                "type": content_type,
                "duration": duration,
                "upload_date": upload_date,
                "offset": offset + limit,
                "limit": limit,
            }
        )
    return {"cursor": next_cursor, "estimated": len(items), "items": page, "query": query}


def search_suggestions(query: str) -> list[str]:
    text = (query or "").strip()
    if len(text) < 2:
        return []
    if len(text) > 100:
        raise DownloadError("Search query is too long for suggestions.")
    url = "https://suggestqueries.google.com/complete/search?client=firefox&ds=yt&q=" + quote(text)
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urlopen(request, timeout=8) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except (URLError, TimeoutError, json.JSONDecodeError, OSError):
        return []
    suggestions = payload[1] if isinstance(payload, list) and len(payload) > 1 else []
    cleaned: list[str] = []
    for item in suggestions:
        value = item[0] if isinstance(item, list) and item else item
        text_value = str(value or "").strip()
        if text_value and text_value not in cleaned:
            cleaned.append(text_value)
        if len(cleaned) >= 12:
            break
    return cleaned


def _comment_item(comment: dict[str, Any]) -> dict[str, Any] | None:
    content = str(comment.get("text") or comment.get("content") or "").strip()
    comment_id = str(comment.get("id") or "")
    if not content and not comment_id:
        return None
    return {
        "id": comment_id,
        "author": str(comment.get("author") or ""),
        "author_thumbnail": str(comment.get("author_thumbnail") or ""),
        "content": content,
        "published": str(comment.get("timestamp") or comment.get("time_text") or ""),
        "likes": str(comment.get("like_count") or ""),
        "replies": str(comment.get("reply_count") or ""),
    }


def fetch_comments(video_id: str, cursor: str | None = None, limit: int = 12) -> dict[str, Any]:
    if cursor:
        stored = cursors.get(cursor)
        if not stored or stored.get("kind") != "comments":
            raise DownloadError("Comments page expired.")
        comments = stored["comments"]
        offset = int(stored["offset"])
        page = comments[offset : offset + limit]
        next_cursor = None
        if offset + limit < len(comments):
            next_cursor = cursors.put({"kind": "comments", "comments": comments, "offset": offset + limit})
        return {"cursor": next_cursor, "comments": page}

    if not VIDEO_ID_RE.fullmatch(video_id):
        raise DownloadError("Could not find a valid YouTube video ID.")
    opts = {
        **base_ydl_opts(),
        "skip_download": True,
        "getcomments": True,
        "extractor_args": {"youtube": {"max_comments": ["40", "all", "0", "0"]}},
    }
    info = _extract(f"https://www.youtube.com/watch?v={video_id}", opts)
    comments = [item for item in (_comment_item(comment) for comment in (info.get("comments") or [])) if item]
    page = comments[:limit]
    next_cursor = None
    if len(comments) > limit:
        next_cursor = cursors.put({"kind": "comments", "comments": comments, "offset": limit})
    return {"cursor": next_cursor, "comments": page}


def video_details(video_id: str) -> dict[str, Any]:
    if not VIDEO_ID_RE.fullmatch(video_id):
        raise DownloadError("Could not find a valid YouTube video ID.")
    info = _extract(
        f"https://www.youtube.com/watch?v={video_id}",
        {**base_ydl_opts(), "skip_download": True},
    )
    duration = _int(info.get("duration"))
    views = _int(info.get("view_count"))
    likes = _int(info.get("like_count"))
    channel = str(info.get("channel") or info.get("uploader") or "")
    channel_id = str(info.get("channel_id") or info.get("uploader_id") or "")
    is_short = bool(duration and 0 < duration <= 60) or "/shorts/" in str(info.get("webpage_url") or "")
    video = {
        "id": info.get("id") or video_id,
        "type": "shorts" if is_short else "live" if info.get("is_live") else "video",
        "title": info.get("title") or video_id,
        "channel": channel,
        "channel_id": channel_id,
        "channel_url": f"https://www.youtube.com/channel/{channel_id}" if channel_id else "",
        "description": info.get("description") or "",
        "published": str(info.get("upload_date") or ""),
        "duration": info.get("duration_string") or _duration_string(duration) or "",
        "duration_seconds": duration,
        "views": views,
        "views_text": compact_number(views),
        "likes": likes,
        "likes_text": compact_number(likes),
        "thumbnail": info.get("thumbnail") or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
    }
    comments: list[dict[str, Any]] = []
    comments_cursor = None
    try:
        comment_page = fetch_comments(video_id)
        comments = comment_page["comments"]
        comments_cursor = comment_page["cursor"]
    except DownloadError:
        comments = []
    suggestions: list[dict[str, Any]] = []
    try:
        related = search_page(str(info.get("title") or video_id), limit=16)
        suggestions = [item for item in related["items"] if item.get("id") != video_id][:16]
    except DownloadError:
        suggestions = []
    post = library.post_for_video(video_id)
    downloads = library.downloads_for_video(video_id)
    tags = library.video_meta(video_id).get("tags") or []
    download_info: VideoInfo | None = None
    try:
        download_info = fetch_video_info(video_id)
    except DownloadError:
        download_info = None
    return {
        "video": video,
        "post": post,
        "tags": tags,
        "downloads": downloads,
        "suggestions": suggestions,
        "comments": comments,
        "comments_cursor": comments_cursor,
        "info": download_info.model_dump() if download_info else None,
    }


def _require_playlist_id(playlist_id: str) -> str:
    value = (playlist_id or "").strip()
    if value.startswith("http"):
        if "list=" in value:
            value = value.split("list=", 1)[1].split("&", 1)[0]
    if not PLAYLIST_ID_RE.fullmatch(value):
        raise DownloadError("Could not find a valid YouTube playlist ID.")
    return value


def playlist_page(playlist_id: str, cursor: str | None = None, limit: int = 50) -> dict[str, Any]:
    offset = 0
    if cursor:
        stored = cursors.get(cursor)
        if not stored or stored.get("kind") != "playlist":
            raise DownloadError("Playlist page expired.")
        playlist_id = stored["playlist_id"]
        offset = int(stored["offset"])
        limit = int(stored.get("limit") or limit)
    playlist_id = _require_playlist_id(playlist_id)
    limit = min(max(int(limit), 1), 100)
    info = _extract(
        f"https://www.youtube.com/playlist?list={playlist_id}",
        catalog_ydl_opts(playlistend=offset + limit + 1),
    )
    items = [item for item in (normalize_entry(entry) for entry in _entries(info)) if item]
    page = items[offset : offset + limit]
    next_cursor = None
    if len(items) > offset + limit:
        next_cursor = cursors.put(
            {"kind": "playlist", "playlist_id": playlist_id, "offset": offset + limit, "limit": limit}
        )
    channel, channel_id, _channel_url = _channel_fields(info)
    return {
        "info": {
            "id": playlist_id,
            "title": info.get("title") or "Untitled Playlist",
            "description": info.get("description") or "",
            "channel": channel,
            "channel_id": channel_id,
            "thumbnail": _thumbnail(info),
            "video_count": str(info.get("playlist_count") or len(items) or ""),
        },
        "items": page,
        "cursor": next_cursor,
    }


def _channel_base(channel_id: str) -> str:
    value = (channel_id or "").strip()
    if value.startswith("http"):
        return value.rstrip("/")
    if not CHANNEL_ID_RE.fullmatch(value):
        raise DownloadError("Could not find a valid YouTube channel ID.")
    if value.startswith("@"):
        return f"https://www.youtube.com/{value}"
    if value.startswith("UC"):
        return f"https://www.youtube.com/channel/{value}"
    return f"https://www.youtube.com/@{value}"


def _channel_section_items(channel_id: str, section: str, sort: str, start: int, limit: int) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    config = CHANNEL_SECTIONS.get(section)
    if not config:
        raise DownloadError("Channel section not found.")
    base = _channel_base(channel_id)
    url = f"{base}/{config['path']}"
    if section == "videos" and sort == "popular":
        url += "?view=0&sort=p"
    elif section == "videos" and sort == "oldest":
        url += "?view=0&sort=da"
    info = _extract(url, catalog_ydl_opts(playliststart=start, playlistend=start + limit))
    items = [item for item in (normalize_entry(entry) for entry in _entries(info)) if item]
    return info, items


def channel_section(channel_id: str, section: str, cursor: str | None = None, sort: str = "latest") -> dict[str, Any]:
    start = 1
    limit = CHANNEL_SECTIONS.get(section, {}).get("limit", 12)
    if cursor:
        stored = cursors.get(cursor)
        if not stored or stored.get("kind") != "channel":
            raise DownloadError("Channel page expired.")
        channel_id = stored["channel_id"]
        section = stored["section"]
        sort = stored.get("sort") or "latest"
        start = int(stored["start"])
        limit = int(stored.get("limit") or limit)
    if section not in CHANNEL_SECTIONS:
        raise DownloadError("Channel section not found.")
    _info, items = _channel_section_items(channel_id, section, sort if section == "videos" else "latest", start, limit)
    next_cursor = None
    if len(items) >= limit:
        next_cursor = cursors.put(
            {
                "kind": "channel",
                "channel_id": channel_id,
                "section": section,
                "sort": sort,
                "start": start + limit,
                "limit": limit,
            }
        )
    return {"cursor": next_cursor, "items": items}


def channel_details(channel_id: str) -> dict[str, Any]:
    base = _channel_base(channel_id)
    header = _extract(base, catalog_ydl_opts(playlistend=1))
    channel_key = str(header.get("channel_id") or header.get("id") or channel_id)
    title = str(header.get("channel") or header.get("uploader") or header.get("title") or channel_id)

    def load(section: str, sort: str = "latest") -> dict[str, Any]:
        try:
            return channel_section(channel_key if channel_key.startswith("UC") else channel_id, section, sort=sort)
        except DownloadError:
            return {"cursor": None, "items": []}

    with ThreadPoolExecutor(max_workers=4) as pool:
        latest_f = pool.submit(load, "videos", "latest")
        popular_f = pool.submit(load, "videos", "popular")
        oldest_f = pool.submit(load, "videos", "oldest")
        shorts_f = pool.submit(load, "shorts")
        live_f = pool.submit(load, "live")
        playlists_f = pool.submit(load, "playlists")
        latest = latest_f.result()
        popular = popular_f.result()
        oldest = oldest_f.result()
        shorts = shorts_f.result()
        live = live_f.result()
        playlists = playlists_f.result()

    subscribers = header.get("channel_follower_count")
    return {
        "channel": {
            "id": channel_key,
            "title": title,
            "description": header.get("description") or "",
            "vanity_url": header.get("uploader_url") or header.get("channel_url") or base,
            "thumbnail": _thumbnail(header),
            "subscribers": compact_number(subscribers) or (str(subscribers) if subscribers else ""),
            "videos": str(header.get("playlist_count") or ""),
            "banner": "",
        },
        "videos": {
            "latest": latest["items"],
            "popular": popular["items"] or latest["items"],
            "oldest": oldest["items"] or latest["items"],
            "cursors": {
                "latest": latest["cursor"],
                "popular": popular["cursor"],
                "oldest": oldest["cursor"],
            },
        },
        "popular": popular["items"] or latest["items"],
        "shorts": shorts["items"],
        "live": live["items"],
        "playlists": playlists["items"],
        "cursors": {
            "videos": {
                "latest": latest["cursor"],
                "popular": popular["cursor"],
                "oldest": oldest["cursor"],
            },
            "shorts": shorts["cursor"],
            "live": live["cursor"],
            "playlists": playlists["cursor"],
        },
    }


def download_request_for(video_id: str, fmt: str) -> DownloadRequest:
    if fmt not in YOUTUBE_FORMATS:
        raise DownloadError(f'Unknown format "{fmt}". Valid: {", ".join(sorted(YOUTUBE_FORMATS))}')
    if fmt in {"video-best", "video-1080p"}:
        return DownloadRequest(url=video_id, mode="best")
    if fmt.startswith("audio-"):
        audio = fmt.split("-", 1)[1]
        return DownloadRequest(url=video_id, mode="audio", audio_format=audio)  # type: ignore[arg-type]
    max_height = {"video-720p": 720, "video-480p": 480, "video-360p": 360}[fmt]
    info = fetch_video_info(video_id)
    picked = next((item for item in info.video_formats if item.height and item.height <= max_height), None)
    if picked:
        return DownloadRequest(url=video_id, mode="format", format_id=picked.format_id)
    return DownloadRequest(url=video_id, mode="best")


API_CATALOG = [
    {"method": "GET", "path": "/api/health", "auth": False, "summary": "Health check"},
    {"method": "GET", "path": "/api", "auth": True, "summary": "List every API"},
    {"method": "GET", "path": "/api/youtube", "auth": True, "summary": "List YouTube catalog APIs"},
    {"method": "GET", "path": "/api/search", "auth": True, "summary": "Search videos; returns results and items"},
    {"method": "GET", "path": "/search", "auth": False, "summary": "Search page with result listing"},
    {"method": "GET", "path": "/api/youtube/search", "auth": True, "summary": "Search with filters and cursor"},
    {"method": "GET", "path": "/api/youtube/suggestions", "auth": True, "summary": "Search suggestions"},
    {"method": "POST", "path": "/api/info", "auth": True, "summary": "Video formats for download"},
    {"method": "GET", "path": "/api/youtube/videos/{id}", "auth": True, "summary": "Video details, comments, suggestions, downloads"},
    {"method": "GET", "path": "/api/youtube/videos/{id}/comments", "auth": True, "summary": "Video comments"},
    {"method": "GET", "path": "/api/youtube/videos/{id}/post", "auth": True, "summary": "Saved download post for a video"},
    {"method": "POST", "path": "/api/youtube/videos/{id}/download", "auth": True, "summary": "Download a named format"},
    {"method": "PATCH", "path": "/api/youtube/videos/{id}/tags", "auth": True, "summary": "Update tags for a downloaded video"},
    {"method": "PATCH", "path": "/api/youtube/videos/{id}/playback", "auth": True, "summary": "Save playback position"},
    {"method": "DELETE", "path": "/api/youtube/videos/{id}/downloads/{format}", "auth": True, "summary": "Delete one downloaded format"},
    {"method": "GET", "path": "/api/youtube/downloads", "auth": True, "summary": "List downloaded videos"},
    {"method": "GET", "path": "/api/youtube/downloaded-ids", "auth": True, "summary": "List downloaded video IDs"},
    {"method": "GET", "path": "/api/youtube/file/{id}/download", "auth": True, "summary": "Fetch a saved download file"},
    {"method": "GET", "path": "/api/youtube/playlists/{id}", "auth": True, "summary": "Playlist videos"},
    {"method": "GET", "path": "/api/youtube/channels/{id}", "auth": True, "summary": "Channel details and sections"},
    {"method": "GET", "path": "/api/youtube/channels/{id}/sections/{section}", "auth": True, "summary": "Channel videos, shorts, live, or playlists"},
    {"method": "POST", "path": "/api/download", "auth": True, "summary": "Start a download job"},
    {"method": "GET", "path": "/api/jobs/{job_id}", "auth": True, "summary": "Download job status"},
    {"method": "GET", "path": "/api/jobs/{job_id}/file", "auth": True, "summary": "Download a finished job file"},
]
