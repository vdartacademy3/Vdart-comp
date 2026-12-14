const {
  app,
  BrowserWindow,
  Menu,
  Notification,
  Tray,
  dialog,
  ipcMain,
  nativeImage,
  powerMonitor,
  protocol,
  screen,
} = require('electron');
const fs = require('fs');
const path = require('path');

const { BackendManager, checkHealthOnce } = require('./backendManager.cjs');
const {
  NativeMovementRunner,
  deleteAppData,
  getAvailableMonitors,
  getDesktopBoundsForWindow,
  getDesktopWindows,
  getDeviceIdentity,
  getSystemIdleSeconds,
  getVirtualDesktopBounds,
  loadAppData,
  saveAppData,
} = require('./windowsNative.cjs');

// Register secure standard custom protocol before app.whenReady()
protocol.registerSchemesAsPrivileged([
  {
    scheme: 'app',
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: true,
      corsEnabled: true,
      stream: true,
    },
  },
]);

app.setAppUserModelId('com.vdart.companion.vcamp');
app.setName('VDart Companion');

if (process.env.VCAMP_USER_DATA_DIR) {
  app.setPath('userData', path.resolve(process.env.VCAMP_USER_DATA_DIR));
}

// Simple file + console logger
function createLogger() {
  const write = (level, msg) => {
    const line = `${new Date().toISOString()} [${level}] ${msg}\n`;
    try {
      const logDir = path.join(app.getPath('userData'), 'logs');
      fs.mkdirSync(logDir, { recursive: true });
      const logFile = path.join(logDir, 'vcamp_desktop.log');
      if (fs.existsSync(logFile) && fs.statSync(logFile).size > 2 * 1024 * 1024) {
        try {
          fs.renameSync(logFile, path.join(logDir, 'vcamp_desktop.1.log'));
        } catch {}
      }
      fs.appendFileSync(logFile, line, 'utf8');
    } catch {}
    if (level === 'ERROR') {
      console.error(line.trim());
    } else {
      console.log(line.trim());
    }
  };
  return {
    info: (m) => write('INFO', m),
    warn: (m) => write('WARN', m),
    error: (m) => write('ERROR', m),
  };
}

const logger = createLogger();

// Enforce single instance (second launch focuses existing companion window)
const singleLock = app.requestSingleInstanceLock();
if (!singleLock) {
  app.quit();
  process.exit(0);
}

let mainWindow = null;
let tray = null;
let backendManager = new BackendManager(logger);
let movementRunner = null;
let isQuitting = false;
let currentAlwaysOnTop = true;
let dragOffset = null;
let dragTimer = null;

function stopWindowDrag() {
  if (dragTimer) {
    clearInterval(dragTimer);
    dragTimer = null;
  }
  dragOffset = null;
}

function resolveIconPath() {
  const candidates = [
    path.join(process.resourcesPath || '', 'icons', 'icon.ico'),
    path.resolve(__dirname, '..', 'build', 'icon.ico'),
    path.resolve(__dirname, '..', 'src-tauri', 'icons', 'icon.ico'),
    path.resolve(__dirname, '..', 'build', 'icon.png'),
    path.resolve(__dirname, '..', 'src-tauri', 'icons', 'icon.png'),
  ];
  for (const p of candidates) {
    if (p && fs.existsSync(p)) return p;
  }
  return undefined;
}

const MIME_MAP = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.webp': 'image/webp',
  '.glb': 'model/gltf-binary',
  '.gltf': 'model/gltf+json',
  '.wasm': 'application/wasm',
  '.txt': 'text/plain; charset=utf-8',
};

function registerAppProtocol() {
  const distRoot = path.resolve(__dirname, '..', 'dist');
  protocol.handle('app', async (request) => {
    try {
      const parsed = new URL(request.url);
      let reqPath = decodeURIComponent(parsed.pathname || '/');
      if (reqPath === '/' || reqPath === '') {
        reqPath = '/index.html';
      }
      const normalizedRel = path.normalize(reqPath).replace(/^([/\\])+/, '');
      let fullPath = path.resolve(distRoot, normalizedRel);
      if (!fullPath.startsWith(distRoot)) {
        return new Response('Forbidden', { status: 403 });
      }
      if (!fs.existsSync(fullPath) || fs.statSync(fullPath).isDirectory()) {
        // Fallback only for root SPA route, never for missing binary/assets
        if (path.extname(fullPath)) {
          return new Response('Not Found', { status: 404 });
        }
        fullPath = path.join(distRoot, 'index.html');
      }
      const ext = path.extname(fullPath).toLowerCase();
      const contentType = MIME_MAP[ext] || 'application/octet-stream';
      const bytes = await fs.promises.readFile(fullPath);
      return new Response(bytes, {
        status: 200,
        headers: {
          'Content-Type': contentType,
          'Cache-Control': ext === '.html' ? 'no-cache' : 'public, max-age=3600',
        },
      });
    } catch (err) {
      logger.error(`Protocol handler error for ${request.url}: ${err.message}`);
      return new Response('Internal Error', { status: 500 });
    }
  });
}

function showWindowAndFocus(emitOpenChannel) {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
  mainWindow.webContents.send('vcamp:companion-visibility', { visible: true });
  if (emitOpenChannel) {
    mainWindow.webContents.send(emitOpenChannel, {});
  }
}

function rebuildTrayMenu() {
  if (!tray) return;
  let autoLaunch = false;
  try {
    autoLaunch = Boolean(app.getLoginItemSettings().openAtLogin);
  } catch {}

  const menu = Menu.buildFromTemplate([
    {
      label: mainWindow && mainWindow.isVisible() ? 'Hide VCamp Companion' : 'Show VCamp Companion',
      click: () => {
        if (!mainWindow || mainWindow.isDestroyed()) return;
        if (mainWindow.isVisible()) {
          movementRunner && movementRunner.stop(true);
          mainWindow.hide();
          mainWindow.webContents.send('vcamp:companion-visibility', { visible: false });
        } else {
          showWindowAndFocus();
        }
        rebuildTrayMenu();
      },
    },
    {
      label: 'Open Workspace & Dashboard',
      click: () => showWindowAndFocus('vcamp:open-dashboard'),
    },
    {
      label: 'Desktop Settings',
      click: () => showWindowAndFocus('vcamp:open-settings'),
    },
    { type: 'separator' },
    {
      label: 'Start with Windows',
      type: 'checkbox',
      checked: autoLaunch,
      click: (item) => {
        const enabled = Boolean(item.checked);
        try {
          app.setLoginItemSettings({
            openAtLogin: enabled,
            path: process.execPath,
            args: ['--minimized'],
          });
        } catch {}
        if (mainWindow && !mainWindow.isDestroyed()) {
          mainWindow.webContents.send('vcamp:autostart-changed', { enabled });
        }
        rebuildTrayMenu();
      },
    },
    { type: 'separator' },
    {
      label: 'Quit VDart Companion',
      click: () => {
        void gracefulQuit();
      },
    },
  ]);
  tray.setContextMenu(menu);
}

function setupTray() {
  const iconPath = resolveIconPath();
  const image = iconPath ? nativeImage.createFromPath(iconPath) : nativeImage.createEmpty();
  tray = new Tray(image);
  tray.setToolTip('VDart Companion (VCamp)');
  tray.on('double-click', () => {
    showWindowAndFocus();
    rebuildTrayMenu();
  });
  rebuildTrayMenu();
}

function createMainWindow(backendApiUrl, startMinimized) {
  const primary = screen.getPrimaryDisplay();
  const work = primary.workArea;
  const initW = 540;
  const initH = 620;
  const initX = Math.round(work.x + (work.width - initW) / 2);
  const initY = Math.round(work.y + (work.height - initH) / 2);

  const win = new BrowserWindow({
    title: 'VDart Companion (VCamp)',
    icon: resolveIconPath(),
    width: initW,
    height: initH,
    minWidth: 180,
    minHeight: 200,
    x: initX,
    y: initY,
    transparent: true,
    frame: false,
    hasShadow: false,
    resizable: true,
    alwaysOnTop: currentAlwaysOnTop,
    skipTaskbar: false,
    show: false,
    backgroundColor: '#00000000',
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      allowRunningInsecureContent: false,
      additionalArguments: [
        `--vcamp-backend-url=${backendApiUrl}`,
        `--vcamp-app-version=${app.getVersion()}`,
      ],
    },
  });

  // Throttle background rendering timers when minimized or hidden to tray
  win.webContents.setBackgroundThrottling(true);

  // Never spawn external Chromium/Edge windows or navigate off-origin
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  win.webContents.on('will-navigate', (event, targetUrl) => {
    const allowed =
      targetUrl.startsWith('app://vcamp') || targetUrl.startsWith('http://127.0.0.1:1420');
    if (!allowed) {
      logger.warn(`Blocked external navigation attempt to: ${targetUrl}`);
      event.preventDefault();
    }
  });

  win.on('moved', () => {
    if (!win.isDestroyed()) {
      const b = win.getBounds();
      win.webContents.send('vcamp:window-moved', { x: b.x, y: b.y });
    }
  });

  win.on('maximize', () => {
    if (!win.isDestroyed()) {
      win.webContents.send('vcamp:window-maximized-changed', { maximized: true });
    }
  });

  win.on('unmaximize', () => {
    if (!win.isDestroyed()) {
      win.webContents.send('vcamp:window-maximized-changed', { maximized: false });
    }
  });

  win.on('close', (event) => {
    if (!isQuitting) {
      event.preventDefault();
      movementRunner && movementRunner.stop(true);
      win.hide();
      win.webContents.send('vcamp:companion-visibility', { visible: false });
      rebuildTrayMenu();
    }
  });

  const devUrl = process.env.VCAMP_ELECTRON_DEV_URL;
  if (devUrl && !app.isPackaged) {
    void win.loadURL(devUrl);
  } else {
    void win.loadURL('app://vcamp/index.html');
  }

  win.once('ready-to-show', () => {
    if (!startMinimized) {
      win.show();
      win.focus();
    }
  });

  return win;
}

function setupPowerAndSessionEvents() {
  const recordAndForward = (kind) => {
    logger.info(`OS power/session event: ${kind}`);
    try {
      saveAppData(
        'vcamp_last_os_event',
        JSON.stringify({ kind, unix_ts: Math.floor(Date.now() / 1000) })
      );
    } catch {}
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send('vcamp:os-power-event', { kind });
    }
  };

  powerMonitor.on('suspend', () => recordAndForward('sleep'));
  powerMonitor.on('resume', () => recordAndForward('resume'));
  powerMonitor.on('lock-screen', () => recordAndForward('lock'));
  powerMonitor.on('unlock-screen', () => recordAndForward('unlock'));
  powerMonitor.on('shutdown', () => {
    recordAndForward('shutdown');
    void gracefulQuit();
  });
}

function registerIpcHandlers() {
  const handle = (name, fn) => {
    ipcMain.handle(`vcamp:${name}`, async (_event, payload = {}) => fn(payload || {}));
  };

  handle('get_app_data_dir', () => path.join(app.getPath('userData'), 'vcamp_data'));
  handle('save_app_data', ({ key, payload }) => saveAppData(key, payload));
  handle('load_app_data', ({ key }) => loadAppData(key));
  handle('delete_app_data', ({ key }) => deleteAppData(key));

  handle('get_autostart_enabled', () => {
    try {
      return Boolean(app.getLoginItemSettings().openAtLogin);
    } catch {
      return false;
    }
  });

  handle('set_autostart_enabled', ({ enabled }) => {
    const val = Boolean(enabled);
    try {
      app.setLoginItemSettings({ openAtLogin: val, path: process.execPath, args: ['--minimized'] });
      rebuildTrayMenu();
      return Boolean(app.getLoginItemSettings().openAtLogin);
    } catch {
      return val;
    }
  });

  handle('hide_companion', () => {
    movementRunner && movementRunner.stop(true);
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.hide();
      mainWindow.webContents.send('vcamp:companion-visibility', { visible: false });
      rebuildTrayMenu();
    }
  });

  handle('show_companion', () => {
    showWindowAndFocus();
    rebuildTrayMenu();
  });

  handle('restore_and_focus_companion', () => {
    showWindowAndFocus();
    rebuildTrayMenu();
  });

  handle('toggle_companion', () => {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    if (mainWindow.isVisible()) {
      mainWindow.hide();
      mainWindow.webContents.send('vcamp:companion-visibility', { visible: false });
    } else {
      showWindowAndFocus();
    }
    rebuildTrayMenu();
  });

  handle('minimize_window', () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.minimize();
    }
  });

  handle('toggle_maximize_window', () => {
    if (!mainWindow || mainWindow.isDestroyed()) return false;
    if (mainWindow.isMaximized()) {
      mainWindow.unmaximize();
      return false;
    }
    mainWindow.maximize();
    return true;
  });

  handle('is_window_maximized', () => {
    return Boolean(mainWindow && !mainWindow.isDestroyed() && mainWindow.isMaximized());
  });

  handle('set_always_on_top', ({ enabled }) => {
    currentAlwaysOnTop = Boolean(enabled);
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.setAlwaysOnTop(currentAlwaysOnTop, 'screen-saver');
    }
    return currentAlwaysOnTop;
  });

  handle('set_click_through', ({ enabled }) => {
    const val = Boolean(enabled);
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.setIgnoreMouseEvents(val, { forward: true });
    }
    return val;
  });

  handle('set_animation_paused', ({ paused }) => {
    const val = Boolean(paused);
    movementRunner && movementRunner.setPaused(val);
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send(val ? 'vcamp:pause-animation' : 'vcamp:resume-animation', {
        paused: val,
      });
    }
    return val;
  });

  handle('open_dashboard', () => {
    showWindowAndFocus('vcamp:open-dashboard');
  });

  handle('exit_vcamp', () => {
    void gracefulQuit();
  });

  handle('start_window_drag', () => {
    stopWindowDrag();
    if (!mainWindow || mainWindow.isDestroyed() || mainWindow.isMaximized()) return;
    const cursor = screen.getCursorScreenPoint();
    const b = mainWindow.getBounds();
    dragOffset = { dx: cursor.x - b.x, dy: cursor.y - b.y };
    const startedAt = Date.now();
    dragTimer = setInterval(() => {
      if (!dragOffset || !mainWindow || mainWindow.isDestroyed() || Date.now() - startedAt > 15000) {
        stopWindowDrag();
        return;
      }
      const pt = screen.getCursorScreenPoint();
      mainWindow.setPosition(Math.round(pt.x - dragOffset.dx), Math.round(pt.y - dragOffset.dy));
    }, 16);
  });

  handle('end_window_drag', () => {
    stopWindowDrag();
  });

  handle('update_window_layout', ({ width, height, center }) => {
    if (!mainWindow || mainWindow.isDestroyed() || mainWindow.isMaximized()) return;
    const w = Math.max(160, Math.round(Number(width) || 300));
    const h = Math.max(180, Math.round(Number(height) || 300));
    const curBounds = mainWindow.getBounds();
    const disp = screen.getDisplayMatching(curBounds);
    const area = disp.workArea;

    mainWindow.setSize(w, h);
    if (center || (w > 700 && h > 550)) {
      const tx = Math.round(area.x + Math.max(0, area.width - w) / 2);
      const ty = Math.round(area.y + Math.max(0, area.height - h) / 2);
      mainWindow.setPosition(tx, ty);
    } else {
      const maxX = Math.max(area.x + 8, area.x + area.width - w - 8);
      const maxY = Math.max(area.y + 8, area.y + area.height - h - 8);
      const tx = Math.max(area.x + 8, Math.min(curBounds.x, maxX));
      const ty = Math.max(area.y + 8, Math.min(curBounds.y, maxY));
      mainWindow.setPosition(tx, ty);
    }
  });

  handle('get_desktop_bounds', () => getDesktopBoundsForWindow(mainWindow));
  handle('get_available_monitors', () => getAvailableMonitors());
  handle('get_virtual_desktop_bounds', () => getVirtualDesktopBounds());
  handle('get_desktop_windows', () => getDesktopWindows());

  handle('get_window_position', () => {
    if (!mainWindow || mainWindow.isDestroyed()) return [24, 700];
    const b = mainWindow.getBounds();
    return [b.x, b.y];
  });

  handle('set_window_position', ({ x, y }) => {
    if (!mainWindow || mainWindow.isDestroyed() || mainWindow.isMaximized()) return;
    mainWindow.setPosition(Math.round(Number(x) || 0), Math.round(Number(y) || 0));
  });

  handle('get_cursor_position', () => {
    const pt = screen.getCursorScreenPoint();
    return [pt.x, pt.y];
  });

  // Native smooth desktop movement controls
  handle('start_native_walk', (p) =>
    movementRunner.walkOrRun({ mode: 'walk', direction: p.direction, speed: p.speed, boundary: p.boundary })
  );
  handle('start_native_run', (p) =>
    movementRunner.walkOrRun({ mode: 'run', direction: p.direction, speed: p.speed, boundary: p.boundary })
  );
  handle('start_native_vertical_walk', (p) =>
    movementRunner.walkOrRun({ mode: 'vertical', dx: 0, dy: p.direction, speed: p.speed, boundary: p.boundary })
  );
  handle('start_native_diagonal_walk', (p) =>
    movementRunner.walkOrRun({
      mode: 'diagonal',
      dx: p.dx,
      dy: p.dy,
      direction: p.dx,
      speed: p.speed,
      boundary: p.boundary,
    })
  );
  handle('start_native_wander', (p) => movementRunner.wander({ speed: p.speed, boundary: p.boundary }));
  handle('start_native_follow_cursor', (p) =>
    movementRunner.followCursor({ standoff: p.standoffPx ?? p.standoff_px, speed: p.speed })
  );
  handle('start_native_jump', (p) =>
    movementRunner.jump({ peakHeight: p.peakHeight ?? p.peak_height, durationMs: p.durationMs ?? p.duration_ms })
  );
  handle('start_native_circle', (p) =>
    movementRunner.circle({ radius: p.radius, durationMs: p.durationMs ?? p.duration_ms })
  );
  handle('move_robot_to', (p) => movementRunner.moveTo(p.x, p.y, p.durationMs ?? p.duration_ms));
  handle('move_robot_relative', (p) => {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    const b = mainWindow.getBounds();
    movementRunner.moveTo(b.x + (Number(p.dx) || 0), b.y + (Number(p.dy) || 0), p.durationMs ?? p.duration_ms);
  });
  handle('move_robot_to_edge', (p) => {
    const mon = getDesktopBoundsForWindow(mainWindow);
    const b = mainWindow && !mainWindow.isDestroyed() ? mainWindow.getBounds() : { x: 24, y: 700, width: 200, height: 260 };
    const edge = String(p.edge || 'right').toLowerCase();
    let tx = b.x;
    let ty = b.y;
    if (edge === 'left') tx = mon.x + 12;
    else if (edge === 'right') tx = mon.x + mon.width - b.width - 12;
    else if (edge === 'top') ty = mon.y + 12;
    else if (edge === 'bottom') ty = mon.y + mon.height - b.height - 12;
    movementRunner.moveTo(tx, ty, 500);
  });
  handle('move_robot_home', () => {
    const mon = getDesktopBoundsForWindow(mainWindow);
    const b = mainWindow && !mainWindow.isDestroyed() ? mainWindow.getBounds() : { width: 200, height: 260 };
    movementRunner.moveTo(mon.x + 24, mon.y + mon.height - b.height - 16, 600);
  });
  handle('stop_native_movement', () => movementRunner.stop());

  // Attendance & hardware diagnostics
  handle('get_device_identity', () => getDeviceIdentity());
  handle('get_system_idle_seconds', () => getSystemIdleSeconds());
  handle('show_desktop_notification', ({ title, body }) => {
    try {
      if (Notification.isSupported()) {
        const n = new Notification({
          title: String(title || 'VDart Companion'),
          body: String(body || ''),
          icon: resolveIconPath(),
        });
        n.on('click', () => showWindowAndFocus());
        n.show();
      }
    } catch {}
  });
  handle('get_runtime_diagnostics', async () => {
    const status = backendManager.getStatus();
    const health = status.port ? await checkHealthOnce(status.port) : { ok: false };
    const mem = process.memoryUsage();
    const cpu = process.getCPUUsage();
    const appMetrics = app.getAppMetrics().map((m) => ({
      type: m.type,
      pid: m.pid,
      cpuPercent: Number((m.cpu?.percentCPUUsage || 0).toFixed(2)),
      workingSetMB: Number(((m.memory?.workingSetSize || 0) / 1024).toFixed(2)),
    }));
    return {
      appVersion: app.getVersion(),
      userDataDir: app.getPath('userData'),
      logsDir: path.join(app.getPath('userData'), 'logs'),
      backend: { ...status, healthy: Boolean(health.ok) },
      mainProcess: {
        rssMB: Number((mem.rss / 1048576).toFixed(2)),
        heapUsedMB: Number((mem.heapUsed / 1048576).toFixed(2)),
        cpuPercent: Number((cpu.percentCPUUsage || 0).toFixed(2)),
      },
      processes: appMetrics,
    };
  });
  handle('restart_backend_service', async () => {
    await backendManager.stop();
    const url = await backendManager.start();
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send('vcamp:backend-status', { apiBaseUrl: url, healthy: true });
    }
    return url;
  });
}

async function gracefulQuit() {
  if (isQuitting) return;
  isQuitting = true;
  logger.info('Shutting down VDart Companion...');
  try {
    movementRunner && movementRunner.stop(true);
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send('vcamp:cleanup-before-exit', {});
      await new Promise((r) => setTimeout(r, 250));
    }
  } catch {}
  try {
    await backendManager.stop();
  } catch {}
  try {
    tray && tray.destroy();
    tray = null;
  } catch {}
  app.exit(0);
}

app.on('second-instance', () => {
  showWindowAndFocus();
  rebuildTrayMenu();
});

app.on('before-quit', () => {
  if (!isQuitting) {
    isQuitting = true;
    void backendManager.stop();
  }
});

app.on('window-all-closed', () => {
  // Keep alive in system tray unless user explicitly quits
});

app.whenReady().then(async () => {
  registerAppProtocol();
  registerIpcHandlers();
  setupPowerAndSessionEvents();

  let backendApiUrl = '';
  try {
    backendApiUrl = await backendManager.start();
  } catch (err) {
    logger.error(`Initial backend startup failed: ${err.message}`);
    dialog.showErrorBox(
      'VDart Companion Startup Error',
      `The bundled backend service failed to start.\n\n${err.message}\n\nPlease check logs in:\n${path.join(
        app.getPath('userData'),
        'logs'
      )}`
    );
    await backendManager.stop();
    app.exit(1);
    return;
  }

  const startMinimized = process.argv.includes('--minimized');
  mainWindow = createMainWindow(backendApiUrl, startMinimized);
  movementRunner = new NativeMovementRunner(() => mainWindow);
  setupTray();

  logger.info(`VDart Companion started cleanly (backend=${backendApiUrl}, packaged=${app.isPackaged})`);
});
