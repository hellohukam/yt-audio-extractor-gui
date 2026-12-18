"""Resilient multi-backend yt-dlp MP3 download engine with automatic client fallback."""

from __future__ import annotations

import os
import re
import shutil
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import yt_dlp

from config import AppSettings, CUSTOM_COOKIES_FILE
from ffmpeg_manager import ensure_ffmpeg


class DownloadCancelledError(Exception):
    """Raised internally when the user cancels an active download."""


@dataclass
class FallbackStrategy:
    key: str
    label: str
    player_clients: Optional[List[str]]
    use_cookies: bool
    format_selector: str = "bestaudio/best"


FALLBACK_STRATEGIES: List[FallbackStrategy] = [
    FallbackStrategy(
        key="web",
        label="PC / Web",
        player_clients=None,  # yt-dlp default web/pc client
        use_cookies=True,
        format_selector="bestaudio/best",
    ),
    FallbackStrategy(
        key="android_vr",
        label="Android VR / TV",
        player_clients=["android_vr", "tv_embedded"],
        use_cookies=False,
        format_selector="bestaudio/best",
    ),
    FallbackStrategy(
        key="ios",
        label="iOS / Safari",
        player_clients=["ios", "web_safari"],
        use_cookies=False,
        format_selector="bestaudio/best",
    ),
    FallbackStrategy(
        key="android",
        label="Android / MWeb",
        player_clients=["android", "mweb"],
        use_cookies=False,
        format_selector="bestaudio/best",
    ),
    FallbackStrategy(
        key="tv_relaxed",
        label="TV / Embedded",
        player_clients=["tv", "web_embedded", "web"],
        use_cookies=True,
        format_selector="bestaudio[ext=m4a]/bestaudio/best",
    ),
]


@dataclass
class DownloadItemResult:
    index: int
    url: str
    title: str = ""
    status: str = "queued"  # queued, downloading, converting, done, failed, cancelled
    progress: float = 0.0
    client_used: str = ""
    output_paths: List[str] = field(default_factory=list)
    error: str = ""


COOKIE_LOCK_HINTS = (
    "could not copy",
    "dpapi",
    "failed to decrypt",
    "database is locked",
    "permission denied",
    "cannot access the file",
    "cookie database",
)

PERMANENT_ERROR_HINTS = (
    "video unavailable",
    "private video",
    "this video has been removed",
    "account associated with this video has been terminated",
    "is not a valid url",
    "unsupported url",
)


def _is_cookie_lock_error(msg: str) -> bool:
    low = msg.lower()
    return any(hint in low for hint in COOKIE_LOCK_HINTS)


def _is_permanent_error(msg: str) -> bool:
    low = msg.lower()
    return any(hint in low for hint in PERMANENT_ERROR_HINTS)


def _clean_ansi(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text or "")


def resolve_cookie_config(settings: AppSettings) -> Tuple[str, Optional[str]]:
    """
    Resolve active cookie mode to (mode, value):
      - ("none", None)
      - ("file", "/path/to/cookies.txt")
      - ("browser", "chrome")
    """
    mode = (settings.cookie_mode or "none").lower()
    if mode == "custom_paste":
        if CUSTOM_COOKIES_FILE.exists() and CUSTOM_COOKIES_FILE.stat().st_size > 0:
            return "file", str(CUSTOM_COOKIES_FILE)
        return "none", None
    if mode == "custom_file":
        path = (settings.cookie_file_path or "").strip()
        if path and Path(path).is_file():
            return "file", path
        return "none", None
    if mode == "browser":
        browser = (settings.cookie_browser or "chrome").strip().lower()
        return "browser", browser
    return "none", None


class DownloadEngine:
    """Thread-safe batch MP3 downloader with multi-client fallback and hooks."""

    def __init__(
        self,
        settings: AppSettings,
        log_cb: Callable[[str, str], None],
        item_cb: Callable[[DownloadItemResult], None],
        cancel_event: threading.Event,
    ) -> None:
        self.settings = settings
        self.log_cb = log_cb  # (level, message)
        self.item_cb = item_cb
        self.cancel_event = cancel_event
        self.ffmpeg_dir: Optional[str] = None

    def _log(self, level: str, msg: str) -> None:
        self.log_cb(level, _clean_ansi(msg))

    def prepare_ffmpeg(self) -> str:
        """Ensure FFmpeg is ready before starting batch downloads."""
        if self.ffmpeg_dir:
            return self.ffmpeg_dir

        def on_ff_log(m: str) -> None:
            self._log("info", m)

        self.ffmpeg_dir = ensure_ffmpeg(log_cb=on_ff_log)
        return self.ffmpeg_dir

    def download_single(
        self,
        index: int,
        url: str,
        target_dir: str,
    ) -> DownloadItemResult:
        """Download one URL (or playlist if enabled) with automatic client fallback."""
        item = DownloadItemResult(index=index, url=url, status="downloading", progress=0.0)
        self.item_cb(item)

        os.makedirs(target_dir, exist_ok=True)
        ffmpeg_dir = self.prepare_ffmpeg()

        cookie_type, cookie_value = resolve_cookie_config(self.settings)
        strategies = (
            FALLBACK_STRATEGIES if self.settings.fallback_enabled else [FALLBACK_STRATEGIES[0]]
        )

        # If user explicitly supplied a cookie file, also allow a web+cookies retry
        # before cookieless mobile clients, and skip browser cookies automatically if locked.
        browser_cookies_broken = False
        last_error = ""

        for s_idx, strategy in enumerate(strategies):
            if self.cancel_event.is_set():
                item.status = "cancelled"
                item.error = "Cancelled by user"
                self.item_cb(item)
                return item

            effective_cookie_type = cookie_type if strategy.use_cookies else "none"
            effective_cookie_val = cookie_value if strategy.use_cookies else None

            if effective_cookie_type == "browser" and browser_cookies_broken:
                effective_cookie_type = "none"
                effective_cookie_val = None

            item.client_used = strategy.label
            item.status = "downloading"
            item.progress = 0.0
            self.item_cb(item)

            if s_idx == 0:
                self._log("info", f"[{index + 1}] Starting ({strategy.label}): {url}")
            else:
                self._log("warn", f"[{index + 1}] Falling back to {strategy.label} backend...")

            try:
                files, title = self._run_ytdlp_attempt(
                    item=item,
                    url=url,
                    target_dir=target_dir,
                    ffmpeg_dir=ffmpeg_dir,
                    strategy=strategy,
                    cookie_type=effective_cookie_type,
                    cookie_value=effective_cookie_val,
                    embed_thumb=self.settings.embed_thumbnail,
                )
                item.title = title or item.title or url
                item.output_paths = files
                item.progress = 100.0
                item.status = "done"
                item.error = ""
                self.item_cb(item)
                self._log(
                    "success",
                    f"[{index + 1}] Saved ({strategy.label}): {item.title} ({len(files)} MP3)",
                )
                return item

            except DownloadCancelledError:
                item.status = "cancelled"
                item.error = "Cancelled by user"
                self.item_cb(item)
                return item

            except Exception as exc:
                err_text = _clean_ansi(str(exc))
                last_error = err_text

                # If thumbnail embedding caused a post-processing hiccup, retry same client without thumbnail
                if self.settings.embed_thumbnail and (
                    "embedthumbnail" in err_text.lower() or "thumbnail" in err_text.lower()
                ):
                    self._log("warn", f"[{index + 1}] Thumbnail embed failed, retrying audio-only MP3...")
                    try:
                        files, title = self._run_ytdlp_attempt(
                            item=item,
                            url=url,
                            target_dir=target_dir,
                            ffmpeg_dir=ffmpeg_dir,
                            strategy=strategy,
                            cookie_type=effective_cookie_type,
                            cookie_value=effective_cookie_val,
                            embed_thumb=False,
                        )
                        item.title = title or item.title or url
                        item.output_paths = files
                        item.progress = 100.0
                        item.status = "done"
                        item.error = ""
                        self.item_cb(item)
                        self._log("success", f"[{index + 1}] Saved ({strategy.label}): {item.title}")
                        return item
                    except DownloadCancelledError:
                        item.status = "cancelled"
                        item.error = "Cancelled by user"
                        self.item_cb(item)
                        return item
                    except Exception as inner_exc:
                        last_error = _clean_ansi(str(inner_exc))

                if effective_cookie_type == "browser" and _is_cookie_lock_error(err_text):
                    browser_cookies_broken = True
                    self._log(
                        "warn",
                        f"[{index + 1}] Browser cookies locked/inaccessible (close browser or use Custom Cookies). Continuing with fallback backends...",
                    )
                    continue

                self._log("warn", f"[{index + 1}] {strategy.label} failed: {err_text[:220]}")

                # Do not waste time retrying permanently removed/invalid URLs unless auth cookies might help
                if _is_permanent_error(err_text) and "private" not in err_text.lower():
                    break

        item.status = "failed"
        item.error = last_error or "All backends failed"
        self.item_cb(item)
        self._log("error", f"[{index + 1}] Failed: {url} — {item.error[:240]}")
        return item

    def _run_ytdlp_attempt(
        self,
        item: DownloadItemResult,
        url: str,
        target_dir: str,
        ffmpeg_dir: str,
        strategy: FallbackStrategy,
        cookie_type: str,
        cookie_value: Optional[str],
        embed_thumb: bool,
    ) -> Tuple[List[str], str]:
        collected_files: List[str] = []
        last_title = item.title

        class _Logger:
            def debug(self, msg: str) -> None:
                pass

            def info(self, msg: str) -> None:
                pass

            def warning(self_l, msg: str) -> None:
                clean = _clean_ansi(msg)
                # Suppress noisy benign yt-dlp hints
                if "skipping" in clean.lower() and "client" in clean.lower():
                    return
                self._log("warn", f"yt-dlp: {clean}")

            def error(self_l, msg: str) -> None:
                # Handled via exception catch to avoid duplicate spam
                pass

        def progress_hook(d: Dict) -> None:
            nonlocal last_title
            if self.cancel_event.is_set():
                raise DownloadCancelledError("Cancelled by user")

            info = d.get("info_dict") or {}
            if info.get("title"):
                last_title = info["title"]
                item.title = last_title

            status = d.get("status")
            if status == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                downloaded = d.get("downloaded_bytes") or 0
                if total > 0:
                    pct = min(95.0, (downloaded / total) * 95.0)
                else:
                    pct_str = _clean_ansi(d.get("_percent_str", "0")).replace("%", "").strip()
                    try:
                        pct = min(95.0, float(pct_str) * 0.95)
                    except ValueError:
                        pct = item.progress
                item.status = "downloading"
                item.progress = pct
                self.item_cb(item)
            elif status == "finished":
                item.status = "converting"
                item.progress = 96.0
                self.item_cb(item)

        def postprocessor_hook(d: Dict) -> None:
            if self.cancel_event.is_set():
                raise DownloadCancelledError("Cancelled by user")
            if d.get("status") == "finished":
                info = d.get("info_dict") or {}
                fp = info.get("filepath") or d.get("filepath")
                if fp and fp.lower().endswith(".mp3") and os.path.isfile(fp):
                    if fp not in collected_files:
                        collected_files.append(fp)

        postprocessors: List[Dict] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": str(self.settings.bitrate or "320"),
            }
        ]
        if self.settings.embed_metadata:
            postprocessors.append({"key": "FFmpegMetadata", "add_metadata": True})
        if embed_thumb:
            postprocessors.append({"key": "EmbedThumbnail"})

        ydl_opts: Dict = {
            "format": strategy.format_selector,
            "outtmpl": os.path.join(target_dir, "%(title).140B.%(ext)s"),
            "ffmpeg_location": ffmpeg_dir,
            "postprocessors": postprocessors,
            "writethumbnail": bool(embed_thumb),
            "noplaylist": not bool(self.settings.allow_playlists),
            "restrictfilenames": False,
            "windowsfilenames": True,
            "retries": 5,
            "fragment_retries": 5,
            "extractor_retries": 3,
            "socket_timeout": 30,
            "nocheckcertificate": False,
            "quiet": True,
            "no_warnings": False,
            "overwrites": False,
            "continuedl": True,
            "js_runtimes": {"deno": {}, "node": {}, "bun": {}, "quickjs": {}},
            "logger": _Logger(),
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [postprocessor_hook],
        }

        if strategy.player_clients:
            ydl_opts["extractor_args"] = {
                "youtube": {
                    "player_client": strategy.player_clients,
                }
            }

        if cookie_type == "file" and cookie_value:
            ydl_opts["cookiefile"] = cookie_value
        elif cookie_type == "browser" and cookie_value:
            ydl_opts["cookiesfrombrowser"] = (cookie_value,)

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if info:
                if info.get("title"):
                    last_title = info["title"]
                # Fallback path discovery if postprocessor hook didn't capture it
                if not collected_files:
                    entries = info.get("entries") if "entries" in info else [info]
                    for entry in entries or []:
                        if not entry:
                            continue
                        base = Path(ydl.prepare_filename(entry)).with_suffix(".mp3")
                        if base.is_file() and str(base) not in collected_files:
                            collected_files.append(str(base))

        # Clean up any leftover thumbnail files yt-dlp may leave on edge cases
        for fp in collected_files:
            stem = Path(fp).with_suffix("")
            for ext in (".webp", ".jpg", ".jpeg", ".png"):
                thumb_file = Path(f"{stem}{ext}")
                if thumb_file.exists():
                    try:
                        thumb_file.unlink()
                    except OSError:
                        pass

        if not collected_files:
            raise RuntimeError("Download finished but no MP3 file was produced.")

        return collected_files, last_title


def export_mp3_files(files: List[str], destination_dir: str, move: bool = False) -> Tuple[int, List[str]]:
    """Copy or move downloaded MP3 files to a user-selected destination folder."""
    dest = Path(destination_dir)
    dest.mkdir(parents=True, exist_ok=True)
    saved: List[str] = []

    for src_str in files:
        src = Path(src_str)
        if not src.is_file():
            continue
        target = dest / src.name
        if src.resolve() == target.resolve():
            saved.append(str(target))
            continue

        # Avoid silent overwrite if a different file with the same name exists
        counter = 1
        while target.exists():
            target = dest / f"{src.stem} ({counter}){src.suffix}"
            counter += 1

        if move:
            shutil.move(str(src), str(target))
        else:
            shutil.copy2(str(src), str(target))
        saved.append(str(target))

    return len(saved), saved


def export_mp3_zip(files: List[str], zip_path: str) -> int:
    """Bundle all downloaded MP3 files into a single ZIP archive."""
    count = 0
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
        used_names: set[str] = set()
        for src_str in files:
            src = Path(src_str)
            if not src.is_file():
                continue
            arcname = src.name
            counter = 1
            while arcname in used_names:
                arcname = f"{src.stem} ({counter}){src.suffix}"
                counter += 1
            used_names.add(arcname)
            zf.write(src, arcname=arcname)
            count += 1
    return count
