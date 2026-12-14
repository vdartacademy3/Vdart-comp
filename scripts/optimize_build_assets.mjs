#!/usr/bin/env node
/**
 * Post-build asset optimizer for desktop/dist/characters:
 * 1. Removes unreferenced rig/metadata/README files from the production dist output.
 * 2. Strips redundant mesh/texture/skin binary payloads from secondary animation-only GLBs
 *    while preserving all nodes, bone names, animation samplers, and GLB v2 4-byte alignment.
 */
import fs from 'node:fs';
import path from 'node:path';

const GLB_MAGIC = 0x46546c67;
const GLB_VERSION = 2;
const CHUNK_JSON = 0x4e4f534a;
const CHUNK_BIN = 0x004e4942;

const SECONDARY_ANIMATION_GLOBS = [
  { dir: 'sheru_bhai', match: (f) => f === 'model-animated (2).glb' },
  { dir: 'Athletic_man', match: (f) => f.includes('@') && f.endsWith('.glb') },
  { dir: 'Athletic_women', match: (f) => f.includes('@') && f.endsWith('.glb') },
];

const UNUSED_FILES = [
  'sheru_bhai/model-rigged (1).glb',
  'Athletic_man/Athletic_man.params.json',
  'Athletic_man/Athletic_man.rig.json',
  'Athletic_man/README.txt',
  'Athletic_women/Athletic_man.params.json',
  'Athletic_women/Athletic_man.rig.json',
  'Athletic_women/README.txt',
];

function stripGlbToAnimationOnly(filePath) {
  const raw = fs.readFileSync(filePath);
  if (raw.byteLength < 20) return null;

  const view = new DataView(raw.buffer, raw.byteOffset, raw.byteLength);
  if (view.getUint32(0, true) !== GLB_MAGIC || view.getUint32(4, true) !== GLB_VERSION) {
    return null;
  }

  const jsonLen = view.getUint32(12, true);
  const jsonType = view.getUint32(16, true);
  if (jsonType !== CHUNK_JSON || 20 + jsonLen > raw.byteLength) {
    return null;
  }

  const json = JSON.parse(raw.subarray(20, 20 + jsonLen).toString('utf8'));
  if (!Array.isArray(json.animations) || json.animations.length === 0) {
    return null;
  }

  let binSlice = Buffer.alloc(0);
  const binHeaderOffset = 20 + jsonLen;
  if (binHeaderOffset + 8 <= raw.byteLength) {
    const binLen = view.getUint32(binHeaderOffset, true);
    const binType = view.getUint32(binHeaderOffset + 4, true);
    if (binType === CHUNK_BIN && binHeaderOffset + 8 + binLen <= raw.byteLength) {
      binSlice = raw.subarray(binHeaderOffset + 8, binHeaderOffset + 8 + binLen);
    }
  }

  const oldAccessors = Array.isArray(json.accessors) ? json.accessors : [];
  const oldBufferViews = Array.isArray(json.bufferViews) ? json.bufferViews : [];

  const usedAccSet = new Set();
  for (const anim of json.animations) {
    for (const sampler of anim.samplers || []) {
      if (typeof sampler.input === 'number') usedAccSet.add(sampler.input);
      if (typeof sampler.output === 'number') usedAccSet.add(sampler.output);
    }
  }

  // Bail safely if any animation accessor uses sparse encoding
  for (const accIdx of usedAccSet) {
    if (!oldAccessors[accIdx] || oldAccessors[accIdx].sparse) {
      return null;
    }
  }

  const sortedAccIndices = Array.from(usedAccSet).sort((a, b) => a - b);
  const accMap = new Map();
  const usedBvSet = new Set();
  for (const oldIdx of sortedAccIndices) {
    accMap.set(oldIdx, accMap.size);
    const bvIdx = oldAccessors[oldIdx].bufferView;
    if (typeof bvIdx === 'number') usedBvSet.add(bvIdx);
  }

  const sortedBvIndices = Array.from(usedBvSet).sort((a, b) => a - b);
  const bvMap = new Map();
  const copiedChunks = [];
  let binOffset = 0;

  for (const oldBvIdx of sortedBvIndices) {
    const oldBv = oldBufferViews[oldBvIdx];
    if (!oldBv) return null;
    const srcOffset = oldBv.byteOffset || 0;
    const srcLen = oldBv.byteLength || 0;
    if (srcOffset + srcLen > binSlice.byteLength) return null;

    const alignedOffset = (binOffset + 3) & ~3;
    const padBytes = alignedOffset - binOffset;
    if (padBytes > 0) {
      copiedChunks.push(Buffer.alloc(padBytes, 0));
    }

    const slice = Buffer.from(binSlice.subarray(srcOffset, srcOffset + srcLen));
    copiedChunks.push(slice);
    binOffset = alignedOffset + srcLen;

    const newBv = {
      buffer: 0,
      byteOffset: alignedOffset,
      byteLength: srcLen,
    };
    if (oldBv.byteStride !== undefined) newBv.byteStride = oldBv.byteStride;
    if (oldBv.target !== undefined) newBv.target = oldBv.target;
    bvMap.set(oldBvIdx, bvMap.size);
    oldBufferViews[oldBvIdx] = newBv;
  }

  const paddedBinLen = (binOffset + 3) & ~3;
  if (paddedBinLen > binOffset) {
    copiedChunks.push(Buffer.alloc(paddedBinLen - binOffset, 0));
  }
  const newBinBuf = Buffer.concat(copiedChunks);

  const newBufferViews = sortedBvIndices.map((idx) => oldBufferViews[idx]);
  const newAccessors = sortedAccIndices.map((idx) => {
    const acc = { ...oldAccessors[idx] };
    if (typeof acc.bufferView === 'number') {
      acc.bufferView = bvMap.get(acc.bufferView);
    }
    return acc;
  });

  const newAnimations = json.animations.map((anim) => ({
    ...anim,
    samplers: (anim.samplers || []).map((s) => ({
      ...s,
      input: accMap.has(s.input) ? accMap.get(s.input) : s.input,
      output: accMap.has(s.output) ? accMap.get(s.output) : s.output,
    })),
  }));

  const newNodes = Array.isArray(json.nodes)
    ? json.nodes.map((node) => {
        if (!node || typeof node !== 'object') return node;
        const copy = { ...node };
        delete copy.mesh;
        delete copy.skin;
        delete copy.weights;
        return copy;
      })
    : undefined;

  const outJson = {
    asset: json.asset || { version: '2.0' },
  };
  if (json.scene !== undefined) outJson.scene = json.scene;
  if (json.scenes !== undefined) outJson.scenes = json.scenes;
  if (newNodes !== undefined) outJson.nodes = newNodes;
  outJson.animations = newAnimations;
  if (newAccessors.length > 0) outJson.accessors = newAccessors;
  if (newBufferViews.length > 0) outJson.bufferViews = newBufferViews;
  if (newBinBuf.byteLength > 0) {
    outJson.buffers = [{ byteLength: newBinBuf.byteLength }];
  }

  const jsonBytes = Buffer.from(JSON.stringify(outJson), 'utf8');
  const paddedJsonLen = (jsonBytes.byteLength + 3) & ~3;
  const jsonPad = Buffer.alloc(paddedJsonLen - jsonBytes.byteLength, 0x20);

  const hasBin = newBinBuf.byteLength > 0;
  const totalLen = 12 + 8 + paddedJsonLen + (hasBin ? 8 + newBinBuf.byteLength : 0);
  const outBuf = Buffer.allocUnsafe(totalLen);

  outBuf.writeUInt32LE(GLB_MAGIC, 0);
  outBuf.writeUInt32LE(GLB_VERSION, 4);
  outBuf.writeUInt32LE(totalLen, 8);
  outBuf.writeUInt32LE(paddedJsonLen, 12);
  outBuf.writeUInt32LE(CHUNK_JSON, 16);
  jsonBytes.copy(outBuf, 20);
  jsonPad.copy(outBuf, 20 + jsonBytes.byteLength);

  if (hasBin) {
    const binChunkOffset = 20 + paddedJsonLen;
    outBuf.writeUInt32LE(newBinBuf.byteLength, binChunkOffset);
    outBuf.writeUInt32LE(CHUNK_BIN, binChunkOffset + 4);
    newBinBuf.copy(outBuf, binChunkOffset + 8);
  }

  fs.writeFileSync(filePath, outBuf);
  return { beforeBytes: raw.byteLength, afterBytes: outBuf.byteLength };
}

export function optimizeDistCharacters(distDir) {
  const charRoot = path.join(distDir, 'characters');
  if (!fs.existsSync(charRoot)) {
    return { removedBytes: 0, strippedBytes: 0, strippedCount: 0 };
  }

  let removedBytes = 0;
  for (const rel of UNUSED_FILES) {
    const fp = path.join(charRoot, rel);
    if (fs.existsSync(fp)) {
      removedBytes += fs.statSync(fp).size;
      fs.unlinkSync(fp);
    }
  }

  let strippedBytes = 0;
  let strippedCount = 0;
  for (const spec of SECONDARY_ANIMATION_GLOBS) {
    const dir = path.join(charRoot, spec.dir);
    if (!fs.existsSync(dir)) continue;
    for (const file of fs.readdirSync(dir)) {
      if (!spec.match(file)) continue;
      const fp = path.join(dir, file);
      const res = stripGlbToAnimationOnly(fp);
      if (res) {
        strippedBytes += Math.max(0, res.beforeBytes - res.afterBytes);
        strippedCount += 1;
      }
    }
  }

  const savedMB = ((removedBytes + strippedBytes) / 1048576).toFixed(2);
  console.log(
    `[optimize_build_assets] Stripped ${strippedCount} animation GLBs & removed unused assets (-${savedMB} MB from ${charRoot})`
  );
  return { removedBytes, strippedBytes, strippedCount };
}

if (process.argv[1] && path.resolve(process.argv[1]) === path.resolve(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'))) {
  const target = process.argv[2] || path.resolve(process.cwd(), 'dist');
  optimizeDistCharacters(target);
}
