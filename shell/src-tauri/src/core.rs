//! Starts the Python core (`python -m companion core`), relays its JSON-line events to the
//! overlay, and restarts it if it stops unexpectedly. Closing its stdin tells it to exit.

use std::collections::VecDeque;
use std::fs::{self, OpenOptions};
use std::io::{BufRead, BufReader, Write};
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use tauri::{AppHandle, Emitter, EventTarget};

const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const MAX_RESTARTS: usize = 3; // within RESTART_WINDOW, then give up and say so
const RESTART_WINDOW: Duration = Duration::from_secs(60);

pub struct Core {
    stdin: Mutex<Option<ChildStdin>>,
    child: Mutex<Option<Child>>,
    quitting: AtomicBool,
}

/// %APPDATA%\Companion, or COMPANION_HOME (must match the core's settings/paths.py).
pub fn app_data_dir() -> PathBuf {
    if let Ok(home) = std::env::var("COMPANION_HOME") {
        if !home.is_empty() {
            return PathBuf::from(home);
        }
    }
    let base = std::env::var("APPDATA").map(PathBuf::from).unwrap_or_else(|_| PathBuf::from("."));
    base.join("Companion")
}

/// The project folder (for the Python environment). Baked in at build time for now; the
/// installer phase will ship the core next to the app instead.
fn project_dir() -> PathBuf {
    if let Ok(dir) = std::env::var("COMPANION_PROJECT") {
        return PathBuf::from(dir);
    }
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("..")
}

fn python_exe() -> Result<PathBuf, String> {
    if let Ok(p) = std::env::var("COMPANION_PYTHON") {
        return Ok(PathBuf::from(p));
    }
    let venv = project_dir().join(".venv").join("Scripts").join("python.exe");
    if venv.exists() {
        Ok(venv)
    } else {
        Err(format!(
            "I can't find my Python environment. Run `uv sync` in {} and start me again.",
            project_dir().display()
        ))
    }
}

impl Core {
    pub fn new() -> Arc<Self> {
        Arc::new(Core { stdin: Mutex::new(None), child: Mutex::new(None), quitting: AtomicBool::new(false) })
    }

    pub fn start(self: &Arc<Self>, app: AppHandle) {
        let logs = app_data_dir().join("logs");
        let _ = fs::create_dir_all(&logs);
        let log = logs.join("core.log");
        let _ = fs::rename(&log, logs.join("core.prev.log")); // keep the last session for diagnosis
        let me = Arc::clone(self);
        thread::Builder::new()
            .name("core-supervisor".into())
            .spawn(move || me.supervise(app, log))
            .expect("spawn supervisor");
    }

    fn supervise(self: Arc<Self>, app: AppHandle, log: PathBuf) {
        let mut starts: VecDeque<Instant> = VecDeque::new();
        loop {
            if self.quitting.load(Ordering::SeqCst) {
                return;
            }
            let now = Instant::now();
            while starts.front().is_some_and(|t| now.duration_since(*t) > RESTART_WINDOW) {
                starts.pop_front();
            }
            if starts.len() >= MAX_RESTARTS {
                let _ = app.emit("core", json!({"ev": "core_failed",
                    "text": "My background process keeps stopping. Restart me from the tray, and if it happens again, check logs\\core.log in my app-data folder."}));
                return;
            }
            starts.push_back(now);
            match self.spawn(&log) {
                Ok(stdout) => {
                    let _ = self.send(&json!({"cmd": "hello", "pid": std::process::id()}));
                    for line in BufReader::new(stdout).lines() {
                        let Ok(line) = line else { break };
                        match serde_json::from_str::<Value>(&line) {
                            Ok(v) => {
                                if v["ev"] == "ready" && v["setup_needed"] == true {
                                    crate::first_run(&app);
                                }
                                if v["ev"] == "review_open" {
                                    crate::review_opened(&app);
                                }
                                if v["ev"] == "research_open" {
                                    crate::research_opened(&app);
                                }
                                // addressed to one window (Settings' replies, the vault): only that window hears it
                                match v.get("to").and_then(|t| t.as_str()) {
                                    Some(label) => {
                                        let _ = app.emit_to(EventTarget::webview_window(label), "core", &v);
                                    }
                                    None => {
                                        let _ = app.emit("core", v);
                                    }
                                }
                            }
                            Err(_) => eprintln!("core sent a non-JSON line: {line}"),
                        }
                    }
                    // stdout closed: the core exited
                    let status = self.child.lock().unwrap().as_mut().and_then(|c| c.wait().ok());
                    *self.stdin.lock().unwrap() = None;
                    if self.quitting.load(Ordering::SeqCst) {
                        return;
                    }
                    let _ = app.emit("core", json!({"ev": "core_down",
                        "text": format!("My background process stopped ({}). Restarting…",
                            status.map(|s| s.to_string()).unwrap_or_else(|| "unknown".into()))}));
                    thread::sleep(Duration::from_millis(800));
                }
                Err(text) => {
                    let _ = app.emit("core", json!({"ev": "core_failed", "text": text}));
                    return;
                }
            }
        }
    }

    fn spawn(&self, log: &PathBuf) -> Result<std::process::ChildStdout, String> {
        let python = python_exe()?;
        let err = OpenOptions::new()
            .create(true)
            .append(true)
            .open(log)
            .map(Stdio::from)
            .unwrap_or_else(|_| Stdio::null());
        let mut child = Command::new(&python)
            .args(["-m", "companion", "core"])
            .current_dir(project_dir())
            .env("PYTHONIOENCODING", "utf-8")
            .env("PYTHONUTF8", "1")
            .env("PYTHONUNBUFFERED", "1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(err)
            .creation_flags(CREATE_NO_WINDOW)
            .spawn()
            .map_err(|e| format!("I couldn't start my background process ({e})."))?;
        let stdout = child.stdout.take().ok_or("no stdout")?;
        *self.stdin.lock().unwrap() = child.stdin.take();
        *self.child.lock().unwrap() = Some(child);
        Ok(stdout)
    }

    pub fn send(&self, msg: &Value) -> Result<(), String> {
        let mut guard = self.stdin.lock().unwrap();
        let stdin = guard.as_mut().ok_or("The assistant is restarting. Try again in a moment.")?;
        let line = serde_json::to_string(msg).map_err(|e| e.to_string())?;
        stdin
            .write_all(line.as_bytes())
            .and_then(|_| stdin.write_all(b"\n"))
            .and_then(|_| stdin.flush())
            .map_err(|_| "The assistant is restarting. Try again in a moment.".to_string())
    }

    /// Ask the core to exit (stdin EOF), then make sure it has.
    pub fn shutdown(&self) {
        self.quitting.store(true, Ordering::SeqCst);
        let _ = self.send(&json!({"cmd": "quit"}));
        *self.stdin.lock().unwrap() = None;
        if let Some(child) = self.child.lock().unwrap().as_mut() {
            let deadline = Instant::now() + Duration::from_secs(3);
            while Instant::now() < deadline {
                if let Ok(Some(_)) = child.try_wait() {
                    return;
                }
                thread::sleep(Duration::from_millis(50));
            }
            let _ = child.kill();
        }
    }
}
