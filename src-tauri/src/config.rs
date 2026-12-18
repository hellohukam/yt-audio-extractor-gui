use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;

pub const APP_VERSION: &str = "2.0.0";
pub const APP_SHORT_NAME: &str = "HukamYTMP3";

pub fn get_data_dir() -> PathBuf {
    let base = dirs::data_local_dir()
        .or_else(dirs::home_dir)
        .unwrap_or_else(|| PathBuf::from("."));
    let dir = base.join(APP_SHORT_NAME);
    let _ = fs::create_dir_all(&dir);
    dir
}

pub fn get_bin_dir() -> PathBuf {
    let dir = get_data_dir().join("bin");
    let _ = fs::create_dir_all(&dir);
    dir
}

pub fn get_staging_dir() -> PathBuf {
    let dir = get_data_dir().join("staging");
    let _ = fs::create_dir_all(&dir);
    dir
}

pub fn get_settings_file() -> PathBuf {
    get_data_dir().join("settings.json")
}

pub fn get_custom_cookies_file() -> PathBuf {
    get_data_dir().join("custom_cookies.txt")
}

pub fn get_default_music_dir() -> PathBuf {
    if let Some(music) = dirs::audio_dir().or_else(|| dirs::home_dir().map(|h| h.join("Music"))) {
        let dir = music.join("Hukam YT MP3");
        if fs::create_dir_all(&dir).is_ok() {
            return dir;
        }
    }
    let fallback = get_data_dir().join("downloads");
    let _ = fs::create_dir_all(&fallback);
    fallback
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct AppSettings {
    pub output_dir: String,
    pub ask_before_download: bool,
    pub stage_then_save: bool,
    pub bitrate: String,
    pub allow_playlists: bool,
    pub embed_metadata: bool,
    pub embed_thumbnail: bool,
    pub cookie_mode: String, // "none" | "custom_paste" | "custom_file" | "browser"
    pub cookie_file_path: String,
    pub cookie_browser: String,
    pub fallback_enabled: bool,
    pub max_workers: usize,
}

impl Default for AppSettings {
    fn default() -> Self {
        let has_saved_cookies = get_custom_cookies_file()
            .metadata()
            .map(|m| m.len() > 20)
            .unwrap_or(false);

        Self {
            output_dir: get_default_music_dir().to_string_lossy().to_string(),
            ask_before_download: false,
            stage_then_save: false,
            bitrate: "320".to_string(),
            allow_playlists: false,
            embed_metadata: true,
            embed_thumbnail: true,
            cookie_mode: if has_saved_cookies {
                "custom_paste".to_string()
            } else {
                "none".to_string()
            },
            cookie_file_path: String::new(),
            cookie_browser: "chrome".to_string(),
            fallback_enabled: true,
            max_workers: 2,
        }
    }
}

pub fn load_settings() -> AppSettings {
    let file = get_settings_file();
    if let Ok(raw) = fs::read_to_string(&file) {
        if let Ok(mut parsed) = serde_json::from_str::<AppSettings>(&raw) {
            if parsed.output_dir.trim().is_empty() {
                parsed.output_dir = get_default_music_dir().to_string_lossy().to_string();
            }
            return parsed;
        }
    }
    AppSettings::default()
}

pub fn save_settings(settings: &AppSettings) -> Result<(), String> {
    let file = get_settings_file();
    let json = serde_json::to_string_pretty(settings).map_err(|e| e.to_string())?;
    fs::write(file, json).map_err(|e| e.to_string())
}

#[derive(Debug, Clone, Serialize)]
pub struct CookieValidationResult {
    pub ok: bool,
    pub message: String,
    pub count: usize,
    pub path: String,
}

pub fn normalize_and_save_custom_cookies(raw_text: &str) -> CookieValidationResult {
    let path = get_custom_cookies_file();
    let path_str = path.to_string_lossy().to_string();

    // Trim whitespace and optional accidental wrapping quotes
    let mut trimmed = raw_text.trim();
    if (trimmed.starts_with('"') && trimmed.ends_with('"'))
        || (trimmed.starts_with('\'') && trimmed.ends_with('\''))
    {
        trimmed = trimmed[1..trimmed.len() - 1].trim();
    }

    if trimmed.is_empty() {
        let _ = fs::remove_file(&path);
        return CookieValidationResult {
            ok: false,
            message: "Saved cookies cleared.".to_string(),
            count: 0,
            path: path_str,
        };
    }

    let mut cookie_rows = 0usize;
    let mut has_header = false;
    let mut cleaned_lines: Vec<String> = Vec::new();

    for line in trimmed.lines() {
        let l = line.trim_end_matches('\r');
        let s = l.trim();
        if s.is_empty() {
            continue;
        }
        if s.starts_with("# Netscape HTTP Cookie File") || s.starts_with("# HTTP Cookie File") {
            has_header = true;
            cleaned_lines.push(l.to_string());
            continue;
        }
        // Note: Cookie-Editor exports HttpOnly cookies with `#HttpOnly_` prefix!
        // These ARE real cookie rows with 7 tab-separated columns.
        if s.starts_with("#HttpOnly_") && l.split('\t').count() >= 7 {
            cookie_rows += 1;
            cleaned_lines.push(l.to_string());
            continue;
        }
        if s.starts_with('#') {
            cleaned_lines.push(l.to_string());
            continue;
        }
        if l.split('\t').count() >= 7 {
            cookie_rows += 1;
            cleaned_lines.push(l.to_string());
        }
    }

    if cookie_rows == 0 {
        return CookieValidationResult {
            ok: false,
            message: "Could not read cookies. Please export them in Netscape (.txt) format."
                .to_string(),
            count: 0,
            path: path_str,
        };
    }

    let mut out = Vec::new();
    if !has_header {
        out.push("# Netscape HTTP Cookie File".to_string());
    }
    out.extend(cleaned_lines);

    if let Err(e) = fs::write(&path, format!("{}\n", out.join("\n"))) {
        return CookieValidationResult {
            ok: false,
            message: format!("Could not save cookies: {e}"),
            count: 0,
            path: path_str,
        };
    }

    CookieValidationResult {
        ok: true,
        message: format!("Saved {cookie_rows} YouTube cookies permanently."),
        count: cookie_rows,
        path: path_str,
    }
}

pub fn read_custom_cookies() -> String {
    fs::read_to_string(get_custom_cookies_file()).unwrap_or_default()
}
