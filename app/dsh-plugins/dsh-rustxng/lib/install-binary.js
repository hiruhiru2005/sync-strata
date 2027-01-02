/**
 * Fetch a RustXNG release binary for this machine.
 *
 * Shared by `scripts/install-binary.mjs` (a CLI users run) and the process supervisor (which
 * downloads on demand before starting), so the platform table, the checksum rule and the
 * cross-device staging only exist once.
 *
 * GitHub's API is rate-limited per IP, so a download never depends on it: the pinned version
 * below is used when the API cannot be reached, and a requested version needs no API at all.
 */
import { createHash } from 'node:crypto';
import { chmodSync, copyFileSync, existsSync, mkdirSync, readFileSync, renameSync, unlinkSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join } from 'node:path';

/** Upstream repository that publishes the release assets. */
export const RELEASE_REPO = 'RustXNG/RustXNG';

/**
 * Sync-Strata (0.3.1, GH #33): RustXNG moved to the RustXNG/RustXNG GitHub organization
 * (v1.0.0+; the old GitLab generic registry mirror only hosted 0.32.0 / 0.40.0 and returns 404 for v1.0.0).
 */
export const RELEASE_BASE = 'https://github.com/RustXNG/RustXNG/releases/download';

/** Version used when none is asked (Sync-Strata's launcher always asks one). */
export const PINNED_VERSION = '1.0.0';

/**
 * Map a platform/arch pair onto a RustXNG release target triple.
 *
 * @param {{platform?: string, arch?: string, musl?: boolean}} [options]
 * @returns {{triple: string, binary: string}|undefined} The release target, if one exists.
 */
export function resolveTarget({ platform = process.platform, arch = process.arch, musl = false } = {}) {
  if (platform === 'win32') {
    if (arch !== 'x64') return undefined;
    return { triple: 'x86_64-pc-windows-msvc', binary: 'rustxng.exe' };
  }
  if (platform === 'darwin') {
    if (arch === 'arm64') return { triple: 'aarch64-apple-darwin', binary: 'rustxng' };
    if (arch === 'x64') return { triple: 'x86_64-apple-darwin', binary: 'rustxng' };
    return undefined;
  }
  if (platform === 'linux') {
    if (arch !== 'x64') return undefined;
    return { triple: musl ? 'x86_64-unknown-linux-musl' : 'x86_64-unknown-linux-gnu', binary: 'rustxng' };
  }
  return undefined;
}

/** Default destination: a stable folder under the DSH home, so upgrades keep working. */
export function defaultDir(env = process.env) {
  const home = env.DSH_HOME && env.DSH_HOME.trim() !== '' ? env.DSH_HOME : join(homedir(), '.dsh');
  return join(home, 'bin');
}

/** Release asset name for a tag and target. */
export function assetName(tag, target) {
  const version = tag.replace(/^v/, '');
  return `rustxng-v${version}-${target.triple}${target.binary.endsWith('.exe') ? '.exe' : ''}`;
}

/** Asset download URL for a tag and asset (GitHub Releases `.../v<version>/<file>`, or GitLab generic registry `.../<version>/<file>`). */
export function assetUrl(tag, name, base = RELEASE_BASE) {
  const clean = String(base || RELEASE_BASE).replace(/\/+$/, '');
  const bare = tag.replace(/^v/, '');
  if (clean.includes('/packages/generic/')) {
    return `${clean}/${bare}/${name}`;
  }
  return `${clean}/v${bare}/${name}`;
}

/**
 * Locate and read Sync-Strata's `run/search-source.json` if present (written by `sync_home.py`).
 * When `kind === "ok"` and `url` points at an https release URL, derive the release base URL
 * (and exact binary URL when the asset name matches) so plugin downloads stay aligned with the launcher.
 *
 * @param {object} [options]
 * @param {string} [options.dir] Binary destination dir (usually `<SYNC_HOME>/dsh-home/bin`).
 * @param {NodeJS.ProcessEnv} [options.env] Environment variables.
 * @param {string} [options.searchSourcePath] Explicit override path (tests).
 * @returns {{url?: string, base?: string, kind?: string}|undefined}
 */
export function readSearchSource({ dir, env = process.env, searchSourcePath } = {}) {
  const candidates = [];
  if (typeof searchSourcePath === 'string' && searchSourcePath.trim() !== '') {
    candidates.push(searchSourcePath.trim());
  }
  if (typeof env.SYNC_HOME === 'string' && env.SYNC_HOME.trim() !== '') {
    candidates.push(join(env.SYNC_HOME.trim(), 'run', 'search-source.json'));
  }
  const dshHome = typeof env.DSH_HOME === 'string' && env.DSH_HOME.trim() !== '' ? env.DSH_HOME.trim() : undefined;
  if (dshHome) {
    candidates.push(join(dirname(dshHome), 'run', 'search-source.json'));
  }
  if (typeof dir === 'string' && dir.trim() !== '') {
    // Default layout: <SYNC_HOME>/dsh-home/bin -> <SYNC_HOME>/run/search-source.json
    candidates.push(join(dirname(dirname(dir.trim())), 'run', 'search-source.json'));
  }
  for (const p of [...new Set(candidates)]) {
    try {
      if (!existsSync(p)) continue;
      const parsed = JSON.parse(readFileSync(p, 'utf8'));
      const url = typeof parsed?.url === 'string' ? parsed.url.trim() : '';
      if (!url || !/^https?:\/\//i.test(url)) continue;
      if (parsed.kind && parsed.kind !== 'ok') continue;
      // Extract base before `/v<ver>/<file>` (GitHub) or `/<ver>/<file>` (GitLab generic)
      let base;
      const m = /^(https?:\/\/.+?)\/v?\d+\.\d+\.\d+(?:[-+][^/]+)?\/[^/]+$/i.exec(url);
      if (m) base = m[1];
      return { url, base, kind: parsed.kind ?? 'ok' };
    } catch {
      /* corrupt/unreadable cache falls back to RELEASE_BASE */
    }
  }
  return undefined;
}

/** Restore `<destination>.old` when an upgrade left the user without a working binary (GH #33). */
function restoreOldBackup(destination, log) {
  const backup = `${destination}.old`;
  if (existsSync(destination) || !existsSync(backup)) return false;
  try {
    renameSync(backup, destination);
    log?.(`[rustxng] restored previous binary from ${backup}`);
    return true;
  } catch {
    try {
      copyFileSync(backup, destination);
      log?.(`[rustxng] restored previous binary copy from ${backup}`);
      return true;
    } catch {
      return false;
    }
  }
}

/** Small helper so every request carries the same identity. */
async function request(fetchImpl, url, accept) {
  const response = await fetchImpl(url, { headers: { accept, 'user-agent': 'dsh-rustxng' } });
  if (!response.ok) throw new Error(`${url} → HTTP ${response.status}`);
  return response;
}

/**
 * Resolve the tag to install.
 *
 * @param {object} options
 * @param {string} [options.version] Explicit version (no API call).
 * @param {typeof fetch} [options.fetchImpl] Transport override (tests).
 * @param {(message: string) => void} [options.log] Progress sink.
 * @returns {Promise<{tag: string, source: 'explicit'|'latest'|'pinned'}>} The chosen release.
 */
export async function resolveTag({ version } = {}) {
  if (typeof version === 'string' && version.trim() !== '') {
    return { tag: version.trim().startsWith('v') ? version.trim() : `v${version.trim()}`, source: 'explicit' };
  }
  // Sync-Strata (11/26): no "latest" lookup (GitHub's API answers 404 for the repository now, and GitLab's newest release
  // can lack a platform); the pinned version is used.
  return { tag: `v${PINNED_VERSION}`, source: 'pinned' };
}

/**
 * Download, verify and install the binary.
 *
 * @param {object} [options]
 * @param {string} [options.dir] Destination directory (default `$DSH_HOME/bin`).
 * @param {string} [options.version] Explicit version.
 * @param {boolean} [options.musl] Prefer the musl build on Linux.
 * @param {boolean} [options.force] Replace an existing binary.
 * @param {string} [options.platform] Platform override.
 * @param {string} [options.arch] Architecture override.
 * @param {typeof fetch} [options.fetchImpl] Transport override (tests).
 * @param {(message: string) => void} [options.log] Progress sink.
 * @returns {Promise<{ok: boolean, path?: string, tag?: string, verified?: boolean, reason?: string, code?: string}>}
 */
export async function installBinary(options = {}) {
  const {
    dir = defaultDir(),
    version,
    sha256,          // Sync-Strata (11/26): the launcher's pinned checksum; when given, the download must match it
    musl = false,
    force = false,
    platform = process.platform,
    arch = process.arch,
    fetchImpl = fetch,
    baseUrl,
    searchSourcePath,
    env = process.env,
    log,
  } = options;

  const target = resolveTarget({ platform, arch, musl });
  if (target === undefined) {
    return {
      ok: false,
      code: 'unsupported',
      reason:
        `no RustXNG release for ${platform}/${arch}. Supported: Windows x64, macOS arm64/x64, ` +
        'Linux x64 (glibc or musl). On another CPU, build from source: cargo build --release',
    };
  }

  const destination = join(dir, target.binary);
  if (existsSync(destination) && !force) {
    return { ok: true, path: destination, reason: 'already installed', verified: false };
  }

  const { tag, source } = await resolveTag({ version, fetchImpl, log });
  const name = assetName(tag, target);
  const srcInfo = baseUrl ? undefined : readSearchSource({ dir, env, searchSourcePath });
  const effectiveBase = baseUrl || srcInfo?.base || RELEASE_BASE;
  const binaryUrl =
    !baseUrl && srcInfo?.url && srcInfo.url.endsWith(`/${name}`)
      ? srcInfo.url
      : assetUrl(tag, name, effectiveBase);
  const shaUrl = `${binaryUrl}.sha256`;

  let body;
  try {
    log?.(`[rustxng] downloading ${name} (${source})…`);
    body = Buffer.from(await (await request(fetchImpl, binaryUrl, 'application/octet-stream')).arrayBuffer());
  } catch (error) {
    const restored = restoreOldBackup(destination, log);
    return {
      ok: false,
      code: 'network',
      tag,
      restored,
      reason: `could not download ${name}: ${String(error)}`,
    };
  }

  // The published .sha256 asset is authoritative when present.
  let expected;
  try {
    const text = (await (await request(fetchImpl, shaUrl, 'text/plain')).text()).trim();
    const match = /([0-9a-f]{64})/i.exec(text);
    if (match !== null) expected = match[1].toLowerCase();
  } catch {
    /* older releases may not publish it; the download still proceeds */
  }
  const pinned = typeof sha256 === 'string' && /^[0-9a-f]{64}$/i.test(sha256.trim()) ? sha256.trim().toLowerCase() : undefined;
  const actual = createHash('sha256').update(body).digest('hex');
  if (pinned !== undefined && actual !== pinned) {
    const restored = restoreOldBackup(destination, log);
    return {
      ok: false,
      code: 'checksum',
      tag,
      restored,
      reason: `checksum mismatch with the pinned value (expected ${pinned}, got ${actual})`,
    };
  }
  if (expected !== undefined) {
    if (actual !== expected) {
      const restored = restoreOldBackup(destination, log);
      return {
        ok: false,
        code: 'checksum',
        tag,
        restored,
        reason: `checksum mismatch (expected ${expected}, got ${actual})`,
      };
    }
  } else if (pinned === undefined) {
    log?.(`[rustxng] no published checksum for ${name}; installing without verification`);
  }

  mkdirSync(dir, { recursive: true });
  // Stage next to the destination: /tmp is often a different filesystem, and a rename across
  // devices fails with EXDEV.  Keep any existing binary intact until the verified file is ready.
  const temporary = join(dir, `.rustxng-download-${process.pid}-${Date.now()}.tmp`);
  writeFileSync(temporary, body);
  if (platform !== 'win32') chmodSync(temporary, 0o755);
  try {
    renameSync(temporary, destination);
  } catch (error) {
    if (error?.code === 'EXDEV') {
      copyFileSync(temporary, destination);
      unlinkSync(temporary);
    } else if (platform === 'win32' && existsSync(destination)) {
      // On Windows, replacing an existing file can fail with EPERM/EEXIST when moving directly;
      // back up the old file first and restore it if the swap fails so the user is never stranded.
      const swapOld = `${destination}.old`;
      let movedOld = false;
      try {
        try { unlinkSync(swapOld); } catch { /* ignore */ }
        renameSync(destination, swapOld);
        movedOld = true;
        renameSync(temporary, destination);
      } catch (swapError) {
        if (movedOld && !existsSync(destination) && existsSync(swapOld)) {
          try { renameSync(swapOld, destination); } catch { /* best effort */ }
        }
        try { unlinkSync(temporary); } catch { /* best effort */ }
        return { ok: false, code: 'write', tag, reason: `could not install ${destination}: ${String(swapError)}` };
      }
    } else {
      try {
        unlinkSync(temporary);
      } catch {
        /* best effort */
      }
      restoreOldBackup(destination, log);
      return { ok: false, code: 'write', tag, reason: `could not install ${destination}: ${String(error)}` };
    }
  }
  if (platform !== 'win32') chmodSync(destination, 0o755);

  log?.(`[rustxng] installed ${destination}`);
  return { ok: true, path: destination, tag, verified: expected !== undefined || pinned !== undefined };
}
