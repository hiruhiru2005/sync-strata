#!/usr/bin/env node
/**
 * Tests for the release download: platform mapping, checksum verification, the pinned-version
 * fallback, and that a bad checksum never installs anything.
 *
 *   node tests/install.test.mjs
 *
 * No network: `fetchImpl` is a stub, so the assertions cover the logic, not GitHub.
 */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { PINNED_VERSION, RELEASE_BASE, assetName, assetUrl, installBinary, readSearchSource, resolveTarget } from '../lib/install-binary.js';

let failures = 0;
const check = async (name, fn) => {
  try {
    await fn();
    console.log(`PASS ${name}`);
  } catch (error) {
    failures += 1;
    console.log(`FAIL ${name}: ${error instanceof Error ? error.message : String(error)}`);
  }
};

const payload = Buffer.from('#!/bin/sh\necho fake rustxng\n');
const digest = createHash('sha256').update(payload).digest('hex');

/** Build a fetch stub; `overrides` can break individual endpoints. */
function stubFetch({ checksum = digest, apiFails = false, tag = 'v0.4.1', calls = [] } = {}) {
  return async (url) => {
    calls.push(String(url));
    if (String(url).includes('api.github.com')) {
      if (apiFails) return { ok: false, status: 403, json: async () => ({}) };
      return { ok: true, status: 200, json: async () => ({ tag_name: tag }), text: async () => '' };
    }
    if (String(url).endsWith('.sha256')) {
      return { ok: true, status: 200, text: async () => `${checksum}  asset\n` };
    }
    return {
      ok: true,
      status: 200,
      arrayBuffer: async () => payload.buffer.slice(payload.byteOffset, payload.byteOffset + payload.byteLength),
      text: async () => payload.toString('utf8'),
    };
  };
}

// --- 1. platform mapping --------------------------------------------------
await check('maps macOS arm64 and x64 onto their release assets', () => {
  const arm = resolveTarget({ platform: 'darwin', arch: 'arm64' });
  assert.deepEqual(arm, { triple: 'aarch64-apple-darwin', binary: 'rustxng' });
  assert.equal(assetName('v0.4.1', arm), 'rustxng-v0.4.1-aarch64-apple-darwin');
  const intel = resolveTarget({ platform: 'darwin', arch: 'x64' });
  assert.equal(assetName('v0.4.1', intel), 'rustxng-v0.4.1-x86_64-apple-darwin');
});

await check('rejects a platform with no release', () => {
  assert.equal(resolveTarget({ platform: 'linux', arch: 'arm64' }), undefined);
  assert.equal(resolveTarget({ platform: 'freebsd', arch: 'x64' }), undefined);
});

// --- 2. install -----------------------------------------------------------
const root = mkdtempSync(join(tmpdir(), 'dsh-rustxng-install-'));
try {
  const verifiedDir = join(root, 'verified');
  const calls = [];
  const installed = await installBinary({
    dir: verifiedDir,
    platform: 'darwin',
    arch: 'arm64',
    fetchImpl: stubFetch({ calls }),
    log: () => {},
  });

  await check('downloads, verifies and installs the binary', () => {
    assert.equal(installed.ok, true, JSON.stringify(installed));
    assert.equal(installed.tag, `v${PINNED_VERSION}`);
    assert.equal(installed.verified, true);
    assert.equal(readFileSync(installed.path).toString('utf8'), payload.toString('utf8'));
  });

  await check('marks the binary executable on POSIX', () => {
    if (process.platform === 'win32') return; // the mode bits are not meaningful here
    assert.ok((statSync(installed.path).mode & 0o111) !== 0, 'expected an executable bit');
  });

  // Sync-Strata (0.3.1, GH #33): pinned v1.0.0 from GitHub RustXNG/RustXNG Releases (no API call, no dead GitLab 404)
  await check('asks no API and downloads the pinned v1.0.0 version from GitHub RustXNG/RustXNG', () => {
    assert.equal(PINNED_VERSION, '1.0.0');
    assert.equal(RELEASE_BASE, 'https://github.com/RustXNG/RustXNG/releases/download');
    assert.ok(!calls.some((url) => url.includes('api.github.com') || url.includes('/releases/latest') || url.includes('gitlab.com')), calls.join('\n'));
    assert.ok(
      calls.some((url) => url === `https://github.com/RustXNG/RustXNG/releases/download/v${PINNED_VERSION}/rustxng-v${PINNED_VERSION}-aarch64-apple-darwin`),
      calls.join('\n'),
    );
  });

  const second = await installBinary({ dir: verifiedDir, platform: 'darwin', arch: 'arm64', fetchImpl: stubFetch(), log: () => {} });

  await check('leaves an existing binary alone', () => {
    assert.equal(second.ok, true);
    assert.match(String(second.reason ?? ''), /already installed/);
  });

  const mismatchDir = join(root, 'mismatch');
  const mismatch = await installBinary({
    dir: mismatchDir,
    platform: 'darwin',
    arch: 'arm64',
    fetchImpl: stubFetch({ checksum: 'f'.repeat(64) }),
    log: () => {},
  });

  await check('refuses to install on a checksum mismatch', () => {
    assert.equal(mismatch.ok, false);
    assert.equal(mismatch.code, 'checksum');
    assert.equal(existsSync(join(mismatchDir, 'rustxng')), false, 'nothing may be written');
  });

  const offlineDir = join(root, 'offline');
  const offlineCalls = [];
  const offline = await installBinary({
    dir: offlineDir,
    platform: 'darwin',
    arch: 'arm64',
    fetchImpl: stubFetch({ apiFails: true, calls: offlineCalls }),
    log: () => {},
  });

  await check('uses the pinned version without any API (GitHub RustXNG/RustXNG URL)', () => {
    assert.equal(offline.ok, true, JSON.stringify(offline));
    assert.equal(offline.tag, `v${PINNED_VERSION}`);
    assert.ok(
      offlineCalls.some((url) => url.includes(`/RustXNG/RustXNG/releases/download/v${PINNED_VERSION}/`)),
      offlineCalls.join('\n'),
    );
  });

  // --- 3. GH #33 regression tests: search-source.json + atomic rollback on 404/checksum ---
  const ssHome = join(root, 'ss-home');
  const ssRun = join(ssHome, 'run');
  const ssBin = join(ssHome, 'dsh-home', 'bin');
  mkdirSync(ssRun, { recursive: true });
  mkdirSync(ssBin, { recursive: true });
  const ssFile = join(ssRun, 'search-source.json');
  writeFileSync(
    ssFile,
    JSON.stringify({
      url: 'https://github.com/RustXNG/RustXNG/releases/download/v1.0.0/rustxng-v1.0.0-x86_64-pc-windows-msvc.exe',
      kind: 'ok',
      at: Date.now() / 1000,
    }),
  );
  const ssCalls = [];
  const ssRes = await installBinary({
    dir: ssBin,
    version: '1.0.0',
    platform: 'win32',
    arch: 'x64',
    env: { SYNC_HOME: ssHome },
    fetchImpl: stubFetch({ calls: ssCalls }),
    log: () => {},
  });
  await check('reads search-source.json and resolves GitHub v1.0.0 Windows URL', () => {
    const parsed = readSearchSource({ dir: ssBin, env: { SYNC_HOME: ssHome } });
    assert.equal(parsed?.base, 'https://github.com/RustXNG/RustXNG/releases/download');
    assert.equal(ssRes.ok, true, JSON.stringify(ssRes));
    assert.ok(
      ssCalls.includes('https://github.com/RustXNG/RustXNG/releases/download/v1.0.0/rustxng-v1.0.0-x86_64-pc-windows-msvc.exe'),
      ssCalls.join('\n'),
    );
    assert.equal(
      assetUrl('v1.0.0', 'rustxng-v1.0.0-x86_64-pc-windows-msvc.exe'),
      'https://github.com/RustXNG/RustXNG/releases/download/v1.0.0/rustxng-v1.0.0-x86_64-pc-windows-msvc.exe',
    );
  });

  // Rollback test A: stranded .old backup is automatically restored when download returns 404
  const rb404Dir = join(root, 'rb-404');
  mkdirSync(rb404Dir, { recursive: true });
  const rbExe = join(rb404Dir, 'rustxng.exe');
  const rbOld = `${rbExe}.old`;
  writeFileSync(rbOld, 'OLD-WORKING-RUSTXNG-0.32');
  const fail404 = await installBinary({
    dir: rb404Dir,
    version: '1.0.0',
    platform: 'win32',
    arch: 'x64',
    fetchImpl: async () => ({ ok: false, status: 404, text: async () => 'Not Found' }),
    log: () => {},
  });
  await check('restores .old backup on HTTP 404 instead of stranding user without rustxng.exe', () => {
    assert.equal(fail404.ok, false);
    assert.equal(fail404.code, 'network');
    assert.equal(fail404.restored, true);
    assert.equal(existsSync(rbExe), true, 'rustxng.exe must be restored from .old');
    assert.equal(readFileSync(rbExe, 'utf8'), 'OLD-WORKING-RUSTXNG-0.32');
  });

  // Rollback test B: force=true upgrade failure keeps existing rustxng.exe completely intact
  const keepDir = join(root, 'keep-existing');
  mkdirSync(keepDir, { recursive: true });
  const keepExe = join(keepDir, 'rustxng.exe');
  writeFileSync(keepExe, 'EXISTING-WORKING-BINARY');
  const force404 = await installBinary({
    dir: keepDir,
    version: '1.0.0',
    force: true,
    platform: 'win32',
    arch: 'x64',
    fetchImpl: async () => ({ ok: false, status: 404, text: async () => 'Not Found' }),
    log: () => {},
  });
  await check('keeps existing binary intact when force upgrade fails with 404', () => {
    assert.equal(force404.ok, false);
    assert.equal(existsSync(keepExe), true);
    assert.equal(readFileSync(keepExe, 'utf8'), 'EXISTING-WORKING-BINARY');
  });

  // Sync-Strata (11/26): the launcher's pinned checksum
  const pinOk = await installBinary({ dir: join(root, 'pin-ok'), platform: 'darwin', arch: 'arm64', sha256: digest,
    fetchImpl: stubFetch(), log: () => {} });
  const pinBad = await installBinary({ dir: join(root, 'pin-bad'), platform: 'darwin', arch: 'arm64', sha256: 'e'.repeat(64),
    fetchImpl: stubFetch(), log: () => {} });
  await check('a pinned checksum that matches installs; one that does not refuses and writes nothing', () => {
    assert.equal(pinOk.ok, true, JSON.stringify(pinOk));
    assert.equal(pinOk.verified, true);
    assert.equal(pinBad.ok, false);
    assert.equal(pinBad.code, 'checksum');
    assert.equal(existsSync(join(root, 'pin-bad', 'rustxng')), false, 'nothing may be written');
  });

  const explicit = await installBinary({
    dir: join(root, 'explicit'),
    version: '0.4.1',
    platform: 'darwin',
    arch: 'arm64',
    fetchImpl: stubFetch(),
    log: () => {},
  });

  await check('an explicit version needs no API call', () => {
    assert.equal(explicit.ok, true);
    assert.equal(explicit.tag, 'v0.4.1');
  });

  const unsupported = await installBinary({ dir: join(root, 'nope'), platform: 'linux', arch: 'arm64', log: () => {} });

  await check('reports an unsupported platform without touching the network', () => {
    assert.equal(unsupported.ok, false);
    assert.equal(unsupported.code, 'unsupported');
  });
} finally {
  rmSync(root, { recursive: true, force: true });
}

if (failures > 0) {
  console.log(`\n${failures} check(s) failed`);
  process.exitCode = 1;
} else {
  console.log('\nall checks passed');
}
