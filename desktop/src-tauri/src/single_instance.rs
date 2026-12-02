//! Single-instance guard for Windows using a named kernel Mutex.
//! Prevents duplicate VCamp background processes and restores the existing window if already running.

#[cfg(target_os = "windows")]
mod win_impl {
    use std::ffi::c_void;
    use std::ptr::null;

    type Handle = *mut c_void;
    type Hwnd = *mut c_void;
    const ERROR_ALREADY_EXISTS: u32 = 183;
    const SW_RESTORE: i32 = 9;
    const SW_SHOW: i32 = 5;

    #[link(name = "kernel32")]
    extern "system" {
        fn CreateMutexW(
            lp_mutex_attributes: *const c_void,
            b_initial_owner: i32,
            lp_name: *const u16,
        ) -> Handle;
        fn GetLastError() -> u32;
        fn CloseHandle(h_object: Handle) -> i32;
    }

    #[link(name = "user32")]
    extern "system" {
        fn FindWindowW(lp_class_name: *const u16, lp_window_name: *const u16) -> Hwnd;
        fn ShowWindow(h_wnd: Hwnd, n_cmd_show: i32) -> i32;
        fn SetForegroundWindow(h_wnd: Hwnd) -> i32;
    }

    fn to_wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }

    pub struct SingleInstanceGuard {
        handle: isize,
    }

    impl SingleInstanceGuard {
        pub fn acquire() -> Option<Self> {
            let mutex_name = to_wide("Local\\VCampDesktopCompanionSingleInstance_v1");
            unsafe {
                let handle = CreateMutexW(null(), 1, mutex_name.as_ptr());
                if handle.is_null() {
                    // Fail open if mutex creation fails so app remains usable
                    return Some(Self { handle: 0 });
                }
                if GetLastError() == ERROR_ALREADY_EXISTS {
                    // Focus existing VCamp window if present
                    let title = to_wide("VCamp");
                    let existing = FindWindowW(null(), title.as_ptr());
                    if !existing.is_null() {
                        ShowWindow(existing, SW_SHOW);
                        ShowWindow(existing, SW_RESTORE);
                        SetForegroundWindow(existing);
                    }
                    CloseHandle(handle);
                    return None;
                }
                Some(Self { handle: handle as isize })
            }
        }
    }

    impl Drop for SingleInstanceGuard {
        fn drop(&mut self) {
            if self.handle != 0 {
                unsafe {
                    CloseHandle(self.handle as Handle);
                }
                self.handle = 0;
            }
        }
    }
}

#[cfg(not(target_os = "windows"))]
mod win_impl {
    pub struct SingleInstanceGuard;
    impl SingleInstanceGuard {
        pub fn acquire() -> Option<Self> {
            Some(Self)
        }
    }
}

pub use win_impl::SingleInstanceGuard;
