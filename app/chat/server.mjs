// Pack copy (11/15 S2): made by s2/make_chat_pack.py from the relay server.mjs; only the author's-PC defaults are emptied.
// Phone UI for DeepSeek Harness (2026-10-21).
// Serves the page under /m/ and passes every other request, WebSockets included, through to dsh web unchanged.
// Cloudflare Tunnel -> 127.0.0.1:3081 (this) -> 127.0.0.1:3080 (dsh web). The Host header is passed as is,
// so dsh's own checks (trusted host, Origin, the auth cookie) still decide every /api call; this server adds none.
// /m/strata answers with a few fields of Strata's /metrics so the page can show what the model is doing, and
// /m/strata/requests with the speed of each finished request (kept in strata-requests.jsonl, see below).
// POST /m/strata/start and /m/strata/stop start and stop Strata on this PC; they are the only calls here that change
// anything, so they ask dsh whether the caller is logged in (dshLoggedIn) before doing it.
// 11/15: the Strata sheet also lists the models of models/models.json, downloads one (models/model_dl.py in its own Python
// process) and starts or switches to the one picked (POST /m/strata/start?model=<id>&r=4..7&restart=1); see "--- models".
// Usage: node server.mjs   (env: DSH_MOBILE_PORT=3081, DSH_PORT=3080, STRATA_URL=http://127.0.0.1:8080,
//                           STRATA_START=<.ps1>, STRATA_STOP=<.ps1>, UNITY_BUSY=<.json>,
//                           DSH_MOBILE_ALLOWED_HOSTS=<public name>[,<more>])
//
// 11/14 (stage 1 of release/security/PLAN.md): this server now has a gate of its own in front of everything:
//  - Host fence: only the loopback names (127.0.0.1, localhost, [::1], any port) and the public names given in
//    DSH_MOBILE_ALLOWED_HOSTS (or, when that is unset, allowed-hosts.txt beside this file) are served; any other Host
//    gets 421, WebSocket upgrades included. With neither set only loopback is served (said once at start).
//  - A request that changes something (any method but GET/HEAD) and every WebSocket upgrade must carry an Origin of
//    this same host and no Sec-Fetch-Site other than same-origin; otherwise 403.
//  - /m/strata and /m/strata/requests need a dsh login, asked of dsh the same way as for start/stop (dshCookieOk).
//  - Protective headers on every answer: CSP (strict for the phone page, frame-ancestors only for dsh's own answers),
//    nosniff, Referrer-Policy no-referrer, X-Frame-Options.
import { execFile, spawn } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
// 11/27 engine 3 (0.2.0, m1127-gui-delete): deleting a chat completely (chat-purge.mjs beside this file; the launcher passes
// SYNC_DSH_HOME and SYNC_PROXY_URL).  Without the file or the two, POST /m/chat/purge answers 404 and nothing else changes.
const Purge = await import("./chat-purge.mjs").catch((e) => { if (e.code !== "ERR_MODULE_NOT_FOUND") console.log(`dsh mobile: chat-purge.mjs を読めません（${e.message}）`); return null; });
const Remote = await import("./remote.mjs").catch((e) => { if (e.code !== "ERR_MODULE_NOT_FOUND") console.log(`dsh mobile: remote.mjs を読めません（${e.message}）`); return null; });   // 11/15 係 R: スマホの接続

const PORT = Number(process.env.DSH_MOBILE_PORT || 3081);
const DSH = { host: "127.0.0.1", port: Number(process.env.DSH_PORT || 3080) };
const STRATA = process.env.STRATA_URL || "http://127.0.0.1:8080";
const HERE = path.dirname(fileURLToPath(import.meta.url));
// 11/15: the page's folder and where this server keeps its logs can be moved (DSH_MOBILE_PUBLIC, DSH_MOBILE_STATE_DIR),
// so a copy can be tried beside the real one without touching its files. Unset = as before (public/ and this folder).
const PUBLIC = process.env.DSH_MOBILE_PUBLIC || path.join(HERE, "public");
const STATE_DIR = process.env.DSH_MOBILE_STATE_DIR || HERE;
// 11/15: the models the Strata sheet lists, downloads and starts (models/models.json; see "--- models" below)
const MODELS_CATALOG = process.env.DSH_MODELS_CATALOG || path.join(HERE, "models", "models.json");
const MODELS_STATE = process.env.DSH_MODELS_STATE || path.join(HERE, "models", "state");
const MODELS_DL = process.env.DSH_MODELS_DL || path.join(HERE, "models", "model_dl.py");
const MODELS_HF_ENDPOINT = process.env.DSH_MODELS_HF_ENDPOINT || ""; // only to try it against a stand-in Hugging Face
// 11/15 係 C: the Hugging Face token of this app (SYNC_HOME\hf as HF_HOME). Only for a relay the launcher started; otherwise none.
const HF_APP_HOME = process.env.SYNC_HOME ? path.join(process.env.SYNC_HOME, "hf") : null;
// 11/15 app1115: when the launcher (tools\night\launcher\sync.py) started this relay, it says where it is (SYNC_LAUNCHER, and its
// Python in SYNC_PYTHON); starting, switching and stopping Strata then go through it (sync.py up/down), and so do the settings
// (/m/settings) and "stop everything" (/m/shutdown). STRATA_CONTROL=ps1 keeps the old way (start-strata-full.ps1 with a fixed
// settings file), which is also what a relay started without SYNC_LAUNCHER (this PC's everyday one) does.
const LAUNCHER = process.env.STRATA_CONTROL === "ps1" ? null : process.env.SYNC_LAUNCHER || null;
const SYNC_PY = process.env.SYNC_PYTHON || "python";
const STRATA_START = process.env.STRATA_START || ""; // pack copy: no start script in the app (the launcher, SYNC_LAUNCHER, starts Strata)
const STRATA_STOP = process.env.STRATA_STOP || ""; // pack copy: likewise
// 11/9: the start buttons choose one of two settings, as the page asks (POST /m/strata/start?preset=syncm|syncs), with
// the same room for the other apps as the PC's shortcut: Sync-M (the usual one, higher quality) or Sync-S (faster decode,
// lower quality); both with tail skip from 11/9 night. Both read pictures (the reader starts when a picture comes), so there is
// no picture choice any more (10/30-11/9: ?mode=text|vision; an old page's request now starts Sync-M).
const STRATA_CONFIGS = {
  syncm: process.env.STRATA_CONFIG_SYNCM || "",
  syncs: process.env.STRATA_CONFIG_SYNCS || "",
};
const STRATA_OTHERS_GIB = Number(process.env.STRATA_TARGET_OTHERS_GIB || 3);
const UNITY_BUSY = process.env.UNITY_BUSY || ""; // pack copy: no Unity sessions to announce
const POWERSHELL = path.join(process.env.SystemRoot || "C:\\Windows", "System32", "WindowsPowerShell", "v1.0", "powershell.exe");
const TYPES = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".webmanifest": "application/manifest+json",
  ".ttf": "font/ttf",
  ".txt": "text/plain; charset=utf-8",
};
const HOP = new Set(["connection", "keep-alive", "proxy-connection", "transfer-encoding", "upgrade"]);

// --- 11/14: the gate (Host fence, Origin, protective headers) ---
const LOOPBACK = new Set(["127.0.0.1", "localhost", "[::1]"]);
// The public names (the tunnel's name and any other a phone really uses) come from the environment or a file, never
// from this code: "a.example.net, b.example.net:8443" or one per line in allowed-hosts.txt (# starts a comment).
// A name without a port matches a Host without a port (what a browser sends for https on 443).
function readAllowedHosts() {
  let raw = process.env.DSH_MOBILE_ALLOWED_HOSTS;
  let from = "DSH_MOBILE_ALLOWED_HOSTS";
  if (raw == null) {
    from = "allowed-hosts.txt";
    try { raw = fs.readFileSync(path.join(HERE, "allowed-hosts.txt"), "utf8"); } catch { raw = ""; from = null; }
  }
  const names = new Set();
  for (const line of raw.split(/\r?\n/)) {
    for (let w of line.replace(/#.*$/, "").split(/[\s,]+/)) {
      w = w.trim().toLowerCase().replace(/^https?:\/\//, "").replace(/\/+$/, "");
      if (!w) continue;
      if (/^[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:\d{1,5})?$/.test(w)) names.add(w);
      else console.log(`dsh mobile: ${from} の「${w}」は名前の形でないので使いません`);
    }
  }
  return { names, from };
}
const ALLOWED = readAllowedHosts();

function hostAllowed(host) {
  if (!host) return false;
  host = String(host).toLowerCase();
  if (ALLOWED.names.has(host)) return true;
  const m = host.match(/^(\[[0-9a-f:.]+\]|[^:[\]]+)(?::\d{1,5})?$/);
  return !!m && LOOPBACK.has(m[1]);
}

// null when the request may change something; otherwise why not. Browsers send Origin with every POST/PUT/DELETE
// and every WebSocket, so a missing one is refused too (11/14: before, a missing Origin passed).
function crossSiteReason(req) {
  const site = req.headers["sec-fetch-site"];
  if (site && site !== "same-origin") return `Sec-Fetch-Site: ${site}`;
  const origin = req.headers.origin;
  if (!origin) return "no Origin";
  let u;
  try { u = new URL(origin); } catch { return "bad Origin"; }
  if ((u.protocol !== "https:" && u.protocol !== "http:") || u.host !== String(req.headers.host || "").toLowerCase()) return "Origin of another site";
  return null;
}

// The phone page: own scripts and styles only (no inline script; inline style attributes are not needed since
// store.js h() sets style through the CSSOM), images also from data: (the background photo in app.css) and blob:
// (pictures in a conversation), fetch and the WebSocket to this host only. ws/wss are named as well as 'self' because
// older Safari did not count them as 'self'. The host is one the fence let in, so it is safe to write here.
function pageCsp(host) {
  return [
    "default-src 'self'", "script-src 'self'", "style-src 'self'", "img-src 'self' data: blob:", "font-src 'self'",
    `connect-src 'self' wss://${host} ws://${host}`, "media-src 'self' blob:", "manifest-src 'self'", "worker-src 'self'",
    "object-src 'none'", "frame-ancestors 'none'", "base-uri 'none'", "form-action 'self'",
  ].join("; ");
}
// dsh's own answers (its PC page, /api, /plugins): its page may frame its own pages, so 'self' here, and the policy
// is added beside whatever dsh sends (two policies both apply), never instead of it.
const DSH_CSP = "frame-ancestors 'self'";
const RELAY_JSON_CSP = "default-src 'none'; frame-ancestors 'none'";

function setBaseHeaders(res) {
  res.setHeader("x-content-type-options", "nosniff");
  res.setHeader("referrer-policy", "no-referrer");
}

function refuse(req, res, code, message) {
  logAccess(req, res);
  res.writeHead(code, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", "content-security-policy": RELAY_JSON_CSP, "x-frame-options": "DENY" });
  res.end(JSON.stringify({ ok: false, error: message }));
}

function sendJson(res, body, code = 200) {
  res.writeHead(code, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", "content-security-policy": RELAY_JSON_CSP, "x-frame-options": "DENY" });
  res.end(JSON.stringify(body));
}

// The page's version: the newest modification time in public/. index.html carries it (meta tag and ?v= on every
// script and style URL), and /m/version reports the current one, so a phone that kept an old page can tell and reload.
function version() {  // pack copy: the version stamped at build time (version.json beside this file) comes first
  try { const v = JSON.parse(fs.readFileSync(path.join(HERE, "version.json"), "utf8")).version_ms; if (v) return String(v); } catch { /* none: from the files */ }
  let newest = 0;
  for (const f of fs.readdirSync(PUBLIC)) {
    try { newest = Math.max(newest, fs.statSync(path.join(PUBLIC, f)).mtimeMs); } catch { /* removed meanwhile */ }
  }
  return String(Math.round(newest));
}

// Only flat file names inside public/, so no path can climb out of it.
// no-store, not just no-cache: a phone browser or a CDN in between must never keep an older copy of these files.
// 11/14: the bundled font (public/*.ttf, 2.3 MB) is the exception: it never changes under the same name, and fetching it
// on every page load over the tunnel would be slow, so the phone may keep it for 30 days (private: not a CDN in between).
function serveStatic(req, res, name) {
  if (!/^[A-Za-z0-9._-]+$/.test(name) || name.startsWith(".")) return notFound(res);
  const file = path.join(PUBLIC, name);
  fs.readFile(file, (err, data) => {
    if (err) return notFound(res);
    const ext = path.extname(name);
    res.writeHead(200, {
      "content-type": TYPES[ext] || "application/octet-stream",
      "cache-control": ext === ".ttf" ? "private, max-age=2592000, immutable" : "no-store",
      "content-security-policy": pageCsp(String(req.headers.host).toLowerCase()),
      "x-frame-options": "DENY",
      ...(ext === ".html" ? { "cross-origin-opener-policy": "same-origin" } : {}),
    });
    res.end(name === "index.html" ? data.toString("utf8").replaceAll("__V__", version()) : data);
  });
}

// One line per request for the page itself (not the dsh traffic, nor the polling), to see what a phone really fetched.
const ACCESS_LOG = path.join(STATE_DIR, "access.log");
// 10/31: a dsh token opened as /m/?token=... was written here in plain text; keep the name, hide the value.
const hideSecrets = (u) => String(u).replace(/([?&](?:token|access_token|auth)=)[^&#]*/gi, "$1***");
function logAccess(req, res) {
  res.on("finish", () => {
    const line = `${new Date().toISOString()} ${req.method} ${hideSecrets(req.url)} ${res.statusCode} ${(req.headers["user-agent"] || "").slice(0, 70)}\n`;
    fs.appendFile(ACCESS_LOG, line, () => {});
  });
}

function notFound(res) {
  res.writeHead(404, { "content-type": "text/plain; charset=utf-8", "content-security-policy": RELAY_JSON_CSP, "x-frame-options": "DENY" });
  res.end("not found");
}

// --- Strata's state and the speed of each request ---
// Strata's /metrics carries `live` (what it is doing now: state, phase "thinking"/"answering", tokens generated so far)
// and `requests` (its last 12 finished requests; ?requests=all gives the 500 it keeps). It keeps them in memory only,
// so every request seen is also written to strata-requests.jsonl: a message's speed can still be shown after Strata
// restarts. The page matches a message to its request by the output tokens and the time it ended.
const REQ_LOG = path.join(STATE_DIR, "strata-requests.jsonl");
const reqs = new Map(); // Strata's request id -> row, oldest first
let snapshot = { online: false };
// 11/27 (0.2.0, engine 2; the settings page's 12): the experts' places (server.py's "placement") - the last one known is kept in
// STATE_DIR\placement-last.json and shown with running false while Strata does not answer or does not know it
const PLACE_FILE = path.join(STATE_DIR, "placement-last.json");
let lastPlacement = null;
try { const j = JSON.parse(fs.readFileSync(PLACE_FILE, "utf8")); if (j && typeof j.experts_gib === "number") lastPlacement = j; } catch { /* none yet */ }
function placementOf(p) {
  if (p && typeof p.experts_gib === "number") {
    if (!lastPlacement || p.at !== lastPlacement.at) fs.writeFile(PLACE_FILE, JSON.stringify(p), () => {});
    lastPlacement = p;
    return p;
  }
  return lastPlacement ? { ...lastPlacement, running: false } : null;
}
let wasOnline = false;
let lastAsked = 0;

function loadRequests() {
  let text = "";
  try { text = fs.readFileSync(REQ_LOG, "utf8"); } catch { return; }
  for (const line of text.split("\n")) {
    try { const r = JSON.parse(line); if (r && r.id) reqs.set(r.id, r); } catch { /* a cut-off last line */ }
  }
  // keep the file from growing for ever: the newest 20000 (a few weeks of work)
  if (reqs.size > 20000) {
    const keep = [...reqs.values()].slice(-20000);
    reqs.clear();
    for (const r of keep) reqs.set(r.id, r);
    fs.writeFileSync(REQ_LOG, keep.map((r) => JSON.stringify(r)).join("\n") + "\n");
  }
}

function recordRequests(list) {
  let lines = "";
  for (const q of list || []) {
    if (!q || !q.id || reqs.has(q.id) || q.time == null) continue;
    // Fallback for engines whose DONE line omits field 14 (prompt_read): use prompt_tokens - reused when not cancelled
    const read = q.prompt_read ?? (q.prompt_tokens != null && q.reused != null && q.finish !== "cancel"
      ? Math.max(0, q.prompt_tokens - q.reused) : null);
    const row = {
      id: q.id, end: Math.round((q.time + (q.duration_s || 0)) * 1000), out: q.output_tokens ?? null,
      tps: q.decode_tok_s ?? null, first: q.first_engine_token_s ?? null, dur: q.duration_s ?? null,
      prompt: q.prompt_tokens ?? null, reused: q.reused ?? null, finish: q.finish ?? null,
      // 10/31: the prompt tokens actually read (not reused) and the time they took, for the prefill speed on the page
      read, pms: q.prompt_ms ?? null,
    };
    reqs.set(row.id, row);
    lines += JSON.stringify(row) + "\n";
  }
  if (lines) fs.appendFile(REQ_LOG, lines, () => {});
}

// 11/17 係 W6: the engine's GET /v1/status says "restart_note": "seat_short" when it died in a chat and could not start again with
// enough GPU memory (or only started slow). The page then suggests a lighter model. Read every 5 s (and whenever /metrics fails,
// as the server can answer while the engine is down); null = nothing to say, or an older engine without the field.
let restartNote = null;
let noteAt = 0;
// 11/27 engine 3 (0.2.0, m1127-use-lanapi): Strata with an API key answers 401 without it, this relay's /v1/status and /metrics
// included (the status line went blank).  The launcher passes the key as STRATA_API_KEY.
const STRATA_AUTH = process.env.STRATA_API_KEY ? { authorization: `Bearer ${process.env.STRATA_API_KEY}` } : {};
async function pollRestartNote() {
  if (Date.now() - noteAt < 5000) return;
  noteAt = Date.now();
  try {
    const r = await fetch(`${STRATA}/v1/status`, { headers: STRATA_AUTH, signal: AbortSignal.timeout(2000) });
    if (!r.ok) { restartNote = null; return; }
    const j = await r.json();
    restartNote = typeof j.restart_note === "string" ? j.restart_note : null;
  } catch { restartNote = null; }
}

// 11/27 engine 3 (0.2.0, P5 of m1127-radeon-pin; the owner's OK 17:0x): the engine writes "strata stop: <code> | <detail>" as
// its last line when it stops itself (the watchdog, a copy it cannot issue; include/strata/core/stop_reason.hpp).  The
// launcher's last start is SYNC_HOME\run\cfg\started.json (the log and its size then; sync_ctx.note_start); serve's own
// restarts write on in the same log.  The status sheet shows the last such stop since that start.  On /m/strata only what the
// log grew by is read (whole lines, at most 4 MiB at once); the code goes to the page, which has its own words for it.
const STARTED_JSON = process.env.SYNC_STARTED_JSON ||
  (process.env.SYNC_HOME ? path.join(process.env.SYNC_HOME, "run", "cfg", "started.json") : "");
const STOP_RE = /strata stop: ([A-Za-z0-9_-]+) \| ?/g;
const STOP_MAX_READ = 4 * 1024 * 1024;
let stopSeen = { key: "", log: "", pos: 0, last: null, count: 0 };
function lastStop() {
  if (!STARTED_JSON) return null;
  try {
    const st = fs.statSync(STARTED_JSON);
    const key = `${st.mtimeMs}:${st.size}`;
    if (key !== stopSeen.key) {            // a new start (or the first look): from its place in the log
      const j = JSON.parse(fs.readFileSync(STARTED_JSON, "utf8"));
      stopSeen = { key, log: typeof j.log === "string" ? j.log : "", pos: Number(j.log_offset) || 0, last: null, count: 0 };
    }
    if (!stopSeen.log) return null;
    const size = fs.statSync(stopSeen.log).size;
    if (size < stopSeen.pos) Object.assign(stopSeen, { pos: 0, last: null, count: 0 });   // the log was made again
    if (size > stopSeen.pos) {
      const from = Math.max(stopSeen.pos, size - STOP_MAX_READ);
      const buf = Buffer.alloc(size - from);
      const fd = fs.openSync(stopSeen.log, "r");
      try { fs.readSync(fd, buf, 0, buf.length, from); } finally { fs.closeSync(fd); }
      const end = buf.lastIndexOf(10);    // whole lines only: a line still being written is read the next time
      if (end >= 0) {
        for (const m of buf.subarray(0, end + 1).toString("utf8").matchAll(STOP_RE)) { stopSeen.last = m[1]; stopSeen.count += 1; }
        stopSeen.pos = from + end + 1;
      }
    }
    return stopSeen.last ? { code: stopSeen.last, count: stopSeen.count } : null;
  } catch { return null; }
}

// 12/26 engine 3 (the manager 21:47; the owner: the live tok/s moved once a second and was not the number shown at the end): the fields that
// move while a reply is read or written.  GET /m/strata/live gives them alone; Strata is asked then (serve's small answer, /metrics?live=1),
// at most once in LIVE_MIN_MS however many pages look - nothing is asked when no page looks.  tok_mean: the whole reply's mean (thinking and
// writing), the same thing as the final number.  Two answers are ordered by the time serve measured them (live.at).
// SYNC_LIVE_MS: how often a page asks (default 250; 0: not at all, once a second as before).
const LIVE_EVERY_MS = (() => { const v = Number(process.env.SYNC_LIVE_MS ?? 250); return !Number.isFinite(v) ? 250 : v <= 0 ? 0 : Math.max(100, Math.min(1000, v)); })();
const LIVE_MIN_MS = Math.max(0, LIVE_EVERY_MS - 50);
let liveNow = null;   // the newest {at, ...}
let liveRun = null;
let liveAsked = 0;
function noteLive(live, chat) {
  const at = typeof live.at === "number" ? Math.round(live.at * 1000) : Date.now();
  if (liveNow && at < liveNow.at && liveNow.at - at < 5000) return liveNow;   // an older look that came back later
  liveNow = { at, state: live.state, phase: live.phase, tok_s: live.tok_s, generated: live.generated, prompt_read: live.prompt_read,
    prompt_total: live.prompt_total, chat, stage: chat ? live.stage ?? null : null, stage_tokens: chat ? live.stage_tokens ?? null : null,
    stage_tok_s: chat ? live.stage_tok_s ?? null : null, stage_s: chat ? live.stage_s ?? null : null,
    read_pct: chat ? live.read_pct ?? null : null, tok_mean: chat ? live.tok_s_mean ?? null : null };
  return liveNow;
}
function pullLive() {
  if (liveRun) return liveRun;
  if (liveNow && Date.now() - liveAsked < LIVE_MIN_MS) return Promise.resolve(true);
  liveAsked = Date.now();
  liveRun = (async () => {
    try {
      const [r, cur] = await Promise.all([fetch(`${STRATA}/metrics?live=1`, { headers: STRATA_AUTH, signal: AbortSignal.timeout(1500) }), proxyCurrent()]);
      if (!r.ok) return false;
      const m = await r.json();
      if (!snapshot.online) return false;
      Object.assign(snapshot, noteLive(m.live || {}, (cur && cur.chat) || null));
      recordRequests(m.requests);
      return true;
    } catch { return false; }
  })().finally(() => { liveRun = null; });
  return liveRun;
}
async function strataLive(res) {
  lastAsked = Date.now();
  if (!LIVE_EVERY_MS) return sendJson(res, { online: false, every: 0 });
  const ok = snapshot.online && await pullLive();
  if (!ok || !liveNow) return sendJson(res, { online: false, every: LIVE_EVERY_MS });
  sendJson(res, { online: true, every: LIVE_EVERY_MS, ...liveNow, age_ms: Math.max(0, Date.now() - liveNow.at) });
}

async function pollStrata() {
  pollRestartNote();
  try {
    const all = !wasOnline; // just came up (or this server just started): take every request it still keeps
    const r = await fetch(`${STRATA}/metrics${all ? "?requests=all" : ""}`, { headers: STRATA_AUTH, signal: AbortSignal.timeout(2500) });
    if (!r.ok) throw new Error(`metrics ${r.status}`);
    const m = await r.json();
    const live = m.live || {};
    snapshot = {
      online: true, state: live.state, phase: live.phase, tok_s: live.tok_s, generated: live.generated,
      max_tokens: live.max_tokens, prompt_read: live.prompt_read, prompt_total: live.prompt_total,
      images: !!(m.engine && m.engine.images), model: (m.engine && m.engine.model) || null, at: Date.now(),
    };
    snapshot.model_row = rowView(snapshot.model, false);   // 12/04 engine 3 (Melc): the running model's row (see rowView)
    // 0.2.2 #16 (12/16 engine 3, agreed with engine 1): the picture reader's limit in tokens (0 = none), the side of one token in
    // px and "cpu" or "gpu", which serve gives only when it has its own reader (Melc's tower or mtmd).  The page shrinks a
    // picture to that area (attach.js), so a raised limit needs no change of the page.
    const eng = m.engine || {};
    if (Number.isFinite(eng.image_max_tokens) && eng.image_max_tokens >= 0) snapshot.image_max_tokens = eng.image_max_tokens;
    if (Number.isFinite(eng.image_token_px) && eng.image_token_px > 0) snapshot.image_token_px = eng.image_token_px;
    if (eng.image_reader === "cpu" || eng.image_reader === "gpu") snapshot.image_reader = eng.image_reader;
    // 11/27 (0.2.0, engine 2; the chat page's 4, 5, 9, 10, agreed with engine 3): the dsh chat Strata works for now (the
    // proxy's request in flight) and the request's stage with its mean since the stage began (server.py).  With no chat
    // known the stage fields stay null: the page shows them on the chat they belong to only.
    const cur = await proxyCurrent();
    const chat = (cur && cur.chat) || null;
    Object.assign(snapshot, { chat, waiting: (cur && Array.isArray(cur.waiting) ? cur.waiting : []),
      stage: chat ? live.stage ?? null : null, stage_tokens: chat ? live.stage_tokens ?? null : null,
      stage_tok_s: chat ? live.stage_tok_s ?? null : null, stage_s: chat ? live.stage_s ?? null : null,
      read_pct: chat ? live.read_pct ?? null : null, placement: placementOf(m.placement),   // 11/27 (engine 2): 12
      // 12/15 (draft-cvec-cache-1215 (b), engine 3): the proxy's "the chat in flight is read again from the start" ({why, tokens, images})
      reread: chat && cur && cur.reread && typeof cur.reread === "object" ? cur.reread : null,
      // 0.3.1 P1-8 & P2-7: surface low-disk SSD cache pause flag & live proxy counts to Web UI
      ssd_save_paused_low_disk: !!(cur && cur.ssd_save_paused_low_disk),
      ssd_save_paused_info: cur && cur.ssd_save_paused_info && typeof cur.ssd_save_paused_info === "object" ? cur.ssd_save_paused_info : null,
      active_count: cur && Number.isFinite(Number(cur.active_count)) ? Number(cur.active_count) : 0,
      queued_count: cur && Number.isFinite(Number(cur.queued_count)) ? Number(cur.queued_count) : 0 });
    Object.assign(snapshot, noteLive(live, chat));   // 12/26: the same fields by the newest look (and tok_mean)
    // 0.2.2 #16 part 3 (12/16 engine 3; the author's decision 10:0x, agreed with engine 1 10:15): serve's live.image_read while it
    // reads a picture of the turn on the CPU reader ({on: "cpu", why, n, of}; null on the GPU or when it reads none).  For the
    // chat in flight only, as reread: the page shows one line.  Only "cpu", the four whys and whole numbers pass.
    const ir = live.image_read;
    snapshot.image_read = chat && ir && typeof ir === "object" && ir.on === "cpu" ? {
      on: "cpu", why: ["cpu_only", "no_room", "gpu_failed", "not_started"].includes(ir.why) ? ir.why : null,
      n: Number.isInteger(ir.n) && ir.n > 0 ? ir.n : null, of: Number.isInteger(ir.of) && ir.of > 0 ? ir.of : null } : null;
    recordRequests(m.requests);
    wasOnline = true;
  } catch {
    snapshot = { online: false, at: Date.now(), placement: placementOf(null) };   // 11/27 (engine 2): the last places
    try { snapshot.last_row = rowView((readJson(choiceFile()) || {}).model, true); } catch { /* no last start */ }   // 12/04 engine 3 (Melc)
    wasOnline = false;
  }
}

// 12/04 engine 3 (Melc; the manager's decisions 17:27 B item 4, C and D): the running model's row of the list, found by the row's
// "match" as modelsView does (before, the page read "sync-<x>" out of the engine's name: with Melc-L, whose engine is named melc-l,
// it showed the last Sync or "Sync-M").  The page names it by the row: name, and base_name for the title ("Qwen4-35B-A3B Melc-L";
// a row without one is a Sync, titled as before).  Offline, last_row is the row of the last start (choice.json, by id), so a PC
// that runs Melc-L only does not show "Sync-M" before Strata is up.  One row is kept until the name or the list changes.
let rowMemo = { key: "", row: null };
function rowView(model, byId) {
  if (!model || typeof model !== "string") return null;
  let mt = 0;
  try { mt = fs.statSync(MODELS_CATALOG).mtimeMs; } catch { /* no list */ }
  const key = `${byId ? "id" : "match"}\n${model}\n${mt}`;
  if (rowMemo.key !== key) {
    const ms = readCatalog().models || [];
    const m = byId ? ms.find((x) => x.id === model) : ms.find((x) => { try { return x.match && new RegExp(x.match, "i").test(model); } catch { return false; } });
    // 12/18 engine 3 (Balt-M): the efforts the row offers and their names (null: dsh's list and names, as before)
    rowMemo = { key, row: m ? { id: m.id, name: m.name || m.id, base_name: m.base_name || null, shape: m.shape || null,
                                efforts: Array.isArray(m.efforts) ? m.efforts : null,
                                effort_labels: m.effort_labels && typeof m.effort_labels === "object" ? m.effort_labels : null,
                                effort_fallback: typeof m.effort_fallback === "string" ? m.effort_fallback : null,   // c
                                r_rule: m.r_rule || null } : null };   // 12/19: the recommended R's rule (Spec.rec)
  }
  return rowMemo.row;
}

// Every second while a page is looking (it asks every 1-3 s), every 15 s otherwise: often enough to see each request,
// since Strata's answer lists the last 12.
// 12/01 engine 3 (0.2.0): the wait is kept so a page that opens while nobody looked (the loop is on its 15 s step) wakes it at once
// (before, the first message after opening showed the old text for up to 15 s: the chat and the stage were not known yet)
let strataTimer = null;
async function strataLoop() {
  strataTimer = null;
  await pollStrata();
  strataTimer = setTimeout(strataLoop, Date.now() - lastAsked < 30000 ? 1000 : 15000);
}
function wakeStrata() {
  if (strataTimer === null) return;      // a poll is running: it sets its own next step from lastAsked
  clearTimeout(strataTimer);
  strataLoop();
}

// 11/27 (engine 2): the proxy (the launcher passes SYNC_PROXY_URL, as for the chat purge); none: chat and stage stay null
const PROXY_URL = process.env.SYNC_PROXY_URL || "";
async function proxyCurrent() {
  if (!PROXY_URL) return null;
  try {
    const r = await fetch(`${PROXY_URL}/proxy/current`, { signal: AbortSignal.timeout(1500) });
    return r.ok ? await r.json() : null;
  } catch { return null; }
}

function strataStatus(res) {
  const now = Date.now();
  const idle = now - lastAsked >= 30000;
  lastAsked = now;
  if (idle) wakeStrata();
  const age_ms = typeof snapshot.at === "number" ? Math.max(0, now - snapshot.at) : 0;
  const vis = visionInfoOf(currentSpec());
  sendJson(res, { ...snapshot, ...vis, age_ms, restart_note: restartNote, last_stop: lastStop(), job: jobView() });   // 11/27 P5: last_stop
}

// 12/26 engine 3 (the manager 21:47): the speed line under a reply that just ended.  Strata has the request's row before the reply's last event,
// but this relay learned of it at its next look (once a second), and the page asked again only 3 s later.  With fresh=1 Strata is asked
// now; requests that come together share one look, and two looks are FRESH_MIN_MS apart.  (live=1: the small answer; an older serve gives all)
const FRESH_MIN_MS = 100;
let freshRun = null;
let freshAt = 0;
function pullRequests() {
  if (!freshRun) freshRun = (async () => {
    const wait = FRESH_MIN_MS - (Date.now() - freshAt);
    if (wait > 0) await new Promise((r) => setTimeout(r, wait));
    freshAt = Date.now();
    try {
      const r = await fetch(`${STRATA}/metrics?live=1`, { headers: STRATA_AUTH, signal: AbortSignal.timeout(1500) });
      if (r.ok) recordRequests((await r.json()).requests);
    } catch { /* Strata is away: the page asks again */ }
  })().finally(() => { freshRun = null; });
  return freshRun;
}

// ?from=&to= (ms): the rows that ended in that window, at most 3000.  &fresh=1: Strata is asked first (12/26)
async function strataRequests(res, url) {
  if (url.searchParams.get("fresh") === "1" && snapshot.online) await pullRequests();
  const from = Number(url.searchParams.get("from")) || 0;
  const to = Number(url.searchParams.get("to")) || Date.now() + 60000;
  const items = [...reqs.values()].filter((r) => r.end >= from && r.end <= to).slice(-3000);
  sendJson(res, { items });
}

// --- starting and stopping Strata ---
// Start runs the start script STRATA_START (push the other programs out to the pagefile, start Strata in its own
// minimized window, wait until it answers, report whether every expert fits in RAM); its output goes to a log the page
// shows. Stop runs stop-strata.ps1 (ends the server that listens on 8080, and with it the engine).
// 12/07 engine 3 (the person's word 00:53: the start-fails-once fix, guard 2): on Windows the launcher's steps run in one
// detached Python (no PowerShell, no pipe to this relay), each step with its output straight into the log file.  Before, the
// steps ran in a PowerShell that was not detached and piped their output through Add-Content: when the launcher restarted this
// relay in the middle of a start (12/04: a model switch across the long context), the PowerShell went with it and the launcher's
// next print failed (OSError 22, tried 12/07), so the first press never started the engine.  The job is kept in
// STATE_DIR\strata-job.json: the runner beats it every 10 s and writes endedAt and code at the end, and a relay started again
// reads it back (a job whose runner has not beaten for 60 s is taken as ended, code -1).
const JOB_FILE = path.join(STATE_DIR, "strata-job.json");
const JOB_RUNNER = [
  "import json, os, subprocess, sys, threading, time",
  "c = json.loads(sys.argv[1])",
  "lock, done = threading.Lock(), threading.Event()",
  "def put(**kw):",
  "    with lock:",
  "        try:",
  "            j = json.load(open(c['job'], encoding='utf-8'))",
  "            if j.get('id') != c['id']:",
  "                return True",
  "            j.update(kw)",
  "            with open(c['job'] + '.run', 'w', encoding='utf-8') as f:",
  "                json.dump(j, f)",
  "            os.replace(c['job'] + '.run', c['job'])",
  "            return True",
  "        except (OSError, ValueError):",
  "            return False",
  "def beat():",
  "    while not done.is_set():",
  "        put(beat=int(time.time() * 1000), pid=os.getpid())",
  "        done.wait(10)",
  "threading.Thread(target=beat, daemon=True).start()",
  "code = 0",
  "for s in c['steps']:",
  "    try:",
  "        with open(c['log'], 'ab') as out:",
  "            code = subprocess.call([s['file']] + s['args'], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, creationflags=c['flags'])",
  "    except OSError as e:",
  "        code = -1",
  "        with open(c['log'], 'a', encoding='utf-8') as out:",
  "            out.write(str(e) + chr(10))",
  "    if code:",
  "        break",
  "done.set()",
  "for i in range(10):",
  "    if put(endedAt=int(time.time() * 1000), code=code, lost=False):",
  "        break",
  "    time.sleep(0.2)",
  "sys.exit(code)",
].join("\n");
function saveJob(j) {
  try { fs.writeFileSync(JOB_FILE + ".tmp", JSON.stringify(j)); fs.renameSync(JOB_FILE + ".tmp", JOB_FILE); } catch { /* the page still has it in memory */ }
}
function loadJob(atStart = false) {
  try {
    const j = JSON.parse(fs.readFileSync(JOB_FILE, "utf8"));
    if (!(j && typeof j === "object" && j.id && j.log && j.runner)) return null;
    // 12/07 (engine 2's review S4): at the relay's start, not a job that ended over 10 minutes ago (the page would not show it) or
    // one started over 3 hours ago without its end (no start takes that long)
    if (atStart && (j.endedAt ? Date.now() - j.endedAt > 10 * 60000 : Date.now() - j.startedAt > 3 * 3600000)) return null;
    return j;
  } catch { return null; }
}
const pidAlive = (pid) => { if (!pid) return false; try { process.kill(pid, 0); return true; } catch (e) { return e.code === "EPERM"; } };
const exitCode = (c) => (typeof c === "number" && c > 0x7fffffff ? c - 0x100000000 : c);   // S3: Windows' DWORD as signed
// what the runner wrote (its end, its beat).  12/07 (engine 2's review S1): a runner silent for 60 s is gone only when its process is
// gone too (or after 10 minutes of silence: the pid may be another program's by then); a job taken as gone whose runner beats again
// (the PC slept) is running again
function syncJob() {
  if (!job || !job.runner) return;
  const f = loadJob();
  const same = f && f.id === job.id;
  if (job.endedAt) {
    if (job.lost && same && f.endedAt && !f.lost) { job.endedAt = f.endedAt; job.code = f.code ?? null; delete job.lost; }
    else if (job.lost && same && (f.beat || 0) > job.endedAt) { delete job.endedAt; delete job.code; delete job.lost; job.beat = f.beat; saveJob(job); }
    return;
  }
  if (same) {
    if (f.endedAt && !f.lost) { job.endedAt = f.endedAt; job.code = f.code ?? null; return; }
    if (f.beat) job.beat = f.beat;
    if (f.pid) job.pid = f.pid;
  }
  const quiet = Date.now() - Math.max(job.beat || 0, job.startedAt);
  if (quiet > 60000 && (!pidAlive(job.pid) || quiet > 600000)) { job.endedAt = Date.now(); job.code = -1; job.lost = true; saveJob(job); }
}
let job = loadJob(true); // {kind, startedAt, endedAt, code, log} (12/07: read back from strata-job.json when this relay starts)
syncJob();
setInterval(syncJob, 2000).unref();

function jobView() {
  if (!job) return null;
  if (job.endedAt && Date.now() - job.endedAt > 10 * 60000) return null;
  let tail = [];
  try { tail = fs.readFileSync(job.log, "utf8").replace(/^﻿/, "").split(/\r?\n/).filter((l) => l.trim()).slice(-12); } catch { /* not yet */ }
  return { kind: job.kind, mode: job.mode || null, model: job.model || null, r: job.r ?? null, restart: !!job.restart,
    startedAt: job.startedAt, endedAt: job.endedAt || null, code: job.code ?? null, tail };
}

// Not detached: Windows PowerShell started detached (without a console) exits at once without running anything
// (tried 2026-10-22). Processes started this way outlive this server anyway (tried the same day: a child and the
// program it started both kept running after node exited), so restarting the relay does not stop a Strata start.
// PowerShell itself writes every line the script prints (all streams) to the log, as UTF-8.
// 11/15: steps = [[script, extra], ...] run one after another in the same PowerShell, stopping at the first that fails
// (switching models = stop, then start). A single script with its extra still works as before.
// 11/17 W1 (I-7): on Windows the steps still run in one PowerShell as before. Elsewhere (Linux) there is no PowerShell: each
// step is the launcher's Python started directly, one after another, stopping at the first that fails. A step is
// [script, extra] (a .ps1 and its argument text, Windows only) or {exe, args: [..]} (a program and its arguments).
// job-cmd-begin
const IS_WIN = process.platform === "win32";
const step = (exe, args) => ({ exe, args });
const launcherArgs = (...a) => ["-X", "utf8", LAUNCHER, ...a];
// start (up, after a down of the running engine when restart) and stop through the launcher: the command lines
function startSteps(restart, m, r) {
  const up = launcherArgs("up", "--gui", ...(m ? ["--model", m.id] : []), ...(r ? ["--tail-skip", String(r)] : []));
  return restart ? [step(SYNC_PY, launcherArgs("down", "--engine")), step(SYNC_PY, up)] : [step(SYNC_PY, up)];
}
const stopSteps = () => [step(SYNC_PY, launcherArgs("down", "--engine"))];
// PowerShell text of an argument: the launcher's path always quoted, plain words as they are, the rest quoted
const psArg = (a) => (a === LAUNCHER || !/^[A-Za-z0-9_.\-]+$/.test(String(a)) ? psQuote(a) : String(a));
function jobPlan(steps, log, platform, powershell) {
  if (platform === "win32") {
    const add = `*>&1 | ForEach-Object { Add-Content -LiteralPath '${log}' -Encoding UTF8 -Value ('' + $_) }`;
    const body = steps.map((s) => (Array.isArray(s)
      ? `& '${s[0]}' ${s[1] || ""} ${add}; if ($LASTEXITCODE) { exit $LASTEXITCODE }`
      : `& '${s.exe}' ${s.args.map(psArg).join(" ")} ${add}; if ($LASTEXITCODE) { exit $LASTEXITCODE }`)).join("; ");
    // 11/15 app1115: read what programs print as UTF-8 (the launcher prints Japanese; the console's code page would garble it)
    return { via: "powershell", file: powershell, args: ["-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
      `[Console]::OutputEncoding = [Text.Encoding]::UTF8; ${body}; exit 0`] };
  }
  if (steps.some((s) => Array.isArray(s))) throw new Error("この PC では PowerShell の手順は使えません");
  return { via: "direct", steps: steps.map((s) => ({ file: s.exe, args: s.args })) };
}
// job-cmd-end
function runJob(kind, script, extra = "", mode = null, more = {}) {
  const log = path.join(STATE_DIR, `strata-${kind}.log`);
  fs.writeFileSync(log, "");
  const steps = Array.isArray(script) ? script : [[script, extra]];
  const j = { kind, startedAt: Date.now(), log, mode, ...more };
  const env = { ...process.env, PYTHONIOENCODING: "utf-8" };
  let plan;
  try { plan = jobPlan(steps, log, process.platform, POWERSHELL); } catch (e) {
    j.endedAt = Date.now(); j.code = -1; fs.appendFileSync(log, `${e.message}
`); job = j; return;
  }
  job = j;
  const fail = (e) => { j.endedAt = Date.now(); j.code = -1; fs.appendFile(log, `${e.message}
`, () => {}); };
  if (plan.via === "powershell" && steps.every((s) => !Array.isArray(s))) {   // 12/07 (guard 2): the launcher's steps, detached
    j.id = `${j.startedAt}-${process.pid}`;
    j.runner = true;
    saveJob(j);
    const cfg = JSON.stringify({ id: j.id, job: JOB_FILE, log, steps: steps.map((s) => ({ file: s.exe, args: s.args })), flags: 0x08000000 });
    let child;
    try { child = spawn(SYNC_PY, ["-X", "utf8", "-c", JOB_RUNNER, cfg], { stdio: "ignore", detached: true, windowsHide: true, env }); } catch (e) { fail(e); saveJob(j); return; }
    child.on("exit", (code) => {
      if (job === j) syncJob();                // the runner's own end and code first (engine 2's review S3)
      if (!j.endedAt || j.lost) { j.endedAt = Date.now(); j.code = exitCode(code); delete j.lost; }
      saveJob(j);                              // S2: the file agrees even when the runner's last write failed
    });
    child.on("error", (e) => { fail(e); saveJob(j); });
    child.unref();
    return;
  }
  if (plan.via === "powershell") {      // a .ps1 step (STRATA_START / STRATA_STOP without the launcher): as before
    const child = spawn(plan.file, plan.args, { stdio: "ignore", windowsHide: true, env });
    child.on("exit", (code) => { j.endedAt = Date.now(); j.code = code; });
    child.on("error", fail);
    child.unref();
    return;
  }
  // Linux: the programs write to the log themselves (stdout and stderr to the same file). Detached, so a Strata start does not
  // end with this relay.
  let fd;
  try { fd = fs.openSync(log, "a"); } catch (e) { fail(e); return; }
  let i = 0;
  let over = false;
  const finish = (code, err) => {
    if (over) return;
    over = true;
    try { fs.closeSync(fd); } catch { /* closed */ }
    if (err) fail(err); else { j.endedAt = Date.now(); j.code = code; }
  };
  const next = () => {
    if (i >= plan.steps.length) return finish(0);
    const s = plan.steps[i++];
    let child;
    try { child = spawn(s.file, s.args, { stdio: ["ignore", fd, fd], detached: true, env }); } catch (e) { return finish(-1, e); }
    child.on("error", (e) => finish(-1, e));
    child.on("exit", (code) => { if (code) finish(code); else next(); });
    child.unref();
  };
  next();
}

// What could make starting Strata a bad idea right now: Unity running (Strata takes ~23 GiB of RAM at start and
// pushes everything else out to the pagefile, which makes a Unity build crawl), and the Unity work other Claude
// sessions have announced (unity-busy.json, written by the session that receives their messages).
function unityGuard() {
  return new Promise((resolve) => {
    execFile("tasklist", ["/FI", "IMAGENAME eq Unity.exe", "/FO", "CSV", "/NH"], { windowsHide: true, timeout: 8000 }, (err, stdout) => {
      const running = !err && /"Unity\.exe"/i.test(stdout || "");
      let announced = [];
      try { announced = JSON.parse(fs.readFileSync(UNITY_BUSY, "utf8")).sessions || []; } catch { /* none */ }
      resolve({ unityRunning: running, announced });
    });
  });
}

// The start and stop calls change this PC, so the caller must be logged in to dsh: dsh is asked about its own index
// page with the caller's Host and Cookie (200 only for a valid login cookie). They must also be POSTs carrying the
// x-dsh-mobile header, which another site's page cannot send without a preflight this server never answers.
function dshLoggedIn(req) {
  if (req.method !== "POST" || req.headers["x-dsh-mobile"] !== "1") return Promise.resolve(false);
  // 11/14: the gate already refused a missing or foreign Origin; this stays as a second look
  if (crossSiteReason(req)) return Promise.resolve(false);
  return dshCookieOk(req, true);
}

// 11/14: is the caller logged in to dsh? Asked of dsh's index page with the caller's Host and Cookie (200 only for a
// valid login cookie), as start/stop always did. /m/strata is polled every 1-3 s, so a yes is kept for 30 s per
// Host+Cookie (only a hash of them is kept); start/stop (fresh) always ask again.
const loginSeen = new Map(); // sha256(host, cookie) -> until (ms)
function dshCookieOk(req, fresh = false) {
  const cookie = req.headers.cookie || "";
  if (!cookie) return Promise.resolve(false);
  const key = crypto.createHash("sha256").update(`${req.headers.host || ""}\0${cookie}`).digest("hex");
  if (!fresh && (loginSeen.get(key) || 0) > Date.now()) return Promise.resolve(true);
  return new Promise((resolve) => {
    const q = http.request({ ...DSH, method: "GET", path: "/", headers: { host: req.headers.host || "", cookie } }, (r) => {
      r.resume();
      const ok = r.statusCode === 200;
      if (ok) {
        if (loginSeen.size > 200) loginSeen.clear();
        loginSeen.set(key, Date.now() + 30000);
      } else loginSeen.delete(key);
      resolve(ok);
    });
    q.on("error", () => resolve(false));
    q.setTimeout(5000, () => q.destroy());
    q.end();
  });
}

async function strataControl(req, res, action) {
  if (!(await dshLoggedIn(req))) return sendJson(res, { ok: false, error: "dsh にログインしていません" }, 403);
  const busy = job && !job.endedAt;
  if (action === "guard") return sendJson(res, { ok: true, ...(await unityGuard()) });
  if (busy) return sendJson(res, { ok: false, error: job.kind === "start" ? "起動の途中です" : "終了の途中です" });
  if (action === "start") {
    if (removeBusy) return sendJson(res, { ok: false, error: "削除の途中です" });   // 12/19 (P2c)
    { const mw = moveWhy("start"); if (mw) return sendJson(res, { ok: false, kind: mw, error: MOVE_TEXT[mw] }); }   // 12/19 (P3c; lock table row 1 and section 5)
    // 11/15: ?model=<id in models.json>&r=4..7 (tail skip of this start; none = the model's own setting) and restart=1
    // (when Strata runs: stop it, then start the chosen one, in one job). The 11/9 ?preset=syncm|syncs still works.
    const q = new URL(req.url, "http://x").searchParams;
    const cat = readCatalog();
    const legacy = q.get("preset") === "syncs" ? "syncs" : "syncm";
    let m = null;
    if (q.get("model")) {
      m = modelById(cat, q.get("model"));
      if (!m) return sendJson(res, { ok: false, error: "一覧にないモデルです" });
    } else {
      m = (cat.models || []).find((x) => x.preset === legacy) || null;
    }
    if (pendingError(m)) return sendJson(res, { ok: false, error: pendingError(m) });   // 12/04 engine 3 (Melc, item 2)
    let r = null;
    if (q.get("r") != null && q.get("r") !== "") {
      r = Number(q.get("r"));
      // 11/15 本人: 選べるのは R4・R7・R10（R10＝省かない．エンジンへは 0）．R5・R6 は前の画面のために受ける
      if (![4, 5, 6, 7, 10].includes(r)) return sendJson(res, { ok: false, error: "tail skip は 4・7・10 です" });
    }
    const restart = q.get("restart") === "1";
    await pollStrata();
    if (snapshot.online && !restart) return sendJson(res, { ok: false, error: "Strata はもう動いています" });
    if (LAUNCHER) {
      // 11/15 app1115: the launcher decides the rest (settings.json, then this model and quality/speed; auto = it looks at the PC)
      if (m) {
        const d = dlStatus(m.id);
        if (d && DL_ACTIVE.has(d.state)) return sendJson(res, { ok: false, error: `${m.name} はダウンロードか検査の途中です` });
        if (!localState(m).complete) return sendJson(res, { ok: false, error: `${m.name} は手元にありません（先にダウンロード）` });
      }
      // 12/04 engine 3 (Melc, item 1): the parts of the model started (no model named: the Sync parts, as before)
      const miss = partsMissing(cat, m);
      if (miss.length) return sendJson(res, { ok: false, error: `起動に要る共通の部品がありません: ${miss.join(", ")}` });
      const mode = m ? m.preset || m.id : legacy;
      runJob("start", startSteps(snapshot.online, m, r), "", mode, { model: m ? m.id : null, r, restart: snapshot.online });
      return sendJson(res, { ok: true, mode, model: m ? m.id : null, r, restart: snapshot.online, via: "launcher" });
    }
    let cfg = STRATA_CONFIGS[legacy];
    if (m) {
      const d = dlStatus(m.id);
      if (d && DL_ACTIVE.has(d.state)) return sendJson(res, { ok: false, error: `${m.name} はダウンロードか検査の途中です` });
      const loc = localState(m);
      if (!loc.complete) return sendJson(res, { ok: false, error: `${m.name} は手元にありません（先にダウンロード）` });
      const miss = sharedMissing(m);
      if (miss.length) return sendJson(res, { ok: false, error: `起動に要るファイルがありません: ${miss.join(", ")}` });
      // an environment override of the 11/9 settings still wins for those two
      const envCfg = m.preset === "syncm" ? process.env.STRATA_CONFIG_SYNCM : m.preset === "syncs" ? process.env.STRATA_CONFIG_SYNCS : null;
      try { cfg = configFor(m, r, envCfg || m.start_config); } catch (e) { return sendJson(res, { ok: false, error: `起動の設定を作れませんでした: ${e.message}` }); }
      saveChoice({ model: m.id, r });
    }
    const start = [STRATA_START, `-Config ${psQuote(cfg)} -TargetOthersGiB ${STRATA_OTHERS_GIB}`];
    const steps = snapshot.online ? [[STRATA_STOP, ""], start] : [start];
    const mode = m ? m.preset || m.id : legacy;
    runJob("start", steps, "", mode, { model: m ? m.id : null, r, restart: snapshot.online });
    return sendJson(res, { ok: true, mode, model: m ? m.id : null, r, restart: snapshot.online });
  }
  if (LAUNCHER) runJob("stop", stopSteps());
  else runJob("stop", STRATA_STOP);
  return sendJson(res, { ok: true });
}

// --- 11/15 app1115: the start settings (/m/settings) and "stop everything" (/m/shutdown), through the launcher ---
function launcher(args, timeout = 20000) {
  return new Promise((resolve) => execFile(SYNC_PY, ["-X", "utf8", LAUNCHER, ...args], { windowsHide: true, timeout, encoding: "utf8" },
    (err, out, errOut) => resolve({ code: err ? (err.code ?? 1) : 0, out: String(out || ""), err: String(errOut || "") })));
}

function readBody(req, max = 16384) {
  return new Promise((resolve) => {
    let n = 0;
    const parts = [];
    req.on("data", (c) => { n += c.length; if (n <= max) parts.push(c); });
    req.on("end", () => resolve(n > max ? null : Buffer.concat(parts).toString("utf8")));
    req.on("error", () => resolve(null));
  });
}

async function settingsRoute(req, res) {
  if (!LAUNCHER) return sendJson(res, { ok: false, error: "この中継は起動の道具から起こされていません（設定は sync settings で）" }, 404);
  if (req.method === "GET") {
    if (!(await dshCookieOk(req))) { logAccess(req, res); return sendJson(res, { ok: false, auth: false }, 401); }
  } else if (!(await dshLoggedIn(req))) return sendJson(res, { ok: false, error: "dsh にログインしていません" }, 403);
  logAccess(req, res);
  if (req.method === "POST") {
    let body = null;
    try { body = JSON.parse((await readBody(req)) || "null"); } catch { body = null; }
    if (!body || typeof body !== "object" || Array.isArray(body)) return sendJson(res, { ok: false, error: "{名前: 値} の形で送ってください" }, 400);
    // 11/27 engine 3 (0.2.0, m1127-use-lanapi): opening the API to the LAN is changed from the PC's screen only (as the phone connection)
    if (Object.hasOwn(body, "lan_api") && !isPcRequest(req)) return sendJson(res, { ok: false, kind: "pc_only", error: "この設定は PC からのみ操作できます。" }, 403);   // 11/27 本人の OK（確認箱 gui-extra-texts-1127．s0616 と同じ文）
    for (const [k, v] of Object.entries(body)) {
      if (!/^[a-z_]{2,32}$/.test(k) || (typeof v !== "string" && typeof v !== "number")) return sendJson(res, { ok: false, error: `${k} の値が読めません` }, 400);
      const val = k === "gpu_device" && String(v).trim() === "" ? "auto" : String(v);
      const r = await launcher(["settings", "set", k, val, "--json"]);
      if (r.code !== 0) return sendJson(res, { ok: false, error: (r.err || r.out).trim() || `${k} を変えられませんでした` });
    }
  }
  const r = await launcher(["settings", "get", "--json"]);
  let out;
  try { out = JSON.parse(r.out); } catch { return sendJson(res, { ok: false, error: (r.err || "設定を読めませんでした").trim() }); }
  if (!Array.isArray(out.gpu_choices)) {
    const ed = await launcherEnv().catch(() => null);
    if (ed && Array.isArray(ed.gpu_choices)) out.gpu_choices = ed.gpu_choices;
  }
  return sendJson(res, { ok: true, ...out });
}

// 11/27 (0.2.0, m1127-gui-delete): POST /m/chat/purge?id=<chat> - the screen archives the chat first (stopActivity), then calls this.
// The same login check as the settings (a POST with x-dsh-mobile and dsh's login cookie).
let purging = false;
async function chatPurgeRoute(req, res, url) {
  const home = process.env.SYNC_DSH_HOME || "";
  if (!Purge || !home) return sendJson(res, { ok: false, error: "この中継は会話を消せません（起動の道具から起こされていません）" }, 404);
  if (!(await dshLoggedIn(req))) return sendJson(res, { ok: false, error: "dsh にログインしていません" }, 403);
  logAccess(req, res);
  // 12/19 (P3c; row 14 and section 5): the chat's cache is in the folder that is being moved - and after a move this relay still holds the old folder
  { const mw = moveWhy("purge"); if (mw) return sendJson(res, { ok: false, kind: mw, error: MOVE_TEXT[mw] }, 409); }
  if (purging) return sendJson(res, { ok: false, error: "ほかの会話を消している途中です" }, 409);
  purging = true;
  try {
    const r = await Purge.purgeChat({ home, proxyUrl: process.env.SYNC_PROXY_URL || "", sessionsDir: process.env.SYNC_SESSIONS_DIR || "",
      id: url.searchParams.get("id") || "" });
    console.log(`dsh mobile: chat purge ${r.ok ? "ok" : r.code}: ${JSON.stringify({ ...r, error: undefined, ids: r.ids ? r.ids.length : undefined })}`);
    if (r.ok && r.ids) { try { Purge.rememberPurged(STATE_DIR, r.ids); } catch (e) { console.log(`dsh mobile: purged-chats.json not written: ${e.message}`); } }
    return sendJson(res, r, r.ok ? 200 : r.code === "not-archived" ? 409 : 400);
  } catch (e) {
    console.log(`dsh mobile: chat purge failed: ${e.message}`);
    return sendJson(res, { ok: false, error: e.message }, 500);
  } finally {
    purging = false;
  }
}

// 12/07 engine 3 (0.2.0, m1207-dsh-guard): GET /m/chat/dsh-health - why the session list cannot be read, for the page to show
// instead of "No sessions yet".  dsh's own start error lines (only the kinds dsh-home-check.mjs knows; paths and ids, no chat
// text) and what the launcher's check moved before dsh started (SYNC_HOME\run\dsh-guard.json).  A GET with dsh's login cookie,
// like /m/chat/purged.
const Guard = await import("./dsh-home-check.mjs").catch((e) => { if (e.code !== "ERR_MODULE_NOT_FOUND") console.log(`dsh mobile: dsh-home-check.mjs を読めません（${e.message}）`); return null; });
async function dshHealthRoute(req, res) {
  if (!(await dshCookieOk(req))) { logAccess(req, res); return sendJson(res, { ok: false, auth: false }, 401); }
  const home = process.env.SYNC_HOME || "";
  if (!home) return sendJson(res, { ok: false, error: "この中継は起動の道具から起こされていません" }, 404);
  let guard = null;
  try {
    const g = JSON.parse(fs.readFileSync(path.join(home, "run", "dsh-guard.json"), "utf8"));
    guard = { at: g.at || null, moved: (g.moved || []).length, quarantine: g.quarantine || null, held: g.held || 0, errors: (g.errors || []).length };
  } catch { /* the launcher has not checked yet */ }
  const errors = Guard ? Guard.dshStartErrors(path.join(home, "logs", "dsh.log"), 2) : [];
  return sendJson(res, { ok: true, guard, errors });
}

async function shutdownRoute(req, res, url) {
  if (!LAUNCHER) return sendJson(res, { ok: false, error: "この中継は起動の道具から起こされていません" }, 404);
  if (!(await dshLoggedIn(req))) return sendJson(res, { ok: false, error: "dsh にログインしていません" }, 403);
  logAccess(req, res);
  const what = url.searchParams.get("what") === "all" ? "all" : "engine";
  if (what === "engine") {
    if (job && !job.endedAt) return sendJson(res, { ok: false, error: "起動か終了の途中です" });
    runJob("stop", stopSteps());
    return sendJson(res, { ok: true, what });
  }
  // everything, this relay included: answer first, then start the launcher on its own (it outlives this process)
  sendJson(res, { ok: true, what });
  setTimeout(() => {
    const c = spawn(SYNC_PY, ["-X", "utf8", LAUNCHER, "down", "--all"], { stdio: "ignore", windowsHide: true, detached: true });
    c.unref();
  }, 300);
}

// --- models (11/15): the list, what is on this PC, downloads and checks ---
// models/models.json lists each model: its files on Hugging Face (name and size), where it goes on this PC (local_dir) and
// the start settings that use it (start_config). Paths stay here; the page gets names, sizes and states only.
// A download (or a check of files already here) runs models/model_dl.py in its own Python process, which writes its
// progress to models/state/dl-<id>.json; this server reads that file. Stopping one: a stop file the process looks at
// between chunks, and after 8 s, if it is still there, the process this server started (by its own handle, no other).
const GIB = 1024 ** 3;
const DL_ACTIVE = new Set(["starting", "downloading", "verifying"]);
const downloads = new Map(); // id -> {child, stopFile, stopAsked, verifyOnly}
// 11/17 W1 (D): downloading a model also downloads the shared parts it needs first. true = the parts marked "optional" in
// models.json too (本人の決定 11/17); false = only the parts that are not optional. This is the one line that switches it.
const AUTO_DOWNLOAD_OPTIONAL = true;
// 11/17 W1 (E): the waiting list of downloads (ids, the one running first), kept so that it goes on after the app is closed and
// opened again. Another download may be added while one runs; they run one after another.
const QUEUE_FILE = path.join(MODELS_STATE, "queue.json");
const DISK_MARGIN = 2 * 1024 ** 3;   // kept free beyond what the list still has to fetch
fs.mkdirSync(MODELS_STATE, { recursive: true });

const psQuote = (s) => `'${String(s).replace(/'/g, "''")}'`;

let catalogErrorSaid = "";   // 11/27 engine 3 (0.2.0): the page says only "モデルの一覧を読み取れませんでした。"; the reason goes to this log, once
function readCatalog() {
  try { catalogErrorSaid = ""; return withEngines(JSON.parse(fs.readFileSync(MODELS_CATALOG, "utf8").replace(/^﻿/, ""))); } catch (e) {   // 12/19 (P1c): + the engine parts
    const why = String(e.message || e);
    if (why !== catalogErrorSaid) { catalogErrorSaid = why; console.error(`[relay] the model list could not be read (${MODELS_CATALOG}): ${why}`); }
    return { models: [], error: why };
  }
}
const modelById = (cat, id) => (cat.models || []).find((m) => m.id === id) || null;
// 11/15 app1115: the shared parts (GGUF, MTP, tokenizer, mmproj) of models.json "shared"; downloaded the same way
const itemById = (cat, id) => [...(cat.models || []), ...(cat.shared || [])].find((m) => m.id === id) || null;
// 12/04 engine 3 (Melc; the manager's decision 17:27 B, item 1): the shared parts are those of the model's own row.  Melc-L's parts
// (melc-*) have the role names of Sync's (--native, --mtp, tokenizer ...), so a model must never be given, counted or sent another
// model's parts (before, every part with a repo came with any model's download, and every part not "optional" was needed to start
// any model).  partsOf: the row's "needs" (every Sync row has them); a shape row without needs: none; m null (a start by the old
// ?preset only, no row found) or a row with neither needs nor shape (a list from before needs): the parts of the rows without a
// shape (the Sync rows: their needs, and for a row without needs the parts no row names) - every part in a list from before needs,
// as before.  The launcher counts the same (sync_home.parts_of; engine 2's review 18:05, 2).
function partsOf(cat, m) {
  // Match the model's GPU engine by explicit engine_shape (v2) or shape (v1), honoring optional engine_kinds constraint.
  const eshape = m ? (m.engine_shape || m.shape || "flash_next") : null;
  const eng = m ? (cat.shared || []).filter((s) => s.engine && s.shape === eshape
    && (!(Array.isArray(m.engine_kinds) && m.engine_kinds.length) || !s.kind || m.engine_kinds.includes(s.kind))) : [];
  const shared = (cat.shared || []).filter((s) => !s.engine);
  if (m && Array.isArray(m.needs)) { const want = new Set(m.needs); return [...shared.filter((s) => want.has(s.id)), ...eng]; }
  if (m && m.shape) return eng;   // a shape row without needs: no part of the list (the launcher's pick_parts; partsMissing refuses its start)
  const named = new Set((cat.models || []).flatMap((x) => (Array.isArray(x.needs) ? x.needs : [])));
  const loose = shared.filter((s) => !named.has(s.id)).map((s) => s.id);
  const ids = new Set((cat.models || []).length ? [] : loose);
  for (const x of cat.models || []) if (!x.shape) for (const id of (Array.isArray(x.needs) ? x.needs : loose)) ids.add(id);
  return [...shared.filter((s) => ids.has(s.id)), ...eng];
}
// the model's parts a start needs that are not here (their names): those not "optional" (the picture part is optional: without it
// the model starts and reads no pictures)
// (a shape row with no needs - a list error - cannot start: the launcher stops it, done 7; "needs" says why here first)
// 12/19 (item-m5n-needs): a shape row whose pack holds all it needs says self_contained: true (Balt) and needs no part
// 0.3.0 (Patch Set 27): Tier 2 pack-local + Tier 4 pack-sibling satisfaction aligns relay UI with sync_home.part_satisfied_for()
function partSatisfied(cat, m, s) {
  if (localState(s).complete) return true;
  if (!s.engine && m && m.local_dir && Array.isArray(s.files) && s.files.length) {
    if (localState({ ...s, local_dir: m.local_dir }).complete) return true;
    const parent = path.dirname(path.resolve(String(m.local_dir)));
    const fams = Array.isArray(cat && cat.families)
      ? cat.families
      : (cat && cat.families && typeof cat.families === "object"
          ? Object.entries(cat.families).map(([id, v]) => ({ id, ...(v && typeof v === "object" ? v : {}) }))
          : []);
    const fam = m.family || s.family || null;
    const famObj = fam ? fams.find((f) => f && f.id === fam) : null;
    const rels = [s.local_dir_rel, famObj && famObj.shared_dir, fam ? `${fam}-shared` : null]
      .filter((r) => typeof r === "string" && r && r !== "." && !path.isAbsolute(r) && !/^[A-Za-z]:/.test(r));
    for (const rel of new Set(rels)) {
      if (localState({ ...s, local_dir: path.join(parent, rel) }).complete) return true;
    }
  }
  return false;
}
const partsMissing = (cat, m) => (m && m.shape && !(Array.isArray(m.needs) && m.needs.length) && m.self_contained !== true ? ["needs"]
  : partsOf(cat, m).filter((s) => !s.optional && !partSatisfied(cat, m, s)).map((s) => s.name));
// 12/04 (item 2): "pending" = listed, not ready (Melc-L and its parts until their files are written in): the page greys it out
// (準備中) and the relay now refuses to download or start it too, whatever a page or a script sends
const pendingError = (m) => (m && m.pending ? `${m.name} は準備中です（まだ使えません）` : null);
function freeBytes(dir) {
  let d = path.resolve(String(dir || "."));
  for (let i = 0; i < 12; i++) {
    try { const st = fs.statfsSync(d); return Number(st.bavail) * Number(st.bsize); } catch { /* not there yet */ }
    const up = path.dirname(d);
    if (up === d) break;
    d = up;
  }
  return null;
}
function sharedState(cat) {
  return (cat.shared || []).map((x) => ({
    id: x.id, name: x.name, optional: !!x.optional, local: localState(x), download: dlView(x.id),
    downloadable: !!(x.engine || (x.hf && x.hf.repo)), engine: !!x.engine, free_bytes: freeBytes(x.local_dir),   // 12/19 (P1c): engine parts
  }));
}
const readJson = (p) => { try { return JSON.parse(fs.readFileSync(p, "utf8").replace(/^﻿/, "")); } catch { return null; } };
const sameDir = (a, b) => path.resolve(String(a || "")).toLowerCase() === path.resolve(String(b || "")).toLowerCase();

// What is on disk: the files whose size is as listed, and the bytes of a download that was cut off (huggingface_hub's
// .incomplete files, from which a resumed download goes on). "verified": the last check (model_dl.py) passed and no
// file changed since (size and modification time as recorded then).
function localState(m) {
  if (m.engine) return engineLocal(m);   // 12/19 (P1c): an engine part has no files of its own here
  let have = 0;
  let whole = 0;
  let total = 0;
  let partial = 0;
  let junk = 0;
  const files = m.files || [];
  for (const f of files) {
    const want = Number(f.bytes) || 0;
    let doneFile = false;
    try {
      const sz = fs.statSync(path.join(m.local_dir, f.path)).size;
      if (want > 0 ? sz === want : (!!m.optional && sz > 0)) {
        have += sz;
        whole++;
        total += want > 0 ? want : sz;
        doneFile = true;
      } else {
        total += want;
        if (sz > 0) junk += sz;   // 0.3.1 P1-3: count truncated/wrong-size file so it remains deletable in UI
      }
    } catch {
      total += want;
    }
    if (!doneFile) partial += partialBytes(m, f);
    try {
      const tmpSz = fs.statSync(path.join(m.local_dir, `${f.path}.tmp`)).size;
      if (tmpSz > 0) junk += tmpSz;
    } catch { /* no .tmp */ }
    if (doneFile && isSplitFile(f)) {
      for (const p of splitPartsOf(m, f) || []) {
        try {
          const pSz = fs.statSync(path.join(m.local_dir, p.path)).size;
          if (pSz > 0) junk += pSz;
        } catch { /* absent */ }
      }
    }
  }
  return { complete: files.length > 0 && whole === files.length, have_bytes: have, partial_bytes: partial, junk_bytes: junk, total_bytes: total, verified: verifiedOk(m) };
}

function verifiedOk(m) {
  const v = readJson(path.join(MODELS_STATE, `verified-${m.id}.json`));
  if (!v || !v.ok || !sameDir(v.local_dir, m.local_dir)) return false;
  for (const f of m.files || []) {
    const rec = v.files && v.files[f.path];
    if (!rec) return false;
    try {
      const st = fs.statSync(path.join(m.local_dir, f.path), { bigint: true });
      if (Number(st.size) !== rec.bytes || String(st.mtimeNs) !== String(rec.mtime_ns)) return false;
    } catch { return false; }
  }
  return true;
}

// The files the start settings need beside the model's own (the shared GGUF, the draft layers, the tokenizer, the engine).
// Only their names go to the page.
function sharedMissing(m) {
  const c = readJson(m.start_config);
  if (!c) return [path.basename(String(m.start_config || "start_config"))];
  const need = [];
  const a = c.args || [];
  for (const k of ["--native", "--ple-gguf", "--mtp"]) { const i = a.indexOf(k); if (i >= 0 && a[i + 1]) need.push(a[i + 1]); }
  if (c.exe) need.push(c.exe);
  if (c.tokenizer) need.push(c.tokenizer);
  return [...new Set(need)].filter((p) => !fs.existsSync(p)).map((p) => path.basename(p));
}

// The settings file for a start: the model's own when the tail skip asked is its own (or none is asked), otherwise a
// copy with STRATA_ROUTE_TAIL_SKIP changed, kept in models/state/cfg/ (made again on every start, from the model's own).
function configFor(m, r, base) {
  const c = readJson(base);
  if (!c) throw new Error(`${path.basename(base)} を読めません`);
  const a = c.args || [];
  const i = a.indexOf("--pack");
  if (i >= 0 && !sameDir(a[i + 1], m.local_dir)) throw new Error(`${path.basename(base)} の --pack が一覧の置き場と違います`);
  const own = Number((c.env || {}).STRATA_ROUTE_TAIL_SKIP ?? 0);
  const want = r === 10 ? 0 : r; // 11/15: R10 は「省かない」＝エンジンの 0（エンジンは 0〜9 に切るので 10 は送らない）
  if (r == null || want === own) return base;
  const dir = path.join(MODELS_STATE, "cfg");
  fs.mkdirSync(dir, { recursive: true });
  const out = path.join(dir, `${m.id}-r${r}.json`);
  const note = `${c.note ? `${c.note} | ` : ""}11/15 会話の画面の Strata の欄が ${path.basename(base)} から作った写し（tail skip ${own} → ${want}${r === 10 ? "（R10＝省かない）" : ""} だけ変えた）`;
  fs.writeFileSync(out, JSON.stringify({ ...c, env: { ...(c.env || {}), STRATA_ROUTE_TAIL_SKIP: String(want) }, note }, null, 1));
  return out;
}

// --- 11/15: the PC's spec and the tail skip recommended for it (GET /m/spec). A phone asking gets the PC's numbers. ---
// There is no estimate of the decode speed from the parts yet, so the fallback rule decides: R7 when VRAM is 16 GB or more, or
// RAM 48 GB or more with VRAM 12 GB or more; R4 otherwise (a PC like 本人's: RTX 3080 12 GB, RAM 32 GB, 8 cores 16 threads).
// DSH_SPEC_OVERRIDE (JSON, only for trying the page) replaces the measured numbers.
let specCache = null;
const APP_ROOT = process.env.DSH_APP_ROOT || path.resolve(HERE, "..");
function nvidiaSmi() {
  return new Promise((resolve) => execFile("nvidia-smi", ["--query-gpu=name,memory.total", "--format=csv,noheader,nounits"], { windowsHide: true, timeout: 8000 },
    (err, out) => {
      if (err) return resolve(null);
      const rows = String(out).trim().split(/\r?\n/).map((l) => l.split(",").map((x) => x.trim())).filter((r) => r.length >= 2);
      if (!rows.length) return resolve(null);
      const best = rows.sort((a, b) => Number(b[1]) - Number(a[1]))[0];
      resolve({ gpu: best[0], vram_gib: Math.round((Number(best[1]) / 1024) * 10) / 10 });
    }));
}
// pack copy (11/22, 0.1.5 candidate, features p-multi-gpu-ui): on a PC where the launcher starts the engine on a Radeon while an old
// NVIDIA drives the display (RX 9060 XT + GTX 970), the spec is that Radeon's, as the launcher sees it (sync.py engine-gpu).  Null on
// every other PC, and then launcher env (sync.py env --json: covers Intel Arc/Xe, AMD, NVIDIA without nvidia-smi, and Vulkan backend)
// and nvidia-smi fallback.
let engineAmdP = null;
function engineAmd() {
  if (!LAUNCHER) return Promise.resolve(null);
  if (!engineAmdP) {
    engineAmdP = launcher(["engine-gpu"]).then((r) => {
      try {
        const a = JSON.parse(r.out.trim().split("\n").pop()).amd;
        return a && a.name ? { gpu: a.name, vram_gib: Math.round(Number(a.vram_gib || 0) * 10) / 10 } : null;
      } catch { engineAmdP = null; return null; }
    });
  }
  return engineAmdP;
}
let envCache = { at: 0, data: null, pending: null };
function launcherEnv(force = false) {
  if (!LAUNCHER) return Promise.resolve(null);
  if (!force && envCache.data && Date.now() - envCache.at < 10 * 60000) return Promise.resolve(envCache.data);
  if (!envCache.pending) {
    envCache.pending = launcher(["env", "--json"], 20000).then((r) => {
      const d = lastJsonLine(r.out);
      if (d && typeof d === "object" && ("gpu" in d || "blockers" in d || "ok" in d)) {
        envCache.data = d;
        envCache.at = Date.now();
        return d;
      }
      return null;
    }).catch(() => null).finally(() => { envCache.pending = null; });
  }
  return envCache.pending;
}
function gpuFromLauncherEnv(d) {
  const g = d && d.gpu && typeof d.gpu === "object" ? d.gpu : null;
  if (!g) return null;
  const name = typeof g.name === "string" && g.name.trim() ? g.name.trim() : null;
  const hasVram = g.vram_gib != null && Number.isFinite(Number(g.vram_gib));
  const hasDed = g.vram_dedicated_gib != null && Number.isFinite(Number(g.vram_dedicated_gib));
  const integrated = !!g.integrated;
  const sharedMemory = !hasVram && (hasDed || integrated);
  const vramGib = hasVram ? Math.round(Number(g.vram_gib) * 10) / 10 : 0;
  const vramDedGib = hasDed ? Math.round(Number(g.vram_dedicated_gib) * 10) / 10 : null;
  const engine = d.engine || g.engine || null;
  const backend = d.backend || g.backend
    || (engine === "vulkan" ? "vulkan" : engine && String(engine).startsWith("hip") ? "hip" : engine && String(engine).startsWith("cuda") ? "cuda" : null);
  if (!name && !hasVram && !backend) return null;
  return { gpu: name, vendor: g.vendor || null, vram_gib: vramGib, vram_dedicated_gib: vramDedGib, integrated, shared_memory: sharedMemory, engine, backend };
}
function vulkanVisionExeExists() {
  const exe = process.platform === "win32" ? "strata-vision.exe" : "strata-vision";
  const cands = [
    path.join(APP_ROOT, "engine", "bin", exe),
    path.join(APP_ROOT, "engine", "vulkan", exe),
    path.join(APP_ROOT, "engine", "vulkan", "sync", exe),
    path.join(APP_ROOT, "engine", "vulkan", "melc", exe),
    path.join(APP_ROOT, "engine", "vulkan", "balt", exe),
  ];
  return cands.some((p) => { try { return fs.statSync(p).isFile(); } catch { return false; } });
}
function currentSpec() {
  const base = specCache ? { ...specCache } : {
    ram_gib: Math.round((os.totalmem() / GIB) * 10) / 10, vram_gib: 0, gpu: null,
    vendor: null, vram_dedicated_gib: null, integrated: false, shared_memory: false, engine: null, backend: null,
    cpu: ((os.cpus() || [])[0] || {}).model?.trim() || null, threads: (os.cpus() || []).length,
  };
  try { if (process.env.DSH_SPEC_OVERRIDE) Object.assign(base, JSON.parse(process.env.DSH_SPEC_OVERRIDE)); } catch { /* ignore */ }
  return base;
}
function visionInfoOf(sp) {
  const backend = (sp && (sp.backend || (sp.engine === "vulkan" ? "vulkan" : null))) || null;
  if (sp && typeof sp.vision_available === "boolean") {
    return {
      backend,
      vision_available: sp.vision_available,
      vision_unavailable_reason: sp.vision_available ? null : (sp.vision_unavailable_reason || (backend === "vulkan" ? "vulkan_no_vision" : "no_vision")),
    };
  }
  if (backend === "vulkan") {
    const ok = vulkanVisionExeExists();
    return { backend, vision_available: ok, vision_unavailable_reason: ok ? null : "vulkan_no_vision" };
  }
  return { backend, vision_available: true, vision_unavailable_reason: null };
}
let specInitP = null;
async function specView() {
  if (!process.env.DSH_SPEC_OVERRIDE && (!specCache || Date.now() - specCache.at > 10 * 60000)) {
    const amd = await engineAmd();
    const rawEnv = await launcherEnv();
    const envGpu = gpuFromLauncherEnv(rawEnv);
    let g;
    if (amd) {
      g = {
        gpu: amd.gpu, vram_gib: (envGpu && envGpu.shared_memory) ? 0 : amd.vram_gib,
        vendor: (envGpu && envGpu.vendor) || "amd",
        vram_dedicated_gib: envGpu ? envGpu.vram_dedicated_gib : null,
        integrated: !!(envGpu && envGpu.integrated),
        shared_memory: !!(envGpu && envGpu.shared_memory),
        engine: (envGpu && envGpu.engine) || null,
        backend: (envGpu && envGpu.backend) || "hip",
      };
    } else if (envGpu) {
      g = envGpu;
    } else {
      const nv = await nvidiaSmi();
      g = nv
        ? { gpu: nv.gpu, vram_gib: nv.vram_gib, vendor: "nvidia", vram_dedicated_gib: null, integrated: false, shared_memory: false, engine: null, backend: "cuda" }
        : { gpu: null, vram_gib: 0, vendor: null, vram_dedicated_gib: null, integrated: false, shared_memory: false, engine: null, backend: null };
    }
    const cpus = os.cpus() || [];
    specCache = {
      at: Date.now(), ram_gib: Math.round((os.totalmem() / GIB) * 10) / 10,
      vram_gib: g.vram_gib, gpu: g.gpu, vendor: g.vendor, vram_dedicated_gib: g.vram_dedicated_gib,
      integrated: !!g.integrated, shared_memory: !!g.shared_memory, engine: g.engine, backend: g.backend,
      ...(rawEnv && Array.isArray(rawEnv.gpu_choices) ? { gpu_choices: rawEnv.gpu_choices } : {}),
      cpu: cpus[0] ? cpus[0].model.trim() : null, threads: cpus.length,
    };
  }
  const sp = currentSpec();
  const vis = visionInfoOf(sp);
  const extra = {
    ...(sp.vendor ? { vendor: sp.vendor } : {}),
    ...(sp.integrated ? { integrated: true } : {}),
    ...(sp.shared_memory ? { shared_memory: true } : {}),
    ...(sp.vram_dedicated_gib != null ? { vram_dedicated_gib: sp.vram_dedicated_gib } : {}),
    ...(Array.isArray(sp.gpu_choices) ? { gpu_choices: sp.gpu_choices } : {}),
    ...vis,
  };
  const rSync = syncR(sp);   // 12/19 engine 3 (the owner's decision, via the manager 09:07): Sync and Balt, three steps (R4 / R7 / R10)
  const rMelc = melcR(sp);   // 12/08 engine 3: the recommended R of a model with a shape (Melc); Sync's recommended_r as before
  if (isLowVram(sp.vram_gib)) {   // 12/27 engine 3 (0.3.0): a low-VRAM card.  The same as the launcher's sync_home.spec
    return { ok: true, low_vram: true, ...(sp.vram_gib < NOSEAT_VRAM_GIB ? { tail_skip_off: true } : {}), ram_gib: sp.ram_gib, vram_gib: sp.vram_gib,
      gpu: sp.gpu, cpu: sp.cpu, threads: sp.threads, ...extra, recommended_r: 10, recommended_r_melc: 10, basis: "low_vram",
      reason: { vram_gib: sp.vram_gib, ram_gib: sp.ram_gib, r: 10, r_melc: 10 } };
  }
  return { ok: true, ram_gib: sp.ram_gib, vram_gib: sp.vram_gib, gpu: sp.gpu, cpu: sp.cpu, threads: sp.threads, ...extra, recommended_r: rSync,
    recommended_r_melc: rMelc, basis: "fallback", reason: { vram_gib: sp.vram_gib, ram_gib: sp.ram_gib, r: rSync, r_melc: rMelc } };
}
// 12/19 engine 3 (the owner's decision of 12/19, via the manager 09:07): the recommended R of Sync and Balt.  RAM under the 32 GB tier or
// VRAM under 12 GB -> R4; the 32 GB tier and VRAM 12 GB or more -> R7; RAM at SYNC_R10_RAM_GIB_MIN or above too -> R10.  Counted as
// melcR below: RAM by its tier (ramTierMin(32) = 25 GiB), VRAM with 0.5 GiB to spare.  The same rule as the
// launcher's sync_home.sync_r.  (Before: R7 for VRAM 16 GB+ or the 48 GB tier with VRAM 12 GB+, else R4.)
// where R10 starts (GiB of RAM seen): one constant, the same number as the launcher's SYNC_R10_RAM_GIB (40: the owner, 12/19 09:22)
// d: null turns the R10 step off (R7 from the 32 GB tier up), as the launcher's None
// e (the owner, 12/19 09:45): off (null) for now; 40 when R10's long-conversation slowdown is fixed or cleared - with the launcher's 40.0
const SYNC_R10_RAM_GIB_MIN = null;
// 12/27 engine 3 (0.3.0): the low-VRAM kind, the same two lines as the launcher's wintune.py (test_lowvram.py checks they agree).
// OLD_MIN: what every model needed before (VRAM_ENGINE_GIB 6.1 + the 256 MiB reserve + 461 slots of 1.54 MiB, about 7.04).  A card at or
// above it is answered exactly as before.  NOSEAT: under it (4 GB cards) no expert is kept in VRAM, so the tail skip stays off
const OLD_MIN_VRAM_GIB = 6.1 + 256 / 1024 + (461 * 1.54) / 1024;
const NOSEAT_VRAM_GIB = 5.5;
const isLowVram = (v) => Number(v) > 0 && Number(v) < OLD_MIN_VRAM_GIB;
function syncR(sp) {
  if (!(sp.ram_gib >= ramTierMin(32)) || !(sp.vram_gib + 0.5 >= 12)) return 4;
  return SYNC_R10_RAM_GIB_MIN != null && sp.ram_gib >= SYNC_R10_RAM_GIB_MIN ? 10 : 7;
}
// 12/08 engine 3 (the person's rule of 12/06 07:41, via the manager): Melc's recommended R from the PC.  RAM 32 GB or more and VRAM
// 12 GB or more -> R10; RAM 32 GB or more and VRAM 8-12 GB -> R7; RAM under 32 GB or VRAM under 8 GB -> R4.  Counted as recommended_r:
// RAM by its tier (ramTierMin(32) = 25 GiB), VRAM with 0.5 GiB to spare.  The same rule as the launcher's sync_home.melc_r.
function melcR(sp) {
  if (!(sp.ram_gib >= ramTierMin(32)) || !(sp.vram_gib + 0.5 >= 8)) return 4;
  return sp.vram_gib + 0.5 >= 12 ? 10 : 7;
}

const choiceFile = () => path.join(MODELS_STATE, "choice.json");
function saveChoice(c) { try { fs.writeFileSync(choiceFile(), JSON.stringify({ ...c, at: Date.now() })); } catch { /* not kept */ } }

// The download's state as model_dl.py last wrote it. One that says it is still working but has not written for 20 s and is
// not a process of this server is shown as cut off (it can be resumed).
function dlStatus(id) {
  const s = readJson(path.join(MODELS_STATE, `dl-${id}.json`));
  if (!s) return null;
  const d = downloads.get(id);
  const alive = !!(d && d.child.exitCode == null && !d.child.killed);
  if (DL_ACTIVE.has(s.state) && !alive && Date.now() / 1000 - (s.updated_at || 0) > 20) return { ...s, state: "interrupted" };
  return s;
}
// 12/19 (P1c-b, engine 2's low 2): + a download whose child runs here (an engine install whose part is not in the list yet)
const activeDownload = (cat) => [...new Set([...(cat.models || []), ...(cat.shared || [])].map((m) => m.id).concat([...downloads.keys()]))]
  .find((id) => { const s = dlStatus(id); return s && DL_ACTIVE.has(s.state); }) || null;

let pythonExe = process.env.DSH_MODELS_PYTHON || null;
function findPython(cat) {
  if (cat.python) return Promise.resolve(cat.python);
  if (pythonExe) return Promise.resolve(pythonExe);
  // python.exe itself, not py.exe: stopping py.exe would leave its python child running
  return new Promise((resolve, reject) => execFile("py", ["-3", "-c", "import sys; print(sys.executable)"], { windowsHide: true, timeout: 15000 },
    (err, out) => { if (err || !String(out).trim()) reject(new Error("Python（py -3）が見つかりません")); else resolve(pythonExe = String(out).trim()); }));
}

// --- 12/19 engine 3 (0.3.0 P1c; the owner 12/19 10:33, 10:52): a model's GPU engine comes with the model ---
// The first zip holds no GPU engine; `sync engines install <part>` (launcher\sync_engines.py) downloads one, checks it against the installed
// release's list and has the installer put it in.  Here the engine of this PC's GPU kind is one more shared part of each model's row
// (engine: true; its shape says whose: flash_next = the rows without a shape).  It is not in the model list file: readCatalog adds it from
// `sync engines list --json`.  That is asked only on an event - this relay's start, the model screen being opened (noteModelsAsked) and the
// end of an engine install - never by the clock: the launcher's GPU check starts nvidia-smi, which must not happen while a chat is being
// answered (engine 2's low 1).  Without the launcher there are no engine parts and everything is as before.  Until the first answer has
// come (enginesAnswered) the waiting list keeps its engine ids and starts nothing (low 2).
let engCache = { at: 0, busy: false, data: null, answered: false };
const enginesAnswered = () => !LAUNCHER || engCache.answered;
const ENGINE_ID = /^engine-[A-Za-z0-9._-]{1,60}$/;
function refreshEngines() {
  if (!LAUNCHER || engCache.busy) return;
  engCache.busy = true;
  launcher(["engines", "list", "--json"], 60000).then((r) => {
    let j = null;
    try { j = JSON.parse(String(r.out || "").trim().split("\n").reverse().find((x) => x.startsWith("{")) || "null"); } catch { j = null; }
    engCache = { at: Date.now(), busy: false, data: j && j.ok && Array.isArray(j.engines) ? j : engCache.data, answered: true };
    setTimeout(() => queueTick().catch(() => {}), 0);   // the list may hold an engine that waited for this answer
  }, () => { engCache = { at: Date.now(), busy: false, data: engCache.data, answered: true }; setTimeout(() => queueTick().catch(() => {}), 0); });
}
// GET /m/models comes every 1-4 s while the Strata sheet is open (and once when the page starts): after a gap it was opened again
let modelsAskedAt = Date.now();   // 12/19 (P2c): the relay's start asks once (below): the first model-screen request right after it does not ask again
function noteModelsAsked() {
  const now = Date.now();
  if (now - modelsAskedAt > 20000) refreshEngines();
  modelsAskedAt = now;
}
const engineBusy = new Map();   // id -> how often its install found another installer at work (small 2)
function engineItems() {
  if (!LAUNCHER) return [];
  const d = engCache.data;
  if (!d) return [];
  const root = path.resolve(path.dirname(String(LAUNCHER)), "..", "..");   // the install folder (the engines' drive, for the free-space check)
  return d.engines.filter((e) => e && e.this_pc && typeof e.id === "string" && ENGINE_ID.test(e.id)).map((e) => ({
    id: e.id, name: `エンジン（${e.id}）`, engine: true, kind: e.kind || null, shape: e.shape || "flash_next", installed: !!e.installed,
    bytes: Math.max(0, Number(e.download_bytes) || 0), local_dir: root,
    // 12/19 (P3b-c; engine 2's low 2 of 14:17): the zip goes to the install folder's drive; when the engines live on another drive the unpacked
    // part goes there (`engines list --json` says where in "place")
    installed_bytes: Math.max(0, Number(e.installed_bytes) || 0), engines_dir: d.place && d.place.same_drive === false && d.place.dir ? String(d.place.dir) : null }));
}
function withEngines(cat) {
  const eng = engineItems();
  return eng.length && cat && !cat.error ? { ...cat, shared: [...(cat.shared || []), ...eng] } : cat;
}
// what is here of an engine part: all of it when installed; while it downloads, the bytes its status file says
function engineLocal(m) {
  const s = dlStatus(m.id);
  const part = !m.installed && s && DL_ACTIVE.has(s.state) && typeof s.done_bytes === "number" ? Math.min(m.bytes, Math.max(0, s.done_bytes)) : 0;
  return { complete: !!m.installed, have_bytes: m.installed ? m.bytes : 0, partial_bytes: part, total_bytes: m.bytes, verified: !!m.installed };
}
// POST /m/models/download for an engine part (and the waiting list's turn): the launcher installs it.  The status file, the stop file and the
// end are those of a download (sync_engines.py writes model_dl.py's states), so the progress and "Cancel" of the page work unchanged
async function startEngineInstall(cat, m, verifyOnly) {
  const id = m.id;
  if (verifyOnly) return { ok: false, error: `${m.name} は検査の対象ではありません` };
  if (m.installed) return { ok: false, error: `${m.name} はもう入っています` };
  const busy = activeDownload(cat);
  if (busy) return { ok: false, error: busy === id ? "もう進んでいます" : `${itemById(cat, busy).name} のダウンロードか検査の途中です（1 つずつ）` };
  const status = path.join(MODELS_STATE, `dl-${id}.json`);
  const stopFile = path.join(MODELS_STATE, `dl-${id}.stop`);
  fs.rmSync(stopFile, { force: true });
  fs.writeFileSync(status, JSON.stringify({ id, state: "starting", mode: "download", updated_at: Date.now() / 1000, started_at: Date.now() / 1000 }));
  const out = fs.openSync(path.join(MODELS_STATE, `dl-${id}.out`), "w");
  const child = spawn(SYNC_PY, ["-X", "utf8", LAUNCHER, "engines", "install", id, "--json", "--status", status, "--stop-file", stopFile],
    { stdio: ["ignore", out, out], windowsHide: true, env: { ...process.env, PYTHONIOENCODING: "utf-8" } });
  fs.closeSync(out);
  const d = { child, stopFile, stopAsked: false, verifyOnly: false, engine: true };
  downloads.set(id, d);
  child.on("error", (e) => { fs.writeFileSync(status, JSON.stringify({ id, state: "failed", error: e.message, updated_at: Date.now() / 1000 })); });
  child.on("exit", (code) => {
    const s = readJson(status) || { id };
    if (DL_ACTIVE.has(s.state)) {  // ended without saying so (stopped by force, or it broke)
      fs.writeFileSync(status, JSON.stringify({ ...s, state: d.stopAsked ? "stopped" : "failed", speed_bps: null, eta_s: null,
        error: d.stopAsked ? null : `エンジンを入れる道具が途中で終わりました（終了コード ${code}）`, updated_at: Date.now() / 1000 }));
    }
    if (downloads.get(id) === d) downloads.delete(id);
    // small 2: another installer was at work (an update, another engine): the part stays on the list and is tried again in 30 s (10 times at most)
    const fin = readJson(status) || {};
    const tries = fin.state === "failed" && fin.error_kind === "busy" && !d.stopAsked ? (engineBusy.get(id) || 0) + 1 : 0;
    if (tries > 0 && tries <= 10) {
      engineBusy.set(id, tries);
      setTimeout(() => queueTick().catch(() => {}), 30000);
      return;
    }
    engineBusy.delete(id);
    queueWrite(queueRead().filter((x) => x !== id));
    // the part is here now: say so at once (the list is asked again in the background)
    if (code === 0 && engCache.data) engCache.data = { ...engCache.data, engines: engCache.data.engines.map((e) => (e && e.id === id ? { ...e, installed: true } : e)) };
    refreshEngines();
    setTimeout(() => queueTick().catch(() => {}), 300);
  });
  return { ok: true };
}
refreshEngines();   // this relay's start: ask once

async function startDownload(id, verifyOnly) {
  const cat = readCatalog();
  const m = itemById(cat, id);
  if (!m) return { ok: false, error: "一覧にないモデルです" };
  if (m.engine) return startEngineInstall(cat, m, verifyOnly);   // 12/19 (P1c): the launcher installs an engine part
  if (!verifyOnly && pendingError(m)) return { ok: false, error: pendingError(m) };   // 12/04 engine 3 (Melc, item 2)
  if (!verifyOnly && !(m.hf && m.hf.repo)) return { ok: false, error: `${m.name} の置き場（Hugging Face）がまだ決まっていません` };
  const busy = activeDownload(cat);
  if (busy) return { ok: false, error: busy === id ? "もう進んでいます" : `${itemById(cat, busy).name} のダウンロードか検査の途中です（1 つずつ）` };
  if (job && !job.endedAt && job.model === id) return { ok: false, error: `${m.name} の起動の途中です` };
  if (verifyOnly && !localState(m).complete) return { ok: false, error: `${m.name} は手元にそろっていません` };
  let py;
  try { py = await findPython(cat); } catch (e) { return { ok: false, error: e.message }; }
  const status = path.join(MODELS_STATE, `dl-${id}.json`);
  const stopFile = path.join(MODELS_STATE, `dl-${id}.stop`);
  fs.rmSync(stopFile, { force: true });
  fs.writeFileSync(status, JSON.stringify({ id, state: "starting", mode: verifyOnly ? "verify" : "download", updated_at: Date.now() / 1000, started_at: Date.now() / 1000 }));
  const args = ["-X", "utf8", MODELS_DL, "--catalog", MODELS_CATALOG, "--id", id, "--status", status, "--stop-file", stopFile, "--verified-dir", MODELS_STATE];
  if (verifyOnly) args.push("--verify-only");
  if (MODELS_HF_ENDPOINT) args.push("--endpoint", MODELS_HF_ENDPOINT);
  if (HF_APP_HOME) args.push("--hf-home", HF_APP_HOME);   // 11/15 係 C
  const out = fs.openSync(path.join(MODELS_STATE, `dl-${id}.out`), "w");
  // The Hugging Face key is never handled here: huggingface_hub in that process reads the PC's own login.
  const child = spawn(py, args, { stdio: ["ignore", out, out], windowsHide: true, env: { ...process.env, PYTHONIOENCODING: "utf-8" } });
  fs.closeSync(out);
  const d = { child, stopFile, stopAsked: false, verifyOnly: !!verifyOnly };
  downloads.set(id, d);
  child.on("error", (e) => { fs.writeFileSync(status, JSON.stringify({ id, state: "failed", error: e.message, updated_at: Date.now() / 1000 })); });
  child.on("exit", (code) => {
    const s = readJson(status) || { id };
    if (DL_ACTIVE.has(s.state)) {  // ended without saying so (stopped by force, or it broke)
      fs.writeFileSync(status, JSON.stringify({ ...s, state: d.stopAsked ? "stopped" : "failed", speed_bps: null, eta_s: null,
        error: d.stopAsked ? null : `ダウンロードの道具が途中で終わりました（終了コード ${code}）`, updated_at: Date.now() / 1000 }));
    }
    if (downloads.get(id) === d) downloads.delete(id);
    if (!d.verifyOnly) queueWrite(queueRead().filter((x) => x !== id));   // 11/17 W1: done, failed or stopped: it leaves the list
    // 11/26 engine 3 (0.2.0, the owner's decision 17:3x): a new install gets the new parts from the start - when a shared part
    // with patches has just been downloaded and verified, its patches are applied right after, as part of the same download
    // (the launcher's `sync models update`; nothing runs when the engine is up, and a failure only leaves the part as it was)
    if (!d.verifyOnly && code === 0 && (readJson(status) || {}).state === "done" && (m.patches || []).length) patchAfterDownload(id);
    setTimeout(() => queueTick().catch(() => {}), 300);                  // and the next one starts
  });
  return { ok: true };
}

// --- 11/17 W1 (D, E): the waiting list ---
function queueRead() {
  const q = readJson(QUEUE_FILE);
  return Array.isArray(q && q.items) ? q.items.filter((x) => typeof x === "string") : [];
}
function queueWrite(items) {
  try { fs.writeFileSync(QUEUE_FILE, JSON.stringify({ items, at: Date.now() })); } catch { /* not kept */ }
}
// 11/26 engine 3 (0.2.0, the space check): the list is refused here only when even the optimistic count does not fit - a
// file of the listed size counts as here, every other file in full less ITS OWN .incomplete (huggingface_hub 1.x:
// "<urlsafe base64 of the sha1 of the mark's name>.<etag>.incomplete" beside the mark, so the ones of a file in a subfolder
// such as native-gguf/ count too; before, only the top folder's were counted and every file's were pooled).  The strict
// count (a same-size file of unknown version counts in full) is model_dl.py's need_bytes, which can hash such files on the
// spot when the space is short (recheck_same_size) - the relay cannot, so a strict refusal here would stop a download that
// huggingface_hub would mostly skip (a pack copied by hand with one file missing).
function fileIncompleteBytes(localDir, relPath) {
  const parts = String(relPath).split("/");
  const d = path.join(localDir, ".cache", "huggingface", "download", ...parts.slice(0, -1));
  const pre = crypto.createHash("sha1").update(`${parts[parts.length - 1]}.metadata`).digest("base64").replace(/\+/g, "-").replace(/\//g, "_") + ".";
  let best = 0;
  try {
    for (const n of fs.readdirSync(d)) if (n.startsWith(pre) && n.endsWith(".incomplete")) best = Math.max(best, fs.statSync(path.join(d, n)).size);
  } catch { /* none */ }
  return best;
}
function isSplitFile(f) {
  return !!(f && ((Array.isArray(f.parts) && f.parts.length > 0) || f.parts_manifest));
}
function splitPartsOf(m, f) {
  const raw = Array.isArray(f && f.parts) && f.parts.length ? f.parts
    : (f && f.parts_manifest ? (readJson(path.join(m.local_dir, f.parts_manifest)) || {}).parts : null);
  if (!Array.isArray(raw) || !raw.length) return null;
  return raw.map((it) => (typeof it === "string"
    ? { path: it, bytes: 0 }
    : { path: String(it.path || it.filename || it.file || it.name || ""), bytes: Math.max(0, Number(it.bytes ?? it.size ?? it.size_bytes ?? 0) || 0) }
  )).filter((p) => p.path);
}
function partialBytes(m, f) {
  if (sameSize(m, f)) return 0;
  if (isSplitFile(f)) {
    const parts = splitPartsOf(m, f) || [];
    let sum = 0;
    for (const p of parts) {
      let diskSz = 0;
      try { diskSz = fs.statSync(path.join(m.local_dir, p.path)).size; } catch { /* absent */ }
      const inc = fileIncompleteBytes(m.local_dir, p.path);
      const have = diskSz > 0 ? Math.max(diskSz, inc) : inc;
      sum += p.bytes > 0 ? Math.min(p.bytes, have) : have;
    }
    const target = Math.max(0, Number(f.bytes) || 0);
    return target > 0 ? Math.min(target, sum) : sum;
  }
  return fileIncompleteBytes(m.local_dir, f.path);
}
function splitDiskNeed(m, f) {
  const target = Math.max(0, Number(f.bytes) || 0);
  const parts = splitPartsOf(m, f);
  if (!parts || !parts.length) return target * 2;
  let partsNeed = 0;
  for (const p of parts) {
    const psz = p.bytes;
    let diskSz = -1;
    try { diskSz = fs.statSync(path.join(m.local_dir, p.path)).size; } catch { /* absent */ }
    if (psz > 0 && diskSz === psz) continue;
    const inc = fileIncompleteBytes(m.local_dir, p.path);
    const have = diskSz > 0 ? Math.max(diskSz, inc) : inc;
    partsNeed += Math.max(0, psz - have);
  }
  let manifestNeed = 0;
  if (f.parts_manifest && Number(f.parts_manifest_bytes) > 0) {
    try {
      if (fs.statSync(path.join(m.local_dir, f.parts_manifest)).size !== Number(f.parts_manifest_bytes)) manifestNeed = Number(f.parts_manifest_bytes);
    } catch { manifestNeed = Number(f.parts_manifest_bytes); }
  }
  // Peak space during split concat matches model_dl.py:_split_need_bytes(): remaining parts + full target (.tmp).
  // Subtract any stale <target>.tmp left by a killed concat, since model_dl.py deletes it before checking free space.
  let staleTmp = 0;
  try { staleTmp = Math.min(target, Math.max(0, fs.statSync(path.join(m.local_dir, `${f.path}.tmp`)).size)); } catch { /* absent */ }
  return Math.max(0, partsNeed + target + manifestNeed - staleTmp);
}
const sameSize = (m, f) => { try { return fs.statSync(path.join(m.local_dir, f.path)).size === f.bytes; } catch { return false; } };
const itemLeft = (m) => {
  if (m.engine) return m.installed ? 0 : m.bytes;   // 12/19 (P1c): the engine's zip
  let n = 0;
  for (const f of m.files || []) if (!sameSize(m, f)) n += Math.max(0, (Number(f.bytes) || 0) - partialBytes(m, f));
  return n;
};
const itemDiskNeed = (m) => {
  if (m.engine) return m.installed ? 0 : m.bytes;
  let n = 0;
  for (const f of m.files || []) {
    if (sameSize(m, f)) continue;
    n += isSplitFile(f) ? splitDiskNeed(m, f) : Math.max(0, (Number(f.bytes) || 0) - partialBytes(m, f));
  }
  return n;
};
const rootOf = (dir) => path.parse(path.resolve(String(dir || "."))).root.toLowerCase();
const isVisionPart = (s) => !!(s && s.optional && Array.isArray(s.role) && s.role.some((r) => r === "vision.mmproj" || r === "vision.model"));
// the shared parts a model's download brings along: not here yet, with a place to fetch from (the optional ones per AUTO_DOWNLOAD_OPTIONAL)
// 12/04 engine 3 (Melc, item 1): only the model's own parts (partsOf), and never a pending one
// APP-P0-08: on Option-1 Vulkan PCs without strata-vision(.exe), skip auto-downloading 0.8-1.8 GB mmproj vision parts.
function sharedWanted(cat, m) {
  const visInfo = visionInfoOf(currentSpec());
  const isBalt = !!(m && (m.engine_shape === "m5n" || /^balt/i.test(String(m.family || m.id || ""))));
  // On Vulkan, Sync/Melc strata_vulkan rejects --vision (window.cpp); only Balt strata-m5n-vulkan supports CPU vision.
  const visOk = visInfo.backend === "vulkan" ? (visInfo.vision_available && isBalt) : visInfo.vision_available;
  return partsOf(cat, m).filter((s) => (s.engine || (s.hf && s.hf.repo)) && !s.pending
    && (AUTO_DOWNLOAD_OPTIONAL || !s.optional)
    && (visOk || !isVisionPart(s))
    && !partSatisfied(cat, m, s));   // 12/19 (P1c) + 0.3.0 Tier 2/4
}
// Whether the whole list fits the disks (per drive: peak bytes every item needs including split-part merge, plus the margin, against free space).
function queueDiskError(cat, ids) {
  const need = new Map();
  const free = new Map();
  for (const id of ids) {
    const m = itemById(cat, id);
    if (!m) continue;
    const root = rootOf(m.local_dir);
    need.set(root, (need.get(root) || 0) + itemDiskNeed(m));
    if (!free.has(root)) free.set(root, freeBytes(m.local_dir));
    // 12/19 (P3b-c, p3b-c-b): an engine also needs its unpacked size - on the engines' own drive when that is another one, else on this one
    // (as the launcher asks: the zip, the unpacked part and a margin)
    if (m.engine && !m.installed) {
      const edir = m.engines_dir || m.local_dir;
      const r2 = rootOf(edir);
      need.set(r2, (need.get(r2) || 0) + (m.installed_bytes || 0));
      if (!free.has(r2)) free.set(r2, freeBytes(edir));
    }
  }
  const g = (b) => `${(b / GIB).toFixed(1)} GiB`;
  for (const [root, n] of need) {
    const fr = free.get(root);
    if (n > 0 && fr != null && fr < n + DISK_MARGIN) return `空きが足りません（ダウンロード待ちの分 ${g(n)} に対して，空きは ${g(fr)}）`;
  }
  return null;
}

// POST /m/models/download?id=: puts the item on the list. A model brings the shared parts it lacks, ahead of everything that
// waits (behind the one running); a model that is already here only brings the parts.
function enqueueDownload(id) {
  const cat = readCatalog();
  const m = itemById(cat, id);
  if (!m) return { ok: false, error: "一覧にないモデルです" };
  if (pendingError(m)) return { ok: false, error: pendingError(m) };   // 12/04 engine 3 (Melc, item 2)
  if (!m.engine && !(m.hf && m.hf.repo)) return { ok: false, error: `${m.name} の置き場（Hugging Face）がまだ決まっていません` };   // 12/19 (P1c): an engine part has none
  const isModel = (cat.models || []).some((x) => x.id === id);
  const q = queueRead().filter((x) => itemById(cat, x) || (ENGINE_ID.test(x) && !enginesAnswered()));   // 12/19 (P1c-b): an engine id waits for the first answer
  const act = activeDownload(cat);
  const deps = isModel ? sharedWanted(cat, m).map((s) => s.id) : [];   // 12/04 (item 1): its own parts only
  const own = isModel && localState(m).complete ? [] : [id];
  if (!deps.length && !own.length) return { ok: false, error: `${m.name} はもう手元にあります` };
  const head = act && q.includes(act) ? [act] : [];
  const order = [...new Set([...head, ...deps, ...q.filter((x) => !deps.includes(x)), ...own])];
  if (order.length === q.length && order.every((x, i) => x === q[i])) return { ok: true, already: true, queued: q };
  const why = queueDiskError(cat, order);
  if (why) return { ok: false, error: why };
  queueWrite(order);
  queueTick().catch(() => {});
  return { ok: true, queued: order };
}

// Starts the head of the list when nothing is running. One that cannot start is dropped and the next one is tried.
let ticking = false;
async function queueTick() {
  if (ticking) return;
  ticking = true;
  try {
    for (let guard = 0; guard < 50; guard++) {
      if (moveWhy("write")) break;   // 12/19 (P3c; row 2): the waiting list starts nothing while the data location is being moved (moveStart's end ticks again)
      const cat = readCatalog();
      const q = queueRead().filter((x) => itemById(cat, x) || (ENGINE_ID.test(x) && !enginesAnswered()));   // 12/19 (P1c-b): an engine id waits for the first answer
      // a download's own process counts as running until it has really ended (its status file can say "done" a moment before)
      const running = [...downloads.values()].some((d) => d.child.exitCode == null && d.child.signalCode == null);
      if (running || activeDownload(cat) || !q.length || !enginesAnswered()) { if (q.length !== queueRead().length) queueWrite(q); break; }   // 12/19 (P1c-b): nothing starts before the engines are known
      const r = await startDownload(q[0], false);
      if (r.ok) break;
      queueWrite(q.slice(1));
    }
  } finally { ticking = false; }
}

function cancelDownload(id) {
  if (!itemById(readCatalog(), id)) return { ok: false, error: "一覧にないモデルです" };
  const s = dlStatus(id);
  const q = queueRead();
  const waiting = q.includes(id);
  if (waiting) queueWrite(q.filter((x) => x !== id));   // 11/17 W1: taken off the list (the running one too: it does not start again)
  if (!s || !DL_ACTIVE.has(s.state)) return waiting ? { ok: true } : { ok: false, error: "進んでいるダウンロードも待ちもありません" };
  fs.writeFileSync(path.join(MODELS_STATE, `dl-${id}.stop`), "1");
  const d = downloads.get(id);
  if (d) {
    d.stopAsked = true;
    setTimeout(() => { if (d.child.exitCode == null && !d.child.killed) d.child.kill(); }, 8000);
  }
  return { ok: true };
}

const DL_FIELDS = ["state", "mode", "file", "files_done", "files_total", "done_bytes", "total_bytes", "speed_bps", "eta_s", "error", "message", "verify", "updated_at"];
DL_FIELDS.push("error_kind");   // 11/15 係 C: "auth" = a private model and no (or a wrong) token
function dlView(id) {
  const s = dlStatus(id);
  if (!s) return null;
  const v = {};
  for (const k of DL_FIELDS) if (s[k] !== undefined) v[k] = k === "verify" && s.verify ? { done_bytes: s.verify.done_bytes, total_bytes: s.verify.total_bytes, bad: s.verify.bad } : s[k];
  return v;
}

// The waiting list for the page: the running one first. kind tells a model from a shared part.
function queueView(cat) {
  const act = activeDownload(cat);
  return queueRead().map((id) => ({ id, m: itemById(cat, id) })).filter((x) => x.m).map(({ id, m }) => ({
    id, name: m.name, kind: (cat.models || []).some((x) => x.id === id) ? "model" : "shared", active: id === act }));
}

// 11/27 engine 3 (0.2.0, m1127-use-ramtier): the RAM tiers' boundary, the same table and rule as the launcher's ramtier.py
// (test_ramtier_1127.py checks the two agree): a PC is in a tier (24, 32, 48 GB ...) when its RAM is at least the tier below + 1
// GiB (32 GB from 25).  The RAM seen is 1-4 GiB under what is installed (the OS, an integrated GPU's UMA), and PCs with odd
// amounts (28 GB) are few, so one past the lower tier counts as the upper one.
const RAM_TIERS = [4, 8, 12, 16, 24, 32, 48, 64, 96, 128, 192, 256, 384, 512];
function ramTierMin(need) {
  const n = Number(need) || 0;
  if (n <= 0) return 0;
  const lower = RAM_TIERS.filter((t) => t < n);
  return lower.length ? lower[lower.length - 1] + 1 : n / 2 + 1;
}

// Which one suits this PC: the largest whose experts all fit in this RAM (fits_ram_gib, in the GB a PC is sold with: in its
// tier by ramTierMin), otherwise the smallest.
function modelsView() {
  const cat = readCatalog();
  // 11/15 本人: RAM 32 GB でも VRAM が 12 GB 未満なら Sync-XS を勧める．fits_vram_gib＝これだけの VRAM が要る
  // （RAM が vram_waived_ram_gib 以上なら要らない）．VRAM が分からないとき（まだ調べていない・nvidia-smi が無い）は RAM だけで決める．
  if (!process.env.DSH_SPEC_OVERRIDE && (!specCache || Date.now() - specCache.at > 10 * 60000)) specView().catch(() => {});
  const sp = currentSpec();
  const vis = visionInfoOf(sp);
  const ram = sp.ram_gib;
  const vram = sp.vram_gib > 0 ? sp.vram_gib : null;
  // 11/27 engine 3 (0.2.0, m1127-use-ramtier): the tier boundary is the lower tier + 1 GiB (ramTierMin below, the launcher's
  // ramtier.py).  Before: the RAM seen + 1, so a "32 GB" Linux PC that sees 30.9 GiB was not offered Sync-S.
  const ramShort = (m) => !!m.fits_ram_gib && ram < ramTierMin(m.fits_ram_gib);
  const vramShort = (m) => vram != null && !!m.fits_vram_gib && vram + 0.5 < m.fits_vram_gib && !(m.vram_waived_ram_gib && ram >= ramTierMin(m.vram_waived_ram_gib));
  // 12/27 engine 3 (0.3.0): on a low-VRAM card, a row whose vram_min_gib (none: the old line) is above this card cannot run at all
  const vramNeed = (m) => (isLowVram(vram) && vram < (m.vram_min_gib || OLD_MIN_VRAM_GIB) ? Math.ceil(m.vram_min_gib || OLD_MIN_VRAM_GIB) : 0);
  const fitsOf = (m) => !ramShort(m) && !vramShort(m) && !vramNeed(m);
  // 11/15: pending（一覧にはあるが pack がまだ無いモデル）はおすすめにしない
  // 12/04 エンジン 3（Melc．管理の決め 17:27 の B の 5）: 形の違うモデル（shape．Melc-L）も．おすすめは Sync の大きさの段だけで決める
  // （Melc は一覧で別に選ぶ物．何も収まらない時も「一番軽い」として出さない）
  const activeModels = (cat.models || []).filter((m) => !m.pending && !m.legacy);
  // 12/27 engine 3: a row with "recommend": false (a pack being tested) can be picked but is never the recommended one
  const recPool = [activeModels, (cat.models || []).filter((m) => !m.pending)].map((ms) => ms.filter((m) => m.recommend !== false && !vramNeed(m))).find((ms) => ms.length) || activeModels.filter((m) => !vramNeed(m));
  const bySize = recPool.filter((m) => !m.shape).sort((a, b) => (b.experts_gib || 0) - (a.experts_gib || 0));
  // When no non-shape size fits, every active listed row is a candidate and the smallest body (experts_gib) is recommended.
  const fitRec = bySize.find(fitsOf);
  const anyBody = recPool.slice().sort((a, b) => (a.experts_gib || 0) - (b.experts_gib || 0));
  const rec = fitRec || anyBody[0] || null;
  const runningModel = snapshot.online ? (cat.models || []).find((m) => m.match && new RegExp(m.match, "i").test(snapshot.model || "")) : null;
  const choice = readJson(choiceFile());
  const shared = sharedState(cat);
  const queue = queueView(cat);
  const inQueue = new Set(queue.map((x) => x.id));
  const models = (cat.models || []).map((m) => {
    const loc = localState(m);
    const wanted = sharedWanted(cat, m);   // 12/04 engine 3 (Melc, item 1): each model's own parts
    return {
      id: m.id, name: m.name, preset: m.preset || null, match: m.match || m.id, description: m.description || {}, experts_gib: m.experts_gib || null,
      family: m.family || null, base_model: m.base_model || null, tier: m.tier || null, legacy: !!m.legacy,
      fits_ram_gib: m.fits_ram_gib || null, fits_vram_gib: m.fits_vram_gib || null, vram_waived_ram_gib: m.vram_waived_ram_gib || null,
      fits: fitsOf(m), short: ramShort(m) ? "ram" : vramShort(m) ? "vram" : null, recommended: !!rec && rec.id === m.id, default_r: m.default_r ?? null, pending: !!m.pending,
      recommend: m.recommend !== false,   // 12/27: false = the page never picks or recommends it by itself
      ...(vramNeed(m) ? { blocked: "vram", vram_need_gb: vramNeed(m) } : {}),   // 12/27: only on a low-VRAM card: it cannot run here
      r_rule: m.r_rule || null,   // 12/19 engine 3: which recommended R a shaped row takes ("sync": Sync's rule - Balt)
      // 12/19 (P1c): the row's GPU engine part and whether it is installed (null: no engine part known - no launcher, or not asked yet)
      engine: ((e) => (e ? { part: e.id, installed: !!e.installed, bytes: e.bytes } : null))(partsOf(cat, m).find((s) => s.engine)),
      shape: m.shape || null, base_name: m.base_name || null,   // 12/04 (Melc): the page leaves shape rows out of "lighter"; the title's family
      local: loc, shared_missing: loc.complete ? (LAUNCHER ? partsMissing(cat, m) : sharedMissing(m)) : [],
      free_bytes: freeBytes(m.local_dir), download: dlView(m.id), running: !!runningModel && runningModel.id === m.id,
      // 11/17 W1: the shared parts its download would bring (not here, not already on the list), and how much they are
      shared_pending: wanted.filter((s) => !inQueue.has(s.id)).map((s) => s.name), shared_bytes: wanted.filter((s) => !inQueue.has(s.id)).reduce((a, s) => a + itemLeft(s), 0),
      // 12/12 (the person 10:4x through the manager): the parts left are only the optional picture part(s) (role vision.mmproj): the page's
      // button says so (before: "Download the shared parts (0.8 GiB)" for Melc-L's optional mmproj)
      shared_picture_only: wanted.some((s) => !inQueue.has(s.id)) && wanted.filter((s) => !inQueue.has(s.id)).every((s) => s.optional && (s.role || []).includes("vision.mmproj")),
    };
  });
  // 12/19 (P2c): a hint for the page's "unused data" row: the shared parts on this PC that no model here (or on its way: being downloaded,
  // on the list) uses, and the installed engines no such model needs.  What really goes is the launcher's plan
  const using = new Set();
  const itemDiskBytes = (loc) => (loc ? (loc.have_bytes || 0) + (loc.partial_bytes || 0) + (loc.junk_bytes || 0) : 0);
  for (const m of cat.models || []) {
    const v = models.find((x) => x.id === m.id);
    if (v && (itemDiskBytes(v.local) > 0 || inQueue.has(m.id) || (v.download && DL_ACTIVE.has(v.download.state)))) {
      for (const s of partsOf(cat, m)) {
        using.add(s.id);
        if (s.reused_from) using.add(s.reused_from);
      }
    }
  }
  for (const s of cat.shared || []) {
    if (s.reused_from && using.has(s.reused_from)) using.add(s.id);
  }
  // 0.3.1 P1-3: include unused shared parts that only have partial/junk bytes (.incomplete, .part*, .tmp, wrong-size)
  const loose = shared.filter((x) => !x.engine && itemDiskBytes(x.local) > 0 && !using.has(x.id) && !inQueue.has(x.id));
  const looseEng = LAUNCHER && engCache.data ? engCache.data.engines.filter((e) => e && e.installed && !using.has(e.id) && !inQueue.has(e.id)) : [];
  const unused = { count: loose.length + looseEng.length, bytes: loose.reduce((a, x) => a + itemDiskBytes(x.local), 0) + looseEng.reduce((a, e) => a + (e.installed_bytes || 0), 0) };
  const normFamilies = Array.isArray(cat.families)
    ? cat.families
    : (cat.families && typeof cat.families === "object"
        ? Object.entries(cat.families).map(([id, v]) => ({ id, ...(v && typeof v === "object" ? v : {}) }))
        : null);
  return {
    ok: true, ram_gib: Math.round(ram * 10) / 10, vram_gib: vram != null ? Math.round(vram * 10) / 10 : null,
    ...vis,
    families: normFamilies,
    models, active: activeDownload(cat), queue, catalog_error: cat.error || null,
    running: runningModel ? { model: runningModel.id, r: choice && choice.model === runningModel.id ? choice.r ?? null : null } : null,
    choice: choice ? { model: choice.model, r: choice.r ?? null } : null,
    // 11/15 app1115: the shared parts, whether this is a first run (no model, or a shared part missing), and whether the launcher
    // is behind this relay (settings and "stop everything" are offered only then)
    // 12/04 engine 3 (Melc, item 1): with the launcher, a first run = no model can start (its pack and its own parts here, not
    // pending).  Before: no pack, or any part not "optional" missing - a PC with Melc-L only would count Sync's parts and stay in
    // the first-run guide.  For a list of Sync rows only this is the same as before.
    shared, first_run: LAUNCHER ? !models.some((m) => m.local.complete && !m.pending && !m.shared_missing.length)
      : !models.some((m) => m.local.complete) || shared.some((x) => !x.optional && !x.local.complete),
    launcher: !!LAUNCHER, free_bytes: freeBytes((cat.models || [])[0] && cat.models[0].local_dir),
    // 12/19 (P2c): removing is offered when the launcher is behind this relay; remove_pc_only: only on the PC's own screen
    can_remove: !!LAUNCHER, remove_pc_only: REMOVE_PC_ONLY, unused,
    moving: LAUNCHER ? moveWhy("start") : null,   // 12/19 (P3c): "moving" / "restart" - the Strata sheet says why nothing can be started
  };
}

// --- 11/26 engine 3 (0.2.0): the parts update (launcher\models_patch.py through `sync models ...`) ---
// GET /m/models/patch: check (no network; the journal, the record and the progress file).  POST /m/models/patch?action=
//   prepare  download the patch only (the engine may run; the process lowers its CPU / I/O priority and pauses while an answer
//            is being made, so the chat's decode keeps its speed)
//   later    stop a running prepare, and do not start it again by itself (what was downloaded stays for next time)
//   apply    put the downloaded patch in: the engine is stopped first (dsh stays); then the page starts it again, or with the
//            setting update_parts_restart on this relay does (patch-run.json says restarted)
//   update   prepare + apply;  rollback  the backup back in (the engine is stopped first)
// (logged in, PC only for the ones that stop the engine).  The run's last answer is kept in models-state\patch-run.json.
const PATCH_RUN = path.join(MODELS_STATE, "patch-run.json");
let patchBusy = false;
async function patchRun(action) {
  if (!LAUNCHER) return { ok: false, error: "この中継は起動の道具から起こされていません（sync models で）" };
  if (patchBusy && action !== "later") return { ok: false, error: "部品の更新の途中です" };
  if (action === "later") {
    const r = await launcher(["models", "later", "--json"], 60000);
    return lastJsonLine(r.out) || { ok: false, error: (r.err || r.out).trim().split(/\r?\n/).slice(-1)[0] || `exit ${r.code}` };
  }
  patchBusy = true;
  try { fs.writeFileSync(PATCH_RUN, JSON.stringify({ action, state: "running", at: Date.now() / 1000 })); } catch { /* not kept */ }
  try {
    // 11/26 evening (strata-desktop: both ways, 本人 decides later): update_parts_restart on = Strata was running before the
    // put-in, so start it again afterwards (the same model; the tail skip of this relay's last start of it, else the
    // launcher's own) whatever the result (a failed put-in leaves the old part, or the launcher's guard refuses); off = the
    // page says "start Strata again".  Read before the stop, so the click's setting decides.
    let again = null;
    if (action !== "prepare") {
      if (await patchRestartOn()) {
        await pollStrata();
        if (snapshot.online) {
          const rm = (readCatalog().models || []).find((m) => m.match && new RegExp(m.match, "i").test(snapshot.model || "")) || null;
          again = { m: rm, r: rm && job && job.kind === "start" && job.model === rm.id ? job.r ?? null : null };
        }
      }
      await launcher(["down", "--engine"], 120000);   // apply / update / rollback write the shared part
    }
    const r = await launcher(["models", action, "--json", "--yes", ...(action === "prepare" ? ["--background"] : [])], 3 * 3600 * 1000);
    let d = null;
    for (const line of r.out.trim().split(/\r?\n/).reverse()) { if (line.startsWith("{")) { try { d = JSON.parse(line); break; } catch { /* next */ } } }
    const out = d || { ok: false, error: (r.err || r.out).trim().split(/\r?\n/).slice(-1)[0] || `exit ${r.code}` };
    let restarted = false;
    if (again && (!job || job.endedAt)) {
      const m = again.m;
      runJob("start", startSteps(false, m, again.r), "", m ? m.preset || m.id : null, { model: m ? m.id : null, r: again.r, restart: false, after: "parts" });
      restarted = true;
    }
    try { fs.writeFileSync(PATCH_RUN, JSON.stringify({ action, state: "done", result: out, restarted, at: Date.now() / 1000 })); } catch { /* not kept */ }
    return out;
  } finally { patchBusy = false; }
}
async function patchRestartOn() {
  const r = await launcher(["settings", "get", "--json"]);
  try {
    const d = JSON.parse(r.out);
    const v = (d.settings || {}).update_parts_restart;
    return (v == null || v === "auto" ? ((d.schema || {}).update_parts_restart || {}).default : v) === "on";
  } catch { return false; }
}
function patchAfterDownload(id) {
  patchRun("update").catch(() => {});   // a new install: the engine is not up yet (the shared part was just missing)
}
async function modelsPatchRoute(req, res, url) {
  if (req.method === "GET") {
    if (!(await dshCookieOk(req))) { logAccess(req, res); return sendJson(res, { ok: false, auth: false }, 401); }
    if (!LAUNCHER) return sendJson(res, { ok: false, error: "この中継は起動の道具から起こされていません" }, 404);
    const r = await launcher(["models", "check", "--json"], 120000);
    let d = null;
    try { d = JSON.parse(r.out.trim().split(/\r?\n/).filter((l) => l.startsWith("{")).slice(-1)[0] || "null"); } catch { d = null; }
    return sendJson(res, { ...(d || { ok: false }), busy: patchBusy, last: readJson(PATCH_RUN), pc: isPcRequest(req) });
  }
  if (!(await dshLoggedIn(req))) return sendJson(res, { ok: false, error: "dsh にログインしていません" }, 403);
  logAccess(req, res);
  const action = url.searchParams.get("action") || "";
  if (!["prepare", "later", "apply", "update", "rollback"].includes(action)) return sendJson(res, { ok: false, error: "action は prepare・later・apply・update・rollback" }, 400);
  if (action !== "later" && moveWhy("write")) return sendJson(res, { ok: false, kind: "moving", error: MOVE_TEXT.moving }, 409);   // 12/19 (P3c; row 5: later only sets a mark)
  if (action !== "prepare" && action !== "later" && !isPcRequest(req)) return sendJson(res, { ok: false, kind: "pc_only", error: "部品の適用は PC の画面から行ってください" }, 403);
  if (action === "later") return sendJson(res, await patchRun("later"));
  if (patchBusy) return sendJson(res, { ok: false, error: "部品の更新の途中です" }, 409);
  if (action !== "prepare" && job && !job.endedAt) return sendJson(res, { ok: false, kind: "busy", error: "起動か終了の途中です" });
  patchRun(action).catch(() => {});
  return sendJson(res, { ok: true, started: true });
}

// --- 12/19 engine 3 (0.3.0 P3c; the owner 12/19 10:33 and 10:52): the data location - where the models and the chat cache are - and moving
// it (launcher\sync_move.py through `sync models where | move`).  The launcher moves and decides what is refused meanwhile
// (design-0300\move-lock-table-e3.md); moveWhy() reads the same journal first, so that this relay starts nothing the launcher would refuse
// and the page gets one answer.  The journal: <models-state>\move.json, state checking (for 120 s) / copying / switching / cleaning =
// unfinished; a file that cannot be read = unfinished too (the refusing side).
const MOVE_FILE = path.join(MODELS_STATE, "move.json");
const MOVE_TEXT = { moving: "データの置き場を移しています。終わるまでお待ちください。", restart: "データの置き場を移しました。アプリを閉じて開き直してください。" };
function moveJournal() {
  let t;
  try { t = fs.readFileSync(MOVE_FILE, "utf8"); } catch { return null; }
  try { const j = JSON.parse(t.replace(/^\uFEFF/, "")); return j && typeof j === "object" && !Array.isArray(j) ? j : { state: "unreadable" }; } catch { return { state: "unreadable" }; }
}
const moveActive = (j) => !!j && (j.state === "unreadable" || ["copying", "switching", "cleaning"].includes(j.state)
  || (j.state === "checking" && Date.now() / 1000 - (Number(j.started_at) || 0) <= 120));
// what: "start" (an engine), "write" (anything that writes to, removes from or re-points the places), "purge" (a chat and its cache).
// "moving": unfinished.  "restart" (start and purge only): a move finished while THIS relay was running - it still holds the old cache
// folder in its environment, so the app has to be closed and opened again.  (p3c-b, engine 2's small 1) the journal must have finished
// after this relay was born: a pid number can come round again, and a later relay with the old number has the new folders
const RELAY_BORN = Date.now() / 1000 - process.uptime();
function moveWhy(what) {
  if (moveChild && moveChild.kind === "engines" && what !== "purge") return "moving";   // 12/19 (P3b-c): the engines are being moved alone (the launcher refuses a start too, by its mark)
  const j = moveJournal();
  if (!j) return null;
  if (moveActive(j)) return "moving";
  if ((what === "start" || what === "purge") && j.state === "done" && (Number(j.done_at) || 0) >= RELAY_BORN
    && Array.isArray(j.old_procs) && j.old_procs.some((x) => x && x.name === "relay" && x.pid === process.pid)) return "restart";
  return null;
}
let moveChild = null;   // the launcher's move or resume that this relay started: { child, kind, at }
let moveLast = null;    // how the last one ended: { kind, ok, state, blockers, error, differs, left }
let dataWhere = null;   // (p3c-b, p3b-c-c) the launcher's `models where` answer, and whether a move was running or waiting when last looked: { moving, w }
function moveView() {
  const j = moveJournal();
  let done = 0;
  let total = 0;
  let files = 0;
  for (const g of (j && Array.isArray(j.groups) ? j.groups : [])) {
    const dn = new Set(Array.isArray(g.done) ? g.done : []);
    for (const i of (Array.isArray(g.items) ? g.items : [])) { total += i.bytes || 0; if (dn.has(i.rel)) { done += i.bytes || 0; files++; } }
  }
  // 12/19 (P3b-c): kind - what the running child is ("move", "resume", "engines"); engines - the engines' step of the journal (pending, moving, moved, left + why)
  return { state: j ? j.state || null : null, active: moveActive(j), running: !!moveChild, restart: moveWhy("start") === "restart", done_bytes: done, total_bytes: total, done_files: files,
    kind: moveChild ? moveChild.kind : null, engines: j && j.engines && typeof j.engines === "object" ? { state: j.engines.state || null, why: j.engines.why || null } : null };
}
function dataDest(url) {   // the folder to move to: an absolute path of this PC, one argument for the launcher (no shell)
  const d = String(url.searchParams.get("dest") || "").trim();
  if (!d || d.length > 400 || /[\u0000-\u001f"<>|?*]/.test(d)) return null;
  return (process.platform === "win32" ? /^[A-Za-z]:[\\/]/.test(d) : d.startsWith("/")) ? d : null;
}
const movePlanView = (p) => (p ? { ok: !!p.ok, blockers: p.blockers || [], same_volume: !!p.same_volume, bytes: p.bytes || 0, files: p.files || 0, need_bytes: p.need_bytes || 0,
  free_bytes: p.free_bytes ?? null, unknown_count: p.unknown_count || 0, hardlinked_files: p.hardlinked_files || 0, hardlinked_bytes: p.hardlinked_bytes || 0, dest: p.dest || null,
  engines: p.engines && typeof p.engines === "object" ? { count: p.engines.count || 0, bytes: p.engines.bytes || 0, same_volume: !!p.engines.same_volume } : null } : null);
// 12/19 (P3b-c): the data location of the last finished move, while the models are still there - the place "Move the engines too" takes
// the engines to.  null: no such place (a default install, or the models were moved by hand since)
function dataHome(w) {
  const j = moveJournal();
  if (!j || j.state !== "done" || !j.dest || !j.to || !w || !w.models_dir || !sameDir(j.to.models, w.models_dir)) return null;
  return String(j.dest);
}
function moveStart(kind, largs) {   // largs: the launcher's command (P3b-c: `models move ...` or `engines move ...`)
  const outPath = path.join(MODELS_STATE, "move.out");
  const out = fs.openSync(outPath, "w");
  const child = spawn(SYNC_PY, ["-X", "utf8", LAUNCHER, ...largs, "--json"], { stdio: ["ignore", out, out], windowsHide: true, env: { ...process.env, PYTHONIOENCODING: "utf-8" } });
  fs.closeSync(out);
  moveChild = { child, kind, at: Date.now() };
  moveLast = null;
  const end = (code) => {
    if (!moveChild || moveChild.child !== child) return;
    moveChild = null;
    let j = null;
    try { j = lastJsonLine(fs.readFileSync(outPath, "utf8")); } catch { j = null; }
    moveLast = { kind, ok: !!(j && j.ok), state: j ? j.state || null : null, blockers: j && Array.isArray(j.blockers) ? j.blockers : [], error: j ? (j.ok ? null : j.error || null) : `exit ${code}`,
      differs: j && Array.isArray(j.differs_from_list) ? j.differs_from_list.length : 0, left: j && Array.isArray(j.left) ? j.left.length : 0 };
    // 12/19 (P3b-c): what became of the engines - a move's own step (engines.state), or `engines move` itself ({ok, result} or {ok: false, kind})
    moveLast.engines = j && j.engines && typeof j.engines === "object" ? { state: j.engines.state || null, why: j.engines.why || null } : null;
    if (kind === "engines") {
      moveLast = { kind, ok: !!(j && j.ok), state: j && j.ok ? "done" : "failed", blockers: [], error: null, differs: 0, left: 0,
        engines: { state: j && j.ok ? "moved" : "left", why: j && j.ok ? null : (j && j.kind) || "failed" } };
    }
    refreshEngines();
    setTimeout(() => queueTick().catch(() => {}), 0);   // downloads that waited for the move
  };
  child.on("error", () => end(-1));
  child.on("exit", (code) => end(code));
}
async function dataRoute(req, res, url, action) {
  if (!LAUNCHER) return sendJson(res, { ok: false, error: "この中継は起動の道具から起こされていません" }, 404);
  if (!action) {   // GET: the places and the move's state.  The folders only for the PC's own screen (and the launcher is not run for a phone)
    if (!(await dshCookieOk(req))) { logAccess(req, res); return sendJson(res, { ok: false, auth: false }, 401); }
    const v = moveView();
    if (!isPcRequest(req)) return sendJson(res, { ok: true, pc: false, move: { state: v.state, active: v.active, running: v.running, restart: v.restart } });
    // (p3c-b, engine 2's low 1) the launcher is asked for the folders and the free space when the sheet opens (?fresh=1) and when the move's
    // state has changed since - not at every look (the sheet looks once a second while a move runs or waits)
    // (p3b-c-c) ... and when a move has ended: the places can only have changed then.  Not at each change of its state: those are the
    // moments the launcher writes its journal, and a launcher started here reads it
    const movingNow = !!(v.active || v.running);
    if (!dataWhere || url.searchParams.get("fresh") === "1" || (dataWhere.moving && !movingNow)) {
      const a = lastJsonLine((await launcher(["models", "where", "--json"], 60000)).out);
      // (p3b-c-d) an ask that failed is remembered too (w: null): asked again at the next fresh or the move's end, not at every look
      dataWhere = { moving: movingNow, w: a && a.ok ? a : null };
    } else dataWhere.moving = movingNow;
    const w = (dataWhere && dataWhere.w) || {};
    // 12/19 (P3b-c): where the engines are, and whether "Move the engines too" has a place to take them to
    const eng = w.engines && typeof w.engines === "object" ? { dir: w.engines.dir || null, count: w.engines.count || 0, bytes: w.engines.bytes || 0, in_app: !!w.engines.in_app, moving: w.engines.moving || null } : null;
    const home = dataHome(w);
    return sendJson(res, { ok: true, pc: true, models_dir: w.models_dir || null, sessions_dir: w.sessions_dir || null, free_bytes: w.models_free_bytes ?? null, move: v, last: moveLast,
      engines: eng, engines_can_move: !!(eng && eng.dir && home && !eng.moving && !v.active && !v.running && !sameDir(eng.dir, path.join(home, "engines"))) });
  }
  if (!(await dshLoggedIn(req))) return sendJson(res, { ok: false, error: "dsh にログインしていません" }, 403);
  logAccess(req, res);
  if (!isPcRequest(req)) return sendJson(res, { ok: false, kind: "pc_only", error: "データの置き場の移動は PC の画面から行ってください" }, 403);
  if (action === "stop") {   // the running move looks for the mark between files
    const j = lastJsonLine((await launcher(["models", "move", "--stop", "--json"], 60000)).out);
    return sendJson(res, { ok: !!(j && j.ok) });
  }
  if (moveChild) return sendJson(res, { ok: false, kind: "busy", error: "移動の途中です" });
  if (action === "plan") {
    const dest = dataDest(url);
    if (!dest) return sendJson(res, { ok: false, kind: "dest", error: "移す先のフォルダーを、ドライブからの道のりで指定してください" });
    const j = lastJsonLine((await launcher(["models", "move", dest, "--json"], 300000)).out);
    if (!j || !j.plan) return sendJson(res, { ok: false, kind: "failed" });
    return sendJson(res, { ok: true, plan: movePlanView(j.plan) });
  }
  if (action === "abort") {
    const j = lastJsonLine((await launcher(["models", "move", "--abort", "--json"], 600000)).out);
    setTimeout(() => queueTick().catch(() => {}), 0);
    return sendJson(res, { ok: !!(j && j.ok), state: j ? j.state || null : null, blockers: j && Array.isArray(j.blockers) ? j.blockers : [] });
  }
  // move, resume: nothing else of this relay may be at work (the launcher looks again, under its own marks)
  if (removeBusy) return sendJson(res, { ok: false, kind: "busy", error: "削除の途中です" });
  if (patchBusy) return sendJson(res, { ok: false, kind: "busy", error: "部品の更新の途中です" });
  if (job && !job.endedAt) return sendJson(res, { ok: false, kind: "busy", error: "起動か終了の途中です" });
  if (action === "engines") {   // 12/19 (P3b-c): the engines alone, to the data location of the last move (after a move whose engines stayed)
    if (moveWhy("write")) return sendJson(res, { ok: false, kind: "moving", error: MOVE_TEXT.moving });
    const home = dataHome(lastJsonLine((await launcher(["models", "where", "--json"], 60000)).out));
    if (!home) return sendJson(res, { ok: false, kind: "no_place", error: "エンジンを移す先のデータの置き場がありません" });
    if (moveChild) return sendJson(res, { ok: false, kind: "busy", error: "移動の途中です" });   // p3b-c-b (engine 2's low 1): another request started one while this one waited for the launcher
    moveStart("engines", ["engines", "move", home]);
    return sendJson(res, { ok: true, started: true });
  }
  if (action === "resume") { moveStart("resume", ["models", "move", "--resume"]); return sendJson(res, { ok: true, started: true }); }
  const dest = dataDest(url);
  if (!dest) return sendJson(res, { ok: false, kind: "dest", error: "移す先のフォルダーを、ドライブからの道のりで指定してください" });
  moveStart("move", ["models", "move", dest, "--yes"]);
  return sendJson(res, { ok: true, started: true });
}

// --- 12/19 engine 3 (0.3.0 P2c; the owner 12/19 10:33 and 10:52): removing a model, the shared parts nobody uses any more and the engines
// nobody needs (launcher\sync_store.py through `sync models rm`).  The launcher decides what goes and what blocks (running, a download,
// another model's part, open files, links, a place the app does not manage); this relay passes the ids on and sends the page no file name
// and no folder.  GET /m/models/remove-plan?id=<model> | ?unused=1: what would go.  POST /m/models/remove?id=<model> | ?unused=1
// &expect=<id>,...[&keep=<id>,...]: removes it (keep: the unused parts and engines whose tick was taken off; expect: every id the screen showed
// as going - the launcher makes the plan again and removes nothing when its set is another one).  The removal itself only from the PC's own
// screen (as applying parts: REMOVE_PC_ONLY) - a phone on the tunnel can look at the plan and no more
// (lastJsonLine: the relay's own reader of the launcher's last JSON line, further down)
const REMOVE_PC_ONLY = true;
const REMOVE_ID = /^[A-Za-z0-9._-]{1,80}$/;
let removeBusy = false;
function removeArgs(url, run) {
  const unused = url.searchParams.get("unused") === "1";
  const id = url.searchParams.get("id") || "";
  if (!unused && !(readCatalog().models || []).some((m) => m.id === id)) return null;   // a model of the list, or "the unused data"
  const ids = (k) => (url.searchParams.get(k) || "").split(",").filter((x) => REMOVE_ID.test(x));
  const keep = ids("keep");
  // run: the removal must say what the screen showed as going (b).  "--expect=" alone = it showed nothing
  if (run && !url.searchParams.has("expect")) return null;
  return [...(unused ? ["--unused"] : [id]), ...(keep.length ? [`--keep=${keep.join(",")}`] : []), ...(run ? [`--expect=${ids("expect").join(",")}`] : [])];
}
function removePlanView(p) {   // what the page needs: names, sizes and reasons - no file names, no folders
  return {
    ok: !!p.ok, bytes: p.bytes || 0,
    items: (p.items || []).map((it) => ({ id: it.id, name: it.name, kind: it.kind, why: it.why, bytes: it.bytes || 0, blockers: it.blockers || [] })),
    engines: (p.engine_items || []).map((e) => ({ id: e.id, bytes: e.bytes || 0 })),
  };
}
async function removePlan(url) {
  if (!LAUNCHER) return { ok: false, error: "この中継は起動の道具から起こされていません" };
  const args = removeArgs(url, false);
  if (!args) return { ok: false, error: "一覧にないモデルです" };
  const r = await launcher(["models", "rm", ...args, "--json"], 120000);
  const j = lastJsonLine(r.out);
  if (!j || !j.plan) return { ok: false, kind: "failed", ...(r.err && r.err.trim() ? { error: r.err.trim().slice(0, 240) } : {}) };
  return { ok: true, plan: removePlanView(j.plan) };
}
async function removeRun(url) {
  if (!LAUNCHER) return { ok: false, error: "この中継は起動の道具から起こされていません" };
  const args = removeArgs(url, true);
  if (!args) return { ok: false, error: "一覧にないモデルか、確認した内容がありません" };
  if (removeBusy) return { ok: false, kind: "busy", error: "削除の途中です" };
  if (patchBusy) return { ok: false, kind: "busy", error: "部品の更新の途中です" };
  if (job && !job.endedAt) return { ok: false, kind: "busy", error: "起動か終了の途中です" };
  removeBusy = true;
  try {
    const r = await launcher(["models", "rm", ...args, "--yes", "--json"], 600000);
    const j = lastJsonLine(r.out);
    if (!j) return { ok: false, kind: "failed", ...(r.err && r.err.trim() ? { error: r.err.trim().slice(0, 240) } : {}) };
    if (j.changed) return { ok: false, kind: "changed", plan: j.plan ? removePlanView(j.plan) : null };   // not what the screen showed: nothing was removed
    if (j.nothing) return { ok: true, nothing: true, removed_bytes: 0, freed_bytes: 0, engines: [] };
    if (!j.applied) return { ok: false, kind: "blocked", plan: j.plan ? removePlanView(j.plan) : null };
    const res = j.result || {};
    const failedList = Array.isArray(res.failed) ? res.failed : [];
    const failDetail = failedList.length ? failedList.slice(0, 3).map((x) => (typeof x === "string" ? x : (x && (x.error || x.reason || x.kind || x.id)) || "")).filter(Boolean).join("; ") : "";
    return {
      ok: !!res.ok, kind: res.ok ? undefined : "failed", removed_bytes: res.removed_bytes || 0, freed_bytes: res.freed_bytes ?? null, failed: failedList.length,
      ...(failDetail ? { error: failDetail.slice(0, 240) } : {}),
      engines: (res.engines || []).map((e) => ({ id: e.part, ok: !!e.ok, kind: e.kind || null })),
    };
  } finally {
    removeBusy = false;
    refreshEngines();   // an engine may be gone: ask again
  }
}

async function modelsRoute(req, res, url, action) {
  if (action === "remove-plan") {   // 12/19 (P2c)
    if (!(await dshCookieOk(req))) { logAccess(req, res); return sendJson(res, { ok: false, auth: false }, 401); }
    return sendJson(res, await removePlan(url));
  }
  if (!action || action === "progress") {
    if (!(await dshCookieOk(req))) { logAccess(req, res); return sendJson(res, { ok: false, auth: false, models: [] }, 401); }
    lastAsked = Date.now();
    // 12/19 (P1c-b): the model screen was opened - ask about the engines again.  (P2c) pc: this is the PC's own screen (removing is offered there)
    if (!action) {
      if (LAUNCHER && !specCache && !process.env.DSH_SPEC_OVERRIDE) await Promise.race([specInitP || specView().catch(() => null), new Promise((r) => setTimeout(r, 3000))]);
      noteModelsAsked();
      return sendJson(res, { ...modelsView(), pc: isPcRequest(req) });
    }
    const cat = readCatalog();
    return sendJson(res, { ok: true, active: activeDownload(cat), queue: queueView(cat), downloads: Object.fromEntries([...(cat.models || []), ...(cat.shared || [])].map((m) => [m.id, dlView(m.id)])) });
  }
  if (!(await dshLoggedIn(req))) return sendJson(res, { ok: false, error: "dsh にログインしていません" }, 403);
  logAccess(req, res);
  const id = url.searchParams.get("id") || "";
  // 12/19 (P3c; lock table rows 2 and 4): while the data location is being moved nothing is queued, checked or removed (a cancel goes through)
  if (action !== "cancel" && moveWhy("write")) return sendJson(res, { ok: false, kind: "moving", error: MOVE_TEXT.moving });
  if (action === "remove") {   // 12/19 (P2c)
    if (REMOVE_PC_ONLY && !isPcRequest(req)) return sendJson(res, { ok: false, kind: "pc_only", error: "削除は PC の画面から行ってください" }, 403);
    return sendJson(res, await removeRun(url));
  }
  if (action !== "cancel" && removeBusy) return sendJson(res, { ok: false, kind: "busy", error: "削除の途中です" });   // nothing is queued or checked meanwhile
  if (action === "cancel") return sendJson(res, cancelDownload(id));
  if (action === "verify") return sendJson(res, await startDownload(id, true));
  if (LAUNCHER && !specCache && !process.env.DSH_SPEC_OVERRIDE) await Promise.race([specInitP || specView().catch(() => null), new Promise((r) => setTimeout(r, 3000))]);
  return sendJson(res, enqueueDownload(id));   // 11/17 W1: a download is put on the list (D: with its shared parts, E: behind the others)
}

function proxy(req, res) {
  const headers = {};
  for (const [k, v] of Object.entries(req.headers)) if (!HOP.has(k)) headers[k] = v;
  const up = http.request({ ...DSH, method: req.method, path: req.url, headers }, (r) => {
    const out = {};
    for (const [k, v] of Object.entries(r.headers)) if (!HOP.has(k)) out[k] = v;
    // 11/14: our frame rule beside dsh's own policy (both apply); dsh's other headers win over setBaseHeaders()
    const csp = out["content-security-policy"];
    out["content-security-policy"] = csp ? [].concat(csp, DSH_CSP) : DSH_CSP;
    if (!out["x-frame-options"]) out["x-frame-options"] = "SAMEORIGIN";
    res.writeHead(r.statusCode, r.statusMessage, out);
    r.on("error", () => { if (!res.writableEnded) res.end(); });
    r.pipe(res);
  });
  up.on("error", () => {
    if (!res.headersSent) res.writeHead(502, { "content-type": "text/plain; charset=utf-8" });
    if (!res.writableEnded) res.end("dsh web is not running");
  });
  req.on("error", () => { up.destroy(); });
  res.on("close", () => { if (!res.writableFinished) up.destroy(); });
  req.pipe(up);
}

// 11/14: what every request and upgrade passes first. null = go on; otherwise [status, message].
function gate(req) {
  if (!hostAllowed(req.headers.host)) return [421, "この名前（Host）では受け付けていません"];
  const changes = req.method !== "GET" && req.method !== "HEAD";
  if (changes || req.headers.upgrade) {
    const why = crossSiteReason(req);
    if (why) return [403, `ほかのサイトからの要求は受け付けません（${why}）`];
  }
  return null;
}

// 11/14: Strata's state and request log only for a dsh login (they tell when and how much the PC is used).
// 401 with an empty answer of the usual shape, so a page that is not logged in just shows "offline".
async function strataRead(req, res, url, name) {
  if (!(await dshCookieOk(req))) {
    logAccess(req, res);
    return sendJson(res, name === "strata" ? { online: false, auth: false } : { items: [], auth: false }, 401);
  }
  return name === "strata" ? strataStatus(res) : name === "strata/live" ? strataLive(res) : strataRequests(res, url);
}

// 11/27 (0.2.0, engine 2; the chat page's 11): GET /m/strata/usage?chats=<id>,<id>,... (at most 64) - each listed dsh chat's
// running totals and their sum, from the proxy (/proxy/usage); a dsh login as for /m/strata.  The page lists a parent and
// its subagents itself (dsh's list); a subagent's page lists its own id only.
async function strataUsageRoute(req, res, url) {
  if (!(await dshCookieOk(req))) { logAccess(req, res); return sendJson(res, { chats: {}, sum: null, auth: false }, 401); }
  const ids = String(url.searchParams.get("chats") || "").split(",").filter(Boolean).slice(0, 64);
  if (!PROXY_URL || !ids.length) return sendJson(res, { chats: {}, sum: null, at: Date.now() });
  try {
    const r = await fetch(`${PROXY_URL}/proxy/usage?chats=${encodeURIComponent(ids.join(","))}`, { signal: AbortSignal.timeout(3000) });
    return sendJson(res, r.ok ? await r.json() : { chats: {}, sum: null, at: Date.now(), error: `proxy ${r.status}` });
  } catch (e) { return sendJson(res, { chats: {}, sum: null, at: Date.now(), error: e.message }); }
}


// 0.2.1 #11 (12/13 engine 3): GET /m/strata/stops?chats=<id>,<id>,... (at most 64) - why the engine stopped each listed chat's recent
// replies when it was not the plain end or the output limit (the proxy's /proxy/stops: {at, reason} with reason repeat,
// reasoning_loop or nonfinite).  The chat page uses it to say why a "stopped" marker came.  A dsh login as for /m/strata/usage.
async function strataStopsRoute(req, res, url) {
  if (!(await dshCookieOk(req))) { logAccess(req, res); return sendJson(res, { chats: {}, auth: false }, 401); }
  const ids = String(url.searchParams.get("chats") || "").split(",").filter(Boolean).slice(0, 64);
  if (!PROXY_URL || !ids.length) return sendJson(res, { chats: {}, at: Date.now() });
  try {
    const r = await fetch(`${PROXY_URL}/proxy/stops?chats=${encodeURIComponent(ids.join(","))}`, { signal: AbortSignal.timeout(3000) });
    return sendJson(res, r.ok ? await r.json() : { chats: {}, at: Date.now(), error: `proxy ${r.status}` });
  } catch (e) { return sendJson(res, { chats: {}, at: Date.now(), error: e.message }); }
}


// --- 11/15 係 C: the context settings (GET /m/ctx = sync.py ctx --json) and the Hugging Face read token (/m/hf-token, status only since 11/17) ---
// The token lives in this app's own place (SYNC_HOME\hf, given to huggingface_hub as HF_HOME); the PC's own login is not
// used or read. It goes to models/model_dl.py on its standard input, never in a command line, a log or an answer.
async function ctxRoute(req, res) {
  if (!LAUNCHER) return sendJson(res, { ok: false, error: "この中継は起動の道具から起こされていません" }, 404);
  if (!(await dshCookieOk(req))) { logAccess(req, res); return sendJson(res, { ok: false, auth: false }, 401); }
  logAccess(req, res);
  const r = await launcher(["ctx", "--json"]);
  try { return sendJson(res, { ok: true, ...JSON.parse(r.out) }); } catch { return sendJson(res, { ok: false, error: (r.err || "コンテキストの設定を読めませんでした").trim() }); }
}

// --- 11/16 係 G2: GET /m/strata/ctx = the numbers dsh really runs with (the chat's "where compaction starts") ---
// Read from the two files the launcher writes at every start (nothing is computed here from a table that could drift):
//   SYNC_HOME\run\dsh-ctx.patch.yml                         headroomTokens and thresholdRatio of compaction-basic (and the summary's maxTokens)
//   SYNC_HOME\dsh-home\profiles\web\cordis.patch.yml        each model's contextWindow and maxTokens (the reply limit)
// compact_at = min(window * thresholdRatio, window - maxTokens - headroom) (dsh-compaction-basic's rule), also given per model.
// The page asks when it opens a conversation and when the sheet opens; a changed setting shows after the next start.
// DSH_CTX_PATCH and DSH_PROFILE_PATCH move the two files (only for trying). Without them and without SYNC_HOME: ok false (the page
// then keeps its own estimate).
const CTX_PATCH = process.env.DSH_CTX_PATCH || (process.env.SYNC_HOME ? path.join(process.env.SYNC_HOME, "run", "dsh-ctx.patch.yml") : "");
const PROFILE_PATCH = process.env.DSH_PROFILE_PATCH || (process.env.SYNC_HOME ? path.join(process.env.SYNC_HOME, "dsh-home", "profiles", "web", "cordis.patch.yml") : "");
function readCtxNumbers() {
  if (!CTX_PATCH || !PROFILE_PATCH) return null;
  let a, b;
  try { a = fs.readFileSync(CTX_PATCH, "utf8"); b = fs.readFileSync(PROFILE_PATCH, "utf8"); } catch { return null; }
  const num = (re, t) => { const m = re.exec(t); return m ? Number(m[1]) : null; };
  const headroom = num(/^\s*headroomTokens:\s*(\d+)/m, a);
  const ratio = num(/^\s*thresholdRatio:\s*([0-9.]+)/m, a);
  const summary = num(/^\s*maxTokens:\s*(\d+)/m, a);
  const models = {};
  let cur = null;   // the model entry being read (a "- id: strata-…" line up to the next "- id:" line)
  for (const line of b.split(/\r?\n/)) {
    const idm = /^\s*-\s+id:\s*(\S+)\s*$/.exec(line);
    if (idm) { cur = /^strata-/.test(idm[1]) ? (models[idm[1]] = { context: null, max_tokens: null }) : null; continue; }
    if (!cur) continue;
    const w = /^\s*contextWindow:\s*(\d+)/.exec(line);
    const t = /^\s*maxTokens:\s*(\d+)/.exec(line);
    if (w) cur.context = Number(w[1]);
    if (t) cur.max_tokens = Number(t[1]);
  }
  for (const id of Object.keys(models)) if (!models[id].context || !models[id].max_tokens) delete models[id];
  const ids = Object.keys(models);
  if (headroom == null || ratio == null || !ids.length) return null;
  const at = (c, mt) => Math.max(0, Math.floor(Math.min(c * ratio, c - mt - headroom)));
  for (const id of ids) models[id].compact_at = at(models[id].context, models[id].max_tokens);
  const f = models[ids[0]];
  return { ok: true, context: f.context, max_tokens: f.max_tokens, headroom, threshold_ratio: ratio, summary_max: summary, compact_at: f.compact_at, models,
    updated: Math.max(fs.statSync(CTX_PATCH).mtimeMs, fs.statSync(PROFILE_PATCH).mtimeMs) };
}
async function strataCtxRoute(req, res) {
  if (!(await dshCookieOk(req))) { logAccess(req, res); return sendJson(res, { ok: false, auth: false }, 401); }
  const v = readCtxNumbers();
  return sendJson(res, v || { ok: false, error: "no ctx numbers" });
}

function hfTokenTool(args, input) {
  return findPython(readCatalog()).then((py) => new Promise((resolve) => {
    const env = { ...process.env, PYTHONIOENCODING: "utf-8" };
    for (const k of ["HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HF_TOKEN_PATH", "HF_STORED_TOKENS_PATH"]) delete env[k];
    const c = spawn(py, ["-X", "utf8", MODELS_DL, "token", ...args, "--hf-home", HF_APP_HOME, ...(MODELS_HF_ENDPOINT ? ["--endpoint", MODELS_HF_ENDPOINT] : [])],
      { stdio: ["pipe", "pipe", "ignore"], windowsHide: true, env });
    let out = "";
    const t = setTimeout(() => c.kill(), 60000);
    c.stdout.on("data", (b) => { if (out.length < 4096) out += b; });
    c.on("error", () => { clearTimeout(t); resolve({ ok: false, error: "トークンの道具を起こせませんでした" }); });
    c.on("close", () => {
      clearTimeout(t);
      try { resolve(JSON.parse(out.trim().split("\n").pop())); } catch { resolve({ ok: false, error: "トークンの道具が答えませんでした" }); }
    });
    c.stdin.end(input ? `${input}\n` : "");
  }), (e) => ({ ok: false, error: e.message }));
}

// 11/17 W1 (C): the token field is gone from the page, so the relay no longer sets or clears it (POST is refused; 404).
// Only the status stays (GET: whether a token is saved). A token is put in from a terminal (model_dl.py token set --hf-home <SYNC_HOME>/hf).
async function hfTokenRoute(req, res) {
  if (!(await dshCookieOk(req))) { logAccess(req, res); return sendJson(res, { ok: false, auth: false }, 401); }
  if (!HF_APP_HOME) return sendJson(res, { ok: true, available: false, set: false });
  const r = await hfTokenTool(["status"]);
  return sendJson(res, { ok: !!r.ok, available: true, set: !!r.set, ...(r.ok ? {} : { error: r.error }) });
}


// --- 11/15 係 C env: whether this PC can run Strata (GET /m/env = sync.py env --json). Keys and values only; the page words them. ---
async function envRoute(req, res) {
  if (!LAUNCHER) return sendJson(res, { ok: false, error: "この中継は起動の道具から起こされていません" }, 404);
  if (!(await dshCookieOk(req))) { logAccess(req, res); return sendJson(res, { ok: false, auth: false }, 401); }
  logAccess(req, res);
  const r = await launcher(["env", "--json"]);
  let d;
  try { d = JSON.parse(r.out); } catch { return sendJson(res, { ok: false, error: (r.err || "対応環境を調べられませんでした").trim() }); }
  const pick = (it) => Object.fromEntries(["key", "gpu", "driver", "need", "vram_gib", "ram_gib"].filter((k) => it && it[k] != null).map((k) => [k, it[k]]));
  const blockers = (d.blockers || []).map(pick);
  const gpu_choices = Array.isArray(d.gpu_choices) ? d.gpu_choices : [];
  return sendJson(res, { ok: true, supported: !blockers.length, blockers, warnings: (d.warnings || []).map(pick), gpu_choices });
}

// --- 0.3.1 P2-1: Workspace folder picker (native OS dialog on localhost + cross-platform /api/fs/list fallback) ---
function listWinDrives() {
  const roots = [];
  for (let c = 65; c <= 90; c++) {
    const drive = `${String.fromCharCode(c)}:\\`;
    try {
      if (fs.existsSync(drive)) roots.push({ name: drive, path: drive });
    } catch { /* unreadable drive */ }
  }
  return roots;
}
async function fsListRoute(req, res, url) {
  if (!(await dshCookieOk(req))) { logAccess(req, res); return sendJson(res, { ok: false, auth: false }, 401); }
  const home = os.homedir();
  const raw = String(url.searchParams.get("path") || "").trim();
  const showHidden = url.searchParams.get("hidden") === "1";
  if (!raw && process.platform === "win32") {
    return sendJson(res, { ok: true, path: "", parent: null, home, roots: true, dirs: listWinDrives(), truncated: false });
  }
  const target = path.resolve(raw || home || "/");
  let st;
  try { st = fs.statSync(target); } catch (e) {
    return sendJson(res, { ok: false, error: `フォルダーを開けません（${e.code || e.message}）` }, 400);
  }
  if (!st.isDirectory()) return sendJson(res, { ok: false, error: "指定されたパスはフォルダーではありません" }, 400);
  let dirents;
  try { dirents = fs.readdirSync(target, { withFileTypes: true }); } catch (e) {
    return sendJson(res, { ok: false, error: `フォルダー一覧を読めません（${e.code || e.message}）` }, 403);
  }
  const SKIP_WIN = new Set(["$recycle.bin", "system volume information", "recovery", "msocache"]);
  const dirs = [];
  for (const d of dirents) {
    if (!showHidden && d.name.startsWith(".")) continue;
    if (process.platform === "win32" && SKIP_WIN.has(d.name.toLowerCase())) continue;
    let isDir = d.isDirectory();
    if (!isDir && d.isSymbolicLink()) {
      try { isDir = fs.statSync(path.join(target, d.name)).isDirectory(); } catch { isDir = false; }
    }
    if (isDir) dirs.push({ name: d.name, path: path.join(target, d.name) });
  }
  dirs.sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" }));
  const truncated = dirs.length > 500;
  const sliced = truncated ? dirs.slice(0, 500) : dirs;
  const parsed = path.parse(target);
  const atRoot = target === parsed.root;
  const parent = atRoot ? (process.platform === "win32" ? "" : null) : path.dirname(target);
  return sendJson(res, { ok: true, path: target, parent, home, roots: false, dirs: sliced, truncated });
}
function runNativeFolderPicker(initialPath = "") {
  const mode = String(process.env.DSH_PICKER_MODE || "").trim().toLowerCase();
  if (mode === "fallback" || mode === "off") return Promise.resolve({ ok: false, fallback: "browse", reason: "disabled" });
  const init = initialPath && fs.existsSync(initialPath) ? path.resolve(initialPath) : "";
  if (process.platform === "win32") {
    const ps = [
      "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8",
      "Add-Type -AssemblyName System.Windows.Forms | Out-Null",
      "$f = New-Object System.Windows.Forms.Form",
      "$f.TopMost = $true; $f.StartPosition = 'CenterScreen'; $f.Width = 0; $f.Height = 0",
      "$d = New-Object System.Windows.Forms.FolderBrowserDialog",
      "$d.ShowNewFolderButton = $true",
      "$d.Description = 'Sync-Strata Workspace Folder'",
      "if ($env:SYNC_PICK_INIT -and (Test-Path -LiteralPath $env:SYNC_PICK_INIT)) { $d.SelectedPath = $env:SYNC_PICK_INIT }",
      "$res = $d.ShowDialog($f)",
      "$f.Dispose()",
      "if ($res -eq [System.Windows.Forms.DialogResult]::OK -and $d.SelectedPath) { [Console]::Out.Write($d.SelectedPath) } else { exit 2 }",
    ].join("; ");
    return new Promise((resolve) => {
      execFile("powershell.exe", ["-NoProfile", "-STA", "-Command", ps],
        { windowsHide: true, timeout: 120000, env: { ...process.env, SYNC_PICK_INIT: init } },
        (err, out) => {
          const picked = String(out || "").trim();
          if (!err && picked) return resolve({ ok: true, path: picked });
          if (err && err.code === 2) return resolve({ ok: false, cancelled: true });
          return resolve({ ok: false, fallback: "browse", reason: (err && err.code) || "picker_failed" });
        });
    });
  }
  if (process.platform === "darwin") {
    return new Promise((resolve) => {
      execFile("osascript", ["-e", 'POSIX path of (choose folder with prompt "Select Workspace Folder")'], { timeout: 120000 }, (err, out) => {
        const picked = String(out || "").trim().replace(/\/+$/, "") || "/";
        if (!err && String(out || "").trim()) return resolve({ ok: true, path: picked });
        if (err && /User canceled|-128/i.test(String(err.message || ""))) return resolve({ ok: false, cancelled: true });
        return resolve({ ok: false, fallback: "browse", reason: "osascript_failed" });
      });
    });
  }
  // Linux: try zenity, then kdialog; if headless / neither installed, fall back to built-in /api/fs/list browser
  if (!process.env.DISPLAY && !process.env.WAYLAND_DISPLAY) {
    return Promise.resolve({ ok: false, fallback: "browse", reason: "no_display" });
  }
  const tryCmd = (cmd, args) => new Promise((resolve) => {
    execFile(cmd, args, { timeout: 120000 }, (err, out) => {
      const picked = String(out || "").trim();
      if (!err && picked) return resolve({ ok: true, path: picked });
      if (err && err.code === "ENOENT") return resolve(null);
      if (err && err.code === 1) return resolve({ ok: false, cancelled: true });
      return resolve(null);
    });
  });
  return (async () => {
    const zArgs = ["--file-selection", "--directory", ...(init ? [`--filename=${init}/`] : [])];
    const r1 = await tryCmd("zenity", zArgs);
    if (r1) return r1;
    const r2 = await tryCmd("kdialog", ["--getexistingdirectory", init || os.homedir()]);
    if (r2) return r2;
    return { ok: false, fallback: "browse", reason: "no_gui_picker" };
  })();
}
async function workspacePickRoute(req, res) {
  if (!(await dshLoggedIn(req))) return sendJson(res, { ok: false, error: "dsh にログインしていません" }, 403);
  logAccess(req, res);
  if (!isPcRequest(req)) return sendJson(res, { ok: false, fallback: "browse", reason: "remote" });
  let body = {};
  try { const raw = await readBody(req); if (raw) body = JSON.parse(raw); } catch { /* ignore */ }
  const initialPath = body && typeof body.initialPath === "string" ? body.initialPath.trim() : "";
  const out = await runNativeFolderPicker(initialPath);
  return sendJson(res, out);
}

// --- 0.3.1 P2-7: Proxy active/queued inspection & force-cancel (+ best-effort dsh session/cancel) ---
async function proxyActiveRoute(req, res) {
  if (!(await dshCookieOk(req))) { logAccess(req, res); return sendJson(res, { ok: false, auth: false, active: [], queued: [] }, 401); }
  if (!PROXY_URL) return sendJson(res, { ok: true, active: [], queued: [] });
  try {
    const r = await fetch(`${PROXY_URL}/proxy/active`, { signal: AbortSignal.timeout(3000) });
    if (!r.ok) return sendJson(res, { ok: false, active: [], queued: [], error: `proxy ${r.status}` });
    return sendJson(res, await r.json());
  } catch (e) {
    return sendJson(res, { ok: false, active: [], queued: [], error: e.message });
  }
}
function cancelDshSessionBestEffort(req, sessionId) {
  if (!sessionId || typeof sessionId !== "string") return Promise.resolve(false);
  const payload = Buffer.from(JSON.stringify({
    type: "client-request",
    rpcId: crypto.randomUUID(),
    method: "session/cancel",
    payload: { args: { request: { sessionId } } },
  }), "utf8");
  return new Promise((resolve) => {
    const q = http.request({
      ...DSH, method: "POST", path: "/api/session/cancel", timeout: 2500,
      headers: {
        host: req.headers.host || "",
        cookie: req.headers.cookie || "",
        "content-type": "application/json",
        "content-length": payload.length,
      },
    }, (r) => { r.resume(); resolve(r.statusCode === 200); });
    q.on("timeout", () => { q.destroy(); resolve(false); });
    q.on("error", () => resolve(false));
    q.end(payload);
  });
}
async function proxyCancelRoute(req, res) {
  if (!(await dshLoggedIn(req))) return sendJson(res, { ok: false, error: "dsh にログインしていません" }, 403);
  logAccess(req, res);
  let body = {};
  try { const raw = await readBody(req); if (raw) body = JSON.parse(raw); } catch {
    return sendJson(res, { ok: false, error: "invalid JSON" }, 400);
  }
  let proxyRes = { ok: true, cancelled: [], active_remaining: 0, queued_remaining: 0 };
  if (PROXY_URL) {
    try {
      const r = await fetch(`${PROXY_URL}/proxy/cancel`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(5000),
      });
      proxyRes = await r.json().catch(() => ({ ok: r.ok, cancelled: [] }));
      if (!r.ok) return sendJson(res, proxyRes, r.status);
    } catch (e) {
      return sendJson(res, { ok: false, error: `proxy cancel failed: ${e.message}` }, 502);
    }
  }
  const chatIds = new Set();
  if (typeof body.chat === "string" && body.chat) chatIds.add(body.chat);
  if (Array.isArray(body.chats)) for (const c of body.chats) if (typeof c === "string" && c) chatIds.add(c);
  if (Array.isArray(proxyRes.cancelled)) for (const item of proxyRes.cancelled) if (item && item.chat) chatIds.add(item.chat);
  const dshCancelled = [];
  if (chatIds.size) {
    await Promise.all([...chatIds].slice(0, 32).map(async (cid) => {
      if (await cancelDshSessionBestEffort(req, cid)) dshCancelled.push(cid);
    }));
  }
  return sendJson(res, { ...proxyRes, dsh_cancelled: dshCancelled });
}

// --- 11/17 係 W5: how much memory the other apps use (GET /m/sysmem = sync.py mem --json) ---
// RAM, the Windows commit, VRAM, the biggest other apps and Strata's own share, as keys and numbers only; the page words them.
// The page polls it every few seconds while the memory view is open, so an answer is kept for 4 s and one run is shared by
// callers that arrive meanwhile (the probe takes 1-2 s).
const memCache = { at: 0, body: null, pending: null };
async function sysmemRoute(req, res) {
  if (!LAUNCHER) return sendJson(res, { ok: false, error: "この中継は起動の道具から起こされていません" }, 404);
  if (!(await dshCookieOk(req))) { logAccess(req, res); return sendJson(res, { ok: false, auth: false }, 401); }
  if (memCache.body && Date.now() - memCache.at < 4000) return sendJson(res, memCache.body);
  if (!memCache.pending) {
    memCache.pending = launcher(["mem", "--json"], 15000).then((r) => {
      let b;
      try { b = JSON.parse(r.out.trim().split("\n").pop()); } catch { b = { ok: false, error: (r.err || "メモリを調べられませんでした").trim() }; }
      memCache.body = b;
      memCache.at = b && b.ok ? Date.now() : 0;
      return b;
    }).finally(() => { memCache.pending = null; });
  }
  return sendJson(res, await memCache.pending);
}

// --- 11/18 係 W9: updates. GET /m/update = sync.py update check --json (reads the list of new versions, downloads nothing; ?local=1 = no
// network, only the version now); POST /m/update/apply = sync.py update apply --json (starts the updater apart from the app and returns;
// the updater closes everything, this relay included, swaps the changed parts and starts the app again). ---
// "From the PC only": applying closes the app on the PC, so it is refused for a phone (LAN, Tailscale or tunnel), the same fence as lan_remote.
const LOOP_ADDR = /^(127\.\d+\.\d+\.\d+|::1|::ffff:127\.\d+\.\d+\.\d+)$/;
function isPcRequest(req) {
  const host = String(req.headers.host || "").toLowerCase();
  return LOOP_ADDR.test(String(req.socket.remoteAddress || "")) && LOOP_ADDR.test(String(req.socket.localAddress || ""))
    && /^(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$/.test(host) && !req.headers["x-forwarded-for"] && !req.headers["cf-connecting-ip"];
}
const updCache = { at: 0, body: null, pending: null };
// what a phone does not need to see: where on the PC things are (the PC's own page keeps the folders for "put the zip here")
const updView = (b, pc) => { const o = { ...b, pc }; delete o.tool; delete o.app; if (!pc) { delete o.folders; delete o.zip; } return o; };
const lastJsonLine = (s) => { const l = String(s || "").trim().split("\n").reverse().find((x) => x.startsWith("{")); try { return l ? JSON.parse(l) : null; } catch { return null; } };
async function updateCheckRoute(req, res, url) {
  if (!LAUNCHER) return sendJson(res, { ok: false, error: "この中継は起動の道具から起こされていません" }, 404);
  if (!(await dshCookieOk(req))) { logAccess(req, res); return sendJson(res, { ok: false, auth: false }, 401); }
  const local = url.searchParams.get("local") === "1";
  const pc = isPcRequest(req);
  if (!local && updCache.body && Date.now() - updCache.at < 20000) return sendJson(res, updView(updCache.body, pc));
  if (local) {
    const r = await launcher(["update", "check", "--json", "--local"], 20000);
    return sendJson(res, updView(lastJsonLine(r.out) || { ok: false, kind: "old_tool" }, pc));
  }
  if (!updCache.pending) {
    updCache.pending = launcher(["update", "check", "--json"], 90000).then((r) => {
      const b = lastJsonLine(r.out) || { ok: false, kind: "old_tool", detail: (r.err || r.out).trim().split("\n").pop() };   // an old launcher has no "update"
      updCache.body = b;
      updCache.at = b && b.ok ? Date.now() : 0;
      return b;
    }).finally(() => { updCache.pending = null; });
  }
  return sendJson(res, updView(await updCache.pending, pc));
}
async function updateApplyRoute(req, res, url) {
  if (!LAUNCHER) return sendJson(res, { ok: false, error: "この中継は起動の道具から起こされていません" }, 404);
  if (!(await dshLoggedIn(req))) return sendJson(res, { ok: false, error: "dsh にログインしていません" }, 403);
  logAccess(req, res);
  if (!isPcRequest(req)) return sendJson(res, { ok: false, kind: "pc_only", error: "更新は PC の画面から行ってください" }, 403);
  if (job && !job.endedAt) return sendJson(res, { ok: false, kind: "busy", error: "起動か終了の途中です" });
  if (moveWhy("write")) return sendJson(res, { ok: false, kind: "moving", error: MOVE_TEXT.moving });   // 12/19 (P3c; row 8)
  const lang = url.searchParams.get("lang");
  const r = await launcher(["update", "apply", "--json", ...(["ja", "en", "zh"].includes(lang) ? ["--lang", lang] : [])], 20000);
  const d = lastJsonLine(r.out) || { ok: false, kind: "old_tool", error: (r.err || r.out).trim().split("\n").pop() };
  updCache.at = 0;
  return sendJson(res, { ok: !!d.ok, started: !!d.started, window: !!d.window, log: d.log, kind: d.kind, error: d.error || d.detail });
}

async function uninstallRoute(req, res, url, action) {
  if (!LAUNCHER) return sendJson(res, { ok: false, kind: "no_launcher", error: "Launcher is not active" }, 404);
  if (action === "run") {
    if (!(await dshLoggedIn(req))) return sendJson(res, { ok: false, error: "dsh にログインしていません" }, 403);
  } else if (!(await dshCookieOk(req))) {
    logAccess(req, res);
    return sendJson(res, { ok: false, auth: false }, 401);
  }
  logAccess(req, res);
  const pc = isPcRequest(req);
  if (action === "run" && !pc) return sendJson(res, { ok: false, kind: "pc_only", error: "Uninstall can be run from the PC's screen." }, 403);
  if (action === "run") {
    if (removeBusy || patchBusy || (job && !job.endedAt)) return sendJson(res, { ok: false, kind: "busy", error: "Another operation is in progress." });
    if (moveWhy("write")) return sendJson(res, { ok: false, kind: "moving", error: MOVE_TEXT.moving });
  }
  const mode = url.searchParams.get("mode") === "all" ? "--all" : "--keep-data";
  const lang = url.searchParams.get("lang");
  const langArgs = ["ja", "en", "zh"].includes(lang) ? ["--lang", lang] : [];
  const args = action === "run"
    ? ["uninstall", mode, "--yes", "--detach", "--json", ...langArgs]
    : ["uninstall", mode, "--dry-run", "--json", ...langArgs];
  const r = await launcher(args, 30000);
  const d = lastJsonLine(r.out) || { ok: false, kind: "failed", error: (r.err || r.out).trim().split("\n").pop() };
  return sendJson(res, { ...d, pc });
}

const server = http.createServer((req, res) => {
  setBaseHeaders(res);
  const refused = gate(req);
  if (refused) return refuse(req, res, ...refused);
  const url = new URL(req.url, "http://x");
  if (url.pathname === "/m") {
    res.writeHead(301, { location: "/m/" });
    return res.end();
  }
  // 0.3.1 P2-1: intercept workspace folder picker & safe directory browser before proxying /api/* to dsh
  if (url.pathname === "/api/workspace/pick" && req.method === "POST") return workspacePickRoute(req, res);
  if (url.pathname === "/api/fs/list" && req.method === "GET") return fsListRoute(req, res, url);
  if (url.pathname.startsWith("/m/")) {
    const name = url.pathname.slice(3);
    const control = name.match(/^strata\/(guard|start|stop)$/);
    if (control) return strataControl(req, res, control[1]);
    // 11/15: GET /m/models (the list), GET /m/models/progress, POST /m/models/download|cancel|verify?id=<model>
    if (Remote && name.startsWith("remote/")) return Remote.route(req, res, url, name);   // 11/15 係 R: /m/remote/status|pair|claim|apply
    if (Remote && name === "settings" && req.method === "POST") return Remote.settingsGuard(req, res, settingsRoute);   // 11/15 係 R: lan_remote は PC からだけ
    if (name === "settings" && (req.method === "GET" || req.method === "POST")) return settingsRoute(req, res);   // 11/15 app1115
    if (name === "shutdown" && req.method === "POST") return shutdownRoute(req, res, url);
    if (name === "api/proxy/active" && req.method === "GET") return proxyActiveRoute(req, res);   // 0.3.1 P2-7
    if (name === "api/proxy/cancel" && req.method === "POST") return proxyCancelRoute(req, res);   // 0.3.1 P2-7
    if (name === "chat/purge" && req.method === "POST") return chatPurgeRoute(req, res, url);   // 11/27 engine 3 (m1127-gui-delete)
    if (name === "chat/dsh-health" && req.method === "GET") return dshHealthRoute(req, res);   // 12/07 engine 3 (m1207-dsh-guard)
    if (name === "chat/purged" && req.method === "GET") {   // 11/27: the chats deleted, which dsh may still list until it restarts
      return dshCookieOk(req).then((ok) => {
        if (!ok) { logAccess(req, res); return sendJson(res, { ok: false, auth: false }, 401); }
        return sendJson(res, { ok: true, ids: Purge ? Object.keys(Purge.readPurged(STATE_DIR)) : [] });
      });
    }
    if (name === "ctx" && req.method === "GET") return ctxRoute(req, res);   // 11/15 係 C
    if (name === "env" && req.method === "GET") return envRoute(req, res);   // 11/15 係 C env
    if (name === "sysmem" && req.method === "GET") return sysmemRoute(req, res);   // 11/17 係 W5
    if (name === "update" && req.method === "GET") return updateCheckRoute(req, res, url);   // 11/18 係 W9
    if (name === "update/apply" && req.method === "POST") return updateApplyRoute(req, res, url);
    if (name === "uninstall/plan" && req.method === "GET") return uninstallRoute(req, res, url, "plan");
    if (name === "uninstall/run" && req.method === "POST") return uninstallRoute(req, res, url, "run");
    if (name === "hf-token" && req.method === "GET") return hfTokenRoute(req, res);
    if (name === "models/patch" && (req.method === "GET" || req.method === "POST")) return modelsPatchRoute(req, res, url);   // 11/26 engine 3
    if (name === "data" && req.method === "GET") return dataRoute(req, res, url, null);   // 12/19 engine 3 (P3c): the data location
    { const dm = name.match(/^data\/(plan|move|resume|abort|stop|engines)$/); if (dm && req.method === "POST") return dataRoute(req, res, url, dm[1]); }
    const models = name.match(/^models(?:\/(progress|download|cancel|verify|remove-plan|remove))?$/);   // 12/19 (P2c): remove-plan (GET), remove (POST)
    if (models && (models[1] === "download" || models[1] === "cancel" || models[1] === "verify" || models[1] === "remove") === (req.method === "POST")) {
      return modelsRoute(req, res, url, models[1] || null);
    }
    if (req.method !== "GET" && req.method !== "HEAD") return notFound(res);
    if (name === "strata/ctx") return strataCtxRoute(req, res);   // 11/16 係 G2
    if (name === "strata/usage") return strataUsageRoute(req, res, url);   // 11/27 (engine 2)
    if (name === "strata/stops") return strataStopsRoute(req, res, url);   // 0.2.1 #11
    if (name === "strata" || name === "strata/requests" || name === "strata/live") return strataRead(req, res, url, name);   // 12/26: live
    if (name === "version") return sendJson(res, { v: version() });
    if (name === "spec") {   // 11/15: the PC's spec and the recommended tail skip (the same login check as /m/strata)
      return dshCookieOk(req).then(async (ok) => {
        if (!ok) { logAccess(req, res); return sendJson(res, { ok: false, auth: false }, 401); }
        return sendJson(res, await specView());
      });
    }
    logAccess(req, res);
    return serveStatic(req, res, name === "" ? "index.html" : name);
  }
  proxy(req, res);
});

// WebSocket upgrades (dsh's /api/remote.mux): replay the request head to dsh and splice the two sockets.
// 11/14: after the same gate as above (421 / 403 answered on the raw socket, nothing reaches dsh).
server.on("upgrade", (req, socket, head) => {
  socket.on("error", () => socket.destroy());
  const refused = gate(req);
  if (refused) {
    const [code] = refused;
    socket.end(`HTTP/1.1 ${code} ${code === 421 ? "Misdirected Request" : "Forbidden"}\r\nconnection: close\r\ncontent-length: 0\r\n\r\n`);
    return;
  }
  const up = net.connect(DSH.port, DSH.host, () => {
    let text = `${req.method} ${req.url} HTTP/${req.httpVersion}\r\n`;
    for (let i = 0; i < req.rawHeaders.length; i += 2) text += `${req.rawHeaders[i]}: ${req.rawHeaders[i + 1]}\r\n`;
    up.write(text + "\r\n");
    if (head.length) up.write(head);
    up.pipe(socket);
    socket.pipe(up);
  });
  up.on("error", () => socket.destroy());
  socket.on("error", () => up.destroy());
});

// A second start (the port is already taken, usually by this same server) ends with a note instead of a stack trace.
server.on("error", (e) => {
  if (e.code !== "EADDRINUSE") throw e;
  console.log(`ポート ${PORT} はもう使われています．スマホ用の中継はすでに動いているので，この窓は閉じて大丈夫です．`);
  process.exit(0);
});

specInitP = specView().catch(() => null);   // 11/15: the model list needs the VRAM size and backend/vision availability
server.listen(PORT, "127.0.0.1", () => {
  console.log(`dsh mobile: http://127.0.0.1:${PORT}/m/ -> dsh web at ${DSH.host}:${DSH.port}`);
  console.log(ALLOWED.names.size
    ? `dsh mobile: 受け付ける名前: loopback と ${[...ALLOWED.names].join(", ")}（${ALLOWED.from}）`
    : "dsh mobile: 公開名の設定（DSH_MOBILE_ALLOWED_HOSTS か allowed-hosts.txt）が無いので，loopback の名前だけを受け付けます");
  try { if (Remote) Remote.start({ server, port: PORT, allowed: ALLOWED.names, dshCookieOk, sendJson, logAccess, dsh: DSH }); } catch (e) { console.log(`dsh mobile: スマホの接続を始められません（${e.message}）`); }   // 11/15 係 R
  loadRequests();
  strataLoop();
  // 11/17 W1 (E): a list left from before the app was closed goes on (a half-fetched file continues where it stopped)
  queueTick().catch(() => {});
  setInterval(() => queueTick().catch(() => {}), 5000).unref();
});
