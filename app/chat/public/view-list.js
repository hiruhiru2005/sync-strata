// The session list (home screen), the archive list and the new-session screen, laid out after the Claude Code
// phone app: one card per session with its state, workspace and age, a preview box when it waits for an answer,
// pinned sessions on top, a search bar, and a round "+" button that opens a new session. Tapping the Strata pill
// opens the sheet that starts and stops Strata (strata.js).
"use strict";

// 10/31 元のアプリと同じ日付の扱い: 「今日・昨日・それ以前」で束ね，行の右には時刻（今日・昨日）か
// 日付（それ以前．年が違えば年も）だけを出す．境目は端末の時計の 0 時．時刻は dsh の updatedAt（ミリ秒，一覧の並びと同じ値）．
// 一覧を描くたびにその時の時計で決めるので，0 時をまたいでも次に描き直したとき束が変わる．
const startOfDay = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
function dayGroup(ms, now = new Date()) {
  const day = startOfDay(new Date(ms));
  const today = startOfDay(now);
  if (day === today) return "today";
  if (day === today - 86400000) return "yesterday";
  return "earlier";
}
function dayLabel(k) {
  return k === "today" ? tr("Today") : k === "yesterday" ? tr("Yesterday") : tr("Earlier");
}
function fmtRowTime(ms, now = new Date(), opts = null) {
  const g = dayGroup(ms, now);
  // 0.3.1 P2 UI: project-grouped lists have no "Yesterday" section header, so show dates for yesterday+ too
  if (opts && opts.projectMode) {
    if (g === "today") return I18n.time(ms);
    return I18n.day(ms, new Date(ms).getFullYear() !== now.getFullYear());
  }
  if (g !== "earlier") return I18n.time(ms);
  return I18n.day(ms, new Date(ms).getFullYear() !== now.getFullYear());
}
// 元の並び（新しい順）を保ったまま束ねる．空の束は出さない．timeOf: 要素 → ミリ秒
function groupByDay(list, timeOf, now = new Date()) {
  const order = ["today", "yesterday", "earlier"];
  const buckets = new Map(order.map((k) => [k, []]));
  for (const it of list) buckets.get(dayGroup(timeOf(it), now)).push(it);
  return order.filter((k) => buckets.get(k).length).map((k) => ({ label: dayLabel(k), items: buckets.get(k) }));
}

// 0.3.1 P2-2: Codex-style pure grouping helper — groups sessions under registered Workspace (Project) folders
// plus an optional unassigned group for sessions not belonging to any registered workspace.
function groupSessionsByProject(sessions, workspaces, opts = {}) {
  const pinnedSet = opts.pinnedSet instanceof Set ? opts.pinnedSet : new Set();
  const wsList = Array.isArray(workspaces) ? workspaces : [];
  const sessList = Array.isArray(sessions) ? sessions : [];
  const byWs = new Map();
  const wsBySession = new Map();
  for (const w of wsList) {
    byWs.set(w.workspaceId, []);
    for (const sid of (w.sessionIds || [])) wsBySession.set(sid, w.workspaceId);
  }
  const unassigned = [];
  for (const s of sessList) {
    const wid = wsBySession.get(s.sessionId) || s.workspaceId || null;
    if (wid && byWs.has(wid)) byWs.get(wid).push(s);
    else unassigned.push(s);
  }
  const sortThreads = (arr) => arr.slice().sort((a, b) => {
    const pa = pinnedSet.has(a.sessionId) ? 1 : 0;
    const pb = pinnedSet.has(b.sessionId) ? 1 : 0;
    if (pa !== pb) return pb - pa;
    return (b.updatedAt || 0) - (a.updatedAt || 0);
  });
  const projects = wsList.map((w) => {
    const threads = sortThreads(byWs.get(w.workspaceId) || []);
    const latest = threads.length ? (threads[0].updatedAt || 0) : 0;
    return { workspace: w, workspaceId: w.workspaceId, threads, latest };
  });
  // Projects with recent threads first; empty projects keep registration order below them
  projects.sort((a, b) => {
    if ((a.threads.length > 0) !== (b.threads.length > 0)) return a.threads.length > 0 ? -1 : 1;
    if (a.latest !== b.latest) return b.latest - a.latest;
    return 0;
  });
  return { projects, unassigned: sortThreads(unassigned) };
}

function pendingPreview(id) {
  const items = Store.pendingFor(id);
  if (!items.length) return null;
  const p = items[0];
  if (p.event === "approval/request") return tr("Approval needed: {0}", [p.request.toolName || tr("tool")]);
  const qs = (p.request && p.request.questions) || [];
  return trp("Answer {0} question: {1}", "Answer {0} questions: {1}", qs.length, [qs.length, qs.map((q) => q.header || q.question).join(tr(" / "))]);
}

// 11/14: on the wide layouts the list stays beside the session: the card of the open session is marked
const isCurrent = (id) => !!(window.dshRoute && dshRoute.wide() && (dshRoute.session() || {}).id === id);

// 0.2.0（11/27）: a row's live state from the relay (null: Strata does not work for it now, or an older relay without the fields)
// 12/02: the same stage as the chat screen and the pill (StageLive: the open chat's stream decides once it has begun)
function rowStage(id) {
  const st = Store.S.strata;
  if (!st || !st.online) return null;
  const sg = StageLive.stageOf(id);
  if (sg) return sg === "reading" ? tr("Reading") : sg === "thinking" ? tr("Thinking") : tr("Writing");
  if (Array.isArray(st.waiting) && st.waiting.includes(id)) return tr("Waiting its turn");
  return null;
}

// One card. o: {go, onMore(id), snippet}. The "…" button and a long press both open the session's menu.
function sessionCard(s, o) {
  const id = s.sessionId;
  const w = Store.workspaceOf(id);
  const preview = pendingPreview(id);
  const running = s.running;
  const archived = Store.isArchived(id);
  const pinned = Store.isPinned(id);
  // 0.2.0（11/27）: the row's state from the same place as the pill (the relay's chat / waiting / stage): the chat Strata works for says
  // 読み込み中・考え中・書き込み中, one queued for Strata says 順番待ち; otherwise dsh's own state as before
  const live = rowStage(id);
  const stateText = archived ? tr("Archived") : live || (running ? tr("Running") : preview ? tr("Needs reply") : tr("Idle"));
  const stateCls = running ? "state run" : preview ? "state wait" : "state";
  const kids = Store.runningUnder(id); // 11/2: its subagents that run now
  const more = h("button", { class: "icon-btn small card-more", type: "button", "aria-label": tr("Actions"), html: ICONS.more });
  const cur = isCurrent(id);
  const spinEl = running ? h("span", { class: "spinner" }) : null;
  if (spinEl && typeof Fx !== "undefined" && Fx.phase) Fx.phase(spinEl, 900);
  const iconBox = h("div", { class: `card-icon${running ? " running" : ""}${pinned ? " pinned" : ""}` }, spinEl || icon(pinned ? "pin" : "code"));
  const titleEl = h("div", { class: "card-title" }, Store.title(id));
  const stateLabel = h("span", {}, stateText);
  const stateEl = h("span", { class: stateCls }, icon("laptop", "small"), stateLabel);
  const kidsEl = kids ? h("span", { class: "sub-run sep" }, tr("• {0} sub running", [kids])) : null;
  const wsEl = w && !o.hideWorkspace ? h("span", { class: "muted sep ellipsis" }, `• ${Store.workspaceName(w)}`) : null;
  const timeEl = h("span", { class: "card-time" }, fmtRowTime(s.updatedAt, undefined, { projectMode: !!o.indented }));
  const el = h("div", { class: `card${o.indented ? " project-thread" : ""}${preview ? " waiting" : ""}${archived ? " archived" : ""}${cur ? " current" : ""}`, role: "button", tabindex: "0", "data-id": id, "aria-current": cur ? "page" : null },
    h("div", { class: "card-main" },
      iconBox,
      h("div", { class: "card-text" },
        titleEl,
        h("div", { class: "card-sub" }, stateEl, kidsEl, wsEl)),
      timeEl,
      more),
    o.snippet ? h("div", { class: "card-snippet muted" }, o.snippet) : null,
    preview ? h("div", { class: "card-preview" }, preview) : null);
  el._refs = { iconBox, titleEl, stateEl, stateLabel, kidsEl, wsEl, timeEl, running, pinned, archived, stateCls, cur, indented: !!o.indented };
  el.addEventListener("click", () => o.go(`#/s/${encodeURIComponent(id)}`));
  el.addEventListener("keydown", (e) => { if (e.key === "Enter") o.go(`#/s/${encodeURIComponent(id)}`); });
  more.addEventListener("click", (e) => { e.stopPropagation(); o.onMore(id); });
  onLongPress(el, () => o.onMore(id));
  return el;
}

// Draws a list of items into `body` and animates the change: cards that moved slide to their new place, new cards
// rise in, and (with ghost) a card that left slides away. Redraws nothing when the visible content is unchanged,
// so a finger resting on a card is not interrupted by background updates.
// 0.3.0 Patch Set 28 (P1-5): when list membership/order/structure is unchanged (common during streaming on wide iPad),
// patch only changed card fields in-place to avoid full body.replaceChildren + 2x getBoundingClientRect + spinner teardown.
// Items: {kind:"label", text} | {kind:"empty", text} | {kind:"archive", n} | {kind:"card", s, snippet}.
function CardList(body, go, firstRise) {
  let lastSig = null;
  let lastStructSig = null;
  let cardNodes = new Map();   // id -> { el, sig }
  let first = firstRise;
  const structSigOf = (d) => {
    if (d.kind === "project") return `p|${d.id}|${d.collapsed ? 1 : 0}|${d.count}|${d.name}|${d.removable ? 1 : 0}`;
    if (d.kind !== "card") return `${d.kind}|${d.text || d.n}`;
    const id = d.s.sessionId;
    const w = Store.workspaceOf(id);
    return ["c", id, Store.isPinned(id), Store.isArchived(id), pendingPreview(id) || "", d.snippet || "", Store.runningUnder(id) > 0, !!w, !!d.indented].join("|");
  };
  const sigOf = (d) => {
    if (d.kind === "project") return `p|${d.id}|${d.collapsed ? 1 : 0}|${d.count}|${d.name}|${d.removable ? 1 : 0}`;
    if (d.kind !== "card") return `${d.kind}|${d.text || d.n}`;
    const id = d.s.sessionId;
    const w = Store.workspaceOf(id);
    return ["c", id, Store.title(id), d.s.running, rowStage(id) || "", Store.runningUnder(id), pendingPreview(id) || "", fmtRowTime(d.s.updatedAt, undefined, { projectMode: !!d.indented }), w ? Store.workspaceName(w) : "",
      Store.isPinned(id), Store.isArchived(id), d.snippet || "", isCurrent(id), !!d.indented].join("|");
  };
  const patchCard = (el, s) => {
    const r = el && el._refs;
    if (!r) return false;
    const id = s.sessionId;
    const w = Store.workspaceOf(id);
    const preview = pendingPreview(id);
    const running = !!s.running;
    const archived = Store.isArchived(id);
    const pinned = Store.isPinned(id);
    const live = rowStage(id);
    const stateText = archived ? tr("Archived") : live || (running ? tr("Running") : preview ? tr("Needs reply") : tr("Idle"));
    const stateCls = running ? "state run" : preview ? "state wait" : "state";
    const kids = Store.runningUnder(id);
    const cur = isCurrent(id);
    const title = Store.title(id);
    if (r.titleEl.textContent !== title) r.titleEl.textContent = title;
    if (r.stateCls !== stateCls) { r.stateCls = stateCls; r.stateEl.className = stateCls; }
    if (r.stateLabel.textContent !== stateText) r.stateLabel.textContent = stateText;
    if (r.kidsEl && kids) {
      const kt = tr("• {0} sub running", [kids]);
      if (r.kidsEl.textContent !== kt) r.kidsEl.textContent = kt;
    }
    if (r.wsEl && w) {
      const wt = `• ${Store.workspaceName(w)}`;
      if (r.wsEl.textContent !== wt) r.wsEl.textContent = wt;
    }
    const tm = fmtRowTime(s.updatedAt, undefined, { projectMode: !!r.indented });
    if (r.timeEl.textContent !== tm) r.timeEl.textContent = tm;
    if (r.cur !== cur) {
      r.cur = cur;
      el.classList.toggle("current", cur);
      if (cur) el.setAttribute("aria-current", "page");
      else if (el.removeAttribute) el.removeAttribute("aria-current");
    }
    if (r.running !== running) {
      r.running = running;
      r.iconBox.className = `card-icon${running ? " running" : ""}${pinned ? " pinned" : ""}`;
      if (running) {
        const sp = h("span", { class: "spinner" });
        if (typeof Fx !== "undefined" && Fx.phase) Fx.phase(sp, 900);
        r.iconBox.replaceChildren(sp);
      } else {
        r.iconBox.replaceChildren(icon(pinned ? "pin" : "code"));
      }
    }
    return true;
  };
  const build = (d) => {
    if (d.kind === "project") {
      const toggle = h("button", {
        class: "proj-toggle", type: "button", "aria-expanded": d.collapsed ? "false" : "true",
        onclick: () => d.onToggle && d.onToggle(),
      },
      h("span", { class: `proj-chev${d.collapsed ? "" : " open"}`, "aria-hidden": "true" }, d.collapsed ? "▸" : "▾"),
      icon("folder", "small"),
      h("span", { class: "proj-name ellipsis" }, d.name),
      h("span", { class: "mini proj-count" }, String(d.count)));
      const acts = h("div", { class: "proj-acts" },
        d.onNew ? h("button", { class: "icon-btn small proj-btn", type: "button", "aria-label": tr("New thread in this project"), title: tr("New thread in this project"), html: ICONS.plus, onclick: (e) => { e.stopPropagation(); d.onNew(); } }) : null,
        d.removable && d.onRemove ? h("button", { class: "icon-btn small proj-btn danger-icon", type: "button", "aria-label": tr("Remove workspace"), title: tr("Remove workspace"), html: ICONS.trash, onclick: (e) => { e.stopPropagation(); d.onRemove(); } }) : null);
      return h("div", { class: `proj-head${d.collapsed ? " collapsed" : ""}`, "data-project": d.id }, toggle, acts);
    }
    if (d.kind === "label") return h("div", { class: "group-label" }, d.text);
    if (d.kind === "empty") return h("div", { class: "empty muted", style: d.pre ? "white-space: pre-line; text-align: left; padding: 24px 16px" : null }, d.text);
    if (d.kind === "foot") return h("div", { class: "foot muted" }, d.text);
    if (d.kind === "archive") {
      return h("button", { class: "archive-row", type: "button", onclick: () => go("#/archived") },
        icon("archive", "small"), h("span", { class: "grow" }, tr("Archive ({0})", [d.n])), icon("chevron", "small turn"));
    }
    return sessionCard(d.s, { go, onMore: (id) => openSessionActions(id), snippet: d.snippet, indented: !!d.indented, hideWorkspace: !!d.hideWorkspace });
  };

  // 11/14: ↑↓ move between the cards (Enter opens one, as before)
  body.addEventListener("keydown", (e) => {
    if ((e.key !== "ArrowDown" && e.key !== "ArrowUp") || e.altKey || !e.target.matches(".card[data-id]")) return;
    const cards = [...body.querySelectorAll(".card[data-id]")];
    const next = cards[cards.indexOf(e.target) + (e.key === "ArrowDown" ? 1 : -1)];
    if (next) { e.preventDefault(); next.focus(); next.scrollIntoView({ block: "nearest" }); }
  });

  return {
    render(items, opts = {}) {
      const itemSigs = items.map(sigOf);
      const sig = itemSigs.join("\n");
      if (sig === lastSig) return;
      const structSig = items.map(structSigOf).join("\n");
      if (structSig === lastStructSig && cardNodes.size > 0) {
        let ok = true;
        for (let i = 0; i < items.length; i++) {
          const d = items[i];
          if (d.kind !== "card") continue;
          const rec = cardNodes.get(d.s.sessionId);
          if (!rec || rec.el.parentNode !== body) { ok = false; break; }
          if (rec.sig !== itemSigs[i]) {
            if (!patchCard(rec.el, d.s)) { ok = false; break; }
            rec.sig = itemSigs[i];
          }
        }
        if (ok) { lastSig = sig; return; }
      }
      lastSig = sig;
      lastStructSig = structSig;
      const animate = !reducedMotion();
      const oldTops = new Map();
      const oldEls = new Map();
      if (animate) {
        for (const c of body.querySelectorAll(".card[data-id]")) {
          oldTops.set(c.dataset.id, c.getBoundingClientRect().top);
          oldEls.set(c.dataset.id, c);
        }
      }
      const oldBodyTop = body.getBoundingClientRect().top;
      const oldScroll = body.scrollTop;
      const built = items.map(build);
      body.replaceChildren(...built);
      cardNodes = new Map();
      for (let i = 0; i < items.length; i++) {
        if (items[i].kind === "card") cardNodes.set(items[i].s.sessionId, { el: built[i], sig: itemSigs[i] });
      }
      if (!animate) return;
      const cards = [...body.querySelectorAll(".card[data-id]")];
      const now = new Set(cards.map((c) => c.dataset.id));
      cards.forEach((c, i) => {
        const prev = oldTops.get(c.dataset.id);
        if (prev == null) {
          if (oldEls.size || first) rise(c, first ? Math.min(i, 8) * 35 : 0);
        } else {
          const dy = prev - c.getBoundingClientRect().top;
          if (Math.abs(dy) > 1) c.animate([{ transform: `translateY(${dy}px)` }, { transform: "none" }], { duration: 300, easing: "cubic-bezier(0.2, 0.8, 0.2, 1)" });
        }
      });
      if (cards.length) first = false;
      const gone = [...oldEls].filter(([id]) => !now.has(id));
      if (opts.ghost && gone.length && gone.length <= 2) {
        for (const [id, el] of gone) {
          el.style.cssText = `position:absolute;left:14px;right:14px;top:${oldTops.get(id) - oldBodyTop + oldScroll}px;margin:0;pointer-events:none;z-index:1`;
          body.append(el);
          el.animate([{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateX(48px)" }], { duration: 230, easing: "ease-in", fill: "forwards" })
            .finished.then(() => el.remove(), () => el.remove());
        }
      }
    },
  };
}

// 0.2.0（11/27 ⑬）: the Sync-Strata version for the list's last line, read once per page (sync.py update check --local, no network).
// null until known, false when it cannot be read (the line is then left out).
const appVersion = { value: null, asked: false };
function loadAppVersion(then) {
  if (appVersion.asked) return;
  appVersion.asked = true;
  fetch("/m/update?local=1", { headers: { "x-dsh-mobile": "1" }, credentials: "same-origin", cache: "no-store" })
    .then((r) => (r.ok ? r.json() : null))
    .then((b) => { const v = b && typeof b.current === "string" ? b.current.trim() : ""; appVersion.value = /^[0-9][0-9A-Za-z.\-+]*$/.test(v) ? v : false; then(); })
    .catch(() => { appVersion.value = false; });
}

// 12/07 engine 3 (0.2.0, m1207-dsh-guard): when dsh's session list fails because a service it needs did not start
// ("session/list: active Service "sessionController" is unavailable": dsh stopped at start on a file in its home it cannot read),
// the empty list says so and what to do, with dsh's own error line and what the launcher's check moved before dsh started
// (GET /m/chat/dsh-health), instead of "No sessions yet".  Asked at most once a minute.
const dshHealth = { value: null, at: 0, down: false };
const DSH_DOWN_RE = /Service "?sessionController"? is unavailable/;   // 12/07 (review R8): only the list's service
function loadDshHealth(then) {
  if (Date.now() - dshHealth.at < 60000) return;
  dshHealth.at = Date.now();
  fetch("/m/chat/dsh-health", { credentials: "same-origin", cache: "no-store" })
    .then((r) => (r.ok ? r.json() : null))
    .then((b) => { dshHealth.value = b && b.ok ? b : null; then(); })
    .catch(() => {});
}
function dshDownText() {
  const v = dshHealth.value;
  const parts = [tr("The session list cannot be read: dsh stopped at start on a file it cannot read.")];
  if (v && v.guard && v.guard.moved) parts.push(tr("{0} item(s) it could not read were moved to {1} (not deleted).", [v.guard.moved, v.guard.quarantine || ""]));
  parts.push(tr("Close Sync-Strata with “Close everything” and start it again. If this stays, send the line below to the developer."));
  if (v && Array.isArray(v.errors) && v.errors.length) parts.push(v.errors[v.errors.length - 1]);
  return parts.join("\n");
}

// dsh's full-text session search is an opt-in feature (off unless its config says openAt: first-search / startup).
// While it is off, searching matches titles only; the first "disabled" answer is remembered for the page's life.
let contentSearchOn = true;

function ListView(go) {
  let filter = localStorageGet("dsh-mobile-filter") || "all";
  let query = "";
  let hits = new Map(); // sessionId -> snippet, from the content search
  let searching = false;
  let searchSeq = 0;
  let searchTimer = null;
  // 0.3.1 P2-2: persisted collapsed state per project (workspaceId -> collapsed)
  const collapsedProjects = new Set((() => {
    try { const arr = JSON.parse(localStorageGet("dsh-mobile-ws-collapsed") || "[]"); return Array.isArray(arr) ? arr : []; } catch { return []; }
  })());
  function toggleProject(pid) {
    if (collapsedProjects.has(pid)) collapsedProjects.delete(pid); else collapsedProjects.add(pid);
    try { localStorageSet("dsh-mobile-ws-collapsed", JSON.stringify([...collapsedProjects])); } catch { /* private mode */ }
    render();
  }
  function newInProject(w) {
    localStorageSet("dsh-mobile-workspace", w.workspaceId);
    go("#/new");
  }
  // 0.3.1 P2-4: dismissible v1-only -> v2 models upgrade banner
  const V2_BANNER_KEY = "dsh-v030-v2-banner-dismissed";
  let v2BannerDismissed = localStorageGet(V2_BANNER_KEY) === "1";
  const v2Banner = h("div", { class: "v2-upgrade-banner hidden", "data-v2-upgrade-banner": "1" });
  function renderV2Banner() {
    const show = typeof ModelFamilies !== "undefined" && typeof ModelFamilies.shouldShowV2UpgradeBanner === "function"
      && typeof Models !== "undefined" && ModelFamilies.shouldShowV2UpgradeBanner(Models.list, v2BannerDismissed);
    v2Banner.classList.toggle("hidden", !show);
    if (!show) return;
    if (!v2Banner.childElementCount) {
      v2Banner.replaceChildren(
        h("div", { class: "v2-upgrade-text" }, tr("New v0.3 v2 models (Balt v2 / Sync v2 / Melc v2) are available.")),
        h("div", { class: "v2-upgrade-acts" },
          h("button", { class: "btn slim primary", type: "button", onclick: () => { if (typeof openStrataSheet === "function") openStrataSheet(); } }, tr("Add / Manage models")),
          h("button", { class: "icon-btn small", type: "button", "aria-label": tr("Dismiss"), html: ICONS.close, onclick: () => { v2BannerDismissed = true; localStorageSet(V2_BANNER_KEY, "1"); renderV2Banner(); } })),
      );
    }
  }

  const body = h("div", { class: "list-body" });
  const list = CardList(body, go, Store.S.sessions.size === 0);
  // 0.2.0（11/27 本人の頼み ③）: the pill always opens one sheet: the running and waiting chats, then the Strata sheet's button
  // (before: one chat -> straight to it, several -> a list, none -> the Strata sheet)
  const pill = h("button", { class: "pill-slot", type: "button", "aria-label": tr("Strata status (the running sessions)"),
    onclick: () => openStatusSheet(go) });
  const wsChip = h("button", { class: "chip ghost-chip", type: "button", onclick: () => openWorkspaceSheet({
    currentId: filter, includeAll: true, title: tr("Filter by workspace"),
    onPick: (w) => { filter = w.workspaceId; localStorageSet("dsh-mobile-filter", filter); render(); },
    onRemoved: (w) => { if (filter === w.workspaceId) { filter = "all"; localStorageSet("dsh-mobile-filter", "all"); } render(); },
  }) });
  const banner = h("div", { class: "banner hidden" });
  const searchBtn = h("button", { class: "icon-btn", type: "button", "aria-label": tr("Search"), html: ICONS.search, onclick: () => openSearch() });
  // 10/31: the Strata pill sits on the row below the title ("考え中 3,450 トークン · 61 tok/s" pushed the title onto 3 lines)
  // 11/14: the settings (language, Enter key, text size, keys) open from the gear beside the search
  const setBtn = h("button", { class: "icon-btn", type: "button", "aria-label": tr("Settings"), html: ICONS.gear, onclick: () => openSettingsSheet() });
  // 11/16 本人: the phone connection (QR, LAN / Tailscale, connected devices) opens from its own icon beside the search and the gear.
  // Only on the PC page itself (127.0.0.1): a phone is already connected, and the relay lets only the PC change it or show the QR.
  const remoteBtn = typeof Remote !== "undefined" && Remote.isPcPage()
    ? h("button", { class: "icon-btn", type: "button", "aria-label": tr("Phone connection"), html: ICONS.phone, onclick: () => Remote.openSheet() }) : null;
  const brandBar = h("header", { class: "topbar" }, h("div", { class: "brand" }, tr("Sessions")), searchBtn, ...(remoteBtn ? [remoteBtn] : []), setBtn);
  const searchInput = h("input", { class: "search-input", type: "search", placeholder: tr("Search sessions"), enterkeyhint: "search", autocomplete: "off" });
  const searchHint = () => { searchInput.placeholder = contentSearchOn ? tr("Search titles and text") : tr("Search titles"); };
  const searchBar = h("header", { class: "topbar searchbar hidden" },
    h("button", { class: "icon-btn", type: "button", "aria-label": tr("Close search"), html: ICONS.back, onclick: () => closeSearch() }),
    searchInput,
    h("button", { class: "icon-btn", type: "button", "aria-label": tr("Clear"), html: ICONS.close, onclick: () => { searchInput.value = ""; onSearchInput(); searchInput.focus(); } }));
  const sectionHead = h("div", { class: "section-head" }, pill, wsChip);
  const el = h("div", { class: "screen list" }, brandBar, searchBar, banner, sectionHead, v2Banner, body,
    h("button", { class: "fab", type: "button", "aria-label": tr("Start new session"), onclick: () => go("#/new"), html: ICONS.plus + `<span>${Md.esc(tr("New session"))}</span>` }));

  function openSearch() {
    brandBar.classList.add("hidden");
    searchBar.classList.remove("hidden");
    sectionHead.classList.add("hidden");
    el.classList.add("searching");
    searchHint();
    setTimeout(() => searchInput.focus(), 30);
  }

  function closeSearch() {
    searchInput.value = "";
    onSearchInput();
    searchBar.classList.add("hidden");
    brandBar.classList.remove("hidden");
    sectionHead.classList.remove("hidden");
    el.classList.remove("searching");
  }

  function onSearchInput() {
    query = searchInput.value.trim();
    clearTimeout(searchTimer);
    searchSeq++;
    hits = new Map();
    searching = false;
    render();
    if (query.length < 2 || !contentSearchOn) return;
    const seq = searchSeq;
    searchTimer = setTimeout(async () => {
      searching = true;
      render();
      try {
        const r = await Api.search(query);
        if (seq === searchSeq) hits = new Map((r.items || []).map((i) => [i.sessionId, i.snippet]));
      } catch (e) {
        if (/disabled/.test(e.message || "")) { contentSearchOn = false; searchHint(); } // the title matches stay either way
      }
      if (seq === searchSeq) { searching = false; render(); }
    }, 350);
  }
  searchInput.addEventListener("input", onSearchInput);
  searchInput.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSearch(); });

  function renderFilter() {
    if (filter !== "all" && !Store.S.workspaces.some((x) => x.workspaceId === filter)) {
      filter = "all";
      localStorageSet("dsh-mobile-filter", "all");
    }
    const w = Store.S.workspaces.find((x) => x.workspaceId === filter);
    wsChip.replaceChildren(icon("folder", "small"), w ? Store.workspaceName(w) : tr("All"), icon("chevron", "small"));
  }

  function inFilter(s) {
    if (filter === "all") return true;
    const w = Store.S.workspaces.find((x) => x.workspaceId === filter);
    return !!w && (w.sessionIds || []).includes(s.sessionId);
  }

  function items() {
    if (query) {
      const q = query.toLowerCase();
      const all = [...Store.S.sessions.values()].filter((s) => !s.blank).sort((a, b) => b.updatedAt - a.updatedAt);
      const byTitle = all.filter((s) => Store.title(s.sessionId).toLowerCase().includes(q));
      const titled = new Set(byTitle.map((s) => s.sessionId));
      const byBody = all.filter((s) => hits.has(s.sessionId) && !titled.has(s.sessionId));
      const found = [...byTitle, ...byBody].map((s) => ({ kind: "card", s, snippet: hits.get(s.sessionId) }));
      const out = [];
      for (const g of groupByDay(found, (x) => x.s.updatedAt)) out.push({ kind: "label", text: g.label }, ...g.items);
      if (out.length) return out;
      return [{ kind: "empty", text: searching ? tr("Searching…") : tr("No matching sessions") }];
    }
    const { pinned, rest } = Store.groupedSessions();
    const p = pinned.filter(inFilter);
    const r = rest.filter(inFilter);
    const out = [];
    // 0.3.1 P2-2: when viewing All workspaces and at least one workspace is registered, render Codex-style Project -> Threads hierarchy
    if (filter === "all" && Store.S.workspaces.length > 0) {
      const pinnedSet = new Set(p.map((s) => s.sessionId));
      const { projects, unassigned } = groupSessionsByProject([...p, ...r], Store.S.workspaces, { pinnedSet });
      for (const proj of projects) {
        const w = proj.workspace;
        const pid = w.workspaceId;
        const collapsed = collapsedProjects.has(pid);
        out.push({
          kind: "project", id: pid, name: Store.workspaceName(w), count: proj.threads.length,
          collapsed, removable: true,
          onToggle: () => toggleProject(pid),
          onNew: () => newInProject(w),
          onRemove: () => confirmRemoveWorkspace(w),
        });
        if (!collapsed) {
          for (const s of proj.threads) out.push({ kind: "card", s, indented: true, hideWorkspace: true });
        }
      }
      if (unassigned.length) {
        const pid = "__unassigned__";
        const collapsed = collapsedProjects.has(pid);
        out.push({
          kind: "project", id: pid, name: tr("Other sessions"), count: unassigned.length,
          collapsed, removable: false,
          onToggle: () => toggleProject(pid),
        });
        if (!collapsed) {
          for (const s of unassigned) out.push({ kind: "card", s, indented: true, hideWorkspace: true });
        }
      }
    } else {
      if (p.length) out.push({ kind: "label", text: tr("Pinned") }, ...p.map((s) => ({ kind: "card", s })));
      for (const g of groupByDay(r, (s) => s.updatedAt)) out.push({ kind: "label", text: g.label }, ...g.items.map((s) => ({ kind: "card", s })));
    }
    if (!p.length && !r.length) {
      // 12/07 (m1207-dsh-guard): an empty list is "No sessions yet" only when the list was read
      const c = Store.S.conn;
      // kept while the store retries ("connecting" between the tries clears the error), dropped once the list is read
      if (c === "offline") dshHealth.down = DSH_DOWN_RE.test(Store.S.connError || "");
      else if (c === "online") dshHealth.down = false;
      const down = !!dshHealth.down;
      if (down) loadDshHealth(render);
      out.push({ kind: "empty", pre: down, text: down ? dshDownText() : c === "online" ? tr("No sessions yet") : c === "stopped" ? tr("Sync-Strata has stopped. You can close this window.") : tr("Connecting…") });
    }
    const n = Store.archivedSessions().length;
    if (n) out.push({ kind: "archive", n });
    // 0.2.0（11/27 本人の頼み ⑬）: 「Sync-Strata 0.2.0」 - the version the launcher knows (the same as the update sheet's "Current
    // version": GET /m/update?local=1), no date.  When it cannot be read (an older relay), no line at all.
    if (appVersion.value) out.push({ kind: "foot", text: tr("Sync-Strata {0}", [appVersion.value]) });
    return out;
  }

  function render() {
    renderFilter();
    renderV2Banner();
    list.render(items(), { ghost: !query });
  }

  function renderConn() {
    const c = Store.S.conn;
    banner.classList.toggle("hidden", c === "online");
    banner.textContent = c === "stopped"
      ? tr("Sync-Strata has stopped. You can close this window.")
      : c === "connecting" ? tr("Connecting…")
      : c === "offline" ? tr("Waiting to reconnect ({0})", [Store.S.connError || tr("Cannot reach dsh")]) : "";
  }

  const off = Store.on((topic) => {
    if (["sessions", "workspaces", "projections", "pending", "status"].includes(topic)) render();
    if (topic === "conn") { renderConn(); render(); }   // 12/07 (m1207-dsh-guard): the empty list's text follows the connection too
    if (topic === "strata") { updateStrataPill(pill); render(); }   // 0.3.0 Patch Set 28 (P0-3): update pill in-place
  });
  const tick = setInterval(render, 30000);
  updateStrataPill(pill);
  render();
  renderConn();
  loadAppVersion(() => { if (el.isConnected) render(); });
  if (typeof loadModels === "function" && (typeof Models === "undefined" || !Models.list)) {
    loadModels().then(() => { if (el.isConnected) renderV2Banner(); }).catch(() => {});
  }
  // 11/14: Ctrl/⌘+K (wide.js) opens the search; the open session's card follows the route on wide layouts
  const onSearchKey = () => { if (el.isConnected) openSearch(); };
  const onRoute = () => { if (window.dshRoute && dshRoute.wide()) render(); };
  document.addEventListener("dsh:search", onSearchKey);
  window.addEventListener("hashchange", onRoute);
  document.addEventListener("sync-stage", render);   // 12/02: a row's stage moves with the open chat's answer (StageLive), not a second later
  return { el, destroy() { off(); clearInterval(tick); clearTimeout(searchTimer); document.removeEventListener("dsh:search", onSearchKey); window.removeEventListener("hashchange", onRoute); document.removeEventListener("sync-stage", render); } };
}

function ArchivedView(go) {
  const body = h("div", { class: "list-body" });
  const list = CardList(body, go, false);
  const el = h("div", { class: "screen archived" },
    h("header", { class: "topbar" },
      h("button", { class: "icon-btn", type: "button", "aria-label": tr("Back"), onclick: () => go("#/", "back"), html: ICONS.back }),
      h("div", { class: "topbar-title" }, tr("Archive")), h("div", { class: "icon-btn" })),
    h("div", { class: "section-note muted small" }, tr("Archived sessions cannot be continued until restored.")),
    body);

  function render() {
    const arch = Store.archivedSessions();
    list.render(arch.length ? arch.map((s) => ({ kind: "card", s })) : [{ kind: "empty", text: tr("No archived sessions") }], { ghost: true });
  }
  const off = Store.on((topic) => { if (["sessions", "workspaces", "projections", "pending", "status"].includes(topic)) render(); });
  const tick = setInterval(render, 30000);
  render();
  return { el, destroy() { off(); clearInterval(tick); } };
}

function greeting() {
  const hr = new Date().getHours();
  return hr < 5 ? tr("Good evening") : hr < 11 ? tr("Good morning") : hr < 18 ? tr("Hello") : tr("Good evening");
}

function NewView(go) {
  let wsId = localStorageGet("dsh-mobile-workspace");
  let sel = null;
  // 11/10: 新しい会話はいつも R4・低で始める（本人）．dsh の既定（最後にどこかで選んだモデル）には左右されない．
  // この画面でモデルを選び直したときだけそれに従う．R4 が一覧にないとき（dsh の設定から消したなど）は dsh の既定
  // 12/09 エンジン 3（直し 2．本人の決め 16:24）: R は「この PC に推奨」の R（動いているモデル，止まっていれば最後に起動したモデルの．
  // モデルの選びの印と同じ），エフォートは最後のセッションで選んだ物（初回は config.js の低）．中身は composer.js の newSessionSelection．
  // この画面で選び直したときはそれに従う（前と同じ）．推奨が分からない・その R が dsh の一覧に無い時は前と同じ（config.js の R4，無ければ dsh の既定）
  const newDefault = () => newSessionSelection();
  // 推奨（GET /m/spec）と覚えたエフォート（GET /m/settings）を聞き，答えが来たら入力欄の札を書き直す．送るときは，それを最大 1.5 秒だけ
  // 待ってから選ぶ（すぐに打って送っても推奨の R で始まるように．どちらも PC の中の速い問い合わせで，ふつうは画面を開いた時に済んでいる）
  const asks = Promise.all([Spec.v ? null : Spec.load(), NewEffort.load()]);
  const asked = Promise.race([asks, new Promise((r) => setTimeout(r, 1500))]);
  asks.then(() => composer.refresh());
  const wsChip = h("button", { class: "chip big", type: "button" });
  const composer = Composer({
    getSelection: () => sel || newDefault(),
    onSelect: (s) => { sel = s; composer.refresh(); },
    // 11/15: 押した瞬間に入力欄を空にし，この画面に仮の吹き出しを出す．会話を作れたらすぐ会話の画面へ移り（仮の吹き出しは
    // そちらへ引き継ぐ），送信は裏で続ける（Outbox）．続けて押した分は同じ新しい会話へ順に送る（会話を 2 つ作らない）．
    // 会話を作れなかったら，仮を外して本文と添付を入力欄へ戻し，元の画面に戻す．
    optimistic: true,
    onSend: (text, atts) => {
      const w = currentWs();
      if (!w) throw new Error(tr("No workspace. Add a folder first"));
      const st = Store.S.strata;
      if (atts && atts.some((a) => a.kind === "image")) {
        if (typeof Attach !== "undefined" && Attach.vulkanNoVision && Attach.vulkanNoVision() && !(st && st.online && st.images)) {
          throw new Error(tr("Image reading is not available with the Vulkan backend on this PC."));
        }
        if (st && st.online && !st.images) {   // 会話を作る前に（空の会話を残さない）
          throw new Error(tr("The running Strata cannot read images. Restart Strata, then send again (the images are still in the box)"));
        }
      }
      const use = () => sel || newDefault();   // 12/09: chosen when the session is made (after the asks above), not when the button is pressed
      if (!creating) {
        const key = `new:${Date.now()}:${Math.random().toString(36).slice(2, 8)}`;
        tmpKey = key;
        creating = (async () => {
          const { sessionId } = await Api.createSession(w.workspaceId);
          await asked;
          const u = use();
          if (u) await Api.selectModel(sessionId, u.provider, u.model, u.reasoningEffort).catch(() => {});
          return sessionId;
        })();
        creating.then((sessionId) => {
          if (tmpKey === key) tmpKey = sessionId; // 移るまでの間に押した分も，同じ会話の列の後ろへ
          Outbox.rekey(key, sessionId);
          if (el.isConnected) go(`#/s/${encodeURIComponent(sessionId)}`, "replace");
        }, () => { if (tmpKey === key) { tmpKey = null; creating = null; } });
      }
      const made = creating;
      Outbox.send(tmpKey, text, atts, async () => {
        const sessionId = await made;
        return atts && atts.length ? Attach.send({ sessionId, text, atts, mode: "queue", sel: use() }) : Api.prompt(sessionId, text, "queue");
      }, { floor: null, inboxSeen: new Set() });
    },
  });
  let creating = null; // 新しい会話を作っている Promise（会話の ID）
  let tmpKey = null;   // 会話ができるまでの Outbox の鍵
  const sendingLog = h("div", { class: "log" });
  const sending = h("div", { class: "transcript new-sending hidden" }, sendingLog);
  const pendingEls = new Map();
  function renderSending() {
    const want = tmpKey ? Outbox.list(tmpKey).filter((x) => x.state === "sending" || x.state === "sent") : [];
    for (const [id, node] of pendingEls) if (!want.some((x) => x.id === id)) { node.remove(); pendingEls.delete(id); }
    for (const x of want) if (!pendingEls.has(x.id)) { const node = pendingBubble(x); pendingEls.set(x.id, node); sendingLog.append(node); }
    const on = want.length > 0;
    sending.classList.toggle("hidden", !on);
    hero.classList.toggle("hidden", on);
    if (on) sending.scrollTop = sending.scrollHeight;
  }
  const offOutbox = Outbox.on((entry, what) => {
    // 会話を作れずに失敗した分（鍵が仮のまま）: 仮を外して入力欄へ戻す．会話ができた後の失敗は会話の画面が戻す
    if (entry && what === "failed" && typeof entry.key === "string" && entry.key.startsWith("new:")) {
      Outbox.done(entry, "failed");
      const how = composer.restore(entry.text, entry.atts);
      if (how === "merged") toast(tr("The message that was not sent is back at the top of the box"));
      return;
    }
    renderSending();
  });

  function currentWs() {
    const list = Store.S.workspaces;
    return list.find((w) => w.workspaceId === wsId) || list[0] || null;
  }

  function pickWs(w) {
    wsId = w.workspaceId;
    localStorageSet("dsh-mobile-workspace", wsId);
    renderWs();
  }

  function renderWs() {
    const w = currentWs();
    wsChip.replaceChildren(icon("folder", "small"), w ? Store.workspaceName(w) : tr("No workspace"), icon("chevron", "small"));
  }

  // Always opens, even with a single workspace: it is also where a folder is added, renamed, or removed.
  wsChip.addEventListener("click", () => {
    const w = currentWs();
    openWorkspaceSheet({
      currentId: w && w.workspaceId,
      onPick: pickWs,
      onAdded: pickWs,
      onRemoved: (rm, next) => {
        if (wsId === rm.workspaceId) {
          wsId = next ? next.workspaceId : null;
          if (wsId) localStorageSet("dsh-mobile-workspace", wsId);
        }
        renderWs();
      },
    });
  });

  const hero = h("div", { class: "hero" }, h("div", { class: "hero-mark" }, icon("code")), h("div", { class: "hero-text" }, greeting()));
  const el = h("div", { class: "screen new" },
    h("header", { class: "topbar" },
      h("button", { class: "icon-btn back-btn", type: "button", "aria-label": tr("Back"), onclick: () => go("#/", "back"), html: ICONS.back }),
      h("div", { class: "topbar-title" }, tr("Start new session")), h("div", { class: "icon-btn" })),
    hero, sending,
    h("div", { class: "bottom" }, h("div", { class: "chips" }, wsChip), composer.el));

  let shownDefault = "";   // 12/09: the start values last drawn in the box (redrawn when the running model's recommended R changes)
  const off = Store.on((topic) => {
    if (topic === "workspaces") renderWs();
    if (topic === "catalog" || topic === "projections") composer.refresh();
    if (topic === "strata" && !sel) {
      const k = JSON.stringify(newDefault());
      if (k !== shownDefault) { shownDefault = k; composer.refresh(); }
    }
  });
  renderWs();
  setTimeout(() => composer.focus(), 50);
  return { el, destroy() { off(); offOutbox(); } };
}

function localStorageGet(k) {
  try { return localStorage.getItem(k); } catch { return null; }
}

function localStorageSet(k, v) {
  try { localStorage.setItem(k, v); } catch { /* private mode */ }
}
