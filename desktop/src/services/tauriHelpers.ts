/**
 * Thin wrappers around Tauri invoke calls so UI & services degrade cleanly in browser mode.
 */
const isTauri = (): boolean =>
  typeof window !== 'undefined' &&
  Boolean((window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__);

async function safeInvoke<T>(command: string, args?: Record<string, unknown>, fallback?: T): Promise<T> {
  if (!isTauri()) return fallback as T;
  try {
    const { invoke } = await import('@tauri-apps/api/core');
    return await invoke<T>(command, args);
  } catch {
    return fallback as T;
  }
}

export interface NativeDeviceIdentity {
  fingerprint_hash: string;
  device_label: string;
  os_version: string;
}

export const get_autostart_enabled = (): Promise<boolean> =>
  safeInvoke<boolean>('get_autostart_enabled', undefined, false);

export const set_autostart_enabled = (enabled: boolean): Promise<boolean> =>
  safeInvoke<boolean>('set_autostart_enabled', { enabled }, false);

export const hide_companion_window = (): Promise<void> =>
  safeInvoke<void>('hide_companion', undefined, undefined);

export const show_companion_window = (): Promise<void> =>
  safeInvoke<void>('show_companion', undefined, undefined);

export const set_always_on_top = (enabled: boolean): Promise<boolean> =>
  safeInvoke<boolean>('set_always_on_top', { enabled }, enabled);

export const set_click_through = (enabled: boolean): Promise<boolean> =>
  safeInvoke<boolean>('set_click_through', { enabled }, enabled);

export const set_native_animation_paused = (paused: boolean): Promise<boolean> =>
  safeInvoke<boolean>('set_animation_paused', { paused }, paused);

export const exit_vcamp_app = (): Promise<void> =>
  safeInvoke<void>('exit_vcamp', undefined, undefined);

export const get_native_device_identity = (): Promise<NativeDeviceIdentity | null> =>
  safeInvoke<NativeDeviceIdentity | null>('get_device_identity', undefined, null);

export const get_system_idle_seconds = (): Promise<number> =>
  safeInvoke<number>('get_system_idle_seconds', undefined, 0);
