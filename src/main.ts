import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { open, save } from "@tauri-apps/plugin-dialog";
import { openPath, openUrl } from "@tauri-apps/plugin-opener";

interface AppSettings {
  output_dir: string;
  ask_before_download: boolean;
  stage_then_save: boolean;
  bitrate: string;
  allow_playlists: boolean;
  embed_metadata: boolean;
  embed_thumbnail: boolean;
  cookie_mode: string;
  cookie_file_path: string;
  cookie_browser: string;
  fallback_enabled: boolean;
  max_workers: number;
}

interface EnvStatus {
  app_version: string;
  yt_dlp_path: string | null;
  yt_dlp_version: string | null;
  ffmpeg_path: string | null;
  ready: boolean;
}

interface UpdateResult {
  ok: boolean;
  message: string;
  version: string | null;
  path: string | null;
}

interface ParsedUrls {
  valid: string[];
  ignored: string[];
}

interface CookieValidationResult {
  ok: boolean;
  message: string;
  count: number;
  path: string;
}

interface DownloadItemUpdate {
  index: number;
  url: string;
  title: string;
  status: string;
  progress: number;
  client_used: string;
  output_paths: string[];
  error: string;
}

interface LogEvent {
  timestamp: string;
  level: string;
  message: string;
}

interface BatchDoneEvent {
  files: string[];
  run_dir: string;
  staged: boolean;
  cancelled: boolean;
  fatal_error: string | null;
}

interface ExportResult {
  count: number;
  files: string[];
  destination: string;
}

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

// State
let isRunning = false;
let queueState = new Map<number, DownloadItemUpdate>();
let downloadedFiles: string[] = [];
let activeRunDir = "";
let activeRunStaged = false;
let toastTimer: number | undefined;

function showToast(msg: string) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  if (toastTimer) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => el.classList.add("hidden"), 3400);
}

function appendLog(level: string, message: string, timestamp?: string) {
  const consoleEl = $("log-console");
  const ts = timestamp || new Date().toTimeString().slice(0, 8);
  const tag =
    level === "success"
      ? "DONE"
      : level === "warn"
      ? "WARN"
      : level === "error"
      ? "ERR "
      : "INFO";
  const div = document.createElement("div");
  div.className = `log-line log-${level}`;
  div.textContent = `[${ts}] [${tag}] ${message}`;
  consoleEl.appendChild(div);
  consoleEl.scrollTop = consoleEl.scrollHeight;
}

function getSelectedCookieMode(): string {
  const checked = document.querySelector<HTMLInputElement>('input[name="cookie-mode"]:checked');
  return checked?.value || "none";
}

function setSelectedCookieMode(mode: string) {
  const radio = document.querySelector<HTMLInputElement>(`input[name="cookie-mode"][value="${mode}"]`);
  if (radio) radio.checked = true;
}

function collectSettings(): AppSettings {
  return {
    output_dir: $<HTMLInputElement>("input-output-dir").value.trim(),
    ask_before_download: $<HTMLInputElement>("chk-ask-before").checked,
    stage_then_save: $<HTMLInputElement>("chk-stage-save").checked,
    bitrate: $<HTMLSelectElement>("sel-bitrate").value,
    allow_playlists: $<HTMLInputElement>("chk-playlists").checked,
    embed_metadata: $<HTMLInputElement>("chk-embed-meta").checked,
    embed_thumbnail: $<HTMLInputElement>("chk-embed-thumb").checked,
    cookie_mode: getSelectedCookieMode(),
    cookie_file_path: $<HTMLInputElement>("input-cookie-file").value.trim(),
    cookie_browser: $<HTMLSelectElement>("sel-browser").value,
    fallback_enabled: $<HTMLInputElement>("chk-fallback").checked,
    max_workers: parseInt($<HTMLSelectElement>("sel-workers").value, 10) || 2,
  };
}

async function persistSettings() {
  try {
    await invoke("cmd_save_settings", { settings: collectSettings() });
  } catch (e) {
    console.error("Failed to save settings", e);
  }
}

async function refreshLinkCount() {
  const raw = $<HTMLTextAreaElement>("txt-urls").value;
  const parsed = await invoke<ParsedUrls>("cmd_parse_urls", { rawText: raw });
  const badge = $("lbl-link-count");
  if (parsed.ignored.length > 0) {
    badge.textContent = `${parsed.valid.length} valid (${parsed.ignored.length} ignored)`;
    badge.style.color = parsed.valid.length > 0 ? "#10b981" : "#f59e0b";
  } else {
    badge.textContent = `${parsed.valid.length} valid link${parsed.valid.length === 1 ? "" : "s"}`;
    badge.style.color = parsed.valid.length > 0 ? "#10b981" : "#94a3b8";
  }
}

async function refreshEnvStatus() {
  const env = await invoke<EnvStatus>("cmd_get_env_status");
  const verBadge = $("hdr-ytdlp-ver");
  verBadge.textContent = env.yt_dlp_version
    ? `yt-dlp: ${env.yt_dlp_version}`
    : "yt-dlp: auto-setup ready";
  verBadge.style.color = env.yt_dlp_version ? "#a7f3d0" : "#fde68a";

  const ytTxt = env.yt_dlp_path
    ? `${env.yt_dlp_version || "installed"} (${env.yt_dlp_path})`
    : "Not found yet (auto-downloads on first run)";
  const ffTxt = env.ffmpeg_path
    ? env.ffmpeg_path
    : "Not found yet (auto-downloads on first run)";
  $("lbl-diag-info").textContent = `App v${env.app_version}  |  yt-dlp: ${ytTxt}  |  FFmpeg: ${ffTxt}`;
}

function renderQueue() {
  const container = $("queue-list");
  if (queueState.size === 0) {
    container.innerHTML = `<div class="empty-state">No active downloads yet.</div>`;
    $("overall-bar").style.width = "0%";
    return;
  }

  const items = Array.from(queueState.values()).sort((a, b) => a.index - b.index);
  let done = 0;
  let failed = 0;
  let sumPct = 0;

  const html = items
    .map((item) => {
      if (item.status === "done") done++;
      if (item.status === "failed") failed++;
      sumPct += Math.max(0, Math.min(100, item.progress || 0));

      const title = item.title || item.url;
      const pct = Math.round(Math.max(0, Math.min(100, item.progress || 0)));
      const statusLabel: Record<string, string> = {
        queued: "QUEUED",
        downloading: "DOWNLOADING",
        converting: "MP3 CONVERT",
        done: "SAVED MP3",
        failed: "FAILED",
        cancelled: "CANCELLED",
      };
      const barColor =
        item.status === "done"
          ? "#10b981"
          : item.status === "failed"
          ? "#ef4444"
          : item.status === "converting"
          ? "#f59e0b"
          : "#6366f1";

      return `
        <div class="queue-item">
          <div class="q-top">
            <div class="q-title" title="${escapeHtml(title)}">#${item.index + 1}  ${escapeHtml(title)}</div>
            <div class="q-badges">
              ${item.client_used ? `<span class="client-pill">${escapeHtml(item.client_used)}</span>` : ""}
              <span class="status-pill st-${item.status}">${statusLabel[item.status] || "QUEUED"}</span>
            </div>
          </div>
          <div class="q-bottom">
            <div class="progress-track">
              <div class="progress-fill" style="width:${pct}%; background:${barColor}"></div>
            </div>
            <span class="q-pct">${pct}%</span>
          </div>
        </div>
      `;
    })
    .join("");

  container.innerHTML = html;
  const overall = Math.round(sumPct / items.length);
  $("overall-bar").style.width = `${overall}%`;
  $("lbl-overall-stats").textContent = `Completed: ${done}/${items.length}   |   Failed: ${failed}`;
}

function escapeHtml(s: string): string {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function setRunningUI(running: boolean) {
  isRunning = running;
  $<HTMLButtonElement>("btn-start").disabled = running;
  $<HTMLButtonElement>("btn-start").textContent = running ? "Downloading..." : "Download MP3s";
  $<HTMLButtonElement>("btn-stop").disabled = !running;
  if (running) {
    $<HTMLButtonElement>("btn-retry").disabled = true;
    $<HTMLButtonElement>("btn-save-all").disabled = true;
    $<HTMLButtonElement>("btn-save-zip").disabled = true;
  }
}

async function startBatch(overrideUrls?: string[]) {
  if (isRunning) return;

  let urls: string[];
  if (overrideUrls) {
    urls = overrideUrls;
  } else {
    const parsed = await invoke<ParsedUrls>("cmd_parse_urls", {
      rawText: $<HTMLTextAreaElement>("txt-urls").value,
    });
    if (parsed.ignored.length > 0) {
      appendLog("warn", `Skipped ${parsed.ignored.length} non-YouTube line(s).`);
    }
    urls = parsed.valid;
  }

  if (urls.length === 0) {
    showToast("Paste at least one YouTube link or import a .txt file first.");
    return;
  }

  const settings = collectSettings();

  if (!settings.stage_then_save && settings.ask_before_download) {
    const selected = await open({
      directory: true,
      multiple: false,
      title: "Choose Folder to Save Downloaded MP3s",
      defaultPath: settings.output_dir || undefined,
    });
    if (!selected || typeof selected !== "string") return;
    settings.output_dir = selected;
    $<HTMLInputElement>("input-output-dir").value = selected;
  }

  await invoke("cmd_save_settings", { settings });

  downloadedFiles = [];
  queueState.clear();
  urls.forEach((url, index) => {
    queueState.set(index, {
      index,
      url,
      title: "",
      status: "queued",
      progress: 0,
      client_used: "",
      output_paths: [],
      error: "",
    });
  });
  renderQueue();
  setRunningUI(true);
  $("lbl-overall-stats").textContent = `Starting ${urls.length} link(s)...`;

  try {
    await invoke("cmd_start_batch", { urls, settings });
  } catch (e) {
    setRunningUI(false);
    appendLog("error", String(e));
    showToast(String(e));
  }
}

async function handleSaveAllToFolder(moveFromStaging = false) {
  if (downloadedFiles.length === 0) {
    showToast("No downloaded MP3 files available to save.");
    return;
  }
  const dest = await open({
    directory: true,
    multiple: false,
    title: "Select Destination Folder for All Downloaded MP3s",
    defaultPath: $<HTMLInputElement>("input-output-dir").value || undefined,
  });
  if (!dest || typeof dest !== "string") return;

  try {
    const res = await invoke<ExportResult>("cmd_export_mp3s", {
      files: downloadedFiles,
      destinationDir: dest,
      moveFiles: moveFromStaging && activeRunStaged,
    });
    downloadedFiles = res.files;
    activeRunDir = res.destination;
    activeRunStaged = false;
    $<HTMLInputElement>("input-output-dir").value = dest;
    await persistSettings();
    appendLog("success", `Saved ${res.count} MP3 file(s) to: ${dest}`);
    showToast(`Saved ${res.count} MP3 file(s) to selected folder!`);
  } catch (e) {
    appendLog("error", String(e));
    showToast(`Save failed: ${e}`);
  }
}

async function handleSaveAllAsZip() {
  if (downloadedFiles.length === 0) {
    showToast("No downloaded MP3 files available.");
    return;
  }
  const zipPath = await save({
    title: "Save All Downloaded MP3s as ZIP",
    defaultPath: "Hukam_YT_MP3_Bundle.zip",
    filters: [{ name: "ZIP Archive", extensions: ["zip"] }],
  });
  if (!zipPath) return;

  try {
    const count = await invoke<number>("cmd_export_zip", {
      files: downloadedFiles,
      zipPath,
    });
    appendLog("success", `Exported ${count} MP3 file(s) to ZIP: ${zipPath}`);
    showToast(`Saved ${count} MP3 file(s) into ZIP!`);
  } catch (e) {
    appendLog("error", String(e));
    showToast(`ZIP export failed: ${e}`);
  }
}

async function handleUpdateYtDlp() {
  const b1 = $<HTMLButtonElement>("btn-hdr-update");
  const b2 = $<HTMLButtonElement>("btn-diag-update");
  b1.disabled = true;
  b2.disabled = true;
  b1.querySelector("span")!.textContent = "Updating...";
  showToast("Checking & updating yt-dlp engine...");

  try {
    const res = await invoke<UpdateResult>("cmd_update_yt_dlp");
    showToast(res.message);
    await refreshEnvStatus();
  } catch (e) {
    showToast(`Update error: ${e}`);
  } finally {
    b1.disabled = false;
    b2.disabled = false;
    b1.querySelector("span")!.textContent = "Update yt-dlp";
  }
}

async function init() {
  // Tab switching
  document.querySelectorAll<HTMLButtonElement>(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`tab-${btn.dataset.tab}`).classList.add("active");
    });
  });

  // Load persisted settings & saved custom cookies
  const settings = await invoke<AppSettings>("cmd_load_settings");
  $<HTMLInputElement>("input-output-dir").value = settings.output_dir;
  $<HTMLInputElement>("chk-ask-before").checked = settings.ask_before_download;
  $<HTMLInputElement>("chk-stage-save").checked = settings.stage_then_save;
  $<HTMLSelectElement>("sel-bitrate").value = settings.bitrate || "320";
  $<HTMLInputElement>("chk-playlists").checked = settings.allow_playlists;
  $<HTMLInputElement>("chk-embed-meta").checked = settings.embed_metadata;
  $<HTMLInputElement>("chk-embed-thumb").checked = settings.embed_thumbnail;
  $<HTMLInputElement>("chk-fallback").checked = settings.fallback_enabled;
  $<HTMLSelectElement>("sel-workers").value = String(settings.max_workers || 2);
  setSelectedCookieMode(settings.cookie_mode || "none");
  $<HTMLInputElement>("input-cookie-file").value = settings.cookie_file_path || "";
  $<HTMLSelectElement>("sel-browser").value = settings.cookie_browser || "chrome";
  activeRunDir = settings.output_dir;

  const savedCookies = await invoke<string>("cmd_read_custom_cookies");
  if (savedCookies) {
    $<HTMLTextAreaElement>("txt-cookies").value = savedCookies;
    $("lbl-cookie-status").textContent = "Saved custom cookies loaded.";
    $("lbl-cookie-status").style.color = "#34d399";
  }

  // Persist on setting changes
  [
    "input-output-dir",
    "chk-ask-before",
    "chk-stage-save",
    "sel-bitrate",
    "chk-playlists",
    "chk-embed-meta",
    "chk-embed-thumb",
    "chk-fallback",
    "sel-workers",
    "input-cookie-file",
    "sel-browser",
  ].forEach((id) => $(id).addEventListener("change", persistSettings));
  document.querySelectorAll('input[name="cookie-mode"]').forEach((r) =>
    r.addEventListener("change", persistSettings)
  );

  // Header actions
  $("btn-hdr-update").addEventListener("click", handleUpdateYtDlp);
  $("btn-diag-update").addEventListener("click", handleUpdateYtDlp);
  $("btn-open-labs").addEventListener("click", () => openUrl("https://labs.likehukam.com/"));

  // Bulk URL controls
  $("txt-urls").addEventListener("input", () => void refreshLinkCount());

  $("btn-import-txt").addEventListener("click", async () => {
    const selected = await open({
      multiple: false,
      title: "Import Bulk YouTube Links (.txt)",
      filters: [{ name: "Text Files", extensions: ["txt"] }],
    });
    if (!selected || typeof selected !== "string") return;
    try {
      const imported = await invoke<ParsedUrls>("cmd_import_txt", { path: selected });
      if (imported.valid.length === 0) {
        showToast("No valid YouTube links found in selected .txt file.");
        return;
      }
      const ta = $<HTMLTextAreaElement>("txt-urls");
      const combined = (ta.value.trim() ? ta.value.trim() + "\n" : "") + imported.valid.join("\n");
      const merged = await invoke<ParsedUrls>("cmd_parse_urls", { rawText: combined });
      ta.value = merged.valid.join("\n");
      await refreshLinkCount();
      appendLog("info", `Imported ${imported.valid.length} YouTube link(s) from .txt`);
      showToast(`Imported ${imported.valid.length} YouTube link(s)!`);
    } catch (e) {
      showToast(`Import failed: ${e}`);
    }
  });

  $("btn-export-txt").addEventListener("click", async () => {
    const parsed = await invoke<ParsedUrls>("cmd_parse_urls", {
      rawText: $<HTMLTextAreaElement>("txt-urls").value,
    });
    if (parsed.valid.length === 0) {
      showToast("No valid YouTube links to export.");
      return;
    }
    const target = await save({
      title: "Export YouTube Links (.txt)",
      defaultPath: "youtube_links.txt",
      filters: [{ name: "Text Files", extensions: ["txt"] }],
    });
    if (!target) return;
    await invoke("cmd_export_txt", { path: target, urls: parsed.valid });
    showToast(`Exported ${parsed.valid.length} link(s) to .txt`);
  });

  $("btn-paste-urls").addEventListener("click", async () => {
    try {
      const clip = await navigator.clipboard.readText();
      if (!clip) return;
      const ta = $<HTMLTextAreaElement>("txt-urls");
      ta.value = (ta.value.trim() ? ta.value.trim() + "\n" : "") + clip.trim();
      await refreshLinkCount();
    } catch {
      showToast("Use Ctrl+V to paste links into the box.");
    }
  });

  $("btn-clear-urls").addEventListener("click", async () => {
    $<HTMLTextAreaElement>("txt-urls").value = "";
    await refreshLinkCount();
  });

  // Folder controls
  $("btn-browse-dir").addEventListener("click", async () => {
    const selected = await open({
      directory: true,
      multiple: false,
      title: "Select MP3 Save Folder",
      defaultPath: $<HTMLInputElement>("input-output-dir").value || undefined,
    });
    if (selected && typeof selected === "string") {
      $<HTMLInputElement>("input-output-dir").value = selected;
      activeRunDir = selected;
      await persistSettings();
    }
  });

  $("btn-open-dir").addEventListener("click", async () => {
    const dir = activeRunDir || $<HTMLInputElement>("input-output-dir").value;
    if (dir) {
      try {
        await openPath(dir);
      } catch (e) {
        showToast(`Could not open folder: ${e}`);
      }
    }
  });

  // Download actions
  $("btn-start").addEventListener("click", () => void startBatch());
  $("btn-stop").addEventListener("click", () => void invoke("cmd_stop_batch"));
  $("btn-retry").addEventListener("click", () => {
    const failed = Array.from(queueState.values())
      .filter((r) => r.status === "failed" || r.status === "cancelled")
      .map((r) => r.url);
    if (failed.length > 0) void startBatch(failed);
  });
  $("btn-save-all").addEventListener("click", () => void handleSaveAllToFolder(false));
  $("btn-save-zip").addEventListener("click", () => void handleSaveAllAsZip());

  // Cookies controls
  $("btn-browse-cookie").addEventListener("click", async () => {
    const selected = await open({
      multiple: false,
      title: "Select Netscape cookies.txt File",
      filters: [{ name: "Text Files", extensions: ["txt"] }],
    });
    if (selected && typeof selected === "string") {
      $<HTMLInputElement>("input-cookie-file").value = selected;
      setSelectedCookieMode("custom_file");
      await persistSettings();
      $("lbl-cookie-status").textContent = `Selected file: ${selected}`;
      $("lbl-cookie-status").style.color = "#34d399";
    }
  });

  $("btn-load-cookie-box").addEventListener("click", async () => {
    const selected = await open({
      multiple: false,
      title: "Load cookies.txt into Editor",
      filters: [{ name: "Text Files", extensions: ["txt"] }],
    });
    if (!selected || typeof selected !== "string") return;
    try {
      const content = await invoke<string>("cmd_read_text_file", { path: selected });
      $<HTMLTextAreaElement>("txt-cookies").value = content;
      const res = await invoke<CookieValidationResult>("cmd_save_custom_cookies", { rawText: content });
      $("lbl-cookie-status").textContent = res.message;
      $("lbl-cookie-status").style.color = res.ok ? "#34d399" : "#f87171";
      if (res.ok) {
        setSelectedCookieMode("custom_paste");
        await persistSettings();
      }
    } catch (e) {
      showToast(`Failed to load cookies: ${e}`);
    }
  });

  $("btn-save-cookies").addEventListener("click", async () => {
    const raw = $<HTMLTextAreaElement>("txt-cookies").value;
    const res = await invoke<CookieValidationResult>("cmd_save_custom_cookies", { rawText: raw });
    $("lbl-cookie-status").textContent = res.message;
    $("lbl-cookie-status").style.color = res.ok ? "#34d399" : "#f87171";
    if (res.ok) {
      setSelectedCookieMode("custom_paste");
      await persistSettings();
      showToast(res.message);
    } else {
      showToast(res.message);
    }
  });

  $("btn-clear-cookies").addEventListener("click", async () => {
    $<HTMLTextAreaElement>("txt-cookies").value = "";
    await invoke("cmd_save_custom_cookies", { rawText: "" });
    if (getSelectedCookieMode() === "custom_paste") {
      setSelectedCookieMode("none");
      await persistSettings();
    }
    $("lbl-cookie-status").textContent = "Custom cookies cleared.";
    $("lbl-cookie-status").style.color = "#94a3b8";
  });

  // Diagnostics & Log controls
  $("btn-diag-setup").addEventListener("click", async () => {
    showToast("Verifying yt-dlp and FFmpeg...");
    try {
      await invoke("cmd_setup_engines");
      await refreshEnvStatus();
      showToast("yt-dlp and FFmpeg verified!");
    } catch (e) {
      showToast(`Setup error: ${e}`);
    }
  });

  $("btn-copy-logs").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("log-console").innerText);
    showToast("Activity log copied.");
  });

  $("btn-clear-logs").addEventListener("click", () => {
    $("log-console").innerHTML = "";
  });

  // Backend event listeners
  await listen<LogEvent>("app-log", (e) => {
    appendLog(e.payload.level, e.payload.message, e.payload.timestamp);
  });

  await listen<DownloadItemUpdate>("download-item-update", (e) => {
    queueState.set(e.payload.index, e.payload);
    renderQueue();
  });

  await listen<BatchDoneEvent>("batch-done", async (e) => {
    setRunningUI(false);
    const { files, run_dir, staged, cancelled, fatal_error } = e.payload;
    activeRunDir = run_dir;
    activeRunStaged = staged;
    downloadedFiles = files;

    if (fatal_error) {
      showToast(`Engine error: ${fatal_error}`);
      return;
    }

    const failedCount = Array.from(queueState.values()).filter(
      (r) => r.status === "failed" || r.status === "cancelled"
    ).length;

    $<HTMLButtonElement>("btn-retry").disabled = failedCount === 0;
    $<HTMLButtonElement>("btn-save-all").disabled = files.length === 0;
    $<HTMLButtonElement>("btn-save-zip").disabled = files.length === 0;

    await refreshEnvStatus();

    if (cancelled) {
      showToast(`Stopped. ${files.length} MP3 file(s) completed.`);
      return;
    }

    if (staged && files.length > 0) {
      showToast(`${files.length} MP3(s) ready! Choose where to save them.`);
      await handleSaveAllToFolder(true);
    } else if (files.length > 0) {
      showToast(`Completed! ${files.length} MP3 file(s) saved.`);
    }
  });

  // Startup version check
  await refreshEnvStatus();
  appendLog("info", "Hukam YT MP3 Downloader Pro v2.0.0 (Rust + Tauri) initialized.");
}

window.addEventListener("DOMContentLoaded", () => {
  void init();
});
