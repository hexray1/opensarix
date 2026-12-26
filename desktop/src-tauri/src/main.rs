// Sarix desktop shell — Tauri 2 IPC wiring (Wave 3, Lane 7).
//
// SACH / SEEMA:
// - Ye file is VM par compile NAHI hui: cargo/rustc maujood nahi hain
//   (26 Dec 2026 check: dono missing, RAM available ~983Mi, isliye
//   Rust install bhi nahi kiya gaya). "Build untested" — pehla asli
//   build Rust toolchain wali machine par hoga: docs/TAURI-BUILD.md
//   + scripts/build-desktop.sh. Static test: tests/test_tauri_wiring.py
// - Shell asli screen control (click/type) NAHI karta. Asli kaam
//   Python core + policy engine ka hai; shell command aage bhejta hai.
//
// IPC MAP (frontend JS -> Rust command -> Python core):
//   invoke("sarix_do", {task, dryRun}) -> MCP tools/call "sarix_do"
//   invoke("sarix_policy_check", {kind, params, description})
//       -> MCP tools/call "sarix_policy_check"
//   invoke("sarix_stop", {reason}) / invoke("kill_switch_trip")
//       -> kill-switch FILE seedha Rust se trip + "sarix:kill" event
//   invoke("sarix_kill_status") -> {tripped, path} JSON string
//   invoke("core_health") -> MCP "ping"
//   invoke("ghost_show"|"ghost_hide"|"ghost_move", {x, y, label})
//       -> ghost window + "sarix:ghost" event
//   invoke("approval_decide", {approved}) -> STUB Err (neeche dekho)
//
// Transport: har core call par one-shot `python3 -m sarix.mcp_server`,
// stdin par ek JSON-RPC line, stdout se ek line wapas.
// Env: SARIX_PYTHON (default python3 / Windows par py),
//      SARIX_CORE_DIR (python ka cwd; wahan sarix/ package ho),
//      SARIX_SANDBOX, SARIX_KILLSWITCH (Python taraf wale hi naam).
// Frontend bridge: desktop/frontend/sarix-bridge.js

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{Read, Write};
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::time::Duration;

use tauri::{Emitter, Manager};

const MAX_TASK_CHARS: usize = 4000;
const CORE_TIMEOUT_SECS: u64 = 180;

fn python_bin() -> String {
    if let Ok(p) = std::env::var("SARIX_PYTHON") {
        if !p.trim().is_empty() {
            return p;
        }
    }
    if cfg!(windows) {
        "py".to_string()
    } else {
        "python3".to_string()
    }
}

fn killswitch_path() -> PathBuf {
    if let Ok(p) = std::env::var("SARIX_KILLSWITCH") {
        if !p.trim().is_empty() {
            return PathBuf::from(p);
        }
    }
    if let Ok(s) = std::env::var("SARIX_SANDBOX") {
        if !s.trim().is_empty() {
            return PathBuf::from(s).join(".sarix-killswitch");
        }
    }
    // Python default bhi yahi: <core>/sandbox/.sarix-killswitch
    // (sarix/mcp_server.py _killswitch_path). Ek hi file dono taraf.
    if let Ok(d) = std::env::var("SARIX_CORE_DIR") {
        if !d.trim().is_empty() {
            return PathBuf::from(d).join("sandbox").join(".sarix-killswitch");
        }
    }
    PathBuf::from("sandbox").join(".sarix-killswitch")
}

/// Ek JSON-RPC request bhejkar ek-line response wapas. Raw JSON
/// string return hoti hai; bridge use parse/unwrap karta hai.
fn call_core_rpc(method: &str, params: serde_json::Value) -> Result<String, String> {
    let request = serde_json::json!({
        "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
    });
    let mut cmd = Command::new(python_bin());
    cmd.args(["-m", "sarix.mcp_server"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    if let Ok(dir) = std::env::var("SARIX_CORE_DIR") {
        if !dir.trim().is_empty() {
            cmd.current_dir(dir);
        }
    }
    let mut child = cmd
        .spawn()
        .map_err(|e| format!("Python core start nahi hua ({}): {e}", python_bin()))?;
    if let Some(mut stdin) = child.stdin.take() {
        stdin
            .write_all(format!("{request}\n").as_bytes())
            .map_err(|e| format!("core ko request bhejna fail: {e}"))?;
        // stdin drop = EOF; server ek jawab dekar band hoga.
    }
    let mut stdout = child
        .stdout
        .take()
        .ok_or_else(|| "core ka stdout nahi mila".to_string())?;
    let (tx, rx) = mpsc::channel::<String>();
    std::thread::spawn(move || {
        let mut buf = String::new();
        let _ = stdout.read_to_string(&mut buf);
        let _ = tx.send(buf);
    });
    let out = match rx.recv_timeout(Duration::from_secs(CORE_TIMEOUT_SECS)) {
        Ok(s) => s,
        Err(_) => {
            let _ = child.kill();
            let _ = child.wait();
            return Err(format!(
                "core call {CORE_TIMEOUT_SECS}s me jawab nahi diya — process kill kar diya"
            ));
        }
    };
    let status = child.wait().map_err(|e| format!("core wait fail: {e}"))?;
    let line = out.lines().next().unwrap_or("").trim().to_string();
    if line.is_empty() {
        let mut err_text = String::new();
        if let Some(mut stderr) = child.stderr.take() {
            let _ = stderr.read_to_string(&mut err_text);
        }
        return Err(format!(
            "core ne khaali jawab diya (exit {status}); SARIX_CORE_DIR sahi hai? stderr: {}",
            err_text.trim()
        ));
    }
    let parsed: serde_json::Value = serde_json::from_str(&line)
        .map_err(|e| format!("core ka jawab JSON nahi hai ({e}): {line}"))?;
    if let Some(err) = parsed.get("error") {
        return Err(format!("core JSON-RPC error: {err}"));
    }
    Ok(line)
}

fn call_core_tool(tool: &str, arguments: serde_json::Value) -> Result<String, String> {
    call_core_rpc(
        "tools/call",
        serde_json::json!({ "name": tool, "arguments": arguments }),
    )
}

async fn core_tool_async(
    tool: &'static str,
    arguments: serde_json::Value,
) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || call_core_tool(tool, arguments))
        .await
        .map_err(|e| format!("core task join fail: {e}"))?
}

/// Task chalao. Mapping: MCP tool "sarix_do" {task, dry_run}.
/// JS naam camelCase (dryRun) — Tauri khud map karta hai.
#[tauri::command]
async fn sarix_do(task: String, dry_run: Option<bool>) -> Result<String, String> {
    let task = task.trim().to_string();
    if task.is_empty() {
        return Err("task khaali hai".to_string());
    }
    if task.chars().count() > MAX_TASK_CHARS {
        return Err(format!("task {MAX_TASK_CHARS} characters se lamba hai"));
    }
    core_tool_async(
        "sarix_do",
        serde_json::json!({ "task": task, "dry_run": dry_run.unwrap_or(false) }),
    )
    .await
}

/// Policy faisla (chalata kuch nahi): MCP "sarix_policy_check".
#[tauri::command]
async fn sarix_policy_check(
    kind: String,
    params: Option<serde_json::Value>,
    description: Option<String>,
) -> Result<String, String> {
    let kind = kind.trim().to_string();
    if kind.is_empty() {
        return Err("kind khaali hai".to_string());
    }
    core_tool_async(
        "sarix_policy_check",
        serde_json::json!({
            "kind": kind,
            "params": params.unwrap_or_else(|| serde_json::json!({})),
            "description": description.unwrap_or_default(),
        }),
    )
    .await
}

/// Core zinda hai ya nahi: MCP "ping".
#[tauri::command]
async fn core_health() -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(|| call_core_rpc("ping", serde_json::json!({})))
        .await
        .map_err(|e| format!("core task join fail: {e}"))?
}

fn trip_kill_file(reason: &str) -> Result<PathBuf, String> {
    let path = killswitch_path();
    if let Some(parent) = path.parent() {
        if !parent.as_os_str().is_empty() {
            std::fs::create_dir_all(parent)
                .map_err(|e| format!("kill switch folder banana fail: {e}"))?;
        }
    }
    // Python KillSwitch.trip() wala hi aakar; file ka HONA hi signal
    // hai. Timestamp yahan nahi (std me bina crate format nahi banta).
    let payload = serde_json::json!({
        "tripped": true, "source": "tauri-shell", "reason": reason,
    });
    std::fs::write(&path, format!("{payload}\n"))
        .map_err(|e| format!("kill switch file likhna fail ({}): {e}", path.display()))?;
    Ok(path)
}

/// Kill switch trip — ab asli hai, stub nahi. File Rust se banti hai
/// taaki Python atka ho tab bhi stop lage.
#[tauri::command]
fn sarix_stop(app: tauri::AppHandle, reason: Option<String>) -> Result<String, String> {
    let reason = reason.unwrap_or_else(|| "desktop shell se stop".to_string());
    let path = trip_kill_file(&reason)?;
    let payload = serde_json::json!({ "tripped": true, "reason": reason }).to_string();
    for label in ["main", "ghost"] {
        if let Some(window) = app.get_webview_window(label) {
            let _ = window.emit("sarix:kill", payload.clone());
        }
    }
    Ok(serde_json::json!({
        "ok": true, "stopped": true, "tripped": true,
        "path": path.display().to_string(),
    })
    .to_string())
}

/// Wave 2 wala naam, purane UI ke liye. Wahi asli trip hai.
#[tauri::command]
fn kill_switch_trip(app: tauri::AppHandle) -> Result<String, String> {
    sarix_stop(app, None)
}

#[tauri::command]
fn sarix_kill_status() -> Result<String, String> {
    let path = killswitch_path();
    Ok(serde_json::json!({
        "tripped": path.exists(), "path": path.display().to_string(),
    })
    .to_string())
}

#[tauri::command]
fn ghost_show(app: tauri::AppHandle) -> Result<String, String> {
    let ghost = app
        .get_webview_window("ghost")
        .ok_or_else(|| "ghost window nahi mili".to_string())?;
    ghost.show().map_err(|e| format!("ghost show fail: {e}"))?;
    Ok("{\"ok\":true,\"visible\":true}".to_string())
}

#[tauri::command]
fn ghost_hide(app: tauri::AppHandle) -> Result<String, String> {
    let ghost = app
        .get_webview_window("ghost")
        .ok_or_else(|| "ghost window nahi mili".to_string())?;
    ghost.hide().map_err(|e| format!("ghost hide fail: {e}"))?;
    Ok("{\"ok\":true,\"visible\":false}".to_string())
}

/// Ghost cursor ko (x, y) CSS-pixel par le jao + label. Page
/// "sarix:ghost" event sunti hai; window show bhi ho jati hai.
#[tauri::command]
fn ghost_move(
    app: tauri::AppHandle,
    x: f64,
    y: f64,
    label: Option<String>,
) -> Result<String, String> {
    if !x.is_finite() || !y.is_finite() {
        return Err("ghost coordinates finite hone chahiye".to_string());
    }
    let ghost = app
        .get_webview_window("ghost")
        .ok_or_else(|| "ghost window nahi mili".to_string())?;
    let _ = ghost.show();
    let payload = serde_json::json!({
        "x": x, "y": y, "label": label.unwrap_or_default(), "visible": true,
    })
    .to_string();
    ghost
        .emit("sarix:ghost", payload)
        .map_err(|e| format!("ghost event bhejna fail: {e}"))?;
    Ok("{\"ok\":true}".to_string())
}

/// Approval stub. Core me approval channel abhi bana hi nahi hai
/// (policy sirf needs_approval kehta hai), isliye shell faisla aage
/// bhej hi nahi sakta. Err dena hi sach hai — Ok dena jhooth hota.
#[tauri::command]
fn approval_decide(approved: bool) -> Result<String, String> {
    let _ = approved;
    Err("stub: approval shell se wired nahi hai — core me approval channel abhi nahi bana".to_string())
}

fn main() {
    tauri::Builder::default()
        .setup(|app| {
            // Ghost click-through: asli screen ke kaam me rukawat na
            // bane. Shuru me hidden; ghost_show/ghost_move dikhate hain.
            if let Some(ghost) = app.get_webview_window("ghost") {
                let _ = ghost.set_ignore_cursor_events(true);
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            sarix_do,
            sarix_policy_check,
            core_health,
            sarix_stop,
            kill_switch_trip,
            sarix_kill_status,
            ghost_show,
            ghost_hide,
            ghost_move,
            approval_decide
        ])
        .run(tauri::generate_context!())
        .expect("Sarix desktop shell chalne me fail hua");
}
