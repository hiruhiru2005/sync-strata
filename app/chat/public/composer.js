// The message box at the bottom of the chat and new-session screens, and the bottom sheet that picks the
// model and its reasoning effort. Sending while the agent runs queues the message as the next turn; the
// queue strip above the box can turn a queued message into a steer or remove it.
"use strict";

// Only the local Strata route is offered: dsh also lists DeepSeek's paid API, which this setup must never use.
// 11/14: the list is in config.js (DSH_CONFIG.allowedProviders)
const allowedProviders = () => (typeof DSH_CONFIG !== "undefined" && DSH_CONFIG.allowedProviders) || ["strata"];

// 11/10: 名前は「Qwen3.8 Flash-Next Sync-M R7」（本人）．Sync-M か Sync-S かは，動いている Strata の名乗り（/m/strata の model，
// 例 qwen3.8-flash-next-sync-m）から．止まっているときは最後に見たほう（はじめは Sync-M）．
// 11/14: the family name and the first pack's name come from config.js
// 12/04 エンジン 3（Melc．管理の決め 17:27 の B の 4・C・D）: 動いているモデルは，中継が一覧の行の match で見分けた行（/m/strata の
// model_row）から作る．名前は行の name，題の家族名は行の base_name（Melc-L は「Qwen4-35B-A3B Melc-L R7」．base_name の無い行＝Sync は
// 前のまま config.js の家族名）．config.js（DeepSeekHarness）は変えない．前は名乗りの「sync-<名前>」だけを見ていたので，Melc-L（名乗りは
// melc-l）では前の Sync か「Sync-M」が出ていた．止まっている時は，このページで最後に見た物，無ければ最後の起動の行（last_row），
// それも無ければ前と同じ config.js の既定．行の無い中継（前の版）では前と同じ見分け
const modelFamily = () => (typeof DSH_CONFIG !== "undefined" && typeof DSH_CONFIG.modelFamily === "string" ? DSH_CONFIG.modelFamily : "");
let lastPack = null;
let lastFamily = null;   // 12/04: the shown pack's own family (its row's base_name); null = config.js's
function packLabel() {
  const st = Store.S.strata;
  const row = st && st.online ? st.model_row : null;
  const m = !row && st && st.online && typeof st.model === "string" ? /sync-([a-z]+)$/i.exec(st.model) : null;
  if (row && row.name) { lastPack = row.name; lastFamily = row.base_name || null; }
  else if (m) { lastPack = `Sync-${m[1].toUpperCase()}`; lastFamily = null; }
  if (!lastPack && st && st.last_row && st.last_row.name) { lastPack = st.last_row.name; lastFamily = st.last_row.base_name || null; }
  if (!lastPack) lastPack = (typeof DSH_CONFIG !== "undefined" && Object.values(DSH_CONFIG.strataPresets || {})[0]) || "Sync-M";
  return lastPack;
}
// the family of the pack packLabel() last gave (fullModelName calls packLabel() first, in its argument)
const withFamily = (rest) => [lastFamily || modelFamily(), rest].filter(Boolean).join(" ");
// 11/15 本人: 選べる tail skip は R4・R7・R10．R10 は「省かない」（エンジンへは 0．会話の中継が strata-r10 → 0 に読み替える）
const rLabel = (r) => (Number(r) === 10 ? tr("R10 (Tail-Skip off)") : `R${r}`);
const SHOWN_R = [4, 7, 10];
// 12/27 engine 3 (0.3.0): a PC whose GPU holds no expert (GET /m/spec: tail_skip_off) starts the engine with the tail skip off, and the engine
// then ignores a conversation's R4 / R7.  Only R10 is offered there; every other PC gets SHOWN_R as before
const tailOff = () => !!(Spec.v && Spec.v.tail_skip_off);
const shownR = () => (tailOff() ? [10] : SHOWN_R);
const fullModelName = (r) => withFamily(`${packLabel()} ${rLabel(r)}`);

// 11/15: the PC's spec and the recommended tail skip (GET /m/spec; the PC's numbers also when opened on a phone)
const Spec = {
  v: null,
  async load() {
    try {
      const r = await fetch("/m/spec", { cache: "no-store", credentials: "same-origin" });
      const b = await r.json();
      if (r.ok && b.ok) Spec.v = b;
    } catch { /* an older relay: no mark */ }
    return Spec.v;
  },
  // 12/08 engine 3 (the person's rule of 12/06): the R recommended for this PC for model m.  A model with a shape (Melc) takes
  // recommended_r_melc (R10 / R7 / R4 from RAM and VRAM); the rest (Sync) recommended_r as before.  An older relay without
  // recommended_r_melc: recommended_r for every model.  m: a catalog row (shape), or nothing (= Sync's rule)
  rec(m) {
    const v = Spec.v;
    if (!v) return null;
    // 12/18 engine 3 (per-shape split; the launcher's R_MELC_SHAPES): Melc's recommendation for q4_lite rows only.  Another shape
    // (Mistral) has no recommendation yet: R10, nothing skipped (engine 2 low 1: Sync's R belongs to another model)
    // 12/19 engine 3 (the owner's decision, via the manager 09:07): a shaped row that says r_rule "sync" (Balt) takes Sync's rule
    if (m && m.shape && m.shape !== "q4_lite" && m.r_rule !== "sync") return 10;
    return m && m.shape === "q4_lite" && v.recommended_r_melc != null ? v.recommended_r_melc : v.recommended_r;
  },
  reason(m) {
    const v = Spec.v;
    // 12/19: a shape with no rule gets R10 because nothing is known for it, not because of this PC: no "recommended for this PC" text
    if (m && m.shape && m.shape !== "q4_lite" && m.r_rule !== "sync") return "";
    if (tailOff()) return tr("This PC does not use Tail-Skip. The experts do not fit in the GPU's memory, so skipping them would lower the quality.");
    return v ? tr("{2} is recommended for this PC.", [I18n.num(v.vram_gib || 0), I18n.num(v.ram_gib || 0), rLabel(Spec.rec(m))]) : "";
  },
};
// 12/08 engine 3: the row of the pack shown (running, else the last start's) - its shape picks the recommended R in the model menu
const shownPackRow = () => {
  const st = Store.S.strata;
  return (st && st.online && st.model_row) || (st && st.last_row) || null;
};
// 12/18 engine 3 (Balt-M; the owner 12/18 09:44 and 09:50: its thinking cannot be turned off, and its GUI offers Low, High and Max): the
// efforts offered for the pack shown are the row's "efforts" (dsh effort ids; the relay's rowView passes them) when the row has them, else
// dsh's list as before (Sync, Melc-L); an effort's name is the row's "effort_labels" for that id ({ja, en, zh}) when it has one (Balt-M's
// medium is "High" and high is "Max": the relay sends them as high and max), else the usual name
const packEfforts = (efforts) => {
  const row = shownPackRow();
  const allow = row && Array.isArray(row.efforts) ? row.efforts : null;
  return allow ? (efforts || []).filter((e) => e && allow.includes(e.id)) : (efforts || []);
};
const packEffortName = (e) => {
  const row = shownPackRow();
  const lab = e && row && row.effort_labels && typeof row.effort_labels === "object" ? row.effort_labels[e.id] : null;
  const s = lab && typeof lab === "object" ? (lab[I18n.lang] || lab.en) : null;
  return typeof s === "string" && s ? s : effortName(e);
};
// c (the owner 12/18 10:07): a chat's effort the pack does not offer (an old chat's Off on Balt-M) is shown as the row's
// "effort_fallback" (Low) - the relay sends it as that level (the row's effort_map: none -> low)
const packEffortId = (id) => {
  const row = shownPackRow();
  const allow = row && Array.isArray(row.efforts) ? row.efforts : null;
  const fb = row && typeof row.effort_fallback === "string" ? row.effort_fallback : null;
  return typeof id === "string" && allow && !allow.includes(id) && fb && allow.includes(fb) ? fb : id;
};
const recTag = () => h("span", { class: "mini model-tag rec" }, tr("Recommended for this PC"));

// 12/09 engine 3 (fix 2; the owner's rule 16:24: the effort a new session starts with is the one chosen in the last session).  The effort
// chosen last - in the model sheet or the effort sheet, on the new-session screen or in a chat - is kept in the launcher's setting
// new_session_effort (settings.json: it lasts, it is the same on the PC and a phone, and the launcher warms Strata with the same effort:
// fix 3, sync_launch.head_warm_body) and in this browser (Prefs "new-effort", for a relay or launcher without that setting).
// Nothing kept yet: config.js's effort (low).  The setting is read once per page (GET /m/settings) and written only when it changes.
const NewEffort = {
  v: null,          // the setting's value (null: not read yet, "auto", or not there)
  p: null,          // the one read of GET /m/settings
  picked: false,    // chosen on this page: a read that answers later does not undo it
  get() { return NewEffort.v || (typeof Prefs !== "undefined" ? Prefs.get("new-effort") : null) || null; },
  load() {
    if (!NewEffort.p) {
      NewEffort.p = fetch("/m/settings", { cache: "no-store", credentials: "same-origin" })
        .then((r) => r.json())
        .then((b) => {
          const s = b && b.settings && b.settings.new_session_effort;
          if (!NewEffort.picked && typeof s === "string" && s && s !== "auto") NewEffort.v = s;
        })
        .catch(() => { /* an older relay or launcher: this browser's memory */ });
    }
    return NewEffort.p;
  },
  remember(eff) {
    if (!eff || typeof eff !== "string") return;
    NewEffort.picked = true;
    if (typeof Prefs !== "undefined") Prefs.set("new-effort", eff);
    if (NewEffort.v === eff) return;     // kept already (picking only an R keeps the effort)
    NewEffort.v = eff;
    fetch("/m/settings", { method: "POST", headers: { "x-dsh-mobile": "1", "content-type": "application/json" }, credentials: "same-origin",
      cache: "no-store", body: JSON.stringify({ new_session_effort: eff }) }).catch(() => { /* kept in this browser */ });
  },
};

// 12/09 engine 3 (fix 2; the owner's rule 16:24): what a new session starts with.  The R: the one recommended for this PC for the model
// running now, or the one started last (shownPackRow: the row by which the model sheet marks "Recommended for this PC").  Not known
// (/m/spec not answered, an older relay) or not in dsh's list: the model as before 12/09 (config.js's newSessionModel when dsh lists it,
// else dsh's default).  The effort: the one chosen last (NewEffort), else config.js's (low), whichever that model has (none of them:
// no effort, dsh's default for the model).  A model dsh does not list (dsh's own default) is used as it is.
function newSessionSelection() {
  const cfg = (typeof DSH_CONFIG !== "undefined" && DSH_CONFIG.newSessionModel) || null;
  const base = cfg && Store.modelInfo(cfg) ? cfg : Store.selection(null);   // before 12/09: always this
  const rec = Spec.rec(shownPackRow());
  const recSel = rec != null && SHOWN_R.includes(Number(rec)) ? { provider: (cfg && cfg.provider) || "strata", model: `strata-r${Number(rec)}` } : null;
  const pick = recSel && Store.modelInfo(recSel) ? recSel : base;
  if (!pick) return null;
  const m = Store.modelInfo(pick);
  if (!m) return pick;
  const effs = packEfforts((m.reasoning && m.reasoning.efforts) || []).map((e) => e.id);   // 12/18: the pack's efforts
  const eff = [NewEffort.get(), cfg && cfg.reasoningEffort, "low"].find((e) => e && effs.includes(e)) || null;
  return { provider: pick.provider, model: pick.model, ...(eff ? { reasoningEffort: eff } : {}) };
}

function modelLabel(sel) {
  if (!sel) return tr("Model");
  const m = Store.modelInfo(sel);
  const full = (m && m.name) || sel.model;
  // 10/30: 括弧書きを削ると画像ありのモデル（strata-vision）と見分けがつかないので，そのときは印を付ける
  const vis = /画像あり|vision/i.test(full) || /vision/i.test(sel.model || "");
  // 11/10: strata-r4 .. strata-r7（tail skip の順位を会話ごとに）は括弧の中の「R4・速さ優先」などを残す（削ると 4 つが同じ名前になる）
  const rm = /^strata-r(\d+)$/.exec(sel.model || "");
  // 入力欄では Sync-M・Sync-S を書かない（エフォートが隠れるので，本人）．モデルを選ぶ画面はフルの名前
  // 12/02 Sync-Strata 0.2.0（案 B の 4．本人の頼み．管理 22:06）: 入力欄は家族名（Qwen3.8 Flash-Next）をやめて「Sync-S R4 · 低」の形にする
  // （pack の名前＋順位．家族名より短いのでエフォートは隠れない）．モデルを選ぶ画面はフルの名前のまま（fullModelName）
  const name = rm ? `${packLabel()} ${rLabel(rm[1])}` : full.replace(/\s*\(.*\)\s*$/, "") + (vis ? tr(" (images)") : "");
  const effId = sel.reasoningEffort || (m && m.reasoning && m.reasoning.defaultEffort);
  // 12/18 b (engine 2 low 1): an effort the pack does not offer (an old chat's Off on Balt-M) is not shown as the chat's effort
  const eff = m && m.reasoning && packEfforts(m.reasoning.efforts).find((e) => e.id === packEffortId(effId));   // c: an old Off shows as Low
  return eff ? `${name} · ${packEffortName(eff)}` : name;   // 11/10: エフォートは「低」のように（エフォートの画面とそろえる，本人）
}

// --- 11/14: スラッシュ命令（作者の決め：/compact などをスマホの入力欄からも使えるようにする）---
// dsh の命令（dsh-commands．/compact・/permission など）は commands/list で会話ごとに一覧を取り，commands/execute で
// モデルに送らずに実行する．一覧は少しの間だけ持つ（会話を開いたときと「/」を打ち始めたときに取り直す）
const CMD_TTL = 60 * 1000;
const cmdCache = new Map(); // sessionId -> {at, list, pending}
function commandList(sessionId, fresh) {
  const c = cmdCache.get(sessionId) || { at: 0, list: null, pending: null };
  if (c.pending) return c.pending;
  if (!fresh && c.list && Date.now() - c.at < CMD_TTL) return Promise.resolve(c.list);
  c.pending = Api.commands(sessionId).then(
    (list) => { c.at = Date.now(); c.list = Array.isArray(list) ? list : []; c.pending = null; return c.list; },
    (e) => { c.pending = null; throw e; });
  cmdCache.set(sessionId, c);
  return c.pending;
}
const cachedCommands = (sessionId) => (cmdCache.get(sessionId) || {}).list || null;

// dsh の画面（dsh-client-ui-commands の matchEnter）と同じ分け方: 「/名前」が一覧にあり，入力を取る命令か，後ろに何も無い
// 「/名前」なら命令．一覧に無い名前と，入力を取らない命令の後ろに文が続くものは普通の発言．名前は dsh と同じく大文字小文字を区別する
const CMD_TOKEN = /^\/[a-z][a-z0-9_-]*$/;   // dsh の parseCommand が命令と読む形
function cmdToken(text) {
  const ws = text.search(/\s/);
  return { token: ws === -1 ? text : text.slice(0, ws), bare: ws === -1 };
}
function matchCommand(text, list) {
  const { token, bare } = cmdToken(text);
  const d = CMD_TOKEN.test(token) ? (list || []).find((c) => c.name === token.slice(1)) : null;
  if (!d || (!bare && !d.input)) return null;
  return d;
}

// 命令の結果: 短い 1 行は toast，長いもの・複数行はシートで読めるように
function showCommandResult(name, res) {
  const text = String((res && res.text) || "").trim();
  const bad = res && res.kind === "error";
  if (!text) { toast(bad ? tr("/{0} failed", [name]) : tr("Ran /{0}", [name])); return; }
  if (text.length <= 80 && !text.includes("\n")) { toast(text); return; }
  const s = openSheet([
    h("div", { class: "msel-head" },
      h("button", { class: "msel-x", type: "button", "aria-label": tr("Close"), html: ICONS.close, onclick: () => s.close() }),
      h("div", { class: "msel-title" }, bad ? tr("/{0}: failed", [name]) : `/${name}`),
      h("div", { class: "msel-x-pad" })),
    h("div", { class: `cmd-result${bad ? " bad" : ""}` }, text)]);
}

// 0.2.2 #16: a file dropped on the page but outside a message box would make the browser open it in place of the chat page;
// for files only, the page keeps the default from happening there (the box itself takes them).  Installed once.
const DropGuard = (() => {
  let done = false;
  const files = (e) => !!(e.dataTransfer && e.dataTransfer.types && [...e.dataTransfer.types].includes("Files"));
  function install() {
    if (done) return;
    done = true;
    // over a message box the box decides (engine 2's mid 1 of 02:32: a "none" set here after the box's "copy" would win, and the
    // browser would then send no drop to the box)
    const inBox = (e) => !!(e.target && e.target.closest && e.target.closest(".composer"));
    window.addEventListener("dragover", (e) => { if (files(e) && !inBox(e)) { e.preventDefault(); e.dataTransfer.dropEffect = "none"; } });
    window.addEventListener("drop", (e) => { if (files(e) && !inBox(e)) e.preventDefault(); });
  }
  return { install };
})();

// opts: {getSelection(), onSelect(sel), onSend(text, attachments), onStop(), isRunning(), placeholder,
//        commandSessionId（11/14: あるときだけスラッシュ命令を扱う．まだ会話の無い新規の画面では渡さない）}
// 10/30: ＋ボタンで画像やファイルを付けられる（attach.js）．付けたものは入力欄の上に並び，× で外せる．送れなかったときは残る
function Composer(opts) {
  const ta = h("textarea", { rows: 1, placeholder: opts.placeholder || tr("Describe a task or ask a question…"), enterkeyhint: "enter" });
  const chip = h("button", { class: "chip model", type: "button", onclick: () => openModelSheet(opts.getSelection(), opts.onSelect) });
  const btn = h("button", { class: "send", type: "button", "aria-label": tr("Send") });
  const plus = h("button", { class: "attach-btn", type: "button", "aria-label": tr("Attach images or files"), html: ICONS.plus });
  const strip = h("div", { class: "att-strip hidden" });
  const cmdBox = h("div", { class: "cmd-suggest hidden" }); // 11/14: 「/」で始まる間の命令の候補
  const box = h("div", { class: "composer" }, cmdBox, strip, ta, h("div", { class: "composer-row" }, plus, chip, h("div", { class: "grow" }), btn));
  const sid = opts.commandSessionId || null;
  let busy = false;
  let atts = []; // [{kind: "image" | "file", file, url}]
  let cmdOn = false;   // 入力が「/…」（空白なし）の間
  let cmdHold = null;  // 候補を押して入れた値．そのままの間は候補を閉じておく
  let cmdSel = -1;     // 11/14: キーボードの ↑↓ で選んでいる候補（-1 は選んでいない）

  function grow() {
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight, 160) + "px";
  }

  function renderAtts() {
    strip.replaceChildren(...atts.map((a) => {
      const rm = h("button", { class: "att-x", type: "button", "aria-label": tr("Remove this attachment"), html: ICONS.close, onclick: () => {
        if (a.url) URL.revokeObjectURL(a.url);
        atts = atts.filter((x) => x !== a);
        renderAtts();
        refresh();
      } });
      return a.kind === "image"
        ? h("div", { class: "att image" }, h("img", { src: a.url, alt: a.file.name || tr("image") }), rm)
        : h("div", { class: "att file" }, icon("file", "small"), h("span", { class: "att-name" }, a.file.name || tr("file")),
          h("span", { class: "muted small" }, Attach.fmtSize(a.file.size || 0)), rm);
    }));
    strip.classList.toggle("hidden", !atts.length);
  }

  // 11/4: 選んだ直後に中身を読んで手元に写しておく．Android は選んだファイルを送るときに読むと，その間に許可が切れて
  // 「The requested file could not be read…」（NotReadableError）で送れなくなることがある．とても大きいファイルは写さない
  const COPY_MAX = 64 * 1024 * 1024;
  async function readNow(file) {
    if ((file.size || 0) > COPY_MAX) return file;
    const buf = await file.arrayBuffer();
    return new File([buf], file.name || "file", { type: file.type || "", lastModified: file.lastModified || Date.now() });
  }

  async function addAtts(list) {
    busy = true;
    refresh();
    try {
      for (const x of list) {
        let file;
        try {
          file = await readNow(x.file);
        } catch (e) {
          toast(tr("Could not read {0}. Please choose it again ({1})", [x.file.name || tr("file"), e.message || e.name]));
          continue;
        }
        atts.push({ kind: x.kind, file, url: x.kind === "image" ? URL.createObjectURL(file) : null });
      }
    } finally {
      busy = false;
      renderAtts();
      refresh();
    }
  }

  function clearAtts() {
    for (const a of atts) if (a.url) URL.revokeObjectURL(a.url);
    atts = [];
    renderAtts();
  }

  let lastStopMode = null;
  let lastChipLabel = null;
  function refresh() {
    const text = ta.value.trim();
    const has = !!text || atts.length > 0;
    const running = opts.isRunning ? opts.isRunning() : false;
    const stopMode = !!(!has && running && opts.onStop);
    if (stopMode !== lastStopMode) {
      lastStopMode = stopMode;
      btn.innerHTML = ICONS[stopMode ? "stop" : "send"];
      btn.classList.toggle("stop", stopMode);
      btn.setAttribute("aria-label", stopMode ? tr("Stop") : tr("Send"));
    }
    btn.disabled = busy || (!has && !stopMode);
    plus.disabled = busy;
    const lbl = modelLabel(opts.getSelection());
    if (lbl !== lastChipLabel) {
      lastChipLabel = lbl;
      chip.textContent = lbl;
      chip.append(icon("chevron", "small"));
    }
  }

  // 11/14: 候補．前方一致で /name・説明・入力の hint．押すと「/name 」（入力を取らない命令は「/name」）が入る
  function renderCmds() {
    const v = ta.value;
    const on = !!sid && /^\/\S*$/.test(v);
    if (on && !cmdOn) commandList(sid, true).then(renderCmds, () => {}); // 打ち始めたら取り直す（取れなければ前の一覧のまま）
    cmdOn = on;
    if (!on) cmdHold = null;
    const q = v.slice(1);
    const hits = on && v !== cmdHold ? (cachedCommands(sid) || []).filter((c) => c.name.startsWith(q)) : [];
    cmdSel = -1;
    cmdBox.replaceChildren(...hits.map((c) => h("button", { class: "cmd-item", type: "button", tabindex: "-1",
      onmousedown: (e) => e.preventDefault(),   // PC: 押しても入力欄から離れない
      onclick: () => pickCmd(c) },
    h("div", { class: "cmd-line" }, h("span", { class: "cmd-name" }, `/${c.name}`),
      c.input && c.input.hint ? h("span", { class: "cmd-hint" }, c.input.hint) : null),
    c.description ? h("div", { class: "cmd-desc" }, c.description) : null)));
    cmdBox.classList.toggle("hidden", !hits.length);
  }

  function pickCmd(c) {
    ta.value = `/${c.name}${c.input ? " " : ""}`;
    cmdHold = ta.value;
    ta.focus();
    grow();
    renderCmds();
    refresh();
  }

  // 11/14: 命令なら commands/execute を呼んで true．命令でなければ false（今までどおり発言として送る）．
  // 実行中でも予約に入れずにそのまま呼ぶ（断るかどうかは dsh が決める）
  async function tryCommand(text) {
    if (!sid || !CMD_TOKEN.test(cmdToken(text).token)) return false;
    let list;
    try { list = await commandList(sid, false); } catch (e) {
      // 一覧が取れないときは，命令かもしれない行を黙って発言にしない（dsh の画面も同じ）
      throw new Error(tr("Could not read the list of commands ({0})", [errorText(e)]));
    }
    const d = matchCommand(text, list);
    if (!d) return false;
    if (atts.length && !(d.input && d.input.attachments)) { toast(tr("This command does not take attachments")); return true; }
    const parts = atts.length ? await Attach.parts(sid, atts) : [];
    const r = await Api.command(sid, text, parts);
    if (!r) { toast(tr("dsh has no /{0} command", [d.name])); commandList(sid, true).catch(() => {}); return true; }
    const res = r.result || {};
    // 失敗したときは入力欄と添付を残す（打ち直さずに直せるように．dsh の画面は添付つきの失敗のときだけ残すが，スマホでは常に残す）
    if (res.kind !== "error") { ta.value = ""; cmdHold = null; clearAtts(); grow(); renderCmds(); }
    showCommandResult(d.name, res);
    return true;
  }

  // 11/15: 送れなかった本文と添付を入力欄へ戻す．その間に別の文を打っていたら消さずに，戻す本文を先頭に置いて空行で分ける
  // （どちらの文も失わない）．戻したら true，打っていた文と並べたら "merged"
  function restore(text, back = []) {
    let how = true;
    if (text) {
      if (ta.value.trim()) { ta.value = `${text}\n\n${ta.value}`; how = "merged"; } else ta.value = text;
    }
    if (back.length) atts = [...back, ...atts];
    renderAtts();
    grow();
    renderCmds();
    refresh();
    return how;
  }

  async function act() {
    const text = ta.value.trim();
    busy = true;
    refresh();
    try {
      if ((text || atts.length) && (await tryCommand(text))) {
        // 命令として扱った（結果はもう見せた）
      } else if ((text || atts.length) && opts.optimistic) {
        // 11/15: 送る前に入力欄を空にする（仮の吹き出しは onSend が出す．Outbox）．往復を待たずに次を打てる．
        // onSend がその場で断ったとき（作業場がない等）は，本文と添付をそのまま戻す
        const sent = atts.slice();
        if (sent.length) toast(trp("Sending the attachment…", "Sending {0} attachments…", sent.length));
        ta.value = "";
        atts = [];   // 画像の URL は消さない（失敗で戻すときに使う．送れたら Outbox が消す）
        renderAtts();
        grow();
        renderCmds();
        busy = false;
        refresh();
        try {
          await opts.onSend(text, sent);
        } catch (e) {
          restore(text, sent);
          throw e;
        }
      } else if (text || atts.length) {
        if (atts.length) toast(trp("Sending the attachment…", "Sending {0} attachments…", atts.length));
        await opts.onSend(text, atts.slice());
        ta.value = "";
        clearAtts();
        grow();
        renderCmds();
      } else if (opts.onStop) {
        await opts.onStop();
      }
    } catch (e) {
      toast(tr("Could not send: {0}", [e.message || e.code]));
    } finally {
      busy = false;
      refresh();
    }
  }

  ta.addEventListener("input", () => { grow(); renderCmds(); refresh(); });
  // 11/14: keys. The command list: ↑↓ choose, Tab (or Enter where Enter sends) puts the chosen one in, Esc closes it.
  // Ctrl/⌘+Enter always sends; plain Enter sends where the settings say so (on by default with a mouse or trackpad:
  // PC, iPad with a keyboard), and Shift+Enter is then a new line. Phones keep Enter as a new line.
  function markCmd(i) {
    const items = [...cmdBox.children];
    cmdSel = items.length ? (i + items.length) % items.length : -1;
    items.forEach((b, k) => { b.classList.toggle("on", k === cmdSel); if (k === cmdSel) b.scrollIntoView({ block: "nearest" }); });
  }
  ta.addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    const sends = typeof Prefs !== "undefined" && Prefs.enterSends();
    if (!cmdBox.classList.contains("hidden") && cmdBox.children.length) {
      const hits = cachedCommands(sid) || [];
      const shown = hits.filter((c) => c.name.startsWith(ta.value.slice(1)));
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); markCmd(cmdSel + (e.key === "ArrowDown" ? 1 : cmdSel < 0 ? 0 : -1)); return; }
      if (e.key === "Escape") { e.preventDefault(); cmdHold = ta.value; renderCmds(); return; }
      const exact = cmdSel < 0 && shown.some((c) => `/${c.name}` === ta.value && !c.input);
      if ((e.key === "Tab" && !e.shiftKey) || (e.key === "Enter" && sends && !e.shiftKey && !e.ctrlKey && !e.metaKey && !exact)) {
        const c = shown[Math.max(0, cmdSel)];
        if (c) { e.preventDefault(); pickCmd(c); return; }
      }
    }
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); act(); return; }
    if (e.key === "Enter" && sends && !e.shiftKey && !e.altKey) { e.preventDefault(); act(); }
  });
  btn.addEventListener("click", act);
  plus.addEventListener("click", () => Attach.openSheetFor(addAtts));
  // 0.2.2 #16 (12/16 engine 3; the author's answers 02:3x): Ctrl/⌘+V and drag & drop put copied or dropped files in the strip
  // above the box, as the + sheet does (images as images, other files as files).  A copy that carries text pastes the text only,
  // as before (the author's decision: Word, Excel and web pages put a picture of the text on the clipboard too).
  const filesIn = (dt) => (dt && dt.files ? [...dt.files].filter((f) => f && (f.size > 0 || f.type)) : []);
  // GH #27 polish: prefer clipboardData.items (kind === "file") with fallback to clipboardData.files,
  // and give unnamed or default "image.png" clipboard images unique names so multiple screenshots do not collide.
  const imgExtOf = (type) => {
    const m = /^image\/([a-z0-9.+-]+)/i.exec(String(type || ""));
    if (!m) return "png";
    const sub = m[1].toLowerCase().replace(/^x-/, "");
    return sub === "jpeg" ? "jpg" : sub === "svg+xml" ? "svg" : sub.replace(/[^a-z0-9]/g, "") || "png";
  };
  let pasteSeq = 0;
  const renamePastedImage = (file) => {
    if (!file || !Attach.isImage(file)) return file;
    const raw = String(file.name || "").trim();
    if (raw && raw.toLowerCase() !== "image.png") return file;
    pasteSeq += 1;
    const name = `paste-${Date.now()}-${pasteSeq}.${imgExtOf(file.type)}`;
    return new File([file], name, { type: file.type || "image/png", lastModified: file.lastModified || Date.now() });
  };
  const pasteFilesIn = (dt) => {
    if (!dt) return [];
    const fromItems = dt.items
      ? [...dt.items]
          .filter((it) => it && it.kind === "file")
          .map((it) => (typeof it.getAsFile === "function" ? it.getAsFile() : null))
          .filter((f) => f && (f.size > 0 || f.type))
      : [];
    return (fromItems.length ? fromItems : filesIn(dt)).map(renamePastedImage);
  };
  const asAtts = (files) => files.map((file) => ({ file, kind: Attach.isImage(file) ? "image" : "file" }));
  const carriesFiles = (dt) => !!(dt && dt.types && [...dt.types].includes("Files"));
  ta.addEventListener("paste", (e) => {
    const dt = e.clipboardData;
    if (!dt || busy || (dt.getData("text/plain") || "").length) return;
    const files = pasteFilesIn(dt);
    if (!files.length) return;
    e.preventDefault();
    addAtts(asAtts(files));
  });
  let dragDepth = 0;
  box.addEventListener("dragenter", (e) => { if (!carriesFiles(e.dataTransfer)) return; e.preventDefault(); dragDepth += 1; box.classList.add("drop-on"); });
  box.addEventListener("dragover", (e) => { if (!carriesFiles(e.dataTransfer)) return; e.preventDefault(); e.stopPropagation(); e.dataTransfer.dropEffect = busy ? "none" : "copy"; });
  box.addEventListener("dragleave", () => { dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) box.classList.remove("drop-on"); });
  box.addEventListener("drop", (e) => {
    if (!carriesFiles(e.dataTransfer)) return;
    e.preventDefault();
    e.stopPropagation();
    dragDepth = 0;
    box.classList.remove("drop-on");
    const files = filesIn(e.dataTransfer);
    if (files.length && !busy) addAtts(asAtts(files));
  });
  DropGuard.install();
  if (sid) commandList(sid, true).catch(() => {}); // 11/14: 会話を開いたときに一覧を取っておく
  // 12/02（案 B の 4）: 札に pack の名前が出るので，動いている Strata の pack が替わったら（Sync-S → Sync-L）読み込み直さずに書き直す．
  // 書き直すのは名前が変わった時だけ（中継の答えは 1〜3 秒ごと）．札がページから外れたら聞くのをやめる
  let packShown = packLabel();
  let attached = false;
  const offPack = Store.on((topic) => {
    if (topic !== "strata") return;
    if (chip.isConnected) attached = true;
    else if (attached) { offPack(); return; }
    const p = packLabel();
    if (p !== packShown) { packShown = p; refresh(); }
  });
  refresh();
  return { el: box, refresh, restore, focus: () => ta.focus(), textarea: ta };
}

// --- 11/15: 送った発言をすぐ見せる（作者の指摘：送信ボタンを押してから送られるまでに遅れを感じる）---
// 押した瞬間に入力欄を空にし，発言を「仮の吹き出し」として会話のいちばん下に出す．本物（session/follow の user/message）が
// 届いたら仮を外して本物に入れ替える．エージェントが動いていて「次に送る」の帯に入ったら，仮を外して帯に任せる．
// 送れなかったら仮を外し，本文と添付を入力欄へ戻す（view-chat.js・view-list.js）．
// Outbox は送る順番を会話ごとに 1 列に並べる（前の送信が終わってから次を送る．連打しても dsh に届く順が押した順になる）．
// 鍵: 会話の ID．新しい会話の画面では，会話ができるまで仮の鍵（"new:…"）で持ち，できたら rekey で会話の ID に移す．
// entry: {id, key, text, atts, n（添付の数）, state: "sending" | "sent" | "failed" | "done", error, floor（これより後の seq の
// user/message だけを本物と見る．null は時刻で見る）, at, sentAt, inboxSeen（作った時に帯にあった ID）}
const Outbox = (() => {
  const entries = [];
  const chains = new Map(); // key -> 前の送信の Promise（失敗しても次へ進む）
  const subs = new Set();
  let seq = 0;
  const emit = (entry, what) => { for (const f of [...subs]) { try { f(entry, what); } catch (e) { console.error(e); } } };

  // run: 実際に送る関数（Promise）．前の送信が終わってから呼ぶ
  function send(key, text, atts, run, extra = {}) {
    const entry = { id: ++seq, key, text, atts: atts || [], n: (atts || []).length, state: "sending", error: null, at: Date.now(), sentAt: null, ...extra };
    entries.push(entry);
    const prev = chains.get(key) || Promise.resolve();
    const p = prev.then(() => (entry.state === "done" ? null : run(entry))).then(() => {
      if (entry.state === "sending") entry.state = "sent";
      entry.sentAt = Date.now();
      for (const a of entry.atts) if (a.url) URL.revokeObjectURL(a.url);
      emit(entry, "sent");
    }, (e) => {
      entry.state = "failed";
      entry.error = e;
      toast(tr("Could not send: {0}", [(e && (e.message || e.code)) || ""]));
      emit(entry, "failed");
    });
    chains.set(key, p.catch(() => {}));
    emit(entry, "added");
    return entry;
  }

  // 仮の吹き出しの役目が終わった（本物が届いた・帯に入った・失敗を戻した・見えないまま時間が過ぎた）
  function done(entry, why) {
    if (entry.state === "done") return;
    entry.state = "done";
    entry.doneBy = why;
    const i = entries.indexOf(entry);
    if (i >= 0) entries.splice(i, 1);
    emit(entry, "done");
  }

  function rekey(from, to) {
    for (const e of entries) if (e.key === from) e.key = to;
    if (chains.has(from)) { chains.set(to, chains.get(from)); chains.delete(from); }
    emit(null, "rekey");
  }

  return {
    send, done, rekey,
    list: (key) => entries.filter((e) => e.key === key),
    on: (f) => { subs.add(f); return () => subs.delete(f); },
  };
})();

// 仮の吹き出し（本物の .msg.user と同じ形．少し薄く，下に「送信中」）
function pendingBubble(entry) {
  const text = entry.text || "";
  return h("div", { class: "msg user pending", "data-outbox": String(entry.id) },
    text.trim() ? h("div", { class: "bubble" }, text) : null,
    entry.n ? h("div", { class: "pending-att muted small" }, trp("{0} attachment", "{0} attachments", entry.n)) : null,
    h("div", { class: "pending-note muted small" }, tr("Sending…")));
}

// 11/10: 本人のスクショ（Claude のアプリの「モデルを選択」「エフォート」）の形に: 名前と 1 行の説明の一覧，選んでいるものに
// チェック，その下に「エフォート」の行（押すと別の画面で選び，＜ で戻る）．説明は使いどころまで．おすすめの印や注意書きは付けない（本人）．一覧は tail skip の順位ごとの 4 つ（strata-r7〜r4）．前からの入口
// （strata・strata-vision．中身は起動時の R＝いまは 7）は出さない（本人）．
// 説明は Claude のアプリの文そのまま（本人）: 精度の高い順に Fable・Opus・Sonnet・Haiku の文を R7・R6・R5・R4 に
const MODEL_NOTES = () => ({
  // 11/15 本人: R10 は前の R6 の文，R7 は前の R5 の文，R4 はそのまま（R6・R5 は一覧に出さないが，古い会話の名前のために残す）
  "strata-r10": tr("From complex work to everyday tasks"),
  "strata-r7": tr("Most efficient for simple tasks"),
  "strata-r6": tr("From complex work to everyday tasks"),
  "strata-r5": tr("Most efficient for simple tasks"),
  "strata-r4": tr("Best for quick answers"),
});
const EFFORT_NAMES = () => ({ off: tr("Off"), none: tr("Off"), low: tr("Low"), medium: tr("Medium"), high: tr("High") });
const effortName = (e) => { const n = EFFORT_NAMES(); return (e && (n[String(e.id).toLowerCase()] || n[String(e.name).toLowerCase()] || e.name)) || "—"; };
const rankOf = (m) => { const r = /^strata-r(\d+)$/.exec(m.id); return r ? Number(r[1]) : null; };

// picking a model calls onSelect({provider, model, reasoningEffort}) with the effort kept when the new model has it
function openModelSheet(current, onSelect) {
  const cat = Store.S.catalog;
  if (!cat) return toast(tr("The model list has not loaded yet"));
  const all = [];
  for (const g of cat.groups.filter((x) => allowedProviders().includes(x.id))) for (const m of g.models) all.push({ g, m });
  const isCur = (x) => !!current && current.provider === x.g.id && current.model === x.m.id;
  const cur = all.find(isCur) || null;
  const curM = cur && cur.m;
  const efforts = packEfforts((curM && curM.reasoning && curM.reasoning.efforts) || []);   // 12/18: the pack's efforts
  const curEff = current && (current.reasoningEffort || (curM && curM.reasoning && curM.reasoning.defaultEffort));
  // 旧の 2 つ（strata・strata-vision）は出さない（本人）．11/15: R4・R7・R10 だけ（R5・R6 を選んでいる古い会話は入力欄の名前で出る）
  const shown = all.filter((x) => shownR().includes(rankOf(x.m)))
    .sort((a, b) => (rankOf(b.m) ?? -1) - (rankOf(a.m) ?? -1));
  const tags = new Map(); // r -> the place for the "recommended" mark (filled when /m/spec answers)
  const packRow = shownPackRow();   // 12/08: Melc's own recommended R when the pack shown is Melc
  const reasonEl = h("div", { class: "msel-foot muted" }, Spec.reason(packRow));
  if (!Spec.v) Spec.load().then((v) => {
    if (!v) return;
    for (const [r, el] of tags) el.replaceChildren(...(Spec.rec(packRow) === r ? [recTag()] : []));
    reasonEl.textContent = Spec.reason(packRow);
  });
  const pickModel = (x) => {
    const effs = packEfforts((x.m.reasoning && x.m.reasoning.efforts) || []);   // 12/18: an effort the pack lacks is not kept
    const eff = curEff && effs.some((e) => e.id === curEff) ? curEff : null;
    close();
    NewEffort.remember(eff);   // 12/09 (fix 2): the effort of the session now, for the next new session
    onSelect({ provider: x.g.id, model: x.m.id, ...(eff ? { reasoningEffort: eff } : {}) });
  };
  const item = (x) => {
    const r = rankOf(x.m);
    const title = fullModelName(r);
    const note = MODEL_NOTES()[x.m.id] || "";
    const tag = h("span", { class: "model-tags" }, Spec.v && Spec.rec(packRow) === r ? recTag() : null);
    tags.set(r, tag);
    return h("button", { class: `msel-item${isCur(x) ? " current" : ""}`, type: "button", onclick: () => pickModel(x) },
      h("div", { class: "msel-text" }, h("div", { class: "msel-name" }, title, tag), h("div", { class: "msel-note" }, note)),
      isCur(x) ? h("span", { class: "msel-check", html: ICONS.check }) : null);
  };
  const effName = packEffortName(efforts.find((e) => e.id === packEffortId(curEff)));
  const s = openSheet([
    h("div", { class: "msel-head" },
      h("button", { class: "msel-x", type: "button", "aria-label": tr("Close"), html: ICONS.close, onclick: () => close() }),
      h("div", { class: "msel-title" }, tr("Choose a model")),
      h("div", { class: "msel-x-pad" })),
    h("div", { class: "msel-group" }, shown.map(item)),
    reasonEl,
    efforts.length
      ? h("button", { class: "msel-effort", type: "button", onclick: () => { s.close(true); openEffortSheet(current, curM, curEff, onSelect); } },
        h("span", { class: "msel-effort-label" }, tr("Effort")),
        h("span", { class: "msel-effort-val" }, effName),
        h("span", { class: "msel-chev", html: ICONS.chevron }))
      : null,
    // 0.3.1 P2-4: direct 1-click entry to v2 model download / management sheet right inside the model selector
    typeof openStrataSheet === "function"
      ? h("button", { class: "msel-effort msel-manage", type: "button", "data-manage-models": "1", onclick: () => { s.close(true); openStrataSheet(); } },
        h("span", { class: "msel-effort-label with-icon-inline" }, icon("download", "small"), tr("Add / Manage models")),
        h("span", { class: "msel-chev", html: ICONS.chevron }))
      : null]);
  function close() { s.close(); }
}

// the effort sheet the model sheet's last row opens: the current model's efforts by name, a check on the one in use; ← goes
// back to the model sheet
function openEffortSheet(current, m, curEff, onSelect) {
  const efforts = packEfforts((m && m.reasoning && m.reasoning.efforts) || []);   // 12/18: Balt-M's sheet has no Off
  const s = openSheet([
    h("div", { class: "msel-head" },
      h("button", { class: "msel-x", type: "button", "aria-label": tr("Back"), html: ICONS.back,
        onclick: () => { s.close(true); openModelSheet(current, onSelect); } }),
      h("div", { class: "msel-title" }, tr("Effort")),
      h("div", { class: "msel-x-pad" })),
    h("div", { class: "msel-group" }, efforts.map((e) => {
      const on = e.id === packEffortId(curEff);   // c (the owner 10:07): an old Off is marked as Low
      return h("button", { class: `msel-item${on ? " current" : ""}`, type: "button",
        onclick: () => { s.close(); NewEffort.remember(e.id); onSelect({ provider: current.provider, model: current.model, reasoningEffort: e.id }); } },   // 12/09 (fix 2)
      h("div", { class: "msel-text" }, h("div", { class: "msel-name" }, packEffortName(e))),
      on ? h("span", { class: "msel-check", html: ICONS.check }) : null);
    }))]);
}
