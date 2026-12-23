"""YouTube downloader API and web UI."""

from __future__ import annotations

import sys
from pathlib import Path

VENDOR_DIR = Path(__file__).resolve().parent.parent / "vendor"


def use_vendored_libraries() -> None:
    """Load yt-dlp from the project's vendor/ folder instead of an installed copy."""
    vendor = str(VENDOR_DIR)
    if not (VENDOR_DIR / "yt_dlp" / "__init__.py").is_file():
        raise ImportError(f"Vendored yt-dlp is missing from {VENDOR_DIR}.")
    if vendor in sys.path:
        sys.path.remove(vendor)
    sys.path.insert(0, vendor)

    loaded = sys.modules.get("yt_dlp")
    loaded_file = getattr(loaded, "__file__", None) if loaded is not None else None
    if loaded_file and not Path(loaded_file).resolve().is_relative_to(VENDOR_DIR):
        for name in [name for name in sys.modules if name == "yt_dlp" or name.startswith(("yt_dlp.", "yt_dlp_ejs"))]:
            del sys.modules[name]


use_vendored_libraries()
