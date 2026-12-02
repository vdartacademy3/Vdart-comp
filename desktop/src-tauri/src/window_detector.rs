//! Native Windows Application Window Detector
//! Enumerates visible top-level desktop windows (Chrome, VS Code, Explorer, etc.)
//! via Win32 EnumWindows + DwmGetWindowAttribute + DPI scaling.

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager};

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct DesktopWindowInfo {
    pub hwnd: isize,
    pub title: String,
    pub class_name: String,
    pub process_id: u32,
    pub x: f64,
    pub y: f64,
    pub width: f64,
    pub height: f64,
    pub is_minimized: bool,
    pub is_active: bool,
    pub z_order: usize,
}

#[cfg(target_os = "windows")]
mod win32 {
    use super::DesktopWindowInfo;
    use std::ffi::c_void;

    type Hwnd = *mut c_void;
    type Hmonitor = *mut c_void;
    const DWMWA_CLOAKED: u32 = 14;
    const MONITOR_DEFAULTTONEAREST: u32 = 2;

    #[repr(C)]
    #[derive(Default, Clone, Copy)]
    struct Rect {
        left: i32,
        top: i32,
        right: i32,
        bottom: i32,
    }

    #[link(name = "user32")]
    extern "system" {
        fn EnumWindows(
            lp_enum_func: unsafe extern "system" fn(Hwnd, isize) -> i32,
            l_param: isize,
        ) -> i32;
        fn IsWindowVisible(h_wnd: Hwnd) -> i32;
        fn IsIconic(h_wnd: Hwnd) -> i32;
        fn GetWindowRect(h_wnd: Hwnd, lp_rect: *mut Rect) -> i32;
        fn GetWindowTextW(h_wnd: Hwnd, lp_string: *mut u16, n_max_count: i32) -> i32;
        fn GetWindowTextLengthW(h_wnd: Hwnd) -> i32;
        fn GetClassNameW(h_wnd: Hwnd, lp_class_name: *mut u16, n_max_count: i32) -> i32;
        fn GetForegroundWindow() -> Hwnd;
        fn GetWindowThreadProcessId(h_wnd: Hwnd, lpdw_process_id: *mut u32) -> u32;
        fn GetDpiForWindow(hwnd: Hwnd) -> u32;
        fn MonitorFromWindow(hwnd: Hwnd, dw_flags: u32) -> Hmonitor;
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn GetCurrentProcessId() -> u32;
    }

    #[link(name = "dwmapi")]
    extern "system" {
        fn DwmGetWindowAttribute(
            hwnd: Hwnd,
            dw_attribute: u32,
            pv_attribute: *mut c_void,
            cb_attribute: u32,
        ) -> i32;
    }

    struct EnumContext {
        own_pid: u32,
        foreground_hwnd: Hwnd,
        fallback_scale: f64,
        windows: Vec<DesktopWindowInfo>,
    }

    const IGNORED_CLASSES: &[&str] = &[
        "Progman",
        "WorkerW",
        "Shell_TrayWnd",
        "Shell_SecondaryTrayWnd",
        "Windows.UI.Core.CoreWindow",
        "ApplicationFrameWindow",
        "NotifyIconOverflowWindow",
        "TopLevelWindowForOverflowXamlIsland",
        "ForegroundStaging",
        "MultitaskingViewFrame",
        "TaskListThumbnailWnd",
        "Xaml_WindowedPopupClass",
    ];

    fn read_wide_text(buf: &[u16], len: i32) -> String {
        if len <= 0 {
            return String::new();
        }
        let n = (len as usize).min(buf.len());
        String::from_utf16_lossy(&buf[..n]).trim().to_string()
    }

    unsafe extern "system" fn enum_windows_proc(hwnd: Hwnd, l_param: isize) -> i32 {
        let ctx = &mut *(l_param as *mut EnumContext);

        if IsWindowVisible(hwnd) == 0 {
            return 1;
        }

        // Skip VCamp's own windows
        let mut pid: u32 = 0;
        GetWindowThreadProcessId(hwnd, &mut pid);
        if pid == 0 || pid == ctx.own_pid {
            return 1;
        }

        // Skip cloaked (background UWP / virtual desktop hidden) windows
        let mut cloaked: u32 = 0;
        let hr = DwmGetWindowAttribute(
            hwnd,
            DWMWA_CLOAKED,
            (&mut cloaked as *mut u32).cast::<c_void>(),
            std::mem::size_of::<u32>() as u32,
        );
        if hr == 0 && cloaked != 0 {
            return 1;
        }

        let is_minimized = IsIconic(hwnd) != 0;
        let title_len = GetWindowTextLengthW(hwnd);
        if title_len <= 0 {
            return 1;
        }

        let mut title_buf = vec![0u16; (title_len as usize) + 2];
        let actual_title_len = GetWindowTextW(hwnd, title_buf.as_mut_ptr(), title_buf.len() as i32);
        let title = read_wide_text(&title_buf, actual_title_len);
        if title.is_empty() {
            return 1;
        }

        let mut class_buf = [0u16; 128];
        let class_len = GetClassNameW(hwnd, class_buf.as_mut_ptr(), class_buf.len() as i32);
        let class_name = read_wide_text(&class_buf, class_len);
        if IGNORED_CLASSES.iter().any(|c| *c == class_name) {
            return 1;
        }

        let mut rect = Rect::default();
        if GetWindowRect(hwnd, &mut rect) == 0 {
            return 1;
        }

        let raw_w = (rect.right - rect.left) as f64;
        let raw_h = (rect.bottom - rect.top) as f64;
        if !is_minimized && (raw_w < 120.0 || raw_h < 80.0) {
            return 1;
        }

        // Skip fullscreen desktop cover helpers or invisible offscreen artifacts
        if rect.right < -4000 || rect.bottom < -4000 {
            return 1;
        }

        let dpi = GetDpiForWindow(hwnd);
        let scale = if dpi > 0 {
            dpi as f64 / 96.0
        } else {
            let _ = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
            ctx.fallback_scale.max(1.0)
        };

        let z_order = ctx.windows.len();
        ctx.windows.push(DesktopWindowInfo {
            hwnd: hwnd as isize,
            title,
            class_name,
            process_id: pid,
            x: rect.left as f64 / scale,
            y: rect.top as f64 / scale,
            width: raw_w / scale,
            height: raw_h / scale,
            is_minimized,
            is_active: hwnd == ctx.foreground_hwnd,
            z_order,
        });

        1
    }

    pub fn enumerate_visible_windows(fallback_scale: f64) -> Vec<DesktopWindowInfo> {
        unsafe {
            let mut ctx = EnumContext {
                own_pid: GetCurrentProcessId(),
                foreground_hwnd: GetForegroundWindow(),
                fallback_scale,
                windows: Vec::with_capacity(24),
            };
            EnumWindows(enum_windows_proc, (&mut ctx as *mut EnumContext) as isize);
            ctx.windows
        }
    }
}

#[cfg(not(target_os = "windows"))]
mod win32 {
    use super::DesktopWindowInfo;
    pub fn enumerate_visible_windows(_fallback_scale: f64) -> Vec<DesktopWindowInfo> {
        Vec::new()
    }
}

#[tauri::command]
pub fn get_desktop_windows(app: AppHandle) -> Result<Vec<DesktopWindowInfo>, String> {
    let fallback_scale = app
        .get_webview_window("main")
        .and_then(|w| w.current_monitor().ok().flatten())
        .map(|m| m.scale_factor())
        .unwrap_or(1.0);
    Ok(win32::enumerate_visible_windows(fallback_scale))
}

#[cfg(test)]
mod tests {
    use super::win32;

    #[test]
    fn test_native_win32_window_enumeration() {
        let windows = win32::enumerate_visible_windows(1.0);
        // Should return clean metadata with valid positive bounds & non-empty titles
        for w in &windows {
            assert!(!w.title.trim().is_empty());
            assert!(w.width >= 100.0 || w.is_minimized);
            assert!(w.height >= 60.0 || w.is_minimized);
        }
        println!("Enumerated {} visible top-level Win32 windows", windows.len());
    }
}
