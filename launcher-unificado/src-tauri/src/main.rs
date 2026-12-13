#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tauri::{AppHandle, Manager};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_shell::ShellExt;

const KEYRING_SERVICE: &str = "com.levynsk.control";
const EPIC_CLIENT_ID: &str = "34a02cf8f4414e29b15921876da36f9a";
const GOG_CLIENT_ID: &str = "46899977096215655";

// --------------------------------------------------------------------------
// Modelo devolvido ao frontend (mesmo formato do library-data.js)
// --------------------------------------------------------------------------
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct GameDto {
    id: String,
    name: String,
    source: String,
    platform: String,
    label: String,
    #[serde(default)]
    size: String,
    #[serde(default)]
    played: String,
    #[serde(default)]
    current: u32,
    #[serde(default)]
    total: u32,
    #[serde(default)]
    desc: String,
    #[serde(default)]
    genres: Vec<String>,
    #[serde(default)]
    features: Vec<String>,
    #[serde(default)]
    dev: String,
    #[serde(rename = "pub", default)]
    publisher: String,
    #[serde(default)]
    year: String,
    #[serde(default)]
    installed: bool,
    #[serde(default)]
    fav: bool,
    #[serde(default)]
    attachments: Vec<Value>,
    #[serde(default)]
    c1: String,
    #[serde(default)]
    c2: String,
    #[serde(default)]
    cover: String,
    #[serde(default)]
    header: String,
    #[serde(default)]
    hero: String,
    #[serde(default)]
    icon: String,
    #[serde(default)]
    trophy_set: Option<String>,
    #[serde(default)]
    install_path: String,
    #[serde(default)]
    executable: String,
}

impl GameDto {
    fn new(id: String, name: String, source: &str, label: &str) -> Self {
        Self {
            id,
            name,
            source: source.into(),
            platform: "PC".into(),
            label: label.into(),
            size: "—".into(),
            played: "—".into(),
            current: 0,
            total: 0,
            desc: String::new(),
            genres: vec![],
            features: vec![],
            dev: "—".into(),
            publisher: "—".into(),
            year: "—".into(),
            installed: false,
            fav: false,
            attachments: vec![],
            c1: "#241a33".into(),
            c2: "#0b0712".into(),
            cover: String::new(),
            header: String::new(),
            hero: String::new(),
            icon: String::new(),
            trophy_set: None,
            install_path: String::new(),
            executable: String::new(),
        }
    }
}

// --------------------------------------------------------------------------
// Utilidades
// --------------------------------------------------------------------------
fn config_dir(app: &AppHandle) -> Result<PathBuf, String> {
    let dir = app.path().app_config_dir().map_err(|e| e.to_string())?;
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    Ok(dir)
}

fn data_dir(app: &AppHandle) -> Result<PathBuf, String> {
    let dir = app.path().app_data_dir().map_err(|e| e.to_string())?;
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    Ok(dir)
}

fn gog_auth_path(app: &AppHandle) -> Result<PathBuf, String> {
    let dir = config_dir(app)?.join("gog");
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let mut perms = std::fs::metadata(&dir).map_err(|e| e.to_string())?.permissions();
    perms.set_mode(0o700);
    let _ = std::fs::set_permissions(&dir, perms);
    Ok(dir.join("auth.json"))
}

fn imported_library_path(app: &AppHandle) -> Result<PathBuf, String> {
    Ok(data_dir(app)?.join("accounts-library.json"))
}

fn write_json(path: &PathBuf, value: &impl Serialize) -> Result<(), String> {
    let text = serde_json::to_string_pretty(value).map_err(|e| e.to_string())?;
    let tmp = path.with_extension("json.tmp");
    std::fs::write(&tmp, text).map_err(|e| e.to_string())?;
    std::fs::rename(&tmp, path).map_err(|e| e.to_string())
}

fn read_json<T: for<'de> Deserialize<'de>>(path: &PathBuf) -> Option<T> {
    let text = std::fs::read_to_string(path).ok()?;
    serde_json::from_str(&text).ok()
}

fn pct_encode(input: &str) -> String {
    input
        .bytes()
        .map(|b| {
            if b.is_ascii_alphanumeric() || b"-_.~".contains(&b) {
                (b as char).to_string()
            } else {
                format!("%{b:02X}")
            }
        })
        .collect()
}

/// Aceita o código puro, uma URL de redirect (?code=...) ou o JSON do Epic.
fn extract_code(input: &str) -> String {
    let text = input.trim();
    if let Some(pos) = text.find("code=") {
        return text[pos + 5..]
            .split(['&', '#', '"'])
            .next()
            .unwrap_or("")
            .to_string();
    }
    if let Some(pos) = text.find("authorizationCode") {
        let rest = &text[pos..];
        if let Some(colon) = rest.find(':') {
            return rest[colon + 1..]
                .trim_start()
                .trim_start_matches('"')
                .split('"')
                .next()
                .unwrap_or("")
                .to_string();
        }
    }
    text.to_string()
}

fn first_string(value: &Value, keys: &[&str]) -> Option<String> {
    keys.iter().find_map(|key| {
        value
            .get(*key)
            .and_then(|v| v.as_str())
            .filter(|s| !s.is_empty())
            .map(str::to_string)
    })
}

// --------------------------------------------------------------------------
// Keyring universal (namespace:chave)
// --------------------------------------------------------------------------
fn keyring_entry(namespace: &str, key: &str) -> Result<keyring::Entry, String> {
    keyring::Entry::new(KEYRING_SERVICE, &format!("{namespace}:{key}")).map_err(|e| e.to_string())
}

#[tauri::command]
fn secret_set(namespace: String, key: String, value: String) -> Result<(), String> {
    keyring_entry(&namespace, &key)?
        .set_password(&value)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn secret_get(namespace: String, key: String) -> Result<Option<String>, String> {
    match keyring_entry(&namespace, &key)?.get_password() {
        Ok(value) => Ok(Some(value)),
        Err(keyring::Error::NoEntry) => Ok(None),
        Err(e) => Err(e.to_string()),
    }
}

#[tauri::command]
fn secret_delete(namespace: String, key: String) -> Result<(), String> {
    match keyring_entry(&namespace, &key)?.delete_credential() {
        Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
        Err(e) => Err(e.to_string()),
    }
}

fn secret_store(namespace: &str, key: &str, value: &str) {
    let _ = keyring_entry(namespace, key).and_then(|entry| {
        entry.set_password(value).map_err(|e| e.to_string())
    });
}

fn secret_read(namespace: &str, key: &str) -> Option<String> {
    keyring_entry(namespace, key)
        .ok()?
        .get_password()
        .ok()
}

// --------------------------------------------------------------------------
// Sidecars (Legendary / gogdl)
// --------------------------------------------------------------------------
async fn run_sidecar(app: &AppHandle, name: &str, args: &[&str]) -> Result<String, String> {
    let command = app
        .shell()
        .sidecar(name)
        .map_err(|e| format!("{name}: {e}"))?
        .args(args);
    let output = command
        .output()
        .await
        .map_err(|e| format!("{name}: {e}"))?;
    let stdout = String::from_utf8_lossy(&output.stdout).to_string();
    let stderr = String::from_utf8_lossy(&output.stderr).to_string();
    if !output.status.success() {
        let detail = if stderr.trim().is_empty() { stdout.trim() } else { stderr.trim() };
        return Err(format!("{name} falhou: {detail}"));
    }
    Ok(stdout)
}

#[tauri::command]
async fn sidecar_versions(app: AppHandle) -> Result<Value, String> {
    let legendary = run_sidecar(&app, "legendary", &["--version"]).await?;
    let gogdl = run_sidecar(&app, "gogdl", &["--version"]).await?;
    Ok(json!({ "legendary": legendary.trim(), "gogdl": gogdl.trim() }))
}

#[tauri::command]
fn open_url(url: String) -> Result<(), String> {
    if !(url.starts_with("https://") || url.starts_with("http://")) {
        return Err("URL inválida".into());
    }
    std::process::Command::new("xdg-open")
        .arg(url)
        .spawn()
        .map(|_| ())
        .map_err(|e| e.to_string())
}

// --------------------------------------------------------------------------
// Epic Games (Legendary)
// --------------------------------------------------------------------------
#[tauri::command]
fn epic_login_url() -> String {
    let redirect = format!(
        "https://www.epicgames.com/id/api/redirect?clientId={EPIC_CLIENT_ID}&responseType=code"
    );
    format!(
        "https://www.epicgames.com/id/login?redirectUrl={}",
        pct_encode(&redirect)
    )
}

async fn epic_finish_login_inner(app: &AppHandle, code: String) -> Result<Value, String> {
    let code = extract_code(&code);
    if code.is_empty() {
        return Err("código vazio".into());
    }
    run_sidecar(app, "legendary", &["auth", "--code", &code]).await?;
    let status = run_sidecar(app, "legendary", &["status", "--offline", "--json"]).await?;
    let value: Value = serde_json::from_str(&status).unwrap_or(Value::Null);
    let account = first_string(&value, &["displayName", "display_name", "account", "email"])
        .unwrap_or_else(|| "Conta Epic".into());
    secret_store("epic", "account", &account);
    Ok(json!({ "account": account }))
}

#[tauri::command]
async fn epic_finish_login(app: AppHandle, code: String) -> Result<Value, String> {
    epic_finish_login_inner(&app, code).await
}

/// Janela de login da Epic. O código não vem na URL: a página de redirect
/// mostra um JSON. O script injetado lê o authorizationCode e navega para
/// control://epic-code/<code>, que é interceptado aqui.
#[tauri::command]
async fn epic_open_login(app: AppHandle) -> Result<Value, String> {
    if let Some(window) = app.get_webview_window("epic-login") {
        let _ = window.close();
    }
    let login_url = epic_login_url();
    let (tx, rx) = tokio::sync::oneshot::channel::<Result<Value, String>>();
    let tx = std::sync::Arc::new(std::sync::Mutex::new(Some(tx)));
    let nav_app = app.clone();

    app.run_on_main_thread(move || {
        let parsed = match login_url.parse::<tauri::Url>() {
            Ok(url) => url,
            Err(e) => {
                if let Some(sender) = tx.lock().ok().and_then(|mut g| g.take()) {
                    let _ = sender.send(Err::<Value, String>(e.to_string()));
                }
                return;
            }
        };
        let window_app = nav_app.clone();
        let nav_tx = tx.clone();
        let result = tauri::WebviewWindowBuilder::new(&window_app, "epic-login", tauri::WebviewUrl::External(parsed))
            .title("Login Epic Games")
            .inner_size(1000.0, 780.0)
            .center()
            .initialization_script(
                r#"(function(){
                    if (window.__controlEpicWatcher) return;
                    window.__controlEpicWatcher = setInterval(function(){
                        try {
                            var text = document.body ? document.body.innerText : '';
                            var m = text.match(/"authorizationCode"\s*:\s*"([^"]+)"/);
                            if (m) {
                                clearInterval(window.__controlEpicWatcher);
                                window.location.href = 'control://epic-code/' + m[1];
                            }
                        } catch (e) {}
                    }, 500);
                })();"#,
            )
            .on_navigation(move |url| {
                if url.scheme() == "control" && url.host_str() == Some("epic-code") {
                    let code = url.path().trim_start_matches('/').to_string();
                    let sender = nav_tx.lock().ok().and_then(|mut guard| guard.take());
                    let app_task = nav_app.clone();
                    tauri::async_runtime::spawn(async move {
                        let result = epic_finish_login_inner(&app_task, code).await;
                        if let Some(sender) = sender {
                            let _ = sender.send(result);
                        }
                        if let Some(window) = app_task.get_webview_window("epic-login") {
                            let _ = window.close();
                        }
                    });
                    return false;
                }
                true
            })
            .build();
        if let Err(e) = result {
            if let Some(sender) = tx.lock().ok().and_then(|mut g| g.take()) {
                let _ = sender.send(Err::<Value, String>(e.to_string()));
            }
        }
    })
    .map_err(|e| e.to_string())?;

    match rx.await {
        Ok(result) => result,
        Err(_) => Err("login cancelado".into()),
    }
}

#[tauri::command]
async fn epic_status(app: AppHandle) -> Result<Value, String> {
    match run_sidecar(&app, "legendary", &["status", "--offline", "--json"]).await {
        Ok(stdout) => {
            let value: Value = serde_json::from_str(&stdout).unwrap_or(Value::Null);
            let account = first_string(&value, &["displayName", "display_name", "account", "email"])
                .or_else(|| secret_read("epic", "account"))
                .unwrap_or_else(|| "Conta Epic".into());
            Ok(json!({ "connected": true, "account": account }))
        }
        Err(_) => Ok(json!({ "connected": false, "account": Value::Null })),
    }
}

#[tauri::command]
async fn epic_logout(app: AppHandle) -> Result<(), String> {
    run_sidecar(&app, "legendary", &["auth", "--delete"]).await?;
    let _ = secret_delete("epic".into(), "account".into());
    Ok(())
}

// --------------------------------------------------------------------------
// Steam (biblioteca local instalada)
// --------------------------------------------------------------------------
fn vdf_pairs(text: &str) -> Vec<(String, String)> {
    text.lines()
        .filter_map(|line| {
            let parts: Vec<&str> = line.split('"').collect();
            if parts.len() >= 4 {
                Some((parts[1].to_string(), parts[3].to_string()))
            } else {
                None
            }
        })
        .collect()
}

fn steam_library_dirs(home: &PathBuf) -> Vec<PathBuf> {
    let candidates = [
        home.join(".steam/steam"),
        home.join(".steam/debian-installation"),
        home.join(".local/share/Steam"),
        home.join("SteamLibrary"),
    ];
    let mut dirs: Vec<PathBuf> = Vec::new();
    for base in candidates {
        if base.exists() && !dirs.contains(&base) {
            dirs.push(base.clone());
        }
        if let Ok(text) = std::fs::read_to_string(base.join("steamapps/libraryfolders.vdf")) {
            for (key, value) in vdf_pairs(&text) {
                if key == "path" {
                    let path = PathBuf::from(value);
                    if path.exists() && !dirs.contains(&path) {
                        dirs.push(path);
                    }
                }
            }
        }
    }
    dirs
}

fn is_steam_tool(name: &str) -> bool {
    let lower = name.to_lowercase();
    [
        "proton", "runtime", "redistributable", "steamworks", "sdk",
        "easyanticheat", "battleye", "steam linux runtime", "steamvr", "wallpaper engine",
    ]
    .iter()
    .any(|word| lower.contains(word))
}

fn human_time(seconds: u64) -> String {
    if seconds == 0 {
        return "—".into();
    }
    let hours = seconds / 3600;
    let minutes = (seconds % 3600) / 60;
    if hours > 0 {
        format!("{hours}h {minutes:02}m")
    } else if minutes > 0 {
        format!("{minutes} min")
    } else {
        format!("{seconds} s")
    }
}

fn human_bytes(bytes: u64) -> String {
    if bytes == 0 {
        return "—".into();
    }
    let units = ["B", "KB", "MB", "GB", "TB"];
    let mut value = bytes as f64;
    let mut unit = 0;
    while value >= 1024.0 && unit < units.len() - 1 {
        value /= 1024.0;
        unit += 1;
    }
    if unit == 0 {
        format!("{value:.0} {}", units[unit])
    } else {
        format!("{value:.2} {}", units[unit]).replace('.', ",")
    }
}

fn parse_login_users(text: &str) -> Option<(String, String)> {
    let mut best: Option<(String, String, u64, u64)> = None;
    let mut current = String::new();
    let mut persona = String::new();
    let mut recent = 0u64;
    let mut stamp = 0u64;
    let flush = |current: &str, persona: &str, recent: u64, stamp: u64, best: &mut Option<(String, String, u64, u64)>| {
        if current.is_empty() {
            return;
        }
        let replace = match best {
            None => true,
            Some((_, _, best_recent, best_stamp)) => (recent == 1 && *best_recent != 1) || (recent == *best_recent && stamp > *best_stamp),
        };
        if replace {
            *best = Some((current.to_string(), persona.to_string(), recent, stamp));
        }
    };
    for line in text.lines() {
        let parts: Vec<&str> = line.split('"').collect();
        if parts.len() == 3 && parts[1].len() >= 15 && parts[1].chars().all(|c| c.is_ascii_digit()) {
            flush(&current, &persona, recent, stamp, &mut best);
            current = parts[1].to_string();
            persona.clear();
            recent = 0;
            stamp = 0;
        } else if parts.len() >= 4 {
            match parts[1] {
                "PersonaName" => persona = parts[3].to_string(),
                "MostRecent" => recent = parts[3].parse().unwrap_or(0),
                "timestamp" => stamp = parts[3].parse().unwrap_or(0),
                _ => {}
            }
        }
    }
    flush(&current, &persona, recent, stamp, &mut best);
    best.map(|(id, name, _, _)| (id, name))
}

#[tauri::command]
fn steam_local_account(app: AppHandle) -> Option<Value> {
    let home = app.path().home_dir().ok()?;
    let text = std::fs::read_to_string(home.join(".steam/steam/config/loginusers.vdf"))
        .or_else(|_| std::fs::read_to_string(home.join(".steam/debian-installation/config/loginusers.vdf")))
        .ok()?;
    parse_login_users(&text).map(|(id, name)| json!({ "steamId": id, "persona": name }))
}

/// Normaliza formatos comuns: URL do perfil, [U:1:...], STEAM_X:Y:Z.
fn steam_id_from_input(text: &str) -> Option<String> {
    let text = text.trim();
    if let Some(pos) = text.find("steamcommunity.com/profiles/") {
        let id: String = text[pos + 28..].chars().take_while(|c| c.is_ascii_digit()).collect();
        if !id.is_empty() {
            return Some(id);
        }
    }
    if let Some(pos) = text.find("steamcommunity.com/id/") {
        let vanity: String = text[pos + 22..].chars().take_while(|c| *c != '/' && *c != '?').collect();
        if !vanity.is_empty() {
            return Some(vanity);
        }
    }
    if let Some(rest) = text.strip_prefix("[U:1:").and_then(|r| r.strip_suffix(']')) {
        if let Ok(id) = rest.parse::<u64>() {
            return Some((76561197960265728u64 + id).to_string());
        }
    }
    if let Some(rest) = text.strip_prefix("STEAM_") {
        let parts: Vec<&str> = rest.split(':').collect();
        if parts.len() == 3 {
            if let (Ok(y), Ok(z)) = (parts[1].parse::<u64>(), parts[2].parse::<u64>()) {
                return Some((76561197960265728u64 + z * 2 + y).to_string());
            }
        }
    }
    None
}

async fn resolve_steam_id(client: &reqwest::Client, api_key: &str, input: &str) -> Result<String, String> {
    let raw = input.trim();
    if raw.is_empty() {
        return Err("SteamID vazio".into());
    }
    let text = steam_id_from_input(raw).unwrap_or_else(|| raw.to_string());
    if text.chars().all(|c| c.is_ascii_digit()) {
        return match text.len() {
            17 => Ok(text),
            1..=10 => Ok((76561197960265728u64 + text.parse::<u64>().unwrap()).to_string()),
            _ => Err(format!("SteamID inválido: {text}")),
        };
    }
    let response = client
        .get("https://api.steampowered.com/ISteamUser/ResolveVanityURL/v1/")
        .query(&[("key", api_key), ("vanityurl", text.as_str())])
        .send()
        .await
        .map_err(|e| e.to_string())?;
    if matches!(response.status(), reqwest::StatusCode::FORBIDDEN | reqwest::StatusCode::UNAUTHORIZED) {
        return Err("API key da Steam inválida ou sem permissão".into());
    }
    if !response.status().is_success() {
        return Err(format!("Steam respondeu {}", response.status()));
    }
    let payload: Value = response.json().await.map_err(|e| e.to_string())?;
    if payload["response"]["success"].as_u64() == Some(1) {
        Ok(payload["response"]["steamid"].as_str().unwrap_or_default().to_string())
    } else {
        Err(format!(
            "Não encontrei o perfil Steam “{text}”. Use o SteamID64 (17 dígitos) ou a URL do perfil; \
             se preferir, deixe o campo vazio para usar a conta logada neste PC."
        ))
    }
}

#[tauri::command]
async fn steam_connect(app: AppHandle, api_key: Option<String>, steam_id: Option<String>) -> Result<Value, String> {
    let api_key = api_key.unwrap_or_default().trim().to_string();
    if api_key.is_empty() {
        return Err("informe a API key da Steam".into());
    }
    if api_key.len() != 32 || !api_key.chars().all(|c| c.is_ascii_hexdigit()) {
        return Err("API key da Steam inválida: são 32 caracteres hexadecimais".into());
    }
    let home = app.path().home_dir().map_err(|e| e.to_string())?;
    let local = std::fs::read_to_string(home.join(".steam/steam/config/loginusers.vdf"))
        .or_else(|_| std::fs::read_to_string(home.join(".steam/debian-installation/config/loginusers.vdf")))
        .ok()
        .and_then(|text| parse_login_users(&text));
    let client = reqwest::Client::new();
    let requested = steam_id.unwrap_or_default();
    let steam_id = if requested.trim().is_empty() {
        local.map(|(id, _)| id).ok_or("SteamID64 não encontrado")?
    } else {
        resolve_steam_id(&client, &api_key, &requested).await?
    };
    let response = client
        .get("https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/")
        .query(&[("key", &api_key), ("steamids", &steam_id)])
        .send()
        .await
        .map_err(|e| e.to_string())?;
    if matches!(response.status(), reqwest::StatusCode::FORBIDDEN | reqwest::StatusCode::UNAUTHORIZED) {
        return Err("API key da Steam inválida ou sem permissão".into());
    }
    if !response.status().is_success() {
        return Err(format!("Steam respondeu {}", response.status()));
    }
    let payload: Value = response.json().await.map_err(|e| e.to_string())?;
    let player = payload["response"]["players"]
        .as_array()
        .and_then(|players| players.first())
        .cloned()
        .unwrap_or(Value::Null);
    if player.is_null() {
        return Err(format!(
            "O SteamID {steam_id} não retornou perfil. Confira o ID ou deixe o campo vazio \
             para usar a conta logada neste PC."
        ));
    }
    let account = player["personaname"].as_str().unwrap_or("Conta Steam").to_string();
    secret_store("steam", "api_key", &api_key);
    secret_store("steam", "steam_id", &steam_id);
    secret_store("steam", "account", &account);
    Ok(json!({ "account": account, "steamId": steam_id }))
}

async fn steam_library_games(app: &AppHandle) -> Result<Vec<GameDto>, String> {
    let home = app.path().home_dir().map_err(|e| e.to_string())?;
    let cache: Value = std::fs::read_to_string(home.join(".local/share/com.project.ham/cache.json"))
        .ok()
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or(Value::Null);
    let mut games = Vec::new();
    let mut seen = std::collections::HashSet::new();
    for library in steam_library_dirs(&home) {
        let steamapps = library.join("steamapps");
        let entries = match std::fs::read_dir(&steamapps) {
            Ok(entries) => entries,
            Err(_) => continue,
        };
        for entry in entries.flatten() {
            let file_name = entry.file_name().to_string_lossy().to_string();
            if !file_name.starts_with("appmanifest_") || !file_name.ends_with(".acf") {
                continue;
            }
            let text = match std::fs::read_to_string(entry.path()) {
                Ok(text) => text,
                Err(_) => continue,
            };
            let fields: std::collections::HashMap<String, String> = vdf_pairs(&text).into_iter().collect();
            let appid = fields.get("appid").cloned().unwrap_or_default();
            if appid.is_empty() || !seen.insert(appid.clone()) {
                continue;
            }
            let name = fields
                .get("name")
                .cloned()
                .unwrap_or_default()
                .replace('™', "")
                .replace('®', "")
                .trim()
                .to_string();
            if name.is_empty() || is_steam_tool(&name) {
                continue;
            }
            let installed = fields
                .get("StateFlags")
                .and_then(|flags| flags.parse::<u32>().ok())
                .map(|flags| flags & 4 != 0)
                .unwrap_or(true);
            let counts = cache["games"].get(&appid).cloned().unwrap_or(Value::Null);
            let mut dto = GameDto::new(format!("steam://{appid}"), name, "steam", "Steam");
            dto.installed = installed;
            dto.size = human_bytes(
                fields
                    .get("SizeOnDisk")
                    .and_then(|size| size.parse().ok())
                    .unwrap_or(0),
            );
            dto.current = counts["achievements_current"].as_u64().unwrap_or(0) as u32;
            dto.total = counts["achievements_total"].as_u64().unwrap_or(0) as u32;
            dto.c1 = "#1b2838".into();
            dto.c2 = "#0b1017".into();
            dto.cover = format!("https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/library_600x900.jpg");
            dto.header = format!("https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg");
            dto.hero = format!("https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/library_hero.jpg");
            dto.icon = format!("https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/logo.png");
            games.push(dto);
        }
    }
    // Se o usuário conectou a Steam com API key + SteamID, completa com os
    // jogos da conta (inclusive os não instalados).
    if let (Some(api_key), Some(steam_id)) =
        (secret_read("steam", "api_key"), secret_read("steam", "steam_id"))
    {
        let client = reqwest::Client::new();
        if let Ok(response) = client
            .get("https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/")
            .query(&[
                ("key", api_key.as_str()),
                ("steamid", steam_id.as_str()),
                ("include_appinfo", "1"),
                ("include_played_free_games", "1"),
                ("format", "json"),
            ])
            .send()
            .await
        {
            if let Ok(payload) = response.json::<Value>().await {
                for owned in payload["response"]["games"].as_array().cloned().unwrap_or_default() {
                    let appid = owned["appid"].as_u64().map(|n| n.to_string()).unwrap_or_default();
                    if appid.is_empty() {
                        continue;
                    }
                    let id = format!("steam://{appid}");
                    let played = human_time(owned["playtime_forever"].as_u64().unwrap_or(0) * 60);
                    if let Some(existing) = games.iter_mut().find(|g| g.id == id) {
                        existing.played = played;
                        continue;
                    }
                    let counts = cache["games"].get(&appid).cloned().unwrap_or(Value::Null);
                    let mut dto = GameDto::new(
                        id,
                        owned["name"].as_str().unwrap_or("Jogo Steam").to_string(),
                        "steam",
                        "Steam",
                    );
                    dto.installed = false;
                    dto.played = played;
                    dto.current = counts["achievements_current"].as_u64().unwrap_or(0) as u32;
                    dto.total = counts["achievements_total"].as_u64().unwrap_or(0) as u32;
                    dto.c1 = "#1b2838".into();
                    dto.c2 = "#0b1017".into();
                    dto.cover = format!("https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/library_600x900.jpg");
                    dto.header = format!("https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/header.jpg");
                    dto.hero = format!("https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/library_hero.jpg");
                    dto.icon = format!("https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/logo.png");
                    games.push(dto);
                }
            }
        }
    }
    games.sort_by(|a, b| a.name.to_lowercase().cmp(&b.name.to_lowercase()));
    Ok(games)
}

#[tauri::command]
async fn steam_list_games(app: AppHandle) -> Result<Vec<GameDto>, String> {
    steam_library_games(&app).await
}

// --------------------------------------------------------------------------
// Varredura local em runtime (Steam, Epic, GOG, PS2)
// --------------------------------------------------------------------------
fn normalize_title(text: &str) -> String {
    text.to_lowercase()
        .chars()
        .map(|c| if c.is_alphanumeric() { c } else { ' ' })
        .collect::<String>()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

fn slug(text: &str) -> String {
    normalize_title(text).replace(' ', "-")
}

fn folder_size(path: &Path) -> u64 {
    let mut total = 0;
    if let Ok(entries) = std::fs::read_dir(path) {
        for entry in entries.flatten() {
            let child = entry.path();
            if child.is_dir() {
                total += folder_size(&child);
            } else if let Ok(meta) = entry.metadata() {
                total += meta.len();
            }
        }
    }
    total
}

fn find_named_dirs(root: &Path, target: &str, depth: usize, out: &mut Vec<PathBuf>) {
    if depth == 0 {
        return;
    }
    let Ok(entries) = std::fs::read_dir(root) else { return };
    for entry in entries.flatten() {
        let path = entry.path();
        if !path.is_dir() {
            continue;
        }
        if path.file_name().map(|n| n == target).unwrap_or(false) {
            out.push(path.clone());
        }
        find_named_dirs(&path, target, depth - 1, out);
    }
}

fn find_files(root: &Path, depth: usize, predicate: &dyn Fn(&Path) -> bool, out: &mut Vec<PathBuf>) {
    if depth == 0 {
        return;
    }
    let Ok(entries) = std::fs::read_dir(root) else { return };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_dir() {
            find_files(&path, depth - 1, predicate, out);
        } else if predicate(&path) {
            out.push(path);
        }
    }
}

fn game_roots(app: &AppHandle) -> Vec<PathBuf> {
    let home = app.path().home_dir().unwrap_or_default();
    let mut roots = vec![
        home.join("Games"),
        home.join("Epic Games"),
        PathBuf::from("/mnt/sda1/home/Games"),
    ];
    if let Ok(extra) = std::env::var("CONTROL_GAME_DIRS") {
        roots.extend(extra.split(':').filter(|p| !p.is_empty()).map(PathBuf::from));
    }
    roots.retain(|path| path.exists());
    roots
}

fn epic_installed_games(app: &AppHandle) -> Vec<GameDto> {
    let mut out = Vec::new();
    let mut seen = std::collections::HashSet::new();
    for root in game_roots(app) {
        let mut stores = Vec::new();
        find_named_dirs(&root, ".egstore", 5, &mut stores);
        for store in stores {
            let Some(install) = store.parent().map(Path::to_path_buf) else { continue };
            if !seen.insert(install.clone()) {
                continue;
            }
            let name = install
                .file_name()
                .map(|n| n.to_string_lossy().to_string())
                .unwrap_or_else(|| "Jogo Epic".into());
            let mut candidates = Vec::new();
            find_files(&install, 3, &|p| p.extension().map(|e| e.eq_ignore_ascii_case("exe")).unwrap_or(false), &mut candidates);
            candidates.sort();
            let executable = candidates
                .iter()
                .find(|p| p.file_name().map(|n| n.to_string_lossy().to_lowercase().contains(&name.to_lowercase())).unwrap_or(false))
                .or_else(|| candidates.first())
                .map(|p| p.display().to_string())
                .unwrap_or_default();
            let mut dto = GameDto::new(format!("epic-local://{}", slug(&name)), name, "epic", "Epic Games");
            dto.installed = true;
            dto.size = human_bytes(folder_size(&install));
            dto.install_path = install.display().to_string();
            dto.executable = executable;
            out.push(dto);
        }
    }
    out
}

fn gog_installed_games(app: &AppHandle) -> Vec<GameDto> {
    let mut out = Vec::new();
    let mut seen = std::collections::HashSet::new();
    for root in game_roots(app) {
        let mut infos = Vec::new();
        find_files(&root, 5, &|p| {
            let name = p.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
            name.starts_with("goggame-") && name.ends_with(".info")
        }, &mut infos);
        for info in infos {
            let Ok(text) = std::fs::read_to_string(&info) else { continue };
            let value: Value = serde_json::from_str(&text).unwrap_or(Value::Null);
            let game_id = value["gameId"]
                .as_str()
                .map(str::to_string)
                .or_else(|| value["gameId"].as_u64().map(|n| n.to_string()))
                .unwrap_or_default();
            if game_id.is_empty() || !seen.insert(game_id.clone()) {
                continue;
            }
            let name = value["name"].as_str().unwrap_or("Jogo GOG").to_string();
            let install = value["rootInstallationFolder"]
                .as_str()
                .map(PathBuf::from)
                .or_else(|| info.parent().map(Path::to_path_buf))
                .unwrap_or_default();
            let mut dto = GameDto::new(format!("gog://{game_id}"), name, "gog", "GOG");
            dto.installed = true;
            dto.size = human_bytes(folder_size(&install));
            dto.install_path = install.display().to_string();
            dto.executable = value["executable"].as_str().unwrap_or("").to_string();
            out.push(dto);
        }
    }
    out
}

fn ps2_serial(path: &Path) -> Option<String> {
    let mut file = std::fs::File::open(path).ok()?;
    let mut head = vec![0u8; 4 * 1024 * 1024];
    use std::io::Read;
    let read = file.read(&mut head).ok()?;
    let data = &head[..read];
    for i in 0..data.len().saturating_sub(11) {
        let w = &data[i..i + 11];
        let edge_ok = (i == 0 || !data[i - 1].is_ascii_alphanumeric())
            && (i + 11 == data.len() || !data[i + 11].is_ascii_alphanumeric());
        if edge_ok
            && w[0..4].iter().all(|b| b.is_ascii_uppercase())
            && (w[4] == b'_' || w[4] == b'-')
            && w[5..8].iter().all(|b| b.is_ascii_digit())
            && (w[8] == b'.' || w[8] == b'_')
            && w[9..11].iter().all(|b| b.is_ascii_digit())
        {
            return Some(format!(
                "{}-{}{}",
                String::from_utf8_lossy(&w[0..4]),
                String::from_utf8_lossy(&w[5..8]),
                String::from_utf8_lossy(&w[9..11])
            ));
        }
    }
    None
}

fn ps2_playtimes() -> std::collections::HashMap<String, u64> {
    let path = PathBuf::from(std::env::var("HOME").unwrap_or_default())
        .join(".var/app/net.pcsx2.PCSX2/config/PCSX2/inis/playtime.dat");
    let mut out = std::collections::HashMap::new();
    if let Ok(text) = std::fs::read_to_string(path) {
        for line in text.lines() {
            let parts: Vec<&str> = line.split_whitespace().collect();
            if parts.len() >= 2 {
                if let Ok(seconds) = parts[1].parse::<u64>() {
                    out.insert(parts[0].to_uppercase(), seconds);
                }
            }
        }
    }
    out
}

fn ps2_local_games(app: &AppHandle) -> Vec<GameDto> {
    let _ = app;
    let dir = PathBuf::from(
        std::env::var("CONTROL_PS2_DIR").unwrap_or_else(|_| "/mnt/sda1/home/Games/PCSX2".into()),
    );
    let Ok(entries) = std::fs::read_dir(&dir) else { return Vec::new() };
    let playtime = ps2_playtimes();
    let mut by_key: std::collections::BTreeMap<String, GameDto> = std::collections::BTreeMap::new();
    for entry in entries.flatten() {
        let path = entry.path();
        if !path.extension().map(|e| e.eq_ignore_ascii_case("iso")).unwrap_or(false) {
            continue;
        }
        let stem = path.file_stem().map(|s| s.to_string_lossy().to_string()).unwrap_or_default();
        let mut base = stem.clone();
        for token in ["(USA)", "(Europe)", "(Japan)", "(Disc 1)", "(Disc 2)", "(Disc 3)"] {
            base = base.replace(token, "");
        }
        let base = base.trim().trim_matches('-').trim().to_string();
        let key = normalize_title(&base);
        if by_key.contains_key(&key) {
            continue;
        }
        let name = match key.as_str() {
            "onimusha warlords" => "Onimusha I: Warlords".to_string(),
            "onimusha 2 samurai s destiny" => "Onimusha II: Samurai's Destiny".to_string(),
            "onimusha 3 demon siege" => "Onimusha III: Demon Siege".to_string(),
            "onimusha dawn of dreams" => "Onimusha IV: Dawn of Dreams".to_string(),
            "shadow of the colossus" => "Shadow of the Colossus".to_string(),
            _ => base.replace(" - ", ": "),
        };
        let serial = ps2_serial(&path);
        let size = std::fs::metadata(&path).map(|m| m.len()).unwrap_or(0);
        let mut dto = GameDto::new(
            format!("pcsx2://{}", serial.clone().unwrap_or_else(|| slug(&name))),
            name,
            "local",
            "PCSX2",
        );
        dto.platform = "PS2".into();
        dto.installed = true;
        dto.size = human_bytes(size);
        dto.played = human_time(serial.as_ref().and_then(|s| playtime.get(s).copied()).unwrap_or(0));
        dto.install_path = path.display().to_string();
        dto.executable = path.display().to_string();
        by_key.insert(key, dto);
    }
    by_key.into_values().collect()
}

#[tauri::command]
async fn scan_local_library(app: AppHandle) -> Result<Vec<GameDto>, String> {
    let mut out = Vec::new();
    if let Ok(steam) = steam_library_games(&app).await {
        out.extend(steam.into_iter().filter(|g| g.installed));
    }
    out.extend(epic_installed_games(&app));
    out.extend(gog_installed_games(&app));
    out.extend(ps2_local_games(&app));
    Ok(out)
}

fn epic_game(game: &Value) -> GameDto {
    let app_name = game["app_name"].as_str().unwrap_or("epic");
    let metadata = &game["metadata"];
    let name = game["app_title"]
        .as_str()
        .or_else(|| metadata["title"].as_str())
        .unwrap_or(app_name)
        .to_string();
    let mut dto = GameDto::new(format!("epic://{app_name}"), name, "epic", "Epic Games");
    dto.c1 = "#1b2838".into();
    dto.c2 = "#0b1017".into();
    dto.desc = metadata["description"].as_str().unwrap_or("").to_string();
    dto.dev = metadata["developer"].as_str().unwrap_or("—").to_string();
    dto.publisher = metadata["publisher"].as_str().unwrap_or("—").to_string();
    dto.year = metadata["releaseDate"]
        .as_str()
        .and_then(|d| d.get(0..4))
        .unwrap_or("—")
        .to_string();
    if let Some(genres) = metadata["genres"].as_array() {
        dto.genres = genres
            .iter()
            .filter_map(|g| g.as_str().or_else(|| g["name"].as_str()))
            .map(str::to_string)
            .collect();
    }
    let images = metadata["keyImages"].as_array();
    let pick = |types: &[&str]| -> String {
        images
            .and_then(|list| {
                list.iter().find(|img| {
                    types.contains(&img["type"].as_str().unwrap_or(""))
                })
            })
            .and_then(|img| img["url"].as_str())
            .unwrap_or("")
            .to_string()
    };
    dto.cover = pick(&["OfferImageTall", "DieselGameBoxTall", "Thumbnail"]);
    dto.header = pick(&["OfferImageWide", "DieselGameBox", "DieselGameBoxLogo"]);
    dto.hero = pick(&["DieselGameBox", "OfferImageWide", "Screenshot"]);
    dto.icon = pick(&["DieselGameBoxLogo", "Thumbnail"]);
    dto
}

#[tauri::command]
async fn epic_list_games(app: AppHandle) -> Result<Vec<GameDto>, String> {
    let stdout = run_sidecar(&app, "legendary", &["list", "--json"]).await?;
    let list: Vec<Value> =
        serde_json::from_str(&stdout).map_err(|e| format!("JSON do Legendary: {e}"))?;
    Ok(list.iter().map(epic_game).collect())
}

// --------------------------------------------------------------------------
// GOG (gogdl para auth; API do GOG para a biblioteca)
// --------------------------------------------------------------------------
#[tauri::command]
fn gog_login_url() -> String {
    let redirect = pct_encode("https://embed.gog.com/on_login_success?origin=client");
    format!(
        "https://auth.gog.com/auth?client_id={GOG_CLIENT_ID}&redirect_uri={redirect}&response_type=code&layout=galaxy"
    )
}

fn gog_credentials(app: &AppHandle) -> Result<Value, String> {
    let path = gog_auth_path(app)?;
    let text = std::fs::read_to_string(&path).map_err(|_| "GOG não conectado".to_string())?;
    let value: Value = serde_json::from_str(&text).map_err(|e| e.to_string())?;
    value
        .get(GOG_CLIENT_ID)
        .cloned()
        .ok_or_else(|| "Credenciais GOG não encontradas".to_string())
}

async fn gog_finish_login_inner(app: &AppHandle, code: String) -> Result<Value, String> {
    let code = extract_code(&code);
    if code.is_empty() {
        return Err("código vazio".into());
    }
    let path = gog_auth_path(app)?;
    let path_str = path.to_str().ok_or("caminho inválido")?;
    let stdout = run_sidecar(
        app,
        "gogdl",
        &["--auth-config-path", path_str, "auth", "--code", &code],
    )
    .await?;
    let creds: Value = serde_json::from_str(&stdout).map_err(|e| e.to_string())?;
    if creds.get("error").and_then(|v| v.as_bool()).unwrap_or(false) {
        return Err("GOG recusou o código de autorização".into());
    }
    if let Ok(meta) = std::fs::metadata(&path) {
        let mut perms = meta.permissions();
        perms.set_mode(0o600);
        let _ = std::fs::set_permissions(&path, perms);
    }
    for key in ["access_token", "refresh_token"] {
        if let Some(value) = creds.get(key).and_then(|v| v.as_str()) {
            secret_store("gog", key, value);
        }
    }
    let account = creds["user_id"]
        .as_str()
        .map(str::to_string)
        .unwrap_or_else(|| "Conta GOG".into());
    secret_store("gog", "account", &account);
    if let Some(user_id) = creds["user_id"].as_str() {
        secret_store("gog", "user_id", user_id);
    }
    Ok(json!({ "account": account }))
}

#[tauri::command]
async fn gog_finish_login(app: AppHandle, code: String) -> Result<Value, String> {
    gog_finish_login_inner(&app, code).await
}

/// Abre uma webview de login do GOG e captura o `code` do redirect
/// (embed.gog.com/on_login_success) sem depender do navegador externo.
#[tauri::command]
async fn gog_open_login(app: AppHandle) -> Result<Value, String> {
    if let Some(window) = app.get_webview_window("gog-login") {
        let _ = window.close();
    }
    let login_url = gog_login_url();
    let (tx, rx) = tokio::sync::oneshot::channel::<Result<Value, String>>();
    let tx = std::sync::Arc::new(std::sync::Mutex::new(Some(tx)));
    let nav_app = app.clone();

    app.run_on_main_thread(move || {
        let parsed = match login_url.parse::<tauri::Url>() {
            Ok(url) => url,
            Err(e) => {
                if let Some(sender) = tx.lock().ok().and_then(|mut g| g.take()) {
                    let _ = sender.send(Err::<Value, String>(e.to_string()));
                }
                return;
            }
        };
        let window_app = nav_app.clone();
        let nav_tx = tx.clone();
        let result = tauri::WebviewWindowBuilder::new(&window_app, "gog-login", tauri::WebviewUrl::External(parsed))
            .title("Login GOG")
            .inner_size(1000.0, 780.0)
            .center()
            .on_navigation(move |url| {
                if url.as_str().starts_with("https://embed.gog.com/on_login_success") {
                    let code = extract_code(url.as_str());
                    let sender = nav_tx.lock().ok().and_then(|mut guard| guard.take());
                    let app_task = nav_app.clone();
                    tauri::async_runtime::spawn(async move {
                        let result = gog_finish_login_inner(&app_task, code).await;
                        if let Some(sender) = sender {
                            let _ = sender.send(result);
                        }
                        if let Some(window) = app_task.get_webview_window("gog-login") {
                            let _ = window.close();
                        }
                    });
                    return false;
                }
                true
            })
            .build();
        if let Err(e) = result {
            if let Some(sender) = tx.lock().ok().and_then(|mut g| g.take()) {
                let _ = sender.send(Err::<Value, String>(e.to_string()));
            }
        }
    })
    .map_err(|e| e.to_string())?;

    match rx.await {
        Ok(result) => result,
        Err(_) => Err("login cancelado".into()),
    }
}

#[tauri::command]
async fn gog_status(app: AppHandle) -> Result<Value, String> {
    match gog_credentials(&app) {
        Ok(_) => {
            let account = secret_read("gog", "account").unwrap_or_else(|| "Conta GOG".into());
            Ok(json!({ "connected": true, "account": account }))
        }
        Err(_) => Ok(json!({ "connected": false, "account": Value::Null })),
    }
}

#[tauri::command]
async fn gog_logout(app: AppHandle) -> Result<(), String> {
    let path = gog_auth_path(&app)?;
    let _ = std::fs::remove_file(path);
    for key in ["access_token", "refresh_token", "account"] {
        let _ = secret_delete("gog".into(), key.into());
    }
    Ok(())
}

async fn gog_session(app: &AppHandle) -> Result<(String, String), String> {
    let path = gog_auth_path(app)?;
    if !path.exists() {
        return Err("GOG não conectado".into());
    }
    let path_str = path.to_str().ok_or("caminho inválido")?;
    let stdout = run_sidecar(&app, "gogdl", &["--auth-config-path", path_str, "auth"]).await?;
    let creds: Value = serde_json::from_str(&stdout).map_err(|e| e.to_string())?;
    let token = creds["access_token"]
        .as_str()
        .map(str::to_string)
        .ok_or_else(|| "GOG não retornou access token".to_string())?;
    let user_id = creds["user_id"]
        .as_str()
        .map(str::to_string)
        .or_else(|| secret_read("gog", "user_id"))
        .unwrap_or_default();
    if !user_id.is_empty() {
        secret_store("gog", "user_id", &user_id);
    }
    Ok((token, user_id))
}

async fn gog_list_legacy(client: &reqwest::Client, token: &str) -> Result<Vec<GameDto>, String> {
    let mut page = 1u64;
    let mut games = Vec::new();
    loop {
        let response = client
            .get("https://embed.gog.com/account/getFilteredProducts")
            .query(&[("mediaType", "1"), ("page", &page.to_string())])
            .bearer_auth(token)
            .send()
            .await
            .map_err(|e| e.to_string())?;
        if !response.status().is_success() {
            return Err(format!("GOG API respondeu {}", response.status()));
        }
        let payload: Value = response.json().await.map_err(|e| e.to_string())?;
        let products = payload["products"].as_array().cloned().unwrap_or_default();
        for product in &products {
            games.push(gog_game(product));
        }
        let pages = payload["totalPages"].as_u64().unwrap_or(1);
        if page >= pages || products.is_empty() {
            break;
        }
        page += 1;
    }
    Ok(games)
}

async fn gog_list_galaxy(
    client: &reqwest::Client,
    token: &str,
    user_id: &str,
) -> Result<Vec<GameDto>, String> {
    let mut page_token: Option<String> = None;
    let mut entries: Vec<Value> = Vec::new();
    loop {
        let url = format!("https://galaxy-library.gog.com/users/{user_id}/releases");
        let mut request = client.get(url).bearer_auth(token);
        if let Some(token) = &page_token {
            request = request.query(&[("page_token", token)]);
        }
        let response = request.send().await.map_err(|e| e.to_string())?;
        if !response.status().is_success() {
            return Err(format!("Galaxy Library respondeu {}", response.status()));
        }
        let payload: Value = response.json().await.map_err(|e| e.to_string())?;
        if let Some(items) = payload["items"].as_array() {
            entries.extend(items.iter().cloned());
        }
        page_token = payload["next_page_token"].as_str().map(str::to_string);
        if page_token.is_none() {
            break;
        }
    }

    let mut games = Vec::new();
    let mut seen = std::collections::HashSet::new();
    for entry in entries {
        let product_id = entry["product_id"]
            .as_u64()
            .map(|n| n.to_string())
            .or_else(|| entry["product_id"].as_str().map(str::to_string))
            .unwrap_or_default();
        if product_id.is_empty() || !seen.insert(product_id.clone()) {
            continue;
        }
        let info = match client
            .get(format!("https://api.gog.com/products/{product_id}"))
            .send()
            .await
        {
            Ok(response) => response.json::<Value>().await.unwrap_or(Value::Null),
            Err(_) => Value::Null,
        };
        let mut dto = GameDto::new(format!("gog://{product_id}"), info["title"].as_str().unwrap_or("Jogo GOG").to_string(), "gog", "GOG");
        dto.c1 = "#2a1a2e".into();
        dto.c2 = "#0d0712".into();
        dto.desc = info["description"].as_str().unwrap_or("").to_string();
        dto.dev = info["developers"].as_array().and_then(|a| a.first()).and_then(|v| v.as_str()).unwrap_or("—").to_string();
        dto.publisher = info["publishers"].as_array().and_then(|a| a.first()).and_then(|v| v.as_str()).unwrap_or("—").to_string();
        if let Some(genres) = info["genres"].as_array() {
            dto.genres = genres.iter().filter_map(|g| g.as_str()).map(str::to_string).collect();
        }
        let image = image_url(&info["images"]["background"]);
        let icon = image_url(&info["images"]["icon"]);
        let cover = image_url(&info["images"]["sidebarIcon"]);
        dto.cover = if cover.is_empty() { image.clone() } else { cover };
        dto.header = image.clone();
        dto.hero = image;
        dto.icon = icon;
        games.push(dto);
    }
    Ok(games)
}

fn image_url(value: &Value) -> String {
    let url = value.as_str().unwrap_or("");
    if url.starts_with("//") { format!("https:{url}") } else { url.to_string() }
}

/// O GOG devolve um hash sem extensão; o serviço de imagens espera um sufixo
/// (ex.: `.jpg`, `_product_tile_256.jpg`). Se a URL já tiver sufixo, mantém.
fn gog_image(image: &str, suffix: &str) -> String {
    let url = if image.starts_with("//") {
        format!("https:{image}")
    } else {
        image.to_string()
    };
    if url.is_empty() {
        return url;
    }
    let last = url.rsplit('/').next().unwrap_or("");
    if last.contains('.') { url } else { format!("{url}{suffix}") }
}

fn gog_game(product: &Value) -> GameDto {
    let id = product["id"]
        .as_u64()
        .map(|n| n.to_string())
        .or_else(|| product["id"].as_str().map(str::to_string))
        .unwrap_or_else(|| "gog".into());
    let name = product["title"].as_str().unwrap_or("Jogo GOG").to_string();
    let mut dto = GameDto::new(format!("gog://{id}"), name, "gog", "GOG");
    dto.c1 = "#2a1a2e".into();
    dto.c2 = "#0d0712".into();
    let image = product["image"].as_str().unwrap_or("");
    let wide = gog_image(image, ".jpg");
    dto.cover = gog_image(image, "_product_tile_256.jpg");
    dto.header = wide.clone();
    dto.hero = wide;
    dto.icon = gog_image(image, "_glx_square_icon_v2.jpg");
    dto
}

#[tauri::command]
async fn gog_list_games(app: AppHandle) -> Result<Vec<GameDto>, String> {
    let (token, user_id) = gog_session(&app).await?;
    let client = reqwest::Client::builder()
        .user_agent("Control Launcher")
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .map_err(|e| e.to_string())?;
    match gog_list_legacy(&client, &token).await {
        Ok(games) if !games.is_empty() => Ok(games),
        legacy => {
            if user_id.is_empty() {
                return Err(match legacy {
                    Err(e) => e,
                    _ => "GOG não retornou user_id para a API Galaxy".into(),
                });
            }
            gog_list_galaxy(&client, &token, &user_id)
                .await
                .map_err(|galaxy| {
                    format!(
                        "{} / {}",
                        match legacy { Err(e) => e, _ => "coleção legada vazia".into() },
                        galaxy
                    )
                })
        }
    }
}

// --------------------------------------------------------------------------
// Conquistas (shadPS4 nesta build)
// --------------------------------------------------------------------------
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct AchievementDto {
    id: String,
    game_id: String,
    provider: String,
    name: String,
    description: String,
    hidden: bool,
    unlocked: bool,
    unlock_time: u64,
    trophy_type: String,
    rarity: Option<f64>,
    icon: String,
    platform: String,
}

fn shadps4_root() -> PathBuf {
    PathBuf::from(std::env::var("HOME").unwrap_or_default()).join(".local/share/shadPS4")
}

fn trophy_progress_file(set: &str) -> Option<PathBuf> {
    let home = shadps4_root().join("home");
    let mut best: Option<(usize, PathBuf)> = None;
    for entry in std::fs::read_dir(home).ok()?.flatten() {
        let path = entry.path().join("trophy").join(format!("{set}.xml"));
        if let Ok(text) = std::fs::read_to_string(&path) {
            let count = text.matches("unlockstate=\"true\"").count();
            if best.as_ref().map(|(c, _)| count > *c).unwrap_or(true) {
                best = Some((count, path));
            }
        }
    }
    best.map(|(_, path)| path)
}

/// Cada TROP_XX.XML é um idioma. Dá prioridade ao português e, sem ele,
/// ao inglês, para não misturar troféus em japonês com espanhol.
fn pick_localized(texts: &[String]) -> usize {
    let mut best = (0usize, i32::MIN);
    for (index, text) in texts.iter().enumerate() {
        let lower = text.to_lowercase();
        let mut score = 0i32;
        for (word, points) in [
            ("caçador", 8), ("não", 4), ("você", 4), ("conseguiu", 3), ("derrotou", 3), ("primeiro", 1),
        ] {
            score += lower.matches(word).count() as i32 * points;
        }
        for (word, points) in [
            ("cazador", 8), ("conseguiste", 4), ("derrotaste", 3), (" no ", 1),
        ] {
            score -= lower.matches(word).count() as i32 * points;
        }
        for (word, points) in [(" the ", 1), (" hunter", 2), (" defeat", 2)] {
            score += lower.matches(word).count() as i32 * points / 4;
        }
        if score > best.1 {
            best = (index, score);
        }
    }
    best.0
}

fn trophy_meta(set: &str) -> Result<Vec<(String, bool, String, String, String)>, String> {
    let dir = shadps4_root().join("trophy").join(set).join("Xml");
    let mut files: Vec<PathBuf> = std::fs::read_dir(&dir)
        .map_err(|e| format!("{}: {e}", dir.display()))?
        .flatten()
        .map(|entry| entry.path())
        .filter(|path| {
            path.file_name()
                .map(|name| name.to_string_lossy().to_uppercase().starts_with("TROP_"))
                .unwrap_or(false)
        })
        .collect();
    files.sort();
    let texts: Vec<String> = files
        .iter()
        .filter_map(|file| std::fs::read_to_string(file).ok())
        .collect();
    if texts.is_empty() {
        return Ok(Vec::new());
    }
    let preferred = pick_localized(&texts);
    let order = std::iter::once(preferred)
        .chain((0..texts.len()).filter(|index| *index != preferred));
    let mut seen = std::collections::HashSet::new();
    let mut out = Vec::new();
    for index in order {
        let doc = match roxmltree::Document::parse(&texts[index]) {
            Ok(doc) => doc,
            Err(_) => continue,
        };
        for node in doc.descendants().filter(|n| n.has_tag_name("trophy")) {
            let id = node.attribute("id").unwrap_or_default().to_string();
            if id.is_empty() || !seen.insert(id.clone()) {
                continue;
            }
            let hidden = node.attribute("hidden") == Some("yes");
            let trophy_type = node.attribute("ttype").unwrap_or("B").to_string();
            let name = node
                .children()
                .find(|c| c.has_tag_name("name"))
                .and_then(|c| c.text())
                .unwrap_or("")
                .trim()
                .to_string();
            let description = node
                .children()
                .find(|c| c.has_tag_name("detail"))
                .and_then(|c| c.text())
                .unwrap_or("")
                .trim()
                .replace('\n', " ");
            out.push((id, hidden, trophy_type, name, description));
        }
    }
    Ok(out)
}

fn trophy_progress(path: &PathBuf) -> std::collections::HashMap<String, (bool, u64)> {
    let mut map = std::collections::HashMap::new();
    if let Ok(text) = std::fs::read_to_string(path) {
        if let Ok(doc) = roxmltree::Document::parse(&text) {
            for node in doc.descendants().filter(|n| n.has_tag_name("trophy")) {
                if let Some(id) = node.attribute("id") {
                    let unlocked = node.attribute("unlockstate") == Some("true");
                    let stamp = node
                        .attribute("timestamp")
                        .and_then(|value| value.parse().ok())
                        .unwrap_or(0);
                    map.insert(id.to_string(), (unlocked, stamp));
                }
            }
        }
    }
    map
}

fn trophy_icon(set: &str, id: &str) -> String {
    use base64::{engine::general_purpose::STANDARD, Engine as _};
    let path = shadps4_root()
        .join("trophy")
        .join(set)
        .join("Icons")
        .join(format!("TROP{id}.PNG"));
    match std::fs::read(path) {
        Ok(bytes) if !bytes.is_empty() => format!("data:image/png;base64,{}", STANDARD.encode(bytes)),
        _ => String::new(),
    }
}

fn shadps4_achievements(
    game_id: &str,
    trophy_set: Option<String>,
) -> Result<Vec<AchievementDto>, String> {
    let set = trophy_set.ok_or("trophySet ausente para este jogo")?;
    let progress_path =
        trophy_progress_file(&set).ok_or("Arquivo de progresso do shadPS4 não encontrado")?;
    let progress = trophy_progress(&progress_path);
    let meta = trophy_meta(&set)?;
    Ok(meta
        .into_iter()
        .map(|(id, hidden, trophy_type, name, description)| {
            let (unlocked, unlock_time) = progress.get(&id).copied().unwrap_or((false, 0));
            AchievementDto {
                icon: trophy_icon(&set, &id),
                id,
                game_id: game_id.to_string(),
                provider: "shadps4".into(),
                name,
                description,
                hidden,
                unlocked,
                unlock_time,
                trophy_type,
                rarity: None,
                platform: "PS4".into(),
            }
        })
        .collect())
}

fn secure_url(url: &str) -> String {
    if let Some(rest) = url.strip_prefix("http://") {
        format!("https://{rest}")
    } else {
        url.to_string()
    }
}

async fn steam_achievements(game_id: &str) -> Result<Vec<AchievementDto>, String> {
    let appid = game_id.trim_start_matches("steam://").to_string();
    if appid.is_empty() {
        return Err("AppID inválido".into());
    }
    let api_key = secret_read("steam", "api_key")
        .ok_or("Conecte a Steam com API key para carregar as conquistas")?;
    let steam_id = secret_read("steam", "steam_id").ok_or("SteamID não encontrado")?;
    let client = reqwest::Client::builder()
        .user_agent("Control Launcher")
        .build()
        .map_err(|e| e.to_string())?;

    let schema_response = client
        .get("https://api.steampowered.com/ISteamUserStats/GetSchemaForGame/v2/")
        .query(&[("key", api_key.as_str()), ("appid", appid.as_str()), ("l", "portuguese")])
        .send()
        .await
        .map_err(|e| e.to_string())?;
    if !schema_response.status().is_success() {
        return Err(format!("Steam (schema) respondeu {}", schema_response.status()));
    }
    let schema: Value = schema_response.json().await.map_err(|e| e.to_string())?;

    let player_response = client
        .get("https://api.steampowered.com/ISteamUserStats/GetPlayerAchievements/v1/")
        .query(&[
            ("key", api_key.as_str()),
            ("steamid", steam_id.as_str()),
            ("appid", appid.as_str()),
            ("l", "portuguese"),
        ])
        .send()
        .await
        .map_err(|e| e.to_string())?;
    if !player_response.status().is_success() {
        return Err(format!("Steam (conquistas) respondeu {}", player_response.status()));
    }
    let player: Value = player_response.json().await.map_err(|e| e.to_string())?;
    if player["playerstats"]["success"].as_bool() == Some(false) {
        let reason = player["playerstats"]["error"].as_str().unwrap_or("sem estatísticas");
        return Err(format!("Steam não retornou conquistas: {reason}"));
    }

    let global = match client
        .get("https://api.steampowered.com/ISteamUserStats/GetGlobalAchievementPercentagesForApp/v2/")
        .query(&[("gameid", appid.as_str())])
        .send()
        .await
    {
        Ok(response) => response.json::<Value>().await.unwrap_or(Value::Null),
        Err(_) => Value::Null,
    };

    let empty = Vec::new();
    let schema_list = schema["game"]["availableGameStats"]["achievements"]
        .as_array()
        .unwrap_or(&empty);
    let player_list = player["playerstats"]["achievements"].as_array().unwrap_or(&empty);
    let global_list = global["achievementpercentages"]["achievements"]
        .as_array()
        .unwrap_or(&empty);

    let mut out = Vec::new();
    for item in schema_list {
        let api = item["name"].as_str().unwrap_or_default();
        if api.is_empty() {
            continue;
        }
        let own = player_list
            .iter()
            .find(|entry| entry["apiname"].as_str() == Some(api));
        let global_entry = global_list
            .iter()
            .find(|entry| entry["name"].as_str() == Some(api));
        let rarity = global_entry.and_then(|entry| {
            entry["percent"]
                .as_f64()
                .or_else(|| entry["percent"].as_str().and_then(|value| value.parse().ok()))
        });
        out.push(AchievementDto {
            id: api.to_string(),
            game_id: game_id.to_string(),
            provider: "steam".into(),
            name: item["displayName"].as_str().unwrap_or(api).to_string(),
            description: item["description"].as_str().unwrap_or("").to_string(),
            hidden: item["hidden"].as_u64() == Some(1),
            unlocked: own.and_then(|entry| entry["achieved"].as_u64()).unwrap_or(0) == 1,
            unlock_time: own.and_then(|entry| entry["unlocktime"].as_u64()).unwrap_or(0),
            trophy_type: "B".into(),
            rarity,
            icon: secure_url(item["icon"].as_str().unwrap_or("")),
            platform: "PC".into(),
        });
    }
    Ok(out)
}

#[tauri::command]
async fn get_achievements(
    game_id: String,
    provider: String,
    trophy_set: Option<String>,
) -> Result<Vec<AchievementDto>, String> {
    match provider.as_str() {
        "shadps4" => shadps4_achievements(&game_id, trophy_set),
        "steam" => steam_achievements(&game_id).await,
        other => Err(format!("Provedor {other} ainda não suportado nesta build")),
    }
}

fn remove_xml_attr(tag: &str, name: &str) -> String {
    let mut out = tag.to_string();
    loop {
        let Some(pos) = out.find(&format!(" {name}=")) else { break };
        let Some(eq) = out[pos..].find('=') else { break };
        let value_start = pos + eq + 1;
        let Some(q1) = out[value_start..].find('"') else { break };
        let quote_start = value_start + q1;
        let Some(q2) = out[quote_start + 1..].find('"') else { break };
        let quote_end = quote_start + 1 + q2;
        out.replace_range(pos..=quote_end, "");
    }
    out
}

fn shadps4_running() -> bool {
    let Ok(entries) = std::fs::read_dir("/proc") else { return false };
    for entry in entries.flatten() {
        let name = entry.file_name();
        let name = name.to_string_lossy();
        if !name.chars().all(|c| c.is_ascii_digit()) {
            continue;
        }
        if let Ok(cmdline) = std::fs::read(entry.path().join("cmdline")) {
            if String::from_utf8_lossy(&cmdline).to_lowercase().contains("shadps4") {
                return true;
            }
        }
    }
    false
}

#[tauri::command]
fn set_achievement_unlocked(
    trophy_set: String,
    achievement_id: String,
    unlocked: bool,
    timestamp: Option<u64>,
) -> Result<u64, String> {
    if shadps4_running() {
        return Err("Feche o shadPS4 antes de alterar os troféus".into());
    }
    let path = trophy_progress_file(&trophy_set).ok_or("Arquivo de progresso não encontrado")?;
    let text = std::fs::read_to_string(&path).map_err(|e| e.to_string())?;
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let backup = path.with_extension(format!("xml.bak-{now}"));
    std::fs::write(&backup, &text).map_err(|e| e.to_string())?;

    let marker = format!("<trophy id=\"{achievement_id}\"");
    let start = text.find(&marker).ok_or_else(|| format!("Troféu {achievement_id} não encontrado"))?;
    let end = text[start..].find('>').map(|i| start + i).ok_or("Tag de troféu malformada")?;
    let tag = &text[start..=end];
    let clean = remove_xml_attr(&remove_xml_attr(tag, "unlockstate"), "timestamp");
    let clean = clean
        .trim_end_matches('>')
        .trim_end_matches('/')
        .trim_end()
        .to_string();
    let stamp = if unlocked { timestamp.unwrap_or(now) } else { 0 };
    let new_tag = if unlocked {
        format!("{clean} unlockstate=\"true\" timestamp=\"{stamp}\" />")
    } else {
        format!("{clean} />")
    };
    let new_text = format!("{}{}{}", &text[..start], new_tag, &text[end + 1..]);
    let tmp = path.with_extension("xml.tmp");
    std::fs::write(&tmp, new_text).map_err(|e| e.to_string())?;
    std::fs::rename(&tmp, &path).map_err(|e| e.to_string())?;
    Ok(stamp)
}

// --------------------------------------------------------------------------
// Importação persistida
// --------------------------------------------------------------------------
#[tauri::command]
async fn import_account_games(app: AppHandle, provider: String) -> Result<Vec<GameDto>, String> {
    let fetched = match provider.as_str() {
        "epic" => epic_list_games(app.clone()).await?,
        "gog" => gog_list_games(app.clone()).await?,
        "steam" => steam_library_games(&app).await?,
        other => return Err(format!("provedor desconhecido: {other}")),
    };
    let path = imported_library_path(&app)?;
    let mut saved: Vec<GameDto> = read_json(&path).unwrap_or_default();
    for game in &fetched {
        match saved.iter_mut().find(|g| g.id == game.id) {
            Some(existing) => *existing = game.clone(),
            None => saved.push(game.clone()),
        }
    }
    write_json(&path, &saved)?;
    Ok(fetched)
}

#[tauri::command]
fn get_imported_games(app: AppHandle) -> Vec<GameDto> {
    imported_library_path(&app)
        .ok()
        .and_then(|path| read_json(&path))
        .unwrap_or_default()
}

// --------------------------------------------------------------------------
// Janela e seletores
// --------------------------------------------------------------------------
#[tauri::command]
fn open_cheat_tables_folder(app: tauri::AppHandle, game: String) -> Result<(), String> {
    let docs = app.path().document_dir().map_err(|e| e.to_string())?;
    let target = docs.join("Cheat Tables").join("Games").join(&game);
    let path = if target.exists() {
        target
    } else {
        target.parent().map(|p| p.to_path_buf()).unwrap_or(docs)
    };
    std::process::Command::new("xdg-open")
        .arg(&path)
        .spawn()
        .map(|_| ())
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn pick_folder(app: tauri::AppHandle) -> Option<String> {
    app.dialog()
        .file()
        .blocking_pick_folder()
        .and_then(|p| p.into_path().ok())
        .map(|p| p.display().to_string())
}

#[tauri::command]
fn pick_executable(app: tauri::AppHandle) -> Option<String> {
    app.dialog()
        .file()
        .add_filter("Executáveis", &["exe", "AppImage", "sh", "bin", "elf"])
        .blocking_pick_file()
        .and_then(|p| p.into_path().ok())
        .map(|p| p.display().to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn login_urls_have_expected_hosts() {
        assert!(epic_login_url().starts_with("https://www.epicgames.com/id/login?redirectUrl="));
        assert!(gog_login_url().starts_with("https://auth.gog.com/auth?client_id="));
    }

    #[test]
    fn parses_epic_game() {
        let value: Value = serde_json::from_str(
            r#"{"app_name":"Foo","app_title":"Foo Bar","metadata":{"title":"Foo Bar","developer":"Dev","publisher":"Pub","description":"Desc","genres":["Action"],"keyImages":[{"type":"OfferImageTall","url":"https://x/cover.jpg"},{"type":"OfferImageWide","url":"https://x/header.jpg"}]}}"#,
        )
        .unwrap();
        let game = epic_game(&value);
        assert_eq!(game.id, "epic://Foo");
        assert_eq!(game.cover, "https://x/cover.jpg");
        assert_eq!(game.header, "https://x/header.jpg");
        assert_eq!(game.publisher, "Pub");
        assert_eq!(game.genres, vec!["Action".to_string()]);
    }

    #[test]
    fn extracts_codes_from_url_and_json() {
        assert_eq!(extract_code("https://embed.gog.com/on_login_success?origin=client&code=ABC123&x=1"), "ABC123");
        assert_eq!(extract_code(r#"{"authorizationCode":"XYZ987"}"#), "XYZ987");
        assert_eq!(extract_code("  CODIGO  "), "CODIGO");
    }

    #[test]
    fn parses_steam_vdf_and_tools() {
        let text = "\"libraryfolders\"\n{\n\t\"path\"\t\t\"/mnt/games\"\n}\n\"AppState\"\n{\n\t\"appid\"\t\t\"730\"\n\t\"name\"\t\t\"Counter-Strike 2\"\n\t\"SizeOnDisk\"\t\t\"123\"\n}";
        let pairs = vdf_pairs(text);
        assert!(pairs.contains(&("path".to_string(), "/mnt/games".to_string())));
        assert!(pairs.contains(&("appid".to_string(), "730".to_string())));
        assert!(is_steam_tool("Proton Experimental"));
        assert!(!is_steam_tool("Counter-Strike 2"));
        assert_eq!(human_bytes(0), "—");
    }

    #[test]
    fn parses_steam_id_formats() {
        assert_eq!(steam_id_from_input("https://steamcommunity.com/profiles/76561198000000001/").unwrap(), "76561198000000001");
        assert_eq!(steam_id_from_input("https://steamcommunity.com/id/jogador/").unwrap(), "jogador");
        assert_eq!(
            steam_id_from_input("[U:1:139739674]").unwrap(),
            (76561197960265728u64 + 139739674).to_string()
        );
        assert_eq!(steam_id_from_input("STEAM_0:0:69869837").unwrap(), (76561197960265728u64 + 139739674).to_string());
    }

    #[test]
    fn parses_steam_login_users() {
        let text = "\"users\"\n{\n\t\"76561198000000001\"\n\t{\n\t\t\"AccountName\"\t\t\"player_one\"\n\t\t\"PersonaName\"\t\t\"Jogador Um\"\n\t\t\"MostRecent\"\t\t\"1\"\n\t\t\"timestamp\"\t\t\"1796691972\"\n\t}\n\t\"76561198000000002\"\n\t{\n\t\t\"AccountName\"\t\t\"player_two\"\n\t\t\"PersonaName\"\t\t\"Jogador Dois\"\n\t\t\"MostRecent\"\t\t\"0\"\n\t\t\"timestamp\"\t\t\"1796341306\"\n\t}\n}";
        let (id, persona) = parse_login_users(text).unwrap();
        assert_eq!(id, "76561198000000001");
        assert_eq!(persona, "Jogador Um");
    }

    #[test]
    fn normalizes_titles_and_slugs() {
        assert_eq!(normalize_title("Onimusha 2 - Samurai's Destiny (USA)"), "onimusha 2 samurai s destiny usa");
        assert_eq!(slug("A Plague Tale: Innocence"), "a-plague-tale-innocence");
        assert_eq!(normalize_title("Celeste"), "celeste");
    }

    #[test]
    fn reads_ps2_serial() {
        let path = std::env::temp_dir().join("control-test-fake.iso");
        let mut data = vec![0u8; 64];
        data.extend_from_slice(b"SLUS_209.46");
        data.extend_from_slice(&[0u8; 16]);
        std::fs::write(&path, &data).unwrap();
        assert_eq!(ps2_serial(&path).as_deref(), Some("SLUS-20946"));
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn removes_unlock_attributes() {
        let tag = r#"<trophy id="014" hidden="yes" ttype="B" pid="000" unlockstate="true" timestamp="123" />"#;
        let clean = remove_xml_attr(&remove_xml_attr(tag, "unlockstate"), "timestamp");
        assert_eq!(clean, r#"<trophy id="014" hidden="yes" ttype="B" pid="000" />"#);
    }

    #[test]
    fn picks_portuguese_trophy_file() {
        let texts = vec![
            "ガスコイン神父".to_string(),
            "Father Gascoigne, the hunter".to_string(),
            "Padre Gascoigne, o caçador não conseguiu".to_string(),
            "Padre Gascoigne, el cazador".to_string(),
        ];
        assert_eq!(pick_localized(&texts), 2);
    }

    #[test]
    fn reads_trophy_progress() {
        let path = std::env::temp_dir().join("control-test-trophy-progress.xml");
        std::fs::write(&path, r#"<trophyconf><trophy id="001" unlockstate="true" timestamp="42" /><trophy id="002" /></trophyconf>"#).unwrap();
        let map = trophy_progress(&path);
        let _ = std::fs::remove_file(&path);
        assert_eq!(map.get("001"), Some(&(true, 42)));
        assert_eq!(map.get("002"), Some(&(false, 0)));
    }

    #[test]
    fn parses_gog_product() {
        let value: Value =
            serde_json::from_str(r#"{"id":123,"title":"GOG Game","image":"//img/x.jpg"}"#).unwrap();
        let game = gog_game(&value);
        assert_eq!(game.id, "gog://123");
        assert_eq!(game.name, "GOG Game");
        assert_eq!(game.cover, "https://img/x.jpg");
    }

    #[test]
    fn keyring_roundtrip() {
        let (namespace, key) = ("control-test", "roundtrip");
        let entry = match keyring_entry(namespace, key) {
            Ok(entry) => entry,
            Err(e) => {
                eprintln!("keyring indisponível: {e}");
                return;
            }
        };
        if let Err(e) = entry.set_password("valor-de-teste") {
            eprintln!("keyring indisponível neste ambiente: {e}");
            return;
        }
        assert_eq!(secret_read(namespace, key).as_deref(), Some("valor-de-teste"));
        let _ = entry.delete_credential();
        assert_eq!(secret_read(namespace, key), None);
    }
}

fn main() {
    // O runtime do AppImage exporta PYTHONHOME/PYTHONPATH apontando para o AppDir,
    // o que quebra sidecars Python (Legendary/gogdl). O Control é Rust e não usa
    // essas variáveis, então removemos antes de qualquer thread ser criada.
    for var in ["PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONEXECUTABLE"] {
        std::env::remove_var(var);
    }
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_shell::init())
        .invoke_handler(tauri::generate_handler![
            open_cheat_tables_folder,
            pick_folder,
            pick_executable,
            open_url,
            sidecar_versions,
            secret_set,
            secret_get,
            secret_delete,
            epic_login_url,
            epic_finish_login,
            epic_open_login,
            epic_status,
            epic_logout,
            epic_list_games,
            steam_local_account,
            steam_connect,
            steam_list_games,
            gog_login_url,
            gog_finish_login,
            gog_open_login,
            gog_status,
            gog_logout,
            gog_list_games,
            import_account_games,
            get_imported_games,
            get_achievements,
            set_achievement_unlocked,
            scan_local_library
        ])
        .setup(|app| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.set_focus();
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("erro ao iniciar o Control");
}
