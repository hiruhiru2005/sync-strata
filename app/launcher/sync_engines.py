#!/usr/bin/env python3
"""GPU 別のエンジンを後から入れる（12/19 エンジン 3．0.3.0．本人 12/19 10:33・10:52：最初の zip にエンジンは入れず，モデルを取る時に
合うエンジンを入れる）．標準ライブラリだけ．

  sync.py engines list [--json] [--root <入れた先>]
        この版の GPU 別のエンジンの一覧: 入っているか・この PC の GPU の物か・どのモデルが使うか・大きさ．
  sync.py engines install <部品の名前> | --model <モデルの id> [--json] [--from <手で置いた zip>] [--status <ファイル>] [--stop-file <印>] [--repair]
                           [--root <入れた先>]
  sync.py engines rm <部品の名前> [--yes] [--force] [--json] [--root <入れた先>]
        1 つ消す（12/19 P2b）．--yes が無ければ計画だけ．その形のモデルが手元にある時は断る（--force で消せる）．その部品のエンジンが動いている
        時は配布の道具が断る（7）．消すのは配布の道具（installer.ps1・setup.sh の engines の -Remove・--remove）．
        1 つ入れる．zip を落とし（進み具合を --status の JSON に書く．途中からやり直せる）→ 大きさと sha256 を入れた版の一覧と照らし →
        配布の道具（installer.ps1・setup.sh）の engines に渡す．入れる所の確かめ（全ファイルの sha256・記録）は配布の道具のまま．
        アプリは動いたままでよい．入っている版と違う版のエンジンは入れない．

一覧（manifest）は，配布の道具が入れた先に残した写し（state/manifest.json）．無い・版が違う時は，この版のリリースの置き場から取り直して
state/download に置く（写しは書き換えない）．zip は state/download に置き，配布の道具が入れた後に消す．
出す物（--json）: list は {ok, release, kind, engines: [...]}，install は {ok, part, result | error, kind}．
進み具合（--status の JSON）は，モデルのダウンロードの道具（chat の models/model_dl.py）と同じ鍵と状態の名前: state は starting・downloading・
verifying（照らしと，配布の道具が入れている間）・done・failed（error に訳）・stopped（--stop-file の印を見て止めた）．画面の中継がそのまま読む．
終わりの番号: 0 済んだ（もう入っていたも含む），2 使い方・入れた先でない，5 断った（sha256・一覧・版），6 失敗，7 そのエンジンが動いている，
9 ほかの入れ替え（更新・別のエンジン）の途中（配布の道具の番号と同じ），3 止める印で止めた．
触らない物: 設定・会話（SYNC_HOME），モデル，アプリのほかの部品，rollback の記録．
"""
import hashlib
import http.client
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

IS_WIN = os.name == "nt"
PLAT = "windows-x64" if IS_WIN else "linux-x64"
MARGIN = 1 << 30                # 入れた後に残す空き
LOCK_STALE_S = 10 * 60          # 札の時刻がこれだけ動かなければ古い（持ち主は進み具合を書くたびに時刻を新しくする）
_SSL = None
REPO_RE = re.compile(r"^https://github\.com/([^/]+)/([^/]+)/releases/(?:latest/download|download/[^/]+)/?$")   # update_core.py と同じ形


def _opt(argv, name, default=None):
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else default


def read_json(p):
    with open(p, encoding="utf-8-sig") as f:
        return json.load(f)


def sha256_file(p, chunk=4 << 20):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


def install_root(argv=()):
    """入れた先（state/ と app/ のある所）．入れた先の並びでなければ None（--root・SYNC_APP_ROOT で指せる）"""
    r = _opt(list(argv), "--root") or os.environ.get("SYNC_APP_ROOT")
    if r:
        return os.path.abspath(r)
    import sync_home as H
    return os.path.dirname(H.APP) if H._installed() else None


def pc_kind():
    """この PC の GPU に合うエンジンの種類（cuda13・cuda12・hip-*）．合う物が無い・調べられない時は None．表は sync_env.py の 1 か所"""
    try:
        import sync_env
        return sync_env.check().get("engine") or None
    except Exception:          # noqa: BLE001
        return None


def engine_shape_of(m):
    """Data-driven engine shape for a catalog model row (supports explicit v2 engine_shape override)."""
    if not isinstance(m, dict):
        return "flash_next"
    return str(m.get("engine_shape") or m.get("shape") or "flash_next")


def part_for(kind, shape):
    """モデルの形 → 部品の名前（配布の道具の Get-EngineShape・sync_home.shape_engine と同じ読み方）．形の無い行（Sync）は flash_next"""
    if not kind:
        return None
    return f"engine-{kind}" if not shape or shape == "flash_next" else f"engine-{kind}-{shape}"


def shape_of(c):
    base = "engine-" + str(c.get("variant") or "")
    cid = str(c.get("id") or "")
    return "flash_next" if cid == base else cid[len(base) + 1:] if cid.startswith(base + "-") else ""


def read_state(root):
    try:
        st = read_json(os.path.join(root, "state", "state.json"))
    except (OSError, ValueError):
        return None
    return st if isinstance(st, dict) and st.get("product") == "sync-strata" else None


def places(root, st=None):
    """12/19 エンジン 3（0.3.0 P3b）: GPU 別のエンジンの部品のある置き場（sync_home.engines_places と同じ決まりを，入れた先 root から）．
    記録の engines_dir，無ければ <root>/app．配布の道具が移している最中（印 engines_move）は 移す先 → 元 の 2 つ"""
    st = read_state(root) if st is None else st
    mv = (st or {}).get("engines_move")
    if isinstance(mv, dict) and mv.get("to") and mv.get("from"):
        return [os.path.abspath(str(mv["to"])), os.path.abspath(str(mv["from"]))]
    d = (st or {}).get("engines_dir")
    return [os.path.abspath(str(d))] if d else [os.path.join(os.path.abspath(root), "app")]


def part_dir(root, st, cid):
    """エンジンの部品 cid のフォルダー（在る方．どこにも無ければ，置き場の 1 つ目の下の名前）"""
    ps = places(root, st)
    for p in ps:
        if os.path.isdir(os.path.join(p, cid)):
            return os.path.join(p, cid)
    return os.path.join(ps[0], cid)


def _existing(p):
    p = os.path.abspath(p)
    while not os.path.exists(p):
        up = os.path.dirname(p)
        if up == p:
            break
        p = up
    return p


def _same_drive(a, b):
    try:
        return os.stat(_existing(a)).st_dev == os.stat(_existing(b)).st_dev
    except OSError:
        return False


def _tree_bytes(d):
    n = 0
    for base, _dirs, names in os.walk(d):
        for x in names:
            try:
                n += os.path.getsize(os.path.join(base, x))
            except OSError:
                pass
    return n


def _common_ids(root):
    """入れた版の一覧の写し（state/manifest.json）に「GPU の種類の無い部品」として載っている名前（配布の道具の Get-CommonIds と同じ．名前の形
    engine-<…> だけでは見分けられない共通の部品を，エンジンに数えない）．写しが無い・読めない時は空"""
    try:
        m = read_json(os.path.join(root, "state", "manifest.json"))
        return {str(c.get("id")) for c in (m.get("components") or []) if isinstance(c, dict) and not c.get("variant")}
    except (OSError, ValueError, AttributeError, TypeError):
        return set()


def where(root, st=None):
    """エンジンの置き場の様子: {dir, in_app, moving（配布の道具の移動が途中なら その段）, parts: [名前], count, bytes（前の版の控えも）,
    free_bytes, zip_free_bytes（入れた先のドライブ＝zip の置き場）, same_drive}"""
    st = read_state(root) if st is None else st
    ps = places(root, st)
    app = os.path.join(os.path.abspath(root), "app")
    mv = (st or {}).get("engines_move")
    names, size = [], 0
    common = _common_ids(root)
    for p in ps:
        for sub, cur in ((p, True), (os.path.join(p, ".prev"), False)):
            try:
                found = sorted(os.listdir(sub))
            except OSError:
                found = []
            for n in found:
                if re.fullmatch(r"engine-[A-Za-z0-9._-]+", n) and n not in common and os.path.isdir(os.path.join(sub, n, "_pkg")):
                    size += _tree_bytes(os.path.join(sub, n))
                    if cur and n not in names:
                        names.append(n)

    def free(p):
        try:
            return shutil.disk_usage(_existing(p)).free
        except OSError:
            return None
    return {"dir": ps[0], "in_app": os.path.normcase(ps[0]) == os.path.normcase(app), "moving": (str(mv.get("stage") or "moving") if isinstance(mv, dict) else None),
            "parts": sorted(names), "count": len(names), "bytes": size, "free_bytes": free(ps[0]), "zip_free_bytes": free(root), "same_drive": _same_drive(ps[0], root)}


_places = places      # install() has a parameter named places (the release places): it uses this name


def _manifest_ok(m, release):
    return isinstance(m, dict) and m.get("product") == "sync-strata" and m.get("schema") == 1 and str(m.get("release") or "") == str(release or "") \
        and (not m.get("platform") or m.get("platform") == PLAT)


def release_places(st, m=None):
    """この版の zip と一覧の置き場の候補（URL かフォルダー）．一覧の release_feed → 記録の feed を版の名前つきにした物 → 記録の feed"""
    out = []
    rel = str((st or {}).get("release") or "")
    for u in ((m or {}).get("release_feed"), (st or {}).get("feed")):
        u = str(u or "").strip()
        if not u:
            continue
        g = REPO_RE.match(u)
        if g and rel:
            u2 = f"https://github.com/{g.group(1)}/{g.group(2)}/releases/download/v{rel}"
            if u2 not in out:
                out.append(u2)
        if u.rstrip("/") not in out and not (g and "/latest/" in u):      # 「最新」の置き場は別の版になりうるので使わない
            out.append(u.rstrip("/"))
    return out


def ssl_context():
    """更新の道具（update_core.py の ssl_context．11/19 0.1.2 の直し）と同じ: OS の証明書に，同梱の Python の certifi の証明書も足す．
    Windows の Python は OS が後から取り寄せる根の証明書を取り寄せられず，GitHub に CERTIFICATE_VERIFY_FAILED になることがあった．
    証明書の確かめを切る道は持たない"""
    global _SSL
    if _SSL is None:
        _SSL = ssl.create_default_context()
        try:
            import certifi
            _SSL.load_verify_locations(certifi.where())
        except Exception:      # noqa: BLE001
            pass
    return _SSL


def _is_url(s):
    return str(s).startswith(("http://", "https://"))


class Stopped(Exception):
    """止める印（--stop-file）を見て止めた．途中の物（.part）は残す"""


def fetch(url, dest, progress=None, total=None, stop=None):
    """URL → dest（途中の物は dest + ".part"．在ればそこから続ける）．進み具合は progress(済んだバイト)．失敗は OSError．
    total（一覧の大きさ）に届かずに切れた時は，途中の物を残して OSError（次の回が続きから取る）"""
    part = dest + ".part"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    have = os.path.getsize(part) if os.path.isfile(part) else 0
    if total is not None and have > total:
        os.remove(part)
        have = 0
    req = urllib.request.Request(url, headers={"User-Agent": "sync-strata"})
    if have:
        req.add_header("Range", f"bytes={have}-")
    try:
        r = urllib.request.urlopen(req, timeout=30, context=ssl_context())
    except urllib.error.HTTPError as e:
        if e.code == 416 and have:        # もう全部ある
            os.replace(part, dest)
            return dest
        raise OSError(f"HTTP {e.code}: {url}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise OSError(f"{e}: {url}") from None
    with r:
        if have and r.status != 206:      # 続きを受けない置き場: 最初から
            have = 0
        with open(part, "ab" if have else "wb") as f:
            done = have
            last = 0.0
            try:
                while True:
                    b = r.read(1 << 20)
                    if not b:
                        break
                    f.write(b)
                    done += len(b)
                    if progress and time.time() - last > 0.5:
                        last = time.time()
                        progress(done)
                    if stop and stop():
                        raise Stopped()
            except (http.client.HTTPException, OSError) as e:      # 途中で切れた: 途中の物は残す
                raise OSError(f"the download broke off at {done} bytes ({e}): {url}") from None
    got = os.path.getsize(part)
    if progress:
        progress(got)
    if total is not None and got < total:
        raise OSError(f"the download broke off at {got} of {total} bytes: {url}")
    os.replace(part, dest)
    return dest


def manifest(root, st, places=None, fetcher=fetch):
    """(一覧, そのファイル)．入れた先の写し（state/manifest.json）が入っている版の物ならそれ．違えば，この版の置き場から取り直して
    state/download/manifest-<版>.json に置く．取れなければ (None, 訳)"""
    rel = str(st.get("release") or "")
    if not rel:
        return None, "no release in the record"
    p = os.path.join(root, "state", "manifest.json")
    try:
        m = read_json(p)
        if _manifest_ok(m, rel):
            return m, p
    except (OSError, ValueError):
        pass
    dl = os.path.join(root, "state", "download")
    saved = os.path.join(dl, f"manifest-{rel}.json")
    try:                               # 前に取り直した物が在って版が合えば，ネットに聞かない（list が毎回聞かないように）
        m = read_json(saved)
        if _manifest_ok(m, rel):
            return m, saved
    except (OSError, ValueError):
        pass
    whys = []
    for place in (places if places is not None else release_places(st)):
        for name in (f"manifest-{PLAT}.json", "manifest.json"):
            try:
                if _is_url(place):
                    fetcher(place.rstrip("/") + "/" + name, saved)
                else:
                    src = os.path.join(place, name)
                    if not os.path.isfile(src):
                        continue
                    os.makedirs(dl, exist_ok=True)
                    shutil.copyfile(src, saved)
                m = read_json(saved)
                if _manifest_ok(m, rel):
                    return m, saved
                whys.append(f"{place}: another release ({m.get('release') if isinstance(m, dict) else '?'})")
            except (OSError, ValueError) as e:
                whys.append(str(e)[:160])
    return None, "; ".join(whys) or "no place to take the list from"


DL_ACTIVE = ("starting", "downloading", "verifying")      # sync_store.py と同じ
DL_FRESH_S = 120


def coming(state_dir, rid):
    """そのモデルを落としている最中（進んでいる状態）か，中継の待ち行列にあるか（sync_store.Store._coming と同じ見方）"""
    def rd(p):
        try:
            return read_json(p)
        except (OSError, ValueError):
            return None
    s = rd(os.path.join(state_dir, f"dl-{rid}.json"))
    if isinstance(s, dict) and s.get("state") in DL_ACTIVE and time.time() - float(s.get("updated_at") or 0) < DL_FRESH_S:
        return True
    q = rd(os.path.join(state_dir, "queue.json"))
    return isinstance(q, dict) and rid in (q.get("items") or [])


def catalog_models():
    """一覧のモデルの行（id・name・shape・そろっているか・here＝ファイルが 1 つでも手元にある・coming＝落としている最中か待ち行列）．
    読めなければ []"""
    try:
        import sync_home as H
        sd = os.path.dirname(H.path("models-state", "x"))
        return [{"id": m["id"], "name": m.get("name", m["id"]), "shape": engine_shape_of(m), "family": m.get("family") or None,
                 "engine_kinds": list(m.get("engine_kinds") or []), "complete": bool(H.complete(m)),
                 "pending": bool(m.get("pending")), "coming": coming(sd, m["id"]),
                 "here": any(os.path.isfile(os.path.join(m.get("local_dir") or "", f.get("path") or "\0")) for f in m.get("files") or [])}
                for m in H.catalog().get("models", [])]
    except Exception:          # noqa: BLE001
        return []


def bundled_vulkan_exe(root, part):
    """APP-P0-08: Locate a bundled Option-1 Vulkan binary under <root>/app/engine/vulkan/ (or part_dir/bin)."""
    cid = str(part or "").strip()
    if cid != "engine-vulkan" and not cid.startswith("engine-vulkan-"):
        return None
    x = ".exe" if IS_WIN else ""
    app_dir = os.path.join(root, "app")
    vk_root = os.path.join(app_dir, "engine", "vulkan")
    if cid == "engine-vulkan-m5n":
        cands = [
            os.path.join(vk_root, "balt", "strata-m5n-vulkan" + x),
            os.path.join(vk_root, "balt", "strata" + x),
            os.path.join(vk_root, "strata-m5n-vulkan" + x),
        ]
    elif cid == "engine-vulkan-q4_lite":
        cands = [
            os.path.join(vk_root, "melc", "strata_vulkan" + x),
            os.path.join(vk_root, "melc", "strata" + x),
            os.path.join(vk_root, "strata_vulkan" + x),
        ]
    elif cid == "engine-vulkan":
        cands = [
            os.path.join(vk_root, "sync", "strata_vulkan" + x),
            os.path.join(vk_root, "sync", "strata" + x),
            os.path.join(vk_root, "strata_vulkan" + x),
        ]
    else:
        return None
    return next((p for p in cands if os.path.isfile(p)), None)


def installed(root, st, c):
    """部品が入っているか: 記録にあって，フォルダーに配布の道具の印（_pkg/component.json）とエンジン本体（strata / strata-m5n / strata_vulkan）がある．
    Option-1 Vulkan（engine-vulkan*）は app/engine/vulkan/ に同梱されているのでその本体があれば入っていると見る．"""
    cid = c["id"]
    if cid == "engine-vulkan" or cid.startswith("engine-vulkan-"):
        if bundled_vulkan_exe(root, cid):
            return True
    d = part_dir(root, st, cid)      # P3b: 記録の指す置き場（入れた先の外もある）
    bins = ("strata.exe", "strata-m5n.exe", "strata_vulkan.exe", "strata-m5n-vulkan.exe") if IS_WIN else ("strata", "strata-m5n", "strata_vulkan", "strata-m5n-vulkan")
    return bool((st.get("components") or {}).get(cid)) and os.path.isfile(os.path.join(d, "_pkg", "component.json")) \
        and any(os.path.isfile(os.path.join(d, "bin", b)) for b in bins)


def view(root, st, m, kind=None, models=None):
    kind = pc_kind() if kind is None else kind
    models = catalog_models() if models is None else models
    out = []
    seen_ids = set()
    for c in m.get("components") or []:
        if not c.get("variant"):
            continue
        seen_ids.add(c["id"])
        sh = shape_of(c)
        rec = (st.get("components") or {}).get(c["id"]) or {}
        use = [x["id"] for x in models if x["shape"] == sh and not x["pending"]]
        have = [x["id"] for x in models if x["shape"] == sh and x["complete"] and not x["pending"]]
        inst = installed(root, st, c)
        out.append({"id": c["id"], "kind": c["variant"], "shape": sh, "this_pc": bool(kind) and c["variant"] == kind, "installed": inst,
                    "installed_version": rec.get("version") if inst else None, "version": c.get("version"),
                    "download_bytes": int(c.get("size") or 0), "installed_bytes": int(c.get("installed_bytes") or 0),
                    "models": use, "models_here": have,
                    # 要る＝この PC の GPU の物で，手元にその形のモデルがあるのに，まだ入っていない
                    "needed": bool(kind) and c["variant"] == kind and bool(have) and not inst})
    # APP-P0-08: Expose bundled Option-1 Vulkan engines in view() so Vulkan PCs see them as installed (0 B download).
    rel = str((st or {}).get("release") or (m or {}).get("release") or "0.3.0")
    for cid, sh in (("engine-vulkan", "flash_next"), ("engine-vulkan-q4_lite", "q4_lite"), ("engine-vulkan-m5n", "m5n")):
        if cid in seen_ids:
            continue
        vk_exe = bundled_vulkan_exe(root, cid)
        if not vk_exe and kind != "vulkan":
            continue
        inst = bool(vk_exe)
        use = [x["id"] for x in models if x["shape"] == sh and not x["pending"]]
        have = [x["id"] for x in models if x["shape"] == sh and x["complete"] and not x["pending"]]
        sz = os.path.getsize(vk_exe) if inst else 0
        out.append({"id": cid, "kind": "vulkan", "shape": sh, "this_pc": kind == "vulkan", "installed": inst,
                    "bundled": True, "installed_version": rel if inst else None, "version": rel,
                    "download_bytes": 0, "installed_bytes": sz,
                    "models": use, "models_here": have, "needed": False})
    return out


ERROR_TEXT = {"disk": "空きが足りません", "download": "エンジンをダウンロードできませんでした", "sha256": "ダウンロードした物が、この版の部品と違いました（消しました）",
              "running": "そのエンジンが動いています（止めてからもう一度）", "busy": "ほかの入れ替え（更新・別のエンジン）の途中です",
              "refused": "配布の道具が断りました", "failed": "エンジンを入れられませんでした"}


class Status:
    """進み具合の JSON（画面の中継が読む．model_dl.py の形に合わせた鍵）．置き換えで書く"""

    def __init__(self, path, part, lock=None):
        self.path, self.d, self.lock = path, {"id": part, "state": "starting", "started_at": time.time()}, lock
        self.t0, self.b0 = time.time(), 0

    def set(self, **kw):
        touch_lock(self.lock)
        # 中継と画面が読む状態の名前に合わせる（model_dl.py と同じ）: 入れている間は verifying，誤りは failed（error は読める訳）
        if kw.get("state") == "installing":
            kw.update(state="verifying", message="エンジンを入れています")
        elif kw.get("state") == "error":
            kw.update(state="failed", error=ERROR_TEXT.get(kw.get("error"), str(kw.get("error"))), error_kind=kw.get("error"), speed_bps=None, eta_s=None)
        elif kw.get("state") == "done":
            kw.update(eta_s=0, speed_bps=None, message="入れました")
        self.d.update(kw, updated_at=time.time())
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.d, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def bytes(self, done, total):
        touch_lock(self.lock)
        dt = max(time.time() - self.t0, 1e-3)
        bps = (done - self.b0) / dt if done >= self.b0 else 0.0
        self.set(state="downloading", done_bytes=done, total_bytes=total, speed_bps=round(bps), eta_s=round((total - done) / bps) if bps > 0 else None)


def _pid_alive(pid):
    if pid <= 0:
        return False
    if IS_WIN:
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)      # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return bool(ok) and code.value == 259                           # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def touch_lock(p):
    """札の時刻を新しくする（持ち主が生きていて進んでいる印）"""
    if p:
        try:
            os.utime(p, None)
        except OSError:
            pass


def take_lock(root):
    """1 度に 1 つ: state/download/engines.lock（自分の番号）．持ち主が居ないか，札の時刻が LOCK_STALE_S 動いていなければ取り直す（持ち主は
    進み具合を書くたびに時刻を新しくするので，遅い回線の長いダウンロードの途中で取られない）．取れなければ None"""
    p = os.path.join(root, "state", "download", "engines.lock")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w") as f:
                json.dump({"pid": os.getpid(), "at": time.time()}, f)
            return p
        except FileExistsError:
            try:
                j = read_json(p)
                stale = time.time() - os.path.getmtime(p) > LOCK_STALE_S or not _pid_alive(int(j.get("pid") or -1))
            except (OSError, ValueError, TypeError):
                stale = True
            if not stale:
                return None
            try:
                os.remove(p)
            except OSError:
                return None
    return None


def run_installer(root, part, manifest_path, home=None, remove=False, move_to=None):
    """配布の道具の engines を流す（入れた先の部品 pack の物）．終わりの番号と出した文．remove: 入れずに消す（一覧は渡さない）"""
    if IS_WIN:
        tool = os.path.join(root, "app", "pack", "installer.ps1")
        cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", tool, "engines", "-AppDir", root]
        cmd += ["-MoveTo", move_to] if move_to else ["-Engines", part] + (["-Remove"] if remove else ["-Source", manifest_path])     # P3b: -MoveTo＝置き場を移す
        if home:
            cmd += ["-SyncHome", home]
    else:
        tool = os.path.join(root, "app", "pack", "setup.sh")
        cmd = ["sh", tool, "engines", "--app-dir", root]
        cmd += ["--move-to", move_to] if move_to else ["--engines", part] + (["--remove"] if remove else ["--source", manifest_path])
        if home:
            cmd += ["--sync-home", home]
    if not os.path.isfile(tool):
        return 6, f"no installer: {tool}"
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=3600, stdin=subprocess.DEVNULL, creationflags=0x08000000 if IS_WIN else 0)
    except (OSError, subprocess.SubprocessError) as e:
        return 6, str(e)
    out = r.stdout or b""
    try:
        text = out.decode("utf-8")
    except UnicodeDecodeError:
        text = out.decode("cp932" if IS_WIN else "utf-8", "replace")
    return r.returncode, text[-2000:]


def keep_fresh(lock, every=30.0):
    """配布の道具を待つ間も札の時刻を新しくする糸（エンジン 2 の p1b-b の小 1: 配布の道具に取らせる道は遅い回線で 10 分を超えうる）．止める関数を返す"""
    done = threading.Event()

    def loop():
        while not done.wait(every):
            touch_lock(lock)
    threading.Thread(target=loop, daemon=True).start()
    return done.set


def install(root, part, from_zip=None, status_path=None, home=None, runner=run_installer, fetcher=fetch, places=None, repair=False, stop_file=None, moving=None):
    """1 つ入れる．{ok, part, result} か {ok: False, part, kind, error}．kind: not_installed・no_manifest・unknown_part・busy・disk・download・
    sha256・running・refused・failed．repair: 「もう入っている」の近道を通らずに配布の道具に渡す（欠けたファイルを直す）．
    1 バイトも落とせなかった時（証明書・つながり）は，zip を置かずに配布の道具に渡す: 配布の道具は自分でこの版の置き場から取り，大きさと
    sha256 を照らす（Windows は OS の TLS，Linux は curl・wget・gh．進み具合は出ない）．result に by: "installer" と付く．途中で切れた時
    （.part がある）は回さずに download で終わる（次の回が続きから取る）"""
    st = read_state(root)
    if not st:
        return {"ok": False, "part": part, "kind": "not_installed", "error": f"Sync-Strata is not installed here: {root}"}
    # APP-P0-08: Option-1 Vulkan binaries are bundled inside <root>/app/engine/vulkan/ (not separate manifest zips).
    # Short-circuit cleanly as "already" (rc=0) instead of failing with exit 5 unknown_part.
    if (part == "engine-vulkan" or str(part or "").startswith("engine-vulkan-")) and not from_zip:
        vk_exe = bundled_vulkan_exe(root, part)
        if vk_exe:
            rel = str(st.get("release") or "0.3.0")
            if status_path:
                Status(status_path, part).set(state="done", done_bytes=0, total_bytes=0)
            return {"ok": True, "part": part, "result": "already", "bundled": True, "version": rel, "exe": vk_exe}
    m, mpath = manifest(root, st, places=places, fetcher=fetcher)
    if not m:
        return {"ok": False, "part": part, "kind": "no_manifest", "error": mpath}
    c = next((x for x in m.get("components") or [] if x.get("id") == part and x.get("variant")), None)
    if not c:
        return {"ok": False, "part": part, "kind": "unknown_part", "error": f"not a GPU engine of release {m.get('release')}: {part}"}
    rec = (st.get("components") or {}).get(part) or {}
    if installed(root, st, c) and rec.get("version") == c.get("version") and rec.get("files_sha256") == c.get("files_sha256") and not from_zip and not repair:
        return {"ok": True, "part": part, "result": "already", "version": c.get("version")}
    lock = take_lock(root)
    if not lock:
        return {"ok": False, "part": part, "kind": "busy", "error": "another engine is being installed"}
    # P3b-l（表 3-4）: 自分の鍵を取った後に，データの置き場の移動の日誌をもう 1 回読む（移動は「日誌を書く → この鍵を読む」．どちらの順で
    # 重なっても片方が相手を見る）．moving: 済んでいない移動があれば真を返す関数（main が渡す）
    if moving and moving():
        try:
            os.remove(lock)
        except OSError:
            pass
        return {"ok": False, "part": part, "kind": "moving", "error": "a move of the data location is unfinished"}
    S = Status(status_path, part, lock)
    by = "launcher"
    stop = (lambda: os.path.exists(stop_file)) if stop_file else None
    try:
        size, want = int(c.get("size") or 0), str(c.get("sha256") or "")
        dl = os.path.join(root, "state", "download")
        zp = os.path.join(dl, os.path.basename(str(c.get("archive") or "")))
        ok_here = os.path.isfile(zp) and os.path.getsize(zp) == size
        # P3b-l（エンジン 2 の 14:17 の低 2）: zip は入れた先（state/download）のドライブ，展開（.stage）と入れた後の物はエンジンの置き場の
        # ドライブ．同じドライブなら足して 1 回，別なら別々に比べる（足りない方を where で返す）
        edir = _places(root, st)[0]
        need_zip, need_inst = (0 if ok_here else size), int(c.get("installed_bytes") or 0) + MARGIN
        free = shutil.disk_usage(root).free
        if _same_drive(edir, root):
            short = ("app", free, need_zip + need_inst) if free < need_zip + need_inst else None
        else:
            efree = shutil.disk_usage(_existing(edir)).free
            short = ("app", free, need_zip) if free < need_zip else ("engines", efree, need_inst) if efree < need_inst else None
        if short:
            S.set(state="error", error="disk")
            return {"ok": False, "part": part, "kind": "disk", "error": f"free {short[1]} < needed {short[2]} ({short[0]})", "free_bytes": short[1], "need_bytes": short[2],
                    "where": short[0], "dir": root if short[0] == "app" else edir}
        if from_zip:
            S.set(state="verifying", mode="file")
            if os.path.getsize(from_zip) != size or sha256_file(from_zip) != want:
                S.set(state="error", error="sha256")
                return {"ok": False, "part": part, "kind": "sha256", "error": "the file is not this release's part (size or sha256)"}
            if os.path.normcase(os.path.abspath(from_zip)) != os.path.normcase(os.path.abspath(zp)):
                os.makedirs(dl, exist_ok=True)
                shutil.copyfile(from_zip, zp)
        else:
            if ok_here and sha256_file(zp) != want:            # 大きさは合うのに中身が違う控え: 捨てて取り直す
                os.remove(zp)
                ok_here = False
            if not ok_here:
                S.bytes(0, size)
                whys = []
                have0 = os.path.getsize(zp + ".part") if os.path.isfile(zp + ".part") else 0
                for place in (places if places is not None else release_places(st, m)):
                    name = os.path.basename(zp)
                    try:
                        if _is_url(place):
                            if stop:
                                fetcher(place.rstrip("/") + "/" + name, zp, progress=lambda d: S.bytes(d, size), total=size, stop=stop)
                            else:
                                fetcher(place.rstrip("/") + "/" + name, zp, progress=lambda d: S.bytes(d, size), total=size)
                        else:
                            src = next((s for s in (os.path.join(place, "components", name), os.path.join(place, name)) if os.path.isfile(s)), None)
                            if not src:
                                continue
                            shutil.copyfile(src, zp)
                        break
                    except OSError as e:
                        whys.append(str(e)[:160])
                if not os.path.isfile(zp):
                    # この回に 1 バイトでも増えた時は，配布の道具に回さない（次の回が続きから取る．配布の道具は最初から取り直す）．
                    # 前の回の .part が残っているだけで 1 バイトも増えない PC は回す（エンジン 2 の p1b-b の小 2: 同じ所で止まり続けない）
                    got_some = (os.path.getsize(zp + ".part") if os.path.isfile(zp + ".part") else 0) > have0
                    if got_some or not any(_is_url(p) for p in (places if places is not None else release_places(st, m))):
                        S.set(state="error", error="download")
                        return {"ok": False, "part": part, "kind": "download", "error": "; ".join(whys) or "no place to download from"}
                    by = "installer"                   # 落とせなかった: 配布の道具に取らせる（下）
                    download_why = "; ".join(whys)
            if by == "launcher":
                S.set(state="verifying", done_bytes=size, total_bytes=size)
            if by == "launcher" and (os.path.getsize(zp) != size or sha256_file(zp) != want):
                os.remove(zp)
                S.set(state="error", error="sha256")
                return {"ok": False, "part": part, "kind": "sha256", "error": "the downloaded file is not this release's part (size or sha256); it was removed"}
        if stop and stop():
            raise Stopped()
        S.set(state="installing", by=by)
        fresh_off = keep_fresh(lock)
        try:
            rc, text = runner(root, part, mpath, home)
        finally:
            fresh_off()
        if rc == 0:
            S.set(state="done")
            return {"ok": True, "part": part, "result": "installed", "version": c.get("version"), "by": by}
        kind = {5: "refused", 7: "running", 9: "busy"}.get(rc, "failed")      # 9: 配布の道具の鍵をほかの流れが持っている
        if by == "installer" and kind in ("refused", "failed"):
            S.set(state="error", error="download")
            return {"ok": False, "part": part, "kind": "download", "error": (download_why + " | installer: " + text[-300:])[-900:], "rc": rc}
        if rc == 5 and os.path.isfile(zp):
            os.remove(zp)
        S.set(state="error", error=kind)
        return {"ok": False, "part": part, "kind": kind, "error": text[-600:], "rc": rc}
    except Stopped:
        S.d.update(state="stopped", speed_bps=None, eta_s=None)
        S.set()
        return {"ok": False, "part": part, "kind": "stopped", "error": "stopped"}
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


def remove_plan(root, part, models=None, kind=None):
    """消す計画: {ok, part, installed, bytes, models_here, blockers}．blockers: unknown（GPU 別のエンジンの名前でない）・not_installed・
    needed（その形のモデルが手元にある・落としている最中・待ち行列にある）．動いているかは配布の道具が見る（その部品の exe のプロセス）"""
    st = read_state(root)
    if not st:
        return {"ok": False, "part": part, "installed": False, "bytes": 0, "models_here": [], "blockers": ["not_installed"]}
    if not re.fullmatch(r"engine-[A-Za-z0-9._-]+", part or ""):
        return {"ok": False, "part": part, "installed": False, "bytes": 0, "models_here": [], "blockers": ["unknown"]}
    d = part_dir(root, st, part)      # P3b: 記録の指す置き場
    inst = bool((st.get("components") or {}).get(part)) or os.path.isdir(d)
    size = _tree_bytes(d)
    # その形のモデル（そろっている物）が手元にあるか
    models = catalog_models() if models is None else models
    kind = pc_kind() if kind is None else kind
    sh = None
    if kind:      # この PC の種類の部品だけが，この PC のモデルに使われる
        if part == f"engine-{kind}":
            sh = "flash_next"
        elif part.startswith(f"engine-{kind}-"):
            sh = part[len(f"engine-{kind}-"):]
    else:         # GPU を調べられない時は，名前の後ろがモデルの形と合うかで見る（消さない側に倒す）
        shapes = sorted({x["shape"] for x in models if x["shape"] != "flash_next"}, key=len, reverse=True)
        sh = next((x for x in shapes if part.endswith("-" + x)), "flash_next")
    # P2-b（エンジン 2 の p2b の低 1）: そろっているモデルだけでなく，一部が手元にある・落としている最中・待ち行列のモデルも「使っている」
    here = [x["id"] for x in models if sh and x["shape"] == sh and not x["pending"] and (x["complete"] or x.get("here") or x.get("coming"))]
    bl = ([] if inst else ["not_installed"]) + (["needed"] if here else [])
    return {"ok": not bl, "part": part, "installed": inst, "bytes": size, "models_here": here, "blockers": bl}


def remove(root, part, force=False, home=None, runner=run_installer, models=None, kind=None):
    """1 つ消す．{ok, part, result: removed|not_installed} か {ok: False, part, kind, error}．kind: needed・unknown_part・running・busy・failed"""
    p = remove_plan(root, part, models=models, kind=kind)
    if "unknown" in p["blockers"]:
        return {"ok": False, "part": part, "kind": "unknown_part", "error": f"not a GPU engine part: {part}"}
    if "not_installed" in p["blockers"]:
        return {"ok": True, "part": part, "result": "not_installed"}
    if "needed" in p["blockers"] and not force:
        return {"ok": False, "part": part, "kind": "needed", "error": "models on this PC use it: " + ", ".join(p["models_here"]), "models_here": p["models_here"]}
    rc, text = runner(root, part, None, home, remove=True)
    if rc == 0:
        return {"ok": True, "part": part, "result": "removed", "bytes": p["bytes"]}
    kind_ = {5: "refused", 7: "running", 9: "busy"}.get(rc, "failed")
    return {"ok": False, "part": part, "kind": kind_, "error": text[-600:], "rc": rc}


EXIT = {"needed": 5, "refused": 5, "sha256": 5, "unknown_part": 5, "no_manifest": 5, "running": 7, "busy": 9, "not_installed": 2, "stopped": 3, "moving": 5}


def lock_alive(root):
    """エンジンを入れている最中か（state/download/engines.lock の持ち主が生きていて，札が古くない）．sync_move が「途中」と読む"""
    p = os.path.join(root, "state", "download", "engines.lock")
    try:
        j = read_json(p)
        return time.time() - os.path.getmtime(p) <= LOCK_STALE_S and _pid_alive(int(j.get("pid") or -1))
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def move_to(root, target, home=None, runner=run_installer, moving=None, mark=None, starting=None):
    """12/19 エンジン 3（0.3.0 P3b．design-0300\\move-engines-lock-order-e3.md）: エンジンの置き場を target（エンジンのフォルダーそのもの．入れた先の
    app を指すと入れた先に戻す）に移す．移すのは配布の道具（engines -MoveTo．自分の鍵の中で）．{ok, result: moved|already, dir} か
    {ok: False, kind, error}．kind: busy（エンジンを入れている最中・配布の道具の鍵が取れない）・moving（データの置き場の移動が済んでいない）・
    running・refused（移す先の形・空き・同じ名前のフォルダー）・failed．
    取る順: 自分の鍵（engines.lock）→ moving() をもう 1 回 → mark（起動を断る印）→ starting()（起動の印を読む）→ 配布の道具の鍵．
    moving: 済んでいない移動があれば真を返す関数（データの置き場の移動の中から呼ぶ時は渡さない）．mark: (書く, 消す) の関数の組．
    starting: 起動の途中（run/starting.json の持ち主が生きている）なら真を返す関数．起動は「起動の印を書く → この印を読む」なので，こちらは
    「この印を書く → 起動の印を読む」（エンジン 2 の 15:05 の低 1．配布の道具は，エンジンのプロセスがまだ無い起動の途中を見られない）"""
    st = read_state(root)
    if not st:
        return {"ok": False, "kind": "not_installed", "error": f"Sync-Strata is not installed here: {root}"}
    target = os.path.abspath(target)
    cur = places(root, st)
    if not isinstance(st.get("engines_move"), dict) and os.path.normcase(cur[0]) == os.path.normcase(target):
        return {"ok": True, "result": "already", "dir": cur[0]}
    lock = take_lock(root)
    if not lock:
        return {"ok": False, "kind": "busy", "error": "an engine is being installed"}
    try:
        if moving and moving():
            return {"ok": False, "kind": "moving", "error": "a move of the data location is unfinished"}
        if mark:
            mark[0]()
        if starting and starting():
            if mark:
                mark[1]()
            return {"ok": False, "kind": "running", "error": "an engine is being started"}
        fresh_off = keep_fresh(lock)
        try:
            rc, text = runner(root, None, None, home, move_to=target)
        finally:
            fresh_off()
            if mark:
                mark[1]()
        if rc == 0:
            return {"ok": True, "result": "moved", "dir": places(root)[0]}
        return {"ok": False, "kind": {5: "refused", 7: "running", 9: "busy"}.get(rc, "failed"), "error": text[-600:], "rc": rc}
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


class Place:
    """データの置き場の移動（sync_move）が使う，エンジンの置き場: info() と move(エンジンのフォルダー)"""

    def __init__(self, root, home=None, runner=run_installer, mark=None):
        self.root, self.home, self.runner, self.mark = root, home, runner, mark

    def info(self):
        return where(self.root)

    def move(self, target):
        return move_to(self.root, target, home=self.home, runner=self.runner, mark=self.mark)


def _moving_fn():
    """データの置き場の移動が済んでいないかを答える関数（この SYNC_HOME の日誌．起動の道具の外から使われた時は None）"""
    try:
        import sync_home as H
        import sync_move
        sd, rd = os.path.dirname(H.path("models-state", "x")), os.path.dirname(H.path("run", "x"))
        return lambda: bool(sync_move.why_not("write", sd, rd, H._proc_created))
    except Exception:      # noqa: BLE001
        return None


def main(argv):
    js = "--json" in argv
    argv = [a for a in argv if a != "--json"]
    sub = argv[0] if argv else "list"

    def out(d, text):
        print(json.dumps(d, ensure_ascii=False) if js else text)

    root = install_root(argv)
    if not root:
        out({"ok": False, "kind": "not_installed", "error": "not an installed Sync-Strata"},
            "入れた先の並びではありません（配布物を setup で入れた先で使う命令です．--root <入れた先> でも指せます）")
        return 2
    st = read_state(root)
    if not st:
        out({"ok": False, "kind": "not_installed", "error": root}, f"Sync-Strata の記録（state/state.json）がありません: {root}")
        return 2
    if sub == "list":
        m, why = manifest(root, st)
        if not m:
            out({"ok": False, "kind": "no_manifest", "error": why}, f"この版（{st.get('release')}）の部品の一覧を取れませんでした: {why}")
            return 5
        kind = pc_kind()
        rows = view(root, st, m, kind)
        if js:
            print(json.dumps({"ok": True, "release": st.get("release"), "kind": kind, "engines": rows, "place": where(root, st)}, ensure_ascii=False))     # P3b: 置き場と 2 つのドライブの空き
            return 0
        print(f"版 {st.get('release')}．この PC の GPU のエンジンの種類: {kind or '（合う物が無い）'}")
        for r in rows:
            if not (r["this_pc"] or r["installed"]):
                continue
            mark = "入っている" if r["installed"] else "入れる必要がある" if r["needed"] else "入っていない"
            other = "" if r["this_pc"] else "（この PC の GPU では使わない）"
            print(f"  {r['id']:28s} {mark}{other}  ダウンロード {r['download_bytes'] / 2**20:,.0f} MB・入れた後 {r['installed_bytes'] / 2**20:,.0f} MB"
                  f"  使うモデル: {'・'.join(r['models']) or '—'}")
        print("入れる: sync engines install <部品の名前>  か  sync engines install --model <モデルの id>")
        return 0
    if sub == "install":
        part = next((a for a in argv[1:] if not a.startswith("--") and a not in (_opt(argv, "--from"), _opt(argv, "--status"), _opt(argv, "--root"), _opt(argv, "--stop-file"),
                                                                                   _opt(argv, "--model"))), None)
        mid = _opt(argv, "--model")
        if mid and not part:
            row = next((x for x in catalog_models() if x["id"] == mid), None)
            k = pc_kind()
            ek = (row or {}).get("engine_kinds") or []
            if row and ek and k and k not in ek:
                out({"ok": False, "kind": "unsupported_gpu", "error": f"model {mid} requires GPU engine in {ek}, got {k}"},
                    f"モデル {mid} はこの PC の GPU（{k}）に対応していません（対応: {', '.join(ek)}）")
                return 5
            part = part_for(k, row["shape"]) if row else None
            if not part:
                out({"ok": False, "kind": "unknown_part", "error": f"no engine for the model {mid} on this PC"},
                    f"モデル {mid} に合うエンジンが決まりません（一覧に無いモデルか，この PC の GPU に合うエンジンがありません）")
                return 5
        if not part:
            print("使い方: sync engines install <部品の名前> | --model <モデルの id> [--json] [--from <zip>]")
            return 2
        home = None
        try:
            import sync_home as H
            home = H.home()
        except Exception:      # noqa: BLE001
            pass
        r = install(root, part, from_zip=_opt(argv, "--from"), status_path=_opt(argv, "--status"), home=home, repair="--repair" in argv,
                    stop_file=_opt(argv, "--stop-file"), moving=_moving_fn())
        if js:
            print(json.dumps(r, ensure_ascii=False))
        elif r["ok"]:
            print(f"{part}: {'もう入っています' if r['result'] == 'already' else '入れました'}（{r.get('version')}）")
        else:
            words = {"busy": "ほかの入れ替え（更新・別のエンジン）の途中です．終わってからもう一度流してください", "disk": "空きが足りません", "moving": "データの置き場を移しています（終わってから）", "download": "ダウンロードできませんでした",
                     "sha256": "落とした物がこの版の部品と違いました（消しました．もう一度流してください）", "running": "そのエンジンが動いています（止めてから流してください）",
                     "unknown_part": "この版の GPU 別のエンジンではありません", "no_manifest": "この版の部品の一覧を取れませんでした",
                     "refused": "配布の道具が断りました", "failed": "入れられませんでした", "stopped": "止めました（次の回が続きから取ります）"}
            print(f"{part}: {words.get(r['kind'], r['kind'])}\n  {r.get('error', '')}", file=sys.stderr)
        return 0 if r["ok"] else EXIT.get(r["kind"], 6)
    if sub == "rm":
        part = next((a for a in argv[1:] if not a.startswith("--") and a != _opt(argv, "--root")), None)
        if not part:
            print("使い方: sync engines rm <部品の名前> [--yes] [--force] [--json]")
            return 2
        home = None
        try:
            import sync_home as H
            home = H.home()
        except Exception:      # noqa: BLE001
            pass
        plan = remove_plan(root, part)
        if "--yes" not in argv:
            if js:
                print(json.dumps({"ok": plan["ok"] or ("--force" in argv and plan["blockers"] == ["needed"]), "applied": False, "plan": plan}, ensure_ascii=False))
            else:
                print(f"{part}: {'入っています' if plan['installed'] else '入っていません'}（{plan['bytes'] / 2**20:,.0f} MB）")
                if plan["models_here"]:
                    print(f"  手元のモデルが使っています: {'・'.join(plan['models_here'])}（消すと，そのモデルは起動できません．それでも消すなら --force）")
                print("消すには --yes を付けてください．")
            return 0
        r = remove(root, part, force="--force" in argv, home=home)
        if js:
            print(json.dumps(r, ensure_ascii=False))
        elif r["ok"]:
            print(f"{part}: {'消しました' if r['result'] == 'removed' else '入っていません'}")
        else:
            words = {"needed": "手元のモデルが使っています（--force で消せます）", "running": "そのエンジンが動いています（止めてから流してください）",
                     "busy": "ほかの入れ替え（更新・別のエンジン）の途中です", "unknown_part": "GPU 別のエンジンの部品の名前ではありません",
                     "refused": "配布の道具が断りました", "failed": "消せませんでした"}
            print(f"{part}: {words.get(r['kind'], r['kind'])}\n  {r.get('error', '')}", file=sys.stderr)
        return 0 if r["ok"] else EXIT.get(r["kind"], 6)
    if sub == "where":      # 12/19 エンジン 3（0.3.0 P3b）: エンジンの置き場
        w = where(root, st)
        out(dict(w, ok=True), f"エンジンの置き場: {w['dir']}{'（アプリを入れた先）' if w['in_app'] else ''}  {w['count']} 個 {w['bytes'] / 2**20:,.0f} MB"
            + (f"\n配布の道具の移動が途中です（{w['moving']}）．sync engines move をもう一度流すと終わります" if w["moving"] else ""))
        return 0
    if sub == "move":       # エンジンだけを <データの置き場>\engines へ（--app: アプリを入れた先に戻す）．データの置き場の移動のやり直しの口でもある
        dest = next((a for a in argv[1:] if not a.startswith("--") and a != _opt(argv, "--root")), None)
        if "--app" in argv:
            target = os.path.join(root, "app")
        elif dest:
            target = os.path.join(os.path.abspath(dest), "engines")
        else:
            print("使い方: sync engines move <データの置き場> | --app [--json]")
            return 2
        home, mark, starting = None, None, None
        try:
            import sync_home as H
            import sync_move
            home = H.home()
            _mp = os.path.join(os.path.dirname(H.path("models-state", "x")), "engines-moving.json")
            mark = (lambda: sync_move.write_mark(_mp, H._proc_created), lambda: sync_move.clear_mark(_mp))
            starting = lambda: sync_move.mark_alive(H.path("run", "starting.json"), H._proc_created)      # noqa: E731
        except Exception:      # noqa: BLE001
            pass
        r = move_to(root, target, home=home, moving=_moving_fn(), mark=mark, starting=starting)
        if js:
            print(json.dumps(r, ensure_ascii=False))
        elif r["ok"]:
            print(f"エンジンの置き場: {r['dir']}（{'もうそこにあります' if r['result'] == 'already' else '移しました'}）")
        else:
            words = {"busy": "ほかの入れ替え（更新・エンジンの入れ）の途中です．終わってからもう一度流してください", "moving": "データの置き場を移しています（終わってから）",
                     "running": "エンジンが動いているか，起動の途中です（止めてから流してください）", "refused": "配布の道具が断りました", "failed": "移せませんでした"}
            print(f"{words.get(r['kind'], r['kind'])}\n  {r.get('error', '')}", file=sys.stderr)
        return 0 if r["ok"] else EXIT.get(r["kind"], 6)
    print("使い方: sync engines list [--json]  ／  sync engines install <部品の名前> | --model <モデルの id> [--json] [--from <zip>]  ／  sync engines rm <部品の名前> [--yes]"
          "  ／  sync engines where [--json]  ／  sync engines move <データの置き場> | --app")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
