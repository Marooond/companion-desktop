//! Starts the Python core (`python -m companion core`), relays its JSON-line events to the
//! overlay, and restarts it if it stops unexpectedly. Closing its stdin tells it to exit.

use std::collections::VecDeque;
use std::fs::{self, OpenOptions};
use std::io::{BufRead, BufReader, Write};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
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
    failure: Mutex<Option<String>>, // why it gave up, for windows that load after it did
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

/// The project folder named in install.json (written beside the app by `companion install`).
fn installed_project(text: &str) -> Option<PathBuf> {
    let v: Value = serde_json::from_str(text.trim_start_matches('\u{feff}')).ok()?;
    v["project"].as_str().filter(|p| !p.is_empty()).map(PathBuf::from)
}

/// The project folder (for the Python environment): COMPANION_PROJECT, else where it was installed
/// from, else where it was built (`npm run dev`).
fn project_dir() -> PathBuf {
    if let Ok(dir) = std::env::var("COMPANION_PROJECT") {
        return PathBuf::from(dir);
    }
    let beside = std::env::current_exe().ok().and_then(|e| e.parent().map(|d| d.join("install.json")));
    if let Some(dir) = beside.and_then(|f| fs::read_to_string(f).ok()).and_then(|t| installed_project(&t)) {
        return dir;
    }
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("..")
}

fn python_exe() -> Result<PathBuf, String> {
    if let Ok(p) = std::env::var("COMPANION_PYTHON") {
        return Ok(PathBuf::from(p));
    }
    let project = project_dir();
    let venv = project.join(".venv").join("Scripts").join("python.exe");
    if venv.exists() {
        Ok(venv)
    } else {
        Err(missing_project(&project))
    }
}

fn missing_project(project: &Path) -> String {
    if project.join("pyproject.toml").exists() {
        format!("I can't find my Python environment. Run `uv sync` in {} and start me again.", project.display())
    } else {
        format!(
            "My project folder isn't at {} any more. If you moved it, run `uv run companion install` in its new place, then start me again.",
            project.display()
        )
    }
}

impl Core {
    pub fn new() -> Arc<Self> {
        Arc::new(Core { stdin: Mutex::new(None), child: Mutex::new(None), quitting: AtomicBool::new(false),
            failure: Mutex::new(None) })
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
                self.give_up(&app, "My background process keeps stopping. Restart me from the tray, and if it happens again, check logs\\core.log in my app-data folder.".into());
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
                                if v["ev"] == "card_open" {
                                    crate::card_opened(&app);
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
                    self.give_up(&app, text);
                    return;
                }
            }
        }
    }

    fn give_up(&self, app: &AppHandle, text: String) {
        *self.failure.lock().unwrap() = Some(text.clone());
        let _ = app.emit("core", json!({"ev": "core_failed", "text": text}));
    }

    /// Why the core gave up, if it has.
    pub fn failure(&self) -> Option<String> {
        self.failure.lock().unwrap().clone()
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
            .env("PYTHONPATH", project_dir().join("core").join("src")) // the environment may remember an old folder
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
        let stdin = guard.as_mut().ok_or_else(|| {
            self.failure().unwrap_or_else(|| "The assistant is restarting. Try again in a moment.".into())
        })?;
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_the_project_folder_from_install_json() {
        assert_eq!(installed_project(r#"{"project": "C:\\a b\\Companion"}"#), Some(PathBuf::from(r"C:\a b\Companion")));
        assert_eq!(installed_project("{}"), None);
        assert_eq!(installed_project(r#"{"project": ""}"#), None);
        assert_eq!(installed_project("not json"), None);
    }

    #[test]
    fn a_moved_folder_says_so() {
        let text = missing_project(Path::new(r"C:\nowhere\Companion"));
        assert!(text.contains(r"C:\nowhere\Companion") && text.contains("companion install"));
    }
}
