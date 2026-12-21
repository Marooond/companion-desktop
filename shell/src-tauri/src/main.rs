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
use tauri::window::Color;
use tauri::{AppHandle, Emitter, Manager, PhysicalPosition, PhysicalSize, RunEvent, State, WebviewUrl, WebviewWindow,
            WebviewWindowBuilder, WindowEvent};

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
    wizard_opened: AtomicBool,
    follow_cursor: AtomicBool,
}

fn orb_window(app: &AppHandle) -> Option<WebviewWindow> {
    app.get_webview_window("orb")
}

/// Keep Windows from painting a title bar behind a borderless window's transparent pixels (it shows
/// as a white arc through the orb's round click area). tao puts the caption style back on show,
/// so this runs after every show, region change, focus change and resize; it does nothing when the
/// style is already bare.
fn bare(w: &WebviewWindow) {
    if let Ok(h) = w.hwnd() {
        overlay::win::strip_caption(h);
    }
}

fn shell_event(app: &AppHandle, v: Value) {
    let _ = app.emit("shell", v);
}

fn refresh_visibility(app: &AppHandle) {
    let (Some(w), shell) = (orb_window(app), app.state::<Shell>()) else { return };
    let hide = shell.hidden_by_user.load(Ordering::SeqCst) || shell.hidden_for_fullscreen.load(Ordering::SeqCst);
    let _ = if hide { w.hide() } else { w.show() };
    if !hide {
        bare(&w);
    } else if let Some(card) = app.get_webview_window("card") {
        hide_card(&card);                 // the card goes with the orb; it isn't brought back
    }
    shell_event(app, json!({"ev": "visible", "visible": !hide}));
}

// ---------------------------------------------------------------------------- commands

/// Every message says which window sent it. The page can't choose this: it's the window's own
/// label, set here. The core trusts only "settings" with Settings' requests (locked settings).
#[tauri::command]
fn core_send(window: WebviewWindow, mut msg: Value, shell: State<Shell>) -> Result<(), String> {
    let Some(obj) = msg.as_object_mut() else { return Err("expected an object".into()) };
    obj.insert("from".into(), Value::String(window.label().to_string()));
    if obj.get("cmd").and_then(|c| c.as_str()) == Some("sync") {
        if let Some(text) = shell.core.failure() {
            // it failed before this page was listening: say so now, rather than show a dead orb
            let _ = window.emit("core", json!({"ev": "core_failed", "text": text}));
        }
    }
    shell.core.send(&msg)
}

/// Put the window in place. `position` is a corner name or "free" (then `free` is the orb
/// centre in physical pixels). Sizes are CSS pixels. Returns the corner the orb sits in.
#[tauri::command]
#[allow(clippy::too_many_arguments)]
fn place(window: WebviewWindow, shell: State<Shell>, position: String, free: Option<(i32, i32)>,
         slot: f64, width: f64, height: f64, follow: Option<bool>) -> Result<Corner, String> {
    let follow = follow.unwrap_or(false) && position != "free";
    shell.follow_cursor.store(follow, Ordering::SeqCst);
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
        (name, _) => {
            // in a corner of the main screen, or of whichever screen the cursor is on
            let m = if follow { cursor_monitor(window.app_handle(), &monitors).unwrap_or(primary.clone()) }
                    else { primary.clone() };
            (m, Anchor::Corner(Corner::parse(name).unwrap_or(Corner::BottomRight)))
        }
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
    overlay::win::strip_caption(hwnd);
    overlay::win::set_hit_region(hwnd, &shapes, window.scale_factor().map_err(|e| e.to_string())?);
    Ok(())
}

fn cursor_monitor(app: &AppHandle, monitors: &[tauri::Monitor]) -> Option<tauri::Monitor> {
    let c = app.cursor_position().ok()?;
    monitors.iter().find(|m| {
        let (p, s) = (m.position(), m.size());
        c.x >= p.x as f64 && c.x < (p.x + s.width as i32) as f64 && c.y >= p.y as f64 && c.y < (p.y + s.height as i32) as f64
    }).cloned()
}

// ---------------------------------------------------------------------------- settings window

const SETTINGS_W: f64 = 1040.0;
const SETTINGS_H: f64 = 720.0;

/// Open Settings (or bring it forward). `wizard` opens it as the first-run setup.
fn open_settings(app: &AppHandle, wizard: bool) -> Result<(), String> {
    if let Some(w) = app.get_webview_window("settings") {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
        return Ok(());
    }
    let url = if wizard { "settings.html?wizard=1" } else { "settings.html" };
    let w = WebviewWindowBuilder::new(app, "settings", WebviewUrl::App(url.into()))
        .title("Companion Settings")
        .inner_size(SETTINGS_W, SETTINGS_H)
        .min_inner_size(860.0, 600.0)
        .center()
        .resizable(true)
        .background_color(Color(16, 19, 26, 255)) // no white flash before the page draws
        .focused(true)
        .build()
        .map_err(|e| e.to_string())?;
    let core = Arc::clone(&app.state::<Shell>().core);
    w.on_window_event(move |event| {
        if let WindowEvent::Destroyed = event {
            // let go of the mic meter, previews and anything else Settings had running
            let _ = core.send(&json!({"cmd": "settings_closed", "from": "settings"}));
        }
    });
    let _ = w.set_focus();
    Ok(())
}

// ---------------------------------------------------------------------------- review card window

const REVIEW_W: f64 = 560.0;
const REVIEW_H: f64 = 720.0;

/// The Review & Confirm card (SPEC Part D): on top and focused, because it needs your click. It
/// fetches the card from the core itself; closing it cancels the card.
fn open_review(app: &AppHandle) -> Result<(), String> {
    if let Some(w) = app.get_webview_window("review") {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
        return Ok(());
    }
    let w = WebviewWindowBuilder::new(app, "review", WebviewUrl::App("review.html".into()))
        .title("Review before submitting")
        .inner_size(REVIEW_W, REVIEW_H)
        .min_inner_size(440.0, 480.0)
        .center()
        .resizable(true)
        .maximizable(false)
        .minimizable(false)
        .always_on_top(true)
        .background_color(Color(14, 17, 23, 255))
        .focused(true)
        .build()
        .map_err(|e| e.to_string())?;
    let core = Arc::clone(&app.state::<Shell>().core);
    w.on_window_event(move |event| {
        if let WindowEvent::Destroyed = event {
            let _ = core.send(&json!({"cmd": "review_closed", "from": "review"}));
        }
    });
    let _ = w.set_focus();
    Ok(())
}

/// The core put a card up: open its window (from the reader thread, so on the main thread).
pub(crate) fn review_opened(app: &AppHandle) {
    let h = app.clone();
    let _ = app.run_on_main_thread(move || {
        if let Err(e) = open_review(&h) {
            eprintln!("couldn't open the review card: {e}");
        }
    });
}

// ---------------------------------------------------------------------------- the card window

const CARD_GAP_CSS: f64 = 12.0;

/// The card (SPEC Part D, "The card"): a borderless window beside the orb for answers, products,
/// comparisons and research. It never takes focus: it's shown without activating (a click on it
/// gives it the keyboard). The page asks the core for the card and then for its size (card_fit).
fn open_card(app: &AppHandle) -> Result<(), String> {
    if app.get_webview_window("card").is_some() {
        return Ok(()); // the page heard card_open too and fetches the new card itself
    }
    let w = WebviewWindowBuilder::new(app, "card", WebviewUrl::App("card.html".into()))
        .title("Companion card")
        .inner_size(440.0, 220.0)
        .decorations(false)
        .transparent(true)
        .shadow(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(false)
        .maximizable(false)
        .minimizable(false)
        .focused(false)
        .visible(false)
        .build()
        .map_err(|e| e.to_string())?;
    let me = w.clone();
    w.on_window_event(move |event| {
        if let WindowEvent::Focused(_) | WindowEvent::Resized(_) = event {
            bare(&me);
        }
    });
    Ok(())
}

/// The core put a card up: make sure its window exists (from the reader thread, so on the main thread).
pub(crate) fn card_opened(app: &AppHandle) {
    let h = app.clone();
    let _ = app.run_on_main_thread(move || {
        if let Err(e) = open_card(&h) {
            eprintln!("couldn't open the card: {e}");
        }
    });
}

fn work_rect(m: &tauri::Monitor) -> Rect {
    let wa = m.work_area();
    Rect { x: wa.position.x, y: wa.position.y, w: wa.size.width as i32, h: wa.size.height as i32 }
}

/// The card's page has drawn itself: size it (CSS pixels), put it beside the orb and show it without
/// taking focus. Not while a full-screen app has the orb hidden.
#[tauri::command]
fn card_fit(window: WebviewWindow, shell: State<Shell>, width: f64, height: f64) -> Result<(), String> {
    if window.label() != "card" {
        return Err("only the card".into());
    }
    if shell.hidden_for_fullscreen.load(Ordering::SeqCst) {
        return Ok(());
    }
    let (orb_win, corner) = {
        let layout = shell.layout.lock().unwrap();
        let l = layout.as_ref().ok_or("the orb isn't placed yet")?;
        (l.win, l.corner)
    };
    let monitors = window.available_monitors().map_err(|e| e.to_string())?;
    let (cx, cy) = (orb_win.x + orb_win.w / 2, orb_win.y + orb_win.h / 2);
    let monitor = monitors.iter().find(|m| work_rect(m).contains(cx, cy)).cloned()
        .or(window.primary_monitor().map_err(|e| e.to_string())?)
        .ok_or("no monitor")?;
    let scale = monitor.scale_factor();
    let px = |css: f64| (css * scale).round() as i32;
    let r = overlay::card_place(work_rect(&monitor), orb_win, corner, px(width.clamp(200.0, 900.0)),
                                px(height.clamp(80.0, 900.0)), px(CARD_GAP_CSS));
    window.set_size(PhysicalSize::new(r.w as u32, r.h as u32)).map_err(|e| e.to_string())?;
    window.set_position(PhysicalPosition::new(r.x, r.y)).map_err(|e| e.to_string())?;
    window.set_position(PhysicalPosition::new(r.x, r.y)).map_err(|e| e.to_string())?; // after a DPI change
    if let Ok(h) = window.hwnd() {
        overlay::win::show_no_activate(h);
        overlay::win::strip_caption(h);
    }
    Ok(())
}

#[tauri::command]
fn card_hide(window: WebviewWindow) -> Result<(), String> {
    if window.label() != "card" {
        return Err("only the card".into());
    }
    hide_card(&window);
    Ok(())
}

/// The card was shown without tao (to keep the focus where it is), so it's hidden the same way.
fn hide_card(window: &WebviewWindow) {
    match window.hwnd() {
        Ok(h) => overlay::win::hide(h),
        Err(_) => {
            let _ = window.hide();
        }
    }
}

/// The core says setup hasn't been done: open the wizard, once per run.
pub(crate) fn first_run(app: &AppHandle) {
    if app.state::<Shell>().wizard_opened.swap(true, Ordering::SeqCst) {
        return;
    }
    let h = app.clone();
    let _ = app.run_on_main_thread(move || {
        let _ = open_settings(&h, true);
    });
}

// Commands that build windows are async: building a webview inside a sync command deadlocks on
// Windows (it runs on the main thread, which the new webview needs).
#[tauri::command]
async fn settings_open(app: AppHandle, wizard: Option<bool>) -> Result<(), String> {
    open_settings(&app, wizard.unwrap_or(false))
}

/// Show each screen's number (as the assistant counts them: the main one, then the others from the
/// left) for a few seconds. `main` is the device picked in Settings, e.g. \\.\DISPLAY1.
#[tauri::command]
async fn monitors_identify(app: AppHandle, main: Option<String>) -> Result<usize, String> {
    let w = app.get_webview_window("settings").or_else(|| orb_window(&app)).ok_or("no window")?;
    let mut monitors = w.available_monitors().map_err(|e| e.to_string())?;
    let primary = w.primary_monitor().ok().flatten().map(|pm| *pm.position());
    let picked = main.filter(|d| monitors.iter().any(|m| m.name() == Some(d)));
    monitors.sort_by_key(|m| {
        let is_main = match &picked {
            Some(d) => m.name() == Some(d),
            None => primary == Some(*m.position()),
        };
        (!is_main, m.position().x, m.position().y)
    });
    let mut labels = Vec::new();
    for (i, m) in monitors.iter().enumerate() {
        let label = format!("ident-{}", i + 1);
        if let Some(old) = app.get_webview_window(&label) {
            let _ = old.close();
        }
        let scale = m.scale_factor();
        let side = (240.0 * scale).round() as i32;
        let (p, s) = (m.position(), m.size());
        let url = format!("identify.html?n={}&primary={}", i + 1, primary == Some(*m.position()));
        let win = WebviewWindowBuilder::new(&app, &label, WebviewUrl::App(url.into()))
            .title("Screen number")
            .decorations(false)
            .transparent(true)
            .shadow(false)
            .always_on_top(true)
            .skip_taskbar(true)
            .resizable(false)
            .focused(false)
            .focusable(false)
            .visible(false)
            .build()
            .map_err(|e| e.to_string())?;
        let _ = win.set_size(PhysicalSize::new(side as u32, side as u32));
        let _ = win.set_position(PhysicalPosition::new(p.x + (s.width as i32 - side) / 2, p.y + (s.height as i32 - side) / 2));
        let _ = win.show();
        labels.push(label);
    }
    let h = app.clone();
    thread::spawn(move || {
        thread::sleep(Duration::from_millis(2600));
        let hh = h.clone();
        let _ = h.run_on_main_thread(move || {
            for l in labels {
                if let Some(w) = hh.get_webview_window(&l) {
                    let _ = w.close();
                }
            }
        });
    });
    Ok(monitors.len())
}

#[tauri::command]
fn autostart_get(app: AppHandle) -> bool {
    app.autolaunch().is_enabled().unwrap_or(false)
}

#[tauri::command]
fn autostart_set(app: AppHandle, enabled: bool) -> Result<bool, String> {
    let launcher = app.autolaunch();
    let result = if enabled { launcher.enable() } else { launcher.disable() };
    result.map_err(|e| format!("Couldn't change Start with Windows: {e}"))?;
    let now = launcher.is_enabled().unwrap_or(false);
    if let Some(item) = app.try_state::<CheckMenuItem<tauri::Wry>>() {
        let _ = item.set_checked(now);
    }
    Ok(now)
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
    let settings = MenuItem::with_id(app, "settings", "Settings…", true, None::<&str>)?;
    // off until you tick it: starting with Windows is your call
    let on_boot = app.autolaunch().is_enabled().unwrap_or(false);
    let autostart = CheckMenuItem::with_id(app, "autostart", "Start with Windows", true, on_boot, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Quit Companion", true, None::<&str>)?;
    let sep = PredefinedMenuItem::separator(app)?;
    let sep2 = PredefinedMenuItem::separator(app)?;
    let menu = Menu::with_items(app, &[&talk, &type_, &toggle, &sep, &settings, &autostart, &sep2, &quit])?;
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
            "settings" => {
                let _ = open_settings(app, false);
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
        let mut last_monitor: Option<(i32, i32)> = None;
        loop {
            thread::sleep(Duration::from_millis(1500));
            let shell = app.state::<Shell>();
            if shell.follow_cursor.load(Ordering::SeqCst) {
                // the orb follows you to the screen you're working on
                let here = orb_window(&app)
                    .and_then(|w| w.available_monitors().ok())
                    .and_then(|ms| cursor_monitor(&app, &ms))
                    .map(|m| (m.position().x, m.position().y));
                if here.is_some() && here != last_monitor {
                    if last_monitor.is_some() {
                        shell_event(&app, json!({"ev": "displays_changed"}));
                    }
                    last_monitor = here;
                }
            } else {
                last_monitor = None;
            }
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
            wizard_opened: AtomicBool::new(false),
            follow_cursor: AtomicBool::new(false),
        })
        .invoke_handler(tauri::generate_handler![core_send, place, set_hit_region, launcher_show, launcher_hide,
                                                 launcher_toggle, set_hidden, quit, settings_open,
                                                 monitors_identify, autostart_get, autostart_set, card_fit,
                                                 card_hide])
        .setup(move |app| {
            let handle = app.handle().clone();
            if let Some(w) = orb_window(&handle) {
                bare(&w);
                let (h, me) = (handle.clone(), w.clone());
                w.on_window_event(move |event| match event {
                    WindowEvent::Moved(pos) => on_moved(&h, *pos),
                    WindowEvent::Focused(_) | WindowEvent::Resized(_) => bare(&me),
                    _ => {}
                });
            }
            if let Some(w) = handle.get_webview_window("launcher") {
                let me = w.clone();
                w.on_window_event(move |event| {
                    if let WindowEvent::Focused(_) | WindowEvent::Resized(_) = event {
                        bare(&me);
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
