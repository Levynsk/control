#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use tauri::Manager;
use tauri_plugin_dialog::DialogExt;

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

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            open_cheat_tables_folder,
            pick_folder,
            pick_executable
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
