#!/usr/bin/env python3
"""対応環境の調べとエンジンの種類の決め方（11/15 夜．作者の決めで，GTX 10 と Radeon も配布の前に組む範囲に広げた）．

  sync env [--json]      調べの結果（setup も最後にこれを流す．setup は結果の engine で入れるエンジンの部品を 1 つ選ぶ）
  status --json の env，up の前（blockers があれば起こさない），doctor の出力に使う．

決まり（エンジンの担当の見立て．変えるのは下の表だけ）:
  - NVIDIA（nvidia-smi の compute_cap）: ENGINE_BY_CC の表で engine を決める．
      7.5 以上＝cuda13（7.5＝RTX 20・GTX 16 と 12 以上＝RTX 50 は「動く見込み・未確認」の注意．TURING は 1 か所で断るに戻せる），
      6.0〜7.4＝cuda12（Tesla P100・GTX 10・V100・Titan V．試験的．P100 は 11/18 に入れた）．それ以外は対応外．
      P100 を入れるとき（CUDA 12 のキットに sm_60 が入ったら）: ENGINE_BY_CC の (6.1, 7.5, ...) を (6.0, 7.5, ...) に，setup.sh の NV_TABLE の 6.1 7.5 を 6.0 7.5 に（gpu_p100 の断りは cc 6.0 が表に無いときだけ出るので残してよい）．ドライバーの下限は engine ごと（DRIVER_MIN）．
  - NVIDIA が無いとき Radeon（表示アダプターの名前．レジストリの表示アダプターの欄＝管理者なしで読める）: RADEON の表で
      RX 9000＝hip-rx9070，RX 7000＝hip-rdna3，RX 6000＝hip-rdna2（どれも試験的）．古い世代は対応外．
    内蔵の Radeon は対応外（Windows は 11/16 に決定．HIP の decode の最初で GPU が落ちる．Strix Halo＝Radeon 8060S などだけ Windows・Linux とも対応）．
    単体の Radeon と内蔵の両方がある PC は単体を使う（HIP の装置の番号は strata-device --list-devices で選ぶ＝hip_ordinal）．
    NVIDIA と Radeon の両方があるときは対応する NVIDIA（11/18 W8: NVIDIA が全部対応外のときだけ Radeon を見る）．
    GPU が複数のときは，対応する物の中で，試験的でない物を先に，その中で VRAM の大きい物（同じなら新しい世代）を 1 枚使う（このアプリは VRAM が大きいほど席が増えて速い）．
  - CPU に AVX2 が無い → 止める．AVX-512 が無いのは対応（doctor に 1 行）．
  - VRAM・RAM が推奨より少ない → 止めずに注意．
出すのは鍵と値（文は画面の側で訳す．CLI と setup は下の TEXTS）．結果の engine＝入れる・使うエンジンの部品（engine-<engine>）．
試すとき: 環境変数 SYNC_ENV_OVERRIDE に JSON で調べの結果を差し替える．例
  {"gpus": [], "adapters": []}（GPU なし）  {"gpus": [{"name": "GTX 1080", "cc": 6.1, "driver": 581.0, "vram_gib": 8}]}
  {"gpus": [], "adapters": [{"name": "AMD Radeon RX 7800 XT", "vram_gib": 16}]}  {"avx2": false}
"""
import ctypes, json, os, re, struct, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import oscompat as OS  # noqa: E402  11/16 S2: Linux でも同じ調べ（RAM・CPU の機能・Radeon の見分けは OS ごと）
import ramtier  # noqa: E402  11/27 エンジン 3: RAM の段の境界（下の段＋1．3 か所で同じ式）

# ---- 表（ここだけを直す）
TURING = "warn"               # RTX 20・GTX 16（compute_cap 7.5）: "warn"＝動く見込み・未確認として通す／"block"＝断る（エンジンの担当の読み取りで問題が出たら）
# compute_cap の範囲 → (engine, 種類)．種類: ok＝対応／untested＝動く見込み・未確認／experimental＝試験的
ENGINE_BY_CC = [
    (12.0, 99.0, "cuda13", "untested"),     # RTX 50
    (8.6, 12.0, "cuda13", "ok"),            # RTX 30・40
    (8.0, 8.6, "cuda13", "untested"),       # A100・A30 など（11/16: キットに PTX sm_75・86 があり JIT で動く見込み．未確認）
    (7.5, 7.6, "cuda13", "turing"),         # RTX 20・GTX 16（TURING で切り替え）
    (6.0, 7.5, "cuda12", "experimental"),   # Tesla P100（6.0．11/18 本人の決定で試し．実機での生成は未確認）・GTX 10（6.1）・V100・Titan V（7.0）．11/18 W8: Volta を足した（本家 NVIDIA_V100.md．CUDA 12 のエンジン）
]                                           # 6.0（Tesla P100）は入れない＝対応外（CUDA 12 のキットは sm_61 と sm_70 だけで，sm_60 のコードは無い見込み．未確認）
# ドライバーの下限（版は「.」で分けて数で比べる．足りない部分は 0）．Linux は係 L の setup.sh の DRIVER_MIN と同じ（11/16 エンジン 3 の答え）．
DRIVER_MIN_WIN = {"cuda13": "580", "cuda12": "576.57"}   # 11/16: cu12 のキットは toolkit 12.9.1 で組む（その toolkit driver が Windows 576.57．GTX 10 は R580 まで対応）
DRIVER_MIN_LINUX = {"cuda13": "580.95.05", "cuda12": "575.57.08"}
DRIVER_MIN = DRIVER_MIN_WIN if os.name == "nt" else DRIVER_MIN_LINUX


def _ver(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v)))


def driver_ok(have, need):
    a, b = _ver(have), _ver(need)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) >= b + (0,) * (n - len(b))
# Radeon の名前 → engine（上から順に見る．内蔵の「Radeon(TM) Graphics」などはどれにも当たらない＝対応外）
RADEON = [
    (r"\b(?:RX\s*9\d{3}[MS]?|(?:AI\s+)?PRO\s+R9\d{3})\b", "hip-rx9070"),  # RDNA4: RX 9060/9070 (XT), AI PRO R9700
    (r"\b(?:RX\s*7\d{3}[MS]?|PRO\s+W7\d{3})\b", "hip-rdna3"),             # RDNA3: RX 7600-7900 (XT/XTX/M/S), PRO W7xxx
    (r"\b(?:RX\s*6\d{3}[MS]?|PRO\s+W6\d{3})\b", "hip-rdna2"),             # RDNA2: RX 6400-6950 (XT/M/S), PRO W6xxx
]
# Radeon の device ID の範囲 → engine（名前より先に見る．古い pci.ids の PC で名前が出なくても見分けられる）．
# 係 L の setup.sh の RADEON_IDS・AMD_IGPU_IDS と同じ表（s2/check_gpu_tables.py が食い違いを見る）
RADEON_IDS = [
    (0x7550, 0x755f, "hip-rx9070"), (0x7590, 0x759f, "hip-rx9070"),
    (0x7440, 0x745f, "hip-rdna3"), (0x7470, 0x747f, "hip-rdna3"), (0x7480, 0x749f, "hip-rdna3"),
    (0x73a0, 0x73bf, "hip-rdna2"), (0x73c0, 0x73df, "hip-rdna2"), (0x73e0, 0x73ff, "hip-rdna2"), (0x7420, 0x743f, "hip-rdna2"),
    (0x1586, 0x1586, "hip-rdna3"),      # 11/16: Strix Halo（Ryzen AI Max の内蔵 Radeon．gfx1151．Windows・Linux とも対応＝本人の決定．rdna3 のキットに gfx1151 が入っている）
]
AMD_IGPU_IDS = {0x15d8, 0x15dd, 0x1636, 0x1638, 0x164c, 0x15e7, 0x1681, 0x164e, 0x15bf, 0x15c8, 0x150e, 0x1506, 0x163f, 0x13c0}
# 11/16 係 S3: Windows の内蔵 Radeon（本人の決定）．HIP の decode の最初で GPU が落ちる（ホストと旗でやり取りする所が，メモリを共有する内蔵 GPU では動かない．
# 上流 docs/AMD_HIP.md 134・140〜141 行）．対応する内蔵は Strix Halo（gfx1151．Radeon 8060S・8050S・8040S．rdna3 のキットに gfx1151 が入っている）だけ．
# 下の表は Windows だけ（Linux は setup.sh と同じ AMD_IGPU_IDS のまま．check_gpu_tables.py は AMD_IGPU_IDS だけ setup.sh と照らす）．Strix Halo は両 OS で対応（RADEON_IDS に入れた．IGPU_OK_* は内蔵の印と名前の見分け用）
AMD_IGPU_IDS_WIN_EXTRA = {0x164f, 0x1900, 0x1901, 0x1114, 0x1902}   # Phoenix・Hawk Point の別の型，Krackan Point（上の表にある物に足す）
IGPU_OK_WIN = {0x1586: "hip-rdna3"}                                 # Strix Halo
IGPU_OK_NAME = r"radeon\s*(\(tm\))?\s*80[456]0s"                    # ID が取れない PC 用
IGPU_NAME_RE = (r"radeon\s*(\(tm\))?\s*graphics|radeon graphics|vega \d+ graphics"
                r"|radeon\s*(\(tm\))?\s*\d{3}m\b")                      # 型番の無い名前，780M・890M・680M など
HIP_IGPU_ARCHS = {"gfx1035", "gfx1036", "gfx1037", "gfx1103", "gfx1150", "gfx1151", "gfx1152", "gfx90c"}   # strata-device の arch で内蔵と見る物
# C23-HIP-2 (paired with 68d8601 P1-H8 + multi-warp release fences): Linux HIP archs verified safe for AMD_SERIALIZE_KERNEL=0
HIP_SAFE_NO_SERIALIZE_ARCHS = frozenset({"gfx1100", "gfx1101", "gfx1102", "gfx1151", "gfx1200", "gfx1201"})
HIP_RUNTIME_BESIDE = ("amdhip64_7.dll", "amd_comgr.dll")
_SEM_FAILCRITICALERRORS = 0x0001
_SEM_NOGPFAULTERRORBOX = 0x0002
# 12/30 0.3.0 Vulkan Option 1: Intel Arc / Intel Core Ultra Xe iGPU / AMD non-HIP (680M gfx1035, RDNA1, Vega) / explicit override
VIRTUAL_ADAPTER_RE = re.compile(
    r"microsoft basic|llvmpipe|swiftshader|vmware|virtualbox|parsec|meta virtual|citrix|remote display|rdpdd",
    re.I,
)
LEGACY_NV_ADAPTER_RE = re.compile(
    r"\b(?:geforce\s+)?(?:gtx|gt|gts)\s*[1-9]\d{2}\b|\bquadro\s+[km]\d+|\btesla\s+(?:[km]\d+|p100)\b",
    re.I,
)
INTEL_DISCRETE_ARC_RE = re.compile(r"\barc(?:\(tm\))?\s+(?:pro\s+)?[ab]\d{3}\b", re.I)
INTEL_DISCRETE_ARC_RANGES = ((0x5690, 0x56CF), (0xE200, 0xE22F))
GPU_DEVICE_RE = re.compile(r"^(cuda|hip|vulkan):(\d+)$")


def _opt_vram(v):
    if v is None:
        return None
    try:
        f = float(v)
        return round(f, 1) if f > 0 else None
    except (TypeError, ValueError):
        return None


def parse_gpu_device(value):
    """Parse persistent/CLI `gpu_device` ('auto'|''|'cuda:0'|'hip:0'|'vulkan:0') -> (backend, index) or None."""
    if value is None:
        return None
    s = str(value).strip().lower()
    if s in ("", "auto"):
        return None
    m = GPU_DEVICE_RE.fullmatch(s)
    if not m:
        raise ValueError("auto または cuda:0・hip:0・vulkan:0 の形で指定してください")
    return m.group(1), int(m.group(2))


def gpu_choices(facts=None):
    """Enumerate every usable GPU/backend choice on the host using the shared JSON contract:
    [{"id": "<backend>:<index>", "backend": "cuda"|"hip"|"vulkan", "vendor": "nvidia"|"amd"|"intel",
      "index": <int>, "name": "<gpu name>", "vram_gib": <float|null>, "integrated": <bool>}]."""
    f = facts if facts is not None else probe()
    win = f.get("os", "windows" if os.name == "nt" else "linux") == "windows"
    choices = []
    seen_ids = set()

    def _add(backend, vendor, index, name, vram_gib, integrated):
        idx = int(index)
        cid = f"{backend}:{idx}"
        if cid in seen_ids:
            return
        seen_ids.add(cid)
        choices.append({
            "id": cid,
            "backend": backend,
            "vendor": vendor,
            "index": idx,
            "name": str(name or f"{vendor.upper()} GPU {idx}"),
            "vram_gib": _opt_vram(vram_gib),
            "integrated": bool(integrated),
        })

    # 1. Runnable CUDA NVIDIA GPUs
    gpus = f.get("gpus") or []
    for pos, g in enumerate(gpus):
        if _is_virtual_adapter(g):
            continue
        try:
            cc = float(g.get("cc", 0))
        except (TypeError, ValueError):
            cc = 0.0
        eng = next((e for lo, hi, e, _ in ENGINE_BY_CC if lo <= cc < hi), None)
        if not eng:
            continue
        ok, _ = _nvidia_cuda_runnable(g, eng, f)
        if not ok:
            continue
        g_nv = dict(g, vendor="nvidia", integrated=False)
        if _too_small(g_nv, eng, f) and not low_vram(eng, g_nv, f):
            continue
        idx = int(g.get("index")) if g.get("index") is not None else pos
        _add("cuda", "nvidia", idx, g.get("name"), g.get("vram_gib"), False)

    # 2. Runnable AMD HIP GPUs (when HIP runtime is available)
    adapters = f.get("adapters") or []
    hip_ok = f.get("hip_runtime_ok", True) is not False
    if hip_ok:
        hip_cands = []
        for a in adapters:
            if _is_virtual_adapter(a):
                continue
            ven = str(a.get("vendor_id") or "").strip().lower()
            nm = str(a.get("name") or "")
            is_amd = (ven == "0x1002") or bool(re.search(r"radeon|\bamd\b", nm, re.I))
            if not is_amd:
                continue
            eng, _, integrated = amd_class(a, win)
            if not eng:
                continue
            g_amd = dict(a, vendor="amd", integrated=bool(integrated))
            if _too_small(g_amd, eng, f):
                continue
            hip_cands.append((bool(integrated), a))
        # Discrete AMD HIP cards first (matching pick_hip_ordinal / strata-device preference)
        hip_cands.sort(key=lambda item: item[0])
        for pos, (integrated, a) in enumerate(hip_cands):
            idx = int(a["hip_index"]) if isinstance(a.get("hip_index"), int) else pos
            _add("hip", "amd", idx, a.get("name"), a.get("vram_gib"), integrated)

    # 3. Vulkan-capable physical GPUs (deduplicated across gpus + adapters; discrete before integrated)
    vk_enabled = bool(engine_caps("vulkan", f)) or requested_backend(f) == "vulkan"
    if vk_enabled:
        vk_cands = []
        nv_from_gpus = False
        for g in gpus:
            if _is_virtual_adapter(g):
                continue
            nv_from_gpus = True
            try:
                cc_val = float(g.get("cc")) if g.get("cc") is not None else None
            except (TypeError, ValueError):
                cc_val = None
            if cc_val is not None and cc_val < 6.1:
                continue
            vk_cands.append((False, "nvidia", g.get("name"), g.get("vram_gib")))
        for a in adapters:
            if _is_virtual_adapter(a):
                continue
            nm = str(a.get("name") or "")
            ven = str(a.get("vendor_id") or "").strip().lower()
            is_nv = (ven == "0x10de") or bool(re.search(r"nvidia|geforce|quadro|tesla|rtx|gtx", nm, re.I))
            if is_nv:
                if nv_from_gpus or LEGACY_NV_ADAPTER_RE.search(nm):
                    continue
                vk_cands.append((False, "nvidia", nm, a.get("vram_gib")))
                continue
            is_amd = (ven == "0x1002") or bool(re.search(r"radeon|\bamd\b", nm, re.I))
            if is_amd:
                _, _, integrated = amd_class(a, win)
                vk_cands.append((bool(integrated), "amd", nm, a.get("vram_gib")))
                continue
            if _is_intel_adapter(a):
                vk_cands.append((_is_intel_integrated(a), "intel", nm, a.get("vram_gib")))
                continue
        vk_cands.sort(key=lambda item: item[0])
        for pos, (integrated, vendor, name, vram) in enumerate(vk_cands):
            _add("vulkan", vendor, pos, name, vram, integrated)

    return choices


def resolve_gpu_choice(gpu_device, choices=None, facts=None):
    """Match a `gpu_device` string against `gpu_choices`.
    Returns (choice_dict_or_None, warning_or_None). Missing/invalid device falls back cleanly to auto."""
    try:
        parsed = parse_gpu_device(gpu_device)
    except ValueError as e:
        return None, f"gpu_device={gpu_device!r} is invalid ({e}); falling back to auto"
    if parsed is None:
        return None, None
    want_id = f"{parsed[0]}:{parsed[1]}"
    avail = list(choices) if choices is not None else gpu_choices(facts)
    for ch in avail:
        if ch.get("id") == want_id:
            return dict(ch), None
    avail_ids = ", ".join(c.get("id", "") for c in avail) or "none"
    return None, f"gpu_device={want_id!r} was not found on this PC (available: {avail_ids}); falling back to auto"


def engine_kind_for_choice(choice, facts=None):
    """Resolve the engine component kind ('cuda13'|'cuda12'|'hip-rx9070'|'hip-rdna3'|'hip-rdna2'|'vulkan') for a gpu_choice."""
    if not isinstance(choice, dict):
        return None
    bk = choice.get("backend")
    if bk == "vulkan":
        return "vulkan"
    f = facts if isinstance(facts, dict) else {}
    if bk == "cuda":
        idx = choice.get("index")
        for pos, g in enumerate(f.get("gpus") or []):
            gi = int(g.get("index")) if g.get("index") is not None else pos
            if gi == idx:
                try:
                    cc = float(g.get("cc", 0))
                except (TypeError, ValueError):
                    cc = 0.0
                for lo, hi, eng, _ in ENGINE_BY_CC:
                    if lo <= cc < hi:
                        return eng
        return "cuda13"
    if bk == "hip":
        win = f.get("os", "windows" if os.name == "nt" else "linux") == "windows"
        want_name = str(choice.get("name") or "").strip().lower()
        hip_matches = []
        for a in f.get("adapters") or []:
            if _is_virtual_adapter(a):
                continue
            ven = str(a.get("vendor_id") or "").strip().lower()
            nm = str(a.get("name") or "")
            if (ven == "0x1002") or re.search(r"radeon|\bamd\b", nm, re.I):
                eng, _, integrated = amd_class(a, win)
                if eng:
                    hip_matches.append((bool(integrated), nm.strip().lower(), eng))
        hip_matches.sort(key=lambda item: item[0])
        idx = choice.get("index")
        if isinstance(idx, int) and 0 <= idx < len(hip_matches):
            return hip_matches[idx][2]
        for _, nm, eng in hip_matches:
            if nm == want_name:
                return eng
        return "hip-rdna3"
    return None


def apply_gpu_device(ev, gpu_device):
    """Apply persistent/CLI `gpu_device` onto an existing `check()` result dict.
    Returns (updated_ev, matched_choice_or_None, warning_or_None). Never mutates `ev` in place."""
    if not isinstance(ev, dict):
        return ev, None, None
    choices = ev.get("gpu_choices")
    if choices is None:
        choices = gpu_choices(ev.get("facts"))
    ch, warn = resolve_gpu_choice(gpu_device, choices=choices, facts=ev.get("facts"))
    if ch is None:
        return ev, None, warn
    eng = engine_kind_for_choice(ch, ev.get("facts"))
    out = dict(ev)
    out["ok"] = bool(ev.get("facts", {}).get("avx2", True))
    out["blockers"] = [b for b in (ev.get("blockers") or []) if b.get("key") == "no_avx2"]
    out["engine"] = eng
    out["backend"] = ch["backend"]
    out["gpu_device"] = ch["id"]
    out["gpu_choices"] = choices
    g_out = {
        "name": ch["name"],
        "vendor": ch["vendor"],
        "kind": "manual",
        "vram_gib": ch["vram_gib"],
        "engine": eng,
        "backend": ch["backend"],
        "integrated": bool(ch["integrated"]),
        "index": int(ch["index"]),
    }
    if ch["integrated"] and ch["vram_gib"] is not None and float(ch["vram_gib"]) < _min_vram_gib() and shared_memory_ok(eng, ev.get("facts")):
        g_out["vram_dedicated_gib"] = ch["vram_gib"]
        g_out["vram_gib"] = None
    out["gpu"] = g_out
    return out, ch, None


def requested_backend(facts=None):
    """Explicit backend override via facts['backend_override'] or SYNCSTRATA_BACKEND ('vulkan'|'hip'|'cuda'|None)."""
    raw = (facts or {}).get("backend_override") if isinstance(facts, dict) else None
    if not raw:
        raw = os.environ.get("SYNCSTRATA_BACKEND")
    s = str(raw or "").strip().lower()
    if s in ("vulkan", "vk"):
        return "vulkan"
    if s in ("hip", "rocm"):
        return "hip"
    if s in ("cuda", "cuda13", "cuda12"):
        return "cuda"
    return None


def backend_for_engine(eng):
    """Map engine component kind ('cuda13', 'hip-rdna3', 'vulkan', ...) -> backend family ('cuda'|'hip'|'vulkan'|None)."""
    s = str(eng or "").strip().lower()
    if not s:
        return None
    if s == "vulkan" or s.startswith("vulkan-"):
        return "vulkan"
    if s.startswith("hip"):
        return "hip"
    if s.startswith("cuda"):
        return "cuda"
    return None


def _norm_gfx_arch(arch):
    """Normalize 'gfx1151:xnack-' -> 'gfx1151' (empty string if missing)."""
    if not arch:
        return ""
    return str(arch).strip().lower().split(":", 1)[0]
VRAM_WARN_GIB, RAM_WARN_GIB = 12, 32   # 11/15 本人: 推奨は RAM 32 GB・VRAM 12 GB．それ未満は注意
EXIT_UNSUPPORTED = 8          # up の終了コード（対応外）

TEXTS = {   # 鍵 → (英語, 日本語, 中国語)．{gpu} などは値で埋める
    "no_gpu": ("No supported GPU was found. An NVIDIA GTX 10 series or newer, or an AMD Radeon RX 6000 series or newer is needed.",
               "対応する GPU が見つかりません。NVIDIA の GTX 10 シリーズ以降か、Radeon の RX 6000 シリーズ以降が必要です。",
               "未找到支持的显卡。需要 NVIDIA GTX 10 系列或更新，或 AMD Radeon RX 6000 系列或更新。"),
    "gpu_too_old": ("This GPU ({gpu}) is not supported. An NVIDIA GTX 10 series or newer, or a Radeon RX 6000 series or newer is needed.",
                    "この GPU（{gpu}）には対応していません。NVIDIA の GTX 10 シリーズ以降か、Radeon の RX 6000 シリーズ以降が必要です。",
                    "不支持此显卡（{gpu}）。需要 NVIDIA GTX 10 系列或更新，或 Radeon RX 6000 系列或更新。"),
    "gpu_p100": ("This GPU ({gpu}) is not supported. The CUDA 12 engine has no code for the Tesla P100 (compute capability 6.0).",
                 "この GPU（{gpu}）には対応していません。CUDA 12 版のエンジンに Tesla P100（compute capability 6.0）向けのコードが入っていません。",
                 "不支持此显卡（{gpu}）。CUDA 12 版引擎不含面向 Tesla P100（compute capability 6.0）的代码。"),
    "igpu_only": ("Built-in graphics ({gpu}) are not supported. A separate NVIDIA or Radeon graphics card is needed.",
                  "内蔵の GPU（{gpu}）には対応していません。NVIDIA か Radeon のグラフィックボードが必要です。",
                  "不支持集成显卡（{gpu}）。需要 NVIDIA 或 Radeon 独立显卡。"),
    "gpu_turing_pending": ("Support for the RTX 20 series ({gpu}) is still being checked.",
                           "RTX 20 シリーズ（{gpu}）への対応は確認中です。",
                           "对 RTX 20 系列（{gpu}）的支持仍在确认中。"),
    "driver_old": ("Please update the NVIDIA driver (now {driver}; {need} or later is needed).",
                   "NVIDIA のドライバーを更新してください（今は {driver}、{need} 以降が必要です）。",
                   "请更新 NVIDIA 驱动（当前 {driver}，需要 {need} 或更高版本）。"),
    "no_avx2": ("This CPU does not support AVX2, which is required.",
                "この CPU は AVX2 に対応していないため使えません。",
                "此 CPU 不支持 AVX2，无法使用。"),
    "gpu_untested": ("This GPU ({gpu}) should work, but it has not been tested yet.",
                     "この GPU（{gpu}）は動く見込みですが、まだ確認していません。",
                     "此显卡（{gpu}）预计可以运行，但尚未经过验证。"),
    "gpu_experimental": ("Support for this GPU ({gpu}) is experimental. It has not been tested on a real PC.",
                         "この GPU（{gpu}）への対応は試験的な機能です。実機では確認していません。",
                         "对此显卡（{gpu}）的支持是实验性功能，尚未在实机上验证。"),
    "vram_too_small": ("The GPU has only {vram_gib} GB of memory, which is not enough to run the engine. A GPU with {need} GB or more is needed.",
                       "GPU のメモリが {vram_gib} GB しかなく、エンジンを動かせません。{need} GB 以上の GPU が必要です。",
                       "显卡显存只有 {vram_gib} GB，无法运行引擎。需要 {need} GB 以上的显卡。"),
    "vram_small": ("The GPU has only {vram_gib} GB of memory, so only the small models can run.",
                   "GPU のメモリが {vram_gib} GB のため、使えるのは小さいモデルだけです。",
                   "显卡显存只有 {vram_gib} GB，只能运行小型模型。"),
    "vram_shared": ("This GPU shares the PC's memory ({vram_gib} GB of its own). Settings will be on the safe side.",
                    "この GPU は PC のメモリを分け合って使います（専用のメモリは {vram_gib} GB）。安全な設定で起動します。",
                    "此显卡与电脑共享内存（专用显存 {vram_gib} GB），将使用保守的设置。"),
    "vram_low": ("The GPU has only {vram_gib} GB of memory, so it may be slow (12 GB or more is recommended).",
                 "GPU のメモリが {vram_gib} GB と少ないため、遅くなることがあります（12 GB 以上を推奨）。",
                 "显卡显存只有 {vram_gib} GB，可能较慢（建议 12 GB 以上）。"),
    "vram_unknown": ("The amount of GPU memory could not be read. Settings will be on the safe side.",
                     "GPU のメモリの量を読めませんでした。安全な設定で起動します。",
                     "无法读取显存容量，将使用保守的设置。"),
    "ram_low": ("This PC has only {ram_gib} GB of memory, so it may be slow (32 GB or more is recommended).",
                "PC のメモリが {ram_gib} GB と少ないため、遅くなることがあります（32 GB 以上を推奨）。",
                "电脑内存只有 {ram_gib} GB，可能较慢（建议 32 GB 以上）。"),
    "no_avx512": ("This CPU has no AVX-512. It works, but expect it to be about 10% slower.",
                  "この CPU は AVX-512 に対応していません。動きますが、1 割ほど遅くなる見込みです。",
                  "此 CPU 不支持 AVX-512。可以运行，但预计会慢约 10%。"),
    "avx_vnni_no_avx512": ("This CPU has no AVX-512, but supports AVX-VNNI (accelerated CPU path active).",
                           "この CPU は AVX-512 に対応していませんが、AVX-VNNI に対応しています（高速な CPU 経路を使用します）。",
                           "此 CPU 不支持 AVX-512，但支持 AVX-VNNI（将使用加速 CPU 路径）。"),
}


def text(item, lang="ja"):
    t = TEXTS[item["key"]][{"en": 0, "ja": 1, "zh": 2}[lang]]
    try:
        return t.format(**item)
    except (KeyError, IndexError):
        return t


def _nvidia():
    try:
        o = subprocess.run(["nvidia-smi", "--query-gpu=name,compute_cap,driver_version,memory.total", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
                           creationflags=0x08000000 if os.name == "nt" else 0)
    except (OSError, subprocess.TimeoutExpired):
        return []
    gpus = []
    for i, l in enumerate(o.stdout.strip().splitlines()):     # 11/18: i は nvidia-smi の番号（GPU が複数のとき，選んだ GPU でエンジンを起こすため）
        p = [x.strip() for x in l.split(",")]
        if len(p) < 4:
            continue
        try:
            gpus.append({"name": p[0], "cc": float(p[1]), "driver": p[2],
                         "vram_gib": round(float(p[3]) / 1024, 1), "index": i})
        except ValueError:
            continue
    return gpus


def _adapters_linux():
    """Linux: /sys/class/drm/card*/device の vendor（0x1002＝AMD）と，名前（lspci か rocm-smi），VRAM（amdgpu の mem_info_vram_total）．
    どれも管理者なしで読める．読めない値は None（不明）"""
    out = []
    base = "/sys/class/drm"
    try:
        cards = sorted(d for d in os.listdir(base) if re.fullmatch(r"card\d+", d))
    except OSError:
        return out
    names = {}
    try:
        o = subprocess.run(["lspci", "-mm", "-D"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8).stdout
        for l in o.splitlines():
            m = re.match(r'^(\S+)\s+"([^"]*)"\s+"([^"]*)"\s+"([^"]*)"', l)
            if m and re.search(r"VGA|Display|3D", m.group(2)):
                names[m.group(1).lower()] = f"{m.group(3)} {m.group(4)}"
    except (OSError, subprocess.TimeoutExpired):
        pass
    for c in cards:
        dev = os.path.join(base, c, "device")
        try:
            with open(os.path.join(dev, "vendor"), encoding="utf-8", errors="replace") as _fh:
                vendor = _fh.read().strip().lower()
        except OSError:
            continue
        slot = os.path.basename(os.path.realpath(dev)).lower()
        name = names.get(slot)
        if not name:
            try:
                with open(os.path.join(dev, "product_name"), encoding="utf-8", errors="replace") as _fh:
                    name = _fh.read().strip()
            except OSError:
                name = None
        if vendor == "0x1002" and not name:
            try:
                o = subprocess.run(["rocm-smi", "--showproductname", "--json"], capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=8).stdout
                j = json.loads(o or "{}")
                name = next((v.get("Card series") or v.get("Card model") for v in j.values() if isinstance(v, dict)), None)
            except Exception:
                name = None
        vram = None
        try:
            with open(os.path.join(dev, "mem_info_vram_total"), encoding="utf-8", errors="replace") as _fh:
                vram = round(int(_fh.read()) / 1024 ** 3, 1)
        except (OSError, ValueError):
            pass
        vend = {"0x1002": "AMD", "0x10de": "NVIDIA", "0x8086": "Intel"}.get(vendor, vendor)
        try:
            with open(os.path.join(dev, "device"), encoding="utf-8", errors="replace") as _fh:
                dev_id = int(_fh.read().strip(), 16)
        except (OSError, ValueError):
            dev_id = None
        nm = name or f"{vend} GPU" + (f" ({dev_id:#06x})" if dev_id is not None else "")
        if vendor == "0x1002" and "radeon" not in nm.lower() and "amd" not in nm.lower():
            nm = "AMD " + nm
        out.append({"name": nm, "vram_gib": vram, "vendor_id": vendor, "device_id": dev_id})
    return out


def _adapters():
    """表示アダプターの名前と VRAM（Windows: レジストリの表示アダプターのクラスの欄．管理者なしで読める．VRAM は qwMemorySize，無ければ不明）"""
    if not OS.IS_WIN:
        return _adapters_linux()
    out = []
    try:
        import winreg
        cls = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, cls) as k:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                if not re.fullmatch(r"\d{4}", sub):
                    continue
                try:
                    with winreg.OpenKey(k, sub) as s:
                        name = winreg.QueryValueEx(s, "DriverDesc")[0]
                        dev_id, ven = None, None
                        try:
                            mid = winreg.QueryValueEx(s, "MatchingDeviceId")[0]
                            m = re.search(r"ven_([0-9a-f]{4}).*?dev_([0-9a-f]{4})", mid, re.I)
                            if m:
                                ven, dev_id = "0x" + m.group(1).lower(), int(m.group(2), 16)
                        except OSError:
                            pass
                        vram = None
                        try:
                            v = winreg.QueryValueEx(s, "HardwareInformation.qwMemorySize")[0]
                            vram = round(int.from_bytes(v, "little") / 1024 ** 3, 1) if isinstance(v, bytes) else round(int(v) / 1024 ** 3, 1)
                        except OSError:
                            pass
                        out.append({"name": name, "vram_gib": vram, "vendor_id": ven, "device_id": dev_id})
                except OSError:
                    continue
    except Exception:
        pass
    return out


def _ram_gib():
    return round(OS.mem_gib()[0], 1)


_cache = None


def probe_hip_runtime(facts=None):
    """Return True when the local OS appears able to execute AMD ROCm/HIP engines (0-GPU, fast filesystem check).
    - Linux: requires accessible /dev/kfd (amdgpu KFD kernel node + render/video permission; userspace ROCm libs
      are bundled inside engine-hip-*/bin/rocm/lib).
    - Windows: checks for AMD Adrenalin HIP driver or bundled ROCm runtime (amdhip64_7.dll / amdhip64.dll) in
      System32, PATH, or any installed engine-hip-* directory."""
    is_win = (facts.get("os") == "windows") if (isinstance(facts, dict) and facts.get("os")) else OS.IS_WIN
    if not is_win:
        return os.path.exists("/dev/kfd") and os.access("/dev/kfd", os.R_OK | os.W_OK)
    dirs = []
    sys32 = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32")
    if os.path.isdir(sys32):
        dirs.append(sys32)
    for p in (os.environ.get("PATH") or "").split(os.pathsep):
        if p and os.path.isdir(p):
            dirs.append(p)
    here = os.path.dirname(os.path.abspath(__file__))
    app_dir = os.path.dirname(here)
    places = [app_dir]
    try:
        fn = getattr(sys.modules.get("sync_home"), "engines_places", None)
        if fn:
            places = list(fn())
    except Exception:  # noqa: BLE001
        pass
    for pl in places:
        if not os.path.isdir(pl):
            continue
        try:
            for nm in os.listdir(pl):
                if nm.lower().startswith("engine-hip"):
                    for sub in ("bin", os.path.join("bin", "rocm", "bin")):
                        d = os.path.join(pl, nm, sub)
                        if os.path.isdir(d):
                            dirs.append(d)
        except OSError:
            pass
    for d in dirs:
        for dll in ("amdhip64_7.dll", "amdhip64.dll"):
            if os.path.isfile(os.path.join(d, dll)):
                return True
    return False


def probe():
    global _cache
    if _cache is not None and not os.environ.get("SYNC_ENV_OVERRIDE"):
        return _cache
    avx2, avx512 = OS.cpu_flags()
    avx_vnni = OS.cpu_avx_vnni() if hasattr(OS, "cpu_avx_vnni") else False
    facts = {"gpus": _nvidia(), "avx2": avx2, "avx512": avx512, "avx_vnni": avx_vnni,
             "ram_gib": _ram_gib(), "os": "windows" if OS.IS_WIN else "linux"}
    try:
        ov = json.loads(os.environ.get("SYNC_ENV_OVERRIDE") or "{}")
    except ValueError:
        ov = {}
    if "ram_gib" not in ov:      # 11/17 G（項目 3）: 「32 GB」の PC は見える量が 30.9 GiB などになる．少ないかの判定は積んでいる量で（取れなければ見える量）
        try:
            inst = OS.installed_mem_gib()
            if inst:
                facts["ram_installed_gib"] = inst
        except Exception:
            pass
    facts.update(ov)
    if "adapters" not in facts:
        facts["adapters"] = _adapters()     # 11/18 W8: NVIDIA があっても Radeon を調べる（NVIDIA が全部対応外のとき Radeon を使うため．pick_gpu は対応する NVIDIA を先に選ぶ）
    # APP-P1-03: Probe real host HIP runtime availability when not using synthetic adapter/OS overrides
    if "hip_runtime_ok" not in ov and "adapters" not in ov and "gpus" not in ov and "os" not in ov:
        facts["hip_runtime_ok"] = probe_hip_runtime(facts)
    _cache = facts
    return facts


def _dev_id(a):
    d = a.get("device_id")
    if isinstance(d, str):
        try:
            return int(d, 16)
        except ValueError:
            return None
    return d


def amd_class(a, win):
    """AMD の装置 1 つの見分け．返り値 (engine か None, 種類 experimental|igpu|too_old, 内蔵か)．
    device ID の表を先に（名前が出ない PC でも見分ける）→ 名前．Strix Halo は両 OS で対応，ほかの内蔵は対応外（Windows はさらに AMD_IGPU_IDS_WIN_EXTRA）．"""
    d, name = _dev_id(a), a.get("name", "")
    if d is not None:
        if d in IGPU_OK_WIN:                      # Strix Halo は内蔵の印を付けて対応（単体の Radeon があればそちらを先に使う）
            return IGPU_OK_WIN[d], "experimental", True
        for lo, hi, eng in RADEON_IDS:
            if lo <= d <= hi:
                return eng, "experimental", False
        if d in AMD_IGPU_IDS or (win and d in AMD_IGPU_IDS_WIN_EXTRA):
            return None, "igpu", True
    for pat, eng in RADEON:
        if re.search(pat, name, re.I):
            return eng, "experimental", False
    if re.search(IGPU_OK_NAME, name, re.I):
        return "hip-rdna3", "experimental", True
    if re.search(IGPU_NAME_RE, name, re.I):      # 型番の無い「AMD Radeon(TM) Graphics」は内蔵だけが使う名前．単体は「RX …」「PRO W…」「AI PRO …」
        return None, "igpu", True
    return None, "too_old", False                # 番号でも名前でも型が分からない AMD は一覧に出すが対応外


def _pick_nvidia(gpus):
    """NVIDIA の中で使う 1 枚．対応するか → 試験的でない物を先に → VRAM → 世代 cc の順（11/18 W8: 前は世代が先．このアプリは VRAM が大きいほど速い．
    試験的（GTX 10・V100 など）は，試験的でない物（RTX 20 以降）があればそちらを先に．試験的な物しか無ければ VRAM → cc）"""
    def rank(g):
        cc = float(g.get("cc", 0))
        kinds = [k for lo, hi, _, k in ENGINE_BY_CC if lo <= cc < hi]
        return (bool(kinds), bool(kinds) and kinds[0] != "experimental", float(g.get("vram_gib") or 0), cc)
    g = max(gpus, key=rank)
    cc = float(g.get("cc", 0))
    for lo, hi, eng, kind in ENGINE_BY_CC:
        if lo <= cc < hi:
            return dict(g, vendor="nvidia"), eng, kind
    return dict(g, vendor="nvidia"), None, "too_old"


def _pick_radeon(f):
    """Radeon の中で使う 1 枚（Radeon が無ければ None）"""
    ads = [a for a in f.get("adapters") or [] if a.get("vendor_id") == "0x1002" or re.search(r"radeon|\bamd\b", a.get("name", ""), re.I)]
    if not ads:
        return None
    # 11/16 係 S3: 装置ごとに見分けて，対応する物があればその中で単体（内蔵でない物）を先に，次に VRAM の大きい物．
    # 対応する物が無ければ，内蔵（対応外の理由は igpu_only）→ 分からない AMD（gpu_too_old）の順．前は内蔵が先に並ぶと単体を見ずに断っていた
    win = f.get("os", "windows" if os.name == "nt" else "linux") == "windows"
    cls = [(a,) + amd_class(a, win) for a in ads]
    ok = [c for c in cls if c[1]]
    if ok:
        a, eng, kind, integrated = max(ok, key=lambda c: (not c[3], float(c[0].get("vram_gib") or 0)))
        return dict(a, vendor="amd", integrated=integrated), eng, kind
    for want in ("igpu", "too_old"):
        for a, eng, kind, integrated in cls:
            if kind == want:
                return dict(a, vendor="amd", integrated=integrated), None, kind
    return dict(ads[0], vendor="amd"), None, "too_old"


def _is_virtual_adapter(a):
    ven = str((a or {}).get("vendor_id") or "").strip().lower()
    name = str((a or {}).get("name") or "")
    return ven == "0x1414" or bool(VIRTUAL_ADAPTER_RE.search(name))


def _is_intel_adapter(a):
    ven = str((a or {}).get("vendor_id") or "").strip().lower()
    name = str((a or {}).get("name") or "")
    return ven == "0x8086" or bool(re.search(r"\bintel\b", name, re.I))


def _is_intel_integrated(a):
    d = _dev_id(a)
    if d is not None:
        for lo, hi in INTEL_DISCRETE_ARC_RANGES:
            if lo <= d <= hi:
                return False
    name = str((a or {}).get("name") or "")
    if INTEL_DISCRETE_ARC_RE.search(name):
        return False
    return True


def _vulkan_available(facts=None):
    req = requested_backend(facts)
    if req == "vulkan":
        return True
    if req in ("cuda", "hip"):
        return False
    return bool(engine_caps("vulkan", facts))


def _pick_vulkan(f, include_nvidia=False):
    """Pick best Vulkan-capable GPU (Intel Arc/Xe, AMD non-HIP 680M/RDNA1/Vega, Pascal+ NVIDIA fallback, or explicit override).
    APP-P1-05: Reject NVIDIA Maxwell (sm_52) / Kepler / Tesla P100 (cc < 6.1) and unknown zero/missing-VRAM third-party adapters."""
    win = f.get("os", "windows" if os.name == "nt" else "linux") == "windows"
    cands = []
    seen_names = set()
    if include_nvidia:
        for g in f.get("gpus") or []:
            nm = str(g.get("name") or "")
            if _is_virtual_adapter(g):
                continue
            seen_names.add(nm.lower())
            try:
                cc_val = float(g.get("cc")) if g.get("cc") is not None else None
            except (TypeError, ValueError):
                cc_val = None
            if cc_val is not None and cc_val < 6.1:
                continue
            cands.append((dict(g, vendor="nvidia", integrated=False), "vulkan", "experimental"))
    for a in f.get("adapters") or []:
        if _is_virtual_adapter(a):
            continue
        nm = str(a.get("name") or "")
        ven = str(a.get("vendor_id") or "").strip().lower()
        is_nv = (ven == "0x10de") or bool(re.search(r"nvidia|geforce|quadro|tesla|rtx|gtx", nm, re.I))
        if is_nv:
            if not include_nvidia or nm.lower() in seen_names:
                continue
            if LEGACY_NV_ADAPTER_RE.search(nm):
                continue
            cands.append((dict(a, vendor="nvidia", integrated=False), "vulkan", "experimental"))
            continue
        is_amd = (ven == "0x1002") or bool(re.search(r"radeon|\bamd\b", nm, re.I))
        if is_amd:
            _, _, integrated = amd_class(a, win)
            cands.append((dict(a, vendor="amd", integrated=bool(integrated)), "vulkan", "experimental"))
            continue
        if _is_intel_adapter(a):
            cands.append((dict(a, vendor="intel", integrated=_is_intel_integrated(a)), "vulkan", "experimental"))
            continue
        try:
            _v_ok = a.get("vram_gib") is not None and float(a.get("vram_gib")) > 0
        except (TypeError, ValueError):
            _v_ok = False
        if _v_ok:
            cands.append((dict(a, vendor=ven or "other", integrated=False), "vulkan", "experimental"))
    if not cands:
        return None
    # Prefer discrete over integrated, then larger VRAM
    return max(cands, key=lambda c: (not c[0].get("integrated"), float(c[0].get("vram_gib") or 0)))


def _driver_min_for(eng, facts=None):
    win = (facts or {}).get("os", "windows" if os.name == "nt" else "linux") == "windows"
    tbl = DRIVER_MIN_WIN if win else DRIVER_MIN_LINUX
    return tbl.get(eng)


def _cuda_arch_supported(eng, cc, facts=None):
    """Return True if the CUDA engine kind ('cuda13'/'cuda12') actually ships code for compute capability `cc`.
    v0.3.0 CUDA 13 binaries compile sm_80/86/89/120 (+ PTX compute_80/86/89/120); Turing (sm_75) and
    Pascal/Volta (sm_60/61/70) have NO kernel image and must fall back cleanly to Option-1 Vulkan."""
    try:
        ccf = float(cc or 0)
    except (TypeError, ValueError):
        return False
    caps = engine_caps(eng, facts) if eng else {}
    if eng == "cuda12" and not caps:
        return False
    arch_lists = [c.get("cuda_archs") for c in caps.values() if isinstance(c, dict) and c.get("cuda_archs")]
    if arch_lists:
        return any(arch_ok(al, ccf) for al in arch_lists)
    if eng == "cuda13":
        return ccf >= 8.0
    return False


def _nvidia_cuda_runnable(g, eng, facts=None):
    """Return (True, None) when NVIDIA GPU `g` can execute `eng` natively; otherwise (False, reason)."""
    if not g or not eng:
        return False, "cuda_arch_unsupported"
    if not _cuda_arch_supported(eng, g.get("cc"), facts):
        return False, "cuda_arch_unsupported"
    need = _driver_min_for(eng, facts)
    if need and not driver_ok(g.get("driver", "0"), need):
        return False, "cuda_driver_old"
    return True, None


def pick_gpu(f):
    """使う GPU と engine．返り値 (gpu の辞書, engine か None, 種類 ok|untested|turing|experimental|too_old|igpu|none)．
    0.3.0 Priority:
      - Explicit SYNCSTRATA_BACKEND=vulkan|hip|cuda overrides auto priority.
      - Auto: 1) NVIDIA sm_80+ with R580+ driver -> CUDA 13,
              2) AMD ROCm HIP-supported GPU (when hip_runtime_ok!=False) -> HIP,
              3) Option-1 Vulkan fallback (NVIDIA Turing sm_75 / Pascal sm_61 / Volta / older driver <R580,
                 Intel Arc/Xe, AMD non-HIP 680M/780M/890M/RDNA1/Vega, or HIP-unavailable AMD) -> vulkan."""
    gpus = f.get("gpus") or []
    req = requested_backend(f)
    if req == "vulkan":
        return _pick_vulkan(f, include_nvidia=True) or (None, None, "none")
    if req == "cuda":
        return _pick_nvidia(gpus) if gpus else (None, None, "none")
    if req == "hip":
        return _pick_radeon(f) or (None, None, "none")

    nv = _pick_nvidia(gpus) if gpus else None
    nv_ok, nv_fb_why = _nvidia_cuda_runnable(nv[0], nv[1], f) if (nv and nv[1]) else (False, "cuda_arch_unsupported")
    if nv and nv_ok and not _too_small(nv[0], nv[1], f):
        return nv
    rd = _pick_radeon(f)
    hip_ok = f.get("hip_runtime_ok", True) is not False
    # APP-P0-04: Always gate HIP routing on _too_small() (unconditionally, not only when nv_ok), so 4 GB Radeon
    # (e.g. RX 6500 XT / RX 6400) falls through cleanly to Option-1 Vulkan instead of failing with EXIT=8.
    if rd and rd[1] and hip_ok and not _too_small(rd[0], rd[1], f):
        return rd
    # Runnable sm_80+ NVIDIA with low VRAM (e.g. RTX 3050 6 GB -> low_vram cuda13-q4_lite) still prefers CUDA 13
    if nv and nv_ok:
        return nv
    # 0.3.0 Option 1 Vulkan fallback: non-CUDA-13 NVIDIA (Turing sm_75, Pascal sm_61, Volta sm_70, <R580 driver,
    # or NVIDIA adapter when nvidia-smi fails), Intel Arc/Xe, AMD non-HIP / 4 GB Radeon / HIP-unavailable AMD.
    if _vulkan_available(f):
        vk = _pick_vulkan(f, include_nvidia=True)
        if vk:
            g_vk, e_vk, k_vk = vk
            if g_vk.get("vendor") == "nvidia":
                if nv and nv_fb_why:
                    g_vk = dict(g_vk, fallback_reason=nv_fb_why)
                elif not nv:
                    g_vk = dict(g_vk, fallback_reason="nvidia_smi_missing")
            elif rd and rd[1] and _too_small(rd[0], rd[1], f):
                g_vk = dict(g_vk, fallback_reason="hip_vram_too_small")
            elif rd and rd[1] and not hip_ok:
                g_vk = dict(g_vk, fallback_reason="hip_runtime_missing")
            return g_vk, e_vk, k_vk
    return nv or rd or (None, None, "none")


def _too_small(g, eng=None, facts=None):
    """VRAM が分かっていて最小の席の数に届かない GPU か（分からない物は届くと見る＝前と同じ扱い）．
    対応する内蔵（Strix Halo）の数は BIOS の割り当てなので，その PC 用の印のあるエンジンなら届くと見る（shared_memory_ok）"""
    if g.get("integrated") and shared_memory_ok(eng, facts):
        return False
    try:
        return g.get("vram_gib") is not None and float(g["vram_gib"]) < _min_vram_gib()
    except (TypeError, ValueError):
        return False


def parse_hip_devices(text):
    """`strata-device --list-devices` の出力 → [{index, name, arch, vram_gb, integrated, cannot_run}]（上流 serve/server.py の parse_hip_devices と同じ見方．
    形: 「device 0: 名前」の行の後ろに「arch gfx1036, 2.0 GiB[, integrated]」「cannot run: 理由」）"""
    found = []
    for line in text.splitlines():
        s = line.strip()
        m = re.match(r"device\s+(\d+):\s*(.*)$", s)
        if m:
            found.append({"index": int(m.group(1)), "name": m.group(2).strip(), "arch": "", "vram_gb": 0.0, "integrated": False, "cannot_run": None})
            continue
        if not found:
            continue
        a = re.match(r"arch\s+(gfx[0-9a-f]+(?::[^,\s]+)?)\s*,\s*([\d.]+)\s*GiB(.*)$", s, re.I)
        if a and not found[-1]["arch"]:
            found[-1]["arch"], found[-1]["vram_gb"] = _norm_gfx_arch(a.group(1)), float(a.group(2))
            found[-1]["integrated"] = "integrated" in a.group(3)
        elif s.startswith("cannot run:"):
            found[-1]["cannot_run"] = s[len("cannot run:"):].strip()
    for d in found:
        d["integrated"] = d["integrated"] or d["arch"] in HIP_IGPU_ARCHS
    return found


def pick_hip_ordinal(devices):
    """HIP の装置の番号（内蔵 Radeon があると内蔵が 0 で単体は 1 にずれる＝上流 #325）．動かせる物の中で単体（内蔵でない）を先に，次に VRAM の大きい物．
    返り値 None＝選べない（呼ぶ側は何も変えない）"""
    runnable = [d for d in devices if not d["cannot_run"]]
    if not runnable:
        return None
    pool = [d for d in runnable if not d["integrated"]] or runnable
    return max(pool, key=lambda d: (round(d["vram_gb"]), -d["index"]))["index"]


def _pe_imported_dlls(exe_path):
    """Return lowercase static PE import DLL names for a Windows binary, or [] for non-PE/unreadable files."""
    if os.name != "nt" or not exe_path:
        return []
    try:
        if os.path.getsize(exe_path) < 64:
            return []
        with open(exe_path, "rb") as f:
            data = f.read()
        if data[:2] != b"MZ":
            return []
        e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
        if e_lfanew + 24 > len(data) or data[e_lfanew:e_lfanew + 4] != b"PE\0\0":
            return []
        num_sec, = struct.unpack_from("<H", data, e_lfanew + 6)
        opt_sz, = struct.unpack_from("<H", data, e_lfanew + 20)
        opt_off = e_lfanew + 24
        magic, = struct.unpack_from("<H", data, opt_off)
        dd_off = opt_off + (112 if magic == 0x20B else 96)
        imp_rva, _ = struct.unpack_from("<II", data, dd_off + 8)
        if not imp_rva:
            return []
        sec_off = opt_off + opt_sz
        secs = []
        for i in range(num_sec):
            o = sec_off + i * 40
            if o + 40 > len(data):
                break
            vsz, vrva, rsz, rptr = struct.unpack_from("<IIII", data, o + 8)
            secs.append((vrva, max(vsz, rsz), rptr))

        def rva_to_off(rva):
            for vrva, sz, rptr in secs:
                if vrva <= rva < vrva + sz:
                    return rptr + (rva - vrva)
            return None

        off = rva_to_off(imp_rva)
        out = []
        while off is not None and off + 20 <= len(data):
            _, _, _, name_rva, _ = struct.unpack_from("<IIIII", data, off)
            if not name_rva:
                break
            no = rva_to_off(name_rva)
            if no is None:
                break
            end = data.find(b"\0", no)
            if end < 0:
                break
            out.append(data[no:end].decode("ascii", "replace").lower())
            off += 20
        return out
    except (OSError, struct.error, ValueError):
        return []


def _hip_dll_missing(probe_path, search_dirs):
    """Pre-check statically imported HIP runtime DLLs (e.g. amdhip64_7.dll) on Windows so launching
    strata-device.exe on systems without ROCm / amdhip64_7.dll never exits 0xC0000135 or triggers a modal box."""
    if os.name != "nt":
        return None
    hip_req = {n.lower() for n in HIP_RUNTIME_BESIDE}
    imported = [d for d in _pe_imported_dlls(probe_path) if d in hip_req or d.startswith("amdhip64")]
    if not imported:
        return None
    dirs = [d for d in (search_dirs or []) if d and os.path.isdir(d)]
    sys32 = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32")
    if os.path.isdir(sys32):
        dirs.append(sys32)
    for p in (os.environ.get("PATH") or "").split(os.pathsep):
        if p and os.path.isdir(p):
            dirs.append(p)
    for dll in imported:
        if not any(os.path.isfile(os.path.join(d, dll)) for d in dirs):
            return dll
    return None


def _run_no_popup(cmd, **kw):
    """Run a child process on Windows with SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX so a missing
    DLL (0xC0000135) or crash never displays a blocking modal dialog in interactive desktop sessions."""
    if os.name != "nt":
        return subprocess.run(cmd, **kw)
    k32 = None
    prev = None
    try:
        k32 = ctypes.windll.kernel32
        cur = k32.GetErrorMode() if hasattr(k32, "GetErrorMode") else 0
        prev = k32.SetErrorMode(cur | _SEM_FAILCRITICALERRORS | _SEM_NOGPFAULTERRORBOX)
    except Exception:
        k32 = None
    try:
        return subprocess.run(cmd, **kw)
    finally:
        if k32 is not None and prev is not None:
            try:
                k32.SetErrorMode(prev)
            except Exception:
                pass


def hip_probe(engine_exe, lib_dirs=None):
    """Run `strata-device --list-devices` once and return (ordinal, arch, devices).
    Returns (None, None, []) if strata-device is absent, required HIP runtime DLLs (amdhip64_7.dll) are
    missing, fails, or reports no runnable device."""
    exe_name = "strata-device.exe" if os.name == "nt" else "strata-device"
    candidates = []
    if engine_exe:
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(engine_exe)), exe_name))
    for d in (lib_dirs or []):
        if d:
            candidates.append(os.path.join(os.path.abspath(d), exe_name))
    # 12/30 0.3.0 E1-P1: shape engines (engine-hip-*-q4_lite/bin, engine-hip-*-m5n/bin) may omit strata-device;
    # search sibling base engine-hip-*/bin directories so Ryzen iGPU + discrete Radeon never falls back to device 0 (iGPU).
    if engine_exe:
        eng_dir = os.path.dirname(os.path.abspath(engine_exe))
        eng_pkg = os.path.dirname(eng_dir)
        pkg_name = os.path.basename(eng_pkg)
        parent = os.path.dirname(eng_pkg)
        m = re.match(r"^(engine-hip-[^-]+(?:-[^-]+)?)-(q4_lite|m5n)$", pkg_name, re.I)
        if m:
            candidates.append(os.path.join(parent, m.group(1), "bin", exe_name))
        try:
            if os.path.isdir(parent):
                for name in sorted(os.listdir(parent)):
                    if name.lower().startswith("engine-hip"):
                        candidates.append(os.path.join(parent, name, "bin", exe_name))
                        candidates.append(os.path.join(parent, name, exe_name))
        except OSError:
            pass
    probe = next((p for p in candidates if p and os.path.isfile(p)), None)
    if not probe:
        return None, None, []
    probe_dir = os.path.dirname(probe)
    env = dict(os.environ)
    var = "PATH" if os.name == "nt" else "LD_LIBRARY_PATH"
    raw_dirs = [probe_dir] + ([os.path.dirname(os.path.abspath(engine_exe))] if engine_exe else []) + list(lib_dirs or [])
    dirs, seen_d = [], set()
    for d in raw_dirs:
        if d and os.path.isdir(d):
            k = os.path.normcase(os.path.abspath(d))
            if k not in seen_d:
                seen_d.add(k)
                dirs.append(d)
    if _hip_dll_missing(probe, dirs):
        return None, None, []
    if dirs:
        env[var] = os.pathsep.join(dirs + ([env[var]] if env.get(var) else []))
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
        r = _run_no_popup([probe, "--list-devices"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=60, cwd=probe_dir, env=env, creationflags=flags)
    except (OSError, subprocess.SubprocessError):
        return None, None, []
    devices = parse_hip_devices(r.stdout or "")
    if r.returncode != 0:
        return None, None, devices
    ordinal = pick_hip_ordinal(devices)
    arch = None
    if ordinal is not None:
        for d in devices:
            if d["index"] == ordinal:
                arch = _norm_gfx_arch(d.get("arch")) or None
                break
    return ordinal, arch, devices


def hip_ordinal(engine_exe, lib_dirs=None):
    """キットの strata-device --list-devices を流して，使う HIP の装置の番号を返す（流せない・出力が読めないときは None）．軽い（GPU の計算はしない）"""
    return hip_probe(engine_exe, lib_dirs=lib_dirs)[0]


def _min_vram_gib():
    import wintune      # 固定の VRAM・席の大きさ・最小の席の数は wintune の値（約 7.04）
    return wintune.min_vram_gib()


def engine_caps(kind, facts=None):
    """この種類のエンジンの部品（engine-<種類>・engine-<種類>-<形>）の印
    {部品: {"cuda_archs": [75, 86, …], "min_vram_gib": 3.8, "shared_memory": true}}．
    入っている部品はその _pkg/component.json の印（印が無い＝古いエンジンは {}）．入っていない部品は，起動の道具と一緒に配る
    engine-caps.json（エンジンはモデルと一緒に落とすので，入れる前にも答えが要る）．どちらにも無ければ，その部品は並びに出ない"""
    if facts and "engine_caps" in facts:      # 試し（SYNC_ENV_OVERRIDE）
        return facts["engine_caps"] or {}
    here = os.path.dirname(os.path.abspath(__file__))

    def read(p):
        try:
            with open(p, encoding="utf-8-sig") as fh:
                d = json.load(fh)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}
    shipped = read(os.path.join(here, "engine-caps.json")).get("engines")
    out = {k: v for k, v in (shipped if isinstance(shipped, dict) else {}).items()
           if isinstance(v, dict) and (k == f"engine-{kind}" or k.startswith(f"engine-{kind}-"))}
    places = [os.path.dirname(here)]
    try:      # 0.3.0: エンジンの部品は入れた先の外にも移せる（sync_home.engines_places）
        fn = getattr(sys.modules.get("sync_home"), "engines_places", None)
        places = list(fn()) if fn else places
    except Exception:      # noqa: BLE001
        pass
    exe = "strata.exe" if os.name == "nt" else "strata"
    for pl in places:
        try:
            names = [n for n in os.listdir(pl) if n == f"engine-{kind}" or n.startswith(f"engine-{kind}-")]
        except OSError:
            continue
        for n in names:
            if os.path.isfile(os.path.join(pl, n, "bin", exe)):
                c = read(os.path.join(pl, n, "_pkg", "component.json"))
                caps_in_pkg = {k: c[k] for k in ("cuda_archs", "min_vram_gib", "shared_memory") if k in c}
                if caps_in_pkg:
                    merged = dict(out.get(n) or {})
                    merged.update(caps_in_pkg)
                    out[n] = merged
                else:
                    out.setdefault(n, {})
    if kind == "vulkan":
        vk_root = os.path.join(os.path.dirname(here), "engine", "vulkan")
        x = ".exe" if os.name == "nt" else ""
        for part_id, rels in (
            ("engine-vulkan", (os.path.join("sync", "strata_vulkan" + x), "strata_vulkan" + x)),
            ("engine-vulkan-q4_lite", (os.path.join("melc", "strata_vulkan" + x), "strata_vulkan" + x)),
            ("engine-vulkan-m5n", (os.path.join("balt", "strata-m5n-vulkan" + x), "strata-m5n-vulkan" + x)),
        ):
            if any(os.path.isfile(os.path.join(vk_root, rel)) for rel in rels):
                out.setdefault(part_id, {"shared_memory": True})
    return out


def arch_ok(archs, cc):
    """エンジンに入っている世代（80・86・89・120 など）に，この GPU（compute_cap）で動く物があるか．
    同じ世代のネイティブ cubin（int(a)//10 == n//10 and a <= n）に加えて，compute_120 PTX を含む
    CUDA 13 ビルドでは sm_80+（Hopper sm_90 / 将来の sm_121+ を含む）の PTX JIT 前方互換を許し，
    sm_75 以下の Turing/Pascal/Volta は確実に弾く．"""
    try:
        n = int(round(float(cc) * 10))
        ints = [int(a) for a in (archs or [])]
        if not ints:
            return False
        if any(a // 10 == n // 10 and a <= n for a in ints):
            return True
        return max(ints) >= 120 and n >= min(ints)
    except (TypeError, ValueError):
        return False


def low_vram(kind, g, facts=None):
    """VRAM が min_vram_gib に届かない GPU で使えるエンジン: {"floor": 要る VRAM の最小（GiB）, "parts": [部品…]}．無ければ None（断る）．
    CUDA は cuda_archs と min_vram_gib の両方がある部品だけ，Vulkan は min_vram_gib がある部品を許す（Turing/Pascal 6 GB の Vulkan 退避対応）．
    Radeon HIP の部品には cuda_archs が無いので，今までどおり断る．"""
    ok = {}
    for part, c in engine_caps(kind, facts).items():
        try:
            v = float(c.get("min_vram_gib") or 0)
        except (AttributeError, TypeError, ValueError):
            continue
        if v > 0 and (kind == "vulkan" or arch_ok(c.get("cuda_archs"), g.get("cc"))):
            ok[part] = v
    return {"floor": min(ok.values()), "parts": sorted(ok)} if ok else None


def shared_memory_ok(kind, facts=None):
    """PC のメモリを分け合う GPU（対応する内蔵＝Strix Halo）を，専用の割り当てが小さくても通すか．この種類のエンジンの部品が全部，
    印 shared_memory（true）を持つ時だけ．この GPU では，起動の道具が数える RAM とエンジンが VRAM として取る RAM が同じ物なので，
    二重に数えない事を本物で確かめたエンジンだけに付ける．印の無い今は，今までどおり断る"""
    caps = engine_caps(kind, facts) if kind else {}
    return bool(caps) and all(isinstance(c, dict) and c.get("shared_memory") is True for c in caps.values())


def check(facts=None):
    f = facts or probe()
    blockers, warnings = [], []
    low, shared = None, False      # 12/27: 小さい VRAM の型・PC のメモリを分け合う GPU
    g, eng, kind = pick_gpu(f)
    name = (g or {}).get("name", "")
    if kind == "none":
        blockers.append({"key": "no_gpu"})
    elif kind == "igpu":
        blockers.append({"key": "igpu_only", "gpu": name})
    elif kind == "too_old" and (g or {}).get("vendor") == "nvidia" and 6.0 <= float(g.get("cc") or 0) < 6.1:
        blockers.append({"key": "gpu_p100", "gpu": name})      # 11/18 W8: Tesla P100（cc 6.0）は理由つきで断る
    elif kind == "too_old":
        blockers.append({"key": "gpu_too_old", "gpu": name})
    elif kind == "turing":
        if TURING == "block":
            blockers.append({"key": "gpu_turing_pending", "gpu": name})
        else:
            warnings.append({"key": "gpu_untested", "gpu": name})
    elif kind == "untested":
        warnings.append({"key": "gpu_untested", "gpu": name})
    elif kind == "experimental":
        warnings.append({"key": "gpu_experimental", "gpu": name})
    if g and g.get("vendor") == "nvidia" and eng and str(eng).startswith("cuda"):
        if not _cuda_arch_supported(eng, g.get("cc"), f):
            _cc_v = float(g.get("cc") or 0)
            blockers.append({"key": "gpu_p100" if 6.0 <= _cc_v < 6.1 else "gpu_too_old", "gpu": name})
        _need_drv = _driver_min_for(eng, f)
        if _need_drv and not driver_ok(g.get("driver", "0"), _need_drv):
            blockers.append({"key": "driver_old", "driver": g.get("driver"), "need": _need_drv})
    elif g and g.get("fallback_reason") == "cuda_driver_old":
        # APP-P1-04: Non-blocking driver update warning when RTX 30/40/50 falls back to Vulkan on <R580 driver
        _need_drv = _driver_min_for("cuda13", f)
        warnings.append({"key": "driver_old", "driver": g.get("driver"), "need": _need_drv, "fallback": "vulkan"})
    if g and eng:
        if g.get("vram_gib") is None:
            if not g.get("integrated") and g.get("vendor") not in ("nvidia", "amd", "intel"):
                blockers.append({"key": "vram_too_small", "vram_gib": 0, "need": int(-(-_min_vram_gib() // 1))})
            else:
                warnings.append({"key": "vram_unknown"})
        elif float(g["vram_gib"]) < _min_vram_gib():      # 11/18 W7: 席が最小の数に届かない VRAM は，起動を試す前に止める
            if g.get("integrated") and shared_memory_ok(eng, f):      # 12/27: 量の分からない GPU と同じ設定で起こす（部品に印がある時だけ）
                shared = True
                warnings.append({"key": "vram_shared", "vram_gib": g.get("vram_gib")})
            else:                        # 12/27: 小さい VRAM で動くエンジン（部品の印）があれば通す．無ければ今までどおり断る
                low = low_vram(eng, g, f)
                if low and float(g["vram_gib"]) >= low["floor"]:
                    warnings.append({"key": "vram_small", "vram_gib": g.get("vram_gib")})
                else:
                    blockers.append({"key": "vram_too_small", "vram_gib": g.get("vram_gib"),
                                     "need": int(-(-(low["floor"] if low else _min_vram_gib()) // 1))})
                    low = None
        elif float(g["vram_gib"]) + 0.5 < VRAM_WARN_GIB:
            warnings.append({"key": "vram_low", "vram_gib": g.get("vram_gib")})
    if not f.get("avx2", True):
        blockers.append({"key": "no_avx2"})
    # 11/27 エンジン 3（m1127-use-ramtier）: 積んでいる量（無ければ見える量）が推奨の 32 GB の段（25 GiB 以上）に入らなければ注意．
    # 前は「見える量＋1」で，32 GB の Linux（30.9 GiB と見える）に注意が出ていた．文の数は積んでいる量があればそれ
    ram_x = float(f.get("ram_installed_gib") or f.get("ram_gib") or 0)
    if not ramtier.fits(ram_x, RAM_WARN_GIB):
        warnings.append({"key": "ram_low", "ram_gib": round(float(f["ram_installed_gib"])) if f.get("ram_installed_gib") else f.get("ram_gib")})
    if f.get("avx512", True):
        notes = []
    elif f.get("avx_vnni", False):
        notes = [{"key": "avx_vnni_no_avx512"}]
    else:
        notes = [{"key": "no_avx512"}]
    _bk = backend_for_engine(eng)
    r = {"ok": not blockers, "blockers": blockers, "warnings": warnings, "notes": notes,
            "engine": eng, "backend": _bk, "gpu": {"name": name, "vendor": (g or {}).get("vendor"), "kind": kind,
                                                              "vram_gib": (g or {}).get("vram_gib"), "engine": eng, "backend": _bk,
                                                              "integrated": bool((g or {}).get("integrated")),
                                                              # 11/19 0.1.2: 選んだ NVIDIA の GPU の nvidia-smi の番号．前は返しておらず，
                                                              # sync_launch の「選んだ GPU を先頭に・エンジンをその番号で」が働かず，
                                                              # GPU が 2 枚の PC でいつも 0 番で動いた（4060＋3060 で 3060 を選んでも 4060）
                                                              "index": (g or {}).get("index") if (g or {}).get("vendor") == "nvidia" else None},
            "gpu_choices": gpu_choices(f),
            "facts": f}
    if low:           # 12/27: この 2 つの欄は，当たる PC にだけ付く（ほかの PC の答えは前と同じ）
        r["gpu"]["low_vram"] = low
    if g and g.get("fallback_reason"):
        r["gpu"]["fallback_reason"] = g["fallback_reason"]
    if shared:
        r["gpu"].update(vram_gib=None, vram_dedicated_gib=g.get("vram_gib"))
    return r


def cmd_env(argv):
    r = check()
    if "--json" in argv:
        for it in r["blockers"] + r["warnings"] + r["notes"]:
            it["text"] = text(it)          # 日本語の文（setup と CLI 用．画面は鍵で訳す）
        print(json.dumps(r, ensure_ascii="--ascii" in argv))
        return 0 if r["ok"] else EXIT_UNSUPPORTED
    print("この PC で使えます。" if r["ok"] else "この PC では使えません。")
    if r["engine"]:
        print(f"  エンジン: {r['engine']}（{r['gpu']['name']}）")
    for it in r["blockers"]:
        print("  × " + text(it))
    for it in r["warnings"] + r["notes"]:
        print("  ！ " + text(it))
    return 0 if r["ok"] else EXIT_UNSUPPORTED


if __name__ == "__main__":
    sys.exit(cmd_env(sys.argv[1:]))
