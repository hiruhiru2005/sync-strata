// Strata on this page: the state pill, the sheet that starts and stops it (11/15: and picks, downloads and switches models), the token count beside "考え中", and the
// speed shown under each message. The numbers come from the relay (server.mjs), which reads Strata's /metrics.
"use strict";

const fmtN = (n) => I18n.num(n);

function strataJobRunning() {
  const st = Store.S.strata;
  return !!(st && st.job && !st.job.endedAt);
}

// 0.2.0（12/02 本人の頼み 1・2．1 の読み込み中は本人の選び A4）: 読み込み中・考え中・書き込み中の数（tok・tok/s・%）を，1 秒に 1 回ではなく
// 毎コマ（最短 SyncFps.fxMs＝15 ms．飾りの時計 fx.js と同じコマの区切り）に動かす．エンジンと中継に聞く回数は前と同じ（中継が 1 秒に 1 回
// エンジンの /metrics を読み，画面が 1 秒に 1 回中継を読む）．2 つの読みの間は，画面が測った速さで先へ進める:
//  - 読み込み中: 読んだ位置（stage_tokens）を，その速さ（stage_tok_s）で時計に合わせて進める（読む総数は超えない）．
//  - 考え中・書き込み中: 同じ形で，開いている会話の返事の流れが届いたコマの時刻までだけ進める（流れが止まれば数も止まる）．
//    中継がまだその段を知らない間（中継の段は最大 2 秒遅れる）は，流れで届いた片の数．
//  - 次の読みが来たら直す: 前へはすぐ．後ろへは戻さず（数が戻ると壊れて見える），読みの線が追いつくまで止める．
//  - 先へ進めるのは最後の読みから CAP_S 秒まで（中継が止まっても走り続けない）．書き換えるのは文字が変わった時の textContent だけ．
// 段そのもの（stageOf）: 開いている会話では，考え中・書き込み中は返事の流れで決める（流れは中継より先に届く．中継の段は 0〜2 秒遅れる）．
// 中継から使うのは「読み込み中」（流れの無い段）だけで，しかもこの返事が始まった後に測った物に限る（12/02 の試しで，前の返事の古い
// 「考え中」「書き込み中」を次の返事の物と取り違えた）．数も，この返事が始まった後に測った物だけを使う．1 つの返事の中で段は前へだけ進む
// （読み込み中 → 考え中 → 書き込み中）．段が変わると document に "sync-stage" を出す（一覧の行がすぐ合わせる）．
// 測った時刻: 中継の at（中継の時計）．同じ PC なら時計は同じなので，届いた時刻との差がそのまま古さ．差が数秒より大きい時（時計の違う機器）
// だけ，差の最小を時計の違いとみなす．
// 12/02 案 B（修正対象 2．管理 21:15．本人の試用で見つけた）: 読み込み中は，エンジンが長い頼みを塊（8,192 語．3〜5 秒．SSD から読む時はもっと）
// ごとに読み，読んだ位置は塊が終わった時にだけ進む．その間も中継は 1 秒ごとに同じ位置を新しい時刻で返すので，前の形は毎秒そこから数え直して
// 「後ろへは戻さない」に当たり，次の塊まで止まって終わりに跳んでいた．tok/s（段の平均）も塊を待つ間に下がって塊の終わりで跳ね上がっていた．
// 読み込み中だけ次のように変える（考え中・書き込み中は前のまま．中継とエンジンに聞く回数も前のまま）:
//  - 同じ位置の答え: 起点（位置と測った時刻）を据え置き，中継がまだ答えていることだけを覚える．
//  - 数は起点から塊の速さ（位置が進んだ幅÷間の時間の平均）で進め，次の塊の終わり（前に進んだ幅）の手前で緩めて越えない．
//    幅が分からない間は前と同じく CAP_S 秒分まで．中継の最後の答えから CAP_S 秒で止まる（中継が止まったら走り続けない）．総数は越えない．
//  - 新しい位置が来たら，いま見えている数から新しい線へ滑らかに移る（遅れていれば遅れの大きさに応じて GLIDE_MIN_MS〜GLIDE_MAX_MS で
//    追いつき，進み過ぎていれば速さの SLOW_FRAC 以上を保って線が追いつくのを待つ）．跳ばず，戻らない．
//  - tok/s はエンジンの段の平均を位置が進んだ時にだけ取り，RATE_MS で新しい値へ移す（塊を待つ間の下がりは使わない）．
// 12/02 23:4x（組み直しの後の Edge の試し．UI 4 の筋書き＝エンジンの一歩が中継の 1 秒より短い形で，数がエンジンより遅れ過ぎた）:
//  - 塊の終わりの手前で緩めるのは，一歩進んだ後の位置で同じ答えが続けて 2 回以上返った時（本当に塊を待っている時．その時から．
//    以後その頼みの間はずっと）だけ．読み始めの位置（エンジンの用意の間とどまる）は数えない．それ以外は前と同じく，速さで最後の答えから
//    CAP_S 秒まで進める．
//  - 緩める区間も速さの MIN_FRAC より遅くはしない（塊の終わりに着いたらそこで止まる）．
//  - 塊でない時の速さは前と同じくエンジンの段の平均（1 秒ごとに見える位置は 1 歩と 2 歩の間で揺れるので，その幅からは取らない）．
//  - 追いつく時間は遅れの大きさに応じて（読みの 1 秒分の遅れで 0.125 秒．0.15〜0.6 秒）．総数での頭打ちは追いつきを足した後に掛ける．
// 12/03 00:4x（1202c の組み直しの後の Edge の試し．塊の筋書き・スマホで 317 ms・834 ms 止まった）: ページが中継に聞く時刻と中継の更新が
// 重なると，前と同じ答え（同じ at）が返ってその回は数えられず，塊の間に同じ位置の答えが 1 回しか数えられないことがあった．塊とみなせず，
// 塊でない時の「測った時刻から CAP_S 秒分」の頭打ちで止まっていた．次のように替える:
//  - 塊の見分けは答えの回数でなく，同じ位置が続いた時間（最後の答え − 測った時刻 ≥ STALL_MS）で．
//  - 塊でない時の頭打ちは「最後の答えから CAP_S 秒」（中継が止まった時の安全）と「測った時刻から CAP_S 秒分か一歩の幅の 2 倍の大きい方」．
//    一歩が中継の 1 秒より短い形は前と同じ（CAP_S 秒分の方が大きい）．塊は，まだ塊とみなす前でも一歩の 2 倍まで進む．
//  - 「最後の答えから CAP_S 秒」で止まった後に同じ位置の答えが来たら，止まっていた所から追いついて進む（跳ばない）．止まっていない時は
//    前と同じ（追いつきはそのまま）．
const StageLive = (() => {
  const ORDER = { reading: 1, thinking: 2, writing: 3 };
  const CAP_S = 3.2;        // the relay's answer can be 2 s old when it arrives and the next comes a second later
  // reading: a new position's line is met in GLIDE_PER_S ms for each second of reading the shown count is behind it (GLIDE_MIN_MS..GLIDE_MAX_MS):
  // a small lag goes at once, a whole chunk counts up in 0.6 s (12/02 23:5x: a fixed 0.6 / 0.4 s kept the count a step behind the Edge run's bound)
  const GLIDE_MIN_MS = 150;
  const GLIDE_MAX_MS = 600;
  // (12/03 00:0x: the page that reads the relay just before its tick gets answers a second old, and the reading's first second has no pace:
  // 250 and 150 lagged behind the Edge run's bound; 100 moved more than 250 tokens in a 240 Hz frame.  At most about 17x the pace for a moment)
  const GLIDE_PER_S = 125;
  const SLOW_FRAC = 0.2;    // reading: ahead of a new position's line, the count keeps at least this share of the pace
  const SOFT_FRAC = 0.85;   // reading: the count runs at the pace up to this share of a chunk past the position, then eases to the chunk's end
  const MIN_FRAC = 0.1;     // reading: ... easing no slower than this share of the pace, and stopping at the chunk's end
  // reading: the same position this long (its last answer since it was measured): the engine reads in chunks longer than the relay's second
  // (12/03: by time, not by the answers counted - an answer asked just before the relay's tick is the one before and is not counted)
  const STALL_MS = 1500;
  const RATE_MS = 200;      // reading / generating: the tok/s moves to a new value in this long (12/26: 600 when it came once a second)
  const STREAM_LIVE_MS = 350;   // brief SSE burst grace so the counter glides smoothly between chunk bursts
  const FRESH_MS = 300;     // a measurement this much before the answer began still counts as its own (the clocks' and the trips' slack)
  const FRAME_MS = typeof SyncFps !== "undefined" ? SyncFps.fxMs : 15;
  const lags = [];          // (Date.now() at the arrival - st.at) of the last 20 answers: for a device whose clock is not the relay's
  let meas = null;          // the last reading: {chat, stage, tok, rate, pace, total, tm (performance.now() of when it was measured), at, run}
  let snapTm = -Infinity;   // when the relay's latest answer was measured (this page's clock)
  let runSeq = 0;           // a reading lower than the one before (same chat, same stage) is another request
  const hints = new Map();  // chat -> this page's answer in progress: {attempt, t0 (when it began), phase, n, last, top}
  const shown = new Map();  // chat -> {key, tok}: the last count shown (it does not go back within one key)
  const binds = new Set();  // {node, fn, born}: the texts moved every frame
  let raf = 0;
  let slot = -1;
  let frameT = null;        // the frame's time while the texts are made (one time for all of them)
  let memo = new Map();     // chat -> {t, v}
  let noted = false;
  const tNow = () => (frameT != null ? frameT : performance.now());

  function notify() {
    if (noted) return;
    noted = true;
    queueMicrotask(() => { noted = false; document.dispatchEvent(new Event("sync-stage")); });
  }

  function onStrata() {
    const st = Store.S.strata;
    const now = performance.now();
    const wall = Date.now();
    let wait = 0;
    if (st && st.online && typeof st.age_ms === "number" && Number.isFinite(st.age_ms)) {
      wait = Math.max(0, Math.min(st.age_ms, 10000));
    } else if (st && st.online && typeof st.at === "number") {
      const raw = wall - st.at;
      lags.push(raw);
      if (lags.length > 20) lags.shift();
      wait = raw >= -500 && raw <= 3000 ? Math.max(0, raw) : Math.max(0, raw - Math.min(...lags));
    }
    snapTm = now - wait;
    if (st && st.online && st.chat && st.stage && typeof st.stage_tokens === "number"
        && (!meas || meas.at !== st.at || meas.chat !== st.chat || meas.stage !== st.stage)
        && !(meas && meas.at > st.at && meas.at - st.at < 5000)) {   // 12/26: not an older look that came later
      const same = !!meas && meas.chat === st.chat && meas.stage === st.stage;
      if (same && st.stage_tokens < meas.tok) runSeq++;
      const rate = typeof st.stage_tok_s === "number" && st.stage_tok_s > 0 ? st.stage_tok_s : null;
      let total = null;
      if (st.stage === "reading") {
        const fromPct = st.read_pct > 0 && st.stage_tokens > 0 ? (st.stage_tokens * 100) / st.read_pct : null;
        total = st.prompt_total > 0 && (fromPct == null || Math.abs((100 * st.stage_tokens) / st.prompt_total - st.read_pct) < 0.2)
          ? st.prompt_total : fromPct;
      }
      const prev = same && st.stage === "reading" && meas.run === runSeq ? meas : null;   // this request's reading before
      if (prev && st.stage_tokens === prev.tok) {
        // 12/02 案 B: the same position again (the engine is inside a chunk): the anchor stays; only that the relay still answers is noted
        prev.at = st.at;
        // 12/03: the line held CAP_S after the relay's last answer (it was away) moves on with this answer: what is shown goes on from
        // where it stood and glides onto the line (no jump).  With no hold the line does not move here and the glide is left as it is
        const shownNow = readingAt(prev, now);
        const lineWas = readingLine(prev, now);
        prev.seen = Math.max(prev.seen, now - wait);
        const lineNow = readingLine(prev, now);
        if (lineNow - lineWas > 1) prev.glide = glideOf(shownNow - lineNow, prev.pace, now);
        prev.repeats = (prev.repeats || 0) + 1;
        // the same position again and again after a step (not the reading's first position, which holds while the engine gets ready):
        // the engine reads in chunks longer than the relay's second - from now on ease to the chunk's end (only if the count is not past
        // where the easing begins: the count never goes down)
        if (!prev.chunky && prev.step > 0 && prev.seen - prev.tm >= STALL_MS && readingX(prev, now) <= SOFT_FRAC * prev.step) prev.chunky = true;
        if (prev.total == null) prev.total = total;
      } else if (st.stage === "reading") {
        const tm = now - wait;
        const m = { chat: st.chat, stage: st.stage, tok: st.stage_tokens, total, tm, seen: tm, at: st.at, run: runSeq,
          rate: rate || (prev ? prev.rate : null), pace: null, step: prev ? st.stage_tokens - prev.tok : null, glide: null, rateFrom: null,
          repeats: 0, chunky: !!(prev && prev.chunky) };      // once seen in chunks, this request stays so
        m.pace = m.rate;
        if (prev) {
          // the chunks' pace (the step over the time between the two positions), averaged with the one before, within half and twice the mean.
          // Used in chunks only; otherwise the engine's mean as before (the steps seen once a second jump between one and two steps)
          const dt = (tm - prev.tm) / 1000;
          const r = dt > 0.05 ? m.step / dt : null;
          let p = r == null ? prev.stepPace || m.rate : prev.stepPace ? (prev.stepPace + r) / 2 : r;
          if (p && m.rate) p = Math.min(2 * m.rate, Math.max(0.5 * m.rate, p));
          m.stepPace = p || null;
          m.pace = m.chunky ? m.stepPace : m.rate;
          // what is shown now glides onto the new line (no jump); the tok/s too
          m.glide = glideOf(readingAt(prev, now) - readingLine(m, now), m.pace, now);
          const r0 = rateAt(prev, now);
          if (r0 != null && m.rate != null && r0 !== m.rate) m.rateFrom = { v: r0, t0: now };
        }
        meas = m;
      } else {
        const tm = now - wait;
        const prevGen = same && meas.run === runSeq ? meas : null;
        const hint = hints.get(st.chat);
        // 12/26 engine 3 (the owner: not the number shown at the end): the tok/s shown is the whole reply's mean (thinking and writing: tok_mean),
        // as the line under the finished message; the count moves at the stage's own pace.  An older relay: the stage's mean, as before
        const mean = typeof st.tok_mean === "number" && st.tok_mean > 0 ? st.tok_mean : null;
        const pace = rate || (typeof st.tok_s === "number" && st.tok_s > 0 ? st.tok_s : (prevGen ? prevGen.pace : null));
        const m = { chat: st.chat, stage: st.stage, tok: st.stage_tokens, rate: mean || rate || (prevGen ? prevGen.rate : null),
          total, tm, at: st.at, run: runSeq, pace, glide: null, rateFrom: null,
          advancing: !!(prevGen && st.stage_tokens > prevGen.tok),
          hintN: hint && hint.phase === st.stage ? hint.n : null };
        if (prevGen) {
          const shownNow = genAt(prevGen, now, hint);
          const lineNow = genLine(m, now, hint);
          m.glide = glideOf(shownNow - lineNow, m.pace, now);
          const r0 = rateAt(prevGen, now);
          if (r0 != null && m.rate != null && r0 !== m.rate) m.rateFrom = { v: r0, t0: now };
        }
        meas = m;
      }
    }
    memo = new Map();
    kick();
  }

  // 12/02 案 B: reading.  The line from the anchor: at the pace, until CAP_S after the relay's last answer (and at most CAP_S of the pace,
  // as before); when the engine reads in chunks (chunky), up to the next chunk's end instead (eased past SOFT_FRAC of it, no slower than
  // MIN_FRAC of the pace, stopping there); never past the total
  // what is shown glides onto a line it is off by off (shown - line): behind, in GLIDE_PER_S ms for each second of reading (GLIDE_MIN_MS..
  // GLIDE_MAX_MS); ahead, keeping at least SLOW_FRAC of the pace until the line catches up; on the line, no glide
  function glideOf(off, pace, now) {
    if (off < 0) return { off, t0: now, ms: pace ? Math.min(GLIDE_MAX_MS, Math.max(GLIDE_MIN_MS, (-off / pace) * GLIDE_PER_S)) : GLIDE_MIN_MS };
    if (off > 0) return { off, t0: now, ms: pace ? Math.max(GLIDE_MIN_MS, (2000 * off) / ((1 - SLOW_FRAC) * pace)) : GLIDE_MIN_MS };
    return null;
  }
  function soft(x, s) {
    const a = SOFT_FRAC * s;
    if (x <= a) return x;
    return Math.min(s, Math.max(a + (s - a) * (1 - Math.exp(-(x - a) / (s - a))), a + MIN_FRAC * (x - a)));
  }
  const readingX = (m, t) => (m.pace ? m.pace * Math.max(0, (Math.min(t, m.seen + CAP_S * 1000) - m.tm) / 1000) : 0);
  function readingLine(m, t) {          // (not yet held at the total: the glide below is added first)
    const x = readingX(m, t);
    // not in chunks: until CAP_S after the relay's last answer (x above) and at most CAP_S of the pace or two steps, whichever is more
    // (12/03: CAP_S of the pace alone stopped the count in a chunk not yet seen as one; steps shorter than the relay's second as before)
    return m.tok + (m.chunky && m.step > 0 ? soft(x, m.step) : Math.min(x, Math.max(m.step > 0 ? 2 * m.step : 0, m.pace ? m.pace * CAP_S : 0)));
  }
  // ... and the count shown: the line, plus what is left of the glide from the count shown when this position came, then held at the total
  // (12/02 23:5x: held after the glide, not before - a glide's last bit below the total kept the count a token short of it for its rest)
  function readingAt(m, t) {
    let v = readingLine(m, t);
    const g = m.glide;
    if (g) {
      const u = (t - g.t0) / g.ms;
      if (u < 1) v += g.off * (1 - Math.max(0, u)) ** 2;
    }
    return m.total ? Math.min(v, m.total) : v;
  }
  function genLine(m, t, hint) {
    // thinking / writing: smooth 60fps progression while SSE chunks arrive (with brief burst grace)
    // or while server-side stage_tokens is actively advancing (e.g. buffered tool-call tokens).
    let upto = t;
    if (hint && hint.phase === m.stage && !m.advancing) {
      upto = Math.min(t, Math.max(hint.last + STREAM_LIVE_MS, m.tm));
    }
    let v = m.tok + (m.pace ? m.pace * Math.min(CAP_S, Math.max(0, (upto - m.tm) / 1000)) : 0);
    if (!m.pace && hint && hint.phase === m.stage && m.hintN != null) {
      v = Math.max(v, m.tok + Math.max(0, hint.n - m.hintN));
    }
    return m.total ? Math.min(v, m.total) : v;
  }
  function genAt(m, t, hint) {
    let v = genLine(m, t, hint);
    const g = m.glide;
    if (g) {
      const u = (t - g.t0) / g.ms;
      if (u < 1) v += g.off * (1 - Math.max(0, u)) ** 2;
    }
    return m.total ? Math.min(v, m.total) : v;
  }
  function rateAt(m, t) {
    const f = m.rateFrom;
    if (!f || m.rate == null) return m.rate;
    const u = (t - f.t0) / RATE_MS;
    if (u >= 1) return m.rate;
    const e = u <= 0 ? 0 : u * u * (3 - 2 * u);
    return f.v + (m.rate - f.v) * e;
  }

  // measured after this answer began (null hint: a chat not open here - all of the relay's answers count)
  const ownTime = (tm, hint) => !hint || tm >= hint.t0 - FRESH_MS;

  // the stage shown for one chat: "reading" | "thinking" | "writing" | null (none known, or an older relay without stages)
  function stageOf(chat) {
    const st = Store.S.strata;
    if (!st || !st.online || !Object.prototype.hasOwnProperty.call(st, "chat")) return null;
    let s = st.chat === chat ? st.stage || null : null;
    const hint = hints.get(chat);
    if (!hint) return s;
    // an answer that has ended: its last stage and count stay (they do not run on) until the relay has an answer measured after the end
    // (strictly after: one measured just before it still says "writing" and would run the count on)
    if (hint.ended) {
      if (snapTm >= hint.ended + 100 || performance.now() - hint.ended > 5000) { hints.delete(chat); shown.delete(chat); notify(); return s; }
      return hint.top;
    }
    // 0.3.0-beta.2 Patch Set 13: prevent stale previous-turn (or premature) relay "writing" from latching
    // hint.top="writing" while reasoning-delta is streaming (which mismatched meas.stage==="thinking" -> blank "書き込み中").
    const freshPoll = typeof st.at === "number" ? st.at !== hint.startAt : true;
    const afterBegin = snapTm > hint.t0;
    const afterLastChunk = !hint.last || snapTm >= hint.last;
    if (hint.relayWriting && hint.phase !== "writing" && s === "thinking" && freshPoll && (afterBegin || hint.seeded)) {
      hint.relayWriting = false;
      hint.top = "thinking";
      notify();
    }
    let relayStage = null;
    if (s === "reading" && ownTime(snapTm, hint)) {
      relayStage = "reading";
    } else if (s === "writing" && hint.top && ORDER[s] > ORDER[hint.top] && freshPoll && afterBegin && afterLastChunk) {
      relayStage = "writing";
    }
    s = relayStage;
    if (hint.phase && (!s || ORDER[hint.phase] >= ORDER[s])) s = hint.phase;
    if (hint.top && (!s || ORDER[s] < ORDER[hint.top])) s = hint.top;   // never back within one answer
    if (s && s !== hint.top) {
      hint.relayWriting = (s === "writing" && hint.phase !== "writing");
      hint.top = s;
      notify();
    }
    return s;
  }

  // {stage, tok, rate, pct} for one chat now (null: no stage)
  function view(chat) {
    const t = tNow();
    const hit = memo.get(chat);
    if (hit && hit.t === t) return hit.v;
    const stage = stageOf(chat);
    const done = hints.get(chat);
    if (done && done.ended && done.frozen && stage === done.top) { memo.set(chat, { t, v: done.frozen }); return done.frozen; }   // as it ended
    let v = null;
    if (stage) {
      const st = Store.S.strata;
      const hint = hints.get(chat);
      const m = meas && meas.chat === chat && meas.stage === stage && (ownTime(meas.tm, hint) || (hint && hint.seeded)) ? meas : null;
      let tok = null;
      if (m && stage === "reading") {
        tok = readingAt(m, t);                        // 12/02 案 B: the chunks' line (above)
      } else if (m) {
        tok = genAt(m, t, hint);
      } else if (hint && hint.phase === stage) {
        tok = hint.n;                                 // the relay has not seen this stage yet: the stream's own count
      }
      if (tok != null) {
        const key = `${stage}|${hint ? hint.attempt : ""}|${m ? m.run : runSeq}`;
        const was = shown.get(chat);
        if (was && was.key === key && tok < was.tok) tok = was.tok;
        shown.set(chat, { key, tok });
        tok = Math.floor(tok);
      }
      let pct = null;
      if (stage === "reading") {
        if (m && m.total && tok != null) pct = Math.min(tok >= m.total ? 100 : 99, Math.floor((100 * tok) / m.total));
        else if (st && st.chat === chat && st.read_pct != null) pct = Math.floor(st.read_pct);
      }
      v = { stage, tok, rate: m ? rateAt(m, t) : null, pct };
    }
    memo.set(chat, { t, v });
    return v;
  }

  // {label: "考え中", nums: "1,234tok 57tok/s"} (the chat screen puts them in two places), or null
  function parts(v) {
    if (!v) return null;
    const tok = v.tok != null ? `${fmtN(v.tok)}tok` : "";
    const rate = v.rate ? `${fmtN(Math.round(v.rate))}tok/s` : "";
    if (v.stage === "reading") return { label: tr("Reading"), nums: [v.pct != null ? `${v.pct}%` : "", tok, rate].filter(Boolean).join(" ") };
    return { label: v.stage === "thinking" ? tr("Thinking") : tr("Writing"), nums: [tok, rate].filter(Boolean).join(" ") };
  }

  // the open chat's answer: begin(attempt, opts) when it starts, chunk(kind, count) for each piece ("reasoning" | "text" | "tool"), end
  function begin(chat, attempt, opts) {
    const st = Store.S.strata;
    const startAt = st && st.online && typeof st.at === "number" ? st.at : null;
    hints.set(chat, { attempt, t0: performance.now(), startAt, seeded: !!(opts && opts.seeded),
      relayWriting: false, phase: null, n: 0, last: 0, top: null });
    shown.delete(chat);
    memo = new Map();
    notify();
    kick();
  }
  function chunk(chat, kind, count = 1) {
    const hint = hints.get(chat);
    if (!hint) return;
    const phase = kind === "reasoning" ? "thinking" : "writing";
    if (phase === "thinking" && hint.relayWriting && hint.phase !== "writing") {
      hint.relayWriting = false;
      hint.top = "thinking";
      notify();
    }
    if (phase === "writing") hint.relayWriting = false;
    if (!hint.phase || ORDER[phase] > ORDER[hint.phase]) { hint.phase = phase; hint.n = 0; notify(); }
    if (hint.phase === phase) { hint.n += count; hint.last = performance.now(); }
    memo = new Map();
    kick();
  }
  // the answer has ended (its message came, or it was dropped): its count stops where it was (the relay's answers are up to 2 s late
  // and would run it on past the real end); stageOf lets it go once the relay has an answer measured after the end
  function end(chat, attempt) {
    const hint = hints.get(chat);
    if (!hint || hint.attempt !== attempt || hint.ended) return;
    memo = new Map();
    if (!hint.top) { hints.delete(chat); shown.delete(chat); notify(); kick(); return; }
    hint.frozen = view(chat);          // the stage and numbers shown when it ended: they stay as they are
    hint.ended = performance.now();
    memo = new Map();
    kick();
  }

  // a text that follows the numbers: fn(t) -> the text; set only when it changes
  function bind(node, fn) {
    unbind(node);
    binds.add({ node, fn, born: performance.now() });
    kick();
    return node;
  }
  function unbind(node) {
    for (const b of binds) if (b.node === node) binds.delete(b);
  }
  function moving() {
    const st = Store.S.strata;
    if (st && st.online && st.stage) return true;
    for (const h of hints.values()) if (h.phase || h.top) return true;
    return false;
  }
  function kick() { if (!raf && binds.size && !document.hidden) raf = requestAnimationFrame(frame); }
  function frame(t) {
    raf = 0;
    if (document.hidden) return;
    const s = FRAME_MS > 0 ? Math.floor(t / FRAME_MS) : t;
    let did = false;
    if (s !== slot) {
      slot = s;
      did = true;
      frameT = t;
      try {
        for (const b of binds) {
          if (!b.node.isConnected) { if (t - b.born > 1000) binds.delete(b); continue; }
          const text = b.fn(t);
          if (b.node.textContent !== text) b.node.textContent = text;
        }
      } finally { frameT = null; }
    }
    // on while a stage moves; once it stops, one more round so the texts show where it stopped
    if (binds.size && (moving() || !did)) raf = requestAnimationFrame(frame);
  }

  Store.on((topic) => { if (topic === "strata" || topic === "strata-live") onStrata(); });   // 12/26: strata-live
  document.addEventListener("visibilitychange", () => { if (!document.hidden) kick(); });
  return { stageOf, view, parts, begin, chunk, end, bind, unbind, _test: { hints, get meas() { return meas; }, binds } };
})();

// 0.2.0（11/27 本人の頼み ④⑤）: the stage line "読み込み中 〇% 〇tok 〇tok/s" / "考え中 〇tok 〇tok/s" / "書き込み中 〇tok 〇tok/s".
// tok/s is the mean since the stage began (the relay's stage_tok_s; reading: the tokens newly read / s), not the moment's.
// 12/26: thinking and writing show the whole reply's mean so far (tok_mean), so that it ends as the number under the message.
// null when the relay is older (no stage fields) or Strata works for no known chat.  12/02: the stage and numbers of StageLive (above).
// {label: "考え中", nums: "1,234tok 57tok/s"} (the chat screen puts them in two places), or null
function stageParts(st) {
  if (!st || !st.online || !st.chat) return null;
  return StageLive.parts(StageLive.view(st.chat));
}
function stageText(st) {
  const p = stageParts(st);
  return p ? `${p.label} ${p.nums}`.trim() : null;
}

function strataPillState() {
  const st = Store.S.strata;
  // 11/16: until the first state arrives (Store.S.strata is still empty) show no pill: "stopped" here was wrong when Strata was running
  if (!st) return { hidden: true, cls: "hidden", text: "", moving: false };
  let cls = "off";
  let text = tr("Strata stopped");
  const stage = stageText(st);
  let moving = false;
  if (strataJobRunning()) {
    cls = "busy";
    text = st.job.kind === "start" ? tr("Strata starting") : tr("Strata stopping");
  } else if (stage) {
    cls = "busy";
    text = stage;
    moving = true;    // 12/02: its numbers move every frame (StageLive)
  } else if (st && st.online) {
    if (st.state === "generating") {
      cls = "busy";
      if (st.phase === "thinking") {
        text = tr("Thinking {0} tokens", [fmtN(st.generated || 0)]);
        if (st.tok_s) text += ` · ${Math.round(st.tok_s)} tok/s`;
      } else {
        const what = /tool call/.test(st.phase || "") ? tr("Writing") : tr("Generating");
        text = st.tok_s ? `${what} ${Math.round(st.tok_s)} tok/s` : what;
      }
    } else if (st.state === "reading") {
      cls = "busy";
      text = st.prompt_total ? tr("Reading {0}%", [Math.round((100 * (st.prompt_read || 0)) / st.prompt_total)]) : tr("Reading…");
    } else if (st.state === "unloaded") {
      text = tr("Strata getting ready");
    } else {
      cls = "idle";
      text = tr("Strata idle");
    }
  }
  return { hidden: false, cls, text, moving };
}

function strataPill() {
  const ps = strataPillState();
  if (ps.hidden) return h("span", { class: "pill hidden", "aria-hidden": "true" });
  const dot = h("span", { class: "dot" });
  if (ps.cls === "busy" && typeof Fx !== "undefined" && Fx.phase) Fx.phase(dot, 1200);
  const label = h("span", { class: "pill-text" }, ps.text);
  if (ps.moving) StageLive.bind(label, () => stageText(Store.S.strata) || ps.text);
  return h("span", { class: `pill ${ps.cls}` }, dot, label);
}

// 0.3.0 Patch Set 28 (P0-3): update a mounted Strata pill in-place without destroying/recreating .dot every 1s
function updateStrataPill(slot) {
  if (!slot) return;
  const ps = strataPillState();
  let cur = slot._pill;
  if (!cur || cur.pill.parentNode !== slot) {
    const dot = h("span", { class: "dot" });
    const label = h("span", { class: "pill-text" });
    const pill = h("span", { class: "pill" }, dot, label);
    cur = { pill, dot, label, cls: null, hidden: null, moving: false, fallback: "" };
    slot._pill = cur;
    slot.replaceChildren(pill);
  }
  if (ps.hidden) {
    if (cur.hidden !== true) {
      cur.hidden = true;
      cur.cls = "hidden";
      cur.pill.className = "pill hidden";
      cur.pill.setAttribute("aria-hidden", "true");
      if (cur.moving) { cur.moving = false; StageLive.unbind(cur.label); }
    }
    return;
  }
  if (cur.hidden !== false) {
    cur.hidden = false;
    if (cur.pill.removeAttribute) cur.pill.removeAttribute("aria-hidden");
  }
  if (cur.cls !== ps.cls) {
    cur.cls = ps.cls;
    cur.pill.className = `pill ${ps.cls}`;
    if (ps.cls === "busy" && typeof Fx !== "undefined" && Fx.phase) Fx.phase(cur.dot, 1200);
  }
  cur.fallback = ps.text;
  if (ps.moving && !cur.moving) {
    cur.moving = true;
    if (cur.label.textContent !== ps.text) cur.label.textContent = ps.text;
    StageLive.bind(cur.label, () => stageText(Store.S.strata) || cur.fallback);
  } else if (!ps.moving && cur.moving) {
    cur.moving = false;
    StageLive.unbind(cur.label);
    if (cur.label.textContent !== ps.text) cur.label.textContent = ps.text;
  } else if (!ps.moving) {
    if (cur.label.textContent !== ps.text) cur.label.textContent = ps.text;
  }
}

// The tokens thought so far, for the "考え中" line of one session. Strata reports only the request it is working on,
// so the count is shown only while this session is the one running (with two at once it could be the other's).
function thinkingCount(sessionId) {
  const st = Store.S.strata;
  // 0.2.0（11/27 ⑨）: the relay now says which chat Strata works for (st.chat): the count shows on that chat, a subagent too.
  // Before, two running chats (a parent waiting on its subagent) hid it everywhere.
  if (st && Object.prototype.hasOwnProperty.call(st, "chat")) {
    if (!st.online || st.chat !== sessionId || st.stage !== "thinking") return "";
    return tr("{0} tokens", [fmtN(st.stage_tokens || 0)]);
  }
  if (!st || !st.online || st.state !== "generating" || st.phase !== "thinking" || !st.generated) return "";
  const running = Store.runningAll(); // 11/2: subagents count too (a parent waiting on one is "running" as well)
  if (running.length !== 1 || running[0].sessionId !== sessionId) return "";
  return tr("{0} tokens", [fmtN(st.generated)]);
}

// --- 11/2: the pill jumps to the session Strata is writing for (a subagent's too) ---
function strataBusy() {
  const st = Store.S.strata;
  return !!(st && st.online && !strataJobRunning() && (st.state === "generating" || st.state === "reading"));
}

// Is this session's answer streaming now? Its session/follow opens with the attempt in progress: the one Strata writes
// for has text, thinking or a tool call in it; one still waiting its turn (the 8081 proxy queues them) has none yet.
// "writing" | "waiting" | "idle" | null (no answer in time)
function probeStreaming(s, ms = 2500) {
  return new Promise((resolve) => {
    let stop = null;
    let done = false;
    const finish = (v) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      if (stop) stop();
      resolve(v);
    };
    const timer = setTimeout(() => finish(null), ms);
    const address = Store.isChild(s.sessionId)
      ? { kind: "subagent", parentSessionId: s.parentSessionId, childSessionId: s.sessionId, mode: "unknown" }
      : { kind: "session", sessionId: s.sessionId };
    stop = Api.mux.open("session/follow", { request: { address, assistantStream: true, maxMessages: 1 } }, {
      item: (f) => {
        if (f.type !== "snapshot") return;
        const a = f.assistantStream && f.assistantStream.activeAttempt;
        if (!a) return finish("idle");
        const moved = (a.stream || []).some((r) => r.type === "chunk"
          || ((r.type === "text-chunks" || r.type === "reasoning-chunks") && (r.texts || []).some(Boolean)));
        finish(moved ? "writing" : "waiting");
      },
      error: () => finish(null),
    });
    if (done && stop) stop();
  });
}

// the conversation at the top of a subagent's line, for "親: …"
function topOf(id) {
  let cur = id;
  for (let i = 0; i < 8 && Store.isChild(cur); i++) cur = Store.S.children.get(cur).parentSessionId;
  return cur;
}

let jumping = false;
async function jumpToWriting(go) {
  if (jumping) return;
  const all = Store.runningAll();
  // a parent waiting on its subagents is "running" too: the ones with no running subagent are the candidates
  let cands = all.filter((s) => !all.some((c) => c.parentSessionId === s.sessionId));
  if (!cands.length) cands = all;
  if (!cands.length) { openStrataSheet(); return; }
  if (cands.length === 1) { go(Store.routeOf(cands[0].sessionId)); return; }
  jumping = true;
  const slow = setTimeout(() => toast(tr("Looking for the session being written…")), 400);
  let probe;
  try {
    probe = await Promise.all(cands.slice(0, 16).map((s) => probeStreaming(s)));
  } finally {
    clearTimeout(slow);
    jumping = false;
  }
  const writing = cands.filter((s, i) => probe[i] === "writing");
  if (writing.length === 1) { go(Store.routeOf(writing[0].sessionId)); return; }
  openRunningSheet(go, cands, probe);
}

// More than one could be the one (Strata still reading the prompt, or the probe did not answer): let the user pick.
function openRunningSheet(go, cands, probe) {
  const rank = { writing: 0, waiting: 1, idle: 3 };
  const rows = cands.map((s, i) => ({ s, p: probe[i] })).sort((a, b) => (rank[a.p] ?? 2) - (rank[b.p] ?? 2)).map(({ s, p }) => {
    const child = Store.isChild(s.sessionId);
    const name = child ? Store.subLabel(s.sessionId) || tr("Subagent") : Store.title(s.sessionId);
    const state = p === "writing" ? tr("Writing") : p === "waiting" ? tr("Waiting its turn") : tr("Running");
    return h("button", { class: "sheet-item with-icon run-pick", type: "button", onclick: () => { sh.close(true); go(Store.routeOf(s.sessionId)); } },
      icon(child ? "tool" : "code"),
      h("span", { class: "run-pick-text" }, h("span", { class: "run-pick-name" }, name),
        child ? h("span", { class: "run-pick-parent muted small" }, tr("Parent: {0}", [Store.title(topOf(s.sessionId))])) : null),
      h("span", { class: `run-pick-state${p === "writing" ? " on" : ""}` }, state));
  });
  const sh = openSheet([h("div", { class: "sheet-title" }, tr("Running sessions")), ...rows,
    sheetItem("power", tr("Start / stop Strata"), () => { sh.close(true); openStrataSheet(); })]);
}

// 0.3.1 P2-7: live proxy active/queued inspection & force-cancel helper (also cancels dsh session turns)
const ProxyControl = (() => {
  async function active() {
    try {
      const r = await fetch("/m/api/proxy/active", { credentials: "same-origin", cache: "no-store" });
      const b = await r.json().catch(() => null);
      return r.ok && b && b.ok ? { active: b.active || [], queued: b.queued || [] } : { active: [], queued: [] };
    } catch { return { active: [], queued: [] }; }
  }
  async function cancel(payload) {
    let r;
    try {
      r = await fetch("/m/api/proxy/cancel", {
        method: "POST",
        headers: { "content-type": "application/json", "x-dsh-mobile": "1" },
        credentials: "same-origin",
        cache: "no-store",
        body: JSON.stringify(payload || {}),
      });
    } catch {
      throw new Error(tr("Cannot reach the PC"));
    }
    const b = await r.json().catch(() => ({}));
    if (!r.ok || !b.ok) throw new Error(b.error || tr("Failed (HTTP {0})", [r.status]));
    return b;
  }
  async function forceStopChat(chatId, reqId = null) {
    const tasks = [];
    if (reqId || chatId) tasks.push(cancel(reqId ? { id: reqId, ...(chatId ? { chat: chatId } : {}) } : { chat: chatId }).catch(() => null));
    if (chatId && typeof Api !== "undefined" && Api.cancel) tasks.push(Api.cancel(chatId).catch(() => null));
    await Promise.all(tasks);
  }
  async function forceStopAll() {
    const runningIds = Store.runningAll().map((s) => s.sessionId);
    const tasks = [cancel({ all: true, chats: runningIds }).catch(() => null)];
    if (typeof Api !== "undefined" && Api.cancel) {
      for (const sid of runningIds) tasks.push(Api.cancel(sid).catch(() => null));
    }
    await Promise.all(tasks);
  }
  return { active, cancel, forceStopChat, forceStopAll };
})();

// 0.2.0（11/27 本人の頼み ③）+ 0.3.1 P2-7: status sheet shows running/queued sessions & proxy requests with individual and bulk force-stop.
function openStatusSheet(go) {
  const box = h("div", { class: "status-rows" });
  const forceBar = h("div", { class: "proxy-force-bar hidden" });
  let lastKey = null;
  let spans = new Map();
  let proxySnap = { active: [], queued: [] };
  let closed = false;
  let pollTimer = null;
  const stateNow = (id) => {
    const st = Store.S.strata || {};
    const waiting = Array.isArray(st.waiting) ? st.waiting : [];
    return id === st.chat ? stageText(st) || tr("Running") : waiting.includes(id) ? tr("Waiting its turn") : tr("Running");
  };
  async function refreshProxy() {
    proxySnap = await ProxyControl.active();
    if (!closed) build();
  }
  const build = () => {
    const st = Store.S.strata || {};
    const waiting = Array.isArray(st.waiting) ? st.waiting : [];
    const all = [...Store.runningAll()];
    const ids = new Set(all.map((s) => s.sessionId));
    for (const id of [st.chat, ...waiting]) {
      if (!id || ids.has(id)) continue;
      const s = Store.S.sessions.get(id) || Store.S.children.get(id);
      if (s) { all.push(s); ids.add(id); }
    }
    const own = (id) => (id === st.chat ? 0 : waiting.includes(id) ? 1 + waiting.indexOf(id) / 1000 : 2);
    const kids = new Map();
    for (const s of all) {
      const p = s.parentSessionId;
      if (p && ids.has(p) && p !== s.sessionId) { if (!kids.has(p)) kids.set(p, []); kids.get(p).push(s); }
    }
    const rankOf = (s, d = 0) => Math.min(own(s.sessionId), ...(d > 8 ? [] : (kids.get(s.sessionId) || []).map((c) => rankOf(c, d + 1))));
    const stateOf = stateNow;
    const order = [];
    const seen = new Set();
    const walk = (s, d) => {
      if (seen.has(s.sessionId) || d > 8) return;
      seen.add(s.sessionId);
      const child = Store.isChild(s.sessionId);
      order.push({ s, d, child, name: child ? Store.subLabel(s.sessionId) || tr("Subagent") : Store.title(s.sessionId) });
      for (const c of (kids.get(s.sessionId) || []).slice().sort((a, b) => rankOf(a) - rankOf(b))) walk(c, d + 1);
    };
    for (const r of all.filter((s) => !(s.parentSessionId && ids.has(s.parentSessionId))).sort((a, b) => rankOf(a) - rankOf(b))) walk(r, 0);

    const pReqs = [...(proxySnap.active || []), ...(proxySnap.queued || [])];
    const reqByChat = new Map();
    const orphanReqs = [];
    for (const rq of pReqs) {
      if (rq.chat && seen.has(rq.chat) && !reqByChat.has(rq.chat)) reqByChat.set(rq.chat, rq);
      else if (!rq.chat || !seen.has(rq.chat)) orphanReqs.push(rq);
    }
    const totalActiveQueued = pReqs.length || order.length;
    forceBar.classList.toggle("hidden", totalActiveQueued === 0);
    if (totalActiveQueued > 0) {
      forceBar.replaceChildren(
        h("span", { class: "muted small" }, tr("Running / Queued ({0})", [totalActiveQueued])),
        h("button", {
          class: "btn slim danger", type: "button",
          onclick: async () => {
            const ok = await confirmSheet({
              title: tr("Force stop all running tasks?"),
              message: tr("All active and queued requests (including subagents) will be cancelled immediately."),
              okLabel: tr("Force stop all"), danger: true,
            });
            if (!ok) return;
            await ProxyControl.forceStopAll();
            toast(tr("Cancelled all active and queued tasks"));
            refreshProxy();
          },
        }, tr("Force stop all")),
      );
    }

    const stop = stopText(st.last_stop);
    const lowDiskFloor = st.ssd_save_paused_low_disk
      ? Math.max(1, Math.round(((st.ssd_save_paused_info && st.ssd_save_paused_info.floor_bytes) || (10 * 2 ** 30)) / (2 ** 30)))
      : 0;
    const key = JSON.stringify([order.map((o) => [o.s.sessionId, o.d, o.name]), orphanReqs.map((q) => [q.id, q.state, q.kind]), stop, lowDiskFloor]);
    if (key !== lastKey) {
      lastKey = key;
      spans = new Map();
      const rows = order.map(({ s, d, child, name }) => {
        const span = h("span", { class: "run-pick-state" });
        spans.set(s.sessionId, span);
        StageLive.bind(span, () => stateNow(s.sessionId));
        const rq = reqByChat.get(s.sessionId);
        return h("div", { class: `run-pick-wrap${d ? ` run-pick-d${Math.min(d, 3)}` : ""}` },
          h("button", { class: "sheet-item with-icon run-pick grow", type: "button",
            onclick: () => { sh.close(true); go(Store.routeOf(s.sessionId)); } },
            icon(child ? "tool" : "code"),
            h("span", { class: "run-pick-text" }, h("span", { class: "run-pick-name" }, name)),
            span),
          h("button", {
            class: "btn slim danger-outline run-pick-stop", type: "button", "aria-label": tr("Force stop"),
            onclick: async (e) => {
              e.stopPropagation();
              await ProxyControl.forceStopChat(s.sessionId, rq ? rq.id : null);
              toast(tr("Stopped “{0}”", [name]));
              refreshProxy();
            },
          }, tr("Stop")));
      });
      for (const rq of orphanReqs) {
        rows.push(h("div", { class: "run-pick-wrap" },
          h("div", { class: "sheet-item with-icon run-pick grow" },
            icon("tool"),
            h("span", { class: "run-pick-text" }, h("span", { class: "run-pick-name" }, rq.chat ? rq.chat.slice(-8) : `#${rq.id} (${rq.kind})`)),
            h("span", { class: `run-pick-state${rq.state === "running" ? " on" : ""}` }, rq.state === "running" ? tr("Running") : tr("Waiting its turn"))),
          h("button", {
            class: "btn slim danger-outline run-pick-stop", type: "button",
            onclick: async (e) => {
              e.stopPropagation();
              await ProxyControl.forceStopChat(rq.chat || null, rq.id);
              toast(tr("Cancelled request #{0}", [rq.id]));
              refreshProxy();
            },
          }, tr("Stop"))));
      }
      box.replaceChildren(...(rows.length ? rows : [h("div", { class: "sheet-note muted" }, tr("No sessions are running"))]),
        ...(stop ? [h("div", { class: "sheet-note stop-note" }, tr("Stop since this start: {0}", [stop]))] : []),
        ...(lowDiskFloor ? [h("div", { class: "sheet-note fit-warn" }, tr("Session cache saving is paused because free disk space is under {0} GiB.", [lowDiskFloor]))] : []));
    }
    for (const [id, span] of spans) {
      const t = stateOf(id);
      if (span.textContent !== t) span.textContent = t;
      span.classList.toggle("on", id === st.chat);
    }
  };
  const off = Store.on((topic) => { if (topic === "strata" || topic === "sessions") build(); });
  const sh = openSheet([h("div", { class: "sheet-title" }, tr("Running sessions")), forceBar, box,
    sheetItem("power", tr("Start / stop Strata"), () => { sh.close(true); openStrataSheet(); })],
    { onClose: () => { closed = true; clearInterval(pollTimer); off(); } });
  build();
  refreshProxy();
  pollTimer = setInterval(refreshProxy, 1500);
}

// 0.2.0（11/27 P5，本人 OK 17:0x）: why the engine last stopped itself since the launcher's last start (/m/strata's last_stop, from the
// engine's "strata stop: <code> | <detail>" line).  The words are the page's own (the same as the launcher's stop_reason.py);
// a code this page does not know (one added later) gets the plain words.  null: no stop since that start.
const STOP_WORDS = {
  "no-progress": "The engine stopped because processing stopped making progress.",
  "vram-full-stall": "The engine stopped because the VRAM was full and processing stopped making progress. Close other apps that use VRAM.",
  "gpu-copy-failed": "The engine stopped because data could not be sent to the GPU.",
};
function stopText(s) {
  if (!s || typeof s.code !== "string" || !s.code) return null;
  return tr(STOP_WORDS[s.code] || "The engine stopped.");
}

// 0.2.0（11/27 本人の頼み ⑦）: on a phone (one screen at a time) the pill stays on every screen that has a place for it: on the list where
// the list's own pill is (that one keeps its room, unseen), on a chat just under its top bar on the left.  When the screens slide, the
// pill glides to its new place in step with the slide (0.32 s; transform and opacity only, set once - no per-frame JS), and fades out
// on a screen without a place (new chat, archive, search).  Reduced motion: it jumps.  Wide layouts keep the list's own pill.
const PillFloat = (() => {
  let el = null;
  const phone = () => document.documentElement.dataset.layout === "phone";
  // 12/27 engine 3 (a new chat on a phone: the pill lay over the workspace's name): the line under the title is filled a moment after
  // the chat opens (the store's sessions / workspaces), the header grows and the pill's room moves down.  The header on the screen now is
  // watched for its size - the browser reports a change of size only, so nothing is measured while it stays the same (P0-3)
  let bar = null;
  const sizes = typeof ResizeObserver === "function" ? new ResizeObserver(() => follow()) : null;
  function watch(scr) {
    const b = scr ? scr.querySelector(".topbar") : null;
    if (!sizes || b === bar) return;
    if (bar) sizes.unobserve(bar);
    bar = b;
    if (bar) sizes.observe(bar);
  }
  function anchor() {
    const app = document.getElementById("app");
    const screens = app ? [...app.children].filter((x) => x.classList.contains("screen")) : [];
    const scr = screens[screens.length - 1];      // the screen coming in is appended last
    watch(scr);
    if (!scr) return null;
    const base = scr.getBoundingClientRect();     // (the slide only moves it sideways: the place inside it is the final place)
    if (scr.classList.contains("list") && !scr.classList.contains("searching")) {
      const slot = scr.querySelector(".pill-slot");
      if (!slot || !slot.offsetParent) return null;
      const r = slot.getBoundingClientRect();
      return { x: r.left - base.left, y: r.top - base.top };
    }
    if (scr.classList.contains("chat")) {   // in the header, under the title (the header's background keeps the messages clear)
      const slot = scr.querySelector(".chat-pill-slot");
      if (!slot || !slot.offsetParent) return null;
      const r = slot.getBoundingClientRect();
      return { x: r.left - base.left, y: r.top - base.top };
    }
    return null;
  }
  function draw() { if (el) updateStrataPill(el); }
  let lastPos = "";
  function place(animate) {
    const root = document.documentElement;
    if (!phone() || !Store.S.strata) {
      if (el) { el.remove(); el = null; lastPos = ""; }
      watch(null);
      root.classList.remove("pill-float-on");
      return;
    }
    let created = false;
    if (!el) {
      el = h("button", { class: "pill-float", type: "button", "aria-label": tr("Strata status (the running sessions)"),
        onclick: () => openStatusSheet((x) => (window.dshRoute ? dshRoute.go(x) : (location.hash = x))) });
      document.body.append(el);
      animate = false;
      created = true;
    }
    root.classList.add("pill-float-on");
    if (created) draw();
    const a = anchor();
    el.classList.toggle("animate", !!animate && !reducedMotion());
    if (!a) { el.classList.add("away"); lastPos = ""; return; }
    el.classList.remove("away");
    const pos = `translate(${Math.round(a.x)}px, ${Math.round(a.y)}px)`;
    if (pos !== lastPos) { lastPos = pos; el.style.transform = pos; }
  }
  const later = (animate) => requestAnimationFrame(() => place(animate));   // after app.js has put the new screen in
  window.addEventListener("hashchange", () => later(true));
  window.addEventListener("resize", () => later(false));
  document.addEventListener("dsh:layout", () => later(false));
  document.addEventListener("click", (e) => { if (e.target.closest && e.target.closest(".icon-btn, .searchbar")) setTimeout(() => later(true), 40); }, true);
  // what is above the list's pill can come and go (the "connecting" banner, a reload of the list): follow its place - but never in the
  // middle of a slide (two screens on stage), where the glide is already on its way to the right place
  // (12/27: a change in the middle of a slide is followed when the slide has ended - at most 0.52 s, app.js route)
  let pending = 0, after = 0;
  const follow = () => {
    if (!el || pending) return;
    pending = requestAnimationFrame(() => {
      pending = 0;
      const app = document.getElementById("app");
      const n = app ? [...app.children].filter((x) => x.classList.contains("screen")).length : 0;
      if (n === 1) place(false);
      else if (n > 1 && !after) after = setTimeout(() => { after = 0; follow(); }, 180);
    });
  };
  // 0.3.0 Patch Set 28 (P0-3): update pill in-place on strata, and only re-measure anchor on conn banner changes (no 1Hz getBoundingClientRect)
  Store.on((topic) => {
    if (topic === "strata") { if (!el) later(false); else draw(); }
    else if (topic === "conn") follow();
  });
  window.addEventListener("load", () => later(false));
  return { place: later };
})();

// 0.2.0（11/27 本人の頼み ⑪）: a chat's token totals - 入力トークン（うちキャッシュ）・出力トークン・平均 prefill・平均 decode - counted per
// chat by the relay (GET /m/strata/usage; the counting began with 0.2.0).  A main chat shows the total of all, then itself and each of
// its subagents; a subagent shows only its own.  Used by the chat's ⋮ menu (a sheet) and the PC's side panel (always, every 5 s).
function usageIds(sessionId) {
  if (Store.isChild(sessionId)) return [sessionId];
  const out = [sessionId];
  const walk = (id, d) => {
    if (d > 8) return;
    for (const c of Store.childrenOf(id)) if (!out.includes(c.sessionId)) { out.push(c.sessionId); walk(c.sessionId, d + 1); }
  };
  walk(sessionId, 0);
  return out.slice(0, 64);
}
function usageBlock(name, u) {
  const n = (x) => fmtN(Math.round(x || 0));
  const rate = (x) => (x ? n(x) : "—");
  return h("div", { class: "usage-block" },
    name ? h("div", { class: "usage-name" }, name) : null,
    h("div", { class: "usage-line" }, tr("Input {0}tok (cached {1}tok)", [n(u.input), n(u.cached)])),
    h("div", { class: "usage-line" }, tr("Output {0}tok", [n(u.output)])),
    h("div", { class: "usage-line muted" }, `${tr("Mean prefill {0}tok/s", [rate(u.prefill_tok_s)])} · ${tr("Mean decode {0}tok/s", [rate(u.decode_tok_s)])}`));
}
async function usageView(sessionId) {
  const ids = usageIds(sessionId);
  let b = null;
  try {
    const r = await fetch(`/m/strata/usage?chats=${ids.map(encodeURIComponent).join(",")}`, { headers: { "x-dsh-mobile": "1" }, credentials: "same-origin", cache: "no-store" });
    b = r.ok ? await r.json() : null;
  } catch { /* below */ }
  if (!b || typeof b.chats !== "object") return [h("div", { class: "muted small" }, tr("Could not read the token totals."))];
  const known = ids.filter((id) => b.chats[id]);
  if (!known.length) return [h("div", { class: "muted small" }, tr("No records yet. Counting began with 0.2.0."))];
  if (ids.length === 1) return [usageBlock(null, b.chats[ids[0]])];
  const nameOf = (id) => (id === sessionId ? tr("This chat") : Store.subLabel(id) || tr("Subagent"));
  return [usageBlock(tr("Total"), b.sum || {}), ...known.map((id) => usageBlock(nameOf(id), b.chats[id]))];
}
function openUsageSheet(sessionId) {
  const body = h("div", { class: "usage" });
  openSheet([h("div", { class: "sheet-title" }, tr("Token totals")), body]);
  usageView(sessionId).then((els) => body.replaceChildren(...els));
}

// --- starting and stopping ---
async function strataControl(action, query = "") {
  let r;
  try {
    r = await fetch(`/m/strata/${action}${query}`, { method: "POST", headers: { "x-dsh-mobile": "1" }, credentials: "same-origin", cache: "no-store" });
  } catch {
    throw new Error(tr("Cannot reach the PC"));
  }
  let body = {};
  try { body = await r.json(); } catch { /* not JSON */ }
  if (!r.ok || !body.ok) throw new Error(body.error || tr("Failed (HTTP {0})", [r.status]));
  return body;
}

// 11/9: 起動の設定は 2 つ．"syncm" = Sync-M（いつもの，品質が高い），"syncs" = Sync-S（decode が速い代わりに品質が下がる）．
// どちらも tail skip あり（11/9 夜から）・画像を読める（画像の読み取りは画像が来たときだけ起動）ので，画像のあり・なしは選ばない
// 11/15: モデルは中継の一覧（GET /m/models．中継の models/models.json）から選ぶ．手元に無いものはここからダウンロードできる．
// 一覧を出さない古い中継（404）のときは，前の 2 つのボタン（Sync-M・Sync-S）に戻る．
const STRATA_PRESETS = DSH_CONFIG.strataPresets;
// 最後に読んだ /m/models の答え（Strata の欄を開いている間だけ読み直す）．legacy: 中継が一覧を出さない
const Models = { list: null, legacy: false, error: null };

// 動いている Strata の設定の名前（/metrics のモデル名から）．11/15: 欄で選んで起動したなら tail skip も（例「Sync-S · R4」）
function strataPresetName(model, row) {
  let name = model || "";
  // 11/16 夜 本人: Sync-XS だけ「qwen3.8-flash-next-sync-xs」と長い小文字で出ていた（前は sync-m・sync-s だけを見ていた）．
  // 名乗りの最後の「sync-<名前>」から，ほかの物と同じ「Sync-XS」の形に（config.js の strataPresets に名前があればそれ）
  const pm = /^.*(?<!v2-)sync-([a-z]+)$/i.exec(model || "");
  if (row && row.name && /-v2-/i.test(model || "")) name = row.name;
  else if (pm) name = STRATA_PRESETS["sync" + pm[1].toLowerCase()] || `Sync-${pm[1].toUpperCase()}`;
  else if (row && row.name) name = row.name;
  const run = Models.list && Models.list.running;
  return run && run.r ? `${name} · R${run.r}` : name;
}

const GIB = 1024 ** 3;
const fmtGiB = (b) => `${I18n.num(Math.round((b / GIB) * 10) / 10)} GiB`;
const fmtSpeed = (bps) => (bps ? `${I18n.num(Math.round(bps / 1e6))} MB/s` : "");
function fmtLeft(s) {
  if (s == null || !isFinite(s)) return "";
  if (s < 60) return tr("{0} s left", [Math.max(1, Math.round(s))]);
  if (s < 3600) return tr("{0} min left", [Math.round(s / 60)]);
  return tr("{0} h {1} min left", [Math.floor(s / 3600), Math.round((s % 3600) / 60)]);
}
const modelDesc = (m) => (m.description && (m.description[I18n.lang] || m.description.en)) || "";
const modelOf = (id) => ((Models.list && Models.list.models) || []).find((m) => m.id === id) || null;
const DL_ACTIVE = ["starting", "downloading", "verifying"];
const dlActive = (m) => !!(m && m.download && DL_ACTIVE.includes(m.download.state));

// 11/17 W1 (D, E): the waiting list (L.queue = [{id, name, kind: "model"|"shared", active}], the one running first). A download
// press puts the model on it together with the shared parts it lacks; the relay fetches them one after another.
const queueOf = (id) => ((Models.list && Models.list.queue) || []).find((q) => q.id === id) || null;
// how many models are ahead of this one on the list (the running one counts)
function modelsAhead(id) {
  const qs = (Models.list && Models.list.queue) || [];
  return qs.slice(0, Math.max(0, qs.findIndex((q) => q.id === id))).filter((q) => q.kind === "model").length;
}
function progressText(d) {
  if (d.state === "starting") return [0, tr("Getting ready…")];
  if (d.state === "verifying" && d.verify) {
    const pct = d.verify.total_bytes ? Math.floor((100 * d.verify.done_bytes) / d.verify.total_bytes) : 0;
    return [pct, tr("Checking the files {0}%", [pct])];
  }
  const pct = d.total_bytes ? Math.floor((100 * (d.done_bytes || 0)) / d.total_bytes) : 0;
  const parts = [`${pct}%`, fmtGiB(d.done_bytes || 0) + " / " + fmtGiB(d.total_bytes || 0), fmtSpeed(d.speed_bps), fmtLeft(d.eta_s)].filter(Boolean);
  return [pct, parts.join(" · ")];
}
// The text for a download that failed: a private repository says what to do (the token is put in from a terminal; there is no field)
const dlFailText = (d) => (d.error_kind === "auth" ? tr("This is a private repository. Enter the token in a terminal.") : d.error);
// The shared parts as one row (the page has no row of their own for each): the one being fetched with its progress, how many
// wait, or why the last try failed. null when there is nothing to show. reg(fill, text) lets a caller update the progress in place.
function sharedRow(L, onStop, reg) {
  const qs = (L.queue || []).filter((q) => q.kind === "shared");
  const bad = (L.shared || []).find((x) => !x.local.complete && x.download && x.download.state === "failed" && x.download.error && !qs.some((q) => q.id === x.id));
  if (!qs.length && !bad) return null;
  const lines = [];
  const acts = [];
  const cur = qs.find((q) => q.active);
  const d = cur && (L.shared || []).find((x) => x.id === cur.id);
  if (cur && d && d.download) {
    const [pct, text] = progressText(d.download);
    const fill = h("div", { class: "ctx-fill" });
    fill.style.width = `${pct}%`;
    const t = h("div", { class: "msel-note dl-text" }, text);
    if (reg) reg(fill, t);
    lines.push(h("div", { class: "msel-note" }, tr("Downloading {0} of {1}", [qs.indexOf(cur) + 1, qs.length])), h("div", { class: "ctx-bar dl-bar" }, fill), t);
  } else if (qs.length) {
    lines.push(h("div", { class: "msel-note" }, tr("Waiting to download")));
  }
  if (qs.length) acts.push(h("button", { class: "btn slim ghost", type: "button", onclick: onStop }, tr("Stop the download")));
  if (bad) lines.push(h("div", { class: "msel-note fit-warn" }, dlFailText(bad.download)));
  return h("div", { class: "msel-item strata-model" }, h("div", { class: "msel-text" },
    h("div", { class: "msel-name" }, tr("Shared parts")), lines, acts.length ? h("div", { class: "model-acts" }, acts) : null));
}
// stops the shared parts on the list (the waiting ones first, then the running one)
async function stopSharedParts() {
  const qs = ((Models.list && Models.list.queue) || []).filter((q) => q.kind === "shared");
  for (const q of [...qs].sort((a, b) => Number(a.active) - Number(b.active))) await modelsPost("cancel", q.id);
}

async function modelsPost(action, id) {
  let r;
  try {
    r = await fetch(`/m/models/${action}?id=${encodeURIComponent(id)}`, { method: "POST", headers: { "x-dsh-mobile": "1" }, credentials: "same-origin", cache: "no-store" });
  } catch {
    throw new Error(tr("Cannot reach the PC"));
  }
  let body = {};
  try { body = await r.json(); } catch { /* not JSON */ }
  if (!r.ok || !body.ok) throw new Error(body.error || tr("Failed (HTTP {0})", [r.status]));
  return body;
}

async function loadModels() {
  try {
    const r = await fetch("/m/models", { cache: "no-store" });
    if (r.status === 404) { Models.legacy = true; Models.list = null; return; }
    const b = await r.json();
    if (r.ok && b.ok) { Models.list = b; Models.legacy = false; Models.error = null; } else Models.error = b.error || tr("Failed (HTTP {0})", [r.status]);
  } catch {
    Models.error = tr("Cannot reach the PC");
  }
}

// 12/19 engine 3 (0.3.0 P2c; the owner 12/19 10:33 and 10:52): removing a model from the PC. The relay asks the launcher what would go: the
// model, the shared parts only it used and the engine nobody needs any more (ticked; a tick can be taken off) - or why it cannot go now.
// The panel opens inside the row of the Strata sheet (no second sheet). Offered only where the relay removes: with the launcher behind it,
// and on the PC's own screen.
const fmtSize = (b) => (b >= 0.1 * GIB ? fmtGiB(b) : `${I18n.num(Math.max(1, Math.round((b || 0) / 1e6)))} MB`);
const REMOVE_WHY = {
  running: "It is in use. It can be deleted after Strata stops.",
  busy: "A download or a check is in progress.",
  needed: "Another model uses it.",
  open: "Another program has its files open.",
  link: "It is in a place the app does not manage.",
  unmanaged: "It is in a place the app does not manage.",
  moving: "The data is being moved.",
};
const canRemove = (L) => !!(L && L.can_remove && (!L.remove_pc_only || L.pc));
async function removeFetch(method, q) {
  let r;
  try {
    r = await fetch(`/m/models/${method === "GET" ? "remove-plan" : "remove"}?${q}`, { method, headers: { "x-dsh-mobile": "1" }, credentials: "same-origin", cache: "no-store" });
  } catch {
    throw new Error(tr("Cannot reach the PC"));
  }
  let body = {};
  try { body = await r.json(); } catch { /* not JSON */ }
  if (!r.ok && !body.error && !body.kind) throw new Error(tr("Failed (HTTP {0})", [r.status]));
  return body;
}

// A conversation running, or Strata working, gets a warning first (stopping ends that work with an error).
async function confirmStop(title, okLabel) {
  const running = [...Store.S.sessions.values()].filter((s) => s.running).length;
  const st = Store.S.strata;
  const busy = st && st.online && (st.state === "reading" || st.state === "generating");
  if (!running && !busy) return true;
  return confirmSheet({
    title,
    message: (running ? trp("{0} conversation is running.", "{0} conversations are running.", running) : tr("Strata is processing now."))
      + tr(" Stopping ends that work."),
    okLabel, danger: true,
  });
}

// Unity running, or Unity work another session announced, gets a warning that can be overridden.
// 11/15: opts = {model, r, restart, name}: the model of the list, its tail skip, and "stop the running one first".
async function startStrata(preset = "syncm", opts = null) {
  const g = await strataControl("guard");
  const lines = [];
  if (g.unityRunning) lines.push(tr("• Unity (Unity.exe) is running."));
  for (const a of g.announced || []) lines.push(tr("• {0}: {1}", [a.who, a.note]));
  if (lines.length) {
    const ok = await confirmSheet({
      title: tr("This may clash with Unity work"),
      message: `${lines.join("\n")}\n\n${DSH_CONFIG.strataRamGiB
        ? tr("Starting uses about {0} GiB of RAM. A Unity build becomes much slower.", [DSH_CONFIG.strataRamGiB])
        : tr("Starting uses a lot of RAM. A Unity build becomes much slower.")}`,
      okLabel: tr("Start anyway"), danger: true,
    });
    if (!ok) return;
  }
  const p = preset === "syncs" ? "syncs" : "syncm";
  if (opts && opts.model) {
    if (opts.restart && !(await confirmStop(tr("Strata is busy. Switch anyway?"), tr("Yes, switch")))) return;
    // preset= too: a relay older than 11/15 reads only that (and starts the same pack with its own tail skip)
    await strataControl("start", `?model=${encodeURIComponent(opts.model)}&r=${opts.r}${opts.restart ? "&restart=1" : ""}&preset=${p}&mode=vision`);
    toast(opts.restart ? tr("Switching Strata to {0} (1–2 min)", [opts.name]) : tr("Starting Strata with {0} (1–2 min)", [opts.name]));
    return;
  }
  // mode=vision: 11/9 より前の中継（preset を読まない）でも，古い画像なしの設定ではなく Sync-M で起動するように
  await strataControl("start", `?preset=${p}&mode=vision`);
  toast(tr("Starting Strata with {0} (1–2 min)", [STRATA_PRESETS[p]]));
}

async function stopStrata() {
  if (!(await confirmStop(tr("Stop Strata while it is working?"), tr("Yes, stop")))) return;
  await strataControl("stop");
  toast(tr("Stopping Strata"));
}

// What runs now, from Strata's own state (polled every 1-3 s, fresher than the last list): the model whose name matches,
// and the tail skip it was started with (the relay's record of the last start, when that start was this model).
function liveRunning() {
  const L = Models.list;
  const st = Store.S.strata;
  if (!L || !L.models || !st || !st.online || !st.model) return null;
  const m = L.models.find((x) => { try { return new RegExp(x.match || x.id, "i").test(st.model); } catch { return false; } });
  return m ? { model: m.id, r: L.choice && L.choice.model === m.id ? L.choice.r ?? null : null } : null;
}

// The name of a start job: the model of the list (with its tail skip) or the 11/9 preset.
function jobName(job) {
  const m = job.model && modelOf(job.model);
  const name = m ? m.name : STRATA_PRESETS[job.mode] || null;
  return name && job.r ? `${name} R${job.r}` : name;
}

// 0.2.0（11/27 エンジン 3．err-400-plan-1127.md）: the engine wrote an error and ended in the middle of the reply (serve's 503
// "engine_failed", which the conversation proxy sends again once before it lets it through): one line above the box.  The words are
// the owner's choice in the review box (engine-failed-text-1127, 20:2x: plan B, 送信してください).
const ENGINE_FAILED_WORDS = "The engine stopped partway, so it could not reply. Please send it again.";
const EngineFailedNote = {
  has(text) { return /engine_failed|the engine stopped with an error/.test(String(text || "")); },
  el() { return h("div", { class: "seat-short efail" }, h("div", { class: "seat-short-text" }, tr(ENGINE_FAILED_WORDS))); },
};

// 11/17 係 W6: the engine could not start again for lack of GPU memory ("seat_short"): suggest a lighter model.
// strata.restart_note comes from /m/strata (the engine's GET /v1/status); a 503 text with "seat_short" in a chat says the same.
const SeatShort = {
  noted() { const st = Store.S.strata; return !!(st && st.restart_note === "seat_short" && !st.online); },   // 遅い起動で動いているときは「起動できませんでした」と出さない
  has(text) { return /seat_short/.test(String(text || "")); },
  el() {
    return h("div", { class: "seat-short" },
      h("div", { class: "seat-short-text" }, tr("The GPU memory was not enough to start this model. A lighter model is likely to start.")),
      h("button", { class: "btn slim", type: "button", onclick: () => openStrataSheet({ light: true }) }, tr("Choose a lighter model")));
  },
};


// Data-driven model family grouping, tier sorting, legacy separation, and per-family PC spec recommendation.
// Supports v2 catalog metadata (families[], family, base_model, tier, legacy) with full fallback for legacy 6-model JSON.
const ModelFamilies = (() => {
  const RAM_TIERS = [8, 16, 24, 32, 48, 64, 96, 128, 192, 256];
  const TIER_ORDER = { XS: 10, S: 20, M: 30, L: 40, XL: 50 };
  const BASE_ORDER = { "Qwen3.8-Flash-Next": 0, "Qwen4-35B-A3B": 1, "Mistral-5-Nano": 2 };
  const V2_META = {
    "sync-v2": { id: "sync-v2", name: "Sync v2", base_model: "Qwen3.8-Flash-Next", order: 0 },
    "melc-v2": { id: "melc-v2", name: "Melc v2", base_model: "Qwen4-35B-A3B", order: 1 },
    "balt-v2": { id: "balt-v2", name: "Balt v2", base_model: "Mistral-5-Nano", order: 2 },
  };
  const V1_META = {
    sync: { id: "sync", name: "Sync", base_model: "Qwen3.8-Flash-Next", order: 0 },
    melc: { id: "melc", name: "Melc", base_model: "Qwen4-35B-A3B", order: 1 },
    balt: { id: "balt", name: "Balt", base_model: "Mistral-5-Nano", order: 2 },
  };

  function ramTierMin(need) {
    const n = Number(need) || 0;
    if (n <= 0) return 0;
    const lower = RAM_TIERS.filter((t) => t < n);
    return lower.length ? lower[lower.length - 1] + 1 : n / 2 + 1;
  }

  function specOf(L, sp) {
    const ram = Number(sp && sp.ram_gib != null ? sp.ram_gib : (L && L.ram_gib != null ? L.ram_gib : 0));
    const vraw = sp && sp.vram_gib != null ? sp.vram_gib : (L && L.vram_gib != null ? L.vram_gib : null);
    const vram = vraw != null && Number(vraw) > 0 ? Number(vraw) : null;
    return { ram_gib: Number.isFinite(ram) ? ram : 0, vram_gib: vram };
  }

  function fitInfo(m, spec) {
    if (!m) return { fits: true, ramShort: false, vramShort: false, short: null };
    const hasSpec = spec && Number(spec.ram_gib) > 0;
    if (hasSpec && (m.fits_ram_gib || m.fits_vram_gib)) {
      const ram = Number(spec.ram_gib);
      const vram = spec.vram_gib != null && Number(spec.vram_gib) > 0 ? Number(spec.vram_gib) : null;
      const ramShort = !!m.fits_ram_gib && ram < ramTierMin(m.fits_ram_gib);
      const vramShort = vram != null && !!m.fits_vram_gib && vram + 0.5 < m.fits_vram_gib
        && !(m.vram_waived_ram_gib && ram >= ramTierMin(m.vram_waived_ram_gib));
      return { fits: !ramShort && !vramShort, ramShort, vramShort, short: ramShort ? "ram" : vramShort ? "vram" : null };
    }
    const ramShort = m.short === "ram";
    const vramShort = m.short === "vram";
    const fits = typeof m.fits === "boolean" ? m.fits : (!ramShort && !vramShort);
    return { fits, ramShort, vramShort, short: m.short || (ramShort ? "ram" : vramShort ? "vram" : null) };
  }

  function inferTier(m) {
    if (m && typeof m.tier === "string" && m.tier.trim()) return m.tier.trim().toUpperCase();
    const id = String((m && m.id) || "");
    const hit = /-(xs|s|m|l|xl)$/i.exec(id);
    return hit ? hit[1].toUpperCase() : "";
  }

  function tierRank(m) {
    const t = inferTier(m);
    return TIER_ORDER[t] != null ? TIER_ORDER[t] : 99;
  }

  function inferFamilyId(m) {
    if (m && typeof m.family === "string" && m.family.trim()) return m.family.trim();
    const id = String((m && m.id) || "").toLowerCase();
    if (id.startsWith("sync-v2")) return "sync-v2";
    if (id.startsWith("melc-v2")) return "melc-v2";
    if (id.startsWith("balt-v2")) return "balt-v2";
    if (id.startsWith("sync-")) return "sync";
    if (id.startsWith("melc-") || (m && m.shape === "q4_lite")) return "melc";
    if (id.startsWith("balt-") || (m && m.shape === "m5n")) return "balt";
    return "other";
  }

  function inferBaseModel(m, famId, famMap) {
    if (m && typeof m.base_model === "string" && m.base_model.trim()) return m.base_model.trim();
    const fm = famMap.get(famId);
    if (fm && fm.base_model) return fm.base_model;
    if (V2_META[famId]) return V2_META[famId].base_model;
    if (V1_META[famId]) return V1_META[famId].base_model;
    if (m && typeof m.base_name === "string" && m.base_name.trim()) return m.base_name.trim().replace(/-Preview$/i, "");
    return famId;
  }

  function inferFamilyName(famId, famMap) {
    const fm = famMap.get(famId);
    if (fm && fm.name) return fm.name;
    if (V2_META[famId]) return V2_META[famId].name;
    if (V1_META[famId]) return V1_META[famId].name;
    return famId;
  }

  function isLegacyModel(m, hasV2) {
    if (m && typeof m.legacy === "boolean") return m.legacy;
    if (!hasV2) return false;
    const id = String((m && m.id) || "").toLowerCase();
    return /^(sync-(xs|s|m|l)|melc-l)$/.test(id);
  }

  function sortModels(ms) {
    return ms.slice().sort((a, b) => {
      const ta = tierRank(a), tb = tierRank(b);
      if (ta !== tb) return ta - tb;
      const ea = Number(a.experts_gib) || Number(a.fits_ram_gib) || 0;
      const eb = Number(b.experts_gib) || Number(b.fits_ram_gib) || 0;
      if (ea !== eb) return ea - eb;
      return String(a.id || "").localeCompare(String(b.id || ""));
    });
  }

  function classify(L) {
    const list = (L && Array.isArray(L.models)) ? L.models : [];
    const famDefs = (L && Array.isArray(L.families)) ? L.families : [];
    const famMap = new Map();
    famDefs.forEach((f, idx) => {
      if (f && f.id) famMap.set(f.id, { id: f.id, name: f.name || f.id, base_model: f.base_model || "", order: idx });
    });
    const hasV2 = famDefs.some((f) => f && /-v2$/i.test(String(f.id || "")))
      || list.some((m) => m && (!m.legacy && (/-v2$/i.test(String(m.family || "")) || /-v2-/i.test(String(m.id || "")))));

    const byFam = new Map();
    const legacy = [];
    for (const m of list) {
      if (!m) continue;
      if (isLegacyModel(m, hasV2)) {
        legacy.push(m);
        continue;
      }
      const fid = inferFamilyId(m);
      if (!byFam.has(fid)) {
        const meta = famMap.get(fid) || V2_META[fid] || V1_META[fid];
        const base = inferBaseModel(m, fid, famMap);
        const order = meta && typeof meta.order === "number"
          ? meta.order
          : (BASE_ORDER[base] != null ? BASE_ORDER[base] : 100);
        byFam.set(fid, { id: fid, name: inferFamilyName(fid, famMap), base_model: base, order, models: [] });
      }
      byFam.get(fid).models.push(m);
    }

    const families = [...byFam.values()]
      .map((f) => ({ ...f, models: sortModels(f.models) }))
      .sort((a, b) => (a.order !== b.order ? a.order - b.order : a.name.localeCompare(b.name)));

    legacy.sort((a, b) => {
      const fa = inferFamilyId(a), fb = inferFamilyId(b);
      const oa = V1_META[fa] ? V1_META[fa].order : 50;
      const ob = V1_META[fb] ? V1_META[fb].order : 50;
      if (oa !== ob) return oa - ob;
      const ta = tierRank(a), tb = tierRank(b);
      return ta !== tb ? ta - tb : String(a.id || "").localeCompare(String(b.id || ""));
    });

    return { families, legacy, hasV2 };
  }

  function recommendInFamily(models, spec) {
    const cand = (models || []).filter((m) => m && !m.pending && m.recommend !== false && m.blocked !== "vram");   // 12/27: a pack being tested is picked by name only; blocked: cannot run on this GPU
    if (!cand.length) return null;
    const scored = cand.map((m) => ({
      m,
      fit: fitInfo(m, spec),
      ram: Number(m.fits_ram_gib) || 0,
      exp: Number(m.experts_gib) || 0,
      tr: tierRank(m),
    }));
    const fitting = scored.filter((x) => x.fit.fits);
    let pick;
    if (fitting.length) {
      fitting.sort((a, b) => (b.ram - a.ram) || (b.exp - a.exp) || (b.tr - a.tr));
      pick = fitting[0];
    } else {
      scored.sort((a, b) => (a.ram - b.ram) || (a.exp - b.exp) || (a.tr - b.tr));
      pick = scored[0];
    }
    return { id: pick.m.id, model: pick.m, fits: pick.fit.fits, fit: pick.fit };
  }

  // 0.3.1 P2-4: show upgrade banner iff user has >=1 v1 legacy model installed and 0 v2 models installed (and not dismissed)
  function shouldShowV2UpgradeBanner(modelsList, dismissed = false) {
    if (dismissed || !modelsList || !Array.isArray(modelsList.models)) return false;
    const ms = modelsList.models.filter((m) => m && !m.pending);
    const hasV2InCatalog = ms.some((m) => !m.legacy);
    if (!hasV2InCatalog) return false;
    const v1Installed = ms.some((m) => !!m.legacy && m.local && m.local.complete);
    const v2Installed = ms.some((m) => !m.legacy && m.local && m.local.complete);
    return v1Installed && !v2Installed;
  }

  return { RAM_TIERS, ramTierMin, specOf, fitInfo, inferTier, tierRank, inferFamilyId, classify, recommendInFamily, shouldShowV2UpgradeBanner };
})();

function openStrataSheet(opts) {
  let wantLight = !!(opts && opts.light);   // 11/17 係 W6: from the seat_short notice: the lightest model is chosen first
  const seatBox = h("div", { class: "seat-short-box hidden" });
  const state = h("div", { class: "strata-state" });
  const logBox = h("pre", { class: "job-log hidden" });
  const btn = h("button", { class: "btn wide-in", type: "button" });
  const btn2 = h("button", { class: "btn wide-in ghost hidden", type: "button" });
  const note = h("div", { class: "sheet-note muted" });
  // 11/15: the model list, why one is recommended, and quality (R7) or speed (R4)
  const listBox = h("div", { class: "set-group strata-models hidden" });
  const why = h("div", { class: "sheet-note muted hidden" });
  const rBox = h("div", { class: "set-group hidden" });
  // 11/15 app1115: the launcher's start settings and the stop choices (only when the launcher is behind this relay; setup.js)
  const extra = h("div", { class: "strata-extra" });
  let sel = null; // {model, r}
  let picked = false; // the user chose here: polling no longer moves the choice
  let rPicked = false; // 12/08 (audit 8a): the user pressed an R here: a model change keeps it; else the R follows that model's recommendation
  let shownKey = "";
  let groupsInit = false;
  let userToggledAcc = false;
  let initRunModel = null;
  const openGroups = new Set();
  let legacyOpen = false;
  const prog = new Map(); // id -> {fill, text}: the progress line, updated in place between redraws
  // 12/19 engine 3 (0.3.0 P2c): the removal panel. rmv = what is being asked: {key: a model id or "*unused", unused, plan, error, keep: the
  // ids whose tick was taken off, busy}. One at a time.
  let rmv = null;
  const rmvQuery = () => (rmv.unused ? "unused=1" : `id=${encodeURIComponent(rmv.key)}`);
  const redraw = () => { shownKey = ""; render(); };
  async function openRemove(what) {
    const mine = rmv = { key: what.unused ? "*unused" : what.id, unused: !!what.unused, plan: null, error: null, keep: new Set(), busy: false };
    redraw();
    try {
      const b = await removeFetch("GET", rmvQuery());
      if (rmv !== mine) return;
      if (b.ok && b.plan) rmv.plan = b.plan; else rmv.error = b.error || tr("Could not check what can be deleted.");
    } catch (e) {
      if (rmv !== mine) return;
      rmv.error = e.message;
    }
    redraw();
  }
  function closeRemove() { rmv = null; redraw(); }
  async function doRemove(shown) {   // shown: the ids of the rows of the panel
    if (!rmv || rmv.busy) return;
    const mine = rmv;
    const keep = shown.filter((id) => rmv.keep.has(id));
    const going = shown.filter((id) => !rmv.keep.has(id));   // what this press removes, as shown: the launcher holds its new plan against it
    if (rmv.unused && !going.length) { toast(tr("There is nothing to delete.")); return; }   // every tick was taken off
    rmv.busy = true;
    redraw();
    try {
      const r = await removeFetch("POST", `${rmvQuery()}&expect=${encodeURIComponent(going.join(","))}` + (keep.length ? `&keep=${encodeURIComponent(keep.join(","))}` : ""));
      if ((r.kind === "changed" || r.kind === "blocked") && r.plan && rmv === mine) {   // something changed or blocked: show updated plan & blockers
        toast(r.error || (r.kind === "blocked" ? tr("Cannot be deleted now") : tr("The contents changed. Please check again.")));
        rmv.plan = r.plan;
        rmv.busy = false;
        await loadModels();
        redraw();
        return;
      }
      if (!r.ok) throw new Error(r.error || (r.kind === "blocked" ? tr("Cannot be deleted now") : r.kind === "changed" ? tr("The contents changed. Please check again.") : tr("Could not delete some files.")));
      toast(r.freed_bytes > 0 ? tr("Deleted. {0} freed.", [fmtSize(r.freed_bytes)]) : tr("Deleted."));
    } catch (e) { toast(e.message); }
    rmv = null;
    await loadModels();
    redraw();
  }
  function removePanel() {
    const out = [];
    const acts = [];
    if (rmv.error) out.push(h("div", { class: "msel-note fit-warn" }, rmv.error));
    else if (!rmv.plan) out.push(h("div", { class: "msel-note" }, tr("Checking what can be deleted…")));
    else {
      const p = rmv.plan;
      const rows = [...p.items, ...p.engines.map((e) => ({ id: e.id, name: tr("Engine ({0})", [e.id]), why: "unused", bytes: e.bytes, blockers: [] }))];
      const blocked = !p.ok || rows.some((r) => r.blockers.length);
      if (!rows.length) out.push(h("div", { class: "msel-note" }, tr("There is nothing to delete.")));
      else {
        if (blocked) out.push(h("div", { class: "msel-note fit-warn" }, tr("Cannot be deleted now")));
        const optional = rows.filter((r) => r.why === "unused");
        for (const r of rows) {
          // a part or an engine that only becomes unused: ticked, and the tick can be taken off (it then stays on the PC)
          const cb = r.why === "unused" && !blocked ? h("input", {
            type: "checkbox", checked: !rmv.keep.has(r.id), disabled: rmv.busy,
            onchange: (e) => { if (!rmv) return; if (e.target.checked) rmv.keep.delete(r.id); else rmv.keep.add(r.id); },
          }) : null;
          out.push(h(cb ? "label" : "div", { class: "msel-note" }, cb, cb ? " " : null, `${r.name} · ${fmtSize(r.bytes)}`));
          for (const b of r.blockers) out.push(h("div", { class: "msel-note fit-warn" }, tr(REMOVE_WHY[b] || REMOVE_WHY.unmanaged)));
        }
        if (!blocked) {
          if (optional.length && !rmv.unused) out.push(h("div", { class: "msel-note" }, tr("No other model uses these. Unticked items are kept.")));
          out.push(h("div", { class: "msel-note" }, tr("Deleted files do not go to the Recycle Bin. You can download them again.")));
          acts.push(h("button", { class: "btn slim danger", type: "button", disabled: rmv.busy, onclick: (e) => { e.stopPropagation(); doRemove(rows.map((r) => r.id)); } }, tr("Delete")));
        }
      }
    }
    acts.push(h("button", { class: "btn slim ghost", type: "button", disabled: rmv.busy, onclick: (e) => { e.stopPropagation(); closeRemove(); } }, tr("Cancel")));
    return h("div", { class: "rm-panel" }, out, h("div", { class: "model-acts" }, acts));
  }
  let closed = false;
  let timer = null;

  function defaultSel() {
    const L = Models.list;
    const ms = ((L && L.models) || []).filter((x) => !x.pending);
    const listed = ms.filter((x) => x.recommend !== false);   // 12/27: a pack being tested is never the page's own choice while there is another
    const own = listed.length ? listed : ms;
    const active = own.filter((x) => !x.legacy);
    const pool = active.length ? active : own;
    if (wantLight && pool.length) {
      const light = pool.filter((x) => !x.shape);
      const lm = (light.length ? light : pool).slice().sort((a, b) => (a.experts_gib || 0) - (b.experts_gib || 0))[0];
      return { model: lm.id, r: lm.default_r || Spec.rec(lm) || 7 };
    }
    const ok = (id) => { const m = ms.find((x) => x.id === id); return m && m.local.complete ? m : null; };
    const run = L && L.running;
    const m = (run && ms.find((x) => x.id === run.model)) || (L && L.choice && ok(L.choice.model))
      || pool.find((x) => x.recommended && x.local.complete) || pool.find((x) => x.local.complete)
      || own.find((x) => x.local.complete) || ms.find((x) => x.local.complete) || pool.find((x) => x.recommended) || pool[0] || ms[0];
    if (!m) return null;
    const rec = Spec.rec(m);
    const r = run && run.model === m.id && run.r ? run.r : L.choice && L.choice.model === m.id && L.choice.r ? L.choice.r : rec || m.default_r || 7;
    return { model: m.id, r: SHOWN_R.includes(r) && !(Spec.v && Spec.v.tail_skip_off) ? r : rec || 7 };   // 12/27: tail_skip_off: R10 only (composer.js shownR)
  }


  function act(fn) {
    return async (e) => {
      e.stopPropagation();
      try { await fn(); } catch (err) { toast(err.message); }
      await loadModels();
      render();
    };
  }

  function modelItem(m, itemOpts) {
    const L = Models.list;
    const isLegacy = !!(itemOpts && itemOpts.legacy);
    const isRec = !isLegacy && (itemOpts && typeof itemOpts.recommended === "boolean" ? itemOpts.recommended : !!m.recommended);
    const desc = modelDesc(m);
    if (m.pending) {
      return h("div", { class: "msel-item strata-model pending", "aria-disabled": "true" },
        h("div", { class: "msel-text" },
          h("div", { class: "msel-name" }, m.name, h("span", { class: "model-tags" }, [h("span", { class: "mini model-tag" }, tr("Coming soon"))])),
          desc ? h("div", { class: "msel-note" }, desc) : null));
    }
    const d = m.download;
    const on = sel && sel.model === m.id;
    const tags = [];
    if (isRec) tags.push(h("span", { class: "mini model-tag rec" }, tr("Recommended")));
    if (m.running) tags.push(h("span", { class: "mini model-tag" }, tr("Running")));
    const lines = desc ? [h("div", { class: "msel-note" }, desc)] : [];
    const loc = m.local;
    const onDiskBytes = (loc.have_bytes || 0) + (loc.partial_bytes || 0) + (loc.junk_bytes || 0);
    let have = loc.complete
      ? tr("Downloaded · {0}", [fmtGiB(loc.total_bytes)]) + (loc.verified ? tr(" · files checked") : "")
      : onDiskBytes > 0 ? tr("Partly downloaded · {0} of {1}", [fmtGiB(onDiskBytes), fmtGiB(loc.total_bytes)])
        : tr("Not downloaded · {0}", [fmtGiB(loc.total_bytes)]);
    lines.push(h("div", { class: "msel-note" }, have));
    lines.push(h("div", { class: `msel-note${m.fits ? "" : " fit-warn"}` }, m.fits
      ? tr("Runs fine on this PC", [I18n.num(Math.round(m.experts_gib * 10) / 10)])
      : m.blocked === "vram" ? tr("This PC's GPU cannot run it. It needs {0} GB of VRAM or more.", [m.vram_need_gb])   // 12/27 (0.3.0): low-VRAM cards only
      // 0.2.1 #12 (12/13 engine 3; engine 1's nit of 12/12): the recommended row when no size fits is the fastest here even when its
      // VRAM is short - the row said "slow" under the heading "{1} runs fastest on this PC."
      : m.recommended && m.short === "vram" ? tr("This PC does not have enough VRAM for it, but it is still the fastest model here.")
      : m.short === "vram" ? tr("Slow on this PC (not enough VRAM)")
      // 12/12 (the person 10:4x through the manager): the row recommended when no size fits (the smallest body) reads part of it from the SSD
      // too, but it is the fastest here - only then this text
      : m.recommended && m.short === "ram" ? tr("This PC reads part of it from the SSD, but it is still the fastest model here.")
      : m.fits_ram_gib ? tr("This model is for {0} GB of RAM. This PC ({1} GB) reads part of it from the SSD, so it is slower.", [m.fits_ram_gib, Math.round(L.ram_gib)])
      : tr("Slow on this PC (not enough RAM)", [I18n.num(L.ram_gib), I18n.num(Math.round(m.experts_gib * 10) / 10)])));
    if (m.shared_missing && m.shared_missing.length) {
      lines.push(h("div", { class: "msel-note fit-warn" }, tr("Missing files: {0}", [m.shared_missing.join(", ")])));
    }
    const acts = [];
    const qm = queueOf(m.id);
    if (qm && !qm.active && !dlActive(m)) {   // 11/17 W1: on the list, its turn has not come
      const ahead = modelsAhead(m.id);
      lines.push(h("div", { class: "msel-note" }, ahead ? tr("Waiting · {0} ahead", [ahead]) : tr("Waiting · next")));
      acts.push(h("button", { class: "btn slim ghost", type: "button", onclick: act(() => modelsPost("cancel", m.id)) }, tr("Take off the list")));
    } else if (dlActive(m)) {
      const [pct, text] = progressText(d);
      const fill = h("div", { class: "ctx-fill" });
      fill.style.width = `${pct}%`;
      const t = h("div", { class: "msel-note dl-text" }, text);
      prog.set(m.id, { fill, text: t });
      lines.push(h("div", { class: "ctx-bar dl-bar" }, fill), t);
      acts.push(h("button", { class: "btn slim ghost", type: "button", onclick: act(() => modelsPost("cancel", m.id)) },
        d.state === "verifying" || d.mode === "verify" ? tr("Stop the check") : tr("Stop the download")));
    } else {
      if (d && d.state === "failed" && d.error) lines.push(h("div", { class: "msel-note fit-warn" }, dlFailText(d)));
      if (d && (d.state === "stopped" || d.state === "interrupted") && !loc.complete) {
        const pct = d.total_bytes ? Math.floor((100 * (d.done_bytes || 0)) / d.total_bytes) : null;
        lines.push(h("div", { class: "msel-note" }, pct != null ? tr("Download stopped at {0}%", [pct]) : tr("Download stopped")));
      }
      if (d && d.state === "done" && d.mode === "download" && loc.complete) lines.push(h("div", { class: "msel-note ok-note" }, tr("Download complete")));
      if (d && d.state === "done" && d.mode === "verify" && loc.verified) lines.push(h("div", { class: "msel-note ok-note" }, tr("The files are fine")));
      const busyOther = L.active && L.active !== m.id;
      // 11/17 W1: the button is always on: another download may be running, this one then waits its turn (D: the shared parts the
      // model lacks come with it, so the size on the button includes them)
      const press = act(async () => {
        sel = { model: m.id, r: rPicked && sel ? sel.r : Spec.rec(m) || 7 }; picked = true;   // 12/08: the R follows the model unless pressed
        const wait = !!(L.queue && L.queue.length);
        await modelsPost("download", m.id);
        if (wait) toast(tr("Added to the list. It starts after the others."));
      });
      if (!loc.complete && m.blocked === "vram") {
        // 12/27 (0.3.0): it cannot run here, so there is no download to press (a partial one can still be deleted below)
      } else if (!loc.complete) {
        const resume = loc.have_bytes + loc.partial_bytes > 0;
        acts.push(h("button", { class: "btn slim primary", type: "button", onclick: press },
          resume ? tr("Resume the download") : tr("Download ({0})", [fmtGiB(loc.total_bytes - loc.have_bytes + (m.shared_bytes || 0))])));
      } else {
        if (m.shared_pending && m.shared_pending.length) {
          // 12/12 (the person 10:4x through the manager): only the optional picture part is left: the button says what it is
          acts.push(h("button", { class: "btn slim primary", type: "button", onclick: press }, m.shared_picture_only
            ? tr("Download the picture-reading part ({0}, optional)", [fmtGiB(m.shared_bytes || 0)])
            : tr("Download the shared parts ({0})", [fmtGiB(m.shared_bytes || 0)])));
        }
        if (!loc.verified && !m.running) acts.push(h("button", { class: "btn slim ghost", type: "button", disabled: busyOther, onclick: act(() => modelsPost("verify", m.id)) }, tr("Check the files")));
      }
      // 12/19 (0.3.0 P2c) + 0.3.1 P1-3: anything of this model on disk (including partial/junk/truncated files) is deletable when not running
      if (canRemove(L) && !m.running && onDiskBytes > 0 && !(rmv && rmv.key === m.id)) {
        acts.push(h("button", { class: "btn slim ghost", type: "button", onclick: (e) => { e.stopPropagation(); openRemove({ id: m.id }); } }, tr("Delete from this PC")));
      }
    }
    const item = h("div", {
      class: `msel-item strata-model${on ? " current" : ""}`, role: "radio", tabindex: "0", "aria-checked": on ? "true" : "false",
      // 12/08 (audit 8a): a Sync R4 carried over to Melc (recommended R10) started Melc at R4: the R follows the model unless pressed
      onclick: (e) => { if (e.target.closest("button, .rm-panel")) return; sel = { model: m.id, r: rPicked && sel ? sel.r : Spec.rec(m) || m.default_r || 7 }; picked = true; render(); },
      onkeydown: (e) => { if ((e.key === "Enter" || e.key === " ") && e.target === e.currentTarget) { e.preventDefault(); e.currentTarget.click(); } },
    },
    h("div", { class: "msel-text" },
      h("div", { class: "msel-name" }, m.name, tags.length ? h("span", { class: "model-tags" }, tags) : null),
      lines, acts.length ? h("div", { class: "model-acts" }, acts) : null, rmv && rmv.key === m.id ? removePanel() : null),
    on ? h("span", { class: "msel-check", html: ICONS.check }) : null);
    return item;
  }

  function renderModels() {
    const L = Models.list;
    const show = !!(L && L.models && L.models.length);
    listBox.classList.toggle("hidden", !show);
    rBox.classList.toggle("hidden", !show);
    why.classList.toggle("hidden", !show);
    if (!show) return;
    if (!sel || !picked) sel = defaultSel();
    const grouped = ModelFamilies.classify(L);
    const spec = ModelFamilies.specOf(L, Spec.v);
    const liveRunModel = (L.models.find((m) => m.running) || {}).id || (L.running && L.running.model) || null;
    if (!groupsInit || (!userToggledAcc && liveRunModel && liveRunModel !== initRunModel)) {
      groupsInit = true;
      initRunModel = liveRunModel;
      openGroups.clear();
      legacyOpen = false;
      const openForId = (targetId) => {
        if (!targetId) return false;
        const hitFam = grouped.families.find((f) => f.models.some((m) => m.id === targetId));
        if (hitFam) { openGroups.add(hitFam.id); return true; }
        if (grouped.legacy.some((m) => m.id === targetId)) { legacyOpen = true; return true; }
        return false;
      };
      const dlM = L.models.find((m) => dlActive(m) || queueOf(m.id));
      // 0.3.0-beta.2: initially open ONLY the single group containing the active/running model
      // (or active download, or selected/first family when stopped); keep all other pulldowns closed.
      if (!openForId(liveRunModel) && !openForId(dlM && dlM.id) && !openForId(sel && sel.model) && grouped.families.length) {
        openGroups.add(grouped.families[0].id);
      }
    }
    const key = JSON.stringify([sel, [...openGroups].sort(), legacyOpen, rmv && rmv.key, rmv && rmv.busy, !!(rmv && rmv.plan), rmv && rmv.error,
      Spec.v && Spec.v.recommended_r, Spec.v && Spec.v.recommended_r_melc, L.active, L.ram_gib, L.vram_gib, L.running, canRemove(L), L.unused,
      L.models.map((m) => [m.id, m.local.complete, m.local.verified, (m.local.have_bytes || 0) + (m.local.partial_bytes || 0) + (m.local.junk_bytes || 0) > 0,
        m.download && m.download.state, m.download && m.download.mode, m.download && m.download.error, m.running, m.recommended, m.fits, m.short, m.shared_missing,
        m.shared_pending, m.shared_bytes]), (L.queue || []).map((q) => [q.id, q.active]),
      (L.shared || []).map((x) => [x.id, x.local.complete, x.download && x.download.state, x.download && x.download.error])]);
    if (key === shownKey) {
      for (const m of L.models) {
        const p = prog.get(m.id);
        if (p && dlActive(m)) { const [pct, text] = progressText(m.download); p.fill.style.width = `${pct}%`; p.text.textContent = text; }
      }
      const ps = prog.get("shared");
      const cur = (L.queue || []).find((q) => q.kind === "shared" && q.active);
      const sd = cur && (L.shared || []).find((x) => x.id === cur.id);
      if (ps && sd && sd.download) { const [pct, text] = progressText(sd.download); ps.fill.style.width = `${pct}%`; ps.text.textContent = text; }
      return;
    }
    shownKey = key;
    prog.clear();
    const sharedEl = sharedRow(L, act(() => stopSharedParts()), (fill, text) => prog.set("shared", { fill, text }));
    const open = !!(rmv && rmv.unused);
    const unusedEl = canRemove(L) && ((L.unused && L.unused.count) || open) ? h("div", { class: "msel-item strata-model" }, h("div", { class: "msel-text" },
      h("div", { class: "msel-name" }, tr("Unused data")),
      h("div", { class: "msel-note" }, tr("No model on this PC uses it · {0}", [fmtSize((L.unused && L.unused.bytes) || 0)])),
      open ? removePanel() : h("div", { class: "model-acts" }, h("button", { class: "btn slim ghost", type: "button", onclick: () => openRemove({ unused: true }) }, tr("Delete…"))))) : null;

    const accEls = grouped.families.map((fam) => {
      const expanded = openGroups.has(fam.id);
      const recFam = ModelFamilies.recommendInFamily(fam.models, spec);
      const famInstalled = fam.models.filter((m) => m.local && m.local.complete).length;
      const famTotal = fam.models.length;
      const famTags = [];
      if (fam.models.some((m) => m.running)) famTags.push(h("span", { class: "mini model-tag rec" }, tr("Running")));
      else if (fam.models.some((m) => dlActive(m) || queueOf(m.id))) famTags.push(h("span", { class: "mini model-tag" }, tr("Downloading…")));
      const countBadge = h("span", { class: "mini model-acc-count" },
        famInstalled > 0 ? tr("Installed {0} / {1}", [famInstalled, famTotal]) : trp("{0} model", "{0} models", famTotal));
      const head = h("button", {
        class: `model-acc-head${expanded ? " open" : ""}`, type: "button",
        "data-family": fam.id, "aria-expanded": expanded ? "true" : "false",
        onclick: () => { userToggledAcc = true; if (openGroups.has(fam.id)) openGroups.delete(fam.id); else openGroups.add(fam.id); render(); },
      },
      h("div", { class: "model-acc-title" },
        h("div", { class: "msel-name" }, fam.name, famTags.length ? h("span", { class: "model-tags" }, famTags) : null),
        h("div", { class: "msel-note muted" }, fam.base_model)),
      h("div", { class: "model-acc-meta" },
        countBadge,
        h("span", { class: `model-acc-chev${expanded ? " open" : ""}`, "aria-hidden": "true" }, expanded ? "▾" : "▸")));
      const items = expanded ? h("div", { class: "model-acc-body" }, fam.models.map((m) => modelItem(m, { recommended: !!recFam && recFam.id === m.id, legacy: false }))) : null;
      return h("div", { class: `msel-group model-acc${expanded ? " open" : ""}`, "data-family": fam.id }, head, items);
    });

    let legacyEl = null;
    if (grouped.legacy.length) {
      const legInstalled = grouped.legacy.filter((m) => m.local && m.local.complete).length;
      const legTotal = grouped.legacy.length;
      const legTags = [h("span", { class: "mini model-tag model-tag-legacy" }, tr("Legacy"))];
      if (grouped.legacy.some((m) => m.running)) legTags.unshift(h("span", { class: "mini model-tag rec" }, tr("Running")));
      const legCountBadge = h("span", { class: "mini model-acc-count" },
        legInstalled > 0 ? tr("Installed {0} / {1}", [legInstalled, legTotal]) : trp("{0} model", "{0} models", legTotal));
      const legHead = h("button", {
        class: `model-acc-head model-legacy-head${legacyOpen ? " open" : ""}`, type: "button",
        "data-legacy-toggle": "1", "aria-expanded": legacyOpen ? "true" : "false",
        onclick: () => { userToggledAcc = true; legacyOpen = !legacyOpen; render(); },
      },
      h("div", { class: "model-acc-title" },
        h("div", { class: "msel-name" }, tr("Legacy models"), h("span", { class: "model-tags" }, legTags)),
        h("div", { class: "msel-note muted" }, trp("{0} model", "{0} models", legTotal))),
      h("div", { class: "model-acc-meta" },
        legCountBadge,
        h("span", { class: `model-acc-chev${legacyOpen ? " open" : ""}`, "aria-hidden": "true" }, legacyOpen ? "▾" : "▸")));
      const legBody = legacyOpen ? h("div", { class: "model-acc-body" }, grouped.legacy.map((m) => modelItem(m, { recommended: false, legacy: true }))) : null;
      legacyEl = h("div", { class: `msel-group model-acc model-legacy${legacyOpen ? " open" : ""}`, "data-legacy": "1" }, legHead, legBody);
    }

    listBox.replaceChildren(
      h("div", { class: "set-label muted small" }, tr("Model")),
      ...accEls,
      ...(sharedEl ? [h("div", { class: "msel-group" }, sharedEl)] : []),
      ...(unusedEl ? [h("div", { class: "msel-group" }, unusedEl)] : []),
      ...(legacyEl ? [legacyEl] : []),
    );
    const activeNonLegacy = L.models.filter((m) => !m.legacy);
    const rec = activeNonLegacy.find((m) => m.recommended) || L.models.find((m) => m.recommended);
    if (rec && !grouped.hasV2) {
      const bigger = activeNonLegacy.filter((m) => !m.shape && !m.fits && (m.experts_gib || 0) > (rec.experts_gib || 0)).map((m) => m.name);
      why.textContent = !rec.fits ? tr("{1} runs fastest on this PC.", [I18n.num(L.ram_gib), rec.name])
        : bigger.length ? tr("{1} is recommended for this PC.", [I18n.num(L.ram_gib), rec.name, bigger.join(", ")])
          : tr("{1} also runs well on this PC.", [I18n.num(L.ram_gib), rec.name]);
      why.classList.remove("hidden");
    } else {
      why.textContent = "";
      why.classList.add("hidden");
    }
    const choice = (r, label) => h("button", {
      class: `chip${sel.r === r ? " on" : ""}`, type: "button", "aria-pressed": sel.r === r ? "true" : "false",
      onclick: () => { sel = { ...sel, r }; picked = true; rPicked = true; render(); },
    }, label);
    const selM = L.models.find((m) => sel && m.id === sel.model);   // 12/08: the chosen model (a Melc row has a shape)
    rBox.replaceChildren(h("div", { class: "set-label muted small" }, tr("Tail skip at start")),
      // 11/15 本人: R4・R7・R10 の 3 択と推奨の印．起動時の tail skip は API を別のソフトから使うときだけ効く
      h("div", { class: "set-choices" }, SHOWN_R.filter((r) => r === 10 || !(Spec.v && Spec.v.tail_skip_off)).map((r) => choice(r, Spec.v && Spec.rec(selM) === r ? `${rLabel(r)} · ${tr("Recommended for this PC")}` : rLabel(r)))),
      Spec.v ? h("div", { class: "set-note muted small" }, Spec.reason(selM)) : null,
      h("div", { class: "set-note muted small strata-r-note" }, tr("Applies only when another program uses the API.")));
  }

  function render() {
    const st = Store.S.strata;
    const job = st && st.job;
    const working = strataJobRunning();
    state.replaceChildren(strataPill(), ...(st && st.online && st.model ? [h("span", { class: "muted small" }, strataPresetName(st.model, st.model_row))] : []));
    if (job) {
      const secs = Math.round(((job.endedAt || Date.now()) - job.startedAt) / 1000);
      const preset = job.kind === "start" ? jobName(job) : null;
      const head = job.kind === "start"
        ? (working ? (preset ? (job.restart ? tr("Switching to {0} ({1} s)", [preset, secs]) : tr("Starting with {0} ({1} s)", [preset, secs])) : tr("Starting ({0} s)", [secs]))
          : job.code === 0 ? (preset ? tr("Started with {0} ({1} s)", [preset, secs]) : tr("Started ({0} s)", [secs]))
            : (preset ? tr("Start with {0} failed (exit code {1})", [preset, job.code]) : tr("Start failed (exit code {0})", [job.code])))
        : (working ? tr("Stopping ({0} s)", [secs])
          : job.code === 0 ? tr("Stopped ({0} s)", [secs]) : tr("Stop failed (exit code {0})", [job.code]));
      // 11/16 係 G2（本人の決めた文）: 起動の道具が「ほかのアプリの RAM を追い出しています」と書いてから，その終わりの行が来るまでの間，段の文を足す．
      // 終わりの行は ramsqueeze.run の why（追い出しました／ほとんどありませんでした）か detail（失敗・off）や，次の段（PC の調べ・RAM の枠）．未確認: 実機の行の並び
      const tail = job.tail || [];
      let sq = -1;
      // 12/18（段 2 の総点検の F1．エンジン 3）: 0.2.1 から起動器の文は「メモリを空けています。」（段 1 と，0.2.2 の段 2 の前）．前の文も残す．
      // 終わりは前の文に加えて，段 1 の後の「PC を調べています」，段 2 の後の「〜で起動します。」「メモリを X GiB 空けました。」，起動の止まり
      for (let i = tail.length - 1; i >= 0; i--) if (/RAM を追い出しています|メモリを空けています/.test(tail[i])) { sq = i; break; }
      const sqDone = sq >= 0 && tail.slice(sq + 1).some((x) => /追い出しました|追い出せる分|追い出しに失敗|追い出しません|RAM の枠|エンジンを起こ|PC を調べています|で起動します|空けました|起動できません|使えません/.test(x));
      const step = working && job.kind === "start" && sq >= 0 && !sqDone ? [tr("Pushing out other apps' memory.")] : [];
      logBox.textContent = [head, ...step, ...tail].join("\n");
      logBox.classList.remove("hidden");
    } else {
      logBox.classList.add("hidden");
    }
    const online = !!(st && st.online);
    seatBox.classList.toggle("hidden", !SeatShort.noted());
    if (SeatShort.noted() && !seatBox.firstChild) seatBox.replaceChildren(h("div", { class: "seat-short-text" }, tr("The GPU memory was not enough to start this model. A lighter model is likely to start.")));
    const ram = DSH_CONFIG.strataRamGiB;
    const L = Models.list;
    if (L && L.models) {
      L.running = liveRunning();
      for (const x of L.models) x.running = !!L.running && L.running.model === x.id;
    }
    if (!L || !L.models || !L.models.length) {
      // the 11/9 sheet: two start buttons (an old relay, or the list not read yet)
      renderModels();
      btn.disabled = working || !st;
      btn2.disabled = working || !st;
      btn.className = `btn wide-in ${online ? "danger" : "primary"}`;
      btn.textContent = working ? tr("Working…") : online ? tr("Stop Strata") : tr("Start {0} (usual)", [STRATA_PRESETS.syncm]);
      btn2.textContent = tr("Start {0} (fast)", [STRATA_PRESETS.syncs]);
      btn2.className = "btn wide-in ghost";
      btn2.classList.toggle("hidden", online || working || (!Models.legacy && !Models.error));
      btn.onclick = () => run(() => (online ? stopStrata() : startStrata("syncm")));
      btn2.onclick = () => run(() => startStrata("syncs"));
      note.textContent = online
        ? (ram ? tr("Stopping frees about {0} GiB of RAM.", [ram]) : tr("Stopping frees RAM."))
        : tr("{0} is the usual setting (higher quality). {1} decodes faster but with lower quality.", [STRATA_PRESETS.syncm, STRATA_PRESETS.syncs])
          + tr(" Both can read images. Other apps are pushed out to the page file before loading, so the PC is slow for a while (1–2 min).");
      if (!Models.legacy && !Models.error && !L) note.textContent += `\n${tr("Reading the model list…")}`;
      return;
    }
    renderModels();
    const lau = !!L.launcher && typeof Setup !== "undefined";
    if (lau !== (extra.childElementCount > 0)) {
      extra.replaceChildren(...(lau ? [
        sheetItem("gear", tr("Strata settings"), () => Setup.openSettingsSheet()),   // 11/20 0.1.3 本人: 「Strata の設定」
        sheetItem("power", tr("Stop…"), () => Setup.openStopSheet()),
      ] : []));
    }
    const m = modelOf(sel.model);
    const label = m ? `${m.name} R${sel.r}` : "";
    const run0 = L.running;
    const same = online && run0 && run0.model === sel.model && (!run0.r || run0.r === sel.r);
    const ready = !!m && m.local.complete && !dlActive(m) && !(m.shared_missing && m.shared_missing.length) && m.blocked !== "vram";
    btn.disabled = working || !st || (!same && !ready);
    btn2.disabled = working || !st;
    if (working) {
      btn.className = "btn wide-in primary";
      btn.textContent = tr("Working…");
      btn2.classList.add("hidden");
    } else if (!online) {
      btn.className = "btn wide-in primary";
      btn.textContent = tr("Start {0}", [label]);
      btn2.classList.add("hidden");
      btn.onclick = () => run(() => startStrata(m.preset, { model: m.id, r: sel.r, name: label }));
    } else if (same) {
      btn.className = "btn wide-in danger";
      btn.textContent = tr("Stop Strata");
      btn2.classList.add("hidden");
      btn.onclick = () => run(() => stopStrata());
    } else {
      btn.className = "btn wide-in primary";
      btn.textContent = tr("Switch to {0}", [label]);
      btn2.className = "btn wide-in ghost";
      btn2.textContent = tr("Stop Strata");
      btn2.classList.remove("hidden");
      btn.onclick = () => run(() => startStrata(m.preset, { model: m.id, r: sel.r, name: label, restart: true }));
      btn2.onclick = () => run(() => stopStrata());
    }
    const runM = run0 && modelOf(run0.model);
    const stopRam = runM && runM.experts_gib ? Math.round(runM.experts_gib) : ram;
    note.textContent = online
      ? (stopRam ? tr("Stopping frees about {0} GiB of RAM.", [stopRam]) : tr("Stopping frees RAM."))
        + (same ? "" : tr(" Switching takes 1–2 minutes."))
      : tr("Starting takes 1–2 minutes, and the PC is slow meanwhile.");
    if (L && L.vision_available === false && L.backend === "vulkan") {
      note.textContent += `\n${tr("Image reading is not available with the Vulkan backend on this PC (text chat works normally).")}`;
    }
    if (st && st.ssd_save_paused_low_disk) {
      const floorGiB = Math.max(1, Math.round(((st.ssd_save_paused_info && st.ssd_save_paused_info.floor_bytes) || (10 * 2 ** 30)) / (2 ** 30)));
      note.textContent += `\n${tr("Session cache saving is paused because free disk space is under {0} GiB.", [floorGiB])}`;
    }
    if (m && !m.local.complete) note.textContent += tr(" {0} is not downloaded.", [m.name]);
    if (m && m.short === "ram" && m.fits_ram_gib) note.textContent += `
${m.recommended ? tr("This PC reads part of it from the SSD, but it is still the fastest model here.")   // 12/12: the recommended row when no size fits
  : tr("This model is for {0} GB of RAM. This PC ({1} GB) reads part of it from the SSD, so it is slower.", [m.fits_ram_gib, Math.round(L.ram_gib)])}`;   // 11/17 係 W6
    if (typeof EnvCheck !== "undefined") EnvCheck.strata(state, btn, online && same);   // 11/15 係 C env: not supported -> no start
  }

  async function run(fn) {
    btn.disabled = true;
    btn2.disabled = true;
    try {
      await fn();
    } catch (e) {
      toast(e.message);
    }
    render();
  }

  async function poll() {
    if (!Spec.v) await Spec.load();
    await loadModels();
    if (closed) return;
    render();
    const fast = (Models.list && (Models.list.active || (Models.list.queue || []).length)) || strataJobRunning();
    timer = setTimeout(poll, fast ? 1000 : 4000);
  }

  const off = Store.on((topic) => { if (topic === "strata" || topic === "sessions") render(); });
  const memBox = typeof MemView !== "undefined" ? MemView.inline() : null;   // 11/17 係 W5: the memory box (hidden unless the launcher relay answers)
  openSheet([h("div", { class: "sheet-title" }, "Strata"), seatBox, state, note, memBox, listBox, why, rBox, btn, btn2, logBox, extra],
    { onClose: () => { closed = true; clearTimeout(timer); off(); } });
  render();
  poll();
}

// --- the speed under each message ---
// A message is matched to Strata's record of its request by the output tokens (dsh's usage.outputTokens is Strata's
// output_tokens) and the time it ended (the event's time; Strata's start + duration). Lookups are batched; one for a
// message that just ended is retried for a while, since the relay may not have seen its request yet.
// 12/26 engine 3 (the owner: about 2 s until the numbers came): asked at once and with fresh=1 (the relay asks Strata then); not found: again
// after 100, 200, 400 and 800 ms, then every 3 s as before.  A new message does not wait for an older one's 3 s.
const Speeds = (() => {
  const rows = new Map(); // Strata's request id -> {id, end, out, tps, first, dur, ...}
  const RECENT_MS = 90000;
  const RETRY_MS = [100, 200, 400, 800];
  const TRIES = 12;       // the last about 25 s after the message
  let wanted = [];
  let timer = null;
  let due = 0;

  function arm(ms) {      // the sooner of what is set and this
    const at = Date.now() + ms;
    if (timer && due <= at) return;
    if (timer) clearTimeout(timer);
    due = at;
    timer = setTimeout(run, ms);
  }

  function find(w) {
    let best = null;
    for (const r of rows.values()) {
      if (r.out !== w.out) continue;
      const d = Math.abs(r.end - w.at);
      if (d < 20000 && (!best || d < best.d)) best = { r, d };
    }
    return best && best.r;
  }

  function fill(el, r) {
    let tps = r.tps;
    if (tps == null && r.dur) {
      const s = r.dur - (r.first || 0); // no decode clock (a cancelled request): from its whole answer time
      if (s > 0) tps = r.out / s;
    }
    if (tps == null) return;
    // 10/31: the prefill speed too (prompt tokens read ÷ the time they took), when the relay kept them (rows from
    // 10/31 18:50 on). A read of a few tokens says little about the speed, so below 64 only the count is shown.
    let pre = "";
    const read = r.read != null ? r.read
      : (r.prompt != null && r.reused != null && r.finish !== "cancel" ? Math.max(0, r.prompt - r.reused) : null);
    if (read != null && r.pms) {
      pre = read >= 64 ? tr("prefill {0} tok/s ({1} tokens) · ", [fmtN(Math.round(read / (r.pms / 1000))), fmtN(read)])
        : tr("prefill {0} tokens · ", [fmtN(read)]);
    }
    el.textContent = `${pre}${pre ? "decode " : ""}${tr("{0} tok/s · {1} tokens", [tps.toFixed(1), fmtN(r.out)])}`;
    el.classList.remove("hidden");
  }

  async function run() {
    timer = null;
    const list = wanted.filter((w) => w.el.isConnected || !w.placed);
    wanted = [];
    const need = list.filter((w) => { const r = find(w); if (r) fill(w.el, r); return !r; });
    if (!need.length) return;
    const from = Math.min(...need.map((w) => w.at)) - 60000;
    const to = Math.max(...need.map((w) => w.at)) + 60000;
    const fresh = need.some((w) => Date.now() - w.at < RECENT_MS) ? "&fresh=1" : "";
    try {
      const r = await (await fetch(`/m/strata/requests?from=${from}&to=${to}${fresh}`, { cache: "no-store" })).json();
      for (const x of r.items || []) rows.set(x.id, x);
    } catch { /* the relay is away: the recent ones are asked again below */ }
    let next = null;
    for (const w of need) {
      if (w.el.isConnected || w.tries >= RETRY_MS.length) w.placed = true;   // 12/26: the first looks may come before the line is on the page
      const r = find(w);
      if (r) fill(w.el, r);
      else if (Date.now() - w.at < RECENT_MS && w.tries++ < TRIES) {
        wanted.push(w);
        const ms = RETRY_MS[w.tries - 1] ?? 3000;
        next = next == null ? ms : Math.min(next, ms);
      }
    }
    if (next != null) arm(next);
  }

  return {
    // el: an empty, hidden line under the message; it is filled when the request is found.
    request(el, out, at) {
      wanted.push({ el, out, at, tries: 0, placed: false });
      arm(Date.now() - at < RECENT_MS ? 0 : 50);
    },
  };
})();
