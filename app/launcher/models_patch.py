#!/usr/bin/env python3
r"""部品の更新（11/26 エンジン 3．0.2.0 の候補）: 共通の部品（例 Sync-common.gguf）のうち，変わったテンソルだけを差分として落とし，
手元のファイルの同じ位置に上書きする．32.7 GB を丸ごと落とし直さない．

一覧（models.dist.json → catalog.json）の shared の項目に patches[] を置く:
  {"id": "attn-v2-1126", "file": "<項目の files の path>", "to_sha256": "<当てた後の全体の sha256（記録だけ）>",
   "hf": {"repo": "...", "revision": "<固定>"},
   "data":  {"path": "<差分のデータ>", "bytes": N, "sha256": "..."},
   "inline_table": {差分の表そのもの}   （勧め．ネットなしで check できる．120 本で数十 KB）
   または "table": {"path": "<差分の表 .json>", "bytes": n, "sha256": "..."}}
差分の表: {"target_bytes": <元のファイルの大きさ>, "tensors": [{"name", "offset"（元のファイルの中の絶対位置）, "nbytes",
  "data_offset"（データの中の位置）, "sha256_old", "sha256_new"}]}
差分のデータと控えは元のファイルの隣の .sync-patch\ に置く（大きい）．日誌・記録・進み具合は SYNC_HOME\models-state（小さい）．

2 つに分ける（11/26 strata-desktop: 起動を待たせない．会話の decode を遅くしない）:
  prepare（落とす．エンジンが動いたままでよい．元のファイルは触らない）:
    表で範囲を照らす（元か新しいか）→ 空き（データ＋控え＋1 GiB）→ データを落とす（進み具合は patch-<項目>-progress.json．
    止める印 patch-<項目>.stop で止まる．会話の答えを作っている間（session-proxy の /proxy/status が busy）は書き込みを止める．
    つながりが切れても途中のファイルから続ける）→ データの 1 本ごとの sha256 を照らす → 日誌 prepared．
  apply（当てる．エンジンを止めてから．ネットを使わない）:
    元の範囲を控えに写して照らす（日誌 backed_up）→ 書き込みで開けるか → 日誌 applying → 1 本ずつ上書き・fsync →
    読み直して新しい sha256 と照らす → 日誌 done・記録 patched-<項目>.json（合わなければ控えから戻す）．データは消し，控えは残す．
  update ＝ prepare ＋ apply（CLI・新しく入れたとき）．later（あとで）＝ 走っている prepare を止め，自動では流さない印を置く．
途中で止まったとき（resume）: applying なら，データがそろっていれば前へ進め，無ければ控えから戻す．起動の道具（guard）は，
applying のままなら直してから，prepared なら当ててからエンジンを起こす（どちらも手元だけ）．
ネットに出るのは prepare だけ（Hugging Face．固定の版）．check・verify・apply・rollback・resume・later はネットを使わない．
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request

GIB = 1024 ** 3
CH = 16 * 1024 * 1024
IS_WIN = os.name == "nt"


class PatchError(Exception):
    pass


class Stopped(Exception):
    pass


# ---------------------------------------------------------------- 小さな部品
def _sha_range(f, off, n):
    h = hashlib.sha256()
    f.seek(off)
    left = n
    while left:
        b = f.read(min(CH, left))
        if not b:
            raise PatchError("ファイルが途中で終わっています")
        h.update(b)
        left -= len(b)
    return h.hexdigest()


def _sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(CH), b""):
            h.update(b)
    return h.hexdigest()


def _write_json(p, d):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    t = p + ".tmp"
    with open(t, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(t, p)


def _read_json(p):
    try:
        with open(p, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _fsync(f):
    f.flush()
    os.fsync(f.fileno())


def lower_priority():
    """この（裏の）プロセスの優先度を下げる: Windows は BelowNormal と，I/O・メモリの優先度を下げる背景の形
    （PROCESS_MODE_BACKGROUND_BEGIN．I/O は Very Low）．Linux は nice 10 と，I/O を idle の組（ioprio_set の IOPRIO_CLASS_IDLE）"""
    try:
        if IS_WIN:
            import ctypes
            k = ctypes.windll.kernel32
            h = k.GetCurrentProcess()
            k.SetPriorityClass(h, 0x00004000)       # BELOW_NORMAL_PRIORITY_CLASS
            k.SetPriorityClass(h, 0x00100000)       # PROCESS_MODE_BACKGROUND_BEGIN（I/O Very Low・メモリ Low）
        else:
            os.nice(10)
            try:
                import ctypes
                libc = ctypes.CDLL(None, use_errno=True)
                # ioprio_set(IOPRIO_WHO_PROCESS=1, 0, IOPRIO_CLASS_IDLE(3) << 13)．x86_64 の番号 251
                libc.syscall(251, 1, 0, 3 << 13)
            except Exception:   # noqa: BLE001
                pass
    except Exception:   # noqa: BLE001  下げられなくても続ける
        pass


def proxy_busy(port):
    """会話の答えを作っているか（同梱の session-proxy の /proxy/status の busy・queue）．答えられない（いない）なら False．
    ほかの道具がエンジンへ直に送る依頼はここに出ない（session-proxy を通らない）"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/proxy/status", timeout=2) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        return bool(d.get("busy")) or int(d.get("queue") or 0) > 0
    except Exception:   # noqa: BLE001
        return False


class Ctx:
    """1 つの項目の 1 つの差分．state_dir は SYNC_HOME\\models-state（日誌・記録・進み具合の置き場）"""

    def __init__(self, entry, patch, state_dir, downloader=None, free=None, say=None, busy=None, sleep=None, clock=None):
        self.e, self.p, self.state = entry, patch, state_dir
        self.target = os.path.normpath(os.path.join(entry["local_dir"], patch["file"]))
        # 差分のデータと控え（合わせて差分の 2 倍）は，元のファイルと同じ置き場（利用者が大きな物の置き場に選んだドライブ）に置く．
        # SYNC_HOME（多くは C:）には日誌と記録（小さい）だけ
        self.work = os.path.join(os.path.dirname(self.target), ".sync-patch", f"{entry['id']}-{patch['id']}")
        self.journal_path = os.path.join(state_dir, f"patch-{entry['id']}.json")
        self.record_path = os.path.join(state_dir, f"patched-{entry['id']}.json")
        self.progress_path = os.path.join(state_dir, f"patch-{entry['id']}-progress.json")
        self.stop_path = os.path.join(state_dir, f"patch-{entry['id']}.stop")
        self.later_path = os.path.join(state_dir, f"patch-{entry['id']}-later.json")
        self.data_path = os.path.join(self.work, os.path.basename(patch["data"]["path"]))
        self.table_path = os.path.join(self.work, os.path.basename((patch.get("table") or {}).get("path") or "table.json"))
        self.backup_path = os.path.join(self.work, "backup.bin")
        self.downloader = downloader or hf_downloader
        self.free = free or (lambda p: shutil.disk_usage(p).free)
        self.say = say or (lambda s: None)
        self.busy = busy or (lambda: False)          # 会話の答えを作っているか（その間は書き込みを止める）
        self.sleep = sleep or time.sleep
        self.clock = clock or time.time
        self._table = None

    # 日誌
    def journal(self):
        j = _read_json(self.journal_path)
        return j if j and j.get("patch") == self.p["id"] else None

    def set_journal(self, state, **kw):
        j = self.journal() or {"patch": self.p["id"], "target": self.target}
        j.update(kw, state=state, at=time.time())
        _write_json(self.journal_path, j)

    def progress(self, **kw):
        d = {"id": self.e["id"], "patch": self.p["id"], "at": time.time(), **kw}
        try:
            _write_json(self.progress_path, d)
        except OSError:
            pass

    # 表: 一覧の中に直に置いた物（inline_table．ネットなしで check できる．勧め）か，落とした表
    def table(self, need=True):
        if self._table is None and self.p.get("inline_table"):
            self._table = json.loads(json.dumps(self.p["inline_table"]))
        if self._table is None and self.p.get("table") and os.path.isfile(self.table_path):
            if _sha_file(self.table_path) == self.p["table"]["sha256"]:
                self._table = _read_json(self.table_path)
        if self._table is None and need:
            raise PatchError("差分の表がありません（sync models update で落とします）")
        return self._table

    def backup_bytes(self, t):
        return sum(x["nbytes"] for x in t["tensors"])

    # 手元のファイルの範囲を照らす: old・new・other の数
    def ranges(self, t):
        out = {"old": 0, "new": 0, "other": [], "n": len(t["tensors"])}
        with open(self.target, "rb") as f:
            for x in t["tensors"]:
                s = _sha_range(f, x["offset"], x["nbytes"])
                if s == x["sha256_new"]:
                    out["new"] += 1
                elif s == x["sha256_old"]:
                    out["old"] += 1
                else:
                    out["other"].append(x["name"])
        return out

    def state_of(self, t):
        if not os.path.isfile(self.target):
            return "absent"
        if os.path.getsize(self.target) != t["target_bytes"]:
            return "wrong-size"
        r = self.ranges(t)
        if r["other"]:
            return "broken"
        if r["new"] == r["n"]:
            return "new"
        if r["old"] == r["n"]:
            return "old"
        return "mixed"


# ---------------------------------------------------------------- 落とす
def hf_downloader(patch, rel_path, dest_dir, tqdm_class=None):
    """Hugging Face から固定の版で 1 ファイル落とす（model_dl.py と同じく，テレメトリーなし・xet なし）．落とした先の道のりを返す．
    途中で止まっても，同じ置き場の .incomplete から続きを落とす（huggingface_hub の local_dir）"""
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    import huggingface_hub as hfh   # noqa: PLC0415  必要なときだけ読む
    hf = patch.get("hf") or {}
    if not hf.get("repo") or not hf.get("revision"):
        raise PatchError("差分の置き場（Hugging Face の repo と固定の revision）が一覧にありません")
    stage = os.path.join(dest_dir, "_hf")
    kw = {"tqdm_class": tqdm_class} if tqdm_class else {}
    p = hfh.hf_hub_download(repo_id=hf["repo"], revision=hf["revision"], filename=rel_path, local_dir=stage, **kw)
    out = os.path.join(dest_dir, os.path.basename(rel_path))
    os.replace(p, out)
    return out


def _tracker(c, total):
    """huggingface_hub の進み具合の棒の代わり（model_dl.py の Progress と同じ作り．hf は cls(**kwargs) で作り update(n) を呼ぶ）．
    - 止める印を見る（Stopped）．
    - 会話の答えを作っている間は，ここで待つ（書き込みが止まる．待った時間も進み具合に入る）．
    - 残りの時間は，直近 5 分の実の時計での進み（待った時間を含む）から見積もる．決め打ちの時間は無い"""
    samples = []
    waited = [0.0]
    asked = [0.0]   # 答えを作っているかを最後に確かめた時（2 秒に 1 回まで）

    def busy_now():
        now = c.clock()
        if now - asked[0] < 2:
            return False
        asked[0] = now
        return c.busy()

    class P:
        def __init__(self, *a, total=None, initial=0, **k):
            self.n = initial or 0
            self.total = total or c.p["data"]["bytes"]
            samples.append((c.clock(), self.n))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def _write(self, state):
            now = c.clock()
            samples.append((now, self.n))
            while len(samples) > 2 and now - samples[0][0] > 300:
                samples.pop(0)
            t0, n0 = samples[0]
            speed = (self.n - n0) / (now - t0) if now > t0 else None
            left = max(0, self.total - self.n)
            eta = left / speed if speed and speed > 0 else None
            c.progress(state=state, done_bytes=self.n, total_bytes=self.total, speed_bps=speed, eta_s=eta, waited_s=round(waited[0]))

        def update(self, n=1):
            self.n += n
            if os.path.exists(c.stop_path):
                raise Stopped()
            if busy_now():                    # 答えを作っている間は書かない（decode を遅くしない）
                self._write("paused")
                while c.busy():
                    if os.path.exists(c.stop_path):
                        raise Stopped()
                    c.sleep(2)
                    waited[0] += 2
            if not samples or c.clock() - samples[-1][0] >= 1:
                self._write("downloading")

        def close(self):
            pass

        def set_description(self, *a, **k):
            pass

        def refresh(self, *a, **k):
            pass
    return P


def _fetch(c, item, dest, progress=False, tries=8):
    """1 ファイルを落として sha256 を照らす．つながりが切れたら（長く待った後など）途中のファイルから続ける（tries 回まで）"""
    if os.path.isfile(dest) and os.path.getsize(dest) == item["bytes"] and _sha_file(dest) == item["sha256"]:
        return
    last = None
    for i in range(tries):
        try:
            got = c.downloader(c.p, item["path"], c.work, _tracker(c, item["bytes"]) if progress else None)
            break
        except (Stopped, PatchError):
            raise
        except Exception as e:   # noqa: BLE001  つながらない・切れた
            last = e
            if os.path.exists(c.stop_path):
                raise Stopped() from e
            c.sleep(min(60, 5 * (i + 1)))
    else:
        raise PatchError(f"差分を落とせませんでした（つながりません）: {last}")
    if os.path.abspath(got) != os.path.abspath(dest):
        os.replace(got, dest)
    if os.path.getsize(dest) != item["bytes"] or _sha_file(dest) != item["sha256"]:
        try:
            os.remove(dest)
        except OSError:
            pass
        raise PatchError(f"落とした {os.path.basename(dest)} の sha256 が一覧と合いません（消しました）")


# ---------------------------------------------------------------- 当てる・戻す
def _check_data(c, t):
    """データの 1 本ごとの新しい sha256 を照らす"""
    with open(c.data_path, "rb") as d:
        for x in t["tensors"]:
            if _sha_range(d, x["data_offset"], x["nbytes"]) != x["sha256_new"]:
                raise PatchError(f"差分のデータの {x['name']} が表と合いません")


def _write_all(c, t, src_path, src_key, after_each=None):
    """src（データか控え）から全部の範囲を書く．src_key は src の中の位置の欄（data_offset か backup_offset）"""
    with open(src_path, "rb") as s, open(c.target, "r+b") as f:
        for i, x in enumerate(t["tensors"]):
            s.seek(x[src_key])
            f.seek(x["offset"])
            left = x["nbytes"]
            while left:
                b = s.read(min(CH, left))
                f.write(b)
                left -= len(b)
            if after_each:
                after_each(i, f)       # 試し用（途中で止まる真似）
        _fsync(f)


def _backup(c, t):
    off = 0
    with open(c.target, "rb") as f, open(c.backup_path + ".part", "wb") as b:
        for x in t["tensors"]:
            x["backup_offset"] = off
            f.seek(x["offset"])
            left = x["nbytes"]
            while left:
                blk = f.read(min(CH, left))
                b.write(blk)
                left -= len(blk)
            off += x["nbytes"]
        _fsync(b)
    os.replace(c.backup_path + ".part", c.backup_path)
    with open(c.backup_path, "rb") as b:
        for x in t["tensors"]:
            if _sha_range(b, x["backup_offset"], x["nbytes"]) != x["sha256_old"]:
                raise PatchError(f"バックアップの {x['name']} が元と合いません")
    return {x["name"]: x["backup_offset"] for x in t["tensors"]}


def _with_backup_offsets(t, offs):
    for x in t["tensors"]:
        x["backup_offset"] = offs[x["name"]]
    return t


def _record(c):
    _write_json(c.record_path, {"patch": c.p["id"], "file": c.p["file"], "to_sha256": c.p.get("to_sha256"), "at": time.time()})


def _finish(c, t):
    r = c.ranges(t)
    if r["new"] != r["n"]:
        raise PatchError("上書きした後の照合が合いません")
    c.set_journal("done")
    _record(c)
    c.progress(state="done")
    try:
        os.remove(c.data_path)
    except OSError:
        pass


def _state_error(st):
    return PatchError({"wrong-size": "元のファイルの大きさが違います",
                       "broken": "元のファイルの一部が元の版とも新しい版とも合いません（壊れています．落とし直してください）",
                       "mixed": "元と新しいが混ざっています（sync models update でもう一度）",
                       "absent": "元のファイルがありません（先にダウンロードしてください）"}.get(st, st))


def prepare(c):
    """落とす（元のファイルは触らない．エンジンが動いたままでよい）．返す: "prepared"・"already"．止める印なら Stopped"""
    j = c.journal()
    if j and j.get("state") == "applying":
        raise PatchError("当てている途中で止まっています（sync models update で直します）")
    if j and j.get("state") in ("prepared", "backed_up") and os.path.isfile(c.data_path):
        return "prepared"
    os.makedirs(c.work, exist_ok=True)
    try:
        os.remove(c.stop_path)
    except OSError:
        pass
    if not c.p.get("inline_table"):
        _fetch(c, c.p["table"], c.table_path)
    t = c.table()
    st = c.state_of(t)
    if st == "new":
        c.set_journal("done")
        _record(c)
        c.progress(state="done")
        return "already"
    if st != "old":
        raise _state_error(st)
    need = (0 if os.path.isfile(c.data_path) else c.p["data"]["bytes"]) + \
        (0 if os.path.isfile(c.backup_path) else c.backup_bytes(t)) + GIB
    fr = c.free(c.work)
    if fr < need:
        raise PatchError(f"空きが足りません（要 {need / GIB:.1f} GiB、空き {fr / GIB:.1f} GiB）")
    c.set_journal("downloading")
    c.progress(state="downloading", done_bytes=0, total_bytes=c.p["data"]["bytes"])
    try:
        _fetch(c, c.p["data"], c.data_path, progress=True)
    except Stopped:
        c.progress(state="stopped")
        raise
    except PatchError as e:
        c.progress(state="failed", error=str(e))
        raise
    _check_data(c, t)
    c.set_journal("prepared")
    c.progress(state="ready", done_bytes=c.p["data"]["bytes"], total_bytes=c.p["data"]["bytes"])
    return "prepared"


def apply(c, after_each=None):
    """当てる（エンジンを止めてから．ネットを使わない）．prepare が済んでいること．返す: "applied"・"already"．"""
    j = c.journal() or {}
    if j.get("state") == "applying":
        return resume(c, after_each=after_each)
    t = c.table()
    st = c.state_of(t)
    if st == "new":
        if j.get("state") != "done":
            c.set_journal("done")
            _record(c)
        return "already"
    if st != "old":
        raise _state_error(st)
    if j.get("state") not in ("prepared", "backed_up") or not os.path.isfile(c.data_path):
        raise PatchError("差分がまだそろっていません（sync models prepare か update で落とします）")
    _check_data(c, t)
    if j.get("state") == "backed_up" and os.path.isfile(c.backup_path) and j.get("backup_offsets"):
        t = _with_backup_offsets(t, j["backup_offsets"])
    else:
        offs = _backup(c, t)
        c.set_journal("backed_up", backup_offsets=offs)
    try:   # 先に書き込みで開けるかを確かめる（エンジンなどが掴んでいると Windows では開けない．日誌を進める前に断る）
        with open(c.target, "r+b"):
            pass
    except OSError as e:
        raise PatchError(f"元のファイルに書き込めません（エンジンなどが使っているかもしれません．止めてからもう一度）: {e}")
    c.set_journal("applying")
    c.progress(state="applying")
    _write_all(c, t, c.data_path, "data_offset", after_each)
    try:
        _finish(c, t)
    except PatchError:
        _restore(c, t)
        raise
    return "applied"


def update(c, after_each=None):
    """prepare ＋ apply（途中からでも）．返す: "applied" か "already"．"""
    j = c.journal()
    if j and j.get("state") == "applying":
        return resume(c, after_each=after_each)
    if prepare(c) == "already":
        return "already"
    return apply(c, after_each=after_each)


def later(c):
    """あとで: 走っている prepare を止め（止める印），自動では流さない印を置く．途中まで落とした分は残る（次は続きから）"""
    os.makedirs(os.path.dirname(c.stop_path), exist_ok=True)
    with open(c.stop_path, "w", encoding="utf-8"):
        pass
    _write_json(c.later_path, {"patch": c.p["id"], "at": time.time()})
    c.progress(state="later")
    return "later"


def _restore(c, t):
    j = c.journal() or {}
    t = _with_backup_offsets(t, j["backup_offsets"])
    _write_all(c, t, c.backup_path, "backup_offset")
    r = c.ranges(t)
    if r["old"] != r["n"]:
        raise PatchError("バックアップから戻した後の照合が合いません（元のファイルを落とし直してください）")
    c.set_journal("rolled_back")
    try:
        os.remove(c.record_path)
    except OSError:
        pass


def resume(c, after_each=None):
    """日誌が途中のとき（ネットを使わない）．applying: データがそろっていれば前へ進め，無ければ控えから戻す．
    返す: "applied"・"rolled_back"・"nothing"（途中ではない）"""
    j = c.journal()
    if not j or j.get("state") != "applying":
        return "nothing"
    t = c.table()
    data_ok = os.path.isfile(c.data_path)
    if data_ok:
        try:
            _check_data(c, t)
        except PatchError:
            data_ok = False
    if data_ok:
        _write_all(c, t, c.data_path, "data_offset", after_each)
        _finish(c, t)
        return "applied"
    if os.path.isfile(c.backup_path) and j.get("backup_offsets"):
        _restore(c, t)
        return "rolled_back"
    raise PatchError("途中で止まった更新を直せません（差分もバックアップもありません）．元のファイルを落とし直してください")


def rollback(c):
    """控えから元に戻す（ネットを使わない）．返す: "rolled_back" か "nothing"（当てていない）"""
    j = c.journal()
    if not j or j.get("state") not in ("done", "applying"):
        return "nothing"
    if not os.path.isfile(c.backup_path) or not j.get("backup_offsets"):
        raise PatchError("バックアップがありません（戻せません）")
    t = c.table()
    if c.state_of(t) == "old":
        c.set_journal("rolled_back")
        return "rolled_back"
    _restore(c, t)
    return "rolled_back"


def check(c, deep=False):
    """手元の様子（ネットを使わない）．既定は日誌と記録だけで答える（速い．画面が開くたびに使う）．
    deep（verify）は表の範囲を読んで照らす（1.45 GB を読む）"""
    j = c.journal() or {}
    js = j.get("state")
    if not os.path.isfile(c.target):
        st = "absent"
    elif deep:
        t = c.table(need=False)
        st = c.state_of(t) if t else "unchecked"
    elif js == "done" and os.path.isfile(c.record_path):
        st = "new"
    elif js == "applying":
        st = "applying"
    elif js in ("prepared", "backed_up") and os.path.isfile(c.data_path):
        st = "ready"
    else:
        st = "old"
    return {"id": c.e["id"], "patch": c.p["id"], "file": c.p["file"], "state": st, "journal": js,
            "download_bytes": c.p["data"]["bytes"] + (c.p.get("table") or {}).get("bytes", 0), "backup": os.path.isfile(c.backup_path),
            "later": os.path.isfile(c.later_path), "progress": _read_json(c.progress_path)}


# ---------------------------------------------------------------- 一覧から・起動の道具の守り
def contexts(catalog, state_dir, **kw):
    out = []
    for e in catalog.get("shared") or []:
        for p in e.get("patches") or []:
            out.append(Ctx(e, p, state_dir, **kw))
    return out


def _detail(say, e):
    """11/27 ②（本人 OK）: 失敗の理由は窓（SYNC_GUI_WINDOW=1）には出さない．端末では出す"""
    if os.environ.get("SYNC_GUI_WINDOW") != "1":
        say(f"  （{e}）")


def guard(catalog, state_dir, say=print, apply_ready=True, **kw):
    """起動の前（エンジンはまだ止まっている．ネットを使わない）:
    - applying（当てている途中）なら，前へ進めるか戻す．できなければ False（起こさない）．
    - prepared（落とし終えた）なら当てる（apply_ready．あとでの印があれば当てない）．失敗しても起動は続ける（元のまま）"""
    ok = True
    for c in contexts(catalog, state_dir, **kw):
        j = c.journal()
        if not j:
            continue
        if j.get("state") == "applying":
            say("  前回の部品の更新が途中で止まっていました。修復しています…")
            try:
                r = resume(c)
                say("  部品の更新を終えました。" if r == "applied" else "  部品を更新の前に戻しました。")
            except PatchError as e:
                say("  部品の更新を修復できませんでした。共通の部品をダウンロードし直してください。")
                _detail(say, e)
                ok = False
        elif apply_ready and j.get("state") in ("prepared", "backed_up") and os.path.isfile(c.data_path) \
                and not os.path.isfile(c.later_path):
            say("  ダウンロードした部品を適用しています…")
            try:
                apply(c)
                say("  部品を適用しました。")
            except PatchError as e:
                say("  部品を適用できませんでした。今の部品のまま起動します。")
                _detail(say, e)
    return ok


def _app_fingerprint(app_root):
    """入れた先の記録（<入れた先>\\state\\state.json の components）の指紋．入れた先の並びでなければ None"""
    st = _read_json(os.path.join(app_root, "state", "state.json")) if app_root else None
    if not st or not isinstance(st.get("components"), dict):
        return None
    comp = {k: (v or {}).get("version") for k, v in sorted(st["components"].items())}
    return hashlib.sha256(json.dumps(comp, sort_keys=True).encode()).hexdigest()


def auto_after_update(catalog, state_dir, app_root, enabled=True, say=print, spawn=None, **kw):
    """11/26 本人の決定（案 2）＋ strata-desktop（起動を待たせない）: アプリの更新・入れ直しの後の最初の起動で，まだ当てていない
    差分の prepare（落とすだけ）を裏の別のプロセスで始める（spawn）．エンジンはすぐ前の部品で起こす．落とし終えたら次の起動の頭
    （guard）か，画面の「今すぐ入れる」で当てる．アプリの版（部品の版）が前の起動から変わったときだけ動く（利用者の更新の続き）．
    一度試した版では二度と自動では流さない．あとでの印・利用者が戻した物は触らない．返す: [(項目, 差分, 結果)]"""
    fp = _app_fingerprint(app_root)
    if fp is None:
        return []
    mark_p = os.path.join(state_dir, "parts-auto.json")
    mark = _read_json(mark_p) or {}
    if mark.get("app") == fp:
        return []
    out = []
    for c in contexts(catalog, state_dir, **kw):
        st = check(c)["state"]
        j = c.journal() or {}
        if st != "old" or j.get("state") == "rolled_back" or os.path.isfile(c.later_path):
            continue
        if not enabled:
            say("  部品の更新があります。会話の画面の「更新」から適用できます。")
            out.append((c.e["id"], c.p["id"], "skipped"))
            continue
        if spawn is None:
            out.append((c.e["id"], c.p["id"], "no-spawn"))
            continue
        try:
            spawn()
            say("  部品の更新を裏でダウンロードしています。会話はそのまま使えます。次の起動から使われます。")
            out.append((c.e["id"], c.p["id"], "started"))
        except OSError as e:
            say("  部品の更新を始められませんでした。今の部品のまま使えます。")
            _detail(say, e)
            out.append((c.e["id"], c.p["id"], f"failed: {e}"))
        break                         # 裏のプロセスは 1 つ（全部の差分を順に落とす）
    _write_json(mark_p, {"app": fp, "at": time.time(), "results": out})
    return out


def spawn_prepare(python, sync_py, env=None):
    """裏の prepare を，この起動の道具から切り離して起こす（窓なし）．優先度は起こされた側が自分で下げる（--background）"""
    args = [python, "-s", "-X", "utf8", sync_py, "models", "prepare", "--json", "--background"]
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "env": env or os.environ.copy()}
    if IS_WIN:
        kw["creationflags"] = 0x08000000 | 0x00000008 | 0x00000200    # CREATE_NO_WINDOW | DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    subprocess.Popen(args, **kw)


# ---------------------------------------------------------------- CLI（sync models …）
USAGE = """sync models check [--json]          部品の更新があるか・当てたか（ネットを使わない．日誌と記録だけ見る）
sync models verify [--json]         手元の部品の範囲を読んで照らす（ネットを使わない）
sync models prepare [--json]        部品の差分を落とすだけ（エンジンが動いたままでよい．元のファイルは触らない）
sync models apply [--json]          落とし終えた差分を当てる（エンジンは止めておく．ネットを使わない）
sync models update [--json] [--yes] 落として当てる（エンジンは止めておく）
sync models later [--json]          走っている prepare を止め，自動では流さない（途中まで落とした分は残る）
sync models rollback [--json]       当てる前に戻す（ネットを使わない）"""


def cli(argv, catalog, state_dir, engine_running=lambda: False, say=print, **kw):
    sub = argv[0] if argv else "check"
    js = "--json" in argv
    if "--background" in argv:
        lower_priority()
    cs = contexts(catalog, state_dir, **kw)
    out = []
    rc = 0
    if sub not in ("check", "verify", "prepare", "apply", "update", "later", "rollback"):
        say(USAGE)
        return 2
    if sub in ("apply", "update", "rollback") and engine_running():
        msg = "エンジンが動いています．先に sync down --engine で止めてください"
        say(json.dumps({"ok": False, "error": msg, "kind": "engine_running"}, ensure_ascii=False) if js else msg)
        return 3
    for c in cs:
        try:
            if sub in ("check", "verify"):
                r = check(c, deep=sub == "verify")
            elif sub == "update" and not js and "--yes" not in argv:
                say(f"{c.e['id']}: {c.p['id']}（{c.p['data']['bytes'] / GIB:.2f} GiB を落とします）")
                r = {"id": c.e["id"], "patch": c.p["id"], "result": update(c)}
            else:
                fn = {"prepare": prepare, "apply": apply, "update": update, "later": later, "rollback": rollback}[sub]
                r = {"id": c.e["id"], "patch": c.p["id"], "result": fn(c)}
            r["ok"] = True
        except Stopped:
            r = {"id": c.e["id"], "patch": c.p["id"], "ok": True, "result": "stopped"}
        except (PatchError, OSError) as e:
            r = {"id": c.e["id"], "patch": c.p["id"], "ok": False, "error": str(e)}
            rc = 1
        out.append(r)
    if js:
        say(json.dumps({"ok": rc == 0, "patches": out}, ensure_ascii=False))
    else:
        if not out:
            say("部品の更新はありません")
        for r in out:
            say(f"{r['id']} {r['patch']}: " + (r.get("error") or r.get("result") or r.get("state", "")))
    return rc


if __name__ == "__main__":   # 試し用: python models_patch.py <catalog.json> <state_dir> <sub> [--json]
    cat = _read_json(sys.argv[1]) or {}
    sys.exit(cli(sys.argv[3:], cat, sys.argv[2]))
