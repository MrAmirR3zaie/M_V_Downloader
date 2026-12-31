#!/usr/bin/env python3
"""Legacy entry point for MV Downloader.

Run the interactive menu with ``python Downloader.py``.
Old helper functions are still importable from here.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Allow running from a source checkout without installing the package.
_SRC = Path(__file__).resolve().parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mv_downloader.cli import main  # noqa: E402
from mv_downloader.compat import (  # noqa: E402,F401
    download_audio_from_video,
    download_batch,
    download_clip,
    download_compressed_video,
    download_music,
    download_parallel,
    download_playlist,
    download_preview,
    download_subtitles,
    download_subtitles_multilang,
    download_thumbnail,
    download_video,
    download_video_advanced,
    download_video_chunked,
    download_video_custom_quality,
    download_video_with_subs,
    download_with_speed_limit,
    install_requirements,
    list_formats,
    load_config,
    save_config,
    scheduled_download,
    search_videos,
)
from mv_downloader.menu import interactive_menu  # noqa: E402,F401

if __name__ == "__main__":
    if len(sys.argv) == 1:
        interactive_menu()
    else:
        raise SystemExit(main())
