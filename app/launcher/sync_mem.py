#!/usr/bin/env python3
"""メモリの見える化（11/17 係 W5．作者の指摘：友人の PC で，裏のアプリがメモリを使っている事が分かりにくかった）．標準ライブラリだけ．管理者の権限は要らない．

  sync.py mem [--json]     いまのメモリの様子を 1〜2 秒で調べて出す（画面の「メモリ」の欄が中継（GET /m/sysmem）経由で読む）

出す物（JSON．日本語の文は入れない．文は画面が作る）:
  ram     {total_gib, avail_gib, used_gib, reclaimable_gib, avail_effective_gib}
          reclaimable_gib: エンジンの作業セットのうち，ファイルが元のページ（WorkingSetSize − PrivateWorkingSetSize）．ほかのアプリが求めれば Windows が取り返す．
          エンジンがモデルをファイルのマッピングで読むと，空き（avail_gib）が 0.3〜0.7 GiB に見える．avail_effective_gib ＝ avail_gib ＋ reclaimable_gib（使える空き）．
          Windows でエンジンが動いていて読めたときだけ．Linux・止まっているときは null（Linux はページキャッシュが MemAvailable に入っている）
  commit  {limit_gib, used_gib, free_gib}      Windows だけ（RAM＋ページファイルの上限）．Linux は null
  vram    {name, total_gib, used_gib, free_gib}  最初の GPU（nvidia-smi）．無ければ null
  mine    {running, ram_gib, reclaimable_gib, commit_gib, vram_gib, parts[{name, ram_gib, commit_gib}]}   Sync-Strata 自身（エンジン・dsh・中継と，その子）
  others  {ram_gib, commit_gib, vram_gib}      ＝ 使用中 − mine（システム・カーネルの分も含む）
  apps    [{name, n, ram_gib, commit_gib, vram_gib, gain_gib}]   ほかのアプリ（名前ごとにまとめる）．Windows はコミットの多い順，Linux は RAM の多い順
          gain_gib: 閉じて Sync-Strata を起こし直すと，専門家をあと何 GiB RAM に載せられるか（0.25 刻み．SSD に残っている分まで）
  gpu_apps [{name, vram_gib}]                  GPU のメモリを多く使っているアプリ（Windows は typeperf の GPU Process Memory，Linux は nvidia-smi）
  last    直近の起動の記録（run\\last.json）の抜粋 {at, pack, budget_gib, budget_physical_gib, commit_limited, on_file_gib, on_file_pct, experts_gib, seats_gib, commit_free_gib,
          copy_gib（12/02: 起動の道具が記録した，起動の時に RAM に置けた量）}
  engine_ram  12/02 案 B: いま動いているエンジンの記録から読んだ RAM の様子（_engine_ram．動いていない・読めないときは null）
  now     いま起こすと（見積もり）{budget_gib, binding: "commit"|"ram", on_file_gib}   last の pack があるときだけ
  alerts  [{key, level: "warn"|"bad", ...数, apps:[{name, gib}]}]   key: commit_cut（起動のとき枠をコミットで削った）／ssd_left（専門家が SSD に残る．
          12/02 からエンジンが実際に RAM に置けた量で）／prefill_ssd（12/02: 長い頼みの読みで専門家を SSD から読む）／
          commit_tight（いま起こすとコミットで削られる見込み）／vram_taken（ほかのアプリが VRAM を 1 GiB 以上取っている）
数字の出どころ: RAM・コミットは GlobalMemoryStatusEx，アプリごとは GetProcessMemoryInfo（WorkingSetSize＝RAM，PrivateUsage＝コミット）．
読めないプロセス（保護されたもの）は一覧に出ず，others の「そのほか」に入る．
"""
import csv, ctypes, io, json, os, re, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import oscompat as OS  # noqa: E402
import wintune  # noqa: E402

IS_WIN = os.name == "nt"
G = 1024.0 ** 3
TOP_N = 8
OWN_NAMES = ("strata", "strata-m5n", "strata_vulkan", "strata-m5n-vulkan", "strata-vision", "strata-vision-cuda", "strata-vision-hip")   # 0.3.0 APP-P1-08: include m5n & Vulkan engine binaries
OWN_ROOTS = ("engine", "dsh", "proxy", "relay")
PRIVWS = {}      # pid → プライベートな作業セット（bytes）．_win_procs が埋める．ファイルが元のページ（取り戻せる）＝ WorkingSetSize − これ（11/18 係 W10）
# 12/02 案 B（修正対象 1．管理 21:15．本人の試用で見つけた）: ほかのアプリの VRAM の名前の一覧（vram_taken の apps・gpu_apps）から，閉じられない
# システムの物を外す（sync_launch.VRAM_SYSTEM_PROCS と同じ集まり．試しで同じかを照らす）．dwm は Windows の共有の数え込みで 2.8〜3.1 GiB と出て，
# 「ほかのアプリが VRAM を 1.3 GiB」と食い違って見えた
VRAM_SYSTEM_PROCS = {"dwm", "csrss", "system", "explorer", "winlogon", "searchhost", "startmenuexperiencehost", "shellexperiencehost",
                     "textinputhost", "applicationframehost", "lockapp", "searchapp", "widgets", "phoneexperiencehost"}
# 12/02 案 B: SSD に残る専門家の警告（ssd_left）は，起動の前の見込み（last.json の on_file_*）ではなく，エンジンが実際に RAM に置けた量で出す
# （起動の時に空き RAM が足りないとエンジンが枠を縮め，動いている間も空きが 1 GiB を切ると RAM の写しを手放す）．出すのは 3% を超えるか
# 0.5 GiB 以上（3% は起動の道具の ON_FILE_OK_PCT と同じ．0.5 GiB は「いま起こすと」の警告と同じ）
SSD_LEFT_PCT = 3.0
SSD_LEFT_GIB = 0.5
LEND_SSD_GIB = 0.5      # 長い頼みの読みで SSD から読む専門家（貸す席のうち RAM に置けなかった分）の警告（prefill_ssd）
ENGINE_LOG_MAX = 4 * 1024 * 1024   # エンジンの記録は最後の 4 MiB まで（stop_reason.MAX_READ と同じ．メモリの欄は 5 秒ごとに聞く）
# エンジンの記録の行（12/02 の 0.2.0 のエンジンの形．試しの家（0.2.0 のリハーサル）の記録で照らした）
_E_START = b"engine started: "      # serve がエンジンを起こした行（serve が途中で起こし直したら，その最後から後ろだけを見る）
_E_RES = re.compile(r"resident RAM mode: ([\d.]+) GiB of experts in RAM")
_E_BUDGET = re.compile(r"FileExpertSource: RAM budget ([\d.]+) GiB")
_E_PLAN = re.compile(r"prefill plan inputs: ([\d.]+) GiB experts, ([\d.]+) GiB in the GPU caches, ([\d.]+) GiB RAM copy "
                     r"\((\d+) lend slots kept\), file tier ([\d.]+) GiB")
_E_ELASTIC = re.compile(r"strata ql ram elastic: (\d{2}:\d{2}:\d{2}) [^\n]*?the copy holds (?:[\d.]+ -> )?([\d.]+) GiB")   # 12/09: \d{2}（同じ意味．配布物の検査がドライブの道のりと読まない形）
_E_LEND = re.compile(r"(?:the prompt path's lend region: (\d+) of its (\d+) slots|(\d+) of the prompt path's (\d+) lendable slots) "
                     r"keep their experts in RAM")
_E_BORROW = re.compile(r"the prompt path borrows (\d+) CUDA\d+ cache slots \(([\d.]+) GiB\)")


# ---------------------------------------------------------------- Windows の調べ
def _win_mem():
    class MS(ctypes.Structure):
        _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                    ("tpf", ctypes.c_ulonglong), ("apf", ctypes.c_ulonglong), ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("x", ctypes.c_ulonglong)]
    m = MS()
    m.l = ctypes.sizeof(MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    # ullTotalPageFile＝コミットの上限，ullAvailPageFile＝コミットの空き
    return {"ram_total": m.total / G, "ram_avail": m.avail / G, "commit_limit": m.tpf / G, "commit_free": m.apf / G}


def _win_procs():
    """[(pid, 名前, ws_bytes, private_bytes)]．読めないプロセスは入れない"""
    class PE(ctypes.Structure):
        _fields_ = [("dwSize", ctypes.c_ulong), ("cntUsage", ctypes.c_ulong), ("th32ProcessID", ctypes.c_ulong),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", ctypes.c_ulong), ("cntThreads", ctypes.c_ulong),
                    ("th32ParentProcessID", ctypes.c_ulong), ("pcPriClassBase", ctypes.c_long), ("dwFlags", ctypes.c_ulong),
                    ("szExeFile", ctypes.c_wchar * 260)]

    class PMC(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong), ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]
    class PMC2(ctypes.Structure):       # PROCESS_MEMORY_COUNTERS_EX2（Windows 10 1809 以降）
        _fields_ = PMC._fields_ + [("PrivateWorkingSetSize", ctypes.c_size_t), ("SharedCommitUsage", ctypes.c_ulonglong)]
    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    gpm = k32.K32GetProcessMemoryInfo
    gpm.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
    PRIVWS.clear()
    out, missed = [], []
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    try:
        e = PE()
        e.dwSize = ctypes.sizeof(PE)
        ok = k32.Process32FirstW(ctypes.c_void_p(snap), ctypes.byref(e))
        while ok:
            pid = e.th32ProcessID
            if pid > 4:
                got = False
                h = k32.OpenProcess(0x1000, False, pid)       # PROCESS_QUERY_LIMITED_INFORMATION（QUERY_INFORMATION＋VM_READ を求めると strata.exe は断る）
                if h:
                    pm = PMC2()
                    pm.cb = ctypes.sizeof(PMC2)
                    if gpm(h, ctypes.byref(pm), pm.cb):
                        PRIVWS[pid] = pm.PrivateWorkingSetSize
                        out.append((pid, e.szExeFile, pm.WorkingSetSize, pm.PrivateUsage))
                        got = True
                    else:       # 古い Windows は PMC2 の大きさを断る
                        pm = PMC()
                        pm.cb = ctypes.sizeof(PMC)
                        if gpm(h, ctypes.byref(pm), pm.cb):
                            out.append((pid, e.szExeFile, pm.WorkingSetSize, pm.PrivateUsage))
                            got = True
                    k32.CloseHandle(h)
                if not got:
                    missed.append((pid, e.szExeFile))
            ok = k32.Process32NextW(ctypes.c_void_p(snap), ctypes.byref(e))
    finally:
        k32.CloseHandle(ctypes.c_void_p(snap))
    if missed:      # 開けなかったプロセスは，番号を開かずに読める NtQuerySystemInformation で補う
        ntp = _win_nt_procs()
        for pid, nm in missed:
            if pid in ntp:
                out.append((pid, nm, ntp[pid][0], ntp[pid][1]))
                PRIVWS[pid] = ntp[pid][2]
    return out


def _win_nt_procs():
    """NtQuerySystemInformation(SystemProcessInformation)．pid → (WorkingSetSize, PrivatePageCount, WorkingSetPrivateSize)．プロセスを開かないので，開けない物も読める"""
    try:
        nt = ctypes.windll.ntdll
        nt.NtQuerySystemInformation.argtypes = [ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
        size = 1 << 20
        for _ in range(6):
            buf = ctypes.create_string_buffer(size)
            need = ctypes.c_ulong(0)
            st = nt.NtQuerySystemInformation(5, buf, size, ctypes.byref(need))
            if st == 0:
                break
            if (st & 0xFFFFFFFF) != 0xC0000004:        # STATUS_INFO_LENGTH_MISMATCH 以外は諦める
                return {}
            size = max(size * 2, need.value + (1 << 16))
        else:
            return {}
        if ctypes.sizeof(ctypes.c_void_p) != 8:
            return {}
        raw = buf.raw
        import struct
        res, off = {}, 0
        while True:
            nxt = struct.unpack_from("<I", raw, off)[0]
            pid = struct.unpack_from("<Q", raw, off + 80)[0]
            ws = struct.unpack_from("<Q", raw, off + 144)[0]       # WorkingSetSize
            priv = struct.unpack_from("<Q", raw, off + 200)[0]     # PrivatePageCount
            wsp = struct.unpack_from("<Q", raw, off + 8)[0]         # WorkingSetPrivateSize
            res[pid] = (ws, priv, wsp)
            if not nxt:
                break
            off += nxt
        return res
    except Exception:
        return {}


def _win_gpu_by_pid(box, luid=None):
    """typeperf の GPU Process Memory（専用 VRAM の使用量）．pid → bytes．約 1.5 秒かかるので別のスレッドで．
    11/22 p-multi-gpu-ui: luid（"luid_0x…_0x…"）を渡すと，その GPU の分だけ数え，その GPU の使用量（GPU Adapter Memory）を box["adapter"] に入れる．
    渡さないときは前と同じ（全部の GPU の分を足す．NVIDIA の PC の数字は変わらない）．
    11/22 レビュー C1: luid を渡したとき（Radeon）は，まず PDH の英語の名前（PdhAddEnglishCounterW．表示言語に依らない）で読み，
    読めなければ typeperf に落ちる．luid を渡さない NVIDIA の道は前と同じ typeperf のまま"""
    if luid and _pdh_gpu_by_pid(box, luid):
        return
    try:
        cmd = ["typeperf", r"\GPU Process Memory(*)\Dedicated Usage"]
        if luid:
            cmd.append(rf"\GPU Adapter Memory({luid}_phys_0)\Dedicated Usage")
        p = subprocess.run(cmd + ["-sc", "1"], capture_output=True, timeout=6, creationflags=0x08000000)
        rows = list(csv.reader(io.StringIO(p.stdout.decode("utf-8", "replace"))))
        rows = [r for r in rows if r]
        if len(rows) < 2:
            return
        head, vals = rows[0], rows[1]
        res = {}
        for name, v in zip(head[1:], vals[1:]):
            if luid and "GPU Adapter Memory" in name:
                try:
                    box["adapter"] = float(v)
                except ValueError:
                    pass
                continue
            if luid and luid.lower() not in name.lower():
                continue
            i = name.find("pid_")
            if i < 0:
                continue
            j = name.find("_", i + 4)
            try:
                pid = int(name[i + 4:j])
                res[pid] = res.get(pid, 0.0) + float(v)
            except ValueError:
                continue
        box["gpu"] = res
    except Exception:
        pass


def _pdh_gpu_by_pid(box, luid):
    """11/22 レビュー C1: _win_gpu_by_pid の luid の道を PDH で（ctypes．プロセスを起こさない）．英語のカウンター名を PdhAddEnglishCounterW で
    渡すので，日本語・英語以外の Windows でも同じ名前で読める．box["gpu"]（その luid の pid → bytes）と box["adapter"] を入れて True．
    読めなければ box に触らず False（呼ぶ側が typeperf に落ちる）"""
    if not IS_WIN:
        return False
    from ctypes import wintypes

    class FMT(ctypes.Structure):          # PDH_FMT_COUNTERVALUE（union は 8 バイトそろえ）
        _fields_ = [("CStatus", wintypes.DWORD), ("largeValue", ctypes.c_longlong)]

    class ITEM(ctypes.Structure):         # PDH_FMT_COUNTERVALUE_ITEM_W
        _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", FMT)]

    PDH_FMT_LARGE = 0x00000400
    try:
        pdh = ctypes.WinDLL("pdh")
        for fn in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData", "PdhGetFormattedCounterArrayW",
                   "PdhGetFormattedCounterValue", "PdhCloseQuery"):
            getattr(pdh, fn).restype = ctypes.c_long
        pdh.PdhOpenQueryW.argtypes = [ctypes.c_wchar_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
        pdh.PdhAddEnglishCounterW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
        pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
        pdh.PdhGetFormattedCounterArrayW.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                                     ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        pdh.PdhGetFormattedCounterValue.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(FMT)]
        pdh.PdhCloseQuery.argtypes = [ctypes.c_void_p]
        q = ctypes.c_void_p()
        if pdh.PdhOpenQueryW(None, 0, ctypes.byref(q)) != 0:
            return False
        try:
            cp, ca = ctypes.c_void_p(), ctypes.c_void_p()
            if pdh.PdhAddEnglishCounterW(q, r"\GPU Process Memory(*)\Dedicated Usage", 0, ctypes.byref(cp)) != 0:
                return False
            if pdh.PdhAddEnglishCounterW(q, rf"\GPU Adapter Memory({luid}_phys_0)\Dedicated Usage", 0, ctypes.byref(ca)) != 0:
                return False
            if pdh.PdhCollectQueryData(q) != 0:
                return False
            v = FMT()
            if pdh.PdhGetFormattedCounterValue(ca, PDH_FMT_LARGE, None, ctypes.byref(v)) != 0 or v.CStatus not in (0, 1):
                return False
            size, count = wintypes.DWORD(0), wintypes.DWORD(0)
            pdh.PdhGetFormattedCounterArrayW(cp, PDH_FMT_LARGE, ctypes.byref(size), ctypes.byref(count), None)   # 大きさを聞く（PDH_MORE_DATA）
            res = {}
            if size.value:
                buf = (ctypes.c_byte * size.value)()
                if pdh.PdhGetFormattedCounterArrayW(cp, PDH_FMT_LARGE, ctypes.byref(size), ctypes.byref(count), buf) != 0:
                    return False
                lo = luid.lower()
                for it in ctypes.cast(buf, ctypes.POINTER(ITEM * count.value)).contents:
                    name = (it.szName or "").lower()
                    i = name.find("pid_")
                    if lo not in name or i < 0 or it.FmtValue.CStatus not in (0, 1):
                        continue
                    try:
                        pid = int(name[i + 4:name.find("_", i + 4)])
                    except ValueError:
                        continue
                    res[pid] = res.get(pid, 0.0) + float(it.FmtValue.largeValue)
            box["adapter"] = float(v.largeValue)
            box["gpu"] = res
            return True
        finally:
            pdh.PdhCloseQuery(q)
    except Exception:
        return False


# ---------------------------------------------------------------- Linux の調べ
def _lin_mem():
    kv = {}
    with open("/proc/meminfo", encoding="utf-8", errors="replace") as f:
        for line in f:
            k, _, v = line.partition(":")
            kv[k] = int(v.split()[0]) * 1024
    return {"ram_total": kv.get("MemTotal", 0) / G, "ram_avail": kv.get("MemAvailable", kv.get("MemFree", 0)) / G}


def _lin_procs():
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            st = open(f"/proc/{d}/status", encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        nm = rss = None
        for line in st.splitlines():
            if line.startswith("Name:"):
                nm = line.split(":", 1)[1].strip()
            elif line.startswith("VmRSS:"):
                rss = int(line.split()[1]) * 1024
        if nm and rss is not None:
            out.append((int(d), nm, rss, rss))
    return out


# ---------------------------------------------------------------- GPU（nvidia-smi．1 回だけ）
def _smi(args, timeout=6):
    try:
        return subprocess.run(["nvidia-smi"] + args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, creationflags=0x08000000 if IS_WIN else 0).stdout
    except Exception:
        return ""


def _vram():
    o = _smi(["--query-gpu=name,memory.total,memory.used,memory.free", "--format=csv,noheader,nounits"]).strip().splitlines()
    if not o:
        return None
    v = [x.strip() for x in o[0].split(",")]
    try:
        return {"name": v[0], "total_gib": float(v[1]) / 1024, "used_gib": float(v[2]) / 1024, "free_gib": float(v[3]) / 1024}
    except (ValueError, IndexError):
        return None


def _dxgi_adapters():
    """11/22 p-multi-gpu-ui: DXGI の表示アダプター [{name, vendor, dedicated, luid}]（Windows だけ．ソフトウェアのアダプターは除く．読めなければ []）．
    luid は typeperf の GPU の数え（GPU Process Memory・GPU Adapter Memory）のインスタンス名の形（"luid_0x%08X_0x%08X"）"""
    if not IS_WIN:
        return []
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class DESC1(ctypes.Structure):      # DXGI_ADAPTER_DESC1
        _fields_ = [("Description", ctypes.c_wchar * 128), ("VendorId", ctypes.c_uint), ("DeviceId", ctypes.c_uint), ("SubSysId", ctypes.c_uint),
                    ("Revision", ctypes.c_uint), ("DedicatedVideoMemory", ctypes.c_size_t), ("DedicatedSystemMemory", ctypes.c_size_t),
                    ("SharedSystemMemory", ctypes.c_size_t), ("AdapterLuid", LUID), ("Flags", ctypes.c_uint)]

    def vcall(obj, idx, restype, *argtypes):     # COM の表の idx 番目（IUnknown: 2 = Release）
        vt = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vt[idx])

    out = []
    try:
        iid = GUID(0x770AAE78, 0xF26F, 0x4DBA, (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))   # IDXGIFactory1
        fac = ctypes.c_void_p()
        if ctypes.WinDLL("dxgi").CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(fac)) != 0 or not fac:
            return []
        try:
            for i in range(16):
                ad = ctypes.c_void_p()
                # IDXGIFactory1::EnumAdapters1 = 12（IUnknown 3・IDXGIObject 4・IDXGIFactory 5 の後）
                if vcall(fac, 12, ctypes.c_long, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))(fac, i, ctypes.byref(ad)) != 0 or not ad:
                    break
                try:
                    d = DESC1()
                    # IDXGIAdapter1::GetDesc1 = 10（IUnknown 3・IDXGIObject 4・IDXGIAdapter 3 の後）．Flags の 2 = DXGI_ADAPTER_FLAG_SOFTWARE
                    if vcall(ad, 10, ctypes.c_long, ctypes.POINTER(DESC1))(ad, ctypes.byref(d)) == 0 and not (d.Flags & 2):
                        # 11/24 0.1.5 (a): shared＝SharedSystemMemory（VidMm が決めた GPU から読める固定の上限．wintune.pin_cap_win が使う）
                        out.append({"name": d.Description, "vendor": d.VendorId, "dedicated": int(d.DedicatedVideoMemory),
                                    "shared": int(d.SharedSystemMemory),
                                    "luid": "luid_0x%08X_0x%08X" % (d.AdapterLuid.HighPart & 0xFFFFFFFF, d.AdapterLuid.LowPart)})
                finally:
                    vcall(ad, 2, ctypes.c_ulong)(ad)
        finally:
            vcall(fac, 2, ctypes.c_ulong)(fac)
    except Exception:
        return out
    return out


def _adapter_luid(g, vendor_id):
    """DXGI luid for selected non-NVIDIA adapter (AMD 0x1002 or Intel 0x8086)."""
    ads = [a for a in _dxgi_adapters() if a["vendor"] == vendor_id]
    if not ads:
        return None
    nm = (g.get("name") or "").strip().lower()
    same = [a for a in ads if a["name"].strip().lower() == nm]
    if len(same) > 1:
        return None
    return max(same or ads, key=lambda a: a["dedicated"])["luid"]


def _amd_luid(g):
    """起動が選んだ Radeon（g＝sync_env.check の gpu）の DXGI の luid．名前が同じ AMD のアダプター（無ければ専用 VRAM の最も大きい AMD）．無ければ None"""
    return _adapter_luid(g, 0x1002)


def _intel_luid(g):
    """APP-P1-08: DXGI luid for selected Intel Arc/Xe GPU."""
    return _adapter_luid(g, 0x8086)


def radeon_vram_now(g):
    """11/22 0.1.5 候補（P2．rdna3-7800xt-issue7.md 6.3）: 起動が選んだ Radeon（g＝sync_env.check の gpu）の VRAM の今の使用量と，
    その Radeon の VRAM を使っているアプリ（Windows だけ．DXGI の luid＋typeperf の GPU Adapter Memory・GPU Process Memory）．
    {"total_gib", "used_gib", "apps": [{"name", "gib"}]}．読めなければ None（起動の道具は止めずに今までどおり起こす）"""
    if not IS_WIN:
        return None
    luid = _amd_luid(g)
    if not luid:
        return None
    box = {}
    _win_gpu_by_pid(box, luid)
    total = float(g.get("vram_gib") or 0)
    if box.get("adapter") is None or total <= 0:
        return None
    names = {pid: nm for pid, nm, _w, _p in _win_procs()}
    agg = {}
    for pid, b in (box.get("gpu") or {}).items():
        nm = names.get(pid, f"pid {pid}")
        nm = nm[:-4] if nm.lower().endswith(".exe") else nm
        agg[nm] = agg.get(nm, 0.0) + b / G
    apps = [{"name": k, "gib": round(v, 2)} for k, v in sorted(agg.items(), key=lambda kv: -kv[1]) if v >= 0.1][:5]
    return {"total_gib": total, "used_gib": round(box["adapter"] / G, 2), "apps": apps}


def _lin_drm_vram(vendor_hex="0x1002"):
    """Linux DRM VRAM {total_gib, used_gib} for AMD (0x1002) or Intel (0x8086) discrete GPU."""
    best = None
    try:
        base = "/sys/class/drm"
        for c in os.listdir(base):
            dev = os.path.join(base, c, "device")
            if not c.startswith("card") or "-" in c:
                continue
            try:
                with open(os.path.join(dev, "vendor"), encoding="utf-8", errors="replace") as _fh:
                    if _fh.read().strip().lower() != vendor_hex:
                        continue
                with open(os.path.join(dev, "mem_info_vram_total"), encoding="utf-8", errors="replace") as _fh:
                    tot = int(_fh.read())
                with open(os.path.join(dev, "mem_info_vram_used"), encoding="utf-8", errors="replace") as _fh:
                    used = int(_fh.read())
            except (OSError, ValueError):
                continue
            if best is None or tot > best[0]:
                best = (tot, used)
    except OSError:
        return None
    return None if best is None else {"total_gib": best[0] / G, "used_gib": best[1] / G}


def _lin_amd_vram():
    """Linux の Radeon（amdgpu）の VRAM {total_gib, used_gib}．専用 VRAM の最も大きいカード．読めなければ None"""
    return _lin_drm_vram("0x1002")


def _vram_non_nvidia(g, adapter_used):
    """VRAM stats for AMD or Intel GPU selected by sync_env."""
    ven = (g or {}).get("vendor")
    if IS_WIN:
        total = float((g or {}).get("vram_gib") or (g or {}).get("vram_dedicated_gib") or 0)
        if total <= 0 and ven == "intel":
            ads = [a for a in _dxgi_adapters() if a["vendor"] == 0x8086]
            if ads:
                total = max(a["dedicated"] for a in ads) / G
        if total <= 0:
            return None
        if adapter_used is None:
            return {"name": g.get("name"), "total_gib": round(total, 2), "used_gib": 0.0, "free_gib": round(total, 2)} if ven == "intel" else None
        used = adapter_used / G
    else:
        v = _lin_drm_vram("0x8086" if ven == "intel" else "0x1002")
        if not v:
            total = float((g or {}).get("vram_gib") or (g or {}).get("vram_dedicated_gib") or 0)
            if total > 0 and ven == "intel":
                return {"name": g.get("name"), "total_gib": round(total, 2), "used_gib": 0.0, "free_gib": round(total, 2)}
            return None
        total, used = v["total_gib"], v["used_gib"]
    return {"name": g.get("name"), "total_gib": total, "used_gib": used, "free_gib": max(0.0, total - used)}


def _vram_amd(g, adapter_used):
    """11/22 p-multi-gpu-ui: 起動が Radeon を選んだ PC の VRAM の棒．名前と総量は起動と同じ値（sync_env のレジストリの大きさ），
    使用量は Windows では typeperf の GPU Adapter Memory（その Radeon の luid），Linux では amdgpu の mem_info_vram_used．
    使用量が読めなければ None（前の Radeon だけの PC と同じく棒を出さない．画面用の NVIDIA の数字は出さない）"""
    return _vram_non_nvidia(g, adapter_used)


def _lin_gpu_by_pid():
    res = {}
    for line in _smi(["--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"]).strip().splitlines():
        v = [x.strip() for x in line.split(",")]
        try:
            res[int(v[0])] = float(v[1]) * 1024 * 1024
        except (ValueError, IndexError):
            continue
    return res


# ---------------------------------------------------------------- Sync-Strata 自身の番号
def _own_pids(procs):
    """Sync-Strata（エンジン・dsh・会話の中継・会話の中継のもの）の番号の集まり．起動の道具が覚えている番号とその子孫＋名前が strata の物"""
    pids = {p for p, nm, _, _ in procs if nm.lower().removesuffix(".exe") in OWN_NAMES}
    try:
        import sync_home as H
        rec = H.procs()
        pairs = OS.proc_pairs()
        for name in OWN_ROOTS:
            r = rec.get(name)
            if not r or not r.get("pid") or H.alive(name) is False:
                continue
            todo = [r["pid"]]
            pids.add(r["pid"])
            while todo:
                par = todo.pop()
                for c, pp in pairs:
                    if pp == par and c != par and c not in pids:
                        pids.add(c)
                        todo.append(c)
    except Exception:
        pass
    try:       # エンジンの親の server.py（python）も自身に数える
        names = {p: nm.lower().removesuffix(".exe") for p, nm, _, _ in procs}
        pp = dict(OS.proc_pairs())
        for p in list(pids):
            par = pp.get(p)
            if par and par != os.getpid() and names.get(par, "").startswith(("python", "py")) and par not in pids:
                pids.add(par)
    except Exception:
        pass
    pids.discard(os.getpid())          # この調べ自身は数えない
    return pids


def _own_label(nm):
    n = nm.lower().removesuffix(".exe")
    return {"strata": "engine", "strata-m5n": "engine", "strata_vulkan": "engine", "strata-m5n-vulkan": "engine",
            "strata-vision": "vision", "strata-vision-cuda": "vision", "strata-vision-hip": "vision",
            "node": "dsh", "python": "launcher", "py": "launcher"}.get(n, n)


# ---------------------------------------------------------------- 直近の起動の記録
def _last():
    try:
        import sync_home as H
        d = json.load(open(H.path("run", "last.json"), encoding="utf-8"))
    except Exception:
        return None
    pk = d.get("pick") or {}
    if not pk:
        return None
    lim = pk.get("limits") or {}
    return {"at": d.get("at"), "pack": pk.get("name"), "budget_gib": pk.get("budget"), "budget_physical_gib": pk.get("budget_physical"),
            # 12/12（(b) 案 1．エンジン 1）: 表示の「SSD に残る量」と席は，起動の道具が学んだ席で出した値（無ければ前のまま）．枠の計算（_budget）は seats_gib のまま
            "commit_limited": bool(pk.get("commit_limited")),
            "on_file_gib": pk.get("on_file_seen_gib", pk.get("on_file_gib")), "on_file_pct": pk.get("on_file_seen_pct", pk.get("on_file_pct")),
            "experts_gib": pk.get("experts_gib"), "seats_gib": pk.get("seats_gib"), "seats_seen_gib": pk.get("seats_seen_gib", pk.get("seats_gib")),
            "commit_free_gib": lim.get("commit_free_gib"),
            # 11/27（budget-lend-region-plan-1127.md の A・B）: 起動の道具が使った RAM の余白・枠を専門家の全部まで広げたか・貸す席のうち RAM に置けた数
            "ram_margin_gib": pk.get("ram_margin_gib"), "budget_all": bool(pk.get("budget_all")), "lend": d.get("lend"),
            # 12/02 案 B: 起動の道具が記録した，起動の時にエンジンが RAM に置けた量（ram_peak の copy_gib．エンジンの記録が読めない時の代わり）
            "copy_gib": (d.get("ram_peak") or {}).get("copy_gib")}


def _engine_ram():
    """12/02 案 B（修正対象 1）: いま動いているエンジンが RAM に置いている専門家の量（エンジンの記録から．読めなければ None）．
    読むのは起動の道具の最後の起動（run/cfg/started.json の log・log_offset．stop_reason・中継の lastStop と同じ）から後ろの最後の
    ENGINE_LOG_MAX で，serve が途中でエンジンを起こし直していれば，その最後の「engine started:」の行から後ろ．
      copy_gib        いま RAM に置いている量（RAM の伸び縮み（ql ram elastic）の最後の「the copy holds」．無ければ起動の時の量）
      copy_start_gib  起動の時の量（resident RAM mode）
      budget_gib      エンジンが決めた RAM の枠（RAM budget．空き RAM が足りないと起動の道具が頼んだ枠より小さい）
      experts_gib・gpu_gib・plan_copy_gib・file_gib  起動の時の内訳（prefill plan inputs．file_gib＝GPU にも RAM にも無く SSD から読む分）
      lend            貸す席のうち RAM に置けた数と置けなかった量（sync_launch.engine_report と同じ形）
      elastic_at      最後に伸び縮みした時刻（無ければ None）"""
    try:
        import sync_home as H
        st = json.load(open(H.path("run", "cfg", "started.json"), encoding="utf-8"))
        log, off = st.get("log"), int(st.get("log_offset") or 0)
        size = os.path.getsize(log)
        if off > size:          # 記録が作り直された（小さくなった）: 頭から
            off = 0
        start = max(off, size - ENGINE_LOG_MAX)
        with open(log, "rb") as f:
            f.seek(start)
            raw = f.read(size - start)
    except Exception:
        return None
    k = raw.rfind(_E_START)
    if k >= 0:
        raw = raw[raw.rfind(b"\n", 0, k) + 1:]
    text = raw.decode("utf-8", "replace")

    def last_of(rx):
        m = None
        for m in rx.finditer(text):
            pass
        return m
    r = {}
    m = last_of(_E_RES)
    if m:
        r["copy_start_gib"] = float(m.group(1))
    m = last_of(_E_BUDGET)
    if m:
        r["budget_gib"] = float(m.group(1))
    m = last_of(_E_PLAN)
    if m:
        r.update(experts_gib=float(m.group(1)), gpu_gib=float(m.group(2)), plan_copy_gib=float(m.group(3)), file_gib=float(m.group(5)))
    m = last_of(_E_ELASTIC)
    r["copy_gib"] = float(m.group(2)) if m else r.get("copy_start_gib")
    r["elastic_at"] = m.group(1) if m else None
    m = last_of(_E_LEND)
    if m:
        kept, slots = (int(m.group(1)), int(m.group(2))) if m.group(1) is not None else (int(m.group(3)), int(m.group(4)))
        lend = {"slots": slots, "kept": kept, "on_ssd_pct": round(100.0 * (slots - kept) / slots, 1) if slots else 0.0}
        mb = last_of(_E_BORROW)
        if mb and int(mb.group(1)) > 0:
            lend["gib"] = float(mb.group(2))
            lend["unkept_gib"] = round(lend["gib"] * (slots - kept) / slots, 2) if slots else 0.0
        r["lend"] = lend
    return r if (r.get("copy_gib") is not None or r.get("lend") or r.get("file_gib") is not None) else None


def _on_file_now(last, er):
    """12/02 案 B: いま SSD に残っている専門家 {gib, pct, src, copy_gib}（last が無ければ None）．src の順:
      engine  エンジンの起動の時の内訳（file tier）＋その後の伸び縮みで RAM から手放した分（エンジン自身の数え）
      copy    起動の道具の数え（専門家 − 席の見込み − いま RAM に置いている量．内訳の行が読めない時）
      plan    起動の前の見込み（last.json の on_file_*．前と同じ．エンジンの記録も起動の記録も読めない時）"""
    if not last:
        return None
    ex = last.get("experts_gib")
    er = er or {}
    cp = er.get("copy_gib")
    if er.get("file_gib") is not None:
        start = er.get("copy_start_gib") if er.get("copy_start_gib") is not None else er.get("plan_copy_gib")
        gib = er["file_gib"] + (max(0.0, start - cp) if (start is not None and cp is not None) else 0.0)
        tot, src = er.get("experts_gib") or ex, "engine"
    else:
        if cp is None:
            cp = last.get("copy_gib")
        if cp is None or not ex:
            if last.get("on_file_gib") is None:
                return None
            return {"gib": last["on_file_gib"], "pct": last.get("on_file_pct") or 0.0, "src": "plan", "copy_gib": None}
        gib = max(0.0, float(ex) - float(last.get("seats_seen_gib") or last.get("seats_gib") or 0.0) - float(cp))   # 12/12（(b) 案 1）
        tot, src = ex, "copy"
    return {"gib": round(gib, 2), "pct": round(100.0 * gib / tot, 1) if tot else 0.0, "src": src, "copy_gib": cp}


def _budget(avail, cfree, experts, seats, radeon_win=None, margin=None, all_experts=False):
    """起動の道具の見積もり（wintune.preflight・sync_launch と同じ式）．戻り値 (枠 GiB, 効いているもの)．
    11/22 レビュー L6: radeon_win＝(GPU の名前, RAM の総量)（Windows の Radeon のときだけ）を渡すと，sync_launch の S2（席の見込みで
    頭打ちにしない）と P1（固定の上限．前の起動で下げた上限があればそちら．上限の少し上なら上限まで下げる）を同じ式で当てる．
    そのとき効いているものは "pin" になりうる．NVIDIA は None で，式も値も前と同じ"""
    # 11/27 B: 起動の道具が使った余白（前の起動の読み込みの山から．last.json）．無ければ決め打ちの余白
    phys = max(0.0, avail - (float(margin) if margin is not None else wintune.ENGINE_RAM_GIB_WIN + wintune.SAFETY_GIB))
    com = None if cfree is None else max(0.0, cfree - wintune.ENGINE_COMMIT_GIB - wintune.COMMIT_HEADROOM_GIB)
    room = raw_room = max(0.0, (experts or 1e9) - (seats or 0.0))
    # 11/27（GitHub Issue #11．sync_launch.choose と同じ式．wintune.SEAT_MISS_FRAC の説明）: 全部 VRAM に載る見込みでも，席の見込み違いの分の枠
    miss = wintune.SEAT_MISS_FRAC * float(seats or 0.0)
    if experts and room < miss:
        room = min(miss, float(experts))
    if all_experts and experts and not radeon_win:   # 11/27 A（SYNC_BUDGET_ALL=1 で起こしたとき）: 枠は専門家の全部まで
        room = max(room, float(experts))
    if not (radeon_win and experts):
        b = min(room, phys, com if com is not None else 1e9)
        binding = "commit" if com is not None and com < min(room, phys) else "ram"
        return max(wintune.MIN_BUDGET_GIB, int(b * 4) / 4.0), binding
    import sync_launch as L       # Windows の Radeon のときだけ読む（NVIDIA の道は読み込みも増えない）
    name, ram = radeon_win
    cap = L.hip_pin_cap(ram, name)
    learned = L.hip_pin_learned(name, ram)
    if learned:
        cap = min(cap, learned)
    s2 = min(experts, phys, cap, raw_room + L.S2_EXTRA_GIB)   # （choose と同じく見込み違いの下限の前の量から）
    want = max(min(room, phys), s2)
    if all_experts:      # 11/27 A: Windows の Radeon は固定の上限まで（choose と同じ）
        want = max(want, min(float(experts), phys, cap))
    pin_bound = s2 >= min(room, phys) and cap <= min(experts, phys, raw_room + L.S2_EXTRA_GIB)   # S2 の上げ幅を固定の上限が決めている
    b = min(want, com if com is not None else 1e9)
    binding = "commit" if com is not None and com < want else ("pin" if pin_bound else "ram")
    b = int(b * 4) / 4.0
    if cap < b <= cap + L.HIP_PIN_WIN["gray_gib"]:
        b, binding = int(cap * 4) / 4.0, "pin"
    return max(wintune.MIN_BUDGET_GIB, b), binding   # 11/27 Issue #11: 0 は渡さない


def r2(x, n=2):
    return None if x is None else round(x, n)


def probe():
    t0 = time.time()
    box = {}
    gt = None
    # 11/22 p-multi-gpu-ui + 0.3.0 APP-P1-08: Support AMD Radeon and Intel Arc/Xe GPUs selected by sync_env.
    non_nv, luid = None, None
    try:
        import sync_home as H
        non_nv = H.engine_gpu_if_amd()
        if not non_nv:
            import sync_env
            _g = (sync_env.check() or {}).get("gpu") or {}
            if _g.get("vendor") in ("amd", "intel") and _g.get("engine"):
                non_nv = _g
    except Exception:
        non_nv = None
    if non_nv and IS_WIN:
        luid = _intel_luid(non_nv) if non_nv.get("vendor") == "intel" else _amd_luid(non_nv)
    if IS_WIN and (not non_nv or luid):
        gt = threading.Thread(target=_win_gpu_by_pid, args=(box, luid), daemon=True)
        gt.start()
    vr = {}
    if non_nv:
        vt = threading.Thread(target=lambda: vr.update(lin={}), daemon=True)
    else:
        vt = threading.Thread(target=lambda: vr.update(v=_vram(), lin=(_lin_gpu_by_pid() if not IS_WIN else {})), daemon=True)
    vt.start()
    m = _win_mem() if IS_WIN else _lin_mem()
    procs = _win_procs() if IS_WIN else _lin_procs()
    own = _own_pids(procs)
    vt.join(8)
    if gt:
        gt.join(6)
    gpu_pid = box.get("gpu") or vr.get("lin") or {}
    have_gpu_pid = bool(gpu_pid)
    vram = _vram_non_nvidia(non_nv, box.get("adapter")) if non_nv else vr.get("v")

    ram_used = m["ram_total"] - m["ram_avail"]
    commit = None
    if IS_WIN:
        commit = {"limit_gib": m["commit_limit"], "used_gib": m["commit_limit"] - m["commit_free"], "free_gib": m["commit_free"]}

    # 名前ごとにまとめる
    apps, mine_parts = {}, {}
    mine_ram = mine_com = mine_vram = 0.0
    mine_recl, recl_ok = 0.0, False      # エンジンの作業セットのうち，ファイルが元のページ（取り戻せる）．読めなければ None
    for pid, nm, ws, pv in procs:
        base = nm[:-4] if nm.lower().endswith(".exe") else nm
        v = gpu_pid.get(pid, 0.0) / G
        if pid in own:
            mine_ram += ws / G
            mine_com += pv / G
            mine_vram += v
            x = mine_parts.setdefault(_own_label(nm), {"name": _own_label(nm), "ram_gib": 0.0, "commit_gib": 0.0, "vram_gib": 0.0})
            x["ram_gib"] += ws / G
            x["commit_gib"] += pv / G
            x["vram_gib"] += v
            if IS_WIN and _own_label(nm) == "engine" and pid in PRIVWS:
                rc = max(0.0, (ws - PRIVWS[pid]) / G)
                x["reclaimable_gib"] = x.get("reclaimable_gib", 0.0) + rc
                mine_recl += rc
                recl_ok = True
            continue
        x = apps.setdefault(base, {"name": base, "n": 0, "ram_gib": 0.0, "commit_gib": 0.0, "vram_gib": 0.0})
        x["n"] += 1
        x["ram_gib"] += ws / G
        x["commit_gib"] += pv / G
        x["vram_gib"] += v
    running = any(pid in own and nm.lower().removesuffix(".exe") in OWN_NAMES for pid, nm, _w, _p in procs)
    key = (lambda a: -a["commit_gib"]) if IS_WIN else (lambda a: -a["ram_gib"])
    top = sorted(apps.values(), key=key)[:TOP_N]

    last = _last()
    seats = (last or {}).get("seats_gib")
    experts = (last or {}).get("experts_gib")
    # 起こし直すときの空き（動いている Sync-Strata の分は戻る）
    # 取り戻せる分（エンジンがファイルのマッピングで読んだページ）は Windows の空きに見えないが，ほかのアプリが求めれば戻る → 使える空き
    reclaim = mine_recl if (running and recl_ok) else None
    avail_usable = m["ram_avail"] + (reclaim or 0.0)
    avail_eff = avail_usable + ((mine_ram - (reclaim or 0.0)) if running else 0.0)
    cfree_eff = (m["commit_free"] + (mine_com if running else 0.0)) if IS_WIN else None
    now = None
    rw = None
    if last and experts:
        rw = ((non_nv or {}).get("name"), m["ram_total"]) if (IS_WIN and (non_nv or {}).get("vendor") == "amd") else None   # 11/22 レビュー L6 + 0.3.1 P0-3: Windows の Radeon だけ
        b, binding = _budget(avail_eff, cfree_eff, experts, seats, rw, last.get("ram_margin_gib"), last.get("budget_all"))
        _ss = (last or {}).get("seats_seen_gib")   # 12/12（(b) 案 1）: 表示の SSD の量は学んだ席で（枠 b は seats の計算のまま）
        now = {"budget_gib": b, "binding": binding, "on_file_gib": r2(max(0.0, experts - ((seats if _ss is None else _ss) or 0.0) - b))}
    for a in top:      # 閉じたら専門家をあと何 GiB 載せられるか
        a["gain_gib"] = 0.0
        if last and experts:
            b1, _ = _budget(avail_eff + a["ram_gib"], None if cfree_eff is None else cfree_eff + a["commit_gib"], experts, seats, rw,
                            last.get("ram_margin_gib"), last.get("budget_all"))
            a["gain_gib"] = max(0.0, b1 - now["budget_gib"])

    alerts = []
    named = lambda lst, k: [{"name": a["name"], "gib": r2(a[k])} for a in lst if a[k] >= 0.3][:3]   # noqa: E731
    if running and last and last.get("commit_limited"):      # 起動の記録は，いま動いているエンジンのときだけ
        alerts.append({"key": "commit_cut", "level": "bad", "from_gib": last["budget_physical_gib"], "to_gib": last["budget_gib"],
                       "commit_free_gib": last.get("commit_free_gib"), "at": last.get("at"),
                       "apps": named(sorted(apps.values(), key=lambda a: -a["commit_gib"]), "commit_gib")})
    # 12/02 案 B（修正対象 1）: SSD に残る量は，エンジンが実際に RAM に置いている量から（前は起動の前の見込みだけを見て，エンジンが空きの不足で
    # 枠を 17.20 GiB に縮め 2.8 GiB（11.6%）が SSD に残ったのに，見込みの 0.26 GiB（1.1%）で警告が出なかった）
    er = _engine_ram() if running else None
    onf = _on_file_now(last, er) if (running and last) else None
    if onf and (onf["pct"] > SSD_LEFT_PCT or onf["gib"] >= SSD_LEFT_GIB):
        cut = IS_WIN and last.get("commit_limited")
        alerts.append({"key": "ssd_left", "level": "warn", "gib": onf["gib"], "pct": onf["pct"], "at": last.get("at"), "src": onf["src"],
                       "planned_gib": last.get("on_file_gib"), "planned_pct": last.get("on_file_pct"),
                       "copy_gib": r2(onf["copy_gib"]), "planned_copy_gib": last.get("budget_gib"),
                       "apps": named(sorted(apps.values(), key=(lambda a: -a["commit_gib"]) if cut else (lambda a: -a["ram_gib"])),
                                     "commit_gib" if cut else "ram_gib")})
    # 12/02 案 B: 長い頼みを読むとき（prefill）に貸す席の専門家が RAM に入らず SSD から読む分（エンジンの記録の lend．無ければ起動の記録）
    lend = ((er or {}).get("lend") or (last or {}).get("lend")) if running else None
    if lend and float(lend.get("unkept_gib") or 0) >= LEND_SSD_GIB:
        alerts.append({"key": "prefill_ssd", "level": "warn", "gib": r2(float(lend["unkept_gib"])), "pct": lend.get("on_ssd_pct"),
                       "slots": lend.get("slots"), "kept": lend.get("kept"), "at": (last or {}).get("at"),
                       "apps": named(sorted(apps.values(), key=lambda a: -a["ram_gib"]), "ram_gib")})
    # 止まっているとき: いま起こすと削られる見込み．11/22 レビュー L6: 固定の上限で決まる（"pin"）ときは出さない（アプリを閉じても枠は増えない）
    if now and now["on_file_gib"] >= 0.5 and not running and now["binding"] != "pin":
        alerts.append({"key": "commit_tight" if now["binding"] == "commit" else "ram_tight", "level": "warn", "gib": now["on_file_gib"], "budget_gib": now["budget_gib"],
                       "free_gib": r2(cfree_eff if now["binding"] == "commit" else avail_eff),
                       "apps": named(sorted(apps.values(), key=(lambda a: -a["commit_gib"]) if now["binding"] == "commit" else (lambda a: -a["ram_gib"])),
                                     "commit_gib" if now["binding"] == "commit" else "ram_gib")})
    others_vram = None
    if vram and have_gpu_pid:
        others_vram = max(0.0, vram["used_gib"] - mine_vram)
    # 12/02 案 B: 名前の一覧からは閉じられないシステムの物（dwm など）を外す．数（others_vram＝使用中 − 自身）はそのまま
    user_apps = [a for a in apps.values() if a["name"].lower() not in VRAM_SYSTEM_PROCS]
    if others_vram is not None and others_vram >= 1.0:
        alerts.append({"key": "vram_taken", "level": "bad" if others_vram >= 2.0 else "warn", "gib": r2(others_vram),
                       "apps": named(sorted(user_apps, key=lambda a: -a["vram_gib"]), "vram_gib")})
    gpu_apps = [{"name": a["name"], "vram_gib": r2(a["vram_gib"])} for a in sorted(user_apps, key=lambda a: -a["vram_gib"]) if a["vram_gib"] >= 0.1][:5]

    def round_app(a):
        return {k: (r2(v) if isinstance(v, float) else v) for k, v in a.items()}
    return {
        "ok": True, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "os": "windows" if IS_WIN else "linux", "took_s": round(time.time() - t0, 2),
        "ram": {"total_gib": r2(m["ram_total"]), "avail_gib": r2(m["ram_avail"]), "used_gib": r2(ram_used),
                "reclaimable_gib": r2(reclaim), "avail_effective_gib": r2(avail_usable)},
        "commit": None if commit is None else {k: r2(v) for k, v in commit.items()},
        "vram": None if not vram else {"name": vram["name"], **{k: r2(v) for k, v in vram.items() if k != "name"}},
        "mine": {"running": running, "ram_gib": r2(mine_ram), "reclaimable_gib": r2(reclaim), "commit_gib": r2(mine_com) if IS_WIN else None,
                 "vram_gib": r2(mine_vram) if have_gpu_pid else None,
                 "parts": [round_app(x) for x in sorted(mine_parts.values(), key=lambda x: -x["ram_gib"])]},
        "others": {"ram_gib": r2(max(0.0, ram_used - mine_ram)), "commit_gib": r2(max(0.0, commit["used_gib"] - mine_com)) if commit else None,
                   "vram_gib": r2(others_vram)},
        "apps": [round_app(a) for a in top], "gpu_apps": gpu_apps, "last": last, "engine_ram": er, "now": now, "alerts": alerts,
    }


def main(argv):
    try:
        d = probe()
    except Exception as e:      # 画面は ok:false を見て「調べられません」と出す
        d = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    print(json.dumps(d, ensure_ascii=True))
    return 0 if d.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
