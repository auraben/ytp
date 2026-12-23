#!/usr/bin/env python3
"""Download vendored yt-dlp or ffmpeg when those files are missing."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR_DIR = ROOT / "vendor"
YT_DLP_VERSION = "2026.12.12"
YT_DLP_EJS_VERSION = "0.9.0"
FFMPEG_RELEASES = {
    "x86_64": "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz",
    "arm64": "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-arm64-static.tar.xz",
}


def platform_arch() -> str:
    machine = platform.machine().lower()
    if machine in {"x86_64", "amd64"}:
        return "x86_64"
    if machine in {"aarch64", "arm64"}:
        return "arm64"
    return machine


def ffmpeg_dir() -> Path:
    return VENDOR_DIR / "ffmpeg" / f"{platform.system().lower()}-{platform_arch()}"


def yt_dlp_present() -> bool:
    return (VENDOR_DIR / "yt_dlp" / "__init__.py").is_file() and (VENDOR_DIR / "yt_dlp_ejs").is_dir()


def ffmpeg_present() -> bool:
    folder = ffmpeg_dir()
    names = ("ffmpeg.exe", "ffprobe.exe") if os.name == "nt" else ("ffmpeg", "ffprobe")
    return all((folder / name).is_file() and os.access(folder / name, os.X_OK) for name in names)


def install_yt_dlp() -> None:
    VENDOR_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Downloading yt-dlp {YT_DLP_VERSION} into {VENDOR_DIR}", flush=True)
    subprocess.check_call(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--target",
            str(VENDOR_DIR),
            "--upgrade",
            f"yt-dlp=={YT_DLP_VERSION}",
            f"yt-dlp-ejs=={YT_DLP_EJS_VERSION}",
        ]
    )
    shutil.rmtree(VENDOR_DIR / "bin", ignore_errors=True)
    shutil.rmtree(VENDOR_DIR / "share", ignore_errors=True)
    for cache in VENDOR_DIR.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
    if not yt_dlp_present():
        raise SystemExit(f"yt-dlp was not installed into {VENDOR_DIR}")


def _safe_extract(archive: tarfile.TarFile, destination: Path) -> None:
    destination = destination.resolve()
    for member in archive.getmembers():
        target = (destination / member.name).resolve()
        if target != destination and destination not in target.parents:
            raise SystemExit(f"Refusing to extract {member.name} outside {destination}")
    archive.extractall(destination, filter="data")


def install_ffmpeg() -> None:
    if platform.system().lower() != "linux":
        raise SystemExit("Vendored ffmpeg download is supported on Linux.")
    url = FFMPEG_RELEASES.get(platform_arch())
    if not url:
        raise SystemExit(f"No vendored ffmpeg build for {platform.machine()}.")

    destination = ffmpeg_dir()
    destination.mkdir(parents=True, exist_ok=True)
    print(f"Downloading ffmpeg into {destination}", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        archive_path = Path(tmp) / "ffmpeg.tar.xz"
        urllib.request.urlretrieve(url, archive_path)
        extract_dir = Path(tmp) / "extract"
        extract_dir.mkdir()
        with tarfile.open(archive_path, "r:xz") as archive:
            _safe_extract(archive, extract_dir)
        binaries = list(extract_dir.rglob("ffmpeg")) + list(extract_dir.rglob("ffprobe"))
        found = {path.name: path for path in binaries if path.is_file()}
        if "ffmpeg" not in found or "ffprobe" not in found:
            raise SystemExit("Downloaded ffmpeg archive did not contain ffmpeg and ffprobe.")
        for name in ("ffmpeg", "ffprobe"):
            target = destination / name
            shutil.copy2(found[name], target)
            target.chmod(0o755)
        for extra_name in ("GPLv3.txt", "readme.txt"):
            matches = [path for path in extract_dir.rglob(extra_name) if path.is_file()]
            if matches:
                shutil.copy2(matches[0], destination / extra_name)
    if not ffmpeg_present():
        raise SystemExit(f"ffmpeg was not installed into {destination}")


def main() -> None:
    if yt_dlp_present():
        print(f"yt-dlp is already in {VENDOR_DIR}")
    else:
        install_yt_dlp()

    if ffmpeg_present():
        print(f"ffmpeg is already in {ffmpeg_dir()}")
    else:
        install_ffmpeg()


if __name__ == "__main__":
    main()
