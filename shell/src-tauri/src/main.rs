// The overlay shell: a small always-on-top orb (SPEC Parts F and H) that shows what the
// assistant is doing. All the thinking happens in the Python core, which this process starts.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod core;
mod overlay;

use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use overlay::{Anchor, Corner, HitShape, Rect};
use serde_json::{json, Value};
use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem};
use tauri_plugin_autostart::ManagerExt;
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager, PhysicalPosition, PhysicalSize, RunEvent, State, WebviewWindow, WindowEvent};

const MARGIN_CSS: f64 = 20.0; // gap between the orb and the screen edge

struct Layout {
    win: Rect,
    corner: Corner,
    slot_px: i32,
}

struct Shell {
    core: Arc<core::Core>,
    layout: Mutex<Option<Layout>>,
    prev_foreground: Mutex<isize>,
    hidden_by_user: AtomicBool,
    hidden_for_fullscreen: AtomicBool,
    move_generation: AtomicU64,
}

fn orb_window(app: &AppHandle) -> Option<WebviewWindow> {
    app.get_webview_window("orb")
}

fn shell_event(app: &AppHandle, v: Value) {
    let _ = app.emit("shell", v);
}

fn refresh_visibility(app: &AppHandle) {
    let (Some(w), shell) = (orb_window(app), app.state::<Shell>()) else { return };
    let hide = shell.hidden_by_user.load(Ordering::SeqCst) || shell.hidden_for_fullscreen.load(Ordering::SeqCst);
    let _ = if hide { w.hide() } else { w.show() };
    shell_event(app, json!({"ev": "visible", "visible": !hide}));
}

// ---------------------------------------------------------------------------- commands

#[tauri::command]
fn core_send(msg: Value, shell: State<Shell>) -> Result<(), String> {
    shell.core.send(&msg)
}

/// Put the window in place. `position` is a corner name or "free" (then `free` is the orb
/// centre in physical pixels). Sizes are CSS pixels. Returns the corner the orb sits in.
#[tauri::command]
fn place(window: WebviewWindow, shell: State<Shell>, position: String, free: Option<(i32, i32)>,
         slot: f64, width: f64, height: f64) -> Result<Corner, String> {
    let monitors = window.available_monitors().map_err(|e| e.to_string())?;
    let primary = window.primary_monitor().map_err(|e| e.to_string())?.or_else(|| monitors.first().cloned());
    let primary = primary.ok_or("no monitor")?;
    let to_rect = |m: &tauri::Monitor| {
        let wa = m.work_area();
        Rect { x: wa.position.x, y: wa.position.y, w: wa.size.width as i32, h: wa.size.height as i32 }
    };
    let (monitor, anchor) = match (position.as_str(), free) {
        ("free", Some((x, y))) => {
            let m = monitors.iter().find(|m| to_rect(m).contains(x, y)).unwrap_or(&primary);
            (m.clone(), Anchor::Free(x, y))
        }
        (name, _) => (primary.clone(), Anchor::Corner(Corner::parse(name).unwrap_or(Corner::BottomRight))),
    };
    let scale = monitor.scale_factor();
    let px = |css: f64| (css * scale).round() as i32;
    let slot_px = px(slot);
    let (win, corner) = overlay::place(to_rect(&monitor), px(width), px(height), slot_px, px(MARGIN_CSS), anchor);
    *shell.layout.lock().unwrap() = Some(Layout { win, corner, slot_px });
    window.set_position(PhysicalPosition::new(win.x, win.y)).map_err(|e| e.to_string())?;
    window.set_size(PhysicalSize::new(win.w as u32, win.h as u32)).map_err(|e| e.to_string())?;
    // moving between monitors with different scaling can resize us: put it right again
    window.set_position(PhysicalPosition::new(win.x, win.y)).map_err(|e| e.to_string())?;
    refresh_visibility(window.app_handle());
    Ok(corner)
}

/// Only these areas take clicks; the rest of the window lets clicks through to the app below.
#[tauri::command]
fn set_hit_region(window: WebviewWindow, shapes: Vec<HitShape>) -> Result<(), String> {
    let hwnd = window.hwnd().map_err(|e| e.to_string())?;
    overlay::win::set_hit_region(hwnd, &shapes, window.scale_factor().map_err(|e| e.to_string())?);
    Ok(())
}

// ---------------------------------------------------------------------------- the typing popup

const LAUNCHER_W: f64 = 680.0; // CSS px: orb on top, the bar, and room for results underneath
const LAUNCHER_H: f64 = 506.0;

fn show_launcher(app: &AppHandle) -> Result<(), String> {
    let w = app.get_webview_window("launcher").ok_or("no launcher window")?;
    let shell = app.state::<Shell>();
    let me = w.hwnd().map_err(|e| e.to_string())?.0 as isize;
    let orb = orb_window(app).and_then(|o| o.hwnd().ok()).map(|h| h.0 as isize);
    let fg = overlay::win::foreground();
    if fg != me && Some(fg) != orb {
        *shell.prev_foreground.lock().unwrap() = fg; // where to give the keyboard back afterwards
    }
    // centred on the monitor you're working on, a fifth of the way down
    let monitors = w.available_monitors().map_err(|e| e.to_string())?;
    let cursor = app.cursor_position().ok();
    let monitor = cursor
        .and_then(|c| monitors.iter().find(|m| {
            let (p, s) = (m.work_area().position, m.work_area().size);
            c.x >= p.x as f64 && c.x < (p.x + s.width as i32) as f64 && c.y >= p.y as f64 && c.y < (p.y + s.height as i32) as f64
        }).cloned())
        .or_else(|| w.primary_monitor().ok().flatten())
        .ok_or("no monitor")?;
    let (wa, scale) = (monitor.work_area(), monitor.scale_factor());
    let (pw, ph) = ((LAUNCHER_W * scale).round() as i32, (LAUNCHER_H * scale).round() as i32);
    let x = wa.position.x + (wa.size.width as i32 - pw) / 2;
    let y = wa.position.y + wa.size.height as i32 / 5;
    w.set_position(PhysicalPosition::new(x, y)).map_err(|e| e.to_string())?;
    w.set_size(PhysicalSize::new(pw as u32, ph as u32)).map_err(|e| e.to_string())?;
    w.set_position(PhysicalPosition::new(x, y)).map_err(|e| e.to_string())?;
    w.show().map_err(|e| e.to_string())?;
    if let Ok(h) = w.hwnd() { overlay::win::strip_caption(h); }
    overlay::win::focus(me);
    let _ = w.set_focus();
    shell_event(app, json!({"ev": "launcher", "open": true}));
    Ok(())
}

fn hide_launcher(app: &AppHandle, restore: bool) {
    if let Some(w) = app.get_webview_window("launcher") {
        if w.is_visible().unwrap_or(false) {
            let _ = w.hide();
            if restore {
                overlay::win::focus(*app.state::<Shell>().prev_foreground.lock().unwrap());
            }
            shell_event(app, json!({"ev": "launcher", "open": false}));
        }
    }
}

#[tauri::command]
fn launcher_show(app: AppHandle) -> Result<(), String> {
    show_launcher(&app)
}

#[tauri::command]
fn launcher_hide(app: AppHandle, restore: bool) {
    hide_launcher(&app, restore);
}

/// The typing shortcut opens the popup, and closes it again if it's already open and in front.
#[tauri::command]
fn launcher_toggle(app: AppHandle) -> Result<(), String> {
    let w = app.get_webview_window("launcher").ok_or("no launcher window")?;
    if w.is_visible().unwrap_or(false) && w.is_focused().unwrap_or(false) {
        hide_launcher(&app, true);
        Ok(())
    } else {
        show_launcher(&app)
    }
}

#[tauri::command]
fn set_hidden(app: AppHandle, shell: State<Shell>, hidden: bool) {
    shell.hidden_by_user.store(hidden, Ordering::SeqCst);
    update_tray_label(&app, hidden);
    refresh_visibility(&app);
}

#[tauri::command]
fn quit(app: AppHandle) {
    shutdown(&app);
    app.exit(0);
}

fn shutdown(app: &AppHandle) {
    app.state::<Shell>().core.shutdown();
}

// ---------------------------------------------------------------------------- tray

fn update_tray_label(app: &AppHandle, hidden: bool) {
    if let Some(item) = app.try_state::<MenuItem<tauri::Wry>>() {
        let _ = item.set_text(if hidden { "Show orb" } else { "Hide orb" });
    }
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let talk = MenuItem::with_id(app, "talk", "Talk", true, None::<&str>)?;
    let type_ = MenuItem::with_id(app, "type", "Type a command…", true, None::<&str>)?;
    let toggle = MenuItem::with_id(app, "toggle", "Hide orb", true, None::<&str>)?;
    // off until you tick it: starting with Windows is your call
    let on_boot = app.autolaunch().is_enabled().unwrap_or(false);
    let autostart = CheckMenuItem::with_id(app, "autostart", "Start with Windows", true, on_boot, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit Companion", true, None::<&str>)?;
    let sep = PredefinedMenuItem::separator(app)?;
    let sep2 = PredefinedMenuItem::separator(app)?;
    let menu = Menu::with_items(app, &[&talk, &type_, &toggle, &sep, &autostart, &sep2, &quit])?;
    app.manage(toggle);
    app.manage(autostart);
    let mut tray = TrayIconBuilder::with_id("main")
        .tooltip("Companion")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "talk" => shell_event(app, json!({"ev": "menu", "id": "talk"})),
            "type" => {
                let _ = show_launcher(app);
            }
            "toggle" => {
                let shell = app.state::<Shell>();
                let hidden = !shell.hidden_by_user.load(Ordering::SeqCst);
                shell.hidden_by_user.store(hidden, Ordering::SeqCst);
                update_tray_label(app, hidden);
                refresh_visibility(app);
            }
            "autostart" => {
                let launcher = app.autolaunch();
                let want = !launcher.is_enabled().unwrap_or(false);
                let result = if want { launcher.enable() } else { launcher.disable() };
                if let Err(e) = result {
                    shell_event(app, json!({"ev": "notice", "text": format!("Couldn't change Start with Windows: {e}")}));
                }
                if let Some(item) = app.try_state::<CheckMenuItem<tauri::Wry>>() {
                    let _ = item.set_checked(launcher.is_enabled().unwrap_or(false));
                }
            }
            "quit" => {
                shutdown(app);
                app.exit(0);
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = event {
                let _ = show_launcher(tray.app_handle());
            }
        });
    if let Some(icon) = app.default_window_icon() {
        tray = tray.icon(icon.clone());
    }
    tray.build(app)?;
    Ok(())
}

// ---------------------------------------------------------------------------- watchers

/// Every 1.5 s: hide while a full-screen app runs, and re-place after display changes.
fn watch_screen(app: AppHandle) {
    thread::spawn(move || {
        let mut last_work = overlay::win::primary_work_area();
        loop {
            thread::sleep(Duration::from_millis(1500));
            let shell = app.state::<Shell>();
            let fs = overlay::win::fullscreen_app_running();
            if fs != shell.hidden_for_fullscreen.load(Ordering::SeqCst) {
                shell.hidden_for_fullscreen.store(fs, Ordering::SeqCst);
                refresh_visibility(&app);
            }
            let work = overlay::win::primary_work_area();
            if work != last_work {
                last_work = work;
                shell_event(&app, json!({"ev": "displays_changed"}));
            }
        }
    });
}

/// The user dragged the orb: once it settles, tell the page where the orb centre ended up.
fn on_moved(app: &AppHandle, pos: PhysicalPosition<i32>) {
    let shell = app.state::<Shell>();
    let (centre, ours) = {
        let layout = shell.layout.lock().unwrap();
        let Some(l) = layout.as_ref() else { return };
        let ours = pos.x == l.win.x && pos.y == l.win.y;
        let moved = Rect { x: pos.x, y: pos.y, ..l.win };
        (overlay::orb_centre(moved, l.slot_px, l.corner), ours)
    };
    if ours {
        return; // our own placement, not a drag
    }
    let generation = shell.move_generation.fetch_add(1, Ordering::SeqCst) + 1;
    let app = app.clone();
    thread::spawn(move || {
        thread::sleep(Duration::from_millis(350));
        if app.state::<Shell>().move_generation.load(Ordering::SeqCst) == generation {
            shell_event(&app, json!({"ev": "dragged", "x": centre.0, "y": centre.1}));
        }
    });
}

// ---------------------------------------------------------------------------- main

/// If an earlier run crashed or was killed, its WebView2 processes can linger for a minute or two,
/// holding our webview data folder, and the new run can't create its window. Clear out only those:
/// webview processes using our own data folder whose parent process is gone (and their children).
fn clear_orphaned_webviews(identifier: &str) {
    use sysinfo::{ProcessRefreshKind, ProcessesToUpdate, System, UpdateKind};
    let mut sys = System::new();
    sys.refresh_processes_specifics(ProcessesToUpdate::All, true,
        ProcessRefreshKind::nothing().with_cmd(UpdateKind::Always));
    let ours = |p: &sysinfo::Process| {
        p.name().to_string_lossy().eq_ignore_ascii_case("msedgewebview2.exe")
            && p.cmd().iter().any(|a| a.to_string_lossy().contains(identifier))
    };
    let orphans: Vec<_> = sys.processes().values()
        .filter(|p| ours(p) && p.parent().map_or(true, |pp| sys.process(pp).is_none()))
        .map(|p| p.pid())
        .collect();
    if orphans.is_empty() {
        return;
    }
    for p in sys.processes().values() {
        let root = orphans.contains(&p.pid()) || p.parent().is_some_and(|pp| orphans.contains(&pp));
        if root && ours(p) {
            p.kill();
        }
    }
    thread::sleep(Duration::from_millis(400)); // let Windows release the folder
}

/// Is another copy of the app running? (The overlay's own exe, by the same name and identifier.)
fn other_instance_running(_identifier: &str) -> bool {
    use sysinfo::{ProcessRefreshKind, ProcessesToUpdate, System};
    let me = std::process::id();
    let Ok(exe) = std::env::current_exe() else { return true };
    let name = exe.file_name().map(|n| n.to_string_lossy().to_lowercase()).unwrap_or_default();
    let mut sys = System::new();
    sys.refresh_processes_specifics(ProcessesToUpdate::All, true, ProcessRefreshKind::nothing());
    sys.processes().values().any(|p| {
        p.pid().as_u32() != me
            && (p.name().to_string_lossy().to_lowercase() == name
                || p.name().to_string_lossy().eq_ignore_ascii_case("Companion.exe")
                || p.name().to_string_lossy().eq_ignore_ascii_case("companion-shell.exe"))
    })
}

fn main() {
    let core = core::Core::new();
    let context = tauri::generate_context!();
    // only when no other copy of us is running (the single-instance check below handles that case)
    if !other_instance_running(&context.config().identifier) {
        clear_orphaned_webviews(&context.config().identifier);
    }
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            // started again while running: show the orb and open the typing box
            let shell = app.state::<Shell>();
            shell.hidden_by_user.store(false, Ordering::SeqCst);
            refresh_visibility(app);
            let _ = show_launcher(app);
        }))
        .plugin(tauri_plugin_autostart::init(tauri_plugin_autostart::MacosLauncher::LaunchAgent, None))
        .manage(Shell {
            core: Arc::clone(&core),
            layout: Mutex::new(None),
            prev_foreground: Mutex::new(0),
            hidden_by_user: AtomicBool::new(false),
            hidden_for_fullscreen: AtomicBool::new(false),
            move_generation: AtomicU64::new(0),
        })
        .invoke_handler(tauri::generate_handler![core_send, place, set_hit_region, launcher_show, launcher_hide,
                                                 launcher_toggle, set_hidden, quit])
        .setup(move |app| {
            let handle = app.handle().clone();
            if let Some(w) = orb_window(&handle) {
                let h = handle.clone();
                w.on_window_event(move |event| {
                    if let WindowEvent::Moved(pos) = event {
                        on_moved(&h, *pos);
                    }
                });
            }
            build_tray(&handle)?;
            core.start(handle.clone());
            watch_screen(handle);
            Ok(())
        })
        .build(context)
        .expect("error while building the overlay");

    app.run(|app, event| {
        if let RunEvent::ExitRequested { .. } | RunEvent::Exit = event {
            shutdown(app);
        }
    });
}
