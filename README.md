# YouTube Downloader

Download YouTube videos and audio by URL or video ID. The app uses [yt-dlp](https://github.com/yt-dlp/yt-dlp) and ffmpeg, and includes a JSON API plus a web UI. yt-dlp and ffmpeg are bundled in `vendor/` and are loaded from that folder.

## Features

- Search YouTube from the API or the page, then open a result
- Catalog APIs under `/api/youtube` for search, suggestions, videos, comments, playlists, channels, and the download library
- Look up a video with a full URL or an 11-character video ID
- Download **best 1080p** video (best video up to 1080p + best audio, merged to MP4). Higher resolutions stay in the version list.
- Download **other versions** by resolution/format
- Download **audio** as MP3, M4A, Opus, WAV, or the original best audio stream
- Track download progress in the UI or by polling the API

## Requirements

- Python 3.11+
- yt-dlp and ffmpeg are included in `vendor/` and do not need to be installed separately on Linux x86_64
- On other platforms, ffmpeg must be on your `PATH`

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` to change the host, port, and secret key:

```env
HOST=127.0.0.1
PORT=8000
API_SECRET_KEY=your-secret-key
```

Other applications send that one secret key on every API call except `GET /api/health`:

```bash
curl -H "Authorization: Bearer $API_SECRET_KEY" \
  "http://127.0.0.1:8000/api/youtube/search?q=lofi"
```

`X-Api-Key` is accepted as well.

The web page sets its own session cookie, so the browser does not need the keys.

## Vendored library

`vendor/` holds the yt-dlp library and ffmpeg used by the app. `app/__init__.py` puts `vendor/` first on `sys.path`, so `import yt_dlp` loads that local copy even if another yt-dlp is installed.

ffmpeg and ffprobe are in `vendor/ffmpeg/linux-x86_64/` on Linux x86_64, and in `vendor/ffmpeg/linux-arm64/` on Linux arm64. The downloader uses those binaries through yt-dlp's `ffmpeg_location`. If they are absent, it falls back to ffmpeg on `PATH`. `scripts/ensure_vendor.py` downloads yt-dlp or ffmpeg into `vendor/` when either one is missing.

To update it:

```bash
pip install --no-deps --target vendor --upgrade yt-dlp yt-dlp-ejs
rm -rf vendor/bin vendor/share
```

## Run

```bash
source .venv/bin/activate
python run.py
```

`run.py` loads `.env` and starts the server on `HOST` and `PORT`. If `.env` is missing, it copies `.env.example` first.

## Docker

```bash
docker build -t yt-down-py .
docker run --rm -p 8000:8000 -e API_SECRET_KEY=your-secret-key -v "$PWD/downloads:/app/downloads" yt-down-py
```

The image installs the Python requirements and starts the app on port 8000. If `vendor/` is missing yt-dlp or ffmpeg, the build and the container startup download them into `vendor/`. Existing vendor files are left in place.

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) for the UI, or [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) for the API docs. Change `PORT` in `.env` if you use a different port.

## Tests

```bash
source .venv/bin/activate
pytest
```

## API

### Health

`GET /api/health`

### Search

Open `/search` for the search page. It shows YouTube results as cards with thumbnail, title, channel, duration, and a download button. Use `/search?q=lofi` to open a search directly.

`GET /api/youtube/search?q=lofi&type=all&duration=all&uploadDate=all`

Returns a listing as `{cursor, estimated, items}`. Each item includes `id`, `type`, `title`, `channel`, `duration`, `thumbnail`, and `url`. Pass `cursor` alone to load the next page.

`GET /api/search?q=lofi&limit=8`

Returns matching videos with `id`, `title`, `url`, `thumbnail`, `duration`, and `uploader`. The same payload also includes `items`, `cursor`, and `estimated`. Use a result `url` or `id` with `/api/info` and `/api/download`.

### YouTube catalog

`GET /api` and `GET /api/youtube` list every route.

Search, listing, and library routes match the `/api/youtube` shape used by other apps:

- `GET /api/youtube/search?q=lofi&type=video&duration=all&uploadDate=all` — `{cursor, estimated, items}`. Pass `cursor` alone to load the next page.
- `GET /api/youtube/suggestions?q=lofi` — `{suggestions}`
- `GET /api/youtube/videos/{id}` — `{video, post, tags, downloads, suggestions, comments, comments_cursor, info}`
- `GET /api/youtube/videos/{id}/comments`
- `GET /api/youtube/playlists/{id}`
- `GET /api/youtube/channels/{id}`
- `GET /api/youtube/channels/{id}/sections/{section}` — `videos`, `shorts`, `live`, or `playlists`
- `GET /api/youtube/downloads?page=1&limit=20` — saved downloads grouped by video
- `GET /api/youtube/downloaded-ids`
- `GET /api/youtube/videos/{id}/post`
- `POST /api/youtube/videos/{id}/download` with `{ "format": "video-best" }` — progress as NDJSON. Formats: `video-best`, `video-1080p`, `video-720p`, `video-480p`, `video-360p`, `audio-mp3`, `audio-m4a`, `audio-opus`.
- `PATCH /api/youtube/videos/{id}/tags`
- `PATCH /api/youtube/videos/{id}/playback`
- `DELETE /api/youtube/videos/{id}/downloads/{format}`
- `GET /api/youtube/file/{id}/download`

Finished files stay in `downloads/` and are recorded in `downloads/library.json` so listing still works after a job expires. The original `/api/search`, `/api/info`, `/api/download`, and `/api/jobs` routes stay available.

### Video info

`POST /api/info`

```json
{ "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ" }
```

`url` can also be a bare video ID such as `dQw4w9WgXcQ`.

### Start a download

`POST /api/download`

Best video up to 1080p:

```json
{ "url": "dQw4w9WgXcQ", "mode": "best" }
```

A specific version:

```json
{ "url": "dQw4w9WgXcQ", "mode": "format", "format_id": "137" }
```

Audio:

```json
{ "url": "dQw4w9WgXcQ", "mode": "audio", "audio_format": "mp3", "audio_quality": "192" }
```

`audio_format` can be `mp3`, `m4a`, `opus`, `wav`, or `best`.

The response includes a `job_id`.

### Job status and file

- `GET /api/jobs/{job_id}` — progress and status
- `GET /api/jobs/{job_id}/file` — download the finished file

## Notes

Use this only for videos you have the right to download. Respect YouTube's terms and copyright law.
