"""12/07 engine 3 (the manager 11:22; the author's GO 11:21 as relayed: every item the GUI can set - the 1M-token switch, the guard
against mixed languages, the uncensor lever and the like - can be set from the CLI too).  A DRAFT for 0.2.0: nothing in app-1115 or any install changed.
Stdlib only.  It would sit in app-1115\\launcher\\ beside sync_home.py and be imported by sync_home / sync_launch / sync.py
(PATCHES-1207.md says where).

  SCHEMA_ROWS          the two script-guard settings for sync_home.SCHEMA (GUI and `sync settings set` alike)
  engine_features()    does the engine's serve know the script guard / the word guard (serve\\serve\\script_guard.py)
  guard_config()       what make_config puts into cfg\\auto.json for them: nothing at the defaults (auto.json as today)
  ONCE                 the `sync up` flags for one start: --long-context --long-sessions --refusal-reduction --script-guard
                       --script-guard-words --coexist ("auto" = the setting's default, as --ram-squeeze auto and the others)
  not_applied()        the flags a running engine / a running session proxy does not get (sync up reuses them)
  refusal_differs()    sync_launch.refusal_differs with a one-start --refusal-reduction counted as meant, not as "not yet"
  GUI / UP_FLAG / NO_UP the inventory: every setting on the screen, its `sync up` flag or why it has none
  switch_lines()       the head of `sync settings get`: the switches, their values, the commands that change them
"""
import os

# ------------------------------------------------------------------------------------------------- 1. the settings
SG_CHOICES = ("auto", "off")
SGW_CHOICES = ("on", "off")


def _choice(*vals):
    """the same check as sync_home._choice: the value itself, ValueError for another"""
    def f(v):
        v = str(v).strip().lower()
        if v not in vals:
            raise ValueError(f"{' か '.join(vals)} のどれか（{v!r} ではなく）")
        return v
    return f


# (help, parse, default) as sync_home.SCHEMA's rows.  The words are drafts for the person.
SCHEMA_ROWS = {
    "script_guard": ("言語混在防止（返事を頼みの文字の体系にそろえる．日本語の返事に混ざる簡体字などを抑える）auto（既定．入）か off．"
                     "次の起動から効く", _choice(*SG_CHOICES), "auto"),
    # 12/08 エンジン 3（本人の要望．管理 04:59）: 単語の守りも既定を入に（言語混在防止と同じく，明示して off にした時だけ切）
    "script_guard_words": ("言語混在防止の単語の守り（日本語などの文に混ざる英単語を抑える．頼みに書いた単語は残す）on（既定）か off．"
                           "script_guard が off の間は効かない．次の起動から効く", _choice(*SGW_CHOICES), "on"),
}


def engine_features(server_py):
    """{"script_guard": bool, "script_guard_words": bool} from the serve next to server_py (LAY["server_py"]).
    A serve without script_guard.py gives both False.  That was the development build engine-0.2.7-win1204
    (12/04); the released 0.2.0 has script_guard.py (its release notes; e0976f062 is in the sync-0.2.0 tags)."""
    p = os.path.join(os.path.dirname(server_py or ""), "script_guard.py")
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            t = f.read()
    except OSError:
        return {"script_guard": False, "script_guard_words": False}
    return {"script_guard": "def settings(" in t, "script_guard_words": "script_guard_words" in t}


def guard_config(s, feats):
    """-> (keys for cfg\\auto.json, notes to say).  s: the effective settings (sync_home.effective, with sync up's flags).
    The serve reads "script_guard" ("auto" | "off") and "script_guard_words" (true = its own 3.0, 0 / false = off) from the
    run config (script_guard.settings).
    12/08 (the person's wish, the manager 04:59): both default to on.  At the defaults "script_guard_words": true is written
    when the serve has the word guard (its own 3.0, the same as STRATA_SCRIPT_GUARD_WORDS=3); "off" (given) writes 0 or
    "script_guard": "off".  The notes are only for a value away from the default (the defaults say nothing on any engine)."""
    sg = s.get("script_guard") or "auto"
    sw = s.get("script_guard_words") or "on"
    out, notes = {}, []
    if not feats.get("script_guard"):
        if sg == "off":
            notes.append("このエンジンは言語混在防止を持っていないので、その設定は効きません。")
        return out, notes
    if sg == "off":
        out["script_guard"] = "off"
        return out, notes
    if sw == "on":
        if feats.get("script_guard_words"):
            out["script_guard_words"] = True
    elif feats.get("script_guard_words"):
        out["script_guard_words"] = 0      # off given: the serve's word guard off (no --token-marks, no table)
    return out, notes


# ------------------------------------------------------------------------------------------------- 2. sync up's flags for one start
# (flag, setting, choices, help).  "auto" is the setting's default (sync_home.effective), as --ram-squeeze auto: not the
# value in settings.json (leave the flag out for that).
ONCE = (
    ("--long-context", "long_context", ("on", "off", "auto"), "長い文脈（100 万語．Melc-L・Balt だけ）をこの起動だけ入・切（auto＝既定の切）"),
    ("--long-sessions", "long_sessions", ("off", "one", "auto"),
     "長い会話（262,144 語を超える）の保存を，この sync up が起こした会話の中継が動いている間だけ（auto＝既定の off．その間は"
     "画面や sync settings set の long_sessions より先に効く）"),
    ("--session-cache-mode", "session_cache_mode", ("auto", "ssd", "ram-only"),
     "会話切替キャッシュ（GH#26）：auto（既定．RAM 会話キャッシュ優先）・ssd（毎回 SSD 保存）・ram-only（切替時 SSD 書込 0）"),
    ("--refusal-reduction", "refusal_reduction", ("on", "off", "auto"), "拒否を減らす（無検閲・試験的）をこの起動だけ入・切（auto＝既定の切）"),
    ("--script-guard", "script_guard", ("auto", "off"), "言語混在防止をこの起動だけ切る off（auto＝既定の入）"),
    ("--script-guard-words", "script_guard_words", ("on", "off", "auto"),
     "言語混在防止の単語の守りをこの起動だけ入・切（auto＝既定の入．--script-guard off の時は効かない）"),
    ("--coexist", "coexist", ("on", "off", "auto"), "ほかのアプリと一緒に使うをこの起動だけ入・切（auto＝既定の切）"),
)
ENGINE_KEYS = ("long_context", "refusal_reduction", "script_guard", "script_guard_words", "coexist")   # reach the engine at its start
RELAY_KEYS = ("long_sessions", "session_cache_mode")                                                   # reach the session proxy at its start


def add_once_args(ap):
    for flag, key, ch, help_ in ONCE:
        ap.add_argument(flag, dest=key, default=None, choices=ch, help=help_)


def once_given(a):
    """{setting: value} of the flags given (None = not given)"""
    return {key: getattr(a, key) for _, key, _, _ in ONCE if getattr(a, key, None) is not None}


def not_applied(given, engine_reused, proxy_reused, relay_skipped=False):
    """-> [(flag, why)] of the flags this sync up cannot apply.  why: "engine" (sync up reuses a running engine:
    sync_launch.main "エンジンはすでに起動しています"), "proxy" (a listening session proxy is reused: sync_home.start_dsh starts it
    only `if not listening(proxy_port)`, and returns early when dsh, the relay and the proxy all run), "api_only" (--api-only
    starts no session proxy).  sync_launch asks before it calls start_dsh (engine 2's review B1 / M1: sync_home is not touched)"""
    flag = {key: f for f, key, _, _ in ONCE}
    out = []
    if engine_reused:
        out += [(flag[k], "engine") for k in ENGINE_KEYS if k in given]
    if relay_skipped:
        out += [(flag[k], "api_only") for k in RELAY_KEYS if k in given]
    elif proxy_reused:
        out += [(flag[k], "proxy") for k in RELAY_KEYS if k in given]
    return out


def not_applied_text(items):
    """one line for say(), or None"""
    if not items:
        return None
    parts = []
    for why, where, how in (("engine", "動いているエンジン", "sync down --engine"), ("proxy", "動いている会話の中継", "sync down --dsh")):
        fl = [f for f, w in items if w == why]
        if fl:
            parts.append(f"{'、'.join(fl)} は{where}には効きません（{how} の後に、もう一度 sync up）")
    fl = [f for f, w in items if w == "api_only"]
    if fl:
        parts.append(f"{'、'.join(fl)} は --api-only では会話の中継を起こさないので効きません")
    return "この起動だけの旗: " + "。".join(parts) + "。"


def refusal_differs(rs):
    """sync_launch.refusal_differs (12/04) and a one-start flag: when the last start was given --refusal-reduction (cfg\\auto.json
    "once"), its on/off is what was asked for, not a setting that has not reached the engine yet"""
    ls = rs.get("last_start")
    if ls and "refusal_reduction" in (ls.get("once") or {}):
        return False
    return (bool(ls) and rs.get("available", True) and ls.get("covered", not ls.get("shape"))
            and ls.get("on") != (rs.get("setting") == "on"))


# ------------------------------------------------------------------------------------------------- 3. the inventory
# Every setting on the screen (0.2.0's chat-0.2.0.zip public/*.js, read 12/07 11:4x; and the two new ones), where it is,
# and its `sync up` flag.  `sync settings set <name> <value|auto>` changes every one of them (the relay's /m/settings calls
# exactly that, so SCHEMA is the one list).
GUI = {
    "model": "setup.js 設定の「Model」",
    "tail_skip": "setup.js「Tail skip at start」",
    "ram_max_gib": "setup.js「RAM limit」",
    "vram_reserve_mib": "setup.js「VRAM kept free」",
    "ram_squeeze": "setup.js「Memory push-out」",
    "refusal_reduction": "setup.js「Fewer refusals」",
    "long_context": "setup.js「Long context (1M tokens)」（形のあるモデルがある時だけ）",
    "long_sessions": "setup.js「Long conversations」（同上）",
    "ui_lang": "setup.js の言語の選び",
    "context": "ctx-settings.js「コンテキスト」",
    "kv_format": "ctx-settings.js「K/V の形」",
    "update_parts": "update-view.js「部品も更新」",
    "coexist": "update-view.js「Use with other apps」",
    "lan_api": "update-view.js「Use from other devices (API)」（PC の画面だけ）",
    "lan_remote": "remote.js「スマホの接続」",
    "script_guard": "（新）setup.js「言語混在防止」",
    "script_guard_words": "（新）setup.js「英単語の混ざりも抑える」",
    "new_session_effort": "（12/09 直し 2）composer.js のモデルの選び・エフォートの選び（最後に選んだエフォートを画面が書く．設定の画面には出ない）",
    "gpu_device": "setup.js「GPU の選択」（gpu_choices）",
}
UP_FLAG = {   # the flags sync_launch.main has today (12/07 app-1115) and the new ones (ONCE)
    "model": "--model", "tail_skip": "--tail-skip（--preset は別名）", "ram_max_gib": "--ram-max-gib", "vram_reserve_mib": "--vram-reserve-mib",
    "ram_squeeze": "--ram-squeeze", "context": "--context", "kv_format": "--kv", "gpu_device": "--gpu-device",
    **{key: flag for flag, key, _, _ in ONCE},
}
NO_UP = {     # settings with no one-start flag, and why
    "ui_lang": "起動に関わらない（窓の言語．CLI の文は --lang en|ja か SYNC_LANG）",
    "update_parts": "起動に関わらない（アプリの更新の後に効く）",
    "lan_api": "この起動だけなら sync up --host 0.0.0.0（鍵は sync key new か --api-key）",
    "lan_remote": "dsh を起こし直した時に効く（今すぐは sync remote-apply）",
    "new_session_effort": "起動の旗は無い（新しい会話の最初のエフォート．起動の温めは，このエフォートの頭で温める．12/09 直し 2・3）",
}


def table_rows():
    """(setting, screen, settings set, sync up) for PATCHES-1207.md's table"""
    return [(k, GUI[k], "sync settings set " + k, UP_FLAG.get(k) or "なし：" + NO_UP[k]) for k in GUI]


# ------------------------------------------------------------------------------------------------- 4. sync settings get
SWITCHES = ("long_context", "long_sessions", "session_cache_mode", "refusal_reduction", "script_guard", "script_guard_words", "coexist")
LABEL = {"long_context": "長い文脈（100 万語．Melc-L・Balt）", "long_sessions": "長い会話の保存", "session_cache_mode": "会話切替キャッシュ", "refusal_reduction": "拒否を減らす（無検閲）",
         "script_guard": "言語混在防止", "script_guard_words": "言語混在防止の単語の守り", "coexist": "ほかのアプリと一緒に使う"}


def switch_lines(raw, defaults, feats=None):
    """the head of `sync settings get` (text): the switches with their value ("auto" shown as the default it means)"""
    flag = {key: f for f, key, _, _ in ONCE}
    out = ["切り替え（画面の設定と同じ．変える: sync settings set <名前> <値>．この起動だけ: sync up <旗> <値>）"]
    for k in SWITCHES:
        v = raw.get(k, "auto")
        shown = f"{defaults.get(k)}（既定）" if v in (None, "auto") else str(v)
        miss = "（このエンジンには無い）" if feats is not None and k in feats and not feats[k] else ""
        out.append(f"  {k:19s} {shown:12s} {LABEL[k]}{miss}　{flag[k]}")
    return out


def switches(raw, defaults):
    """sync settings get --json's "switches": [{"key", "value", "default", "flag", "choices"}] (the screen and other tools)"""
    return [{"key": key, "value": raw.get(key, "auto"), "default": defaults.get(key), "flag": f, "choices": list(ch)}
            for f, key, ch, _ in ONCE]


HELP_JA = """  sync up ... [--long-context on|off] [--long-sessions off|one] [--refusal-reduction on|off]
            [--script-guard auto|off] [--script-guard-words on|off] [--coexist on|off]
                    この起動だけの切り替え（設定は変えない．auto は既定）．動いているエンジンには効かない（sync down --engine の後に）．
                    いつもの値は sync settings set <名前> <値>（long_context・long_sessions・refusal_reduction・script_guard・
                    script_guard_words・coexist．画面の設定と同じ）．今の値は sync settings get"""
HELP_EN = """sync up ... [--long-context on|off] [--long-sessions off|one] [--refusal-reduction on|off] [--script-guard auto|off]
        [--script-guard-words on|off] [--coexist on|off]     for this start only (settings unchanged; auto = the default; a running
        engine keeps its own: sync down --engine first).  To keep one: sync settings set <name> <value> (long_context,
        long_sessions, refusal_reduction, script_guard, script_guard_words, coexist - the same as the screen).  sync settings get"""
