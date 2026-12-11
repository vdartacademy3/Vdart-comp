/**
 * Unified Desktop Automatic Attendance Service
 * Operates completely independently of 3D companion visibility or settings windows.
 * Handles:
 *  - Verified workstation registration & hardware fingerprint validation
 *  - Automatic startup session creation & duplicate-session prevention across restarts
 *  - Win32 GetLastInputInfo idle tracking (metadata-only, no keystrokes/screenshots)
 *  - Windows sleep/resume/lock/unlock/shutdown handling & crash recovery
 *  - Offline local event queue with automatic retry sync when connectivity returns
 */
import { apiClient } from './apiClient';
import {
  isDesktopApp,
  listenDesktopEvent,
  loadSecureSecret,
  saveSecureSecret,
} from './desktopBridge';
import { localDataService } from './localDataService';
import { get_native_device_identity, get_system_idle_seconds, NativeDeviceIdentity } from './tauriHelpers';

export interface AttendanceQueueEvent {
  event_uuid: string;
  session_uuid: string;
  event_type:
    | 'login'
    | 'session_start'
    | 'startup'
    | 'heartbeat'
    | 'idle_start'
    | 'idle_end'
    | 'lock'
    | 'unlock'
    | 'sleep'
    | 'hibernate'
    | 'resume'
    | 'shutdown'
    | 'logout'
    | 'crash_recovery';
  event_timestamp: string;
  active_delta_seconds: number;
  idle_delta_seconds: number;
  metadata?: Record<string, unknown>;
}

export interface StoredDeviceCredentials {
  employee_id: number;
  device_registration_id: string;
  device_fingerprint_hash: string;
  device_secret: string;
  status: string;
  device_label: string;
}

interface ActiveSessionState {
  session_uuid: string;
  employee_id: number;
  date_iso: string;
  last_tick_ms: number;
  is_idle: boolean;
  is_paused: boolean;
}

const DEVICE_CRED_KEY = 'vcamp_registered_device_meta';
const DEVICE_SECRET_VAULT_KEY = 'vcamp_registered_device_secret_vault';
const QUEUE_KEY = 'vcamp_attendance_event_queue';
const SESSION_KEY = 'vcamp_attendance_active_session';
const IDLE_THRESHOLD_SEC = 300; // 5 minutes unattended -> idle

function uuid4(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === 'x' ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

function getLocalDateIso(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const d = String(now.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

const isTauri = (): boolean =>
  typeof window !== 'undefined' &&
  Boolean((window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__);

export class DesktopAttendanceService {
  private started = false;
  private employeeId: number | null = null;
  private creds: StoredDeviceCredentials | null = null;
  private queue: AttendanceQueueEvent[] = [];
  private activeSession: ActiveSessionState | null = null;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;
  private syncTimer: ReturnType<typeof setInterval> | null = null;
  private unlistenPower: (() => void) | null = null;
  private onlineHandler: (() => void) | null = null;
  private syncInFlight = false;

  public async getDeviceIdentity(): Promise<NativeDeviceIdentity> {
    const native = await get_native_device_identity();
    if (native) return native;
    // Fallback for non-Tauri browser testing only (server rejects unapproved devices anyway)
    return {
      fingerprint_hash: 'browser-preview-unverified-0000000000000000',
      device_label: 'Web Preview Session',
      os_version: 'Browser',
    };
  }

  public getStoredCredentials(): StoredDeviceCredentials | null {
    if (this.creds) return this.creds;
    return null;
  }

  private async saveCredentials(creds: StoredDeviceCredentials): Promise<void> {
    this.creds = creds;
    // Never write device_secret to browser localStorage; store only non-sensitive metadata there
    try {
      localStorage.setItem(
        DEVICE_CRED_KEY,
        JSON.stringify({
          employee_id: creds.employee_id,
          device_registration_id: creds.device_registration_id,
          status: creds.status,
          device_label: creds.device_label,
        })
      );
    } catch {}
    const savedSecure = await saveSecureSecret(DEVICE_SECRET_VAULT_KEY, JSON.stringify(creds));
    if (!savedSecure) {
      await localDataService.saveItem(DEVICE_SECRET_VAULT_KEY, creds);
    }
  }

  private async loadPersistedState(): Promise<void> {
    const secureRaw = await loadSecureSecret(DEVICE_SECRET_VAULT_KEY);
    if (secureRaw) {
      try {
        this.creds = JSON.parse(secureRaw) as StoredDeviceCredentials;
      } catch {}
    }
    if (!this.creds) {
      const savedCreds = await localDataService.loadItem<StoredDeviceCredentials | null>(
        DEVICE_SECRET_VAULT_KEY,
        null
      );
      if (savedCreds) this.creds = savedCreds;
    }

    const savedQueue = await localDataService.loadItem<AttendanceQueueEvent[]>(QUEUE_KEY, []);
    if (Array.isArray(savedQueue)) {
      this.queue = savedQueue;
    } else {
      try {
        const rawQ = localStorage.getItem(QUEUE_KEY);
        if (rawQ) this.queue = JSON.parse(rawQ);
      } catch {}
    }

    const savedSession = await localDataService.loadItem<ActiveSessionState | null>(SESSION_KEY, null);
    if (savedSession) this.activeSession = savedSession;
  }

  private persistQueue(): void {
    try {
      localStorage.setItem(QUEUE_KEY, JSON.stringify(this.queue));
    } catch {}
    void localDataService.saveItem(QUEUE_KEY, this.queue);
  }

  private persistSession(): void {
    try {
      if (this.activeSession) {
        localStorage.setItem(SESSION_KEY, JSON.stringify(this.activeSession));
      } else {
        localStorage.removeItem(SESSION_KEY);
      }
    } catch {}
    void localDataService.saveItem(SESSION_KEY, this.activeSession);
  }

  public getPendingQueueLength(): number {
    return this.queue.length;
  }

  /**
   * Registers or submits replacement request for this employee's physical computer.
   */
  public async registerThisDevice(
    employeeId: number,
    options: { isReplacement?: boolean; reason?: string } = {}
  ): Promise<{ status: string; message: string; registrationId: string }> {
    const hw = await this.getDeviceIdentity();
    const res = await apiClient.post<{
      device: { device_registration_id: string; status: string; device_label: string };
      device_secret: string;
      message: string;
    }>('/attendance/device/register', {
      device_fingerprint_hash: hw.fingerprint_hash,
      device_label: hw.device_label,
      os_version: hw.os_version,
      is_replacement_request: Boolean(options.isReplacement),
      replacement_reason: options.reason || undefined,
    });

    await this.saveCredentials({
      employee_id: employeeId,
      device_registration_id: res.device.device_registration_id,
      device_fingerprint_hash: hw.fingerprint_hash,
      device_secret: res.device_secret,
      status: res.device.status,
      device_label: res.device.device_label,
    });

    if (res.device.status === 'active' && !this.started) {
      await this.startForEmployee(employeeId);
    }

    return {
      status: res.device.status,
      message: res.message,
      registrationId: res.device.device_registration_id,
    };
  }

  public async verifyCurrentDevice(): Promise<boolean> {
    const creds = this.getStoredCredentials();
    if (!creds || creds.employee_id !== this.employeeId) return false;
    const hw = await this.getDeviceIdentity();
    if (hw.fingerprint_hash !== creds.device_fingerprint_hash) {
      return false;
    }
    try {
      const res = await apiClient.post<{ verified: boolean }>('/attendance/device/verify', {
        device_registration_id: creds.device_registration_id,
        device_fingerprint_hash: hw.fingerprint_hash,
        device_secret: creds.device_secret,
      });
      if (res.verified) {
        await this.saveCredentials({ ...creds, status: 'active' });
        return true;
      }
    } catch {
      // Offline: trust cached active status only while offline, backend validates on /sync!
      return creds.status === 'active';
    }
    return false;
  }

  public async startForEmployee(employeeId: number): Promise<void> {
    if (this.started && this.employeeId === employeeId) return;
    this.employeeId = employeeId;
    this.started = true;

    await this.loadPersistedState();
    const todayIso = getLocalDateIso();

    // Recover unclosed prior session using native OS shutdown breadcrumb or last verified heartbeat
    if (
      this.activeSession &&
      this.activeSession.employee_id === employeeId &&
      this.activeSession.last_tick_ms > 0
    ) {
      const staleGapMs = Date.now() - this.activeSession.last_tick_ms;
      const lastOsEvt = await localDataService.loadItem<{ kind?: string; unix_ts?: number } | null>(
        'vcamp_last_os_event',
        null
      );
      if (lastOsEvt && (lastOsEvt.kind === 'shutdown' || lastOsEvt.kind === 'logout') && lastOsEvt.unix_ts) {
        const osTsMs = lastOsEvt.unix_ts * 1000;
        if (osTsMs >= this.activeSession.last_tick_ms) {
          this.enqueueEvent({
            event_uuid: uuid4(),
            session_uuid: this.activeSession.session_uuid,
            event_type: lastOsEvt.kind === 'logout' ? 'logout' : 'shutdown',
            event_timestamp: new Date(osTsMs).toISOString(),
            active_delta_seconds: 0,
            idle_delta_seconds: 0,
          });
          this.activeSession = null;
          await localDataService.saveItem('vcamp_last_os_event', null);
        }
      } else if (staleGapMs > 180_000 || this.activeSession.date_iso !== todayIso) {
        this.enqueueEvent({
          event_uuid: uuid4(),
          session_uuid: this.activeSession.session_uuid,
          event_type: 'crash_recovery',
          event_timestamp: new Date(this.activeSession.last_tick_ms).toISOString(),
          active_delta_seconds: 0,
          idle_delta_seconds: 0,
          metadata: { recovered_at: new Date().toISOString() },
        });
        this.activeSession = null;
      }
    }

    if (!this.activeSession || this.activeSession.employee_id !== employeeId) {
      this.activeSession = {
        session_uuid: uuid4(),
        employee_id: employeeId,
        date_iso: todayIso,
        last_tick_ms: Date.now(),
        is_idle: false,
        is_paused: false,
      };
      this.enqueueEvent({
        event_uuid: uuid4(),
        session_uuid: this.activeSession.session_uuid,
        event_type: 'startup',
        event_timestamp: new Date().toISOString(),
        active_delta_seconds: 0,
        idle_delta_seconds: 0,
      });
      this.persistSession();
    }

    await this.verifyCurrentDevice();
    await this.flushOfflineQueue();

    // Event-driven OS power & session listeners (Electron / Tauri)
    if (isDesktopApp() && !this.unlistenPower) {
      try {
        this.unlistenPower = await listenDesktopEvent<{ kind: string }>('vcamp:os-power-event', (payload) => {
          void this.handleOsPowerEvent(payload?.kind);
        });
      } catch {}
    }

    if (typeof window !== 'undefined' && !this.onlineHandler) {
      this.onlineHandler = () => {
        void this.flushOfflineQueue();
      };
      window.addEventListener('online', this.onlineHandler);
    }

    // Lightweight 30s heartbeat checking OS idle seconds
    if (!this.heartbeatTimer) {
      this.heartbeatTimer = setInterval(() => {
        void this.tickHeartbeat();
      }, 30_000);
    }

    // Sync queued events every 60s
    if (!this.syncTimer) {
      this.syncTimer = setInterval(() => {
        void this.flushOfflineQueue();
      }, 60_000);
    }
  }

  private async handleOsPowerEvent(kind?: string): Promise<void> {
    if (!this.activeSession || !kind) return;
    const nowIso = new Date().toISOString();

    if (kind === 'sleep' || kind === 'hibernate' || kind === 'lock') {
      await this.tickHeartbeat();
      this.activeSession.is_paused = kind !== 'lock';
      this.enqueueEvent({
        event_uuid: uuid4(),
        session_uuid: this.activeSession.session_uuid,
        event_type: kind === 'hibernate' ? 'hibernate' : kind === 'sleep' ? 'sleep' : 'lock',
        event_timestamp: nowIso,
        active_delta_seconds: 0,
        idle_delta_seconds: 0,
      });
      this.persistSession();
      void this.flushOfflineQueue();
    } else if (kind === 'resume' || kind === 'unlock' || kind === 'login') {
      this.activeSession.is_paused = false;
      this.activeSession.last_tick_ms = Date.now();
      this.enqueueEvent({
        event_uuid: uuid4(),
        session_uuid: this.activeSession.session_uuid,
        event_type: kind === 'unlock' ? 'unlock' : 'resume',
        event_timestamp: nowIso,
        active_delta_seconds: 0,
        idle_delta_seconds: 0,
      });
      this.persistSession();
      void this.flushOfflineQueue();
    } else if (kind === 'logout') {
      await this.shutdownSession('logout');
    } else if (kind === 'shutdown') {
      await this.shutdownSession('shutdown');
    }
  }

  private async tickHeartbeat(): Promise<void> {
    if (!this.activeSession || this.activeSession.is_paused) return;

    const nowMs = Date.now();
    const elapsedMs = nowMs - this.activeSession.last_tick_ms;

    // Detect silent OS sleep/standby where heartbeat timers were suspended (>3 min gap)
    if (elapsedMs > 180_000) {
      const gapStartIso = new Date(this.activeSession.last_tick_ms).toISOString();
      const gapEndIso = new Date(nowMs).toISOString();
      this.enqueueEvent({
        event_uuid: uuid4(),
        session_uuid: this.activeSession.session_uuid,
        event_type: 'sleep',
        event_timestamp: gapStartIso,
        active_delta_seconds: 0,
        idle_delta_seconds: 0,
        metadata: { reason: 'silent_suspend_gap' },
      });
      this.enqueueEvent({
        event_uuid: uuid4(),
        session_uuid: this.activeSession.session_uuid,
        event_type: 'resume',
        event_timestamp: gapEndIso,
        active_delta_seconds: 0,
        idle_delta_seconds: 0,
      });
      this.activeSession.last_tick_ms = nowMs;
      this.persistSession();
      return;
    }

    const deltaSec = Math.min(180, Math.max(1, Math.round(elapsedMs / 1000)));
    this.activeSession.last_tick_ms = nowMs;

    const osIdleSec = await get_system_idle_seconds();
    const currentlyIdle = osIdleSec >= IDLE_THRESHOLD_SEC;

    if (currentlyIdle && !this.activeSession.is_idle) {
      this.activeSession.is_idle = true;
      this.enqueueEvent({
        event_uuid: uuid4(),
        session_uuid: this.activeSession.session_uuid,
        event_type: 'idle_start',
        event_timestamp: new Date(nowMs).toISOString(),
        active_delta_seconds: 0,
        idle_delta_seconds: deltaSec,
      });
    } else if (!currentlyIdle && this.activeSession.is_idle) {
      this.activeSession.is_idle = false;
      this.enqueueEvent({
        event_uuid: uuid4(),
        session_uuid: this.activeSession.session_uuid,
        event_type: 'idle_end',
        event_timestamp: new Date(nowMs).toISOString(),
        active_delta_seconds: deltaSec,
        idle_delta_seconds: 0,
      });
    } else {
      this.enqueueEvent({
        event_uuid: uuid4(),
        session_uuid: this.activeSession.session_uuid,
        event_type: 'heartbeat',
        event_timestamp: new Date(nowMs).toISOString(),
        active_delta_seconds: currentlyIdle ? 0 : deltaSec,
        idle_delta_seconds: currentlyIdle ? deltaSec : 0,
      });
    }

    this.persistSession();
  }

  public enqueueEvent(evt: AttendanceQueueEvent): void {
    // Deduplicate event_uuid locally
    if (this.queue.some((q) => q.event_uuid === evt.event_uuid)) return;
    this.queue.push(evt);
    if (this.queue.length > 500) {
      this.queue = this.queue.slice(-500);
    }
    this.persistQueue();
  }

  public async flushOfflineQueue(): Promise<boolean> {
    if (this.syncInFlight || this.queue.length === 0) return true;
    const creds = this.getStoredCredentials();
    if (!creds || creds.employee_id !== this.employeeId) return false;
    if (typeof navigator !== 'undefined' && navigator.onLine === false) return false;

    const hw = await this.getDeviceIdentity();
    const batch = this.queue.slice(0, 100);
    this.syncInFlight = true;
    try {
      await apiClient.post('/attendance/sync', {
        device_registration_id: creds.device_registration_id,
        device_fingerprint_hash: hw.fingerprint_hash,
        device_secret: creds.device_secret,
        events: batch,
      });
      // Remove synced batch atomically
      const syncedIds = new Set(batch.map((b) => b.event_uuid));
      this.queue = this.queue.filter((q) => !syncedIds.has(q.event_uuid));
      this.persistQueue();
      return true;
    } catch {
      // Keep queued offline cleanly for next retry
      return false;
    } finally {
      this.syncInFlight = false;
    }
  }

  public async shutdownSession(reason: 'shutdown' | 'logout' = 'logout'): Promise<void> {
    if (this.activeSession) {
      this.enqueueEvent({
        event_uuid: uuid4(),
        session_uuid: this.activeSession.session_uuid,
        event_type: reason,
        event_timestamp: new Date().toISOString(),
        active_delta_seconds: 0,
        idle_delta_seconds: 0,
      });
      this.activeSession = null;
      this.persistSession();
      await this.flushOfflineQueue();
    }
    this.disposeTimersOnly();
  }

  private disposeTimersOnly(): void {
    if (this.heartbeatTimer) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
    if (this.syncTimer) {
      clearInterval(this.syncTimer);
      this.syncTimer = null;
    }
    this.unlistenPower?.();
    this.unlistenPower = null;
    if (this.onlineHandler && typeof window !== 'undefined') {
      window.removeEventListener('online', this.onlineHandler);
      this.onlineHandler = null;
    }
    this.started = false;
  }
}

export const attendanceService = new DesktopAttendanceService();
