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
  status: string; // queued, preparing, downloading, converting, done, failed, cancelled
  stage_text: string;
  speed: string;
  progress: number;
  client_used: string;
  cookie_warning: boolean;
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
let currentOutputDir = "";
let selectedBitrate = "320";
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

function switchView(viewName: "download" | "settings") {
  document.querySelectorAll<HTMLButtonElement>(".nav-pill").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === viewName);
  });
  document.querySelectorAll<HTMLElement>(".view").forEach((v) => {
    v.classList.toggle("active", v.id === `view-${viewName}`);
  });
}

function appendLog(level: string, message: string, timestamp?: string) {
  const consoleEl = $("log-console");
  const ts = timestamp || new Date().toTimeString().slice(0, 8);
  const div = document.createElement("div");
  div.className = `log-line log-${level}`;
  div.textContent = `[${ts}] ${message}`;
  consoleEl.appendChild(div);
  consoleEl.scrollTop = consoleEl.scrollHeight;
}

function folderBasename(path: string): string {
  const clean = path.replace(/[\\/]+$/, "");
  const parts = clean.split(/[\\/]/);
  return parts[parts.length - 1] || clean || "Music";
}

function updateFolderLabels(dir: string) {
  currentOutputDir = dir;
  $("lbl-folder-name").textContent = folderBasename(dir);
  $("btn-browse-dir").title = `Save folder: ${dir}`;
  $("lbl-settings-folder").textContent = dir;
}

function getSelectedCookieMode(): string {
  const checked = document.querySelector<HTMLInputElement>('input[name="cookie-mode"]:checked');
  return checked?.value || "none";
}

function setSelectedCookieMode(mode: string) {
  const normalized = mode === "custom_file" ? "custom_paste" : mode;
  const radio = document.querySelector<HTMLInputElement>(
    `input[name="cookie-mode"][value="${normalized}"]`
  );
  if (radio) radio.checked = true;
  $("browser-picker-row").classList.toggle("hidden", normalized !== "browser");
}

function setBitrate(bitrate: string) {
  selectedBitrate = bitrate || "320";
  document.querySelectorAll<HTMLButtonElement>("#quality-segmented .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.bitrate === selectedBitrate);
  });
}

function collectSettings(): AppSettings {
  const saveMode = $<HTMLSelectElement>("sel-save-mode").value;
  const embedBoth = $<HTMLInputElement>("chk-embed-meta").checked;
  return {
    output_dir: currentOutputDir,
    ask_before_download: saveMode === "ask_before",
    stage_then_save: saveMode === "stage_after",
    bitrate: selectedBitrate,
    allow_playlists: $<HTMLInputElement>("chk-playlists").checked,
    embed_metadata: embedBoth,
    embed_thumbnail: embedBoth,
    cookie_mode: getSelectedCookieMode(),
    cookie_file_path: "",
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

async function refreshCookieStatusPill() {
  const mode = getSelectedCookieMode();
  const count = await invoke<number>("cmd_count_custom_cookies");
  const pill = $("cookie-status-pill");
  if (mode === "custom_paste" && count > 0) {
    pill.textContent = `Active · ${count} cookies saved`;
    pill.classList.add("active");
  } else if (mode === "browser") {
    const b = $<HTMLSelectElement>("sel-browser").value;
    pill.textContent = `Using ${b.charAt(0).toUpperCase() + b.slice(1)} Login`;
    pill.classList.add("active");
  } else {
    pill.textContent = "Automatic Mode";
    pill.classList.remove("active");
  }
}

async function refreshLinkCount() {
  const raw = $<HTMLTextAreaElement>("txt-urls").value;
  const hasText = raw.trim().length > 0;
  $("btn-clear-urls").classList.toggle("hidden", !hasText);

  if (!hasText) {
    $("lbl-link-count").classList.add("hidden");
    $("btn-export-txt").classList.add("hidden");
    return;
  }

  const parsed = await invoke<ParsedUrls>("cmd_parse_urls", { rawText: raw });
  const pill = $("lbl-link-count");
  pill.classList.remove("hidden");
  $("btn-export-txt").classList.toggle("hidden", parsed.valid.length === 0);

  if (parsed.valid.length === 0) {
    pill.textContent = "No YouTube links detected";
    pill.style.color = "#fbbf24";
  } else {
    pill.textContent = `${parsed.valid.length} link${parsed.valid.length === 1 ? "" : "s"} ready`;
    pill.style.color = "";
  }
}

async function refreshEnvStatus() {
  const env = await invoke<EnvStatus>("cmd_get_env_status");
  const dot = $("hdr-dot");
  const statusTxt = $("hdr-status-text");

  if (env.ready) {
    dot.classList.remove("warn");
    statusTxt.textContent = "Ready";
  } else {
    dot.classList.add("warn");
    statusTxt.textContent = "Auto-setup on first download";
  }

  const ver = env.yt_dlp_version ? `Engine ${env.yt_dlp_version}` : "Engine installs automatically";
  const ff = env.ffmpeg_path ? "Audio converter ready" : "Audio converter installs automatically";
  $("lbl-engine-status").textContent = `${ver} · ${ff}`;
}

function escapeHtml(s: string): string {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function iconForStatus(status: string): string {
  if (status === "done") {
    return `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"></polyline></svg>`;
  }
  if (status === "failed") {
    return `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><circle cx="12" cy="12" r="9"></circle><line x1="12" y1="8" x2="12" y2="12"></line><line x1="12" y1="16" x2="12.01" y2="16"></line></svg>`;
  }
  if (status === "preparing" || status === "converting") {
    return `<svg class="spin" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M21 12a9 9 0 1 1-6.219-8.56"></path></svg>`;
  }
  return `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18V5l12-2v13"></path><circle cx="6" cy="18" r="3"></circle><circle cx="18" cy="16" r="3"></circle></svg>`;
}

function renderQueue() {
  const container = $("queue-list");
  if (queueState.size === 0) {
    $("overall-progress-wrap").classList.add("hidden");
    return;
  }

  $("overall-progress-wrap").classList.remove("hidden");
  const items = Array.from(queueState.values()).sort((a, b) => a.index - b.index);
  let done = 0;
  let failed = 0;
  let sumPct = 0;

  container.innerHTML = items
    .map((item) => {
      if (item.status === "done") done++;
      if (item.status === "failed") failed++;
      const pct = Math.round(Math.max(0, Math.min(100, item.progress || 0)));
      sumPct += pct;

      const title = item.title || item.url;
      const metaText = item.stage_text || (item.status === "queued" ? "Waiting..." : "");
      const isIndeterminate =
        item.status === "preparing" || item.status === "converting";

      return `
        <div class="track-card">
          <div class="track-icon st-${item.status}">
            ${iconForStatus(item.status)}
          </div>
          <div class="track-body">
            <div class="track-head">
              <div class="track-title" title="${escapeHtml(title)}">${escapeHtml(title)}</div>
              <span class="track-meta st-${item.status}">${escapeHtml(metaText)}</span>
            </div>
            <div class="track-bar">
              <div class="track-fill st-${item.status} ${isIndeterminate ? "indeterminate" : ""}" style="width:${isIndeterminate ? 38 : pct}%"></div>
            </div>
          </div>
        </div>
      `;
    })
    .join("");

  const overall = Math.round(sumPct / items.length);
  $("overall-bar").style.width = `${overall}%`;

  if (isRunning) {
    $("lbl-overall-stats").textContent = `${done} of ${items.length} finished · ${overall}%`;
  } else if (done === items.length && done > 0) {
    $("lbl-overall-stats").textContent = `All ${done} MP3${done === 1 ? "" : "s"} saved!`;
  } else {
    $("lbl-overall-stats").textContent = `${done} saved${failed > 0 ? ` · ${failed} failed` : ""}`;
  }
}

function setRunningUI(running: boolean) {
  isRunning = running;
  $("btn-start").classList.toggle("hidden", running);
  $("btn-stop").classList.toggle("hidden", !running);
  if (running) {
    $("post-actions").classList.add("hidden");
    $("cookie-banner").classList.add("hidden");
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
    urls = parsed.valid;
  }

  if (urls.length === 0) {
    showToast("Paste at least one YouTube link first.");
    return;
  }

  const settings = collectSettings();

  if (!settings.stage_then_save && settings.ask_before_download) {
    const selected = await open({
      directory: true,
      multiple: false,
      title: "Choose Folder to Save Your MP3s",
      defaultPath: settings.output_dir || undefined,
    });
    if (!selected || typeof selected !== "string") return;
    settings.output_dir = selected;
    updateFolderLabels(selected);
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
      stage_text: "Waiting...",
      speed: "",
      progress: 0,
      client_used: "",
      cookie_warning: false,
      output_paths: [],
      error: "",
    });
  });

  setRunningUI(true);
  renderQueue();
  $("lbl-overall-stats").textContent = `Preparing ${urls.length} track${urls.length === 1 ? "" : "s"}...`;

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
    showToast("No downloaded MP3s available to save.");
    return;
  }
  const dest = await open({
    directory: true,
    multiple: false,
    title: "Choose Folder to Save All MP3s",
    defaultPath: currentOutputDir || undefined,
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
    updateFolderLabels(dest);
    await persistSettings();
    showToast(`Saved ${res.count} MP3${res.count === 1 ? "" : "s"} to ${folderBasename(dest)}!`);
  } catch (e) {
    appendLog("error", String(e));
    showToast(`Could not save files: ${e}`);
  }
}

async function handleSaveAllAsZip() {
  if (downloadedFiles.length === 0) return;
  const zipPath = await save({
    title: "Save All MP3s as ZIP",
    defaultPath: "Hukam_MP3_Songs.zip",
    filters: [{ name: "ZIP Archive", extensions: ["zip"] }],
  });
  if (!zipPath) return;

  try {
    const count = await invoke<number>("cmd_export_zip", {
      files: downloadedFiles,
      zipPath,
    });
    showToast(`Exported ${count} MP3${count === 1 ? "" : "s"} into ZIP!`);
  } catch (e) {
    appendLog("error", String(e));
    showToast(`ZIP export failed: ${e}`);
  }
}

async function handleBrowseFolder() {
  const selected = await open({
    directory: true,
    multiple: false,
    title: "Select Default MP3 Save Folder",
    defaultPath: currentOutputDir || undefined,
  });
  if (selected && typeof selected === "string") {
    updateFolderLabels(selected);
    activeRunDir = selected;
    await persistSettings();
    showToast(`Save folder set to ${folderBasename(selected)}`);
  }
}

async function handleUpdateEngine() {
  const btn = $<HTMLButtonElement>("btn-update-engine");
  btn.disabled = true;
  btn.textContent = "Updating...";
  showToast("Updating download engine...");

  try {
    const res = await invoke<UpdateResult>("cmd_update_yt_dlp");
    showToast(res.ok ? "Download engine is up to date!" : res.message);
    await refreshEnvStatus();
  } catch (e) {
    showToast(`Update failed: ${e}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "Update Engine";
  }
}

async function init() {
  // Navigation
  document.querySelectorAll<HTMLButtonElement>(".nav-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      switchView(btn.dataset.view === "settings" ? "settings" : "download");
    });
  });
  $("btn-status-pill").addEventListener("click", () => switchView("settings"));
  $("btn-banner-settings").addEventListener("click", () => {
    $("cookie-banner").classList.add("hidden");
    switchView("settings");
  });
  $("btn-banner-close").addEventListener("click", () => $("cookie-banner").classList.add("hidden"));

  // Load settings
  const settings = await invoke<AppSettings>("cmd_load_settings");
  updateFolderLabels(settings.output_dir);
  activeRunDir = settings.output_dir;
  setBitrate(settings.bitrate || "320");

  const saveMode = settings.stage_then_save
    ? "stage_after"
    : settings.ask_before_download
    ? "ask_before"
    : "direct";
  $<HTMLSelectElement>("sel-save-mode").value = saveMode;

  $<HTMLInputElement>("chk-fallback").checked = settings.fallback_enabled;
  $<HTMLInputElement>("chk-embed-meta").checked = settings.embed_metadata;
  $<HTMLInputElement>("chk-playlists").checked = settings.allow_playlists;
  $<HTMLSelectElement>("sel-workers").value = String(settings.max_workers || 2);
  $<HTMLSelectElement>("sel-browser").value = settings.cookie_browser || "chrome";

  const savedCookies = await invoke<string>("cmd_read_custom_cookies");
  if (savedCookies) {
    $<HTMLTextAreaElement>("txt-cookies").value = savedCookies;
  }
  setSelectedCookieMode(settings.cookie_mode || (savedCookies ? "custom_paste" : "none"));
  await refreshCookieStatusPill();

  // Quality segmented buttons
  document.querySelectorAll<HTMLButtonElement>("#quality-segmented .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      setBitrate(btn.dataset.bitrate || "320");
      void persistSettings();
    });
  });

  // Setting change persistence
  ["sel-save-mode", "chk-fallback", "chk-embed-meta", "chk-playlists", "sel-workers", "sel-browser"].forEach(
    (id) =>
      $(id).addEventListener("change", () => {
        void persistSettings();
        void refreshCookieStatusPill();
      })
  );

  document.querySelectorAll<HTMLInputElement>('input[name="cookie-mode"]').forEach((r) =>
    r.addEventListener("change", () => {
      setSelectedCookieMode(r.value);
      void persistSettings();
      void refreshCookieStatusPill();
    })
  );

  // Links input actions
  $("txt-urls").addEventListener("input", () => void refreshLinkCount());

  $("btn-paste-urls").addEventListener("click", async () => {
    try {
      const clip = await navigator.clipboard.readText();
      if (!clip) {
        showToast("Clipboard is empty.");
        return;
      }
      const ta = $<HTMLTextAreaElement>("txt-urls");
      ta.value = (ta.value.trim() ? ta.value.trim() + "\n" : "") + clip.trim();
      await refreshLinkCount();
    } catch {
      showToast("Press Ctrl+V inside the box to paste.");
    }
  });

  $("btn-import-txt").addEventListener("click", async () => {
    const selected = await open({
      multiple: false,
      title: "Import YouTube Links (.txt)",
      filters: [{ name: "Text Files", extensions: ["txt"] }],
    });
    if (!selected || typeof selected !== "string") return;
    try {
      const imported = await invoke<ParsedUrls>("cmd_import_txt", { path: selected });
      if (imported.valid.length === 0) {
        showToast("No YouTube links found in that file.");
        return;
      }
      const ta = $<HTMLTextAreaElement>("txt-urls");
      const combined = (ta.value.trim() ? ta.value.trim() + "\n" : "") + imported.valid.join("\n");
      const merged = await invoke<ParsedUrls>("cmd_parse_urls", { rawText: combined });
      ta.value = merged.valid.join("\n");
      await refreshLinkCount();
      showToast(`Added ${imported.valid.length} YouTube link${imported.valid.length === 1 ? "" : "s"}!`);
    } catch (e) {
      showToast(`Could not read file: ${e}`);
    }
  });

  $("btn-export-txt").addEventListener("click", async () => {
    const parsed = await invoke<ParsedUrls>("cmd_parse_urls", {
      rawText: $<HTMLTextAreaElement>("txt-urls").value,
    });
    if (parsed.valid.length === 0) return;
    const target = await save({
      title: "Export YouTube Links (.txt)",
      defaultPath: "youtube_links.txt",
      filters: [{ name: "Text Files", extensions: ["txt"] }],
    });
    if (!target) return;
    await invoke("cmd_export_txt", { path: target, urls: parsed.valid });
    showToast(`Exported ${parsed.valid.length} links.`);
  });

  $("btn-clear-urls").addEventListener("click", async () => {
    $<HTMLTextAreaElement>("txt-urls").value = "";
    await refreshLinkCount();
  });

  // Folder buttons
  $("btn-browse-dir").addEventListener("click", () => void handleBrowseFolder());
  $("btn-settings-folder").addEventListener("click", () => void handleBrowseFolder());
  $("btn-open-dir").addEventListener("click", async () => {
    const dir = activeRunDir || currentOutputDir;
    if (dir) {
      try {
        await openPath(dir);
      } catch (e) {
        showToast(`Could not open folder: ${e}`);
      }
    }
  });

  // Primary download actions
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

  // Cookies buttons
  $("btn-load-cookie-box").addEventListener("click", async () => {
    const selected = await open({
      multiple: false,
      title: "Select cookies.txt File",
      filters: [{ name: "Text Files", extensions: ["txt"] }],
    });
    if (!selected || typeof selected !== "string") return;
    try {
      const content = await invoke<string>("cmd_read_text_file", { path: selected });
      $<HTMLTextAreaElement>("txt-cookies").value = content;
      const res = await invoke<CookieValidationResult>("cmd_save_custom_cookies", { rawText: content });
      $("lbl-cookie-feedback").textContent = res.message;
      if (res.ok) {
        setSelectedCookieMode("custom_paste");
        await persistSettings();
        await refreshCookieStatusPill();
        showToast(res.message);
      } else {
        showToast(res.message);
      }
    } catch (e) {
      showToast(`Failed to read cookies file: ${e}`);
    }
  });

  $("btn-save-cookies").addEventListener("click", async () => {
    const raw = $<HTMLTextAreaElement>("txt-cookies").value;
    const res = await invoke<CookieValidationResult>("cmd_save_custom_cookies", { rawText: raw });
    $("lbl-cookie-feedback").textContent = res.message;
    if (res.ok) {
      setSelectedCookieMode("custom_paste");
      await persistSettings();
      await refreshCookieStatusPill();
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
    await refreshCookieStatusPill();
    $("lbl-cookie-feedback").textContent = "Saved cookies cleared.";
    showToast("Saved cookies cleared.");
  });

  // Engine & Log buttons
  $("btn-update-engine").addEventListener("click", () => void handleUpdateEngine());
  $("btn-verify-engine").addEventListener("click", async () => {
    showToast("Verifying download engine...");
    try {
      await invoke("cmd_setup_engines");
      await refreshEnvStatus();
      showToast("Engine verified and ready!");
    } catch (e) {
      showToast(`Setup error: ${e}`);
    }
  });
  $("btn-open-labs").addEventListener("click", () => openUrl("https://labs.likehukam.com/"));
  $("btn-copy-logs").addEventListener("click", async () => {
    await navigator.clipboard.writeText($("log-console").innerText);
    showToast("Technical log copied.");
  });
  $("btn-clear-logs").addEventListener("click", () => {
    $("log-console").innerHTML = "";
  });

  // Live backend events
  await listen<LogEvent>("app-log", (e) => {
    appendLog(e.payload.level, e.payload.message, e.payload.timestamp);
  });

  await listen<DownloadItemUpdate>("download-item-update", (e) => {
    queueState.set(e.payload.index, e.payload);
    if (e.payload.cookie_warning) {
      $("cookie-banner").classList.remove("hidden");
    }
    renderQueue();
  });

  await listen<BatchDoneEvent>("batch-done", async (e) => {
    setRunningUI(false);
    const { files, run_dir, staged, cancelled, fatal_error } = e.payload;
    activeRunDir = run_dir;
    activeRunStaged = staged;
    downloadedFiles = files;

    if (fatal_error) {
      showToast(`Setup issue: ${fatal_error}`);
      return;
    }

    const failedCount = Array.from(queueState.values()).filter(
      (r) => r.status === "failed" || r.status === "cancelled"
    ).length;

    const showPost = files.length > 0 || failedCount > 0;
    $("post-actions").classList.toggle("hidden", !showPost);
    $("btn-retry").classList.toggle("hidden", failedCount === 0);
    $("btn-save-all").classList.toggle("hidden", files.length === 0);
    $("btn-save-zip").classList.toggle("hidden", files.length === 0);

    renderQueue();
    await refreshEnvStatus();

    if (cancelled) {
      showToast(`Stopped. ${files.length} MP3${files.length === 1 ? "" : "s"} completed.`);
      return;
    }

    if (staged && files.length > 0) {
      showToast(`${files.length} MP3${files.length === 1 ? "" : "s"} ready! Pick where to save.`);
      await handleSaveAllToFolder(true);
    } else if (files.length > 0) {
      showToast(`Finished! ${files.length} MP3${files.length === 1 ? "" : "s"} saved.`);
    }
  });

  await refreshEnvStatus();
}

window.addEventListener("DOMContentLoaded", () => {
  void init();
});

// Mandatory Supabase Email OTP Auth Gate
const SUPABASE_URL = "https://qpmmuyvmpvicqmfimpnj.supabase.co";
const SUPABASE_KEY = "sb_publishable_mOk1uXwcU0te1876Ayjl8g_8YG4o88_";
const FN_BASE = `${SUPABASE_URL}/functions/v1`;

const authGate = document.getElementById("auth-gate");
const gateStepEmail = document.getElementById("gate-step-email");
const gateStepCode = document.getElementById("gate-step-code");
const gateEmail = document.getElementById("gate-email") as HTMLInputElement | null;
const gateCode = document.getElementById("gate-code") as HTMLInputElement | null;
const gateSendBtn = document.getElementById("gate-send-btn") as HTMLButtonElement | null;
const gateVerifyBtn = document.getElementById("gate-verify-btn") as HTMLButtonElement | null;
const gateBackBtn = document.getElementById("gate-back-btn") as HTMLButtonElement | null;
const gateMsg = document.getElementById("gate-msg");
const gateSentTo = document.getElementById("gate-sent-to");
const accountChip = document.getElementById("btn-account-chip") as HTMLButtonElement | null;
const accountEmailEl = document.getElementById("hdr-account-email");

function showAccountInTopbar(email: string) {
  if (accountChip && accountEmailEl) {
    accountEmailEl.textContent = `${email.split("@")[0]} · Sign Out`;
    accountChip.title = `Signed in as ${email} — Click to Sign Out`;
    accountChip.style.display = "inline-flex";
  }
}

accountChip?.addEventListener("click", () => {
  localStorage.removeItem("hukam_mp3_session");
  if (accountChip) accountChip.style.display = "none";
  if (gateStepCode) gateStepCode.style.display = "none";
  if (gateStepEmail) gateStepEmail.style.display = "block";
  if (gateCode) gateCode.value = "";
  if (gateMsg) gateMsg.textContent = "Signed out. Enter your email to sign in again.";
  if (authGate) authGate.style.display = "flex";
});

function getDeviceId(): string {
  let id = localStorage.getItem("hukam_device_id");
  if (!id) {
    id = `win-${crypto.randomUUID()}`;
    localStorage.setItem("hukam_device_id", id);
  }
  return id;
}

async function fetchProfile(userId: string, token: string) {
  return fetch(
    `${SUPABASE_URL}/rest/v1/profiles?id=eq.${userId}&select=id,email,plan,is_active`,
    {
      headers: {
        apikey: SUPABASE_KEY,
        Authorization: `Bearer ${token}`,
      },
    }
  );
}

async function verifyStoredSession(): Promise<boolean> {
  const raw = localStorage.getItem("hukam_mp3_session");
  if (!raw) return false;
  try {
    let s = JSON.parse(raw);
    if (!s?.access_token || !s?.user?.id) return false;
    let res = await fetchProfile(s.user.id, s.access_token);
    if (res.status === 401 && s.refresh_token) {
      const refRes = await fetch(`${SUPABASE_URL}/auth/v1/token?grant_type=refresh_token`, {
        method: "POST",
        headers: { apikey: SUPABASE_KEY, "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: s.refresh_token }),
      });
      if (refRes.ok) {
        const refreshed = await refRes.json();
        s = { ...s, access_token: refreshed.access_token, refresh_token: refreshed.refresh_token };
        localStorage.setItem("hukam_mp3_session", JSON.stringify(s));
        res = await fetchProfile(s.user.id, s.access_token);
      }
    }
    if (!res.ok) return false;
    const rows = await res.json();
    if (!Array.isArray(rows) || rows.length === 0 || rows[0].is_active === false) {
      localStorage.removeItem("hukam_mp3_session");
      return false;
    }
    showAccountInTopbar(rows[0].email || s.user.email || "Account");
    return true;
  } catch {
    return false;
  }
}

(async () => {
  const ok = await verifyStoredSession();
  if (ok && authGate) {
    authGate.style.display = "none";
  }
})();

gateBackBtn?.addEventListener("click", () => {
  if (gateStepCode) gateStepCode.style.display = "none";
  if (gateStepEmail) gateStepEmail.style.display = "block";
  if (gateMsg) gateMsg.textContent = "";
});

gateSendBtn?.addEventListener("click", async () => {
  const email = (gateEmail?.value || "").trim();
  if (gateMsg) gateMsg.textContent = "";
  if (gateSendBtn) {
    gateSendBtn.disabled = true;
    gateSendBtn.textContent = "Sending...";
  }
  try {
    const res = await fetch(`${FN_BASE}/send-otp`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Failed to send code");
    if (gateSentTo) gateSentTo.textContent = `Code sent to ${email}`;
    if (gateStepEmail) gateStepEmail.style.display = "none";
    if (gateStepCode) gateStepCode.style.display = "block";
  } catch (err: any) {
    if (gateMsg) gateMsg.textContent = err?.message || "Could not send code.";
  } finally {
    if (gateSendBtn) {
      gateSendBtn.disabled = false;
      gateSendBtn.textContent = "Send 6-Digit Code";
    }
  }
});

gateVerifyBtn?.addEventListener("click", async () => {
  const email = (gateEmail?.value || "").trim();
  const code = (gateCode?.value || "").trim();
  if (gateMsg) gateMsg.textContent = "";
  if (gateVerifyBtn) {
    gateVerifyBtn.disabled = true;
    gateVerifyBtn.textContent = "Verifying...";
  }
  try {
    const res = await fetch(`${FN_BASE}/verify-otp`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, code, device_id: getDeviceId() }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Invalid code");
    localStorage.setItem("hukam_mp3_session", JSON.stringify(data));
    showAccountInTopbar(data?.user?.email || email);
    if (authGate) authGate.style.display = "none";
  } catch (err: any) {
    if (gateMsg) gateMsg.textContent = err?.message || "Verification failed.";
  } finally {
    if (gateVerifyBtn) {
      gateVerifyBtn.disabled = false;
      gateVerifyBtn.textContent = "Verify & Unlock";
    }
  }
});
