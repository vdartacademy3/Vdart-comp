/**
 * Playwright E2E Verification for PROMPT 10 Section 9 (Monitoring Dashboard Accuracy).
 * Starts isolated backend (:8026) and Vite frontend (:4174), generates controlled traffic + 429s,
 * logs into Admin Portal -> System Performance & API Monitoring, and verifies displayed UI metrics
 * match live /api/system/performance JSON values.
 */
import { createRequire } from 'node:module';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import assert from 'node:assert/strict';

const require = createRequire(import.meta.url);
const playwrightCandidates = [
  'playwright',
  path.join(process.env.LOCALAPPDATA || '', 'npm-cache', '_npx', 'e41f203b7505f1fb', 'node_modules', 'playwright'),
];
let pw = null;
for (const c of playwrightCandidates) {
  try {
    pw = require(c);
    break;
  } catch {}
}
if (!pw) throw new Error('Playwright package not found.');

const { chromium } = pw;
const ROOT = path.resolve(import.meta.dirname, '..');
const BACKEND_DIR = path.join(ROOT, 'backend');
const DASHBOARD_DIR = path.join(ROOT, 'dashboard');
const API_PORT = 8026;
const UI_PORT = 4174;
const API_BASE = `http://127.0.0.1:${API_PORT}/api`;
const UI_BASE = `http://127.0.0.1:${UI_PORT}`;

const CHROME_PATH = fs.existsSync('C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe')
  ? 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'
  : 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';

async function waitForHttpOk(url, timeoutMs = 30000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const r = await fetch(url);
      if (r.ok) return;
    } catch {}
    await new Promise((res) => setTimeout(res, 350));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

async function apiJson(url, opts = {}) {
  const res = await fetch(url, opts);
  const text = await res.text();
  let body = null;
  try { body = text ? JSON.parse(text) : null; } catch {}
  return { status: res.status, body };
}

async function run() {
  const tmpDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'vcamp_p10_e2e_'));
  const backendProc = spawn(
    'python',
    ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(API_PORT)],
    {
      cwd: BACKEND_DIR,
      env: {
        ...process.env,
        VCAMP_DATA_DIR: tmpDataDir,
        VCAMP_USE_LOCAL_DEV_DB: '0',
        VCAMP_ENABLE_DEMO_ACCOUNTS: '0',
        VCAMP_CORS_ORIGINS: UI_BASE,
      },
      stdio: 'pipe',
    },
  );
  const frontendProc = spawn(
    'cmd.exe',
    ['/c', 'npx.cmd', 'vite', '--host', '127.0.0.1', '--port', String(UI_PORT), '--strictPort'],
    {
      cwd: DASHBOARD_DIR,
      env: { ...process.env, VITE_API_BASE_URL: API_BASE },
      stdio: 'ignore',
    },
  );

  let browser = null;
  try {
    await waitForHttpOk(`${API_BASE}/system/health`);
    await waitForHttpOk(UI_BASE);

    const reg = await apiJson(`${API_BASE}/auth/register`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        email: 'p10uiadmin@example.com',
        username: 'p10.ui.admin',
        full_name: 'Prompt 10 UI Admin',
        password: 'StrongPassword@123',
        employee_code: 'P10-UI-01',
        department: 'Engineering',
      }),
    });
    assert.equal(reg.status, 200);
    const hdr = {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${reg.body.access_token}`,
    };

    // Add a tight endpoint rule so we deliberately trigger HTTP 429 events visible in UI
    const ruleRes = await apiJson(`${API_BASE}/system/rate-limits`, {
      method: 'PUT',
      headers: hdr,
      body: JSON.stringify({
        tier: 'endpoint:/api/employees',
        scope_type: 'endpoint',
        scope_key: '/api/employees',
        max_requests: 2,
        window_seconds: 60,
        rps_limit: 0,
        is_enabled: true,
        description: 'qa_ui_e2e_emp_limit',
      }),
    });
    assert.equal(ruleRes.status, 200);

    for (let i = 0; i < 6; i++) {
      await fetch(`${API_BASE}/employees?page=1&limit=5`, { headers: hdr });
    }
    // Also generate one 401 and 15 valid health calls
    await fetch(`${API_BASE}/auth/me`);
    for (let i = 0; i < 10; i++) {
      await fetch(`${API_BASE}/system/health`);
    }

    const perfBefore = await apiJson(`${API_BASE}/system/performance`, { headers: hdr });
    assert.equal(perfBefore.status, 200);
    assert.ok(perfBefore.body.traffic.total_requests >= 15);
    assert.ok(perfBefore.body.traffic.rate_limited_429 >= 3);
    assert.ok(perfBefore.body.latency_ms.min >= 0);

    browser = await chromium.launch({
      executablePath: fs.existsSync(CHROME_PATH) ? CHROME_PATH : undefined,
      headless: true,
    });
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await context.newPage();

    const errors = [];
    page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));

    await page.goto(`${UI_BASE}/admin`, { waitUntil: 'networkidle' });
    await page.getByTestId('login-option-admin').waitFor({ state: 'visible', timeout: 10000 });
    await page.getByTestId('login-option-admin').click();
    await page.locator('input[placeholder="admin"]').fill('p10.ui.admin');
    await page.locator('input[type="password"]').fill('StrongPassword@123');
    await page.getByTestId('login-submit-btn').click();

    await page.waitForSelector('text=Live RPM', { timeout: 15000 });
    await page.waitForSelector('text=Latency (P50 / P95 / P99)', { timeout: 10000 });
    await page.waitForSelector('text=Errors & Rate Limits', { timeout: 10000 });

    // Click Refresh right before comparing UI values against live API snapshot
    const perfRespPromise = page.waitForResponse(
      (r) => r.url().includes('/api/system/performance') && r.status() === 200,
    );
    await page.locator('button[title="Refresh Telemetry"]').click();
    const perfResp = await perfRespPromise;
    const livePerf = await perfResp.json();
    await page.waitForTimeout(300);

    const bodyText = await page.innerText('body');
    assert.ok(bodyText.includes(`Min: ${livePerf.latency_ms.min} ms`), `Missing Min latency ${livePerf.latency_ms.min}`);
    assert.ok(bodyText.includes(`Avg: ${livePerf.latency_ms.avg} ms`), `Missing Avg latency ${livePerf.latency_ms.avg}`);
    assert.ok(bodyText.includes(`Max: ${livePerf.latency_ms.max} ms`), `Missing Max latency ${livePerf.latency_ms.max}`);
    assert.ok(bodyText.includes(`${livePerf.latency_ms.p50} / ${livePerf.latency_ms.p95} / ${livePerf.latency_ms.p99} ms`), 'Missing P50/P95/P99');
    assert.ok(bodyText.includes(`OK: ${livePerf.traffic.successful_requests}`), `Missing OK count ${livePerf.traffic.successful_requests}`);
    assert.ok(bodyText.includes(`429: ${livePerf.traffic.rate_limited_429}`), `Missing 429 count ${livePerf.traffic.rate_limited_429}`);
    assert.ok(bodyText.includes('/api/employees'), 'Custom rule scope missing in UI');
    assert.ok(bodyText.includes('/api/system/health'), 'Endpoint breakdown missing /api/system/health');
    assert.equal(errors.length, 0, `Browser errors: ${errors.join('; ')}`);

    console.log(JSON.stringify({
      status: 'PASS',
      verified_snapshot: {
        total_requests: livePerf.traffic.total_requests,
        successful_requests: livePerf.traffic.successful_requests,
        successful_pct: livePerf.traffic.successful_pct,
        failed_requests: livePerf.traffic.failed_requests,
        failed_pct: livePerf.traffic.failed_pct,
        rate_limited_429: livePerf.traffic.rate_limited_429,
        rate_limited_pct: livePerf.traffic.rate_limited_pct,
        rpm_1m: livePerf.traffic.rpm_1m,
        rps_10s: livePerf.traffic.rps_10s,
        latency_ms: livePerf.latency_ms,
        active_requests: livePerf.traffic.active_requests,
        endpoint_count: livePerf.top_endpoints.length,
      },
    }, null, 2));
  } finally {
    if (browser) await browser.close().catch(() => {});
    if (process.platform === 'win32') {
      const { execSync } = await import('node:child_process');
      if (backendProc.pid) try { execSync(`taskkill /PID ${backendProc.pid} /T /F`, { stdio: 'ignore' }); } catch {}
      if (frontendProc.pid) try { execSync(`taskkill /PID ${frontendProc.pid} /T /F`, { stdio: 'ignore' }); } catch {}
    } else {
      backendProc.kill('SIGTERM');
      frontendProc.kill('SIGTERM');
    }
    await new Promise((r) => setTimeout(r, 300));
    try { fs.rmSync(tmpDataDir, { recursive: true, force: true }); } catch {}
  }
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
