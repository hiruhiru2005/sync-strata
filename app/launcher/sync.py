#!/usr/bin/env python3
"""Sync の CLI の入口（11/15 夜の試作．作者の決め：GUI と共に CLI の道も残し，自分のハーネスをつなぐ人向けに API の形でも簡単に使えるようにする）．

  sync              （引数なし．sync.cmd のダブルクリック）番号で選ぶ: 始める（品質・速度）／API だけ／止める／状態／調べ
  sync up   [--gui|--no-gui|--api-only] [--open] [--json] [--preset speed|quality] [--model auto|<id>] [--ram-max-gib N]
            [--vram-reserve-mib N] [--context N] [--gpu-device auto|cuda:N|hip:N|vulkan:N] [--port 8080] [--host 127.0.0.1]
            [--api-key KEY] [--engine EXE] [--env K=V ...] [--dry]
                    設定ファイル → 引数の順で決め（auto は PC を調べる），エンジンと dsh を起こす．窓は --open のときだけ開く．--api-only は API だけ．
                    --no-gui は dsh は起こすが画面は開かない（スマホから使う人向け）．何も付けなければ GUI まで開く．
  sync down [--engine|--dsh|--all]   止める（既定 --all）．--engine はエンジンだけ（dsh は残る），--dsh は dsh と中継（エンジンと API は残る）．
                    dsh は自分で起こした物だけ止める（この PC の常駐の dsh には触れない）
  sync status [--json]   動いているか．--json は INTERFACE.md の形（engine・dsh・relay・models・settings・first_run）
  sync settings get [--json] ／ sync settings set <名前> <値|auto>   設定（SYNC_HOME の settings.json．次の起動から効く）
  sync gui-url [--json]   窓が開くべき URL（自分で起こした dsh ならログインを通す URL）
  sync remote-url [--json] [--pair] ／ sync remote-apply   スマホの接続（設定 lan_remote）の URL／1 回きりの QR を端末に／今すぐ効かせる（係 R）
  sync status       動いているか，モデル，直近の速さと 1 窓の内訳
  sync api          ほかのハーネスからのつなぎ方（番地・モデル名・curl の例・環境変数）
  sync doctor       PC の状態と勧め（閉じると速くなるもの，pack の勧め，いま CPU・GPU を使っているほかのアプリ）
  sync mem [--json]  いまのメモリの様子（RAM・コミット・VRAM，ほかのアプリの上位，Sync-Strata 自身の分）．画面の「メモリ」の欄の元（11/17 係 W5）
  sync update check [--json] [--local]   落とさずに，新しい版と変わる部品を調べる（画面の「更新」の欄の元．11/18 係 W9）
  sync update apply [--json]             閉じて更新する（切り離した係が，全て閉じる→更新→起こし直す．窓か端末に様子が出る）
  sync models check|verify|prepare|apply|update|later|rollback [--json]
                    共通の部品の更新（変わった所だけ落として同じ位置に上書き．11/26）．prepare は落とすだけ（エンジンが動いたままでよい），
                    apply・update・rollback はエンジンを止めてから．check・verify・apply・later・rollback はネットを使わない
  sync models where [--json]             モデルの置き場と会話のキャッシュの置き場（移動の途中ならその様子）
  sync models move <データの置き場> [--yes] [--no-sessions] [--json]      sync models move --resume | --abort | --stop
                    モデルを <データの置き場> の下の models に，会話のキャッシュを sessions に移す．--yes が無ければ計画だけ．
                    別のドライブへは写して sha256 を確かめてから切り替える．途中で止まったら  sync models move --resume（続き）か --abort（元に戻す）
  sync models list [--json]              モデルと共有の部品（手元の大きさ・どのモデルが使うか・消せるか）
  sync models rm <id> [<id>…] [--keep-unused] [--yes] [--dry-run] [--json]
                    消す．--yes が無ければ計画だけ（消すファイル・大きさ・一緒に消える使われなくなった共有の部品・消せない訳）．ごみ箱は通さない
  sync engines list [--json]             GPU 別のエンジンの一覧（入っているか・どのモデルが使うか・大きさ．エンジンはモデルを取る時に入れる）
  sync engines install <部品の名前> | --model <モデルの id> [--json] [--from <zip>]
  sync uninstall [--keep-data | --all] [--dry-run] [--yes] [--json]   Sync-Strata 本体のアンインストール（既定はモデル・会話を残す）
                    1 つ入れる（落として，大きさと sha256 をこの版の一覧と照らしてから．アプリは動いたままでよい）
  sync chat [--system 文] [--preset speed|quality]
                    端末でそのまま会話する（API に直接．終わるのは空行か Ctrl-C）

  sync key status|new|set|show|clear
                    API の鍵（設定の一覧には出さない置き場．LAN に開くときに要る．11/27）

API は OpenAI 互換（/v1/chat/completions・/v1/responses・/v1/models）と Anthropic 互換（/v1/messages）．
127.0.0.1 以外で待ち受ける（LAN のほかの PC からつなぐ）ときは鍵が要る: sync settings set lan_api on（鍵が無ければ作る），
または sync key new のあと sync up --host 0.0.0.0（前からの環境変数 STRATA_API_KEY も使える）．
"""
import json, os, sys, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import oscompat  # noqa: E402,F401  11/16 S2: Linux では creationflags を外す

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import sync_launch as L  # noqa: E402
import wintune  # noqa: E402
import sync_home as H  # noqa: E402
import sync_i18n  # noqa: E402  11/17 I-10
try:
    import cli_settings as CS          # 12/07 画面の設定と CLI の一致．無くても起動は止めない
except ImportError:
    CS = None

sync_i18n.set_from_argv(sys.argv)       # --lang en|ja
if "--lang" in sys.argv:                # 下の各コマンドの引数に残さない
    _i = sys.argv.index("--lang")
    del sys.argv[_i:_i + 2]
_print = print


def print(*a, **kw):                    # noqa: A001  11/17 I-10: 英語の画面なら，出す前に英語にする
    _print(*[sync_i18n.t(x) if isinstance(x, str) else x for x in a], **kw)


def print_json(obj, **kw):
    """11/20 0.1.3（GitHub Issue #4）: 機械が読む JSON は翻訳を通さない．英語の画面では上の print が日本語を含む行の頭に
    [ja only] を付けるので，sync status --json が JSON でなくなり，GUI が状態を読めずに終わっていた"""
    _print(json.dumps(obj, ensure_ascii=False), **kw)


def _port(argv):
    return int(argv[argv.index("--port") + 1]) if "--port" in argv else H.effective()["api_port"]      # 11/18 W12: 既定は設定の番号（前は 8080 固定）


def _key():
    import apikey   # 11/27: 環境変数 STRATA_API_KEY，無ければ置き場（sync key）の鍵
    return apikey.load() or ""


def _get(port, path):
    hdr = {"Authorization": "Bearer " + _key()} if _key() else {}
    return json.loads(urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=hdr), timeout=5).read())


def _sep():
    """11/27 P5: 訳した部分をつなぐ間（日本語の画面は詰める，英語は空ける）"""
    return " " if sync_i18n.use_en() else ""


def cmd_status(argv):
    if "--json" in argv:
        print_json(status_dict())
        return 0
    port = _port(argv) if "--port" in argv else H.effective()["api_port"]
    L.PORT = port
    stop = L.stop_reason.since_last_start(L.ROOT)     # 11/27 P5: 最後の起動の後，エンジンが自分で止まったことがあるか
    if not L.health(port):
        print("止まっています（sync up で起こす）")
        if stop:
            print(sync_i18n.t("  前回の停止の理由: ") + sync_i18n.t(stop["say"]))
            print(f"  （{stop['code']}: {stop['detail']}）")
        return 1
    try:
        h = _get(port, "/health")
    except Exception:
        h = {}
    if h.get("loaded") is False:
        # 0.2.1 #3（12/13 エンジン 3）: エンジン（strata）が落ちても，窓口（serve）は /health に答え続ける．前はそれだけで「動いています」と
        # 出していた（12/13 01:1x の Linux の Melc-L）．serve の /health の loaded（エンジンのプロセスが生きているか）を見る
        print(f"止まっています: エンジンが落ちました（窓口 http://127.0.0.1:{port} は動いています．次の頼みで起き直さない時は sync down と sync up で起こし直す）")
        if stop:
            print(sync_i18n.t("  前回の停止の理由: ") + sync_i18n.t(stop["say"]))
            print(f"  （{stop['code']}: {stop['detail']}）")
        return 1
    print(f"動いています: http://127.0.0.1:{port}  モデル {h.get('model', '?')}  画像 {'可' if h.get('images') else '不可'}  鍵 {'あり' if h.get('api_key') else 'なし'}")
    _lc = long_context_note()     # 0.2.1 #5: 設定は入なのに前の起動で長い文脈を断った時は，その訳
    if _lc and _lc.get("refused"):
        print("  " + str(_lc["refused"].get("say") or ""))
    if stop:    # serve が起こし直した後も，同じ記録に続くので数に入る
        print(sync_i18n.t(f"  この起動の後、エンジンが {stop['count']} 回停止し、起動し直しました。") + _sep()
              + sync_i18n.t("最後の理由: ") + sync_i18n.t(stop["say"]))
        print(f"  （{stop['code']}: {stop['detail']}）")
    log = f"{L.ROOT}/strata-auto.log"
    if os.path.exists(log):
        size = os.path.getsize(log)
        d = wintune.diagnose(log, max(0, size - 400_000))
        for line in d.get("findings") or []:
            print("  " + line)
    return 0


def cmd_api(argv):
    port = _port(argv)
    host = argv[argv.index("--host") + 1] if "--host" in argv else "127.0.0.1"
    if not L.health(port):
        print("（いまは止まっています．sync up --api-only で API だけ起こせます）")
    for line in L.api_info(host, port, bool(_key())):
        print(line)
    print("  Python（openai の部品）の例:")
    print(f'    from openai import OpenAI; c = OpenAI(base_url="http://{host}:{port}/v1", api_key="{"<鍵>" if _key() else "x"}")')
    print('    r = c.chat.completions.create(model="strata", messages=[{"role": "user", "content": "こんにちは"}], extra_body={"strata_tune": {"tail_skip": 7}})')
    return 0


def cmd_doctor(argv):
    pack = L.PACKS[0]["dir"] if L.PACKS else None   # 11/15 S2: モデルがまだ無い PC
    import sync_env      # 11/26（Gemini のレビュー #15）: 先に GPU を調べ，Radeon ならその名前を preflight に渡す（画面用の NVIDIA の値で見立てない）
    ev = sync_env.check()
    d = wintune.preflight(pack, do_ssd="--ssd" in argv, amd_name=ev["gpu"].get("name") if ev["gpu"].get("vendor") == "amd" else None)
    # 0.2.1 #13（12/13 エンジン 3）: Sync-M の勧めの文は，同じ GPU・同じ文脈の長さと K/V の形で前の起動が実際に取った席で（起動の画面と同じ数）
    try:
        _s = H.effective()
        _lm = L.seats_learned((d.get("gpus") or [{}])[0].get("name"), (_s.get("context"), _s.get("kv_format")))
        _seen = {p["name"]: _lm[L._seat_pack_key(p["dir"])] for p in L.PACKS if L._seat_pack_key(p["dir"]) in _lm}
        if _seen.get("Sync-M") is not None and "settings" in d:
            _old = [x for x in d["advice"] if x.startswith("Sync-M は") or x.startswith("ただし，")]
            d["advice"] = wintune.sync_m_advice(d, _seen) + [x for x in d["advice"] if x not in _old]
    except Exception:     # noqa: BLE001  読めなければ見込みの文のまま
        pass
    if "error" in d:
        print(d["error"])
        return 3
    g = (d.get("gpus") or [{}])[0]
    rec = d['recommended_pack']
    if ev["gpu"].get("vendor") == "amd":
        # 11/22 0.1.5 候補（features の p-radeon-doctor．rdna4-9060xt-issue7.md 3 章）: Radeon には nvidia-smi が無く，GPU が None・VRAM 0 と
        # 出ていた．起動（sync up）と同じ見込みの値（表示アダプターのレジストリの大きさ．空きは総量 − 1.5 GiB）で出し，勧める pack も起動と
        # 同じ決め方（sync_launch.choose）にする．NVIDIA の PC の出力は前と同じ
        g = L.radeon_assumed_gpu(ev)
        # 0.2.1 #16（12/13 エンジン 3）: 名前の無い GPU（調べで見つからない時）は「None」でなく「不明」と出す（2 か所の print）
        try:
            pick, _ = L.choose(dict(d, gpus=[g]), H.effective().get("preset") or "quality", "auto")
            if pick:
                rec = f"{pick['name']}（起動と同じ決め方．Radeon の VRAM の空きは見込み）"
        except Exception:
            pass
        vt = g["vram_total_mib"] / 1024
        vtxt = "VRAM %.0f GiB，空きの見込み %.0f MiB" % (vt, g["vram_free_mib"]) if vt else "VRAM 不明"
        print(f"RAM {d['ram']['total_gib']} GiB（空き {d['ram'].get('avail_if_stopped_gib') or d['ram']['avail_gib']} GiB）／GPU {g.get('name') or '不明'}"
              f"（{vtxt}．Radeon は空きを読めないので見込み）")
    else:
        gtxt = (f"（VRAM の空き {g.get('vram_free_mib')} MiB，画面 {g.get('display_active')}）" if g.get("name") else "")   # 0.2.1 #16: 見つからない GPU に None の欄を出さない
        print(f"RAM {d['ram']['total_gib']} GiB（空き {d['ram'].get('avail_if_stopped_gib') or d['ram']['avail_gib']} GiB）／GPU {g.get('name') or '不明'}{gtxt}")
    print(f"勧める pack: {rec}")
    for it in ev["blockers"]:
        print(" × " + sync_env.text(it, sync_i18n.lang()))
    for it in ev["warnings"] + ev["notes"]:
        print(" ・" + sync_env.text(it, sync_i18n.lang()))
    # 0.3.1 P0-1: Prominent Windows HAGS OFF check in `sync doctor` for CUDA PCs
    if wintune.IS_WIN and ev["gpu"].get("vendor") == "nvidia" and d.get("hags_mode") is not None and d.get("hags_mode") != 2:
        for _hl in wintune.hags_warning_lines(d.get("hags_mode"), lang=sync_i18n.lang()):
            print(" ！" + _hl)
    for x in d["advice"]:
        if ev["gpu"].get("vendor") == "amd" and (x.startswith("Sync-M は") or x.startswith("ただし，")):
            continue    # 11/26（レビュー #15）: VRAM の席を 0 とみた pack の見立ては出さない（勧める pack は起動と同じ決め方で上に出した）
        if wintune.IS_WIN and ev["gpu"].get("vendor") == "nvidia" and d.get("hags_mode") is not None and d.get("hags_mode") != 2:
            if "HAGS" in x or "GPU スケジューリング" in x or "Hardware-Accelerated GPU Scheduling" in x:
                continue    # Avoid duplicate printing (already highlighted with `！` above)
        print(" ・" + x)
    try:     # 0.2.2 段 2 の安全版（12/18 総点検の F4）: 前の起動で段 2 を途中で止めた印があれば，その事と戻し方を出す
        _off = L.ramsqueeze.stage2_off_path(L.ROOT) if hasattr(L.ramsqueeze, "stage2_off_path") else None
        if _off and os.path.isfile(_off):
            print(f" ・前の起動で，メモリを強く空ける処理（段 2）を途中で止めたので，今は流していません．もう一度試すには，{_off} を消してから起動し直してください")
    except Exception:     # noqa: BLE001  doctor は止めない
        pass
    w = wintune.watch(3)
    for x in w.get("say") or []:
        print(" ・" + x)
    return 0


def cmd_chat(argv):
    port = _port(argv)
    L.PORT = port
    if not L.health(port):
        print("止まっています．先に sync up --api-only（または sync up）")
        return 1
    R = {"speed": 4, "quality": 7}.get(argv[argv.index("--preset") + 1] if "--preset" in argv else "quality", 7)
    if "--tail-skip" in argv:
        R = int(argv[argv.index("--tail-skip") + 1])
    R = H.engine_tail(R)   # 11/15: R10＝省かない＝0
    msgs = []
    if "--system" in argv:
        msgs.append({"role": "system", "content": argv[argv.index("--system") + 1]})
    print("（空行か Ctrl-C で終わり）")
    hdr = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if _key():
        hdr["Authorization"] = "Bearer " + _key()
    while True:
        try:
            u = input(sync_i18n.t("あなた> ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not u:
            break
        msgs.append({"role": "user", "content": u})
        body = {"model": "strata", "stream": True, "messages": msgs, "temperature": 0.7, "strata_tune": {"tail_skip": R},
                "stream_options": {"include_usage": True}}
        req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", data=json.dumps(body).encode(), headers=hdr)
        out, tps = [], None
        try:
            with urllib.request.urlopen(req, timeout=1800) as r:
                for raw in r:
                    line = raw.strip()
                    if not line.startswith(b"data:"):
                        continue
                    data = line[5:].strip()
                    if data == b"[DONE]":
                        break
                    try:
                        ch = json.loads(data)
                    except ValueError:
                        continue
                    if ch.get("timings"):
                        tps = ch["timings"].get("predicted_per_second")
                    for c in ch.get("choices") or []:
                        t = (c.get("delta") or {}).get("content")
                        if t:
                            out.append(t)
                            sys.stdout.write(t)
                            sys.stdout.flush()
        except KeyboardInterrupt:
            print("\n（止めました）")
        print(f"\n  [{tps:.1f} tok/s]" if tps else "")
        msgs.append({"role": "assistant", "content": "".join(out)})
    return 0


def _settings():
    return H.effective()


def _move_lock(what, js=False):
    """12/19 エンジン 3（0.3.0 P3a）: データの置き場の移動が済んでいない間（"start"・"purge" は，移動の後で古い中継が生きている間も）は断る．
    断ったら True（訳を出す）．決めるのは sync_move.why_not の 1 か所（design-0300\\move-lock-table-e3.md の表 2）"""
    import sync_move
    why = sync_move.why_not(what, os.path.dirname(H.path("models-state", "x")), os.path.dirname(H.path("run", "x")), H._proc_created)
    if not why:
        return False
    if js:
        print_json({"ok": False, "kind": why, "error": sync_move.WHY_TEXT[why]})
    else:
        print(sync_move.WHY_TEXT[why] + "．", file=sys.stderr)
    return True


def cmd_down(argv):
    """down [--engine|--dsh|--all] [--fast|--force] [--json]（既定 --all）．dsh は自分で起こした物だけ止める（この PC の常駐の dsh には触れない）"""
    # 11/25 0.1.5（不具合の直し．エンジン 2）: 知らない引数は読み捨てずに断り，何も止めない（前は `down --help` が既定の
    # --all で日常を止めた）．画面・中継・更新が渡すのは --engine・--all だけ（0.3.1 P1-9: --fast / --force を追加）
    bad = [a for a in argv if a not in ("--engine", "--dsh", "--all", "--fast", "--force", "--json")]
    if bad:
        print(("sync down: unknown option " if sync_i18n.use_en() else "sync down の知らない引数: ") + " ".join(bad)
              + (" (nothing was stopped)" if sync_i18n.use_en() else "（何も止めていません）"), file=sys.stderr)
        _usage()
        return 2
    what = "engine" if "--engine" in argv else "dsh" if "--dsh" in argv else "all"
    fast = ("--fast" in argv) or ("--force" in argv)
    s = _settings()
    out = {"engine": None, "dsh": None}
    if what in ("engine", "all"):
        code = L.stop_engine(s["api_port"], fast=fast)
        out["engine"] = "stopped" if code == 0 else f"failed ({code})"
        print("エンジンを止めました．" if code == 0 else f"エンジンを止められませんでした（{code}）", file=sys.stderr if "--json" in argv else sys.stdout)
    if what in ("dsh", "all"):
        did = H.stop_dsh(s, say=lambda x: print(x, file=sys.stderr if "--json" in argv else sys.stdout))
        out["dsh"] = did
        print(("止めました: " + "・".join(did)) if did else "止めた dsh はありません（自分で起こした物が無い）", file=sys.stderr if "--json" in argv else sys.stdout)
    if "--json" in argv:
        print_json({"ok": out["engine"] in (None, "stopped"), **out})
    return 0 if out["engine"] in (None, "stopped") else 1


def long_context_note():
    """0.2.1 #5（12/13 エンジン 3）: 設定 long_context が入の時の，前の起動の長い文脈の結果（last.json の pick）．
    {"on": 入ったか, "refused": 断った訳 {code, say, need_gb, have_gb} か None, "at": 起動の時刻, "model": 型の名前}．設定が切・記録が無い時は None"""
    try:
        if H.effective().get("long_context") != "on":
            return None
        with open(os.path.join(L.ROOT, "last.json"), encoding="utf-8") as f:
            last = json.load(f)
    except (OSError, ValueError, TypeError):
        return None
    pk = last.get("pick") if isinstance(last, dict) else None
    if not isinstance(pk, dict):
        return None
    rf = pk.get("long_context_refused")
    return {"on": bool(pk.get("long_context")), "refused": rf if isinstance(rf, dict) else None, "at": last.get("at"), "model": pk.get("name")}


def status_dict():
    s = _settings()
    port = s["api_port"]
    up = L.health(port)
    model = None
    loaded = None      # 0.2.1 #3: serve の /health の loaded（エンジンのプロセスが生きているか．up は窓口が答えるか＝前と同じ意味）
    if up:
        try:
            model = (_get(port, "/v1/models").get("data") or [{}])[0].get("id")
        except Exception:
            model = None
        try:
            _l = _get(port, "/health").get("loaded")
            loaded = _l if isinstance(_l, bool) else None
        except Exception:
            loaded = None
    r = None
    try:
        ch = json.load(open(H.path("models-state", "choice.json"), encoding="utf-8"))
        if model and ch.get("model") and ch["model"] in model:
            r = ch.get("r")
    except (OSError, ValueError):
        pass
    ms = H.models_state()
    relay_up = H.listening(s["relay_port"])
    return {
        "long_context": long_context_note(),   # 0.2.1 #5
        "engine": {"up": up, "loaded": loaded, "model": model, "r": r, "port": port, "own": H.alive("engine"),
                   "last_stop": L.stop_reason.since_last_start(L.ROOT)},   # 11/27 P5: {code, detail, say, count} か None
        "dsh": {"up": H.listening(s["dsh_port"]), "port": s["dsh_port"], "own": H.alive("dsh"),
                "proxy": {"up": H.listening(s["proxy_port"]), "port": s["proxy_port"], "own": H.alive("proxy")}},
        "relay": {"up": relay_up, "port": s["relay_port"], "url": f"http://127.0.0.1:{s['relay_port']}/m/", "own": H.alive("relay")},
        "models": {"installed": ms["installed"], "ready": ms["ready"], "missing_shared": ms["missing_shared"]},   # 12/04: ready（Melc）
        "settings": H.settings_raw(),
        "spec": H.spec(),
        "first_run": not ms["ready"],   # 12/04 エンジン 3（Melc）: 起動できるモデルが無い（Sync だけの一覧では前と同じ）
        "home": H.home(),
        "env": __import__("sync_env").check(),   # 11/15 夜: 対応環境（blockers があれば up は起こさない）
        "context": H._sync_ctx.info(H),   # 11/15 係 C: 設定・自動の値・動いているエンジンの値・使える長さ（kv_limit）
    }


def cmd_settings(argv):
    if not argv or argv[0] == "get":
        raw = H.settings_raw()
        defaults = {k: v[2] for k, v in H.SCHEMA.items()}
        try:                                                           # 12/07: 言語混在防止をエンジンが持つか．読めなければ持たないとみなす
            feats = CS.engine_features(L.LAY.get("server_py")) if CS else {}
        except Exception:                                              # noqa: BLE001
            feats = {}
        if "--json" in argv:
            print_json({"settings": raw, "schema": {k: {"help": v[0], "default": v[2]} for k, v in H.SCHEMA.items()},
                        "features": feats,                             # 12/07: 画面が言語混在防止の 2 項目を出すか（P8）
                        "long_context_note": long_context_note(),      # 0.2.1 #5: 画面の「長い文脈」の行が断った訳を出す
                        "switches": CS.switches(raw, defaults) if CS else [],
                        # 12/04 エンジン 3（Melc．管理の決め 17:27 の B の 3）: pending・shape も（画面が準備中のモデルを選べる物から外す）
                        "models": [{"id": m["id"], "name": m.get("name", m["id"]), "pending": bool(m.get("pending")), "shape": m.get("shape") or None}
                                   for m in H.catalog().get("models", [])],
                        # 12/04（検閲解除の直し 1・2．管理の GO 17:31）: 拒否を減らす の設定と，最後の起動（動いているエンジン）が掛けた方向
                        "refusal": L.refusal_state(),
                        "file": os.path.join(H.home(), "settings.json")})
        else:
            if CS:                                                     # 12/07: 頭に切り替えの一覧（値と変える命令）
                for line in CS.switch_lines(raw, defaults, feats):
                    print(line)
            for k, (help_, _, dflt) in H.SCHEMA.items():
                print(f"  {k:17s} {str(raw[k]):10s} {help_}")
            print(f"（{os.path.join(H.home(), 'settings.json')}．変えるのは sync settings set <名前> <値|auto>．次の起動から効く）")
        return 0
    if argv[0] == "set" and len(argv) >= 3:
        try:
            v = H.settings_set(argv[1], argv[2])
        except (KeyError, ValueError) as e:
            print(str(e).strip("'\""), file=sys.stderr)
            return 2
        if "--json" in argv:
            print_json({"ok": True, "name": argv[1], "value": v})
        else:
            print(f"{argv[1]} = {v}（次の起動から効きます）")
        return 0
    print("使い方: sync settings get [--json] ／ sync settings set <名前> <値|auto>")
    return 2


def cmd_gui_url(argv):
    u = H.gui_url(_settings())
    if "--json" in argv:
        print_json({"url": u})
    else:
        print(u)
    return 0


MENU = [("1", "始める（品質重視．会話の画面まで開く）", ["up", "--preset", "quality", "--open"]),
        ("2", "始める（速度重視．会話の画面まで開く）", ["up", "--preset", "speed", "--open"]),
        ("3", "API だけ始める（自分のハーネスをつなぐ人向け）", ["up", "--api-only"]),
        ("4", "止める（エンジンと，自分で起こした dsh）", ["down", "--all"]),
        ("5", "状態を見る（動いているか・直近の速さ）", ["status"]),
        ("6", "PC の調べと勧め", ["doctor"]),
        ("7", "コマンドの使い方", ["help"])]


def menu():
    """引数なし（sync.cmd のダブルクリック）のとき: 番号で選ぶ．選ぶのは「品質か速度か」だけで，残りの設定は PC を調べて決める．"""
    print("Sync: Qwen3.8-Flash-Next をこの PC で動かす（11/15 の試作）")
    for k, label, _ in MENU:
        print(f"  {k}  {label}")
    try:
        c = input(sync_i18n.t("番号を入れて Enter（そのまま Enter は 1）> ")).strip() or "1"
    except (EOFError, KeyboardInterrupt):
        print()
        return 0
    pick = [argv for k, _, argv in MENU if k == c]
    if not pick:
        print("1〜7 の番号を入れてください．")
        rc = 2
    else:
        rc = run(pick[0])
    try:
        input(sync_i18n.t("（Enter でこの窓を閉じます．始めた Strata は動いたままです．止めるのは 4）"))
    except (EOFError, KeyboardInterrupt):
        print()
    return rc


def main():
    argv = sys.argv[1:]
    if not argv:
        return menu()
    return run(argv)


EN_USAGE = """sync up [--gui|--no-gui|--api-only] [--open] [--json] [--preset speed|quality] [--model auto|<id>] [--ram-max-gib N] [--vram-reserve-mib N]
        [--context N] [--gpu-device auto|cuda:N|hip:N|vulkan:N] [--port 8080] [--host 127.0.0.1] [--api-key KEY] [--dry]     start the engine (and dsh); auto settings from this PC
sync down [--engine|--dsh|--all]    stop        sync status [--json]    running? model, recent speed
sync settings get|set <name> <value|auto>       sync gui-url    sync api    how to connect other tools    sync doctor    PC check and advice
sync update check [--json] [--local]     look for a new version (downloads nothing)     sync update apply    close, update, start again
sync models check|verify|prepare|apply|update|later|rollback [--json]     shared-part updates (only the changed parts; prepare only downloads)
sync models where [--json]     where the models and the session cache are     sync models move <data location> [--yes] | --resume | --abort     move them (a plan without --yes)
sync models list [--json]     models and shared parts on this PC     sync models rm <id> [--keep-unused] [--yes]     remove (a plan without --yes; no recycle bin)
sync engines list [--json]     the GPU engines of this release     sync engines install <part> | --model <id>     install one (downloaded and checked)
sync uninstall [--keep-data | --all] [--dry-run] [--yes] [--json]     uninstall Sync-Strata (keeps models and chats by default)
sync chat [--system TEXT] [--preset speed|quality]     talk in the terminal (empty line or Ctrl-C ends)
sync key status|new|set|show|clear     the API key (kept out of the settings list; needed to open the API to the LAN)
Add --lang en|ja to choose the language (default: English on a text-only console, TERM=linux; or set SYNC_LANG).
The API is OpenAI-compatible (/v1/chat/completions, /v1/responses, /v1/models) and Anthropic-compatible (/v1/messages).
To listen beyond 127.0.0.1 a key is needed: sync settings set lan_api on (a key is made if there is none),
or sync key new, then sync up --host 0.0.0.0 (STRATA_API_KEY in the environment still works)."""


def _usage():
    # 12/07（draft-cli-settings-1207 P7）: sync up の行の後に，この起動だけの切り替え（cli_settings.HELP_JA・HELP_EN．1 か所の元）
    if sync_i18n.use_en():
        t = EN_USAGE
        if CS:
            t = t.replace("\nsync down [", "\n" + CS.HELP_EN + "\nsync down [", 1)
    else:
        t = __doc__
        if CS:
            t = t.replace("\n  sync down [", "\n" + CS.HELP_JA + "\n  sync down [", 1)
            t = t.replace("次の起動から効く）\n", "次の起動から効く．切り替えは sync settings get の頭）\n", 1)
    print(t)


def run(argv):
    # 11/25 0.1.5（不具合の直し．エンジン 2）: -h・--help は引数のどこにあっても説明だけを出し，何もしない（前は先頭の語
    # でしか見ず，`down --help` が日常を止め，`update apply --help` が更新を流した）．up は自分の argparse の説明を出す
    if argv[0] in ("-h", "--help", "help") or (argv[0] != "up" and any(a in ("-h", "--help") for a in argv[1:])):
        _usage()
        return 0
    cmd, rest = argv[0], argv[1:]
    # 12/19 エンジン 3（0.3.0 P3a-b．エンジン 2 の低 4）: 済んだ移動の「切り替え」が，settings.json を読んで書き戻すほかの命令と重なって
    # 消えていたら（設定が，空になった古い置き場を指している），ここで直して知らせる．条件は sync_move.heal_settings
    try:
        import sync_move as _mv
        _fixed = _mv.heal_settings(os.path.dirname(H.path("models-state", "x")), os.path.join(H.home(), "settings.json"))
        for _k, _v in _fixed.items():
            print(f"設定 {_k} が移動の前の置き場のままだったので，移した先に直しました: {_v}", file=sys.stderr)
    except Exception:          # noqa: BLE001
        pass
    if cmd == "up":
        # 12/19 エンジン 3（0.3.0 P3a．表の 4）: 起動の印 run\starting.json．メモリを空ける・PC の調べの段（エンジンのプロセスがまだ無い間）も，
        # 削除と移動が「起動の途中」と見て断れるように，頭で書いて終わりに消す（エンジンが起きた後は run\procs.json の engine が印になる）
        import sync_move
        _mark = H.path("run", "starting.json")
        sync_move.write_mark(_mark, H._proc_created)
        try:
            return L.main(rest)
        finally:
            sync_move.clear_mark(_mark)
    if cmd == "down":
        return cmd_down(rest)
    if cmd == "ctx":   # 11/15 係 C: コンテキストの設定（画面の「コンテキスト設定」が読む）
        return H._sync_ctx.cmd_ctx(rest, H)
    if cmd == "settings":
        return cmd_settings(rest)
    if cmd == "gui-url":
        return cmd_gui_url(rest)
    if cmd in ("remote-url", "remote-apply"):   # 11/15 係 R: スマホの接続
        import sync_remote
        return sync_remote.main(cmd, rest)
    if cmd == "status":
        return cmd_status(rest)
    if cmd == "api":
        return cmd_api(rest)
    if cmd == "env":
        import sync_env
        return sync_env.cmd_env(rest)
    if cmd == "mem":      # 11/17 係 W5: メモリの見える化（JSON 1 行．ASCII だけ）
        import sync_mem
        return sync_mem.main(rest)
    if cmd == "engine-gpu":   # 11/22 0.1.5 候補（features の p-multi-gpu-ui）: 起動が Radeon を選ぶ PC のその GPU（無ければ null）．JSON 1 行．ASCII だけ．
        g = H.engine_gpu_if_amd()   # 会話の中継の /m/spec・モデルの勧めが，nvidia-smi の画面用の NVIDIA の代わりに使う
        print(json.dumps({"ok": True, "amd": None if not g else {"name": g.get("name"), "vram_gib": g.get("vram_gib")}}))
        return 0
    if cmd == "update":   # 11/18 係 W9: 更新を画面から（確かめる・閉じて更新する）
        if rest and rest[0] == "apply" and _move_lock("write", "--json" in rest):      # P3a 表 2 の 8
            return 5
        import sync_update
        return sync_update.main(rest)
    if cmd == "engines":  # 12/19 エンジン 3（0.3.0）: GPU 別のエンジンを後から入れる（launcher\sync_engines.py）
        if rest and rest[0] in ("install", "rm", "move") and _move_lock("write", "--json" in rest):      # P3a 表 2 の 3（P3b: move も）
            return 5
        import sync_engines
        return sync_engines.main(rest)
    if cmd == "uninstall":
        if "--yes" in rest and "--dry-run" not in rest and _move_lock("write", "--json" in rest):
            return 5
        import sync_uninstall
        return sync_uninstall.main(rest)
    if cmd == "models":   # 11/26 エンジン 3（0.2.0）: 部品の更新（変わったテンソルだけを落として同じ位置に上書き）．launcher\models_patch.py
        if rest and rest[0] in ("list", "rm"):     # 12/19 エンジン 3（0.3.0 P2a）: モデルと共有の部品の一覧と削除（launcher\sync_store.py）
            import sync_store
            return sync_store.main(rest)
        if rest and rest[0] in ("where", "move"):     # 12/19 エンジン 3（0.3.0 P3a）: データの置き場と，その移動（launcher\sync_move.py）
            import sync_move
            return sync_move.main(rest)
        if rest and rest[0] not in ("check", "later") and _move_lock("write", "--json" in rest):      # P3a 表 2 の 5（check・later は読むだけ・印だけ）
            return 5
        import models_patch
        state = os.path.dirname(H.path("models-state", "x"))
        eff = H.effective()
        return models_patch.cli(rest, H.catalog(), state, engine_running=lambda: H.strata_health(eff["api_port"]),
                                say=lambda s: (print_json(json.loads(s)) if s.startswith("{") else print(s)),
                                busy=lambda: models_patch.proxy_busy(eff.get("proxy_port") or 8081))   # 会話の答えを作っている間は書かない
    if cmd == "key":      # 11/27 エンジン 3（m1127-use-lanapi）: API の鍵の置き場
        import apikey
        return apikey.cli(rest, out=print)
    if cmd == "doctor":
        return cmd_doctor(rest)
    if cmd == "chat":
        return cmd_chat(rest)
    _usage()
    return 2


if __name__ == "__main__":
    sys.exit(main())
