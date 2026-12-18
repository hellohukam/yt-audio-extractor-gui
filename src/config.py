"""Application metadata, paths, persistent settings, and custom cookies helpers."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Tuple

APP_NAME = "Hukam YT MP3 Downloader Pro"
APP_SHORT_NAME = "HukamYTMP3"
APP_VERSION = "2.0.0"
APP_AUTHOR = "Hukam Labs"
APP_REPO_URL = "https://github.com/hellohukam/yt-audio-extractor-gui"
APP_WEBSITE_URL = "https://labs.likehukam.com/"


def get_app_root() -> Path:
    """Return directory containing executable (frozen) or project root (dev)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_data_dir() -> Path:
    """Return writable per-user AppData directory for settings, staging, and bins."""
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if base:
        data_dir = Path(base) / APP_SHORT_NAME
    else:
        data_dir = Path.home() / f".{APP_SHORT_NAME.lower()}"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_default_music_dir() -> Path:
    """Return sensible default folder for saved MP3 files."""
    music = Path.home() / "Music" / "Hukam YT MP3"
    try:
        music.mkdir(parents=True, exist_ok=True)
        return music
    except OSError:
        fallback = get_data_dir() / "downloads"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


DATA_DIR = get_data_dir()
SETTINGS_FILE = DATA_DIR / "settings.json"
CUSTOM_COOKIES_FILE = DATA_DIR / "custom_cookies.txt"
STAGING_DIR = DATA_DIR / "staging"
BIN_DIR = DATA_DIR / "bin"


@dataclass
class AppSettings:
    output_dir: str = ""
    ask_before_download: bool = False
    stage_then_save: bool = False
    bitrate: str = "320"
    allow_playlists: bool = False
    embed_metadata: bool = True
    embed_thumbnail: bool = True
    cookie_mode: str = "none"  # "none", "custom_file", "custom_paste", "browser"
    cookie_file_path: str = ""
    cookie_browser: str = "chrome"
    fallback_enabled: bool = True
    max_workers: int = 2

    def __post_init__(self) -> None:
        if not self.output_dir:
            self.output_dir = str(get_default_music_dir())


def load_settings() -> AppSettings:
    """Load persisted settings or return defaults on first run / corrupt file."""
    if SETTINGS_FILE.exists():
        try:
            raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            valid_keys = {f.name for f in AppSettings.__dataclass_fields__.values()}
            filtered = {k: v for k, v in raw.items() if k in valid_keys}
            return AppSettings(**filtered)
        except Exception:
            pass
    return AppSettings()


def save_settings(settings: AppSettings) -> None:
    """Persist settings to JSON safely."""
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(
            json.dumps(asdict(settings), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass


def normalize_and_save_custom_cookies(raw_text: str) -> Tuple[bool, str, Path]:
    """
    Validate and save pasted Netscape-format cookies to CUSTOM_COOKIES_FILE.

    Returns (is_valid, message, file_path).
    """
    text = raw_text.strip()
    if not text:
        if CUSTOM_COOKIES_FILE.exists():
            try:
                CUSTOM_COOKIES_FILE.unlink()
            except OSError:
                pass
        return False, "Cookie text is empty.", CUSTOM_COOKIES_FILE

    lines = [line.rstrip("\r") for line in text.splitlines()]
    cookie_rows = 0
    has_header = False

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("# Netscape HTTP Cookie File") or stripped.startswith("# HTTP Cookie File"):
            has_header = True
            continue
        if stripped.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 7:
            cookie_rows += 1

    if cookie_rows == 0:
        return (
            False,
            "No valid Netscape cookie rows found. Export cookies in Netscape (.txt) format with tab-separated columns.",
            CUSTOM_COOKIES_FILE,
        )

    output_lines = []
    if not has_header:
        output_lines.append("# Netscape HTTP Cookie File")
    output_lines.extend(lines)

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CUSTOM_COOKIES_FILE.write_text("\n".join(output_lines) + "\n", encoding="utf-8")
    return True, f"Saved {cookie_rows} cookie entries to custom_cookies.txt.", CUSTOM_COOKIES_FILE


def read_custom_cookies() -> str:
    """Return saved custom cookies text if present."""
    if CUSTOM_COOKIES_FILE.exists():
        try:
            return CUSTOM_COOKIES_FILE.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
    return ""
