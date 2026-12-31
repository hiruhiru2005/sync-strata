#!/usr/bin/env python3
"""モデル（pack）のダウンロードと検査（11/15．会話の画面の Strata の欄から中継 server.mjs が起こす別プロセス）．

  py -3 -X utf8 model_dl.py --catalog models.json --id sync-s --status <状態.json> [--stop-file <止める印>]
                            [--local-dir <置き場を替える>] [--only MANIFEST.json ...] [--verify-only] [--endpoint URL]

流れ:
  1. 一覧（models.json）の 1 件を読む．置き場の空きが「要る分＋2 GiB」より少なければ断る（11/26: 要る分は，一覧の版の物と
     分かっているファイル（huggingface_hub の印の commit・etag か，verified-<id>.json の revision・sha256）を除いた大きさから，
     途中のファイルの分を引いた物．同じ大きさでも版の分からないファイルは落とし直す物として数える）．
  2. MANIFEST.json を先に落とす（小さい）．各ファイルの大きさと sha256 はここから読む．
  3. 小さいファイルから順に huggingface_hub.hf_hub_download(local_dir=置き場) で落とす．途中で止めても，
     置き場の .cache/huggingface/download/ に残る途中のファイル（.incomplete）から続きを落とす（同じ呼び出しで再開）．
  4. 全部そろったら MANIFEST.json の sha256 で全ファイルを確かめる．合わないファイルは消す（次の再開で落とし直す）．
  5. 確かめた結果を <状態の置き場>/verified-<id>.json に残す（中継が「検査済み」を出すのに使う）．
進み具合は --status の JSON に 0.5 秒ごとに書く（state: starting / downloading / verifying / done / failed / stopped）．
止めるのは --stop-file の印（中継が作る）．印を見たら，落としている途中でも区切りのよい所で終わる（state: stopped）．
鍵（Hugging Face のトークン）は huggingface_hub が自分で読む．この道具は読まない・書かない・表示しない．
xet（HF の新しい配り方）は既定で使わない（一覧の use_xet）: 普通の HTTP のほうが途中のファイルからの再開が確かなため．
"""
import argparse, hashlib, json, os, shutil, sys, threading, time


# 11/15 係 C: Hugging Face のトークンの置き場はアプリ専用（中継が --hf-home SYNC_HOME\hf を渡す）．PC 全体のログインの置き場
# （~/.cache/huggingface・環境変数 HF_TOKEN）は使わない・読まない．トークンは表示・記録しない．
#   model_dl.py token status|set|clear --hf-home DIR [--endpoint URL]   （set はトークンを標準入力から 1 行で受ける）
def _app_hf_env(hf_home):
    os.makedirs(hf_home, exist_ok=True)
    os.environ["HF_HOME"] = hf_home
    for k in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HF_TOKEN_PATH", "HF_STORED_TOKENS_PATH"):
        os.environ.pop(k, None)
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


def _token_main(argv):
    import io, logging
    act = argv[0] if argv else ""
    get = lambda k: argv[argv.index(k) + 1] if k in argv and argv.index(k) + 1 < len(argv) else ""
    home = get("--hf-home")
    say = lambda d: print(json.dumps(d, ensure_ascii=False), flush=True)
    if act not in ("status", "set", "clear") or not home:
        say({"ok": False, "error": "使い方: token status|set|clear --hf-home DIR"})
        return 2
    _app_hf_env(home)
    if get("--endpoint"):
        os.environ["HF_ENDPOINT"] = get("--endpoint")
    tok_file = os.path.join(home, "token")
    if act == "status":
        say({"ok": True, "set": os.path.isfile(tok_file) and os.path.getsize(tok_file) > 0})
        return 0
    if act == "clear":
        for f in (tok_file, os.path.join(home, "stored_tokens")):
            try:
                os.remove(f)
            except FileNotFoundError:
                pass
        say({"ok": True, "set": False})
        return 0
    tok = sys.stdin.readline().strip()
    if not tok:
        say({"ok": False, "error": "トークンが空です"})
        return 2
    real_out, real_err = sys.stdout, sys.stderr
    logging.disable(logging.CRITICAL)
    sys.stdout = sys.stderr = io.StringIO()       # huggingface_hub の案内（トークンの名前など）は出さない
    err = None
    try:
        import huggingface_hub as hfh
        hfh.login(token=tok, add_to_git_credential=False)
    except Exception as e:     # noqa: BLE001  中身（トークンを含みうる）は出さず，種類だけで 1 行にする
        name = type(e).__name__
        code = getattr(getattr(e, "response", None), "status_code", None)
        if code in (401, 403) or name in ("HfHubHTTPError", "HTTPError") and code is None:
            err = "トークンが正しくありません（Hugging Face で読み取り用のトークンを作り直してください）"
        elif isinstance(e, ValueError):
            err = "個人のアカウントのトークンを使ってください"
        elif name in ("ConnectError", "ConnectTimeout", "ReadTimeout", "ConnectionError", "OfflineModeIsEnabled"):
            err = "Hugging Face につながりませんでした（ネットワークを確かめてください）"
        else:
            err = f"トークンを保存できませんでした（{name}）"
    finally:
        sys.stdout, sys.stderr = real_out, real_err
        logging.disable(logging.NOTSET)
    del tok
    if err:
        say({"ok": False, "set": os.path.isfile(tok_file), "error": err})
        return 1
    say({"ok": True, "set": os.path.isfile(tok_file) and os.path.getsize(tok_file) > 0})
    return 0


def _flush_status(status):
    """終わる前に，置き換えに失敗した状態（.tmp が残る）を置き直す．中継が読んでいる最中だと write() の置き換えが 5 回とも
    失敗し，中継が「途中で終わりました」と書いて error_kind も失われていた（11/15 の試しで実際に起きた．成功のときも同じ）"""
    for _ in range(60):
        if not os.path.exists(status + ".tmp"):
            return
        try:
            os.replace(status + ".tmp", status)
        except PermissionError:
            time.sleep(0.05)


if len(sys.argv) > 1 and sys.argv[1] == "token":
    sys.exit(_token_main(sys.argv[2:]))


ap = argparse.ArgumentParser()
ap.add_argument("--catalog", required=True)
ap.add_argument("--id", required=True)
ap.add_argument("--status", required=True)
ap.add_argument("--stop-file", default="")
ap.add_argument("--local-dir", default="", help="置き場を一覧と違う所にする（確かめ用）")
ap.add_argument("--only", nargs="*", default=None, help="このファイルだけ落とす（確かめ用．検査もこの分だけ）")
ap.add_argument("--verify-only", action="store_true", help="落とさずに，手元のファイルを MANIFEST.json で確かめるだけ")
ap.add_argument("--endpoint", default="", help="Hugging Face の番地を替える（手元の偽の配信で確かめるとき）")
ap.add_argument("--verified-dir", default="", help="verified-<id>.json の置き場（既定は --status と同じフォルダー）")
ap.add_argument("--hf-home", default="", help="Hugging Face のトークンの置き場（アプリ専用．11/15 係 C）")
A = ap.parse_args()
if A.hf_home:   # 11/15 係 C: アプリ専用の置き場のトークンだけを使う
    _app_hf_env(A.hf_home)
import atexit  # noqa: E402
atexit.register(_flush_status, A.status)   # 11/15 係 C: 終わる前に状態を確かに置く（_flush_status の説明）

CAT = json.load(open(A.catalog, encoding="utf-8"))
# 11/15 app1115: 共通の部品（一覧の shared）も同じ道で落とす
M = next((m for m in CAT.get("models", []) + CAT.get("shared", []) if m["id"] == A.id), None)
if not CAT.get("use_xet"):
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
LOCAL = A.local_dir or (M or {}).get("local_dir", "")
VERIFIED_DIR = A.verified_dir or os.path.dirname(os.path.abspath(A.status))
GIB = 1024 ** 3

S = {"id": A.id, "pid": os.getpid(), "state": "starting", "started_at": time.time(), "file": None, "files_done": 0,
     "files_total": 0, "done_bytes": 0, "total_bytes": 0, "speed_bps": None, "eta_s": None, "error": None, "message": None,
     "verify": None, "mode": "verify" if A.verify_only else "download"}
LOCK = threading.Lock()
_last_write = [0.0]


def write(force=False):
    now = time.time()
    if not force and now - _last_write[0] < 0.5:
        return
    _last_write[0] = now
    S["updated_at"] = now
    tmp = A.status + ".tmp"
    with LOCK:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(S, f, ensure_ascii=False)
        for _ in range(5):
            try:
                os.replace(tmp, A.status)
                break
            except PermissionError:      # 中継が読んでいる最中（Windows）．少し待って置き直す
                time.sleep(0.05)


class Stopped(Exception):
    pass


def stop_asked():
    return bool(A.stop_file) and os.path.exists(A.stop_file)


# 速さと残り時間: 直近 8 秒の落とした量から（再開のときに既にあった分は数えない）
_samples = []


def account(done):
    now = time.time()
    _samples.append((now, done))
    while len(_samples) > 2 and now - _samples[0][0] > 8:
        _samples.pop(0)
    if len(_samples) >= 2 and _samples[-1][0] - _samples[0][0] >= 1.0:
        sp = (_samples[-1][1] - _samples[0][1]) / (_samples[-1][0] - _samples[0][0])
        S["speed_bps"] = round(sp)
        left = S["total_bytes"] - done
        S["eta_s"] = round(left / sp) if sp > 0 else None


CUR = {"base": 0, "file_n": 0}   # base: 済んだファイルの合計．file_n: いまのファイルの落とした量（再開の分を含む）


class Progress:
    """huggingface_hub の進み具合の棒の代わり（tqdm ではない．hf は cls(**kwargs) で作り，update(n) を呼ぶ）．
    再開のときは initial に途中の大きさが来る．止める印もここで見る（落としている途中に止められるように）"""

    def __init__(self, *a, total=None, initial=0, **k):
        CUR["file_n"] = initial or 0
        self.n = initial or 0
        self.total = total

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def update(self, n=1):
        self.n += n
        CUR["file_n"] = self.n
        done = CUR["base"] + CUR["file_n"]
        S["done_bytes"] = done
        account(done)
        write()
        if stop_asked():
            raise Stopped()

    def close(self):
        pass

    def set_description(self, *a, **k):
        pass

    def refresh(self, *a, **k):
        pass


def sha256_of(path, on_bytes):
    h = hashlib.sha256()
    with open(path, "rb", buffering=0) as f:
        while True:
            b = f.read(8 << 20)
            if not b:
                break
            h.update(b)
            on_bytes(len(b))
            if stop_asked():
                raise Stopped()
    return h.hexdigest()


def fail(msg, code=1):
    S["state"] = "failed"
    S["error"] = msg
    write(True)
    sys.exit(code)


def explain(e):
    """huggingface_hub の誤りを，画面に出す 1 行に（鍵の中身は出さない）"""
    name = type(e).__name__
    text = str(e).splitlines()[0][:200] if str(e) else name
    auth = name in ("RepositoryNotFoundError", "GatedRepoError") or " 401 " in f" {text} " or "401 Client Error" in text         or " 403 " in f" {text} " or "403 Client Error" in text   # 11/17 W1: 403 も（トークンが足りない・権限が無い）
    if A.hf_home and auth:   # 11/15 係 C
        S["error_kind"] = "auth"   # 11/17 W1: 画面にトークンの欄は無い．端末で入れる（model_dl.py token set --hf-home <SYNC_HOME>/hf）．画面は自分の言葉で言う
        return "非公開の置き場です。トークンを端末で入れてください。"
    if auth:
        return "Hugging Face の置き場を開けませんでした（非公開の置き場です。この PC で hf auth login をしてから再開してください）"
    if name == "RevisionNotFoundError":
        return "置き場に一覧の版（revision）がありません．一覧（models.json）を新しくしてください"
    if name == "EntryNotFoundError":
        return f"置き場にファイルがありません: {text}"
    # 11/15: huggingface_hub 1.12 はつながらないとき，やり直しの中で「client has been closed」の RuntimeError を出す
    if name in ("ConnectError", "ConnectTimeout", "ReadTimeout", "LocalEntryNotFoundError", "OfflineModeIsEnabled")             or "client has been closed" in text:
        return "Hugging Face につながりませんでした（ネットワークを確かめて再開してください）"
    return f"{name}: {text}"


KEPT = []   # 検査で合わなかったが，前から手元にあったので消さなかったファイル


# 11/26 エンジン 3（0.2.0 の候補．空きの見積もりの直し）: 前は「一覧と同じ大きさのファイル」を持っている物と数えたので，
# 同じ大きさで中身が違うファイル（版を上げた・手で写した・壊れた）を huggingface_hub が落とし直すとき，その分の空きを見ず，
# 途中で空きが尽きて数十 GB の .incomplete が残りえた．いまは「一覧の版の物と分かっている」ファイルだけを持っている物と数え，
# ほかは全体の大きさから，そのファイルの途中のファイル（.incomplete）の分だけを引く．
def _hf_meta(f):
    """huggingface_hub の印（<置き場>/.cache/huggingface/download/<道のり>.metadata: commit・etag・時刻の 3 行）．無ければ None"""
    p = os.path.join(LOCAL, ".cache", "huggingface", "download", *f.split("/")) + ".metadata"
    try:
        with open(p, encoding="utf-8") as fh:
            return {"commit": fh.readline().strip(), "etag": fh.readline().strip(), "ts": float(fh.readline().strip())}
    except (OSError, ValueError):
        return None


def _partial_bytes(f):
    """このファイルの途中のファイルの大きさ（いちばん大きい物）．huggingface_hub 1.x の名前は，印と同じフォルダーの
    「<印の名前の sha1 の urlsafe base64>.<etag>.incomplete」（_local_folder.py の incomplete_path）"""
    import base64
    parts = f.split("/")
    d = os.path.join(LOCAL, ".cache", "huggingface", "download", *parts[:-1])
    pre = base64.urlsafe_b64encode(hashlib.sha1((parts[-1] + ".metadata").encode()).digest()).decode() + "."
    best = 0
    try:
        for n in os.listdir(d):
            if n.startswith(pre) and n.endswith(".incomplete"):
                best = max(best, os.path.getsize(os.path.join(d, n)))
    except OSError:
        pass
    return best


def _known_current(f, size, revision, sha):
    """手元のファイルが一覧の版の物と分かっているか．sha256 のある物は sha256 で，無い物（pack．MANIFEST.json で照らす）は
    固定の revision で見る．どちらも分からない物は「分からない」（＝持っていないと数える）"""
    p = os.path.join(LOCAL, f)
    try:
        st = os.stat(p)
    except OSError:
        return False
    if st.st_size != size:
        return False
    m = _hf_meta(f)    # huggingface_hub が落とした後に触られていない（huggingface_hub と同じ「時刻 − 1 秒」の決まり）
    if m and st.st_mtime - 1 <= m["ts"] and ((sha and m["etag"] == sha) or (not sha and revision and m["commit"] == revision)):
        return True
    h = (_hash_record().get("files") or {}).get(f) or {}    # 空きが足りないときにその場で照らした結果（recheck_same_size）
    if sha and h.get("sha256") == sha and h.get("bytes") == st.st_size and str(h.get("mtime_ns")) == str(st.st_mtime_ns):
        return True
    try:
        v = json.load(open(os.path.join(VERIFIED_DIR, f"verified-{A.id}.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return False
    r = (v.get("files") or {}).get(f) or {}
    if not (v.get("ok") and os.path.abspath(str(v.get("local_dir", ""))).lower() == os.path.abspath(LOCAL).lower()
            and r.get("bytes") == st.st_size and str(r.get("mtime_ns")) == str(st.st_mtime_ns)):
        return False
    return bool((sha and r.get("sha256") == sha) or (not sha and revision and v.get("revision") == revision))


def _hash_record_path():
    return os.path.join(VERIFIED_DIR, f"hashcheck-{A.id}.json")


def _hash_record():
    try:
        h = json.load(open(_hash_record_path(), encoding="utf-8"))
        if os.path.abspath(str(h.get("local_dir", ""))).lower() == os.path.abspath(LOCAL).lower():
            return h
    except (OSError, ValueError):
        pass
    return {"id": A.id, "local_dir": os.path.abspath(LOCAL), "files": {}}


def _write_json_atomic(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    t = p + ".tmp"
    with open(t, "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False, indent=1)
    os.replace(t, p)


def _record_verified_file(f_rel, rec_entry):
    """Persist a single verified file entry into hashcheck-<id>.json atomically."""
    if not f_rel or not isinstance(rec_entry, dict):
        return
    hc = _hash_record()
    hc.setdefault("files", {})[f_rel] = {
        "bytes": int(rec_entry.get("bytes") or 0),
        "mtime_ns": str(rec_entry.get("mtime_ns") or ""),
        "sha256": str(rec_entry.get("sha256") or "").lower(),
    }
    hc["at"] = time.time()
    _write_json_atomic(_hash_record_path(), hc)


def _is_non_transient_dl_error(e):
    """Return True for permanent/non-retryable download errors (auth, 404, revision, disk full, stop)."""
    if isinstance(e, Stopped):
        return True
    if isinstance(e, OSError):
        import errno as _errno
        if getattr(e, "errno", None) == _errno.ENOSPC or getattr(e, "winerror", None) in (39, 112):
            return True
    name = type(e).__name__
    if name in ("RepositoryNotFoundError", "GatedRepoError", "RevisionNotFoundError", "EntryNotFoundError", "BadRequestError"):
        return True
    code = getattr(getattr(e, "response", None), "status_code", None)
    if code in (400, 401, 403, 404, 405, 410, 422):
        return True
    txt = str(e)
    for tok in ("401 Client Error", "403 Client Error", "404 Client Error", " 401 ", " 403 ", " 404 "):
        if tok in f" {txt} ":
            return True
    return False


def _retry_delays():
    raw = (os.environ.get("SYNC_DL_RETRY_DELAYS") or "").strip()
    if raw:
        try:
            ds = tuple(max(0.0, float(x.strip())) for x in raw.split(",") if x.strip())
            if ds:
                return ds
        except ValueError:
            pass
    return (3, 6, 12, 24, 30, 30)


def _download_with_retry(hfh, filename, kw):
    """Wrap hfh.hf_hub_download with transient network error retries (up to 6 attempts; polls stop_asked every 0.5s)."""
    delays = _retry_delays()
    max_attempts = len(delays)
    for attempt in range(1, max_attempts + 1):
        if stop_asked():
            raise Stopped()
        try:
            res = hfh.hf_hub_download(filename=filename, **kw)
            if S.get("message") and "再試行" in str(S.get("message")):
                S["message"] = None
            return res
        except Stopped:
            raise
        except Exception as e:  # noqa: BLE001
            if _is_non_transient_dl_error(e) or attempt >= max_attempts:
                raise
            wait_s = delays[attempt - 1]
            S["message"] = f"一時的な通信エラーのため {wait_s:g} 秒後に再試行します ({attempt}/{max_attempts}): {filename}"
            S["speed_bps"] = None
            S["eta_s"] = None
            _samples.clear()
            write(True)
            end_t = time.time() + wait_s
            while True:
                if stop_asked():
                    raise Stopped()
                rem = end_t - time.time()
                if rem <= 0:
                    break
                time.sleep(min(0.5, rem))


def _cleanup_split_leftovers(parts, parts_manifest=None):
    """Delete leftover split part files, their HF download cache entries, and temporary parts manifest."""
    for p in (parts or ()):
        pp = p["path"] if isinstance(p, dict) else str(p)
        try:
            os.remove(os.path.join(LOCAL, pp))
        except OSError:
            pass
        _remove_hf_cache_for(pp)
    if parts_manifest:
        try:
            os.remove(os.path.join(LOCAL, parts_manifest))
        except OSError:
            pass
        _remove_hf_cache_for(parts_manifest)


def recheck_same_size(files, sizes, revision, shas):
    """11/26（止めない形）: 空きが足りないと出たときだけ，「分からない」が大きさの合うファイル（手で写した物など）を，
    その場で sha256 で照らす．照らした結果は 1 ファイル終わるごとに hashcheck-<id>.json に残すので，途中で止めても
    （止める印・中断）照らし終えたファイルは残り，次はその続きから照らす（1 つのファイルの途中からは続けられない）．
    画面は今の「ファイルを検査しています N%」（state verifying・verify の進み具合）をそのまま使う"""
    cand = []
    for f in files:
        p = os.path.join(LOCAL, f)
        if (shas.get(f) and os.path.isfile(p) and os.path.getsize(p) == sizes.get(f, -1)
                and not _known_current(f, sizes.get(f, -1), revision, shas.get(f))):
            cand.append(f)
    if not cand:
        return 0
    total = sum(sizes[f] for f in cand)
    S.update(state="verifying", verify={"done_bytes": 0, "total_bytes": total, "bad": [], "file": None})
    write(True)
    done = [0]

    def on(n):
        done[0] += n
        S["verify"]["done_bytes"] = done[0]
        write()
    hc = _hash_record()
    for f in cand:
        S["verify"]["file"] = f
        p = os.path.join(LOCAL, f)
        st0 = os.stat(p)
        got = sha256_of(p, on)          # 8 MiB ごとに止める印を見る（Stopped）
        st = os.stat(p)
        if st.st_mtime_ns != st0.st_mtime_ns or st.st_size != st0.st_size:
            continue                    # 照らす間に書き換わった物は残さない
        hc.setdefault("files", {})[f] = {"bytes": st.st_size, "mtime_ns": str(st.st_mtime_ns), "sha256": got}
        hc["at"] = time.time()
        _write_json_atomic(_hash_record_path(), hc)
    return total


def _normalize_parts(raw_parts):
    """Normalize split-part entries from catalog or *.parts.json into [{path, bytes, sha256}]."""
    out = []
    for it in (raw_parts or []):
        if isinstance(it, str):
            out.append({"path": it, "bytes": 0, "sha256": None})
        elif isinstance(it, dict):
            p = it.get("path") or it.get("filename") or it.get("file") or it.get("name")
            if not p:
                continue
            b = int(it.get("bytes") or it.get("size") or it.get("size_bytes") or 0)
            sha = it.get("sha256")
            out.append({"path": str(p), "bytes": b, "sha256": str(sha).lower() if sha else None})
    return out


def _read_parts_manifest(manifest_path):
    """Parse a *.parts.json manifest file -> (parts_list, total_bytes, full_sha256)."""
    d = json.load(open(manifest_path, encoding="utf-8-sig"))
    parts = _normalize_parts(d.get("parts"))
    total_bytes = int(d.get("total_bytes") or d.get("bytes") or d.get("size") or sum(p["bytes"] for p in parts))
    sha = d.get("sha256") or d.get("target_sha256") or d.get("full_sha256")
    return parts, total_bytes, (str(sha).lower() if sha else None)


def _part_disk_size(rel_path):
    try:
        return os.path.getsize(os.path.join(LOCAL, rel_path))
    except OSError:
        return -1


def _remove_hf_cache_for(rel_path):
    parts = rel_path.split("/")
    meta = os.path.join(LOCAL, ".cache", "huggingface", "download", *parts) + ".metadata"
    try:
        os.remove(meta)
    except OSError:
        pass
    import base64
    d = os.path.join(LOCAL, ".cache", "huggingface", "download", *parts[:-1])
    pre = base64.urlsafe_b64encode(hashlib.sha1((parts[-1] + ".metadata").encode()).digest()).decode() + "."
    try:
        for n in os.listdir(d):
            if n.startswith(pre) and n.endswith(".incomplete"):
                try:
                    os.remove(os.path.join(d, n))
                except OSError:
                    pass
    except OSError:
        pass


def _split_need_bytes(f_entry, target_size, rev, sha):
    """Disk bytes needed for a split-part target file (remaining part bytes + atomic .tmp concat buffer)."""
    f = f_entry["path"]
    if _known_current(f, target_size, rev, sha):
        return 0
    parts = _normalize_parts(f_entry.get("parts"))
    if not parts and f_entry.get("parts_manifest"):
        mp = os.path.join(LOCAL, f_entry["parts_manifest"])
        if os.path.isfile(mp):
            try:
                parts, _, _ = _read_parts_manifest(mp)
            except (OSError, ValueError):
                parts = []
    if not parts:
        # Parts manifest not yet fetched: reserve full download + concat target size
        return target_size * 2
    parts_need = 0
    for p in parts:
        psz = p["bytes"]
        if psz > 0 and _part_disk_size(p["path"]) == psz:
            continue
        parts_need += max(0, psz - _partial_bytes(p["path"]))
    return parts_need + target_size


def _concat_and_verify_parts(target_rel, parts, expected_bytes, expected_sha, parts_manifest=None):
    """Stream-concatenate split parts into <target>.tmp, verify per-part & full SHA256, atomically replace, and clean up parts."""
    target_path = os.path.join(LOCAL, target_rel)
    tmp_path = target_path + ".tmp"
    os.makedirs(os.path.dirname(os.path.abspath(target_path)), exist_ok=True)
    total_expect = expected_bytes or sum(p["bytes"] for p in parts)
    S.update(state="verifying", file=target_rel,
             verify={"done_bytes": 0, "total_bytes": total_expect, "bad": [], "file": target_rel})
    write(True)

    full_h = hashlib.sha256()
    written = 0
    try:
        with open(tmp_path, "wb") as out:
            for p in parts:
                ppath = os.path.join(LOCAL, p["path"])
                if not os.path.isfile(ppath):
                    fail(f"分割ファイルがありません: {p['path']}", 4)
                if p["bytes"] > 0 and os.path.getsize(ppath) != p["bytes"]:
                    try:
                        os.remove(ppath)
                    except OSError:
                        pass
                    _remove_hf_cache_for(p["path"])
                    fail(f"分割ファイルの大きさが合いません: {p['path']}（消しました．再開で落とし直します）", 4)
                ph = hashlib.sha256() if p.get("sha256") else None
                with open(ppath, "rb", buffering=0) as inp:
                    while True:
                        buf = inp.read(8 << 20)
                        if not buf:
                            break
                        out.write(buf)
                        full_h.update(buf)
                        if ph is not None:
                            ph.update(buf)
                        written += len(buf)
                        S["verify"]["done_bytes"] = written
                        write()
                        if stop_asked():
                            raise Stopped()
                if ph is not None and ph.hexdigest() != p["sha256"]:
                    try:
                        os.remove(ppath)
                    except OSError:
                        pass
                    _remove_hf_cache_for(p["path"])
                    fail(f"分割ファイルの検査が合いませんでした: {p['path']}（消しました．再開で落とし直します）", 4)
            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise

    got_sha = full_h.hexdigest()
    if expected_bytes and written != expected_bytes:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        fail(f"結合後の大きさが合いません: {target_rel}（期待 {expected_bytes} B、実際 {written} B）", 4)
    if expected_sha and got_sha != str(expected_sha).lower():
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        for p in parts:
            try:
                os.remove(os.path.join(LOCAL, p["path"]))
            except OSError:
                pass
            _remove_hf_cache_for(p["path"])
        fail(f"結合後の検査（SHA256）が合いませんでした: {target_rel}（分割ファイルを消しました．再開で落とし直します）", 4)

    _replace_retries = 12
    _replace_delay = 0.25
    try:
        for _attempt in range(_replace_retries):
            try:
                os.replace(tmp_path, target_path)
                break
            except OSError as _re:
                _werr = getattr(_re, "winerror", None)
                _is_lock = isinstance(_re, PermissionError) or (_werr in (5, 32))
                if not _is_lock or _attempt == _replace_retries - 1:
                    raise
                time.sleep(_replace_delay)
                _replace_delay = min(2.0, _replace_delay * 2.0)
    except BaseException as _e:
        for _rm_try in range(4):
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
                break
            except OSError:
                time.sleep(0.25)
        if isinstance(_e, OSError):
            fail(f"結合済みファイルを配置できませんでした（別ソフトが掴んでいる可能性があります）: {target_rel} ({_e})", 6)
        raise
    # Clean up part files, their HF download cache metadata, and temporary parts manifest
    for p in parts:
        try:
            os.remove(os.path.join(LOCAL, p["path"]))
        except OSError:
            pass
        _remove_hf_cache_for(p["path"])
    if parts_manifest:
        try:
            os.remove(os.path.join(LOCAL, parts_manifest))
        except OSError:
            pass
        _remove_hf_cache_for(parts_manifest)
    st = os.stat(target_path)
    return {"bytes": st.st_size, "mtime_ns": str(st.st_mtime_ns), "sha256": got_sha}


def need_bytes(files, sizes, revision, shas, entries_by_path=None):
    """落とすのに要るバイト数（空きの見積もり）．分かっている物は 0，ほかは大きさ − 途中のファイルの分．分割ファイルは結合用の一時分も含める"""
    n = 0
    eb = entries_by_path or {}
    for f in files:
        fe = eb.get(f) or {}
        if fe.get("parts") or fe.get("parts_manifest"):
            n += _split_need_bytes(fe, sizes.get(f, 0), revision, shas.get(f))
        elif not _known_current(f, sizes.get(f, -1), revision, shas.get(f)):
            n += max(0, sizes.get(f, 0) - _partial_bytes(f))
    return n


def verify(files, manifest, deletable=(), preverified=None):
    """MANIFEST.json の sha256 で確かめる．合わないファイルの名前を返す．消すのは deletable（今回ダウンロードした物）だけで，
    前から手元にあったファイルは消さない（11/15: 本人が作った pack の専門家のファイルを，検査のボタンで消さないため）"""
    pv = preverified or {}
    total = sum(manifest[f]["bytes"] for f in files)
    S.update(state="verifying", verify={"done_bytes": 0, "total_bytes": total, "bad": [], "file": None})
    write(True)
    vdone = [0]

    def on(n):
        vdone[0] += n
        S["verify"]["done_bytes"] = vdone[0]
        write()
    bad, rec = [], {}
    for f in files:
        S["verify"]["file"] = f
        p = os.path.join(LOCAL, f)
        want = manifest[f]
        if not os.path.exists(p) or os.path.getsize(p) != want["bytes"]:
            bad.append(f)
            continue
        if not want.get("sha256"):          # 11/15 app1115: 指紋の無いファイル（共通の部品の一部）は大きさだけ
            st = os.stat(p)
            rec[f] = {"bytes": st.st_size, "mtime_ns": str(st.st_mtime_ns)}
            on(want["bytes"])
            continue
        st0 = os.stat(p)
        pvr = pv.get(f)
        if (pvr and pvr.get("bytes") == st0.st_size and str(pvr.get("mtime_ns")) == str(st0.st_mtime_ns)
                and pvr.get("sha256") == str(want["sha256"]).lower()):
            rec[f] = dict(pvr)
            on(want["bytes"])
            continue
        got = sha256_of(p, on)
        if got != str(want["sha256"]).lower():
            bad.append(f)
            if f not in deletable:
                KEPT.append(f)
                continue
            try:
                os.remove(p)
            except OSError:
                pass
            meta = os.path.join(LOCAL, ".cache", "huggingface", "download", f + ".metadata")
            if os.path.exists(meta):          # 印を残すと huggingface_hub が「もうある」と見て落とし直さない
                os.remove(meta)
        else:
            st = os.stat(p)
            rec[f] = {"bytes": st.st_size, "mtime_ns": str(st.st_mtime_ns), "sha256": got}   # 11/26: 照らした指紋も残す
    S["verify"]["bad"] = bad
    return bad, rec


def move_unfinished():
    """12/19 エンジン 3（0.3.0 P3c．design-0300\\move-lock-table-e3.md の表 2 の 2）: データの置き場の移動が済んでいないか．状態のファイルの
    置き場（--verified-dir か --status のフォルダー＝models-state）の move.json を，起動の道具の sync_move.active と同じ決まりで読む
    （copying・switching・cleaning，120 秒以内の checking，あるのに読めない）"""
    p = os.path.join(A.verified_dir or os.path.dirname(os.path.abspath(A.status)), "move.json")
    if not os.path.exists(p):
        return False
    try:
        with open(p, encoding="utf-8-sig") as f:
            j = json.load(f)
    except (OSError, ValueError):
        return True
    if not isinstance(j, dict):
        return j is None
    st = j.get("state")
    if st == "checking":
        return time.time() - float(j.get("started_at") or 0) <= 120
    return st in ("copying", "switching", "cleaning")


def main():
    if move_unfinished():      # 移している最中の置き場には書かない（中継が先に断る．ここは手で流した時・古い中継の時のため）
        fail("データの置き場を移しています（終わってからやり直してください）")
    if M is None:
        fail(f"一覧に {A.id} がありません")
    if not LOCAL:
        fail("置き場（local_dir）が一覧にありません")
    S["message"] = None
    write(True)
    os.makedirs(LOCAL, exist_ok=True)
    files = [f["path"] for f in M["files"]]
    entries_by_path = {f["path"]: f for f in M["files"]}
    if A.only:
        files = [f for f in files if f in A.only] or list(A.only)
    sizes = {f["path"]: f["bytes"] for f in M["files"]}
    # Addendum #2: Clean any stale <target>.tmp left by a killed/power-cut split concat BEFORE disk-space check!
    if not A.verify_only:
        for _tf in files:
            _tmp_stale = os.path.join(LOCAL, _tf) + ".tmp"
            if os.path.isfile(_tmp_stale):
                try:
                    os.remove(_tmp_stale)
                except OSError:
                    pass
    # 始める前から大きさどおりにあったファイル（今回のダウンロードでは触らない物）
    pre = {f for f in files if os.path.exists(os.path.join(LOCAL, f)) and os.path.getsize(os.path.join(LOCAL, f)) == sizes.get(f, -1)}
    preverified = {}   # 分割結合の途中で全バイトの sha256 を照合済みのファイル（後の verify で再読込を省く）

    if not A.verify_only:
        try:
            import huggingface_hub as hfh
        except ImportError:
            fail("huggingface_hub が入っていません（py -3 -m pip install huggingface_hub）")
        hf = M.get("hf") or {}
        if not hf.get("repo"):
            fail(f"{M.get('name', A.id)} の置き場（Hugging Face）がまだ決まっていません（一覧 models.json の hf.repo）")
        kw = dict(repo_id=hf["repo"], revision=hf.get("revision") or None, repo_type=hf.get("repo_type") or "model",
                  local_dir=LOCAL, tqdm_class=Progress)
        if A.endpoint:
            kw["endpoint"] = A.endpoint
        # 空きの確かめ（要る分＋2 GiB）．11/26: 要る分は need_bytes（一覧の版の物と分かっているファイルだけを除き，
        # 途中のファイルの分を引く）．前の「大きさの合うファイルは持っている」は，同じ大きさで落とし直す物を見落とした
        total = sum(sizes.get(f, 0) for f in files)
        rev = hf.get("revision") or ""
        shas = {f["path"]: f.get("sha256") for f in M["files"]}
        need = need_bytes(files, sizes, rev, shas, entries_by_path)
        free = shutil.disk_usage(LOCAL).free
        if free < need + 2 * GIB:
            # 11/26（止めない形）: 足りないと出たときだけ，大きさの合うファイルをその場で照らして数え直す．pack は一覧に
            # sha256 が無いので，先に MANIFEST.json（小さい．いつも最初に落とす物）を落として，その sha256 で照らす
            if "MANIFEST.json" in files and not all(shas.get(f) for f in files if f != "MANIFEST.json"):
                try:
                    _download_with_retry(hfh, "MANIFEST.json", kw)
                    with open(os.path.join(LOCAL, "MANIFEST.json"), encoding="utf-8") as _mfh:
                        mf = json.load(_mfh).get("files") or {}
                    for f in files:
                        if not shas.get(f) and (mf.get(f) or {}).get("sha256") and mf[f].get("bytes") == sizes.get(f):
                            shas[f] = mf[f]["sha256"]
                except Stopped:
                    raise
                except Exception as e:     # noqa: BLE001  つながらない・読めない: 照らせないまま，下の決まりで断る
                    print(f"[model_dl] MANIFEST.json for the space check: {explain(e)}", flush=True)
            if recheck_same_size(files, sizes, rev, shas):
                need = need_bytes(files, sizes, rev, shas, entries_by_path)
                S.update(verify=None)
            if free < need + 2 * GIB:
                fail(f"置き場のドライブの空きが足りません（要 {need / GIB + 2:.1f} GiB、空き {free / GIB:.1f} GiB）", 3)
        # 小さいファイルから（MANIFEST.json が一番先．大きいファイルは最後）
        order = sorted(files, key=lambda f: (f != "MANIFEST.json", sizes.get(f, 0)))
        S.update(state="downloading", total_bytes=total, files_total=len(order), done_bytes=0)
        write(True)
        for i, f in enumerate(order):
            if stop_asked():
                raise Stopped()
            fe = entries_by_path.get(f) or {}
            is_split = bool(fe.get("parts") or fe.get("parts_manifest"))
            if is_split:
                parts_cat = _normalize_parts(fe.get("parts"))
                pm_rel = fe.get("parts_manifest")
                want_sha_pre = shas.get(f)
                if not want_sha_pre and os.path.isfile(os.path.join(LOCAL, "MANIFEST.json")):
                    try:
                        with open(os.path.join(LOCAL, "MANIFEST.json"), encoding="utf-8") as _mfh:
                            mf_f = (json.load(_mfh).get("files") or {}).get(f) or {}
                        if mf_f.get("sha256") and (not sizes.get(f) or mf_f.get("bytes") == sizes.get(f)):
                            want_sha_pre = mf_f["sha256"]
                            shas[f] = want_sha_pre
                    except (OSError, ValueError):
                        pass
                # Addendum #3: If target file ALREADY exists on disk with exact size, verify in-place BEFORE downloading any split parts!
                target_disk = os.path.join(LOCAL, f)
                if (not _known_current(f, sizes.get(f, -1), rev, want_sha_pre)
                        and want_sha_pre and os.path.isfile(target_disk) and os.path.getsize(target_disk) == sizes.get(f, -1)):
                    recheck_same_size([f], sizes, rev, {f: want_sha_pre})
                    S.update(state="downloading", verify=None)
                if _known_current(f, sizes.get(f, -1), rev, want_sha_pre):
                    _cleanup_split_leftovers(parts_cat, pm_rel)
                    _hc_entry = (_hash_record().get("files") or {}).get(f)
                    if _hc_entry and want_sha_pre and _hc_entry.get("sha256") == str(want_sha_pre).lower():
                        preverified[f] = dict(_hc_entry)
                    _samples.clear()
                    CUR["base"] += sizes.get(f, 0)
                    CUR["file_n"] = 0
                    S.update(files_done=i + 1, done_bytes=CUR["base"], speed_bps=None, eta_s=None)
                    write(True)
                    continue
                parts = list(parts_cat)
                pm_sha = None
                pm_total = 0
                if not parts and pm_rel:
                    try:
                        S["file"] = pm_rel
                        write(True)
                        _download_with_retry(hfh, pm_rel, kw)
                        parts, pm_total, pm_sha = _read_parts_manifest(os.path.join(LOCAL, pm_rel))
                    except Stopped:
                        raise
                    except Exception as e:  # noqa: BLE001  parts.json が無いリポは通常の単体ファイル取得へフォールバック
                        if type(e).__name__ == "EntryNotFoundError" or "404" in str(e):
                            parts = []
                        else:
                            import traceback
                            traceback.print_exc()
                            fail(explain(e))
                if parts:
                    # 結合時の期待 SHA256（catalog -> parts.json -> MANIFEST.json の順で解決）
                    want_sha = shas.get(f) or pm_sha
                    if not want_sha and os.path.isfile(os.path.join(LOCAL, "MANIFEST.json")):
                        try:
                            with open(os.path.join(LOCAL, "MANIFEST.json"), encoding="utf-8") as _mfh:
                                mf_f = (json.load(_mfh).get("files") or {}).get(f) or {}
                            want_sha = mf_f.get("sha256")
                        except (OSError, ValueError):
                            pass
                    want_bytes = sizes.get(f) or pm_total or sum(p["bytes"] for p in parts)
                    part_base_start = CUR["base"]
                    for p in parts:
                        if stop_asked():
                            raise Stopped()
                        S["file"] = p["path"]
                        CUR["file_n"] = 0
                        p_disk = os.path.join(LOCAL, p["path"])
                        part_cached = bool(p["bytes"] > 0 and os.path.isfile(p_disk) and os.path.getsize(p_disk) == p["bytes"])
                        write(True)
                        try:
                            _download_with_retry(hfh, p["path"], kw)
                        except Stopped:
                            raise
                        except Exception as e:  # noqa: BLE001
                            import traceback
                            traceback.print_exc()
                            fail(explain(e))
                        psz = p["bytes"] or os.path.getsize(p_disk)
                        CUR["base"] += psz
                        CUR["file_n"] = 0
                        S["done_bytes"] = min(S["total_bytes"], CUR["base"])
                        if part_cached:
                            _samples.clear()
                        else:
                            account(S["done_bytes"])
                        write(True)
                    rec_joined = _concat_and_verify_parts(f, parts, want_bytes, want_sha, parts_manifest=pm_rel)
                    preverified[f] = rec_joined
                    # Addendum #3: Persist verified hash immediately after concat+replace so crash before final verify never re-downloads 60 GB!
                    _record_verified_file(f, rec_joined)
                    _samples.clear()
                    CUR["base"] = part_base_start + sizes.get(f, rec_joined["bytes"])
                    CUR["file_n"] = 0
                    S.update(state="downloading", files_done=i + 1, done_bytes=CUR["base"], verify=None)
                    write(True)
                    continue
            S["file"] = f
            CUR["file_n"] = 0
            f_cached = _known_current(f, sizes.get(f, -1), rev, shas.get(f))
            write(True)
            try:
                _download_with_retry(hfh, f, kw)
            except Stopped:
                raise
            except Exception as e:     # noqa: BLE001  画面に 1 行で出す（詳しくは標準出力＝中継の記録へ）
                import traceback
                traceback.print_exc()
                fail(explain(e))
            CUR["base"] += sizes.get(f, os.path.getsize(os.path.join(LOCAL, f)))
            CUR["file_n"] = 0
            S.update(files_done=i + 1, done_bytes=CUR["base"])
            if f_cached:
                _samples.clear()
            else:
                account(CUR["base"])
            write(True)

    mpath = os.path.join(LOCAL, "MANIFEST.json")
    if not any(f["path"] == "MANIFEST.json" for f in M["files"]):
        # 11/15 app1115: MANIFEST.json の無い物（共通の部品）は，一覧の大きさと sha256 で確かめる
        manifest = {f["path"]: {"bytes": f["bytes"], "sha256": f.get("sha256")} for f in M["files"]}
        bad, rec = verify(files, manifest, deletable=set() if A.verify_only else {f for f in files if f not in pre}, preverified=preverified)
        out = {"id": A.id, "local_dir": os.path.abspath(LOCAL), "at": time.time(), "ok": not bad and not A.only,
               "partial": bool(A.only), "bad": bad, "files": rec,
               "revision": (M.get("hf") or {}).get("revision") or ""}   # 11/26: どの版で確かめたか
        os.makedirs(VERIFIED_DIR, exist_ok=True)
        json.dump(out, open(os.path.join(VERIFIED_DIR, f"verified-{A.id}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        if bad:
            fail("検査で合わないファイルがありました: " + ", ".join(bad), 4)
        S.update(state="done", file=None, eta_s=0, message="検査済み")
        write(True)
        return
    if not os.path.exists(mpath):
        fail("MANIFEST.json がありません（検査できません）")
    manifest = json.load(open(mpath, encoding="utf-8")).get("files") or {}
    check = [f for f in files if f != "MANIFEST.json"]
    missing = [f for f in check if f not in manifest]
    if missing:
        fail(f"MANIFEST.json に載っていないファイルがあります: {', '.join(missing)}")
    wrong = [f for f in check if f in sizes and sizes[f] != manifest[f]["bytes"]]
    if wrong:
        fail(f"一覧と MANIFEST.json で大きさが違います: {', '.join(wrong)}（一覧を新しくしてください）")
    bad, rec = verify(check, manifest, deletable=set() if A.verify_only else {f for f in check if f not in pre}, preverified=preverified)
    st = os.stat(mpath)
    rec["MANIFEST.json"] = {"bytes": st.st_size, "mtime_ns": str(st.st_mtime_ns)}
    out = {"id": A.id, "local_dir": os.path.abspath(LOCAL), "at": time.time(), "ok": not bad and not A.only,
           "partial": bool(A.only), "bad": bad, "files": rec,
           "revision": (M.get("hf") or {}).get("revision") or ""}   # 11/26: どの版で確かめたか
    os.makedirs(VERIFIED_DIR, exist_ok=True)
    json.dump(out, open(os.path.join(VERIFIED_DIR, f"verified-{A.id}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if bad:
        gone = [f for f in bad if f not in KEPT]
        msg = "検査で合わないファイルがありました: " + ", ".join(bad)
        if gone:
            msg += "（今回落とした " + ", ".join(gone) + " は消しました．再開で落とし直します）"
        if KEPT:
            msg += "（前から手元にあった " + ", ".join(KEPT) + " は消していません）"
        fail(msg, 4)
    S.update(state="done", file=None, eta_s=0, message="検査済み" if not A.only else "指定のファイルだけ落として検査しました")
    write(True)


if __name__ == "__main__":
    try:
        main()
    except Stopped:
        S.update(state="stopped", speed_bps=None, eta_s=None)
        write(True)
        sys.exit(0)
    except KeyboardInterrupt:
        S.update(state="stopped")
        write(True)
        sys.exit(0)
