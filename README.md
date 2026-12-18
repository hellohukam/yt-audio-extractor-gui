# Hukam YT MP3 Downloader Pro v2.0.0 (Rust + Tauri)

[![GitHub Release](https://img.shields.io/github/v/release/hellohukam/yt-audio-extractor-gui?color=10b981&logo=github)](https://github.com/hellohukam/yt-audio-extractor-gui/releases)
[![Stack](https://img.shields.io/badge/stack-Rust%20%2B%20Tauri%20v2-f97316.svg)](https://tauri.app/)
[![Platform](https://img.shields.io/badge/platform-Windows%20x64-6366f1.svg)](https://github.com/hellohukam/yt-audio-extractor-gui/releases)
[![License](https://img.shields.io/badge/license-MIT-10b981.svg)](LICENSE)

An ultra-fast, lightweight **Rust + Tauri v2** Windows desktop application powered by `yt-dlp` and FFmpeg to download single or bulk YouTube links as high-bitrate MP3 files — featuring 1-click `yt-dlp -U` auto-updates, automatic multi-client fallback (`PC/Web → Android VR/TV → iOS/Safari → Android/MWeb → TV/Embedded`), custom cookies editor, `.txt` bulk import/export, and flexible pre- or post-download save workflows.

Built by **[Hukam Labs](https://labs.likehukam.com/)**.

---

## Direct Download (Windows x64)

- **Portable Executable (No Install):** [Download `HukamYTMP3Downloader.exe`](https://github.com/hellohukam/yt-audio-extractor-gui/releases/download/v2.0.0/HukamYTMP3Downloader.exe)
- **Windows NSIS Setup Installer:** [Download `HukamYTMP3Downloader-Setup-v2.0.0.exe`](https://github.com/hellohukam/yt-audio-extractor-gui/releases/download/v2.0.0/HukamYTMP3Downloader-Setup-v2.0.0.exe)

> **Zero-Setup Engines:** If `yt-dlp.exe` or `ffmpeg.exe` is not already installed on your PC, the Rust backend automatically downloads and configures them into `%LOCALAPPDATA%\HukamYTMP3\bin` on first run. Click **Update yt-dlp** in the header anytime to run `yt-dlp -U` without rebuilding the app.

---

## Key Features (v2.0.0 — Rust + Tauri Rebuild)

- **Ultra-Fast Native Rust + Tauri v2 Binary**: Instant startup, tiny memory footprint, crisp dark technical UI, and zero black console windows on Windows.
- **1-Click `yt-dlp` Auto-Updater (`yt-dlp -U`)**: Startup version check + header **Update yt-dlp** button so YouTube extractor updates never require a full app reinstall.
- **Multi-Backend Automatic Fallback**: If the PC/Web client fails, each URL automatically falls back across:
  1. `PC / Web` (default + EJS JS challenge support)
  2. `Android VR / TV`
  3. `iOS / Safari`
  4. `Android / Mobile Web`
  5. `TV / Embedded` (relaxed format selector)
- **Bulk YouTube Links & `.txt` Import/Export**: Paste single or bulk YouTube URLs (videos, Shorts, Music, playlists) or import/export `.txt` files with automatic deduplication and invalid-line filtering.
- **Dedicated Custom Cookies Manager**:
  - **None (Auto)** — default for public videos
  - **Paste Custom Cookies** — raw Netscape cookies with built-in 7-column validation
  - **Custom `cookies.txt` File** — browse and load any exported cookie file
  - **Browser Cookies** — Chrome, Edge, Firefox, Brave, Opera (auto-recovers if browser cookie DB is locked on Windows)
- **Flexible Save Workflow (Before or After Download)**:
  - Pick an output folder upfront, OR enable **"Ask where to save before starting"**
  - Enable **"Download first, then ask where to save all MP3s"** to stage a batch and save/move all finished MP3s once complete
  - One-click **"Save All MP3s To..."** and **"Save All as ZIP"** after any batch
- **High-Fidelity MP3 Output**: `320`, `256`, `192`, or `128 kbps`, with optional ID3 metadata and cover art embedding (auto-recovers if a thumbnail fails to embed).

---

## Building from Source

### Prerequisites
- Rust (stable) & Cargo
- Node.js 20+
- Visual Studio 2022 C++ Build Tools & WebView2 (Windows)

```bash
git clone https://github.com/hellohukam/yt-audio-extractor-gui.git
cd yt-audio-extractor-gui
npm install
npm run tauri build
```

---

## License & Author

Developed and maintained by **Waleed Ahmad ("Hukam")** — [Hukam Labs](https://labs.likehukam.com/) (`hellohukam`). Released under the MIT License.
