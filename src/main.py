"""Hukam YT MP3 Downloader Pro v2.0.0 — Modern Resilient Desktop App."""

from __future__ import annotations

import concurrent.futures
import os
import queue
import sys
import threading
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Dict, List, Optional

import customtkinter as ctk
import yt_dlp

# Ensure src/ is importable both in dev and PyInstaller frozen mode
SRC_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from config import (
    APP_AUTHOR,
    APP_NAME,
    APP_REPO_URL,
    APP_VERSION,
    APP_WEBSITE_URL,
    CUSTOM_COOKIES_FILE,
    STAGING_DIR,
    AppSettings,
    get_app_root,
    load_settings,
    normalize_and_save_custom_cookies,
    read_custom_cookies,
    save_settings,
)
from downloader import (
    DownloadEngine,
    DownloadItemResult,
    export_mp3_files,
    export_mp3_zip,
)
from ffmpeg_manager import ensure_ffmpeg, find_ffmpeg
from url_parser import extract_urls_from_text, load_urls_from_txt, save_urls_to_txt

# Theme palette (Hukam Labs dark technical aesthetic)
BG_APP = "#0b0f17"
BG_PANEL = "#121826"
BG_CARD = "#171f30"
BG_INPUT = "#0f1522"
BORDER_SUBTLE = "#253047"
TEXT_PRIMARY = "#f1f5f9"
TEXT_MUTED = "#94a3b8"
ACCENT_EMERALD = "#10b981"
ACCENT_EMERALD_HOVER = "#059669"
ACCENT_INDIGO = "#6366f1"
ACCENT_INDIGO_HOVER = "#4f46e5"
ACCENT_AMBER = "#f59e0b"
ACCENT_RED = "#ef4444"
ACCENT_RED_HOVER = "#dc2626"

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


class QueueRowWidget(ctk.CTkFrame):
    """Compact live progress row for a single YouTube URL in the batch queue."""

    def __init__(self, master, index: int, url: str) -> None:
        super().__init__(
            master,
            fg_color=BG_CARD,
            corner_radius=10,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        self.index = index
        self.url = url

        self.grid_columnconfigure(0, weight=1)

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 4))
        top.grid_columnconfigure(0, weight=1)

        self.lbl_title = ctk.CTkLabel(
            top,
            text=f"#{index + 1}  {url}",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color=TEXT_PRIMARY,
            anchor="w",
        )
        self.lbl_title.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.lbl_client = ctk.CTkLabel(
            top,
            text="",
            font=ctk.CTkFont(family="Consolas", size=10),
            text_color=TEXT_MUTED,
            fg_color="#1e293b",
            corner_radius=6,
            padx=8,
            pady=2,
        )
        self.lbl_client.grid(row=0, column=1, padx=(0, 6))
        self.lbl_client.grid_remove()

        self.lbl_status = ctk.CTkLabel(
            top,
            text="QUEUED",
            font=ctk.CTkFont(family="Consolas", size=10, weight="bold"),
            text_color="#cbd5e1",
            fg_color="#334155",
            corner_radius=6,
            padx=8,
            pady=2,
        )
        self.lbl_status.grid(row=0, column=2)

        bottom = ctk.CTkFrame(self, fg_color="transparent")
        bottom.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 8))
        bottom.grid_columnconfigure(0, weight=1)

        self.progress_bar = ctk.CTkProgressBar(
            bottom,
            height=6,
            fg_color="#1e293b",
            progress_color=ACCENT_EMERALD,
        )
        self.progress_bar.set(0.0)
        self.progress_bar.grid(row=0, column=0, sticky="ew", padx=(0, 10))

        self.lbl_pct = ctk.CTkLabel(
            bottom,
            text="0%",
            font=ctk.CTkFont(family="Consolas", size=11),
            text_color=TEXT_MUTED,
            width=42,
            anchor="e",
        )
        self.lbl_pct.grid(row=0, column=1)

    def update_state(self, item: DownloadItemResult) -> None:
        display_name = item.title.strip() if item.title else item.url
        if len(display_name) > 78:
            display_name = display_name[:75] + "..."
        self.lbl_title.configure(text=f"#{self.index + 1}  {display_name}")

        if item.client_used:
            self.lbl_client.configure(text=item.client_used)
            self.lbl_client.grid()

        pct = max(0.0, min(100.0, item.progress))
        self.progress_bar.set(pct / 100.0)
        self.lbl_pct.configure(text=f"{int(pct)}%")

        status_styles = {
            "queued": ("QUEUED", "#cbd5e1", "#334155", ACCENT_INDIGO),
            "downloading": ("DOWNLOADING", "#e0e7ff", "#3730a3", ACCENT_INDIGO),
            "converting": ("MP3 CONVERT", "#fef3c7", "#92400e", ACCENT_AMBER),
            "done": ("SAVED MP3", "#d1fae5", "#065f46", ACCENT_EMERALD),
            "failed": ("FAILED", "#fee2e2", "#991b1b", ACCENT_RED),
            "cancelled": ("CANCELLED", "#e2e8f0", "#475569", "#64748b"),
        }
        text, fg_txt, bg_badge, bar_col = status_styles.get(
            item.status, ("QUEUED", "#cbd5e1", "#334155", ACCENT_INDIGO)
        )
        self.lbl_status.configure(text=text, text_color=fg_txt, fg_color=bg_badge)
        self.progress_bar.configure(progress_color=bar_col)


class HukamYTMP3App(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_NAME} v{APP_VERSION}")
        self.geometry("1040x740")
        self.minsize(920, 660)
        self.configure(fg_color=BG_APP)

        self._apply_icon()

        self.settings: AppSettings = load_settings()
        self.ui_queue: queue.Queue = queue.Queue()
        self.cancel_event = threading.Event()
        self.is_running = False

        self.queue_rows: Dict[int, QueueRowWidget] = {}
        self.last_results: Dict[int, DownloadItemResult] = {}
        self.downloaded_files: List[str] = []
        self.active_run_dir: str = self.settings.output_dir
        self.active_run_staged: bool = False

        self._build_layout()
        self._load_settings_into_ui()
        self._refresh_diagnostics()
        self._pump_ui_queue()

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _apply_icon(self) -> None:
        candidates = []
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "assets" / "icon.ico")
        candidates.append(get_app_root() / "assets" / "icon.ico")
        for ico in candidates:
            if ico.is_file():
                try:
                    self.iconbitmap(str(ico))
                    break
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Top Header Bar
        header = ctk.CTkFrame(self, fg_color=BG_PANEL, corner_radius=0, height=64)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_columnconfigure(1, weight=1)

        brand_frame = ctk.CTkFrame(header, fg_color="transparent")
        brand_frame.grid(row=0, column=0, padx=20, pady=12, sticky="w")

        ctk.CTkLabel(
            brand_frame,
            text="HUKAM YT MP3",
            font=ctk.CTkFont(family="Segoe UI", size=19, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")

        ctk.CTkLabel(
            brand_frame,
            text=f"PRO v{APP_VERSION}",
            font=ctk.CTkFont(family="Consolas", size=11, weight="bold"),
            text_color="#d1fae5",
            fg_color="#065f46",
            corner_radius=6,
            padx=8,
            pady=2,
        ).pack(side="left", padx=(10, 0))

        self.lbl_header_status = ctk.CTkLabel(
            header,
            text="Multi-Client Fallback Ready (PC → iOS → Android → VR)",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_MUTED,
        )
        self.lbl_header_status.grid(row=0, column=1, sticky="e", padx=16)

        btn_labs = ctk.CTkButton(
            header,
            text="Hukam Labs ↗",
            width=110,
            height=30,
            fg_color="#1e293b",
            hover_color="#334155",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=lambda: webbrowser.open(APP_WEBSITE_URL),
        )
        btn_labs.grid(row=0, column=2, padx=(0, 20), pady=12)

        # Main Tab View
        self.tabs = ctk.CTkTabview(
            self,
            fg_color=BG_APP,
            segmented_button_fg_color=BG_PANEL,
            segmented_button_selected_color=ACCENT_EMERALD,
            segmented_button_selected_hover_color=ACCENT_EMERALD_HOVER,
            segmented_button_unselected_color=BG_PANEL,
            segmented_button_unselected_hover_color="#1e293b",
            text_color=TEXT_PRIMARY,
        )
        self.tabs.grid(row=1, column=0, sticky="nsew", padx=16, pady=(8, 12))

        self.tab_dl = self.tabs.add("  Downloader  ")
        self.tab_cookies = self.tabs.add("  Cookies & Fallback  ")
        self.tab_logs = self.tabs.add("  Activity Log & Diagnostics  ")

        self._build_downloader_tab()
        self._build_cookies_tab()
        self._build_logs_tab()

    def _build_downloader_tab(self) -> None:
        self.tab_dl.grid_columnconfigure(0, weight=1)
        self.tab_dl.grid_rowconfigure(3, weight=1)

        # 1) Bulk URLs Input Card
        url_card = ctk.CTkFrame(
            self.tab_dl,
            fg_color=BG_PANEL,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        url_card.grid(row=0, column=0, sticky="ew", padx=4, pady=(4, 8))
        url_card.grid_columnconfigure(0, weight=1)

        url_top = ctk.CTkFrame(url_card, fg_color="transparent")
        url_top.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 6))
        url_top.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            url_top,
            text="YouTube Links (Single or Bulk — one URL per line, or import a .txt file)",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            text_color=TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        self.lbl_link_count = ctk.CTkLabel(
            url_top,
            text="0 valid links",
            font=ctk.CTkFont(family="Consolas", size=11, weight="bold"),
            text_color=ACCENT_EMERALD,
        )
        self.lbl_link_count.grid(row=0, column=1, padx=(0, 12))

        btn_import = ctk.CTkButton(
            url_top,
            text="Import .txt",
            width=96,
            height=28,
            fg_color=ACCENT_INDIGO,
            hover_color=ACCENT_INDIGO_HOVER,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._import_txt_urls,
        )
        btn_import.grid(row=0, column=2, padx=(0, 6))

        btn_export = ctk.CTkButton(
            url_top,
            text="Export .txt",
            width=88,
            height=28,
            fg_color="#1e293b",
            hover_color="#334155",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=self._export_txt_urls,
        )
        btn_export.grid(row=0, column=3, padx=(0, 6))

        btn_paste = ctk.CTkButton(
            url_top,
            text="Paste",
            width=66,
            height=28,
            fg_color="#1e293b",
            hover_color="#334155",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=self._paste_urls,
        )
        btn_paste.grid(row=0, column=4, padx=(0, 6))

        btn_clear = ctk.CTkButton(
            url_top,
            text="Clear",
            width=62,
            height=28,
            fg_color="#1e293b",
            hover_color="#334155",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=self._clear_urls,
        )
        btn_clear.grid(row=0, column=5)

        self.txt_urls = ctk.CTkTextbox(
            url_card,
            height=115,
            fg_color=BG_INPUT,
            border_width=1,
            border_color=BORDER_SUBTLE,
            font=ctk.CTkFont(family="Consolas", size=12),
            text_color=TEXT_PRIMARY,
        )
        self.txt_urls.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 12))
        self.txt_urls.bind("<KeyRelease>", lambda _e: self._update_link_count())

        # 2) Save Location & Audio Options Card
        opt_card = ctk.CTkFrame(
            self.tab_dl,
            fg_color=BG_PANEL,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        opt_card.grid(row=1, column=0, sticky="ew", padx=4, pady=(0, 8))
        opt_card.grid_columnconfigure(1, weight=1)

        # Row A: Save Folder
        ctk.CTkLabel(
            opt_card,
            text="Save Folder:",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).grid(row=0, column=0, padx=(14, 8), pady=(10, 6), sticky="w")

        self.var_output_dir = ctk.StringVar(value=self.settings.output_dir)
        self.entry_output_dir = ctk.CTkEntry(
            opt_card,
            textvariable=self.var_output_dir,
            fg_color=BG_INPUT,
            border_color=BORDER_SUBTLE,
            font=ctk.CTkFont(family="Segoe UI", size=12),
        )
        self.entry_output_dir.grid(row=0, column=1, sticky="ew", pady=(10, 6), padx=(0, 8))

        ctk.CTkButton(
            opt_card,
            text="Browse...",
            width=90,
            height=30,
            fg_color="#1e293b",
            hover_color="#334155",
            command=self._browse_output_dir,
        ).grid(row=0, column=2, pady=(10, 6), padx=(0, 6))

        ctk.CTkButton(
            opt_card,
            text="Open Folder",
            width=100,
            height=30,
            fg_color="#1e293b",
            hover_color="#334155",
            command=self._open_output_dir,
        ).grid(row=0, column=3, pady=(10, 6), padx=(0, 14))

        # Row B: Quality + Save Behavior toggles
        toggles = ctk.CTkFrame(opt_card, fg_color="transparent")
        toggles.grid(row=1, column=0, columnspan=4, sticky="ew", padx=14, pady=(2, 10))

        ctk.CTkLabel(
            toggles,
            text="MP3 Quality:",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_MUTED,
        ).pack(side="left", padx=(0, 6))

        self.var_bitrate = ctk.StringVar(value=f"{self.settings.bitrate} kbps")
        self.combo_bitrate = ctk.CTkOptionMenu(
            toggles,
            variable=self.var_bitrate,
            values=["320 kbps", "256 kbps", "192 kbps", "128 kbps"],
            width=110,
            height=28,
            fg_color="#1e293b",
            button_color="#334155",
            button_hover_color="#475569",
            command=lambda _v: self._persist_settings(),
        )
        self.combo_bitrate.pack(side="left", padx=(0, 16))

        self.var_ask_before = ctk.BooleanVar(value=self.settings.ask_before_download)
        ctk.CTkCheckBox(
            toggles,
            text="Ask where to save before starting",
            variable=self.var_ask_before,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            checkbox_width=18,
            checkbox_height=18,
            command=self._persist_settings,
        ).pack(side="left", padx=(0, 16))

        self.var_stage_then_save = ctk.BooleanVar(value=self.settings.stage_then_save)
        ctk.CTkCheckBox(
            toggles,
            text="Download first, then ask where to save all MP3s",
            variable=self.var_stage_then_save,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            checkbox_width=18,
            checkbox_height=18,
            command=self._persist_settings,
        ).pack(side="left", padx=(0, 16))

        self.var_playlists = ctk.BooleanVar(value=self.settings.allow_playlists)
        ctk.CTkCheckBox(
            toggles,
            text="Allow Playlists",
            variable=self.var_playlists,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            checkbox_width=18,
            checkbox_height=18,
            command=self._persist_settings,
        ).pack(side="left")

        # 3) Action Buttons + Overall Progress
        action_bar = ctk.CTkFrame(self.tab_dl, fg_color="transparent")
        action_bar.grid(row=2, column=0, sticky="ew", padx=4, pady=(0, 8))
        action_bar.grid_columnconfigure(0, weight=2)
        action_bar.grid_columnconfigure(1, weight=1)
        action_bar.grid_columnconfigure(2, weight=1)
        action_bar.grid_columnconfigure(3, weight=1)
        action_bar.grid_columnconfigure(4, weight=1)

        self.btn_start = ctk.CTkButton(
            action_bar,
            text="Download MP3s",
            height=40,
            fg_color=ACCENT_EMERALD,
            hover_color=ACCENT_EMERALD_HOVER,
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            command=self._start_downloads,
        )
        self.btn_start.grid(row=0, column=0, sticky="ew", padx=(0, 8))

        self.btn_stop = ctk.CTkButton(
            action_bar,
            text="Stop",
            height=40,
            fg_color=ACCENT_RED,
            hover_color=ACCENT_RED_HOVER,
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            state="disabled",
            command=self._stop_downloads,
        )
        self.btn_stop.grid(row=0, column=1, sticky="ew", padx=(0, 8))

        self.btn_retry = ctk.CTkButton(
            action_bar,
            text="Retry Failed",
            height=40,
            fg_color="#334155",
            hover_color="#475569",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            state="disabled",
            command=self._retry_failed,
        )
        self.btn_retry.grid(row=0, column=2, sticky="ew", padx=(0, 8))

        self.btn_save_all = ctk.CTkButton(
            action_bar,
            text="Save All MP3s To...",
            height=40,
            fg_color=ACCENT_INDIGO,
            hover_color=ACCENT_INDIGO_HOVER,
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            state="disabled",
            command=self._save_all_mp3s_to_folder,
        )
        self.btn_save_all.grid(row=0, column=3, sticky="ew", padx=(0, 8))

        self.btn_save_zip = ctk.CTkButton(
            action_bar,
            text="Save All as ZIP",
            height=40,
            fg_color="#1e293b",
            hover_color="#334155",
            font=ctk.CTkFont(family="Segoe UI", size=13),
            state="disabled",
            command=self._save_all_mp3s_as_zip,
        )
        self.btn_save_zip.grid(row=0, column=4, sticky="ew")

        # 4) Live Queue Panel
        queue_panel = ctk.CTkFrame(
            self.tab_dl,
            fg_color=BG_PANEL,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        queue_panel.grid(row=3, column=0, sticky="nsew", padx=4, pady=(0, 4))
        queue_panel.grid_columnconfigure(0, weight=1)
        queue_panel.grid_rowconfigure(2, weight=1)

        q_header = ctk.CTkFrame(queue_panel, fg_color="transparent")
        q_header.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 4))
        q_header.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            q_header,
            text="Download Queue",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            text_color=TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        self.lbl_overall_stats = ctk.CTkLabel(
            q_header,
            text="Ready — paste links or import a .txt file to begin",
            font=ctk.CTkFont(family="Consolas", size=11),
            text_color=TEXT_MUTED,
        )
        self.lbl_overall_stats.grid(row=0, column=1, sticky="e")

        self.overall_progress = ctk.CTkProgressBar(
            queue_panel,
            height=8,
            fg_color="#1e293b",
            progress_color=ACCENT_EMERALD,
        )
        self.overall_progress.set(0.0)
        self.overall_progress.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 8))

        self.queue_scroll = ctk.CTkScrollableFrame(
            queue_panel,
            fg_color=BG_INPUT,
            corner_radius=8,
        )
        self.queue_scroll.grid(row=2, column=0, sticky="nsew", padx=14, pady=(0, 12))
        self.queue_scroll.grid_columnconfigure(0, weight=1)

    def _build_cookies_tab(self) -> None:
        self.tab_cookies.grid_columnconfigure(0, weight=1)
        self.tab_cookies.grid_rowconfigure(1, weight=1)

        # Fallback & Engine Settings Card
        fb_card = ctk.CTkFrame(
            self.tab_cookies,
            fg_color=BG_PANEL,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        fb_card.grid(row=0, column=0, sticky="ew", padx=4, pady=(4, 10))
        fb_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            fb_card,
            text="Multi-Backend Fallback & Engine Settings",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            text_color=TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(12, 4))

        ctk.CTkLabel(
            fb_card,
            text="Automatic fallback pipeline:  1. PC / Web  →  2. iOS Client  →  3. Android Client  →  4. Android VR / TV  →  5. Mobile Web",
            font=ctk.CTkFont(family="Consolas", size=11),
            text_color=ACCENT_EMERALD,
            anchor="w",
        ).grid(row=1, column=0, sticky="w", padx=16, pady=(0, 10))

        fb_row = ctk.CTkFrame(fb_card, fg_color="transparent")
        fb_row.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 14))

        self.var_fallback = ctk.BooleanVar(value=self.settings.fallback_enabled)
        ctk.CTkCheckBox(
            fb_row,
            text="Enable Automatic iOS / Android / VR Backend Fallback (Recommended)",
            variable=self.var_fallback,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._persist_settings,
        ).pack(side="left", padx=(0, 20))

        self.var_embed_meta = ctk.BooleanVar(value=self.settings.embed_metadata)
        ctk.CTkCheckBox(
            fb_row,
            text="Embed ID3 Metadata",
            variable=self.var_embed_meta,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=self._persist_settings,
        ).pack(side="left", padx=(0, 16))

        self.var_embed_thumb = ctk.BooleanVar(value=self.settings.embed_thumbnail)
        ctk.CTkCheckBox(
            fb_row,
            text="Embed Cover Art",
            variable=self.var_embed_thumb,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=self._persist_settings,
        ).pack(side="left", padx=(0, 20))

        ctk.CTkLabel(
            fb_row,
            text="Parallel:",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_MUTED,
        ).pack(side="left", padx=(0, 6))

        self.var_workers = ctk.StringVar(value=str(self.settings.max_workers))
        ctk.CTkOptionMenu(
            fb_row,
            variable=self.var_workers,
            values=["1", "2", "3"],
            width=70,
            height=28,
            fg_color="#1e293b",
            button_color="#334155",
            command=lambda _v: self._persist_settings(),
        ).pack(side="left")

        # Cookies Manager Card
        ck_card = ctk.CTkFrame(
            self.tab_cookies,
            fg_color=BG_PANEL,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        ck_card.grid(row=1, column=0, sticky="nsew", padx=4, pady=(0, 4))
        ck_card.grid_columnconfigure(0, weight=1)
        ck_card.grid_rowconfigure(3, weight=1)

        ctk.CTkLabel(
            ck_card,
            text="Cookies Configuration (For Age-Restricted, Members-Only, or Bot-Checked Videos)",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            text_color=TEXT_PRIMARY,
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(12, 8))

        mode_row = ctk.CTkFrame(ck_card, fg_color="transparent")
        mode_row.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 10))

        self.var_cookie_mode = ctk.StringVar(value=self.settings.cookie_mode)
        modes = [
            ("None (Auto — Recommended)", "none"),
            ("Custom Cookies (Paste Below)", "custom_paste"),
            ("Custom cookies.txt File", "custom_file"),
            ("Browser Cookies", "browser"),
        ]
        for label, val in modes:
            ctk.CTkRadioButton(
                mode_row,
                text=label,
                variable=self.var_cookie_mode,
                value=val,
                font=ctk.CTkFont(family="Segoe UI", size=12),
                command=self._on_cookie_mode_changed,
            ).pack(side="left", padx=(0, 18))

        # File & Browser sub-bar
        sub_row = ctk.CTkFrame(ck_card, fg_color="transparent")
        sub_row.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 10))
        sub_row.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            sub_row,
            text="cookies.txt File:",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_MUTED,
        ).grid(row=0, column=0, padx=(0, 8), sticky="w")

        self.var_cookie_file = ctk.StringVar(value=self.settings.cookie_file_path)
        ctk.CTkEntry(
            sub_row,
            textvariable=self.var_cookie_file,
            fg_color=BG_INPUT,
            border_color=BORDER_SUBTLE,
            placeholder_text="Select a Netscape cookies.txt file...",
        ).grid(row=0, column=1, sticky="ew", padx=(0, 8))

        ctk.CTkButton(
            sub_row,
            text="Browse cookies.txt",
            width=130,
            height=30,
            fg_color="#1e293b",
            hover_color="#334155",
            command=self._browse_cookie_file,
        ).grid(row=0, column=2, padx=(0, 16))

        ctk.CTkLabel(
            sub_row,
            text="Browser:",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_MUTED,
        ).grid(row=0, column=3, padx=(0, 6))

        self.var_cookie_browser = ctk.StringVar(value=self.settings.cookie_browser)
        ctk.CTkOptionMenu(
            sub_row,
            variable=self.var_cookie_browser,
            values=["chrome", "edge", "firefox", "brave", "opera"],
            width=105,
            height=30,
            fg_color="#1e293b",
            button_color="#334155",
            command=lambda _v: self._persist_settings(),
        ).grid(row=0, column=4)

        # Custom Cookies Paste Editor
        self.txt_cookies = ctk.CTkTextbox(
            ck_card,
            fg_color=BG_INPUT,
            border_width=1,
            border_color=BORDER_SUBTLE,
            font=ctk.CTkFont(family="Consolas", size=11),
            text_color=TEXT_PRIMARY,
        )
        self.txt_cookies.grid(row=3, column=0, sticky="nsew", padx=16, pady=(0, 10))

        ck_actions = ctk.CTkFrame(ck_card, fg_color="transparent")
        ck_actions.grid(row=4, column=0, sticky="ew", padx=16, pady=(0, 14))
        ck_actions.grid_columnconfigure(0, weight=1)

        self.lbl_cookie_status = ctk.CTkLabel(
            ck_actions,
            text="Paste Netscape cookies.txt content above and click 'Save Custom Cookies'.",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_MUTED,
            anchor="w",
        )
        self.lbl_cookie_status.grid(row=0, column=0, sticky="w")

        ctk.CTkButton(
            ck_actions,
            text="Load File into Box",
            width=130,
            height=32,
            fg_color="#1e293b",
            hover_color="#334155",
            command=self._load_cookie_file_into_box,
        ).grid(row=0, column=1, padx=(8, 6))

        ctk.CTkButton(
            ck_actions,
            text="Save Custom Cookies",
            width=155,
            height=32,
            fg_color=ACCENT_EMERALD,
            hover_color=ACCENT_EMERALD_HOVER,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._save_pasted_cookies,
        ).grid(row=0, column=2, padx=(0, 6))

        ctk.CTkButton(
            ck_actions,
            text="Clear",
            width=75,
            height=32,
            fg_color="#334155",
            hover_color="#475569",
            command=self._clear_pasted_cookies,
        ).grid(row=0, column=3)

    def _build_logs_tab(self) -> None:
        self.tab_logs.grid_columnconfigure(0, weight=1)
        self.tab_logs.grid_rowconfigure(1, weight=1)

        diag_card = ctk.CTkFrame(
            self.tab_logs,
            fg_color=BG_PANEL,
            corner_radius=12,
            border_width=1,
            border_color=BORDER_SUBTLE,
        )
        diag_card.grid(row=0, column=0, sticky="ew", padx=4, pady=(4, 10))
        diag_card.grid_columnconfigure(0, weight=1)

        self.lbl_diag = ctk.CTkLabel(
            diag_card,
            text="Checking environment...",
            font=ctk.CTkFont(family="Consolas", size=11),
            text_color=TEXT_PRIMARY,
            anchor="w",
            justify="left",
        )
        self.lbl_diag.grid(row=0, column=0, sticky="ew", padx=14, pady=10)

        diag_btns = ctk.CTkFrame(diag_card, fg_color="transparent")
        diag_btns.grid(row=0, column=1, padx=14, pady=10)

        ctk.CTkButton(
            diag_btns,
            text="Setup / Verify FFmpeg",
            width=155,
            height=30,
            fg_color=ACCENT_INDIGO,
            hover_color=ACCENT_INDIGO_HOVER,
            command=self._verify_ffmpeg_async,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            diag_btns,
            text="Copy Log",
            width=85,
            height=30,
            fg_color="#1e293b",
            hover_color="#334155",
            command=self._copy_logs,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            diag_btns,
            text="Clear Log",
            width=85,
            height=30,
            fg_color="#1e293b",
            hover_color="#334155",
            command=self._clear_logs,
        ).pack(side="left")

        self.txt_log = ctk.CTkTextbox(
            self.tab_logs,
            fg_color=BG_INPUT,
            border_width=1,
            border_color=BORDER_SUBTLE,
            font=ctk.CTkFont(family="Consolas", size=11),
            text_color="#cbd5e1",
        )
        self.txt_log.grid(row=1, column=0, sticky="nsew", padx=4, pady=(0, 4))

    # ------------------------------------------------------------------
    # Settings & Helpers
    # ------------------------------------------------------------------
    def _load_settings_into_ui(self) -> None:
        saved_cookies = read_custom_cookies()
        if saved_cookies:
            self.txt_cookies.insert("1.0", saved_cookies)
            self.lbl_cookie_status.configure(
                text=f"Custom cookies loaded ({CUSTOM_COOKIES_FILE.name}).",
                text_color=ACCENT_EMERALD,
            )

    def _collect_settings(self) -> AppSettings:
        bitrate_num = self.var_bitrate.get().split()[0].strip()
        try:
            workers = max(1, min(3, int(self.var_workers.get())))
        except ValueError:
            workers = 2
        return AppSettings(
            output_dir=self.var_output_dir.get().strip() or self.settings.output_dir,
            ask_before_download=bool(self.var_ask_before.get()),
            stage_then_save=bool(self.var_stage_then_save.get()),
            bitrate=bitrate_num,
            allow_playlists=bool(self.var_playlists.get()),
            embed_metadata=bool(self.var_embed_meta.get()),
            embed_thumbnail=bool(self.var_embed_thumb.get()),
            cookie_mode=self.var_cookie_mode.get(),
            cookie_file_path=self.var_cookie_file.get().strip(),
            cookie_browser=self.var_cookie_browser.get(),
            fallback_enabled=bool(self.var_fallback.get()),
            max_workers=workers,
        )

    def _persist_settings(self) -> None:
        self.settings = self._collect_settings()
        save_settings(self.settings)

    def _on_cookie_mode_changed(self) -> None:
        self._persist_settings()
        mode = self.var_cookie_mode.get()
        if mode == "custom_paste" and not CUSTOM_COOKIES_FILE.exists():
            self.lbl_cookie_status.configure(
                text="Paste Netscape cookies above and click 'Save Custom Cookies' to activate.",
                text_color=ACCENT_AMBER,
            )

    def _refresh_diagnostics(self) -> None:
        ff = find_ffmpeg()
        ff_status = f"Ready ({ff})" if ff else "Not installed yet (auto-downloads on first run)"
        yt_ver = getattr(yt_dlp.version, "__version__", "unknown")
        self.lbl_diag.configure(
            text=(
                f"App: {APP_NAME} v{APP_VERSION}  |  yt-dlp: {yt_ver}  |  "
                f"FFmpeg: {ff_status}"
            )
        )

    def _verify_ffmpeg_async(self) -> None:
        def worker() -> None:
            try:
                loc = ensure_ffmpeg(log_cb=lambda m: self._log("info", m))
                self._log("success", f"FFmpeg verified at: {loc}")
            except Exception as exc:
                self._log("error", str(exc))
            finally:
                self.ui_queue.put(("diag", None))

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------
    # URL Bulk & .txt Operations
    # ------------------------------------------------------------------
    def _update_link_count(self) -> None:
        raw = self.txt_urls.get("1.0", "end")
        valid, ignored = extract_urls_from_text(raw)
        if ignored:
            self.lbl_link_count.configure(
                text=f"{len(valid)} valid  ({len(ignored)} ignored)",
                text_color=ACCENT_AMBER if not valid else ACCENT_EMERALD,
            )
        else:
            self.lbl_link_count.configure(
                text=f"{len(valid)} valid link{'s' if len(valid) != 1 else ''}",
                text_color=ACCENT_EMERALD if valid else TEXT_MUTED,
            )

    def _import_txt_urls(self) -> None:
        path = filedialog.askopenfilename(
            title="Import Bulk YouTube Links (.txt)",
            filetypes=[("Text Files (*.txt)", "*.txt"), ("All Files (*.*)", "*.*")],
        )
        if not path:
            return
        try:
            valid, ignored = load_urls_from_txt(path)
            if not valid:
                messagebox.showwarning(
                    "No YouTube Links Found",
                    "The selected .txt file did not contain any valid YouTube URLs.",
                )
                return
            existing_raw = self.txt_urls.get("1.0", "end").strip()
            combined_raw = (existing_raw + "\n" if existing_raw else "") + "\n".join(valid)
            merged, _ = extract_urls_from_text(combined_raw)
            self.txt_urls.delete("1.0", "end")
            self.txt_urls.insert("1.0", "\n".join(merged))
            self._update_link_count()
            self._log(
                "info",
                f"Imported {len(valid)} YouTube link(s) from {Path(path).name}"
                + (f" ({len(ignored)} non-YouTube lines skipped)" if ignored else ""),
            )
        except Exception as exc:
            messagebox.showerror("Import Error", f"Could not read file:\n{exc}")

    def _export_txt_urls(self) -> None:
        valid, _ = extract_urls_from_text(self.txt_urls.get("1.0", "end"))
        if not valid:
            messagebox.showinfo("Export .txt", "There are no valid YouTube links to export.")
            return
        path = filedialog.asksaveasfilename(
            title="Export YouTube Links to .txt",
            defaultextension=".txt",
            initialfile="youtube_links.txt",
            filetypes=[("Text Files (*.txt)", "*.txt")],
        )
        if not path:
            return
        try:
            save_urls_to_txt(path, valid)
            self._log("success", f"Exported {len(valid)} links to {path}")
        except Exception as exc:
            messagebox.showerror("Export Error", str(exc))

    def _paste_urls(self) -> None:
        try:
            clip = self.clipboard_get()
        except Exception:
            return
        if clip:
            existing = self.txt_urls.get("1.0", "end").strip()
            self.txt_urls.delete("1.0", "end")
            self.txt_urls.insert("1.0", (existing + "\n" if existing else "") + clip.strip())
            self._update_link_count()

    def _clear_urls(self) -> None:
        self.txt_urls.delete("1.0", "end")
        self._update_link_count()

    # ------------------------------------------------------------------
    # Folder & Cookies Actions
    # ------------------------------------------------------------------
    def _browse_output_dir(self) -> None:
        folder = filedialog.askdirectory(
            title="Select MP3 Save Folder",
            initialdir=self.var_output_dir.get() or str(Path.home()),
        )
        if folder:
            self.var_output_dir.set(folder)
            self._persist_settings()

    def _open_output_dir(self) -> None:
        target = self.active_run_dir if (self.active_run_dir and os.path.isdir(self.active_run_dir)) else self.var_output_dir.get()
        if not target:
            return
        os.makedirs(target, exist_ok=True)
        try:
            os.startfile(target)  # type: ignore[attr-defined]
        except Exception as exc:
            messagebox.showerror("Open Folder", str(exc))

    def _browse_cookie_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Select Netscape cookies.txt File",
            filetypes=[("Text Files (*.txt)", "*.txt"), ("All Files (*.*)", "*.*")],
        )
        if path:
            self.var_cookie_file.set(path)
            self.var_cookie_mode.set("custom_file")
            self._persist_settings()
            self.lbl_cookie_status.configure(
                text=f"Selected cookie file: {Path(path).name}",
                text_color=ACCENT_EMERALD,
            )

    def _load_cookie_file_into_box(self) -> None:
        path = filedialog.askopenfilename(
            title="Load cookies.txt into Editor",
            filetypes=[("Text Files (*.txt)", "*.txt"), ("All Files (*.*)", "*.*")],
        )
        if not path:
            return
        try:
            content = Path(path).read_text(encoding="utf-8", errors="replace")
            self.txt_cookies.delete("1.0", "end")
            self.txt_cookies.insert("1.0", content)
            self._save_pasted_cookies()
        except Exception as exc:
            messagebox.showerror("Load Cookies Error", str(exc))

    def _save_pasted_cookies(self) -> None:
        raw = self.txt_cookies.get("1.0", "end")
        ok, msg, _ = normalize_and_save_custom_cookies(raw)
        if ok:
            self.var_cookie_mode.set("custom_paste")
            self._persist_settings()
            self.lbl_cookie_status.configure(text=msg, text_color=ACCENT_EMERALD)
            self._log("success", msg)
        else:
            self.lbl_cookie_status.configure(text=msg, text_color=ACCENT_RED)
            messagebox.showwarning("Invalid Cookies", msg)

    def _clear_pasted_cookies(self) -> None:
        self.txt_cookies.delete("1.0", "end")
        normalize_and_save_custom_cookies("")
        if self.var_cookie_mode.get() == "custom_paste":
            self.var_cookie_mode.set("none")
            self._persist_settings()
        self.lbl_cookie_status.configure(text="Custom cookies cleared.", text_color=TEXT_MUTED)

    # ------------------------------------------------------------------
    # Logging & Queue Pumping
    # ------------------------------------------------------------------
    def _log(self, level: str, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        prefix = {
            "info": "INFO",
            "warn": "WARN",
            "error": "ERR ",
            "success": "DONE",
        }.get(level, "INFO")
        self.ui_queue.put(("log", f"[{ts}] [{prefix}] {message}"))

    def _copy_logs(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.txt_log.get("1.0", "end"))

    def _clear_logs(self) -> None:
        self.txt_log.delete("1.0", "end")

    def _pump_ui_queue(self) -> None:
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "log":
                    self.txt_log.insert("end", payload + "\n")
                    self.txt_log.see("end")
                elif kind == "item":
                    item: DownloadItemResult = payload
                    self.last_results[item.index] = item
                    row = self.queue_rows.get(item.index)
                    if row:
                        row.update_state(item)
                    self._refresh_overall_progress()
                elif kind == "diag":
                    self._refresh_diagnostics()
                elif kind == "batch_done":
                    self._on_batch_finished(payload)
        except queue.Empty:
            pass
        finally:
            self.after(80, self._pump_ui_queue)

    def _refresh_overall_progress(self) -> None:
        total = len(self.queue_rows)
        if total == 0:
            self.overall_progress.set(0.0)
            return
        done = sum(1 for r in self.last_results.values() if r.status == "done")
        failed = sum(1 for r in self.last_results.values() if r.status == "failed")
        pct_sum = sum(r.progress for r in self.last_results.values())
        self.overall_progress.set(min(1.0, (pct_sum / (total * 100.0))))
        self.lbl_overall_stats.configure(
            text=f"Completed: {done}/{total}   |   Failed: {failed}"
        )

    # ------------------------------------------------------------------
    # Batch Download Execution
    # ------------------------------------------------------------------
    def _clear_queue_widgets(self) -> None:
        for w in self.queue_scroll.winfo_children():
            w.destroy()
        self.queue_rows.clear()
        self.last_results.clear()

    def _start_downloads(self, override_urls: Optional[List[str]] = None) -> None:
        if self.is_running:
            return

        if override_urls is not None:
            urls = override_urls
        else:
            urls, ignored = extract_urls_from_text(self.txt_urls.get("1.0", "end"))
            if ignored:
                self._log("warn", f"Skipped {len(ignored)} non-YouTube line(s).")

        if not urls:
            messagebox.showwarning(
                "No YouTube Links",
                "Please paste at least one YouTube link or import a .txt file first.",
            )
            return

        self._persist_settings()

        # Save workflow:
        # 1) Stage first, then ask user where to save all MP3s after completion
        # 2) Ask where to save BEFORE starting
        # 3) Save directly to configured output folder
        if self.settings.stage_then_save:
            run_id = datetime.now().strftime("batch_%Y%m%d_%H%M%S")
            target_dir = str(STAGING_DIR / run_id)
            os.makedirs(target_dir, exist_ok=True)
            self.active_run_staged = True
        else:
            self.active_run_staged = False
            if self.settings.ask_before_download:
                chosen = filedialog.askdirectory(
                    title="Choose Folder to Save Downloaded MP3s",
                    initialdir=self.settings.output_dir,
                )
                if not chosen:
                    return
                self.var_output_dir.set(chosen)
                self._persist_settings()
            target_dir = self.settings.output_dir
            os.makedirs(target_dir, exist_ok=True)

        self.active_run_dir = target_dir
        self.downloaded_files = []
        self._clear_queue_widgets()

        for idx, url in enumerate(urls):
            row = QueueRowWidget(self.queue_scroll, idx, url)
            row.grid(row=idx, column=0, sticky="ew", padx=6, pady=4)
            self.queue_rows[idx] = row
            self.last_results[idx] = DownloadItemResult(index=idx, url=url, status="queued")

        self.is_running = True
        self.cancel_event.clear()
        self.btn_start.configure(state="disabled", text="Downloading...")
        self.btn_stop.configure(state="normal", text="Stop")
        self.btn_retry.configure(state="disabled")
        self.btn_save_all.configure(state="disabled")
        self.btn_save_zip.configure(state="disabled")
        self.overall_progress.set(0.0)
        self.lbl_overall_stats.configure(text=f"Starting {len(urls)} link(s)...")

        threading.Thread(
            target=self._run_batch_worker,
            args=(urls, target_dir),
            daemon=True,
        ).start()

    def _run_batch_worker(self, urls: List[str], target_dir: str) -> None:
        engine = DownloadEngine(
            settings=self.settings,
            log_cb=self._log,
            item_cb=lambda item: self.ui_queue.put(("item", item)),
            cancel_event=self.cancel_event,
        )

        # Ensure FFmpeg once up-front before spinning worker pool
        try:
            engine.prepare_ffmpeg()
            self.ui_queue.put(("diag", None))
        except Exception as exc:
            self._log("error", str(exc))
            self.ui_queue.put(("batch_done", {"fatal_error": str(exc)}))
            return

        workers = max(1, min(3, self.settings.max_workers))
        all_files: List[str] = []

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(engine.download_single, idx, url, target_dir): idx
                for idx, url in enumerate(urls)
            }
            for fut in concurrent.futures.as_completed(futures):
                try:
                    res = fut.result()
                    for fp in res.output_paths:
                        if fp not in all_files:
                            all_files.append(fp)
                except Exception as exc:
                    self._log("error", f"Unexpected worker error: {exc}")

        self.ui_queue.put(("batch_done", {"files": all_files}))

    def _on_batch_finished(self, info: Dict) -> None:
        self.is_running = False
        self.btn_start.configure(state="normal", text="Download MP3s")
        self.btn_stop.configure(state="disabled", text="Stop")

        if info.get("fatal_error"):
            messagebox.showerror("Engine Setup Error", info["fatal_error"])
            return

        self.downloaded_files = [f for f in info.get("files", []) if os.path.isfile(f)]
        failed_count = sum(1 for r in self.last_results.values() if r.status == "failed")
        done_count = sum(1 for r in self.last_results.values() if r.status == "done")

        if failed_count > 0:
            self.btn_retry.configure(state="normal")
        if self.downloaded_files:
            self.btn_save_all.configure(state="normal")
            self.btn_save_zip.configure(state="normal")

        self._refresh_overall_progress()

        if self.cancel_event.is_set():
            self._log("warn", f"Batch stopped. {len(self.downloaded_files)} MP3(s) finished.")
            return

        if self.active_run_staged and self.downloaded_files:
            # Prompt user immediately to pick where to save all finished MP3s
            if messagebox.askyesno(
                "Downloads Complete — Save MP3s",
                f"{len(self.downloaded_files)} MP3 file(s) are ready!\n\n"
                "Would you like to choose a folder to save all of them now?",
            ):
                self._save_all_mp3s_to_folder(move_from_staging=True)
        elif done_count > 0:
            self._log(
                "success",
                f"Batch finished! {len(self.downloaded_files)} MP3 file(s) ready in {self.active_run_dir}",
            )

    def _stop_downloads(self) -> None:
        if self.is_running:
            self.cancel_event.set()
            self.btn_stop.configure(state="disabled", text="Stopping...")
            self._log("warn", "Stop requested — cancelling active downloads...")

    def _retry_failed(self) -> None:
        failed_urls = [
            r.url for r in self.last_results.values() if r.status in ("failed", "cancelled")
        ]
        if failed_urls:
            self._start_downloads(override_urls=failed_urls)

    # ------------------------------------------------------------------
    # Post-Download Save / Export MP3s
    # ------------------------------------------------------------------
    def _save_all_mp3s_to_folder(self, move_from_staging: bool = False) -> None:
        if not self.downloaded_files:
            messagebox.showinfo("Save MP3s", "No downloaded MP3 files available to save.")
            return

        dest = filedialog.askdirectory(
            title="Select Destination Folder for All Downloaded MP3s",
            initialdir=self.settings.output_dir,
        )
        if not dest:
            return

        try:
            count, saved = export_mp3_files(
                self.downloaded_files,
                dest,
                move=bool(move_from_staging and self.active_run_staged),
            )
            self.downloaded_files = saved
            self.active_run_dir = dest
            self.active_run_staged = False
            self.var_output_dir.set(dest)
            self._persist_settings()
            self._log("success", f"Saved {count} MP3 file(s) to: {dest}")
            if messagebox.askyesno(
                "MP3s Saved",
                f"Successfully saved {count} MP3 file(s) to:\n{dest}\n\nOpen folder now?",
            ):
                os.startfile(dest)  # type: ignore[attr-defined]
        except Exception as exc:
            messagebox.showerror("Save Error", f"Could not save MP3 files:\n{exc}")

    def _save_all_mp3s_as_zip(self) -> None:
        if not self.downloaded_files:
            messagebox.showinfo("Save as ZIP", "No downloaded MP3 files available.")
            return

        default_name = f"Hukam_YT_MP3_{datetime.now().strftime('%Y%m%d_%H%M')}.zip"
        zip_path = filedialog.asksaveasfilename(
            title="Save All Downloaded MP3s as ZIP",
            defaultextension=".zip",
            initialfile=default_name,
            initialdir=self.settings.output_dir,
            filetypes=[("ZIP Archive (*.zip)", "*.zip")],
        )
        if not zip_path:
            return

        try:
            count = export_mp3_zip(self.downloaded_files, zip_path)
            self._log("success", f"Exported {count} MP3 file(s) to ZIP: {zip_path}")
            messagebox.showinfo("ZIP Saved", f"Saved {count} MP3 file(s) into:\n{zip_path}")
        except Exception as exc:
            messagebox.showerror("ZIP Export Error", f"Could not create ZIP:\n{exc}")

    def _on_close(self) -> None:
        if self.is_running:
            if not messagebox.askyesno(
                "Downloads in Progress",
                "Downloads are currently running. Cancel and exit?",
            ):
                return
            self.cancel_event.set()
        self._persist_settings()
        self.destroy()


def main() -> None:
    app = HukamYTMP3App()
    app.mainloop()


if __name__ == "__main__":
    main()
