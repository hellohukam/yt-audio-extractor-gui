use crate::binaries::{ensure_ffmpeg, ensure_yt_dlp};
#[cfg(windows)]
use crate::binaries::CREATE_NO_WINDOW;
use crate::config::{get_custom_cookies_file, AppSettings};
use serde::Serialize;
use std::collections::HashSet;
use std::fs::{self, File};
use std::io;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tokio::io::{AsyncBufReadExt, BufReader};
use tokio::process::Command;
use zip::write::SimpleFileOptions;
use zip::{CompressionMethod, ZipWriter};

#[derive(Debug, Clone)]
pub struct FallbackStrategy {
    pub label: &'static str,
    pub player_client: Option<&'static str>,
    pub use_cookies: bool,
    pub format_selector: &'static str,
}

pub const FALLBACK_STRATEGIES: &[FallbackStrategy] = &[
    FallbackStrategy {
        label: "PC / Web",
        player_client: None,
        use_cookies: true,
        format_selector: "bestaudio/best",
    },
    FallbackStrategy {
        label: "Android VR / TV",
        player_client: Some("android_vr,tv_embedded"),
        use_cookies: false,
        format_selector: "bestaudio/best",
    },
    FallbackStrategy {
        label: "iOS / Safari",
        player_client: Some("ios,web_safari"),
        use_cookies: false,
        format_selector: "bestaudio/best",
    },
    FallbackStrategy {
        label: "Android / MWeb",
        player_client: Some("android,mweb"),
        use_cookies: false,
        format_selector: "bestaudio/best",
    },
    FallbackStrategy {
        label: "TV / Embedded",
        player_client: Some("tv,web_embedded,web"),
        use_cookies: true,
        format_selector: "bestaudio[ext=m4a]/bestaudio/best",
    },
];

#[derive(Debug, Clone, Serialize)]
pub struct DownloadItemUpdate {
    pub index: usize,
    pub url: String,
    pub title: String,
    pub status: String, // queued, downloading, converting, done, failed, cancelled
    pub progress: f32,
    pub client_used: String,
    pub output_paths: Vec<String>,
    pub error: String,
}

#[derive(Debug, Clone)]
enum CookieSource {
    None,
    File(String),
    Browser(String),
}

fn resolve_cookie_source(settings: &AppSettings) -> CookieSource {
    match settings.cookie_mode.to_lowercase().as_str() {
        "custom_paste" => {
            let p = get_custom_cookies_file();
            if p.is_file() && fs::metadata(&p).map(|m| m.len() > 0).unwrap_or(false) {
                CookieSource::File(p.to_string_lossy().to_string())
            } else {
                CookieSource::None
            }
        }
        "custom_file" => {
            let trimmed = settings.cookie_file_path.trim();
            if !trimmed.is_empty() && Path::new(trimmed).is_file() {
                CookieSource::File(trimmed.to_string())
            } else {
                CookieSource::None
            }
        }
        "browser" => {
            let b = settings.cookie_browser.trim().to_lowercase();
            if b.is_empty() {
                CookieSource::None
            } else {
                CookieSource::Browser(b)
            }
        }
        _ => CookieSource::None,
    }
}

fn is_cookie_lock_error(msg: &str) -> bool {
    let low = msg.to_lowercase();
    [
        "could not copy",
        "dpapi",
        "failed to decrypt",
        "database is locked",
        "permission denied",
        "cannot access the file",
        "cookie database",
    ]
    .iter()
    .any(|h| low.contains(h))
}

fn is_permanent_error(msg: &str) -> bool {
    let low = msg.to_lowercase();
    [
        "video unavailable",
        "this video has been removed",
        "account associated with this video has been terminated",
        "is not a valid url",
        "unsupported url",
    ]
    .iter()
    .any(|h| low.contains(h))
}

pub async fn prepare_engines<F>(log: &F) -> Result<(PathBuf, PathBuf), String>
where
    F: Fn(&str, &str) + Sync,
{
    let yt_dlp = ensure_yt_dlp(|lvl, msg| log(lvl, msg)).await?;
    let ffmpeg = ensure_ffmpeg(|lvl, msg| log(lvl, msg)).await?;
    Ok((yt_dlp, ffmpeg))
}

pub async fn download_single_url<FL, FU>(
    index: usize,
    url: String,
    target_dir: PathBuf,
    settings: AppSettings,
    yt_dlp_path: PathBuf,
    ffmpeg_path: PathBuf,
    cancel_flag: Arc<AtomicBool>,
    emit_log: FL,
    emit_update: FU,
) -> DownloadItemUpdate
where
    FL: Fn(&str, &str) + Send + Sync,
    FU: Fn(DownloadItemUpdate) + Send + Sync,
{
    let mut item = DownloadItemUpdate {
        index,
        url: url.clone(),
        title: String::new(),
        status: "downloading".to_string(),
        progress: 0.0,
        client_used: String::new(),
        output_paths: Vec::new(),
        error: String::new(),
    };
    emit_update(item.clone());

    if let Err(e) = fs::create_dir_all(&target_dir) {
        item.status = "failed".to_string();
        item.error = format!("Could not create output folder: {e}");
        emit_update(item.clone());
        return item;
    }

    let cookie_src = resolve_cookie_source(&settings);
    let strategies: &[FallbackStrategy] = if settings.fallback_enabled {
        FALLBACK_STRATEGIES
    } else {
        &FALLBACK_STRATEGIES[..1]
    };

    let mut browser_cookies_broken = false;
    let mut last_error = String::new();

    for (s_idx, strategy) in strategies.iter().enumerate() {
        if cancel_flag.load(Ordering::Relaxed) {
            item.status = "cancelled".to_string();
            item.error = "Cancelled by user".to_string();
            emit_update(item.clone());
            return item;
        }

        let effective_cookie = if !strategy.use_cookies {
            CookieSource::None
        } else if browser_cookies_broken && matches!(cookie_src, CookieSource::Browser(_)) {
            CookieSource::None
        } else {
            cookie_src.clone()
        };

        item.client_used = strategy.label.to_string();
        item.status = "downloading".to_string();
        item.progress = 0.0;
        emit_update(item.clone());

        if s_idx == 0 {
            emit_log("info", &format!("[{}] Starting ({}): {}", index + 1, strategy.label, url));
        } else {
            emit_log(
                "warn",
                &format!("[{}] Falling back to {} backend...", index + 1, strategy.label),
            );
        }

        let attempt = run_yt_dlp_attempt(
            &mut item,
            &url,
            &target_dir,
            &settings,
            &yt_dlp_path,
            &ffmpeg_path,
            strategy,
            &effective_cookie,
            settings.embed_thumbnail,
            &cancel_flag,
            &emit_log,
            &emit_update,
        )
        .await;

        match attempt {
            Ok(files) => {
                item.output_paths = files;
                item.progress = 100.0;
                item.status = "done".to_string();
                item.error.clear();
                emit_update(item.clone());
                emit_log(
                    "success",
                    &format!(
                        "[{}] Saved ({}): {} ({} MP3)",
                        index + 1,
                        strategy.label,
                        if item.title.is_empty() { &url } else { &item.title },
                        item.output_paths.len()
                    ),
                );
                return item;
            }
            Err(err_msg) => {
                if cancel_flag.load(Ordering::Relaxed) || err_msg == "CANCELLED" {
                    item.status = "cancelled".to_string();
                    item.error = "Cancelled by user".to_string();
                    emit_update(item.clone());
                    return item;
                }

                // Auto-recover if thumbnail embedding caused a failure
                if settings.embed_thumbnail
                    && (err_msg.to_lowercase().contains("thumbnail")
                        || err_msg.to_lowercase().contains("embedthumbnail"))
                {
                    emit_log(
                        "warn",
                        &format!("[{}] Cover art embed failed, retrying audio-only MP3...", index + 1),
                    );
                    if let Ok(files) = run_yt_dlp_attempt(
                        &mut item,
                        &url,
                        &target_dir,
                        &settings,
                        &yt_dlp_path,
                        &ffmpeg_path,
                        strategy,
                        &effective_cookie,
                        false,
                        &cancel_flag,
                        &emit_log,
                        &emit_update,
                    )
                    .await
                    {
                        item.output_paths = files;
                        item.progress = 100.0;
                        item.status = "done".to_string();
                        item.error.clear();
                        emit_update(item.clone());
                        emit_log("success", &format!("[{}] Saved ({}): {}", index + 1, strategy.label, item.title));
                        return item;
                    }
                }

                if matches!(effective_cookie, CookieSource::Browser(_)) && is_cookie_lock_error(&err_msg) {
                    browser_cookies_broken = true;
                    emit_log(
                        "warn",
                        &format!(
                            "[{}] Browser cookies locked on Windows. Continuing with fallback backends...",
                            index + 1
                        ),
                    );
                    last_error = err_msg;
                    continue;
                }

                let short_err: String = err_msg.chars().take(220).collect();
                emit_log("warn", &format!("[{}] {} failed: {}", index + 1, strategy.label, short_err));
                last_error = err_msg;

                if is_permanent_error(&last_error) {
                    break;
                }
            }
        }
    }

    item.status = "failed".to_string();
    item.error = if last_error.is_empty() {
        "All backends failed".to_string()
    } else {
        last_error
    };
    emit_update(item.clone());
    emit_log(
        "error",
        &format!(
            "[{}] Failed: {} — {}",
            index + 1,
            url,
            item.error.chars().take(240).collect::<String>()
        ),
    );
    item
}

#[allow(clippy::too_many_arguments)]
async fn run_yt_dlp_attempt<FL, FU>(
    item: &mut DownloadItemUpdate,
    url: &str,
    target_dir: &Path,
    settings: &AppSettings,
    yt_dlp_path: &Path,
    ffmpeg_path: &Path,
    strategy: &FallbackStrategy,
    cookie_src: &CookieSource,
    embed_thumb: bool,
    cancel_flag: &Arc<AtomicBool>,
    emit_log: &FL,
    emit_update: &FU,
) -> Result<Vec<String>, String>
where
    FL: Fn(&str, &str),
    FU: Fn(DownloadItemUpdate),
{
    let ffmpeg_dir = ffmpeg_path
        .parent()
        .unwrap_or_else(|| Path::new("."))
        .to_string_lossy()
        .to_string();

    let out_template = target_dir
        .join("%(title).140B.%(ext)s")
        .to_string_lossy()
        .to_string();

    let bitrate = format!("{}K", settings.bitrate.trim());

    let mut args: Vec<String> = vec![
        "--newline".into(),
        "--no-color".into(),
        "-x".into(),
        "--audio-format".into(),
        "mp3".into(),
        "--audio-quality".into(),
        bitrate,
        "-f".into(),
        strategy.format_selector.into(),
        "--ffmpeg-location".into(),
        ffmpeg_dir,
        "--windows-filenames".into(),
        "--retries".into(),
        "5".into(),
        "--fragment-retries".into(),
        "5".into(),
        "--socket-timeout".into(),
        "30".into(),
        "--js-runtimes".into(),
        "deno".into(),
        "--js-runtimes".into(),
        "node".into(),
        "--remote-components".into(),
        "ejs:github".into(),
        "--progress-template".into(),
        "download:HUKAM_PROG|%(progress._percent_str)s|%(info.title)s".into(),
        "--print".into(),
        "after_move:HUKAM_SAVED|%(filepath)s".into(),
        "-o".into(),
        out_template,
    ];

    if !settings.allow_playlists {
        args.push("--no-playlist".into());
    }
    if settings.embed_metadata {
        args.push("--embed-metadata".into());
    }
    if embed_thumb {
        args.push("--embed-thumbnail".into());
    }
    if let Some(client) = strategy.player_client {
        args.push("--extractor-args".into());
        args.push(format!("youtube:player_client={client}"));
    }

    match cookie_src {
        CookieSource::File(p) => {
            args.push("--cookies".into());
            args.push(p.clone());
        }
        CookieSource::Browser(b) => {
            args.push("--cookies-from-browser".into());
            args.push(b.clone());
        }
        CookieSource::None => {}
    }

    args.push(url.to_string());

    let mut cmd = Command::new(yt_dlp_path);
    cmd.args(&args)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("Failed to spawn yt-dlp: {e}"))?;

    let stdout = child.stdout.take().ok_or("No stdout handle")?;
    let stderr = child.stderr.take().ok_or("No stderr handle")?;

    let stderr_task = tokio::spawn(async move {
        let mut reader = BufReader::new(stderr).lines();
        let mut lines = Vec::new();
        while let Ok(Some(line)) = reader.next_line().await {
            lines.push(line);
        }
        lines
    });

    let mut saved_files: Vec<String> = Vec::new();
    let mut stdout_reader = BufReader::new(stdout).lines();

    loop {
        if cancel_flag.load(Ordering::Relaxed) {
            let _ = child.kill().await;
            return Err("CANCELLED".to_string());
        }

        tokio::select! {
            line_res = stdout_reader.next_line() => {
                match line_res {
                    Ok(Some(line)) => {
                        if let Some(rest) = line.strip_prefix("HUKAM_PROG|") {
                            let mut parts = rest.splitn(2, '|');
                            let pct_raw = parts.next().unwrap_or("0").trim().trim_end_matches('%');
                            let title_raw = parts.next().unwrap_or("").trim();
                            if !title_raw.is_empty() && title_raw != "NA" {
                                item.title = title_raw.to_string();
                            }
                            if let Ok(pct) = pct_raw.parse::<f32>() {
                                item.status = "downloading".to_string();
                                item.progress = (pct * 0.94).clamp(0.0, 94.0);
                                emit_update(item.clone());
                            }
                        } else if let Some(fp) = line.strip_prefix("HUKAM_SAVED|") {
                            let cleaned = fp.trim().to_string();
                            if !cleaned.is_empty() && Path::new(&cleaned).is_file() && !saved_files.contains(&cleaned) {
                                saved_files.push(cleaned);
                            }
                        } else if line.contains("[ExtractAudio]") || line.contains("[Metadata]") || line.contains("[EmbedThumbnail]") {
                            item.status = "converting".to_string();
                            item.progress = 96.0;
                            emit_update(item.clone());
                        }
                    }
                    Ok(None) => break,
                    Err(_) => break,
                }
            }
            _ = tokio::time::sleep(tokio::time::Duration::from_millis(120)) => {
                if cancel_flag.load(Ordering::Relaxed) {
                    let _ = child.kill().await;
                    return Err("CANCELLED".to_string());
                }
            }
        }
    }

    let status = child
        .wait()
        .await
        .map_err(|e| format!("Failed waiting for yt-dlp: {e}"))?;
    let stderr_lines = stderr_task.await.unwrap_or_default();

    for l in &stderr_lines {
        if l.starts_with("WARNING:") && !l.to_lowercase().contains("skipping") {
            emit_log("warn", l);
        }
    }

    if !status.success() {
        let err_joined = stderr_lines
            .iter()
            .filter(|l| l.contains("ERROR:") || !l.trim().is_empty())
            .cloned()
            .collect::<Vec<_>>()
            .join(" | ");
        return Err(if err_joined.is_empty() {
            format!("yt-dlp exited with code {:?}", status.code())
        } else {
            err_joined
        });
    }

    if saved_files.is_empty() {
        return Err("Download completed but no MP3 file was produced.".to_string());
    }

    Ok(saved_files)
}

#[derive(Debug, Clone, Serialize)]
pub struct ExportResult {
    pub count: usize,
    pub files: Vec<String>,
    pub destination: String,
}

pub fn export_mp3_files(
    files: &[String],
    destination_dir: &str,
    move_files: bool,
) -> Result<ExportResult, String> {
    let dest = PathBuf::from(destination_dir);
    fs::create_dir_all(&dest).map_err(|e| format!("Failed to create folder: {e}"))?;

    let mut saved = Vec::new();
    for src_str in files {
        let src = Path::new(src_str);
        if !src.is_file() {
            continue;
        }
        let file_name = match src.file_name() {
            Some(n) => n,
            None => continue,
        };
        let mut target = dest.join(file_name);

        if let (Ok(c1), Ok(c2)) = (fs::canonicalize(src), fs::canonicalize(&target)) {
            if c1 == c2 {
                saved.push(target.to_string_lossy().to_string());
                continue;
            }
        }

        let stem = src.file_stem().and_then(|s| s.to_str()).unwrap_or("track");
        let ext = src.extension().and_then(|e| e.to_str()).unwrap_or("mp3");
        let mut counter = 1u32;
        while target.exists() {
            target = dest.join(format!("{stem} ({counter}).{ext}"));
            counter += 1;
        }

        if move_files {
            if fs::rename(src, &target).is_err() {
                fs::copy(src, &target).map_err(|e| format!("Copy failed: {e}"))?;
                let _ = fs::remove_file(src);
            }
        } else {
            fs::copy(src, &target).map_err(|e| format!("Copy failed: {e}"))?;
        }
        saved.push(target.to_string_lossy().to_string());
    }

    Ok(ExportResult {
        count: saved.len(),
        files: saved,
        destination: destination_dir.to_string(),
    })
}

pub fn export_mp3_zip(files: &[String], zip_path: &str) -> Result<usize, String> {
    let file = File::create(zip_path).map_err(|e| format!("Failed to create ZIP: {e}"))?;
    let mut zip = ZipWriter::new(file);
    let options = SimpleFileOptions::default().compression_method(CompressionMethod::Stored);

    let mut used = HashSet::new();
    let mut count = 0usize;

    for src_str in files {
        let src = Path::new(src_str);
        if !src.is_file() {
            continue;
        }
        let stem = src.file_stem().and_then(|s| s.to_str()).unwrap_or("track");
        let ext = src.extension().and_then(|e| e.to_str()).unwrap_or("mp3");
        let mut arcname = format!("{stem}.{ext}");
        let mut counter = 1u32;
        while !used.insert(arcname.clone()) {
            arcname = format!("{stem} ({counter}).{ext}");
            counter += 1;
        }

        zip.start_file(arcname, options).map_err(|e| e.to_string())?;
        let mut reader = File::open(src).map_err(|e| e.to_string())?;
        io::copy(&mut reader, &mut zip).map_err(|e| e.to_string())?;
        count += 1;
    }

    zip.finish().map_err(|e| e.to_string())?;
    Ok(count)
}
