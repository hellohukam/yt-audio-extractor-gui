use crate::config::{get_bin_dir, APP_VERSION};
use futures_util::StreamExt;
use serde::Serialize;
use std::fs::{self, File};
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use tokio::process::Command;

#[cfg(windows)]
pub const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const YTDLP_RELEASE_URL: &str =
    "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe";

const FFMPEG_ZIP_URLS: &[&str] = &[
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
];

#[derive(Debug, Clone, Serialize)]
pub struct EnvStatus {
    pub app_version: String,
    pub yt_dlp_path: Option<String>,
    pub yt_dlp_version: Option<String>,
    pub ffmpeg_path: Option<String>,
    pub ready: bool,
}

#[derive(Debug, Clone, Serialize)]
pub struct UpdateResult {
    pub ok: bool,
    pub message: String,
    pub version: Option<String>,
    pub path: Option<String>,
}

fn exe_dir() -> Option<PathBuf> {
    std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.to_path_buf()))
}

pub fn find_yt_dlp() -> Option<PathBuf> {
    let exe_name = if cfg!(windows) { "yt-dlp.exe" } else { "yt-dlp" };

    // 1. Prefer user-managed AppData bin (so `yt-dlp -U` always has write permission)
    let local_bin = get_bin_dir().join(exe_name);
    if local_bin.is_file() {
        return Some(local_bin);
    }

    // 2. Bundled next to executable
    if let Some(dir) = exe_dir() {
        for cand in [dir.join("bin").join(exe_name), dir.join(exe_name)] {
            if cand.is_file() {
                return Some(cand);
            }
        }
    }

    // 3. System PATH
    which::which(exe_name).ok()
}

pub fn find_ffmpeg() -> Option<PathBuf> {
    let exe_name = if cfg!(windows) { "ffmpeg.exe" } else { "ffmpeg" };

    // 1. User-managed AppData bin
    let local_bin = get_bin_dir().join(exe_name);
    if local_bin.is_file() {
        return Some(local_bin);
    }

    // 2. Bundled next to executable
    if let Some(dir) = exe_dir() {
        for cand in [dir.join("bin").join(exe_name), dir.join(exe_name)] {
            if cand.is_file() {
                return Some(cand);
            }
        }
    }

    // 3. System PATH
    if let Ok(found) = which::which(exe_name) {
        return Some(found);
    }

    // 4. WinGet common install directory fallback on Windows
    #[cfg(windows)]
    if let Some(local_app) = dirs::data_local_dir() {
        let winget_pkgs = local_app.join("Microsoft").join("WinGet").join("Packages");
        if let Ok(entries) = fs::read_dir(winget_pkgs) {
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().to_lowercase();
                if name.contains("ffmpeg") {
                    if let Some(found) = find_file_recursive(&entry.path(), "ffmpeg.exe", 4) {
                        return Some(found);
                    }
                }
            }
        }
    }

    None
}

#[cfg(windows)]
fn find_file_recursive(dir: &Path, target: &str, depth: usize) -> Option<PathBuf> {
    if depth == 0 {
        return None;
    }
    let entries = fs::read_dir(dir).ok()?;
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_file() && path.file_name().and_then(|n| n.to_str()).map(|n| n.eq_ignore_ascii_case(target)).unwrap_or(false) {
            return Some(path);
        } else if path.is_dir() {
            if let Some(found) = find_file_recursive(&path, target, depth - 1) {
                return Some(found);
            }
        }
    }
    None
}

pub async fn get_yt_dlp_version(path: &Path) -> Option<String> {
    let mut cmd = Command::new(path);
    cmd.arg("--version");
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let out = cmd.output().await.ok()?;
    if out.status.success() {
        let ver = String::from_utf8_lossy(&out.stdout).trim().to_string();
        if !ver.is_empty() {
            return Some(ver);
        }
    }
    None
}

pub async fn get_environment_status() -> EnvStatus {
    let yt = find_yt_dlp();
    let ff = find_ffmpeg();
    let ver = match &yt {
        Some(p) => get_yt_dlp_version(p).await,
        None => None,
    };
    EnvStatus {
        app_version: APP_VERSION.to_string(),
        yt_dlp_path: yt.as_ref().map(|p| p.to_string_lossy().to_string()),
        yt_dlp_version: ver,
        ffmpeg_path: ff.as_ref().map(|p| p.to_string_lossy().to_string()),
        ready: yt.is_some() && ff.is_some(),
    }
}

async fn download_file(url: &str, dest: &Path) -> Result<(), String> {
    let client = reqwest::Client::builder()
        .user_agent("HukamYTMP3/2.0 (+https://labs.likehukam.com)")
        .build()
        .map_err(|e| e.to_string())?;

    let resp = client
        .get(url)
        .send()
        .await
        .map_err(|e| format!("Network error downloading {url}: {e}"))?;

    if !resp.status().is_success() {
        return Err(format!("HTTP {} downloading {}", resp.status(), url));
    }

    let tmp_path = dest.with_extension("tmp");
    let mut file = File::create(&tmp_path).map_err(|e| e.to_string())?;
    let mut stream = resp.bytes_stream();

    while let Some(chunk) = stream.next().await {
        let data = chunk.map_err(|e| e.to_string())?;
        file.write_all(&data).map_err(|e| e.to_string())?;
    }
    file.flush().map_err(|e| e.to_string())?;
    drop(file);

    let _ = fs::remove_file(dest);
    fs::rename(&tmp_path, dest).map_err(|e| e.to_string())?;
    Ok(())
}

pub async fn download_latest_yt_dlp<F>(log: F) -> Result<PathBuf, String>
where
    F: Fn(&str, &str),
{
    let dest = get_bin_dir().join("yt-dlp.exe");
    log("info", "Downloading latest standalone yt-dlp.exe from GitHub Releases...");
    download_file(YTDLP_RELEASE_URL, &dest).await?;
    log("success", &format!("yt-dlp.exe ready at {}", dest.display()));
    Ok(dest)
}

pub async fn ensure_yt_dlp<F>(log: F) -> Result<PathBuf, String>
where
    F: Fn(&str, &str),
{
    if let Some(existing) = find_yt_dlp() {
        return Ok(existing);
    }
    download_latest_yt_dlp(log).await
}

pub async fn ensure_ffmpeg<F>(log: F) -> Result<PathBuf, String>
where
    F: Fn(&str, &str),
{
    if let Some(existing) = find_ffmpeg() {
        return Ok(existing);
    }

    let bin_dir = get_bin_dir();
    let zip_path = bin_dir.join("ffmpeg_download.zip");
    let mut last_err = String::new();

    for url in FFMPEG_ZIP_URLS {
        log("info", &format!("Downloading portable FFmpeg from {url}..."));
        match download_file(url, &zip_path).await {
            Ok(()) => {
                log("info", "Extracting ffmpeg.exe and ffprobe.exe...");
                let extract_res = extract_ffmpeg_from_zip(&zip_path, &bin_dir);
                let _ = fs::remove_file(&zip_path);
                match extract_res {
                    Ok(ff_path) => {
                        log("success", &format!("FFmpeg ready at {}", ff_path.display()));
                        return Ok(ff_path);
                    }
                    Err(e) => {
                        last_err = e;
                        log("warn", &format!("Extraction failed: {last_err}"));
                    }
                }
            }
            Err(e) => {
                last_err = e;
                let _ = fs::remove_file(&zip_path);
                log("warn", &format!("Mirror failed ({last_err}), trying next mirror..."));
            }
        }
    }

    Err(format!(
        "FFmpeg is required for MP3 conversion and automatic setup failed: {last_err}"
    ))
}

fn extract_ffmpeg_from_zip(zip_path: &Path, bin_dir: &Path) -> Result<PathBuf, String> {
    let file = File::open(zip_path).map_err(|e| e.to_string())?;
    let mut archive = zip::ZipArchive::new(file).map_err(|e| e.to_string())?;
    let mut extracted_ffmpeg = false;

    for i in 0..archive.len() {
        let mut entry = archive.by_index(i).map_err(|e| e.to_string())?;
        let name_lower = entry.name().to_lowercase();
        let target_name = if name_lower.ends_with("/ffmpeg.exe") || name_lower == "ffmpeg.exe" {
            extracted_ffmpeg = true;
            Some("ffmpeg.exe")
        } else if name_lower.ends_with("/ffprobe.exe") || name_lower == "ffprobe.exe" {
            Some("ffprobe.exe")
        } else {
            None
        };

        if let Some(fname) = target_name {
            let mut out = File::create(bin_dir.join(fname)).map_err(|e| e.to_string())?;
            io::copy(&mut entry, &mut out).map_err(|e| e.to_string())?;
        }
    }

    let ff_path = bin_dir.join("ffmpeg.exe");
    if extracted_ffmpeg && ff_path.is_file() {
        Ok(ff_path)
    } else {
        Err("ffmpeg.exe was not found inside the downloaded archive.".to_string())
    }
}

pub async fn update_yt_dlp<F>(log: F) -> UpdateResult
where
    F: Fn(&str, &str),
{
    // If we have a local AppData yt-dlp.exe, try `yt-dlp -U` first
    if let Some(existing) = find_yt_dlp() {
        let in_local_bin = existing.starts_with(get_bin_dir());
        if in_local_bin {
            log("info", "Running yt-dlp -U self-update...");
            let mut cmd = Command::new(&existing);
            cmd.arg("-U");
            #[cfg(windows)]
            cmd.creation_flags(CREATE_NO_WINDOW);

            if let Ok(output) = cmd.output().await {
                let stdout = String::from_utf8_lossy(&output.stdout).trim().to_string();
                let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
                let combined = format!("{stdout}\n{stderr}").trim().to_string();

                if output.status.success() {
                    let ver = get_yt_dlp_version(&existing).await;
                    let msg = if combined.is_empty() {
                        format!("yt-dlp updated ({}).", ver.clone().unwrap_or_default())
                    } else {
                        combined.lines().last().unwrap_or("yt-dlp updated.").to_string()
                    };
                    log("success", &msg);
                    return UpdateResult {
                        ok: true,
                        message: msg,
                        version: ver,
                        path: Some(existing.to_string_lossy().to_string()),
                    };
                }
            }
        }
    }

    // Fallback or first-time local sidecar download: fetch latest yt-dlp.exe directly into AppData/bin
    match download_latest_yt_dlp(&log).await {
        Ok(path) => {
            let ver = get_yt_dlp_version(&path).await;
            let msg = format!(
                "yt-dlp updated to {} (managed sidecar).",
                ver.clone().unwrap_or_else(|| "latest".to_string())
            );
            log("success", &msg);
            UpdateResult {
                ok: true,
                message: msg,
                version: ver,
                path: Some(path.to_string_lossy().to_string()),
            }
        }
        Err(e) => {
            log("error", &format!("Failed to update yt-dlp: {e}"));
            UpdateResult {
                ok: false,
                message: e,
                version: None,
                path: None,
            }
        }
    }
}
