#!/usr/bin/env node
/**
 * Tests for direct HTTP fallback search when RustXNG is unavailable (GH #33 / v0.3.1 P2-6),
 * and independence of `web_fetch` (`lib/fetch-provider.js`) when RustXNG is down.
 *
 *   node tests/fallback.test.mjs
 *
 * Fully offline: spins up a local mock HTTP server serving DuckDuckGo HTML/Lite markup
 * and an unreachable local port (guaranteed ECONNREFUSED) for the dead RustXNG instance.
 */
import assert from 'node:assert/strict';
import http from 'node:http';
import net from 'node:net';
import { createRustxngClient, WEB_ABORTED, WEB_PROVIDER_ERROR } from '../lib/rustxng-client.js';
import { createRustxngSearchProvider } from '../lib/web-provider.js';
import { createCharsetFetchProvider } from '../lib/fetch-provider.js';
import { buildRustxngTools } from '../lib/tools.js';
import { FALLBACK_NOTE, parseDuckDuckGoHtml, unwrapDuckDuckGoUrl } from '../lib/fallback-search.js';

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

/** Reserve an ephemeral port and immediately close it so connections reliably fail with ECONNREFUSED. */
async function getDeadPort() {
  const srv = net.createServer();
  await new Promise((resolve) => srv.listen(0, '127.0.0.1', resolve));
  const { port } = srv.address();
  await new Promise((resolve) => srv.close(resolve));
  return port;
}

const MOCK_DDG_HTML = `<!doctype html>
<html><body>
  <div class="results">
    <div class="result results_links">
      <a class="result__a" href="https://duckduckgo.com/y.js?ad_domain=ads.example">Sponsored Ad</a>
      <a class="result__snippet">Should be skipped</a>
    </div>
    <div class="result results_links">
      <h2 class="result__title">
        <a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fstrata%3Fv%3D3%26lang%3Dja&amp;rut=abc">
          Sync-Strata &amp; <b>FITQ</b> v2.0
        </a>
      </h2>
      <a class="result__snippet" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fstrata">
        Local MoE inference &amp; Vulkan&#39;s &quot;zero-dep&quot; fallback.
      </a>
    </div>
    <div class="result results_links">
      <h2 class="result__title">
        <a class="result__a" href="/l/?uddg=https%3A%2F%2Fdocs.example.net%2Fguide">
          Second Result Guide
        </a>
      </h2>
      <div class="result__snippet">Clean snippet for result two.</div>
    </div>
    <div class="result results_links">
      <h2 class="result__title">
        <a class="result__a" href="https://direct.example.com/page">Third Direct Link</a>
      </h2>
      <span class="result__snippet">Third result snippet.</span>
    </div>
  </div>
</body></html>`;

const MOCK_DDG_LITE = `<!doctype html>
<html><body>
  <table>
    <tr><td><a rel="nofollow" href="https://lite.example.org/doc" class="result-link">Lite Doc &amp; Guide</a></td></tr>
    <tr><td class="result-snippet">DuckDuckGo Lite snippet text.</td></tr>
  </table>
</body></html>`;

let fallbackHits = 0;
let lastFallbackQuery = '';
let lastUserAgent = '';

const mockServer = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1');
  if (url.pathname === '/html/') {
    fallbackHits += 1;
    lastFallbackQuery = url.searchParams.get('q') ?? '';
    lastUserAgent = String(req.headers['user-agent'] ?? '');
    res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' });
    res.end(MOCK_DDG_HTML);
    return;
  }
  if (url.pathname === '/lite/') {
    fallbackHits += 1;
    lastFallbackQuery = url.searchParams.get('q') ?? '';
    res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' });
    res.end(MOCK_DDG_LITE);
    return;
  }
  if (url.pathname === '/empty/') {
    fallbackHits += 1;
    res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' });
    res.end('<html><body><div class="results"></div></body></html>');
    return;
  }
  if (url.pathname === '/fail/') {
    fallbackHits += 1;
    res.writeHead(503, { 'content-type': 'text/plain; charset=utf-8' });
    res.end('service unavailable');
    return;
  }
  if (url.pathname === '/page') {
    res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' });
    res.end('<html><head><title>Offline Page</title></head><body><h1>Hello Fetch</h1><p>Works without RustXNG.</p></body></html>');
    return;
  }
  res.writeHead(404);
  res.end('not found');
});

await new Promise((resolve) => mockServer.listen(0, '127.0.0.1', resolve));
const mockPort = mockServer.address().port;
const deadPort = await getDeadPort();

const origFallbackUrl = process.env.RUSTXNG_FALLBACK_SEARCH_URL;
const origDisableFallback = process.env.RUSTXNG_DISABLE_FALLBACK;

try {
  // --- Unit parser checks --------------------------------------------------
  await check('unwrapDuckDuckGoUrl unwraps /l/?uddg= redirects and skips ads', () => {
    assert.equal(
      unwrapDuckDuckGoUrl('//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fa%3Fb%3D1'),
      'https://example.org/a?b=1',
    );
    assert.equal(unwrapDuckDuckGoUrl('https://duckduckgo.com/y.js?ad=1'), undefined);
    assert.equal(unwrapDuckDuckGoUrl('javascript:alert(1)'), undefined);
  });

  await check('parseDuckDuckGoHtml parses DDG HTML and Lite formats cleanly', () => {
    const htmlParsed = parseDuckDuckGoHtml(MOCK_DDG_HTML, { maxResults: 2 });
    assert.equal(htmlParsed.total, 3);
    assert.equal(htmlParsed.sources.length, 2);
    assert.equal(htmlParsed.sources[0].url, 'https://example.org/strata?v=3&lang=ja');
    assert.equal(htmlParsed.sources[0].title, 'Sync-Strata & FITQ v2.0');
    assert.equal(htmlParsed.sources[0].snippet, 'Local MoE inference & Vulkan\'s "zero-dep" fallback.');
    assert.equal(htmlParsed.sources[1].url, 'https://docs.example.net/guide');

    const liteParsed = parseDuckDuckGoHtml(MOCK_DDG_LITE, { maxResults: 5 });
    assert.equal(liteParsed.sources.length, 1);
    assert.equal(liteParsed.sources[0].url, 'https://lite.example.org/doc');
    assert.equal(liteParsed.sources[0].title, 'Lite Doc & Guide');
    assert.equal(liteParsed.sources[0].snippet, 'DuckDuckGo Lite snippet text.');
  });

  // --- web_search provider fallback when RustXNG is dead / start fails -----
  const deadConfig = () => ({
    enabled: true,
    baseUrl: `http://127.0.0.1:${deadPort}`,
    timeoutMs: 1500,
    defaultLimit: 12,
    webSearch: { enabled: true, autoSelect: true },
  });

  process.env.RUSTXNG_FALLBACK_SEARCH_URL = `http://127.0.0.1:${mockPort}/html/`;
  delete process.env.RUSTXNG_DISABLE_FALLBACK;

  await check('web_search falls back cleanly when RustXNG is unreachable and auto-start fails', async () => {
    fallbackHits = 0;
    const client = createRustxngClient({ getConfig: deadConfig });
    const provider = createRustxngSearchProvider({
      isEnabled: () => true,
      client,
      ensureStarted: async () => {
        throw new Error('binary download failed (simulated GH #33)');
      },
      canStart: () => false,
    });

    const result = await provider.search({ query: 'sync strata vulkan', maxResults: 2 });
    assert.equal(fallbackHits, 1);
    assert.equal(lastFallbackQuery, 'sync strata vulkan');
    assert.match(lastUserAgent, /Mozilla\/5\.0/);
    assert.equal(result.sources.length, 2);
    assert.equal(result.truncated, true);
    assert.equal(result.sources[0].url, 'https://example.org/strata?v=3&lang=ja');
    assert.equal(result.sources[0].title, 'Sync-Strata & FITQ v2.0');
    assert.equal(result.sources[1].url, 'https://docs.example.net/guide');
    assert.equal(result.content, FALLBACK_NOTE);
    assert.equal(result.note, FALLBACK_NOTE);
    // Provider remains available after unreachable probe while fallback is enabled
    assert.equal(provider.available(), true);
  });

  await check('RUSTXNG_DISABLE_FALLBACK=1 disables fallback and surfaces RustxngError', async () => {
    fallbackHits = 0;
    process.env.RUSTXNG_DISABLE_FALLBACK = '1';
    try {
      const client = createRustxngClient({ getConfig: deadConfig });
      const provider = createRustxngSearchProvider({
        isEnabled: () => true,
        client,
        canStart: () => false,
      });
      await assert.rejects(
        () => provider.search({ query: 'no fallback test' }),
        (err) => err?.code === WEB_PROVIDER_ERROR && /could not be reached|timed out/i.test(err.message),
      );
      assert.equal(fallbackHits, 0, 'fallback server must not be contacted when disabled');
      assert.equal(provider.available(), false, 'unavailable after failed probe when canStart=false and fallback disabled');
    } finally {
      delete process.env.RUSTXNG_DISABLE_FALLBACK;
    }
  });

  await check('aborted signal throws WEB_ABORTED without invoking fallback', async () => {
    fallbackHits = 0;
    const client = createRustxngClient({ getConfig: deadConfig });
    const provider = createRustxngSearchProvider({ isEnabled: () => true, client });
    const ac = new AbortController();
    ac.abort(new Error('user cancel'));
    await assert.rejects(
      () => provider.search({ query: 'canceled' }, ac.signal),
      (err) => err?.code === WEB_ABORTED,
    );
    assert.equal(fallbackHits, 0);
  });

  await check('rustxng_search tool falls back cleanly via Lite endpoint when RustXNG is down', async () => {
    fallbackHits = 0;
    process.env.RUSTXNG_FALLBACK_SEARCH_URL = `http://127.0.0.1:${mockPort}/lite/`;
    const client = createRustxngClient({ getConfig: deadConfig });
    const tools = buildRustxngTools({
      defineTool: (d) => d,
      client,
      getConfig: deadConfig,
      ensureStarted: async () => {
        throw new Error('spawn ENOENT');
      },
    });
    const searchTool = tools.find((t) => t.name === 'rustxng_search');
    const text = await searchTool.execute({ query: 'lite query', limit: 5 }, { signal: undefined });
    assert.equal(fallbackHits, 1);
    assert.match(String(text), new RegExp(FALLBACK_NOTE.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
    assert.match(String(text), /https:\/\/lite\.example\.org\/doc/);
    assert.match(String(text), /Lite Doc & Guide/);
  });

  await check('surfaces processManager lastError in fallback log, disabled-fallback error, empty-fallback error, and failed-fallback error (GH #33)', async () => {
    const dlErr = 'could not download the binary: GitLab returned HTTP 404 for rustxng-v0.40.1.exe';
    const logged = [];
    const client = createRustxngClient({ getConfig: deadConfig });

    // (a) Fallback enabled & succeeds -> lastError is included in fallback debug log
    process.env.RUSTXNG_FALLBACK_SEARCH_URL = `http://127.0.0.1:${mockPort}/html/`;
    delete process.env.RUSTXNG_DISABLE_FALLBACK;
    const providerLog = createRustxngSearchProvider({
      isEnabled: () => true,
      client,
      getLastError: () => dlErr,
      log: (msg) => logged.push(msg),
    });
    const okRes = await providerLog.search({ query: 'gh33 log check', maxResults: 1 });
    assert.equal(okRes.sources.length, 1);
    assert.ok(logged.some((line) => line.includes(dlErr)), `expected lastError in fallback log, got: ${JSON.stringify(logged)}`);

    // (b) Fallback disabled -> surfaced error message includes lastError
    process.env.RUSTXNG_DISABLE_FALLBACK = '1';
    try {
      await assert.rejects(
        () => providerLog.search({ query: 'gh33 disabled check' }),
        (err) => err?.code === WEB_PROVIDER_ERROR && err.message.includes(dlErr),
      );
      // Also verify rustxng_search tool surfaces lastError when fallback is disabled
      const tools = buildRustxngTools({
        defineTool: (d) => d,
        client,
        getConfig: deadConfig,
        getLastError: () => dlErr,
      });
      const searchTool = tools.find((t) => t.name === 'rustxng_search');
      await assert.rejects(
        () => searchTool.execute({ query: 'gh33 tool disabled check' }, { signal: undefined }),
        (err) => err?.code === WEB_PROVIDER_ERROR && err.message.includes(dlErr),
      );
    } finally {
      delete process.env.RUSTXNG_DISABLE_FALLBACK;
    }

    // (c) Fallback returns empty results -> surfaced error message includes BOTH lastError and empty-fallback note
    process.env.RUSTXNG_FALLBACK_SEARCH_URL = `http://127.0.0.1:${mockPort}/empty/`;
    await assert.rejects(
      () => providerLog.search({ query: 'gh33 empty fallback' }),
      (err) =>
        err?.code === WEB_PROVIDER_ERROR &&
        err.message.includes(dlErr) &&
        /Direct fallback search also returned no results/i.test(err.message),
    );

    // (d) Fallback fails with HTTP 503 -> surfaced error message includes BOTH lastError and HTTP 503 failure
    process.env.RUSTXNG_FALLBACK_SEARCH_URL = `http://127.0.0.1:${mockPort}/fail/`;
    await assert.rejects(
      () => providerLog.search({ query: 'gh33 failed fallback' }),
      (err) =>
        err?.code === WEB_PROVIDER_ERROR &&
        err.message.includes(dlErr) &&
        /Direct fallback search failed:.*HTTP 503/i.test(err.message),
    );
  });

  await check('web_fetch (fetch-provider.js) succeeds independently when RustXNG is down', async () => {
    const fetchProvider = createCharsetFetchProvider({ isEnabled: () => true });
    assert.equal(fetchProvider.available(), true);
    const fetched = await fetchProvider.fetch({ url: `http://127.0.0.1:${mockPort}/page` });
    assert.equal(fetched.url, `http://127.0.0.1:${mockPort}/page`);
    assert.equal(fetched.statusCode, 200);
    assert.equal(fetched.body.kind, 'html');
    assert.match(fetched.body.content, /Offline Page/);
    assert.match(fetched.body.content, /Works without RustXNG/);
  });
} finally {
  if (origFallbackUrl === undefined) delete process.env.RUSTXNG_FALLBACK_SEARCH_URL;
  else process.env.RUSTXNG_FALLBACK_SEARCH_URL = origFallbackUrl;
  if (origDisableFallback === undefined) delete process.env.RUSTXNG_DISABLE_FALLBACK;
  else process.env.RUSTXNG_DISABLE_FALLBACK = origDisableFallback;
  await new Promise((resolve) => mockServer.close(resolve));
}

if (failures > 0) {
  console.log(`\n${failures} check(s) failed`);
  process.exitCode = 1;
} else {
  console.log('\nall checks passed');
}
