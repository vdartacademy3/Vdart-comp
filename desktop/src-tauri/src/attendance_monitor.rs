//! Native Windows Activity, Power/Session Lifecycle & Privacy-Preserving Device Identity
//! - Device identity uses Windows Registry MachineGuid + system volume serial hashed with SHA-256
//!   (does NOT collect MAC addresses, keystrokes, screenshots, files, or browser history).
//! - Idle detection uses Win32 GetLastInputInfo + GetTickCount64.
//! - Power/Session monitor creates a hidden message window listening for WM_POWERBROADCAST (sleep/resume),
//!   WM_WTSSESSION_CHANGE (lock/unlock), and WM_QUERYENDSESSION / WM_ENDSESSION (shutdown/logoff).

use serde::{Deserialize, Serialize};
use std::sync::atomic::AtomicBool;
use tauri::AppHandle;

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct NativeDeviceIdentity {
    pub fingerprint_hash: String,
    pub device_label: String,
    pub os_version: String,
}

static POWER_MONITOR_RUNNING: AtomicBool = AtomicBool::new(false);

/// Pure-Rust SHA-256 digest (uppercase hex) with zero external crate dependencies.
pub fn sha256_hex(input: &[u8]) -> String {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
    ];
    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
        0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
    ];

    let mut msg = input.to_vec();
    let bit_len = (msg.len() as u64).wrapping_mul(8);
    msg.push(0x80);
    while (msg.len() % 64) != 56 {
        msg.push(0);
    }
    msg.extend_from_slice(&bit_len.to_be_bytes());

    for chunk in msg.chunks_exact(64) {
        let mut w = [0u32; 64];
        for i in 0..16 {
            w[i] = u32::from_be_bytes([chunk[4 * i], chunk[4 * i + 1], chunk[4 * i + 2], chunk[4 * i + 3]]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16].wrapping_add(s0).wrapping_add(w[i - 7]).wrapping_add(s1);
        }
        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh] = h;
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ ((!e) & g);
            let temp1 = hh.wrapping_add(s1).wrapping_add(ch).wrapping_add(K[i]).wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let temp2 = s0.wrapping_add(maj);

            hh = g;
            g = f;
            f = e;
            e = d.wrapping_add(temp1);
            d = c;
            c = b;
            b = a;
            a = temp1.wrapping_add(temp2);
        }
        h[0] = h[0].wrapping_add(a);
        h[1] = h[1].wrapping_add(b);
        h[2] = h[2].wrapping_add(c);
        h[3] = h[3].wrapping_add(d);
        h[4] = h[4].wrapping_add(e);
        h[5] = h[5].wrapping_add(f);
        h[6] = h[6].wrapping_add(g);
        h[7] = h[7].wrapping_add(hh);
    }

    h.iter().map(|v| format!("{:08x}", v)).collect()
}

#[cfg(target_os = "windows")]
mod win_att {
    use super::{sha256_hex, NativeDeviceIdentity, POWER_MONITOR_RUNNING};
    use std::ffi::c_void;
    use std::ptr::{null, null_mut};
    use std::sync::atomic::Ordering;
    use tauri::{AppHandle, Emitter, Manager};

    type Hkey = *mut c_void;
    type Hwnd = *mut c_void;
    type Hmodule = *mut c_void;
    const HKEY_LOCAL_MACHINE: Hkey = (-2147483646i32 as isize) as Hkey;
    const KEY_READ: u32 = 0x20019;
    const KEY_WOW64_64KEY: u32 = 0x0100;

    const WM_POWERBROADCAST: u32 = 0x0218;
    const WM_WTSSESSION_CHANGE: u32 = 0x02B1;
    const WM_QUERYENDSESSION: u32 = 0x0011;
    const WM_ENDSESSION: u32 = 0x0016;
    const WM_DESTROY: u32 = 0x0002;

    const PBT_APMSUSPEND: usize = 0x0004;
    const PBT_APMRESUMEAUTOMATIC: usize = 0x0012;
    const PBT_APMRESUMESUSPEND: usize = 0x0007;
    const WTS_SESSION_LOGON: usize = 0x5;
    const WTS_SESSION_LOGOFF: usize = 0x6;
    const WTS_SESSION_LOCK: usize = 0x7;
    const WTS_SESSION_UNLOCK: usize = 0x8;
    const NOTIFY_FOR_THIS_SESSION: u32 = 0;

    #[repr(C)]
    struct LastInputInfo {
        cb_size: u32,
        dw_time: u32,
    }

    #[repr(C)]
    #[derive(Default)]
    struct WndClassW {
        style: u32,
        lpfn_wnd_proc: Option<unsafe extern "system" fn(Hwnd, u32, usize, isize) -> isize>,
        cb_cls_extra: i32,
        cb_wnd_extra: i32,
        h_instance: Hmodule,
        h_icon: *mut c_void,
        h_cursor: *mut c_void,
        hbr_background: *mut c_void,
        lpsz_menu_name: *const u16,
        lpsz_class_name: *const u16,
    }

    #[repr(C)]
    #[derive(Default)]
    struct Msg {
        hwnd: Hwnd,
        message: u32,
        w_param: usize,
        l_param: isize,
        time: u32,
        pt_x: i32,
        pt_y: i32,
    }

    #[link(name = "advapi32")]
    extern "system" {
        fn RegOpenKeyExW(hkey: Hkey, subkey: *const u16, options: u32, sam: u32, res: *mut Hkey) -> i32;
        fn RegQueryValueExW(
            hkey: Hkey,
            name: *const u16,
            reserved: *mut u32,
            val_type: *mut u32,
            data: *mut u8,
            len: *mut u32,
        ) -> i32;
        fn RegCloseKey(hkey: Hkey) -> i32;
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn GetVolumeInformationW(
            root: *const u16,
            vol_name: *mut u16,
            vol_size: u32,
            serial: *mut u32,
            max_comp: *mut u32,
            flags: *mut u32,
            fs_name: *mut u16,
            fs_size: u32,
        ) -> i32;
        fn GetTickCount64() -> u64;
        fn GetModuleHandleW(name: *const u16) -> Hmodule;
    }

    #[link(name = "user32")]
    extern "system" {
        fn GetLastInputInfo(plii: *mut LastInputInfo) -> i32;
        fn RegisterClassW(wc: *const WndClassW) -> u16;
        fn CreateWindowExW(
            ex_style: u32,
            class_name: *const u16,
            window_name: *const u16,
            style: u32,
            x: i32,
            y: i32,
            w: i32,
            h: i32,
            parent: Hwnd,
            menu: *mut c_void,
            inst: Hmodule,
            param: *mut c_void,
        ) -> Hwnd;
        fn DefWindowProcW(hwnd: Hwnd, msg: u32, wparam: usize, lparam: isize) -> isize;
        fn GetMessageW(msg: *mut Msg, hwnd: Hwnd, min_f: u32, max_f: u32) -> i32;
        fn TranslateMessage(msg: *const Msg) -> i32;
        fn DispatchMessageW(msg: *const Msg) -> isize;
        fn PostQuitMessage(exit_code: i32);
        fn SetWindowLongPtrW(hwnd: Hwnd, index: i32, new_long: isize) -> isize;
        fn GetWindowLongPtrW(hwnd: Hwnd, index: i32) -> isize;
    }

    #[link(name = "wtsapi32")]
    extern "system" {
        fn WTSRegisterSessionNotification(hwnd: Hwnd, flags: u32) -> i32;
        fn WTSUnRegisterSessionNotification(hwnd: Hwnd) -> i32;
    }

    fn to_wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }

    fn read_machine_guid() -> String {
        let subkey = to_wide("SOFTWARE\\Microsoft\\Cryptography");
        let val_name = to_wide("MachineGuid");
        let mut hkey: Hkey = null_mut();
        unsafe {
            if RegOpenKeyExW(HKEY_LOCAL_MACHINE, subkey.as_ptr(), 0, KEY_READ | KEY_WOW64_64KEY, &mut hkey) != 0 {
                return String::new();
            }
            let mut buf = [0u16; 128];
            let mut byte_len: u32 = (buf.len() * 2) as u32;
            let status = RegQueryValueExW(
                hkey,
                val_name.as_ptr(),
                null_mut(),
                null_mut(),
                buf.as_mut_ptr().cast::<u8>(),
                &mut byte_len,
            );
            RegCloseKey(hkey);
            if status == 0 && byte_len >= 2 {
                let u16_len = (byte_len as usize) / 2;
                return String::from_utf16_lossy(&buf[..u16_len])
                    .trim_end_matches('\0')
                    .trim()
                    .to_string();
            }
        }
        String::new()
    }

    fn read_system_volume_serial() -> u32 {
        let root = to_wide("C:\\");
        let mut serial: u32 = 0;
        unsafe {
            GetVolumeInformationW(
                root.as_ptr(),
                null_mut(),
                0,
                &mut serial,
                null_mut(),
                null_mut(),
                null_mut(),
                0,
            );
        }
        serial
    }

    pub fn get_device_identity() -> NativeDeviceIdentity {
        let guid = read_machine_guid();
        let vol_serial = read_system_volume_serial();
        let computer = std::env::var("COMPUTERNAME").unwrap_or_else(|_| "Windows-PC".into());
        let arch = std::env::consts::ARCH;

        let raw_material = format!("VCAMP_HWID_v1|{}|{:08X}|{}", guid, vol_serial, arch);
        let fingerprint_hash = sha256_hex(raw_material.as_bytes());
        let device_label = format!("{} ({})", computer, &fingerprint_hash[..8]);

        NativeDeviceIdentity {
            fingerprint_hash,
            device_label,
            os_version: format!("Windows ({})", arch),
        }
    }

    pub fn get_system_idle_seconds() -> u64 {
        unsafe {
            let mut lii = LastInputInfo {
                cb_size: std::mem::size_of::<LastInputInfo>() as u32,
                dw_time: 0,
            };
            if GetLastInputInfo(&mut lii) == 0 {
                return 0;
            }
            let tick = (GetTickCount64() & 0xFFFF_FFFF) as u32;
            let elapsed_ms = tick.wrapping_sub(lii.dw_time);
            (elapsed_ms / 1000) as u64
        }
    }

    const GWLP_USERDATA: i32 = -21;

    unsafe extern "system" fn power_wnd_proc(
        hwnd: Hwnd,
        msg: u32,
        w_param: usize,
        l_param: isize,
    ) -> isize {
        let ptr = GetWindowLongPtrW(hwnd, GWLP_USERDATA) as *const AppHandle;
        let emit_kind = |kind: &str| {
            if !ptr.is_null() {
                let app = &*ptr;
                if matches!(kind, "shutdown" | "logout" | "sleep" | "hibernate") {
                    if let Ok(dir) = app.path().app_data_dir() {
                        let store = dir.join("data");
                        let _ = std::fs::create_dir_all(&store);
                        let ts = std::time::SystemTime::now()
                            .duration_since(std::time::UNIX_EPOCH)
                            .map(|d| d.as_secs())
                            .unwrap_or(0);
                        let _ = std::fs::write(
                            store.join("vcamp_last_os_event.json"),
                            serde_json::json!({ "kind": kind, "unix_ts": ts }).to_string(),
                        );
                    }
                }
                if let Some(win) = app.get_webview_window("main") {
                    let _ = win.emit(
                        "vcamp:os-power-event",
                        serde_json::json!({ "kind": kind }),
                    );
                }
            }
        };

        match msg {
            WM_POWERBROADCAST => {
                if w_param == PBT_APMSUSPEND {
                    emit_kind("sleep");
                } else if w_param == PBT_APMRESUMEAUTOMATIC || w_param == PBT_APMRESUMESUSPEND {
                    emit_kind("resume");
                }
                1
            }
            WM_WTSSESSION_CHANGE => {
                if w_param == WTS_SESSION_LOGON {
                    emit_kind("login");
                } else if w_param == WTS_SESSION_LOGOFF {
                    emit_kind("logout");
                } else if w_param == WTS_SESSION_LOCK {
                    emit_kind("lock");
                } else if w_param == WTS_SESSION_UNLOCK {
                    emit_kind("unlock");
                }
                0
            }
            WM_QUERYENDSESSION => {
                emit_kind("shutdown");
                1
            }
            WM_ENDSESSION => {
                if w_param != 0 {
                    emit_kind("shutdown");
                }
                0
            }
            WM_DESTROY => {
                WTSUnRegisterSessionNotification(hwnd);
                PostQuitMessage(0);
                0
            }
            _ => DefWindowProcW(hwnd, msg, w_param, l_param),
        }
    }

    pub fn spawn_power_monitor(app: AppHandle) {
        if POWER_MONITOR_RUNNING.swap(true, Ordering::SeqCst) {
            return;
        }
        std::thread::spawn(move || {
            let class_name = to_wide("VCampPowerMonitorWindow");
            let win_title = to_wide("VCampPowerMonitor");
            unsafe {
                let hinst = GetModuleHandleW(null());
                let wc = WndClassW {
                    lpfn_wnd_proc: Some(power_wnd_proc),
                    h_instance: hinst,
                    lpsz_class_name: class_name.as_ptr(),
                    ..Default::default()
                };
                RegisterClassW(&wc);
                let hwnd = CreateWindowExW(
                    0,
                    class_name.as_ptr(),
                    win_title.as_ptr(),
                    0,
                    0,
                    0,
                    0,
                    0,
                    null_mut(),
                    null_mut(),
                    hinst,
                    null_mut(),
                );
                if hwnd.is_null() {
                    return;
                }
                let boxed_app = Box::into_raw(Box::new(app));
                SetWindowLongPtrW(hwnd, GWLP_USERDATA, boxed_app as isize);
                WTSRegisterSessionNotification(hwnd, NOTIFY_FOR_THIS_SESSION);

                let mut msg = Msg::default();
                while GetMessageW(&mut msg, null_mut(), 0, 0) > 0 {
                    TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                }
                let _ = Box::from_raw(boxed_app);
            }
        });
    }
}

#[cfg(not(target_os = "windows"))]
mod win_att {
    use super::{sha256_hex, NativeDeviceIdentity};
    use tauri::AppHandle;

    pub fn get_device_identity() -> NativeDeviceIdentity {
        let host = std::env::var("HOSTNAME").unwrap_or_else(|_| "Workstation".into());
        let fp = sha256_hex(format!("VCAMP_NONWIN|{}", host).as_bytes());
        NativeDeviceIdentity {
            fingerprint_hash: fp,
            device_label: host,
            os_version: std::env::consts::OS.to_string(),
        }
    }

    pub fn get_system_idle_seconds() -> u64 {
        0
    }

    pub fn spawn_power_monitor(_app: AppHandle) {}
}

#[tauri::command]
pub fn get_device_identity() -> NativeDeviceIdentity {
    win_att::get_device_identity()
}

#[tauri::command]
pub fn get_system_idle_seconds() -> u64 {
    win_att::get_system_idle_seconds()
}

pub fn start_power_session_monitor(app: AppHandle) {
    win_att::spawn_power_monitor(app);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_sha256_and_device_identity() {
        assert_eq!(
            sha256_hex(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        let id = win_att::get_device_identity();
        assert_eq!(id.fingerprint_hash.len(), 64);
        assert!(!id.device_label.is_empty());
        let idle = win_att::get_system_idle_seconds();
        assert!(idle < 86400 * 30);
    }
}
