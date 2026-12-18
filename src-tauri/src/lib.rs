mod binaries;
mod config;
mod downloader;
mod url_parser;

use binaries::{ensure_ffmpeg, ensure_yt_dlp, get_environment_status, update_yt_dlp, EnvStatus, UpdateResult};
use chrono::Local;
use config::{
    get_staging_dir, load_settings, normalize_and_save_custom_cookies, read_custom_cookies,
    save_settings, AppSettings, CookieValidationResult,
};
use downloader::{
    download_single_url, export_mp3_files, export_mp3_zip, prepare_engines, DownloadItemUpdate,
    ExportResult,
};
use serde::Serialize;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tauri::{AppHandle, Emitter, State};
use tokio::sync::Semaphore;
use url_parser::{extract_urls_from_text, load_urls_from_txt, save_urls_to_txt, ParsedUrls};

pub struct AppState {
    cancel_flag: Arc<AtomicBool>,
    is_running: Arc<AtomicBool>,
}

impl Default for AppState {
    fn default() -> Self {
        Self {
            cancel_flag: Arc::new(AtomicBool::new(false)),
            is_running: Arc::new(AtomicBool::new(false)),
        }
    }
}

#[derive(Debug, Clone, Serialize)]
struct LogEvent {
    timestamp: String,
    level: String,
    message: String,
}

#[derive(Debug, Clone, Serialize)]
struct BatchDoneEvent {
    files: Vec<String>,
    run_dir: String,
    staged: bool,
    cancelled: bool,
    fatal_error: Option<String>,
}

fn emit_log(app: &AppHandle, level: &str, message: &str) {
    let payload = LogEvent {
        timestamp: Local::now().format("%H:%M:%S").to_string(),
        level: level.to_string(),
        message: message.to_string(),
    };
    let _ = app.emit("app-log", payload);
}

#[tauri::command]
fn cmd_load_settings() -> AppSettings {
    load_settings()
}

#[tauri::command]
fn cmd_save_settings(settings: AppSettings) -> Result<(), String> {
    save_settings(&settings)
}

#[tauri::command]
fn cmd_read_custom_cookies() -> String {
    read_custom_cookies()
}

#[tauri::command]
fn cmd_save_custom_cookies(raw_text: String) -> CookieValidationResult {
    normalize_and_save_custom_cookies(&raw_text)
}

#[tauri::command]
fn cmd_count_custom_cookies() -> usize {
    let raw = read_custom_cookies();
    raw.lines()
        .filter(|l| {
            let s = l.trim();
            if s.is_empty() {
                return false;
            }
            if s.starts_with("#HttpOnly_") {
                return l.split('\t').count() >= 7;
            }
            !s.starts_with('#') && l.split('\t').count() >= 7
        })
        .count()
}

#[tauri::command]
fn cmd_parse_urls(raw_text: String) -> ParsedUrls {
    extract_urls_from_text(&raw_text)
}

#[tauri::command]
fn cmd_import_txt(path: String) -> Result<ParsedUrls, String> {
    load_urls_from_txt(Path::new(&path))
}

#[tauri::command]
fn cmd_export_txt(path: String, urls: Vec<String>) -> Result<(), String> {
    save_urls_to_txt(Path::new(&path), &urls)
}

#[tauri::command]
async fn cmd_get_env_status() -> EnvStatus {
    get_environment_status().await
}

#[tauri::command]
async fn cmd_setup_engines(app: AppHandle) -> Result<EnvStatus, String> {
    let _ = ensure_yt_dlp(|lvl, msg| emit_log(&app, lvl, msg)).await?;
    let _ = ensure_ffmpeg(|lvl, msg| emit_log(&app, lvl, msg)).await?;
    Ok(get_environment_status().await)
}

#[tauri::command]
async fn cmd_update_yt_dlp(app: AppHandle) -> UpdateResult {
    update_yt_dlp(|lvl, msg| emit_log(&app, lvl, msg)).await
}

#[tauri::command]
async fn cmd_start_batch(
    app: AppHandle,
    state: State<'_, AppState>,
    urls: Vec<String>,
    settings: AppSettings,
) -> Result<(), String> {
    if state.is_running.swap(true, Ordering::SeqCst) {
        return Err("A download batch is already running.".to_string());
    }
    state.cancel_flag.store(false, Ordering::SeqCst);
    let _ = save_settings(&settings);

    let (target_dir, staged) = if settings.stage_then_save {
        let run_id = Local::now().format("batch_%Y%m%d_%H%M%S").to_string();
        (get_staging_dir().join(run_id), true)
    } else {
        (PathBuf::from(settings.output_dir.trim()), false)
    };

    let cancel_flag = state.cancel_flag.clone();
    let is_running = state.is_running.clone();
    let app_handle = app.clone();

    tokio::spawn(async move {
        let engines = prepare_engines(&|lvl, msg| emit_log(&app_handle, lvl, msg)).await;
        let (yt_dlp_path, ffmpeg_path) = match engines {
            Ok(pair) => pair,
            Err(e) => {
                emit_log(&app_handle, "error", &e);
                let _ = app_handle.emit(
                    "batch-done",
                    BatchDoneEvent {
                        files: vec![],
                        run_dir: target_dir.to_string_lossy().to_string(),
                        staged,
                        cancelled: false,
                        fatal_error: Some(e),
                    },
                );
                is_running.store(false, Ordering::SeqCst);
                return;
            }
        };

        let concurrency = settings.max_workers.clamp(1, 3);
        let semaphore = Arc::new(Semaphore::new(concurrency));
        let mut handles = Vec::new();

        for (idx, url) in urls.into_iter().enumerate() {
            let permit = semaphore.clone().acquire_owned().await.unwrap();
            let app_c = app_handle.clone();
            let td = target_dir.clone();
            let st = settings.clone();
            let yt = yt_dlp_path.clone();
            let ff = ffmpeg_path.clone();
            let cf = cancel_flag.clone();

            let h = tokio::spawn(async move {
                let _permit = permit;
                download_single_url(
                    idx,
                    url,
                    td,
                    st,
                    yt,
                    ff,
                    cf,
                    |lvl, msg| emit_log(&app_c, lvl, msg),
                    |upd: DownloadItemUpdate| {
                        let _ = app_c.emit("download-item-update", upd);
                    },
                )
                .await
            });
            handles.push(h);
        }

        let mut all_files: Vec<String> = Vec::new();
        for h in handles {
            if let Ok(res) = h.await {
                for f in res.output_paths {
                    if !all_files.contains(&f) {
                        all_files.push(f);
                    }
                }
            }
        }

        let cancelled = cancel_flag.load(Ordering::Relaxed);
        let _ = app_handle.emit(
            "batch-done",
            BatchDoneEvent {
                files: all_files,
                run_dir: target_dir.to_string_lossy().to_string(),
                staged,
                cancelled,
                fatal_error: None,
            },
        );
        is_running.store(false, Ordering::SeqCst);
    });

    Ok(())
}

#[tauri::command]
fn cmd_stop_batch(app: AppHandle, state: State<'_, AppState>) {
    if state.is_running.load(Ordering::SeqCst) {
        state.cancel_flag.store(true, Ordering::SeqCst);
        emit_log(&app, "warn", "Stop requested — cancelling active downloads...");
    }
}

#[tauri::command]
fn cmd_export_mp3s(
    files: Vec<String>,
    destination_dir: String,
    move_files: bool,
) -> Result<ExportResult, String> {
    export_mp3_files(&files, &destination_dir, move_files)
}

#[tauri::command]
fn cmd_export_zip(files: Vec<String>, zip_path: String) -> Result<usize, String> {
    export_mp3_zip(&files, &zip_path)
}

#[tauri::command]
fn cmd_read_text_file(path: String) -> Result<String, String> {
    std::fs::read_to_string(path).map_err(|e| e.to_string())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .manage(AppState::default())
        .invoke_handler(tauri::generate_handler![
            cmd_load_settings,
            cmd_save_settings,
            cmd_read_custom_cookies,
            cmd_save_custom_cookies,
            cmd_count_custom_cookies,
            cmd_parse_urls,
            cmd_import_txt,
            cmd_export_txt,
            cmd_get_env_status,
            cmd_setup_engines,
            cmd_update_yt_dlp,
            cmd_start_batch,
            cmd_stop_batch,
            cmd_export_mp3s,
            cmd_export_zip,
            cmd_read_text_file,
        ])
        .run(tauri::generate_context!())
        .expect("error while running Hukam YT MP3 Downloader Pro");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_bulk_url_parser_and_cookie_validator() {
        let raw = "# comment\nhttps://www.youtube.com/watch?v=jNQXAC9IVRw\nhttps://youtu.be/jNQXAC9IVRw\nnot-a-link\nhttps://www.youtube.com/watch?v=jNQXAC9IVRw\n";
        let parsed = extract_urls_from_text(raw);
        assert_eq!(parsed.valid.len(), 2);
        assert_eq!(parsed.ignored.len(), 1);

        let backup = read_custom_cookies();
        let bad = normalize_and_save_custom_cookies("random text");
        assert!(!bad.ok);
        let good = normalize_and_save_custom_cookies(
            "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t2147483647\t__Secure-3PSID\t123\n.youtube.com\tTRUE\t/\tTRUE\t2147483647\tTEST\t123",
        );
        assert!(good.ok && good.count == 2);
        if !backup.trim().is_empty() {
            let _ = normalize_and_save_custom_cookies(&backup);
        } else {
            let _ = normalize_and_save_custom_cookies("");
        }
    }

    #[tokio::test]
    async fn test_real_youtube_mp3_download_and_export() {
        let tmp = std::env::temp_dir().join(format!(
            "hukam_yt_rust_test_{}",
            Local::now().timestamp_millis()
        ));
        let stage = tmp.join("stage");
        let saved = tmp.join("saved");
        let zip_path = tmp.join("bundle.zip");

        let (yt, ff) = prepare_engines(&|lvl, msg| println!("[{lvl}] {msg}"))
            .await
            .expect("engines ready");

        let settings = AppSettings {
            output_dir: stage.to_string_lossy().to_string(),
            bitrate: "320".to_string(),
            embed_metadata: true,
            embed_thumbnail: true,
            fallback_enabled: true,
            cookie_mode: "custom_paste".to_string(),
            ..Default::default()
        };

        let test_urls = [
            "https://www.youtube.com/watch?v=izSUAe1vbSA&list=RDizSUAe1vbSA&start_radio=1",
            "https://www.youtube.com/watch?v=05gfsFAZpnM&list=RD05gfsFAZpnM&start_radio=1",
        ];

        let mut all_mp3s = Vec::new();
        for (idx, url) in test_urls.iter().enumerate() {
            let saw_progress_flag = Arc::new(AtomicBool::new(false));
            let sp_clone = saw_progress_flag.clone();

            let res = download_single_url(
                idx,
                (*url).to_string(),
                stage.clone(),
                settings.clone(),
                yt.clone(),
                ff.clone(),
                Arc::new(AtomicBool::new(false)),
                |lvl, msg| println!("[{lvl}] {msg}"),
                move |upd| {
                    if upd.progress > 0.0 && upd.progress < 100.0 {
                        sp_clone.store(true, Ordering::Relaxed);
                    }
                },
            )
            .await;

            assert!(
                saw_progress_flag.load(Ordering::Relaxed),
                "Expected live progress updates for {url}"
            );
            assert_eq!(res.status, "done", "Download failed for {url}: {}", res.error);
            assert!(!res.output_paths.is_empty(), "No MP3 produced for {url}");
            let mp3_path = Path::new(&res.output_paths[0]);
            assert!(mp3_path.is_file(), "Missing MP3 file: {}", res.output_paths[0]);
            let sz = std::fs::metadata(mp3_path).map(|m| m.len()).unwrap_or(0);
            println!("[VERIFIED MP3 #{}] {} ({} bytes)", idx + 1, res.output_paths[0], sz);
            assert!(sz > 100_000, "MP3 too small: {sz} bytes");
            all_mp3s.push(res.output_paths[0].clone());
        }

        let exp = export_mp3_files(&all_mp3s, &saved.to_string_lossy(), false)
            .expect("export folder");
        assert_eq!(exp.count, 2);

        let zcnt = export_mp3_zip(&exp.files, &zip_path.to_string_lossy()).expect("export zip");
        assert_eq!(zcnt, 2);
        assert!(zip_path.is_file());

        let _ = std::fs::remove_dir_all(&tmp);
    }
}
