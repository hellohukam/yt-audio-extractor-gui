use regex::Regex;
use serde::Serialize;
use std::collections::HashSet;
use std::fs;
use std::path::Path;

#[derive(Debug, Clone, Serialize)]
pub struct ParsedUrls {
    pub valid: Vec<String>,
    pub ignored: Vec<String>,
}

fn is_youtube_url(url: &str) -> bool {
    let lower = url.trim().to_lowercase();
    if !(lower.starts_with("http://") || lower.starts_with("https://")) {
        return false;
    }
    let after_scheme = lower
        .split_once("://")
        .map(|(_, rest)| rest)
        .unwrap_or("");
    let host = after_scheme
        .split(['/', '?', '#'])
        .next()
        .unwrap_or("")
        .split(':')
        .next()
        .unwrap_or("");

    matches!(
        host,
        "youtube.com"
            | "www.youtube.com"
            | "m.youtube.com"
            | "music.youtube.com"
            | "youtu.be"
            | "www.youtu.be"
            | "youtube-nocookie.com"
            | "www.youtube-nocookie.com"
    ) || host.ends_with(".youtube.com")
}

pub fn extract_urls_from_text(raw: &str) -> ParsedUrls {
    let re = Regex::new(r#"https?://[^\s<>"'\]\)]+"#).expect("valid regex");
    let mut valid = Vec::new();
    let mut seen = HashSet::new();
    let mut ignored = Vec::new();

    for raw_line in raw.lines() {
        let line = raw_line.trim();
        if line.is_empty() || line.starts_with('#') || line.starts_with("//") {
            continue;
        }

        let mut candidates: Vec<String> = re
            .find_iter(line)
            .map(|m| m.as_str().to_string())
            .collect();

        if candidates.is_empty() {
            let low = line.to_lowercase();
            if low.contains("youtube.com/") || low.contains("youtu.be/") {
                candidates.push(format!("https://{}", line.trim_start_matches('/')));
            }
        }

        let mut found_valid = false;
        for cand in candidates {
            let cleaned = cand
                .trim_end_matches(|c| matches!(c, '.' | ',' | ';' | ')'))
                .to_string();
            if is_youtube_url(&cleaned) {
                found_valid = true;
                if seen.insert(cleaned.clone()) {
                    valid.push(cleaned);
                }
            }
        }

        if !found_valid {
            ignored.push(line.to_string());
        }
    }

    ParsedUrls { valid, ignored }
}

pub fn load_urls_from_txt(path: &Path) -> Result<ParsedUrls, String> {
    let text = fs::read_to_string(path).map_err(|e| format!("Failed to read file: {e}"))?;
    Ok(extract_urls_from_text(&text))
}

pub fn save_urls_to_txt(path: &Path, urls: &[String]) -> Result<(), String> {
    let mut content = String::from("# Hukam YT MP3 Downloader Pro — Bulk YouTube Links\n");
    for u in urls {
        content.push_str(u);
        content.push('\n');
    }
    fs::write(path, content).map_err(|e| format!("Failed to write file: {e}"))
}
