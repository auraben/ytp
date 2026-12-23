from pathlib import Path

import shutil

import app
import yt_dlp
import yt_dlp_ejs

from app import downloader, youtube_api

VENDOR_DIR = Path(__file__).resolve().parent.parent / "vendor"


def _inside_vendor(module) -> bool:
    return Path(module.__file__).resolve().is_relative_to(VENDOR_DIR)


def test_yt_dlp_is_loaded_from_vendor_folder():
    assert app.VENDOR_DIR == VENDOR_DIR
    assert _inside_vendor(yt_dlp)
    assert _inside_vendor(yt_dlp_ejs)
    assert downloader.yt_dlp is yt_dlp
    assert youtube_api.yt_dlp is yt_dlp


def test_ffmpeg_is_loaded_from_vendor_folder():
    ffmpeg_dir = VENDOR_DIR / "ffmpeg" / "linux-x86_64"
    assert (ffmpeg_dir / "ffmpeg").is_file()
    assert (ffmpeg_dir / "ffprobe").is_file()
    assert downloader.FFMPEG_DIR == ffmpeg_dir
    assert downloader.base_ydl_opts()["ffmpeg_location"] == str(ffmpeg_dir)
    assert Path(shutil.which("ffmpeg")).resolve() == (ffmpeg_dir / "ffmpeg").resolve()
    assert Path(shutil.which("ffprobe")).resolve() == (ffmpeg_dir / "ffprobe").resolve()
    assert downloader.ffmpeg_available()
