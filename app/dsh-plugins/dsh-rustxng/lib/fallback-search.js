/**
 * Direct lightweight HTTP search fallback when RustXNG is unavailable (GH #33 / v0.3.1 P2-6).
 *
 * Uses Node's built-in `fetch` (zero external npm packages) against DuckDuckGo HTML/Lite
 * (`https://html.duckduckgo.com/html/?q=...`) with a clean browser User-Agent and a 10 s
 * timeout. Controlled by two environment variables:
 *   - `RUSTXNG_DISABLE_FALLBACK=1`: disable fallback completely and surface the RustXNG error.
 *   - `RUSTXNG_FALLBACK_SEARCH_URL`: override endpoint URL for offline testing / custom mirrors
 *     (supports `{query}` placeholder or appends `?q=<query>`).
 */
import { RustxngError, WEB_ABORTED, WEB_PROVIDER_ERROR } from './rustxng-client.js';

export const FALLBACK_NOTE = 'RustXNG unavailable; used direct fallback search';
export const DEFAULT_FALLBACK_SEARCH_URL = 'https://html.duckduckgo.com/html/';
export const DEFAULT_FALLBACK_TIMEOUT_MS = 10000;

const FALLBACK_USER_AGENT =
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 ' +
  '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';

/** True when `RUSTXNG_DISABLE_FALLBACK` explicitly opts out of direct HTTP fallback. */
export function isFallbackDisabled(env = process.env) {
  const raw = String(env?.RUSTXNG_DISABLE_FALLBACK ?? '').trim().toLowerCase();
  return raw === '1' || raw === 'true' || raw === 'yes';
}

/** Build the target fallback search URL for `query`. */
export function buildFallbackSearchUrl(query, env = process.env) {
  const q = String(query ?? '').trim();
  const override = String(env?.RUSTXNG_FALLBACK_SEARCH_URL ?? '').trim();
  if (override !== '') {
    if (override.includes('{query}')) {
      return override.replaceAll('{query}', encodeURIComponent(q));
    }
    const url = new URL(override);
    url.searchParams.set('q', q);
    return url.toString();
  }
  const url = new URL(DEFAULT_FALLBACK_SEARCH_URL);
  url.searchParams.set('q', q);
  return url.toString();
}

const NAMED_ENTITIES = {
  amp: '&',
  lt: '<',
  gt: '>',
  quot: '"',
  apos: "'",
  nbsp: ' ',
  ndash: '–',
  mdash: '—',
  hellip: '…',
};

/** Decode common named and numeric HTML entities cleanly. */
export function decodeHtmlEntities(input) {
  if (typeof input !== 'string' || input === '') return '';
  return input.replace(/&(#x[0-9a-fA-F]+|#\d+|[a-zA-Z]+);/g, (full, body) => {
    if (body.startsWith('#x') || body.startsWith('#X')) {
      const code = Number.parseInt(body.slice(2), 16);
      return Number.isFinite(code) && code > 0 ? String.fromCodePoint(code) : full;
    }
    if (body.startsWith('#')) {
      const code = Number.parseInt(body.slice(1), 10);
      return Number.isFinite(code) && code > 0 ? String.fromCodePoint(code) : full;
    }
    return NAMED_ENTITIES[body.toLowerCase()] ?? full;
  });
}

/** Strip tags, decode entities, and normalize whitespace. */
function stripHtml(fragment) {
  if (typeof fragment !== 'string' || fragment === '') return '';
  const withoutBlocks = fragment
    .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, ' ')
    .replace(/<style\b[^>]*>[\s\S]*?<\/style>/gi, ' ');
  const plain = decodeHtmlEntities(withoutBlocks.replace(/<[^>]+>/g, ' '));
  return plain.replace(/\s+/g, ' ').trim();
}

/**
 * Resolve DuckDuckGo redirect URLs (`/l/?uddg=...` or `//duckduckgo.com/l/?uddg=...`)
 * into clean `http(s)://` target URLs, rejecting non-HTTP or DDG ad links.
 */
export function unwrapDuckDuckGoUrl(rawHref) {
  if (typeof rawHref !== 'string') return undefined;
  let href = decodeHtmlEntities(rawHref).trim();
  if (href === '') return undefined;
  if (href.startsWith('//')) href = `https:${href}`;
  else if (href.startsWith('/')) href = `https://duckduckgo.com${href}`;
  let parsed;
  try {
    parsed = new URL(href);
  } catch {
    return undefined;
  }
  if (parsed.hostname.endsWith('duckduckgo.com') && parsed.pathname.startsWith('/y.js')) {
    return undefined;
  }
  if (parsed.hostname.endsWith('duckduckgo.com') && (parsed.pathname.startsWith('/l/') || parsed.searchParams.has('uddg'))) {
    const target = parsed.searchParams.get('uddg');
    if (!target) return undefined;
    try {
      const unwrapped = new URL(target);
      return /^https?:$/i.test(unwrapped.protocol) ? unwrapped.toString() : undefined;
    } catch {
      return undefined;
    }
  }
  return /^https?:$/i.test(parsed.protocol) ? parsed.toString() : undefined;
}

/** Extract an attribute value (`href`, `class`, ...) from an opening HTML tag string. */
function readAttr(tagAttrs, attrName) {
  const re = new RegExp(`(?:^|\\s)${attrName}\\s*=\\s*(?:"([^"]*)"|'([^']*)'|([^\\s>]+))`, 'i');
  const match = re.exec(tagAttrs);
  return match ? (match[1] ?? match[2] ?? match[3] ?? '') : undefined;
}

/**
 * Parse DuckDuckGo HTML (`/html/`) or Lite (`/lite/`) search response into structured sources.
 *
 * @param {string} html Raw HTML response body.
 * @param {{maxResults?: number}} [options]
 * @returns {{sources: Array<{title: string, url: string, snippet?: string}>, total: number}}
 */
export function parseDuckDuckGoHtml(html, { maxResults = 12 } = {}) {
  const body = String(html ?? '');
  const limit = Math.max(1, Math.min(50, Number(maxResults) || 12));
  const sources = [];
  const seen = new Set();

  const extractByAnchorClass = (anchorClassPattern, snippetPattern) => {
    const anchors = [];
    const anchorRe = /<a\b([^>]*)>([\s\S]*?)<\/a>/gi;
    let m;
    while ((m = anchorRe.exec(body)) !== null) {
      const cls = readAttr(m[1], 'class') ?? '';
      if (!anchorClassPattern.test(cls)) continue;
      anchors.push({
        index: m.index,
        end: anchorRe.lastIndex,
        attrs: m[1],
        inner: m[2],
      });
    }
    for (let i = 0; i < anchors.length; i += 1) {
      const cur = anchors[i];
      const nextIndex = i + 1 < anchors.length ? anchors[i + 1].index : body.length;
      const url = unwrapDuckDuckGoUrl(readAttr(cur.attrs, 'href'));
      if (!url || seen.has(url)) continue;
      const title = stripHtml(cur.inner);
      if (!title) continue;
      seen.add(url);

      const slice = body.slice(cur.end, nextIndex);
      const sm = snippetPattern.exec(slice);
      const snippet = sm ? stripHtml(sm[1]) : '';
      const entry = { title, url };
      if (snippet) entry.snippet = snippet;
      sources.push(entry);
    }
  };

  // Strategy 1: DuckDuckGo HTML (`https://html.duckduckgo.com/html/`)
  extractByAnchorClass(
    /\bresult__a\b/i,
    /<(?:a|div|span|p)\b[^>]*\bclass\s*=\s*(?:"[^"]*\bresult__snippet\b[^"]*"|'[^']*\bresult__snippet\b[^']*')[^>]*>([\s\S]*?)<\/(?:a|div|span|p)>/i,
  );

  // Strategy 2: DuckDuckGo Lite (`https://lite.duckduckgo.com/lite/`)
  if (sources.length === 0) {
    extractByAnchorClass(
      /\bresult-link\b/i,
      /<td\b[^>]*\bclass\s*=\s*(?:"[^"]*\bresult-snippet\b[^"]*"|'[^']*\bresult-snippet\b[^']*')[^>]*>([\s\S]*?)<\/td>/i,
    );
  }

  const total = sources.length;
  return { sources: sources.slice(0, limit), total };
}

function combineTimeout(signal, ms) {
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort(new Error(`fallback search timed out after ${ms} ms`));
  }, ms);
  const onAbort = () => controller.abort(signal?.reason);
  if (signal !== undefined) {
    if (signal.aborted) onAbort();
    else signal.addEventListener('abort', onAbort, { once: true });
  }
  return {
    signal: controller.signal,
    cancel: () => {
      clearTimeout(timer);
      signal?.removeEventListener?.('abort', onAbort);
    },
    timedOut: () => timedOut,
  };
}

/**
 * Execute direct HTTP fallback search and return a RustXNG-compatible outcome object.
 *
 * @param {{query: string, limit?: number, maxResults?: number}} request
 * @param {{signal?: AbortSignal, timeoutMs?: number, env?: object, log?: (msg: string) => void}} [options]
 */
export async function directFallbackSearch(
  request,
  { signal, timeoutMs = DEFAULT_FALLBACK_TIMEOUT_MS, env = process.env, log } = {},
) {
  const query = String(request?.query ?? '').trim();
  if (query === '') {
    throw new RustxngError('Fallback search was asked to search without a query.', WEB_PROVIDER_ERROR);
  }
  if (signal?.aborted === true) {
    throw new RustxngError('Web search was canceled', WEB_ABORTED, { cause: signal.reason });
  }

  const limit = Math.max(1, Math.min(50, Number(request?.limit ?? request?.maxResults ?? 12) || 12));
  const url = buildFallbackSearchUrl(query, env);
  const started = Date.now();
  const guard = combineTimeout(signal, timeoutMs);

  let response;
  let html;
  try {
    response = await fetch(url, {
      signal: guard.signal,
      redirect: 'follow',
      headers: {
        'user-agent': FALLBACK_USER_AGENT,
        accept: 'text/html,application/xhtml+xml;q=0.9,*/*;q=0.8',
        'accept-language': 'ja,en-US;q=0.9,en;q=0.8',
      },
    });
    if (!response.ok) {
      throw new RustxngError(`Direct fallback search answered HTTP ${response.status}`, WEB_PROVIDER_ERROR);
    }
    html = await response.text();
  } catch (error) {
    if (signal?.aborted === true) {
      throw new RustxngError('Web search was canceled', WEB_ABORTED, { cause: error });
    }
    if (error instanceof RustxngError) throw error;
    const msg = guard.timedOut()
      ? `Direct fallback search timed out after ${timeoutMs} ms`
      : `Direct fallback search failed: ${error instanceof Error ? error.message : String(error)}`;
    throw new RustxngError(msg, WEB_PROVIDER_ERROR, { cause: error });
  } finally {
    guard.cancel();
  }

  const { sources, total } = parseDuckDuckGoHtml(html, { maxResults: limit });
  const elapsedMs = Date.now() - started;
  const truncated = total > sources.length;
  log?.(`[rustxng] fallback web_search → ${sources.length}/${total} sources in ${elapsedMs} ms`);

  return {
    sources,
    truncated,
    content: FALLBACK_NOTE,
    note: FALLBACK_NOTE,
    fallback: true,
    elapsedMs,
    url,
    meta: {
      query,
      results: total,
      engines: ['duckduckgo-fallback'],
      unresponsiveEngines: [],
      suggestions: [],
      corrections: [],
      truncated,
      elapsedMs,
      fallback: true,
      note: FALLBACK_NOTE,
      url,
    },
  };
}
