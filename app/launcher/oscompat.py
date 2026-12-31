#!/usr/bin/env python3
"""Windows と Linux の違いを 1 か所に（11/16 係 S2．Linux 版の配布のため）．

- Linux では subprocess の creationflags（Windows だけの引数）を外す．「窓なし・別のグループ」（0x08000000｜0x00000200）は
  start_new_session=True に読み替える（起こした端末を閉じても残る）．起動の道具のどのファイルもこれを最初に import する．
- プロセスの生まれた時刻（番号の使い回しの確かめ）・止め方・子の一覧・待ち受けている番号・RAM・CPU の機能を OS ごとに．
"""
import ctypes, os, signal, subprocess, sys, time

IS_WIN = os.name == "nt"
EXE = ".exe" if IS_WIN else ""

if not IS_WIN and not getattr(subprocess.Popen, "_s2_patched", False):
    _orig_init = subprocess.Popen.__init__

    def _init(self, *a, **kw):
        cf = kw.pop("creationflags", 0) or 0
        if cf & 0x00000208 and "start_new_session" not in kw:     # CREATE_NEW_PROCESS_GROUP / DETACHED_PROCESS
            kw["start_new_session"] = True
        _orig_init(self, *a, **kw)
    subprocess.Popen.__init__ = _init
    subprocess.Popen._s2_patched = True


# ---------------------------------------------------------------- プロセス
def proc_created(pid):
    """生まれた時刻（OS ごとの数．比べるだけに使う）．無い・終わったなら None"""
    if not pid:
        return None
    if IS_WIN:
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)
        if not h:
            return None
        try:
            c, e, kk, u = (ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong())
            if not k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(kk), ctypes.byref(u)):
                return None
            code = ctypes.c_ulong()
            if k32.GetExitCodeProcess(h, ctypes.byref(code)) and code.value != 259:
                return None
            return c.value
        finally:
            k32.CloseHandle(h)
    try:
        st = open(f"/proc/{int(pid)}/stat", encoding="utf-8", errors="replace").read()
    except OSError:
        return None
    rest = st[st.rindex(")") + 2:].split()
    if rest[0] in ("Z", "X"):          # 終わって片づけ待ち
        return None
    return int(rest[19])              # starttime（起動からの clock tick）


def terminate(pid):
    if IS_WIN:
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x0001 | 0x1000, False, pid)
        if not h:
            return False
        ok = bool(k32.TerminateProcess(h, 1))
        k32.CloseHandle(h)
        return ok
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return False
    for _ in range(30):                # 3 秒待って残っていれば SIGKILL
        time.sleep(0.1)
        if proc_created(pid) is None:
            return True
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    return True


def proc_pairs():
    """(番号, 親の番号) の一覧"""
    if IS_WIN:
        class PE(ctypes.Structure):
            _fields_ = [("dwSize", ctypes.c_ulong), ("cntUsage", ctypes.c_ulong), ("th32ProcessID", ctypes.c_ulong),
                        ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", ctypes.c_ulong), ("cntThreads", ctypes.c_ulong),
                        ("th32ParentProcessID", ctypes.c_ulong), ("pcPriClassBase", ctypes.c_long), ("dwFlags", ctypes.c_ulong),
                        ("szExeFile", ctypes.c_wchar * 260)]
        k32 = ctypes.windll.kernel32
        k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        snap = k32.CreateToolhelp32Snapshot(0x2, 0)
        pairs = []
        try:
            e = PE()
            e.dwSize = ctypes.sizeof(PE)
            ok = k32.Process32FirstW(ctypes.c_void_p(snap), ctypes.byref(e))
            while ok:
                pairs.append((e.th32ProcessID, e.th32ParentProcessID))
                ok = k32.Process32NextW(ctypes.c_void_p(snap), ctypes.byref(e))
        finally:
            k32.CloseHandle(ctypes.c_void_p(snap))
        return pairs
    pairs = []
    for d in os.listdir("/proc"):
        if d.isdigit():
            try:
                st = open(f"/proc/{d}/stat", encoding="utf-8", errors="replace").read()
                pairs.append((int(d), int(st[st.rindex(")") + 2:].split()[1])))
            except (OSError, ValueError, IndexError):
                continue
    return pairs


# ---------------------------------------------------------------- 待ち受け・RAM・CPU
def listen_ports():
    """待ち受けている TCP の番号の集まり（つなぎに行かずに OS に聞く）．読めなければ None"""
    out = set()
    if IS_WIN:
        try:
            ip = ctypes.windll.iphlpapi
        except (AttributeError, OSError):
            return None
        for af in (2, 23):
            size = ctypes.c_ulong(0)
            ip.GetExtendedTcpTable(None, ctypes.byref(size), False, af, 3, 0)
            if not size.value:
                continue
            buf = ctypes.create_string_buffer(size.value + 4096)
            size = ctypes.c_ulong(len(buf))
            if ip.GetExtendedTcpTable(buf, ctypes.byref(size), False, af, 3, 0) != 0:
                return None
            n = ctypes.c_ulong.from_buffer_copy(buf.raw[:4]).value
            rowlen, port_off = (24, 8) if af == 2 else (56, 20)
            for i in range(n):
                o = 4 + i * rowlen + port_off
                out.add(int.from_bytes(buf.raw[o:o + 2], "big"))
        return out
    try:
        for f in ("/proc/net/tcp", "/proc/net/tcp6"):
            if not os.path.exists(f):
                continue
            with open(f, encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()[1:]
            for line in lines:
                p = line.split()
                if len(p) > 3 and p[3] == "0A":          # LISTEN
                    out.add(int(p[1].rsplit(":", 1)[1], 16))
        return out
    except OSError:
        return None


def mem_gib():
    """(全体, 空き) GiB"""
    if IS_WIN:
        class MS(ctypes.Structure):
            _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                        ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong), ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("x", ctypes.c_ulonglong)]
        m = MS()
        m.l = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return m.total / 1024 ** 3, m.avail / 1024 ** 3
    kv = {}
    with open("/proc/meminfo", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            k, _, v = line.partition(":")
            kv[k] = int(v.split()[0]) * 1024
    return kv.get("MemTotal", 0) / 1024 ** 3, kv.get("MemAvailable", kv.get("MemFree", 0)) / 1024 ** 3


def installed_mem_gib():
    """積んでいる RAM（GiB）．11/16: 内蔵 GPU が取る分（UMA）などで見える量が減っても，段はこれで決める．取れなければ None．
    Windows: GetPhysicallyInstalledSystemMemory（無ければ Win32_PhysicalMemory の Capacity の合計）．
    Linux: /sys/devices/system/memory のブロックの数×大きさ（取れなければ None．呼ぶ側が見える量の段にする）"""
    try:
        o = os.environ.get("SYNC_RAM_INSTALLED_GIB")            # 試し用
        if o:
            return float(o)
    except ValueError:
        pass
    if IS_WIN:
        try:
            kb = ctypes.c_ulonglong(0)
            if ctypes.windll.kernel32.GetPhysicallyInstalledSystemMemory(ctypes.byref(kb)) and kb.value:
                return round(kb.value / 1024 ** 2, 1)
        except (AttributeError, OSError):
            pass
        try:
            out = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                                  "(Get-CimInstance Win32_PhysicalMemory | Measure-Object Capacity -Sum).Sum"],
                                 capture_output=True, text=True, encoding="utf-8", errors="replace",
                                 timeout=30, creationflags=0x08000000).stdout.strip()
            return round(int(out) / 1024 ** 3, 1) if out.isdigit() and int(out) > 0 else None
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return None
    base = "/sys/devices/system/memory"
    try:
        with open(os.path.join(base, "block_size_bytes"), encoding="utf-8", errors="replace") as fh:
            bs = int(fh.read().strip(), 16)
        n = 0
        for d in os.listdir(base):
            if d.startswith("memory") and d[6:].isdigit():
                try:
                    with open(os.path.join(base, d, "online"), encoding="utf-8", errors="replace") as fh:
                        if fh.read().strip() != "1":
                            continue
                except OSError:
                    pass
                n += 1
        return round(n * bs / 1024 ** 3, 1) if n else None
    except (OSError, ValueError):
        return None


def cpu_flags():
    """(AVX2, AVX-512F)"""
    if IS_WIN:
        k32 = ctypes.windll.kernel32
        return bool(k32.IsProcessorFeaturePresent(40)), bool(k32.IsProcessorFeaturePresent(41))
    try:
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as fh:
            fl = next((l.split(":", 1)[1].split() for l in fh if l.startswith("flags")), [])
    except OSError:
        fl = []
    return "avx2" in fl, "avx512f" in fl


# 12/30 0.3.0 (Intel Core Ultra 7 155U / Meteor Lake polish):
# Windows IsProcessorFeaturePresent() has no PF_AVX_VNNI constant, so detect VEX AVX-VNNI safely without
# allocating executable memory (zero AV/HVCI/CFG risk):
# - Linux: exact kernel-reported "avx_vnni" flag in /proc/cpuinfo.
# - Windows: require OS AVX2 support (PF_AVX2_INSTRUCTIONS_AVAILABLE=40) plus known Intel Family 6 / AMD Zen 5+ models.
_INTEL_AVXVNNI_MODELS = frozenset({
    0x8F,  # Sapphire Rapids
    0x97, 0x9A, 0xBE,  # Alder Lake / Alder Lake-N
    0xAD, 0xAE, 0xAF,  # Granite Rapids / Sierra Forest
    0xAA, 0xAC,  # Meteor Lake (e.g. Core Ultra 7 155U = Family 6 Model 170)
    0xB5, 0xBD, 0xC5, 0xC6,  # Arrow Lake / Lunar Lake
    0xB7, 0xBA, 0xBF,  # Raptor Lake / Raptor Lake Refresh
    0xCC, 0xD5,  # Panther Lake / Wildcat Lake
    0xCF,  # Emerald Rapids
    0xDD,  # Clearwater Forest
})


def _avx_vnni_from_cpu_id(vendor, identifier):
    """Pure helper: classify AVX-VNNI support from Windows registry VendorIdentifier + Identifier."""
    import re
    v = str(vendor or "").strip()
    ident = str(identifier or "").strip()
    m = re.search(r"Family\s+(\d+)\s+Model\s+(\d+)", ident, re.I)
    if not m:
        return False
    fam, model = int(m.group(1)), int(m.group(2))
    if v == "GenuineIntel" and fam == 6:
        return model in _INTEL_AVXVNNI_MODELS
    if v == "AuthenticAMD" and fam >= 26:  # Zen 5+ (Family 0x1A)
        return True
    return False


def cpu_avx_vnni():
    """Return True when the CPU supports VEX AVX-VNNI (vpdpbusd without AVX-512)."""
    ov = (os.environ.get("SYNC_CPU_AVXVNNI") or "").strip().lower()
    if ov in ("1", "true", "yes"):
        return True
    if ov in ("0", "false", "no"):
        return False
    if IS_WIN:
        try:
            if not bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(40)):
                return False
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                vendor = winreg.QueryValueEx(k, "VendorIdentifier")[0]
                ident = winreg.QueryValueEx(k, "Identifier")[0]
            return _avx_vnni_from_cpu_id(vendor, ident)
        except Exception:
            return False
    try:
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as fh:
            fl = next((l.split(":", 1)[1].split() for l in fh if l.startswith("flags")), [])
    except OSError:
        fl = []
    return "avx_vnni" in fl


def cpu_flags_ext():
    """(AVX2, AVX-512F, AVX-VNNI) — backwards-compatible companion to cpu_flags()."""
    avx2, avx512 = cpu_flags()
    return avx2, avx512, cpu_avx_vnni()


_SID = []


def sys32(exe):
    """Windows の System32 の道具の道（名前だけで起こすと，同梱の python の置き場と今のフォルダーが先に探される．12/14 エンジン 2 の小 2）"""
    return os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", exe)


def current_sid():
    """今のプロセスの利用者の SID（"S-1-5-21-…"）．Windows 以外・読めない時は None．
    12/14 エンジン 3（0.2.1 #18c．GitHub #21・作者の決め 02:13：両方入れる）: restrict は前は %USERNAME% の名前で許していた．名前が利用者で
    ない物に当たると（例：利用者名が PC の名前と同じ → PC〈ドメイン〉の SID に許しが付く．12/14 にこの PC で確かめた），継承を外した
    フォルダーに利用者が入れなくなり，procs.json を読めず書けず，起動が毎回落ちた．名前でなく SID で許す"""
    if not IS_WIN:
        return None
    if _SID:
        return _SID[0]
    try:
        r = subprocess.run([sys32("whoami.exe"), "/user", "/fo", "csv", "/nh"], capture_output=True, timeout=15, creationflags=0x08000000)
        last = r.stdout.decode("ascii", "replace").strip().splitlines()[-1]
        sid = last.rsplit(",", 1)[-1].strip().strip('"')
    except (OSError, subprocess.SubprocessError, IndexError):
        return None
    if not sid.startswith("S-1-"):
        return None
    _SID.append(sid)
    return sid


def rw_ok(p):
    """今の利用者が p（フォルダーかファイル）を読み書きできるか（中身は変えない．フォルダーは小さな印を作って消す）"""
    try:
        if os.path.isdir(p):
            os.listdir(p)
            t = os.path.join(p, f".rw-check-{os.getpid()}")
            with open(t, "w", encoding="utf-8") as f:
                f.write("x")
            os.remove(t)
        else:
            with open(p, "rb") as f:
                f.read(1)
            with open(p, "ab"):
                pass
        return True
    except OSError:
        return False


def reset_acl(p):
    """p とその下の ACL を，上のフォルダーから受け継ぐ形に戻す（持ち主は締め出されていても ACL を書き直せる）"""
    if IS_WIN:
        subprocess.run([sys32("icacls.exe"), p, "/reset", "/T", "/C", "/Q"], capture_output=True, creationflags=0x08000000)


def restrict(p):
    """このファイル（やフォルダー）を今の利用者だけが読めるようにする．付けた後に読み書きを確かめ，できなければ元の
    （受け継ぐ）形に戻して False を返す（12/14 #18c．利用者は SID で指す．SID が読めない時だけ前と同じ %USERNAME%）"""
    if IS_WIN:
        sid = current_sid()
        who = f"*{sid}" if sid else os.environ.get("USERNAME")
        if not who:
            return False
        r = subprocess.run([sys32("icacls.exe"), p, "/inheritance:r", "/grant:r", f"{who}:(OI)(CI)F" if os.path.isdir(p) else f"{who}:F"],
                           capture_output=True, creationflags=0x08000000)
        if not rw_ok(p):
            reset_acl(p)
            return False
        return r.returncode == 0
    try:
        os.chmod(p, 0o700 if os.path.isdir(p) else 0o600)
        return True
    except OSError:
        return False


def open_url(url):
    """既定のブラウザーで開く"""
    if IS_WIN:
        os.startfile(url)
    else:
        subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def default_home():
    """SYNC_HOME の既定（Windows: %LOCALAPPDATA%\\SyncStrata，Linux: $XDG_CONFIG_HOME/SyncStrata＝~/.config/SyncStrata）"""
    if IS_WIN:
        return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "SyncStrata")
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "SyncStrata")


def default_models_dir(home):
    """モデルの置き場の既定（Windows: SYNC_HOME\\models，Linux: $XDG_DATA_HOME/SyncStrata/models＝~/.local/share/SyncStrata/models．
    大きいので設定の置き場（~/.config）には置かない）"""
    if IS_WIN:
        return os.path.join(home, "models")
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "SyncStrata", "models")
