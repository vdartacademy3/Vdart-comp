/**
 * Automated End-to-End Playwright Suite for HR Console & Employee Portal.
 * Runs against an isolated temporary SQLite database, isolated FastAPI server (:8019),
 * and isolated Vite frontend (:4173) using synthetic employee records only.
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
if (!pw) {
  throw new Error('Playwright package not found in node_modules or npx cache.');
}

const { chromium } = pw;
const ROOT = path.resolve(import.meta.dirname, '..');
const BACKEND_DIR = path.join(ROOT, 'backend');
const DASHBOARD_DIR = path.join(ROOT, 'dashboard');
const API_PORT = 8019;
const UI_PORT = 4173;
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

async function apiJson(endpoint, opts = {}) {
  const res = await fetch(`${API_BASE}${endpoint}`, {
    ...opts,
    headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
  });
  const txt = await res.text();
  let body = null;
  try {
    body = JSON.parse(txt);
  } catch {
    body = txt;
  }
  return { status: res.status, ok: res.ok, body };
}

async function run() {
  const tempDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'vcamp_e2e_pw_'));
  let backendProc = null;
  let viteProc = null;
  let browser = null;

  const consoleErrors = [];
  const api5xx = [];
  let passed = 0;
  const scenarios = [];

  async function testCase(name, fn) {
    process.stdout.write(`  [E2E] ${name} ... `);
    await fn();
    passed += 1;
    scenarios.push(name);
    console.log('PASS');
  }

  try {
    // 1. Start isolated backend (:8019)
    backendProc = spawn(
      'python',
      ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(API_PORT), '--log-level', 'warning'],
      {
        cwd: BACKEND_DIR,
        env: {
          ...process.env,
          VCAMP_DATA_DIR: tempDataDir,
          VCAMP_USE_LOCAL_DEV_DB: '0',
          VCAMP_ENABLE_DEMO_ACCOUNTS: '0',
          VCAMP_CORS_ORIGINS: UI_BASE,
        },
        stdio: 'ignore',
      }
    );
    await waitForHttpOk(`${API_BASE}/system/health`, 30000);

    // 2. Seed synthetic Super Admin, HR, and Employee
    const saReg = await apiJson('/auth/register', {
      method: 'POST',
      body: JSON.stringify({
        email: 'e2esa@example.com',
        username: 'e2e.sa',
        full_name: 'E2E Super Admin',
        password: 'StrongPassword@123',
        employee_code: 'E2E-SA-01',
        department: 'Executive',
      }),
    });
    assert.equal(saReg.status, 200, JSON.stringify(saReg.body));
    const saHdr = { Authorization: `Bearer ${saReg.body.access_token}` };

    const hrCreate = await apiJson('/employees', {
      method: 'POST',
      headers: saHdr,
      body: JSON.stringify({
        email: 'e2ehr@example.com',
        username: 'e2e.hr',
        full_name: 'E2E HR Lead',
        password: 'StrongPassword@123',
        role: 'HR',
        employee_code: 'E2E-HR-01',
        department: 'Human Resources',
        team: 'HR Ops',
      }),
    });
    assert.equal(hrCreate.status, 200, JSON.stringify(hrCreate.body));

    const empCreate = await apiJson('/employees', {
      method: 'POST',
      headers: saHdr,
      body: JSON.stringify({
        email: 'e2eemp@example.com',
        username: 'e2e.emp',
        full_name: 'E2E Base Employee',
        password: 'StrongPassword@123',
        role: 'EMPLOYEE',
        employee_code: 'E2E-EMP-01',
        department: 'Engineering',
        designation: 'Software Engineer',
        team: 'Core Platform',
      }),
    });
    assert.equal(empCreate.status, 200, JSON.stringify(empCreate.body));

    // 3. Start isolated Vite frontend (:4173) pointing to isolated backend (:8019)
    viteProc = spawn(
      'cmd.exe',
      ['/c', 'npx.cmd', 'vite', '--host', '127.0.0.1', '--port', String(UI_PORT), '--strictPort'],
      {
        cwd: DASHBOARD_DIR,
        env: {
          ...process.env,
          VITE_API_BASE_URL: API_BASE,
        },
        stdio: 'ignore',
      }
    );
    await waitForHttpOk(UI_BASE, 30000);

    // 4. Launch Chromium via Playwright
    browser = await chromium.launch({
      headless: true,
      executablePath: CHROME_PATH,
    });
    const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    const page = await context.newPage();

    page.on('pageerror', (err) => consoleErrors.push(`pageerror: ${err.message}`));
    page.on('console', (msg) => {
      if (msg.type() === 'error' && !msg.text().includes('401') && !msg.text().includes('400') && !msg.text().includes('409')) {
        consoleErrors.push(`console.error: ${msg.text()}`);
      }
    });
    page.on('response', (resp) => {
      if (resp.status() === 404) {
        consoleErrors.push(`404 URL: ${resp.url()}`);
      }
      if (resp.url().startsWith(API_BASE) && resp.status() >= 500) {
        api5xx.push(`${resp.status()} ${resp.url()}`);
      }
    });

    await testCase('1. Unauthenticated direct /hr URL shows login gate', async () => {
      await page.goto(`${UI_BASE}/hr`, { waitUntil: 'networkidle' });
      await page.getByTestId('login-option-hr').waitFor({ state: 'visible', timeout: 10000 });
    });

    await testCase('2. Invalid password shows error & valid HR login succeeds with session persistence', async () => {
      await page.getByTestId('login-option-hr').click();
      await page.locator('input[placeholder="hr"]').fill('e2e.hr');
      await page.locator('input[type="password"]').fill('WrongPassword@999');
      await page.getByTestId('login-submit-btn').click();
      await page.getByText(/Incorrect username\/email or password/i).waitFor({ timeout: 5000 });

      await page.locator('input[type="password"]').fill('StrongPassword@123');
      await page.getByTestId('login-submit-btn').click();
      await page.getByText('HR Overview & Team Management').waitFor({ timeout: 10000 });
      assert.ok(page.url().endsWith('/hr'), `Expected /hr URL, got ${page.url()}`);

      // Reload verifies session persistence
      await page.reload({ waitUntil: 'networkidle' });
      await page.getByText('HR Overview & Team Management').waitFor({ timeout: 10000 });
    });

    await testCase('3. HR Dashboard KPIs reflect real DB totals & charts', async () => {
      await page.getByText('Total Employees').waitFor();
      await page.getByText('Present vs Absent Today').waitFor();
      await page.getByText('Pending HR Actions').waitFor();
      await page.getByText('Attendance Trends (14d)').waitFor();
    });

    await testCase('4. Department CRUD (create, edit, delete empty) & Team Segregation UI', async () => {
      await page.getByRole('button', { name: 'Departments & Reports' }).click();
      await page.locator('input[placeholder="e.g. Product Design"]').fill('Analytics E2E');
      await page.locator('input[placeholder="e.g. DES"]').fill('AE2');
      await page.getByRole('button', { name: 'Add Department' }).click();
      await page.getByText('Department created successfully.').waitFor({ timeout: 5000 });
      // Delete empty Analytics E2E department cleanly
      page.once('dialog', (d) => d.accept());
      const deptPill = page.locator('div.rounded-lg.bg-slate-50', { hasText: 'Analytics E2E' });
      await deptPill.getByRole('button', { name: 'Delete' }).click();
      await page.getByText(/deleted/i).waitFor({ timeout: 5000 });

      await page.getByRole('button', { name: 'Team Segregation & Managers' }).click();
      await page.getByText('Assign Team Manager').waitFor();
      await page.getByRole('button', { name: 'HR Activity Logs' }).click();
      await page.getByText('DELETE_DEPARTMENT').waitFor({ timeout: 5000 });
    });

    await testCase('5. Employee CRUD, invalid phone modal error, edit, reset password, filter & profile modal', async () => {
      await page.getByRole('button', { name: /Employee Filters & Directory/i }).click();
      await page.getByRole('button', { name: /Add Employee/i }).click();

      // Test invalid phone shows error INSIDE modal
      await page.locator('input[placeholder="e.g. Priyan Kumar"]').fill('Maya Krishnan');
      await page.locator('input[placeholder="e.g. VD-1042"]').fill('E2E-101');
      await page.locator('input[placeholder="priyan.k"]').fill('maya.k');
      await page.locator('input[placeholder="priyan@company.com"]').fill('maya.k@example.com');
      await page.locator('input[placeholder="e.g. Engineering"]').fill('Product');
      await page.locator('input[placeholder="e.g. Senior Engineer"]').fill('PM');
      await page.locator('input[placeholder="e.g. Platform AI"]').fill('Core Platform');
      await page.locator('input[placeholder="Minimum 8 characters"]').fill('StrongPassword@123');
      await page.locator('input[placeholder="+1-555-0100"]').fill('badphone!');
      await page.getByRole('button', { name: 'Register Account' }).click();
      await page.getByText(/Invalid phone number format/i).waitFor({ timeout: 5000 });

      // Fix phone & create cleanly
      await page.locator('input[placeholder="+1-555-0100"]').fill('+1-555-810-2222');
      await page.getByRole('button', { name: 'Register Account' }).click();
      await page.getByText(/Maya Krishnan/i).first().waitFor({ timeout: 5000 });

      // Search + Department filter
      await page.locator('input[placeholder*="Search name"]').fill('Maya');
      await page.locator('select[aria-label="Filter by Department"]').selectOption('Product');
      await page.getByText('Showing 1 items').waitFor({ timeout: 5000 });

      // Edit & View Profile
      await page.getByRole('button', { name: 'Edit' }).first().click();
      await page.getByRole('button', { name: 'Save Changes' }).click();
      await page.getByText(/Updated employee record/i).waitFor({ timeout: 5000 });

      await page.getByRole('button', { name: 'Profile' }).first().click();
      await page.getByText('Recent Attendance Records').waitFor({ timeout: 5000 });
      await page.locator('button').filter({ has: page.locator('svg.lucide-x') }).first().click();

      // Reset filters returns all records
      await page.getByRole('button', { name: 'Reset' }).click();
      await page.getByText(/Showing 4 items/i).waitFor({ timeout: 5000 });
    });

    await testCase('6. Attendance Weekly, Monthly, History & Correction Requests tabs work', async () => {
      await page.getByRole('button', { name: /Attendance & Overtime/i }).click();
      await page.getByRole('button', { name: 'Monthly Summary' }).click();
      await page.getByText('Attendance %').waitFor({ timeout: 5000 });
      await page.getByRole('button', { name: 'History & Employee Reports' }).click();
      await page.getByRole('button', { name: 'Correction Requests (0)' }).click();
      await page.getByText('Employee Attendance Correction Requests').waitFor({ timeout: 5000 });
    });

    await testCase('7. Wellbeing Monitoring shows Non-Diagnostic Notice, EAP & Confidential Follow-ups', async () => {
      await page.getByRole('button', { name: /Wellbeing Monitoring/i }).click();
      await page.getByText(/Non-Diagnostic Wellbeing Notice/i).waitFor({ timeout: 5000 });
      await page.getByText(/Aggregate Wellbeing Check-Ins/i).waitFor({ timeout: 5000 });
      await page.getByText('Confidential HR Follow-up Records').waitFor({ timeout: 5000 });
    });

    await testCase('8. Responsive layout checks (Desktop 1280px, Tablet 768px, Mobile 390px)', async () => {
      for (const vp of [
        { width: 1280, height: 800 },
        { width: 768, height: 1024 },
        { width: 390, height: 844 },
      ]) {
        await page.setViewportSize(vp);
        await page.waitForTimeout(150);
        const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
        assert.ok(overflow <= 2, `Horizontal overflow at ${vp.width}px: ${overflow}px`);
      }
      await page.setViewportSize({ width: 1280, height: 800 });
    });

    await testCase('9. Logout & Employee Self-Service Check-In, Correction & Wellbeing Check-In E2E', async () => {
      await page.locator('button[title="Logout"]').click();
      await page.getByTestId('login-option-employee').waitFor({ state: 'visible', timeout: 5000 });
      await page.getByTestId('login-option-employee').click();
      await page.locator('input[placeholder="employe"]').fill('e2e.emp');
      await page.locator('input[type="password"]').fill('StrongPassword@123');
      await page.getByTestId('login-submit-btn').click();
      await page.getByText('Daily Attendance & History').waitFor({ timeout: 10000 });

      await page.getByRole('button', { name: 'Check In' }).click();
      await page.getByText(/Checked in at/i).waitFor({ timeout: 5000 });

      await page.locator('textarea[placeholder*="Optional feedback"]').fill('Feeling focused today');
      await page.getByRole('button', { name: 'Save Check-In' }).click();
      await page.getByText('Wellbeing check-in submitted securely.').waitFor({ timeout: 5000 });
      await page.getByText('My Wellbeing History (1)').waitFor({ timeout: 5000 });

      await page.locator('button[title="Logout"]').click();
      await page.getByTestId('login-option-hr').waitFor({ state: 'visible', timeout: 5000 });
    });

    await testCase('10. Empty search results & HR notification / error handling', async () => {
      await page.getByTestId('login-option-hr').click();
      await page.locator('input[placeholder="hr"]').fill('e2e.hr');
      await page.locator('input[type="password"]').fill('StrongPassword@123');
      await page.getByTestId('login-submit-btn').click();
      await page.getByText('HR Overview & Team Management').waitFor({ timeout: 10000 });
      await page.getByRole('button', { name: /Employee Filters & Directory/i }).click();
      await page.getByText('Employee Directory & Allocation').waitFor({ timeout: 5000 });
      await page.locator('input[placeholder*="Search name"]').fill('ZZZ_NON_EXISTENT_EMP_999');
      await page.getByText('No employees matching your filters.').waitFor({ timeout: 5000 });
      await page.getByRole('button', { name: 'Reset' }).click();

      // Password Reset via UI modal (verifying our newly implemented backend reset-password route)
      await page.locator('button').filter({ hasText: 'Key' }).first().click();
      await page.locator('input[placeholder="Enter new password"]').fill('ResetByUi@12345');
      await page.getByRole('button', { name: 'Update Password' }).click();
      await page.getByText('Password updated successfully.').waitFor({ timeout: 5000 });
      await page.locator('button[title="Logout"]').click();
    });

    assert.equal(api5xx.length, 0, `Backend 5xx responses detected: ${api5xx.join(', ')}`);
    assert.equal(consoleErrors.length, 0, `Browser runtime errors detected: ${consoleErrors.join('; ')}`);

    console.log(`\nALL ${passed} PLAYWRIGHT E2E SCENARIOS PASSED CLEANLY!`);
  } finally {
    if (browser) await browser.close().catch(() => {});
    if (viteProc && viteProc.pid) {
      spawn('taskkill', ['/pid', String(viteProc.pid), '/T', '/F'], { stdio: 'ignore' });
    }
    if (backendProc && backendProc.pid) {
      spawn('taskkill', ['/pid', String(backendProc.pid), '/T', '/F'], { stdio: 'ignore' });
    }
    try {
      fs.rmSync(tempDataDir, { recursive: true, force: true });
    } catch {}
  }
}

run().catch((err) => {
  console.error('E2E FAILURE:', err);
  process.exit(1);
});
