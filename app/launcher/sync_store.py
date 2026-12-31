#!/usr/bin/env python3
"""モデルと共有の部品を消す（12/19 エンジン 3．0.3.0 P2a．本人 12/19 10:33・10:52：モデル・使われなくなった共有の部品・エンジンを，
GUI と CLI の両方から安全に消せる．消す時は使われなくなった共有の部品を印つきで並べる．ごみ箱は通さない）．標準ライブラリだけ．

  sync.py models list [--json]
        モデルと共有の部品: 手元にある大きさ・どのモデルが使うか・消せるか（消せない訳）．
  sync.py models rm <id> [<id>…] [--keep-unused] [--yes] [--dry-run] [--json]
        計画（消すファイル・大きさ・一緒に消える使われなくなった共有の部品・消せない訳）を出す．--yes で消す（--yes が無ければ計画だけ）．
        --keep-unused: 使われなくなる共有の部品は残す．--dry-run: 消さずに計画だけ（--yes があっても）．

消す物: 一覧（catalog）に載っているファイルと，そのモデル・部品の付き物（途中のダウンロード .cache，部品の更新の控え .sync-patch/<id>-*，
状態のファイル dl-<id>.*・verified-<id>.json・patch*-<id>*.json）．フォルダーごとは消さない: 一覧に無いファイルは残し，名前を出す．空になった
フォルダーだけ消す（モデルの置き場そのものは消さない）．
消さない時（訳を出す）:
  running   動いているモデルと，その部品            busy     ダウンロード・検査・部品の更新の途中か，待ち行列にある
  needed    残るモデルが使う共有の部品              open     ほかのプロセスがファイルを開いている（別の SYNC_HOME で動く Strata など）
  link      置き場かファイルがリンク（symlink・junction）   unmanaged  モデルの置き場（models_dir）の外を指す行（作者の並びなど）
  moving    置き場の移動の途中（P3 の日誌が済みでない）
終わりの番号: 0 済んだ（計画だけも含む），2 使い方，5 断った（消せない訳がある．何も消していない），6 途中で失敗（消せた分は消えている）．
エンジン（GPU 別の部品）は配布の道具が消す．モデルを消して使われなくなるエンジンは，計画に名前が出て，モデルと一緒に消える（sync_engines.remove．
--keep-unused の時は残す．12/19 P2b）．エンジンだけを消すのは sync engines rm．
"""
import json
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

IS_WIN = os.name == "nt"
DL_ACTIVE = ("starting", "downloading", "verifying")
PATCH_ACTIVE = ("downloading", "prepared", "backed_up", "applying")
DL_FRESH_S = 120          # 状態のファイルがこれより新しく「進んでいる」と言っていれば途中と見る（中継は 20 秒で「途切れた」と見る）


def read_json(p):
    try:
        with open(p, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def is_link(p):
    """symlink か junction（どちらもたどらない）"""
    try:
        return os.path.islink(p) or bool(getattr(os.path, "isjunction", lambda _p: False)(p))
    except OSError:
        return False


def inside(p, root):
    """p が root の内側か（リンクを開いた実の道のりで比べる．同じ物・外・別のドライブは False）"""
    try:
        a, b = os.path.realpath(p), os.path.realpath(root)
        return a != b and os.path.commonpath([a, b]) == b
    except (OSError, ValueError):
        return False


def links_on_the_way(p, root):
    """root から p までの道のりのどこかがリンクなら，その道のり（無ければ None）"""
    p, root = os.path.abspath(p), os.path.abspath(root)
    if is_link(root):
        return root
    cur = p
    while len(cur) > len(root):
        if is_link(cur):
            return cur
        up = os.path.dirname(cur)
        if up == cur:
            break
        cur = up
    return None


def open_elsewhere(paths):
    """ほかのプロセスが開いているファイル（道のりの一覧）．Windows: 共有なしで開けるか．Linux: /proc の maps と fd．調べられない物は数えない"""
    hit = []
    if IS_WIN:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = wintypes.HANDLE
        k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        bad = wintypes.HANDLE(-1).value
        for p in paths:
            h = k.CreateFileW(p, 0x80000000, 0, None, 3, 0, None)       # GENERIC_READ・共有なし・OPEN_EXISTING
            if h == bad or h is None:
                if ctypes.get_last_error() in (32, 33):                  # 共有の違反・鍵の違反＝誰かが開いている
                    hit.append(p)
            else:
                k.CloseHandle(wintypes.HANDLE(h))
        return hit
    want = {os.path.realpath(p) for p in paths}
    seen = set()
    try:
        pids = [d for d in os.listdir("/proc") if d.isdigit() and int(d) != os.getpid()]
    except OSError:
        return hit
    for pid in pids:
        try:
            with open(f"/proc/{pid}/maps", encoding="utf-8", errors="replace") as f:
                for line in f:
                    i = line.find("/")
                    if i >= 0:
                        seen.add(line[i:].rstrip("\n"))
        except OSError:
            pass
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                try:
                    seen.add(os.readlink(f"/proc/{pid}/fd/{fd}"))
                except OSError:
                    pass
        except OSError:
            pass
    return sorted(want & seen)


MOVE_ACTIVE = ("checking", "copying", "switching", "cleaning")


def moving(state_dir):
    """データの置き場の移動が済んでいないか（sync_move.active と同じ決まり．P3a）: 日誌の段が途中／日誌があるのに読めない．済み・取り消し済み・
    120 秒より古い「確かめ中」は False"""
    p = os.path.join(state_dir, "move.json")
    j = read_json(p)
    if j is None:
        return os.path.exists(p)
    if not isinstance(j, dict) or j.get("state") not in MOVE_ACTIVE:
        return False
    return not (j["state"] == "checking" and time.time() - float(j.get("started_at") or 0) > 120)


class Store:
    """一覧（絶対の道のりに直した catalog）・モデルの置き場・状態のファイルの置き場・今動いているモデルの id（無ければ None．分からなければ "?"）"""

    def __init__(self, cat, models_dir, state_dir, running=None, parts_of=None, engines=None, opened=open_elsewhere, engine_remover=None):
        self.engine_remover = engine_remover      # 部品の名前 → sync_engines.remove の結果（入れた先でなければ None）
        self.cat, self.root, self.state, self.running, self.opened = cat, os.path.abspath(models_dir), state_dir, running, opened
        self.models = list(cat.get("models") or [])
        self.shared = list(cat.get("shared") or [])
        self._parts_of = parts_of
        self.engines = engines or []          # sync_engines.view の行（この PC の世代の物．無ければ []）

    # ---------------------------------------------------------------- 一覧の読み
    def row(self, rid):
        return next((r for r in self.models + self.shared if r.get("id") == rid), None)

    def is_model(self, r):
        return any(r is m for m in self.models)

    def parts(self, m):
        """モデルの行が使う共有の部品（sync_home.parts_of と同じ数え方．渡されなければ needs だけ）"""
        if self._parts_of:
            return list(self._parts_of(self.cat, m))
        want = set(m.get("needs") or [])
        return [s for s in self.shared if s.get("id") in want]

    def files(self, r):
        d = r.get("local_dir") or ""
        return [(os.path.normpath(os.path.join(d, f["path"])), int(f.get("bytes") or 0)) for f in r.get("files") or [] if f.get("path")]

    def here(self, r):
        """手元にあるファイル [(道のり, 大きさ)]（大きさが一覧と違う物・途中の物も）"""
        out = []
        for p, _ in self.files(r):
            try:
                out.append((p, os.path.getsize(p)))
            except OSError:
                pass
        return out

    def _split_artifacts(self, r):
        """Split-part download artifacts (.partNN, .parts.json, .tmp) for any declared file in row r (0.3.0 P0-6)."""
        d = r.get("local_dir") or ""
        if not d or not os.path.isdir(d) or is_link(d):
            return []
        seen = set()
        out = []
        def _add(p):
            np = os.path.normpath(p)
            k = os.path.normcase(np)
            if k not in seen and os.path.isfile(np) and not is_link(np):
                seen.add(k)
                out.append(np)
        for f in r.get("files") or []:
            fp = f.get("path")
            if not fp:
                continue
            for pt in (f.get("parts") or []):
                pp = pt.get("path") if isinstance(pt, dict) else (pt if isinstance(pt, str) else None)
                if pp:
                    _add(os.path.join(d, pp))
            if f.get("parts_manifest"):
                _add(os.path.join(d, f["parts_manifest"]))
            if f.get("parts") or f.get("parts_manifest"):
                parent = os.path.normpath(os.path.join(d, os.path.dirname(fp)))
                base = os.path.basename(fp)
                if os.path.isdir(parent) and not is_link(parent):
                    try:
                        for n in os.listdir(parent):
                            if n.startswith(base + ".part") or n in (base + ".parts.json", base + ".tmp", base + ".joining"):
                                _add(os.path.join(parent, n))
                    except OSError:
                        pass
        return out

    def _cache_files(self, r):
        """Download cache / patch staging files belonging to row r (includes HF .cache/*.incomplete & .metadata for split parts)."""
        out = []
        d = r.get("local_dir") or ""
        rid = r["id"]
        if d and os.path.isdir(d) and not is_link(d):
            c = os.path.join(d, ".cache")
            if os.path.isdir(c) and not is_link(c):
                for base, dirs, names in os.walk(c):
                    dirs[:] = [x for x in dirs if not is_link(os.path.join(base, x))]
                    out += [os.path.join(base, n) for n in names]
        if not self.is_model(r):
            for sub in {os.path.dirname(p) for p, _ in self.files(r)}:
                sp = os.path.join(sub, ".sync-patch")
                try:
                    names = os.listdir(sp)
                except OSError:
                    continue
                for n in names:
                    w = os.path.join(sp, n)
                    if n.startswith(rid + "-") and os.path.isdir(w) and not is_link(w):
                        for base, dirs, fs in os.walk(w):
                            dirs[:] = [x for x in dirs if not is_link(os.path.join(base, x))]
                            out += [os.path.join(base, f) for f in fs]
        return out

    def extras(self, r):
        """その行の付き物（一覧のファイルでない物）: 途中のダウンロード，分割ファイル残骸，部品の更新の控え，状態のファイル"""
        seen = set()
        out = []
        for p in self._split_artifacts(r) + self._cache_files(r):
            k = os.path.normcase(os.path.abspath(p))
            if k not in seen:
                seen.add(k)
                out.append(p)
        return out

    def state_files(self, r):
        rid = r["id"]
        names = [f"dl-{rid}.json", f"dl-{rid}.out", f"dl-{rid}.stop", f"verified-{rid}.json", f"hashcheck-{rid}.json",
                 f"patch-{rid}.json", f"patched-{rid}.json", f"patch-{rid}-progress.json", f"patch-{rid}.stop"]
        return [p for p in (os.path.join(self.state, n) for n in names) if os.path.isfile(p)]

    def present(self, r):
        return bool(self.here(r) or self._split_artifacts(r) or self._cache_files(r))

    def _coming(self, rid):
        """落としている最中（進んでいる状態）か，中継の待ち行列（queue.json の items）にある id"""
        s = read_json(os.path.join(self.state, f"dl-{rid}.json")) or {}
        if s.get("state") in DL_ACTIVE and time.time() - float(s.get("updated_at") or 0) < DL_FRESH_S:
            return True
        q = read_json(os.path.join(self.state, "queue.json"))          # 中継の待ち行列: {"items": [id, …], "at": …}
        return isinstance(q, dict) and rid in (q.get("items") or [])

    def in_use(self, m):
        """P2-b（エンジン 2 の低 1）: そのモデルが共有の部品とエンジンを「使っている」か．手元にファイルが 1 つでもある物に加えて，落として
        いる最中・待ち行列の物も（最初のファイルが置かれる前に，これから要る部品とエンジンを消さない）"""
        return self.present(m) or self._coming(m["id"])

    def _file_realpaths(self, r):
        """Normalized realpaths of declared files for row `r` (used for cross-family / reuse_legacy_id aliasing)."""
        out = set()
        for p, _ in self.files(r):
            try:
                out.add(os.path.normcase(os.path.realpath(p)))
            except OSError:
                out.add(os.path.normcase(os.path.abspath(p)))
        return out

    def _aliased_shared(self, s):
        """All shared rows aliasing the same physical file(s) as `s` (via `reused_from` or overlapping realpaths)."""
        sid = s.get("id")
        reused = s.get("reused_from")
        s_fps = self._file_realpaths(s)
        out = [s]
        for x in self.shared:
            if x is s:
                continue
            xid = x.get("id")
            if (sid and x.get("reused_from") == sid) or (reused and xid == reused):
                out.append(x)
            elif s_fps and (s_fps & self._file_realpaths(x)):
                out.append(x)
        return out

    def used_by(self, s, without=()):
        """共有の部品 s（および reuse_legacy_id / 同一実体パスで共有する行）を使っているモデルの id．without の id は数えない"""
        aliases = self._aliased_shared(s)
        return [
            m["id"] for m in self.models
            if m["id"] not in without and self.in_use(m)
            and any(any(x is a for a in aliases) for x in self.parts(m))
        ]

    # ---------------------------------------------------------------- 消せない訳
    def blockers(self, r, removing=()):
        why = []
        d = r.get("local_dir") or ""
        if not d or not (inside(d, self.root) or os.path.realpath(d) == os.path.realpath(self.root)):
            return ["unmanaged"]
        files = [p for p, _ in self.files(r)]
        if any(not inside(p, self.root) for p in files):
            return ["unmanaged"]
        if links_on_the_way(d, self.root) or any(links_on_the_way(p, self.root) for p in files if os.path.lexists(p)):
            why.append("link")
        if moving(self.state):
            why.append("moving")
        if self.running is not None:
            run = self.row(self.running) if self.running != "?" else None
            _run_parts = self.parts(run) if run is not None else []
            _run_aliases = self._aliased_shared(r) if not self.is_model(r) else []
            if (
                self.running == "?"
                or run is None
                or r is run
                or (not self.is_model(r) and any(any(x is a for a in _run_aliases) for x in _run_parts))
            ):
                why.append("running")
        if self._busy(r["id"]):
            why.append("busy")
        if not self.is_model(r):
            users = self.used_by(r, without=removing)
            if users:
                why.append("needed")
        return why

    def _busy(self, rid):
        if self._coming(rid):
            return True
        j = read_json(os.path.join(self.state, f"patch-{rid}.json")) or {}
        return j.get("state") in PATCH_ACTIVE

    # ---------------------------------------------------------------- 計画
    def plan(self, ids, with_unused=True, keep=(), orphans=False):
        """{ok, items: [...], unused_engines: [...], blocked: [...], bytes, files}．items の 1 つ: {id, name, kind (model|shared), why (asked|unused),
        files: [{path, bytes, links}], extras: [...], state_files: [...], bytes, hardlinked_files, hardlinked_bytes, blockers: [...]}
        keep: 使われなくなる共有の部品・エンジンのうち残す物の id（"*" は全部．with_unused=False も全部）．残した物は kept に並ぶ．
        orphans: 消すモデルに関わらず，どのモデルも使っていない共有の部品と，どのモデルも要らないエンジンも（sync models rm --unused）．
        engine_items: 使われなくなるエンジンの [{id, bytes}]（画面の確かめの欄に出す大きさ）"""
        asked, unknown = [], []
        for rid in dict.fromkeys(ids):
            r = self.row(rid)
            (asked if r else unknown).append(r or rid)
        rm_models = [r["id"] for r in asked if self.is_model(r)]
        rows = [(r, "asked") for r in asked]
        keep_all = keep == "*" or not with_unused
        keep = set() if keep_all else set(keep or ())
        unmanaged_kept = []
        claimed_fps = set()
        for r, _ in rows:
            claimed_fps |= self._file_realpaths(r)
        alias_extra_state = {}
        # Visit canonical (non-reused_from) shared entries first so aliased v2 rows never double-queue the same physical file
        for s in sorted(self.shared, key=lambda x: bool(x.get("reused_from"))):
            if any(s is r for r, _ in rows) or not self.present(s):
                continue
            users_now = self.used_by(s)
            if (users_now or orphans) and not self.used_by(s, without=rm_models):
                if self.blockers(s, removing=rm_models) == ["unmanaged"]:
                    unmanaged_kept.append(s["id"])
                    continue
                s_fps = self._file_realpaths(s)
                if s_fps and s_fps <= claimed_fps:
                    # Physical file(s) already queued by canonical shared row; attach any stray state_files to the owner
                    owner_id = s.get("reused_from")
                    if owner_id:
                        alias_extra_state.setdefault(owner_id, []).extend(self.state_files(s))
                    continue
                rows.append((s, "unused"))
                claimed_fps |= s_fps
        kept = list(unmanaged_kept) + [r["id"] for r, why in rows if why == "unused" and (keep_all or r["id"] in keep)]
        rows = [(r, why) for r, why in rows if not (why == "unused" and (keep_all or r["id"] in keep))]
        removing = [r["id"] for r, _ in rows]
        items = []
        for r, why in rows:
            here = self.here(r)
            fl = []
            for p, n in here:
                try:
                    links = os.stat(p).st_nlink
                except OSError:
                    links = 1
                fl.append({"path": p, "bytes": n, "links": links})
            ex, sf = self.extras(r), list(dict.fromkeys(self.state_files(r) + alias_extra_state.get(r["id"], [])))
            bl = self.blockers(r, removing=rm_models)
            items.append({"id": r["id"], "name": r.get("name", r["id"]), "kind": "model" if self.is_model(r) else "shared", "why": why,
                          "files": fl, "extras": ex, "state_files": sf, "bytes": sum(f["bytes"] for f in fl) + sum(_size(p) for p in ex),
                          "hardlinked_files": sum(1 for f in fl if f["links"] > 1), "hardlinked_bytes": sum(f["bytes"] for f in fl if f["links"] > 1),
                          "used_by": [] if self.is_model(r) else self.used_by(r, without=rm_models), "blockers": bl})
        # 開かれているファイル（消す物の全部をまとめて 1 回調べる）
        # P2-d（エンジン 2 の p2c の小 1）: 動いている（かもしれない）ので断る物は調べない．調べは各ファイルを共有なしで一瞬開くので，
        # 動いているエンジンの重みに，こちらから手を出さない
        calm = [it for it in items if "running" not in it["blockers"]]
        allp = [f["path"] for it in calm for f in it["files"]] + [p for it in calm for p in it["extras"]]
        opened = set(self.opened(allp)) if allp else set()
        for it in items:
            o = [p for p in [f["path"] for f in it["files"]] + it["extras"] if p in opened]
            if o:
                it["blockers"].append("open")
                it["open_files"] = o[:5]
        # 使われなくなるエンジン（消すのは sync engines rm．ここでは名前だけ；v2 の engine_shape を優先参照）
        def _eshape(m):
            return str((m or {}).get("engine_shape") or (m or {}).get("shape") or "flash_next")
        shapes_left = {_eshape(m) for m in self.models if m["id"] not in rm_models and self.in_use(m)}
        shapes_gone = {_eshape(self.row(i)) for i in rm_models} - shapes_left
        unused_engines = [e["id"] for e in self.engines if e.get("installed") and e.get("shape") in shapes_gone]
        if orphans:                           # どのモデルの形でもないエンジン・この PC の GPU の種類でないエンジン
            unused_engines = [e["id"] for e in self.engines if e.get("installed") and (e.get("shape") not in shapes_left or e.get("this_pc") is False)]
        kept += [e for e in unused_engines if keep_all or e in keep]
        unused_engines = [e for e in unused_engines if not (keep_all or e in keep)]
        engine_items = [{"id": e["id"], "bytes": int(e.get("installed_bytes") or 0)} for e in self.engines if e["id"] in unused_engines]
        blocked = [{"id": it["id"], "blockers": it["blockers"]} for it in items if it["blockers"]] + [{"id": u, "blockers": ["unknown"]} for u in unknown]
        uniq_files = {}
        for it in items:
            for f in it["files"]:
                k = os.path.normcase(os.path.realpath(f["path"]))
                uniq_files.setdefault(k, f["bytes"])
            for p in it["extras"]:
                k = os.path.normcase(os.path.realpath(p))
                uniq_files.setdefault(k, _size(p))
        return {"ok": not blocked and bool(items or unused_engines), "items": items, "unused_engines": unused_engines, "engine_items": engine_items,
                "kept": kept, "blocked": blocked,
                "bytes": sum(uniq_files.values()), "files": len(uniq_files), "models_dir": self.root}

    # ---------------------------------------------------------------- 消す
    def apply(self, plan):
        """計画のとおりに消す．{ok, removed_files, removed_bytes, failed: [...], left: [...], freed_bytes}．断りのある計画は消さない"""
        if not plan.get("ok"):
            return {"ok": False, "error": "blocked", "removed_files": 0, "removed_bytes": 0, "failed": [], "left": []}
        free0 = _free(self.root)
        n = b = 0
        failed, dirs = [], set()
        for it in plan["items"]:
            for p, size in [(f["path"], f["bytes"]) for f in it["files"]] + [(p, _size(p)) for p in it["extras"]]:
                if not inside(p, self.root) or links_on_the_way(p, self.root):      # 計画の後に置き場が変わっていたら消さない
                    failed.append({"path": p, "error": "outside or a link"})
                    continue
                try:
                    os.remove(p)
                    n += 1
                    b += size
                    dirs.add(os.path.dirname(p))
                except FileNotFoundError:
                    pass
                except OSError as e:
                    failed.append({"path": p, "error": str(e)[:160]})
            for p in it["state_files"]:
                try:
                    os.remove(p)
                except OSError:
                    pass
        left = []
        for d in sorted(dirs, key=len, reverse=True):       # 空になったフォルダーを，深い方から置き場の手前まで
            cur = d
            while inside(cur, self.root):
                try:
                    rest = os.listdir(cur)
                except OSError:
                    break
                if rest:
                    left.append({"dir": cur, "names": sorted(rest)[:8], "count": len(rest)})
                    break
                try:
                    os.rmdir(cur)
                except OSError:
                    break
                cur = os.path.dirname(cur)
        seen, uniq = set(), []
        for x in left:
            if x["dir"] not in seen and os.path.isdir(x["dir"]):
                seen.add(x["dir"])
                uniq.append(x)
        free1 = _free(self.root)
        # P2b: 使われなくなったエンジン（計画に載った物）を，配布の道具に消させる．ファイルを消し終えた後に（モデルが残ったままエンジンだけ
        # 消える事が無いように）．消せなかったエンジンは結果に訳を載せるだけで，モデルの削除は成功のまま
        eng = []
        if not failed and self.engine_remover:
            for part in plan.get("unused_engines") or []:
                try:
                    eng.append(self.engine_remover(part))
                except Exception as e:      # noqa: BLE001
                    eng.append({"ok": False, "part": part, "kind": "failed", "error": str(e)[:200]})
        return {"ok": not failed, "removed_files": n, "removed_bytes": b, "failed": failed, "left": uniq, "engines": eng,
                "freed_bytes": (free1 - free0) if free0 is not None and free1 is not None else None}

    # ---------------------------------------------------------------- 一覧
    def view(self):
        out = []
        for r in self.models + self.shared:
            here = self.here(r)
            ex = self.extras(r)
            pres = bool(here or ex)
            total = sum(int(f.get("bytes") or 0) for f in r.get("files") or [])
            bl = self.blockers(r) if pres else []
            users = [] if self.is_model(r) else self.used_by(r)
            here_bytes = sum(n for _, n in here) + sum(_size(p) for p in ex)
            out.append({"id": r["id"], "name": r.get("name", r["id"]), "kind": "model" if self.is_model(r) else "shared",
                        "family": r.get("family") or None,
                        "here_bytes": here_bytes, "total_bytes": total, "present": pres,
                        "used_by": users, "ref_count": len(users), "removable": pres and not bl, "blockers": bl})
        return out


def _size(p):
    try:
        return os.path.getsize(p)
    except OSError:
        return 0


def _free(d):
    try:
        return shutil.disk_usage(d).free
    except OSError:
        return None


def running_model():
    """今動いているモデルの id．エンジンが動いていなければ None．動いているのにどれか分からない・起動の途中なら "?"（その時は何も消さない）"""
    import sync_home as H
    eff = H.effective()
    if H.strata_health(eff["api_port"]):
        c = read_json(H.path("models-state", "choice.json")) or {}
        return c.get("model") or "?"
    # P2-b（エンジン 2 の低 2）: 起動の読み込みの間は /health が答えない．起動の道具が起こしたエンジンのプロセス（run\procs.json の
    # engine．番号と生まれた時刻）が生きていれば，「動いているが，どのモデルか分からない」と同じ（choice.json は起動した後に書かれる）
    try:
        if H.alive("engine"):
            return "?"
    except Exception:          # noqa: BLE001
        return "?"
    # P3a（表の 4）: 起動の印 run\starting.json（sync up が頭で書く）のプロセスが生きている＝メモリを空ける・PC の調べの段
    try:
        import sync_move
        if sync_move.mark_alive(H.path("run", "starting.json"), H._proc_created):
            return "?"
    except Exception:          # noqa: BLE001
        return "?"
    return None


def from_home():
    """この SYNC_HOME の一覧と置き場で Store を作る"""
    import sync_home as H
    engines, remover = [], None
    try:
        import sync_engines as E
        root = E.install_root()
        st = E.read_state(root) if root else None
        m = E.manifest(root, st, places=[])[0] if st else None       # 入れた先の写しだけ（ネットに聞かない）
        if m:
            engines = [e for e in E.view(root, st, m) if e["this_pc"] or e["installed"]]
        if st:
            remover = lambda part: E.remove(root, part, home=H.home())      # noqa: E731
    except Exception:          # noqa: BLE001
        engines = []
    return Store(H.catalog(), H._models_dir(), os.path.dirname(H.path("models-state", "x")), running=running_model(), parts_of=H.parts_of, engines=engines,
                 engine_remover=remover)


WORDS = {"running": "動いています（止めてから）", "busy": "ダウンロード・検査・部品の更新の途中か，待ち行列にあります", "needed": "残るモデルが使っています",
         "open": "ほかのプロセスがファイルを開いています", "link": "置き場かファイルがリンクです（たどりません）",
         "unmanaged": "モデルの置き場の外を指しています（アプリが管理していない置き場）", "moving": "置き場の移動の途中です", "unknown": "一覧にありません"}


def _gib(n):
    return f"{n / 2**30:,.2f} GiB"


def main(argv, store=None):
    """P3a（表の 3・4）: 消す時（rm --yes）は，まず自分の印 models-state\\removing.json を書き，その後で相手の印（起動・移動）を読む
    （from_home が running と moving を読む）．終わりに消す．起動と移動の側も同じ順なので，同時には通らない"""
    mark = None
    if store is None and argv and argv[0] == "rm" and "--yes" in argv and "--dry-run" not in argv:
        try:
            import sync_home as H
            import sync_move
            mark = os.path.join(os.path.dirname(H.path("models-state", "x")), "removing.json")
            sync_move.write_mark(mark, H._proc_created)
        except Exception:          # noqa: BLE001
            mark = None
    try:
        return _main(argv, store)
    finally:
        if mark:
            try:
                sync_move.clear_mark(mark)
            except Exception:          # noqa: BLE001
                pass


def _main(argv, store=None):
    js = "--json" in argv
    args = [a for a in argv if not a.startswith("--")]
    sub = args[0] if args else "list"
    S = store or from_home()
    if sub == "list":
        rows = S.view()
        if js:
            print(json.dumps({"ok": True, "models_dir": S.root, "items": rows}, ensure_ascii=False))
            return 0
        print(f"モデルの置き場: {S.root}")
        for r in rows:
            if not r["present"]:
                continue
            tail = "" if r["removable"] else "  消せません: " + "・".join(WORDS.get(b, b) for b in r["blockers"])
            use = f"  使うモデル: {'・'.join(r['used_by'])}" if r["used_by"] else ""
            print(f"  {r['id']:22s} {'モデル' if r['kind'] == 'model' else '共有の部品'}  {_gib(r['here_bytes'])}{use}{tail}")
        print("消す: sync models rm <id> [--keep-unused] [--yes]（--yes が無ければ計画だけ）")
        return 0
    if sub == "rm":
        ids = args[1:]
        orphans = "--unused" in argv
        if not ids and not orphans:
            print("使い方: sync models rm <id> [<id>…] | --unused  [--keep=<id>,…] [--keep-unused] [--expect=<id>,…] [--yes] [--dry-run] [--json]")
            return 2
        keep = "*" if "--keep-unused" in argv else [x for a in argv if a.startswith("--keep=") for x in a[7:].split(",") if x]
        plan = S.plan(ids, keep=keep, orphans=orphans)
        # P2-d（エンジン 2 の p2c の低 1）: 画面が確かめの欄に見せた「消す物」の id の組（--expect=）と，今作り直した計画の「消す物」が
        # 違えば，何も消さない（欄を開いている間に手元の状態が変わった）．照らすのは計画と消しが同じこのプロセス
        if any(a.startswith("--expect=") for a in argv):
            expect = {x for a in argv if a.startswith("--expect=") for x in a[9:].split(",") if x}
            going = {it["id"] for it in plan["items"]} | set(plan["unused_engines"])
            if going != expect:
                if js:
                    print(json.dumps({"ok": False, "applied": False, "changed": True, "plan": plan}, ensure_ascii=False))
                else:
                    print("消す物が，確かめた時と変わりました．何も消していません．もう一度確かめてください．", file=sys.stderr)
                return 5
        if orphans and not ids and not plan["items"] and not plan["unused_engines"] and not plan["blocked"]:
            print(json.dumps({"ok": True, "applied": False, "nothing": True, "plan": plan}, ensure_ascii=False) if js else "使われていない物はありません．")
            return 0
        go = "--yes" in argv and "--dry-run" not in argv
        if not go or not plan["ok"]:
            if js:
                print(json.dumps({"ok": plan["ok"], "applied": False, "plan": plan}, ensure_ascii=False))
            else:
                for it in plan["items"]:
                    tag = "" if it["why"] == "asked" else "（使われなくなる共有の部品）"
                    hl = f"．ハードリンク {it['hardlinked_files']} 本 {_gib(it['hardlinked_bytes'])}（消しても空きは増えません）" if it["hardlinked_files"] else ""
                    print(f"  {it['id']}{tag}: {len(it['files']) + len(it['extras'])} ファイル {_gib(it['bytes'])}{hl}")
                    for b in it["blockers"]:
                        print(f"    消せません: {WORDS.get(b, b)}")
                for u in plan["blocked"]:
                    if u["blockers"] == ["unknown"]:
                        print(f"  {u['id']}: {WORDS['unknown']}")
                if plan["unused_engines"]:
                    print(f"  使われなくなるエンジン（一緒に消します）: {'・'.join(plan['unused_engines'])}")
                if plan.get("kept"):
                    print(f"  使われなくなる物（残します）: {'・'.join(plan['kept'])}（後で消すのは sync models rm --unused）")
                print(f"合計 {plan['files']} ファイル {_gib(plan['bytes'])}．" + ("消すには --yes を付けてください（ごみ箱は通しません）．" if plan["ok"] else "消せない物があるので，何も消しません．"))
            return 0 if plan["ok"] else 5
        r = S.apply(plan)
        if js:
            print(json.dumps({"ok": r["ok"], "applied": True, "plan": plan, "result": r}, ensure_ascii=False))
        else:
            freed = "" if r["freed_bytes"] is None else f"．空きは {_gib(max(0, r['freed_bytes']))} 増えました"
            print(f"{r['removed_files']} ファイル {_gib(r['removed_bytes'])} を消しました{freed}．")
            for x in r["left"]:
                print(f"  残した物（一覧に無いファイル）: {x['dir']}（{x['count']} 個: {'，'.join(x['names'])}）")
            for x in r["failed"]:
                print(f"  消せなかった: {x['path']}（{x['error']}）", file=sys.stderr)
            for e in r.get("engines") or []:
                if e.get("ok"):
                    print(f"  エンジン {e['part']} を消しました" if e.get("result") == "removed" else f"  エンジン {e['part']} は入っていません")
                else:
                    print(f"  エンジン {e['part']} は消せませんでした（{e.get('kind')}）．sync engines rm {e['part']} で消せます", file=sys.stderr)
        return 0 if r["ok"] else 6
    print("使い方: sync models list [--json]  ／  sync models rm <id> [<id>…] | --unused  [--keep=<id>,…] [--keep-unused] [--expect=<id>,…] [--yes] [--dry-run] [--json]")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
