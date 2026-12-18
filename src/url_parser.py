"""YouTube URL parser, cleaner, deduplicator, and .txt bulk loader."""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Tuple
from urllib.parse import urlparse

YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}

URL_REGEX = re.compile(r"https?://[^\s<>\"'\]\)]+", re.IGNORECASE)


def is_youtube_url(url: str) -> bool:
    """Return True if url points to a supported YouTube domain."""
    try:
        parsed = urlparse(url.strip())
        if parsed.scheme not in ("http", "https"):
            return False
        host = (parsed.hostname or "").lower()
        return host in YOUTUBE_HOSTS or host.endswith(".youtube.com")
    except Exception:
        return False


def extract_urls_from_text(raw_text: str) -> Tuple[List[str], List[str]]:
    """
    Extract unique YouTube URLs from arbitrary multi-line text or a .txt file.

    Returns (valid_urls, ignored_lines).
    """
    valid: List[str] = []
    seen: set[str] = set()
    ignored: List[str] = []

    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue

        matches = URL_REGEX.findall(line)
        if not matches:
            # Handle bare youtube links without scheme (e.g. youtu.be/xxx or youtube.com/watch?v=...)
            if any(h in line.lower() for h in ("youtube.com/", "youtu.be/")):
                candidate = "https://" + line.lstrip("/")
                matches = [candidate]

        found_valid_in_line = False
        for candidate in matches:
            cleaned = candidate.rstrip(".,;)")
            if is_youtube_url(cleaned):
                found_valid_in_line = True
                if cleaned not in seen:
                    seen.add(cleaned)
                    valid.append(cleaned)

        if not found_valid_in_line:
            ignored.append(line)

    return valid, ignored


def load_urls_from_txt(file_path: str | Path) -> Tuple[List[str], List[str]]:
    """Read a .txt file and extract valid unique YouTube URLs."""
    text = Path(file_path).read_text(encoding="utf-8", errors="replace")
    return extract_urls_from_text(text)


def save_urls_to_txt(file_path: str | Path, urls: List[str]) -> None:
    """Export a list of URLs to a clean .txt file (one per line)."""
    header = "# Hukam YT MP3 Downloader Pro — Bulk YouTube Links\n"
    content = header + "\n".join(urls) + ("\n" if urls else "")
    Path(file_path).write_text(content, encoding="utf-8")
