"""Windows Setup Installer Wizard for Hukam YT MP3 Downloader Pro v2.0.0."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import tkinter as tk
import winreg
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

APP_NAME = "Hukam YT MP3 Downloader Pro"
APP_VERSION = "2.0.0"
APP_PUBLISHER = "Hukam Labs"
EXE_NAME = "HukamYTMP3Downloader.exe"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\HukamYTMP3DownloaderPro"


def get_payload_dir() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass) / "payload"
    return Path(__file__).resolve().parent.parent / "dist"


def create_windows_shortcut(lnk_path: Path, target_exe: Path, icon_path: Path, description: str) -> None:
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        f"$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{str(lnk_path)}'); "
        f"$s.TargetPath = '{str(target_exe)}'; "
        f"$s.WorkingDirectory = '{str(target_exe.parent)}'; "
        f"$s.IconLocation = '{str(icon_path)}'; "
        f"$s.Description = '{description}'; "
        f"$s.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
        check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def register_uninstall_entry(install_dir: Path, target_exe: Path) -> None:
    uninstall_bat = install_dir / "uninstall.bat"
    start_menu_lnk = (
        Path(os.environ.get("APPDATA", ""))
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / f"{APP_NAME}.lnk"
    )
    desktop_lnk = Path.home() / "Desktop" / f"{APP_NAME}.lnk"

    uninstall_bat.write_text(
        "@echo off\n"
        f"taskkill /F /IM {EXE_NAME} >nul 2>&1\n"
        f'del /F /Q "{start_menu_lnk}" >nul 2>&1\n'
        f'del /F /Q "{desktop_lnk}" >nul 2>&1\n'
        f'reg delete "HKCU\\{UNINSTALL_KEY}" /f >nul 2>&1\n'
        f'cd /d "%TEMP%"\n'
        f'rmdir /S /Q "{install_dir}"\n',
        encoding="utf-8",
    )

    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
            winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
            winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
            winreg.SetValueEx(key, "Publisher", 0, winreg.REG_SZ, APP_PUBLISHER)
            winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, str(install_dir))
            winreg.SetValueEx(key, "DisplayIcon", 0, winreg.REG_SZ, str(target_exe))
            winreg.SetValueEx(key, "UninstallString", 0, winreg.REG_SZ, f'cmd.exe /c "{uninstall_bat}"')
            winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
    except OSError:
        pass


class SetupWizard(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_NAME} — Setup v{APP_VERSION}")
        self.geometry("540x360")
        self.resizable(False, False)
        self.configure(bg="#0b0f17")

        icon_ico = get_payload_dir() / "icon.ico"
        if icon_ico.is_file():
            try:
                self.iconbitmap(str(icon_ico))
            except Exception:
                pass

        default_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Programs" / APP_NAME
        self.var_dir = tk.StringVar(value=str(default_dir))
        self.var_desktop = tk.BooleanVar(value=True)
        self.var_startmenu = tk.BooleanVar(value=True)
        self.var_launch = tk.BooleanVar(value=True)

        self._build_ui()

    def _build_ui(self) -> None:
        hdr = tk.Frame(self, bg="#121826", padx=20, pady=16)
        hdr.pack(fill="x")
        tk.Label(
            hdr,
            text=f"{APP_NAME}",
            font=("Segoe UI", 15, "bold"),
            bg="#121826",
            fg="#f1f5f9",
        ).pack(anchor="w")
        tk.Label(
            hdr,
            text=f"Version {APP_VERSION}  •  Hukam Labs (labs.likehukam.com)",
            font=("Segoe UI", 9),
            bg="#121826",
            fg="#10b981",
        ).pack(anchor="w", pady=(2, 0))

        body = tk.Frame(self, bg="#0b0f17", padx=20, pady=16)
        body.pack(fill="both", expand=True)

        tk.Label(
            body,
            text="Install Location:",
            font=("Segoe UI", 10, "bold"),
            bg="#0b0f17",
            fg="#f1f5f9",
        ).pack(anchor="w")

        dir_row = tk.Frame(body, bg="#0b0f17")
        dir_row.pack(fill="x", pady=(6, 14))
        tk.Entry(
            dir_row,
            textvariable=self.var_dir,
            font=("Segoe UI", 9),
            bg="#121826",
            fg="#f1f5f9",
            insertbackground="#f1f5f9",
            relief="flat",
            highlightthickness=1,
            highlightbackground="#253047",
        ).pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))
        tk.Button(
            dir_row,
            text="Browse...",
            font=("Segoe UI", 9),
            bg="#1e293b",
            fg="#f1f5f9",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            padx=12,
            pady=5,
            command=self._browse,
        ).pack(side="left")

        for text, var in [
            ("Create Desktop shortcut", self.var_desktop),
            ("Create Start Menu shortcut", self.var_startmenu),
            (f"Launch {APP_NAME} after installation", self.var_launch),
        ]:
            tk.Checkbutton(
                body,
                text=text,
                variable=var,
                font=("Segoe UI", 9),
                bg="#0b0f17",
                fg="#cbd5e1",
                selectcolor="#121826",
                activebackground="#0b0f17",
                activeforeground="#ffffff",
            ).pack(anchor="w", pady=2)

        self.progress = ttk.Progressbar(body, mode="determinate", maximum=100)
        self.progress.pack(fill="x", pady=(16, 6))

        self.lbl_status = tk.Label(
            body,
            text="Ready to install.",
            font=("Segoe UI", 9),
            bg="#0b0f17",
            fg="#94a3b8",
        )
        self.lbl_status.pack(anchor="w")

        footer = tk.Frame(self, bg="#121826", padx=20, pady=12)
        footer.pack(fill="x", side="bottom")

        self.btn_install = tk.Button(
            footer,
            text="Install Now",
            font=("Segoe UI", 10, "bold"),
            bg="#10b981",
            fg="#ffffff",
            activebackground="#059669",
            activeforeground="#ffffff",
            relief="flat",
            padx=22,
            pady=7,
            command=self._start_install,
        )
        self.btn_install.pack(side="right")

        tk.Button(
            footer,
            text="Cancel",
            font=("Segoe UI", 9),
            bg="#1e293b",
            fg="#cbd5e1",
            relief="flat",
            padx=16,
            pady=7,
            command=self.destroy,
        ).pack(side="right", padx=(0, 10))

    def _browse(self) -> None:
        d = filedialog.askdirectory(initialdir=self.var_dir.get())
        if d:
            self.var_dir.set(d)

    def _start_install(self) -> None:
        self.btn_install.config(state="disabled", text="Installing...")
        threading.Thread(target=self._do_install, daemon=True).start()

    def _set_status(self, pct: int, text: str) -> None:
        self.after(0, lambda: (self.progress.configure(value=pct), self.lbl_status.configure(text=text)))

    def _do_install(self) -> None:
        try:
            install_dir = Path(self.var_dir.get().strip())
            install_dir.mkdir(parents=True, exist_ok=True)
            assets_dir = install_dir / "assets"
            assets_dir.mkdir(parents=True, exist_ok=True)

            payload = get_payload_dir()
            src_exe = payload / EXE_NAME
            src_ico = payload / "icon.ico"

            self._set_status(25, f"Copying {EXE_NAME}...")
            dst_exe = install_dir / EXE_NAME
            shutil.copy2(src_exe, dst_exe)

            dst_ico = assets_dir / "icon.ico"
            if src_ico.is_file():
                shutil.copy2(src_ico, dst_ico)
            else:
                dst_ico = dst_exe

            if self.var_startmenu.get():
                self._set_status(60, "Creating Start Menu shortcut...")
                sm_lnk = (
                    Path(os.environ.get("APPDATA", ""))
                    / "Microsoft"
                    / "Windows"
                    / "Start Menu"
                    / "Programs"
                    / f"{APP_NAME}.lnk"
                )
                create_windows_shortcut(sm_lnk, dst_exe, dst_ico, f"{APP_NAME} by {APP_PUBLISHER}")

            if self.var_desktop.get():
                self._set_status(80, "Creating Desktop shortcut...")
                dt_lnk = Path.home() / "Desktop" / f"{APP_NAME}.lnk"
                create_windows_shortcut(dt_lnk, dst_exe, dst_ico, f"{APP_NAME} by {APP_PUBLISHER}")

            self._set_status(92, "Registering application...")
            register_uninstall_entry(install_dir, dst_exe)
            self._set_status(100, "Installation complete!")

            def finish() -> None:
                if self.var_launch.get():
                    try:
                        subprocess.Popen([str(dst_exe)], cwd=str(install_dir))
                    except Exception:
                        pass
                messagebox.showinfo(
                    "Installation Complete",
                    f"{APP_NAME} v{APP_VERSION} has been installed to:\n{install_dir}",
                )
                self.destroy()

            self.after(200, finish)
        except Exception as exc:
            self.after(
                0,
                lambda: (
                    self.btn_install.config(state="normal", text="Install Now"),
                    messagebox.showerror("Installation Failed", str(exc)),
                ),
            )


if __name__ == "__main__":
    SetupWizard().mainloop()
