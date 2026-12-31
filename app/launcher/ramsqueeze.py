#!/usr/bin/env python3
"""起動のときに 1 回だけ，ほかのアプリの使う RAM を E: などのページファイルへ追い出して，専門家に回せる空き RAM を増やす（11/16 係 S4）．
アプリは閉じない．管理者の権限は要らない．設定 ram_squeeze が auto（既定）のときだけ．

Windows（作者の日常の squeeze_ram.py の考え方を移した物）:
  段 1  同じユーザー・同じ画面のプロセスの作業中の量を EmptyWorkingSet で下げる（除外: 下の EXCLUDE_*）．
  段 2  この処理が RAM を「ロック」して（working-set の最小＋VirtualLock），空きを使い切らせ，Windows にほかのアプリのページを
        ページファイルへ書き出させる．目標まで下がるか，1 区切りが遅いか，時間切れで，全部いっぺんに手放す．
        （段 2 は Windows が選ぶので，特定のプロセスを避けられない．触られたページは使うときに戻る）
  管理者でないと待機中のメモリ（standby）は捨てられない．ここでは捨てない（待機中の分は元から「空き」に数えられる）．
Linux: 空きにはファイルのキャッシュも入っている．drop_caches は root だけなので，書けるときだけ書く（普通は何もしない）．

0.2.2（12/17 本人の決め）: 段 2 は「段 2 の安全版」（下の節）に替えた．起動器が枠を決めた後，専門家がファイルに残る時だけ，
  足りない分だけ押し出し，Windows の核のページの常駐を見張る．run() の中の前の段 2 は SYNC_RAM_SQUEEZE_STAGE2=legacy の時だけ
  （0.2.1 のリリースノートが勧めていた =1 は，0.2.2 では安全版と同じ扱い．本人 12/17 13:49）．
試し用: 環境変数 SYNC_FAKE_SQUEEZE="前:後"（GiB．例 19.3:27.5）があれば，何も触らずその値を返す．
"""
import os, sys, time, ctypes, json, subprocess

GiB = 1024 ** 3
MiB = 1024 ** 2
IS_WIN = os.name == "nt"

# 段 1 の除外（名前は小文字・.exe なし）．Windows の大事なプロセスと，画面の部品．
EXCLUDE_NAMES = {
    "system", "registry", "smss", "csrss", "wininit", "winlogon", "services", "lsass", "lsm", "svchost", "fontdrvhost", "dwm", "sihost",
    "ctfmon", "audiodg", "explorer", "searchhost", "startmenuexperiencehost", "shellexperiencehost", "textinputhost", "securityhealthsystray",
    "memory compression", "vmmem", "vmmemwsl", "nvcontainer", "nvidia overlay", "strata", "sync", "dsh",
}
# 段 1 の除外（実行ファイルの場所か引数にこの文字が入っているプロセス）: Sync-Strata の入れた先と SYNC_HOME（エンジン・dsh・中継・画面の WebView2）
def _own_markers():
    ms = []
    try:
        import sync_home as H
        ms.append(os.path.abspath(H.home()).lower())
        ms.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))).lower())    # app\launcher の 2 つ上＝入れた先
    except Exception:
        pass
    ms += ["syncstrata", "sync-strata"]
    return [m for m in ms if m]


def mem_gib():
    """(全体, 空き) GiB．空きは OS の「使える」量（Windows は GlobalMemoryStatusEx＝待機中も含む．エンジンの memory guard と同じ見方）"""
    import oscompat
    return oscompat.mem_gib()


# ------------------------------------------------------------------ Windows
# 12/02 案 B（修正対象 3．管理 21:57．本人の試用で見つけた: 日本語の Windows で，21:18 からの起動のすべてで段 1 も段 2 も黙って飛んでいた）:
# Windows PowerShell 5.1 は，出力を管へ書くときコンソールのコードページ（日本語の Windows は CP932）で書く．プロセスのコマンド行に
# 2 バイト目が 0x5C（「\」）の字（表・能・構・ソ・予・申 など）があると，UTF-8 で読んだ JSON に生の「\」が残り，json.loads が
# 「Invalid \escape」で落ちていた．出力を UTF-8（BOM なし）にしてから ConvertTo-Json する（wintune.run_ps と同じ考え）．
# 念のため，それでも JSON にならない時は，コンソールのコードページ（GetOEMCP）でも読み直す
PS_UTF8 = "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);$OutputEncoding=[Console]::OutputEncoding;"


def _ps_json(script, timeout=30):
    """PowerShell の 1 行（ConvertTo-Json で終わる）を流して，その JSON を返す（出力が空なら None）．読めなければ ValueError"""
    raw = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", PS_UTF8 + script], capture_output=True, timeout=timeout,
                         creationflags=0x08000000).stdout
    text = raw.decode("utf-8", "replace").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError as e:
        first = e
    try:
        cp = "cp%d" % ctypes.windll.kernel32.GetOEMCP()
        return json.loads(raw.decode(cp, "replace").strip())
    except (ValueError, LookupError, AttributeError, OSError):
        raise ValueError(f"PowerShell の JSON が読めません（{first}）") from None


def _procs_ps():
    """段 1 の対象の一覧（PowerShell 1 回．名前・場所・引数・session）"""
    ps = ("$ErrorActionPreference='SilentlyContinue';"
          "$me=(Get-Process -Id $PID).SessionId;"
          "Get-CimInstance Win32_Process | Where-Object { $_.SessionId -eq $me } | "
          "ForEach-Object { @{ pid=$_.ProcessId; ppid=$_.ParentProcessId; name=$_.Name; exe=$_.ExecutablePath; cmd=$_.CommandLine; ws=$_.WorkingSetSize } } | ConvertTo-Json -Compress")
    d = _ps_json(ps)
    if d is None:
        return []
    return d if isinstance(d, list) else [d]


def _ancestors(procs, pid):
    by = {p["pid"]: p for p in procs}
    s, cur = set(), pid
    while cur in by and cur not in s:
        s.add(cur)
        cur = by[cur].get("ppid")
    return s


def excluded(p, own_pids, markers):
    """段 1 で触らないプロセスか"""
    name = (p.get("name") or "").lower()
    name = name[:-4] if name.endswith(".exe") else name
    if p["pid"] in own_pids or name in EXCLUDE_NAMES:
        return True
    hay = ((p.get("exe") or "") + " " + (p.get("cmd") or "")).lower()
    return any(m in hay for m in markers)


def trim_working_sets(procs=None, say=None):
    """段 1．戻り値: (触った数, 作業中の量の減り GiB の見込み)"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    psapi.EmptyWorkingSet.argtypes = [ctypes.c_void_p]
    procs = procs if procs is not None else _procs_ps()
    me = os.getpid()
    own = _ancestors(procs, me) | {me}
    markers = _own_markers()
    n, ws = 0, 0
    for p in procs:
        if excluded(p, own, markers):
            continue
        h = k32.OpenProcess(0x0100 | 0x1000, 0, int(p["pid"]))      # PROCESS_SET_QUOTA | PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            continue
        try:
            if psapi.EmptyWorkingSet(h):
                n += 1
                ws += int(p.get("ws") or 0)
        finally:
            k32.CloseHandle(h)
    return n, ws / GiB


class _MS(ctypes.Structure):
    _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong), ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("x", ctypes.c_ulonglong)]


def _ms():
    m = _MS()
    m.l = ctypes.sizeof(_MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m


def lock_squeeze(target_others_gib, time_limit=30.0, slow_s=4.0, chunk_mib=256, hold_s=1.0, say=None):
    """段 2（squeeze_ram.py と同じ）．戻り値: (ロックした GiB, 止まった理由)"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.VirtualAlloc.restype = ctypes.c_void_p
    k32.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong, ctypes.c_ulong]
    k32.VirtualLock.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
    k32.VirtualUnlock.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
    k32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong]
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    k32.SetProcessWorkingSetSizeEx.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_ulong]
    k32.GetProcessWorkingSetSizeEx.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_ulong)]
    proc = k32.GetCurrentProcess()
    # 11/16 エンジン 1 の調べ: 下限を上げたまま残すと，Windows がその分を固定に使える RAM として予約し続け，
    # 起動の道具（エンジンの親として生き続ける）の下でエンジンの固定（埋め込みの表の対応付け）が断られて落ちた．
    # 元の下限・上限を読んでおき，最後に必ず戻す（読めなければ 1 MiB・64 MiB．エンジン 1 が通るのを確かめた値）
    o_mn, o_mx, o_fl = ctypes.c_size_t(0), ctypes.c_size_t(0), ctypes.c_ulong(0)
    if not k32.GetProcessWorkingSetSizeEx(proc, ctypes.byref(o_mn), ctypes.byref(o_mx), ctypes.byref(o_fl)):
        o_mn, o_mx = ctypes.c_size_t(1 * MiB), ctypes.c_size_t(64 * MiB)
    chunk = chunk_mib * MiB
    m0 = _ms()
    total = m0.total
    # コミット（ページファイル＋RAM）の空きを使い切らない: ロックはコミットも食う．4 GiB は残す
    commit_cap = max(0, m0.ap - 4 * GiB)
    want = min(commit_cap, max(0, total - int(target_others_gib * GiB)))
    blocks, locked, why, t0 = [], 0, "最大", time.time()
    try:
        while locked + chunk <= want:
            if time.time() - t0 > time_limit:
                why = "時間切れ"
                break
            if total - locked - _ms().avail <= target_others_gib * GiB:
                why = "目標に届いた"
                break
            tc = time.time()
            if not k32.SetProcessWorkingSetSizeEx(proc, locked + chunk + 256 * MiB, locked + chunk + 512 * MiB, 0):
                why = f"working-set の下限を断られた（{ctypes.get_last_error()}）"
                break
            p = k32.VirtualAlloc(None, chunk, 0x3000, 0x04)
            if not p:
                why = f"VirtualAlloc 失敗（{ctypes.get_last_error()}）"
                break
            blocks.append(p)
            if not k32.VirtualLock(p, chunk):
                why = f"VirtualLock 失敗（{ctypes.get_last_error()}）"
                break
            locked += chunk
            if time.time() - tc > slow_s:
                why = f"1 区切りが {time.time() - tc:.1f} 秒かかった"
                break
        time.sleep(hold_s)
    finally:
        for p in blocks:
            k32.VirtualUnlock(p, chunk)
            k32.VirtualFree(p, 0, 0x8000)
        k32.SetProcessWorkingSetSizeEx(proc, ctypes.c_size_t(-1).value, ctypes.c_size_t(-1).value, 0)
        if not k32.SetProcessWorkingSetSizeEx(proc, o_mn.value, o_mx.value, 0):     # 下限を元に戻す（11/16 の直し）
            k32.SetProcessWorkingSetSizeEx(proc, 1 * MiB, 64 * MiB, 0)
    return locked / GiB, why


# ------------------------------------------------------------------ 0.2.2 段 2 の安全版（Windows）
# 12/17 本人の決め（12:01・12:39．管理 12:41）: 段 2 を動かないままにしない（専門家が SSD に残りすぎるので 0.2.2 で直す）．案 1 で進め，2 と 3 は推しの案で．
# 決めた紙: 管理への 12/17 12:06 の報告（エンジン 2 の突き合わせ 12:10 の追記まで）．
# 前の段 2（lock_squeeze．「ほかを 3 GiB まで」押す）は，12/11 06:21 のバグチェック 0xD1 の前に，空きを 10〜436 MB に 13 分置いた．
# 止まりは，rdbss.sys（\\wsl.localhost の道）の追い出しうるコードが IRQL 2 で RAM に無かった形（エンジン 2 の crash-1211-e2.md）．安全版の形:
#  1. 起動器が枠を決めた後，専門家がファイルに残る時だけ流す（sync_launch.stage2_after_choose）．目標は「ほか（全体 − 固定 − 空き）を，
#     足りない分＋0.5 GiB だけ減らす」．固定の量そのものではない（固定はまず待機中のページから取られる）
#  2. 核の見張り: System Driver Resident Bytes と System Code Resident Bytes を別々に（PDH．管理者は要らない），区切りごとと待つ間と
#     手放した後に読む．始めより SYNC_RAM_SQUEEZE_KERNEL_DROP_KIB（既定 0＝少しでも）を超えて減ったら，すぐ全部手放し，次からの起動では
#     段 2 を流さない（STAGE2_OFF_NAME の印．外れたページは触られるまで戻らないので，止めてもその回の危うさは残る．エンジン 2 12:10）．
#     見張りが読めない PC では段 2 を流さない．Pool Paged Resident は普段から数十 MB 揺れるので見張りに使わない（エンジン 2 12:10）
#  3. 床: 1 区切りを固定すると空きが SYNC_RAM_SQUEEZE_FLOOR_GIB を割る所で止める．既定 8（一番高い所．測りで 8→6→4→3→2 と下げて決める）
#  4. 区切り 64 MiB・1 区切り 1 秒・中の時間切れ 15 秒．子のプロセスで流し，起動器が 20 秒で殺す（殺せばロックは OS が返す．
#     前の段 2 は区切りの間でしか時間を見ず，12/11 は約 13 分続いた）．殺した時・見張りが読めなくなった時・子が落ちた時も，次から流さない
#  5. 戻し口: SYNC_RAM_SQUEEZE_STAGE2=0 で流さない．=legacy は前の段 2（run の中）．=1 は 0.2.1 のリリースノートが勧めていた値なので，
#     0.2.2 では前の段 2 に結ばず，安全版と同じ扱い（設定したままの人に前の段 2 を流し続けないため．本人 12/17 13:49）
STAGE1_SETTLE_S = 2.0           # 12/18（総点検．エンジン 2 の中 1）: 2 のまま．枠は直後の PC の調べの最初の空きの読みで決まり，段 1 の後の空きは 2〜3 秒で戻る（段 0）
STAGE2_DEFAULT = "safe"          # 12/18（総点検の F5）: 環境変数が無い時の段 2．"safe"（入）か "off"（切）．測りの後に決める
STAGE2_FLOOR_GIB = 2.5      # 0.3.0 Patch Set 30: fallback when total_ram unknown (was 4.0)
STAGE2_FLOOR_MIN_GIB = 2.0  # 16/24 GiB PC -> 2.0 GiB (5-200x above 12/11 10-436 MiB crash)
STAGE2_FLOOR_MAX_GIB = 2.5  # 48/64 GiB+ PC -> 2.5 GiB; 32 GiB -> 2.08 GiB (reaches strong Windows page-out)
STAGE2_FLOOR_SETTLE_S = 0.6 # wait at floor for Windows Balance Set Manager / Modified Page Writer
STAGE2_FLOOR_SETTLE_MAX = 5 # bounded settle waves (<=3.0s total settling, always inside inner_s=15s)
STAGE2_KERNEL_DROP_MIN_BYTES = 2 * MiB    # ignore normal OS background driver jitter (< 2 MiB)
STAGE2_KERNEL_DROP_FRAC      = 0.05       # 5% of counter baseline
STAGE2_KERNEL_DROP_MAX_FRAC  = 0.15       # never allow > 15% loss of small counters (e.g. System Code ~12 MiB -> 1.77 MiB cap)
STAGE2_OFF_SCHEMA_VERSION    = 2
STAGE2_MIN_NEED_GIB = 0.0       # 12/18（総点検の F2．エンジン 2 の小 1）: 足りない分がこれより小さい時は段 2 を流さない（SYNC_RAM_SQUEEZE_STAGE2_MIN_GIB）．既定 0＝下限なし．測りの後に決める
STAGE2_EXTRA_GIB = 0.5
STAGE2_CHUNK_MIB = 64
STAGE2_CHUNK_S = 1.0
STAGE2_INNER_S = 15.0
STAGE2_HARD_S = 20.0
STAGE2_KILL_WAIT_S = 40.0          # 殺した後に子の終わりを待つ上限（エンジン 2 12:58 の低 1．過ぎても生きていれば起動器が枠を下げる）
STAGE2_HOLD_S = 1.0
STAGE2_OFF_NAME = "ramsqueeze-stage2-off.json"
KERNEL_COUNTERS = (r"\Memory\System Driver Resident Bytes", r"\Memory\System Code Resident Bytes")


def stage2_mode():
    """SYNC_RAM_SQUEEZE_STAGE2: "legacy"＝前の段 2／"0"＝流さない（off）／"1"・"safe"＝安全版（safe）／ほか（既定）＝STAGE2_DEFAULT．
    大文字・小文字は問わない．"1" は 0.2.1 のリリースノートが「以前の追い出しに戻る」として勧めていた値．設定したままの人に前の段 2 を
    流し続けないよう，0.2.2 では前の段 2 に結ばない（本人 12/17 13:49）．既定を "off" にして出す時も，"1"・"safe" で安全版を選べる
    （12/18 総点検の F5）"""
    v = os.environ.get("SYNC_RAM_SQUEEZE_STAGE2", "").strip().lower()
    if v == "legacy":
        return "legacy"
    if v == "0":
        return "off"
    if v in ("1", "safe"):
        return "safe"
    return "off" if STAGE2_DEFAULT == "off" else "safe"


def stage2_floor_gib(total_ram_gib=None):
    """Hardware-derived safe Stage 2 floor: clamp(total_ram * 0.065, 2.0, 2.5) GiB (env override wins)."""
    env = os.environ.get("SYNC_RAM_SQUEEZE_FLOOR_GIB", "").strip()
    if env:
        try:
            return float(env)
        except ValueError:
            pass
    t = float(total_ram_gib or 0.0)
    if t > 0:
        return round(min(STAGE2_FLOOR_MAX_GIB, max(STAGE2_FLOOR_MIN_GIB, t * 0.065)), 2)
    return STAGE2_FLOOR_GIB


def _env_float(name, default):
    v = os.environ.get(name, "").strip()
    try:
        return float(v) if v else default
    except ValueError:
        return default


def commit_free_gib():
    """コミット（RAM＋ページファイル）の空き GiB（Windows．読めなければ None）"""
    if not IS_WIN:
        return None
    try:
        return _ms().ap / GiB
    except Exception:
        return None


class _PdhValue(ctypes.Structure):
    _fields_ = [("CStatus", ctypes.c_ulong), ("large", ctypes.c_longlong)]      # PDH_FMT_COUNTERVALUE（値は 8 バイト目から）


class KernelGuard:
    """核の追い出しうる物の常駐の量（PDH．管理者は要らない）．read() は KERNEL_COUNTERS の順のバイトの組．開けない・読めない時は OSError"""

    def __init__(self, paths=KERNEL_COUNTERS):
        P = self.pdh = ctypes.WinDLL("pdh")
        for f in (P.PdhOpenQueryW, P.PdhAddEnglishCounterW, P.PdhCollectQueryData, P.PdhGetFormattedCounterValue, P.PdhCloseQuery):
            f.restype = ctypes.c_ulong
        P.PdhOpenQueryW.argtypes = [ctypes.c_wchar_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
        P.PdhAddEnglishCounterW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
        P.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
        P.PdhGetFormattedCounterValue.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(_PdhValue)]
        P.PdhCloseQuery.argtypes = [ctypes.c_void_p]
        self.q = ctypes.c_void_p()
        st = P.PdhOpenQueryW(None, 0, ctypes.byref(self.q))
        if st:
            raise OSError(f"PdhOpenQuery 0x{st:08x}")
        self.cs = []
        for path in paths:
            c = ctypes.c_void_p()
            st = P.PdhAddEnglishCounterW(self.q, path, 0, ctypes.byref(c))
            if st:
                self.close()
                raise OSError(f"PdhAddEnglishCounter {path} 0x{st:08x}")
            self.cs.append(c)

    def read(self):
        st = self.pdh.PdhCollectQueryData(self.q)
        if st:
            raise OSError(f"PdhCollectQueryData 0x{st:08x}")
        out = []
        for c in self.cs:
            v, t = _PdhValue(), ctypes.c_ulong(0)
            st = self.pdh.PdhGetFormattedCounterValue(c, 0x00000400, ctypes.byref(t), ctypes.byref(v))     # PDH_FMT_LARGE
            if st or v.CStatus > 1:          # PDH_CSTATUS_VALID_DATA 0・PDH_CSTATUS_NEW_DATA 1
                raise OSError(f"PdhGetFormattedCounterValue 0x{st:08x}/{v.CStatus}")
            out.append(int(v.large))
        return tuple(out)

    def close(self):
        if self.q.value:
            self.pdh.PdhCloseQuery(self.q)
            self.q = ctypes.c_void_p()


def kernel_drop_limit(base_bytes):
    """Noise-tolerant proportional kernel guard threshold per counter (ignores <2 MiB driver jitter, protects >=85% System Code)."""
    b = max(0, int(base_bytes))
    if b == 0:
        return STAGE2_KERNEL_DROP_MIN_BYTES
    return min(max(STAGE2_KERNEL_DROP_MIN_BYTES, int(b * STAGE2_KERNEL_DROP_FRAC)),
               max(1 * MiB, int(b * STAGE2_KERNEL_DROP_MAX_FRAC)))


def _dropped(base, cur, drop_bytes=None):
    """核の数えのどれかが，始めから drop_bytes（None なら比例上限 kernel_drop_limit）を超えて減ったか"""
    if drop_bytes is not None:
        return any(b - c > drop_bytes for b, c in zip(base, cur))
    return any(b - c > kernel_drop_limit(b) for b, c in zip(base, cur))


class _Locker:
    """段 2 の子が使う kernel32（試しでは偽物に替える）．lock_squeeze と同じ呼び方"""

    def __init__(self):
        k = self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.VirtualAlloc.restype = ctypes.c_void_p
        k.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong, ctypes.c_ulong]
        k.VirtualLock.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        k.VirtualUnlock.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        k.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_ulong]
        k.GetCurrentProcess.restype = ctypes.c_void_p
        k.SetProcessWorkingSetSizeEx.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_ulong]
        k.GetProcessWorkingSetSizeEx.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_ulong)]
        self.proc = k.GetCurrentProcess()

    def get_ws(self):
        mn, mx, fl = ctypes.c_size_t(0), ctypes.c_size_t(0), ctypes.c_ulong(0)
        if not self.k.GetProcessWorkingSetSizeEx(self.proc, ctypes.byref(mn), ctypes.byref(mx), ctypes.byref(fl)):
            return 1 * MiB, 64 * MiB
        return mn.value, mx.value

    def set_ws(self, mn, mx):
        return bool(self.k.SetProcessWorkingSetSizeEx(self.proc, mn, mx, 0))

    def alloc(self, n):
        return self.k.VirtualAlloc(None, n, 0x3000, 0x04)

    def lock(self, p, n):
        return bool(self.k.VirtualLock(p, n))

    def unlock(self, p, n):
        self.k.VirtualUnlock(p, n)

    def free(self, p):
        self.k.VirtualFree(p, 0, 0x8000)

    def restore(self, mn, mx):       # 11/16 の直しと同じ: 下限を元に戻す（読めなければ 1 MiB・64 MiB）
        self.k.SetProcessWorkingSetSizeEx(self.proc, ctypes.c_size_t(-1).value, ctypes.c_size_t(-1).value, 0)
        if not self.k.SetProcessWorkingSetSizeEx(self.proc, mn, mx, 0):
            self.k.SetProcessWorkingSetSizeEx(self.proc, 1 * MiB, 64 * MiB, 0)

    def last_error(self):
        return ctypes.get_last_error()


def stage2_child(need_gib, floor_gib, drop_bytes=None, chunk_mib=STAGE2_CHUNK_MIB, chunk_s=STAGE2_CHUNK_S, inner_s=STAGE2_INNER_S,
                 hold_s=STAGE2_HOLD_S, ms=None, guard=None, locker=None, clock=time.monotonic, sleep=time.sleep):
    """段 2 の安全版の本体（子のプロセスで流す）．戻り値の辞書: locked_gib・why・reached・tripped（核の数えが減った）・guard_lost（見張りが
    読めなくなった）・chunks・slowest_chunk_s・seconds・avail0_gib・min_avail_gib・avail_after_gib・others0_gib・goal_others_gib・
    kernel_base・kernel_min（・kernel_at_trip）"""
    ms = ms or _ms
    guard = guard or KernelGuard()
    L = locker or _Locker()
    chunk = int(chunk_mib * MiB)
    floor = float(floor_gib) * GiB
    r = {"reached": False, "tripped": False, "guard_lost": False, "chunks": 0, "slowest_chunk_s": 0.0,
         "need_gib": float(need_gib), "floor_gib": float(floor_gib)}
    base = guard.read()
    kmin = list(base)
    m0 = ms()
    total = m0.total
    others0 = total - m0.avail
    goal = others0 - (float(need_gib) + STAGE2_EXTRA_GIB) * GiB
    commit_cap = max(0, m0.ap - 4 * GiB)       # 前の段 2 と同じ: コミットの空きは 4 GiB 残す
    r.update(avail0_gib=round(m0.avail / GiB, 2), others0_gib=round(others0 / GiB, 2), goal_others_gib=round(goal / GiB, 2), kernel_base=list(base))
    min_avail = m0.avail
    blocks, locked, why, t0 = [], 0, "", clock()

    def watch():
        """核の数えを読む．減った・読めない時は r に印を付けて True"""
        try:
            cur = guard.read()
        except OSError as e:
            r["guard_lost"], r["guard_error"] = True, str(e)[:200]
            return True
        for i, c in enumerate(cur):
            kmin[i] = min(kmin[i], c)
        if _dropped(base, cur, drop_bytes):
            r["tripped"], r["kernel_at_trip"] = True, list(cur)
            return True
        return False

    o_mn, o_mx = L.get_ws()
    settle_rounds = 0
    try:
        while True:
            if clock() - t0 > inner_s:
                why = "時間切れ"
                break
            m = ms()
            min_avail = min(min_avail, m.avail)
            if total - locked - m.avail <= goal:
                r["reached"], why = True, "目標に届いた"
                break
            if locked + chunk > commit_cap:
                why = "コミットの空きの残り"
                break
            if m.avail - chunk < floor:
                # 0.3.0 Patch Set 30: at floor, pause briefly (<=0.6s, <=5 waves) while watching KernelGuard so
                # Windows Balance Set Manager / Modified Page Writer flushes pages; continue only if avail >= floor+chunk.
                if locked and settle_rounds < STAGE2_FLOOR_SETTLE_MAX and (clock() - t0) < inner_s:
                    ts = clock()
                    woke = False
                    while (clock() - ts) < STAGE2_FLOOR_SETTLE_S and (clock() - t0) < inner_s:
                        if watch():
                            why = "核の数えが減った" if r["tripped"] else "核の見張りが読めない"
                            woke = True
                            break
                        m = ms()
                        min_avail = min(min_avail, m.avail)
                        if total - locked - m.avail <= goal:
                            r["reached"], why = True, "目標に届いた"
                            woke = True
                            break
                        if m.avail - chunk >= floor:
                            break
                        sleep(0.1)
                    if woke:
                        break
                    m = ms()
                    min_avail = min(min_avail, m.avail)
                    if total - locked - m.avail <= goal:
                        r["reached"], why = True, "目標に届いた"
                        break
                    if m.avail - chunk >= floor and (clock() - t0) <= inner_s:
                        settle_rounds += 1
                        continue
                why = "床"
                break
            if watch():
                why = "核の数えが減った" if r["tripped"] else "核の見張りが読めない"
                break
            tc = clock()
            if not L.set_ws(locked + chunk + 256 * MiB, locked + chunk + 512 * MiB):
                why = f"working-set の下限を断られた（{L.last_error()}）"
                break
            p = L.alloc(chunk)
            if not p:
                why = f"VirtualAlloc 失敗（{L.last_error()}）"
                break
            blocks.append(p)
            if not L.lock(p, chunk):
                why = f"VirtualLock 失敗（{L.last_error()}）"
                break
            locked += chunk
            r["chunks"] += 1
            dt = clock() - tc
            r["slowest_chunk_s"] = round(max(r["slowest_chunk_s"], dt), 3)
            if dt > chunk_s:
                why = f"1 区切りが {dt:.1f} 秒かかった"
                break
        if locked and why in ("目標に届いた", "床"):
            # 前の段 2 と同じく，手放す前に少し待つ（Windows がほかのページを書き出す間）．待つ間も核を見る
            th = clock()
            while clock() - th < hold_s:
                if watch():
                    why += "．待つ間に" + ("核の数えが減った" if r["tripped"] else "核の見張りが読めなくなった")
                    break
                min_avail = min(min_avail, ms().avail)
                sleep(0.1)
    finally:
        for p in blocks:
            L.unlock(p, chunk)
            L.free(p)
        L.restore(o_mn, o_mx)
    m1 = ms()
    if not (r["tripped"] or r["guard_lost"]) and watch():      # 手放した直後にも 1 回（12/11 は空きが戻った後に止まった）
        why += "．手放した後に" + ("核の数えが減った" if r["tripped"] else "核の見張りが読めなくなった")
    r.update(locked_gib=round(locked / GiB, 2), why=why, seconds=round(clock() - t0, 1), min_avail_gib=round(min_avail / GiB, 2),
             avail_after_gib=round(m1.avail / GiB, 2), kernel_min=kmin, settle_rounds=settle_rounds)
    return r


def _spawn_stage2(need_gib, floor_gib, drop_bytes, hard_s, kill_wait_s=STAGE2_KILL_WAIT_S):
    """段 2 を子のプロセス（この台本の --stage2-child）で流し，hard_s 秒で殺す．戻り値 (子の結果の辞書か None, 殺したか,
    殺した後 kill_wait_s 秒待っても生きているか)"""
    import tempfile
    fd, out = tempfile.mkstemp(prefix="sync-sq2-", suffix=".json")
    os.close(fd)
    arg = json.dumps({"need_gib": need_gib, "floor_gib": floor_gib, "drop_bytes": drop_bytes, "out": out})
    here = os.path.dirname(os.path.abspath(__file__))
    p = subprocess.Popen([sys.executable, "-X", "utf8", "-B", os.path.join(here, "ramsqueeze.py"), "--stage2-child", arg], cwd=here,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000)
    killed = alive = False
    try:
        p.wait(timeout=hard_s)
    except subprocess.TimeoutExpired:
        killed = True
        p.kill()             # 殺せば，子のロックは OS が返す（子が固定の呼び出しの中で詰まっていると，終わるまで返らない見込み．未確認）
        try:
            p.wait(timeout=kill_wait_s)
        except subprocess.TimeoutExpired:
            alive = p.poll() is None
    res = None
    try:
        with open(out, encoding="utf-8") as f:
            res = json.load(f)
    except (OSError, ValueError):
        res = None
    finally:
        try:
            os.remove(out)
        except OSError:
            pass
    return res, killed, alive


def stage2_off_path(root):
    """次から段 2 を流さない印（起動器の run\\cfg）"""
    return os.path.join(root, "cfg", STAGE2_OFF_NAME)


def is_legacy_jitter_off_file(off_path):
    """True iff off_path is a pre-beta.5.2 (schema<2) hair-trigger drop=0 lockout whose recorded drop is
    strictly below the noise-tolerant kernel_drop_limit (and killed/child_alive/lost/error are all false).
    Fail-closed (False) on any real drop, timeout, error, schema>=2, or unreadable JSON. NEVER deletes files."""
    try:
        with open(off_path, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict) or int(d.get("schema_version") or 1) >= STAGE2_OFF_SCHEMA_VERSION:
            return False
        if d.get("killed") or d.get("child_alive") or d.get("lost") or d.get("error"):
            return False
        if not d.get("tripped"):
            return False
        kb = d.get("kernel_base")
        km = d.get("kernel_min") or d.get("kernel_after")
        if not (isinstance(kb, list) and isinstance(km, list) and len(kb) == len(km) and len(kb) > 0):
            return False
        return not _dropped([int(x) for x in kb], [int(x) for x in km], None)
    except (OSError, ValueError, TypeError):
        return False


def run_stage2_safe(need_gib, off_path, spawn=None, guard=None, total_ram_gib=None):
    """段 2 の安全版．起動器が枠を決めた後に 1 回（sync_launch.stage2_after_choose）．戻り値の辞書: ran・need_gib・floor_gib・before_gib・
    after_gib・freed_gib・seconds・locked_gib・stopped・tripped・killed・child_alive・unsafe・auto_off・min_avail_gib・kernel_base・
    kernel_after・detail・why（起動の理由の行に出す 1 行．無ければ None）・child（子の結果）．
    unsafe（見張りが効いた・殺した・見張りが読めない・子の誤り）の回は，起動器は空いた分で枠を上げない（エンジン 2 12:58 の中 1）．
    child_alive（殺した後も子が生きている）の回は，起動器は枠を下げる（同じく低 1）"""
    r = {"ran": False, "need_gib": round(float(need_gib), 2), "freed_gib": 0.0, "detail": "", "why": None, "auto_off": False}
    if stage2_mode() != "safe":
        r["detail"] = "段 2（安全版）は流さない（SYNC_RAM_SQUEEZE_STAGE2=" + os.environ.get("SYNC_RAM_SQUEEZE_STAGE2", "").strip() + "）"
        return r
    if not IS_WIN:
        return r
    if os.path.isfile(off_path) and not is_legacy_jitter_off_file(off_path):
        r["detail"] = f"前の起動で段 2 を途中で止めたので，段 2 は流さない（印 {off_path} を消すと戻る）"
        r["why"] = "前の起動でメモリを強く空ける処理（段 2）を途中で止めたので，今回は流しません"
        return r
    if total_ram_gib is None:
        try:
            total_ram_gib = mem_gib()[0]
        except Exception:
            total_ram_gib = None
    floor = stage2_floor_gib(total_ram_gib)
    _drop_env = os.environ.get("SYNC_RAM_SQUEEZE_KERNEL_DROP_KIB", "").strip()
    try:
        drop = int(float(_drop_env) * 1024) if _drop_env else None
    except ValueError:
        drop = None
    r["floor_gib"] = floor
    try:
        g = guard or KernelGuard()
        base = g.read()
    except OSError as e:
        r["detail"] = f"核の見張りが読めないので，段 2 は流さない（{str(e)[:120]}）"
        return r
    post = None
    try:
        _, b = mem_gib()
        t0 = time.time()
        res, killed, alive = (spawn or _spawn_stage2)(need_gib, floor, drop, STAGE2_HARD_S)
        secs = time.time() - t0
        _, a = mem_gib()
        try:
            post = g.read()
            post_drop = _dropped(base, post, drop)
        except OSError:
            post_drop = True
    finally:
        if guard is None:
            g.close()
    if res is None and not killed:
        res = {"error": "子の結果が無い"}
    res = res or {}
    tripped = bool(res.get("tripped")) or post_drop
    lost = bool(res.get("guard_lost")) or ("error" in res)
    stopped = res.get("why") or ("20 秒で子を止めた" if killed else res.get("error") or "")
    r.update(ran=True, before_gib=round(b, 2), after_gib=round(a, 2), freed_gib=round(max(0.0, a - b), 2), seconds=round(secs, 1),
             locked_gib=res.get("locked_gib"), stopped=stopped, tripped=tripped, killed=killed, child_alive=bool(alive),
             unsafe=bool(tripped or killed or lost or alive), min_avail_gib=res.get("min_avail_gib"),
             kernel_base=list(base), kernel_after=list(post) if post else None, child=res)
    r["detail"] = (f"段 2（安全版）: {float(res.get('locked_gib') or 0):.1f} GiB をロックして押し出した（{stopped}．"
                   f"床 {floor:g} GiB・足りない分 {float(need_gib):.2f} GiB）")
    if r["freed_gib"] >= 0.1:
        r["why"] = f"さらに {r['freed_gib']:.1f} GiB を追い出しました（段 2．空き RAM {b:.1f} → {a:.1f} GiB）"
    if r["unsafe"]:
        reason = ("Windows の核のページが RAM から外れかけた" if tripped else "20 秒で終わらなかった" if killed else "見張りが読めなくなった")
        try:
            os.makedirs(os.path.dirname(off_path), exist_ok=True)
            with open(off_path, "w", encoding="utf-8") as f:
                json.dump({"schema_version": STAGE2_OFF_SCHEMA_VERSION, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "reason": reason, "stopped": stopped, "tripped": tripped, "killed": killed,
                           "child_alive": bool(alive), "lost": lost, "kernel_base": list(base), "kernel_after": r["kernel_after"], "kernel_min": res.get("kernel_min"),
                           "error": res.get("error")}, f, ensure_ascii=False, indent=1)
            r["auto_off"] = True
        except OSError as e:
            r["auto_off_error"] = str(e)[:200]
        r["detail"] += f"．{reason}ので，次からの起動では段 2 を流さない"
        if alive:
            r["detail"] += f"．殺した後 {STAGE2_KILL_WAIT_S:g} 秒待っても子が残っているので，この回の枠を下げる"
        r["why"] = (r["why"] + "．" if r["why"] else "") + f"メモリを強く空ける処理（段 2）は，{reason}ので途中で止めました．次からの起動では流しません"
    return r


# ------------------------------------------------------------------ 入口
def run(mode="auto", target_others_gib=3.0, time_limit=30.0, say=None):
    """起動の前に 1 回．戻り値の辞書: ran（実際に追い出したか）・before_gib・after_gib・freed_gib・seconds・detail（日本語 1 行）・why（画面に出す 1 行）"""
    r = {"ran": False, "mode": mode, "before_gib": None, "after_gib": None, "freed_gib": 0.0, "seconds": 0.0, "detail": "", "why": None}
    if mode == "off":
        r["detail"] = "設定 ram_squeeze が off なので，ほかのアプリの RAM は追い出しません"
        return r
    fake = os.environ.get("SYNC_FAKE_SQUEEZE")
    t0 = time.time()
    if fake:
        b, a = (float(x) for x in fake.split(":"))
        r.update(ran=True, before_gib=b, after_gib=a, detail="試し用の値（SYNC_FAKE_SQUEEZE）")
    elif IS_WIN:
        # 12/02 案 B（修正対象 3）: 段 1 と段 2 を別々に試す（前は 1 つの try で，段 1 の一覧が落ちると段 2 も飛び，why が空のまま黙っていた）．
        # 落ちた段は detail に理由を残す．両方とも落ちたら why にも 1 行出す（追い出しは補助．失敗しても起動は続ける）
        try:
            _, b = mem_gib()
        except Exception as e:
            r["detail"] = f"追い出しに失敗しました（空き RAM が読めない．{type(e).__name__}: {e}）．そのまま続けます"
            r["why"] = "ほかのアプリの RAM を追い出せませんでした（空き RAM が読めません）．そのまま続けます"
            return r
        n = lk = stopped = None
        fails = []
        try:
            n, _ws = trim_working_sets(say=say)
        except Exception as e:
            fails.append(f"段 1 は失敗（{type(e).__name__}: {str(e)[:200]}）")
        # 0.2.1 #4（12/13 作者の決め：案 3＝段 2 をやめて段 1 だけにする，管理 20:13．todo-0.2.1.md の 1.4）: 段 2（VirtualLock で RAM を押さえて
        # ほかを 3 GiB まで押し出す）は流さない．12/11 06:21 のバグチェック 0xD1（rdbss.sys：追い出しうるコードが IRQL 2 で RAM に無かった）は
        # 2 巡目の段 2 の後で，段 2 がシステムの追い出しうる区画まで押し出して Windows の潜在の誤りを表に出したと見ている（推測．エンジン 2 の
        # ダンプの読み）．段 1（各アプリの作業の量を OS に返させる）はシステムの区画を押し出さない．SYNC_RAM_SQUEEZE_STAGE2=1 の時だけ前と同じく
        # 段 2 も流す（入れる前の測りの「今の追い出し」の腕と，もしもの戻し道）
        # 0.2.2（12/17 本人の決め）: 段 2 は起動器が枠を決めた後の「段 2 の安全版」（run_stage2_safe）に替えた．ここは =legacy の時の前の段 2 だけ
        # （上の 0.2.1 の注の =1 は，0.2.2 では安全版と同じ扱い．本人 12/17 13:49）
        if stage2_mode() == "legacy":
            try:
                lk, stopped = lock_squeeze(target_others_gib, time_limit, say=say)
            except Exception as e:
                fails.append(f"段 2 は失敗（{type(e).__name__}: {str(e)[:200]}）")
        if lk is None and n is not None:
            # 0.2.2（12/17 の紙の推しの 1）: 段 1 の後に少し待ってから読み直す（外したページの行き先が落ち着く間．12/11 の mem.csv では
            # 段 1 の直後に書き出し待ちが 0.34 → 2.58 GB に跳ねた）．SYNC_RAM_SQUEEZE_SETTLE_S（既定 2．0 で待たない）
            time.sleep(max(0.0, _env_float("SYNC_RAM_SQUEEZE_SETTLE_S", STAGE1_SETTLE_S)))
        try:
            _, a = mem_gib()
        except Exception:
            a = b
        done_ = ([f"段 1: {n} 個の作業中の量を下げた"] if n is not None else []) + \
                ([f"段 2: {lk:.1f} GiB をロックして押し出した（{stopped}）"] if lk is not None else [])
        r["detail"] = "．".join(done_ + fails)
        r["failed"] = fails
        if n is None and lk is None:
            r.update(before_gib=round(b, 2), after_gib=round(a, 2), seconds=round(time.time() - t0, 1))
            r["why"] = "ほかのアプリの RAM を追い出せませんでした（" + "．".join(fails) + "）．そのまま続けます"
            return r
        r.update(ran=True, before_gib=round(b, 2), after_gib=round(a, 2))
    else:
        try:
            _, b = mem_gib()
            p = "/proc/sys/vm/drop_caches"
            if os.access(p, os.W_OK):
                os.sync()
                with open(p, "w", encoding="utf-8") as _fh:
                    _fh.write("1\n")
                _, a = mem_gib()
                r.update(ran=True, before_gib=round(b, 2), after_gib=round(a, 2), detail="ページキャッシュを捨てた（root）")
            else:
                r["detail"] = "Linux では管理者でないと追い出せません．空きにはファイルのキャッシュも入っているので，そのまま続けます"
                return r
        except Exception as e:
            r["detail"] = f"追い出しに失敗しました（{type(e).__name__}: {e}）"
            return r
    r["seconds"] = round(time.time() - t0, 1)
    r["freed_gib"] = round(max(0.0, r["after_gib"] - r["before_gib"]), 2)
    if r["freed_gib"] >= 0.1:
        r["why"] = f"ほかのアプリから {r['freed_gib']:.1f} GiB を追い出しました（アプリは閉じていません．空き RAM {r['before_gib']:.1f} → {r['after_gib']:.1f} GiB）"
    else:
        r["why"] = f"追い出せる分はほとんどありませんでした（空き RAM {r['before_gib']:.1f} → {r['after_gib']:.1f} GiB）"
    if r.get("failed"):        # 12/02 案 B: 片方の段だけ落ちた時も，黙らずに 1 言添える（理由は detail）
        r["why"] += "．" + "・".join(f.split("（")[0] for f in r["failed"])
    return r


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    if len(sys.argv) > 2 and sys.argv[1] == "--stage2-child":      # 0.2.2 段 2 の安全版の子（_spawn_stage2 が起こす）
        _a = json.loads(sys.argv[2])
        try:
            _r = stage2_child(_a["need_gib"], _a["floor_gib"], _a.get("drop_bytes", None))
        except Exception as e:      # noqa: BLE001  親は「子の誤り」として次から段 2 を流さない
            _r = {"error": f"{type(e).__name__}: {str(e)[:200]}", "guard_lost": isinstance(e, OSError)}
        with open(_a["out"], "w", encoding="utf-8") as f:
            json.dump(_r, f, ensure_ascii=False)
        sys.exit(0)
    print(json.dumps(run(sys.argv[1] if len(sys.argv) > 1 else "auto"), ensure_ascii=False, indent=1))
