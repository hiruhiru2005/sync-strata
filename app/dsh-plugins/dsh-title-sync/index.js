// dsh-title-sync (12/30, Sync-Strata): first-prompt LLM session-title provider that safely truncates
// oversized first prompts instead of throwing when input exceeds maxInputBytes (RC3), and runs with
// Sync-Strata's extended timeoutMs (RC2) configured via run/dsh-ctx.patch.yml.
import { createRequire } from "node:module";
import { realpathSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

/** Import a host DSH package from this plugin's tree, DSH's own entry point, or SYNC_DSH_ROOT
 *  (matching dsh-pwsh-pool/index.js so node -e probes work cleanly from app/pack/plugins/). */
async function importHost(specifier) {
  try {
    return await import(specifier);
  } catch (first) {
    const bases = [];
    if (typeof process.argv[1] === "string" && process.argv[1] !== "") {
      bases.push(process.argv[1]);
      try { bases.push(realpathSync(process.argv[1])); } catch { /* ignore */ }
    }
    if (typeof process.env.SYNC_DSH_ROOT === "string" && process.env.SYNC_DSH_ROOT !== "") {
      bases.push(join(process.env.SYNC_DSH_ROOT, "package.json"));
    }
    const here = fileURLToPath(import.meta.url);
    // Support both app/dsh/plugins/dsh-title-sync/index.js and app/pack/plugins/dsh-title-sync/index.js
    bases.push(join(here, "..", "..", "..", "package.json"));
    bases.push(join(here, "..", "..", "..", "..", "dsh", "package.json"));
    for (const base of bases) {
      try {
        const resolved = createRequire(pathToFileURL(base)).resolve(specifier);
        return await import(pathToFileURL(resolved).href);
      } catch { /* next base */ }
    }
    throw first;
  }
}

const schemaModule = await importHost("@deepseek-ai/schemastery");
const z = schemaModule.default ?? schemaModule;
const titleLlm = await importHost("@deepseek-ai/dsh-session-title-llm");
const { SessionTitleLlmConfigFields, registerSessionTitleLlmProvider } = titleLlm;

export const name = "dsh-title-sync";
export const inject = ["sessionTitle", "llm", "sessions"];

export const Config = z.object({
  targetWords: SessionTitleLlmConfigFields.targetWords,
  targetCjkCharacters: SessionTitleLlmConfigFields.targetCjkCharacters,
  maxInputBytes: SessionTitleLlmConfigFields.maxInputBytes,
  maxOutputTokens: SessionTitleLlmConfigFields.maxOutputTokens,
  timeoutMs: SessionTitleLlmConfigFields.timeoutMs,
  provider: SessionTitleLlmConfigFields.provider,
  model: SessionTitleLlmConfigFields.model
});

export const TRUNCATE_TEXT_BYTES = 3072;
export const TRUNCATE_SUFFIX = "\n...(truncated)";

/** Exact wire framing used by @deepseek-ai/dsh-session-title-llm's frameMessages(). */
function frameMessagesForSize(messages) {
  return `Generate the session title from this JSON array of human messages:\n${JSON.stringify(messages)}`;
}

/**
 * Truncate text on Unicode code-point boundaries (never splitting surrogate pairs or multi-byte UTF-8)
 * so both its raw UTF-8 byte length and its JSON-encoded UTF-8 byte length stay within their budgets.
 */
export function truncateTextUtf8Safe(text, rawByteBudget, jsonByteBudget) {
  if (rawByteBudget <= 0 || jsonByteBudget <= 0 || !text) return "";
  let usedRaw = 0;
  let usedJson = 0;
  let out = "";
  for (const ch of text) {
    // Strip unpaired UTF-16 surrogates (defensive against malformed input).
    if (ch.length === 1) {
      const cu = ch.charCodeAt(0);
      if (cu >= 0xD800 && cu <= 0xDFFF) continue;
    }
    const rawBytes = Buffer.byteLength(ch, "utf8");
    const jsonBytes = Buffer.byteLength(JSON.stringify(ch), "utf8") - 2;
    if (usedRaw + rawBytes > rawByteBudget || usedJson + jsonBytes > jsonByteBudget) break;
    out += ch;
    usedRaw += rawBytes;
    usedJson += jsonBytes;
  }
  return out;
}

/**
 * Return `first` unchanged if its JSON-framed form fits within `maxInputBytes`, otherwise return a
 * shallow copy whose `text` is truncated on valid code-point boundaries to <= `textByteCap` UTF-8 bytes
 * (including TRUNCATE_SUFFIX) AND whose full framed JSON fits within `maxInputBytes`.
 */
export function truncateFirstPrompt(first, maxInputBytes, textByteCap = TRUNCATE_TEXT_BYTES) {
  if (!first || typeof first.text !== "string") return first;
  const limit = Number.isInteger(maxInputBytes) && maxInputBytes > 0 ? maxInputBytes : 4096;
  if (Buffer.byteLength(frameMessagesForSize([first]), "utf8") <= limit) return first;

  const cap = Math.min(textByteCap, limit);
  const suffix = TRUNCATE_SUFFIX;
  const suffixRawBytes = Buffer.byteLength(suffix, "utf8");
  const baseWithSuffix = Buffer.byteLength(frameMessagesForSize([{ ...first, text: suffix }]), "utf8");

  let truncated;
  if (baseWithSuffix <= limit && cap > suffixRawBytes) {
    const rawBudget = cap - suffixRawBytes;
    const jsonBudget = limit - baseWithSuffix;
    truncated = truncateTextUtf8Safe(first.text, rawBudget, jsonBudget) + suffix;
  } else {
    const baseEmpty = Buffer.byteLength(frameMessagesForSize([{ ...first, text: "" }]), "utf8");
    const jsonBudget = Math.max(0, limit - baseEmpty);
    truncated = truncateTextUtf8Safe(first.text, cap, jsonBudget);
  }
  return { ...first, text: truncated };
}

export function apply(ctx, config) {
  const maxInputBytes = Number(config?.maxInputBytes) || 4096;
  registerSessionTitleLlmProvider(ctx, config, name, "first-prompt", (messages) => {
    const first = messages[0];
    if (first === void 0) throw new Error("first-prompt title provider requires one human message");
    return [truncateFirstPrompt(first, maxInputBytes)];
  });
}
