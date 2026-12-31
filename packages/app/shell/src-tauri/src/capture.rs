//! A screenshot, for the page's editor (ui/static/js/capture.js).
//!
//! Windows: every screen is copied at once, and a window without a frame is laid over each,
//! with the copy on it (ui/static/capture.html), so that the owner picks a region where it is.
//! The windows close together. A finished picture is kept here until the page that asked for it
//! takes it. macOS: the system's own region and window picker (screencapture); the picture goes
//! straight back to the page, which opens its editor on it. Elsewhere the page asks the system
//! through the webview.
//!
//! The shortcut works while another program is in front. The page asks for it once it is there
//! to answer; another program may have it already, which the page is told.
//!
//! A picture never leaves this process and its own webviews: only the windows made here may
//! read a screen (capabilities/capture.json).

use std::collections::HashMap;
use std::sync::{Mutex, MutexGuard, OnceLock};

use tauri::ipc::{InvokeBody, Request, Response};
use tauri::{AppHandle, Manager};

pub const PREFIX: &str = "capture-";

#[derive(Default)]
struct Capture {
    /// Each window's screen, by the window's label, until the window has read it.
    screens: HashMap<String, Vec<u8>>,
    /// The finished picture (PNG), until the page takes it.
    taken: Option<Vec<u8>>,
    /// The window on the screen the pointer was on: it gets the keyboard.
    first: String,
    /// Whether the main window was hidden before capture and must be restored afterwards.
    restore_main: bool,
}

fn shared() -> MutexGuard<'static, Capture> {
    static CAPTURE: OnceLock<Mutex<Capture>> = OnceLock::new();
    CAPTURE.get_or_init(Mutex::default).lock().unwrap_or_else(|e| e.into_inner())
}

fn restore_main_window(app: &AppHandle) {
    if let Some(window) = app.get_window("main") {
        let _ = window.show();
        let _ = window.set_focus();
    }
}

/// Start one. Answers the picture (PNG) where the system's own picker took it, and nothing
/// where windows were laid over the screens or the owner cancelled. The errors are words for
/// the page: `unsupported`, `permission`, `failed`.
#[tauri::command]
pub async fn capture_start(
    app: AppHandle,
    caller: tauri::Webview,
    insert: bool,
    language: String,
    theme: String,
    hide_main: Option<bool>,
) -> Result<Response, String> {
    if caller.label() != "main" {
        return Err("forbidden".into());
    }
    let page = caller.url().map_err(|e| e.to_string())?;
    let hide = hide_main.unwrap_or(false);
    // Off the UI thread: a window made in a command on it never opens on Windows (wry#583).
    tauri::async_runtime::spawn_blocking(move || {
        system::start(&app, page, insert, &language, &theme, hide).map(Response::new)
    })
    .await
    .map_err(|_| "failed".to_string())?
}

/// The screen under the window that asks: the length (4 bytes, little endian) of a JSON
/// {width, height, windows}, the JSON, then the RGBA pixels.
#[tauri::command]
pub async fn capture_picture(caller: tauri::Webview) -> Result<Response, String> {
    shared().screens.remove(caller.label()).map(Response::new).ok_or_else(|| "no picture".into())
}

/// The window that asks has drawn its screen: show it.
#[tauri::command]
pub async fn capture_ready(app: AppHandle, caller: tauri::Webview) {
    let first = shared().first == caller.label();
    if let Some(window) = app.get_webview_window(caller.label()).filter(|w| !w.is_visible().unwrap_or(true)) {
        let _ = window.show();
        if first {
            let _ = window.set_focus();
        }
    }
}

/// It is over: with a picture (the body, PNG) for the message it was started from, or without.
#[tauri::command]
pub async fn capture_finish(app: AppHandle, request: Request<'_>) -> Result<(), String> {
    let taken = match request.body() {
        InvokeBody::Raw(bytes) if !bytes.is_empty() => Some(bytes.clone()),
        _ => None,
    };
    let inserted = taken.is_some();
    let prev_restore_main = {
        let mut state = shared();
        let prev = state.restore_main;
        *state = Capture { taken, ..Capture::default() };
        prev
    };
    for (label, window) in app.webview_windows() {
        if label.starts_with(PREFIX) {
            let _ = window.destroy();
        }
    }
    if prev_restore_main || inserted {
        restore_main_window(&app);
    }
    if inserted {
        if let Some(page) = app.get_webview("main") {
            let _ = page.eval("window.__harnessCaptured && window.__harnessCaptured()");
        }
    }
    Ok(())
}

/// The finished picture, once; empty when there is none.
#[tauri::command]
pub async fn capture_take() -> Response {
    Response::new(shared().taken.take().unwrap_or_default())
}

/// Listen for the shortcut everywhere. An error: another program has it.
#[tauri::command]
pub async fn capture_shortcut(app: AppHandle) -> Result<(), String> {
    system::shortcut(&app)
}

#[cfg(any(windows, target_os = "macos"))]
fn listen(app: &AppHandle, keys: &str) -> Result<(), String> {
    use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};

    let shortcuts = app.global_shortcut();
    if shortcuts.is_registered(keys) {
        return Ok(()); // the page loaded anew
    }
    shortcuts
        .on_shortcut(keys, |app, _, event| {
            if event.state == ShortcutState::Pressed {
                if let Some(page) = app.get_webview("main") {
                    let _ = page.eval("window.__harnessCapture && window.__harnessCapture()");
                }
            }
        })
        .map_err(|e| e.to_string())
}

#[cfg(windows)]
mod system {
    use std::collections::HashMap;
    use std::mem::size_of;
    use std::time::Duration;

    use tauri::{AppHandle, Manager, PhysicalPosition, PhysicalSize, Url, WebviewUrl, WebviewWindowBuilder};
    use windows::core::BOOL;
    use windows::Win32::Foundation::{HWND, LPARAM, RECT};
    use windows::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_CLOAKED, DWMWA_EXTENDED_FRAME_BOUNDS};
    use windows::Win32::Graphics::Gdi::{
        BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, DeleteDC, DeleteObject, GetDC, GetDIBits, ReleaseDC,
        SelectObject, BITMAPINFO, BITMAPINFOHEADER, BI_RGB, CAPTUREBLT, DIB_RGB_COLORS, SRCCOPY,
    };
    use windows::Win32::UI::WindowsAndMessaging::{
        EnumWindows, GetWindowLongW, IsIconic, IsWindowVisible, GWL_EXSTYLE, WS_EX_TRANSPARENT,
    };

    use super::{restore_main_window, shared, Capture, PREFIX};

    pub fn shortcut(app: &AppHandle) -> Result<(), String> {
        super::listen(app, "alt+a")
    }

    pub fn start(
        app: &AppHandle,
        page: Url,
        insert: bool,
        language: &str,
        theme: &str,
        hide_main: bool,
    ) -> Result<Vec<u8>, String> {
        if app.webview_windows().keys().any(|label| label.starts_with(PREFIX)) {
            return Ok(Vec::new()); // one is under way
        }
        let mut hid_main = false;
        if hide_main {
            if let Some(main) = app.get_window("main") {
                if main.is_visible().unwrap_or(false) && main.hide().is_ok() {
                    hid_main = true;
                    std::thread::sleep(Duration::from_millis(180));
                }
            }
        }
        let mut committed = false;
        let attempt = (|| -> Result<Vec<u8>, String> {
            let mut monitors = app.available_monitors().map_err(|_| "failed")?;
            if monitors.is_empty() {
                return Err("failed".into());
            }
            // The screen the pointer is on first: its window is the first to open.
            if let Ok(pointer) = app.cursor_position() {
                monitors.sort_by_key(|monitor| {
                    let (at, size) = (monitor.position(), monitor.size());
                    let (x, y) = (pointer.x as i32 - at.x, pointer.y as i32 - at.y);
                    !(x >= 0 && y >= 0 && x < size.width as i32 && y < size.height as i32)
                });
            }
            let windows = windows();
            let mut screens = HashMap::new();
            let mut first = String::new();
            let mut found = Vec::new();
            for (index, monitor) in monitors.iter().enumerate() {
                let (at, size) = (*monitor.position(), *monitor.size());
                let label = format!("{PREFIX}{index}");
                let picture = screen(at, size, &windows).ok_or("failed")?;
                if index == 0 {
                    first = label.clone();
                }
                screens.insert(label.clone(), picture);
                found.push((label, at, size));
            }
            let mut url = page.join("/static/app/capture.html").map_err(|_| "failed")?;
            url.query_pairs_mut()
                .append_pair("insert", if insert { "1" } else { "0" })
                .append_pair("language", language)
                .append_pair("theme", theme);
            {
                let mut capture = shared();
                if app.webview_windows().keys().any(|label| label.starts_with(PREFIX)) {
                    return Err("busy".into());
                }
                *capture = Capture { screens, taken: None, first, restore_main: hid_main };
                committed = true;
            }
            for (label, at, size) in found {
                let made = WebviewWindowBuilder::new(app, &label, WebviewUrl::External(url.clone()))
                    .title("The Harness")
                    .decorations(false)
                    .shadow(false)
                    .resizable(false)
                    .skip_taskbar(true)
                    .always_on_top(true)
                    .visible(false)
                    .build();
                let Ok(window) = made else {
                    close(app);
                    return Err("failed".into());
                };
                // Moved first, then sized: a screen of another scale resizes what is moved onto it.
                let _ = window.set_position(PhysicalPosition::new(at.x, at.y));
                let _ = window.set_size(PhysicalSize::new(size.width, size.height));
            }
            Ok(Vec::new())
        })();
        match attempt {
            Ok(bytes) => Ok(bytes),
            Err(ref e) if e == "busy" => {
                if hid_main {
                    restore_main_window(app);
                }
                Ok(Vec::new())
            }
            Err(e) => {
                if hid_main && !committed {
                    restore_main_window(app);
                }
                Err(e)
            }
        }
    }

    fn close(app: &AppHandle) {
        let prev_restore_main = {
            let mut state = shared();
            let prev = state.restore_main;
            *state = Capture::default();
            prev
        };
        for (label, window) in app.webview_windows() {
            if label.starts_with(PREFIX) {
                let _ = window.destroy();
            }
        }
        if prev_restore_main {
            restore_main_window(app);
        }
    }

    /// The windows a click may take, the front one first, as they are seen (without the
    /// invisible edges and the shadow).
    fn windows() -> Vec<RECT> {
        unsafe extern "system" fn each(window: HWND, list: LPARAM) -> BOOL {
            // SAFETY: `list` is the vector below, which outlives the call of EnumWindows.
            let list = unsafe { &mut *(list.0 as *mut Vec<RECT>) };
            let (mut cloaked, mut frame) = (0u32, RECT::default());
            // SAFETY: plain queries; each writes at most the size it is given.
            let seen = unsafe {
                IsWindowVisible(window).as_bool()
                    && !IsIconic(window).as_bool()
                    && GetWindowLongW(window, GWL_EXSTYLE) as u32 & WS_EX_TRANSPARENT.0 == 0
                    && (DwmGetWindowAttribute(window, DWMWA_CLOAKED, (&raw mut cloaked).cast(), size_of::<u32>() as u32)
                        .is_err()
                        || cloaked == 0)
                    && DwmGetWindowAttribute(
                        window,
                        DWMWA_EXTENDED_FRAME_BOUNDS,
                        (&raw mut frame).cast(),
                        size_of::<RECT>() as u32,
                    )
                    .is_ok()
            };
            if seen && frame.right > frame.left && frame.bottom > frame.top {
                list.push(frame);
            }
            true.into()
        }
        let mut list: Vec<RECT> = Vec::new();
        // SAFETY: the callback only runs during the call.
        let _ = unsafe { EnumWindows(Some(each), LPARAM(&raw mut list as isize)) };
        list
    }

    /// One screen as capture_picture answers it.
    fn screen(at: PhysicalPosition<i32>, size: PhysicalSize<u32>, windows: &[RECT]) -> Option<Vec<u8>> {
        let (width, height) = (size.width as i32, size.height as i32);
        let rows: Vec<[i32; 4]> = windows
            .iter()
            .filter(|r| r.right > at.x && r.bottom > at.y && r.left < at.x + width && r.top < at.y + height)
            .map(|r| [r.left - at.x, r.top - at.y, r.right - r.left, r.bottom - r.top])
            .collect();
        let about = serde_json::json!({"width": width, "height": height, "windows": rows}).to_string();
        let start = 4 + about.len();
        let mut out = vec![0u8; start + size.width as usize * size.height as usize * 4];
        out[..4].copy_from_slice(&(about.len() as u32).to_le_bytes());
        out[4..start].copy_from_slice(about.as_bytes());
        let pixels = &mut out[start..];
        let mut info = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: width,
                biHeight: -height, // the top row first
                biPlanes: 1,
                biBitCount: 32,
                biCompression: BI_RGB.0,
                ..Default::default()
            },
            ..Default::default()
        };
        // SAFETY: every handle made here is released here, and `pixels` holds height rows of
        // width 32-bit pixels, which is what GetDIBits writes.
        let copied = unsafe {
            let desktop = GetDC(None);
            let memory = CreateCompatibleDC(Some(desktop));
            let bitmap = CreateCompatibleBitmap(desktop, width, height);
            let before = SelectObject(memory, bitmap.into());
            let drawn = BitBlt(memory, 0, 0, width, height, Some(desktop), at.x, at.y, SRCCOPY | CAPTUREBLT).is_ok();
            SelectObject(memory, before);
            let rows = GetDIBits(
                memory,
                bitmap,
                0,
                size.height,
                Some(pixels.as_mut_ptr().cast()),
                &mut info,
                DIB_RGB_COLORS,
            );
            let _ = DeleteObject(bitmap.into());
            let _ = DeleteDC(memory);
            ReleaseDC(None, desktop);
            drawn && rows == height
        };
        if !copied {
            return None;
        }
        for pixel in pixels.chunks_exact_mut(4) {
            pixel.swap(0, 2);
            pixel[3] = 255;
        }
        Some(out)
    }
}

#[cfg(target_os = "macos")]
mod system {
    use std::process::Command;
    use std::time::Duration;

    use tauri::{AppHandle, Manager, Url};

    use super::restore_main_window;

    #[link(name = "CoreGraphics", kind = "framework")]
    extern "C" {
        fn CGPreflightScreenCaptureAccess() -> bool;
        fn CGRequestScreenCaptureAccess() -> bool;
    }

    pub fn shortcut(app: &AppHandle) -> Result<(), String> {
        super::listen(app, "ctrl+cmd+a")
    }

    pub fn start(
        app: &AppHandle,
        _: Url,
        _: bool,
        _: &str,
        _: &str,
        hide_main: bool,
    ) -> Result<Vec<u8>, String> {
        // Without it the picture holds the wallpaper alone. The system asks the owner once.
        // SAFETY: both take nothing and answer a bool.
        if !unsafe { CGPreflightScreenCaptureAccess() || CGRequestScreenCaptureAccess() } {
            return Err("permission".into());
        }
        let mut restore_main = false;
        if hide_main {
            if let Some(window) = app.get_window("main") {
                if window.is_visible().unwrap_or(false) && window.hide().is_ok() {
                    restore_main = true;
                    std::thread::sleep(Duration::from_millis(180));
                }
            }
        }
        let path = std::env::temp_dir().join(format!("harness-capture-{}.png", std::process::id()));
        let ran = Command::new("/usr/sbin/screencapture").args(["-i", "-x", "-t", "png"]).arg(&path).status();
        let picture = std::fs::read(&path).unwrap_or_default(); // no file: the owner cancelled
        let _ = std::fs::remove_file(&path);
        if restore_main || !picture.is_empty() {
            restore_main_window(app);
        }
        ran.map_err(|_| "failed")?;
        Ok(picture)
    }
}

#[cfg(not(any(windows, target_os = "macos")))]
mod system {
    use tauri::{AppHandle, Url};

    pub fn shortcut(_: &AppHandle) -> Result<(), String> {
        Err("unsupported".into())
    }

    pub fn start(_: &AppHandle, _: Url, _: bool, _: &str, _: &str, _: bool) -> Result<Vec<u8>, String> {
        Err("unsupported".into())
    }
}
