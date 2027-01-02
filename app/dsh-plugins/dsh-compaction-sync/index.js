// dsh-compaction-sync (11/27, Sync-Strata 0.2.0, engine 3): dsh-compaction-basic with a summarization request that the local
// engine can continue from what it already holds.  The row `compaction-basic` of dsh's preset loads this file instead of
// '@deepseek-ai/dsh-compaction-basic' (the launcher's sync_ctx.py writes the path into run/dsh-ctx.patch.yml); everything but
// the one hook the base class offers for it, summarize(input, agent, signal), is the base class's.
//
// Why (本人's daily use, 11/27 03:09: one compaction read 143,151 tokens again in 182 s, and the request after it 61,110 in 80 s):
//  A  dsh-compaction-basic sends the summarization request without the conversation's reasoning effort, so pi-ai sends the "off"
//     value; Strata's chat template writes the effort sentence at the start of the system message only for the other levels,
//     so the prompt differs from its first words and nothing of the conversation can be reused.  Here the request carries the
//     routed request's own config (header.config: the effort and whatever else shapes the prompt), with the summary's maxTokens.
//  B  replay "full": the request is the conversation's next request exactly - system + session.deriveMessages(), the same list
//     the agent loop sends (dsh-agent-loop buildRequest) - and the instruction after it.  The engine continues what it holds and
//     reads only the instruction.  dsh's own request replays only the shadowed region (system + the oldest part), which ends in
//     the middle of the conversation where a hybrid (SSM) engine keeps no checkpoint, so only the system prompt was reused.
//     What is replaced does not change (the region, shadowedSeqs): the instruction says which last messages stay verbatim after
//     the checkpoint, so the summary covers everything before them and does not restate them.
//     replay "region" keeps dsh's request (with A).  A context-overflow recovery always uses "region" (the full conversation
//     did not fit), and so does a full request that would not leave room for the summary in the model's window.
//  C  (11/30; the owner's decision 20:28 - in 0.2.0, as tuning outside the engine.  The Discord report - one conversation grew to the window and neither the automatic summary nor
//     /compact could finish, "summarization truncated at the token cap").  dsh never checks that the summary request itself fits
//     the model's window: its region is the whole conversation but the last message for /compact and an overflow recovery, and
//     its meter counts 4 characters as one token (Japanese: about a quarter of the real count).  Here every request is priced
//     first, on the safe side (one token for every non-ASCII character, one for every 3 ASCII ones):
//       system + tools + messages + the summary's maxTokens + INSTRUCTION_ROOM + a margin (window/64, at least 2048) <= the window.
//     A full request that does not fit goes to the region (as before, now with the safe count as well as the meter's).  A region
//     that does not fit is summarized in parts, oldest first: part 1 is the system and the oldest messages that fit; each next
//     part is the system, the checkpoint so far (framed as dsh frames a checkpoint) and the next messages; the instruction is
//     dsh's own, whose rule for a PRIOR checkpoint merges it.  The last part's summary is the summary of the whole region, so the
//     region dsh chose (and so the automatic summary, /compact and the overflow recovery alike) does not change.  A part never
//     splits an assistant message from its tool results; one message larger than a part has its longest texts cut in the middle.
// Config: the base class's keys, plus  replay: 'full' | 'region'  (default 'region' until 本人 has seen a summary made the
// full way; the launcher writes the value).
// The instruction texts are dsh-compaction-basic's (MIT, @deepseek-ai/dsh-compaction-basic 0.2.0-rc.2 lib/index.js 243-278) with
// the first paragraph and one rule changed for the full replay; the checkpoint framing (CHECKPOINT_PREAMBLE and the tags) is
// its frameSummary's (lib/index.js 280, 344-356).
//  D  (11/30 21:0x; the manager's decision 21:0x - in 0.2.0, the plugin only.  A second Discord report: 28 images, the last answer
//     "The").  dsh's meter builds on the last answer's usage (the engine's real count, images included) only while the request
//     settings (model, maxTokens, effort, the tool list) are those of that answer; otherwise it counts the whole conversation at
//     4 characters a token, an image at a few tens, and a Japanese conversation looks about a quarter of its size: the automatic
//     summary does not start before the window is full.  Here, after the base class's pressure check found nothing to do and only
//     when the meter's baseline is NOT that usage, the conversation is priced the safe way (C's count; an image at IMAGE_TOKENS);
//     at or over the base class's threshold, the summary runs on the base class's own context-overflow path (compactIfNeeded with
//     "context-overflow": every message but the newest is summarized, through C's parts when the window needs them).  A meter on
//     its usage baseline is left alone (the real count plus a small estimate since; fix 2's margin covers that estimate).
import { createRequire } from "node:module";
import { realpathSync, appendFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL, fileURLToPath } from "node:url";
import { isDeepStrictEqual } from "node:util";

/** Import a package of the running dsh: from this file's place first (app/dsh/plugins/<this>/ -> app/dsh/node_modules),
 *  then from dsh's own entry point, SYNC_DSH_ROOT, or sibling app/dsh/package.json (when shipped in app/pack/plugins/). */
async function importHost(specifier) {
  try {
    return await import(specifier);
  } catch (first) {
    const bases = [];
    if (typeof process.argv[1] === "string" && process.argv[1] !== "") {
      bases.push(process.argv[1]);
      try { bases.push(realpathSync(process.argv[1])); } catch { /* no real path */ }
    }
    if (typeof process.env.SYNC_DSH_ROOT === "string" && process.env.SYNC_DSH_ROOT !== "") {
      bases.push(join(process.env.SYNC_DSH_ROOT, "package.json"));
    }
    const here = fileURLToPath(import.meta.url);
    bases.push(join(here, "..", "..", "..", "package.json"));
    bases.push(join(here, "..", "..", "..", "..", "dsh", "package.json"));
    for (const base of bases) {
      try {
        const resolved = createRequire(pathToFileURL(base)).resolve(specifier);
        return await import(pathToFileURL(resolved).href);
      } catch { /* the next base */ }
    }
    throw first;
  }
}

const basic = await importHost("@deepseek-ai/dsh-compaction-basic");
const llm = await importHost("@deepseek-ai/dsh-llm");
const schemaModule = await importHost("@deepseek-ai/schemastery");
const z = schemaModule.default ?? schemaModule;
const Base = basic.BasicCompactionEngine ?? basic.default;
const { BlockAssembler, LlmError, contentHasImage } = llm;

/** This plugin's own keys (removed before the base class validates its config). */
export const SYNC_KEYS = ["replay"];
const REPLAYS = ["full", "region"];
const INSTRUCTION_ROOM = 1024;       // tokens kept free for the instruction itself when a full request is priced
// C (11/30): the safe count of a request
const ASCII_PER_TOKEN = 3;           // ASCII characters per token (code and English run 3.5-4)
const MESSAGE_OVERHEAD = 8;          // the chat template's tokens around one message
const IMAGE_TOKENS = 1024;           // one image block (its data is not text)
const CUT_KEEP = 1000;               // characters a cut text keeps at least (head and tail together)

/** Split a config into the base class's part and this plugin's options. */
export function splitConfig(config = {}) {
  const base = { ...config };
  const own = {};
  for (const k of SYNC_KEYS) {
    if (k in base) {
      if (base[k] !== undefined) own[k] = base[k];
      delete base[k];
    }
  }
  const replay = own.replay ?? "region";
  if (!REPLAYS.includes(replay)) throw new Error(`dsh-compaction-sync: replay must be "full" or "region" (got ${JSON.stringify(replay)})`);
  return { base, options: Object.freeze({ replay }) };
}

const SUMMARY_OPEN_TAG = "<compacted-summary>";
const SUMMARY_CLOSE_TAG = "</compacted-summary>";
const CHECKPOINT_PREAMBLE = "This is an automatically generated checkpoint condensing an earlier span of the conversation to free up context. Treat the captured context as established background and build on it without restating it. Continue the task directly from the messages that follow, without acknowledging this checkpoint.";
const STRUCTURE = [
  "Output EXACTLY the Markdown structure below: keep every section, in order. Use terse bullets, not prose paragraphs. Write \"(none)\" for an empty section — never drop a section.",
  "",
  "## Primary Request and Intent",
  "- [the user's original and evolving goals; quote verbatim where the exact wording matters]",
  "",
  "## Key Technical Concepts",
  "- [technologies, frameworks, patterns, and conventions in play]",
  "",
  "## Files and Code",
  "- [exact path: why it matters, key changes or snippets]",
  "",
  "## Errors and Fixes",
  "- [error: how it was resolved, plus any related user feedback]",
  "",
  "## Pending Jobs",
  "- [explicitly requested work not yet completed]",
  "",
  "## Current Work",
  "- [precisely what was in progress at this checkpoint]",
  "",
  "## Next Step",
  "- [the single next action, directly in line with the most recent request, or \"(none)\"]",
  "",
  "## Critical Context",
  "- [decisions and their rationale, constraints, user preferences, open questions, data needed to continue]",
  "",
  "Rules:",
  "- Write concise English engineering prose. Preserve exact file paths, commands, error strings, identifiers, numeric values, function signatures, and syntax fragments.",
  "- Capture user feedback and explicit instructions faithfully, especially corrections.",
  "- Do NOT mention this summarization request or that the context was compacted.",
  "- Output only the checkpoint text: do not call any tool or take any other action.",
  `- If the conversation already contains a ${SUMMARY_OPEN_TAG} block, it is a PRIOR checkpoint. Do not copy it forward verbatim: preserve still-true facts, drop stale ones, and merge newer information into a single consolidated summary under the same structure.`,
];
const FIRST = "You are now acting as a compaction engine for this AI coding assistant. Condense the conversation ABOVE into a structured checkpoint that lets another model resume the work with no loss of essential context.";

/** dsh-compaction-basic's instruction, word for word (the region replay). */
export const REGION_INSTRUCTION = [FIRST, "", ...STRUCTURE].join("\n");

/**
 * The instruction for the full replay: the checkpoint replaces the conversation up to the kept tail, which follows it verbatim.
 * @param kept - how many of the last messages stay after the checkpoint.
 * @param first - the first kept message (its role and opening words name the boundary).
 */
export function fullInstruction(kept, first, last) {
  const where = describe(first);
  // 11/27 (the live check through the real dsh): with only the first kept message named, the model put the boundary one step late
  // and left the last covered file out ("part4-part7 are in the kept messages" while part4 was covered). Name both sides.
  const upto = describe(last);
  const boundary = [
    `The checkpoint will REPLACE every message above except the last ${kept === 1 ? "message" : `${kept} messages`}, which stay verbatim right after the checkpoint`
      + (where ? ` (they start with ${where}).` : "."),
    upto ? `The checkpoint must cover everything up to and including ${upto}: that message and everything before it will be gone.` : "",
    "Cover everything before those kept messages in full, including the results of the last steps before them. Do not restate the kept messages: mention them only where needed to connect the earlier work to them.",
  ].filter(Boolean).join(" ");
  const rules = [...STRUCTURE];
  rules.splice(rules.indexOf("- Do NOT mention this summarization request or that the context was compacted."), 0,
    "- Anything that appears only in the kept messages needs no copy in the checkpoint: those messages follow it unchanged.");
  return [FIRST, "", boundary, "", ...rules].join("\n");
}

/** "the <role> message that begins: "…"" for the boundary, or "" when the message has nothing short to quote. */
export function describe(message) {
  if (message == null) return "";
  const role = typeof message.role === "string" ? message.role : "next";
  const blocks = typeof message.content === "string" ? [{ type: "text", text: message.content }] : Array.isArray(message.content) ? message.content : [];
  for (const b of blocks) {
    const t = typeof b?.text === "string" ? b.text : typeof b?.content === "string" ? b.content : "";
    const s = t.replace(/\s+/g, " ").trim();
    if (s) return `the ${role} message that begins: "${(s.length > 80 ? s.slice(0, 80) + "…" : s).replace(/"/g, "'")}"`;
  }
  for (const b of blocks) {
    const name = b?.name ?? b?.toolName;
    if (typeof name === "string" && name) return `the ${role} message with a call to the tool "${name}"`;
  }
  return `the ${role} message`;
}

/** The provider/model the conversation was last routed to (dsh-compaction-basic's conversationTarget). */
function conversationTarget(agent) {
  const c = agent.session.requestHeader()?.config;
  if (c !== undefined && c.provider?.length > 0 && c.model?.length > 0) return { provider: c.provider, model: c.model };
  const o = agent.options ?? {};
  if (o.provider?.length > 0 && o.model?.length > 0) return { provider: o.provider, model: o.model };
  return undefined;
}

/** The summary's maxTokens and summarization route for this target (the base's per-model override, else its defaults). */
function policyFor(config, target) {
  const o = target === undefined ? undefined : (config.modelPolicies ?? []).find((p) => p.provider === target.provider && p.model === target.model);
  return {
    maxTokens: o?.maxTokens ?? config.maxTokens,
    summarizationProvider: o?.summarizationProvider ?? config.summarizationProvider ?? "",
    summarizationModel: o?.summarizationModel ?? config.summarizationModel ?? "",
  };
}

function finishError(finish) {
  switch (finish?.kind) {
    case "error":
    case "aborted": return new LlmError(finish.failure.message, finish.failure.code, finish.failure);
    case "max-tokens": {
      const error = new Error("summarization truncated at the token cap (incomplete checkpoint)");
      error.code = "MAX_TOKENS";
      return error;
    }
    case undefined: return new Error("summarization stream ended without a finish");
    default: return undefined;
  }
}

// ------------------------------------------------------------------ C: the summary's budget (11/30)
/** The common CJK ideographs (JIS X 0208 level 1 and GB2312 level 1), for textTokens: a word of them is about half a token a character. */
const COMMON_HAN = (() => {
  const set = new Set();
  const add = (label, lead0, lead1, lo0, lo1, skip, last) => {
    let dec;
    try { dec = new TextDecoder(label); } catch { return; }
    for (let hi = lead0; hi <= lead1; hi++) for (let lo = lo0; lo <= lo1; lo++) {
      if (lo === 0x7f || skip(hi, lo)) continue;
      const s = dec.decode(Uint8Array.of(hi, lo));
      const c = s.charCodeAt(0);
      if (s.length === 1 && c >= 0x4e00 && c <= 0x9fff) set.add(c);
    }
  };
  add("shift_jis", 0x88, 0x98, 0x40, 0xfc, (hi, lo) => (hi === 0x88 && lo < 0x9f) || (hi === 0x98 && lo > 0x72));
  add("gbk", 0xb0, 0xd7, 0xa1, 0xfe, () => false);
  return set;
})();

/** Tokens of a text on the safe side.  12/01 (the real tokens a character, Sync-M's tokenizer: common kanji words 0.5, random level-1 kanji
 *  1.1, other kanji 1.7 to 2.0, emoji 2.8 to 3.0, symbols / arrows 2.0 to 2.4, extension A / compatibility / private use 3.0):
 *  ASCII 1 per ASCII_PER_TOKEN; an emoji or any character outside the BMP (two UTF-16 halves) 3; common kanji 1, other ideographs 2;
 *  symbols U+2070-2BFF 3; extension A, compatibility ideographs and private use 3; half-width kana, VS and ZWJ 2; anything else 1. */
export function textTokens(s) {
  let ascii = 0, other = 0;
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    if (c < 0x80) ascii++;
    else if (c >= 0xd800 && c <= 0xdbff) other += 3;
    else if (c >= 0xdc00 && c <= 0xdfff) other += 0;
    else if (c >= 0x4e00 && c <= 0x9fff) other += COMMON_HAN.has(c) || COMMON_HAN.size === 0 ? 1 : 2;
    else if ((c >= 0x3400 && c <= 0x4dbf) || (c >= 0xf900 && c <= 0xfaff) || (c >= 0xe000 && c <= 0xf8ff)) other += 3;
    else if (c >= 0x2070 && c <= 0x2bff) other += 3;
    else if ((c >= 0xff61 && c <= 0xffdc) || (c >= 0xfe00 && c <= 0xfe0f) || c === 0x200d) other += 2;
    else other += 1;
  }
  return Math.ceil(ascii / ASCII_PER_TOKEN) + other;
}

/** Tokens of a message, a list of them, a content block or a tool list, on the safe side (images at IMAGE_TOKENS). */
export function estimateTokens(value) {
  if (value == null) return 0;
  if (typeof value === "string") return textTokens(value);
  if (Array.isArray(value)) return value.reduce((t, v) => t + estimateTokens(v), 0);
  if (typeof value !== "object") return textTokens(String(value));
  if (typeof value.role === "string") {   // a message: its content, and whatever else it carries to the model (tool calls)
    const { content, role, id, source, ...rest } = value;
    return MESSAGE_OVERHEAD + estimateTokens(content) + (Object.keys(rest).length ? textTokens(JSON.stringify(rest)) : 0);
  }
  if (value.type === "image" || value.type === "input_image" || value.type === "image_url") return IMAGE_TOKENS;
  if (typeof value.text === "string") return textTokens(value.text) + 4;
  return textTokens(JSON.stringify(value)) + 4;
}

/** The margin kept free for what the safe count cannot see (the chat template, the tool schemas' rendering). */
export function margin(window) {
  return Math.max(2048, Math.floor(window / 64));
}

/** The messages in units a part never splits: a message and the tool results after it. */
export function toUnits(messages) {
  const units = [];
  for (const m of messages) {
    if ((m?.role === "tool" || m?.role === "toolResult") && units.length > 0) units[units.length - 1].push(m);
    else units.push([m]);
  }
  return units;
}

/** A copy of a unit whose longest texts are cut in the middle until it fits `budget` (or nothing long is left to cut). */
export function shrinkUnit(unit, budget) {
  const out = unit.map((m) => ({
    ...m,
    content: typeof m.content === "string" ? [{ type: "text", text: m.content }] : Array.isArray(m.content) ? m.content.map((b) => ({ ...b })) : m.content,
  }));
  for (let guard = 0; guard < 64; guard++) {
    const over = estimateTokens(out) - budget;
    if (over <= 0) break;
    let best;
    for (const m of out) {
      if (!Array.isArray(m.content)) continue;
      for (const b of m.content) if (typeof b.text === "string" && (best === undefined || b.text.length > best.text.length)) best = b;
    }
    if (best === undefined || best.text.length <= 2 * CUT_KEEP) break;
    const t = best.text;
    // 12/01 (B): the characters to cut come from this text's own characters per token (Japanese about 1, not ASCII_PER_TOKEN):
    // the ASCII rate cut three times too much of a Japanese text
    const cut = Math.min(t.length - CUT_KEEP, Math.ceil(over * (t.length / Math.max(1, textTokens(t)))) + 256);
    const head = Math.ceil((t.length - cut) / 2);
    best.text = `${t.slice(0, head)}\n[… ${cut} characters of this message are left out of the summary request: the message is longer than one request can hold …]\n${t.slice(head + cut)}`;
  }
  return out;
}

/**
 * C: dsh's region request in parts that each fit the window (oldest first).
 * @param messages - dsh's region input: [system?, ...the region].
 * @returns {{system: object[], parts: object[][], whole: number, budget: number}} - one part when the region fits as it is.
 */
export function planParts(messages, tools, window, maxTokens) {
  const system = messages.length > 0 && messages[0]?.role === "system" ? [messages[0]] : [];
  const region = messages.slice(system.length);
  const whole = estimateTokens(region);
  if (window === undefined) return { system, parts: [region], whole, budget: Infinity };
  const fixed = estimateTokens(system) + estimateTokens(tools ?? []) + maxTokens + INSTRUCTION_ROOM + margin(window);
  const first = window - fixed;
  if (whole <= first) return { system, parts: [region], whole, budget: first };
  const later = first - maxTokens - estimateTokens(CHECKPOINT_PREAMBLE) - 64;   // a later part carries the checkpoint so far too
  if (later <= 0) throw new Error(`compaction-sync: the window ${window} leaves no room for a summary part (system and tools ~${fixed - maxTokens - INSTRUCTION_ROOM - margin(window)}, the summary ${maxTokens})`);
  const parts = [];
  let cur = [], curTokens = 0, budget = first;
  for (let unit of toUnits(region)) {
    let t = estimateTokens(unit);
    if (t > later) {
      unit = shrinkUnit(unit, later);
      t = estimateTokens(unit);
      if (t > later) throw new Error(`compaction-sync: one message (~${t} tokens) is larger than a summary part can hold (${later})`);
    }
    if (cur.length > 0 && curTokens + t > budget) {
      parts.push(cur);
      cur = [];
      curTokens = 0;
      budget = later;
    }
    cur.push(...unit);
    curTokens += t;
  }
  if (cur.length > 0) parts.push(cur);
  return { system, parts, whole, budget: first };
}

/** The checkpoint so far as dsh frames one (dsh-compaction-basic frameSummary), for the next part. */
export function checkpointMessage(summary) {
  return Object.freeze({
    role: "user",
    content: [{ type: "text", text: `${CHECKPOINT_PREAMBLE}\n\n${SUMMARY_OPEN_TAG}` }, ...summary, { type: "text", text: SUMMARY_CLOSE_TAG }],
  });
}

/** The model's window for the target, or undefined (then nothing is priced, as before). */
async function windowOf(self, target, signal) {
  try {
    const info = await self.ctx.llm.resolveModelInfo(target.provider, target.model, signal);
    return info?.context?.contextWindow;
  } catch {
    return undefined;
  }
}

/** 12/01 (A): a region the safe count makes one (cut) part of is asked whole first - the real count is usually less (Japanese about two
 *  thirds) and the engine's cached prefix is reused; the cut one only when the whole one is refused as too long, stopped at the token cap, or left no text.
 *  (Before, the whole one was always sent and the cut one never.)  @returns the result, or undefined to go on with the cut part. */
async function wholeCall(self, options, input, instruction, plan) {
  let r;
  try {
    r = await callOnce(self, { ...options, messages: [...input.messages, instruction] });
  } catch (e) {
    if (plan.whole <= plan.budget || !(isOverflow(e) || e?.code === "MAX_TOKENS")) throw e;
    return undefined;
  }
  return r.hasText || plan.whole <= plan.budget ? r : undefined;
}
/** The server's refusal of a request that is longer than the window (dsh's code for it), wherever in the error's chain. */
function isOverflow(e) {
  for (let n = 0; e != null && n < 8; n++, e = e.cause) if (e.code === "CONTEXT_WINDOW_EXCEEDED" || e.failure?.code === "CONTEXT_WINDOW_EXCEEDED") return true;
  return false;
}
/** C: dsh's region request (with A), in as many parts as the window needs.  Each part with no text is asked once more. */
async function regionCall(self, options, input, window, maxTokens) {
  const instruction = Object.freeze({ role: "user", content: [{ type: "text", text: REGION_INSTRUCTION }] });
  const plan = planParts(input.messages, input.tools, window, maxTokens);
  if (plan.parts.length === 1) {
    const r = await wholeCall(self, options, input, instruction, plan);
    if (r !== undefined) return r;
    noteCompaction(self, `the region (~${plan.whole} tokens, counted on the safe side) was refused or gave no text in one request: asked once more with its longest message cut to fit`);
    return callOnce(self, { ...options, messages: [...plan.system, ...plan.parts[0], instruction] });
  }
  noteCompaction(self, `the region (~${plan.whole} tokens, counted on the safe side) and the summary (${maxTokens}) do not fit the window ${window} in one request: summarized in ${plan.parts.length} parts, oldest first`);
  let r, summary;
  for (let i = 0; i < plan.parts.length; i++) {
    const messages = [...plan.system, ...(i === 0 ? [] : [checkpointMessage(summary)]), ...plan.parts[i], instruction];
    r = await callOnce(self, { ...options, messages });
    if (!r.hasText) {
      noteCompaction(self, `part ${i + 1} of ${plan.parts.length} gave no summary text (${describeOutput(r)}); the same request once more`);
      r = await callOnce(self, { ...options, messages });
      if (!r.hasText) throw new Error(`summarization part ${i + 1} of ${plan.parts.length} produced no text summary content`);
    }
    summary = r.summary;
  }
  return r;
}

/**
 * D: the safe pressure check after dsh's own found nothing to do.  The threshold is the base class's (resolveCompactSpec):
 * floor(min(window x thresholdRatio, window - the routed maxTokens - headroomTokens)), with the model's policy override.
 * @returns {{run: boolean, why: string, safe?: number, metered?: number, threshold?: number, kind?: string}}
 */
export async function safePressure(self, agent, signal) {
  const session = agent.session;
  const header = session.requestHeader?.();
  const c = header?.config;
  if (c === undefined || !(c.provider?.length > 0) || !(c.model?.length > 0)) return { run: false, why: "no routed request yet" };
  const m = self.ctx.tokenMeter.measure(session);
  const kind = m.baseline?.kind;
  if (kind === "usage") return { run: false, why: "the meter builds on the engine's usage", kind };
  if (typeof session.deriveMessages !== "function") return { run: false, why: "no deriveMessages", kind };
  const window = await windowOf(self, { provider: c.provider, model: c.model }, signal);
  if (!Number.isInteger(window) || window <= 0) return { run: false, why: "no context window", kind };
  const o = (self.config.modelPolicies ?? []).find((p) => p.provider === c.provider && p.model === c.model);
  const ratio = o?.thresholdRatio ?? self.config.thresholdRatio;
  const headroom = o?.headroomTokens ?? self.config.headroomTokens;
  let reserved = c.maxTokens;
  if (reserved === undefined) {
    try { reserved = (await self.ctx.llm.resolveModelInfo(c.provider, c.model, signal))?.defaultMaxTokens ?? 0; } catch { reserved = 0; }
  }
  const threshold = Math.floor(Math.min(window * ratio, window - reserved - headroom));
  const safe = estimateTokens(session.deriveMessages()) + estimateTokens(header.tools ?? []);
  return { run: threshold > 0 && safe >= threshold, why: "", safe, metered: m.totalTokens, threshold, kind };
}

/**
 * The request's messages and instruction: "full" when the conversation's own next request can be replayed and fits, else dsh's.
 * @returns {{mode: string, why: string, messages: object[], instruction: string, kept: number}}
 */
export async function planRequest(self, input, agent, target, maxTokens, signal) {
  const region = { mode: "region", messages: [...input.messages], instruction: REGION_INSTRUCTION, kept: 0 };
  if (self.syncOptions.replay !== "full") return { ...region, why: "replay region" };
  if (self._syncTriggers?.get(agent) === "context-overflow") return { ...region, why: "context overflow" };
  const session = agent.session;
  if (typeof session.deriveMessages !== "function") return { ...region, why: "no deriveMessages" };
  const all = session.deriveMessages();
  const n = input.messages.length;
  if (all.length <= n) return { ...region, why: "nothing kept after the region" };
  for (let i = 0; i < n; i++) {
    if (!isDeepStrictEqual(all[i], input.messages[i])) return { ...region, why: `the region is not the start of the conversation (message ${i})` };
  }
  try {
    const info = await self.ctx.llm.resolveModelInfo(target.provider, target.model, signal);
    const window = info?.context?.contextWindow;
    // C (11/30): the meter's count (4 characters a token) or the safe count, whichever is larger, and the margin
    // 12/01 (5): when the meter builds on the engine's usage (the real count of the last request; the usual case at the pressure
    // check and at /compact, where nothing is sent yet) its count is used as it is - the safe count (Japanese about 1.5 times the real
    // one) made every Japanese conversation at the line (163840) fall back to the region, which a hybrid engine reads again
    const measured = self.ctx.tokenMeter.measure(session);
    const metered = measured.totalTokens;
    const total = measured.baseline?.kind === "usage" ? metered : Math.max(metered, estimateTokens(all) + estimateTokens(input.tools ?? []));
    if (window !== undefined && total + maxTokens + INSTRUCTION_ROOM + margin(window) > window)
      return { ...region, why: `the conversation (${total}${total > metered ? ` on the safe side; the meter ${metered}` : ""}) and the summary (${maxTokens}) do not fit ${window}` };
  } catch (e) {
    return { ...region, why: `no context window (${e instanceof Error ? e.message : String(e)})` };
  }
  const kept = all.length - n;
  return { mode: "full", why: "", messages: [...all], instruction: fullInstruction(kept, all[n], all[n - 1]), kept };
}

/** The summarization call (dsh-compaction-basic's summarizeWithLlm with A and B). */
export async function summarizeSync(self, input, agent, signal) {
  const session = agent.session;
  const header = session.requestHeader();
  const latest = header?.config;
  const target0 = conversationTarget(agent);
  const policy = policyFor(self.config, target0);
  const configured = policy.summarizationProvider.length === 0 ? undefined : { provider: policy.summarizationProvider, model: policy.summarizationModel };
  const target = configured ?? (latest?.provider ? { provider: latest.provider, model: latest.model } : target0);
  if (target === undefined) throw new Error("no provider/model available for summarization: set both BasicCompactionConfig summarization fields, route one request, or set both AgentOptions fields");
  // A: the routed request's own config when the summary goes to the same model (the effort and the rest that shapes the prompt)
  const same = latest !== undefined && latest.provider === target.provider && latest.model === target.model;
  const plan = await planRequest(self, input, agent, target, policy.maxTokens, signal);
  const messages = [...plan.messages, Object.freeze({ role: "user", content: [{ type: "text", text: plan.instruction }] })];
  const options = {
    ...(same ? latest : {}),
    provider: target.provider,
    model: target.model,
    messages,
    toolHistory: session.toolHistory(),
    ...(input.tools === undefined ? {} : { tools: [...input.tools] }),
    maxTokens: policy.maxTokens,
    sessionId: session.id,
    purpose: "compaction",
    ...(signal === undefined ? {} : { signal }),
  };
  if (!same) delete options.reasoningEffort;
  self.ctx.logger?.info?.(`compaction-sync: ${plan.mode} replay${plan.why ? ` (${plan.why})` : ""}, ${messages.length - 1} messages`
    + (plan.kept ? `, the last ${plan.kept} kept` : "") + `, effort ${options.reasoningEffort ?? "(adapter default)"}`);
  // 11/27 (the live check after2, strata-desktop's order): a full replay may come back with no text at all (the model thought 17
  // tokens and stopped: dsh then failed the compaction and tried again one step later).  Then the same full request once more (it
  // continues what the engine holds: cheap), and if that has no text either, dsh's own region request once.  Errors are as before.
  // C (11/30): a region request is priced and, when it does not fit the window, made in parts (regionCall)
  const window = await windowOf(self, target, signal);
  let r, how = plan.mode;
  if (plan.mode === "region") r = await regionCall(self, options, input, window, policy.maxTokens);
  else {
    // 0.2.1 #8: a full replay cut at the cap is asked once more, shorter; cut again, the region (fullCall)
    const f = await fullCall(self, options, policy.maxTokens);
    if (f === undefined) {
      r = await regionCall(self, options, input, window, policy.maxTokens);   // C: priced, in parts when needed
      how = "region, after two full replies at the output cap";
    } else {
      r = f.r;
      how = f.how;
      if (!r.hasText) {
        noteCompaction(self, `the full replay gave no summary text (${describeOutput(r)}); the same request once more`);
        let capped;
        try {
          r = await callOnce(self, f.options);
          how = `${how}, second try`;
        } catch (e) {
          if (e?.code !== "MAX_TOKENS") throw e;
          capped = e;
        }
        if (capped !== undefined || !r.hasText) {
          noteCompaction(self, capped !== undefined ? `the second full try stopped at the output cap (${capStats(capped)}); dsh's region request once`
            : `the full replay gave no summary text again (${describeOutput(r)}); dsh's region request once`);
          r = await regionCall(self, options, input, window, policy.maxTokens);   // C: priced, in parts when needed
          how = "region, after two full replies without text";
        }
      }
    }
  }
  if (!r.hasText) throw new Error("summarization produced no text summary content");
  if (how !== plan.mode) noteCompaction(self, `the summary came from: ${how}`);
  return {
    summary: r.summary,
    rawOutput: r.rawOutput,
    llmStreamCall: true,
    provider: options.provider,
    model: options.model,
    maxTokens: policy.maxTokens,
    ...(r.usage === undefined ? {} : { usage: r.usage }),
  };
}

/** One summarization call: its blocks, and whether they hold any summary text.  A finish error or an image throws, as in the base.
 *  0.2.1 #8 (12/13): the blocks are taken before the finish is looked at, so an answer cut at the token cap carries what it held
 *  (error.rawOutput, error.usage) for capStats. */
async function callOnce(self, options) {
  const assembler = new BlockAssembler();
  for await (const chunk of self.ctx.llm.stream(options)) assembler.push(chunk);
  const rawOutput = assembler.blocks();
  const error = finishError(assembler.finish);
  if (error !== undefined) {
    if (error.code === "MAX_TOKENS") {
      // not enumerable (engine 2's review, low 1): the cut answer's text is for capStats only, and an error that leaves the plugin
      // (a region request cut at the cap goes to dsh as in 0.2.0) must not carry it into whatever dsh writes about the error
      Object.defineProperty(error, "rawOutput", { value: rawOutput, enumerable: false });
      Object.defineProperty(error, "usage", { value: assembler.usage, enumerable: false });
    }
    throw error;
  }
  if (contentHasImage(rawOutput)) throw new LlmError("compaction summary cannot contain image output", "UNSUPPORTED_CONTENT");
  const summary = rawOutput.filter((b) => b.type === "text");
  return { summary, rawOutput, usage: assembler.usage, hasText: summary.some((b) => b.text.trim().length > 0) };
}

// ------------------------------------------------------------------ 0.2.1 #8: a full replay cut at the token cap (12/13)
// The author's decision (12/12 18:1x: the plan for the automatic-summary fix is OK; the server machine 12/12 17:46 - a full replay stopped at the cap and
// the compaction failed): the same request once more with one added sentence on the instruction - the last answer reached the cap
// N, keep the checkpoint within about N/2 tokens - and, if that is cut at the cap too, dsh's region request (C: priced, in parts).
// maxTokens is not raised; the instruction's usual text does not change (the sentence is added only to the retry).  When an answer
// is cut, one line of counts only goes to the log (noteCompaction): no text of the conversation or of the answer.

/** The instruction message with the cap sentence added (the request is otherwise the same, so the engine reuses what it holds). */
export function shorterOptions(options, cap) {
  const messages = [...options.messages];
  const last = messages[messages.length - 1];
  const half = Math.max(256, Math.floor(cap / 2));
  const note = `Your previous answer to this request reached the output limit of ${cap} tokens and was cut off before the checkpoint was complete. `
    + `Write the checkpoint again, complete, within about ${half} tokens: terse bullets, the most important facts first, no repetition.`;
  const content = Array.isArray(last?.content) ? [...last.content] : [{ type: "text", text: String(last?.content ?? "") }];
  const i = content.findLastIndex((b) => b?.type === "text");
  if (i >= 0) content[i] = { ...content[i], text: `${content[i].text}\n\n${note}` };
  else content.push({ type: "text", text: note });
  messages[messages.length - 1] = Object.freeze({ ...last, content });
  return { ...options, messages };
}

/** Counts of an answer cut at the cap, for the log: output tokens, the reasoning's and the text's characters, how much of its tail
 *  repeats what came before (the share of its last 20 non-empty lines that appeared earlier in it), and its "## " headings. */
export function capStats(e) {
  const blocks = Array.isArray(e?.rawOutput) ? e.rawOutput : [];
  const reasoning = blocks.filter((b) => b?.type === "reasoning").map((b) => String(b.text ?? "")).join("");
  const text = blocks.filter((b) => b?.type === "text").map((b) => String(b.text ?? "")).join("");
  const body = text.trim() ? text : reasoning;
  const lines = body.split("\n").map((l) => l.trim()).filter((l) => l.length > 0);
  const tail = lines.slice(-20), before = lines.slice(0, Math.max(0, lines.length - 20));
  const seen = new Set(before);
  const rep = tail.length ? Math.round((100 * tail.filter((l, k) => seen.has(l) || tail.indexOf(l) < k).length) / tail.length) : 0;
  const u = e?.usage ?? {};
  const out = u.output ?? u.outputTokens ?? u.completionTokens;
  return `output ${Number.isFinite(out) ? out : "?"} tokens, reasoning ${reasoning.length} chars, text ${text.length} chars, `
    + `the last ${tail.length} lines repeat earlier ones ${rep}%, ${(text.match(/^## /gm) ?? []).length} headings`;
}

/** The full replay with the cap handled: {r, how, options} (options = the request that answered), or undefined to go to the region. */
async function fullCall(self, options, cap) {
  try {
    return { r: await callOnce(self, options), how: "full", options };
  } catch (e) {
    if (e?.code !== "MAX_TOKENS") throw e;
    const shorter = shorterOptions(options, cap);
    noteCompaction(self, `the full replay stopped at the output cap ${cap} (${capStats(e)}); the same request once more, asked to stay within about ${Math.max(256, Math.floor(cap / 2))} tokens`);
    try {
      return { r: await callOnce(self, shorter), how: "full, asked shorter after the cap", options: shorter };
    } catch (e2) {
      if (e2?.code !== "MAX_TOKENS") throw e2;
      noteCompaction(self, `the shorter full replay stopped at the output cap again (${capStats(e2)}); dsh's region request once`);
      return undefined;
    }
  }
}

/** "reasoning 17 chars" / "a tool call" / "nothing": what an answer without summary text held. */
export function describeOutput(r) {
  const kinds = r.rawOutput.map((b) => (b.type === "reasoning" ? `reasoning ${String(b.text ?? "").length} chars` : b.type === "tool-call" ? "a tool call" : b.type));
  return kinds.length ? kinds.join(", ") : "nothing";
}

/** One line where the launcher reads it (SYNC_COMPACTION_LOG: its strata-auto.log) and in dsh's log. */
export function noteCompaction(self, line) {
  self.ctx.logger?.info?.(`compaction-sync: ${line}`);
  const file = process.env.SYNC_COMPACTION_LOG;
  if (!file) return;
  // the same form as the launcher's own lines there ("HH:MM:SS sync (sync_ctx.py): …"), local time
  try { appendFileSync(file, `${new Date().toTimeString().slice(0, 8)} dsh (compaction-sync): ${line}\n`); } catch { /* the log is a convenience */ }
}

const baseDict = Base.Config?.dict ?? {};
export default class SyncCompactionEngine extends Base {
  static inject = Base.inject;
  static Config = z.object({ ...baseDict, replay: z.union(REPLAYS.map((r) => z.const(r))) });
  syncOptions;
  _syncTriggers = new WeakMap();
  constructor(ctx, config = {}) {
    const { base, options } = splitConfig(config);
    super(ctx, base);
    this.syncOptions = options;
    // 11/27: one line at start, so a log tells that this plugin (not dsh's own compaction) runs (the launcher's check reads it too)
    ctx.logger?.info?.(`compaction-sync: started (replay ${options.replay})`);
  }
  /** The trigger is remembered while the base class compacts, so summarize() knows a context overflow.
   *  0.3.1 (P1-7): On `pressure` compaction, hide `toolResultPruner` from Base.compactIfNeeded() so past tool
   *  results are never rewritten in-place (which invalidates the local KV prefix cache and skips LLM summarization).
   *  `context-overflow` recovery keeps the base class's pruner fallback intact. */
  async compactIfNeeded(agent, trigger, signal) {
    this._syncTriggers.set(agent, trigger);
    try {
      let result;
      if (trigger === "pressure" && this.ctx && typeof this.ctx.get === "function") {
        const origCtx = this.ctx;
        const noPrunerCtx = new Proxy(origCtx, {
          get(target, prop) {
            if (prop === "get") {
              return (key, ...rest) => (key === "toolResultPruner" ? undefined : target.get(key, ...rest));
            }
            const value = Reflect.get(target, prop, target);
            return typeof value === "function" ? value.bind(target) : value;
          },
        });
        const shadow = Object.create(this);
        Object.defineProperty(shadow, "ctx", { value: noPrunerCtx, configurable: true, writable: true });
        result = await Base.prototype.compactIfNeeded.call(shadow, agent, trigger, signal);
      } else {
        result = await super.compactIfNeeded(agent, trigger, signal);
      }
      if (result !== null || trigger !== "pressure" || signal?.aborted) return result;
      // D (11/30): dsh found nothing to do; when its meter is not on the engine's usage, price the conversation the safe way
      const p = await safePressure(this, agent, signal);
      if (!p.run) return result;
      noteCompaction(this, `the meter counts ~${p.metered} (baseline ${p.kind}, not the engine's usage); the safe count ~${p.safe} is at or over the threshold ${p.threshold}: summarized as the context-overflow recovery does`);
      this._syncTriggers.set(agent, "context-overflow");
      return await super.compactIfNeeded(agent, "context-overflow", signal);
    } finally {
      this._syncTriggers.delete(agent);
    }
  }
  async summarize(input, agent, signal) {
    return summarizeSync(this, input, agent, signal);
  }
}

export const pluginFile = fileURLToPath(import.meta.url);
