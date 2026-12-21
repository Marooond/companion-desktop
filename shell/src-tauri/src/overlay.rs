//! The orb window's Windows plumbing: where it sits, which pixels take clicks (everything else
//! clicks through to the app underneath), focus hand-off for typing, and full-screen detection.

use serde::{Deserialize, Serialize};

// ---------------------------------------------------------------------------- placement (pure)

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

impl Rect {
    pub fn right(&self) -> i32 {
        self.x + self.w
    }
    pub fn bottom(&self) -> i32 {
        self.y + self.h
    }
    pub fn contains(&self, px: i32, py: i32) -> bool {
        px >= self.x && px < self.right() && py >= self.y && py < self.bottom()
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "kebab-case")]
pub enum Corner {
    TopLeft,
    TopRight,
    BottomLeft,
    BottomRight,
}

impl Corner {
    pub fn parse(s: &str) -> Option<Corner> {
        match s {
            "top-left" => Some(Corner::TopLeft),
            "top-right" => Some(Corner::TopRight),
            "bottom-left" => Some(Corner::BottomLeft),
            "bottom-right" => Some(Corner::BottomRight),
            _ => None,
        }
    }
    fn right(self) -> bool {
        matches!(self, Corner::TopRight | Corner::BottomRight)
    }
    fn bottom(self) -> bool {
        matches!(self, Corner::BottomLeft | Corner::BottomRight)
    }
}

pub enum Anchor {
    Corner(Corner),
    /// orb centre in physical screen pixels (the user dragged it there)
    Free(i32, i32),
}

/// Where the overlay window goes. The orb sits in a `slot`-sized square at one corner of the
/// window; the message box opens from there towards the middle of the screen.
pub fn place(work: Rect, win_w: i32, win_h: i32, slot: i32, margin: i32, anchor: Anchor) -> (Rect, Corner) {
    let (cx, cy, corner) = match anchor {
        Anchor::Corner(c) => {
            let cx = if c.right() { work.right() - margin - slot / 2 } else { work.x + margin + slot / 2 };
            let cy = if c.bottom() { work.bottom() - margin - slot / 2 } else { work.y + margin + slot / 2 };
            (cx, cy, c)
        }
        Anchor::Free(x, y) => {
            // keep the whole orb on screen, and open the box towards the screen's middle
            let x = x.clamp(work.x + slot / 2, work.right() - slot / 2);
            let y = y.clamp(work.y + slot / 2, work.bottom() - slot / 2);
            let right = x > work.x + work.w / 2;
            let bottom = y > work.y + work.h / 2;
            let c = match (right, bottom) {
                (false, false) => Corner::TopLeft,
                (true, false) => Corner::TopRight,
                (false, true) => Corner::BottomLeft,
                (true, true) => Corner::BottomRight,
            };
            (x, y, c)
        }
    };
    let x = if corner.right() { cx + slot / 2 - win_w } else { cx - slot / 2 };
    let y = if corner.bottom() { cy + slot / 2 - win_h } else { cy - slot / 2 };
    (Rect { x, y, w: win_w, h: win_h }, corner)
}

/// Centre of the orb for a window placed at `win` with the orb in `corner`.
pub fn orb_centre(win: Rect, slot: i32, corner: Corner) -> (i32, i32) {
    let cx = if corner.right() { win.right() - slot / 2 } else { win.x + slot / 2 };
    let cy = if corner.bottom() { win.bottom() - slot / 2 } else { win.y + slot / 2 };
    (cx, cy)
}

/// Where the card goes (SPEC Part D, "The card"): beside the orb's window, on the side towards the
/// middle of the screen, level with the orb's edge, so it never covers the orb or its message box.
/// Without room beside it (a narrow screen), above or below the orb's window instead. Always inside
/// the work area.
pub fn card_place(work: Rect, orb_win: Rect, corner: Corner, w: i32, h: i32, gap: i32) -> Rect {
    let w = w.min(work.w);
    let h = h.min(work.h);
    let mut x = if corner.right() { orb_win.x - gap - w } else { orb_win.right() + gap };
    let mut y = if corner.bottom() { orb_win.bottom() - h } else { orb_win.y };
    if x < work.x || x + w > work.right() {
        x = if corner.right() { orb_win.right() - w } else { orb_win.x };
        y = if corner.bottom() { orb_win.y - gap - h } else { orb_win.bottom() + gap };
    }
    let x = x.clamp(work.x, work.right() - w);
    let y = y.clamp(work.y, work.bottom() - h);
    Rect { x, y, w, h }
}

/// A clickable area, in CSS pixels relative to the window.
#[derive(Debug, Clone, Copy, Deserialize)]
pub struct HitShape {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
    #[serde(default)]
    pub radius: f64,
    #[serde(default)]
    pub ellipse: bool,
}

// ---------------------------------------------------------------------------- Win32

#[cfg(windows)]
pub mod win {
    use super::HitShape;
    use windows::Win32::Foundation::{HWND, RECT};
    use windows::Win32::Graphics::Gdi::{
        CombineRgn, CreateEllipticRgn, CreateRectRgn, CreateRoundRectRgn, DeleteObject, SetWindowRgn, HGDIOBJ,
        RGN_OR,
    };
    use windows::Win32::System::Threading::{AttachThreadInput, GetCurrentThreadId};
    use windows::Win32::UI::Shell::{
        SHQueryUserNotificationState, QUNS_BUSY, QUNS_PRESENTATION_MODE, QUNS_RUNNING_D3D_FULL_SCREEN,
    };
    use windows::Win32::UI::WindowsAndMessaging::{
        BringWindowToTop, GetForegroundWindow, GetWindowLongPtrW, GetWindowThreadProcessId, IsWindow,
        SetForegroundWindow, SetWindowLongPtrW, SetWindowPos, ShowWindow, SystemParametersInfoW, GWL_STYLE,
        HWND_TOPMOST, SPI_GETWORKAREA, SWP_FRAMECHANGED, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOOWNERZORDER, SWP_NOSIZE,
        SWP_NOZORDER, SWP_SHOWWINDOW, SW_HIDE, SW_SHOWNOACTIVATE, SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS, WS_CAPTION, WS_SYSMENU,
    };

    /// Take the title-bar styles off a borderless window. tao keeps WS_CAPTION on undecorated windows,
    /// and when such a window is active Windows 11 paints its caption behind transparent pixels at the
    /// top (a white or tinted band). tao re-applies its styles whenever the window is shown, so call
    /// this after every show.
    pub fn strip_caption(hwnd: HWND) {
        unsafe {
            let style = GetWindowLongPtrW(hwnd, GWL_STYLE);
            let bare = style & !((WS_CAPTION.0 | WS_SYSMENU.0) as isize);
            if bare != style {
                SetWindowLongPtrW(hwnd, GWL_STYLE, bare);
                let _ = SetWindowPos(hwnd, None, 0, 0, 0, 0,
                    SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOOWNERZORDER | SWP_NOACTIVATE);
            }
        }
    }

    /// Only `shapes` take clicks and are drawn; the rest of the window is click-through.
    pub fn set_hit_region(hwnd: HWND, shapes: &[HitShape], scale: f64) {
        unsafe {
            let region = CreateRectRgn(0, 0, 0, 0);
            for s in shapes {
                let (l, t) = ((s.x * scale).floor() as i32, (s.y * scale).floor() as i32);
                let (r, b) = (((s.x + s.w) * scale).ceil() as i32, ((s.y + s.h) * scale).ceil() as i32);
                let part = if s.ellipse {
                    CreateEllipticRgn(l, t, r + 1, b + 1)
                } else if s.radius > 0.0 {
                    let d = (s.radius * 2.0 * scale).round() as i32;
                    CreateRoundRectRgn(l, t, r + 1, b + 1, d, d)
                } else {
                    CreateRectRgn(l, t, r, b)
                };
                CombineRgn(Some(region), Some(region), Some(part), RGN_OR);
                let _ = DeleteObject(HGDIOBJ(part.0));
            }
            // the system owns the region from here on
            SetWindowRgn(hwnd, Some(region), true);
        }
    }

    pub fn foreground() -> isize {
        unsafe { GetForegroundWindow().0 as isize }
    }

    /// Bring a window to the front, even when Windows' focus-stealing rules would refuse.
    pub fn focus(target: isize) -> bool {
        let hwnd = HWND(target as *mut _);
        unsafe {
            if target == 0 || !IsWindow(Some(hwnd)).as_bool() {
                return false;
            }
            if SetForegroundWindow(hwnd).as_bool() {
                return true;
            }
            let fg = GetForegroundWindow();
            let fg_thread = GetWindowThreadProcessId(fg, None);
            let me = GetCurrentThreadId();
            let attached = fg_thread != 0 && fg_thread != me && AttachThreadInput(me, fg_thread, true).as_bool();
            let _ = BringWindowToTop(hwnd);
            let ok = SetForegroundWindow(hwnd).as_bool();
            if attached {
                let _ = AttachThreadInput(me, fg_thread, false);
            }
            ok
        }
    }

    /// Show a window on top without activating it: the card never takes focus from what you're doing.
    pub fn show_no_activate(hwnd: HWND) {
        unsafe {
            let _ = ShowWindow(hwnd, SW_SHOWNOACTIVATE);
            let _ = SetWindowPos(hwnd, Some(HWND_TOPMOST), 0, 0, 0, 0,
                                 SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW);
        }
    }

    /// Hide a window shown by `show_no_activate`. tao never saw that show, so its own hide() thinks
    /// the window is already hidden and does nothing.
    pub fn hide(hwnd: HWND) {
        unsafe {
            let _ = ShowWindow(hwnd, SW_HIDE);
        }
    }

    /// A full-screen app, game or presentation is showing: hide the orb and stop drawing.
    pub fn fullscreen_app_running() -> bool {
        unsafe {
            match SHQueryUserNotificationState() {
                Ok(state) => state == QUNS_BUSY || state == QUNS_RUNNING_D3D_FULL_SCREEN || state == QUNS_PRESENTATION_MODE,
                Err(_) => false,
            }
        }
    }

    /// The primary monitor's work area (screen minus the taskbar), physical pixels.
    pub fn primary_work_area() -> Option<super::Rect> {
        let mut r = RECT::default();
        unsafe {
            SystemParametersInfoW(SPI_GETWORKAREA, 0, Some(&mut r as *mut _ as *mut _), SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS(0))
                .ok()?;
        }
        Some(super::Rect { x: r.left, y: r.top, w: r.right - r.left, h: r.bottom - r.top })
    }
}

// ---------------------------------------------------------------------------- tests

#[cfg(test)]
mod tests {
    use super::*;

    const WORK: Rect = Rect { x: 0, y: 0, w: 1920, h: 1032 }; // 1080p minus a 48 px taskbar

    #[test]
    fn named_corners_put_the_orb_in_that_corner() {
        let (win, c) = place(WORK, 480, 400, 80, 24, Anchor::Corner(Corner::BottomRight));
        assert_eq!(c, Corner::BottomRight);
        assert_eq!((win.right(), win.bottom()), (1920 - 24, 1032 - 24));
        assert_eq!(orb_centre(win, 80, c), (1920 - 24 - 40, 1032 - 24 - 40));

        let (win, c) = place(WORK, 480, 400, 80, 24, Anchor::Corner(Corner::TopLeft));
        assert_eq!((win.x, win.y, c), (24, 24, Corner::TopLeft));
    }

    #[test]
    fn free_position_opens_towards_the_middle() {
        let (win, c) = place(WORK, 480, 400, 80, 24, Anchor::Free(300, 200));
        assert_eq!(c, Corner::TopLeft);
        assert_eq!(orb_centre(win, 80, c), (300, 200));
        let (win, c) = place(WORK, 480, 400, 80, 24, Anchor::Free(1700, 900));
        assert_eq!(c, Corner::BottomRight);
        assert_eq!(orb_centre(win, 80, c), (1700, 900));
    }

    #[test]
    fn free_position_keeps_the_orb_on_screen() {
        let (win, c) = place(WORK, 480, 400, 80, 24, Anchor::Free(5000, -300));
        let (cx, cy) = orb_centre(win, 80, c);
        assert!(WORK.contains(cx - 40, cy - 40) && WORK.contains(cx + 39, cy + 39));
    }

    #[test]
    fn works_on_a_monitor_left_of_the_primary() {
        let left = Rect { x: -2560, y: 0, w: 2560, h: 1600 };
        let (win, c) = place(left, 480, 400, 80, 24, Anchor::Free(-200, 1500));
        assert_eq!(c, Corner::BottomRight);
        assert_eq!(orb_centre(win, 80, c), (-200, 1500));
    }

    #[test]
    fn the_card_sits_beside_the_orb_window_towards_the_middle() {
        let (win, c) = place(WORK, 480, 400, 80, 24, Anchor::Corner(Corner::BottomRight));
        let card = card_place(WORK, win, c, 440, 300, 12);
        assert_eq!((card.right(), card.bottom()), (win.x - 12, win.bottom()));      // left of it, level with the orb
        let (win, c) = place(WORK, 480, 400, 80, 24, Anchor::Corner(Corner::TopLeft));
        let card = card_place(WORK, win, c, 440, 300, 12);
        assert_eq!((card.x, card.y), (win.right() + 12, win.y));
    }

    #[test]
    fn without_room_beside_it_the_card_goes_above_and_stays_on_screen() {
        let narrow = Rect { x: 0, y: 0, w: 800, h: 1000 };
        let (win, c) = place(narrow, 480, 400, 80, 24, Anchor::Corner(Corner::BottomRight));
        let card = card_place(narrow, win, c, 440, 300, 12);
        assert_eq!((card.right(), card.bottom()), (win.right(), win.y - 12));
        let tall = card_place(WORK, win, c, 440, 5000, 12);                         // taller than the screen
        assert!(tall.y >= WORK.y && tall.bottom() <= WORK.bottom());
        let left = Rect { x: -2560, y: 0, w: 2560, h: 1600 };
        let (win, c) = place(left, 480, 400, 80, 24, Anchor::Free(-200, 1500));
        let card = card_place(left, win, c, 440, 300, 12);
        assert!(card.x >= left.x && card.right() <= left.right() && card.right() <= win.x);
    }

    #[test]
    fn corner_names_round_trip() {
        for name in ["top-left", "top-right", "bottom-left", "bottom-right"] {
            let c = Corner::parse(name).unwrap();
            assert_eq!(serde_json::to_value(c).unwrap(), name);
        }
        assert!(Corner::parse("middle").is_none());
    }
}
