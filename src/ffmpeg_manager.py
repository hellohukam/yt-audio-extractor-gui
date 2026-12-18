"""FFmpeg discovery and automatic self-healing downloader for Windows."""

from __future__ import annotations

import os
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Optional

from config import BIN_DIR, get_app_root

# Compact, reliable static Windows FFmpeg release archive (gyan.dev essentials)
FFMPEG_WIN_ZIP_URLS = [
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
]


def _candidate_dirs() -> list[Path]:
    dirs: list[Path] = []
    # 1. PyInstaller _MEIPASS bundle directory
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.append(Path(meipass) / "bin")
        dirs.append(Path(meipass))
    # 2. Directory next to executable / project root
    root = get_app_root()
    dirs.append(root / "bin")
    dirs.append(root)
    # 3. Per-user AppData bin directory
    dirs.append(BIN_DIR)
    return dirs


def find_ffmpeg() -> Optional[str]:
    """Return absolute path to ffmpeg executable, or None if unavailable."""
    exe_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"

    for folder in _candidate_dirs():
        candidate = folder / exe_name
        if candidate.is_file() and candidate.stat().st_size > 100_000:
            return str(candidate)

    # Check system PATH
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    # Check WinGet / common Windows install locations as fallback
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            winget_root = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
            if winget_root.exists():
                for found in winget_root.rglob("ffmpeg.exe"):
                    if found.is_file():
                        return str(found)

    return None


def get_ffmpeg_location() -> Optional[str]:
    """Return the directory containing ffmpeg (preferred by yt-dlp's ffmpeg_location)."""
    ffmpeg_path = find_ffmpeg()
    if ffmpeg_path:
        return str(Path(ffmpeg_path).resolve().parent)
    return None


def ensure_ffmpeg(
    log_cb: Optional[Callable[[str], None]] = None,
    progress_cb: Optional[Callable[[float], None]] = None,
) -> str:
    """
    Ensure ffmpeg is available. If not installed, automatically download a
    static Windows build into %LOCALAPPDATA%/HukamYTMP3/bin.
    """
    existing = find_ffmpeg()
    if existing:
        return str(Path(existing).resolve().parent)

    BIN_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = BIN_DIR / "ffmpeg_download.zip"

    last_error: Optional[Exception] = None
    for url in FFMPEG_WIN_ZIP_URLS:
        try:
            if log_cb:
                log_cb(f"[FFmpeg] Downloading portable FFmpeg engine from {url}...")

            req = urllib.request.Request(
                url,
                headers={"User-Agent": "HukamYTMP3/2.0 (+https://labs.likehukam.com)"},
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                total = int(resp.headers.get("Content-Length", "0") or 0)
                downloaded = 0
                chunk_size = 256 * 1024
                with open(zip_path, "wb") as f:
                    while True:
                        chunk = resp.read(chunk_size)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0 and progress_cb:
                            progress_cb(min(100.0, (downloaded / total) * 100.0))

            if log_cb:
                log_cb("[FFmpeg] Extracting ffmpeg.exe and ffprobe.exe...")

            extracted_ffmpeg = False
            with zipfile.ZipFile(zip_path, "r") as zf:
                for member in zf.namelist():
                    lower = member.lower()
                    if lower.endswith("/ffmpeg.exe") or lower == "ffmpeg.exe":
                        with zf.open(member) as src, open(BIN_DIR / "ffmpeg.exe", "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        extracted_ffmpeg = True
                    elif lower.endswith("/ffprobe.exe") or lower == "ffprobe.exe":
                        with zf.open(member) as src, open(BIN_DIR / "ffprobe.exe", "wb") as dst:
                            shutil.copyfileobj(src, dst)

            try:
                zip_path.unlink(missing_ok=True)
            except OSError:
                pass

            if extracted_ffmpeg and (BIN_DIR / "ffmpeg.exe").exists():
                if log_cb:
                    log_cb(f"[FFmpeg] Ready at {BIN_DIR}")
                return str(BIN_DIR)

        except Exception as exc:
            last_error = exc
            if log_cb:
                log_cb(f"[FFmpeg] Mirror failed ({exc}), trying next mirror...")
            try:
                zip_path.unlink(missing_ok=True)
            except OSError:
                pass

    raise RuntimeError(
        f"FFmpeg is required for MP3 conversion and automatic download failed: {last_error}"
    )
