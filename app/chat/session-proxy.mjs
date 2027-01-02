// Pack copy (11/15 S2): made by s2/make_chat_pack.py from session-proxy.mjs; only the author's-PC default of SESSION_DIR is changed.
// Strata session proxy (2026-10-22): DeepSeek Harness -> 127.0.0.1:8081 (this) -> Strata 127.0.0.1:8080.
//
// Strata holds one conversation at a time. When dsh runs several sessions at once, every switch makes Strata read the
// other session's history again from its system prompt (10/22 17:42-17:58: 4 sessions, 24 switches, 324K of the 486K
// prompt tokens read again, about 400 s). Strata can save the conversation it holds to a file and restore one
// (POST /slots/0?action=save|restore, the config's "slot_save_path"), but dsh never asks it to. This proxy does:
//  - chat requests (POST .../chat/completions) go to Strata one at a time, in the order they came;
//  - before one that does not continue the conversation Strata holds, that conversation is saved to a file (when it is
//    long enough), and when a saved conversation is the start of the request, it is restored first, so Strata reads
//    only the request's new tail;
//  - anything else (models, health, metrics, Strata's own page) passes straight through.
// A conversation is recognised by its messages: the tool list and each message are hashed in order, and a saved file
// belongs to the requests whose hashes start with the ones it was saved after.
// Any failure (Strata started without slot_save_path, a refusal for lack of RAM, a file from another configuration)
// falls back to sending the request as it is, so it is never worse than talking to Strata directly.
//
// Log: session-proxy.log beside this file (one line per request and per save/restore). State: GET /proxy/status.
// Settings (env): PROXY_PORT 8081, STRATA_URL http://127.0.0.1:8080, SESSION_DIR <beside this file>\sessions (must be the
// config's slot_save_path), MIN_SAVE_TOKENS 3000, MAX_FILES 16, MAX_GIB 24, CAP_LARGEST 0 and CAP_FREE_FLOOR_GIB 10 (11/27), PROXY_LOG,
// PROXY_ALLOWED_HOSTS (11/14: Host names allowed besides loopback; empty by default, see refusal()).
//
// 11/18 W11 (head warm-up): the launcher warms Strata with dsh's real head so that the first chat after a start does not read the
// whole head (system prompt and tool list, ~7K tokens, about a minute on a slow PC).
//  - Head record: when WARM_HEAD_FILE is set, the head of dsh's chat requests (the leading system/developer messages, the tool list
//    and the arguments that shape the prompt; never a user or assistant message) is written to that file, only when a new head
//    appears, the most used head changes, or a head's count reaches a power of two. At most MAX_HEADS (4) heads are kept.
//  - Warm-up request: a POST .../chat/completions with the header "x-sync-warm: 1" is answered 202 at once and queued like any other
//    request (the real requests that come meanwhile wait their turn). The proxy does not save or restore around it, forgets what
//    Strata holds afterwards, and does not count it as a head. A queued warm-up is dropped, and a running one is cancelled, when a
//    real request with another head arrives (the warm-up would only delay it). GET /proxy/status has "warm_head": true.
//
// 11/13 (Linux): a request that continues what this proxy last saw Strata hold is sent as "continues" only when Strata's
// last request (/metrics) is still the one this proxy sent. Before, prepare() trusted it without asking, so after a
// Strata restart (stop-strata saves the conversation first) or a request sent to Strata directly, the next turn was read
// from token 0 (11/13 15:17: 80,015 tokens, 47 s) instead of restoring its file. Changed: the start of prepare() only.
//
// 11/27 (0.2.0, engine 3; found in 本人's daily use): a switch saves what Strata holds before it restores the file it chose, and the
// save's prune (over MAX_GIB, the oldest used first) dropped that chosen file whenever the two did not fit (the log of 11/27
// 1:03-2:40, cap 2.94 GiB and files of 1.5-2.2 GiB: 57 times "dropped X" then "restore refused: 404 no saved session named X",
// each time the whole 130-150K tokens read again, 88-163 s).  Now prune() never drops the file being restored nor the one just saved (the total
// may stay over the cap until the next save), and the cap may grow with the files: see capBytes().
//
// 12/15 (0.2.2 #1, engine 3; draft-cvec-cache-1215, the author's decision 15:4x through the manager 15:52): Strata binds a saved
// conversation to its model and its resolved settings - the loaded control vector ("fewer refusals") among them (generate.cpp's config
// fingerprint) - and refuses it under other ones (400 "... fingerprint differs").  This proxy then dropped the file, so each switch of
// "fewer refusals" dropped the files of the other side (12/15 13:46-14:13, four files), and a long chat was read again from the start,
// its pictures too, with nothing on the screen (a 157-message chat with 12 pictures: 91 s).  Now:
//  (a) each file carries the key it was read under (ck: the launcher's engine identity, which now has the control vector, and the model's
//      name).  A file is a candidate under its own key only, and a refusal for a fingerprint keeps the file (not tried again under that
//      key): put the settings back and it is used again.  The 16 files, the cap, the 2 days and the one long file are as before (the oldest
//      used goes first, whatever its key).  SESSION_KEEP_BY_KEY=0, or no engine identity (HEAD_FILE_PERSIST=0, no launcher): as before.
//  (b) a request read again from the start because its file was refused or is of other settings says so in GET /proxy/current ("reread":
//      {why, tokens, images}); the chat page shows it on the answer being written.  Nothing goes into the stream or the chat's record.
//  (d) the log line of a request Strata did not record (the client left during the reading) no longer shows the numbers of the one
//      before it (a refused restore set lastId to null, and after() then took Strata's last request for this one).
import crypto from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { Writable } from "node:stream";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const PORT = Number(process.env.PROXY_PORT || 8081);
const UPSTREAM = new URL(process.env.STRATA_URL || "http://127.0.0.1:8080");
const DIR = process.env.SESSION_DIR || path.join(HERE, "sessions"); // pack copy: the launcher passes SESSION_DIR
const LOG = process.env.PROXY_LOG || path.join(HERE, "session-proxy.log");
const MIN_SAVE_TOKENS = Number(process.env.MIN_SAVE_TOKENS || 3000);
const MAX_FILES = Number(process.env.MAX_FILES || 16);
const MAX_BYTES = Number(process.env.MAX_GIB || 24) * 2 ** 30;
// 11/27: with CAP_LARGEST N (> 0; the launcher passes 6, 本人's decision 3:0x, when the setting sessions_max_gib is auto) MAX_GIB is only the least the cap
// is: the cap grows to N times the largest file kept now (one long agent chat is 1.5-2.2 GiB at 110-160K tokens, and the main chat
// and its subagents take turns), as far as the drive keeps CAP_FREE_FLOOR_GIB (10, the launcher's line under which no file is
// written) free.  Without CAP_LARGEST (the setting has a value, or no launcher) MAX_GIB is the cap, as before.
const CAP_LARGEST = Number(process.env.CAP_LARGEST || 0);
const CAP_FREE_FLOOR = Number(process.env.CAP_FREE_FLOOR_GIB || 10) * 2 ** 30;
// 0.3.1 P1-6 (GH#26): defer synchronous SSD saves on RAM-parkable multi-agent switches; flush periodically / on idle / on clean shutdown.
const SSD_FLUSH_INTERVAL_MS = Math.max(0, Number(process.env.SSD_FLUSH_INTERVAL_MS ?? 300000));
const SSD_IDLE_FLUSH_MS = Math.max(0, Number(process.env.SSD_IDLE_FLUSH_MS ?? 30000));
// 0.3.1 P1-9: fast save-live grace timeout + drain hold window so shutdown never hangs 120s or lets queued turns race in.
const SAVE_LIVE_GRACE_MS = Math.max(0, Math.min(120000, Number(process.env.SAVE_LIVE_GRACE_MS ?? 8000)));
const SAVE_LIVE_CANCEL_WAIT_MS = Math.max(500, Math.min(15000, Number(process.env.SAVE_LIVE_CANCEL_WAIT_MS ?? 2500)));
const SAVE_LIVE_DRAIN_HOLD_MS = Math.max(0, Math.min(30000, Number(process.env.SAVE_LIVE_DRAIN_HOLD_MS ?? 3000)));
// 0.3.1 P1-10: startup warm-up gate max duration (bounds how long held requests wait for launcher boot + warm/warm-head).
const WARM_GATE_DEFAULT_MS = Math.max(1000, Math.min(300000, Number(process.env.WARM_GATE_MS ?? 180000)));
// 0.3.1 P1-8: unified file-size + CAP_FREE_FLOOR (10 GiB) + total-cache-budget LRU eviction replaces the hardcoded 1-long-file cap.
const LONG_TOKENS = Number(process.env.LONG_TOKENS || 262144);
const LONG_BYTES_PER_TOKEN = 10240;
const LONG_REF_MIN_TOKENS = 16384;
const SETTINGS_FILE = process.env.SYNC_SETTINGS_FILE || "";
function longSave() {
  if (process.env.LONG_SAVE_ONCE === "1") return process.env.LONG_SAVE === "one" ? "one" : "off";
  if (SETTINGS_FILE) {
    try {
      const v = JSON.parse(fs.readFileSync(SETTINGS_FILE, "utf8").replace(/^﻿/, "")).long_sessions;
      if (v != null) return v === "one" ? "one" : "off";
    } catch { /* no settings file: the start's value */ }
  }
  return process.env.LONG_SAVE === "one" ? "one" : "off";
}
// 12/22 GH#26 + 0.3.1 P1-6: RAM conversation cache priority mode (auto | ssd | ram-only), hot-reloaded from settings.json.
const normRamMode = (v) => (v === "ssd" || v === "ssd-only" ? "ssd" : v === "ram-only" ? "ram-only" : "auto");
function ramCacheMode() {
  if (process.env.RAM_CACHE_MODE_ONCE === "1") return normRamMode(process.env.RAM_CACHE_MODE);
  if (SETTINGS_FILE) {
    try {
      const v = JSON.parse(fs.readFileSync(SETTINGS_FILE, "utf8").replace(/^\uFEFF/, "")).session_cache_mode;
      if (v != null) return normRamMode(v);
    } catch { /* no settings file: env/default */ }
  }
  return normRamMode(process.env.RAM_CACHE_MODE);
}
const RAM_BYTES_PER_TOKEN = Number(process.env.RAM_BYTES_PER_TOKEN || 14336);   // conservative 14 KiB/tok fallback when engine bytes unknown
const isLong = (tokens) => (tokens || 0) > LONG_TOKENS;
const MAX_AGE_MS = 2 * 24 * 3600e3;
const ROOT_RESTORE = process.env.ROOT_RESTORE !== "0";   // 11/9: a new chat restores a file for its system prompt (prepare)
const INDEX = path.join(DIR, "index.json");
const WARM_HEAD = process.env.WARM_HEAD_FILE || "";   // 11/18 W11: empty = the head is not recorded
const MAX_HEADS = 4;
// 12/10 engine 3 (the author's decision 09:0x: the fix that brings the first read to about 100 tokens goes into 0.2.0; engine 2's dsh-first-msgs-pin-e2-1209.md plan P1
// and plan-read100-e2-1210.md (A); the manager 09:09): dsh puts the user's first text second and appends, between it and the first
// answer, the workspace instructions (AGENTS.md ...), the runtime context and the skill catalog.  The instructions and the catalog are
// the same in every chat of a workspace, but behind the user's text nothing of them could be reused.  They are moved to right after
// the system message(s), into the head (headOf), so the head's pin (fix 3) reaches past them: a new chat then reads the runtime
// context + its own text (~120 tokens) instead of ~1,000.  Only chats that start after this proxy (their first request has no answer:
// recorded by chat id in HEAD_MOVED_FILE, so a chat begun before keeps its order and is never read again because of the move);
// a request without a chat id is moved only when it has no answer yet (its own first turn).  HEAD_MOVE_REMINDERS=0: none is moved
// and every request goes on byte for byte as before.  The two are found by dsh's fixed first words (a newer dsh that words them
// otherwise is simply not moved: the log line says "moved 0").
const MOVE_REMINDERS = process.env.HEAD_MOVE_REMINDERS !== "0";
const MOVE_PREFIXES = ["<system-reminder>\nThe following workspace instructions may be relevant",
  "<system-reminder>\nA skill is a reusable set of task-specific instructions."];
const MOVED_FILE = process.env.HEAD_MOVED_FILE || (WARM_HEAD ? path.join(path.dirname(WARM_HEAD), "head-moved-chats.json") : "");
// 12/10 (the person's しおり: the head files below).  Here, before MOVED_MAX, only so that the (A) tests' cut of this block defines it too.
const HEAD_FILE_KEEP = process.env.HEAD_FILE_KEEP !== "0";
// 15:4x (the warm-up by model, item 3; F3 of engine 1 15:44): see the head record below; here for the same reason as HEAD_FILE_KEEP
const WARM_BY_MODEL = process.env.HEAD_WARM_BY_MODEL !== "0";
// 15:5x (item 1: head files across runs; see "head files across runs" below)
const HEAD_FILE_PERSIST = process.env.HEAD_FILE_PERSIST !== "0";
// 19:4x (the 3080 slot, the manager 19:42): the launcher's warm-up served from a head file instead of being read - off unless "1".  Off,
// the warm-up is read at each start as before (the head files still cross runs: no head-only request when the head has one, old chats and
// other models' heads from them); "1": a471b595's way.  Why off: the first chat after a served warm-up read its ~140 tokens slower
// (Sync-S 3.8 s against 0.9 s, Melc-L 1.0 s against 0.4-0.5 s) - the engine had read no long context in that run yet (a guess)
const HEAD_WARM_FROM_FILE = process.env.HEAD_WARM_FROM_FILE === "1";
// 16:1x (item 2: the other efforts' heads read in the background; see that section)
const HEAD_EFFORT_PREFETCH = process.env.HEAD_EFFORT_PREFETCH !== "0";
const FORK_PIN_QUEUE = process.env.FORK_PIN_QUEUE !== "0";   // 0.3.0-beta.5.3 (E2-B53-3): pin shared prefix for queued forked siblings
const HEAD_DECODE_PREWARM = process.env.HEAD_DECODE_PREWARM !== "0" && process.env.SYNC_HEAD_DECODE_PREWARM !== "0";   // 0.3.0-beta.5.5 (E2-B55-1): startup Japanese decode prewarm
const HEAD_DECODE_PREWARM_TOKENS = Math.max(16, Math.min(128, Number(process.env.SYNC_HEAD_DECODE_PREWARM_TOKENS || process.env.HEAD_DECODE_PREWARM_TOKENS || 64) || 64));
const HEAD_DECODE_PREWARM_TIMEOUT_MS = Math.max(30000, Math.min(300000, Number(process.env.SYNC_HEAD_DECODE_PREWARM_TIMEOUT_MS || process.env.HEAD_DECODE_PREWARM_TIMEOUT_MS || 120000) || 120000));   // 0.3.0 Patch Set 31 (D48-1)
// (the engine's identity, read here so that the warm-up's body in chat() can ask it; see "head files across runs")
const HEAD_ENGINE_ID_FILE = process.env.HEAD_ENGINE_ID_FILE || "";
let eidMtime = -1, eidCache = "";
function engineId() {
  if (HEAD_ENGINE_ID_FILE) {
    try {
      const m = fs.statSync(HEAD_ENGINE_ID_FILE).mtimeMs;
      if (m !== eidMtime) { eidMtime = m; eidCache = fs.readFileSync(HEAD_ENGINE_ID_FILE, "utf8").split(/\r?\n/)[0].replace(/[\x00-\x1f]/g, "").trim().slice(0, 400); }   // 12/26: 400 (was 200): the weights' and the exe's hashes are in it
      return eidCache;
    } catch { eidMtime = -1; eidCache = ""; }
  }
  return (process.env.HEAD_ENGINE_ID || "").slice(0, 400);
}
// 12/18 engine 3 (Balt-M; the owner 12/18 09:50: its GUI efforts are Low, High and Max): dsh's effort ids as the running model names
// them, e.g. {"medium": "high", "high": "max"}.  The launcher writes run\effort-map.json ({"model", "map"}; {} = as sent) when it
// names the model (write_head_name); read when the file changes.  Only dsh's requests (model strata-rN) are mapped: an API client's
// "high" stays high.  EFFORT_MAP_FILE unset or no file: nothing is mapped (as before)
const EFFORT_MAP_FILE = process.env.EFFORT_MAP_FILE || "";
let emMtime = -1, emCache = {}, emModel = "", emEfforts = null;
function effortMap() {
  if (!EFFORT_MAP_FILE) return {};
  try {
    const m = fs.statSync(EFFORT_MAP_FILE).mtimeMs;
    if (m !== emMtime) {
      const j = JSON.parse(fs.readFileSync(EFFORT_MAP_FILE, "utf8"));
      const map = j && j.map && typeof j.map === "object" ? j.map : {};
      emCache = Object.fromEntries(Object.entries(map).filter(([k, v]) => /^[a-z]{1,16}$/.test(k) && typeof v === "string" && /^[a-z]{1,16}$/.test(v)));
      emModel = j && typeof j.model === "string" ? j.model : "";
      emEfforts = j && Array.isArray(j.efforts) ? j.efforts.filter((x) => typeof x === "string" && /^[a-z]{1,16}$/.test(x)) : null;
      emMtime = m;
    }
  } catch { emMtime = -1; emCache = {}; emModel = ""; emEfforts = null; }
  return emCache;
}
// b (engine 2 small 1): the efforts the launcher wrote for the model it named, when mid (the head's model name, "<base> <name>") is that
// model - the effort prefetch's list for a model the table below does not know (Balt-M: its base name is not fixed yet)
function mapModelEfforts(mid) {
  effortMap();
  const s = String(mid || "");
  return emModel && emEfforts && emEfforts.length && (s === emModel || s.endsWith(" " + emModel)) ? emEfforts : null;
}
// a copy of j with its effort (reasoning_effort, chat_template_kwargs.reasoning_effort) mapped; j itself when nothing changes
function mappedEffortBody(j, map) {
  if (!j || !map || !Object.keys(map).length) return j;
  let out = j;
  if (typeof j.reasoning_effort === "string" && map[j.reasoning_effort]) out = { ...out, reasoning_effort: map[j.reasoning_effort] };
  const c = j.chat_template_kwargs;
  if (c && typeof c === "object" && typeof c.reasoning_effort === "string" && map[c.reasoning_effort]) {
    out = { ...out, chat_template_kwargs: { ...c, reasoning_effort: map[c.reasoning_effort] } };
  }
  // c (the owner 12/18 10:07): an Off said as enable_thinking false goes as the map's none too (the model has no off).  d (engine 2's
  // small 1): enable_thinking false wins over any effort, as serve reads it (mistral5_dialect.template_kwargs): it goes as map.none
  const c2 = j.chat_template_kwargs;
  if (map.none && c2 && typeof c2 === "object" && c2.enable_thinking === false) {
    const { enable_thinking, ...rest } = c2;
    if (typeof rest.reasoning_effort === "string") rest.reasoning_effort = map.none;
    out = { ...out, chat_template_kwargs: rest, reasoning_effort: map.none };
  }
  return out;
}
const MOVED_MAX = 2000;
// 11/18 W11: dsh writes "powered by the strata-rN model" into its system message (N = the model name's rank).  When HEAD_MODEL_NAME is
// set (the launcher passes the loaded model's name), that phrase is replaced by the fixed name before the request goes to Strata, so
// the head of every rank is the same text and one head checkpoint serves all of them.  The model field (strata-rN -> tail_skip) is
// not touched.  The name is read, per request, from the first line of HEAD_MODEL_NAME_FILE (the launcher writes it at every start,
// so a model switch is followed without restarting this proxy; re-read only when the file's mtime changes); without that file
// (missing or empty) HEAD_MODEL_NAME is used; without both the request is sent as it came.
const HEAD_MODEL_NAME_ENV = process.env.HEAD_MODEL_NAME || "";
const HEAD_MODEL_NAME_FILE = process.env.HEAD_MODEL_NAME_FILE || "";
let nameMtime = -1, nameCache = "";
function headModelName() {
  if (HEAD_MODEL_NAME_FILE) {
    try {
      const m = fs.statSync(HEAD_MODEL_NAME_FILE).mtimeMs;
      if (m !== nameMtime) {
        nameMtime = m;
        nameCache = fs.readFileSync(HEAD_MODEL_NAME_FILE, "utf8").split(/\r?\n/)[0].replace(/[\x00-\x1f]/g, "").trim().slice(0, 80);
      }
      if (nameCache) return nameCache;
    } catch { nameMtime = -1; nameCache = ""; }
  }
  return HEAD_MODEL_NAME_ENV;
}
// 12/15 (a): the key of what Strata reads now - sha256 (head 16) of the engine identity (HEAD_ENGINE_ID_FILE: the engine's version, K/V,
// context, GPU and, from this draft on, the control vector "cv=") and the model's name.  "" = no keys (SESSION_KEEP_BY_KEY=0, or no
// engine identity): every file is a candidate and a refusal drops it, as before.
const KEEP_BY_KEY = process.env.SESSION_KEEP_BY_KEY !== "0";
const REFUSED_KEYS_MAX = 4;   // a file remembers at most this many keys it was refused under (the newest)
let keyMemo = { src: null, key: "" };
function curKey() {
  if (!KEEP_BY_KEY) return "";
  const id = engineId();
  if (!id) return "";
  const src = `${id}|${headModelName() || ""}`;
  if (keyMemo.src !== src) keyMemo = { src, key: crypto.createHash("sha256").update(src, "utf8").digest("hex").slice(0, 16) };
  return keyMemo.key;
}
// may this file be restored under key k: its own key (a file of an older proxy has none: any key) and not refused under k
const keyOk = (e, k) => !k || ((!e.ck || e.ck === k) && !(Array.isArray(e.refusedUnder) && e.refusedUnder.includes(k)));
const fpRefusal = (r) => r.status === 400 && /fingerprint differs/.test(String((r.body && r.body.error && r.body.error.message) || ""));
// 12/15 (b): the pictures in a request's messages (dsh sends them as image_url parts; a tool result may hold some too)
const countImages = (j) => j.messages.reduce((n, m) => n + (m && Array.isArray(m.content)
  ? m.content.filter((p) => p && typeof p.type === "string" && /^(image_url|input_image|image)$/.test(p.type)).length : 0), 0);
// also the name an earlier request was given (a head recorded before a model switch is brought to the current name)
// Matches strata(-rN|-vision), all 12 v2 models (Sync/Melc/Balt v2 S/M/L/XL with or without base prefix), and all legacy v1 models.
const PERSONA_RE = /powered by the (?:strata(?:-r[0-9]+|-vision)?|(?:Qwen3\.8-Flash-Next|Qwen4-35B-A3B|Mistral-5-Nano) [^\r\n]+?|(?:Sync|Melc|Balt)(?: v[0-9]+ [^\r\n]+?|-[A-Za-z0-9]+(?: \([^)\r\n]+\))?)) model/g;
function unifyPersona(j, name) {
  if (!name) return false;
  let changed = false;
  const fix = (s) => s.replace(PERSONA_RE, () => { changed = true; return `powered by the ${name} model`; });
  for (const m of j.messages) {          // only the leading system/developer messages (the head)
    if (!m || (m.role !== "system" && m.role !== "developer")) break;
    if (typeof m.content === "string") m.content = fix(m.content);
    else if (Array.isArray(m.content)) for (const p of m.content) if (p && typeof p.text === "string") p.text = fix(p.text);
  }
  return changed;
}

// --- log ---
const stamp = () => new Date().toLocaleString("sv-SE").replace("T", " ");
function log(line) {
  try {
    if (fs.existsSync(LOG) && fs.statSync(LOG).size > 4 * 2 ** 20) {        // keep the newest half
      const text = fs.readFileSync(LOG, "utf8");
      fs.writeFileSync(LOG, text.slice(text.indexOf("\n", text.length / 2) + 1));
    }
    fs.appendFileSync(LOG, `${stamp()} ${line}\n`);
  } catch { /* logging never stops the proxy */ }
}
const fmt = (n) => (n == null ? "?" : Number(n).toLocaleString("en-US"));
const gib = (b) => (b / 2 ** 30).toFixed(2);

// --- conversations as hash lists ---
// Keys are sorted so that the same message hashes the same whatever order its fields were written in.
function canon(v) {
  if (Array.isArray(v)) return `[${v.map(canon).join(",")}]`;
  if (v && typeof v === "object") return `{${Object.keys(v).sort().map((k) => `${JSON.stringify(k)}:${canon(v[k])}`).join(",")}}`;
  return JSON.stringify(v ?? null);
}
const hash = (v) => crypto.createHash("sha1").update(canon(v)).digest("hex").slice(0, 16);
// The first element stands for what Strata puts before the messages and does not come from them: the tool list.
// 11/27 (0.2.0, engine 3): and the reasoning effort, which the chat template writes at the start of the system message (a request
// with another effort shares nothing with the conversation; dsh's summarization request was one, 11/27 03:09).  A request without
// the field hashes as before.
const seqOf = (j) => [hash({ tools: j.tools ?? null, kwargs: j.chat_template_kwargs ?? null,
  ...(j.reasoning_effort === undefined ? {} : { effort: j.reasoning_effort }) }), ...(j.messages || []).map(hash)];
// 11/27: dsh's summarization request (compaction): its last message is the user message with the compaction instruction.  The
// conversation before it is not saved (the session replaces it with the summary and never sends it again), nor the request's
// own conversation after it (the next request starts from the summary).
const COMPACTION_HEAD = "You are now acting as a compaction engine";
function isCompaction(j) {
  const m = Array.isArray(j.messages) ? j.messages[j.messages.length - 1] : null;
  if (!m || m.role !== "user") return false;
  const t = typeof m.content === "string" ? m.content : Array.isArray(m.content) ? (m.content.find((p) => p && typeof p.text === "string") || {}).text : "";
  return typeof t === "string" && t.trimStart().startsWith(COMPACTION_HEAD);
}
// 11/27 (0.2.0, m1127-gui-delete): dsh's chat id from pi-ai's prompt_cache_key (with cacheRetention long, its prompt_cache_retention
// too).  Both fields are always removed (Strata does not know them); the id is kept only when it looks like dsh's ("session-" and
// a UUID: other clients' keys are dropped, not recorded).  undefined: the request had neither field (nothing changed).
const CHAT_ID_RE = /^(?:session-)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;   // 11/27: a subagent's chat (record folder, prompt_cache_key) is a plain UUID, a main chat's is session-<UUID>
function takeChatId(j) {
  const had = Object.hasOwn(j, "prompt_cache_key") || Object.hasOwn(j, "prompt_cache_retention");
  const key = j.prompt_cache_key;
  delete j.prompt_cache_key;
  delete j.prompt_cache_retention;
  if (!had) return undefined;
  return typeof key === "string" && CHAT_ID_RE.test(key) ? key : null;
}
const addChat = (list, id) => (id && !(list || []).includes(id) ? [...(list || []), id] : list || []);
function lcp(a, b) {
  let i = 0;
  while (i < a.length && i < b.length && a[i] === b[i]) i++;
  return i;
}
const isPrefix = (a, b) => a.length <= b.length && lcp(a, b) === a.length;

// --- the head of dsh's requests (11/18 W11) ---
// Not part of a head: the messages from the first user message on, and the arguments that do not shape the prompt.
const HEAD_DROP = new Set(["messages", "stream", "stream_options", "store", "max_tokens", "max_completion_tokens", "temperature", "top_p",
  "top_k", "min_p", "presence_penalty", "frequency_penalty", "seed", "n", "stop", "user", "metadata", "logprobs", "top_logprobs",
  "strata_tune", "strata_checkpoint", "strata_prefix"]);
// 12/10 (the move): the text a message starts with (a string, or its first text part)
const textOf = (m) => (!m ? "" : typeof m.content === "string" ? m.content
  : Array.isArray(m.content) ? ((m.content.find((p) => p && typeof p.text === "string") || {}).text || "") : "");
const isReminder = (m) => !!m && m.role === "user" && MOVE_PREFIXES.some((p) => textOf(m).startsWith(p));
const leadLen = (ms) => { let i = 0; while (i < ms.length && ms[i] && (ms[i].role === "system" || ms[i].role === "developer")) i++; return i; };
// The move itself: the reminders between the first user message that is not one and the first answer go, in their order, to right after
// the system message(s) (after any already there).  Returns {moved, head}: how many it moved now, and how many reminders the head has
// after it (0 when there is none).  A request already in that form is left as it is (moved 0): applying it twice changes nothing.
function moveReminders(j) {
  const ms = j.messages, n0 = leadLen(ms);
  let u = n0;
  while (u < ms.length && isReminder(ms[u])) u++;
  const already = u - n0;
  if (u >= ms.length || !ms[u] || ms[u].role !== "user") return { moved: 0, head: already };
  let a = u + 1;
  while (a < ms.length && !(ms[a] && ms[a].role === "assistant")) a++;
  const pick = [];
  for (let k = u + 1; k < a; k++) if (isReminder(ms[k])) pick.push(k);
  if (!pick.length) return { moved: 0, head: already };
  const moved = pick.map((k) => ms[k]);
  const rest = ms.filter((_, k) => !pick.includes(k));
  j.messages = [...rest.slice(0, u), ...moved, ...rest.slice(u)];
  return { moved: moved.length, head: already + moved.length };
}
// The chats moved (their ids, oldest first): a chat is moved from its first request on, or never (a chat begun before this proxy, or
// while HEAD_MOVE_REMINDERS was 0, keeps dsh's order for good).
let movedChats = [];
let movedSet = new Set();
function loadMoved() {
  if (!MOVED_FILE) return;
  try {
    const j = JSON.parse(fs.readFileSync(MOVED_FILE, "utf8"));
    movedChats = (Array.isArray(j.chats) ? j.chats : []).filter((x) => typeof x === "string").slice(-MOVED_MAX);
  } catch { movedChats = []; }
  movedSet = new Set(movedChats);
}
function addMoved(id) {
  movedChats.push(id);
  if (movedChats.length > MOVED_MAX) movedChats = movedChats.slice(-MOVED_MAX);
  movedSet = new Set(movedChats);
  if (!MOVED_FILE) return;
  try {
    fs.writeFileSync(MOVED_FILE + ".tmp", JSON.stringify({ note: "session-proxy: the chats whose first-turn reminders are moved into the head (12/10)", chats: movedChats }));
    fs.renameSync(MOVED_FILE + ".tmp", MOVED_FILE);
  } catch (e) { log(`head-moved-chats: not written (${e.message})`); }
}
function shouldMove(j, chatId) {
  if (!MOVE_REMINDERS || !Array.isArray(j.messages)) return false;
  const first = !j.messages.some((m) => m && m.role === "assistant");
  if (chatId) {
    if (movedSet.has(chatId)) return true;
    if (first) { addMoved(chatId); return true; }
    return false;
  }
  return first;   // a warm-up or a request without a chat id: only its own first turn (it has no later request to keep in step with)
}
function headOf(j) {
  if (!Array.isArray(j.messages) || !Array.isArray(j.tools) || !j.tools.length) return null;
  const lead = [];
  for (const m of j.messages) {
    if (m && (m.role === "system" || m.role === "developer")) lead.push(m); else break;
  }
  // 12/10 (the move): the reminders right after the system message(s) are part of the head (only where the move put them: in dsh's own
  // order the user's text comes first).  HEAD_MOVE_REMINDERS=0: as before.
  if (MOVE_REMINDERS && lead.length) for (let i = lead.length; i < j.messages.length && isReminder(j.messages[i]); i++) lead.push(j.messages[i]);
  if (!lead.length || lead.length === j.messages.length) return null;   // no system message, or nothing after it
  const body = {};
  for (const k of Object.keys(j)) if (!HEAD_DROP.has(k)) body[k] = j[k];
  body.messages = lead;
  return body;
}
// 12/09 engine 3 (fix 3; engine 2's warmhead-reuse-e2-1209.md, plan A): pin the end of dsh's head.  With Qwen4's template (Melc-L) the head
// is two system blocks (the effort line and the tools, then dsh's own text), and the engine's root - the first turn mark at 2,048 tokens
// or more (generate.cpp, PR #65) - is the second block's start (5,622 tokens): every new chat read dsh's text again (about 1,250 tokens;
// 2,259 with the rest of its messages on 12/09 16:20).  strata_prefix {"messages": K} (K = the head's system messages) makes serve pass
// pin=N (N = where those messages end; serve resolve_prefix) and the engine keeps a pinned checkpoint there.  Not for a warm-up (the
// launcher sets it in head_warm_body), nor for a request that has its own.  strata_prefix is in HEAD_DROP: the head's key and the hash
// list do not change.  Notes: one pin at a time (a request with another head, as dsh's small helpers, moves it); the prompt is read in two
// parts at N, so an answer is not always bit-identical to before; the saved files' root stays at 5,622.
function pinHead(j, hb, warm) {
  if (warm || !hb || j.strata_prefix !== undefined) return false;
  j.strata_prefix = { messages: hb.messages.length };
  return true;
}
let heads = [];       // [{key, count, last, lastMain, body}]
let headLeader = null;
const leaderOf = () => [...heads].sort((a, b) => b.count - a.count || (a.last < b.last ? 1 : -1))[0]?.key ?? null;
// 12/09 engine 3 (fix 4, plan 1): the head dsh's own chats used last (lastMain: a request whose chat id is a main chat's,
// "session-<UUID>"; a subagent's is a plain UUID, a warm-up or another client has none).  The launcher warms with the head of the
// effort a new chat starts with that was used LAST, not the one used most (on 12/09 the record had low heads of 640 (12/08), 547 and
// 296 uses; the most used was not the one the chats of the day sent, so the first new chat after a warm-up read dsh's text again).
// The record is written when the head used last by a main chat changes (besides the old triggers): that keeps the order of lastMain
// right in the file (a head used again and again keeps the time of its first use after the switch, still later than the others)
// for one write of the record (about 150 KB) per switch, not one per request.  The head used last by a main chat is never the one
// dropped when there are more than MAX_HEADS.
const isMainChat = (id) => typeof id === "string" && id.startsWith("session-");
const latestMainOf = () => heads.filter((h) => h.lastMain).sort((a, b) => (a.lastMain < b.lastMain ? 1 : -1))[0]?.key ?? null;
let headLatestMain = null;
// 12/10 15:4x engine 3 (the manager 15:42, item 3; the author's decision 15:3x: no change on the engine's side, only the launcher and the harness): the warm-up
// uses the head of the model being started.  Each head record carries the model it was used with (model_id = the name the launcher writes to
// HEAD_MODEL_NAME_FILE, the same as the head files' model), and the head a model's main chats used last is kept for each model (not only
// the one of all); the launcher picks by it (sync_launch.head_warm_body).  A real request's first turn says whether the warm-up's head was
// its head ("warm head matched / differed (how)": how = the launcher's x-sync-warm-how - recorded, synthesized, any).
// HEAD_WARM_BY_MODEL=0 (the launcher reads the same variable): none of this - the records, the lines and the drops as before.
let lastWarm = null;   // {key, how}: the warm-up last queued
// the head each model's main chats used last (its key), for the drop below
const latestMainByModel = () => {
  const by = new Map();
  for (const h of heads) if (h.lastMain && h.model_id && (!by.has(h.model_id) || by.get(h.model_id).lastMain < h.lastMain)) by.set(h.model_id, h);
  return new Set([...by.values()].map((h) => h.key));
};
let headLatestByModel = "";
function loadHeads() {
  if (!WARM_HEAD) return;
  try {
    const j = JSON.parse(fs.readFileSync(WARM_HEAD, "utf8"));
    heads = (j.heads || []).filter((h) => h && h.key && h.body && Array.isArray(h.body.messages)).slice(0, MAX_HEADS);
  } catch { heads = []; }
  headLeader = leaderOf();
  headLatestMain = latestMainOf();
}
function writeHeads() {
  try {
    fs.mkdirSync(path.dirname(WARM_HEAD), { recursive: true });
    fs.writeFileSync(WARM_HEAD + ".tmp", JSON.stringify({ version: 1, note: "the head (system messages, tools, prompt-shaping arguments) of dsh's requests; no user or assistant messages", heads }, null, 1));
    fs.renameSync(WARM_HEAD + ".tmp", WARM_HEAD);
  } catch (e) { log(`head record not written: ${e.message}`); }
}
function recordHead(key, body, chatId, mid) {
  if (!WARM_HEAD || !key) return;
  const now = new Date().toISOString();
  let h = heads.find((x) => x.key === key);
  let write = false;
  if (!h) {
    h = { key, count: 0, last: now, body };
    heads.push(h);
    write = true;
    log(`head record: a new head ${key.slice(0, 8)} (${heads.length} kept)`);   // 12/09 (fix 4, plan 2): which one
  }
  if (WARM_BY_MODEL && mid && h.model_id !== mid) { h.model_id = mid; write = true; }   // 15:4x: the model it is used with
  h.count++;
  h.last = now;
  if (isMainChat(chatId)) h.lastMain = now;                          // 12/09 (fix 4, plan 1)
  if ((h.count & (h.count - 1)) === 0) write = true;              // 1, 2, 4, 8, ...
  if (heads.length > MAX_HEADS) {
    // 15:4x: nor the head another model's main chats used last (each model keeps one), while there is another to drop
    const keepBy = WARM_BY_MODEL ? latestMainByModel() : new Set();
    let pool = heads.filter((x) => x !== h && x.key !== headLatestMain);
    if (keepBy.size && pool.some((x) => !keepBy.has(x.key))) pool = pool.filter((x) => !keepBy.has(x.key));
    const gone = pool.sort((a, b) => a.count - b.count || (a.last < b.last ? -1 : 1))[0];
    heads = heads.filter((x) => x !== gone);
    write = true;
  }
  const lead = leaderOf();
  if (lead !== headLeader) { headLeader = lead; write = true; }
  const lm = latestMainOf();
  if (lm !== headLatestMain) { headLatestMain = lm; write = true; }   // 12/09 (fix 4, plan 1): another head is the last one dsh's chats used
  if (WARM_BY_MODEL) {   // 15:4x: another head is the last one of a model's main chats
    const lbm = [...latestMainByModel()].sort().join(",");
    if (lbm !== headLatestByModel) { headLatestByModel = lbm; write = true; }
  }
  if (write) writeHeads();
}

// --- saved conversations (index.json in the session folder) ---
let entries = [];
function loadIndex() {
  try {
    const j = JSON.parse(fs.readFileSync(INDEX, "utf8"));
    entries = (j.entries || []).filter((e) => fs.existsSync(path.join(DIR, e.file)));
  } catch { entries = []; }
}
function writeIndex() {
  try {
    fs.mkdirSync(DIR, { recursive: true });
    fs.writeFileSync(INDEX + ".tmp", JSON.stringify({ entries }));
    fs.renameSync(INDEX + ".tmp", INDEX);
  } catch (e) { log(`index not written: ${e.message}`); }
}
function drop(e, why) {
  entries = entries.filter((x) => x !== e);
  try { fs.unlinkSync(path.join(DIR, e.file)); } catch { /* already gone */ }
  log(`dropped ${e.file} (${why})`);
}
const totalBytes = () => entries.reduce((s, e) => s + (e.bytes || 0), 0);
// 0.3.1 P1-8: unified actual byte-size + CAP_FREE_FLOOR (10 GiB) + total-cache-budget LRU policy.
// Free space helper (supports deterministic test overrides via PROXY_FREE_BYTES_FILE / PROXY_FREE_BYTES_OVERRIDE).
function freeBytesOf(dir = DIR) {
  if (process.env.PROXY_FREE_BYTES_FILE) {
    try {
      const v = Number(fs.readFileSync(process.env.PROXY_FREE_BYTES_FILE, "utf8").trim());
      if (Number.isFinite(v) && v >= 0) return v;
    } catch { /* fall through */ }
  }
  if (process.env.PROXY_FREE_BYTES_OVERRIDE !== undefined && process.env.PROXY_FREE_BYTES_OVERRIDE !== "") {
    const v = Number(process.env.PROXY_FREE_BYTES_OVERRIDE);
    if (Number.isFinite(v) && v >= 0) return v;
  }
  try {
    const st = fs.statfsSync(dir);
    return Number(st.bavail) * Number(st.bsize);
  } catch { return null; }
}
let ssdSavePausedLowDisk = false;
let ssdSavePausedInfo = null;
function guessSaveBytes(tokens, ck = "") {
  const known = entries.filter((e) => (e.tokens || 0) >= LONG_REF_MIN_TOKENS && (e.bytes || 0) > 0);
  const sameKey = ck ? known.filter((e) => keyOk(e, ck)) : [];
  const pool = sameKey.length ? sameKey : known;
  let per = 0;
  if (pool.length) {
    const ref = pool.reduce((m, e) => (e.tokens > m.tokens ? e : m));
    per = ref.bytes / ref.tokens;
  } else if (ramLastCc && Number(ramLastCc.bytes_per_token) > 0) {
    per = Number(ramLastCc.bytes_per_token);
  } else {
    per = LONG_BYTES_PER_TOKEN;
  }
  return Math.max(1024 * 1024, Math.round((tokens || 0) * per));
}
function capBytes() {
  const free = freeBytesOf(DIR);
  const room = free != null ? Math.max(0, free + totalBytes() - CAP_FREE_FLOOR) : null;
  if (!(CAP_LARGEST > 0)) return room != null ? Math.min(MAX_BYTES, room) : MAX_BYTES;
  const largest = entries.reduce((m, e) => Math.max(m, e.bytes || 0), 0);
  const base = Math.max(MAX_BYTES, CAP_LARGEST * largest);
  return room != null ? Math.min(base, room) : base;
}
function diskRoomOk(tokens, ck = "", keep = [], sameEntries = [], evictNow = false) {
  const guess = guessSaveBytes(tokens, ck);
  const free = freeBytesOf(DIR);
  if (free == null) {
    ssdSavePausedLowDisk = false;
    ssdSavePausedInfo = null;
    return { ok: true, guess, free: null };
  }
  const sameBytes = sameEntries.reduce((s, e) => s + (e.bytes || 0), 0);
  if (free + sameBytes - guess >= CAP_FREE_FLOOR) {
    ssdSavePausedLowDisk = false;
    ssdSavePausedInfo = null;
    return { ok: true, guess, free };
  }
  // Check whether evicting oldest unkept LRU entries can satisfy CAP_FREE_FLOOR without pausing saves.
  const held = new Set([...keep, ...sameEntries].filter(Boolean));
  const evictable = entries.filter((e) => !held.has(e)).sort((a, b) => a.usedAt - b.usedAt);
  let reclaim = 0;
  const victims = [];
  for (const e of evictable) {
    victims.push(e);
    reclaim += e.bytes || 0;
    if (free + sameBytes + reclaim - guess >= CAP_FREE_FLOOR) break;
  }
  if (free + sameBytes + reclaim - guess >= CAP_FREE_FLOOR) {
    if (evictNow && victims.length) {
      for (const v of victims) drop(v, `freeing room to keep ${gib(CAP_FREE_FLOOR)} GiB drive floor`);
      writeIndex();
    }
    ssdSavePausedLowDisk = false;
    ssdSavePausedInfo = null;
    return { ok: true, guess, free: free + reclaim, evicted: victims.length };
  }
  const whyText = `low disk: free ${gib(free)} GiB would drop below ${gib(CAP_FREE_FLOOR)} GiB floor (need ~${gib(guess)} GiB)`;
  ssdSavePausedLowDisk = true;
  ssdSavePausedInfo = { free_bytes: free, floor_bytes: CAP_FREE_FLOOR, needed_bytes: guess, at: Date.now(), why: whyText };
  return { ok: false, lowDisk: true, why: whyText, guess, free };
}
// keep: files no rule drops now (prepare's target restore and the file save() just wrote).
function prune(keep = []) {
  const now = Date.now();
  const held = new Set(keep.filter(Boolean));
  for (const e of [...entries]) if (!held.has(e) && now - e.usedAt > MAX_AGE_MS) drop(e, "unused for 2 days");
  const oldest = () => entries.filter((e) => !held.has(e)).sort((a, b) => a.usedAt - b.usedAt)[0];
  while (entries.length > MAX_FILES && oldest()) drop(oldest(), `more than ${MAX_FILES} files`);
  const cap = capBytes();
  while (entries.length > 1 && totalBytes() > cap && oldest()) drop(oldest(), `more than ${gib(cap)} GiB`);
  writeIndex();
}

// --- what Strata holds, as far as this proxy knows ---
let live = null;      // {seq, tokens, fresh}: fresh = a file holds it exactly as it is (just saved or restored)
// 12/09 engine 3 (fix 4, plan 3): the warm-up Strata answered last - {id: Strata's id of it, seq: its first two hashes (tools and effort,
// the system message), pinned: it was read with a pin}.  Until another request is answered, a new chat of that head starts from what
// the warm-up left in Strata (the root and the pin) instead of a saved file's: the file restore (ROOT_RESTORE) replaced the warm-up's pin
// with an older file's root (12/09 17:40:38 #3: "system prompt from dsh-c3204b48.bin", saved before fix 3, reused 5,622 instead of 6,869).
let warmed = null;
let lastId = null;    // Strata's id of the last request this proxy sent (/metrics "requests"[0].id)
let slotsOffUntil = 0; // Strata said 501 (started without slot_save_path): requests just pass, asking again later
const slotsOff = () => Date.now() < slotsOffUntil;
// 12/20 (item-m5n-proxy-side) + 12/22 (C16 narrowing): protect live Balt session & pin from dsh title helper.
let slotsNone = false;
const SIDE_NOFILES_MODE = (() => {
  const v = (process.env.HEAD_SIDE_NOFILES || "title").trim().toLowerCase();
  if (v === "0" || v === "off" || v === "false") return "off";
  if (v === "1" || v === "all") return "all";
  return "title";
})();
function isEphemeralTitleSide(j, job) {
  if (!job.first) return false;
  const ms = Array.isArray(j.messages) ? j.messages : [];
  if (ms.length === 0 || ms.length > 2) return false;
  if (!ms[0] || (ms[0].role !== "system" && ms[0].role !== "developer")) return false;
  if (!(lastWarm || (live && live.chat))) return false;
  // 0.3.0-beta.2: dsh title-generation side requests carry job.chat="session-..." with headKey===null and
  // max_tokens<=128 (64); on engines with no session files (Balt m5n), letting them reach strata-m5n triggers
  // Session::reset() which zeroes kva_ and clears pin_pos_=-1, wiping both the live turn and the pinned head.
  const mt = Number(j.max_tokens ?? j.max_completion_tokens ?? 0);
  const shortTitleCap = mt > 0 && mt <= 128;
  const sysTxt = typeof ms[0].content === "string"
    ? ms[0].content
    : (Array.isArray(ms[0].content) ? ms[0].content.map((p) => (p && typeof p.text === "string" ? p.text : "")).join(" ") : "");
  const titlePrompt = /\b(title|headline|summarize the conversation|name this chat)\b|タイトル|見出し/i.test(sysTxt.slice(0, 400));
  // C16 narrowing: external OpenAI API clients without job.chat & with max_tokens > 128 (or unset) and normal
  // system prompt are allowed through; only ephemeral short-cap or title-prompt helpers are refused with 400.
  if (!job.chat) return shortTitleCap || titlePrompt;
  const sameLiveChat = !!(live && live.chat && live.chat === job.chat);
  return isMainChat(job.chat) && (shortTitleCap || sameLiveChat);
}
// 12/26 engine 3 (the manager 21:47): dsh's title helper asks for at most 64 tokens.  A model with no "thinking off" (the launcher's effort map
// has "none": Balt) spends them all on thinking, dsh drops the cut answer and keeps the title made from the first message (12/26: 7 of 7) -
// and each one took the engine for 2.8-4.4 s and put the chat aside.  Such a request is refused at once (dsh's title is the same).
// Only dsh's own (a strata-rN model and a chat id), without tools, one message under a system text that asks for a title.
// HEAD_SIDE_THINK_TITLE=0: sent on as before
const REFUSE_THINK_TITLE = process.env.HEAD_SIDE_THINK_TITLE !== "0";
function isTitleOfThinker(j, job) {
  if (!REFUSE_THINK_TITLE || !job.first || !job.chat || job.headKey !== null) return false;
  if (!/^strata-r[0-9]+$/.test(String(j.model || "")) || !effortMap().none) return false;
  if (Array.isArray(j.tools) && j.tools.length) return false;
  const ms = j.messages;
  if (ms.length !== 2 || !ms[0] || (ms[0].role !== "system" && ms[0].role !== "developer")) return false;
  const mt = Number(j.max_tokens ?? j.max_completion_tokens ?? 0);
  if (!(mt > 0 && mt <= 128)) return false;
  const c = ms[0].content;
  const sys = typeof c === "string" ? c : Array.isArray(c) ? c.map((p) => (p && typeof p.text === "string" ? p.text : "")).join(" ") : "";
  return /\btitle\b/i.test(sys.slice(0, 400));
}
const stats = { requests: 0, continued: 0, saves: 0, restores: 0, refusals: 0, save_ms: 0, restore_ms: 0, warms: 0, warms_dropped: 0,
  ram_hits: 0, ram_borrows: 0, ram_skips: 0, ram_deferred_saves: 0, idle_flushes: 0, ram_evictions: 0, ram_misses: 0, ram_park_refused: 0, ram_disk_backups: 0, fork_pins: 0, decode_prewarms: 0 };
// 0.3.1 P1-6: track per-conversation dirty/last-SSD-save times so hot RAM-parkable switches skip synchronous SSD writes.
const ssdFlushTrack = new Map();
function convTrackKey(obj) {
  if (!obj) return "";
  if (obj.chat) return `chat:${obj.chat}`;
  if (Array.isArray(obj.seq) && obj.seq.length >= 3) return `seq:${obj.seq.slice(0, 3).join("|")}`;
  return "";
}
function noteConvDirty(obj) {
  const k = convTrackKey(obj);
  if (!k) return null;
  let rec = ssdFlushTrack.get(k);
  if (!rec) {
    rec = { firstDirtyAt: Date.now(), lastSavedAt: 0 };
    ssdFlushTrack.set(k, rec);
    if (ssdFlushTrack.size > 256) ssdFlushTrack.delete(ssdFlushTrack.keys().next().value);
  }
  return rec;
}
function noteConvSaved(obj) {
  const k = convTrackKey(obj);
  if (!k) return;
  const now = Date.now();
  const rec = ssdFlushTrack.get(k) || { firstDirtyAt: now, lastSavedAt: now };
  rec.lastSavedAt = now;
  ssdFlushTrack.set(k, rec);
}
function shouldDeferSsdOnRamSwitch(entry) {
  if (SSD_FLUSH_INTERVAL_MS <= 0) return false;
  const rec = noteConvDirty(entry);
  if (!rec) return true;
  const ref = rec.lastSavedAt || rec.firstDirtyAt;
  return (Date.now() - ref) < SSD_FLUSH_INTERVAL_MS;
}
let idleFlushTimer = null;
function cancelIdleFlush() {
  if (idleFlushTimer) { clearTimeout(idleFlushTimer); idleFlushTimer = null; }
}
function scheduleIdleFlush() {
  cancelIdleFlush();
  if (SSD_IDLE_FLUSH_MS <= 0 || draining || busy || queue.length) return;
  if (ramCacheMode() !== "auto" || slotsOff()) return;
  if (!live || live.fresh || live.noSave || (live.tokens || 0) < MIN_SAVE_TOKENS) return;
  idleFlushTimer = setTimeout(async () => {
    idleFlushTimer = null;
    if (draining || busy || queue.length) return;
    if (ramCacheMode() !== "auto" || slotsOff()) return;
    if (!live || live.fresh || live.noSave || (live.tokens || 0) < MIN_SAVE_TOKENS) return;
    busy = true;
    try {
      const top = await lastRequest();
      if (top && top.id === lastId && !draining && !queue.length && live && !live.fresh && !live.noSave) {
        log(`  idle SSD flush (${fmt(live.tokens)} tokens)`);
        await save([]);
        if (live && live.fresh) stats.idle_flushes++;
      }
    } catch (e) { log(`  idle SSD flush failed: ${e.message}`); }
    busy = false;
    if (!draining) pump();
  }, SSD_IDLE_FLUSH_MS);
  if (typeof idleFlushTimer.unref === "function") idleFlushTimer.unref();
}
// 0.3.1 P1-9: shutdown drain state; P1-10: engine generation & startup warm-up gate.
let draining = false;
let drainTimer = null;
let engineGen = 1;
let engineWasUp = false;
let realRequestsThisEngine = 0;
let realStartedThisEngine = false;
let realInFlight = false;
let warmGateActive = false;
let warmGateUntil = 0;
let lastEngineIdSeen = engineId();
function noteEngineDown() {
  if (engineWasUp || realRequestsThisEngine > 0 || realStartedThisEngine || live !== null || lastId !== null || warmed !== null || draining) {
    engineWasUp = false;
    realRequestsThisEngine = 0;
    realStartedThisEngine = false;
    live = null;
    lastId = null;
    warmed = null;
    prefetchOff = false;
    if (drainTimer) { clearTimeout(drainTimer); drainTimer = null; }
    draining = false;
    engineGen++;
  }
}
function syncEngineIdReset() {
  const cur = engineId();
  if (cur && lastEngineIdSeen && cur !== lastEngineIdSeen) {
    lastEngineIdSeen = cur;
    noteEngineDown();
  } else if (cur && !lastEngineIdSeen) {
    lastEngineIdSeen = cur;
  }
}
const hasLiveOrReal = () => !!(live || realRequestsThisEngine > 0 || realStartedThisEngine || realInFlight);
const isWarmGateOpen = () => {
  if (!warmGateActive) return false;
  if (Date.now() >= warmGateUntil) { warmGateActive = false; warmGateUntil = 0; return false; }
  return true;
};
// 12/22 GH#26: mirror of conversations parked in the engine's RAM cache (newest-used first, synced against GET /metrics conversation_cache)
let ramParked = [];   // [{seq, tokens, chat, pinned, hn, ck, usedAt}]
let ramEpoch = { parks: 0, restores: 0, evictions: 0, refused: 0 };
let ramLastCc = null;
const isRamActive = (cc) => ramCacheMode() !== "ssd" && !!(cc && cc.enabled === true && Number(cc.slots) > 0 && Number(cc.budget_mib) > 0);
const engineKeepsParked = () => !!(ramLastCc && ramLastCc.restore_keeps_parked === true);
// Decision #35 (Trap G): strata-m5n keeps checkpoints & pin= under ckpt=0; generate.cpp (Sync/Melc) disables both (#830).
const engineCkpt0KeepsPin = () => !!(ramLastCc && (ramLastCc.ckpt0_keeps_pin === true || (ramLastCc.ckpt0_keeps_pin !== false && ramLastCc.restore_keeps_parked === true)));
function clearRamMirror(whyText) {
  if (ramParked.length && whyText) log(`  RAM cache mirror cleared (${whyText}; was ${ramParked.length})`);
  ramParked = [];
}
function syncRamState(cc) {
  ramLastCc = cc || null;
  if (!cc || !cc.enabled || !(Number(cc.slots) > 0) || !(Number(cc.budget_mib) > 0)) {
    clearRamMirror(ramParked.length ? "engine RAM cache off" : null);
    ramEpoch = { parks: 0, restores: 0, evictions: 0, refused: 0 };
    return;
  }
  const parks = Number(cc.parks) || 0, restores = Number(cc.restores) || 0;
  const evictions = Number(cc.evictions) || 0, refused = Number(cc.refused_total) || 0;
  const parked = Number(cc.parked) || 0, slotsMax = Number(cc.slots) || 0;
  // Engine restarted (counters went backwards) or engine cleared its cache (#879 non-finite recovery)
  if (parks < ramEpoch.parks || restores < ramEpoch.restores || parked === 0) {
    clearRamMirror(parked === 0 && ramParked.length ? "engine parked=0 (restarted or cleared)" : null);
  } else {
    const cap = Math.min(parked, slotsMax);
    if (ramParked.length > cap) ramParked.length = cap;
  }
  ramEpoch = { parks, restores, evictions, refused };
}
const availHostRamBytes = () => (typeof os.availableMemory === "function" ? os.availableMemory() : os.freemem());
const totalHostRamBytes = () => os.totalmem();
function estimateRamBytes(entry, cc) {
  const parkedToks = ramParked.reduce((s, p) => s + (p.tokens || 0), 0);
  const fixedMib = (cc.fixed_mib != null && Number.isFinite(Number(cc.fixed_mib)) && Number(cc.fixed_mib) >= 0) ? Number(cc.fixed_mib) : 64;
  const fixedBytes = fixedMib * 1024 * 1024;
  const defBpt = (Number(cc.bytes_per_token) > 0) ? Number(cc.bytes_per_token) : RAM_BYTES_PER_TOKEN;
  const varBytes = Math.max(0, (Number(cc.bytes) || 0) - ramParked.length * fixedBytes);
  const bpt = (varBytes > 0 && parkedToks >= 4096) ? (varBytes / parkedToks) : defBpt;
  return fixedBytes + (entry.tokens || 0) * Math.max(512, bpt);
}
function ramWillFit(entry, cc) {
  if (!entry || !cc || !(Number(cc.budget_mib) > 0)) return false;
  const budgetBytes = Number(cc.budget_mib) * 1024 * 1024;
  return estimateRamBytes(entry, cc) <= budgetBytes * 0.90;
}
function ramParkRisk(entry, cc, incomingHit = null, ramOverride = null) {
  if (!entry || !cc || !(Number(cc.budget_mib) > 0)) return { ok: false, backup: true, why: "no RAM cache" };
  const budgetBytes = Number(cc.budget_mib) * 1024 * 1024;
  const est = estimateRamBytes(entry, cc);
  if (est > budgetBytes * 0.90) return { ok: false, backup: true, why: "exceeds RAM budget" };
  const total = ramOverride ? ramOverride.totalBytes : totalHostRamBytes();
  const avail = ramOverride ? ramOverride.availBytes : availHostRamBytes();
  if (!(avail > 0) || !(total > 0)) return { ok: true, backup: false, why: "ram unknown" };
  // Engine exact floor_mib when reported (Balt m5n), else general-user fallback clamp(total * 3%, 1024..2560 MiB)
  const floorMib = (cc.floor_mib != null && Number.isFinite(Number(cc.floor_mib)) && Number(cc.floor_mib) > 0)
    ? Number(cc.floor_mib)
    : Math.max(1024, Math.min(2560, Math.round((total / (1024 * 1024)) * 0.03)));
  const floorBytes = floorMib * 1024 * 1024;
  // Dynamic safety cushion: clamp(total * 1.5%, 256 MiB, 512 MiB) -> 256M@16G, 360M@24G, 480M@32G, 512M@64G+
  const cushion = Math.max(256 * 1024 * 1024, Math.min(512 * 1024 * 1024, Math.round(total * 0.015)));
  const inCredit = incomingHit ? estimateRamBytes(incomingHit, cc) : 0;
  const ccBytes = Number(cc.bytes) || 0;
  const effParkedBytes = Math.max(0, ccBytes - inCredit);
  const effParkedCount = Math.max(0, ramParked.length - (incomingHit ? 1 : 0));
  const slotsMax = Number(cc.slots) || 0;
  // 1. Admission risk: even after shedding all other parked entries, OS avail likely fails engine ram_floor
  if (avail + inCredit + effParkedBytes < floorBytes + est + cushion) {
    return { ok: false, backup: true, why: `tight RAM (avail ${Math.round(avail / 1048576)} MiB < floor ${floorMib} + est ${Math.round(est / 1048576)} MiB)` };
  }
  // 2. Eviction / pressure backup risk: parking will evict an existing slot OR post-park headroom is tight
  //    (likely evicted later during a long turn). Back up to SSD (~0.1s M5NS) while STILL parking in RAM!
  const willEvict = (slotsMax > 0 && effParkedCount >= slotsMax)
    || (effParkedBytes + est > budgetBytes)
    || (avail + inCredit < floorBytes + est + cushion);
  const tightPostPark = (avail + inCredit - est) < (floorBytes + 2 * cushion);
  if (willEvict || tightPostPark) {
    return { ok: true, backup: true, why: willEvict ? "RAM eviction likely" : `post-park RAM tight (${Math.round((avail + inCredit - est) / 1048576)} MiB)` };
  }
  // Ample headroom (e.g. 64 GiB+ or light 32 GiB): strictly 0 SSD writes!
  return { ok: true, backup: false, why: "ample RAM" };
}
let warming = null;   // 11/18 W11: the warm-up job being sent to Strata now

// 11/27 (0.2.0, m1127-use-lanapi): Strata with an API key answers 401 to a request without it - this proxy's own calls (/metrics,
// /slots) included.  The launcher passes the key as STRATA_API_KEY; the requests it forwards keep their own header (dsh sends it).
const AUTH = process.env.STRATA_API_KEY ? { authorization: `Bearer ${process.env.STRATA_API_KEY}` } : {};
function call(method, pathname, body, timeoutMs, signal) {   // 16:1x: signal (the prefetch's abort)
  return new Promise((resolve) => {
    const data = body == null ? null : Buffer.from(JSON.stringify(body));
    const r = http.request({
      host: UPSTREAM.hostname, port: UPSTREAM.port, method, path: pathname, timeout: timeoutMs, ...(signal ? { signal } : {}),
      headers: { ...AUTH, ...(data ? { "content-type": "application/json", "content-length": data.length } : {}) },
    }, (res) => {
      const chunks = [];
      res.on("data", (c) => chunks.push(c));
      res.on("end", () => {
        let j = null;
        try { j = JSON.parse(Buffer.concat(chunks).toString("utf8")); } catch { /* not JSON */ }
        resolve({ status: res.statusCode, body: j });
      });
    });
    r.on("timeout", () => r.destroy(new Error("timeout")));
    r.on("error", (e) => resolve({ status: 0, body: { error: { message: e.message } } }));
    r.end(data);
  });
}

async function fetchMetrics() {
  const r = await call("GET", "/metrics", null, 5000);
  if (r.status !== 200 || !r.body || !Array.isArray(r.body.requests)) {
    if (r.status === 0) noteEngineDown();
    return { top: undefined, cc: undefined };
  }
  const st = r.body.live && r.body.live.state;
  if (!st || st === "unloaded") noteEngineDown();
  else {
    const top = r.body.requests[0] || null;
    if (top === null && (lastId !== null || realRequestsThisEngine > 0 || realStartedThisEngine || live !== null)) noteEngineDown();
    engineWasUp = true;
  }
  return { top: r.body.requests[0] || null, cc: r.body.conversation_cache || null };
}
async function lastRequest() {
  return (await fetchMetrics()).top;
}

const why = (r) => `${r.status} ${(r.body && r.body.error && (r.body.error.kind ? r.body.error.kind + ": " : "") + r.body.error.message) || ""}`.trim();

// 11/6: while Strata is down or (re)starting, a request waits here (the stream keeps its pings) instead of failing.
// dsh retries a failed request for only about 30 s, and Strata takes a minute or two to load, so a restart used to
// end the turns of every agent waiting in the queue - the subagents included. HOLD_MIN (default 15) bounds the wait.
const HOLD_MS = Number(process.env.HOLD_MIN || 15) * 60000;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
// 11/19 0.1.2: "up" (the engine runs), "off" (the server answers but its engine is not running: it stopped - the watchdog
// of #29, a crash - or was unloaded) or "down" (the server does not answer: stopped, or starting before it listens).
async function strataState() {
  const r = await call("GET", "/metrics", null, 5000);
  const state = r.status === 200 && r.body && r.body.live && r.body.live.state;
  if (!state) { noteEngineDown(); return "down"; }
  if (state === "unloaded") { noteEngineDown(); return "off"; }
  engineWasUp = true;
  return "up";
}
const canHold = (job) => !job.gone && Date.now() - (job.holdSince ??= Date.now()) < HOLD_MS;
// 11/19 0.1.2: the server starts a stopped engine again only when a request reaches it, so holding requests while it was
// "off" kept the engine stopped for HOLD_MIN (the page stayed on "Strata 準備中" and no reply came, 0.1.1).  Now a request
// is sent on when the engine is off - the server loads it first (requests wait their turn, so it is never started twice) -
// at most LOAD_TRIES times per request; then the client gets an error instead of another start.  A warm-up is dropped
// instead: it must not start an engine that may stop again, and the next real request starts it.
const LOAD_TRIES = Number(process.env.LOAD_TRIES || 2);
let holding = null;   // the job waiting here for Strata now (save-live does not wait for it: there is nothing to save)
async function holdUntilUp(job) {
  let said = false;
  const t0 = Date.now();
  try {
    for (;;) {
      if (draining) return "draining";
      const st = await strataState();
      if (st === "up") break;
      if (st === "off") {
        if (job.warm) return "drop";
        if ((job.loads || 0) >= LOAD_TRIES) return "failed";
        job.loads = (job.loads || 0) + 1;
        log(`#${job.n} Strata's engine is not running: sending the request so that Strata starts it (${job.loads} of ${LOAD_TRIES})`);
        return "load";
      }
      if (!canHold(job)) return "timeout";
      holding = job;
      if (!said) { log(`#${job.n} held: Strata is not answering; waiting for it (up to ${HOLD_MS / 60000} min)`); said = true; }
      await sleep(2000);
    }
    // 0.3.1 P1-10: while startup warm-up gate is open (and no real request has run on this engine yet),
    // hold real requests briefly so launcher warm() + warm head finish cleanly without clobbering live KV.
    if (!job.warm && !hasLiveOrReal() && isWarmGateOpen()) {
      let gateSaid = false;
      holding = job;
      while (!job.gone && !draining && !hasLiveOrReal() && isWarmGateOpen()) {
        if (queue.some((q) => !q.gone && q.warm)) return "yield_for_warm";
        if (!gateSaid) { log(`#${job.n} held briefly for startup warm-up gate`); gateSaid = true; }
        await sleep(100);
      }
      if (draining) return "draining";
      if (!job.gone && queue.some((q) => !q.gone && q.warm) && !hasLiveOrReal()) return "yield_for_warm";
    }
  } finally {
    if (holding === job) holding = null;
  }
  if (said) log(`#${job.n} Strata answers again after ${((Date.now() - t0) / 1000).toFixed(0)} s`);
  return "up";
}
function failJob(job, message) {
  const { res } = job;
  job.started = true;
  if (!res.headersSent) {
    res.writeHead(503, { "content-type": "application/json" });
    res.end(JSON.stringify({ error: { message, type: "server_error" } }));
  } else res.end(sseError(message, 503));
}

async function slots(action, file) {
  const t0 = Date.now();
  const r = await call("POST", `/slots/0?action=${action}`, { filename: file }, 600000);
  if (r.status === 501) {
    if (!slotsOff()) log(`Strata cannot save sessions (${why(r)}): passing requests through, asking again in 5 minutes`);
    slotsOffUntil = Date.now() + 5 * 60000;
  }
  if (r.status === 501) slotsNone = true; else if (r.status === 200 || r.status === 404) slotsNone = false;
  return { ...r, ms: Date.now() - t0 };
}

// keep: the files the caller restores next (prepare); the prune after the save drops neither them nor the file just written.
async function save(keep = []) {
  // An older file of the same conversation is replaced (its messages are the start of what Strata holds now).
  // 12/10 (the move): a file holds at least its head (hn: 2 as before, or 1 + the head's messages) and the first user message
  // 12/15 (a): of the key the conversation was read under only (live.ck) - a file of other settings stays beside it
  const k = live.ck || "";
  const same = entries.filter((e) => e.seq.length >= (e.hn || 2) + 1 && isPrefix(e.seq, live.seq) && keyOk(e, k)).sort((a, b) => b.seq.length - a.seq.length);
  // 0.3.1 P1-8: unified actual byte-size + CAP_FREE_FLOOR (10 GiB) + LRU pre-eviction check (no 1-long-file cap).
  const room = diskRoomOk(live.tokens, k, keep, same, true);
  if (!room.ok) {
    log(`  not saved: ${room.why}`);
    return;
  }
  const e = same[0] || { file: `dsh-${crypto.randomBytes(4).toString("hex")}.bin` };
  const r = await slots("save", e.file);
  if (r.status !== 200) {
    stats.refusals++;
    log(`  save refused: ${why(r)} (${(r.ms / 1000).toFixed(1)} s)`);
    return;
  }
  Object.assign(e, { seq: live.seq, tokens: r.body.n_saved, bytes: r.body.n_written, usedAt: Date.now(), chats: addChat(e.chats, live.chat),
    pin: !!live.pinned && !live.forkPin, ...(live.hn && live.hn !== 2 ? { hn: live.hn } : {}) });
  if (k) { e.ck = k; delete e.refusedUnder; }
  if (!same[0]) entries.push(e);
  for (const old of same.slice(1)) drop(old, "superseded");
  live.fresh = true;
  noteConvSaved(live);
  ssdSavePausedLowDisk = false;
  ssdSavePausedInfo = null;
  stats.saves++;
  stats.save_ms += r.ms;
  log(`  saved ${e.file}: ${fmt(e.tokens)} tokens, ${gib(e.bytes)} GiB, ${(r.ms / 1000).toFixed(1)} s`);
  prune([e, ...keep]);
}

// 12/15 (a): a file Strata refused for its fingerprint (another model or other settings) under key k: kept, and not tried again under k
function keepOther(e, k) {
  e.refusedUnder = [...(Array.isArray(e.refusedUnder) ? e.refusedUnder : []).filter((x) => x !== k), k].slice(-REFUSED_KEYS_MAX);
  writeIndex();
  log(`  kept ${e.file}: ${e.ck === k ? "refused under its own key (something outside the key differs)" : "saved with other settings"}`
    + ` (key ${e.ck ? e.ck.slice(0, 8) : "unknown"}, now ${k.slice(0, 8)}); not tried again under these settings`);
}
// "ok", "kept" (refused for its fingerprint and kept: 12/15 (a)), "dropped" (404, another 400) or "failed" (Strata's conversation as it was or unknown)
async function restore(e) {
  const k = curKey();
  const r = await slots("restore", e.file);
  if (r.status !== 200) {
    stats.refusals++;
    log(`  restore refused: ${why(r)} (${(r.ms / 1000).toFixed(1)} s)`);
    let out = "failed";
    if (k && fpRefusal(r)) { keepOther(e, k); out = "kept"; }   // 12/15 (a): before, dropped too
    else if (r.status === 404 || r.status === 400) { drop(e, "Strata cannot use it"); out = "dropped"; }
    // A refusal for RAM leaves Strata's conversation as it was; anything else (not loaded, an engine that ended and is
    // started again) leaves it unknown.
    if (!(r.status === 503 && r.body && r.body.error && r.body.error.kind === "memory")) { live = null; lastId = null; }
    return out;
  }
  if (k && !e.ck) e.ck = k;   // 12/15 (a): a file of an older proxy that Strata took is of these settings
  if (!(ramLastCc && ramLastCc.restore_keeps_parked === true)) {
    clearRamMirror("SSD restore cleared engine RAM cache");   // GH#26: generate.cpp RESTORE calls conversations.clear()
  }
  live = { seq: e.seq, tokens: r.body.n_restored, fresh: true, pinned: !!e.pin, hn: e.hn || 2, pinMem: false, ck: k };   // 12/09 (fix 4): a file saved with its pin; 12/10 hn
  // 12/10 13:3x (しおり; the 3080 trial with the RAM conversation cache off): pinMem false - a conversation file holds the root and its
  // deepest checkpoint only, so Strata does not hold the head's end (the pin) after this restore
  e.usedAt = Date.now();
  writeIndex();
  stats.restores++;
  stats.restore_ms += r.ms;
  log(`  restored ${e.file}: ${fmt(r.body.n_restored)} tokens, ${(r.ms / 1000).toFixed(1)} s`);
  return "ok";
}

// --- head files (12/10, the person's しおり) ---
// 12/10 engine 3 (the author's idea 12:2x, through the manager: keep a bookmark of the state right after a session starts on storage or in RAM
// and the problem goes away; the manager 12:38; engine 1 12:29 from the engine's code: a head-only request leaves checkpoints at the root and at the end
// of the head (= the pin), so a save right after the warm-up holds "root + pin", a restore puts exactly those back, and a new chat of the
// same head sent right after it reads from the pin).  Before: once Strata answered anything else after the warm-up (dsh's small title
// helper, another chat's turn), a new chat restored the smallest pinned conversation file - its deepest checkpoint is past the pin, so it
// read from the root (5,622 reused).  Now:
//  - when the launcher's warm-up (read with its pin) is answered, what Strata holds is saved to head-<model>-<head key>.bin in SESSION_DIR,
//    once per head and model in this relay's run (the first warm-up of a run writes it again, so a file of an older engine or K/V form
//    is never restored); 14:04: also after a new chat's first request whose head had no warm-up (first use in this run: firstUseHeadFile);
//    up to HEAD_FILES_MAX files in all (several heads of one model may stay), the least used one goes;
//  - a new chat's first request (no answer in it, not a summary) whose head Strata does not hold now (not right after the warm-up, nor
//    after a chat of the same head) restores that file in the same turn of the queue, right before it is sent (nothing goes between);
//  - the files are listed in head-files.json, not in index.json: the cap, the file count, the 2-day rule, the long rules and a save never
//    touch them; a refusal, a missing file or a head file that gave back no head (reused < 1,000) falls back to today's path.
// HEAD_FILE_KEEP=0 (the flag is defined beside MOVED_MAX): none of this - no file, no line, the same requests and notes as before.
const HEAD_FILES = path.join(DIR, "head-files.json");
const HEAD_FILES_MAX = HEAD_EFFORT_PREFETCH ? Math.max(4, Number(process.env.HEAD_FILES_MAX) || 6) : 4;   // 16:1x: 6 with the prefetch
const HEAD_FILE_MIN_REUSED = 1000;
const HEAD_FILE_GUESS = 256 * 2 ** 20;    // the room a head file needs, on the safe side (Balt ~91-112 MB, Melc-L ~250 MB)
const HEAD_RUN = Date.now();             // this run: only a head file written in it is restored
let headFiles = [];                      // [{file, mid, key, seq, hn, tokens, bytes, run, at, usedAt, bad}]
// 14:2x (E2 14:16 mid 1): the first use (firstUseHeadFile) has a flag of its own: HEAD_FIRST_USE=0 = the head files of the warm-up only,
// with 9d29fc37's rules (a model keeps one head file: the other heads of that model go; 4 in all)
const HEAD_FIRST_USE = process.env.HEAD_FIRST_USE !== "0";
// 14:2x (E2 14:16 low 1): a head whose first use failed (the head-only request, its prompt, or the head file's save) is not tried again in
// this run - each try costs a conversation save and a head-only request in a new chat's turn
const firstUseFailed = new Set(), firstUseSaid = new Set();
// 12/12 (B; the person 12/12 10:1x through the manager): a head file that gave back no head is dropped (file and list) and made again at
// its head's next first use; after HEAD_BAD_MAX such files of one head in a run, that head's first use is not tried again in this run
const HEAD_BAD_MAX = 2;
const headBad = new Map();   // "<model>|<head key>" -> head files of it dropped as bad in this run
// 15:0x (the manager 15:05; the 5090 Linux trial): with no AGENTS.md and no skills dsh sends [system, user] only - nothing is moved, the head
// is the system message(s) and the tools, and no head file was ever written (Melc-L: root 5,336, head end 6,525: a new chat read ~1,300 when
// the conversation cache was off).  HEAD_SYSTEM_ONLY (default on) sends the head-only request of such a head too (its system/developer
// messages only); a refusal (an error status or an error body) is a failed head-only request.  "0": 28aaffa7's way (no head-only request).
const HEAD_SYSTEM_ONLY = process.env.HEAD_SYSTEM_ONLY !== "0";
// 14:2x (E2 14:16 low 2): a head file whose head a new chat used without restoring it (Strata held it: right after the warm-up or the first
// use, or a chat of that head) is "used" too - else the head used most (the warm-up's) could be the least used of the 4 and go first.  In
// memory (written with the next change of the list); with HEAD_FIRST_USE=0 not done (9d29fc37's order)
function touchHead(job) {
  if (!HEAD_FIRST_USE) return;
  const h = headFiles.find((x) => usableHead(x) && !x.bad && sameHead(x, job));
  if (h) h.usedAt = Date.now();
}
const slugOf = (x) => String(x || "unknown").replace(/[^A-Za-z0-9._-]+/g, "_").slice(0, 40) || "unknown";
// --- head files across runs (12/10 15:5x engine 3; the manager 15:5x, item 1; the person 15:3x: relay and launcher only) ---
// Engine 1 15:44 (F1): a restore checks the model's files, --kv, --max-context, --kv-resident and the like, but not the engine's version nor
// the tail skip.  So a head file is used in a later run only when it was written by the same engine: the launcher writes the identity
// (the strata exe's sha256 head, --kv, --max-context, --kv-resident, the long-context type) to HEAD_ENGINE_ID_FILE at each config it makes
// (the relay may outlive an engine restart or a model switch: read again when the file changes); each head file carries it (eid).
//  - usable: same identity as now (HEAD_FILE_PERSIST=0, or no identity known: written in this run, as before);
//  - at the relay's start and when the identity changes: the head files of the model now with another identity are dropped (deleted),
//    and those of no identity (written before this) too; other models' stay until that model runs;
//  - with HEAD_WARM_FROM_FILE=1 only (19:4x: off by default): the launcher's warm-up whose head has a usable file is served from it (a
//    restore, ~0.2 s) instead of being read (no head-only request, no save); a refusal sends the warm-up as before (400/404: the file
//    goes).  Off: the warm-up is read; its head's usable file is kept (no head-only request, no save: "head file kept ... (an earlier run)");
//  - an old chat (with answers) that continues no saved file and whose head Strata does not hold restores its head's file first.
const usableHead = (x) => (HEAD_FILE_PERSIST && engineId() ? !!x.eid && x.eid === engineId() : x.run === HEAD_RUN);
let eidSeen = null;
function dropStaleHeadFiles(why) {   // the model now: its files of another engine; any file of no identity
  if (!HEAD_FILE_PERSIST || !engineId()) return;
  eidSeen = engineId();
  const me = headModelName() || "";
  for (const h of [...headFiles]) {
    if (!h.eid) dropHeadFile(h, `no engine identity (${why})`);
    else if (me && h.mid === me && h.eid !== eidSeen) dropHeadFile(h, `another engine (${why})`);
  }
}
const checkEngineId = () => { if (HEAD_FILE_PERSIST && engineId() && engineId() !== eidSeen) dropStaleHeadFiles(eidSeen === null ? "the relay's start" : "the engine changed"); };
function loadHeadFiles() {
  try {
    const j = JSON.parse(fs.readFileSync(HEAD_FILES, "utf8"));
    headFiles = (Array.isArray(j.files) ? j.files : []).filter((h) => h && typeof h.file === "string" && Array.isArray(h.seq)
      && fs.existsSync(path.join(DIR, h.file)));
  } catch { headFiles = []; }
  // 12/12 (B, fix 3): a file marked bad, or one saved with fewer tokens than its head (a request came between the head-only request and
  // the save: 435 of 6,538 on the server machine 12/12 03:06), is not carried over - dropped here, so the head's file is written again
  for (const h of [...headFiles]) {
    if (h.bad) dropHeadFile(h, "it gave back no head in an earlier run");
    else if (typeof h.tokens === "number" && typeof h.want === "number" && h.tokens < h.want) dropHeadFile(h, `it holds ${fmt(h.tokens)} tokens, its head wants ${fmt(h.want)} or more`);
  }
  checkEngineId();
}
function writeHeadFiles() {
  try {
    fs.mkdirSync(DIR, { recursive: true });
    fs.writeFileSync(HEAD_FILES + ".tmp", JSON.stringify({ note: "session-proxy: the head files (what Strata held right after the warm-up), 12/10", files: headFiles }));
    fs.renameSync(HEAD_FILES + ".tmp", HEAD_FILES);
  } catch (e) { log(`head files: not written (${e.message})`); }
}
function dropHeadFile(h, whyText) {
  headFiles = headFiles.filter((x) => x !== h);
  try { fs.unlinkSync(path.join(DIR, h.file)); } catch { /* already gone */ }
  log(`head file dropped ${h.file} (${whyText})`);
  writeHeadFiles();
}
// 12/26 engine 3 (the manager 21:47): Strata refused h.  When it says "fingerprint differs" the model's files (or the settings the engine
// checks) are not those h was saved with, so the head files of this model saved in the same run or before it are refused too: they go now
// (before, "effort low has a head file already" kept them, and the first chat of that effort read its whole head: 12/26 21:16)
function dropRefusedHead(h, r) {
  dropHeadFile(h, "Strata cannot use it");
  if (!fpRefusal(r)) return;
  for (const x of [...headFiles]) {
    if (x.mid === h.mid && x.run !== HEAD_RUN && (x.run === h.run || (x.at || 0) <= (h.at || 0))) dropHeadFile(x, "saved with the same earlier model files as the refused one");
  }
}
// the same head: the model, the head's length and its hashes (the tool list and effort, the system message(s), the moved reminders)
const sameHead = (h, job) => h.mid === job.mid && h.hn === job.hn && job.seq.length > job.hn && lcp(h.seq, job.seq) >= job.hn;
// prepare() of the launcher's warm-up: a usable head file of its head is put back instead of reading the warm-up (job.served: pump does
// not send it; Strata then holds the root and the head's end, as after a warm-up and its head-only request).  false: the warm-up goes on
async function serveWarmFromFile(job) {
  checkEngineId();
  if (!engineId()) return false;   // only a file of a known engine identity serves a warm-up
  const h = headFiles.find((x) => usableHead(x) && !x.bad && sameHead(x, job));
  if (!h) return false;
  const r = await slots("restore", h.file);
  if (r.status !== 200) {
    stats.refusals++;
    log(`  head restore refused (the warm-up is read instead): ${why(r)} (${(r.ms / 1000).toFixed(1)} s)`);
    if (r.status === 404 || r.status === 400) dropRefusedHead(h, r);
    if (!(r.status === 503 && r.body && r.body.error && r.body.error.kind === "memory")) { live = null; lastId = null; }
    return false;
  }
  const top = await lastRequest();
  if (!engineKeepsParked()) clearRamMirror("warm head file restore cleared engine RAM cache");
  live = null;
  warmed = { id: top ? top.id : null, seq: job.seq.slice(0, job.hn), pinned: true, fromFile: true };
  h.usedAt = Date.now();
  writeHeadFiles();
  stats.restores++;
  stats.restore_ms += r.ms;
  stats.warms++;
  job.served = true;
  if (HEAD_EFFORT_PREFETCH && !prefetchOff) prefetchPending = job;   // 16:1x: the other efforts' heads, when the queue is idle
  log(`#${job.n} warm head: from the head file ${h.file} (${fmt(r.body.n_restored)} tokens, ${(r.ms / 1000).toFixed(1)} s), head ${job.headKey.slice(0, 8)}`);
  return true;
}
// prepare() of an old chat (it has answers) that continues no saved file: its head's usable file, unless Strata holds the head
function oldChatHead(job, common, warmCovers) {
  checkEngineId();
  if (slotsOff() || job.seq.length <= job.hn) return null;
  if (warmCovers && warmed && warmed.pinned) return null;
  if (common >= job.hn && !(live && live.pinMem === false)) return null;
  return headFiles.find((x) => usableHead(x) && !x.bad && sameHead(x, job)) || null;
}
// prepare(): this run's head file for a new chat's first request, or null (and the line saying why not)
function headFor(job, best, common, warmCovers) {
  if (best || !job.first || job.compaction || !job.headKey) return null;
  checkEngineId();
  let skip = null, h = null;
  if (slotsOff()) skip = "Strata cannot save sessions now";
  else if (job.seq.length <= job.hn) skip = "nothing after the head";
  else if (warmCovers && warmed && warmed.pinned) skip = "the warm-up's head is still in Strata";
  else if (common >= job.hn && !(live && live.pinMem === false)) skip = "Strata holds this head already";
  // 12/10 13:3x: Strata holds a conversation of this head that came from a conversation file (pinMem false): the head's end is not in it
  // (a new chat would read from the root, 5,622 on the trial), so the head file is put back instead
  else if (!(h = headFiles.find((x) => usableHead(x) && !x.bad && sameHead(x, job)))) skip = "no head file of this head in this run";
  if (skip) {
    log(`  head skipped (${skip})`);
    if (skip === "the warm-up's head is still in Strata" || skip === "Strata holds this head already") touchHead(job);
    return null;
  }
  return h;
}
// after() of a warm-up: put Strata on the head alone, then save it.  12/10 13:3x (the manager 13:33; the 3080 trial): the file saved right
// after the warm-up held "2 of 3 checkpoints" = the root and the deepest one, which is after the warm-up's own short user message - not the
// pin (the engine's save keeps the root and the deepest checkpoint); with the conversation cache (RAM) off a restore went back to the root
// only.  A head-only request (engine 1 12:28: checkpoints at the root and at the end of its last message = the pin) makes the head's end
// the deepest checkpoint, so the file then holds the root and the head's end.  It is sent here, inside the warm-up's turn of the queue
// (nothing else goes to Strata between it and the save), and only when the head ends with a user message (the moved reminders): a head of
// system messages only gets no head-only request and no file.  Any failure: no file (today's path).
const HEAD_ONLY_TAIL_MAX = 512;   // the warm-up's own tail (its short user message and the turn marks) is at most this many tokens
const BALT_MODEL_RE = /(?:^|[\s_-])(?:Mistral-5-Nano|Balt)(?:$|[\s_-])/i;
function isBaltSystemOnlyToolsOmitted(job, wj) {
  // 12/31 0.3.0 (Finding #3): Mistral-5-Nano (Balt) Tekken chat template only renders [AVAILABLE_TOOLS]
  // when a user message is present. Sending a system-only headOnlyBody ([system] + tools, no user message)
  // evaluates ~1,181 tokens instead of ~6,448, clobbering the engine's warmed 6,448-tok pinned KV
  // (causing Turn 1 to re-read ~5,359 tokens) and causing firstUseHeadFile to save a corrupt 1,181-tok
  // head file. When moved <system-reminder> user messages ARE present (sys === false), tools render
  // normally and head-only works as usual.
  if (!wj || !Array.isArray(wj.tools) || !wj.tools.length) return false;
  const mid = String((job && job.mid) || headModelName() || "");
  if (BALT_MODEL_RE.test(mid)) return true;
  const em = effortMap();
  return !!(em && typeof em === "object" && em.none);
}
function headOnlyBody(job, noPark = false) {
  let wj = null;
  try { wj = JSON.parse(job.body.toString("utf8")); } catch { return null; }
  const hb = wj && headOf(wj);
  if (!hb) return null;
  const msgs = hb.messages;
  const sys = !!msgs.length && msgs[msgs.length - 1].role !== "user";   // the head ends with its system/developer message(s): nothing was moved
  if (!msgs.length || (sys && !HEAD_SYSTEM_ONLY)) return { noUser: true };
  if (sys && isBaltSystemOnlyToolsOmitted(job, wj)) return { noUser: true, sysToolsOmitted: true };
  const b = { ...wj, messages: msgs, stream: false, max_tokens: 1, strata_prefix: { ...(wj.strata_prefix || {}), messages: msgs.length } };
  delete b.stream_options;
  delete b.max_completion_tokens;
  if (noPark && engineCkpt0KeepsPin()) b.strata_checkpoint = false;   // 0.3.0-beta.5.3 (E2-B53-2) / Decision #35: only when ckpt=0 keeps pin= & SAVE
  // 15:4x (F3): tail skip 0, so the head file is the same whatever R the engine (or the request) has (HEAD_WARM_BY_MODEL=0: as before)
  if (WARM_BY_MODEL || (HEAD_FILE_PERSIST && engineId())) b.strata_tune = { ...(b.strata_tune && typeof b.strata_tune === "object" ? b.strata_tune : {}), tail_skip: 0 };   // 16:2x: E2 low 1
  return sys ? { body: b, sys: true } : { body: b };
}
// the drive's room for a head file (the same floor as the normal files: CAP_FREE_FLOOR)
function headRoomOk() {
  try {
    const st = fs.statfsSync(DIR);
    if (Number(st.bavail) * Number(st.bsize) - HEAD_FILE_GUESS < CAP_FREE_FLOOR) { log(`  head skipped (the drive would keep less than ${gib(CAP_FREE_FLOOR)} GiB free: no head file)`); return false; }
  } catch { /* free space unknown: as for the normal files */ }
  return true;
}
// the head-only request (prevTop: Strata's last request before it); lastId follows a request Strata recorded
async function sendHeadOnly(job, prevTop, ho, signal) {
  const url = (job.req && typeof job.req.url === "string" && job.req.url) || "/v1/chat/completions";
  const t0 = Date.now();
  const hr = await call("POST", url, ho.body, 60000, signal);   // E2 13:28 low 2: the head is reused almost whole (60 s, not 300)
  const top2 = await lastRequest();
  const fresh = !!top2 && !!prevTop && top2.id !== prevTop.id;   // Strata recorded the head-only request
  if (fresh) lastId = top2.id;
  const errBody = !!ho.sys && hr.status === 200 && !!(hr.body && hr.body.error);   // 15:0x: a system-only head refused in an answer's body
  const out = { ok: hr.status === 200 && fresh && !errBody, fresh, status: hr.status, secs: ((Date.now() - t0) / 1000).toFixed(1),
    failed: hr.status !== 200 ? why(hr) : errBody ? `an error in the answer (${String(hr.body.error.message || "").slice(0, 80)})` : "Strata recorded no request" };
  if (out.ok) {
    out.P = top2.prompt_tokens || 0;
    out.R = top2.reused || 0;
    out.K = top2.prompt_read ?? out.P - out.R;
    log(`  head-only request${ho.sys ? " (system only)" : ""}: prompt ${fmt(out.P)} (reused ${fmt(out.R)}, read ${fmt(out.K)}), checkpoints from the engine line not available here`);
  }
  return out;
}
// save the head file (Strata holds the head alone after a head-only request whose prompt was P) and list it; false: refused
async function writeHeadFile(job, P, note = "", runOnly = false) {   // runOnly (E2 16:12): no eid - this run only
  if (ramCacheMode() === "ram-only") return false;   // GH#26 Patch Set 14: strictly zero SSD head writes in ram-only
  const file = `head-${slugOf(job.mid)}-${job.headKey}.bin`;
  const r = await slots("save", file);
  if (r.status !== 200) {
    stats.refusals++;
    log(`  head file not saved: ${why(r)} (${(r.ms / 1000).toFixed(1)} s)`);
    return false;
  }
  // E2 12:39 low 1 (13:33: from the head-only request's prompt): what a restore must give back - the head less a few tokens (the pin is at
  // the end of the head's last message, the prompt's generation marks come after it), so a file that gives back only the root is marked too
  const want = Math.max(HEAD_FILE_MIN_REUSED, P - 64);
  // 12/12 (B, fix 1): Strata saved fewer tokens than the head (another request came between the head-only request and the save): the file
  // is deleted and not listed (an older entry of the same name goes too: the file was just overwritten); false = not saved
  const nSaved = r.body && typeof r.body.n_saved === "number" ? r.body.n_saved : null;
  if (nSaved !== null && nSaved < want) {
    try { fs.unlinkSync(path.join(DIR, file)); } catch { /* not there */ }
    if (headFiles.some((x) => x.file === file)) { headFiles = headFiles.filter((x) => x.file !== file); writeHeadFiles(); }
    stats.head_short = (stats.head_short || 0) + 1;
    log(`  head file not kept ${file}: Strata saved ${fmt(nSaved)} tokens, the head wants ${fmt(want)} or more (a request came between the head-only request and the save)`);
    return false;
  }
  const h = { file, mid: job.mid, key: job.headKey, seq: HEAD_FIRST_USE ? job.seq.slice(0, job.hn) : job.seq, hn: job.hn, tokens: r.body && r.body.n_saved,
    bytes: r.body && r.body.n_written, want, run: HEAD_RUN, at: Date.now(), usedAt: Date.now(), ...(HEAD_FILE_PERSIST && engineId() && !runOnly ? { eid: engineId() } : {}) };
  // 14:04 (the manager): several heads of one model may stay (efforts, an old and a new head); only HEAD_FILES_MAX in all, the least used goes.
  // HEAD_FIRST_USE=0 (E2 14:16 mid 1): as 9d29fc37 - a model keeps one head file
  if (!HEAD_FIRST_USE) for (const old of headFiles.filter((x) => x.file !== file && x.mid === job.mid)) dropHeadFile(old, "another head of this model");
  headFiles = headFiles.filter((x) => x.file !== file);
  headFiles.push(h);
  while (headFiles.length > HEAD_FILES_MAX) dropHeadFile([...headFiles].sort((a, b) => a.usedAt - b.usedAt)[0], `more than ${HEAD_FILES_MAX} head files`);
  writeHeadFiles();
  stats.head_saves = (stats.head_saves || 0) + 1;
  log(`  head file saved ${file} (${fmt(h.bytes)} bytes, ${fmt(h.tokens)} tokens, ${(r.ms / 1000).toFixed(1)} s)${note}`);
  return true;
}
async function saveHeadFile(job, top) {
  if (ramCacheMode() === "ram-only") { log(`  head skipped (ram-only: no SSD write)`); return; }
  if (!job.headKey || !warmed) return;
  if (!warmed.pinned) { log(`  head skipped (the warm-up was read without a pin: no head file)`); return; }
  if (job.gone) { log(`  head skipped (the warm-up was cancelled: no head file)`); return; }
  if (slotsOff()) return;
  const have = headFiles.find((h) => usableHead(h) && !h.bad && sameHead(h, job));   // 12/12 (B): a bad file is no file
  if (have) {   // 19:4x: a start's warm-up read again (HEAD_WARM_FROM_FILE off) uses its head's file as a served one did (the LRU order)
    if (have.run !== HEAD_RUN) { have.usedAt = Date.now(); writeHeadFiles(); }
    log(`  head file kept ${have.file} (written in ${have.run === HEAD_RUN ? "this run" : "an earlier run"})`);
    return;
  }
  if (!headRoomOk()) return;
  // the head-only request
  const ho = headOnlyBody(job, true);
  if (!ho) { log(`  head skipped (the warm-up's head could not be read: no head-only request)`); return; }
  if (ho.noUser) {
    log(ho.sysToolsOmitted
      ? `  head skipped (system-only head omits tools on this model: keeping the warm-up's head in Strata)`
      : `  head skipped (the head ends with no user message: no head-only request)`);
    return;
  }
  const o = await sendHeadOnly(job, top, ho);
  if (o.fresh) warmed = { ...warmed, id: lastId };   // Strata holds the head alone now (its pin as the warm-up's)
  if (!o.ok) {
    if (o.fresh) warmed = null;   // Strata took a request but did not answer it well: what it holds is unknown (no "from the warm-up")
    log(`  head skipped (the head-only request failed: ${o.failed}, ${o.secs} s: no head file)`);
    return;
  }
  const W = top.prompt_tokens || 0;
  if (!(o.P > 0 && o.P <= W && W - o.P <= HEAD_ONLY_TAIL_MAX)) {
    warmed = null;   // what Strata read was not the head: it is not known to hold it
    firstUseFailed.add(`${job.mid}|${job.headKey}`);   // 12/31 Finding #3 defense-in-depth: do not retry the same mismatched head-only call on Turn 1
    log(`  head skipped (the head-only request's prompt ${fmt(o.P)} is not the warm-up's head (the warm-up's prompt ${fmt(W)}): no head file)`);
    return;
  }
  if (job.gone) { log(`  head skipped (the warm-up was cancelled: no head file)`); return; }
  await writeHeadFile(job, o.P);
}
// 14:04 (the manager): a head first used in this run without a warm-up of it (a fresh home with no warm-head.json, the first start after an
// update - warm-head.json holds the head before (A) -, a model switch, another reasoning effort: the head's key holds the effort).  after()
// of a new chat's first request that was read with its pin and whose head has no head file in this run: (1) the conversation Strata holds
// (this chat's first turn) is saved now, as prepare() would before a switch; (2) the head-only request of this request's head; (3) the head
// file.  All in this request's turn of the queue: the next request (dsh's title helper) comes after.  Any failure: no head file; what
// Strata holds is then this chat (the head-only request not taken), the head alone (taken and answered), or unknown (live null).
async function firstUseHeadFile(job, top) {
  if (ramCacheMode() === "ram-only") return;   // GH#26: ram-only avoids SSD writes
  if (headFiles.some((x) => usableHead(x) && !x.bad && sameHead(x, job))) return;   // this run has it (12/12 B: a bad one is dropped and made again; HEAD_BAD_MAX)
  const fk = `${job.mid}|${job.headKey}`;
  if (firstUseFailed.has(fk)) {   // E2 14:16 low 1: once per head in a run
    if (!firstUseSaid.has(fk)) { firstUseSaid.add(fk); log(`  head file skipped (first use failed earlier in this run)`); }
    return;
  }
  if (job.pin !== "added" && job.pin !== "own") { log(`  head skipped (first use: the request was read without a pin: no head file)`); return; }
  if (slotsOff() || !live) return;
  const ho = headOnlyBody(job);
  if (!ho) return;
  if (ho.noUser) {
    log(ho.sysToolsOmitted
      ? `  head skipped (system-only head omits tools on this model: no head-only request)`
      : `  head skipped (the head ends with no user message: no head-only request)`);
    return;
  }
  if (!headRoomOk()) return;
  // (1) this chat first: a file for its next turn (Strata will hold the head alone after this)
  if (!live.fresh) {
    if (live.noSave || live.tokens < MIN_SAVE_TOKENS) { log(`  head skipped (first use: this chat's turn could not be saved first (${live.noSave ? "a summary" : `short, ${fmt(live.tokens)} tokens`}): no head-only request)`); return; }
    await save([]);
    if (!live || !live.fresh) { log(`  head skipped (first use: this chat's turn was not saved: no head-only request)`); return; }
  }
  // (2) the head-only request
  const o = await sendHeadOnly(job, top, ho);
  if (!o.ok) {
    firstUseFailed.add(fk);
    if (o.fresh) live = null;   // Strata took it but did not answer it well: what it holds is unknown
    log(`  head skipped (the head-only request failed: ${o.failed}, ${o.secs} s: no head file)`);
    return;
  }
  // the head is shorter than this request's prompt and at least what this request reused (a new chat reuses at most its head)
  const W = top.prompt_tokens || 0;
  if (!(o.P > 0 && o.P < W && o.P >= (top.reused || 0))) {
    firstUseFailed.add(fk);
    live = null;
    log(`  head skipped (the head-only request's prompt ${fmt(o.P)} is not this request's head (its prompt ${fmt(W)}, reused ${fmt(top.reused)}): no head file)`);
    return;
  }
  // Strata holds the head alone now, its end the deepest checkpoint: as after a warm-up (live unknown as a conversation, warmed = this head),
  // so a new chat of this head goes on from it ("new (from the warm-up)", pinMem true) and this chat's next turn restores the file of (1)
  // (as live = the head, a turn of this chat sent next would have "continued" from the head and read its first turn again)
  live = null;
  warmed = { id: lastId, seq: job.seq.slice(0, job.hn), pinned: true };
  // (3) the head file
  // E2 16:12 (new low 1): the head's KV was read by this request at its own tail skip (the engine's tail skip reaches the prompt's read too);
  // with R not 0 the file is for this run only (no eid: not used after a restart, dropped at the next start)
  const runOnly = HEAD_FILE_PERSIST && !!engineId() && job.tail !== 0;   // E2 16:15: only an explicit 0 makes a file for later runs
  if (!(await writeHeadFile(job, o.P, " (first use of this head in this run)" + (runOnly ? `; this run only: tail skip ${job.tail === null || job.tail === undefined ? "of the start" : job.tail}` : ""), runOnly))) firstUseFailed.add(fk);
}
// --- the other efforts' heads read in the background (12/10 16:1x engine 3; the author's decision 16:0x through the manager: read the heads of the other
// reasoning efforts in the background after the start and keep them; relay side only, engine 1 F2: closing the request stops the engine in about 1 s) ---
//  - when the warm-up's head is in Strata (its answer, or its head file restored) and nothing waits, the relay reads, one by one, the head of
//    each other effort the model takes (effortsFor: dsh's offer and the model's chat template, below)
//    with only reasoning_effort replaced - as a head-only request (tail skip 0), and saves its head file (as the first use does); an effort
//    whose head already has a usable file is skipped.  At the end the warm-up's head file is restored again, so Strata holds the main
//    effort's head as before (the next new chat goes on from it: "new (from the warm-up)").
//  - it runs with busy set: a request that comes meanwhile waits in the queue; its arrival aborts the head-only request in flight at once
//    (AbortController), saves nothing more and restores nothing (what Strata holds is then unknown: the request takes today's path, e.g. its
//    head file), logs "prefetch cancelled for #n after X ms", and no more prefetch in this run (the simpler safe form).  Never while a real
//    request is in flight or queued; never after a real request ran (its conversation would be lost unsaved).
//  - head files: up to HEAD_FILES_MAX (6 with this; 4 before) - one model's 3 efforts and another's (Melc-L about 273 MB, Sync-S 441 MB each).
// HEAD_EFFORT_PREFETCH=0: none of this (the head files' cap stays 4).
// E2 16:15 (mid 1, low 2): the efforts per model - what dsh offers (the dsh profile cordis.patch.yml: off=none, low, medium, high, the same
// for every strata-rN) and what the model's chat template takes: Melc (Qwen4-35B-A3B, melc-shared\tokenizer\chat_template.jinja 99-100:
// xhigh, high, low, off) -> low, high; Sync (Qwen3.8-Flash-Next, tokenizer\chat_template.jinja 60-64: xhigh, medium, low; high is read as
// xhigh) -> low, medium, high (dsh sends high, not xhigh: no two names of one rendering).  "none" (dsh's off) neither takes.  A model not in
// the table: the efforts recorded for it in warm-head.json (dsh sent them).  HEAD_PREFETCH_EFFORTS (a list) narrows the table's set.
// 12/19 engine 3 (the owner 12/19 10:37: Melc-L offers Off, Low, High and Extra high; Sync Off, Low, Medium and Extra high): the table is
// in dsh's ids and the rows' effort_map names them for the model (run\effort-map.json) - Melc medium -> high and high -> xhigh, so
// its three ids are three prompts now (before, medium and high were both the template's high: two heads); Sync high -> xhigh (the
// prompt it was: serve read high as xhigh).  One model's three heads and another's are HEAD_FILES_MAX (6)
const EFFORTS_BY_BASE = {
  "Qwen4-35B-A3B": ["low", "medium", "high"],
  "Qwen3.8-Flash-Next": ["low", "medium", "high"],
  "Mistral-5-Nano": ["low", "medium", "high"],
};
const KNOWN_MODEL_EFFORTS_RE = /^(?:Sync|Melc|Balt)(?:\s+v\d+\b|-[A-Za-z0-9]+)/i;
const PREFETCH_ONLY = process.env.HEAD_PREFETCH_EFFORTS ? String(process.env.HEAD_PREFETCH_EFFORTS).split(",").map((x) => x.trim()).filter((x) => /^[a-z]{1,16}$/.test(x)) : null;
function effortsFor(mid) {
  const s = String(mid || "").trim();
  // 1. Authoritative per-model efforts from run\effort-map.json (catalog "efforts") when present
  let list = mapModelEfforts(s);
  // 2. Prefix match against known base families (handles multi-word v2 names like "Qwen3.8-Flash-Next Sync v2 M (FITQ v2.0.0)")
  if (!list) {
    const baseKey = Object.keys(EFFORTS_BY_BASE).find((k) => s === k || s.startsWith(k + " "));
    if (baseKey) list = EFFORTS_BY_BASE[baseKey];
  }
  // 3. Bare v2/v1 family display names without base prefix (e.g. "Sync v2 S (FITQ v2.0.0)", "Balt v2 M (FITQ v2.0.0)", "Sync-S")
  if (!list && KNOWN_MODEL_EFFORTS_RE.test(s)) list = ["low", "medium", "high"];
  // 4. Fallback to efforts previously recorded in warm-head.json for unknown custom models
  if (!list) list = [...new Set(heads.filter((h) => h.model_id === mid).map((h) => effortOf(h.body)).filter((x) => typeof x === "string"))];
  return PREFETCH_ONLY ? list.filter((x) => PREFETCH_ONLY.includes(x)) : list;
}
let prefetchPending = null;   // the warm-up job whose head is in Strata now (prefetch starts from it when the queue is idle)
let prefetchRun = null;       // {ctl, done}: the prefetch running now
let prefetchOff = false;      // a real request cancelled one, or one ran: no more in this run
let decodePrewarmDone = false;   // 0.3.0-beta.5.4 (E2-B54-1) + Patch Set 31 (D48-1): latched on HTTP 200 or >=2 non-cancelled failures
let decodePrewarmAttempts = 0;   // 0.3.0 Patch Set 31 (D48-1): failed attempt counter (cap 2)
const effortOf = (j) => (j && j.reasoning_effort !== undefined ? j.reasoning_effort : j && j.chat_template_kwargs && typeof j.chat_template_kwargs === "object" ? j.chat_template_kwargs.reasoning_effort : undefined);
function withEffort(j, e) {
  const b = JSON.parse(JSON.stringify(j));
  if (b.reasoning_effort !== undefined) b.reasoning_effort = e;
  if (b.chat_template_kwargs && typeof b.chat_template_kwargs === "object" && b.chat_template_kwargs.reasoning_effort !== undefined) b.chat_template_kwargs.reasoning_effort = e;
  return b;
}
// pump(), when it ends with nothing queued
function startPrefetch() {
  if (!HEAD_EFFORT_PREFETCH || !HEAD_FILE_KEEP || ramCacheMode() === "ram-only" || prefetchOff || prefetchRun || !prefetchPending || busy || draining || hasLiveOrReal() || queue.length || slotsOff()) {
    if (hasLiveOrReal()) prefetchPending = null;
    return;
  }
  const wjob = prefetchPending;
  prefetchPending = null;
  const ctl = { cancelled: false, by: null, at: 0, abort: null };
  busy = true;
  const done = (async () => {
    try { await prefetchEfforts(wjob, ctl); } catch (e) { log(`  prefetch failed: ${e.stack || e.message}`); }
    if (ctl.cancelled) log(`prefetch cancelled for #${ctl.by} after ${Date.now() - ctl.at} ms`);
    prefetchRun = null;
    busy = false;
    pump();
  })();
  prefetchRun = { ctl, done };
}
// chat() of a real request: no prefetch after it, and the one running stops now (the request waits in the queue until it has)
function cancelPrefetch(job) {
  prefetchPending = null;
  prefetchOff = true;
  if (!prefetchRun || prefetchRun.ctl.cancelled) return;
  const c = prefetchRun.ctl;
  c.cancelled = true;
  c.by = job.n;
  c.at = Date.now();
  if (c.abort) c.abort.abort();
}
// 12/26 engine 3 (the manager 21:47): the warm-up's head file was refused at the end of the prefetch: before, the file was only dropped, and
// the next new chat read its whole head (12/26 21:18, 9,854 tokens).  Now the head-only request is sent (1 token when the engine still holds
// the pinned head, the head otherwise) and the file is saved again, in the prefetch's turn; a real request stops it as it stops the prefetch.
// true: Strata holds the head alone (as after a warm-up), whether the file could be saved or not
async function remakeHead(job, ctl) {
  live = null; warmed = null;
  if (ctl.cancelled || !headRoomOk()) return false;
  const ho = headOnlyBody(job, true);
  if (!ho || ho.noUser) return false;
  const top = await lastRequest();
  if (ctl.cancelled) return false;
  ctl.abort = new AbortController();
  const o = await sendHeadOnly(job, top, ho, ctl.abort.signal);
  ctl.abort = null;
  if (ctl.cancelled) {
    const t0 = Date.now();
    while (Date.now() - t0 < 3000) {
      const t = await lastRequest();
      if (t && (!top || t.id !== top.id)) break;   // the partial request is recorded: the engine has let it go
      await sleep(100);
    }
    return false;
  }
  if (!o.ok || !(o.P >= HEAD_FILE_MIN_REUSED)) { log(`  prefetch: the head could not be read again (${o.ok ? `its prompt ${fmt(o.P)}` : o.failed}): no head file`); return false; }
  warmed = { id: lastId, seq: job.seq.slice(0, job.hn), pinned: true };
  await writeHeadFile(job, o.P, " (made again: the one before was refused)");
  return true;
}
async function prefetchEfforts(job, ctl) {
  if (ramCacheMode() === "ram-only") return;
  checkEngineId();
  let wj = null;
  try { wj = JSON.parse(job.body.toString("utf8")); } catch { return; }
  const main = effortOf(wj);
  // 12/18 (Balt-M): wj is the body that was sent (mapped); the efforts below are dsh's ids - compare in dsh's ids, send mapped
  const em = /^strata-r[0-9]+$/.test(String(wj && wj.model || "")) ? effortMap() : {};
  const mainDsh = Object.keys(em).find((k) => em[k] === main) || main;
  const mainFile = headFiles.find((x) => usableHead(x) && !x.bad && sameHead(x, job));
  if (typeof main !== "string" || !mainFile) { log(`  prefetch skipped (${typeof main !== "string" ? "no effort in the head" : "no head file of the warm-up's head"})`); return; }
  const hname = headModelName();
  let touched = false;
  const efforts = effortsFor(job.mid);
  for (const e of efforts) {
    if (ctl.cancelled) break;
    if (e === mainDsh) continue;
    const vb = withEffort(wj, e);
    const hb = headOf(vb);
    if (!hb) break;
    const pj = { n: job.n, mid: job.mid, hn: job.hn, seq: seqOf(vb), headKey: hash(hname ? { ...hb, model: null } : hb), body: Buffer.from(JSON.stringify(mappedEffortBody(vb, em)), "utf8"), req: job.req };
    if (headFiles.some((x) => usableHead(x) && !x.bad && sameHead(x, pj))) { log(`  prefetch: effort ${e} has a head file already`); continue; }
    if (!headRoomOk()) break;
    const ho = headOnlyBody(pj, true);
    if (!ho || ho.noUser) break;
    const top = await lastRequest();
    if (ctl.cancelled) break;
    ctl.abort = new AbortController();
    touched = true;
    const o = await sendHeadOnly(pj, top, ho, ctl.abort.signal);
    ctl.abort = null;
    if (ctl.cancelled) {   // aborted (or answered just as it was): nothing is saved; E2 16:15 low 1: the engine's read stopped before going on
      const t0 = Date.now();
      let seen = false;
      while (Date.now() - t0 < 3000) {
        const t = await lastRequest();
        if (t && (!top || t.id !== top.id)) { seen = true; break; }   // the partial request is recorded: the engine has let it go
        await sleep(100);
      }
      log(`  prefetch: the engine ${seen ? "let the aborted read go" : "showed no stop of the read"} in ${Date.now() - t0} ms`);
      break;
    }
    if (!o.ok && o.status >= 400 && o.status < 500 && !o.fresh) { log(`  prefetch: effort ${e} refused (${o.failed}): the next one`); continue; }   // E2 16:15 mid 1
    if (!o.ok) { log(`  prefetch: the head-only request of effort ${e} failed (${o.failed}): stopped`); break; }
    const Pm = (mainFile.want || HEAD_FILE_MIN_REUSED) + 64;
    if (Math.abs(o.P - Pm) > 256) { log(`  prefetch: effort ${e}'s prompt ${fmt(o.P)} is not near the main head's (${fmt(Pm)}): stopped`); break; }
    if (ctl.cancelled) break;
    await writeHeadFile(pj, o.P, ` (prefetched: effort ${e})`);
  }
  // 0.3.0-beta.5.4 (E2-B54-1) + Patch Set 31 (D48-1): short Japanese+tech decode prewarm (adapt ON, ckpt=0 -> 0 RamSlotCache slots)
  // Executed BEFORE `if (!touched) return;` so 2nd+ startups (all 3 head-*.bin already persisted) warm VRAM experts too.
  if (HEAD_DECODE_PREWARM && !decodePrewarmDone && !ctl.cancelled && engineKeepsParked() && mainFile) {
    const hbMain = headOf(wj);
    if (hbMain && Array.isArray(hbMain.messages) && hbMain.messages.length) {
      // D48-1: if effort prefetch ran (touched===true), Strata currently holds another effort's KV;
      // restore mainFile BEFORE decode prewarm (~93 ms) so prewarm prefills ~27 user tokens instead of 9,779!
      if (touched) {
        const rPre = await slots("restore", mainFile.file);
        if (ctl.cancelled) { live = null; warmed = null; return; }
        if (rPre.status !== 200) {
          stats.refusals++;
          log(`  prefetch: pre-prewarm restore of ${mainFile.file} refused (${why(rPre)}): skipping decode prewarm`);
          live = null; warmed = null;
          if (rPre.status === 404 || rPre.status === 400) { dropRefusedHead(mainFile, rPre); await remakeHead(job, ctl); }   // 12/26
          return;
        }
        if (!engineKeepsParked()) clearRamMirror("warm head file restore cleared engine RAM cache");
        mainFile.usedAt = Date.now();
        writeHeadFiles();
        log(`  prefetch: restored ${mainFile.file} before decode prewarm (${fmt(rPre.body && rPre.body.n_restored)} tokens, ${(rPre.ms / 1000).toFixed(1)} s)`);
      }
      const url = (job.req && typeof job.req.url === "string" && job.req.url) || "/v1/chat/completions";
      const prewarmBody = {
        ...wj,
        messages: [
          ...hbMain.messages,
          { role: "user", content: "実装方針と検証手順を日本語で簡潔に箇条書きで答えてください。" },
        ],
        stream: false,
        max_tokens: HEAD_DECODE_PREWARM_TOKENS,
        temperature: 0.2,
        strata_checkpoint: false,
        strata_tune: { ...(wj.strata_tune && typeof wj.strata_tune === "object" ? wj.strata_tune : {}), tail_skip: 0 },
      };
      delete prewarmBody.stream_options;
      delete prewarmBody.max_completion_tokens;
      // 12/26 engine 3 (the manager 21:47): the head's end is marked here too (as in the head-only request).  When another request took the
      // engine between the warm-up and this one, this one reads the whole head again: without the mark the next new chat could not go back
      // to the head's end (12/26 21:18: 9,754 tokens in common, reused 0).  Held already, the mark changes nothing
      if (engineCkpt0KeepsPin()) prewarmBody.strata_prefix = { messages: hbMain.messages.length };
      else delete prewarmBody.strata_prefix;
      const topBefore = await lastRequest();
      if (!ctl.cancelled) {
        const tp0 = Date.now();
        ctl.abort = new AbortController();
        touched = true;
        const hr = await call("POST", url, prewarmBody, HEAD_DECODE_PREWARM_TIMEOUT_MS, ctl.abort.signal);
        ctl.abort = null;
        if (ctl.cancelled) {
          const t0 = Date.now();
          let seen = false;
          while (Date.now() - t0 < 3000) {
            const t = await lastRequest();
            if (t && (!topBefore || t.id !== topBefore.id)) { seen = true; break; }
            await sleep(100);
          }
          log(`  prefetch: the engine ${seen ? "let the aborted decode prewarm go" : "showed no stop of the decode prewarm"} in ${Date.now() - t0} ms`);
        } else {
          const topAfter = await lastRequest();
          if (topAfter && (!topBefore || topAfter.id !== topBefore.id)) lastId = topAfter.id;
          if (hr.status === 200) {
            decodePrewarmDone = true;
            stats.decode_prewarms++;
            log(`  prefetch: Japanese decode prewarm done (${HEAD_DECODE_PREWARM_TOKENS} tok max, ${((Date.now() - tp0) / 1000).toFixed(1)} s)`);
          } else {
            decodePrewarmAttempts++;
            if (decodePrewarmAttempts >= 2) decodePrewarmDone = true;
            log(`  prefetch: Japanese decode prewarm failed (${why(hr)}, attempt ${decodePrewarmAttempts}/2, ${((Date.now() - tp0) / 1000).toFixed(1)} s)`);
          }
        }
      }
    }
  }
  if (ctl.cancelled) { live = null; warmed = null; return; }   // what Strata holds is unknown: the request that came takes today's path
  if (!touched) return;                                         // nothing was sent: Strata still holds the main head
  const r = await slots("restore", mainFile.file);              // the main effort's head back in Strata
  if (r.status !== 200) {
    stats.refusals++;
    log(`  prefetch: the warm-up's head file was refused (${why(r)}): Strata holds another effort's head`);
    live = null; warmed = null;
    if (r.status === 404 || r.status === 400) { dropRefusedHead(mainFile, r); await remakeHead(job, ctl); }   // 12/26
    return;
  }
  const top = await lastRequest();
  if (!engineKeepsParked()) clearRamMirror("warm head file restore cleared engine RAM cache");
  live = null;
  warmed = { id: top ? top.id : null, seq: job.seq.slice(0, job.hn), pinned: true, fromFile: true };
  mainFile.usedAt = Date.now();
  writeHeadFiles();
  log(`  prefetch: the warm-up's head back from ${mainFile.file} (${fmt(r.body && r.body.n_restored)} tokens, ${(r.ms / 1000).toFixed(1)} s)`);
}
// prepare(): put the head file back (true) - the caller sends the request right after it; false: refused (today's path follows)
async function restoreHead(h, job) {
  const r = await slots("restore", h.file);
  if (r.status !== 200) {
    stats.refusals++;
    log(`  head restore refused: ${why(r)} (${(r.ms / 1000).toFixed(1)} s)`);
    if (r.status === 404 || r.status === 400) dropRefusedHead(h, r);
    if (!(r.status === 503 && r.body && r.body.error && r.body.error.kind === "memory")) { live = null; lastId = null; }
    return false;
  }
  if (!(ramLastCc && ramLastCc.restore_keeps_parked === true)) {
    clearRamMirror("head file restore cleared engine RAM cache");   // GH#26: generate.cpp RESTORE calls conversations.clear()
  }
  live = { seq: h.seq, tokens: r.body.n_restored, fresh: true, pinned: true, hn: h.hn, pinMem: true, ck: curKey() };   // the head file holds the head's end; 12/15 (a) ck
  h.usedAt = Date.now();
  writeHeadFiles();
  job.headFile = h;
  stats.restores++;
  stats.restore_ms += r.ms;
  stats.head_restores = (stats.head_restores || 0) + 1;
  log(`  head restored ${h.file}: ${fmt(r.body.n_restored)} tokens, ${(r.ms / 1000).toFixed(1)} s`);
  return true;
}
// --- end of head files ---

// 0.3.0-beta.5.3 (E2-B53-3): pin shared prefix when parallel forked siblings are already queued behind job.
function applyForkPin(job, restoredMsgs = 0) {
  if (!FORK_PIN_QUEUE || job.forkPin || job.warm || job.compaction || job.first || (job.images || 0) > 0 || job.pin !== "added" || !queue.length) return;
  let forkMsgs = 0, matchCount = 0;
  for (const q of queue) {
    if (q.gone || q.warm || q.compaction || q.mid !== job.mid || q.headKey !== job.headKey) continue;
    if (job.chat && q.chat && q.chat === job.chat) continue;
    const c = lcp(job.seq, q.seq);
    if (c > job.hn && c < job.seq.length) {
      const shared = c - 1;
      if (shared > forkMsgs) forkMsgs = shared;
      matchCount++;
    }
  }
  if (!matchCount || forkMsgs <= restoredMsgs) return;
  try {
    const parsed = JSON.parse(job.body.toString("utf8"));
    if (!parsed || !Array.isArray(parsed.messages) || forkMsgs >= parsed.messages.length) return;
    parsed.strata_prefix = { messages: forkMsgs };
    job.body = Buffer.from(JSON.stringify(parsed), "utf8");
    job.forkPin = true;
    stats.fork_pins = (stats.fork_pins || 0) + 1;
    log(`  fork pin: pinning ${forkMsgs} shared messages for ${matchCount} queued sibling(s)`);
  } catch { /* keep original body */ }
}

// Before a request: keep it as it is when it continues what Strata holds; otherwise save that and restore the longest
// saved conversation the request continues, when that reaches further than what Strata would reuse anyway.
async function prepare(job) {
  if (job.startupWarm) {
    job.note = "startup warm";
    const { cc } = await fetchMetrics();
    if (cc !== undefined) syncRamState(cc);
    return;
  }
  if (job.warm) {   // 11/18 W11: no save or restore around a warm-up (15:5x: but a usable head file of its head serves it)
    job.note = "warm head";
    // 0.3.0-beta.5.3 (E2-B53-2): populate ramLastCc before warm-up #1; inject strata_checkpoint=false on engines
    // that preserve RamSlotCache on restore (after chat() computed job.pin="own", so warmed.pinned stays true).
    const { cc } = await fetchMetrics();
    if (cc !== undefined) syncRamState(cc);
    if (HEAD_FILE_KEEP && HEAD_FILE_PERSIST && HEAD_WARM_FROM_FILE && job.headKey && !slotsOff()) await serveWarmFromFile(job);   // 19:4x: "1" only
    if (!job.served && engineCkpt0KeepsPin()) {
      try {
        const wb = JSON.parse(job.body.toString("utf8"));
        if (wb && typeof wb === "object" && wb.strata_checkpoint !== false) {
          wb.strata_checkpoint = false;
          job.body = Buffer.from(JSON.stringify(wb), "utf8");
        }
      } catch { /* keep original warm body */ }
    }
    return;
  }
  // 12/15 (a): the key this request is read under (after() gives it to live, save() to the file); (d): Strata's last request before
  // this one is sent (topBefore: its id, null = none; undefined = /metrics did not answer, after() then uses lastId as before)
  const k = curKey();
  job.ck = k;
  job.reread = null;   // 12/15 (b): prepare() runs again after a hold
  job.topBefore = undefined;   // 12/15 (d; E2 16:19 small 1): nor the first try's value when this try passes through (slotsOff)
  job.ramHit = null; job.ramOutgoing = null; job.ccBefore = null;   // 12/22 GH#26
  const seenTop = (t) => { job.topBefore = t === undefined ? undefined : t ? t.id : null; };
  if (live && isPrefix(live.seq, job.seq)) {
    // 11/13: only while Strata still holds it (an unanswered /metrics keeps the old belief, as a failed check did not drop it before)
    const { top, cc } = await fetchMetrics();
    seenTop(top);
    if (cc !== undefined) syncRamState(cc);
    if (top === undefined || (top && top.id === lastId)) {
      // 0.3.0-beta.5.3 (E2-B53-3): live-fork parent disk backup before child extends live in-place
      if (job.chat && live.chat && job.chat !== live.chat && ramCacheMode() !== "ram-only" && !slotsOff()
          && !live.fresh && !live.noSave && !job.compaction && live.tokens >= MIN_SAVE_TOKENS) {
        log(`  live-fork parent backup: saving live chat before child …${job.chat.slice(-6)} extends it`);
        await save([]);
      }
      applyForkPin(job, live.seq.length - 1);
      job.note = job.compaction ? "continues (summary)" : "continues";
      stats.continued++;
      return;
    }
    log(`  Strata answered someone else since (or restarted): what it holds is unknown`);
    live = null;
  }
  const mode = ramCacheMode();
  const { top, cc } = await fetchMetrics();
  seenTop(top);
  if (cc !== undefined) syncRamState(cc);
  if (live && !(top && top.id === lastId)) {
    log(`  Strata answered someone else since (or restarted): what it holds is unknown`);
    live = null;
  }
  const ramOn = isRamActive(cc);
  if (ramOn) job.ccBefore = cc ? { ...cc } : null;
  const common = live ? lcp(live.seq, job.seq) : 0;
  // 12/22 GH#26: check engine RAM conversation cache first so active multi-agent switches avoid SSD save/restore
  // (and avoid generate.cpp's RESTORE -> conversations.clear() wiping out every other parked agent!).
  const ramBest = ramOn
    ? ramParked.filter((p) => keyOk(p, k) && p.seq.length < job.seq.length && isPrefix(p.seq, job.seq) && p.seq.length > common)
        .sort((a, b) => b.seq.length - a.seq.length)[0] || null
    : null;
  if (slotsOff() && !ramOn) { job.note = "pass"; return; }
  const ssdBest = (!slotsOff() && mode !== "ram-only")
    ? entries.filter((e) => keyOk(e, k) && e.seq.length < job.seq.length && isPrefix(e.seq, job.seq) && e.seq.length > common)   // 12/15 (a): of this key; 0.3.0-beta.5.4 (#32): strict prefix (< job.seq.length)
        .sort((a, b) => b.seq.length - a.seq.length)[0] || null
    : null;
  // Case A: RAM cache hit (>= any SSD match, OR SSD only leads by a small margin where RAM restore + delta prefill
  // beats 2-28s SSD save+restore). 0.3.1 Linux multi-agent fix: breaks the 3-agent RAM<->SSD perpetual baton-relay
  // where a single SSD restore leaves the evicted live chat 1 turn newer on SSD than in RAM (55-150 tok gap).
  // 0.3.1 P1-6 (GH#26): skip synchronous SSD save blocking on hot RAM-parkable switches; flush periodically / on idle / saveLive().
  const _rawMsgGap = Number(process.env.PROXY_RAM_PREFER_MAX_MSG_GAP ?? 6);
  const _rawTokGap = Number(process.env.PROXY_RAM_PREFER_MAX_TOK_GAP ?? 4096);
  const ramPreferMaxMsgGap = Number.isFinite(_rawMsgGap) ? Math.max(0, _rawMsgGap) : 6;
  const ramPreferMaxTokGap = Number.isFinite(_rawTokGap) ? Math.max(0, _rawTokGap) : 4096;
  let ramBeatsSsd = !ssdBest || (ramBest && ramBest.seq.length >= ssdBest.seq.length);
  let ramSmallGapNote = null;
  if (!ramBeatsSsd && ramOn && ramBest && ssdBest) {
    const msgGap = ssdBest.seq.length - ramBest.seq.length;
    const hasToks = Number(ssdBest.tokens) > 0 && Number(ramBest.tokens) > 0;
    const tokGap = hasToks ? Math.max(0, Number(ssdBest.tokens) - Number(ramBest.tokens)) : Infinity;
    if (hasToks && msgGap <= ramPreferMaxMsgGap && tokGap <= ramPreferMaxTokGap) {
      ramBeatsSsd = true;
      ramSmallGapNote = `  preferring RAM cache over slightly newer ${ssdBest.file} (gap +${msgGap} msgs / +${fmt(tokGap)} tok)`;
    }
  }
  if (ramOn && ramBest && ramBeatsSsd) {
    if (ramSmallGapNote) log(ramSmallGapNote);
    job.ramHit = ramBest;
    job.ramOutgoing = (live && !live.noSave && !job.compaction) ? { ...live } : null;
    job.ccBefore = cc ? { ...cc } : null;
    job.note = "switch (RAM cache)";
    stats.ram_hits++;
    if (mode === "auto" && live && !live.fresh && !live.noSave && !job.compaction && live.tokens >= MIN_SAVE_TOKENS && !slotsOff()) {
      const risk = ramParkRisk(live, cc, ramBest);
      if (risk.ok && shouldDeferSsdOnRamSwitch(live)) {
        stats.ram_skips++;
        stats.ram_deferred_saves++;
      } else if (!risk.ok || risk.backup || (SSD_FLUSH_INTERVAL_MS > 0 && !shouldDeferSsdOnRamSwitch(live))) {
        log(`  periodic/risk RAM->disk backup before RAM switch (${risk.ok ? `interval elapsed; ${risk.why}` : risk.why})`);
        await save(ssdBest ? [ssdBest] : []);
        if (live && live.fresh) stats.ram_disk_backups++;
      } else {
        stats.ram_skips++;
      }
    } else if (live && !live.fresh && !live.noSave && !job.compaction && live.tokens >= MIN_SAVE_TOKENS) {
      stats.ram_skips++;
    }
    applyForkPin(job, ramBest.seq.length - 1);
    return;
  }
  // Case B: RAM-only mode -> strictly zero SSD save or SSD restore on switches (even if engine RAM cache is off/unavailable)
  if (mode === "ram-only") {
    const ramHeadCovers = ramOn && ((live && lcp(live.seq, job.seq) >= job.hn)
      || ramParked.some((p) => keyOk(p, k) && lcp(p.seq, job.seq) >= job.hn));
    if (ramOn) {
      job.ramOutgoing = (live && !live.noSave && !job.compaction) ? { ...live } : null;
      job.ccBefore = cc ? { ...cc } : null;
    }
    job.note = ramHeadCovers ? "new (RAM head borrow)" : "new (RAM only)";
    if (ramHeadCovers) stats.ram_borrows++;
    if (live && !live.fresh && !live.noSave && !job.compaction && live.tokens >= MIN_SAVE_TOKENS) stats.ram_skips++;
    applyForkPin(job, 0);
    return;
  }
  const best = ssdBest;
  // 12/22 GH#26: when RAM cache is active and holds/parks a conversation sharing this request's head, do NOT call
  // restoreHead()/restore(partial) (which calls conversations.clear() in generate.cpp and destroys all parked agents!).
  // Instead let the engine's built-in RAM borrow reuse the head prefix in ~5 ms while keeping parked agents alive.
  const ramHeadCovers = ramOn && !best && (
    (live && live.pinned && lcp(live.seq, job.seq) >= job.hn) ||
    ramParked.some((p) => keyOk(p, k) && p.pinned && lcp(p.seq, job.seq) >= job.hn)
  );
  let partial = null;
  // 12/09 engine 3 (fix 4, plan 3): the order for a new chat's head.  (1) The warm-up Strata answered last, when nothing came since and it
  // has the same tools, effort and system message, and was read with a pin: nothing to restore (the pin is in Strata).  (2) Else the
  // smallest file saved with its pin (pin true).  (3) Else, when that warm-up covers the head, nothing to restore either (its root is the
  // same as an older file's, and no file is read).  (4) Else the smallest file, as before.
  // 12/10 (engine 2's (A) 1): every head-length comparison below uses job.hn (2 as before unless the head holds moved reminders)
  // 15:5x: a warm-up served from a head file on an engine that answered nothing yet (no request at all: top null) covers too
  const warmCovers = !live && !!warmed && (top ? top.id === warmed.id : HEAD_FILE_PERSIST && !!warmed.fromFile && top === null && warmed.id === null)
    && lcp(warmed.seq, job.seq) >= job.hn;
  if (!best && !ramHeadCovers && ROOT_RESTORE && job.seq.length >= job.hn + 1 && common < job.hn) {
    const cands = entries.filter((e) => keyOk(e, k) && !e.noRoot && e.seq.length > 2 && lcp(e.seq, job.seq) >= 2);   // 12/15 (a): of this key
    // 12/10 (the move): with reminders in the head, a file with the whole head (lcp >= hn: its pin covers them) comes before one with only
    // the tools and the system message (lcp 2: its pin or root is earlier); within each, as before.  hn 2: the same order as before.
    const full = (e) => (job.hn > 2 && lcp(e.seq, job.seq) >= job.hn ? 0 : 1);
    const bySize = (a, b) => full(a) - full(b) || (a.bytes || 0) - (b.bytes || 0);
    const pinnedFiles = cands.filter((e) => e.pin === true).sort(bySize);
    if (!(warmCovers && warmed.pinned)) partial = pinnedFiles[0] || (warmCovers ? null : cands.sort(bySize)[0]) || null;
  }
  const hf = HEAD_FILE_KEEP && job.first && !ramHeadCovers ? headFor(job, best, common, warmCovers) : null;   // 12/10 (しおり): this run's head file, or null
  // 15:5x (item 1): an old chat whose saved file is gone (or never was): its head from the head file (job.first false: a real request)
  const oh = HEAD_FILE_KEEP && HEAD_FILE_PERSIST && !best && !hf && !ramHeadCovers && job.first === false && !job.compaction && job.headKey ? oldChatHead(job, common, warmCovers) : null;
  const today = best ? `switch to ${best.file}` : ramHeadCovers ? "new (RAM head borrow)" : partial ? `new, system prompt from ${partial.file}` : warmCovers && common < job.hn ? "new (from the warm-up)" : "new";
  job.note = hf ? `new, head from ${hf.file}` : oh ? `old chat, head from ${oh.file}` : today;
  job.fromWarm = !best && !hf && !partial && !ramHeadCovers && warmCovers && common < job.hn;   // 12/10 (E2 13:40 low 2): the note "new (from the warm-up)", as a flag
  if (ramHeadCovers) stats.ram_borrows++;
  if (job.compaction) job.note += " (summary: nothing saved)";
  // 11/27 (the owner's decision: count the pruner after B): the same chat as the one Strata holds (its system message and first user
  // message too) with an earlier message changed and not fewer messages - dsh's tool-result pruner (or another rewrite of the history)
  // - and the first request after a summary.  The log line then carries how much it read again and how long it took.
  else if (live && common >= job.hn + 1 && common < live.seq.length && job.seq.length >= live.seq.length - 1)
    job.note += ` (history rewritten from message ${common - 1})`;
  else if (live && live.noSave) job.note += " (after a summary)";
  // 12/22 GH#26 + 0.3.0-beta.5.2 (E2-B52-1): skip SSD save when engine RAM cache will park `live`
  // (no SSD restore is going to overwrite live, and `live` fits RAM budget + OS headroom);
  // in auto mode, proactively back up `live` to disk when eviction or tight post-park headroom is likely.
  const willRestoreSsd = !!(best || hf || oh || partial);
  const parkRisk = (ramOn && !willRestoreSsd && !!live && !live.noSave && !job.compaction)
    ? ramParkRisk(live, cc, null)
    : null;
  const ramParksLive = !!(parkRisk && parkRisk.ok);
  if (ramParksLive) {
    if (mode === "auto" && !live.fresh && live.tokens >= MIN_SAVE_TOKENS && !slotsOff()) {
      if (shouldDeferSsdOnRamSwitch(live)) {
        stats.ram_skips++;
        stats.ram_deferred_saves++;
      } else if (parkRisk.backup || (SSD_FLUSH_INTERVAL_MS > 0 && !shouldDeferSsdOnRamSwitch(live))) {
        log(`  periodic RAM->disk backup (${parkRisk.why})`);
        await save([best, partial]);
        if (live && live.fresh) stats.ram_disk_backups++;
      } else {
        stats.ram_skips++;
      }
    } else if (!live.fresh && live.tokens >= MIN_SAVE_TOKENS) {
      stats.ram_skips++;
    }
    job.ramOutgoing = { ...live };
    job.ccBefore = cc ? { ...cc } : null;
  } else if (live && !live.fresh && !live.noSave && !job.compaction && live.tokens >= MIN_SAVE_TOKENS && !slotsOff()) {
    await save([best, partial]);
  }
  let got = null;   // 12/15 (b): how the restore of best went
  if (best && !slotsOff()) got = await restore(best);
  else {
    // 12/10 (しおり): the head file, then the request in the same turn of the queue (pump sends it right after prepare); refused: today's
    // note and today's path (the partial file, as before).  Without a head file (and with HEAD_FILE_KEEP=0) this is the code before.
    let headIn = false;
    if (hf && !slotsOff()) {
      headIn = await restoreHead(hf, job);
      if (!headIn) job.note = job.note.replace(`new, head from ${hf.file}`, today);
    }
    if (oh && !slotsOff()) {   // 15:5x (item 1)
      headIn = await restoreHead(oh, job);
      if (headIn) log(`  old chat: head from ${oh.file}`);
      else job.note = job.note.replace(`old chat, head from ${oh.file}`, today);
    }
    if (!headIn && partial && !slotsOff()) {
      await restore(partial);
      if (live && live.seq === partial.seq) job.partial = partial;
    }
  }
  // 12/15 (b): read again from the start - its file was refused (kept as of other settings, or dropped), or this chat's files are all
  // of other settings.  GET /proxy/current gives it to the chat page while the request runs; one line here
  let rr = null;
  if (best && got && got !== "ok") rr = { why: got === "kept" ? "other_settings" : "refused", tokens: best.tokens || 0 };
  else if (!best && k && !slotsOff()) {
    const other = entries.filter((e) => !keyOk(e, k) && e.seq.length > common && isPrefix(e.seq, job.seq)).sort((a, b) => b.seq.length - a.seq.length)[0];
    if (other) rr = { why: "other_settings", tokens: other.tokens || 0 };
  }
  if (rr) {
    job.reread = { ...rr, images: job.images || 0 };
    log(`  read again from the start: ${rr.why === "other_settings" ? "its file is of other settings" : "its file was refused"}`
      + ` (about ${fmt(rr.tokens)} tokens, ${job.reread.images} pictures)`);
  }
  applyForkPin(job, best ? best.seq.length - 1 : 0);
}

// After a request: what Strata holds is now this request's conversation (its prompt and the answer it wrote).
async function after(job) {
  const { top, cc } = await fetchMetrics();
  // 12/15 (d): compared with Strata's last request before this one was sent (prepare's topBefore).  lastId alone was null after a refused
  // restore, so a request Strata did not record (the client left during the reading) took the one before it for its own (12/15 13:47:44
  // "#174 switch to dsh-ca2bca94.bin ... out 531, stop": #173's numbers).  A warm-up or a pass has no topBefore: lastId, as before
  const before = job.topBefore !== undefined ? job.topBefore : lastId;
  if (!top || top.id === before || top.id === lastId) {
    if (cc !== undefined) syncRamState(cc);
    log(`#${job.n} ${job.note}, ${job.seq.length - 1} messages: Strata recorded no request (${job.gone ? "the client left before it was recorded" : "an error before the model"})`);
    return;
  }
  lastId = top.id;
  // 12/22 GH#26: reconcile RAM conversation cache mirror with engine's real ConvCacheLog counters
  if (cc !== undefined) {
    const prev = job.ccBefore;
    if (!cc || !cc.enabled || !(Number(cc.slots) > 0) || !(Number(cc.budget_mib) > 0) ||
        (prev && ((Number(cc.parks) || 0) < (Number(prev.parks) || 0) || (Number(cc.restores) || 0) < (Number(prev.restores) || 0)))) {
      clearRamMirror(ramParked.length ? "engine restarted or RAM cache disabled" : null);
    } else if ((Number(cc.parked) || 0) === 0) {
      if (job.ramOutgoing && prev && (Number(cc.refused_total) || 0) > (Number(prev.refused_total) || 0)) {
        stats.ram_park_refused++;
        log(`  RAM park skipped by engine (${cc.last_refused || "refused"}): not tracked in RAM mirror`);
      }
      clearRamMirror(ramParked.length ? "engine parked=0 after request" : null);
    } else {
      // 1. Incoming RAM hit was taken out of parked into live by the engine
      if (job.ramHit) {
        ramParked = ramParked.filter((p) => p !== job.ramHit);
        const restored = prev && (Number(cc.restores) || 0) > (Number(prev.restores) || 0);
        const minExpect = Math.min((job.ramHit.tokens || 0) * 0.5, Math.max(0, (job.ramHit.tokens || 0) - 2048));
        if (!restored && (top.reused || 0) < minExpect && minExpect >= 1024) {
          stats.ram_misses++;
          log(`  RAM cache mirror miss: expected ~${fmt(job.ramHit.tokens)} tokens reused, got ${fmt(top.reused)} (resyncing mirror)`);
          clearRamMirror("stale mirror self-heal");
        }
      }
      // 2. Outgoing live conversation: confirm engine actually parked it (not refused for ram_floor/budget/short)
      if (job.ramOutgoing && prev) {
        const parkedNow = (Number(cc.parks) || 0) > (Number(prev.parks) || 0);
        const refusedNow = (Number(cc.refused_total) || 0) > (Number(prev.refused_total) || 0);
        if (parkedNow) {
          const out = job.ramOutgoing;
          ramParked = ramParked.filter((p) => !(keyOk(p, out.ck || "") && isPrefix(p.seq, out.seq)));
          ramParked.unshift({ seq: out.seq, tokens: out.tokens, chat: out.chat, pinned: !!out.pinned,
            hn: out.hn || 2, ck: out.ck || "", usedAt: Date.now() });
        } else if (refusedNow) {
          stats.ram_park_refused++;
          log(`  RAM park skipped by engine (${cc.last_refused || "refused"}): not tracked in RAM mirror`);
        }
      }
      // 3. Evictions: engine evicts strictly LRU (oldest at tail of ramParked)
      if (prev) {
        const evDelta = Math.max(0, (Number(cc.evictions) || 0) - (Number(prev.evictions) || 0));
        if (evDelta > 0) {
          stats.ram_evictions += evDelta;
          for (let i = 0; i < evDelta && ramParked.length; i++) ramParked.pop();
        }
      }
      // 4. Hard clamp to engine's real parked count & slot limit
      const cap = Math.min(Number(cc.parked) || 0, Number(cc.slots) || 0);
      if (ramParked.length > cap) ramParked.length = cap;
    }
    ramLastCc = cc || null;
    ramEpoch = cc && cc.enabled
      ? { parks: Number(cc.parks) || 0, restores: Number(cc.restores) || 0, evictions: Number(cc.evictions) || 0, refused: Number(cc.refused_total) || 0 }
      : { parks: 0, restores: 0, evictions: 0, refused: 0 };
  }
  // 12/09 (fix 4, plan 2): the head's key (its first 8) and how the pin went - added (by this proxy), own (the request had it: the
  // launcher's warm-up), ckpt0 (a strata_prefix with strata_checkpoint false: the engine ignores the pin), no (no head, or a head
  // without it) - at the end of the line (the readers of these lines read from the start)
  // 12/10 (the move): ", moved M/H" (M moved now, H reminders in the head; "off": a chat begun before) - not with HEAD_MOVE_REMINDERS=0
  const tag = `, head ${job.headKey ? job.headKey.slice(0, 8) : "none"}, pin ${job.pin}` + (job.mv ? `, moved ${job.mv}` : "");
  if (job.startupWarm) {
    stats.warms++;
    log(`#${job.n} startup warm: prompt ${fmt(top.prompt_tokens)} (reused ${fmt(top.reused)}, read ${fmt(top.prompt_read ?? (top.prompt_tokens || 0) - (top.reused || 0))} in ${((top.prompt_ms || 0) / 1000).toFixed(1)} s), ${top.finish}`);
    return;
  }
  if (job.warm) {     // 11/18 W11: Strata now holds the warm-up's conversation; the real ones start from its head checkpoint
    live = null;
    warmed = { id: top.id, seq: job.seq.slice(0, job.hn), pinned: job.pin === "own" || job.pin === "added" };   // 12/09 (fix 4, plan 3); 12/10 the head's length
    stats.warms++;
    log(`#${job.n} warm head: prompt ${fmt(top.prompt_tokens)} (reused ${fmt(top.reused)}, read ${fmt(top.prompt_read ?? (top.prompt_tokens || 0) - (top.reused || 0))} in ${((top.prompt_ms || 0) / 1000).toFixed(1)} s), ${top.finish}${tag}`);
    if (HEAD_FILE_KEEP) await saveHeadFile(job, top);   // 12/10 (しおり): Strata holds the head only now
    if (HEAD_EFFORT_PREFETCH && !prefetchOff) prefetchPending = job;   // 16:1x: the other efforts' heads, when the queue is idle
    return;
  }
  warmed = null;
  realRequestsThisEngine++;
  realStartedThisEngine = true;
  // 12/10 13:3x (しおり): does Strata hold the head's end (the pin's checkpoint) now?  Yes after a head file or the warm-up, or when this
  // request read through the head's end with its pin (reused below the head's want); else as the conversation it continued (a conversation
  // file restored before it: no)
  const prevPinMem = live ? live.pinMem : undefined;
  let pinMem;
  if (HEAD_FILE_KEEP) {
    const hh = headFiles.find((x) => usableHead(x) && !x.bad && sameHead(x, job));
    if (job.headFile || job.fromWarm) pinMem = true;
    else if (hh && (job.pin === "own" || job.pin === "added") && (top.reused || 0) < (hh.want || HEAD_FILE_MIN_REUSED)) pinMem = true;
    else pinMem = prevPinMem;
  }
  live = { seq: job.seq, tokens: (top.prompt_tokens || 0) + (top.output_tokens || 0), fresh: false, noSave: !!job.compaction, chat: job.chat,
    pinned: job.pin === "own" || job.pin === "added", hn: job.hn, ...(job.forkPin ? { forkPin: true } : {}), ...(HEAD_FILE_KEEP ? { pinMem } : {}),   // 12/10 hn   // 12/09 (fix 4, plan 3): saved with the file (pin)
    ck: job.ck !== undefined ? job.ck : curKey() };   // 12/15 (a): the key it was read under (a pass: the key now)
  if (!live.noSave) noteConvDirty(live);
  addUsage(job.chat, top);   // 11/27 (0.2.0, engine 2; the chat page's 11): this chat's running totals
  if (job.partial && (top.reused || 0) < 1000) {   // the restored file held no checkpoint at the system prompt's end
    job.partial.noRoot = true;
    writeIndex();
    log(`  ${job.partial.file} gave back no system prompt (reused ${fmt(top.reused)}): not tried for new chats again`);
  }
  if (job.headFile) {   // 12/10 (しおり; E2 12:39 low 1): how far the head file took this request
    const want = job.headFile.want || HEAD_FILE_MIN_REUSED;
    log(`  head file ${job.headFile.file}: wanted ${fmt(want)} or more reused, reused ${fmt(top.reused)}`);
    if ((top.reused || 0) < want) {   // the head file gave back no head (nothing, or the root only)
      // 12/12 (B, fix 2): dropped (file and list), so this head's first use below writes it again; HEAD_BAD_MAX bad files of a head in a run:
      // that head's first use is not tried again in this run (as before, no loop of head-only requests)
      const fk = `${job.headFile.mid}|${job.headFile.key}`;
      const nb = (headBad.get(fk) || 0) + 1;
      headBad.set(fk, nb);
      if (nb >= HEAD_BAD_MAX) firstUseFailed.add(fk);
      dropHeadFile(job.headFile, `it gave back no head (reused ${fmt(top.reused)}); ${nb >= HEAD_BAD_MAX ? `${nb} bad files of this head: not made again in this run` : "made again at this head's first use"}`);
    }
  }
  const read = top.prompt_read ?? (top.prompt_tokens || 0) - (top.reused || 0);
  log(`#${job.n} ${job.note}, ${job.seq.length - 1} messages: prompt ${fmt(top.prompt_tokens)} (reused ${fmt(top.reused)}, `
    + `read ${fmt(read)} in ${((top.prompt_ms || 0) / 1000).toFixed(1)} s), out ${fmt(top.output_tokens)}, ${top.finish}`
    + (job.waited > 1000 ? `, waited ${(job.waited / 1000).toFixed(1)} s` : "")
    + (job.chat ? `, chat …${job.chat.slice(-6)}` : "")   // 11/27: which chat (the id's end only) when dsh sent it
    + tag);
  // 14:04 (しおり, first use): a new chat's first request whose head has no head file in this run - in this turn of the queue
  if (HEAD_FILE_KEEP && HEAD_FIRST_USE && job.first && !job.compaction && job.headKey && !job.gone) await firstUseHeadFile(job, top);
}

// --- the HTTP side ---
function passThrough(req, res, body) {
  const headers = { ...req.headers, host: UPSTREAM.host };
  if (body) { delete headers["transfer-encoding"]; headers["content-length"] = body.length; }
  const up = http.request({ host: UPSTREAM.hostname, port: UPSTREAM.port, method: req.method, path: req.url, headers }, (ur) => {
    res.writeHead(ur.statusCode, ur.headers);
    ur.pipe(res);
  });
  up.on("error", (e) => {
    if (!res.headersSent) res.writeHead(502, { "content-type": "application/json" });
    res.end(JSON.stringify({ error: { message: `Strata did not answer: ${e.message}` } }));
  });
  res.on("close", () => { if (!res.writableFinished) up.destroy(); });
  if (body) up.end(body);
  else req.pipe(up);
}

const SSE = { "content-type": "text/event-stream", "cache-control": "no-cache", "x-accel-buffering": "no" };
const sseError = (message, code) => `data: ${JSON.stringify({ error: { message, code, type: "server_error" } })}\n\n`;

function forward(job) {
  return new Promise((resolve) => {
    const { req, res } = job;
    let settled = false;
    const done = (v) => { if (!settled) { settled = true; resolve(v); } };
    const endCancelled = () => {
      if (!res.writableEnded) {
        const byUser = !!job.cancelledByUser;
        const code = byUser ? 499 : 503;
        const msg = byUser ? "Request cancelled by user" : "Request cancelled because Strata is stopping";
        if (!res.headersSent) {
          res.writeHead(code, { "content-type": "application/json" });
          res.end(JSON.stringify({ error: { message: msg, type: "cancelled", code: "cancelled" } }));
        } else {
          res.end(sseError(msg, code));
        }
      }
    };
    const headers = { ...req.headers, host: UPSTREAM.host, "content-length": job.body.length };
    delete headers["transfer-encoding"];
    if (!job.abortController) job.abortController = new AbortController();
    const up = http.request({ host: UPSTREAM.hostname, port: UPSTREAM.port, method: "POST", path: req.url, headers, signal: job.abortController.signal }, (ur) => {
      if (ur.statusCode === 503 && canHold(job)) {   // 11/6: Strata starting or not loaded: hold it, send it again
        const chunks = [];
        ur.on("data", (c) => chunks.push(c));
        ur.on("end", () => {
          const raw = Buffer.concat(chunks).toString("utf8");
          let message = raw, code = null;
          try { const j = JSON.parse(raw).error; message = j.message || raw; code = j.code || null; } catch { /* as it came */ }
          // 11/27 engine 3 (err-400-plan-1127.md): the engine's own failure (serve's 503 "engine_failed": it wrote ERR and
          // ended) is sent again ONCE.  A passing failure (a window that timed out under load) still gets its answer; a
          // request that fails every time is answered with the error instead of being sent again for 15 min, each time
          // restarting the engine (60-120 s of loading).  Strata starting or not loaded (any other 503) is held as before.
          if (code === "engine_failed" && (job.engineFailed = (job.engineFailed || 0) + 1) > 1) {
            job.started = true;
            log(`#${job.n} the engine failed on it twice: answered with its error (${String(message).slice(0, 120)})`);
            if (!res.headersSent) {
              res.writeHead(503, { "content-type": "application/json" });
              res.end(raw);
            } else res.end(sseError(message, 503));
            done("done");
            return;
          }
          job.held = `503 ${String(message).slice(0, 120)}`;
          done("retry");
        });
        return;
      }
      job.started = true;
      if (ur.statusCode === 200) tapStop(ur, job);   // 0.2.1 #11: why the engine stopped (the stream goes to dsh unchanged)
      if (!res.headersSent) {
        res.writeHead(ur.statusCode, ur.headers);
        ur.pipe(res);
      } else if (ur.statusCode === 200) {
        ur.pipe(res);                           // the client already has our 200 and pings: send only the events
      } else {                                  // ... and an error goes into the stream as an event
        const chunks = [];
        ur.on("data", (c) => chunks.push(c));
        ur.on("end", () => {
          let message = Buffer.concat(chunks).toString("utf8");
          try { message = JSON.parse(message).error.message || message; } catch { /* as it came */ }
          res.end(sseError(message, ur.statusCode));
        });
      }
      ur.on("close", () => done("done"));
    });
    up.on("error", (e) => {
      if (job.gone || job.cancelledByStop || job.cancelledByUser) {
        job.started = true;
        if (job.cancelledByStop || job.cancelledByUser) endCancelled();
        return done("done");
      }
      if (!job.started && canHold(job)) { job.held = e.message; return done("retry"); }   // 11/6: Strata is down
      job.started = true;
      if (!res.headersSent) {
        res.writeHead(502, { "content-type": "application/json" });
        res.end(JSON.stringify({ error: { message: `Strata did not answer: ${e.message}` } }));
      } else res.end(sseError(`Strata did not answer: ${e.message}`, 502));
      done("done");
    });
    up.on("close", () => {
      if (!settled) {
        job.started = true;
        if (job.cancelledByStop || job.cancelledByUser) endCancelled();
        done("done");
      }
    });
    job.cancel = () => {
      try { if (job.abortController && !job.abortController.signal.aborted) job.abortController.abort(new Error("cancelled")); } catch { /* ignore */ }
      try { up.destroy(new Error("cancelled")); } catch { /* already destroyed */ }
    };
    up.end(job.body);
  });
}

const queue = [];
let busy = false;
let counter = 0;

async function pump() {
  if (busy || draining) return;
  cancelIdleFlush();
  busy = true;
  while (queue.length && !draining) {
    // 0.3.1 P1-10: on a fresh engine (no live/real requests yet), prioritize warm jobs ahead of queued real jobs.
    let idx = 0;
    if (!hasLiveOrReal()) {
      const wi = queue.findIndex((q) => !q.gone && q.warm);
      if (wi > 0) idx = wi;
    }
    const job = queue.splice(idx, 1)[0];
    if (job.gone) { log(`#${job.n} the client left while it waited`); continue; }
    job.waited = Date.now() - job.at;
    // 0.3.1 P1-10 HARD INVARIANT: never run any warm-up if a real conversation has already run on this engine.
    if (job.warm && hasLiveOrReal()) {
      stats.warms_dropped++;
      log(`#${job.n} ${job.startupWarm ? "startup warm" : "warm head"} dropped: a real conversation is already active on this engine`);
      if (job.startupWarm && job.res && !job.res.writableEnded) {
        if (!job.res.headersSent) job.res.writeHead(200, { "content-type": "application/json", "cache-control": "no-store" });
        job.res.end(JSON.stringify({ ok: true, skipped: true, why: "live_conversation_active", engine_gen: engineGen }));
      }
      continue;
    }
    if (job.warm && !job.startupWarm && queue.some((q) => !q.warm && q.headKey && q.headKey !== job.headKey)) {   // 11/18 W11: another head is waiting
      stats.warms_dropped++;
      log(`#${job.n} warm head dropped: a request with another head is waiting`);
      continue;
    }
    job.startedAt = Date.now();
    if (job.warm) warming = job;
    running = job.warm ? null : job;   // 11/27 (engine 2): the chat in flight, from its restore to its end (GET /proxy/current)
    for (;;) {
      const h = await holdUntilUp(job);     // "timeout" after HOLD_MIN: the request then fails as it did before
      if (h === "draining") {
        if (!job.gone) queue.unshift(job);
        break;
      }
      if (h === "yield_for_warm") {
        if (!job.gone) queue.unshift(job);
        break;
      }
      if (h === "drop") {                   // 11/19 0.1.2: a warm-up never starts a stopped engine
        stats.warms_dropped++;
        log(`#${job.n} warm head dropped: Strata's engine is not running (the next request starts it)`);
        if (job.startupWarm && job.res && !job.res.writableEnded) {
          if (!job.res.headersSent) job.res.writeHead(200, { "content-type": "application/json", "cache-control": "no-store" });
          job.res.end(JSON.stringify({ ok: true, skipped: true, why: "engine_not_running", engine_gen: engineGen }));
        }
        break;
      }
      if (h === "failed") {                 // 11/19 0.1.2: started LOAD_TRIES times and it stopped again each time
        log(`#${job.n} Strata's engine stopped again after ${LOAD_TRIES} starts: answering with an error`);
        failJob(job, `Strata's engine stopped and did not stay up after ${LOAD_TRIES} starts. `
          + "Close the app and open it again; if it happens again, see run\\strata-auto.log (the engine's log).");
        break;
      }
      if (job.gone || draining) { if (!job.gone && draining) queue.unshift(job); break; }
      // Re-check hard invariant after holdUntilUp before prepare/forward
      if (job.warm && hasLiveOrReal()) {
        stats.warms_dropped++;
        log(`#${job.n} ${job.startupWarm ? "startup warm" : "warm head"} dropped before send: a real conversation is already active`);
        if (job.startupWarm && job.res && !job.res.writableEnded) {
          if (!job.res.headersSent) job.res.writeHead(200, { "content-type": "application/json", "cache-control": "no-store" });
          job.res.end(JSON.stringify({ ok: true, skipped: true, why: "live_conversation_active", engine_gen: engineGen }));
        }
        break;
      }
      if (!job.warm) realInFlight = true;
      try { await prepare(job); } catch (e) { log(`  prepare failed: ${e.stack || e.message}`); }
      if (job.gone || draining) { realInFlight = false; if (!job.gone && draining) queue.unshift(job); break; }
      if (job.served) { realInFlight = false; break; }   // 15:5x (item 1): a warm-up served from a head file is not sent
      if (!job.warm) realStartedThisEngine = true;
      const r = await forward(job);
      if (r === "retry") {        // Strata went away or is starting: what it holds is unknown, so prepare() again
        realInFlight = false;
        log(`#${job.n} held: Strata refused or did not answer (${job.held}); sending it again when Strata answers`);
        live = null;
        if (draining) { if (!job.gone) queue.unshift(job); break; }
        await sleep(2000);
        continue;
      }
      if (job.cancelledByUser) { live = null; break; }
      try { await after(job); } catch (e) { log(`  after failed: ${e.stack || e.message}`); }
      realInFlight = false;
      break;
    }
    realInFlight = false;
    if (job.gone && !job.started && !job.cancelledByStop) log(`#${job.n} the client left before it was sent`);
    if (job === warming) warming = null;
    if (job === running) running = null;
  }
  busy = false;
  if (!draining) {
    if (HEAD_EFFORT_PREFETCH) startPrefetch();   // 16:1x: nothing queued now
    if (!busy && !queue.length) scheduleIdleFlush();   // 0.3.1 P1-6: background idle SSD flush when RAM cache deferred save
  }
}

// 11/18 W11: a response that goes nowhere (the warm-up's answer is not needed)
class Sink extends Writable {
  constructor() { super(); this.headersSent = false; }
  writeHead() { this.headersSent = true; return this; }
  _write(chunk, enc, cb) { cb(); }
}

function chat(req, res, body, warm = false, opts = {}) {
  const startupWarm = !!(warm && opts && opts.startupWarm);
  if (!warm) cancelIdleFlush();
  let j;
  try { j = JSON.parse(body.toString("utf8")); } catch { return passThrough(req, res, body); }
  if (!j || !Array.isArray(j.messages)) return passThrough(req, res, body);
  // 11/27 (0.2.0, m1127-gui-delete): dsh's chat id.  The launcher's dsh overlay sets cacheRetention long on the strata provider, so
  // pi-ai puts the chat (session) id in prompt_cache_key; it is taken off here before anything else reads the request (the head and
  // the hash list never see it, and the engine never gets it), and kept with the saved files so that deleting a chat deletes them.
  const chatId = takeChatId(j);
  let dirty = chatId !== undefined;
  // 11/10: dsh's models strata-r4 .. strata-r7 are one Strata with the route tail skip rank R for that request
  // (strata_tune.tail_skip -> server.py -> the engine's tail_skip=R).  Other model names: the start-up rank.
  // 11/15 本人: strata-r10 は「省かない」．エンジンは tail_skip を 0〜9 に切るので，10 ではなく 0（切）を送る
  const tm = typeof j.model === "string" ? /^strata-r([0-9]+)$/.exec(j.model) : null;
  const hname = headModelName();
  if (unifyPersona(j, hname)) dirty = true;   // 11/18 W11
  if (tm) {
    const tune = j.strata_tune && typeof j.strata_tune === "object" ? j.strata_tune : {};
    const r = Number(tm[1]);
    j.strata_tune = { ...tune, tail_skip: r >= 10 ? 0 : r };
    dirty = true;
  }
  // 15:4x (F3, engine 1 15:44: serve sends 0 too): the warm-up is read with tail skip 0 whatever its model name says (strata_tune is in
  // HEAD_DROP: the head's key does not change)
  // 16:2x (E2 16:06 low 1): and with HEAD_FILE_PERSIST and an engine identity (a head file read at the start's R must not be restored later)
  if ((WARM_BY_MODEL || (HEAD_FILE_PERSIST && engineId())) && warm) {
    j.strata_tune = { ...(j.strata_tune && typeof j.strata_tune === "object" ? j.strata_tune : {}), tail_skip: 0 };
    dirty = true;
  }
  // 12/10 (the move): before the head is taken, so that the head (its key, warm-head.json) and the pin's K include the moved reminders
  const mv = shouldMove(j, chatId) ? moveReminders(j) : null;
  if (mv && mv.moved) dirty = true;
  const hb = headOf(j);   // 12/09 (fix 3): before the body is written again (strata_prefix and strata_tune are in HEAD_DROP: the same head)
  // 12/10 (engine 2's (A) 1): the head's length in seq (the tool list + the head's messages) for prepare's comparisons, counted per request
  // (1 + the system message(s) + the reminders in the head); 2 as before for a request whose head holds no reminder (and with
  // HEAD_MOVE_REMINDERS=0), so those go exactly as before
  const hn = hb && mv && mv.head > 0 ? 1 + hb.messages.length : 2;
  const added = pinHead(j, hb, warm);
  if (added) dirty = true;
  // 12/18 engine 3 (Balt-M): the body sent says the model's level for dsh's effort (effortMap) - after the head is taken, so the head, its
  // key and warm-head.json keep dsh's ids and a replay (warm-up, prefetch) is mapped once, here
  const sent = tm ? mappedEffortBody(j, effortMap()) : j;
  if (dirty || sent !== j) body = Buffer.from(JSON.stringify(sent), "utf8");
  const headKey = hb ? hash(hname ? { ...hb, model: null } : hb) : null;   // 11/18 W11: with the unified head the model (rank) does not make another head
  // 12/09 (fix 4, plan 2): how the pin went with this request (the log line's "pin")
  const pin = added ? "added" : j.strata_prefix === undefined ? "no" : j.strata_checkpoint === false ? "ckpt0" : "own";
  const estPromptTokens = Math.max(1, Math.round(body.length / 4));
  const jobKind = startupWarm ? "startup_warm" : warm ? "warm_head" : isCompaction(j) ? "compaction"
    : (chatId && !chatId.startsWith("session-") ? "subagent" : "chat");
  const job = { n: ++counter, id: String(counter), req, res, body, seq: seqOf(j), at: Date.now(), startedAt: null,
    started: false, gone: false, warm, startupWarm, headKey, pin, kind: jobKind, prompt_tokens: estPromptTokens,
    abortController: new AbortController(), cancelledByUser: false,
    compaction: !warm && isCompaction(j), chat: chatId ?? null,   // 11/27
    hn, mv: MOVE_REMINDERS ? (mv ? `${mv.moved}/${mv.head}` : "off") : null,   // 12/10 (the move): moved now / reminders in the head; off = a chat begun before
    first: !warm && !j.messages.some((m) => m && m.role === "assistant"), mid: hname || (typeof j.model === "string" ? j.model : ""),   // 12/10 (しおり)
    images: warm ? 0 : countImages(j),   // 12/15 (b): the pictures read again with the chat when its file cannot be used
    // 16:2x (E2 16:12; 16:3x E2 16:15 new low 1): the tail skip it is read at - null when the request names none (a model name that is not
    // strata-rN is read at the engine's start-up R: CUDA serve's default 7)
    tail: j.strata_tune && typeof j.strata_tune === "object" && j.strata_tune.tail_skip !== undefined && j.strata_tune.tail_skip !== null ? Number(j.strata_tune.tail_skip) : null };
  stats.requests++;
  if (WARM_BY_MODEL && !startupWarm) {   // 15:4x (item 3): the warm-up's head against a real first request's
    if (warm) {
      lastWarm = { key: headKey, how: String((req.headers && req.headers["x-sync-warm-how"]) || "recorded").replace(/[^a-z-]/g, "").slice(0, 20) || "recorded" };
      if (req.headers) delete req.headers["x-sync-warm-how"];   // the launcher's word for this relay only (not sent on to Strata)
    }
    else if (job.first && headKey && lastWarm) log(`#${job.n} warm head ${headKey === lastWarm.key ? "matched" : "differed"} (${lastWarm.how})`);
  }
  if (!warm && HEAD_EFFORT_PREFETCH) cancelPrefetch(job);   // 16:1x: a real request: no prefetch from now on, the running one stops
  if (!warm) {
    recordHead(headKey, hb, chatId, WARM_BY_MODEL ? job.mid : undefined);
    if (warming && !warming.startupWarm && headKey && headKey !== warming.headKey) {   // the running warm-up would only delay this request
      log(`#${job.n} another head than the warm-up's: cancelling the warm-up #${warming.n}`);
      warming.gone = true;
      if (warming.cancel) warming.cancel();
    }
  }
  if (tm) log(`#${job.n} model ${j.model}: tail skip ${tm[1]}`);
  const ramHandlesSide = !!(typeof isRamActive === "function" && isRamActive(ramLastCc));
  if (!warm && isTitleOfThinker(j, job)) {   // 12/26
    log(`#${job.n} a title request refused: this model always thinks, so its ${Number(j.max_tokens ?? j.max_completion_tokens)} tokens would hold no title`);
    stats.side_refused = (stats.side_refused || 0) + 1;
    res.writeHead(400, { "content-type": "application/json" });
    res.end(JSON.stringify({ error: { message: "this model always thinks: a title cannot be written within the request's max_tokens", type: "side_request_refused" } }));
    return;
  }
  if (SIDE_NOFILES_MODE !== "off" && slotsNone && !ramHandlesSide && !warm && !job.compaction) {
    const refuseSide = headKey === null && (SIDE_NOFILES_MODE === "all" || isEphemeralTitleSide(j, job));
    if (refuseSide) {
      log(`#${job.n} a side request (no system message and tools) refused: Strata keeps no session files, and it would drop the conversation it holds and its pin`);
      stats.side_refused = (stats.side_refused || 0) + 1;
      res.writeHead(400, { "content-type": "application/json" });
      res.end(JSON.stringify({ error: { message: "this Strata engine keeps no session files: a request without the chat's head would drop the conversation it holds", type: "side_request_refused" } }));
      return;
    }
    if (lastWarm && headKey && headKey !== lastWarm.key) log(`#${job.n} another head than the warm-up's (Strata keeps no session files: the conversation it holds is dropped)`);
  }
  // A streaming client that waits its turn (or a save and a restore) gets the stream's headers and SSE comments, as
  // Strata itself sends while a request waits in its queue, so it does not give up on a silent connection.
  if (j.stream) {
    const pinger = setInterval(() => {
      if (job.started || job.gone) return clearInterval(pinger);
      if (!res.headersSent) res.writeHead(200, SSE);
      res.write(": ping\n\n");
    }, 2000);
  }
  res.on("close", () => {
    if (res.writableFinished) return;
    job.gone = true;
    if (job.cancel) job.cancel();
  });
  queue.push(job);
  pump();
}

// 0.3.1 P1-9: POST /proxy/save-live[?force=1&wait_ms=...]
// Sets draining=true immediately so pump() NEVER dispatches queued turns behind an active turn during shutdown,
// and aborts long-running/prefilling turns promptly after a short grace window (default 8s, or 0s on force=1).
async function saveLive(req, res) {
  const t0 = Date.now();
  const u = new URL(req.url, "http://x");
  const force = u.searchParams.get("force") === "1" || u.searchParams.get("force") === "true"
    || u.searchParams.get("fast") === "1" || u.searchParams.get("fast") === "true";
  const waitParam = u.searchParams.get("wait_ms");
  const graceMs = force ? 0
    : (waitParam !== null && waitParam !== "" && Number.isFinite(Number(waitParam))
      ? Math.max(0, Math.min(120000, Number(waitParam)))
      : SAVE_LIVE_GRACE_MS);

  // CRITICAL P1-9 race fix: stop pump() from picking any queued request immediately.
  draining = true;
  cancelIdleFlush();
  if (drainTimer) { clearTimeout(drainTimer); drainTimer = null; }
  warmGateActive = false;
  warmGateUntil = 0;

  // Cancel background prefetch and warm-up immediately.
  if (prefetchRun && !prefetchRun.ctl.cancelled) {
    const c = prefetchRun.ctl;
    c.cancelled = true;
    c.by = "save-live";
    c.at = Date.now();
    if (c.abort) c.abort.abort();
  }
  if (busy && warming) {
    log(`save-live: cancelling the warm-up #${warming.n}`);
    warming.gone = true;
    if (warming.cancel) warming.cancel();
  }

  let notRunning = false, lastLook = 0, cancelledInflight = false;
  while (busy && !holding && Date.now() - t0 < graceMs) {
    if (Date.now() - lastLook >= 1000) {
      lastLook = Date.now();
      if ((await strataState()) !== "up") { notRunning = true; break; }
    }
    await sleep(100);
  }

  // Fast stop during prefill or long request (or immediate on ?force=1): abort active request cleanly.
  if (busy && !holding && !notRunning) {
    if (warming) {
      warming.gone = true;
      if (warming.cancel) warming.cancel();
    }
    if (running) {
      log(`save-live: cancelling in-flight #${running.n} (${force ? "force" : `grace ${graceMs} ms elapsed`})`);
      running.gone = true;
      running.cancelledByStop = true;
      if (running.cancel) running.cancel();
      cancelledInflight = true;
    }
    const tc0 = Date.now();
    while (busy && !holding && Date.now() - tc0 < SAVE_LIVE_CANCEL_WAIT_MS) await sleep(50);
  }

  let out;
  if (force) {
    out = { saved: false, forced: true, cancelled_inflight: cancelledInflight, why: "force stop requested" };
  } else if (cancelledInflight) {
    out = { saved: false, cancelled_inflight: true, why: "cancelled in-flight request for fast stop" };
  } else if (busy && (holding || notRunning)) {
    out = { saved: false, why: "Strata is not running (a request is waiting for it)" };
  } else if (busy) {
    out = { saved: false, cancelled_inflight: cancelledInflight, why: "a request is still running" };
  } else {
    busy = true;
    try {
      if (!live) out = { saved: false, why: "nothing known", ...(cancelledInflight ? { cancelled_inflight: true } : {}) };
      else if (live.noSave) out = { saved: false, why: "the last request was a summarization (compaction)" };
      else if (live.fresh) out = { saved: true, why: "already saved", tokens: live.tokens };
      else if (live.tokens < MIN_SAVE_TOKENS) out = { saved: false, why: `short (${live.tokens} tokens)` };
      else if (ramCacheMode() === "ram-only") out = { saved: false, why: "session_cache_mode is ram-only" };
      else if (slotsOff()) out = { saved: false, why: "Strata cannot save sessions now" };
      else {
        const top = await lastRequest();
        if (!(top && top.id === lastId)) { out = { saved: false, why: "Strata answered someone else since" }; live = null; }
        else {
          const room = diskRoomOk(live.tokens, live.ck || "", [], [], false);
          if (!room.ok) out = { saved: false, low_disk: true, why: room.why };
          else { await save(); out = { saved: !!(live && live.fresh), tokens: live && live.tokens, ...(cancelledInflight ? { cancelled_inflight: true } : {}) }; }
        }
      }
    } catch (e) { out = { saved: false, why: e.message }; }
    busy = false;
  }

  // Keep draining briefly while stop_engine() terminates Strata, then release so queued turns can wait/resume after restart.
  if (SAVE_LIVE_DRAIN_HOLD_MS <= 0) {
    draining = false;
    pump();
  } else {
    drainTimer = setTimeout(() => {
      drainTimer = null;
      draining = false;
      pump();
    }, SAVE_LIVE_DRAIN_HOLD_MS);
    if (typeof drainTimer.unref === "function") drainTimer.unref();
  }
  log(`save-live: ${JSON.stringify(out)} (${((Date.now() - t0) / 1000).toFixed(1)} s)`);
  res.writeHead(200, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
  res.end(JSON.stringify(out));
}

// 0.3.1 P1-10: GET/POST /proxy/warm-gate + POST /proxy/startup-begin|end - launcher startup warm-up coordination.
async function warmGateRoute(req, res, forcedAction = null) {
  const send = (code, obj) => {
    res.writeHead(code, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
    res.end(JSON.stringify(obj));
  };
  syncEngineIdReset();
  if (!busy && !running && hasLiveOrReal()) {
    await fetchMetrics();
  }
  if (req.method === "GET" && !forcedAction) {
    return send(200, {
      allow_warm: !hasLiveOrReal(),
      warm_gate_active: isWarmGateOpen(),
      has_live: !!live,
      live_this_run: hasLiveOrReal(),
      real_requests: realRequestsThisEngine,
      real_started: realStartedThisEngine,
      busy,
      warming: !!warming,
      draining,
      engine_gen: engineGen,
    });
  }
  const u = new URL(req.url, "http://x");
  const chunks = [];
  for await (const c of req) chunks.push(c);
  let body = {};
  try { const raw = Buffer.concat(chunks).toString("utf8").trim(); if (raw) body = JSON.parse(raw); } catch { /* query fallback */ }
  const action = String(forcedAction || body.action || u.searchParams.get("action") || "").toLowerCase();
  if (action === "begin") {
    if (drainTimer) { clearTimeout(drainTimer); drainTimer = null; }
    draining = false;
    if (hasLiveOrReal()) {
      return send(200, { ok: true, allow_warm: false, warm_gate_active: false, why: "live_conversation_active", engine_gen: engineGen });
    }
    const rawMs = Number(body.timeout_ms ?? u.searchParams.get("timeout_ms") ?? WARM_GATE_DEFAULT_MS);
    const ms = Number.isFinite(rawMs) ? Math.max(500, Math.min(300000, rawMs)) : WARM_GATE_DEFAULT_MS;
    warmGateActive = true;
    warmGateUntil = Date.now() + ms;
    log(`warm-gate: opened for up to ${ms} ms (engine gen ${engineGen})`);
    return send(200, { ok: true, allow_warm: true, warm_gate_active: true, until: warmGateUntil, engine_gen: engineGen });
  }
  if (action === "end") {
    warmGateActive = false;
    warmGateUntil = 0;
    log(`warm-gate: closed (engine gen ${engineGen})`);
    if (!draining) pump();
    return send(200, { ok: true, warm_gate_active: false, engine_gen: engineGen });
  }
  return send(400, { ok: false, error: "warm-gate: action must be 'begin' or 'end'" });
}

// 11/27 (0.2.0, m1127-gui-delete): POST /proxy/forget {"chats": ["session-…", …]} - the relay deletes a chat completely (with the
// chats it called): every saved file that holds one of them is removed, and what Strata holds now is forgotten when it is one of
// them (so the next request does not save it again).  It waits for a running request or save to end first (up to 2 minutes), as
// save-live does, so that no save of these chats lands after it.  Files of an older proxy carry no chat ids: they are counted
// ("unknown"), not removed; they go by the cap and the 2-day rule as before.
async function forget(req, res) {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  let ids = null;
  try { ids = JSON.parse(Buffer.concat(chunks).toString("utf8")).chats; } catch { /* answered below */ }
  const send = (code, out) => { res.writeHead(code, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" }); res.end(JSON.stringify(out)); };
  if (!Array.isArray(ids) || !ids.length || ids.length > 1000 || !ids.every((x) => typeof x === "string" && CHAT_ID_RE.test(x)))
    return send(400, { error: { message: "forget: chats must be a list of dsh chat ids" } });
  const t0 = Date.now();
  while (busy && Date.now() - t0 < 120000) await sleep(200);
  if (busy) return send(503, { error: { message: "forget: a request is still running (try again)" } });
  busy = true;
  let out;
  try {
    const want = new Set(ids);
    const hit = entries.filter((e) => (e.chats || []).some((c) => want.has(c)));
    for (const e of hit) drop(e, "its chat was deleted");
    const beforeRam = ramParked.length;
    ramParked = ramParked.filter((p) => !(p.chat && want.has(p.chat)));   // 12/22 GH#26: drop deleted chat from RAM mirror too
    const forgotLive = !!(live && live.chat && want.has(live.chat));
    let goneUsage = 0;   // 11/27 (engine 2): a deleted chat's running totals go too
    for (const id of want) {
      ssdFlushTrack.delete(`chat:${id}`);
      if (usage[id]) { delete usage[id]; goneUsage++; }
    }
    if (goneUsage) writeUsage();
    if (forgotLive) { cancelIdleFlush(); live = null; lastId = null; }
    writeIndex();
    out = { removed: hit.map((e) => e.file), forgot_live: forgotLive, forgot_ram: beforeRam - ramParked.length, unknown: entries.filter((e) => !(e.chats || []).length).length };
  } catch (e) { out = { error: { message: e.message } }; }
  busy = false;
  pump();
  log(`forget ${ids.length} chat(s): ${JSON.stringify(out)}`);
  send(out.error ? 500 : 200, out);
}

// 11/27 (0.2.0, engine 2; the chat page's 4, 5, 9, 10, 11, agreed with engine 3): which dsh chat Strata works for now, and each
// chat's running totals.
//  - GET /proxy/current: {"chat": the request in flight (from its restore to its end; null: none, a warm-up, or a client without
//    dsh's chat id), "n", "since" (ms), "waiting": the chats queued behind it, oldest first}.  Cheap: the relay reads it every second.
//    12/15 (b): and "reread" (null, or {why, tokens, images} while the request in flight is read again from the start: see prepare()).
//  - GET /proxy/usage?chats=<id>,<id>,... (at most 64): {"chats": {id: row}, "sum": row over the listed chats, "at"}, row =
//    {requests, input (prompt tokens), cached (reused of them), output, prefill_tok_s (read / prompt time), decode_tok_s (the
//    engine's generated / decode time)}.  Added up from Strata's row of each finished request (after()), kept in
//    SESSION_DIR\chat-usage.json (the newest 2000 chats); counted from this proxy's version on.
let running = null;
const USAGE = path.join(DIR, "chat-usage.json");
const USAGE_MAX = 2000;
let usage = {};
function loadUsage() {
  try { const j = JSON.parse(fs.readFileSync(USAGE, "utf8")); usage = j && typeof j === "object" ? j : {}; } catch { usage = {}; }
}
function writeUsage() {
  try { fs.writeFileSync(USAGE + ".tmp", JSON.stringify(usage)); fs.renameSync(USAGE + ".tmp", USAGE); } catch (e) { log(`usage: not written (${e.message})`); }
}
function addUsage(chat, top) {
  if (!chat || !top) return;
  const u = usage[chat] || (usage[chat] = { requests: 0, input: 0, cached: 0, output: 0, read: 0, prompt_ms: 0, dgen: 0, decode_ms: 0, at: 0 });
  u.requests++;
  u.input += top.prompt_tokens || 0;
  u.cached += top.reused || 0;
  u.output += top.output_tokens || 0;
  const read = top.prompt_read ?? Math.max(0, (top.prompt_tokens || 0) - (top.reused || 0));
  if (top.prompt_ms > 0 && read > 0) { u.read += read; u.prompt_ms += top.prompt_ms; }
  const gen = top.engine_generated ?? top.output_tokens;
  if (top.decode_ms > 0 && gen > 0) { u.dgen += gen; u.decode_ms += top.decode_ms; }
  u.at = Date.now();
  const ids = Object.keys(usage);
  if (ids.length > USAGE_MAX) for (const id of ids.sort((a, b) => usage[a].at - usage[b].at).slice(0, ids.length - USAGE_MAX)) delete usage[id];
  writeUsage();
}
// 0.2.1 #11 (12/13 engine 3; serve's strata_stop_reason, engine 1, engine 2's GO 20:11): why the engine stopped a reply, when it was
// not the plain end or the output limit.  serve keeps finish_reason "length" for these (dsh then says "the output limit") and puts the
// reason in strata_stop_reason on the last chunk; dsh does not pass that field on, so the proxy picks it out of the stream it relays
// (tapStop: the stream is piped to dsh unchanged) and keeps the newest few per chat in SESSION_DIR\chat-stops.json.  The chat page
// asks for them through the relay (GET /proxy/stops?chats=...) to say why its "stopped" marker came.
const STOPS = path.join(DIR, "chat-stops.json");
const STOPS_SHOWN = new Set(["repeat", "reasoning_loop", "nonfinite"]);
const STOPS_PER_CHAT = 16, STOPS_MAX_CHATS = 500;
let stops = {};
function loadStops() {
  try { const j = JSON.parse(fs.readFileSync(STOPS, "utf8")); stops = j && typeof j === "object" ? j : {}; } catch { stops = {}; }
}
function addStop(job, reason) {
  if (!job.chat || !STOPS_SHOWN.has(reason)) return;
  const list = stops[job.chat] || (stops[job.chat] = []);
  list.push({ at: Date.now(), reason });
  if (list.length > STOPS_PER_CHAT) list.splice(0, list.length - STOPS_PER_CHAT);
  const ids = Object.keys(stops);
  if (ids.length > STOPS_MAX_CHATS) {
    const last = (id) => stops[id][stops[id].length - 1].at;
    for (const id of ids.sort((a, b) => last(a) - last(b)).slice(0, ids.length - STOPS_MAX_CHATS)) delete stops[id];
  }
  try { fs.writeFileSync(STOPS + ".tmp", JSON.stringify(stops)); fs.renameSync(STOPS + ".tmp", STOPS); } catch (e) { log(`stops: not written (${e.message})`); }
  log(`#${job.n} the engine stopped the reply: ${reason} (chat …${job.chat.slice(-6)})`);
}
const STOP_RE = /"strata_stop_reason"\s*:\s*"([a-z_]+)"/g;
function tapStop(ur, job) {
  let carry = "", reason = null;
  ur.on("data", (c) => {
    const s = carry + c.toString("latin1");     // the key and its values are ASCII: no UTF-8 decoding across chunk edges needed
    if (s.includes("strata_stop_reason")) for (const m of s.matchAll(STOP_RE)) reason = m[1];
    carry = s.slice(-96);
  });
  ur.on("end", () => { if (reason) addStop(job, reason); });
}
function stopsView(req, res) {
  const u = new URL(req.url, "http://x");
  const ids = [...new Set(String(u.searchParams.get("chats") || "").split(","))].filter((x) => CHAT_ID_RE.test(x)).slice(0, 64);
  const chats = {};
  for (const id of ids) if (stops[id]) chats[id] = stops[id];
  res.writeHead(200, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
  res.end(JSON.stringify({ chats, at: Date.now() }));
}
const usageRow = (x) => ({ requests: x.requests, input: x.input, cached: x.cached, output: x.output,
  prefill_tok_s: x.prompt_ms > 0 ? Math.round((10 * x.read) / (x.prompt_ms / 1000)) / 10 : null,
  decode_tok_s: x.decode_ms > 0 ? Math.round((10 * x.dgen) / (x.decode_ms / 1000)) / 10 : null });
function refreshLowDiskFlag() {
  if (!ssdSavePausedLowDisk) return;
  const freeNow = freeBytesOf(DIR);
  const need = (ssdSavePausedInfo && Number(ssdSavePausedInfo.needed_bytes)) || 0;
  if (freeNow != null && freeNow - need >= CAP_FREE_FLOOR) {
    ssdSavePausedLowDisk = false;
    ssdSavePausedInfo = null;
  }
}
// 0.3.1 P2-7: inspect & force-cancel running / queued proxy requests (including runaway subagents).
function jobSnapshot(j, state) {
  const now = Date.now();
  return {
    id: String(j.n),
    n: j.n,
    chat: j.chat || null,
    kind: j.kind || (j.warm ? "warm_head" : "chat"),
    state,
    startedAt: j.startedAt || null,
    queuedAt: j.at || null,
    elapsed_ms: j.startedAt ? Math.max(0, now - j.startedAt) : 0,
    wait_ms: j.at ? Math.max(0, (j.startedAt || now) - j.at) : 0,
    prompt_tokens: j.prompt_tokens || 0,
  };
}
function activeSnapshot() {
  const active = [];
  if (running && !running.gone) active.push(jobSnapshot(running, "running"));
  if (warming && !warming.gone && warming !== running) active.push(jobSnapshot(warming, "running"));
  const queued = queue.filter((q) => q && !q.gone).map((q) => jobSnapshot(q, "queued"));
  return { ok: true, active, queued };
}
function endQueuedCancelled(job) {
  const { res } = job;
  job.started = true;
  if (!res || res.writableEnded) return;
  if (!res.headersSent) {
    res.writeHead(499, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
    res.end(JSON.stringify({ error: { message: "Request cancelled by user", type: "cancelled", code: "cancelled" } }));
  } else {
    res.end(sseError("Request cancelled by user", 499));
  }
}
function activeView(res) {
  res.writeHead(200, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
  res.end(JSON.stringify(activeSnapshot()));
}
async function cancelRoute(req, res) {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  let body = {};
  try {
    const raw = Buffer.concat(chunks).toString("utf8").trim();
    if (raw) body = JSON.parse(raw);
  } catch {
    res.writeHead(400, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
    return res.end(JSON.stringify({ ok: false, error: "cancel: invalid JSON body" }));
  }
  const all = body && body.all === true;
  const targetId = body && body.id != null ? String(body.id) : null;
  const chatSet = new Set();
  if (body && typeof body.chat === "string" && body.chat) chatSet.add(body.chat);
  if (body && Array.isArray(body.chats)) for (const c of body.chats) if (typeof c === "string" && c) chatSet.add(c);
  if (!all && !targetId && !chatSet.size) {
    res.writeHead(400, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
    return res.end(JSON.stringify({ ok: false, error: "cancel: specify { id }, { chat }, { chats }, or { all: true }" }));
  }
  const matches = (j) => {
    if (!j || j.gone) return false;
    if (all) return true;
    if (targetId && String(j.n) === targetId) return true;
    if (chatSet.size && j.chat && chatSet.has(j.chat)) return true;
    return false;
  };
  const cancelled = [];
  // 1. Remove matching queued requests first so cancelling the active one never starts a doomed queued sibling
  for (let i = queue.length - 1; i >= 0; i--) {
    const q = queue[i];
    if (matches(q)) {
      queue.splice(i, 1);
      q.gone = true;
      q.cancelledByUser = true;
      if (q.abortController && !q.abortController.signal.aborted) {
        try { q.abortController.abort(new Error("cancelled by user")); } catch { /* ignore */ }
      }
      endQueuedCancelled(q);
      cancelled.push(jobSnapshot(q, "queued"));
    }
  }
  // 2. Abort matching active request(s)
  for (const act of [running, warming]) {
    if (act && matches(act) && !cancelled.some((x) => x.n === act.n)) {
      act.gone = true;
      act.cancelledByUser = true;
      if (act.abortController && !act.abortController.signal.aborted) {
        try { act.abortController.abort(new Error("cancelled by user")); } catch { /* ignore */ }
      }
      if (act.cancel) act.cancel();
      else endQueuedCancelled(act);
      cancelled.push(jobSnapshot(act, "running"));
    }
  }
  if (all && prefetchRun && !prefetchRun.ctl.cancelled) {
    prefetchRun.ctl.cancelled = true;
    prefetchRun.ctl.by = "cancel-all";
    prefetchRun.ctl.at = Date.now();
    if (prefetchRun.ctl.abort) prefetchRun.ctl.abort.abort();
  }
  if (cancelled.length) log(`cancel (${all ? "all" : targetId ? "#" + targetId : [...chatSet].join(",")}): cancelled ${cancelled.length} request(s)`);
  const snap = activeSnapshot();
  res.writeHead(200, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
  res.end(JSON.stringify({ ok: true, cancelled, active_remaining: snap.active.length, queued_remaining: snap.queued.length }));
}
function currentView(res) {
  refreshLowDiskFlag();
  const snap = activeSnapshot();
  const body = { chat: (running && running.chat) || null, n: running ? running.n : null, since: running ? running.at : null,
    waiting: queue.filter((q) => !q.warm && !q.gone && q.chat).map((q) => q.chat),
    active_count: snap.active.length,
    queued_count: snap.queued.length,
    // 12/15 (b): {why: "other_settings" | "refused", tokens: the file's, images: the request's} while a request read again from the start runs
    reread: running && running.chat && running.reread ? running.reread : null,
    // 0.3.1 P1-8: surface low-disk SSD pause flag to Web UI via relay /m/strata
    ssd_save_paused_low_disk: ssdSavePausedLowDisk,
    ssd_save_paused_info: ssdSavePausedInfo };
  res.writeHead(200, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
  res.end(JSON.stringify(body));
}
function usageView(req, res) {
  const u = new URL(req.url, "http://x");
  const ids = [...new Set(String(u.searchParams.get("chats") || "").split(","))].filter((x) => CHAT_ID_RE.test(x)).slice(0, 64);
  const chats = {};
  const sum = { requests: 0, input: 0, cached: 0, output: 0, read: 0, prompt_ms: 0, dgen: 0, decode_ms: 0 };
  for (const id of ids) {
    const x = usage[id];
    if (!x) continue;
    chats[id] = usageRow(x);
    for (const k of Object.keys(sum)) sum[k] += x[k] || 0;
  }
  res.writeHead(200, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
  res.end(JSON.stringify({ chats, sum: usageRow(sum), at: Date.now() }));
}

async function status(res) {
  syncEngineIdReset();
  if (!busy && !running && hasLiveOrReal()) await fetchMetrics();
  refreshLowDiskFlag();
  const freeNow = freeBytesOf(DIR);
  const body = {
    upstream: UPSTREAM.href, dir: DIR, slots: !slotsOff(), queue: queue.length, busy, draining, warm_head: true,
    startup_warm: true,
    live_this_run: hasLiveOrReal(),
    cap_gib: Number(gib(capBytes())), files_gib: Number(gib(totalBytes())),   // 11/27
    free_floor_gib: Number(gib(CAP_FREE_FLOOR)),
    ...(freeNow != null ? { free_gib: Number(gib(freeNow)) } : {}),
    ssd_save_paused_low_disk: ssdSavePausedLowDisk,
    ...(ssdSavePausedInfo ? { ssd_save_paused_info: ssdSavePausedInfo } : {}),
    warm_gate: { allow_warm: !hasLiveOrReal(), active: isWarmGateOpen(), real_requests: realRequestsThisEngine, real_started: realStartedThisEngine, engine_gen: engineGen },
    heads: heads.map((h) => ({ count: h.count, last: h.last, model: h.body.model, tools: (h.body.tools || []).length })),
    live: live && { messages: live.seq.length - 1, tokens: live.tokens, saved: live.fresh },
    files: entries.map((e) => ({ file: e.file, messages: e.seq.length - 1, tokens: e.tokens, gib: Number(gib(e.bytes || 0)), used: new Date(e.usedAt).toLocaleString("sv-SE"),
      chats: (e.chats || []).length,   // 11/27: how many chat ids a file carries (0: an older file); the ids themselves are not shown
      ...(curKey() ? { these_settings: keyOk(e, curKey()) } : {}) })),   // 12/15 (a): false = kept for other settings
    key: curKey() ? curKey().slice(0, 8) : null,   // 12/15 (a): the key now (null: no keys, as before)
    ram_cache: {   // 12/22 GH#26 + 0.3.1 P1-6: engine RAM conversation cache priority status
      mode: ramCacheMode(),
      active: isRamActive(ramLastCc),
      slots: ramLastCc ? (ramLastCc.slots ?? null) : null,
      budget_mib: ramLastCc ? (ramLastCc.budget_mib ?? null) : null,
      engine_parked: ramLastCc ? (ramLastCc.parked ?? 0) : 0,
      mirror_parked: ramParked.length,
      bytes: ramLastCc ? (ramLastCc.bytes ?? 0) : 0,
      ssd_flush_interval_ms: SSD_FLUSH_INTERVAL_MS,
      ssd_idle_flush_ms: SSD_IDLE_FLUSH_MS,
    },
    stats,
    decode_prewarm: { enabled: HEAD_DECODE_PREWARM, tokens: HEAD_DECODE_PREWARM_TOKENS, timeout_ms: HEAD_DECODE_PREWARM_TIMEOUT_MS, done: decodePrewarmDone, attempts: decodePrewarmAttempts },
    ...(HEAD_FILE_KEEP ? { head_files: headFiles.map((h) => ({ file: h.file, tokens: h.tokens, gib: Number(gib(h.bytes || 0)), this_run: h.run === HEAD_RUN, bad: !!h.bad })) } : {}),   // 12/10 (しおり)
  };
  res.writeHead(200, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" });
  res.end(JSON.stringify(body, null, 1));
}

// 11/14 (stage 2 of release/security/PLAN.md): the same fence Strata itself has, since passThrough()/forward() write
// Strata's own Host (127.0.0.1:8080) and so switch Strata's check off. A web page in a browser on this PC must not reach
// Strata through here by a DNS rebinding (another Host) or by sending from its own origin.
//  - Host: only the loopback names (127.0.0.1, localhost, [::1], any port) and those in PROXY_ALLOWED_HOSTS
//    ("name[:port],..."; empty by default); otherwise 421.
//  - Origin: when there is one (browsers send it; dsh, curl and PowerShell do not), it must be this same host;
//    Sec-Fetch-Site, when there is one, must be same-origin or none (typed in the address bar); otherwise 403.
const LOOPBACK = new Set(["127.0.0.1", "localhost", "[::1]"]);
const EXTRA_HOSTS = new Set((process.env.PROXY_ALLOWED_HOSTS || "").toLowerCase().split(/[\s,]+/).filter(Boolean));
function refusal(req) {
  const host = String(req.headers.host || "").toLowerCase();
  const m = host.match(/^(\[[0-9a-f:.]+\]|[^:[\]]+)(?::\d{1,5})?$/);
  if (!EXTRA_HOSTS.has(host) && !(m && LOOPBACK.has(m[1]))) return [421, "this Host is not served here"];
  const site = req.headers["sec-fetch-site"];
  if (site && site !== "same-origin" && site !== "none") return [403, `cross-site request refused (Sec-Fetch-Site: ${site})`];
  const origin = req.headers.origin;
  if (origin != null) {
    let o = null;
    try { o = new URL(origin); } catch { /* "null" and the like */ }
    if (!o || (o.protocol !== "http:" && o.protocol !== "https:") || o.host !== host) return [403, "cross-site request refused (Origin)"];
  }
  return null;
}

const server = http.createServer((req, res) => {
  const refused = refusal(req);
  if (refused) {
    log(`refused ${req.method} ${String(req.url).slice(0, 80)}: ${refused[1]}`);
    res.writeHead(refused[0], { "content-type": "application/json", "cache-control": "no-store", "x-content-type-options": "nosniff" });
    return res.end(JSON.stringify({ error: { message: refused[1] } }));
  }
  if (req.method === "GET" && req.url === "/proxy/status") return status(res);
  if (req.method === "GET" && req.url === "/proxy/current") return currentView(res);   // 11/27 (engine 2)
  if (req.method === "GET" && (req.url === "/proxy/active" || req.url.startsWith("/proxy/active?"))) return activeView(res);   // 0.3.1 P2-7
  if (req.method === "POST" && (req.url === "/proxy/cancel" || req.url.startsWith("/proxy/cancel?"))) { cancelRoute(req, res); return; }   // 0.3.1 P2-7
  if (req.method === "GET" && req.url.startsWith("/proxy/usage")) return usageView(req, res);   // 11/27 (engine 2)
  if (req.method === "GET" && req.url.startsWith("/proxy/stops")) return stopsView(req, res);   // 0.2.1 #11
  if ((req.method === "GET" || req.method === "POST") && (req.url === "/proxy/warm-gate" || req.url.startsWith("/proxy/warm-gate?"))) {
    warmGateRoute(req, res);
    return;
  }
  if (req.method === "POST" && (req.url === "/proxy/startup-begin" || req.url.startsWith("/proxy/startup-begin?"))) {
    warmGateRoute(req, res, "begin");
    return;
  }
  if (req.method === "POST" && (req.url === "/proxy/startup-end" || req.url.startsWith("/proxy/startup-end?"))) {
    warmGateRoute(req, res, "end");
    return;
  }
  const isStartupWarmHdr = !!(req.headers["x-strata-startup-warm"]
    || (req.headers["x-sync-warm"] && (String(req.headers["x-sync-warm-kind"] || "").toLowerCase() === "startup" || req.headers["x-sync-warm-sync"] === "1")));
  if (req.method === "POST" && /\/chat\/completions(\?|$)/.test(req.url) && isStartupWarmHdr) {   // 0.3.1 P1-10: launcher startup warm()
    const chunks = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => {
      let j = null;
      try { j = JSON.parse(Buffer.concat(chunks).toString("utf8")); } catch { /* answered below */ }
      if (!j || !Array.isArray(j.messages) || !j.messages.length) {
        res.writeHead(400, { "content-type": "application/json" });
        return res.end(JSON.stringify({ error: { message: "startup warm: no messages" } }));
      }
      if (hasLiveOrReal()) {
        stats.warms_dropped++;
        log("startup warm skipped: a real conversation is already active on this engine");
        res.writeHead(200, { "content-type": "application/json", "cache-control": "no-store" });
        return res.end(JSON.stringify({ ok: true, skipped: true, why: "live_conversation_active", has_live: !!live, real_requests: realRequestsThisEngine, engine_gen: engineGen }));
      }
      delete req.headers["x-strata-startup-warm"];
      delete req.headers["x-sync-warm"];
      delete req.headers["x-sync-warm-kind"];
      delete req.headers["x-sync-warm-sync"];
      chat(req, res, Buffer.from(JSON.stringify(j), "utf8"), true, { startupWarm: true });
    });
    return;
  }
  if (req.method === "POST" && /\/chat\/completions(\?|$)/.test(req.url) && req.headers["x-sync-warm"]) {   // 11/18 W11: warm-up
    const chunks = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => {
      let j = null;
      try { j = JSON.parse(Buffer.concat(chunks).toString("utf8")); } catch { /* answered below */ }
      if (!j || !Array.isArray(j.messages) || !j.messages.length) {
        res.writeHead(400, { "content-type": "application/json" });
        return res.end(JSON.stringify({ error: { message: "warm-up: no messages" } }));
      }
      if (hasLiveOrReal()) {
        stats.warms_dropped++;
        log("warm head skipped: a real conversation is already active on this engine");
        res.writeHead(202, { "content-type": "application/json", "cache-control": "no-store" });
        return res.end(JSON.stringify({ ok: true, skipped: true, queued: false, why: "live_conversation_active", has_live: !!live, real_requests: realRequestsThisEngine, engine_gen: engineGen }));
      }
      delete req.headers["x-sync-warm"];
      delete req.headers["x-sync-warm-kind"];
      delete req.headers["x-sync-warm-sync"];
      res.writeHead(202, { "content-type": "application/json", "cache-control": "no-store" });
      res.end(JSON.stringify({ queued: true, queue: queue.length + (busy ? 1 : 0) }));
      chat(req, new Sink(), Buffer.from(JSON.stringify(j), "utf8"), true);
    });
    return;
  }
  if (req.method === "POST" && (req.url === "/proxy/save-live" || req.url.startsWith("/proxy/save-live?"))) { saveLive(req, res); return; }
  if (req.method === "POST" && req.url === "/proxy/forget") { forget(req, res); return; }   // 11/27 (m1127-gui-delete)
  if (req.method === "POST" && /\/chat\/completions(\?|$)/.test(req.url)) {
    const chunks = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => chat(req, res, Buffer.concat(chunks)));
    return;
  }
  passThrough(req, res);
});
server.requestTimeout = 0;   // a request may wait its turn for minutes
server.headersTimeout = 60000;
server.on("error", (e) => {
  log(`cannot listen on 127.0.0.1:${PORT}: ${e.message}`);
  console.error(e.message);
  process.exit(1);
});
server.listen(PORT, "127.0.0.1", () => {
  loadIndex();
  loadUsage();   // 11/27 (engine 2)
  loadStops();   // 0.2.1 #11
  prune();
  loadHeads();
  loadMoved();   // 12/10 (the move)
  if (HEAD_FILE_KEEP) loadHeadFiles();   // 12/10 (しおり)
  log(`listening on 127.0.0.1:${PORT} -> ${UPSTREAM.href}, session files in ${DIR} (${entries.length} kept)` +
    (MOVE_REMINDERS ? `, first-turn reminders moved into the head (${movedChats.length} chats so far)` : "") +
    (HEAD_FILE_KEEP ? `, head files ${headFiles.length} (written again at this run's warm-up)` : ""));
  console.log(`Strata session proxy: 127.0.0.1:${PORT} -> ${UPSTREAM.href} (log: ${LOG})`);
  console.log(`Strata session proxy: accepts Host loopback${EXTRA_HOSTS.size ? ` and ${[...EXTRA_HOSTS].join(", ")} (PROXY_ALLOWED_HOSTS)` : " only"}`);
});
