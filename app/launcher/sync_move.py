"""データの置き場の移動（0.3.0 P3a．12/19 エンジン 3．本人 12/19 10:33・10:37・10:52：置き場を変え，入れた物を安全に移す．GUI と CLI）．

    sync.py models where [--json]
    sync.py models move <データの置き場> [--yes] [--no-sessions] [--json]     --yes が無ければ計画だけ
    sync.py models move --resume | --abort [--json]                             途中で止まった移動の続き・取り消し
    sync.py models move --stop                                                  動いている移動を止める（止める印を置く．止まってから続き・取り消し）

移す物（この版）：モデルと共有の部品（一覧のファイル・途中のダウンロード・部品の更新の控え）→ <データの置き場>\\models，会話のキャッシュ
（sessions_dir の中の全部）→ <データの置き場>\\sessions．エンジン（engines_dir）は P3b．アプリの本体・SYNC_HOME（設定と会話）は動かさない．
一覧に無いファイルは移さずに名前を出す．

手順（設計の紙 design-0300\\ondemand-delete-move-e3.md の 3）：
  0 印: 日誌 models-state\\move.json を state＝checking で書く（起動・削除の側はこれを見て止まる．こちらは書いた後で相手の印を読む）
    前の確かめ（1 つでもあれば日誌を消して何もしない）: エンジンが動いている・起動の途中（run\\starting.json）／ダウンロード・検査・
    部品の更新・削除の途中／ほかのプロセスがファイルを開いている／元がリンク／移す先が元の中・元が移す先の中・移す先が空でない／
    空きが足りない（別のドライブ：移す大きさ＋2 GiB＋会話のキャッシュの下限 10 GiB）
  1 日誌を state＝copying に（元・先・ファイルの一覧・今生きている中継と会話の中継の番号）．日誌が「済み」「取り消し済み」でない間は，
    design-0300\\move-lock-table-e3.md の表 2 のとおりに断る（決めるのは下の why_not の 1 か所）
  2 写す．同じドライブ: 1 つずつ名前の付け替え．別のドライブ: 1 つずつ <名前>.moving に写す → fsync → 大きさ → 先をディスクから読み直した
    sha256 が，写す時に読んだ元の sha256 と同じか（写しの正しさはこれで見る）→ 名前を付け替える．元には触らない．一覧の sha256 と違う
    ファイルは，元をもう一度読み，同じ値なら「元から一覧と違う」（部品の更新を後回しにした PC など）として結果に名前を出して進む．
    違えば読みが揺れているので失敗
  3 切り替え: settings.json の models_dir と sessions_dir を 1 回の置き換えで書く
  4 古い方を消す（別のドライブ．写して確かめたファイルだけ）．消す前にもう一度，ほかのプロセスが開いていないかを見る（開かれていれば
    消さずに cleaning のまま止まる．続きは --resume）．空のフォルダーを消す．日誌を「済み」に
  5 移す時に生きていた中継・会話の中継が生きている間は，起動と会話の完全な削除を断る（古い置き場を持ったままなので．アプリを閉じて開き直す）
途中で止まった時：3 の前なら元が全部そろっている（別のドライブ）か，日誌の鍵の下で一部ずつ（同じドライブ）．--resume で続き，--abort で
元に戻す．3 の後は --resume だけ（新しい方が全部そろっている）．
動かす・続ける・取り消すのは 1 度に 1 つ：models-state\\move.lock を OS の鍵で持つ（プロセスが居なくなれば OS が放す）．持てなければ断る．
終わりの番号：0 できた・計画だけ／2 使い方／3 止めた・古い方が開かれていて待ち（続きは --resume）／5 断った（前の確かめ）／6 失敗（続きは --resume）
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time

IS_WIN = os.name == "nt"
GIB = 2 ** 30
MARGIN_BYTES = 2 * GIB            # 写す時の余白
SESSIONS_FLOOR_BYTES = 10 * GIB   # 空きがこれを切ると，中継が会話のキャッシュを書かなくなる（sync_home.LOW_FREE_GIB）
ACTIVE = ("checking", "copying", "switching", "cleaning")     # 日誌がこの段の間は，起動・ダウンロード・削除などを断る（why_not）
CHECKING_S = 120                  # 「確かめ中」の印は書いてからこの秒数だけ効く（確かめは数秒．その間に落ちた移動の印が鍵として残らない）
CHUNK = 8 << 20


def read_json(p):
    try:
        with open(p, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def write_json(p, d):
    """1 回の置き換えで書く（途中で止まっても，前の中身か新しい中身のどちらか）"""
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
        f.flush()
        os.fsync(f.fileno())
    _replace(tmp, p)


REPLACE_TRIES, REPLACE_WAIT = 100, 0.05      # 置き換えのやり直し: 100 回・0.05 秒おき（合わせて約 5 秒）


def _replace(tmp, p):
    """p3b-l-c（12/19 15:44 の中継の試しで落ちた所）: Windows では，ほかのプロセスが p を読むために開いている間（別の起動の道具の命令・
    配布の道具・ウイルス対策の走査．Python の open は「消してよい」の共有を付けない），置き換えが PermissionError になる．読みは一瞬なので，
    短く待ってやり直す．最後まで駄目ならそのまま上げる（呼んだ側の「失敗」になる）．ほかの誤り（場所が無い・容量）は待たない"""
    for i in range(REPLACE_TRIES):
        try:
            os.replace(tmp, p)
            return
        except PermissionError:
            if i == REPLACE_TRIES - 1:
                raise
            time.sleep(REPLACE_WAIT)


def journal_path(state_dir):
    return os.path.join(state_dir, "move.json")


def active(state_dir):
    """済んでいない移動の日誌（無ければ None）．起動・ダウンロード・削除などの側が，これがある間は断る．
    日誌のファイルがあるのに読めない時は {"state": "unreadable"}（断る側に倒す）"""
    p = journal_path(state_dir)
    j = read_json(p)
    if j is None:
        return {"state": "unreadable"} if os.path.exists(p) else None
    if not isinstance(j, dict) or j.get("state") not in ACTIVE:
        return None
    if j["state"] == "checking" and time.time() - float(j.get("started_at") or 0) > CHECKING_S:
        return None                   # 確かめ中に落ちた移動の印（何も動かしていない）
    return j


# ---- 印（起動・削除・移動が「自分の印を書く → 相手の印を読む」で，同時に通らないようにする）
def write_mark(p, proc_created):
    """この道具のプロセスの印（番号と生まれた時刻）を書く"""
    write_json(p, {"pid": os.getpid(), "created": proc_created(os.getpid()), "at": time.time()})


def clear_mark(p):
    """自分の印なら消す"""
    j = read_json(p)
    if isinstance(j, dict) and j.get("pid") == os.getpid():
        try:
            os.remove(p)
        except OSError:
            pass


def mark_alive(p, proc_created):
    """ほかのプロセスの印が生きているか（番号のプロセスが居て，生まれた時刻も合う）．自分の印・死んだ持ち主の印・読めない印は False"""
    j = read_json(p)
    if not isinstance(j, dict) or not j.get("pid") or j.get("created") is None or j["pid"] == os.getpid():
        return False
    try:
        return proc_created(j["pid"]) == j["created"]
    except Exception:          # noqa: BLE001
        return False


def restart_needed(state_dir, proc_created):
    """移動が済んだ後も生きている，移動の時の中継・会話の中継の名前（古い置き場を持ったまま）．無ければ []"""
    j = read_json(journal_path(state_dir))
    if not isinstance(j, dict) or j.get("state") != "done":
        return []
    out = []
    for x in j.get("old_procs") or []:
        try:
            if x.get("created") is not None and proc_created(x["pid"]) == x["created"]:
                out.append(x.get("name"))
        except Exception:          # noqa: BLE001
            pass
    return out


def why_not(what, state_dir, run_dir, proc_created):
    """その仕事を今してはいけない訳（無ければ None）．design-0300\\move-lock-table-e3.md の表 2 を決める 1 か所．
    what: "start"（エンジンを起こす）・"write"（置き場に書く・消す・指し先を変える：ダウンロード・エンジンの入れ消し・部品の更新・
    アプリの更新・settings の置き場・キャッシュの片づけ）・"purge"（会話の完全な削除）．
    戻り値: "moving"（移動が済んでいない・日誌が読めない）・"restart"（移動の後，古い中継が生きている：start と purge だけ）・
    "removing"（削除の途中：start だけ）"""
    if active(state_dir):
        return "moving"
    if what in ("start", "purge") and restart_needed(state_dir, proc_created):
        return "restart"
    if what == "start" and mark_alive(os.path.join(state_dir, "removing.json"), proc_created):
        return "removing"
    if what == "start" and mark_alive(os.path.join(state_dir, "engines-moving.json"), proc_created):      # P3b: sync engines move の印
        return "engines"
    return None


WHY_TEXT = {"moving": "データの置き場を移しています（途中で止まっている時は sync models move --resume か --abort）",
            "restart": "データの置き場を移しました．アプリ（会話の画面）を閉じて開き直してください",
            "removing": "モデルの削除の途中です",
            "engines": "エンジンの置き場を移しています（終わってから，もう一度）"}


def sha256_file(p, stop=None):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            if stop and stop():
                raise Stopped()
            b = f.read(CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


class Stopped(Exception):
    pass


class Lock:
    """動かす・続ける・取り消すのは 1 度に 1 つ（エンジン 2 の 12/19 13:27 の低 1・低 2）．models-state\\move.lock を OS の鍵（Windows: 1 バイトの
    範囲の鍵／ほか: flock）で持つ．プロセスが居なくなれば OS が放すので，持ち主が死んだ鍵は残らない．持てなければ False（何もしない）"""

    def __init__(self, state_dir):
        self.path, self.f = os.path.join(state_dir, "move.lock"), None
        self.why = None       # 持てなかった訳: "held"（ほかが持っている）・"unsupported"（この置き場では鍵を持てない．エンジン 2 の 13:39 の小）

    def take(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        f = open(self.path, "a+b")
        try:
            if IS_WIN:
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            f.close()
            import errno
            held = {errno.EACCES, errno.EAGAIN, getattr(errno, "EWOULDBLOCK", errno.EAGAIN), getattr(errno, "EDEADLK", errno.EAGAIN), getattr(errno, "EDEADLOCK", errno.EAGAIN)}
            self.why = "held" if e.errno in held else "unsupported"
            return False
        self.f = f
        return True

    def release(self):
        if self.f:
            try:
                if IS_WIN:
                    import msvcrt
                    self.f.seek(0)
                    msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self.f.close()
            self.f = None


def _lock_word(lock):
    return "lock_unsupported" if lock.why == "unsupported" else "locked"


def links_on_the_way(p, root):
    """root から p までの道のりのどこかがリンク（symlink・junction）なら，その道のり（無ければ None）．sync_store.links_on_the_way と同じ"""
    p, root = os.path.abspath(p), os.path.abspath(root)
    if _is_link(root):
        return root
    cur = p
    while len(cur) > len(root):
        if _is_link(cur):
            return cur
        up = os.path.dirname(cur)
        if up == cur:
            break
        cur = up
    return None


FOUR_GIB = 4 * GIB


def small_files_only(p):
    """p（か，その一番近い今ある親）のあるファイルの仕組みが，4 GiB 以上のファイルを持てない形式（FAT・FAT32）か．分からない時は False"""
    q = _existing(p)
    try:
        if IS_WIN:
            import ctypes
            root = os.path.splitdrive(os.path.abspath(q))[0] + "\\"
            name = ctypes.create_unicode_buffer(64)
            if not ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(root), None, 0, None, None, None, name, 64):
                return False
            return name.value.upper() in ("FAT", "FAT32")
        best, fs = "", ""
        q = os.path.realpath(q)
        with open("/proc/mounts", encoding="utf-8", errors="replace") as f:
            for line in f:
                a = line.split()
                if len(a) >= 3:
                    m = a[1].replace("\\040", " ")
                    if (q == m or q.startswith(m.rstrip("/") + "/")) and len(m) > len(best):
                        best, fs = m, a[2]
        return fs.lower() in ("vfat", "msdos", "fat")
    except Exception:          # noqa: BLE001
        return False


def _norm(p):
    return os.path.normcase(os.path.abspath(p))


def _within(p, root):
    """p が root と同じか，その内側か（道のりの形で比べる．まだ無い道のりにも使える）"""
    a, b = _norm(p), _norm(root)
    try:
        return a == b or os.path.commonpath([a, b]) == b
    except ValueError:
        return False


def _existing(p):
    """p か，その一番近い今ある親"""
    p = os.path.abspath(p)
    while not os.path.exists(p):
        up = os.path.dirname(p)
        if up == p:
            break
        p = up
    return p


def same_volume(a, b):
    try:
        return os.stat(_existing(a)).st_dev == os.stat(_existing(b)).st_dev
    except OSError:
        return False


def _free(p):
    try:
        return shutil.disk_usage(_existing(p)).free
    except OSError:
        return None


def _is_link(p):
    try:
        return os.path.islink(p) or bool(getattr(os.path, "isjunction", lambda _p: False)(p))
    except OSError:
        return False


def _walk(root):
    """root の下のファイルの相対の道のり（リンクはたどらない・リンクのファイルは数えない）"""
    out = []
    for base, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not _is_link(os.path.join(base, d))]
        for n in names:
            p = os.path.join(base, n)
            if not _is_link(p):
                out.append(os.path.relpath(p, root))
    return sorted(out)


def _rmdirs(root, rels):
    """rels（相対の道のりのファイル）の親のフォルダーを，深い方から，空なら消す．root 自身も空なら消す"""
    dirs = set()
    for r in rels:
        d = os.path.dirname(r)
        while d:
            dirs.add(d)
            d = os.path.dirname(d)
    for d in sorted(dirs, key=len, reverse=True):
        try:
            os.rmdir(os.path.join(root, d))
        except OSError:
            pass
    try:
        os.rmdir(root)
    except OSError:
        pass


class Mover:
    """cat: 絶対の道のりに直した一覧．models_dir・sessions_dir: 今の置き場．state_dir: models-state．settings_path: settings.json．
    running: 今動いているモデルの id（None＝動いていない．"?"＝動いているがどれか分からない・起動の途中）．busy: 進んでいるダウンロード・検査・
    部品の更新の id の一覧を返す関数．opened: 開かれているファイルを返す関数（sync_store.open_elsewhere）．keep_out: 移す先にできないフォルダー
    （アプリの入れた先）"""

    def __init__(self, cat, models_dir, sessions_dir, state_dir, settings_path, running=None, busy=None, opened=None, keep_out=(), store=None, hasher=sha256_file,
                 procs=None, small_fs=small_files_only, engines=None):
        self.small_fs = small_fs
        self.engines = engines      # P3b: エンジンの置き場（sync_engines.Place: info()・move(フォルダー)）．None＝エンジンは動かさない（入れた先でない）
        self.cat = cat
        self.models_dir = os.path.abspath(models_dir)
        self.sessions_dir = os.path.abspath(sessions_dir) if sessions_dir else None
        self.state, self.settings_path = state_dir, settings_path
        # running: 値か，呼ぶたびに今の様子を返す関数（印を書いた後で読むため）
        self._running = running if callable(running) else (lambda: running)
        self._busy, self.opened, self.keep_out, self.hasher = busy or (lambda: []), opened or (lambda paths: []), list(keep_out), hasher
        self.store = store        # sync_store.Store（一覧の行のファイルと付き物の数え方を同じにする）
        self.procs = procs or (lambda: [])       # 今生きている中継・会話の中継の [{name, pid, created}]

    # ---------------------------------------------------------------- 移す物
    def model_files(self):
        """(移すファイル [{rel, bytes, sha256}], 一覧に無いファイルの相対の道のり)．モデルの置き場の中だけ"""
        want = {}
        rows = list(self.cat.get("models") or []) + list(self.cat.get("shared") or [])
        for r in rows:
            d = r.get("local_dir") or ""
            for f in r.get("files") or []:
                if not f.get("path"):
                    continue
                p = os.path.normpath(os.path.join(d, f["path"]))
                if _within(p, self.models_dir) and _norm(p) != _norm(self.models_dir) and os.path.isfile(p) and not _is_link(p):
                    want[os.path.relpath(p, self.models_dir)] = f.get("sha256")
                # 0.3.0 P0-6: also move any in-progress split-part artifacts (.partNN, .parts.json, .tmp) with 0 orphans
                if f.get("parts") or f.get("parts_manifest"):
                    for pt in (f.get("parts") or []):
                        pp_rel = pt.get("path") if isinstance(pt, dict) else (pt if isinstance(pt, str) else None)
                        if pp_rel:
                            pp = os.path.normpath(os.path.join(d, pp_rel))
                            if _within(pp, self.models_dir) and os.path.isfile(pp) and not _is_link(pp):
                                want.setdefault(os.path.relpath(pp, self.models_dir), pt.get("sha256") if isinstance(pt, dict) else None)
                    if f.get("parts_manifest"):
                        pm = os.path.normpath(os.path.join(d, f["parts_manifest"]))
                        if _within(pm, self.models_dir) and os.path.isfile(pm) and not _is_link(pm):
                            want.setdefault(os.path.relpath(pm, self.models_dir), f.get("parts_manifest_sha256"))
                    parent = os.path.dirname(p)
                    base = os.path.basename(p)
                    if os.path.isdir(parent) and not _is_link(parent):
                        try:
                            for n in os.listdir(parent):
                                if n.startswith(base + ".part") or n in (base + ".parts.json", base + ".tmp", base + ".joining"):
                                    sp = os.path.normpath(os.path.join(parent, n))
                                    if _within(sp, self.models_dir) and os.path.isfile(sp) and not _is_link(sp):
                                        want.setdefault(os.path.relpath(sp, self.models_dir), None)
                        except OSError:
                            pass
            if self.store:                    # 途中のダウンロード（モデルのフォルダーの .cache）・部品の更新の控え（.sync-patch\<id>-*）
                for p in self.store.extras(r):
                    if _within(p, self.models_dir) and os.path.isfile(p) and not _is_link(p):
                        want.setdefault(os.path.relpath(p, self.models_dir), None)
        top = os.path.join(self.models_dir, ".cache")       # 置き場の直下の途中のダウンロード（Sync の共有の部品）
        if os.path.isdir(top) and not _is_link(top):
            for rel in _walk(top):
                want.setdefault(os.path.join(".cache", rel), None)
        every = _walk(self.models_dir) if os.path.isdir(self.models_dir) else []
        known = {os.path.normcase(k) for k in want}
        unknown = [r for r in every if os.path.normcase(r) not in known]
        items = []
        for rel in sorted(want):
            try:
                items.append({"rel": rel, "bytes": os.path.getsize(os.path.join(self.models_dir, rel)), "sha256": want[rel]})
            except OSError:
                pass
        return items, unknown

    def session_files(self):
        d = self.sessions_dir
        if not d or not os.path.isdir(d) or _is_link(d):
            return []
        out = []
        for rel in _walk(d):
            try:
                out.append({"rel": rel, "bytes": os.path.getsize(os.path.join(d, rel)), "sha256": None})
            except OSError:
                pass
        return out

    # ---------------------------------------------------------------- 計画
    def plan(self, dest, sessions=True, _own=False, engines=True):
        """{ok, blockers: [...], from: {models, sessions}, to: {models, sessions}, same_volume, groups: [{what, src, dst, files, bytes, items}],
        bytes, files, unknown: [...], hardlinked_files, hardlinked_bytes, free_bytes, need_bytes}"""
        dest = os.path.abspath(dest)
        to = {"models": os.path.join(dest, "models"), "sessions": os.path.join(dest, "sessions")}
        items, unknown = self.model_files()
        groups = [{"what": "models", "src": self.models_dir, "dst": to["models"], "items": items}]
        if sessions and self.sessions_dir and not _within(self.sessions_dir, self.models_dir):
            groups.append({"what": "sessions", "src": self.sessions_dir, "dst": to["sessions"], "items": self.session_files()})
        why = []
        if not _own and active(self.state):
            why.append("moving")              # 済んでいない移動がある: 続きか取り消しだけ
        running = self._running()
        if running is not None:
            why.append("running")
        if self._busy():
            why.append("busy")
        for g in groups:
            # 元の置き場からファイルまでの道のりのどこかがリンクなら断る（1 段だけでなく全部．エンジン 2 の小 1）
            if _is_link(g["src"]) or any(links_on_the_way(os.path.join(g["src"], i["rel"]), g["src"]) for i in g["items"]):
                why.append("link")
            if _norm(g["src"]) == _norm(g["dst"]):
                why.append("same")
                continue
            if _within(g["dst"], g["src"]) or _within(g["src"], g["dst"]):
                why.append("inside")          # 移す先が元の中・元が移す先の中
            if any(_within(g["dst"], k) for k in self.keep_out):
                why.append("inside")          # アプリの入れた先の中
            if os.path.isdir(g["dst"]) and os.listdir(g["dst"]):
                why.append("dest_not_empty")
            elif os.path.exists(g["dst"]) and not os.path.isdir(g["dst"]):
                why.append("dest_not_empty")
        allp = [os.path.join(g["src"], i["rel"]) for g in groups for i in g["items"]]
        opened = self.opened(allp) if allp and running is None else []       # 動いているエンジンのファイルには，こちらから手を出さない
        if opened:
            why.append("open")
        total = sum(i["bytes"] for g in groups for i in g["items"])
        same = all(same_volume(g["src"], g["dst"]) for g in groups)
        need = 0
        for g in groups:
            if not same_volume(g["src"], g["dst"]):
                need += sum(i["bytes"] for i in g["items"])
        # P3b: エンジン（配布の道具が移す．sync_engines.Place）．別のドライブなら大きさを要る空きに足す．移せない訳は実際の段が返す
        eng = None
        if engines and self.engines:
            try:
                info = self.engines.info() or {}
            except Exception:          # noqa: BLE001
                info = {}
            eto = os.path.join(dest, "engines")
            if info.get("dir") and _norm(info["dir"]) != _norm(eto):
                eng = {"from": info["dir"], "to": eto, "bytes": int(info.get("bytes") or 0), "count": int(info.get("count") or 0), "same_volume": same_volume(info["dir"], eto)}
                if not eng["same_volume"]:
                    need += eng["bytes"]
        free = _free(dest)
        if need and (free is None or free < need + MARGIN_BYTES + SESSIONS_FLOOR_BYTES):
            why.append("space")
        # 4 GiB 以上のファイルを持てない形式（FAT32 など）の先（エンジン 2 の小 2．設計の紙の「前の確かめ」）
        if any(i["bytes"] >= FOUR_GIB for g in groups for i in g["items"]) and self.small_fs(dest):
            why.append("filesystem")
        hl_n = hl_b = 0
        for g in groups:
            for i in g["items"]:
                try:
                    if os.stat(os.path.join(g["src"], i["rel"])).st_nlink > 1:
                        hl_n, hl_b = hl_n + 1, hl_b + i["bytes"]
                except OSError:
                    pass
        for g in groups:
            g["files"], g["bytes"] = len(g["items"]), sum(i["bytes"] for i in g["items"])
        return {"ok": not why, "blockers": list(dict.fromkeys(why)), "from": {"models": self.models_dir, "sessions": self.sessions_dir}, "to": to,
                "dest": dest, "same_volume": same, "groups": groups, "bytes": total, "files": sum(g["files"] for g in groups), "engines": eng,
                "unknown": unknown[:200], "unknown_count": len(unknown), "open_files": opened[:5], "hardlinked_files": hl_n, "hardlinked_bytes": hl_b,
                "free_bytes": free, "need_bytes": (need + MARGIN_BYTES + SESSIONS_FLOOR_BYTES) if need else 0}

    # ---------------------------------------------------------------- 日誌
    def _journal(self):
        return read_json(journal_path(self.state))

    def _save(self, j):
        j["updated_at"] = time.time()
        write_json(journal_path(self.state), j)

    # ---------------------------------------------------------------- 動かす
    def run(self, dest, sessions=True, progress=None, stop=None, engines=True):
        """dest に移す．鍵（move.lock）を取り，印（state＝checking）を書いてから前の確かめをし，断る訳があれば印を消して何もしない．
        {ok, state, moved_files, moved_bytes, error?}．断った時は {ok: False, state: "refused", blockers, plan}"""
        lock = Lock(self.state)
        if not lock.take():
            return {"ok": False, "state": "refused", "blockers": [_lock_word(lock)]}
        try:
            if active(self.state):
                return {"ok": False, "state": "refused", "blockers": ["moving"]}
            mark = {"version": 1, "state": "checking", "pid": os.getpid(), "started_at": time.time()}
            self._save(mark)
            beat = self._keep_fresh(mark)          # 確かめが長い時（ファイルが多い置き場）も，印が 120 秒で切れないように
            try:
                plan = self.plan(dest, sessions, _own=True, engines=engines)
            except Exception:
                beat()
                self._drop_journal()
                raise
            beat()
            if not plan["ok"]:
                self._drop_journal()
                return {"ok": False, "state": "refused", "blockers": plan["blockers"], "plan": plan}
            j = {"version": 1, "state": "copying", "pid": os.getpid(), "started_at": time.time(), "from": plan["from"], "to": plan["to"], "dest": plan["dest"],
                 "made_dest": not os.path.exists(plan["dest"]),      # 取り消しの時，この移動が作ったデータの置き場（空なら）も消す
                 "settings_before": self._settings_now(), "old_procs": list(self.procs()),
                 "engines": {"to": plan["engines"]["to"], "state": "pending"} if plan.get("engines") else None,      # P3b: 切り替えの後に移す
                 "groups": [{"what": g["what"], "src": g["src"], "dst": g["dst"], "same_volume": same_volume(g["src"], g["dst"]),
                             "items": [{"rel": i["rel"], "bytes": i["bytes"], "sha256": i.get("sha256")} for i in g["items"]], "done": []} for g in plan["groups"]]}
            self._save(j)
            return self._go(j, progress, stop)
        finally:
            lock.release()

    def _keep_fresh(self, mark, every=30.0):
        """確かめ中の印の時刻を every 秒ごとに新しくする．返した関数を呼ぶと止まる（エンジン 2 の小 3）"""
        import threading
        done = threading.Event()

        def loop():
            while not done.wait(every):
                try:
                    j = self._journal()
                    if isinstance(j, dict) and j.get("state") == "checking" and j.get("pid") == os.getpid():
                        self._save(dict(j, started_at=time.time()))
                except Exception:          # noqa: BLE001
                    pass
        t = threading.Thread(target=loop, daemon=True)
        t.start()

        def stop():
            done.set()
            t.join(timeout=5)
        return stop

    def _drop_journal(self):
        try:
            os.remove(journal_path(self.state))
        except OSError:
            pass

    def resume(self, progress=None, stop=None):
        lock = Lock(self.state)
        if not lock.take():       # 動いている移動に続きを重ねない（エンジン 2 の低 1）
            return {"ok": False, "state": "refused", "blockers": [_lock_word(lock)]}
        try:
            j = self._journal()
            if not isinstance(j, dict) or j.get("state") not in ("copying", "switching", "cleaning"):
                return {"ok": False, "state": "nothing", "error": "no move to resume"}
            j["pid"] = os.getpid()
            return self._go(j, progress, stop)
        finally:
            lock.release()

    def _go(self, j, progress, stop):
        moved_n = sum(len(g["done"]) for g in j["groups"])
        moved_b = sum(i["bytes"] for g in j["groups"] for i in g["items"] if i["rel"] in set(g["done"]))
        total_b = sum(i["bytes"] for g in j["groups"] for i in g["items"])
        try:
            if j["state"] == "copying":
                for g in j["groups"]:
                    done = set(g["done"])
                    for i in g["items"]:
                        if i["rel"] in done:
                            continue
                        if stop and stop():
                            raise Stopped()
                        self._one(g, i, stop)
                        g["done"].append(i["rel"])
                        moved_n, moved_b = moved_n + 1, moved_b + i["bytes"]
                        self._save(j)
                        if progress:
                            progress({"state": "copying", "done_files": moved_n, "done_bytes": moved_b, "total_bytes": total_b, "what": g["what"]})
                j["state"] = "switching"
                self._save(j)
            if j["state"] == "switching":
                self._switch(j)
                j["state"] = "cleaning"
                self._save(j)
            if j["state"] == "cleaning":
                # 古い方に手を付ける前に，設定の指し先が新しい方になっているかを読み直す．settings.json はほかの命令（ほかの設定の変更・
                # 起動の時の番号の付け替え）も「読んで書き戻す」ので，切り替えと重なると，切り替えが上書きで消えうる．消えていたら書き直す
                want = self._switch_values(j)
                if any(_norm(str(self._settings_now().get(k))) != _norm(v) for k, v in want.items()):
                    self._write_settings(want)
                    if any(_norm(str(self._settings_now().get(k))) != _norm(v) for k, v in want.items()):
                        raise OSError("settings.json does not keep the new place")
                # P3b（design-0300\\move-engines-lock-order-e3.md の 7-1）: エンジンの段．切り替えの後・古い方を消す前．移すのは配布の道具（自分の鍵の
                # 中で）．失敗しても止めない: 結果に「エンジンは元の置き場のまま」と訳を残して先へ進む（起動は塞がない）．途中で落ちた回の続きは，
                # もう一度呼ぶ（もう移っていれば何もしない）
                e = j.get("engines")
                if isinstance(e, dict) and e.get("state") in ("pending", "moving") and self.engines:
                    e["state"] = "moving"
                    self._save(j)
                    if progress:
                        progress({"state": "engines", "done_files": moved_n, "done_bytes": moved_b, "total_bytes": total_b, "what": "engines"})
                    try:
                        r = self.engines.move(e["to"]) or {}
                    except Exception as x:          # noqa: BLE001
                        r = {"ok": False, "kind": "failed", "error": f"{type(x).__name__}: {str(x)[:200]}"}
                    e["state"] = "moved" if r.get("ok") else "left"
                    if not r.get("ok"):
                        e["why"], e["error"] = r.get("kind") or "failed", str(r.get("error") or "")[-300:]
                    self._save(j)
                # 古い方を消す前にもう一度（表の 7）: 鍵はこの SYNC_HOME の中だけなので，同じ置き場を使う別の家が，写している間に
                # エンジンを起こしているかもしれない．開かれていれば何も消さずに cleaning のまま止まる（続きは --resume）
                old = [os.path.join(g["src"], rel) for g in j["groups"] if not g["same_volume"] for rel in g["done"] if os.path.exists(os.path.join(g["src"], rel))]
                opened = self.opened(old) if old else []
                if opened:
                    self._save(j)
                    return {"ok": False, "state": "waiting_open", "moved_files": moved_n, "moved_bytes": moved_b, "open_files": opened[:5], "to": j["to"], "engines": j.get("engines")}
                left = []
                for g in j["groups"]:
                    if not g["same_volume"]:
                        for rel in g["done"]:
                            p = os.path.join(g["src"], rel)
                            try:
                                os.remove(p)
                            except FileNotFoundError:
                                pass
                            except OSError as e:
                                left.append({"path": p, "error": str(e)[:120]})
                    _rmdirs(g["src"], g["done"])
                j["state"], j["left"], j["done_at"] = "done", left[:50], time.time()
                self._save(j)
        except Stopped:
            try:
                self._save(j)
            except OSError:          # p3b-l-d: 止めた時も同じ（日誌が書けなくても落ちずに「止めた」で返す．日誌は前に書けた所のまま．続きは --resume）
                pass
            return {"ok": False, "state": "stopped", "moved_files": moved_n, "moved_bytes": moved_b}
        except Exception as e:          # noqa: BLE001
            j["error"] = f"{type(e).__name__}: {str(e)[:300]}"
            try:
                self._save(j)
            except OSError:          # p3b-l-c: 日誌そのものが書けない時（置き換えのやり直しが尽きた）も，落ちずに「失敗」で返す．日誌は前に書けた所のまま（続きは --resume）
                pass
            return {"ok": False, "state": "failed", "at": j["state"], "moved_files": moved_n, "moved_bytes": moved_b, "error": j["error"]}
        return {"ok": True, "state": "done", "moved_files": moved_n, "moved_bytes": moved_b, "to": j["to"], "left": j.get("left") or [], "engines": j.get("engines"),
                "differs_from_list": [rel for g in j["groups"] for rel in g.get("differs") or []]}      # 元から一覧の sha256 と違ったファイル（写しは元と同じ）

    def _one(self, g, i, stop):
        src, dst = os.path.join(g["src"], i["rel"]), os.path.join(g["dst"], i["rel"])
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if g["same_volume"]:
            if not os.path.exists(src) and os.path.isfile(dst):       # 付け替えた直後に止まった（日誌に書く前）
                return
            os.replace(src, dst)
            return
        if os.path.isfile(dst) and not os.path.exists(dst + ".moving") and os.path.getsize(dst) == i["bytes"] and not os.path.exists(src):
            return                                                    # （切り替えの後の続きでは来ない．念のため）
        tmp = dst + ".moving"
        h = hashlib.sha256()
        try:
            with open(src, "rb") as fi, open(tmp, "wb") as fo:
                while True:
                    if stop and stop():
                        raise Stopped()
                    b = fi.read(CHUNK)
                    if not b:
                        break
                    h.update(b)
                    fo.write(b)
                fo.flush()
                os.fsync(fo.fileno())
            if os.path.getsize(tmp) != i["bytes"] or os.path.getsize(src) != i["bytes"]:
                raise OSError(f"size changed while copying: {i['rel']}")
            # 写しの正しさ: 先をディスクから読み直した値が，写す時に読んだ元の値と同じか（エンジン 2 の低 3）
            read = h.hexdigest()
            got = self.hasher(tmp, stop)
            if got != read:
                raise OSError(f"sha256 mismatch after copying: {i['rel']}")
            # 一覧の値と違う時: 元をもう一度読む．同じ値なら「元から一覧と違う」（部品の更新を後回しにした PC など）として名前を控えて
            # 進む．違えば読みが揺れている（ディスク・メモリ）ので失敗にする
            if i.get("sha256") and read != i["sha256"]:
                again = self.hasher(src, stop)
                if again != read:
                    raise OSError(f"the source does not read the same twice: {i['rel']}")
                g.setdefault("differs", []).append(i["rel"])
            try:
                shutil.copystat(src, tmp)
            except OSError:
                pass
            os.replace(tmp, dst)
        finally:                                             # 仕上がらなかった写し（止めた・合わなかった・誤り）は残さない
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    # ---------------------------------------------------------------- 設定
    def _settings_now(self):
        d = read_json(self.settings_path)
        d = d if isinstance(d, dict) else {}
        return {"models_dir": d.get("models_dir", "auto"), "sessions_dir": d.get("sessions_dir", "auto")}

    def _write_settings(self, values):
        d = read_json(self.settings_path)
        d = d if isinstance(d, dict) else {}
        d.update(values)
        write_json(self.settings_path, d)

    def _switch(self, j):
        """置き場の指し先を新しい方に（1 回の置き換え）．会話のキャッシュを移さなかった時は，今の指し先を明示して残す（models_dir を替えると
        「自動」の先が変わるため）"""
        self._write_settings(self._switch_values(j))

    def _switch_values(self, j):
        v = {"models_dir": j["to"]["models"]}
        if any(g["what"] == "sessions" for g in j["groups"]):
            v["sessions_dir"] = j["to"]["sessions"]
        elif j["from"].get("sessions"):
            v["sessions_dir"] = j["from"]["sessions"]
        return v

    # ---------------------------------------------------------------- 取り消し
    def abort(self):
        """切り替えの前（copying）の移動を元に戻す．{ok, state, restored_files}．切り替えの後は戻さない（--resume で終わらせる）"""
        lock = Lock(self.state)
        if not lock.take():       # 写している横で先の写しを消さない（エンジン 2 の低 1）．止めるのは止める印で，止まってから
            return {"ok": False, "state": "refused", "blockers": [_lock_word(lock)], "error": "a move is running: stop it first" if lock.why != "unsupported" else "this folder cannot hold a lock"}
        try:
            return self._abort()
        finally:
            lock.release()

    def _abort(self):
        j = self._journal()
        if not isinstance(j, dict) or j.get("state") not in ("copying", "switching", "cleaning"):
            return {"ok": False, "state": "nothing", "error": "no move to abort"}
        if j["state"] != "copying":
            return {"ok": False, "state": j["state"], "error": "the settings already point to the new place: resume instead"}
        n = 0
        failed = []
        for g in j["groups"]:
            for rel in list(g["done"]):
                src, dst = os.path.join(g["src"], rel), os.path.join(g["dst"], rel)
                try:
                    if g["same_volume"]:
                        if os.path.isfile(dst) and not os.path.exists(src):
                            os.makedirs(os.path.dirname(src), exist_ok=True)
                            os.replace(dst, src)
                    elif os.path.isfile(dst) and os.path.isfile(src):      # 元がそろっている時だけ，先の写しを消す
                        os.remove(dst)
                    g["done"].remove(rel)
                    n += 1
                except OSError as e:
                    failed.append({"path": dst, "error": str(e)[:120]})
            for i in g["items"]:                                           # 写しかけ
                try:
                    os.remove(os.path.join(g["dst"], i["rel"]) + ".moving")
                except OSError:
                    pass
            _rmdirs(g["dst"], [i["rel"] for i in g["items"]])
        if j.get("made_dest") and not failed:
            try:
                os.rmdir(j["dest"])
            except OSError:
                pass
        if failed:
            j["error"] = "abort: " + failed[0]["error"]
            self._save(j)
            return {"ok": False, "state": "copying", "restored_files": n, "failed": failed[:20]}
        j["state"], j["done_at"] = "aborted", time.time()
        self._save(j)
        return {"ok": True, "state": "aborted", "restored_files": n}


def note_settings_by_hand(state_dir):
    """利用者が置き場の設定を手で変えた（sync settings set models_dir・sessions_dir）: 済んだ移動の日誌に印を付け，heal_settings が以後その設定を
    移した先に直さないようにする（エンジン 2 の 13:39 の小: 古い置き場に戻したい利用者の設定を，次の命令が戻さない）"""
    p = journal_path(state_dir)
    j = read_json(p)
    if isinstance(j, dict) and j.get("state") == "done" and not j.get("settings_by_hand"):
        j["settings_by_hand"] = True
        write_json(p, j)


def heal_settings(state_dir, settings_path):
    """移動が済んだ後で，設定が古い置き場を指したままになっていたら直す（エンジン 2 の低 4：切り替えと，settings.json を「読んで書き戻す」
    ほかの命令が重なった時の残り）．直すのは，(1) 日誌が done，(2) 今の値が移動の前の値（settings_before）と同じ＝利用者がその後で別の
    置き場に変えていない，(3) 新しい置き場がある，(4) 古い置き場に，移したファイルが 1 つも無い，の全部の時だけ．直した鍵と値を返す"""
    j = read_json(journal_path(state_dir))
    if not isinstance(j, dict) or j.get("state") != "done" or j.get("settings_by_hand"):
        return {}
    now = read_json(settings_path)
    now = now if isinstance(now, dict) else {}
    before = j.get("settings_before") or {}
    fix = {}
    for g in j.get("groups") or []:
        key = "models_dir" if g.get("what") == "models" else "sessions_dir"
        cur = now.get(key, "auto")
        if _norm(str(cur)) == _norm(str(g.get("dst"))) or cur != before.get(key, "auto"):
            continue
        if not os.path.isdir(g.get("dst") or "") or any(os.path.exists(os.path.join(g["src"], rel)) for rel in g.get("done") or []):
            continue
        fix[key] = g["dst"]
    if fix:
        now.update(fix)
        write_json(settings_path, now)
    return fix


# ============================================================================ この SYNC_HOME で
def from_home():
    import sync_home as H
    import sync_store as S
    eff = H.effective()
    state_dir = os.path.dirname(H.path("models-state", "x"))
    cat = H.catalog()
    store = S.Store(cat, eff["models_dir"], state_dir, parts_of=H.parts_of, opened=lambda paths: [])

    def busy():
        out = []
        try:
            names = os.listdir(state_dir)
        except OSError:
            names = []
        for n in names:
            if n.startswith("dl-") and n.endswith(".json") and store._coming(n[3:-5]):
                out.append(n[3:-5])
            if n.startswith("patch-") and n.endswith(".json") and not n.endswith("-progress.json") and (read_json(os.path.join(state_dir, n)) or {}).get("state") in S.PATCH_ACTIVE:
                out.append(n[6:-5])
        q = read_json(os.path.join(state_dir, "queue.json"))
        if isinstance(q, dict):
            out += [x for x in (q.get("items") or []) if isinstance(x, str)]
        if mark_alive(os.path.join(state_dir, "removing.json"), H._proc_created):      # 削除の途中（sync models rm の印）
            out.append("(removing)")
        # P3b（表 3-4）: エンジンを入れている最中（その鍵）・エンジンだけを移している最中（その印）
        if eroot and E.lock_alive(eroot):
            out.append("(engines)")
        if mark_alive(os.path.join(state_dir, "engines-moving.json"), H._proc_created):
            out.append("(engines)")
        return sorted(set(out))
    keep_out = []
    E = eroot = engines = None
    try:
        import sync_engines as E
        eroot = E.install_root()
        if eroot:
            keep_out.append(eroot)
            engines = E.Place(eroot, H.home())
    except Exception:          # noqa: BLE001
        pass

    def procs():
        out = []
        for name in ("proxy", "relay"):
            r = H.procs().get(name) or {}
            if r.get("pid") and H.alive(name):
                out.append({"name": name, "pid": r["pid"], "created": r.get("created")})
        return out
    return Mover(cat, eff["models_dir"], eff["sessions_dir"], state_dir, os.path.join(H.home(), "settings.json"), running=S.running_model, busy=busy,
                 opened=S.open_elsewhere, keep_out=keep_out, store=store, procs=procs, engines=engines)


WORDS = {"moving": "前の移動が終わっていません（sync models move --resume か --abort）", "running": "エンジンが動いているか，起動の途中です（止めてから）",
         "busy": "ダウンロード・検査・部品の更新・削除の途中か，待ち行列に物があります", "open": "ほかのプロセスがファイルを開いています",
         "link": "今の置き場がリンクです（たどりません）", "same": "今の置き場と同じです", "inside": "移す先が今の置き場やアプリのフォルダーの中です（その逆も）",
         "dest_not_empty": "移す先の models か sessions が空ではありません", "space": "移す先の空きが足りません",
         "filesystem": "移す先のドライブの形式（FAT32 など）は 4 GiB 以上のファイルを持てません",
         "locked": "別の移動・続き・取り消しが動いています（止めるのは sync models move --stop）",
         "lock_unsupported": "この置き場（SYNC_HOME のファイルシステム）では鍵を持てないので，移せません"}
# エンジンの段が「元の置き場のまま」で終わった訳（sync_engines.move_to の kind）
EWORDS = {"busy": "ほかの入れ替え（更新・エンジンの入れ）の途中でした", "running": "エンジンが動いていました", "refused": "配布の道具が断りました（移す先の形・空き・同じ名前のフォルダー）",
          "failed": "移せませんでした", "not_installed": "入れた先の記録がありません"}


def _gib(n):
    return f"{(n or 0) / GIB:,.2f} GiB"


def main(argv, mover=None):
    js = "--json" in argv
    args = [a for a in argv if not a.startswith("--")]
    sub = args[0] if args else ""
    M = mover or from_home()

    def out(d, text):
        print(json.dumps(d, ensure_ascii=False) if js else text)

    if sub == "where":
        j = M._journal() or {}
        act = active(M.state)
        einfo = None
        if M.engines:
            try:
                einfo = M.engines.info()
            except Exception:          # noqa: BLE001
                einfo = None
        d = {"ok": True, "models_dir": M.models_dir, "sessions_dir": M.sessions_dir, "models_free_bytes": _free(M.models_dir), "engines": einfo,
             "move": {"state": act.get("state"), "to": j.get("to")} if act else None}
        out(d, f"モデルの置き場: {M.models_dir}（空き {_gib(d['models_free_bytes'])}）\n会話のキャッシュ: {M.sessions_dir}"
            + (f"\nエンジン: {einfo['dir']}（{einfo['count']} 個 {_gib(einfo['bytes'])}）" if einfo else "")
            + (f"\n移動の途中です（{j.get('state')} → {j.get('to', {}).get('models')}）．sync models move --resume か --abort" if d["move"] else ""))
        return 0
    if sub != "move":
        print("使い方: sync models where [--json]  ／  sync models move <データの置き場> [--yes] [--no-sessions] [--no-engines] [--json]  ／  sync models move --resume | --abort")
        return 2
    last = [0.0]

    def progress(p):
        if not js and time.time() - last[0] > 2:
            last[0] = time.time()
            print(f"  {p['done_files']} ファイル {_gib(p['done_bytes'])} / {_gib(p['total_bytes'])}", flush=True)

    def finish(r):
        if js:
            print(json.dumps(r, ensure_ascii=False))
        elif r["ok"]:
            print(f"移しました（{r['moved_files']} ファイル {_gib(r['moved_bytes'])}）．新しい置き場: {r['to']['models']}")
            for rel in r.get("differs_from_list") or []:
                print(f"  元から一覧の sha256 と違うファイル（写しは元と同じです）: {rel}")
            e = r.get("engines") or {}
            if e.get("state") == "moved":
                print(f"エンジンも移しました: {e.get('to')}")
            elif e.get("state") == "left":      # 移動は済み．エンジンは元の置き場で動く
                print(f"エンジンは元の置き場のままです（{EWORDS.get(e.get('why'), e.get('why'))}）．もう一度: sync engines move <データの置き場>", file=sys.stderr)
            print("アプリ（会話の画面）が開いている時は，閉じて開き直してください．")
            for x in r.get("left") or []:
                print(f"  古い置き場に残った物: {x['path']}（{x['error']}）", file=sys.stderr)
        elif r["state"] == "stopped":
            print("止めました．続きは sync models move --resume，元に戻すのは sync models move --abort です．")
        elif r["state"] == "waiting_open":
            print("新しい置き場に移し終え，設定も切り替えました．ほかのプログラムが古い置き場のファイルを開いているので，古い方はまだ消していません．"
                  "閉じてから sync models move --resume を流してください．", file=sys.stderr)
        elif r["state"] == "refused":
            for b in r.get("blockers") or []:
                print(f"移せません: {WORDS.get(b, b)}", file=sys.stderr)
        else:
            print(f"移せませんでした（{r.get('error') or r['state']}）．続きは sync models move --resume，元に戻すのは sync models move --abort です．", file=sys.stderr)
        return 0 if r["ok"] else (3 if r["state"] in ("stopped", "waiting_open") else 5 if r["state"] in ("refused", "nothing") else 6)

    stop_file = os.path.join(M.state, "move.stop")
    if "--stop" in argv:          # 動いている移動（別のプロセス）に止めてもらう．止まった後で --resume か --abort
        write_json(stop_file, {"at": time.time()})
        out({"ok": True, "state": "stop_asked"}, "止める印を置きました．止まったら，続きは sync models move --resume，元に戻すのは sync models move --abort です．")
        return 0

    def stop():
        return os.path.exists(stop_file)

    def clear_stop():
        try:
            os.remove(stop_file)
        except OSError:
            pass
    if "--abort" in argv:
        r = M.abort()
        if js:
            print(json.dumps(r, ensure_ascii=False))
        else:
            print(f"元に戻しました（{r['restored_files']} ファイル）．" if r["ok"] else f"戻せませんでした（{WORDS.get((r.get('blockers') or [''])[0]) or r.get('error') or r['state']}）．",
                  file=sys.stdout if r["ok"] else sys.stderr)
        return 0 if r["ok"] else (5 if r["state"] in ("nothing", "switching", "cleaning", "refused") else 6)
    if "--resume" in argv:
        clear_stop()
        return finish(M.resume(progress=progress, stop=stop))
    if len(args) < 2:
        print("使い方: sync models move <データの置き場> [--yes] [--no-sessions] [--no-engines] [--json]")
        return 2
    slim = lambda p: dict(p, groups=[{k: v for k, v in g.items() if k != "items"} for g in p["groups"]])      # noqa: E731
    if "--yes" in argv:           # 動かす: 計画は印（確かめ中）を書いた後に，run の中で作る（先に作った計画では動かさない）
        clear_stop()
        r = M.run(args[1], sessions="--no-sessions" not in argv, progress=progress, stop=stop, engines="--no-engines" not in argv)
        if r["state"] == "refused" and js:
            print(json.dumps({"ok": False, "applied": False, "state": "refused", "blockers": r["blockers"], **({"plan": slim(r["plan"])} if r.get("plan") else {})}, ensure_ascii=False))
            return 5
        return finish(r)
    plan = M.plan(args[1], sessions="--no-sessions" not in argv, engines="--no-engines" not in argv)
    if js:
        print(json.dumps({"ok": plan["ok"], "applied": False, "blockers": plan["blockers"], "plan": slim(plan)}, ensure_ascii=False))
    else:
        for g in plan["groups"]:
            print(f"  {g['what']}: {g['src']} → {g['dst']}（{g['files']} ファイル {_gib(g['bytes'])}）")
        print("  同じドライブです（名前の付け替えで済みます）．" if plan["same_volume"] else f"  別のドライブです．写してから確かめます（要る空き {_gib(plan['need_bytes'])}・今の空き {_gib(plan['free_bytes'])}）．")
        if plan["hardlinked_files"]:
            print(f"  ハードリンクのファイル {plan['hardlinked_files']} 本 {_gib(plan['hardlinked_bytes'])}（別のドライブに移すと実体が増え，元のドライブの空きは増えません）")
        if plan.get("engines"):
            print(f"  エンジン {plan['engines']['count']} 個 {_gib(plan['engines']['bytes'])}: {plan['engines']['from']} → {plan['engines']['to']}（切り替えの後に移します．移せなくても，モデルの移動は済みます）")
        if plan["unknown_count"]:
            print(f"  一覧に無いファイル {plan['unknown_count']} 個は移しません（例: {'，'.join(plan['unknown'][:3])}）")
        print("  ほかの SYNC_HOME が同じ置き場を指していると，そこではモデルが見えなくなります．")
        for b in plan["blockers"]:
            print(f"  移せません: {WORDS.get(b, b)}", file=sys.stderr)
        if plan["ok"]:
            print("移すには --yes を付けてください．")
    return 0 if plan["ok"] else 5


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
