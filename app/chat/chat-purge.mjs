// 11/27 engine 3 (Sync-Strata 0.2.0, m1127-gui-delete): delete a dsh chat completely - the relay's POST /m/chat/purge.
// dsh (0.2.0-rc.2) has no way to delete a chat (archive only), so this removes what dsh keeps of it on disk, for the chat and every
// chat it called (subagents: their record's header has origin "subagent" and parentSession = the caller), then the saved K/V of
// them in the session proxy (POST /proxy/forget).  Checked on a copy of a test DSH_HOME (11/27 05:11): a chat whose files are gone
// leaves session/list at once and stays gone after a restart.
//  1. The chat must be archived first (the screen archives it with stopActivity, so no work of it is running).
//  2. DSH_HOME/sessions/<workspace>/<chat>/ and DSH_HOME/storages/session_projcache/sessions/<chat>.json of each chat.
//  3. The attachments only these chats use (DSH_HOME/attachments/v1/{objects,file-objects}/xx/<sha256> and files/xx/<sha256>/):
//     dsh stores them once by their sha256 and records "sha256:<hex>" in the chat; one that another chat's record names is kept.
//     When any is removed, the resized copies (DSH_HOME/cache/attachments: a cache dsh makes again) are removed as a whole too.
//  4. The session proxy's files of these chats (the ids it got from pi-ai's prompt_cache_key).
// Left as they are: the chats' ids in storages/workspace.json (no content; dsh owns that file while it runs).
import fs from "node:fs";
import path from "node:path";
import http from "node:http";
import zlib from "node:zlib";

export const CHAT_ID_RE = /^(?:session-)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;   // 11/27: a subagent's chat (record folder, prompt_cache_key) is a plain UUID, a main chat's is session-<UUID>
const RECORD = "session.v4.jsonl.zstd";
export const TRASH = ".sync-trash";   // 12/07 (m1207-dsh-guard): DSH_HOME/.sync-trash, emptied by dsh-home-check.mjs before dsh starts
const MAGIC = Buffer.from([0x28, 0xb5, 0x2f, 0xfd]);
const SHA_RE = /sha256:([a-f0-9]{64})/g;

/** The whole record's text: its zstd frames one after another (a frame boundary is found by trying to decode). */
export function recordText(file) {
  const buf = fs.readFileSync(file);
  let text = "";
  let start = 0;
  while (start < buf.length) {
    let end = buf.indexOf(MAGIC, start + 4);
    let done = false;
    while (!done) {
      const stop = end < 0 ? buf.length : end;
      try { text += zlib.zstdDecompressSync(buf.subarray(start, stop)).toString("utf8"); start = stop; done = true; } catch (e) {
        if (end < 0) throw e;                 // the rest does not decode at all
        end = buf.indexOf(MAGIC, end + 4);   // the magic was inside the frame's data: try the next one
      }
    }
  }
  return text;
}

/** The record's first line (the header {type: "session", id, parentSession?, origin?, …}), or null. */
export function recordHeader(file) {
  try {
    const first = zlib.zstdDecompressSync(fs.readFileSync(file)).toString("utf8");   // decodes the first frame
    const j = JSON.parse(first.split("\n")[0]);
    return j && j.type === "session" ? j : null;
  } catch { return null; }
}

/** Every chat on disk: [{id, dir, file, header}]. Includes empty/corrupt junk chat folders lacking session.v4.jsonl.zstd. */
export function listChats(home) {
  const root = path.join(home, "sessions");
  const out = [];
  let spaces = [];
  try { spaces = fs.readdirSync(root, { withFileTypes: true }).filter((d) => d.isDirectory()); } catch { return out; }
  for (const ws of spaces) {
    let chats = [];
    try { chats = fs.readdirSync(path.join(root, ws.name), { withFileTypes: true }).filter((d) => d.isDirectory() && CHAT_ID_RE.test(d.name)); } catch { continue; }
    for (const c of chats) {
      const dir = path.join(root, ws.name, c.name);
      const file = path.join(dir, RECORD);
      const hasFile = fs.existsSync(file);
      out.push({ id: c.name, dir, file: hasFile ? file : null, header: hasFile ? recordHeader(file) : null });
    }
  }
  return out;
}

/** The chat and every chat it called, at any depth (by the headers' parentSession). */
export function familyOf(chats, id) {
  const fam = new Set([id]);
  for (let grew = true; grew;) {
    grew = false;
    for (const c of chats) {
      const h = c.header;
      if (!fam.has(c.id) && h && h.origin === "subagent" && fam.has(h.parentSession)) { fam.add(c.id); grew = true; }
    }
  }
  return fam;
}

export function isArchived(home, id) {
  try {
    const j = JSON.parse(fs.readFileSync(path.join(home, "storages", "workspace.json"), "utf8"));
    return Array.isArray(j?.global?.archivedSessionIds) && j.global.archivedSessionIds.includes(id);
  } catch { return false; }
}

// 0.3.1 P1-3: dsh may flush storages/workspace.json slightly asynchronously after workspace/archiveSession returns;
// poll briefly before returning 409 not-archived.
async function waitArchived(home, id, timeoutMs = 2000) {
  if (isArchived(home, id)) return true;
  const deadline = Date.now() + Math.max(0, timeoutMs);
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 80));
    if (isArchived(home, id)) return true;
  }
  return false;
}

const refsOf = (text) => new Set([...text.matchAll(SHA_RE)].map((m) => m[1]));
function inside(root, p) { const r = path.relative(root, p); return r && !r.startsWith("..") && !path.isAbsolute(r); }
function makeWritableTree(p) {
  try {
    const st = fs.lstatSync(p);
    if (st.isDirectory()) {
      try { fs.chmodSync(p, 0o777); } catch { /* ignore */ }
      for (const n of fs.readdirSync(p)) makeWritableTree(path.join(p, n));
    } else if (!st.isSymbolicLink()) {
      try { fs.chmodSync(p, 0o666); } catch { /* ignore */ }
    }
  } catch { /* ignore */ }
}
function removeTree(p) {
  // dsh makes attachments read-only: on Windows read-only files/dirs cannot be removed until writable again.
  if (!fs.existsSync(p)) return false;
  makeWritableTree(p);
  try {
    fs.rmSync(p, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
    return true;
  } catch {
    return false;
  }
}
async function renameWithRetry(from, to, attempts = 5) {
  let lastErr = null;
  for (let i = 0; i < attempts; i++) {
    try {
      fs.renameSync(from, to);
      return;
    } catch (e) {
      lastErr = e;
      if (e && (e.code === "EPERM" || e.code === "EBUSY" || e.code === "EACCES") && i + 1 < attempts) {
        makeWritableTree(from);
        await new Promise((r) => setTimeout(r, 80 * (i + 1)));
        continue;
      }
      throw e;
    }
  }
  throw lastErr;
}

function forgetKv(proxyUrl, ids, timeoutMs = 130000) {
  return new Promise((resolve) => {
    let u;
    try { u = new URL("/proxy/forget", proxyUrl); } catch { return resolve({ error: "no proxy address" }); }
    const data = Buffer.from(JSON.stringify({ chats: ids }));
    const r = http.request({ host: u.hostname, port: u.port, path: u.pathname, method: "POST", timeout: timeoutMs,
      headers: { "content-type": "application/json", "content-length": data.length } }, (res) => {
      const c = [];
      res.on("data", (x) => c.push(x));
      res.on("end", () => { let b = null; try { b = JSON.parse(Buffer.concat(c).toString("utf8")); } catch { /* none */ } resolve(res.statusCode === 200 && b ? b : { error: `HTTP ${res.statusCode}${b?.error?.message ? ": " + b.error.message : ""}` }); });
    });
    r.on("timeout", () => r.destroy(new Error("timed out")));
    r.on("error", (e) => resolve({ error: e.code === "ECONNREFUSED" ? "the session proxy is not running" : e.message }));
    r.end(data);
  });
}

// When the session proxy is not running, its folder is tidied here instead (nothing else writes index.json then): the files whose
// entry names one of the chats are removed and the index is written again without them.
export function forgetOffline(sessionsDir, ids) {
  const index = path.join(sessionsDir, "index.json");
  let j;
  try { j = JSON.parse(fs.readFileSync(index, "utf8")); } catch { return { removed: 0, unknown: 0, offline: true }; }
  const want = new Set(ids);
  const entries = Array.isArray(j.entries) ? j.entries : [];
  const hit = entries.filter((e) => (e.chats || []).some((c) => want.has(c)) && typeof e.file === "string" && /^[\w.-]+$/.test(e.file));
  for (const e of hit) fs.rmSync(path.join(sessionsDir, e.file), { force: true });
  const keep = entries.filter((e) => !hit.includes(e));
  fs.writeFileSync(index + ".tmp", JSON.stringify({ ...j, entries: keep }));
  fs.renameSync(index + ".tmp", index);
  return { removed: hit.length, unknown: keep.filter((e) => !(e.chats || []).length).length, offline: true };
}

/**
 * @returns {Promise<{ok: boolean, code?: string, error?: string, chats?: number, records?: number, attachments?: number,
 *   cache_cleared?: boolean, kv?: object, kv_error?: string}>}
 */
export async function purgeChat({ home, proxyUrl, id, sessionsDir = "", archiveWaitMs = 2000 }) {
  if (!home || !fs.existsSync(path.join(home, "sessions"))) return { ok: false, code: "no-home", error: "dsh's home is not known" };
  if (typeof id !== "string" || !CHAT_ID_RE.test(id)) return { ok: false, code: "bad-id", error: "not a dsh chat id" };
  if (!(await waitArchived(home, id, archiveWaitMs))) return { ok: false, code: "not-archived", error: "archive the chat first (its work stops then)" };
  const chats = listChats(home);
  const fam = familyOf(chats, id);
  const mine = chats.filter((c) => fam.has(c.id));
  const others = chats.filter((c) => !fam.has(c.id));
  // the attachments: those the family names and no other chat names
  const want = new Set();
  for (const c of mine) { if (c.file) { try { for (const s of refsOf(recordText(c.file))) want.add(s); } catch { /* a record that does not decode names none */ } } }
  if (want.size) for (const c of others) { if (c.file) { try { for (const s of refsOf(recordText(c.file))) want.delete(s); } catch { /* as above */ } if (!want.size) break; } }
  const sessionsRoot = path.join(home, "sessions");
  // 12/07 engine 3 (0.2.0, m1207-dsh-guard): out of sessions/ first, one rename per chat folder (the same drive), and removed only
  // after that.  A removal cut in the middle (the PC went down: a user's report, 12/06) left a half-removed folder in sessions/,
  // where dsh's list reads every folder at start.  Now each chat is whole in sessions/ or whole in DSH_HOME/.sync-trash, which the
  // launcher empties before it starts dsh (dsh-home-check.mjs).  When a folder cannot be moved (open in another program), the ones
  // moved go back and nothing is removed.
  const trash = path.join(home, TRASH, String(Date.now()));
  const done = [];
  let moveError = null;
  for (const c of mine) {
    if (!inside(sessionsRoot, c.dir)) continue;
    // 12/07 (review R2): a number, not the project folder's name (up to 255 characters: with __<id> over NTFS's 255 a part)
    const to = path.join(trash, `${String(done.length).padStart(3, "0")}__${path.basename(c.dir)}`);
    try { fs.mkdirSync(trash, { recursive: true }); await renameWithRetry(c.dir, to); done.push([c.dir, to]); } catch (e) { moveError = e; break; }
  }
  if (moveError) {
    let back = 0;
    for (const [from, to] of done.reverse()) { try { fs.renameSync(to, from); back++; } catch { /* stays in the trash: removed at the next start, as asked */ } }
    if (back === done.length) fs.rmSync(trash, { recursive: true, force: true });
    const what = back === done.length ? "nothing was deleted" : `${done.length - back} chat folder(s) could not be put back and will be removed`;
    return { ok: false, code: "busy", error: `a chat's folder could not be moved (${moveError.code || moveError.message}); ${what} - try again in a moment` };
  }
  const records = done.length;
  for (const c of mine) fs.rmSync(path.join(home, "storages", "session_projcache", "sessions", `${c.id}.json`), { force: true });
  const att = path.join(home, "attachments", "v1");
  let attachments = 0;
  for (const s of want) {
    for (const p of [path.join(att, "objects", s.slice(0, 2), s), path.join(att, "file-objects", s.slice(0, 2), s), path.join(att, "files", s.slice(0, 2), s)])
      if (fs.existsSync(p) && inside(att, p) && removeTree(p)) attachments++;
  }
  let cacheCleared = false;
  const cache = path.join(home, "cache", "attachments");
  if (attachments && fs.existsSync(cache)) cacheCleared = removeTree(cache);
  try { removeTree(trash); } catch { /* 12/07: what cannot be removed now (a file in use) is removed by the launcher before dsh next starts */ }
  const ids = [...fam];
  let kv = proxyUrl ? await forgetKv(proxyUrl, ids) : { error: "no proxy address" };
  if (kv.error === "the session proxy is not running" && sessionsDir && fs.existsSync(sessionsDir)) {
    try { kv = forgetOffline(sessionsDir, ids); } catch (e) { kv = { error: `the saved files could not be tidied: ${e.message}` }; }
    return { ok: true, ids, chats: ids.length, records, attachments, cache_cleared: cacheCleared, ...(kv.error ? { kv_error: kv.error } : { kv }) };
  }
  return { ok: true, ids, chats: ids.length, records, attachments, cache_cleared: cacheCleared, ...(kv.error ? { kv_error: kv.error } : { kv: { removed: kv.removed?.length ?? 0, unknown: kv.unknown ?? 0, forgot_live: !!kv.forgot_live } }) };
}

// 11/27: the chats deleted (the relay's GET /m/chat/purged): dsh keeps a chat it has loaded in its list until it lets the chat go
// (a restart), though its files are gone; the page leaves these out.  {id: deleted at (ms)}; kept 30 days (dsh restarts long before).
const PURGED_KEEP_MS = 30 * 24 * 3600e3;
export function rememberPurged(stateDir, ids, now = Date.now()) {
  const f = path.join(stateDir, "purged-chats.json");
  const all = readPurged(stateDir, now);
  for (const id of ids) if (CHAT_ID_RE.test(id)) all[id] = now;
  fs.mkdirSync(stateDir, { recursive: true });
  fs.writeFileSync(f + ".tmp", JSON.stringify({ ids: all }));
  fs.renameSync(f + ".tmp", f);
  return Object.keys(all);
}
export function readPurged(stateDir, now = Date.now()) {
  try {
    const j = JSON.parse(fs.readFileSync(path.join(stateDir, "purged-chats.json"), "utf8"));
    const out = {};
    for (const [id, at] of Object.entries(j.ids || {})) if (CHAT_ID_RE.test(id) && now - Number(at) < PURGED_KEEP_MS) out[id] = Number(at);
    return out;
  } catch { return {}; }
}
