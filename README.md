# Hukam YT MP3 Downloader Pro v2.0.0

[![GitHub Release](https://img.shields.io/github/v/release/hellohukam/yt-audio-extractor-gui?color=10b981&logo=github)](https://github.com/hellohukam/yt-audio-extractor-gui/releases)
[![Platform](https://img.shields.io/badge/platform-Windows%20x64-6366f1.svg)](https://github.com/hellohukam/yt-audio-extractor-gui/releases)
[![License](https://img.shields.io/badge/license-MIT-10b981.svg)](LICENSE)

A resilient, modern Windows desktop application powered by `yt-dlp` and FFmpeg to download single or bulk YouTube links as high-bitrate MP3 files — featuring automatic multi-client fallback (`PC/Web → Android VR/TV → iOS/Safari → Android/MWeb → TV/Embedded`), custom cookies editor, `.txt` bulk import/export, and flexible pre- or post-download save workflows.

Built by **[Hukam Labs](https://labs.likehukam.com/)**.

---

## Direct Download (Windows x64)

- **Portable Executable (No Install):** [Download `HukamYTMP3Downloader.exe`](https://github.com/hellohukam/yt-audio-extractor-gui/releases/download/v2.0.0/HukamYTMP3Downloader.exe)
- **Windows Setup Installer:** [Download `HukamYTMP3Downloader-Setup-v2.0.0.exe`](https://github.com/hellohukam/yt-audio-extractor-gui/releases/download/v2.0.0/HukamYTMP3Downloader-Setup-v2.0.0.exe)

> **Zero-Setup FFmpeg:** If FFmpeg is not already installed on your PC, the app automatically downloads a portable FFmpeg engine on first run — no manual PATH setup required.

---

## Key Features (v2.0.0)

- **Bulk YouTube Links & `.txt` Import/Export**: Paste dozens of YouTube links (videos, Shorts, Music, playlists) or import a `.txt` list with automatic deduplication and comment/invalid-line filtering.
- **Multi-Backend Automatic Fallback**: Never get stuck on YouTube client errors. If the PC/Web client fails, the engine automatically falls back through:
  1. `PC / Web` (default)
  2. `Android VR / TV`
  3. `iOS / Safari`
  4. `Android / Mobile Web`
  5. `TV / Embedded` (relaxed format selector)
- **Dedicated Custom Cookies Manager**:
  - **None (Auto)** — works out of the box for public videos
  - **Custom Cookies (Paste)** — paste raw Netscape cookies directly inside the app with built-in format validation
  - **Custom `cookies.txt` File** — browse and load any exported cookie file
  - **Browser Cookies** — Chrome, Edge, Firefox, Brave, Opera (with automatic fallback if the browser SQLite DB is locked on Windows)
- **Flexible Save Workflow (Before or After Download)**:
  - Pick your output folder upfront, OR enable **"Ask where to save before starting"**
  - Enable **"Download first, then ask where to save all MP3s"** to stage a batch and save/move all finished MP3s to a chosen folder once complete
  - One-click **"Save All MP3s To..."** and **"Save All as ZIP"** after any batch
- **High-Fidelity MP3 Output**: Select `320`, `256`, `192`, or `128 kbps`, with optional ID3 metadata and cover art embedding (auto-recovers if a thumbnail fails to embed).
- **Live Queue & One-Click Retry Failed**: Per-track progress cards showing title, active backend client, status badge, and instant **Retry Failed** for partial batches.

---

## Running from Source

```bash
git clone https://github.com/hellohukam/yt-audio-extractor-gui.git
cd yt-audio-extractor-gui
pip install -r requirements.txt
python src/main.py
```

## Building from Source

```bash
pyinstaller --clean --noconfirm HukamYTDownloader.spec
```

The standalone executable will be generated at `dist/HukamYTMP3Downloader.exe`.

---

## License & Author

Developed and maintained by **Waleed Ahmad ("Hukam")** — [Hukam Labs](https://labs.likehukam.com/) (`hellohukam`). Released under the MIT License.
