#!/usr/bin/env node
/**
 * Safe Node.js heap & process orchestrator for VCamp builds/dev on 8 GB Windows machines.
 * Inspects OS architecture and physical/free memory before setting V8 heap bounds,
 * preventing unrestricted 2.2 GB+ V8 Zone allocations from exhausting Windows virtual commit.
 */
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { optimizeDistCharacters } from './optimize_build_assets.mjs';

function computeSafeHeapMb() {
  const totalMb = Math.round(os.totalmem() / 1048576);
  const freeMb = Math.round(os.freemem() / 1048576);
  const is64 = process.arch === 'x64' || process.arch === 'arm64';

  if (!is64) {
    return 768;
  }
  // Never allocate >= 4 GB blindly; keep within safe headroom on 8 GB Windows hosts
  if (totalMb <= 9216) {
    return freeMb < 1400 ? 1024 : 1280;
  }
  return 2048;
}

function buildNodeOptions(existing, heapMb) {
  const cleaned = (existing || '')
    .replace(/--max-old-space-size=\d+/g, '')
    .trim();
  return `${cleaned} --max-old-space-size=${heapMb}`.trim();
}

function resolveBin(name) {
  const localPkgMap = {
    vite: 'node_modules/vite/bin/vite.js',
    tsc: 'node_modules/typescript/bin/tsc',
    'electron-builder': 'node_modules/electron-builder/out/cli/cli.js',
  };
  const rel = localPkgMap[name];
  if (rel) {
    return path.resolve(process.cwd(), rel);
  }
  return name;
}

function runStep(binName, args, env) {
  const scriptPath = resolveBin(binName);
  const res = spawnSync(process.execPath, [scriptPath, ...args], {
    stdio: 'inherit',
    env,
    windowsHide: false,
  });
  if (res.error) {
    throw res.error;
  }
  if ((res.status ?? 1) !== 0) {
    process.exit(res.status ?? 1);
  }
}

const args = process.argv.slice(2);
const mode = args[0] || 'dev';
const extraArgs = args.slice(1);
const safeHeapMb = computeSafeHeapMb();

const env = {
  ...process.env,
  NODE_OPTIONS: buildNodeOptions(process.env.NODE_OPTIONS, safeHeapMb),
};

if (mode === 'build') {
  // Run typecheck and Vite sequentially so TypeScript Zone/AST memory frees before bundling
  runStep('tsc', ['--noEmit'], env);
  runStep('vite', ['build', ...extraArgs], env);
  optimizeDistCharacters(path.resolve(process.cwd(), 'dist'));
} else if (mode === 'dev') {
  runStep('vite', extraArgs, env);
} else if (mode === 'preview') {
  runStep('vite', ['preview', ...extraArgs], env);
} else if (mode === 'pack:dir') {
  runStep('tsc', ['--noEmit'], env);
  runStep('vite', ['build'], env);
  optimizeDistCharacters(path.resolve(process.cwd(), 'dist'));
  runStep('electron-builder', ['--win', '--dir', ...extraArgs], env);
} else if (mode === 'dist:win') {
  runStep('tsc', ['--noEmit'], env);
  runStep('vite', ['build'], env);
  optimizeDistCharacters(path.resolve(process.cwd(), 'dist'));
  runStep('electron-builder', ['--win', ...extraArgs], env);
} else {
  runStep(mode, extraArgs, env);
}
