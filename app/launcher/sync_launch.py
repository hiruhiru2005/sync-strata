#!/usr/bin/env python3
"""ダブルクリック 1 回の起動の試作（11/15 夜．本人の計画 ⑧A）．この PC の日常の起動（作業場の *.ps1）と設定は変えない．

  py -3 -X utf8 sync_launch.py [--preset speed|quality] [--pack auto|sync-m|sync-s] [--dry] [--no-gui] [--engine EXE] [--env K=V ...]
                               [--stop]

流れ（利用者が選ぶのは preset だけ．ほかは自動）:
  1. もう動いていれば，画面を開くだけ．
  2. PC を調べる（tools/night/wintune.py preflight）: RAM の空き，VRAM の空き，画面をつないでいるか，裏で SSD を読むもの，RAM を食うアプリ．
  3. pack を選ぶ: 品質重視＝「SSD に残る専門家が 3% 以下」で入るいちばん大きい pack．速度重視＝ 1 段小さい pack でも全部 RAM に載るほう．
     手元に無い pack は選ばない（公開版ではここでダウンロード．download_plan() に手順だけ書いてある）．
     11/15 S2: pack の一覧はモデルの一覧（models.json か配布の一覧）から作る．pending（pack がまだ無い）は選ばない．
     Sync-XS が選ばれるのは大きい pack が全部は載らないとき（RAM 不足・VRAM 不足）だけ．速度重視でも Sync-XS へは下げない（11/15 16:55 本人）．
  4. 設定を作る: RAM の枠（空き − エンジン 2.7 − 余白 1.0 GiB，上限は pack − VRAM の席），VRAM の予約（画面あり 1,024・なし 512 MiB），
     tail skip（速度 R4・品質 R7），輪なし，固定は枠＋1．分担（--pcie-frac）と RAM の写しの育て方は，エンジンの自動の旗（--env で渡す）に任せる．
  5. dsh を起こし（動いていれば何もしない），Strata を起こし，/health とページの読み込みが静まるのを待ち，短い 1 本で温める．
  6. 会話の画面を Edge の独立した窓（--app）で開く．RAM が 32 GB 以下なら「スマホ・タブレットから開くほうが速い」と出す．
     11/15: dsh と中継（3081）が答えるのを待ってから開く．もう開いていれば前に出すだけ（gui_window.ps1）．Edge が無ければ既定のブラウザー．
  7. 起動後の調子（1 窓の内訳）を wintune.py diagnose で 1 行出す．
記録: SYNC_HOME\\run\\last.json（選んだ pack・設定・理由・勧め）と，設定 run\\cfg\\auto.json．
部品の置き場（エンジン・Python・起動の設定のひな形）は sync_home.LAYOUT（入れた先の並びか layout.dev.json）．
"""
import argparse, json, os, re, struct, subprocess, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)     # 11/15 S2: wintune.py も同じフォルダーに置く（配布物の launcher の部品に入る）
import wintune  # noqa: E402
import ramsqueeze  # noqa: E402  11/16 係 S4: 起動・モデルの切り替えのとき 1 回，ほかのアプリの RAM を追い出す
import sync_home as H  # noqa: E402  11/15 app1115: 設定・置き場・dsh
import sync_i18n  # noqa: E402  11/17 I-10: 文字だけの画面（TERM=linux）は英語で出す
import ramtier  # noqa: E402  11/27 エンジン 3: RAM の段の境界（下の段＋1．3 か所で同じ式）
import stop_reason  # noqa: E402  11/27 エンジン 3（P5）: エンジンが自分で止まった理由の行（strata stop: <code> | <detail>）
import rampeak  # noqa: E402  11/27 エンジン 3（budget-lend-region-plan-1127.md の B）: 読み込みの山から RAM の余白
try:
    import refusal_guard as RG          # 12/07 無検閲の直し．無くても起動は止めない
except ImportError:
    RG = None
try:
    import cli_settings as CS          # 12/07 画面の設定と CLI の一致．無くても起動は止めない
except ImportError:
    CS = None

ROOT = os.path.join(H.home(), "run").replace("\\", "/")   # 11/15 app1115: SYNC_HOME\run（前は results\night-1115\launcher）
LAY = H.LAYOUT
PY = LAY["python"] or sys.executable                  # エンジンの入口（serve の server.py）を流す Python
TEMPLATE = LAY["engine_template"]                     # 起動の設定のひな形（読むだけ）．入れた先では道のりの無いひな形 engine-template.json
ENGINE = LAY["engine_exe"]
# 走りながらエンジンが自分で直す旗（11/15 の夜に測って採ったもの）: RAM の写しを育てる／CPU と GPU の分担を実測の待ちで寄せる／CPU の優先度を「通常以上」に
# 起動の値に足すエンジンの旗は，ここ 1 か所（11/15 夜．例: "STRATA_QL_ACTQ_CPU_ROWS": "…"，"STRATA_QL_FLAGB_SKIP0": "1" は照合と測りの後に）
AUTO_ENV = {"STRATA_QL_RAM_ROTATE": "1", "STRATA_QL_PCIE_AUTO": "1", "STRATA_QL_PRIO_CPU": "above",
            "STRATA_QL_RAM_ELASTIC": "1",
            "STRATA_QL_ACTQ_CPU_ROWS": "1", "STRATA_QL_FLAGB_SKIP0": "1",   # 11/15 夜: ELASTIC＝メモリの枠の動的化．ACTQ・FLAGB は温度 0 の返事が一致，Sync-S R4 +2〜3%・R7 +1%
            "STRATA_QL_HAD_SIMD": "1",   # 11/23 0.1.5（本人の決定）: Hadamard の回転の SIMD の形（CPU を見て AVX-512・AVX2・元の形．どれも元と同じバイト）
            # 11/25 0.1.5（本人の決定 11/24・16:4x．エンジン 2）: 日常に入れた旗を全部の PC・モデルに同じ形で足す．効くかはエンジンが仕組みの
            # 有無で決める（先読みの列は DMA_THREAD0 の Windows の NVIDIA だけで働き，ほかでは直し G で先読みが切れる）．pace・新しい割合（逃げは ア）・
            # 先読み E2 m2 と列・イ（先読みが割に合わなければ自分で休む）．release\audit-1121\sync-0.1.5-daily-port-1124.md
            # 11/26 0.1.5（strata-desktop 13:4x．エンジン 2）: pace を 2（写しの係の自分の写しの直後に出す．無い段は段の終わり）に．静かな PC の
            # 日常の形 3 回で Sync-M 1 語 −2.1%，Sync-S ±0．Radeon・Linux の GPUFLAG でも効くのは review #17 の直し（e8e30de9d）の入ったエンジンから
            "STRATA_QL_SWAP_PACE": "2", "STRATA_QL_PCIE_AUTO_OBJ": "1", "STRATA_QL_PCIE_AUTO_ESCAPE_HALF": "1",
            "STRATA_QL_PREFETCH": "2", "STRATA_QL_PREFETCH_MODE": "B", "STRATA_QL_PF_SRC": "e2", "STRATA_QL_PF_HOSTFLAG": "1",
            "STRATA_QL_PF_PRIO": "1", "STRATA_QL_PF_LAND": "1", "STRATA_QL_PF_QUEUE": "1", "STRATA_QL_PREFETCH_STATS": "1",
            "STRATA_QL_PF_AUTO": "1",
            # 11/26 0.1.5（本人の決定．strata-desktop 10:4x）: 稠密部の MMVQ の型を起動の時に測って選ぶ（A．出力は同じビットの型だけ）．
            # CUDA の組み立ては元から既定で入，HIP の組み立ては既定で切なので，起動の道具から全部の GPU に同じ形で渡す（Radeon の実機の
            # 1 回: 協力者の RX 9060 XT で違う候補 0・完走．audit-1119\volunteer2-atest-result-1126.md）．--env STRATA_MMVQ_TUNE=0 で切れる
            "STRATA_MMVQ_TUNE": "1",
            # 12/01 0.2.0（本人の決定．エンジン 1 の A）: 長い頼みの読み方（塊ごと・layer-major）を，頼みの部分ごとにエンジンが選ぶ（1＝選ぶ，
            # 0＝塊だけ＝エンジンの既定，2＝2 塊以上は必ず layer-major）．CUDA のエンジンだけに渡す（下の AUTO_ENV_CUDA_ONLY）．
            # --env STRATA_PREFILL_LM_AUTO=0 で切れる
            "STRATA_PREFILL_LM_AUTO": "1",
            # 12/02 0.2.0（本人の決定 17:27．エンジン 1）: 文脈が 65,536 セル以上の verify の窓だけ，tail skip が落とした重みを足し直す
            # （再正規化．エンジン 81286f9e1．短い文脈は今までと同じグラフ）．CUDA のエンジンだけに渡す（下の AUTO_ENV_CUDA_ONLY）．
            # --env STRATA_ROUTE_TAIL_RENORM_MIN_KV=-1 で切れる
            "STRATA_ROUTE_TAIL_RENORM_MIN_KV": "65536",
            # 12/29 0.3.0 C22e parity: reclaim ~450-600 MiB CUDA granule waste (0-BIT exact) + adaptive prefill/prefetch
            "STRATA_QL_HC_SLAB": "1", "STRATA_QL_DENSE_SLAB": "1",
            "STRATA_DEQUANT_SIDE": "1", "STRATA_PREFILL_WALK_LEARN": "1",
            "STRATA_QL_PF_COUNT_AUTO": "1", "E1_B9_SYNC_LEND_RELEASE": "1"}
# 11/29 (engine 1): AUTO_ENV names given to a HIP engine only (STRATA_MMVQ_TUNE: upstream 0.2.23 has per-card tables
# on NVIDIA; the HIP default is engine 1's to decide).  test_template_flags.py leaves them out unless --hip
AUTO_ENV_HIP_ONLY = ("STRATA_MMVQ_TUNE",)
# 12/01: AUTO_ENV names given to a CUDA engine only.  A HIP build never takes the loan walk (generate.cpp lm_cannot: "a HIP build (the layer-major
# walk is the CUDA one)"), but with STRATA_PREFILL_LM_AUTO 1 it would page-lock the walk's tables before the RAM copy all the same.
AUTO_ENV_CUDA_ONLY = (
    "STRATA_PREFILL_LM_AUTO", "STRATA_ROUTE_TAIL_RENORM_MIN_KV", "STRATA_QL_PF_PRIO",
    "STRATA_DEQUANT_SIDE", "STRATA_PREFILL_WALK_LEARN",
)   # 12/02+12/29: CUDA only
# 12/02 (the manager 17:28): AUTO_ENV names not written into the config when the launcher's own environment names them: serve starts the engine
# from its own environment, which is the launcher's, with the config's env on top, so the value in the environment reaches the engine.  --env still wins.
AUTO_ENV_ENV_FIRST = ("STRATA_ROUTE_TAIL_RENORM_MIN_KV",)
# 12/30 0.3.0 Option 1 Vulkan: strip CUDA-only, HIP-only, and PCIe/DMA-specific env flags & args on Vulkan engines
# (let strata_vulkan 62c6009 auto-apply iGPU --mtp-max-t 2 and native Vulkan scheduling; user --env still wins).
AUTO_ENV_VULKAN_STRIP = (
    AUTO_ENV_CUDA_ONLY
    + AUTO_ENV_HIP_ONLY
    + (
        "AMD_SERIALIZE_KERNEL", "STRATA_HIP_VMM", "STRATA_HIP_ARENA",
        "STRATA_QL_DMA_THREAD0", "STRATA_QL_DMA_GPUFLAG", "STRATA_QL_FLAGB_EVENT", "STRATA_DMA_BATCH",
        "STRATA_PATTN_SM60", "STRATA_DENSE_F32", "STRATA_SPLIT_ARENA", "STRATA_AUX_CPUS",
        "STRATA_MMVQ_TUNE_CACHE",
        "STRATA_QL_HC_SLAB", "STRATA_QL_DENSE_SLAB", "STRATA_QL_PF_COUNT_AUTO", "E1_B9_SYNC_LEND_RELEASE",
        "STRATA_VERIFY_DEVICE_PLAN", "STRATA_QL_RAM_RING",
        "STRATA_SPEC_PROB", "STRATA_SPEC_PROB_GATE", "STRATA_SPEC_MIN_TEMP",
        "STRATA_QL_PCIE_AUTO", "STRATA_QL_PCIE_AUTO_OBJ", "STRATA_QL_PCIE_AUTO_ESCAPE_HALF",
        "STRATA_QL_PCIE_AUTO_STATE", "STRATA_QL_PCIE_MIXED", "STRATA_QL_PCIE_GROUP_ROWS",
        "STRATA_QL_PREFETCH", "STRATA_QL_PREFETCH_MODE", "STRATA_QL_PF_SRC", "STRATA_QL_PF_HOSTFLAG",
        "STRATA_QL_PF_LAND", "STRATA_QL_PF_QUEUE", "STRATA_QL_PREFETCH_STATS", "STRATA_QL_PF_AUTO",
        "STRATA_QL_SWAP_PACE", "STRATA_QL_PIN_BISECT", "STRATA_PARTIAL_PIN", "STRATA_PARTIAL_PIN_GIB",
        # 0.3.1 P0-2B (GH #7, K3 audit): W16/W17/W22 switches are CUDA-only (`m5n_main.cpp:900` exits rc=2 on non-CUDA)
        "E1_W16_EXPERT", "E1_W16_PLANES", "E1_W16_FUSE", "E1_W16_INT_HEAD",
        "E1_W16_SCORE_DECODE", "E1_W16_AUDIT",
        "E1_W17_WIDE", "E1_W17_GDP",
        "E1_W22_BAL_MIN1", "E1_W22_JOIN_HITS", "E1_W22_VRAM_RESERVE_MIB",
        "E1_W22_MAX_GRAPHS", "E1_W22_COST", "E1_W22_CPU_US", "E1_W22_KERN_US_PE",
    )
)
VULKAN_DROP_ARGS = {
    "--pcie-frac": 1,
    "--pcie-mode": 1,
    "--mtp-max-t": 1,
    "--prompt-cache-spread": 0,
    "--draft-model": 1,
    "--draft": 1,
    "--conversation-cache-mib": 1,
    "--conversation-cache-min-free-mib": 1,
    "--conversation-cache-slots": 1,
}
# 0.2.1 #1 (12/13 engine 3): the engine's fused control-vector kernel (on by default on gfx12 and gfx1151) refuses a second direction
# (STRATA_QL_CVEC2) and ends with rc 2.  make_config turns it off for a HIP engine whenever the second direction is passed.
CVEC_FUSE_ENV = "STRATA_CVEC_FUSE"
# 12/02 案 B の 6（本人が見つけた．管理 22:51．エンジン 1 の確かめ 22:50）: R10（省かない）の起動でエンジンに渡す順位．起動の順位が 0 だと
# 依頼の tail_skip 4・7（会話の画面の strata-r4・r7）も効かなかった．7 で飛ばしの仕組みを生かし，tail_skip の無い依頼の既定 0（R10）は
# serve が設定の default_tail_skip で補う（make_config）．依頼の 0 は起動 0 と同じ道（エンジン 1）．7 は付け漏れた依頼の保険（R10 に近い）
R10_ENGINE_TAIL = 7
# 12/08 エンジン 3（0.2.0 Phase 1．作者の作業開始の決めを管理 22:39 が伝え）: MTP の起動の既定．形（shape）ごとの入・切はこの 2 つの表の
# 1 か所（None＝形の無いモデル＝Sync．Phase 2 の Sync-S の測りの後に 1 行で替える）．どちらも MTP の起動だけ（DFlash2 を選んだ起動には
# 付けない）．言語を問わない既定（日本語だけの 50K 語彙 draft_vocab_ja.bin は使わない．下書きの語彙は全言語共通の 106K のまま）
# 12/18 エンジン 3（形ごとの分け．管理 03:59．03:45 の決め＝0.2.2 に Mistral のモデルを足す）: 「形がある＝Melc-L」と書いていた所を形ごとに．
# 長い文脈（100 万）の表（LC_*）を使える形と，Melc の R の勧め（spec の recommended_r_melc）を使う形．ほかの形（Mistral など）は
# どちらも使わない（長い文脈は断り，R は形の無い Sync と同じ道）．画面の setup.js・composer.js（Spec.rec）も同じ形の名前で絞る
LC_SHAPES = ("q4_lite", "m5n")
R_MELC_SHAPES = ("q4_lite",)
EXPERTS_BINS = ("experts.v3.bin", "experts.v2.bin", "experts.bin")


def _has_experts_bin(d):
    if not d:
        return False
    for nm in EXPERTS_BINS:
        p = os.path.join(d, nm)
        try:
            if os.path.isfile(p) and os.path.getsize(p) > 0:
                return True
        except OSError:
            pass
    return False
# 12/27（0.3.0）: FITQ v2 の Sync・Melc だけに渡す旗（無いエンジンは読まないだけ）．測りが済むまで空にする．候補は長い読みの 2 段の道
# ("E1_B9_SYNC_PF2_STAGE2", "1")・("E1_B9_SYNC_PF2_FUSEQ", "1")．読みは 13〜42 % 速く答えは同じだが，返事への効きを単独で比べていない
SYNC_FITQ2_ENV = ()
MTP_Q4_HEAD = {"q4_lite": True, None: False}       # --mtp-q4 head（MTP の頭を Q4 で読む）．SYNC_MTP_Q4=off で切，=head で入（表より先）
SPEC_AUTO_PROBE = {"q4_lite": True, None: False}   # STRATA_SPEC_AUTO_PROBE=1・STRATA_SPEC_AUTO_KCAL=SPEC_AUTO_KCAL（Melc-L の MTP）
SPEC_AUTO_KCAL = "2.0"
# 12/19 エンジン 3（Balt．item-m5n-config）: Balt のエンジン（strata-m5n）の形．serve は run config の arch で Balt と見分ける（配布の形では
# 形のエンジンは bin\strata(.exe) の名前で起きるので，名前では見分けられない）．旗は Flash-Next と同じ物を書く（serve の m5n_kind が訳すか，
# 理由を記録に書いて落とす．エンジン 1 の wp10-1219．モデル別に設計を変えない決まり）
M5N_SHAPES = ("m5n",)
M5N_ARCH = "mistral5nano"
GUI_URL = "http://127.0.0.1:3081/m/"
# 11/22 0.1.5 候補（本人の決定．GitHub Issue #2）: 設定 pcie_mode が auto のときの --pcie-mode はこの表 1 か所で決める．
# キーは "<OS>-<エンジンの種類>"（例 "win-hip-rdna2"）か "<OS>-<backend>"（例 "win-hip"．OS は win・linux）で，種類の方が先．
# 当たらなければ雛形のまま（dma）．
# 11/23 0.1.5（本人の決定 17:0x．C4）: Windows の Radeon は kernel 方式．RDNA2（RX 6900 XT）・RDNA3（RX 7800 XT）・RDNA4（RX 9060 XT）の
# 3 人で，dma は長い生成の途中で止まり（layer N never rang・timed out at layer N），kernel は止まらなかった．速さは同等．
# 11/24 0.1.5（本人の決定 9:0x）: Linux の Radeon も kernel 方式．Linux の RX 9060 XT（GitHub Issue #7．Sync-M・8,192 語）で
# dma・kernel とも止まらず，kernel は 1 窓 −1.0%（考える部分）・−3.2%（答えの部分），ホストの PCIe の頼み 2.5 → 0.001 ms／窓．
# 方式を OS で分けない（dma の止まりの原因は直していないので，Linux でも避けておく）．
# NVIDIA は dma のまま．設定 pcie_mode か --pcie-mode で方式を指した人はそのまま（sync settings set pcie_mode dma・sync up --pcie-mode dma で戻せる）
PCIE_MODE_AUTO = {"win-hip": "kernel", "linux-hip": "kernel"}
# 11/22 0.1.5 候補（radeon-vram-seat.md）: Windows の Radeon の席の外の VRAM（main の「総量 − 1.5 GiB」の空きの見込みから引く分）．
# RX 9060 XT（Sync-M）・RX 6900 XT（Sync-S）の記録（262144 トークン・k8v4・下書きの頭あり）から．NVIDIA は wintune.VRAM_ENGINE_GIB（6.1）のまま
VRAM_ENGINE_GIB_HIP_WIN = 7.2
VRAM_ENGINE_GIB_M5N = 4.0       # 0.3.0-beta.5.1 (Patch Set 21): Balt (m5n) dense trunk + 16K KV + CUDA (~4.0-4.3 GiB vs Qwen's 6.1 GiB)
M5N_RAM_EXTRA_WIN32_GIB = 0.75  # <=36 GiB Windows headroom for DMTP-5 (0.63 GiB) + GH #26 conv_cache + GGUF embd
M5N_KV_SLACK_GIB = 1.5          # 0.3.0 Patch Set 30: room above (experts_gib - seats_p) for kv_grow & VRAM variance -> SSD=0
M5N_SPLIT_MIN_AVAIL_GIB = 17.5  # minimum avail RAM to safely hold PinSeg (<=11.72 GiB) + engine (~3.5 GiB) + OS floor (~2.3 GiB)
M5N_SPLIT_AVAIL_RESERVE_GIB = 3.2  # reserve above clean zero-commit RO mmap tier (engine runtime + OS headroom)
M5N_SPLIT_TOTAL_RESERVE_GIB = 7.5  # never map clean RO mmap beyond (total_ram - 7.5 GiB)
SERVER_PY = LAY["server_py"]
# 11/24 本人の決定（エンジン 2）: VRAM の入れ替えの下限（--adapt-min-gain）もモデルで分けない（11/15 から Sync-M だけ 4・ほかは 3 だった）．
# 日常の形で Sync-S の 3 対 4 を確かめてから，全部 4 に（release\audit-1121\model-specific-settings-1124.md）
MIN_GAIN = "4"
# 12/04 エンジン 3（長文脈の型．管理の決め 17:27 の E・17:31 の 5・7）: 設定 long_context が入で，形のあるモデル（Melc-L）を起こす時の値．
# エンジン 1 の 17:27 の見立て: 今ある --kv-resident で動く．起動時に K/V の約 8 GiB を RAM に固定し，索引の鍵 約 1.25 GiB を VRAM に置く．
# 18:36 のエンジン 1 の答え（コードを読んで）: RAM の K/V は max_context の分を起動時に全部 pinned で取る（k8v4 で 1 セル・1 層 816 B×10 層×
# 1,048,576＝7.97 GiB．取れなければエンジンが止まる）．索引の鍵・RoPE の表・K/V の VRAM の窓はエンジンが専門家の VRAM の枠から自分で引く
# （session_bytes）ので，起動器は VRAM の予約に足さない（足すと専門家の VRAM が 1.25 GiB 減るだけ．前の下書きの +1280 MiB は二重だった）．
# --kv-resident は --kv-grow と一緒に使えない（エンジンは --kv-grow を切って動く）ので，ひな形の --kv-grow と STRATA_QL_KV_GROW_RESIDENT は外す．
# LC_MIN_RAM_GIB は仮（管理 17:31 の 7: エンジン 1 の確かめの数が出てから決める）
# 0.2.1 #5（12/13 作者の決め，管理 20:13 の伝え：線をもっと下げて 28 くらいにする．RAM 24 GB の利用者を弾ければよい．
# GitHub #16）: 32 → 28．Linux は積んだ RAM を /sys のブロックから数え（oscompat.installed_mem_gib），32 GB の PC が 31.9 GB になって
# 必ず断っていた．28 なら 32 GB の PC は通り，24 GB の PC は断る．線を越えた PC は，long_context_pick の choose が Melc-L を名指しで
# 選び直し，固定の K/V（約 8 GiB）を空きから先に引いて専門家の RAM の枠を下げて起こす（0.2.0 の 32 GB の Windows と同じ）．空きが
# 余白＋8 GiB を割る PC では専門家をほぼ SSD から読む（遅い）か，固定が取れず起動が落ちうる（推測．エンジン 2 の照らし 12/13 20:21）
LC_CONTEXT = 1048576
LC_KV = "k8v4"
LC_KV_RESIDENT = 32768
LC_PINNED_KV_GIB = 8.0
LC_MIN_RAM_GIB = 28
# 12/10 作者の決め（管理の窓 10:4x）：長い文脈のときも 8bit（K/V の設定どおり）にする．測って問題がなければ: 長い文脈の型も
# K/V を k8v4 に固定せず，ふつうの起動と同じ決め方にする（lc_kv）．利用者が形を置いていればその形，自動なら sync_ctx.int8_first（VRAM 23 GiB
# 以上の NVIDIA は k8＝int8）で，それ以外は LC_KV（k8v4）のまま＝23 GiB 未満の PC の自動は今と同じ．起動時に RAM に固定する K/V は形で変わる：
# エンジンの help（generate.cpp 2061 行）の 1 セル・1 層 k8v4 816 B・int8 1,056 B × 10 層 × 1,048,576 ＝ 7.97・10.31 GiB．k8v4 の 8.0 は
# 前のまま．q4_0（k4）は長い文脈では使わず k8v4 に読み替える（管理の決め 10:50：q4_0 と --kv-resident の組は動かした記録が無い．0.2.1 の候補）
LC_PINNED_KV_GIB_BY = {"k8v4": LC_PINNED_KV_GIB, "int8": 10.4}
LC_STARTUP_KV_GIB_BY = {"k8v4": 1.5, "int8": 2.0}   # 0.3.0 Step B: lazy chunk-0 host-KV (~0.56/0.71 GiB actual) + growth headroom


def lc_kv(kv_set):
    """12/10: 長い文脈の型の K/V．kv_set は利用者の値（設定の kv_format か sync up --kv．"auto" か k8v4・int8・q4_0）．
    利用者の k8v4・int8 はそのまま，q4_0 は LC_KV．自動は sync_ctx.int8_first（K/V の自動の直し 12/10）が真なら int8，ほか（その直しが
    無い時も）は LC_KV"""
    if kv_set and kv_set != "auto":
        return kv_set if kv_set in LC_PINNED_KV_GIB_BY else LC_KV
    S = getattr(H, "_sync_ctx", None)
    first = getattr(S, "int8_first", None) if S else None
    try:
        return "int8" if first and first(S.vram_gib(H)) else LC_KV
    except Exception:
        return LC_KV


# 11/15 16:55 本人: Sync-XS が選ばれるのは，大きい pack が全部は載らないとき（RAM 不足でも VRAM 不足でも．on_file_pct の判定）だけ．
# 速度重視で 1 つ小さい pack へ下げるときも Sync-XS へは下げない
NO_SPEED_DOWN_TO = ("sync-xs",)


def load_packs():
    """手元の pack の候補（大きい順．同じ大きさなら表引きなし bih3 が先）．モデルの一覧の models から作る．
    kernel: bih3＝表引きなし（速い），lut＝表引き（作者の PC の layout.dev.json の packs_extra だけ）．pending は入れない"""
    out = []
    for m in H.catalog().get("models", []):
        if m.get("pending") or not m.get("local_dir") or not m.get("experts_gib"):
            continue
        out.append({"id": m["id"], "name": m.get("name", m["id"]), "experts_gib": float(m["experts_gib"]), "kernel": "bih3",
                    "dir": m["local_dir"], "repo": (m.get("hf") or {}).get("repo") or None, "min_gain": MIN_GAIN,
                    "fits_ram_gib": float(m.get("fits_ram_gib") or 0),
                    # 11/16 夜: 画面の「おすすめ」（中継の modelsView．11/15 作者の決め：RAM 32 GB でも VRAM が 12 GB 未満なら Sync-XS）と同じ条件
                    "fits_vram_gib": float(m.get("fits_vram_gib") or 0), "vram_waived_ram_gib": float(m.get("vram_waived_ram_gib") or 0),
                    # 12/27（0.3.0）: pack の性質．起こすのに要る VRAM と，席の外の VRAM（MTP なし）．無い行には欄も付けない
                    **{k: float(m[k]) for k in ("vram_min_gib", "vram_base_gib") if m.get(k)},
                    # 12/04 エンジン 3（Melc）: 形（q4_lite．無ければ Flash-Next＝Strata のエンジン）と，要る共通の部品（一覧の needs）
                    "family": m.get("family") or None,
                    "codec_version": m.get("codec_version") or None,
                    # 12/27: 既定の min_p（一覧の行の値）と，自動の選びに入れるか（recommend: false＝名指しの時だけ）
                    "default_min_p": m.get("default_min_p"), "recommend": m.get("recommend") is not False,
                    "shape": m.get("shape") or None, "needs": list(m.get("needs") or []),
                    # 12/19 (item-m5n-needs): a shape row whose pack holds all it needs says self_contained: true (Balt); no needs then is no list error
                    "self_contained": m.get("self_contained") is True,
                    "m5n_level": m.get("m5n_level") or None,
                    "launch_args": list(m.get("launch_args") or []) or None,
                    "launch_env": dict(m.get("launch_env") or {}) or None,
                    "base_name": m.get("base_name") or None,
                    # 12/18 エンジン 3（Balt-M）: 一覧の行の efforts（dsh の深さの id）と effort_map（dsh の id → 送る深さ）．無ければ None＝今まで
                    "efforts": list(m.get("efforts") or []) or None, "effort_map": dict(m.get("effort_map") or {}) or None,
                    # 12/19 エンジン 3（本人の決め．管理 09:07）: 形のあるモデルの R の勧めの決まり（"sync"＝Sync と同じ 3 段．Balt）
                    "r_rule": m.get("r_rule") or None})   # 12/04: 名乗りの元のモデル（Melc は Qwen4-35B-A3B．無ければ Qwen3.8-Flash-Next）
    fits = {c["id"]: c["fits_ram_gib"] for c in out}
    for x in LAY.get("packs_extra") or []:
        out.append({**x, "dir": os.path.normpath(x["dir"]), "min_gain": x.get("min_gain", MIN_GAIN),
                    "fits_ram_gib": float(x.get("fits_ram_gib") or fits.get(x["id"], 0))})
    old = {m.get("id") for m in H.catalog().get("models", []) if m.get("legacy")}     # 12/27: 大きさが同じなら，前の版を後ろに
    out.sort(key=lambda c: (-c["experts_gib"], c["kernel"] != "bih3", c["id"] in old))
    return out


PACKS = load_packs()


def save_choice(pick, relay_port=3081):
    """起動したら choice.json に pack と tail skip を残す（画面が「いま動いているのは Sync-S R4」と出せるように）．
    作者の PC で日常の番号（3081）のときは，日常の中継の choice.json にも残す（layout.dev.json の daily_choice）"""
    rec = {"model": pick["id"], "r": pick["R"], "at": int(time.time() * 1000), "by": "sync_launch"}
    daily = [LAY["daily_choice"]] if LAY.get("daily_choice") and relay_port == 3081 else []
    for f in [H.path("models-state", "choice.json")] + daily:
        try:
            os.makedirs(os.path.dirname(f), exist_ok=True)
            json.dump(rec, open(f, "w", encoding="utf-8"))
        except OSError:
            pass


ON_FILE_OK_PCT = 3.0
# 11/27 エンジン 3: RAM の段の余裕（前の TIER_SLACK_GIB 1.0 と VISIBLE_TIER_GIB {24: 0, 32: 27, 48: 43}）は ramtier.py の 1 か所に移した
# 11/27 エンジン 3（0.2.0．確認箱 m1127-stab-hddwatch）: モデルの置き場が HDD か USB のドライブなら，エンジンの見張り（STRATA_WATCHDOG_S，60 秒）を
# 最初の長い頼みが終わるまで 600 秒にする（STRATA_WATCHDOG_FIRST_S．エンジン 0.2.0 の ql/engine-0200-e3-1127．古いエンジンは読まないだけ）．
# 最初の長い頼みは専門家をそのドライブから読むので，60 秒で止まっていた（F: の USB の HDD で同じ遅さを見ている）
WATCHDOG_FIRST_S_SLOW = 600


def lan_setup(s, host_arg, key_arg, dry, say):
    """11/27 エンジン 3（0.2.0．確認箱 m1127-use-lanapi）: API の鍵と LAN．(鍵, dry で起動のときに作る予定か) を返し，s["api_host"] を直す．
    鍵は --api-key → 環境変数 STRATA_API_KEY → 置き場（sync key）．設定 lan_api が on で --host が無ければ 0.0.0.0 で待ち受け，
    鍵が無ければ作る（dry は作らずに言うだけ）．鍵はこの起動の子（エンジン・中継・会話の中継・dsh）に環境変数で渡す（引数には書かない）"""
    import apikey
    key = key_arg or apikey.load() or ""
    later = False
    if s.get("lan_api") == "on" and s["api_host"] in ("127.0.0.1", "localhost", "::1") and host_arg is None:
        s["api_host"] = "0.0.0.0"
        if not key:
            if dry:
                later = True
                say("（dry: 起動のときに API の鍵を作ります）")
            else:
                key = apikey.new()
                say("ほかの機器から使うための API の鍵を作りました。鍵は PC で sync key show と入力すると見られます。")
                H.gui_quiet(say, "（ほかの機器では Authorization: Bearer <鍵> に入れます）")
        if os.name == "nt":
            say("Windows のファイアウォールが尋ねたら、プライベート ネットワークだけを許可してください。")
            H.gui_quiet(say, f"（API の番号 {s['api_port']}）")
    if key:
        os.environ["STRATA_API_KEY"] = key
    return key, later


def slow_model_drive(pre, pack_dir):
    """モデルの置き場のドライブが HDD か USB なら "HDD"・"USB"，そうでなければ（分からなければ）None．
    Windows は起動前の調べ（wintune.preflight の model_drive の media・bus），Linux は /sys（rotational と，道のりに usb）"""
    md = (pre or {}).get("model_drive") or {}
    if str(md.get("media") or "").upper() == "HDD":
        return "HDD"
    if str(md.get("bus") or "").upper() == "USB":
        return "USB"
    if os.name == "nt" or not pack_dir:
        return None
    try:
        st = os.stat(pack_dir)
        dev = os.path.realpath(f"/sys/dev/block/{os.major(st.st_dev)}:{os.minor(st.st_dev)}")
        disk = dev if os.path.isdir(os.path.join(dev, "queue")) else os.path.dirname(dev)   # 区画なら親のディスク
        if "/usb" in disk:
            return "USB"
        with open(os.path.join(disk, "queue", "rotational"), encoding="utf-8", errors="replace") as f:
            if f.read().strip() == "1":
                return "HDD"
    except (OSError, ValueError, AttributeError):
        pass
    return None
R_OF = {"speed": 4, "quality": 7}


def in_gui_window():
    """11/27 ②: アプリの枠（GUI の窓）が出力を読んでいる（枠が SYNC_GUI_WINDOW=1 を渡す）"""
    return os.environ.get("SYNC_GUI_WINDOW") == "1"


_OUT_LOST = False


def _out(s, err=False):
    """12/07 エンジン 3（本人の決め 00:53．起動 1 回目の失敗の守り 3）: 出力の先が切れていても（起こした中継や PowerShell が
    先に止まった: 12/07 の試しで次の print が OSError 22），起動の仕事を落とさない．書けない行は起動の記録（run の
    up-window.log）に書いて続ける．一度切れたら，以後の行は print せずに記録へ"""
    global _OUT_LOST
    if not _OUT_LOST:
        try:
            print(s, flush=True, file=sys.stderr if err else sys.stdout)
            return
        except (OSError, ValueError):
            _OUT_LOST = True
            try:  # 12/07（エンジン 2 のレビュー T1）: 終わりの flush を空打ちに（ため込みが残ると終了コードが 120 になる）
                sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")
            except OSError:
                pass
    try:
        with open(H.path("run", "up-window.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + "（出力の先が切れていたので記録だけ）" + str(s).strip() + "\n")
    except OSError:
        pass


def say(s):
    if in_gui_window():     # 11/27 ②（本人 OK）: 窓では行頭の空白と「・」を外す（「！」は残し，窓が色で見せる）
        s = s.lstrip()
        if s.startswith("・"):
            s = s[1:]
    s = sync_i18n.t(s)       # 11/17 I-10: 英語の画面なら英語に（日本語の画面は何もしない）
    _out(s, err=JSON_OUT)


def quiet(s):
    """11/27 ②（本人 OK）: 利用者に意味の無い内部の行（数字の内訳・道のり・API の案内など）．窓には出さず起動の記録
    （SYNC_HOME の run の up-window.log）にだけ書く．端末では今までどおり出す"""
    H.gui_quiet(say, s)


def say_n(k, s):
    """11/27 ②: 段の文．端末では頭に「k/5」を付け，窓では付けない（段は ⑧ の棒が見せる）"""
    say(s if in_gui_window() else f"{k}/{STEPS} {s}")


STEPS = 5      # 11/27 ⑧: 起動の段の数（PC を調べる・会話の画面・モデルの読み込み・準備・終わり）


def step_mark(k):
    """11/27 エンジン 3（0.2.0．本人の頼み ⑧ 起動の進捗バー）: アプリの枠が棒を描くための機械向けの行「SYNC-STEP k/5」．
    枠が SYNC_STEP_MARKS=1 を渡したときだけ出す（端末と古い枠には出さない．枠はこの行を窓の一覧に出さない）．
    訳さない（say を通さない）．--json のときは出さない（標準出力は結果の JSON だけ）"""
    if not JSON_OUT and os.environ.get("SYNC_STEP_MARKS") == "1":
        _out(f"SYNC-STEP {k}/{STEPS}")


PORT = 8080          # API の待ち受け（--port で変える）


def health(port=None):
    port = port or PORT
    if not H.listening(port):     # 11/15 S2: 待ち受けが無ければ聞かない（断られるまでの待ちを省く）
        return False
    # 11/18 W12: 「待ち受け＋/health が 200」だけでは llama-server・Open WebUI（既定 8080）を自分のエンジンと取り違える．
    # 答えが Sync-Strata のエンジンの形（"service": "strata"）か，自分で起こしたエンジン（procs.json の番号が合う．偽の Strata の試し）のときだけ True
    if H.strata_health(port):
        return True
    if (H.procs().get("engine") or {}).get("port") == port and H.alive("engine"):
        try:
            return urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2).status == 200
        except Exception:
            return False
    return False


def listening(port):
    return H.listening(port)      # 11/15 S2: OS の表で見る（つなぎに行かない）


def page_reads():
    if not H.OS.IS_WIN:       # 11/16 S2: Linux は /proc/vmstat の pgmajfault
        import lintune
        return lintune.page_reads(5.0)
    o = wintune.run_ps("$m = Get-Counter '\\Memory\\Page Reads/sec','\\Memory\\Available MBytes' -SampleInterval 5 -MaxSamples 1; "
                       "($m.CounterSamples | ForEach-Object { [math]::Round($_.CookedValue,0) }) -join ' '", 60).split()
    try:
        return float(o[0]), float(o[1])
    except (IndexError, ValueError):
        return None, None


def download_plan(pack):
    """公開版でここに入る手順（今夜は実行しない: 非公開の置き場の鍵を扱わないため）．
    huggingface_hub.snapshot_download(repo_id=pack['repo'], local_dir=<モデルの置き場>/<id>, max_workers=8) → MANIFEST.json の sha256 で確かめる →
    GGUF（語彙・射影）・下書きの層・トークナイザーも同じ形で．途中で切れたら同じ呼び出しで続きから．空きの確かめ（pack＋2 GiB）を先に．"""
    return {"repo": pack.get("repo"), "needs_gib": round(pack["experts_gib"] * 1.08 + 2.5, 1)}


# 11/18 E1（本人の決定）: コミットで枠が削られる PC では，エンジンが写す時に STRATA_RESIDENT_HEADROOM_GIB（ひな形 2）＋0.25 GiB の
# コミットを残し，起動後の空きは約 2.6 GiB になる（知り合いの PC の記録と，11/18 のこの PC の測り: 起動後＝写す時の空き − 枠 ＋ 0.3〜0.5）．
# 会話の預け置きの自動の大きさは (空き − 256 MiB) × 40% が 1,024 MiB 以上でないと off なので，2.75 GiB 要る．
# バッファーありになる PC だけ，エンジンに残させるコミットを 1 GiB 増やし（起動後 約 3.6 GiB → 預け置き 約 1,280 MiB），枠もその分下げる．
# 外れた専門家はファイルのキャッシュから読む．バッファーなしの PC は SSD から読む分が増えて decode が落ちるので下げない（預け置きは off のまま）
CONV_CACHE_EXTRA_GIB = 1.0
CONV_CACHE_FIX_MIB = 1024   # 12/08 エンジン 3（本人の要望．管理 04:59・05:18，監査 5 の案 1）: 自動が切になる見込みの時に渡す会話の預け置きの枠
CONV_CACHE_AUTO_FRAC = 0.40  # エンジンの自動の割合（engine/include/strata/core/conversation_memory.hpp:135．監査 5）


def conv_cache_fix(keep_free_gib, page_cache_room_gib, margin_gib):
    """12/08 エンジン 3（監査 5 の案 1）: 会話の預け置きの枠を起動器が明示するか．明示する時は CONV_CACHE_FIX_MIB，しない時は None
    （エンジンの自動のまま．RAM の多い PC は 8,192 まで使える）．
    エンジンは枠を渡されないと「起動後の空き RAM − 床」の 40 % を枠にし，1 GiB 未満なら切にする．床は max(1 GiB, keep_free_gib)．
    choose の room は「空き − 余白 − keep_free」なので，床が keep_free の時の起動後の「空き − 床」の見込みは page_cache_room（room − 枠）＋余白．
    明示するのは，床を上げた時（keep_free_gib > 0．ほかのアプリと一緒に使う）で，見込みの 40 % が 1 GiB 未満の時だけ．
    床が既定（1 GiB）の時は渡さない（11/18 の決め：空きの少ない PC は decode のために預け置きを切のまま．監査 5 の B3 は未測）．
    32 GB の PC の Melc-L の日常（床 8 GiB，起動後の空き約 9 GiB）はここに当たる（エンジン 1 の 04:41：切で reused 0，枠 1,024 で 6,488）"""
    if not keep_free_gib or float(keep_free_gib) <= 0:
        return None
    est = CONV_CACHE_AUTO_FRAC * max(0.0, float(page_cache_room_gib or 0) + float(margin_gib or 0))
    return CONV_CACHE_FIX_MIB if est < 1.0 else None


# 12/27 エンジン 3（作者の決め，管理 01:48 の伝え: 自動の設定で RAM の余裕が少ない時は，会話の控えを SSD 主体に）:
# 起動後に残る空き RAM の見込みが CONV_RAM_NEED_GIB に届かない PC では，エンジンの RAM の会話の控えを切にする
# （--conversation-cache-mib 0．エンジンが前から持つ「0＝切」の形）．会話の切り替えは，中継が SSD に保存・復帰する道（RAM の控えが
# 無い時の今までの道．0.2.1 も空きが 3.5 GiB に届かなければ RAM の控えは切で，この道だった）で回る．モデルでは分けない．
#   1.65  Balt の先読み（B2c-2）が動く空きの下限（m5n_backend_cuda.cpp の 1690 MiB）
#   1.40  起動の後，使ううちに減る分（12/26〜27 の画像なしの測り 10 腕で 0.90〜1.38 GiB．エンジン 1 01:36）
#   1.25  RAM の控えが使いうる分（積んだ RAM 36 GiB 以下のエンジンの上限 1,280 MiB．0.2.1 の最小の枠は 1,024）
CONV_RAM_NEED_GIB = 1.65 + 1.40 + 1.25
# Windows とほかのアプリが使う分．起動の時にたまたま空いていても，この分は使われる物と見る（この PC の起動 197 回の記録で，積んだ RAM − 起動前の
# 空き は中央 5.9・9 割 8.4・最大 10.4 GiB）．Linux は数えない（その時の空きだけで見る）
CONV_OS_USE_GIB = 8.5
# 利用者が会話の控えの RAM を自分で決めている印（1 つでもあれば自動の切り替えはしない）．SYNC_CONV_SSD_AUTO=0 で，この決めそのものを切る
CONV_USER_ENV = ("SYNC_CONV_CACHE_MIB", "SYNC_CONV_CACHE_SLOTS", "SYNC_CONV_FLOOR_MIB", "E1_B4_CONV_CACHE_MIB", "STRATA_NO_AUTO_CONVERSATION_CACHE")


def conv_free_after(pick, avail_gib, total_gib):
    """12/27: 起動後に残る空き RAM の見込み（GiB）＝ 空き − エンジン − RAM に置く専門家 − RAM に置く PLE の表．
    空きは「積んだ RAM − CONV_OS_USE_GIB」より多くは見ない（Windows）．Balt の RAM の専門家は，枠と「VRAM に入らない分」の小さい方．
    ほかのアプリに残す分（coexist）は引かない（その分の空きは在り，エンジンの床がそれを守る）"""
    a = float(avail_gib or 0)
    if H.OS.IS_WIN and float(total_gib or 0) > 0:
        a = min(a, float(total_gib) - CONV_OS_USE_GIB)
    ex = float(pick.get("experts_gib") or 0)
    ram_ex = min(float(pick.get("budget") or 0), ex)
    eng = wintune.ENGINE_RAM_GIB_WIN
    if pick.get("shape") in M5N_SHAPES:
        seats = pick.get("seats_seen_gib") if pick.get("seats_seen_gib") is not None else pick.get("seats_gib")
        ram_ex = min(ram_ex, max(0.0, ex - float(seats or 0)))
        eng += M5N_RAM_EXTRA_WIN32_GIB
    ple = float(pick.get("ple_gib") or 0) if pick.get("ple_ram") else 0.0
    return round(a - eng - ram_ex - ple, 2)


def conv_ssd_first(pick, args, extra_env=None):
    """12/27: この起動の会話の控えを SSD だけにするか（真なら make_config が --conversation-cache-mib 0 を渡す）．
    設定 session_cache_mode（--session-cache-mode）が ssd ならいつも（中継は毎回 SSD に保存・復帰するので，エンジンの RAM の控えは使われず RAM を
    取るだけ．作者の決め 12/27，管理 02:27 の伝え）．auto なら，choose が「余裕が少ない」（conv_ram_tight）と見た時だけで，12/08・11/18 の決めで
    RAM の控えをわざわざ取る起動（conv_cache_mib・conv_cache_extra_gib）は変えない．ram-only は変えない．
    どれも，利用者が控えの RAM を自分で決めている時（CONV_USER_ENV の環境変数か --env，ひな形の旗）は，その指定が先"""
    mode = pick.get("session_cache_mode") or "auto"
    if mode == "auto":
        if not pick.get("conv_ram_tight") or (os.environ.get("SYNC_CONV_SSD_AUTO") or "1").strip() == "0":
            return False
        if pick.get("conv_cache_mib") or float(pick.get("conv_cache_extra_gib") or 0) > 0:
            return False
    elif mode != "ssd":
        return False
    given = {str(kv).split("=", 1)[0] for kv in (extra_env or [])}
    if any((os.environ.get(k) or "").strip() or k in given for k in CONV_USER_ENV):
        return False
    return not any(f in args for f in ("--conversation-cache-mib", "--conversation-cache-slots"))


def file_tier_buffered(commit_limited, on_file_gib, page_cache_room_gib):
    """11/18 E1: ファイルの側をバッファーありで読むか．コミットで枠が削られ，ファイルの側に専門家が残り，ファイルのキャッシュに
    使える RAM がその半分以上（かつ 2 GiB 以上）あるときだけ（本家 #3237 の境目）"""
    on_file_gib = float(on_file_gib or 0)
    return bool(commit_limited) and on_file_gib > 0 and float(page_cache_room_gib or 0) >= max(2.0, 0.5 * on_file_gib)


# 11/27 エンジン 3（jun76 さんの 5090 の記録．strata-desktop 20:1x の 3．エンジン 1 の答え 20:1x）: VRAM の予約を前の起動の記録から学ぶ．
# エンジンは頼みの始めの空きが 512 MiB を割ると「Add --vram-reserve-mib M to the config's args」を出す（M ＝ 予約＋(512 − 空き) を 64 MiB に切り上げ）．
# 5090・予約 768 で 444・314 MiB しか空かず，M ＝ 896・1024 が出ていた（本家は後の確保 256 MiB を見込んで 807 MiB 空けていた）．同じ GPU の次の起動は
# 予約を max(自動, M) にする（利用者の vram_reserve_mib が先．席が MIN_SLOTS を割る値は使わない）．エンジンが自分で空きを作る起動からは学ばない:
#   (a) 起動の最初の「free VRAM is read for the whole card」（席をカード全体の空きから決める．Windows の NVIDIA）
#   (b) 「… MiB of VRAM free once everything is loaded (below N)」（読み込みの終わりにエンジンが席を返した）
VRAM_ADVICE_RE = r"Add --vram-reserve-mib (\d+) to the config's args"
VRAM_SELF_RE = r"free VRAM is read for the whole card|of VRAM free once everything is loaded \(below \d+\)"
# 11/30（本人の決め 01:58．エンジン 2 の突き合わせ vram-reserve-review-e2-1130.md）: 上の 2 つは古いエンジンの文で，rb のエンジンでは一度も
# 当たっていなかった．学びは rb のエンジンの文で拾い，次の起動の前に前の起動の記録を読む形（rampeak.learn_runtime と同じ）に替えた．
# 失敗の印（どれも同じ起動の記録の中で．頼みの始めの「are free at the start of this request」は 450 でも 768 でも毎回出るので数えない）:
#   b  読み込み後の LOW（境 256）: 「MiB of VRAM free with everything loaded - LOW: requests may stall; add --vram-reserve-mib M」→ max(M, 予約＋128)
#   c  止まりの報告の「VRAM free when this request began: N MiB - LOW: a card this full can page GPU memory」で N < 320 → 予約＋256
#   e  「no progress for N s during a request」か「verify: timed out at layer」．同じ起動に b か c（N < 320）がある時だけ → 予約＋128
#   （vram-full-stall の止まりは rb のエンジンが書かないので印にしない）
# 学ばない起動: 「free VRAM is read for the whole card」（STRATA_VRAM_FREE=device）と「the VRAM reserve was lowered to N MiB so the expert
# cache fits」（#496．エンジンが予約を下げて席を収めた．上げても席が無いだけ）．戻し: 印の無い起動が 5 回続いたら 64 ずつ．11/30 02:2x: 決め打ちの
# 下限は置かず，前の起動の「N MiB of VRAM free with everything loaded」から 64 引いて 384 を割るなら戻さない（始まりの値より下にも戻りうる）
VRAM_SIGN_B_RE = r"MiB of VRAM free with everything loaded - LOW: requests may stall; add --vram-reserve-mib (\d+)"
VRAM_SIGN_C_RE = r"VRAM free when this request began: (\d+) MiB - LOW: a card this full can page GPU memory"
VRAM_SIGN_E_RE = r"no progress for \d+ s during a request|verify: timed out at layer \d+"
# 34.2: live drop line at first OOM (closing "W22_GRAPH base=..." is lost on TerminateProcess: 0/16 daily Balt boots)
VRAM_SIGN_W_RE = r"strata-m5n: W22: a window graph \([^\n]*?\) could not be [^\n]*\(out of memory\)"
VRAM_SIGN_T_RE = r"W22_GRAPH\b[^\n]*\btimeouts=[1-9]\d*|W22: a device wait passed its bound"
VRAM_M5N_RE = r"strata-m5n:|W22_GRAPH\b"
VRAM_M5N_EFF_RE = r"W22_GRAPH WDDM headroom \((\d+) MiB\)"
VRAM_LEARN_MAX_M5N_MIB = 1280
VRAM_LOWERED_RE = r"the VRAM reserve was lowered to \d+ MiB so the expert cache fits"
VRAM_NO_LEARN_RE = r"free VRAM is read for the whole card|" + VRAM_LOWERED_RE
VRAM_LOADED_RE = r"(\d+) MiB of VRAM free with everything loaded"
VRAM_EASE_KEEP_LOADED_MIB = 384   # 11/30 02:2x: 戻した後の読み込み後の空きがこれを割らない所まで
VRAM_PAGE_N_MIB = 320        # 印 c・e の絞り（頼みの始めの空きがこれ未満．エンジン 2 の案．450 の頼みの始めは 448〜462 なので当たらない）
VRAM_LEARN_MAX_MIB = 2048
VRAM_EASE_AFTER = 5          # 印の無い起動がこれだけ続いたら
VRAM_EASE_STEP_MIB = 64      # これだけ戻す


def vram_advice(text):
    """記録の中のエンジンの予約の勧め（最大の M）と，エンジンが自分で空きを作る印があるか"""
    ms = [int(x) for x in re.findall(VRAM_ADVICE_RE, text or "")]
    return (max(ms) if ms else None), bool(re.search(VRAM_SELF_RE, text or ""))


def _vram_key(gpu_name):
    return re.sub(r"\s+", " ", str(gpu_name or "").strip()).lower() or "gpu"


def vram_learned(gpu_name, m5n=False):
    try:
        d = json.load(open(H.path("run", "vram-reserve.json"), encoding="utf-8"))
        r = d.get(_vram_key(gpu_name) + ("|m5n" if m5n else "")) or {}   # 34.2: Balt and Sync/Melc learn apart
        return int(r["reserve_mib"]) if r.get("reserve_mib") else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def vram_signs(text):
    """11/30: 1 回の起動の記録から，失敗の印と次の起動の予約の上げ方を読む．戻り値: (印の名前の list, 勧めの M か None, 学ばない起動か, 読み込みまで来たか)"""
    t = text or ""
    signs, adv = [], None
    ms = [int(x) for x in re.findall(VRAM_SIGN_B_RE, t)]
    if ms:
        signs.append("b")
        adv = max(ms)
    if any(int(n) < VRAM_PAGE_N_MIB for n in re.findall(VRAM_SIGN_C_RE, t)):
        signs.append("c")
    if signs and re.search(VRAM_SIGN_E_RE, t):
        signs.append("e")
    if re.search(VRAM_SIGN_W_RE, t):
        signs.append("w")
    if signs and re.search(VRAM_SIGN_T_RE, t):
        signs.append("t")
    loaded = [int(x) for x in re.findall(VRAM_LOADED_RE, t)]
    # Patch Sets 34.1/34.2: models.dist.json sets STRATA_VRAM_FREE=device on m5n, so "free VRAM is read for
    # the whole card" prints on every m5n boot; only VRAM_LOWERED_RE disables learning on m5n logs
    # (legacy Sync/Melc keeps full VRAM_NO_LEARN_RE unchanged).
    is_m5n = bool(re.search(VRAM_M5N_RE, t))
    no_learn = bool(re.search(VRAM_LOWERED_RE if is_m5n else VRAM_NO_LEARN_RE, t))
    return signs, adv, no_learn, (min(loaded) if loaded else None)


def vram_learn_runtime(started_path, gpu_name, base_mib):
    """11/30（本人の決め 01:58）: 次の起動の前に，前の起動の記録（started.json の log と log_offset から後ろ．serve が途中で起こし直した分も
    続く）の印を読み，同じ GPU の vram-reserve.json の予約を上げる・戻す．rampeak.learn_runtime と同じ形．同じ記録は 2 度読まない．
    戻り値: ("up"|"ease"|"clean"|None, 予約 MiB か None)．SYNC_VRAM_LEARN=0 では何もしない"""
    if os.environ.get("SYNC_VRAM_LEARN", "1").strip() == "0":
        return None, None
    try:
        st = json.load(open(started_path, encoding="utf-8"))
        log, off = st.get("log"), int(st.get("log_offset") or 0)
        args = [str(x) for x in (st.get("args") or [])]
        used = int(args[args.index("--vram-reserve-mib") + 1]) if "--vram-reserve-mib" in args[:-1] else None
        with open(log, "rb") as f:
            f.seek(off)
            text = f.read().decode("utf-8", "replace")
    except (OSError, ValueError, TypeError, IndexError):
        return None, None
    if used is None:
        return None, None
    seen = f"{log}|{off}"
    f_ = H.path("run", "vram-reserve.json")
    try:
        d = json.load(open(f_, encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    if not isinstance(d, dict):
        d = {}
    m5n = bool(re.search(VRAM_M5N_RE, text))
    eff = max([int(x) for x in re.findall(VRAM_M5N_EFF_RE, text)] or [0]) if m5n else 0
    k = _vram_key(gpu_name) + ("|m5n" if m5n else "")
    r = d.get(k) if isinstance(d.get(k), dict) else {}
    if r.get("seen") == seen:
        return None, r.get("reserve_mib")      # 学び済み（同じ記録を 2 度読んだ）
    signs, adv, no_learn, loaded = vram_signs(text)
    r["seen"] = seen
    try:
        cur = int(r["reserve_mib"]) if r.get("reserve_mib") else None
    except (ValueError, TypeError):
        cur = None
    what = None
    if no_learn or (loaded is None and "w" not in signs):
        pass                                   # エンジンが自分で席を収めた起動・読み込みまで来なかった起動からは学ばない（数にも入れない）
    elif signs:
        up = max(used, eff) + 128
        if "b" in signs and adv:
            up = max(up, adv)
        if "c" in signs:
            up = max(up, max(used, eff) + 256)
        up = min(VRAM_LEARN_MAX_M5N_MIB if m5n else VRAM_LEARN_MAX_MIB, up)
        if up > (cur or 0):
            r["reserve_mib"], what = up, "up"
            cur = up
        r.update(clean=0, sign=",".join(signs), sign_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    else:
        # 11/30 02:2x: 印の無い起動を数える（学んだ値が無くても．戻しは始まりの値より下にも行きうる）．5 回で，前の起動の予約から 64 戻す．
        # ただし前の起動の読み込み後の空き − 64 が 384 を割るなら戻さない（そのまま数え直す）
        try:
            r["clean"] = int(r.get("clean") or 0) + 1
        except (ValueError, TypeError):
            r["clean"] = 1
        what = "clean"
        if r["clean"] >= VRAM_EASE_AFTER:
            r["clean"] = 0
            new = used - VRAM_EASE_STEP_MIB
            if loaded - VRAM_EASE_STEP_MIB >= VRAM_EASE_KEEP_LOADED_MIB and new >= wintune.RESERVE_FLOOR_MIB and eff <= used:   # 34.2: under the engine's floor an ease does nothing
                r["reserve_mib"], cur, what = new, new, "ease"
            else:
                what = "hold"
    r["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    d[k] = r
    try:
        os.makedirs(os.path.dirname(f_), exist_ok=True)
        with open(f_ + ".tmp", "w", encoding="utf-8") as w:
            json.dump(d, w, ensure_ascii=False, indent=1)
        os.replace(f_ + ".tmp", f_)
    except OSError:
        return None, None
    return what, cur


def vram_remember(gpu_name, reserve_mib, m5n=False):
    try:
        f = H.path("run", "vram-reserve.json")
        try:
            d = json.load(open(f, encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        if not isinstance(d, dict):
            d = {}
        d[_vram_key(gpu_name) + ("|m5n" if m5n else "")] = {"reserve_mib": int(reserve_mib), "at": time.strftime("%Y-%m-%d %H:%M:%S")}
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f + ".tmp", "w", encoding="utf-8") as w:
            json.dump(d, w, ensure_ascii=False, indent=1)
        os.replace(f + ".tmp", f)
        return True
    except Exception:
        return False


# 11/27 エンジン 3（jun76 さんの 5090 の記録．strata-desktop 20:1x の 4）: 混在 CPU（P コアと E コア）の CPU の人数．エンジンは混在 CPU で P コアだけを
# 使う（記録: 8 P-cores・12 E-cores で 7 人）．本家は 13 人（P＋E）．どちらが速いかは PC で違うので，その場で測って決める:
# エンジンの「hybrid CPU detected …」の行で混在を知り，次の起動を今の形（"p"），その次を全部のコア（"all"．--pool-affinity all）で起こし，
# 温めの decode の tok/s と短い頼みの読みの tok/s を残す（run\cpu-pool.json）．3 回目からは良い方: "all" は，どちらも 3% より落ちず，どちらかが
# 3% 以上速いときだけ．エンジンが替わったら（exe の大きさと時刻）測り直す．利用者が --pool-workers・--pool-affinity を渡した・coexist のときは触らない
POOL_GAIN = 1.03
POOL_LOSS = 0.97


def _pool_file():
    return H.path("run", "cpu-pool.json")


def pool_state():
    try:
        d = json.load(open(_pool_file(), encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _engine_id(exe):
    try:
        st = os.stat(exe)
        return f"{st.st_size}:{int(st.st_mtime)}"
    except (OSError, TypeError):
        return None


def pool_arm(state, engine_id):
    """この起動の腕（"p"・"all"・"p2"），混在 CPU と分かっていなければ None．11/30 03:1x（本人の決め 案 B）: p → all → p をもう 1 回（p2．
    1 回目はファイルのキャッシュが冷えていて不利なので）→ 4 回目から all と p2 で決める"""
    if not state.get("hybrid"):
        return None
    arms = state.get("arms") if state.get("engine") == engine_id else {}
    arms = arms or {}
    if "p" not in arms:
        return "p"
    if "all" not in arms:
        return "all"
    if "p2" not in arms:
        return "p2"
    a, b = arms["p2"], arms["all"]
    ok = lambda k: (a.get(k) or 0) <= 0 or (b.get(k) or 0) >= (a.get(k) or 0) * POOL_LOSS   # noqa: E731
    up = lambda k: (a.get(k) or 0) > 0 and (b.get(k) or 0) >= (a.get(k) or 0) * POOL_GAIN   # noqa: E731
    return "all" if ok("decode_tok_s") and ok("read_tok_s") and (up("decode_tok_s") or up("read_tok_s")) else "p"


def pool_record(state, engine_id, hybrid, arm, decode_tok_s, read_tok_s):
    """混在 CPU の印と，この起動の腕の測りを残す"""
    if hybrid:
        state["hybrid"] = hybrid
    if state.get("engine") != engine_id:
        state["engine"], state["arms"] = engine_id, {}
    if arm and (decode_tok_s or read_tok_s):
        state.setdefault("arms", {})[arm] = {"decode_tok_s": decode_tok_s, "read_tok_s": read_tok_s, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        f = _pool_file()
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f + ".tmp", "w", encoding="utf-8") as w:
            json.dump(state, w, ensure_ascii=False, indent=1)
        os.replace(f + ".tmp", f)
    except OSError:
        pass


# 11/30（管理の決め 03:06 の 3．エンジン 1 03:07）: CPU の専門家の pool の「1 つの束」の 2 つの形を，上の混在 CPU の腕と同じ形で測る:
# 1 回目は Sync の形（STRATA_QL_POOL_ONEPHASE=1．完成版の既定），2 回目は本家の形（=0．本家の STRATA_POOL_DEP），3 回目からは速い方
# （本家の形は，decode・読みのどちらかが 3% 以上速く，どちらも 3% より落ちない時だけ）．CPU とエンジンの版で残す．利用者の --env と
# 起動の道具の環境の明示が勝ち，その時は測らない．どちらが働いたかはエンジンの 1 行で確かめ，行の無いエンジンでは測らない
ONEPHASE_ENV = "STRATA_QL_POOL_ONEPHASE"
ONEPHASE_LINE_RE = r"CPU expert pool: (?:(Sync's one-batch layer call)|(upstream's STRATA_POOL_DEP))"


def _cpu_id():
    import platform
    return f"{platform.processor() or os.environ.get('PROCESSOR_IDENTIFIER', '')}|{os.cpu_count()}"


def onephase_arm(state, engine_id, cpu_id=None):
    """この起動の 1 つの束の腕（"sync"・"up"・"sync2"）．測り終えていれば速い方，行の無いエンジンなら None．11/30 03:1x（本人の決め 案 B）:
    sync → up → sync をもう 1 回（sync2．1 回目は冷えていて不利）→ 4 回目から up と sync2 で決める"""
    o = state.get("onephase") or {}
    if o.get("engine") != engine_id or o.get("cpu") != (cpu_id or _cpu_id()):
        return "sync"
    if o.get("unsupported"):
        return None
    arms = o.get("arms") or {}
    if "sync" not in arms:
        return "sync"
    if "up" not in arms:
        return "up"
    if "sync2" not in arms:
        return "sync2"
    a, b = arms["sync2"], arms["up"]
    ok = lambda k: (a.get(k) or 0) <= 0 or (b.get(k) or 0) >= (a.get(k) or 0) * POOL_LOSS   # noqa: E731
    up = lambda k: (a.get(k) or 0) > 0 and (b.get(k) or 0) >= (a.get(k) or 0) * POOL_GAIN   # noqa: E731
    return "up" if ok("decode_tok_s") and ok("read_tok_s") and (up("decode_tok_s") or up("read_tok_s")) else "sync"


def onephase_decided(state, engine_id, cpu_id=None):
    o = state.get("onephase") or {}
    return (o.get("engine") == engine_id and o.get("cpu") == (cpu_id or _cpu_id()) and
            (bool(o.get("unsupported")) or {"sync", "up", "sync2"} <= set((o.get("arms") or {}).keys())))


def onephase_record(state, engine_id, arm, log_text, decode_tok_s, read_tok_s_, cpu_id=None):
    """この起動の 1 つの束の腕の測りを残す（エンジンの行で働いた形を確かめる）"""
    cid = cpu_id or _cpu_id()
    o = state.get("onephase") or {}
    if o.get("engine") != engine_id or o.get("cpu") != cid:
        o = {"engine": engine_id, "cpu": cid, "arms": {}}
    m = re.search(ONEPHASE_LINE_RE, log_text or "")
    if m is None:
        o["unsupported"] = True            # この版のエンジンは 1 行を出さない（2 つの形を持たない）: 測らない
    else:
        seen = "sync" if m.group(1) else "up"
        if (arm if arm != "sync2" else "sync") == seen and (decode_tok_s or read_tok_s_):
            o.setdefault("arms", {})[arm] = {"decode_tok_s": decode_tok_s, "read_tok_s": read_tok_s_, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
        elif (arm if arm != "sync2" else "sync") != seen:
            o["mismatch"] = f"{arm} asked, {seen} ran at {time.strftime('%Y-%m-%d %H:%M:%S')}"   # 腕と違う形が働いた（記録だけ．数えない）
    state["onephase"] = o
    pool_record(state, state.get("engine"), None, None, None, None)   # 書き出し（pool の腕の記録はそのまま）


def read_tok_s(text):
    """記録の頼みの行の読みの tok/s（8 語以上読んだ物の平均．温めの頼み）"""
    vals = [float(m[1]) for m in re.findall(r"prompt \d+ tokens = \d+ reused \+ (\d+) read in \d+ ms \(([\d.]+) tok/s\)", text or "")
            if int(m[0]) >= 8]
    return round(sum(vals) / len(vals), 1) if vals else None


def file_tier_buffered_any(file_set_gib, page_cache_room_gib):
    """11/27 エンジン 3（jun76 さんの 5090 の記録．strata-desktop 20:1x の 2）: OS を問わず，ファイルの側に残る量（枠に入らない専門家＋
    前の起動で RAM に入らなかった貸す席の専門家）をファイルのキャッシュに置ける RAM があれば，バッファーを通して読む．2 回目からはファイルの側も
    RAM から読める．前は Windows でコミットに削られた PC だけで，Linux は空き RAM が 110 GiB あっても直読み（頼みのたびに SSD から 4.4〜79.5 GB）．
    置けないときは前のまま直読み（ページキャッシュが入れ替わり続けて遅くなる形を避ける．file_tier_buffered と同じ 2 GiB の下限）"""
    fs = float(file_set_gib or 0)
    return fs > 0 and float(page_cache_room_gib or 0) >= max(2.0, fs)


def last_lend(model_id):
    """11/27: 前の起動（同じモデル）で貸す席のうち RAM に入らなかった専門家の量（GiB）．last.json の lend（engine_report）．無ければ None"""
    try:
        d = json.load(open(f"{ROOT}/last.json", encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if ((d.get("pick") or {}).get("id")) != model_id:
        return None
    ln = d.get("lend") or {}
    g = ln.get("unkept_gib")
    return float(g) if isinstance(g, (int, float)) else None


def serve_crash(path, tail=65536):
    """11/29（エンジン 1 の載せ直しの 1 回目: serve が `import strata_tokenizer` で落ち，起動の道具は RAM の枠を 17 → 8.5 GiB と縮めて
    4 回やり直した）: serve（server.py）が起動の途中で Python の例外で終わったなら，その例外の 1 行（例 "ModuleNotFoundError: No module
    named 'strata_tokenizer'"）．設定を緩めても直らないので，やり直さずにこの 1 行を出す．serve の出力の最後の tail バイトの，最後の
    Traceback の後ろで，serve の server.py の枠を通った物だけを見る（エンジンの記録の行は対象外）．無ければ None"""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - tail))
            text = f.read().decode("utf-8", "replace")
    except (OSError, TypeError, ValueError):
        return None
    i = text.rfind("Traceback (most recent call last):")
    if i < 0:
        return None
    block = text[i:]
    if "server.py" not in block:
        return None
    for line in reversed([x.strip() for x in block.splitlines() if x.strip()]):
        if re.match(r"^[A-Za-z_][A-Za-z0-9_.]*(Error|Exception|Interrupt|Exit)(:|$)", line):
            return line[:300]
    return None


def commit_restart(cur, rep):
    """11/18 E1（本人の決定）: 起動の道具はコミットで枠が削られないと見たのに，エンジンがコミットで枠を削った PC（12 GB のカードは
    写す前に VRAM の分のコミットを 8〜13 GiB 取り，ENGINE_COMMIT_GIB の見積もり 2.0 より多い．11/18 のこの PC の測り）．
    コミットで削られた PC として，バッファーあり＋会話の預け置きの分（choose と同じ）で 1 回だけ起こし直す設定を返す．
    起こし直しても変わらない（1 GiB 下げてもバッファーありにならない）なら None（そのまま使う）"""
    if not H.OS.IS_WIN or cur.get("commit_limited") or cur.get("commit_restarted"):
        return None
    if not rep.get("conv_cache_off"):    # 11/18 の通し試験: 預け置きが入っている起動まで起こし直していた（読み込み 1 回と枠 1.24 GiB の損）
        return None
    g = rep.get("granted_budget_gib")      # エンジンの「exceeds available commit」の行だけ（RAM で削った行は数えない）
    b_asked = float(cur.get("budget") or 0)
    if g is None or g + 0.25 >= b_asked:
        return None
    b0 = max(wintune.MIN_BUDGET_GIB, int(float(g) * 4) / 4.0)
    if b0 <= wintune.MIN_BUDGET_GIB + 0.25:
        return None
    onf0 = float(cur.get("on_file_gib") or 0) + max(0.0, b_asked - b0)
    b2 = max(wintune.MIN_BUDGET_GIB, int((b0 - CONV_CACHE_EXTRA_GIB) * 4) / 4.0)
    onf2 = round(onf0 + (b0 - b2), 2)
    pcr2 = round(max(0.0, float(cur.get("ram_room_gib") or 0) - b2), 2)
    if not file_tier_buffered(True, onf2, pcr2):
        return None
    eg = float(cur.get("experts_gib") or 0)
    _sof, _sop = shown_on_file(dict(cur, budget=b2))   # 12/12（(b) 案 1）
    return dict(budget=b2, commit_limited=True, on_file_gib=onf2, on_file_pct=round(100 * onf2 / eg, 1) if eg else 0.0,
                page_cache_room_gib=pcr2, conv_cache_extra_gib=CONV_CACHE_EXTRA_GIB, conv_cache_short=False,
                on_file_seen_gib=_sof, on_file_seen_pct=_sop)


COEXIST_KEEP_FRAC, COEXIST_KEEP_MIN_GIB, COEXIST_FREE_CORES = 0.2, 6.0, 2   # 11/27 エンジン 3（m1127-use-coexist-*）: 設定 coexist


def coexist_plan(pre):
    """11/27 エンジン 3（0.2.0．確認箱 m1127-use-coexist-ram・-prio．本人 OK の分け方．既定は切）: 「ほかのアプリと一緒に使う」の中身．
    RAM は全体の 2 割（最低 6 GiB）をほかのアプリに残す（ram_squeeze もしない），CPU の優先度は通常（既定の above をやめる．below にはしない），
    CPU の専門家の計算は 2 コア分空ける（--pool-workers．既定は物理コアから自分の 1 つを引いた数），GPU の優先度は下げる
    （STRATA_QL_PRIO_GPU=below．0.2.0 のエンジンから．古いエンジンは読まないだけ）．数は PC の量から決める（決め打ちの GiB にしない）"""
    total = float((pre.get("ram") or {}).get("total_gib") or 0)
    cores = int((pre.get("cpu") or {}).get("cores") or 0)
    return {"keep_gib": round(max(COEXIST_KEEP_MIN_GIB, COEXIST_KEEP_FRAC * total), 1),
            "workers": max(1, cores - 1 - COEXIST_FREE_CORES) if cores else None}


# 12/12 エンジン 1（(b) 案 1．管理の決め 13:10．handoff-1212 §3「VRAM の見積もり」）: 文と表示の「VRAM の席」と「SSD に残る量」は，同じ GPU と
# 同じ pack の前の起動でエンジンが実際に取った席（記録の「expert cache N slots, X GiB of VRAM」の最後の値）から出す．まだ無ければ今の見込み
# （空き − VRAM_ENGINE_GIB − 予約）．Melc は席の外の VRAM が Flash-Next より小さく，見込み約 0.8 GiB に対し実際は 3.1 GiB だった（サーバー機の
# 3060 Ti）．エンジンの設定の計算（枠・ファイルの側の読み方・コミットの枠）は今の見込みのまま（設定は変えない＝auto.json は前と同じ）．
# vram_learn_runtime と同じ形（started.json の log と log_offset から後ろ．同じ記録は 2 度読まない）．SYNC_SEAT_LEARN=0 で学ばない
SEAT_LOG_RE = r"expert cache (\d+) slots, (\d+(?:\.\d+)?) GiB of VRAM"


def _seat_pack_key(pack_dir):
    return os.path.basename(os.path.normpath(str(pack_dir or ""))).lower()


def _seat_variant(context, kv):
    """0.2.1 #14（12/13 エンジン 3．エンジン 1 の 12/12 の nit）: 学んだ席の鍵に足す起動の形（--max-context と --kv）．K/V は VRAM に
    置くので，文脈の長さや K/V の形を替えた次の起動では席の数が変わる．前は GPU の名前と pack の置き場の名前だけを鍵にしていて，
    替えた後の起動で前の形の席が「前の起動の実際」として出ていた"""
    try:
        ctx = int(context) if context not in (None, "") else 0
    except (TypeError, ValueError):
        ctx = 0
    return f"{ctx}/{str(kv or '').strip().lower()}"


# 12/27: エンジンは席が 0 の時，上の行を出さずにこの行を出す（generate.cpp）．後ろは，1 つ目を出さずに席 0 で起きた時の行（4 GB の測り，空き 3,080 MiB）
SEAT_ZERO_RE = r"0-slot expert cache mode|token graph hit path: 0 resident experts"


def seat_learn_runtime(started_path, gpu_name, zero=False):
    """前の起動の記録から，その GPU と pack の実際の席（GiB）を run\\vram-seats.json に覚える．戻り値は覚えた値か None．
    zero（12/27．小さい VRAM の型の PC だけ真）: 席なしで起きた回を 0 と覚える．ほかの PC では今までどおり，その回からは学ばない"""
    if os.environ.get("SYNC_SEAT_LEARN", "1").strip() == "0":
        return None
    try:
        with open(started_path, encoding="utf-8") as f:
            st = json.load(f)
        log, off = st.get("log"), int(st.get("log_offset") or 0)
        args = [str(x) for x in (st.get("args") or [])]
        pack = _seat_pack_key(args[args.index("--pack") + 1]) if "--pack" in args[:-1] else ""
        _arg = lambda k: args[args.index(k) + 1] if k in args[:-1] else None
        variant = _seat_variant(_arg("--max-context"), _arg("--kv"))     # 0.2.1 #14
        with open(log, "rb") as f:
            f.seek(off)
            text = f.read().decode("utf-8", "replace")
    except (OSError, ValueError, TypeError, IndexError):
        return None
    ms = re.findall(SEAT_LOG_RE, text)
    if zero:                                   # 起こし直しのある記録では，後に出た方がその回の終わりの形
        ms = [(m.group(1) or "0", m.group(2) or "0.00") for m in re.finditer(SEAT_LOG_RE + "|" + SEAT_ZERO_RE, text)]
    if not pack or not ms:
        return None                            # 席を取るところまで来なかった起動からは学ばない
    f_ = H.path("run", "vram-seats.json")
    try:
        with open(f_, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    if not isinstance(d, dict):
        d = {}
    k = _vram_key(gpu_name)
    g = d.get(k) if isinstance(d.get(k), dict) else {}
    seen = f"{log}|{off}"
    pk = f"{pack}@{variant}"                   # 0.2.1 #14: pack の置き場の名前＋起動の形（0.2.0 の鍵 pack だけの行は読まない）
    if isinstance(g.get(pk), dict) and g[pk].get("seen") == seen:
        return g[pk].get("seats_gib")          # 学び済み（同じ記録を 2 度読んだ）
    g[pk] = {"seats_gib": round(float(ms[-1][1]), 2), "slots": int(ms[-1][0]), "seen": seen}
    d[k] = g
    try:
        with open(f_ + ".tmp", "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(f_ + ".tmp", f_)
    except OSError:
        return None
    return g[pk]["seats_gib"]


def seats_learned(gpu_name, ctx_kv=None):
    """{pack の置き場の名前（小文字）: 席 GiB}．無ければ {}．0.2.1 #14: ctx_kv＝今度の起動の (--max-context, --kv)．同じ形で学んだ席だけ
    （ctx_kv が None なら何も返さない＝見込みのまま）"""
    if ctx_kv is None:
        return {}
    tail = "@" + _seat_variant(*ctx_kv)
    try:
        with open(H.path("run", "vram-seats.json"), encoding="utf-8") as f:
            g = (json.load(f) or {}).get(_vram_key(gpu_name)) or {}
        return {p[:-len(tail)]: float(v["seats_gib"]) for p, v in g.items()
                if p.endswith(tail) and isinstance(v, dict) and v.get("seats_gib") is not None}
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return {}


def shown_on_file(pick):
    """（(b) 案 1）文と表示の「SSD に残る量」(GiB, %)．席は学んだ値（無ければ見込み），枠は今の値．計算に使う on_file_gib は替えない"""
    ex = float(pick.get("experts_gib") or 0)
    s = pick.get("seats_seen_gib", pick.get("seats_gib"))
    if s is None or not ex:
        return float(pick.get("on_file_gib") or 0), float(pick.get("on_file_pct") or 0)
    of = max(0.0, ex - float(s) - float(pick.get("budget") or 0))
    return round(of, 2), round(100 * of / ex, 1)


def stage2_cap(cap_b, room_p, avail, pre, ram_max=None):
    """0.2.2 段 2 の安全版（12/17 本人の決め．エンジン 2 の 12:10 の 6）: 段 2 で空けた分で枠を上げる時は，エンジンが枠を固定した後の
    空きの見込み（空き − エンジン − 枠）が段 2 の床を割らない所まで．ただし段 1 だけの時の枠（段 2 の前の空きで数えた room）より下げない．
    pre に stage2_pin_floor_gib が無い（段 2 を流していない）時と，利用者が ram_max_gib を置いた時はそのまま．
    stage2_strict（殺した後も段 2 の子が残っている回．エンジン 2 12:58 の低 1）の時は，段 1 の枠より下げてでも「空き − エンジン − 床」まで"""
    pf = pre.get("stage2_pin_floor_gib")
    if pf is None or ram_max is not None:
        return cap_b
    if pre.get("stage2_strict"):
        return min(cap_b, max(0.0, avail - wintune.ENGINE_RAM_GIB_WIN - float(pf)))
    room1 = room_p - (avail - float(pre.get("stage2_avail_before_gib") or avail))
    return min(cap_b, max(room1, avail - wintune.ENGINE_RAM_GIB_WIN - float(pf)))


_EXE_MARKER_CACHE = {}


def is_vulkan_exe(exe):
    """Return True if exe path points to a Vulkan engine binary (strata_vulkan / strata-m5n-vulkan / vulkan/)."""
    s = str(exe or "").replace("\\", "/").lower()
    if not s:
        return False
    base = os.path.basename(s)
    return ("vulkan" in base) or ("/engine/vulkan/" in s) or ("/engine-vulkan" in s)


def _exe_has_marker(exe, marker: bytes):
    """0-GPU cached static binary string check. Returns True/False if exe exists on disk, else None."""
    if not exe or not os.path.isfile(str(exe)):
        return None
    try:
        st = os.stat(str(exe))
        key = (os.path.normcase(os.path.abspath(str(exe))), int(st.st_size), int(st.st_mtime_ns), marker)
        if key not in _EXE_MARKER_CACHE:
            with open(str(exe), "rb") as fh:
                _EXE_MARKER_CACHE[key] = (marker in fh.read())
        return _EXE_MARKER_CACHE[key]
    except OSError:
        return None


def _exe_supports_cvec(exe):
    """True unless exe is a real binary on disk that rejects or lacks --control-vector-scaled."""
    if _exe_has_marker(exe, b"start it without --control-vector") is True:
        return False
    got = _exe_has_marker(exe, b"--control-vector-scaled")
    return True if got is None else bool(got)


def _exe_supports_cvec2(exe):
    """True unless exe is a real binary on disk that rejects cvec or lacks STRATA_QL_CVEC2."""
    if _exe_has_marker(exe, b"start it without --control-vector") is True:
        return False
    got = _exe_has_marker(exe, b"STRATA_QL_CVEC2")
    return True if got is None else bool(got)


def _exe_supports_vision(exe):
    """True unless exe is a real binary on disk that rejects or lacks --vision (e.g. Sync/Melc strata_vulkan)."""
    if _exe_has_marker(exe, b"start it without --vision") is True:
        return False
    got = _exe_has_marker(exe, b"--vision")
    return True if got is None else bool(got)


def _strip_cli_flags(args, drop_map):
    """Remove flags named in drop_map ({flag: arity}) from an argv list cleanly."""
    out = []
    i = 0
    n = len(args)
    while i < n:
        a = str(args[i])
        if a in drop_map:
            i += 1 + int(drop_map[a])
            continue
        out.append(args[i])
        i += 1
    return out


def _vulkan_mtp_compatible(mtp_path, shape=None):
    """12/31 0.3.0 (Finding #2): Return False when a Vulkan Sync/Melc engine is given an --mtp dir lacking experts.txt.

    CUDA/HIP Sync engines load the 4-file sync-v2-shared/mtp-rt directory natively, Melc mtp-rt-q4k ships
    experts.txt, and Balt (m5n) uses its own experts_k.txt + DMTP-5 loader; Vulkan sync/strata_vulkan(.exe)
    hard-fails with `mtp: cannot open .../experts.txt` if experts.txt is absent.
    """
    if shape in M5N_SHAPES or not mtp_path:
        return True
    p = str(mtp_path)
    if os.path.isfile(p):
        return True
    if os.path.isdir(p):
        return os.path.isfile(os.path.join(p, "experts.txt"))
    return shape is not None


def resolve_backend(ev=None, engine=None, pick=None, hip_probe_fn=None, app=None, exe_suffix=None):
    """12/30 0.3.0 Option 1 Backend Auto-Selection Priority:
      1. Explicit SYNCSTRATA_BACKEND=vulkan|hip|cuda override
      2. Explicit Vulkan engine binary path (is_vulkan_exe(engine))
      3. NVIDIA -> 'cuda' | AMD ROCm HIP-supported GPU (with working HIP runtime) -> 'hip' |
         Non-CUDA / Non-HIP GPUs (Intel Arc/Xe, AMD 680M/RDNA1/Vega) or broken HIP fallback -> 'vulkan'."""
    import sync_env as _SE
    req = _SE.requested_backend()
    if req:
        return req
    if engine and is_vulkan_exe(engine):
        return "vulkan"
    if ev is None:
        try:
            ev = _SE.check()
        except Exception:
            ev = {}
    eng = (ev or {}).get("engine")
    bk = _SE.backend_for_engine(eng)
    if bk == "hip":
        shape = (pick or {}).get("shape")
        family = (pick or {}).get("family")
        vk = H.vulkan_engine(shape=shape, family=family, app=app, exe_suffix=exe_suffix) if hasattr(H, "vulkan_engine") else None
        if vk:
            if hip_probe_fn is not None:
                try:
                    _ord, _arch, _devs = hip_probe_fn(engine, None)
                    if _ord is None:
                        return "vulkan"
                except Exception:
                    return "vulkan"
            elif H.OS.IS_WIN and engine and os.path.isfile(str(engine)):
                _ed = os.path.dirname(os.path.abspath(str(engine)))
                if any(not os.path.isfile(os.path.join(_ed, dll)) for dll in HIP_RUNTIME_BESIDE):
                    return "vulkan"
    return bk


def _effective_gpu_device(pick=None, gpu_device=None):
    """0.3.1 P2-5: Resolve active `gpu_device` ('cuda:0'|'hip:0'|'vulkan:0') or None when auto/unset."""
    raw = gpu_device if gpu_device is not None else ((pick or {}).get("gpu_device") if isinstance(pick, dict) else None)
    if raw is None:
        try:
            raw = H.effective().get("gpu_device")
        except Exception:
            raw = None
    s = str(raw or "").strip().lower()
    return None if s in ("", "auto") else s


def resolve_engine_for_pick(pick, ev=None, explicit_engine=None, hip_probe_fn=None, app=None, exe_suffix=None, gpu_device=None):
    """Resolve the exact engine binary & backend for a model pick across CUDA, HIP, and Vulkan
    (supporting both Windows .exe and Linux binaries cleanly; gracefully returning engine_exe=None if absent)."""
    import sync_env as _SE
    shape = (pick or {}).get("shape")
    family = (pick or {}).get("family")
    root_app = os.path.abspath(app or H.APP)
    x = H.X if exe_suffix is None else str(exe_suffix)
    if ev is None:
        try:
            ev = _SE.check()
        except Exception:
            ev = {}
    req = _SE.requested_backend()

    if explicit_engine and explicit_engine != ENGINE:
        eng_kind = (ev or {}).get("engine") or LAY.get("engine_kind") or H.engine_kind()
        bk = "vulkan" if is_vulkan_exe(explicit_engine) else ("hip" if is_hip_exe(explicit_engine) else (req or _SE.backend_for_engine(eng_kind) or "cuda"))
        return {
            "backend": bk,
            "engine_exe": explicit_engine,
            "engine_lib_dirs": [os.path.dirname(os.path.abspath(explicit_engine))],
            "vision_exe": None,
            "part": f"engine-{eng_kind}-{shape}" if (eng_kind and shape) else (f"engine-{eng_kind}" if eng_kind else "engine"),
            "fallback_reason": None,
        }

    _gd_applied = False
    _gd_id = None
    if not req:
        _gd = _effective_gpu_device(pick, gpu_device)
        if _gd:
            ev, _gd_ch, _gd_warn = _SE.apply_gpu_device(ev, _gd)
            if _gd_warn:
                print(f"[sync] warning: {_gd_warn}", file=sys.stderr)
            elif _gd_ch:
                _gd_applied = True
                _gd_id = _gd_ch["id"]

    eng_kind = (ev or {}).get("engine") or LAY.get("engine_kind") or H.engine_kind()
    bk = (_SE.backend_for_engine(eng_kind) if _gd_applied else None) or resolve_backend(ev=ev, engine=None, pick=pick, hip_probe_fn=None, app=root_app, exe_suffix=x)
    if bk == "vulkan":
        vk = H.vulkan_engine(shape=shape, family=family, app=root_app, exe_suffix=x)
        part = f"engine-vulkan-{shape}" if shape else "engine-vulkan"
        return {
            "backend": "vulkan",
            "engine_exe": vk["engine_exe"] if vk else None,
            "engine_lib_dirs": vk["engine_lib_dirs"] if vk else [],
            "vision_exe": vk["vision_exe"] if vk else None,
            "part": part,
            "fallback_reason": None,
            **({"gpu_device": _gd_id} if _gd_id else {}),
        }

    # CUDA or HIP component resolution
    part = f"engine-{eng_kind}-{shape}" if (eng_kind and shape) else (f"engine-{eng_kind}" if eng_kind else "engine")
    cand_exe = None
    lib_dirs = []
    vis_exe = None
    if app is None and exe_suffix is None:
        if shape:
            se = H.shape_engine(shape, backend=bk, family=family, engine_kind_override=eng_kind)
            if se:
                cand_exe, lib_dirs, vis_exe = se["engine_exe"], se["engine_lib_dirs"], se.get("vision_exe")
        elif eng_kind:
            _b = os.path.join(H.engine_part_dir(f"engine-{eng_kind}"), "bin")
            _e = os.path.join(_b, "strata" + x)
            if os.path.isfile(_e):
                cand_exe, lib_dirs = _e, [_b]
                _v = os.path.join(_b, "strata-vision" + x)
                vis_exe = _v if os.path.isfile(_v) else None
    else:
        _b = os.path.join(H.engine_part_dir(part, root_app), "bin")
        for _nm in (("strata-m5n" + x, "strata" + x) if shape == "m5n" else ("strata" + x,)):
            _e = os.path.join(_b, _nm)
            if os.path.isfile(_e):
                cand_exe, lib_dirs = _e, [_b]
                _v = os.path.join(_b, "strata-vision" + x)
                vis_exe = _v if os.path.isfile(_v) else None
                break

    # Graceful AMD HIP -> Vulkan runtime fallback when HIP binary/runtime is missing,
    # hip_probe returns empty, OR strata-device reports all devices unrunnable (e.g. gfx1200 on 5-arch HIP build!).
    if bk == "hip" and req != "hip" and not _gd_applied:
        hip_broken = False
        why_fb = None
        if not cand_exe:
            hip_broken, why_fb = True, "hip_binary_missing"
        elif hip_probe_fn is not None:
            try:
                _ord, _arch, _devs = hip_probe_fn(cand_exe, lib_dirs)
                if _ord is None:
                    hip_broken = True
                    why_fb = "hip_arch_unsupported" if _devs else "hip_probe_empty"
            except Exception:
                hip_broken, why_fb = True, "hip_probe_error"
        elif H.OS.IS_WIN and any(not os.path.isfile(os.path.join(os.path.dirname(cand_exe), dll)) for dll in HIP_RUNTIME_BESIDE):
            hip_broken, why_fb = True, "hip_runtime_dll_missing"
        elif not os.environ.get("SYNC_SKIP_HIP_PROBE"):
            # When strata-device is present alongside/sibling to cand_exe, verify the card's gfx arch is runnable
            _sd_nm = "strata-device" + x
            _sd_dir = os.path.dirname(os.path.abspath(cand_exe))
            if os.path.isfile(os.path.join(_sd_dir, _sd_nm)) or any(
                d and os.path.isfile(os.path.join(os.path.abspath(d), _sd_nm)) for d in lib_dirs
            ):
                try:
                    _ord, _arch, _devs = _SE.hip_probe(cand_exe, lib_dirs)
                    if _ord is None:
                        hip_broken = True
                        why_fb = "hip_arch_unsupported" if _devs else "hip_probe_empty"
                except Exception:
                    hip_broken, why_fb = True, "hip_probe_error"
        if hip_broken:
            vk = H.vulkan_engine(shape=shape, family=family, app=root_app, exe_suffix=x)
            if vk:
                return {
                    "backend": "vulkan",
                    "engine_exe": vk["engine_exe"],
                    "engine_lib_dirs": vk["engine_lib_dirs"],
                    "vision_exe": vk["vision_exe"],
                    "part": f"engine-vulkan-{shape}" if shape else "engine-vulkan",
                    "fallback_reason": why_fb,
                }

    return {
        "backend": bk or "cuda",
        "engine_exe": cand_exe,
        "engine_lib_dirs": lib_dirs,
        "vision_exe": vis_exe,
        "part": part,
        "fallback_reason": None,
        **({"gpu_device": _gd_id} if _gd_id else {}),
    }


def engine_here(p):
    """12/19 エンジン 3（0.3.0．本人 12/19 10:33・10:52）+ 12/30 Vulkan: この pack のエンジンが入っているか（エンジンはモデルを取る時に入れる）．
    入れた先の並びだけを見る（作者の並びは今までどおり True）"""
    if LAY.get("kind") != "installed":
        return True
    try:
        res = resolve_engine_for_pick(p)
        if res.get("backend") == "vulkan":
            return bool(res.get("engine_exe"))
    except Exception:
        pass
    if p.get("shape"):
        return bool(H.shape_engine(p["shape"]))
    return os.path.isfile(ENGINE)


ENGINE_SKIPPED = []      # 12/19: 自動の選びが，エンジンが入っていないので外したモデル（id・name・part．起動の結果 engines_missing に載る）
VRAM_BLOCKED = []        # 12/27: 小さい VRAM の型の PC で，GPU のメモリが足りないので外したモデル（id・name・need_gb．起動の結果 vram_blocked に載る）


def vram_need_gib(p, vram_total_gib, parts=None):
    """12/27（0.3.0）: 小さい VRAM の型（wintune.is_low_vram）の PC で，この pack を起こせない時に要る VRAM（GiB）．起こせる時と，線以上の PC は None．
    行の vram_min_gib（無ければ今までの線 約 7.04）と，pack のエンジンの部品に小さい VRAM の印があるか（parts＝sync_env の low_vram の並び．
    None なら見ない）で決める．モデルの名前では分けない"""
    if not wintune.is_low_vram(vram_total_gib):
        return None
    need = float(p.get("vram_min_gib") or 0) or wintune.min_vram_gib()
    if float(vram_total_gib) < need:
        return need
    return wintune.min_vram_gib() if parts is not None and engine_part(p) not in parts else None


def low_tail_off(p, vram_total_gib):
    """12/27（0.3.0）: 小さい VRAM の型の PC で，tail skip を切る訳．"total"＝総量が少ない（4 GB のカード），"seats"＝いまの空きでは席の見込みが 0，
    "learned"＝前の起動（同じ GPU・pack・文脈の長さ・K/V の形）で席が取れなかった．どれでもなければ空．
    learned は，空きが戻った後の最初の起動でもう 1 回だけ切のままになる（その起動で席を覚え直し，次から戻る）"""
    if wintune.tail_skip_off(vram_total_gib):
        return "total"
    if not float(p.get("seats_gib") or 0):
        return "seats"
    seen = p.get("seats_seen_from") == "learned" and float(p.get("seats_seen_gib") or 0) < wintune.LOW_SEATS_MIN_GIB
    return "learned" if seen else ""


def vram_need_text(b, vram_total_gib):
    return f"{b['name']} には VRAM {b['need_gb']} GB 以上の GPU が必要です（この PC は {float(vram_total_gib):.0f} GB）。"


def engine_part(p):
    """この pack が使うエンジンの部品の名前（engine-<種類>・engine-<種類>-<形>．種類は sync_env の選んだ物）"""
    k = LAY.get("engine_kind") or H.engine_kind() or "?"
    return f"engine-{k}-{p['shape']}" if p.get("shape") else f"engine-{k}"


def choose(pre, preset, want, ram_max=None, reserve_mib=None, keep_free_gib=0.0, seat_ctx_kv=None, lc_kv_gib=0.0):
    """pack と設定を決める．理由を日本語の行で返す．seat_ctx_kv（0.2.1 #14）＝今度の起動の (文脈の長さ, K/V の形)．文と表示の席に，
    同じ形で学んだ席を使う（None なら見込み）"""
    g0 = (pre.get("gpus") or [{}])[0]
    display = (g0.get("display_active") or "").lower().startswith("enabled")
    reserve = wintune.reserve_for(float(g0.get("vram_total_mib") or 0) / 1024, display)    # 画面あり VRAM 10 GiB 以上 768・未満 512，なし 512（11/18 の静かな測りで決めた．wintune.reserve_for）
    if reserve_mib is not None:      # 11/15 app1115: 設定 vram_reserve_mib
        reserve = int(reserve_mib)
    _lv_used = None
    if reserve_mib is None:          # 11/27（3）: 同じ GPU の前の起動でエンジンが勧めた予約（vram_learned）．席が MIN_SLOTS を割るなら使わない
        try:                         # 11/30: 前の起動の記録の失敗の印で学ぶ（上げる・戻す）．元の値は reserve_for（画面あり 10 GiB 以上 450）
            vram_learn_runtime(os.path.join(ROOT, "cfg", "started.json"), g0.get("name"), reserve)
        except Exception:
            pass
        _lv = vram_learned(g0.get("name")) if os.environ.get("SYNC_VRAM_LEARN", "1").strip() != "0" else None   # 11/29: SYNC_VRAM_LEARN=0 turns it off
        _vf = pre.get("vram_free_assumed_gib") or (g0.get("vram_free_mib") or 0) / 1024
        if _lv and _lv > reserve and _vf - wintune.VRAM_ENGINE_GIB - _lv / 1024 >= wintune.MIN_SLOTS * wintune.SLOT_MIB / 1024:
            reserve = _lv
            _lv_used = int(_lv)
        elif _lv and _lv < reserve:   # 11/30 02:2x: 印の無い起動で戻した値（始まりの値より小さい＝席が増える側）はそのまま使う
            reserve = _lv
            _lv_used = int(_lv)
        elif _lv and _lv == reserve:
            _lv_used = int(_lv)
    avail = pre["ram"].get("avail_if_stopped_gib") or pre["ram"]["avail_gib"]
    vram_free = pre.get("vram_free_assumed_gib") or (g0.get("vram_free_mib") or 0) / 1024
    # 11/22 0.1.5 候補（radeon-vram-seat.md．Issue #7 の RX 9060 XT・#2 の RX 6900 XT の記録）: Windows の Radeon（nvidia-smi が無く，下の main で
    # 「総量 − 1.5 GiB」を空きと見込んだ GPU．g0["assumed"]）は，仮想メモリーが無く K/V を文脈の全部の分 最初から VRAM に置くので，席の外の VRAM が
    # NVIDIA の 6.1 GiB より大きい（両方の記録で 席の前の使用 7.6 GiB＋下書きの頭 0.19，WDDM の枠は総量の約 0.9 GiB 下 → 総量から約 8.7 GiB）
    # 12/30 0.3.0 E1-P1: Strix Halo (0x1586) / UMA integrated GPU must NOT apply discrete hip_pin_cap
    radeon_win = bool(g0.get("assumed")) and H.OS.IS_WIN and not bool(g0.get("integrated"))
    seats = max(0.0, vram_free - (VRAM_ENGINE_GIB_HIP_WIN if radeon_win else wintune.VRAM_ENGINE_GIB) - reserve / 1024)
    # 12/27（0.3.0）: 小さい VRAM の型の PC か（wintune.is_low_vram）．線以上・量の分からない PC・Radeon の見込みの値では偽
    _vt_low = 0.0 if g0.get("assumed") else float(g0.get("vram_total_mib") or 0) / 1024
    low = wintune.is_low_vram(_vt_low)
    # 12/12（(b) 案 1）: 文と表示の席は，同じ GPU と pack の前の起動の実際（seats_learned）．下の計算は上の seats のまま
    try:
        seat_learn_runtime(os.path.join(ROOT, "cfg", "started.json"), g0.get("name"), zero=low)
    except Exception as _e:
        if not isinstance(_e, FileNotFoundError):
            print(f"[sync] warn: seat_learn_runtime failed: {_e}", file=sys.stderr)
    seats_seen_map = seats_learned(g0.get("name"), seat_ctx_kv)   # 0.2.1 #14: 同じ文脈の長さと K/V の形で学んだ席だけ
    # 11/27（budget-lend-region-plan-1127.md の B．strata-desktop の決め）: 空き RAM から引く余白は，前の起動で測った読み込みの山から（rampeak．
    # モデルごと．初めての起動は今の決め打ち＋max(1 GiB, RAM の 3%)）．coexist（11/27）はほかのアプリの分をさらに残す
    total_ram = float(pre["ram"].get("installed_gib") or pre["ram"].get("total_gib") or 0)
    base_margin = wintune.ENGINE_RAM_GIB_WIN + wintune.SAFETY_GIB
    try:   # 11/28（案 2）: 前の起動の頼みごとの最低の空きを学ぶ（started.json はこの後の起動の直前に書き直される）
        rampeak.learn_runtime(os.path.join(ROOT, "cfg", "started.json"))
    except Exception as _e:
        if not isinstance(_e, FileNotFoundError):
            print(f"[sync] warn: rampeak.learn_runtime failed: {_e}", file=sys.stderr)
    peaks = rampeak.load()

    _total_keep_gib = float(keep_free_gib or 0) + float(lc_kv_gib or 0)

    def room_of(mid):
        m, how = rampeak.margin_gib(mid, total_ram, base_margin, engine_headroom_gib(), peaks)
        return avail - m - _total_keep_gib, m, how
    room = avail - base_margin - _total_keep_gib   # （手元に pack が無いときの説明の行だけ）
    # 11/17 G: Windows のコミット（メモリ＋ページファイルの上限）の空きでも枠を決める（エンジンは 空き − 2.25 に削る．知り合いの PC で 16〜19 GiB を頼んで 7〜13 GiB しか取れなかった）
    cfree = pre["ram"].get("commit_free_gib") if H.OS.IS_WIN else None
    commit_room = None if cfree is None else max(0.0, cfree - wintune.ENGINE_COMMIT_GIB - wintune.COMMIT_HEADROOM_GIB)
    cands = []
    # 12/04 エンジン 3（Melc．エンジン 2 のレビュー 18:05 の 1）: 一覧の行で起動できない（pack か，自分の部品のうち任意でない物がそろっていない）
    # pack は候補にしない．前は「任意でない部品が 1 つでも無ければ初めての起動」で main が止めていたが，今は起動できるモデルが 1 つでもあれば
    # 止めないので，部品の無い Sync を選んで --native などの無いままエンジンを起こしえた．一覧に無い行（作者の packs_extra）はそのまま
    _rows = {m.get("id") for m in H.catalog().get("models", [])}
    _ready = set(H.models_state()["ready"])
    unready = []
    # 12/19（0.3.0）: エンジンが入っているモデルが 1 つでもあれば，その中から選ぶ（名前で指したモデルは外さない: 起動の所が，エンジンが
    # 無い事と入れ方を言う）．どのモデルのエンジンも無ければ今までどおり選び，起動の所が同じく言う．起動では何も落とさない
    # 12/27（0.3.0）: 小さい VRAM の型の PC では，GPU のメモリが足りないモデルを先に外す（線以上の PC では need はいつも None＝前と同じ）
    _lparts = (pre.get("low_vram") or {}).get("parts")
    VRAM_BLOCKED[:] = []
    _any_engine = any(engine_here(p) for p in PACKS if _has_experts_bin(p["dir"])
                      and not (p["id"] in _rows and p["id"] not in _ready) and not vram_need_gib(p, _vt_low, _lparts))
    no_engine = []
    for p in PACKS:
        if not _has_experts_bin(p["dir"]):
            continue
        if p["id"] in _rows and p["id"] not in _ready:
            unready.append(p)
            continue
        _need = vram_need_gib(p, _vt_low, _lparts)
        if _need:
            VRAM_BLOCKED.append({"id": p["id"], "name": p["name"], "need_gb": int(-(-_need // 1))})
            continue
        if _any_engine and want != p["id"] and not engine_here(p):
            no_engine.append(p)
            continue
        room_p, margin_p, margin_how = room_of(p["id"])
        is_m5n = p.get("shape") in M5N_SHAPES
        seats_p = max(0.0, vram_free - VRAM_ENGINE_GIB_M5N - reserve / 1024) if (is_m5n and not radeon_win) else seats
        if low:      # 12/27: 席の外の VRAM は行の値で（Sync の 6.1 GiB では席を 0 と見て，SSD に残る量を多く見積もる）
            seats_p = wintune.low_seats_gib(vram_free, p.get("vram_base_gib"))
        room_eff = max(0.0, room_p - M5N_RAM_EXTRA_WIN32_GIB) if (is_m5n and H.OS.IS_WIN and 0 < total_ram <= 36.0 and ram_max is None) else room_p
        # 11/17 G: 頼みたい枠（今までどおり．設定 ram_max_gib があればそれ，無ければ空き RAM から）→ コミットの枠で更に削る
        cap_b = float(ram_max) if ram_max is not None else room_eff
        cap_b = stage2_cap(cap_b, room_eff, avail, pre, ram_max)     # 0.2.2 段 2 の安全版: 段 2 の後の枠は床を割らない所まで
        want_b = max(0.0, min(p["experts_gib"] - seats_p, cap_b))
        # 11/27（GitHub Issue #11．wintune.SEAT_MISS_FRAC の説明）: 全部（またはほぼ全部）VRAM に載る見込みでも，席の見込み違いの分は RAM に置ける枠に
        miss = wintune.SEAT_MISS_FRAC * seats_p
        if p["experts_gib"] - seats_p < miss:
            want_b = max(want_b, min(miss, p["experts_gib"], max(0.0, cap_b)))
        if radeon_win and ram_max is None:
            # 11/22 0.1.5 候補（radeon-vram-seat.md）: Windows の Radeon は席の見込みで枠を頭打ちにしない．エンジンの席は見込みより小さくなりうる
            # （RX 9060 XT: 見込み 7.6 に対し 4.56 GiB．ほかのアプリの VRAM が WDDM の枠の数字に入らず，書いた後に 2 GiB 返した）．頭打ちの差の
            # 3.0 GiB が，空き RAM 85 GiB でも SSD に残った．エンジンは GPU に無い専門家を順位の順に枠まで入れ，余れば貸す席の専門家も残し，
            # 確保は入れた分だけ（expert_source.cpp の bytes = at）なので，大きめの枠は無駄にならない．ただし固定の上限（RAM の約半分 − 2.1 GiB．
            # wintune の pin_cap）を超えて増やすことはしない（RAM 32 GB の PC は今と同じ．Issue #2 の固定の断りを増やさない）
            # 11/22 レビュー E1・L3（安全側に）: 上げる量は席の見込み違いの実績（9060 XT で 3.0 GiB）＋0.5 まで（S2_EXTRA_GIB）．固定の上限は P1 と
            # 同じ hip_pin_cap（RAM の半分 − 2.95．11/24 から DXGI の SharedSystemMemory − 2.95）．RAM 64 GB の Sync-M は 29.75 → 27.0（一度に固定する量が上限から 2 GiB 以上離れる）
            pin_cap = hip_pin_cap(pre["ram"].get("total_gib"), g0.get("name"))
            _lc = hip_pin_learned(g0.get("name"), pre["ram"].get("total_gib"))   # 11/26（レビュー #13）: sync mem（sync_mem._budget）と同じく，
            if _lc is not None:                                                  # 前の起動で下げた上限も見る
                pin_cap = min(pin_cap, _lc)
            want_b = max(want_b, min(p["experts_gib"], room_p, pin_cap, p["experts_gib"] - seats_p + S2_EXTRA_GIB))
        if BUDGET_ALL_EXPERTS:
            # 11/27（budget-lend-region-plan-1127.md の A．0.2.0 に入れるかは GPU の確かめで決める．それまでは SYNC_BUDGET_ALL=1 のときだけ）:
            # 枠を専門家の全部まで．エンジンは GPU に無い専門家 → 余れば貸す席（prefill の塊に貸す VRAM の席）の専門家の順に入れ，
            # 入れた分だけ確保する（expert_source.cpp の bytes = at）ので，貸す席の専門家も RAM に置け，塊ごとの SSD の読み（#669）が無くなる．
            # 空き RAM の分・設定 ram_max_gib・コミット・Windows の Radeon の固定の上限は超えない
            cap_a = max(0.0, cap_b)
            if radeon_win and ram_max is None:
                cap_a = min(cap_a, pin_cap)
            if is_m5n:
                # 0.3.0 Patch Set 30: Split-Arena Method A caps VirtualLock PinSeg at <=12 GiB; bytes above PinSeg are
                # zero-commit clean RO mmap (OS-reclaimable without pagefile write). When avail >= 17.5 GiB (and not
                # coexist/ram_max/stage2_strict/radeon_win), do not let legacy private-commit deductions spill experts
                # onto SSD; bound cleanly by min(non_vram + 1.5 GiB slack, avail - 3.2 GiB, total_ram - 7.5 GiB).
                m5n_zero_ssd = min(p["experts_gib"], max(0.0, p["experts_gib"] - seats_p) + M5N_KV_SLACK_GIB)
                cap_m5n = cap_a
                if (ram_max is None and not keep_free_gib and not pre.get("stage2_strict")
                        and not radeon_win and avail >= M5N_SPLIT_MIN_AVAIL_GIB):
                    split_ceil = avail - M5N_SPLIT_AVAIL_RESERVE_GIB
                    if total_ram > 0:
                        split_ceil = min(split_ceil, max(0.0, total_ram - M5N_SPLIT_TOTAL_RESERVE_GIB))
                    cap_m5n = max(cap_a, split_ceil)
                m5n_target = min(m5n_zero_ssd, cap_m5n)
                want_b = max(want_b, m5n_target)
            else:
                want_b = max(want_b, min(p["experts_gib"], cap_a))
        phys_b = max(wintune.MIN_BUDGET_GIB, int(want_b * 4) / 4.0)   # 11/27 Issue #11: 0 は渡さない（エンジンが起きない）
        budget = phys_b if commit_room is None else max(wintune.MIN_BUDGET_GIB, int(min(want_b, commit_room) * 4) / 4.0)
        on_file = max(0.0, p["experts_gib"] - seats_p - budget)
        cands.append({**p, "budget": budget, "budget_physical": phys_b, "commit_limited": budget < phys_b,
                      "on_file_gib": round(on_file, 2), "on_file_pct": round(100 * on_file / p["experts_gib"], 1),
                      "ram_room_gib": round(max(0.0, room_eff), 2), "ram_margin_gib": margin_p, "ram_margin_how": margin_how,
                      "ram_room_raw_gib": round(room_eff, 2),   # 0.2.1 #5: before the clamp (long_context_pick refuses at 0 or below)
                      "budget_all": BUDGET_ALL_EXPERTS,
                      "seats_gib": round(seats_p, 2),
                      "seats_seen_gib": round(seats_seen_map.get(_seat_pack_key(p["dir"]), seats_p), 2),
                      "seats_seen_from": "learned" if _seat_pack_key(p["dir"]) in seats_seen_map else "estimate"})

    def why_ram(room_x, margin_x, seats_x=None, learned=False):
        return (f"空き RAM {avail:.1f} GiB（エンジンに {wintune.ENGINE_RAM_GIB_WIN}，余白 {max(0.0, margin_x - wintune.ENGINE_RAM_GIB_WIN):.2f} を除くと"
                f"専門家に {room_x:.1f} GiB），VRAM の席 約 {(seats if seats_x is None else seats_x):.1f} GiB{'（前の起動の実際）' if learned else ''}，画面は{'この GPU' if display else '別／なし'}（予約 {reserve} MiB）")
    why = [why_ram(room, base_margin)]
    # 12/19（P1b-b．エンジン 2 の低 1）: エンジンが無くて外したモデルを黙って飛ばさない（理由の行と，起動の結果の engines_missing．画面が
    # 「エンジンを入れる」を出せる形）
    ENGINE_SKIPPED[:] = [{"id": p["id"], "name": p["name"], "part": engine_part(p)} for p in no_engine]
    for p in no_engine:
        why.append(f"{p['name']} はエンジン（{engine_part(p)}）が入っていないので選びません（モデルの一覧から入れられます）")
    # 12/27: 名指しのモデルに GPU のメモリが足りない時は，黙って別のモデルを起こさない（main が理由を言って止める）
    for b in VRAM_BLOCKED:
        why.append(vram_need_text(b, _vt_low))
    if VRAM_BLOCKED and (not cands or any(b["id"] == want for b in VRAM_BLOCKED)):
        return None, why
    if not cands:
        return None, why + ["手元に pack が無い（公開版ではここでダウンロード）"]
    # 12/04 エンジン 3（Melc．管理の決め 16:55・17:27 の A）: 形の違うモデル（Melc-L など）は，名指しの時か，手元に Sync の pack が
    # 1 つも無い時だけ．RAM の段の自動の選びと，名指しが手元に無い時の代わりは，手元の Sync から（Sync が無ければ手元の物＝Melc．元の
    # 「名指しが無い時は手元の物で起こす」と同じ形）．名指しの代わりで起こす時は，必ずそう言う（前は「指定どおり」と出ていた）
    flash = [c for c in cands if not c.get("shape")] or cands
    flash = [c for c in flash if c.get("recommend") is not False] or flash      # 12/27: 試験中の行は名指しの時だけ
    fallback_from = None
    # APP-P0-07: Normalize None/empty want -> "auto"; if a named model (e.g. stale v0.2.x "sync-s") is absent,
    # record fallback_from and fall through into RAM/VRAM-aware tier selection instead of blindly picking flash[0] (XL).
    want = (want or "auto").strip() if isinstance(want, str) else "auto"
    if not want:
        want = "auto"
    named = [c for c in cands if c["id"] == want] if want != "auto" else []
    if named:
        pick = named[0]
        why.append(f"pack は指定どおり {pick['name']}")
    else:
        if want != "auto":
            fallback_from = next((m.get("name") for m in H.catalog().get("models", []) if m.get("id") == want), None) or want
        cands = flash
        # 11/16 本人の決定: 積んでいる RAM（物理の合計）の段で選ぶ（画面の説明「Sync-XS RAM 24GB 以下向け／Sync-S RAM 32GB 向け／
        # Sync-M RAM 48GB 以上向け」と同じ．一覧の fits_ram_gib．「32 GB」の PC は 約 31.6 GiB と出るので 1 GiB の余裕＝中継の modelsView と同じ）．
        # 空き RAM が足りないときも小さいモデルには落とさない（SSD に残る割合と，閉じると戻る RAM を出す）
        ram_total = float(pre["ram"].get("total_gib") or 0)          # 見える量（内蔵 GPU の UMA などの分だけ減る）
        ram_inst = pre["ram"].get("installed_gib")                     # 積んでいる量（11/16: 段はこれで）
        # 11/27 エンジン 3（m1127-use-ramtier）: 段の境界は ramtier（下の段＋1．S は 25 GiB・M は 33 GiB から）．
        # 前は積んでいる量＋1，読めなければ見える量の表（S 27・M 43）で，中継の勧め（見える量＋1）とも違っていた
        ram_x = float(ram_inst) if ram_inst else ram_total
        tier = [c for c in cands if ramtier.fits(ram_x, c.get("fits_ram_gib", 0))]
        if ram_inst:
            seen = f"積んでいる RAM {float(ram_inst):.0f} GB（見える量 {ram_total:.1f} GiB）"
        else:   # 積んでいる量が取れないとき: 見える量で
            seen = f"見える RAM {ram_total:.1f} GiB（積んでいる量は読めなかった）"
        # 11/16 夜 本人の確かめ: VRAM の条件も画面の「おすすめ」（中継 server.mjs の modelsView の vramShort）と同じに．
        # 一覧の fits_vram_gib（例 Sync-S は 12）より VRAM の総量が 0.5 GiB 以上少なければ，その段から外す
        # （RAM が vram_waived_ram_gib（例 48）以上ならこの条件は要らない．VRAM が分からないとき（0）は RAM だけで決める）
        vram_total = float(g0.get("vram_total_mib") or 0) / 1024
        def vram_short(c):
            need = c.get("fits_vram_gib") or 0
            waive = c.get("vram_waived_ram_gib") or 0
            return vram_total > 0 and need > 0 and vram_total + 0.5 < need and not (waive and ramtier.fits(ram_x, waive))
        short = [c for c in tier if vram_short(c)]
        if short:
            tier = [c for c in tier if not vram_short(c)]
            seen += f"，VRAM {vram_total:.1f} GiB（{'・'.join(c['name'] for c in short)} は VRAM {short[0]['fits_vram_gib']:.0f} GB 以上向け）"
        if tier:
            pick = tier[0]          # 大きい順に並んでいるので，段に合ういちばん大きい物
            why.append(f"{seen} なので {pick['name']}（RAM {pick.get('fits_ram_gib', 0):.0f} GB 向け）")
        else:
            pick = min(cands, key=lambda c: (c["experts_gib"], c["kernel"] != "bih3"))
            why.append(f"{seen} に合う段のモデルが手元に無いので，手元のいちばん小さい {pick['name']}")
        if preset == "speed":       # 速度重視: 1 つ小さい物（同じ段の中．Sync-XS へは下げない＝11/15 16:55 本人）
            smaller = [c for c in tier if c["experts_gib"] < pick["experts_gib"] and c["kernel"] == "bih3" and c["id"] not in NO_SPEED_DOWN_TO]
            if smaller:
                pick = smaller[0]
                why.append(f"速度重視なので 1 つ小さい {pick['name']}")
        if fallback_from:
            why.append(f"{fallback_from} は使えないので {pick['name']} で起動します")
        _sof, _sop = shown_on_file(pick)     # 12/12（(b) 案 1）: 文は学んだ席で
        if _sop > ON_FILE_OK_PCT and not pick.get("commit_limited"):
            why.append(f"いまは空き RAM が足りず，{pick['name']} の専門家の {_sop}%（{_sof} GiB）が SSD に残る"
                       f"（会話のたびに SSD を待つので遅くなる．閉じられるアプリを閉じると 約 {pre.get('closable_gib')} GiB 戻る）．小さいモデルには替えない")
        else:
            why.append(f"{pick['name']} は全部 RAM と VRAM に載る（SSD に残る {_sop}%）")
    # 12/04（エンジン 2 のレビュー 18:05 の 1．管理の決め 17:27 の A）: 自動で形の違うモデルに落ちたのが，手元の Sync の部品がそろって
    # いないためなら，系統をまたぐのでそう言う（一番大きい Sync の名前で）
    if want == "auto" and pick.get("shape") and not fallback_from:
        _u = [c for c in unready if not c.get("shape")]
        if _u:
            fallback_from = _u[0]["name"]
            why.append(f"{fallback_from} は使えないので {pick['name']} で起動します")
    pick = dict(pick)
    _vg_pre = round(float(g0.get("vram_total_mib") or 0) / 1024.0, 2) if g0.get("vram_total_mib") else None
    pick.update(reserve=reserve, reserve_explicit=(reserve_mib is not None), R=R_OF.get(preset, 7),
                seats_gib=pick.get("seats_gib", round(seats, 2)), fallback_from=fallback_from,
                **({"gpu_name": g0.get("name")} if g0.get("name") else {}),
                **({"reserve_learned": _lv_used} if _lv_used is not None else {}),
                **({"vram_gib": _vg_pre} if _vg_pre else {}),
                # 12/27: 小さい VRAM の型（low_vram_config）．tail_off＝専門家を VRAM に置けない訳（空なら置ける）
                **({"low_vram": True, "tail_off": low_tail_off(pick, _vt_low)} if low else {}),
                **({"ram_total_gib": round(total_ram, 2)} if total_ram > 0 else {}))
    room = float(pick.get("ram_room_gib") or 0.0)   # 11/27 B: 選んだ pack の余白で（以下の計算と説明の行）
    why[0] = why_ram(room, float(pick.get("ram_margin_gib") or base_margin), pick.get("seats_seen_gib"), pick.get("seats_seen_from") == "learned")
    # 11/18 E1（本人の決定）: 枠に入らずファイルの側に残る専門家を Windows のファイルのキャッシュに置ける RAM（空き RAM から
    # エンジンの分・余白・枠を引いた残り）．ファイルのキャッシュはコミットに数えられないので，コミットで枠が削られた PC でも使える
    pick["page_cache_room_gib"] = round(max(0.0, room - float(pick.get("budget") or 0)), 2)
    pick["ram_room_gib"] = round(max(0.0, room), 2)   # 11/18 E1: commit_restart が使う（11/27 B: 選んだ pack の余白で）
    # 11/27（strata-desktop 21:3x の 1．エンジン 2 の読み）: 会話の預け置き・控えの戻しの RAM の床（--conversation-cache-min-free-mib）．
    # エンジンの既定は 2,560 MiB，ひな形は 256 を渡していた（預け置きが RAM の残り 256 MiB まで攻める）．B の「山で残したい空き」の
    # PC の分と同じ max(1 GiB, RAM の 3%)（RAM 32 GB で 1,024 MiB，128 GB で 3,932 MiB）．coexist は，ほかのアプリに残す分も床に
    _floor = 0.75 if (pick.get("shape") in M5N_SHAPES and 0 < total_ram <= 36.0) else 1.0   # 0.3.0-beta.5.1 (Patch Set 21): Balt <=36 GiB 768 MiB floor (E3-P0-4); Sync/Melc & >36 GiB stay 1024 MiB
                                     # 11/30 03:1x（本人の決め）: Sync/Melc は 1 GiB（1024 MiB）．頼みを重ねると会話の控えが 1 回ごとに約 245 MB 育ち，空きが 1 GiB を
                                     # 割ると decode が遅れる（11/28 の記録）．02:02 の 256（0.1.4 のひな形）からの変更．coexist の分は下で足す
    if os.environ.get("SYNC_CONV_FLOOR_MIB", "").strip():   # 11/29 22:5x: the knob (0.1.4's template: 256)
        _floor = float(os.environ["SYNC_CONV_FLOOR_MIB"]) / 1024.0
    if keep_free_gib:
        _floor = max(_floor, float(keep_free_gib))
    pick["conv_floor_mib"] = int(round(_floor * 1024))
    # 11/27（2）: PLE の表を RAM に（SYNC_PLE_RAM=auto のときだけ．専門家の枠の残りに丸ごと入るときだけ）
    pick["ple_ram"] = False
    if PLE_RAM == "auto":
        _pg = ple_gib(pick_parts(pick), pack_dir=pick.get("dir"), family=pick.get("family"))   # 12/04 + 0.3.0 5-tier NVMe-first
        if _pg and room - float(pick.get("budget") or 0) >= _pg:
            pick.update(ple_ram=True, ple_gib=round(_pg, 2))
            pick["page_cache_room_gib"] = round(max(0.0, float(pick.get("page_cache_room_gib") or 0) - _pg), 2)
    # 11/27（2）: 前の起動で RAM に入らなかった貸す席の専門家．枠が専門家の全部に届くなら，今度は全部 RAM に入るので数えない
    _lu = last_lend(pick["id"])
    pick["lend_unkept_gib"] = 0.0 if (_lu is None or float(pick.get("budget") or 0) >= pick["experts_gib"] - 0.25) else round(_lu, 2)
    # 11/18 E1（本人の決定）: 会話の預け置きの分のコミット（CONV_CACHE_EXTRA_GIB の説明）
    pick["conv_cache_extra_gib"] = 0.0
    pick["conv_cache_short"] = False
    if H.OS.IS_WIN and pick.get("commit_limited"):
        _b0 = float(pick.get("budget") or 0)
        if _b0 > wintune.MIN_BUDGET_GIB + 0.25:
            _b2 = max(wintune.MIN_BUDGET_GIB, int((_b0 - CONV_CACHE_EXTRA_GIB) * 4) / 4.0)
            _onf2 = round(float(pick.get("on_file_gib") or 0) + (_b0 - _b2), 2)
            _pcr2 = round(max(0.0, room - _b2), 2)
            if file_tier_buffered(True, _onf2, _pcr2):
                pick.update(budget=_b2, on_file_gib=_onf2, on_file_pct=round(100 * _onf2 / pick["experts_gib"], 1),
                            page_cache_room_gib=_pcr2, conv_cache_extra_gib=CONV_CACHE_EXTRA_GIB)
            else:
                pick["conv_cache_short"] = True
        else:
            pick["conv_cache_short"] = True
    # 12/08 エンジン 3（監査 5 の案 1．監査 7 の注意で位置を直した）: 床を上げた時に，エンジンの自動の会話の預け置きが切になる見込みなら，
    # 枠 1,024 MiB を明示する（make_config）．コミットの調整の後で見込む（枠を下げた page_cache_room で）．11/18 に預け置きを切のままにした
    # PC（conv_cache_short：バッファーなしでコミットが足りない）には渡さない
    pick["conv_cache_mib"] = None if pick.get("conv_cache_short") else conv_cache_fix(
        _total_keep_gib, pick.get("page_cache_room_gib"), float(pick.get("ram_margin_gib") or base_margin))
    # 12/22 GH#26: multi-agent RAM parking slots (0 B RAM when idle; memory remains strictly bounded by --conversation-cache-mib & floor).
    # Parent 1 + 4 subagents = 5 active chats (4 parked + 1 live leaves zero headroom for a 5th subagent or side helper).
    # >= 64 GiB RAM -> 8 parked slots; >= 44 GiB RAM (48 GB PCs) -> 6 parked slots; < 44 GiB (32 GB PCs) -> engine default (4).
    pick["conv_cache_slots"] = 8 if total_ram >= 64.0 else (6 if total_ram >= 44.0 else None)
    # 12/27: 起動後の空きの見込みと，RAM の控えを置く余裕が無いか（conv_ssd_first が使う．last.json に残る）
    pick["conv_free_gib"] = conv_free_after(pick, avail, total_ram)
    pick["conv_ram_tight"] = pick["conv_free_gib"] < CONV_RAM_NEED_GIB
    if ram_max is not None:
        why.append(f"RAM の枠は設定どおり {ram_max} GiB まで")
    if reserve_mib is not None:
        why.append(f"VRAM の予約は設定どおり {reserve_mib} MiB")
    why.append(f"RAM の枠 {pick['budget']} GiB，輪なし")
    pick["limits"] = {"physical_budget_gib": pick.get("budget_physical"), "commit_budget_gib": None if commit_room is None else int(commit_room * 4) / 4.0,
                      "commit_free_gib": cfree, "binding": "commit" if pick.get("commit_limited") else "ram_or_setting",
                      "formula": "min(pack−席, 空きRAM−2.7−2.25, コミットの空き−2.0−2.25)"}
    if reserve_mib is None and reserve != (wintune.DISPLAY_RESERVE_MIB if display else wintune.HEADLESS_RESERVE_MIB):
        why.append(f"VRAM が少ないので、予約を {reserve} MiB にしました。")      # 11/17 G: 画面に出す文は「、。」
    pick["on_file_seen_gib"], pick["on_file_seen_pct"] = shown_on_file(pick)   # 12/12（(b) 案 1）: last.json・メモリの欄の表示
    why.extend(commit_notes(pick, pre, cfree))
    pick["slow_drive"] = slow_model_drive(pre, pick.get("dir"))   # 11/27: HDD・USB なら最初の長い頼みの見張りを長く（make_config）
    return pick, why


def commit_notes(pick, pre, cfree):
    """11/17 G: 枠をコミットで下げたときの，理由・SSD に残る量・手当て・コミットの多いアプリ（画面に出す文．短く，句読点は「、。」）"""
    if not pick.get("commit_limited"):
        return []
    out = [f"メモリの枠を {pick['budget_physical']} GiB から {pick['budget']} GiB に下げました。Windows のメモリの上限（コミット）の空きが {cfree} GiB しかないためです。"]
    if shown_on_file(pick)[1] > ON_FILE_OK_PCT:     # 12/12（(b) 案 1）
        out.append(f"専門家の {shown_on_file(pick)[1]}% が SSD に残ります。会話が遅くなることがあります。")
    pf = pre.get("pagefile_total_gib")
    out.append("ページファイルを「システム管理」にすると、枠を戻せます。" + (f"（いまは {pf} GiB）" if pf is not None else ""))
    top = [a for a in (pre.get("commit_top") or []) if a.get("private_gib", 0) >= 0.5][:3]
    if top:
        out.append("コミットの多いアプリを閉じても戻せます。" + "、".join(f"{a.get('label') or a['name']} {a['private_gib']} GiB" for a in top) + "。")
    return out


def apply_squeeze(s, dry=False, say_=None):
    """11/16 係 S4（本人の決定）: 設定 ram_squeeze が auto（既定）なら，エンジンが止まっている今（起動の前，または画面からモデルを切り替えるとき＝
    中継が down --engine の後に up --gui --model を呼ぶ道で，前のエンジンを止めた後・新しいのを起こす前）に 1 回だけ追い出す．
    アプリは閉じない．off なら何もしない．--dry は試し用の値（SYNC_FAKE_SQUEEZE）があるときだけ流す．戻り値は ramsqueeze.run の辞書"""
    mode = s.get("ram_squeeze") or "auto"
    if s.get("coexist") == "on":     # 11/27 エンジン 3: ほかのアプリと一緒に使う間は，そのアプリの RAM を追い出さない
        mode = "off"
    if mode == "off":
        return ramsqueeze.run("off")
    if dry and not os.environ.get("SYNC_FAKE_SQUEEZE"):
        return {"ran": False, "mode": mode, "freed_gib": 0.0, "why": None, "detail": "--dry なので追い出しません"}
    (say_ or say)("  メモリを空けています。アプリは閉じません。")     # 12/13 0.2.1（本人 OK）: 「（10〜30 秒）」を外す．段 2 を外すと 0.5 秒で終わる（#4 の測り）
    tg = os.environ.get("SYNC_RAM_SQUEEZE_TARGET_GIB")
    return ramsqueeze.run(mode, float(tg) if tg else 3.0)


STAGE2_HEADROOM_MIN_GIB = 0.5   # 0.3.0-beta.5.2 (E2-B52-2): skip headroom-only Stage 2 when deficit is tiny (< 0.5 GiB)
M5N_STAGE2_LOAN_MIRROR_CAP_GIB = 4.0   # 0.3.0-beta.5.3 (E2-B53-1): Split-Arena prefill_loan + RO-mmap mirror cap (never exceeds seats_p)


def stage2_need_gib(pick, pre=None):
    """Total RAM deficit (GiB) justifying safe Stage 2:
    max(on_file_gib, projected_active_engine_plus_headroom - avail_ram).
    Works across 16/24/32/48/64+ GiB RAM and 8/12/16/24 GiB VRAM for Balt (Split-Arena) & Sync/Melc."""
    on_file = max(0.0, float((pick or {}).get("on_file_gib") or 0.0))
    if not pre or not pick:
        return round(on_file, 2)
    r = pre.get("ram") or {}
    total_ram = float(r.get("installed_gib") or r.get("total_gib") or 0.0)
    avail = float(r.get("avail_if_stopped_gib") or r.get("avail_gib") or 0.0)
    if avail <= 0:
        return round(on_file, 2)
    # Post-warmup OS safety margin: >= 2.0 GiB on 16-24G, ~2.7 GiB on 32G, capped 3.5 GiB on 48-64G+
    want_headroom = min(3.5, max(2.0, total_ram * 0.085)) if total_ram > 0 else 2.5
    conv_kv_est = min(1.5, max(0.5, total_ram * 0.03)) if total_ram > 0 else 0.9
    if pick.get("shape") in M5N_SHAPES:
        experts_gib = max(0.0, float(pick.get("experts_gib") or 0.0))
        # Prefer learned seats_seen_gib over optimistic VRAM estimate when available
        _raw_seats = pick.get("seats_seen_gib") if pick.get("seats_seen_gib") is not None else pick.get("seats_gib")
        seats_p = max(0.0, float(_raw_seats or 0.0))
        non_vram = max(0.0, experts_gib - seats_p)
        # Split-Arena warmup/prefill faults both non-VRAM experts and lent/mirrored VRAM seats (<= 4.0 GiB)
        experts_ws = min(experts_gib, non_vram + min(seats_p, M5N_STAGE2_LOAN_MIRROR_CAP_GIB))
        # GGUF/runtime (2.70) + DMTP-5/headers (0.75) + hardware-scaled conv_cache & initial KV (0.50..1.50 GiB)
        engine_base = wintune.ENGINE_RAM_GIB_WIN + M5N_RAM_EXTRA_WIN32_GIB + conv_kv_est
        active_need = experts_ws + engine_base + want_headroom
    else:
        # Decision #35: Sync / Melc general-user WS projection (Split-Arena PinSeg cap <=12 GiB + 1M pinned KV + --ple-io ram + conv_kv_est)
        budget_gib = max(0.0, float(pick.get("budget") or 0.0))
        _sa_env = (os.environ.get("STRATA_SPLIT_ARENA") or "").strip()
        split_arena = (
            _sa_env not in ("", "0")
            or (_sa_env == "" and H.OS.IS_WIN and 0 < total_ram <= 40.0)
        )
        # 0.3.0 Wave 7D + C22e: include lend-region RAM mirror (<= 2.75 GiB, matching Balt) so Stage 2
        # frees enough RAM for 100% non-VRAM + lend backup -> E1_W8_KV_EVICT_DEDUP_RAM & 32K prefill avoid SSD reads
        experts_gib = max(0.0, float(pick.get("experts_gib") or 0.0))
        _raw_seats = pick.get("seats_seen_gib") if pick.get("seats_seen_gib") is not None else pick.get("seats_gib")
        seats_p = max(0.0, float(_raw_seats or 0.0))
        non_vram = max(0.0, experts_gib - seats_p)
        experts_ws = max(budget_gib, min(experts_gib, non_vram + min(seats_p, 2.75))) if experts_gib > 0 else budget_gib
        lc_kv_gib = 0.0
        if pick.get("long_context"):
            _kv_fmt = str(pick.get("kv_format") or LC_KV).strip().lower()
            _hyb_off = (os.environ.get("STRATA_QL_KV_HYBRID_1M") or "").strip() == "0"
            _kv_map = LC_PINNED_KV_GIB_BY if _hyb_off else LC_STARTUP_KV_GIB_BY
            lc_kv_gib = float(_kv_map.get(_kv_fmt, 1.5 if not _hyb_off else LC_PINNED_KV_GIB))
        ple_ws = float(pick.get("ple_gib") or 0.0) if pick.get("ple_ram") else 0.0
        active_need = experts_ws + lc_kv_gib + ple_ws + wintune.ENGINE_RAM_GIB_WIN + conv_kv_est + want_headroom
    headroom_need = max(0.0, active_need - avail)
    if on_file <= 0 and headroom_need < STAGE2_HEADROOM_MIN_GIB:
        headroom_need = 0.0
    return round(max(on_file, headroom_need), 2)


def stage2_after_choose(s, sq, pick, dry=False, say_=None, pre=None):
    """0.2.2 段 2 の安全版 + 0.3.0-beta.5.2 (E2-B52-2): 専門家がファイルに残る時または起動後の作業余白が足りない時だけ，
    hardware-derived 必要量＋0.5 GiB を押し出す．Windows・ram_squeeze auto（coexist 切）・ram_max_gib 無し・--dry でない時だけ．
    戻り値は ramsqueeze.run_stage2_safe の辞書（流さない時は None）"""
    if not pick or dry or not H.OS.IS_WIN or os.environ.get("SYNC_FAKE_SQUEEZE"):
        return None
    if (sq or {}).get("mode") != "auto" or s.get("ram_max_gib") is not None or ramsqueeze.stage2_mode() != "safe":
        return None
    need = stage2_need_gib(pick, pre)
    if need <= 0 or need < ramsqueeze._env_float("SYNC_RAM_SQUEEZE_STAGE2_MIN_GIB", ramsqueeze.STAGE2_MIN_NEED_GIB):
        return None      # 12/18（総点検の F2）: 足りない分が小さい時は，危うさを持つ段 2 を流さない
    _r = (pre or {}).get("ram") or {}
    _tot = float(_r.get("installed_gib") or _r.get("total_gib") or 0.0)
    (say_ or say)("  メモリを空けています。アプリは閉じません。")
    return ramsqueeze.run_stage2_safe(need, ramsqueeze.stage2_off_path(ROOT), total_ram_gib=_tot or None)


def stage2_rechoose_mode(sq2):
    """0.2.2 段 2 の安全版の後に枠を決め直すか（エンジン 2 12:58 の中 1・低 1）．"raise"＝空いた分で上げる（同じモデルで枠が増える時だけ使う）／
    "lower"＝殺した後も子が残っているので下げる（同じモデルで枠が減る時だけ使う）／None＝決め直さない（流していない・見張りが効いた・
    殺した・子の誤り・ほとんど空かなかった）．見張りが効いた回に上げると，会話の間ずっと，核の数えが減り始めた所より深い空きで動くため"""
    if not sq2 or not sq2.get("ran"):
        return None
    if sq2.get("child_alive"):
        return "lower"
    if sq2.get("unsafe") or sq2.get("tripped") or sq2.get("killed") or sq2.get("auto_off"):
        return None
    return "raise" if float(sq2.get("freed_gib") or 0) >= 0.1 else None


def stage2_lower_pick(pick, pre2):
    """0.2.2 段 2 の安全版（エンジン 2 13:04 の小 2）: 殺した後も段 2 の子が残る回（"lower"）に，choose の決め直しで同じモデルの枠を
    下げられなかった時（p2 が無い・別のモデルが選ばれた）は，選んだモデルの枠を strict の数（空き − エンジン − 床．0.25 刻み・下限
    MIN_BUDGET_GIB）まで直に下げる．SSD に残る量も数え直す．もう下回っていればそのまま"""
    r = pre2.get("ram") or {}
    avail = float(r.get("avail_if_stopped_gib") or r.get("avail_gib") or 0)
    cap = max(wintune.MIN_BUDGET_GIB, int(max(0.0, avail - wintune.ENGINE_RAM_GIB_WIN - float(pre2.get("stage2_pin_floor_gib") or 0)) * 4) / 4.0)
    if float(pick.get("budget") or 0) <= cap:
        return pick
    eg, seats = float(pick.get("experts_gib") or 0), float(pick.get("seats_gib") or 0)
    onf = max(0.0, eg - seats - cap)
    return dict(pick, budget=cap, budget_physical=min(float(pick.get("budget_physical") or cap), cap), on_file_gib=round(onf, 2),
                on_file_pct=round(100 * onf / eg, 1) if eg else 0.0, stage2_lowered=True)


def ram_after_stage2(pre, sq2, strict=False):
    """0.2.2 段 2 の安全版: 段 2 の後の空き RAM とコミットの空きだけを読み直した pre（PC の調べの 10 秒は繰り返さない）．
    choose（stage2_cap）が床の条件に使う 2 つ（stage2_pin_floor_gib・stage2_avail_before_gib）を足す．strict は stage2_cap の strict へ"""
    r = dict(pre.get("ram") or {})
    before = r.get("avail_if_stopped_gib") or r.get("avail_gib")
    try:
        _, av = ramsqueeze.mem_gib()
    except Exception:
        return pre
    r["avail_gib"] = round(av, 2)
    if "avail_if_stopped_gib" in r:
        r["avail_if_stopped_gib"] = round(av + float(r.get("strata_working_set_gib") or 0), 2)
    cf = ramsqueeze.commit_free_gib()
    if cf is not None and r.get("commit_free_gib") is not None:
        r["commit_free_gib"] = round(cf, 1)
    return {**pre, "ram": r, "stage2_pin_floor_gib": float(sq2.get("floor_gib") or ramsqueeze.STAGE2_FLOOR_GIB), "stage2_avail_before_gib": before,
            "stage2_strict": bool(strict)}


def api_info(host, port, key_set):
    """ほかのハーネス・自作の道具からつなぐための案内（OpenAI 互換・Anthropic 互換）"""
    base = f"http://{host if host not in ('0.0.0.0', '::') else '<この PC の番地>'}:{port}"
    model = "strata"
    try:
        hdr = {"Authorization": "Bearer " + os.environ.get("STRATA_API_KEY", "")} if key_set else {}
        m = json.loads(urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/v1/models", headers=hdr), timeout=5).read())
        model = (m.get("data") or [{}])[0].get("id", model)
    except Exception:
        pass
    key = "起動のときに渡した鍵（環境変数 STRATA_API_KEY）" if key_set else "なし（何を入れても通る）"
    # 例は英字だけにする: Windows の端末から日本語を -d に直接書くと，端末の文字コード（cp932）のまま送られて server に断られる（11/15 に実際に起きた）
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": "Hello"}]}).replace('"', '\\"')
    return [
        f"API: {base}/v1   モデル名: {model}",
        f"  OpenAI 互換: POST {base}/v1/chat/completions（stream 可），POST /v1/responses，GET /v1/models",
        f"  Anthropic 互換: POST {base}/v1/messages（stream 可）",
        f"  鍵: {key}．送り方は Authorization: Bearer <鍵> か x-api-key: <鍵>",
        f"  多くのハーネスは環境変数で: OPENAI_BASE_URL={base}/v1  OPENAI_API_KEY=<鍵>（Anthropic 形式なら ANTHROPIC_BASE_URL={base}）",
        f'  curl の例: curl {base}/v1/chat/completions -H "Content-Type: application/json" -d "{body}"',
        "  日本語を curl で送るとき（Windows）: 本文を UTF-8 のファイルに書いて --data-binary @body.json（端末に直接書くと文字コードが合わず断られる）",
        '  速さと品質を依頼ごとに変える: 本文に "strata_tune": {"tail_skip": 4}（速度重視）／7（品質重視）／0（切）．無ければ起動のときの preset',
    ]


# 11/16: RAM の写しのうち固定する量（STRATA_PARTIAL_PIN_GIB）．Windows は「枠＋1」（今のまま）．Linux は「枠 − 帯」，
# 帯＝min(BAND_MAX_GIB, 枠 × BAND_FRAC)（メモリの枠の動的化を Linux でも働かせるため．本人の答え次第で変わるので，値はこの表の 1 か所）
PIN_RULE = {"windows": {"plus_gib": 1}, "linux": {"band_max_gib": 4.0, "band_frac": 0.2}}


# 11/22 0.1.5 候補（P1．rdna3-7800xt-issue7.md 6.3．Issue #7 の RX 7800 XT・RAM 31.9 GiB で起動のたびに 1〜3 回目が
# [pinned-memory-exhausted] で落ちていた）: Windows の HIP は固定（page-lock）の量を「RAM の半分 − 2.1 − 余白」で抑える．
# エンジンは枠を一度に固定しようとし，断られたときだけ STRATA_PARTIAL_PIN_GIB の量から登録する（通れば bisect で上げない．
# expert_source.cpp 762:4742-4775，4841-4960）．余白 0.85 は記録から: この PC の上限 14.75 GiB に対し，13.0 GiB（＝31.9/2 − 2.1 − 0.85）は
# 毎回通り，14.39 GiB は断られた（その後の小さな固定が取れない）．枠が上限の少し上（gray_gib の幅）だと一度に固定が通って余白が残らないので，
# 枠を上限まで下げる（hip_pin_fix）．やり直しで [pinned-memory-exhausted] を拾ったら，登録できた量 − after_exhausted_gib を次の上限に
HIP_PIN_WIN = {"margin_gib": 0.85, "gray_gib": 2.5, "after_exhausted_gib": 1.5}
S2_EXTRA_GIB = 3.5     # 11/22 レビュー E1: S2 が「pack − 席の見込み」より上げる量の上限
# 11/27（budget-lend-region-plan-1127.md の A）: 枠を専門家の全部まで（貸す席の専門家も RAM に）．jun76 さんの 5090 の記録（4K の頼みで SSD を
# 4.4 GB，32K で 20.7 GB 読み直し，本家は専門家の全部を RAM の arena に）から，既定は入（strata-desktop 20:1x．確定はエンジン 1 の確かめの後）．
# 環境変数 SYNC_BUDGET_ALL=0 で前の形（専門家 − 席の見込み）
BUDGET_ALL_EXPERTS = os.environ.get("SYNC_BUDGET_ALL", "1") != "0"


# 11/27 エンジン 3（strata-desktop 21:3x の 2．エンジン 2 の読み）: PLE の表を RAM に置く（--ple-io ram．本家の既定．表は約 27 GiB）．
# エンジン 2 が GPU の枠で入・切を測るまでは切（環境変数 SYNC_PLE_RAM=auto で試せる．私たちの 0.1.52 系のエンジンがこの旗を持つかも
# エンジン 2 が確かめる．知らない旗を渡すとエンジンが起きないので，既定は切のまま）．auto のときも，専門家の枠を取った残りの RAM に
# 表が丸ごと入るときだけ（RAM 32 GB の PC は入らない．専門家の枠と取り合わない）．表の大きさは --ple-gguf のファイルの大きさで見積もる（上に外す側）
PLE_RAM = os.environ.get("SYNC_PLE_RAM", "0").strip().lower()


def pick_parts(pick):
    """12/04 エンジン 3（Melc）: その pick に渡す共通の部品の id．形のモデル（Melc-L）は自分の needs だけ（無ければ []＝部品なし．main が
    needs で止める．エンジン 2 のレビュー 17:23 の 2）．形の無いモデル（Sync）は needs．needs の無い行（needs より前の一覧・作者の
    packs_extra）は，形の無い行（Sync）の部品（H.parts_of．needs の無い一覧では全部＝前の None と同じ．エンジン 2 のレビュー 18:05 の 2）．
    なので，Melc の部品（Sync と同じ role の名前を持つ）が Sync に渡ることはない（17:4x）"""
    if pick.get("shape"):
        return list(pick.get("needs") or [])
    if pick.get("needs"):
        return list(pick["needs"])
    return [s["id"] for s in H.parts_of(H.catalog(), {"id": pick.get("id")})]


def ple_gib(needs=None, pack_dir=None, family=None):
    """PLE の表の大きさの見積もり（--ple-gguf のファイル．読めなければ None）．0.3.0: 5-tier NVMe-first 対応"""
    try:
        f = H.shared_paths(needs, pack_dir=pack_dir, family=family).get("--ple-gguf")
        return os.path.getsize(f) / 2 ** 30 if f and os.path.isfile(f) else None
    except Exception:
        return None


def engine_headroom_gib():
    """エンジンが写す時に残す空き（ひな形の STRATA_RESIDENT_HEADROOM_GIB．読めなければ 2）"""
    try:
        return float((json.load(open(TEMPLATE, encoding="utf-8")).get("env") or {}).get("STRATA_RESIDENT_HEADROOM_GIB") or 2)
    except Exception:
        return 2.0


# 11/27 B: エンジンの読み込みの間の空き RAM（start_once が 1 秒ごとに読む）．{"avail0": 起こす前, "min": 読み込みの間の最小}
LOAD_RAM = {}


def _avail_gib():
    try:
        return float(H.OS.mem_gib()[1])
    except Exception:
        return None


def _load_ram_begin():
    a = _avail_gib()
    LOAD_RAM.clear()
    LOAD_RAM.update(avail0=a, min=a)


def _load_ram_tick():
    a = _avail_gib()
    if a is not None and (LOAD_RAM.get("min") is None or a < LOAD_RAM["min"]):
        LOAD_RAM["min"] = a


def hip_pin_cap(ram_total_gib, gpu_name=None):
    """11/24 0.1.5 (a)（本人の決定）: 「RAM の半分」の代わりに，その Radeon の DXGI の SharedSystemMemory（OS が決めた上限）から引く．
    読めなければ今までどおり RAM の半分．引く量（2.1＋余白 0.85）は 7800 XT の記録で決めた今の値のまま（HIP の控えと専門家以外の固定は
    この PC では測れない）．RAM 32 GB の PC は SharedSystemMemory＝RAM の半分なので値は前と同じ．RAM 48 GB 以上で新しい式の Windows は大きくなる"""
    sh = wintune.dxgi_shared_gib(0x1002, gpu_name, ram_total_gib)
    base = sh if sh is not None else float(ram_total_gib or 0) / 2
    return round(max(1.0, base - wintune.PIN_HALF_RAM_MINUS_GIB - HIP_PIN_WIN["margin_gib"]), 2)


# 11/26 0.1.5: Windows の Radeon のエンジンの exe の隣に要る同梱のランタイム（キットの bin にある物．main の守りが見る）
HIP_RUNTIME_BESIDE = ("amdhip64_7.dll", "amd_comgr.dll")
HIP_PIN_LEARNED_DAYS = 7     # 11/26（Gemini のレビュー #13）: 下げた上限を覚えておく日数（一時の不足をずっと引きずらない）


def _hip_pin_key(gpu_name, ram_total_gib):
    """11/26（レビュー #13）: OS が決めた固定の上限（DXGI の SharedSystemMemory）も鍵に入れる．上限が変われば（Windows の更新・RAM の
    差し替え）前に覚えた値は使わない"""
    sh = wintune.dxgi_shared_gib(0x1002, gpu_name, ram_total_gib)
    return f"{gpu_name or ''}|{round(float(ram_total_gib or 0), 1)}|{round(sh, 1) if sh is not None else 'na'}"


def hip_pin_learned(gpu_name, ram_total_gib):
    """11/22 レビュー E1: 前の起動で [pinned-memory-exhausted] から下げた固定の上限（同じ GPU・同じ RAM・同じ OS の上限のときだけ）．無ければ None．
    11/26（レビュー #13）: 1 GiB 未満・RAM の総量より大きい値・HIP_PIN_LEARNED_DAYS より古い記録は使わない"""
    try:
        d = json.load(open(H.path("run", "hip-pin.json"), encoding="utf-8"))
        if d.get("key") != _hip_pin_key(gpu_name, ram_total_gib):
            return None
        if time.time() - float(d.get("t") or 0) > HIP_PIN_LEARNED_DAYS * 86400:
            return None
        cap = float(d["cap"])
        if not (1.0 <= cap <= float(ram_total_gib or 1024)):
            return None
        return cap
    except Exception:
        return None


def hip_pin_remember(gpu_name, ram_total_gib, cap):
    """下げた上限を次の起動に残す（毎回 1 回目が同じ失敗をしないように）．11/26（レビュー #13）: 書きかけを残さない（tmp → 置き換え）"""
    try:
        f = H.path("run", "hip-pin.json")
        with open(f + ".tmp", "w", encoding="utf-8") as w:
            json.dump({"key": _hip_pin_key(gpu_name, ram_total_gib), "cap": round(max(1.0, float(cap)), 2), "t": time.time(),
                       "at": time.strftime("%Y-%m-%d %H:%M:%S")}, w)
        os.replace(f + ".tmp", f)
    except Exception:
        pass


def hip_pin_fix(cur):
    """P1: Windows の Radeon（cur["hip_pin_cap"] があるとき）で，枠が固定の上限の少し上なら上限まで下げる．戻り値は画面に出す変更か None"""
    cap = cur.get("hip_pin_cap")
    if not cap:
        return None
    b = float(cur["budget"])
    if cap < b <= cap + HIP_PIN_WIN["gray_gib"]:
        nb = int(cap * 4) / 4.0
        cur["budget"] = nb
        _refresh_on_file(cur, b)
        return f"メモリの枠を {b:g} GiB から {nb:g} GiB に（この PC で GPU から読める固定の上限、約 {cap:.2f} GiB に合わせます）"
    return None


def _refresh_on_file(cur, old_budget):
    """11/22 レビュー L2: 枠を下げた後の「SSD に残る量」・ファイルのキャッシュに置ける RAM を choose と同じ式で直す（last.json・メモリの欄とずらさない）"""
    if cur.get("page_cache_room_gib") is not None:
        cur["page_cache_room_gib"] = round(float(cur["page_cache_room_gib"]) + float(old_budget) - float(cur["budget"]), 2)
    if "budget_physical" in cur:
        cur["budget_physical"] = min(cur["budget_physical"], cur["budget"])
    if cur.get("experts_gib") is None or cur.get("seats_gib") is None:
        return
    on_file = max(0.0, cur["experts_gib"] - cur["seats_gib"] - cur["budget"])
    cur["on_file_gib"] = round(on_file, 2)
    cur["on_file_pct"] = round(100 * on_file / cur["experts_gib"], 1) if cur["experts_gib"] else 0.0
    cur["on_file_seen_gib"], cur["on_file_seen_pct"] = shown_on_file(cur)   # 12/12（(b) 案 1）


def hip_pin_after_exhausted(cur, rep):
    """P1: 前の回が [pinned-memory-exhausted] で落ちた（Windows の Radeon）．登録できた量（pinned）から余白を引いた値を次の回の固定の上限に．
    枠を全部固定して落ちた（pinned ≥ resident）なら，同じ枠では一度に固定がまた通るので，枠もそこまで下げる．戻り値は画面に出す変更"""
    p, r = rep.get("pinned_gib"), rep.get("resident_gib")
    new = max(1.0, (p - HIP_PIN_WIN["after_exhausted_gib"]) if p else cur["hip_pin_cap"] - 2.0)
    out = []
    if new < cur["hip_pin_cap"]:
        out.append(f"GPU から読める固定を {cur['hip_pin_cap']:.2f} GiB から {new:.2f} GiB に")
        cur["hip_pin_cap"] = round(new, 2)
    if p and r and p >= r - 0.01 and cur["budget"] > cur["hip_pin_cap"]:
        nb = int(cur["hip_pin_cap"] * 4) / 4.0
        out.append(f"メモリの枠を {cur['budget']:g} GiB から {nb:g} GiB に")
        ob = cur["budget"]
        cur["budget"] = nb
        _refresh_on_file(cur, ob)
    return out


def pin_gib(budget, cap=None):
    if H.OS.IS_WIN:
        if cap:     # 11/22 P1: Windows の HIP（hip_pin_cap）．NVIDIA は cap が無く，前と同じ「枠＋1」
            return f"{min(budget + PIN_RULE['windows']['plus_gib'], cap):.2f}"
        return str(int(budget + PIN_RULE["windows"]["plus_gib"]))
    r = PIN_RULE["linux"]
    band = min(r["band_max_gib"], budget * r["band_frac"])
    return f"{max(0.0, budget - band):.2f}".rstrip("0").rstrip(".") or "0"


def learned_profile(model_id):
    """学習した専門家の並びの置き場（11/16．モデルごと）"""
    return H.path("engine-data", f"expert-profile-{model_id}.bin")


def is_hip_exe(exe_path):
    """0.3.1 P0-2 (#34 mixed-GPU): Detect explicit HIP engine binary paths (e.g. `.../engine-hip-rx9070-m5n/bin/strata.exe`
    or `.../win-hip/...`) so passing `--engine .../engine-hip-*` on a mixed NVIDIA+AMD PC still infers `backend='hip'`
    and enforces `STRATA_M5N_PIN_STRICT12=0` & HIP defaults."""
    if not exe_path:
        return False
    norm = str(exe_path).replace("\\", "/").lower()
    parts = [p for p in norm.split("/") if p]
    return any(p.startswith("engine-hip") or p.endswith("-hip") or p == "hip" for p in parts)


def hags_off_cuda(backend, hags_mode=None):
    """0.3.1 P0-1: Return (is_off, mode) when running Windows + CUDA with HAGS disabled (HwSchMode != 2).
    Explicit opt-out via SYNC_IGNORE_HAGS_OFF=1."""
    if not H.OS.IS_WIN or backend not in (None, "cuda"):
        return False, None
    if str(os.environ.get("SYNC_IGNORE_HAGS_OFF") or "").strip().lower() in ("1", "true", "yes", "on"):
        return False, hags_mode
    m = wintune.hags_mode() if hags_mode is None else hags_mode
    if m is not None and m != 2:
        return True, m
    return False, m


def pcie_mode_for(asked, backend, kind, shape=None):
    """11/22: --pcie-mode に入れる値と，その理由．asked は設定 pcie_mode・sync up --pcie-mode（None＝auto）．
    12/30 0.3.0 P0 + 0.3.1 K3 audit: strata-m5n (`m5n_main.cpp:608-613`) ONLY accepts `--pcie-mode auto|dma`
    and rejects `kernel` with rc=2 — NEVER pass `kernel` for M5N_SHAPES.
    戻り値 (値, 理由)．値が None なら雛形のまま（今の雛形は dma）"""
    if shape in M5N_SHAPES:
        if asked == "dma":
            return "dma", "setting"
        if asked == "kernel":
            return "dma", "m5n:no-kernel"
        return None, "m5n:template"
    if asked in ("dma", "kernel"):
        return asked, "setting"
    osn = "win" if os.name == "nt" else "linux"
    for k in (f"{osn}-{kind}" if kind else None, f"{osn}-{backend}" if backend else None):
        if k and k in PCIE_MODE_AUTO:
            return PCIE_MODE_AUTO[k], "auto:" + k
    return None, "template"


def elastic_thresholds(total_gib):
    """11/28（strata-desktop の決め，案 1）: エンジンの STRATA_QL_RAM_ELASTIC の境（GiB）を RAM の量から決める．
    床の回（11/28 16:03．重しで頼みの前の空き 2.0 GiB）では，床 1.0 GiB に届く前に Windows が engine の作業集合を削り（7.12 → 5.09 GiB），
    hard fault 86,025 回・語の間が最大 0.567 s に悪くなった（重しの無い回は 0.059 s）: 床 1.0 は低すぎる．
    床（これを割ったら返す）= RAM の 1/16（1〜4 GiB），目標（返してここまで戻す）= 床の 1.5 倍，上（これを越えたら取り戻す）= 床の 2 倍．
    32 GB: 2.0 / 3.0 / 4.0，16 GB: 1.0 / 1.5 / 2.0，64 GB 以上: 4.0 / 6.0 / 8.0"""
    t = float(total_gib or 0)
    if t <= 0:
        return None
    low = min(4.0, max(1.0, t / 16.0))
    return round(low, 2), round(low * 1.5, 2), round(low * 2.0, 2)


def elastic_env(total_gib=None):
    """elastic_thresholds の 3 つを，エンジンの環境変数の形で（RAM の量が分からなければ空: エンジンの既定 1.0 / 2.0 / 3.0 のまま）"""
    if total_gib is None:
        try:   # 積んでいる量（「32 GB」の PC が 31.x GiB に見えても 32 の境に．sync_env の 11/17 G と同じ），取れなければ見える量
            import oscompat
            total_gib = (oscompat.installed_mem_gib() if hasattr(oscompat, "installed_mem_gib") else None) or oscompat.mem_gib()[0]
        except Exception:
            return {}
    th = elastic_thresholds(total_gib)
    if th is None:
        return {}
    return {"STRATA_QL_RAM_ELASTIC_LOW_GIB": f"{th[0]:g}", "STRATA_QL_RAM_ELASTIC_TARGET_GIB": f"{th[1]:g}",
            "STRATA_QL_RAM_ELASTIC_HIGH_GIB": f"{th[2]:g}"}


# 0.2.2 L1（12/17 エンジン 3．エンジン 1 の紙 vision-0202\l1-spec-0202-e1.md．本人の決め 12/17 04:48，管理 04:49）: 画像の読み手を
# GPU で動かす．serve（0.2.2 の d8b4896）が読む間だけ専門家の VRAM を借り，読み終えたらすぐ返す（elastic_idle_s 0）．カードに空きが
# 足りない・GPU で読めない時は，serve が CPU の読み手で 576 まで読む．GPU にするのは，キットの bin に GPU の読み手がある時だけ:
#  - CUDA の Sync: 今の strata-vision（mtmd）が GPU の組みの時．落ち先は同じ exe（serve が --gpu 無しで起こす）なので cpu_exe は無し
#  - CUDA の Melc-L: strata-vision-cuda（自前の塔の CUDA 版）が GPU の組みの時．落ち先 cpu_exe は今の CPU 版 strata-vision
#  - HIP（Linux だけ）: strata-vision-hip がある時．落ち先 cpu_exe は strata-vision．Windows の HIP はエンジンが仮想メモリ無しで動き貸しが
#    できないので今のまま．内蔵 Radeon は起動器（igpu_only）とエンジン（貸しを断る）が扱う
#  - 作者の並び（layout.dev.json）は今のまま（測りや開発の起動を変えない）
# GPU の組みかは exe そのものの区画で見る（Windows の PE の .nv_fatb，Linux の ELF の .nv_fatbin．12/17 に 6d169e29・420b6dac は有り，
# CPU の組みの e9fcaddf・e09e0a5c と 0.2.0 の Linux の strata-vision は無しと確かめた）．GPU の組みで無い mtmd に --gpu を渡すと，黙って CPU で
# 読み，「CPU で読んでいる」の 1 行も出ない（hiplend-0202-e1.md 4 章）．VRAM の大きさでは変えない（貸す量と落ち先は serve が決める）
VISION_GPU_MAX_TOKENS = 3136
# E1-D2 RTX 3080 (12 GB) measured GPU LEND & 12/12 VQA (L29-F32 NaN-fixed mmproj 1,728.50 MiB):
#   --max-tokens 1024 -> +2,366 MiB peak, 1,549 MiB headroom, 167-341 ms GPU enc, 12/12 VQA PASS
#                        => elastic_mib=2650, min_vram_mib=2400 (default for <=16.5 GiB VRAM or unknown)
#   --max-tokens 3025 -> +3,168 MiB peak (510 MiB headroom on 12 GB)
#                        => elastic_mib=3500, min_vram_mib=3200 (auto on >16.5 GiB VRAM or SYNC_VISION_MAX_TOKENS=3025)
BALT_VISION_GPU_HIGH_MAX_TOKENS = 3025
BALT_VISION_GPU_HIGH_ELASTIC_MIB = 3500
BALT_VISION_GPU_HIGH_MIN_VRAM_MIB = 3200
BALT_KV_RESIDENT_HIGH_VRAM_GIB = 10.0
BALT_KV_RESIDENT_1M_HIGH_VRAM_GIB = 16.0
BALT_KV_RESIDENT_256K = 262144
BALT_KV_RESIDENT_1M = 131072
BALT_KV_RESIDENT_LOW_VRAM = 65536
BALT_LC_STARTUP_KV_GIB = 1.5


def balt_m5n_kv_resident(vram_gib, ctx=262144, long_context=False):
    """Adaptive --kv-resident for Balt (9 DSA layers + --kv-grow):
    - <10 GiB or unknown VRAM: 65536
    - >=10 GiB at <=256K ctx: min(262144, ctx)
    - 1M long_context (>256K): 65536 on 10..15.9 GiB (e.g. RTX 3080 12 GB), 131072 on >=16 GiB GPUs (APP-P1-10)."""
    _ovr = (os.environ.get("SYNC_KV_RESIDENT") or "").strip()
    if _ovr:
        try:
            _v = int(_ovr)
            if _v >= 0:
                return _v
        except ValueError:
            pass
    try:
        vg = float(vram_gib) if vram_gib is not None else None
    except (TypeError, ValueError):
        vg = None
    if vg is None or vg < BALT_KV_RESIDENT_HIGH_VRAM_GIB:
        return BALT_KV_RESIDENT_LOW_VRAM
    try:
        ctx_i = int(ctx or 262144)
    except (TypeError, ValueError):
        ctx_i = 262144
    if long_context or ctx_i > 262144:
        return BALT_KV_RESIDENT_1M if vg >= BALT_KV_RESIDENT_1M_HIGH_VRAM_GIB else BALT_KV_RESIDENT_LOW_VRAM
    return min(BALT_KV_RESIDENT_256K, ctx_i) if ctx_i > 0 else BALT_KV_RESIDENT_256K
BALT_VISION_GPU_COMPACT_MAX_TOKENS = 1024
BALT_VISION_GPU_COMPACT_ELASTIC_MIB = 2650
BALT_VISION_GPU_COMPACT_MIN_VRAM_MIB = 2400
BALT_VISION_HIGH_VRAM_GIB = 16.5  # >16.5 GiB (20/24+ GB) auto-selects high profile (3025/3500/3200)
BALT_VISION_GPU_MAX_TOKENS = BALT_VISION_GPU_COMPACT_MAX_TOKENS
BALT_VISION_ELASTIC_MIB = BALT_VISION_GPU_COMPACT_ELASTIC_MIB
BALT_VISION_CPU_MAX_TOKENS = 1024
_CUDA_CODE_SECTIONS = (".nv_fatb", ".nv_fatbin")
_cuda_code_seen = {}


def _has_cuda_code(path):
    """L1: exe が CUDA の機械語の区画（PE の .nv_fatb・ELF の .nv_fatbin）を持つか．頭の表だけを読む．(道・大きさ・時刻) ごとに覚える．
    無い・読めない・形の違う時は False（画像は今までどおり CPU で読む）"""
    try:
        st = os.stat(path)
    except OSError:
        return False
    key = (path, st.st_size, st.st_mtime_ns)
    if key not in _cuda_code_seen:
        names = []
        try:
            with open(path, "rb") as f:
                h = f.read(64)
                if h[:2] == b"MZ" and len(h) >= 64:
                    pe = struct.unpack_from("<I", h, 0x3C)[0]
                    f.seek(pe)
                    coff = f.read(24)
                    if len(coff) == 24 and coff[:4] == b"PE\0\0":
                        n, opt = struct.unpack_from("<H", coff, 6)[0], struct.unpack_from("<H", coff, 20)[0]
                        f.seek(pe + 24 + opt)
                        t = f.read(40 * n)
                        names = [t[i * 40:i * 40 + 8].rstrip(b"\0").decode("ascii", "replace") for i in range(len(t) // 40)]
                elif h[:4] == b"\x7fELF" and len(h) >= 64 and h[4] == 2 and h[5] == 1:
                    shoff = struct.unpack_from("<Q", h, 0x28)[0]
                    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", h, 0x3A)
                    if shoff and shentsize >= 64 and 0 < shnum and shstrndx < shnum:
                        f.seek(shoff)
                        sh = f.read(shentsize * shnum)
                        so, ss = struct.unpack_from("<QQ", sh, shstrndx * shentsize + 0x18)
                        f.seek(so)
                        tab = f.read(min(ss, 1 << 20))
                        names = [tab[struct.unpack_from("<I", sh, i * shentsize)[0]:].split(b"\0", 1)[0].decode("ascii", "replace")
                                 for i in range(len(sh) // shentsize)]
        except Exception:
            names = []
        _cuda_code_seen[key] = any(x in _CUDA_CODE_SECTIONS for x in names)
    return _cuda_code_seen[key]


def vision_gpu_reader(vis_exe, shape):
    """L1: GPU で読む時は (GPU の読み手, CPU の落ち先 cpu_exe か None)，今のまま CPU で読む時は None．vis_exe は今の CPU の読み手
    （Sync は engine-<種類>\\bin，Melc-L は形のエンジン engine-<種類>-<形>\\bin の strata-vision）"""
    if not vis_exe or LAY.get("kind") != "installed":
        return None
    kind = H.engine_kind() or ""
    b = os.path.dirname(vis_exe)
    if kind.startswith("cuda"):
        if shape:
            g = os.path.join(b, "strata-vision-cuda" + H.X)
            return (g, vis_exe) if os.path.isfile(g) and _has_cuda_code(g) else None
        return (vis_exe, None) if _has_cuda_code(vis_exe) else None
    if kind.startswith("hip-") and not H.OS.IS_WIN:
        g = os.path.join(b, "strata-vision-hip")
        return (g, vis_exe) if os.path.isfile(g) else None
    return None


def m5n_run_config(c, pick):
    """12/19 エンジン 3（Balt．item-m5n-config）: Balt の形（M5N_SHAPES）の run config に，serve が Balt のエンジンと分かる arch と，
    pack の中の tokenizer（Tekken．pre は tekken-n4-v6．エンジン 1 の pack の書き手が pack\\tokenizer に置く）を入れる．pack に
    tokenizer が無ければ共通の部品の物のまま．ほかの形・形の無いモデルは何も変えない．c を返す"""
    if (pick or {}).get("shape") not in M5N_SHAPES:
        return c
    c["arch"] = M5N_ARCH
    # 12/19 22:4x（エンジン 1 の決め．item-m5n-config-b）: 試しの家で途中の段の exe を使う時だけ，環境変数 SYNC_M5N_LEVEL（wp9c・wp10m など）を
    # run config の m5n_level に書く（serve の m5n_kind がその段の旗の組を使う）．無ければ書かない（配る exe と m5n_kind は同じ組みで，既定の段が合う）
    _lv = (os.environ.get("SYNC_M5N_LEVEL") or (pick or {}).get("m5n_level") or "").strip()
    if not _lv and c.get("exe") and os.path.isfile(str(c["exe"])):
        try:
            with open(str(c["exe"]), "rb") as _ef:
                if b"--dflash2" in _ef.read():
                    _lv = "dflash2"
        except OSError:
            pass
    if _lv:
        c["m5n_level"] = _lv
    if c.get("vram_gib") is None:
        _vg = (pick or {}).get("vram_gib")
        if _vg is None and hasattr(H, "spec"):
            try:
                _vg = (H.spec() or {}).get("vram_gib")
            except Exception:
                _vg = None
        try:
            if _vg is not None and float(_vg) > 0:
                c["vram_gib"] = float(_vg)
        except (TypeError, ValueError):
            pass
    # E1-D2 verified 0.3.0-beta.3 (Updated) Mega production defaults (user os.environ / --env always wins;
    # keep E1_W22_MAX_GRAPHS strictly unset so engine Win32 default 8 applies).
    _env = dict(c.get("env") or {})
    for _mk, _mv in (
        ("STRATA_M5N_HITRATE_V1", "1"),
        ("STRATA_M5N_TIER_A_LOAN", "1"),
        ("E1_W23_BALANCE_AUTO", "1"),
        ("E1_W22_BAL_MIN1", "dma"),
        ("STRATA_M5N_PREFETCH_VM", "0"),
        ("E1_W23_DMTP_DCUT", "1.00"),
        ("E1_B3_KV_RESERVE_MIB", "960"),
        ("E1_B3_DMTP_COLD_OPT", "1"),
        ("E1_B3_DMTP_PIN_LRU", "1"),
        ("E1_B3_HITRATE_V2", "1"),
        ("E1_B3_ADAPTIVE_K", "0"),
        ("E1_B3_W22_COND", "0"),
        ("E1_B3_GRAPH_COND", "0"),
        ("E1_B3_GDP_WIDE", "1"),
        ("E1_W23_VRAM_SUPER", "24"),
        ("E1_B3_HOST_MMAP", "1"),
        ("E1_B3_MMAP_PREFETCH", "1"),
        ("E1_B3_MMAP_WARM", "1"),
        ("E1_B3_ELASTIC_KV12", "1"),
        ("E1_B3_TOPK_WIDE", "1"),
        ("E1_B3_IDX_DEC_OPT", "1"),
        ("E1_B3_IDX_DEC_TC", "1"),
        ("E1_W25_DSA_BATCH", "1"),
        ("STRATA_M5N_DSA_PAIR", "1"),
        ("E1_W19_JOIN", "1"),
        ("E1_W21_JOIN_GROUPS", "1"),
        ("E1_W22_JOIN_HITS", "1"),
        ("E1_B3_PAIRED19_COPY", "1"),
        ("E1_B3_DMTP_MQA64", "1"),
        ("E1_B3_DMTP_SINKS", "64"),
    ):
        _ov = os.environ.get(_mk)
        _env.setdefault(_mk, str(_ov).strip() if (_ov is not None and str(_ov).strip() != "") else _mv)
    for _mk, _mv in (
        ("E1_B4_IDLE_KEEPWARM", "1"),
        ("E1_B4_SHORT_NO_LOAN", "32"),
        ("E1_B4_KV_SPILL_GATHER", "1"),
        ("E1_B4_KV_SHRINK", "1"),
        ("E1_W23_DMTP_WARM_S2", "64"),
        ("E1_B4_IDX_HIER", "0"),
        ("E1_B4_KV_TIER2", "0"),
    ):
        _ov = os.environ.get(_mk)
        _env.setdefault(_mk, str(_ov).strip() if (_ov is not None and str(_ov).strip() != "") else _mv)
    c["env"] = _env
    _tk = os.path.join(pick["dir"], "tokenizer")
    if os.path.isfile(os.path.join(_tk, "tokenizer.json")):
        c["tokenizer"] = _tk
    return c


def _write_balt_vision_vocab_stub(path: str) -> str | None:
    """Write the ~300-byte minimal GGUF v3 stub for unmodified strata-vision.exe (V5 audit B1+B2 fix):
    general.architecture='qwen2vl' (enables M-RoPE pos -> nx=n_tokens, ny=1), tokenizer.ggml.model='llama', 6 tokens.
    Never pass m5n-trunk.gguf to strata-vision.exe (unknown arch 'mistral5nano' / pre 'tekken-n4-v6')."""
    try:
        kv_parts = []
        def _str(s: str) -> bytes:
            b = s.encode("utf-8")
            return struct.pack("<Q", len(b)) + b
        def _add_str(k: str, v: str) -> None:
            kv_parts.append(_str(k) + struct.pack("<I", 8) + _str(v))
        def _add_bool(k: str, v: bool) -> None:
            kv_parts.append(_str(k) + struct.pack("<I?", 7, bool(v)))
        def _add_str_arr(k: str, vs: list[str]) -> None:
            kv_parts.append(_str(k) + struct.pack("<IIQ", 9, 8, len(vs)) + b"".join(_str(x) for x in vs))
        def _add_i32_arr(k: str, vs: list[int]) -> None:
            kv_parts.append(_str(k) + struct.pack("<IIQ", 9, 5, len(vs)) + b"".join(struct.pack("<i", int(x)) for x in vs))
        _add_str("general.architecture", "qwen2vl")
        _add_str("general.name", "balt-vision-stub")
        _add_str("tokenizer.ggml.model", "llama")
        _add_str_arr("tokenizer.ggml.tokens", ["<unk>", "<s>", "</s>", "[IMG]", "[IMG_BREAK]", "[IMG_END]"])
        _add_i32_arr("tokenizer.ggml.token_type", [2, 3, 3, 3, 3, 3])
        _add_bool("tokenizer.ggml.add_bos_token", False)
        _add_bool("tokenizer.ggml.add_eos_token", False)
        blob = b"GGUF" + struct.pack("<IQQ", 3, 0, len(kv_parts)) + b"".join(kv_parts)
        pad = (-len(blob)) % 32
        if pad:
            blob += bytes(pad)  # 32-byte GGUF v3 alignment -> 480 B (bit-identical to E1-D1 adcfda52 stub)
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        if not os.path.isfile(path) or os.path.getsize(path) != len(blob):
            tmp_p = path + ".tmp"
            with open(tmp_p, "wb") as f:
                f.write(blob)
            os.replace(tmp_p, path)
        return path
    except OSError:
        return None


def _write_qwen_vision_vocab_stub(path: str, model_name: str) -> str | None:
    """12/30 0.3.0: Write minimal GGUF v3 Qwen-VL stub (~544 B) for BOTH GPU and CPU strata-vision.
    Never pass FITQ2 trunks (ggml type 220/221, pre='qwen4') or slim PLE shards (no tokenizer KV) to strata-vision."""
    try:
        kv_parts = []
        def _str(s: str) -> bytes:
            b = s.encode("utf-8")
            return struct.pack("<Q", len(b)) + b
        def _add_str(k: str, v: str) -> None:
            kv_parts.append(_str(k) + struct.pack("<I", 8) + _str(v))
        def _add_bool(k: str, v: bool) -> None:
            kv_parts.append(_str(k) + struct.pack("<I?", 7, bool(v)))
        def _add_str_arr(k: str, vs: list[str]) -> None:
            kv_parts.append(_str(k) + struct.pack("<IIQ", 9, 8, len(vs)) + b"".join(_str(x) for x in vs))
        def _add_i32_arr(k: str, vs: list[int]) -> None:
            kv_parts.append(_str(k) + struct.pack("<IIQ", 9, 5, len(vs)) + b"".join(struct.pack("<i", int(x)) for x in vs))
        _add_str("general.architecture", "qwen2vl")
        _add_str("general.name", model_name)
        _add_str("tokenizer.ggml.model", "llama")
        _add_str_arr("tokenizer.ggml.tokens", [
            "<unk>", "<s>", "</s>", "<0x0A>", "\n",
            "<|vision_start|>", "<|vision_end|>", "<|image_pad|>", "<|media|>",
        ])
        _add_i32_arr("tokenizer.ggml.token_type", [2, 3, 3, 6, 1, 3, 3, 3, 3])
        _add_bool("tokenizer.ggml.add_bos_token", False)
        _add_bool("tokenizer.ggml.add_eos_token", False)
        blob = b"GGUF" + struct.pack("<IQQ", 3, 0, len(kv_parts)) + b"".join(kv_parts)
        pad = (-len(blob)) % 32
        if pad:
            blob += bytes(pad)
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        if not os.path.isfile(path) or os.path.getsize(path) != len(blob):
            tmp_p = path + ".tmp"
            with open(tmp_p, "wb") as f:
                f.write(blob)
            os.replace(tmp_p, path)
        return path
    except OSError:
        return None


def _write_melc_vision_vocab_stub(path: str) -> str | None:
    """12/30 0.3.0: Minimal GGUF v3 Qwen-VL stub for Melc v2 (q4_lite) GPU & CPU vision."""
    return _write_qwen_vision_vocab_stub(path, "melc-qwen4-vision-stub")


def _write_sync_vision_vocab_stub(path: str) -> str | None:
    """12/30 0.3.0: Minimal GGUF v3 Qwen-VL stub for Sync v2 (fitq2-v200 / slim PLE shard) GPU & CPU vision."""
    return _write_qwen_vision_vocab_stub(path, "sync-qwen38-vision-stub")


def balt_vision_gpu_profile(max_tokens=None, vram_gib=None, elastic_mib=None, min_vram_mib=None):
    """Return linked (max_tokens, elastic_mib, min_vram_mib) for Balt-M GPU Vision LEND.

    Based on E1-D1/E1-D2 RTX 3080 real GPU measurements (L29-F32 NaN-fixed mmproj 1,728.50 MiB):
      - <= 16.5 GiB VRAM (8/12/16 GB) or unknown (default): max_tokens=1024, elastic_mib=2650, min_vram_mib=2400
      - > 16.5 GiB VRAM (20/24+ GB) or explicit max_tokens>=3025/0: max_tokens=3025, elastic_mib=3500, min_vram_mib=3200
      - Intermediate max_tokens (1024..3025): linear interpolation rounded up to 50 MiB.
    Explicit elastic_mib / min_vram_mib overrides are always respected.
    """
    if max_tokens is None:
        if vram_gib is not None and float(vram_gib) > BALT_VISION_HIGH_VRAM_GIB:
            mt = BALT_VISION_GPU_HIGH_MAX_TOKENS
        else:
            mt = BALT_VISION_GPU_MAX_TOKENS
    else:
        mt = max(0, int(max_tokens))

    if mt == 0 or mt >= BALT_VISION_GPU_HIGH_MAX_TOKENS:
        auto_em = BALT_VISION_GPU_HIGH_ELASTIC_MIB
        auto_mv = BALT_VISION_GPU_HIGH_MIN_VRAM_MIB
    elif mt <= BALT_VISION_GPU_COMPACT_MAX_TOKENS:
        auto_em = BALT_VISION_GPU_COMPACT_ELASTIC_MIB
        auto_mv = BALT_VISION_GPU_COMPACT_MIN_VRAM_MIB
    else:
        frac = (mt - BALT_VISION_GPU_COMPACT_MAX_TOKENS) / float(
            BALT_VISION_GPU_HIGH_MAX_TOKENS - BALT_VISION_GPU_COMPACT_MAX_TOKENS
        )
        raw_em = BALT_VISION_GPU_COMPACT_ELASTIC_MIB + frac * (
            BALT_VISION_GPU_HIGH_ELASTIC_MIB - BALT_VISION_GPU_COMPACT_ELASTIC_MIB
        )
        raw_mv = BALT_VISION_GPU_COMPACT_MIN_VRAM_MIB + frac * (
            BALT_VISION_GPU_HIGH_MIN_VRAM_MIB - BALT_VISION_GPU_COMPACT_MIN_VRAM_MIB
        )
        auto_em = 50 * ((int(round(raw_em)) + 49) // 50)
        auto_mv = 50 * ((int(round(raw_mv)) + 49) // 50)

    if elastic_mib is not None and int(elastic_mib) > 0:
        em = int(elastic_mib)
        mv = int(min_vram_mib) if (min_vram_mib is not None and int(min_vram_mib) > 0) else max(1536, min(em, em - 300))
    else:
        em = auto_em
        mv = int(min_vram_mib) if (min_vram_mib is not None and int(min_vram_mib) > 0) else auto_mv
    return mt, em, mv


def m5n_vision_config(c, pick, args, se=None, sp=None):
    """Balt-M GPU Vision + LEND (ql_vision_lend=1, elastic_idle_s=0) with automatic CPU fallback (same_program=True).

    Resolves strata-vision.exe (m5n bin -> base engine-cuda13 bin), mmproj (SYNC_VISION_MMPROJ -> catalog shared
    balt-v2-vision -> pack-local), and --model (E1-D1 vocab stub
    balt-m-vision-vocab-stub.gguf, or auto-generated 300B qwen2vl/llama stub in SYNC_HOME/run; never m5n-trunk.gguf).
    If mmproj or strata-vision.exe is absent (or SYNC_VISION=off), leaves Balt-M in safe text-only mode.
    """
    if (pick or {}).get("shape") not in M5N_SHAPES:
        return args
    if (os.environ.get("SYNC_VISION") or "").strip().lower() in ("0", "off", "no", "false"):
        c.pop("vision", None)
        return [x for x in args if x != "--vision"]

    # 1. Locate strata-vision binary
    vis_exe = None
    _env_ve = (os.environ.get("SYNC_VISION_EXE") or "").strip()
    if _env_ve and os.path.isfile(_env_ve):
        vis_exe = _env_ve
    if not vis_exe and isinstance(se, dict) and se.get("vision_exe") and os.path.isfile(str(se["vision_exe"])):
        vis_exe = str(se["vision_exe"])
    if not vis_exe and c.get("exe"):
        _sib = os.path.join(os.path.dirname(os.path.abspath(str(c["exe"]))), "strata-vision" + H.X)
        if os.path.isfile(_sib):
            vis_exe = _sib
    if not vis_exe and LAY.get("vision_exe") and os.path.isfile(str(LAY["vision_exe"])):
        vis_exe = str(LAY["vision_exe"])

    # 2. Locate Balt Pixtral mmproj pack (12/27: a development PC's folder comes from the catalog's local_dir_fallback only: sp)
    mmproj = None
    _env_mm = (os.environ.get("SYNC_VISION_MMPROJ") or "").strip()
    if _env_mm:
        mmproj = _env_mm if os.path.isfile(_env_mm) else None
    else:
        _md_shared = os.path.join(H._models_dir(), "balt-v2-shared", "balt-m-vision-mmproj-q8_0.gguf") if hasattr(H, "_models_dir") else None
        _sib_shared = os.path.join(os.path.dirname(os.path.abspath(pick["dir"])), "balt-v2-shared", "balt-m-vision-mmproj-q8_0.gguf")
        for cand in (
            (sp or {}).get("vision.mmproj"),
            _md_shared,
            _sib_shared,
            os.path.join(pick["dir"], "balt-m-vision-mmproj-q8_0.gguf"),
        ):
            if cand and os.path.isfile(str(cand)):
                mmproj = str(cand)
                break

    # 3. Locate --model vocab stub GGUF for unmodified strata-vision.exe (V5 audit: never pass m5n-trunk.gguf!)
    vis_model = None
    _env_vm = (os.environ.get("SYNC_VISION_MODEL") or "").strip()
    if _env_vm:
        vis_model = _env_vm if os.path.isfile(_env_vm) else None
    elif mmproj:
        mm_dir = os.path.dirname(os.path.abspath(mmproj))
        for cand in (
            os.path.join(mm_dir, "balt-m-vision-vocab-stub.gguf"),
            os.path.join(mm_dir, "balt-vision-text-stub.gguf"),
            (sp or {}).get("vision.model"),
            os.path.join(pick["dir"], "balt-m-vision-vocab-stub.gguf"),
        ):
            if cand and os.path.isfile(str(cand)):
                vis_model = str(cand)
                break
        if not vis_model:
            vis_model = _write_balt_vision_vocab_stub(H.path("run", "balt-m-vision-vocab-stub.gguf"))

    if not (vis_exe and mmproj and vis_model):
        c.pop("vision", None)
        return [x for x in args if x != "--vision"]

    # 4. GPU + LEND default (when strata-vision carries CUDA code) with SYNC_VISION_CPU=1 / SYNC_VISION_GPU=0 override
    _force_cpu = (os.environ.get("SYNC_VISION_CPU") or "").strip().lower() in ("1", "true", "yes", "on") or \
                 (os.environ.get("SYNC_VISION_GPU") or "").strip().lower() in ("0", "false", "no", "off") or \
                 (c.get("backend") in ("hip", "vulkan")) or is_vulkan_exe(c.get("exe"))
    _force_gpu = (os.environ.get("SYNC_VISION_GPU") or "").strip().lower() in ("1", "true", "yes", "on")
    use_gpu = (not _force_cpu) and (_force_gpu or _has_cuda_code(vis_exe))

    _vg = None
    _vg_env = (os.environ.get("SYNC_VRAM_GIB") or "").strip()
    if _vg_env:
        try:
            _vg = float(_vg_env) if float(_vg_env) > 0 else None
        except ValueError:
            _vg = None
    if _vg is None:
        for _cand_vg in (c.get("vram_gib"), (pick or {}).get("vram_gib")):
            try:
                if _cand_vg is not None and float(_cand_vg) > 0:
                    _vg = float(_cand_vg)
                    break
            except (TypeError, ValueError):
                pass

    _em_env = (os.environ.get("SYNC_VISION_ELASTIC_MIB") or "").strip()
    try:
        _em_ovr = int(_em_env) if _em_env and int(_em_env) > 0 else None
    except ValueError:
        _em_ovr = None

    _mv_env = (os.environ.get("SYNC_VISION_MIN_VRAM_MIB") or "").strip()
    try:
        _mv_ovr = int(_mv_env) if _mv_env and int(_mv_env) > 0 else None
    except ValueError:
        _mv_ovr = None

    _mt_env = (os.environ.get("SYNC_VISION_MAX_TOKENS") or "").strip()
    try:
        _mt_ovr = int(_mt_env) if _mt_env and int(_mt_env) >= 0 else None
    except ValueError:
        _mt_ovr = None

    if use_gpu:
        max_tokens, elastic_mib, min_vram_mib = balt_vision_gpu_profile(
            max_tokens=_mt_ovr, vram_gib=_vg, elastic_mib=_em_ovr, min_vram_mib=_mv_ovr,
        )
        c["vision"] = {
            "exe": vis_exe,
            "mmproj": mmproj,
            "model": vis_model,
            "gpu": True,
            "max_tokens": max_tokens,
            "threads": 8,
            "elastic": True,
            "elastic_idle_s": 0,
            "elastic_mib": elastic_mib,
            "min_vram_mib": min_vram_mib,
        }
    else:
        max_tokens = _mt_ovr if _mt_ovr is not None else BALT_VISION_CPU_MAX_TOKENS
        c["vision"] = {
            "exe": vis_exe,
            "mmproj": mmproj,
            "model": vis_model,
            "gpu": False,
            "max_tokens": max_tokens,
            "threads": 8,
            "elastic": True,
            "elastic_idle_s": 120,
            "env": {"CUDA_VISIBLE_DEVICES": "-1"},
        }

    # Ensure CUDA DLL search path (cublas64_13.dll in base engine-cuda13/bin) is present in lib_dirs
    lib_dirs = list(c.get("lib_dirs") or [])
    for d in (os.path.dirname(os.path.abspath(vis_exe)), *(LAY.get("engine_lib_dirs") or [])):
        if d and os.path.isdir(d) and not any(os.path.normcase(os.path.abspath(x)) == os.path.normcase(os.path.abspath(d)) for x in lib_dirs):
            lib_dirs.append(d)
    if lib_dirs:
        c["lib_dirs"] = lib_dirs

    if "--vision" not in args:
        args = list(args) + ["--vision"]
    return args


def make_config(pick, engine, extra_env, context=None, dry=False, refusal=None, extra_cfg=None, gpu_device=None):
    # 11/26（Gemini のレビュー #18）: dry（sync up --dry）は状態を変えない: 設定は cfg\dry.json に書き，PCIe の覚えの置き場も移さない
    c = json.load(open(TEMPLATE, encoding="utf-8"))
    args = list(c["args"])
    # 12/04 エンジン 3（Melc．管理の決め 16:55・16:58，エンジン 1 の答え 17:0x）: 形の違うモデル（pick の shape）は，その形のエンジン
    # （H.shape_engine．起動の前に main が a.engine をそれにする）．Flash-Next にしか効かない物（engine\data の専門家の並び，拒否を減らす
    # 制御ベクトル 2 本）は渡さない．専門家の並びは，pack に自分の物（expert-profile.bin．Melc は 40 層×256）があればそれを
    shape = pick.get("shape")
    _vk_hint = is_vulkan_exe(engine) or (str(os.environ.get("SYNCSTRATA_BACKEND") or "").strip().lower() in ("vulkan", "vk"))
    se = (H.vulkan_engine(shape=shape, family=pick.get("family")) if (_vk_hint and hasattr(H, "vulkan_engine")) else None) or (H.shape_engine(shape) if shape else None)
    # 12/04（エンジン 2 のレビュー 17:23 の 2）: 形のモデルは自分の needs の部品だけ（needs が無ければ部品は渡さない．None＝全部にはしない）
    # 12/04 17:4x: 形の無いモデルの needs の無い行も，全部ではなく，どの行の needs にも無い部品（pick_parts）
    needs_arg = pick_parts(pick)
    own_engine = bool(se) and os.path.normcase(os.path.abspath(engine or "")) == os.path.normcase(os.path.abspath(se["engine_exe"]))
    # 11/15 S2: 入れた先のひな形（engine-template.json）は道のりを持たない．置き場はここで入れる
    if own_engine:
        c["lib_dirs"] = se["engine_lib_dirs"]
    elif LAY.get("engine_lib_dirs"):
        c["lib_dirs"] = LAY["engine_lib_dirs"]
    if LAY.get("engine_cwd"):
        c["cwd"] = LAY["engine_cwd"]
    if shape:
        if "--expert-profile" in args:
            _i = args.index("--expert-profile")
            del args[_i:_i + 2]
        _own_prof = os.path.join(pick["dir"], "expert-profile.bin")
        if os.path.isfile(_own_prof):
            args += ["--expert-profile", _own_prof]
    elif LAY.get("expert_profile"):
        if "--expert-profile" in args:
            args[args.index("--expert-profile") + 1] = LAY["expert_profile"]
        else:
            args += ["--expert-profile", LAY["expert_profile"]]
    # 11/20 0.1.3（本人の決定）: 設定 refusal_reduction が on なら，拒否を減らす制御ベクトルを読み込む（本家 Strata の
    # Experimental speed projection と同じ引数．頼みの "experimental_speed_projection": false で頼みごとに切れる）
    # 12/04: Flash-Next の方向なので，形の違うモデルには渡さない（エンジン 1 17:0x）
    # 12/05 エンジン 3（② の下書き．管理 13:1x）: 方向は元のモデル（pick の base_name）ごとの部品（H.refusal_files）．Melc-L は
    # Qwen4-35B-A3B の方向（幅 2048）．無いモデルには渡さない（幅の違う方向はエンジンが rc 2 で止まる）．層の範囲はその方向の .json
    # （無ければ今までの 4〜44）．掛け方・倍率 :1.0・2 本目の渡し方は Flash-Next と同じ
    # 12/07（draft-cli-settings-1207 P3）: 拒否を減らすは sync up の値（旗が先）．None の時だけ今までどおり設定から
    _rr = refusal if refusal is not None else H.effective().get("refusal_reduction")
    _rf = H.refusal_files(pick.get("base_name"), shape) if _rr == "on" else None
    if _rf:
        if _vk_hint and not _exe_supports_cvec(engine):
            if isinstance(pick.get("limits"), dict):
                pick["limits"]["vulkan_cvec_skipped"] = True
        else:
            args += ["--control-vector-scaled", _rf["vector"] + ":1.0", "--control-vector-layer-range",
                     str(_rf["layer_range"][0]), str(_rf["layer_range"][1]), "--cvec-mode", "project", "--cvec-dir", "per-layer"]
            # 11/25 0.1.5（本人の決定）: 同じ置き場に 2 本目の方向があれば，1 本目の直後に 2 本目も射影で抜く（エンジンの
            # STRATA_QL_CVEC2．どのモデルにも同じ方向・同じ掛け方．1 本目と同じ頼みごとの切り替えに従う．--env で上書きできる）
            if _rf["vector_2"] and (not _vk_hint or _exe_supports_cvec2(engine)):
                c["env"] = dict(c.get("env") or {})
                c["env"]["STRATA_QL_CVEC2"] = _rf["vector_2"]
    sp0 = H.shared_paths(needs_arg, pack_dir=pick.get("dir"), family=pick.get("family"))   # 12/04 + 0.3.0 5-tier NVMe-first
    # 12/04: a shape's own strata-vision (engine 1 17:0x: 0.2.0's falls on the qwen4 tokenizer); none there = no pictures for it
    vis_exe = (se or {}).get("vision_exe") if shape else LAY.get("vision_exe")
    if vis_exe and "vision.mmproj" in sp0 and not isinstance(c.get("vision"), dict):
        # 11/15 夜: 入れた先のキットに画像の読み取りのエンジンがあり，mmproj が手元にあれば画像を読む（無ければ下で外す）
        # 11/17 本人: 解像度を 750 くらいに落として読み取りを速く．画面の attach.js も長い辺 768 px に（strata-desktop が直した）．
        # 768×768 px ÷ 16 px の区切り × 2×2 で 32 px が 1 トークン → 24×24＝576（768 は mmproj の clip.vision.image_size）．以前は 1024
        c["vision"] = {"exe": vis_exe, "mmproj": sp0["vision.mmproj"], "model": sp0.get("vision.model") or sp0.get("--native"),
                       "gpu": False, "max_tokens": 576, "threads": 8, "elastic": True, "elastic_idle_s": 120}
        _vg = vision_gpu_reader(vis_exe, shape)   # 0.2.2 L1: キットに GPU の読み手がある時だけ GPU（上の vision_gpu_reader の説明）
        if _vg:
            c["vision"].update({"exe": _vg[0], "gpu": True, "max_tokens": VISION_GPU_MAX_TOKENS, "elastic_idle_s": 0})
            if _vg[1]:
                c["vision"]["cpu_exe"] = _vg[1]
        if "--vision" not in args:
            args.append("--vision")
    vis = c.get("vision")
    if isinstance(vis, dict) and not (vis.get("exe") and os.path.exists(vis["exe"])):
        c.pop("vision", None)           # 画像の読み取りのエンジンが無い並び（配布物の今の版）では画像を読まない
        args = [x for x in args if x != "--vision"]

    def setarg(k, v):
        if k in args:
            args[args.index(k) + 1] = v
        else:
            args.extend([k, v])
    setarg("--pack", pick["dir"])
    # 11/27（GitHub Issue #11）: どの道（choose・やり直し・コミットの調整）で決めた枠でも，エンジンには 0.25 GiB より下を渡さない
    setarg("--resident-budget-gib", str(max(wintune.MIN_BUDGET_GIB, float(pick["budget"]))))
    if pick.get("codec_version") == "fitq2-v200" and not pick.get("reserve_explicit") and not pick.get("reserve_learned"):
        while "--vram-reserve-mib" in args:
            _ri = args.index("--vram-reserve-mib")
            del args[_ri:_ri + 2]
    else:
        setarg("--vram-reserve-mib", str(pick["reserve"]))
    setarg("--adapt-min-gain", str(pick.get("min_gain", MIN_GAIN)))
    if shape not in M5N_SHAPES and "--lookup-chain" not in args:
        setarg("--lookup-chain", "4")
    if context:
        setarg("--max-context", str(int(context)))   # 11/15 app1115: 設定 context
    if pick.get("kv_format"):
        setarg("--kv", pick["kv_format"])   # 11/15 係 C: 設定 kv_format（--kv-grow はひな形のまま．--kv-streaming は使わない）
    _hyb1m_off = (
        os.environ.get("STRATA_QL_KV_HYBRID_1M") == "0"
        or any(str(kv).split("=", 1)[0] == "STRATA_QL_KV_HYBRID_1M" and str(kv).partition("=")[2] == "0" for kv in (extra_env or []))
    )
    if pick.get("kv_resident"):
        setarg("--kv-resident", str(int(pick["kv_resident"])))   # 0.3.0 Step B: Hybrid 1M keeps --kv-grow active with --kv-resident
        if _hyb1m_off:
            while "--kv-grow" in args:
                args.remove("--kv-grow")
    if pick.get("conv_floor_mib"):   # 11/27: 預け置きの RAM の床（choose．ひな形の 256 の代わり．利用者が --env で渡した旗は args に無いので上書きしない形にはしない）
        setarg("--conversation-cache-min-free-mib", str(int(pick["conv_floor_mib"])))
    # 12/08 エンジン 3（本人の要望．管理 04:59・05:18，エンジン 1 の調べ 04:41，エンジン 2 の監査 5 の案 1）: 会話の預け置きの枠．choose が
    # 状況から決めた pick["conv_cache_mib"]（conv_cache_fix．床を上げた時に自動が切になる見込みの時だけ 1,024）を渡す．モデルでは分けない
    # （本人の 11/24 の決まり）．環境変数 SYNC_CONV_CACHE_MIB（エンジン 1 の日常の口と同じ名前）があれば，それが先（0＝切）
    _ccm = (os.environ.get("SYNC_CONV_CACHE_MIB") or "").strip()
    if _ccm.isdigit():
        setarg("--conversation-cache-mib", str(int(_ccm)))
    elif pick.get("conv_cache_mib") and pick.get("session_cache_mode") != "ssd" and "--conversation-cache-mib" not in args:
        setarg("--conversation-cache-mib", str(int(pick["conv_cache_mib"])))
    pick["conv_tier"] = "ssd" if conv_ssd_first(pick, args, extra_env) else "auto"   # 12/27: 余裕の少ない PC の自動の設定は SSD だけ
    if pick["conv_tier"] == "ssd":
        setarg("--conversation-cache-mib", "0")
    _ccs = (os.environ.get("SYNC_CONV_CACHE_SLOTS") or "").strip()
    if _ccs.isdigit():
        setarg("--conversation-cache-slots", str(int(_ccs)))
    elif pick.get("conv_cache_slots") and "--conversation-cache-slots" not in args:
        setarg("--conversation-cache-slots", str(int(pick["conv_cache_slots"])))
    if pick.get("ple_ram") and "--ple-io" not in args:   # 11/27（2）: SYNC_PLE_RAM=auto で，表が専門家の枠の残りに入るとき
        setarg("--ple-io", "ram")
    sp = H.shared_paths(needs_arg, pack_dir=pick.get("dir"), family=pick.get("family"))   # 0.3.0 5-tier NVMe-first shared asset lookup
    # 12/04: ほかの旗の role も（Melc の幹の GGUF の --native-dense-gguf．エンジン 1 17:0x）．Flash-Next の部品の旗はこの 3 つだけ
    for flag in ["--native", "--ple-gguf", "--mtp"] + sorted(k for k in sp if k.startswith("--") and k not in ("--native", "--ple-gguf", "--mtp")):
        if flag in sp:                               # 11/15 S2: ひな形に無い旗（道のりの無いひな形）も足す
            setarg(flag, sp[flag])
    if "tokenizer" in sp:
        c["tokenizer"] = sp["tokenizer"]
    m5n_run_config(c, pick)                          # 12/19（Balt）: arch と pack の中の tokenizer（共通の部品の物より先）
    if "vision.model" in sp and isinstance(c.get("vision"), dict):
        c["vision"]["model"] = sp["vision.model"]     # 11/15 夜: 画像の読み取りの --model も共通の部品の GGUF（切り出した物）
    if "vision.mmproj" in sp and isinstance(c.get("vision"), dict):
        c["vision"]["mmproj"] = sp["vision.mmproj"]   # 11/15: VRAM の入れ替えの下限（既定 1.5）．pack ごとの値（PACKS の min_gain．無ければ 3）
    # 12/30 0.3.0 E1-P0/P2 + Vulkan Option 1: Detect backend (cuda vs hip vs vulkan) BEFORE vision config
    # so m5n_vision_config sees c["backend"] == "hip" / "vulkan" and disables CUDA GPU Vision cleanly!
    _SE = None
    _hip_arch = None
    _hip_devs = []
    _kind = None                                     # 11/22: エンジンの種類（hip-rdna2・vulkan など．表 PCIE_MODE_AUTO が見る）
    _need_hip_probe = False
    _is_vulkan = bool(_vk_hint)
    _gd_choice = None
    _gd_env = {}
    try:                                             # 11/16 係 S3 + 12/30 0.3.0 Vulkan Option 1 + 0.3.1 P2-5 gpu_device
        import sync_env as _SE
        _ev = _SE.check()
        _req_bk = _SE.requested_backend()
        _explicit_eng = bool(pick.get("_explicit_engine"))
        if not _req_bk and not _explicit_eng:
            _gd_raw = _effective_gpu_device(pick, gpu_device)
            if _gd_raw:
                _ev, _gd_choice, _gd_warn = _SE.apply_gpu_device(_ev, _gd_raw)
                if _gd_warn:
                    print(f"[sync] warning: {_gd_warn}", file=sys.stderr)
                    pick["gpu_device_warning"] = _gd_warn
                    if isinstance(pick.get("limits"), dict):
                        pick["limits"]["gpu_device_warning"] = _gd_warn
                elif _gd_choice:
                    pick["gpu_device_applied"] = _gd_choice["id"]
                    if isinstance(pick.get("limits"), dict):
                        pick["limits"]["gpu_device"] = _gd_choice["id"]
        _kind = _ev.get("engine")
        if _gd_choice:
            _gbk = _gd_choice["backend"]
            _gidx = int(_gd_choice["index"])
            if engine == ENGINE:
                _res_gd = resolve_engine_for_pick(pick, ev=_ev, gpu_device=_gd_choice["id"])
                if _res_gd.get("engine_exe"):
                    engine = _res_gd["engine_exe"]
                    if _res_gd.get("engine_lib_dirs"):
                        c["lib_dirs"] = _res_gd["engine_lib_dirs"]
            if _gbk == "vulkan":
                _is_vulkan = True
                c["backend"] = "vulkan"
                c.pop("gpu", None)
                c.pop("gpus_asked", None)
                _gd_env["STRATA_VK_DEVICE"] = str(_gidx)
                _gd_env["GGML_VK_VISIBLE_DEVICES"] = str(_gidx)
                if not _exe_supports_cvec(engine):
                    args = _strip_cli_flags(args, {
                        "--control-vector-scaled": 1,
                        "--control-vector-layer-range": 2,
                        "--cvec-mode": 1,
                        "--cvec-dir": 1,
                    })
                    if isinstance(c.get("env"), dict):
                        c["env"].pop("STRATA_QL_CVEC2", None)
                    if isinstance(pick.get("limits"), dict):
                        pick["limits"]["vulkan_cvec_skipped"] = True
                elif isinstance(c.get("env"), dict) and c["env"].get("STRATA_QL_CVEC2") and not _exe_supports_cvec2(engine):
                    c["env"].pop("STRATA_QL_CVEC2", None)
            elif _gbk == "hip":
                _is_vulkan = False
                c["backend"] = "hip"
                c.pop("gpu", None)
                c.pop("gpus_asked", None)
                c["hip_ordinal"] = _gidx
                _gd_env["HIP_VISIBLE_DEVICES"] = str(_gidx)
                _gd_env["ROCR_VISIBLE_DEVICES"] = str(_gidx)
                _need_hip_probe = True
            elif _gbk == "cuda":
                _is_vulkan = False
                c["backend"] = "cuda"
                c["gpu"] = _gidx
                _gd_env["CUDA_VISIBLE_DEVICES"] = str(_gidx)
        else:
            if _req_bk == "vulkan" or is_vulkan_exe(engine) or _kind == "vulkan":
                _is_vulkan = True
            if _is_vulkan:
                c["backend"] = "vulkan"
                c.pop("gpu", None)
                c.pop("gpus_asked", None)
                if not _exe_supports_cvec(engine):
                    args = _strip_cli_flags(args, {
                        "--control-vector-scaled": 1,
                        "--control-vector-layer-range": 2,
                        "--cvec-mode": 1,
                        "--cvec-dir": 1,
                    })
                    if isinstance(c.get("env"), dict):
                        c["env"].pop("STRATA_QL_CVEC2", None)
                    if isinstance(pick.get("limits"), dict):
                        pick["limits"]["vulkan_cvec_skipped"] = True
                elif isinstance(c.get("env"), dict) and c["env"].get("STRATA_QL_CVEC2") and not _exe_supports_cvec2(engine):
                    c["env"].pop("STRATA_QL_CVEC2", None)
            elif is_hip_exe(engine) or (_ev["gpu"].get("vendor") == "amd" and str(_ev.get("engine") or "").startswith("hip")):
                # 0.3.1 P0-2 (#34 mixed-GPU): honor explicit `--engine .../engine-hip-*` even when an NVIDIA GPU is also present
                c["backend"] = "hip"
                # 11/16 エンジン 1: ひな形の "gpu": 0 が残ると，番号が取れなかったとき HIP_VISIBLE_DEVICES=0（内蔵）で起きて落ち，
                # server.py の起動ごとの自動の選び（hip_auto_devices）も働かない．HIP では外し，番号が取れたときだけ渡す
                c.pop("gpu", None)
                c.pop("gpus_asked", None)
                _need_hip_probe = True
            elif _ev["gpu"].get("vendor") == "nvidia" and _ev["gpu"].get("index") is not None:
                c["gpu"] = int(_ev["gpu"]["index"])      # 11/18: 選んだ NVIDIA の GPU の番号（nvidia-smi の番号．server.py が CUDA_DEVICE_ORDER=PCI_BUS_ID で渡す）
    except Exception:
        if _is_vulkan:
            c["backend"] = "vulkan"
            c.pop("gpu", None)
            c.pop("gpus_asked", None)
        elif is_hip_exe(engine):
            c["backend"] = "hip"
            c.pop("gpu", None)
            c.pop("gpus_asked", None)
    # 12/30 0.3.0 E1-P0: Melc v2 (q4_lite) AND Sync v2 (fitq2-v200 / slim PLE shard) ALWAYS use minimal Qwen-VL vocab stub
    # on BOTH GPU and CPU vision (never pass FITQ2 ggml type 220/221 trunks or pure PLE shards to strata-vision).
    if shape == "q4_lite" and isinstance(c.get("vision"), dict):
        _mstub = _write_melc_vision_vocab_stub(H.path("run", "melc-qwen4-vision-stub.gguf"))
        if _mstub:
            c["vision"]["model"] = _mstub
    elif (not shape) and (pick.get("family") == "sync-v2" or pick.get("codec_version") == "fitq2-v200") and isinstance(c.get("vision"), dict):
        _sstub = _write_sync_vision_vocab_stub(H.path("run", "sync-qwen38-vision-stub.gguf"))
        if _sstub:
            c["vision"]["model"] = _sstub
    args = m5n_vision_config(c, pick, args, se=se, sp=sp)  # 0.3.0-beta Balt-M GPU Vision + LEND + CPU fallback (runs after backend & sp overwrite)
    if c.get("backend") == "vulkan" and isinstance(c.get("vision"), dict):
        if not _exe_supports_vision(engine):
            c.pop("vision", None)
            args = [x for x in args if x != "--vision"]
            if isinstance(pick.get("limits"), dict):
                pick["limits"]["vulkan_vision_skipped"] = True
        elif c["vision"].get("gpu"):
            c["vision"]["gpu"] = False
            c["vision"]["max_tokens"] = min(int(c["vision"].get("max_tokens") or 576), 576)
    if _need_hip_probe and _SE is not None:
        try:
            _ord, _hip_arch, _hip_devs = _SE.hip_probe(engine, c.get("lib_dirs"))
            if _ord is not None and c.get("hip_ordinal") is None:
                c["hip_ordinal"] = _ord
            if _hip_arch:
                c["hip_arch"] = _hip_arch
        except Exception:
            pass
    # 12/08 エンジン 3（DFlash2 の下書き．本人の決め 03:20 の案 1，管理 03:21）: 形のモデル（Melc-L）の部品に DFlash2 の下書きの pack
    # （一覧の共通の部品 melc-dflash2．role --draft-model．上の部品の旗の輪が --draft-model <道のり> を足す）があり，エンジンが CUDA の時だけ
    # --draft dflash2 を渡す．--spec 6・--draft-conf 0.35・--draft-tap block-input・--mtp-max-t と --lookup-max-t を外すこと・起動に失敗した
    # 時の MTP での起こし直しは serve の q4_lite_draft_mode がする（E1 3b6ed74de）．HIP（backend hip）・種類が読めない・形の無いモデル
    # では --draft-model も外し，今までどおり MTP（--mtp の部品はどちらでも渡す．serve が戻る先）．pack が無い PC も今までどおり MTP
    # 12/08 07:1x（管理 07:08．エンジン 1 の oab3・sab3）: 既定は MTP．日本語の dsh 形では素の MTP が最速（DFlash2 より約 6 % 速い）で，
    # DFlash2 はコード・英語で 11〜18 % 速い．DFlash2 は選んだ時だけ（opt-in）：設定 draft が dflash2，または環境変数 SYNC_DRAFT=dflash2
    # （環境変数が先．SYNC_DRAFT=mtp で設定の dflash2 も切れる）．設定の表（SCHEMA）に draft が無い起動器でも，既定の MTP になる
    _draft = (os.environ.get("SYNC_DRAFT") or H.effective().get("draft") or "mtp").strip().lower()
    if "--draft-model" in args:
        if _draft == "dflash2" and shape and c.get("backend") not in ("hip", "vulkan") and str(_kind or H.engine_kind() or "").startswith("cuda"):
            setarg("--draft", "dflash2")
        else:
            _i = args.index("--draft-model")
            del args[_i:_i + 2]
    # 12/08 エンジン 3（0.2.0 Phase 1）: MTP の起動（--mtp の部品があり，--draft dflash2 を渡さない起動）の既定．MTP_Q4_HEAD の表
    _mtp_on = "--mtp" in args and not ("--draft" in args and args[args.index("--draft") + 1] == "dflash2")
    _q4 = (os.environ.get("SYNC_MTP_Q4") or "").strip().lower()   # head＝入，off＝切，無し＝表（12/08 23:1x Phase 2：Sync は切）
    if _mtp_on and (_q4 == "head" or (_q4 != "off" and c.get("backend") != "vulkan" and MTP_Q4_HEAD.get(shape))):
        setarg("--mtp-q4", "head")
    env = dict(c.get("env") or {})
    # 11/18 E1（本人の決定）: ファイルの側は今までどおり SSD から直接読む（STRATA_UNBUFFERED_LOAD=1）．ただしコミットの空きで
    # RAM の枠が削られ（commit_limited），空き RAM がファイルの側に残る量の半分以上かつ 2 GiB 以上あるときは，バッファーを通して
    # 読む（=0: Windows のファイルのキャッシュはコミットに数えられず，2 回目からはファイルの側も RAM から読める．知り合いの PC:
    # 枠が 12〜13 GiB に削られ空き RAM 22 GiB）．コミットが足りるふだんの PC は今と同じ
    _onf = float(pick.get("on_file_gib") or 0)
    _pcr = float(pick.get("page_cache_room_gib") or 0)
    _buffered = (file_tier_buffered(pick.get("commit_limited"), _onf, _pcr) or
                 file_tier_buffered_any(_onf + float(pick.get("lend_unkept_gib") or 0), _pcr))   # 11/27（2）: OS を問わず
    if isinstance(pick.get("limits"), dict):
        pick["limits"]["file_tier_read"] = ("buffered" if _buffered else "unbuffered")
        pick["limits"]["page_cache_room_gib"] = _pcr
    # 11/30 02:02（本人の決め）: STRATA_QL_DYN_TIER_GIB="0" の上書きを外した（エンジンの既定に任せる．ひな形からも外した）
    _tail = H.engine_tail(pick["R"])   # 12/02 案 B の 6: R10（0）の起動もエンジンには R10_ENGINE_TAIL（依頼の既定 0 は default_tail_skip）
    env.update(STRATA_ROUTE_TAIL_SKIP=str(_tail if _tail > 0 else R10_ENGINE_TAIL), STRATA_UNBUFFERED_LOAD=("0" if _buffered else "1"),
               STRATA_PARTIAL_PIN_GIB=pin_gib(pick["budget"], pick.get("hip_pin_cap")))
    env.update(AUTO_ENV)
    if c.get("backend") == "vulkan":
        for _k in AUTO_ENV_VULKAN_STRIP:
            env.pop(_k, None)
    elif c.get("backend") != "hip":   # 11/29 (engine 1): these go to a HIP engine only
        for _k in AUTO_ENV_HIP_ONLY:
            env.pop(_k, None)
    else:                             # 12/01: and these to a CUDA engine only
        for _k in AUTO_ENV_CUDA_ONLY:
            env.pop(_k, None)
    for _k in AUTO_ENV_ENV_FIRST:   # 12/02: the launcher's environment names it: that value reaches the engine (serve's env is the launcher's)
        if os.environ.get(_k) is not None:
            env.pop(_k, None)
    # 11/30 02:02（本人の決め）: 既定を engine（3 つの境を渡さない＝エンジンの既定．0.1.4 と同じく渡さない）．now・L,T,H は env で選べるまま
    _el = (os.environ.get("SYNC_ELASTIC") or "engine").strip().lower()   # 11/29 22:5x: now | engine | L,T,H
    if _el == "engine":
        # 12/29 0.3.0 C22e: prevent Windows 32 GiB RAM elastic ratchet death-spiral (1.05 GiB / 3 s shrunk Sync
        # 19.50 -> 16.90 GiB while free commit was 24+ GiB). Keep RAM_ELASTIC=1 as true <0.35 GiB / 15 s OOM guard
        # with fast recovery >=1.25 GiB; user env/--env always wins.
        _el_defaults = (
            ("STRATA_QL_RAM_ELASTIC_LOW_GIB", "0.35"),
            ("STRATA_QL_RAM_ELASTIC_LOW_S", "15"),
            ("STRATA_QL_RAM_ELASTIC_TARGET_GIB", "0.65"),
            ("STRATA_QL_RAM_ELASTIC_HIGH_GIB", "1.25"),
        )
        for _ek, _ev_def in _el_defaults:
            if os.environ.get(_ek) is None:
                env.setdefault(_ek, _ev_def)
        if os.environ.get("STRATA_RESIDENT_HEADROOM_GIB") is None:
            env.pop("STRATA_RESIDENT_HEADROOM_GIB", None)
    elif _el != "now" and _el.count(",") == 2:
        _l, _t, _h = _el.split(",")
        env.update({"STRATA_QL_RAM_ELASTIC_LOW_GIB": _l, "STRATA_QL_RAM_ELASTIC_TARGET_GIB": _t, "STRATA_QL_RAM_ELASTIC_HIGH_GIB": _h})
    else:
        env.update(elastic_env())
    if False: env.update(elastic_env())   # 11/28（案 1）: ELASTIC の 3 つの境を RAM の量から（利用者の --env はこの後で上書きする）
    if pick.get("slow_drive"):     # 11/27 エンジン 3（m1127-stab-hddwatch）: HDD・USB の置き場は，最初の長い頼みの見張りを 600 秒に（利用者の値が先）
        env.setdefault("STRATA_WATCHDOG_FIRST_S", str(WATCHDOG_FIRST_S_SLOW))
    # 11/30（管理の決め 03:06 の 3）: CPU の専門家の pool の 1 つの束の腕（onephase_arm）．利用者の --env・起動の道具の環境の明示が先
    _ps = pool_state()
    _eid = _engine_id(engine or ENGINE)
    _one_explicit = (os.environ.get(ONEPHASE_ENV) is not None or any(str(kv).split("=", 1)[0] == ONEPHASE_ENV for kv in (extra_env or [])))
    pick["onephase_arm"] = None if _one_explicit else onephase_arm(_ps, _eid)
    if pick["onephase_arm"]:
        env[ONEPHASE_ENV] = "0" if pick["onephase_arm"] == "up" else "1"
    # 11/27（4）: 混在 CPU の CPU の人数の腕（pool_arm）．利用者の --pool-workers・--pool-affinity と coexist が先．
    # 11/30: 1 つの束の腕を測っている間（決まる前）は待つ（2 つの測りを混ぜない）
    if not pick.get("coexist") and "--pool-workers" not in args and "--pool-affinity" not in args and \
            (_one_explicit or onephase_decided(_ps, _eid)):
        _arm = pool_arm(_ps, _eid)
        pick["pool_arm"] = _arm
        if _arm == "all":
            setarg("--pool-affinity", "all")
    if pick.get("coexist"):        # 11/27 エンジン 3（m1127-use-coexist-prio）: 優先度を下げ，CPU の計算を減らす（利用者の --env・引数が先）
        env["STRATA_QL_PRIO_CPU"] = "normal"    # AUTO_ENV の above の代わりに通常（確認箱 m1127-use-coexist-prio の案「CPU の優先度を通常に」．どの版のエンジンも normal は何もしない＝通常）
        env.setdefault("STRATA_QL_PRIO_GPU", "below")
        if pick["coexist"].get("workers") and "--pool-workers" not in args:
            setarg("--pool-workers", str(pick["coexist"]["workers"]))
    # 11/20 0.1.3: 自動の調整（STRATA_QL_PCIE_AUTO）が落ち着いた割合をホストの run に覚え，次の起動はそこから始める
    # （エンジンが pack・GPU・pcie-mode などのキーで照らし合わせる．古いエンジンはこの変数を読まないだけ）
    env.setdefault("STRATA_QL_PCIE_AUTO_STATE", H.path("run", "pcie-share.json"))
    # 11/30（管理の決め 03:06 の 1．エンジン 1）: 密な積の MMVQ の起動時の選びをホストの run に残し，同じ鍵（GPU・driver・exe・形）なら測らずに読む
    # （1.3〜1.7 秒を省く）．上の PCIE_AUTO_STATE と同じ形．利用者の --env（この後）と起動の道具の環境の明示が勝つ
    if "STRATA_MMVQ_TUNE_CACHE" not in os.environ:
        env.setdefault("STRATA_MMVQ_TUNE_CACHE", H.path("run", "mmvq-tune.txt"))
    if _buffered and float(pick.get("conv_cache_extra_gib") or 0) > 0:   # 11/18 E1: 会話の預け置きの分のコミットをエンジンに残させる
        try:
            _hr = float(env.get("STRATA_RESIDENT_HEADROOM_GIB") or 2)
        except ValueError:
            _hr = 2.0
        env["STRATA_RESIDENT_HEADROOM_GIB"] = f"{_hr + float(pick['conv_cache_extra_gib']):g}"
        if isinstance(pick.get("limits"), dict):
            pick["limits"]["conv_cache_extra_gib"] = float(pick["conv_cache_extra_gib"])
    if _buffered:   # 11/18 E1: ひな形の STRATA_QL_KEEP_UNBUFFERED=1（起動後も experts.v2.bin をマッピングし直さない）が
        env["STRATA_QL_KEEP_UNBUFFERED"] = "0"   # UNBUFFERED_LOAD=0 より強く効き，ファイルの側が直接読みのままだった（11/18 の測りで確認）
    if c.get("backend") not in ("hip", "vulkan"):
        try:      # 11/18: Pascal（cc 6.x．CUDA 12 のキット）は，答えを変えずに prompt の読みを速くする本家の 2 つの旗を入れる
            import sync_env as _SE2   # （STRATA_PATTN_SM60＝int8 K/V の prompt の注意を 1 本の核で．STRATA_DENSE_F32＝密な投影を cublasSgemm で．どちらも本家が P40 で測った）．
            _g2 = _SE2.check()["gpu"]  # STRATA_QL_GDN_KH_SM6X は Pascal で測っていないので入れない．V100（cc 7.0）は対象外
            if _g2.get("vendor") == "nvidia" and 0 < float(_g2.get("cc") or 0) < 7.0:
                env.setdefault("STRATA_PATTN_SM60", "1")
                env.setdefault("STRATA_DENSE_F32", "1")
        except Exception:
            pass
    if c.get("backend") == "hip":   # 11/19: Radeon（HIP・ROCm）は GPU の処理の順番の競合がある（内蔵 Radeon gfx1036 で返事が全部 0・本番の道は
        # メモリー違反で落ちる．11/19 の Linux メイン機での切り分け）．カーネルを投げた後に終わるまで待つ
        # AMD_SERIALIZE_KERNEL=2 で毎回同じ返事になり，0・落ちが消えた（prefill +4〜5%，decode は下書きの当たりが上がり速くなった）．
        # 直すまでの避け方として既定に．--env AMD_SERIALIZE_KERNEL=0 で外せる
        # 11/19 0.1.2（作者の決め：単体の Radeon の decode にもできる限りの対策をする）: Radeon は PCIe 越しに RAM の専門家を受け取るのが遅い
        # （GitHub の Issue #2 の RX 9070 XT の方: decode の窓 63〜86 ms のうち 42〜64 ms が PCIe の分の待ち，自動の調整が 0.70→0.57→0.45 と
        # 下げ続けていた）．自動の調整（STRATA_QL_PCIE_AUTO，0.199〜1.0）はそのまま働くので，始める値だけ 0.7 から 0.4 に下げる
        # 11/20 0.1.3（本人 OK）: 0.4 は Windows だけ．Linux の RX 7800 XT（GitHub Issue #3）で短い文の decode が 0.1.1 の 90・94 から
        # 54・59 tok/s に落ちた（0.4 から自動の調整が戻りきる前に頼みが終わる見込み）ので，Linux は 0.1.1 と同じ 0.7 から始める
        # 11/26（Gemini のレビュー #8）: 0.4 は dma 方式の PCIe の待ちへの手当てだった．0.1.5 で Windows の Radeon は kernel 方式が
        # 既定（PCIE_MODE_AUTO）になったので，0.4 にするのは dma のとき（設定 pcie_mode dma か雛形のまま）だけ．kernel は Linux と同じ 0.7 から
        _pm0, _ = pcie_mode_for(pick.get("pcie_mode"), c.get("backend"), _kind, shape=shape)
        if os.name == "nt" and (_pm0 or "dma") == "dma" and "--pcie-frac" in args and args[args.index("--pcie-frac") + 1] == "0.7":
            setarg("--pcie-frac", "0.4")
        # 11/19 0.1.2（本人の判断，確認箱）: RAM の専門家の置き場の取り方を起動時に測る STRATA_HIP_ARENA=auto（エンジン d278210e）は，
        # 内蔵 Radeon では Windows・Linux とも古い中身の試験が判定できず切り替わらず，起動が 6〜10 秒延びた．効き目の見込みが立つまで
        # 既定は今までどおりの取り方（coherent）．--env STRATA_HIP_ARENA=auto で試せる
        env.setdefault("STRATA_HIP_ARENA", "coherent")
        if os.name == "nt":
            # 11/19 0.1.2（本人の決定）: Windows の Radeon は別の既定．GitHub の Issue #2 の RX 9070 XT（RDNA4）の方の切り分け:
            # ① VMM（hipMemAddressReserve・hipMemMap）が全部失敗して起動できない（RX 9060 XT の方も同じ）→ STRATA_HIP_VMM=0
            # （専門家の置き場は hipMalloc，K/V は固定の割り当て），② AMD_SERIALIZE_KERNEL=2 では最初の頼みでホストが固まり見張りも
            # 働かない，=0 では層 1 の待ちで時間切れ → STRATA_QL_DMA_GPUFLAG=0（flag B をホストの関数で上げる）で解消．
            # この 3 つで Sync-XS が動いた（相手の実機）．どれも --env で上書きできる
            env.setdefault("AMD_SERIALIZE_KERNEL", "0")
            env.setdefault("STRATA_HIP_VMM", "0")
            # （STRATA_QL_DMA_GPUFLAG=0 は下で NVIDIA と一緒に．ひな形が "1" を持つので setdefault では効かなかった）
        else:
            # C23-HIP-2 (paired with 68d8601 P1-H8 + multi-warp release fences & C23-HIP-2 mapped readers):
            # Enable AMD_SERIALIZE_KERNEL=0 on Linux ONLY when every active GPU's explicitly probed gcnArch
            # (from strata-device --list-devices) is in HIP_SAFE_NO_SERIALIZE_ARCHS. Fail closed to "2" on
            # gfx1036, RDNA2, gfx1103, gfx906, unprobed HIP, or heterogeneous multi-GPU with an unsafe card.
            _extra_map = {}
            for _kv in (extra_env or []):
                if "=" in str(_kv):
                    _ek, _ev2 = str(_kv).split("=", 1)
                    _extra_map[_ek] = _ev2
            _ser_log = None
            if os.environ.get("AMD_SERIALIZE_KERNEL") is not None:
                _ser_log = {"value": os.environ["AMD_SERIALIZE_KERNEL"], "why": "user_os_env"}
            elif "AMD_SERIALIZE_KERNEL" in _extra_map:
                _ser_log = {"value": _extra_map["AMD_SERIALIZE_KERNEL"], "why": "user_extra_env"}
            else:
                _safe_archs = getattr(_SE, "HIP_SAFE_NO_SERIALIZE_ARCHS", frozenset()) if _SE is not None else frozenset()
                _norm_a = getattr(_SE, "_norm_gfx_arch", lambda x: str(x or "").strip().lower().split(":", 1)[0]) if _SE is not None else (lambda x: str(x or "").strip().lower().split(":", 1)[0])
                _by_idx = {int(d["index"]): _norm_a(d.get("arch")) for d in (_hip_devs or []) if d.get("index") is not None}
                _ser_val = "2"
                _ser_why = "unprobed_keep2"
                # Active GPU precedence matching server.py (extra_env/os HIP/ROCR_VISIBLE_DEVICES -> extra_cfg.gpu -> hip_ordinal -> all runnable)
                _vis_src = None
                for _vk in ("HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES"):
                    if _vk in _extra_map and str(_extra_map[_vk]).strip() != "":
                        _vis_src = str(_extra_map[_vk]).strip()
                        break
                if _vis_src is None:
                    for _vk in ("HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES"):
                        if (os.environ.get(_vk) or "").strip() != "":
                            _vis_src = os.environ[_vk].strip()
                            break
                _cfg_gpu = (extra_cfg or {}).get("gpu") if isinstance(extra_cfg, dict) else None
                _explicit_req = None
                if _vis_src is not None:
                    _explicit_req = [p.strip() for p in _vis_src.split(",") if p.strip() != ""]
                elif _cfg_gpu is not None:
                    if isinstance(_cfg_gpu, (list, tuple)):
                        _explicit_req = [str(p).strip() for p in _cfg_gpu if str(p).strip() != ""]
                    elif isinstance(_cfg_gpu, int) and not isinstance(_cfg_gpu, bool):
                        _explicit_req = [str(_cfg_gpu)]
                    elif isinstance(_cfg_gpu, str) and _cfg_gpu.strip() != "":
                        _explicit_req = [p.strip() for p in _cfg_gpu.split(",") if p.strip() != ""]
                if _explicit_req is not None:
                    _req_archs = []
                    _req_ok = bool(_explicit_req) and bool(_by_idx)
                    for _tok in _explicit_req:
                        if _tok.isdigit() and int(_tok) in _by_idx and _by_idx[int(_tok)]:
                            _req_archs.append(_by_idx[int(_tok)])
                        else:
                            _req_ok = False
                            _req_archs.append("unknown")
                    if _req_ok and all(a in _safe_archs for a in _req_archs):
                        _ser_val = "0"
                        _ser_why = f"probed_explicit_safe:{','.join(_req_archs)}"
                    else:
                        _ser_why = f"probed_explicit_keep2:{','.join(_req_archs) or 'empty'}"
                elif c.get("hip_ordinal") is not None:
                    _a = _norm_a(_hip_arch) or _by_idx.get(int(c["hip_ordinal"]), "")
                    if _a and _a in _safe_archs:
                        _ser_val = "0"
                        _ser_why = f"probed_pinned_safe:{_a}"
                    else:
                        _ser_why = f"probed_pinned_keep2:{_a or 'unknown'}"
                elif _hip_devs:
                    _runnable = [_norm_a(d.get("arch")) for d in _hip_devs if not d.get("cannot_run")]
                    if _runnable and all(a and a in _safe_archs for a in _runnable):
                        _ser_val = "0"
                        _ser_why = f"probed_all_runnable_safe:{','.join(_runnable)}"
                    else:
                        _ser_why = f"probed_runnable_keep2:{','.join(a or 'unknown' for a in _runnable) or 'none'}"
                env.setdefault("AMD_SERIALIZE_KERNEL", _ser_val)
                _ser_log = {"value": env.get("AMD_SERIALIZE_KERNEL"), "why": _ser_why}
            if isinstance(pick.get("limits"), dict) and _ser_log is not None:
                pick["limits"]["amd_serialize_kernel"] = _ser_log
    if os.name == "nt" and env.get("STRATA_QL_DMA_GPUFLAG") == "1":
        # 11/19 0.1.2: Windows（WDDM）では，flag B を GPU のカーネルでコピーのストリームに上げる道（--pcie-mode dma ＋ STRATA_QL_DMA_GPUFLAG=1，
        # ひな形の既定）が窓のグラフと待ち合い，最初の頼みで『verify: timed out at layer 1（#267）』→ エンジンが止まる PC がある
        # （GitHub の Issue #2 の RTX 4060・RTX 4070・RX 9070 XT，X の RTX 4070 Ti．4070 Ti の方と RX 9070 XT の方が =0 で直ることを実機で確かめた．
        # 係 R2 の読み: verify.cpp 3929 の raise_flagB）．=0 は flag B をホストで上げる．この PC（RTX 3080）の dchat（Sync-XS・R4・6 本）では
        # 90.7 → 90.3 tok/s で差は揺れの範囲．Linux は今のまま．--env STRATA_QL_DMA_GPUFLAG=1 で前に戻せる
        env["STRATA_QL_DMA_GPUFLAG"] = "0"
    # 11/23 0.1.5（本人の決定）: Windows の NVIDIA は，PCIe の写しと旗 B を DMA の糸から出す（STRATA_QL_DMA_THREAD0．エンジンは
    # GPUFLAG=0 のときだけ効かせる．返事は同じで 1 窓 −3.5%，エンジン 2 の ho0115）．Radeon は HIP での確かめが済むまで入れない．
    # Linux は GPUFLAG=1 なので入れない．--env STRATA_QL_DMA_THREAD0=0 で切れる
    if os.name == "nt" and c.get("backend") not in ("hip", "vulkan"):
        env.setdefault("STRATA_QL_DMA_THREAD0", "1")
        env.setdefault("STRATA_QL_FLAGB_EVENT", "1")
    # 11/22 0.1.5 候補（本人の決定．GitHub Issue #2）: PCIe の受け渡しの方式．Vulkan は PCIe mode を使わない（下で --pcie-mode / --pcie-frac を外す）
    if c.get("backend") != "vulkan":
        _pm, _pm_why = pcie_mode_for(pick.get("pcie_mode"), c.get("backend"), _kind, shape=shape)
        if _pm:
            setarg("--pcie-mode", _pm)
        if isinstance(pick.get("limits"), dict):
            pick["limits"]["pcie_mode"] = {"mode": args[args.index("--pcie-mode") + 1] if "--pcie-mode" in args else "auto", "why": _pm_why}
    # 12/08 エンジン 3（0.2.0 Phase 1）: Melc-L の MTP の起動に下書きの長さの自動の試し（SPEC_AUTO_PROBE の表）．Vulkan は既定に任せる
    if _mtp_on and c.get("backend") != "vulkan" and SPEC_AUTO_PROBE.get(shape):
        for _k, _v in (("STRATA_SPEC_AUTO_PROBE", "1"), ("STRATA_SPEC_AUTO_KCAL", SPEC_AUTO_KCAL), ("STRATA_SPEC_AUTO_LIVE", "1")):
            if os.environ.get(_k) is None:
                env.setdefault(_k, _v)
    if c.get("backend") not in ("hip", "vulkan"):
        if shape == "q4_lite" and os.environ.get("STRATA_VERIFY_DEVICE_PLAN") is None:
            env.setdefault("STRATA_VERIFY_DEVICE_PLAN", "1")
        elif shape is None and os.environ.get("STRATA_QL_RAM_RING") is None:
            env.setdefault("STRATA_QL_RAM_RING", "1")
        # 12/30 0.3.0 C22h P1: enable exact probabilistic draft acceptance on Sync (CUDA, T>=0.85) — verified +5.8% at T=1.0
        # while protecting T<=0.7 and keeping Melc at argmax (faster on 8.5ms window + W22_COPY chains). User env / --env wins.
        if _mtp_on and shape is None:
            for _k, _v in (("STRATA_SPEC_PROB", "1"), ("STRATA_SPEC_PROB_GATE", "top"), ("STRATA_SPEC_MIN_TEMP", "0.85")):
                if os.environ.get(_k) is None:
                    env.setdefault(_k, _v)
    # 12/29 0.3.0 C22e: prevent legacy pack dense_nq.txt from overwriting Mix4/FITQ2-v200 trunk dense matrices (+72 nodes, +33 MiB, +1.3ms/w)
    _ndg = args[args.index("--native-dense-gguf") + 1] if "--native-dense-gguf" in args and args.index("--native-dense-gguf") + 1 < len(args) else ""
    _nat = args[args.index("--native") + 1] if "--native" in args and args.index("--native") + 1 < len(args) else ""
    if shape not in M5N_SHAPES and (
        "mix4" in _ndg.lower() or "mix4" in _nat.lower()
        or pick.get("pack_format") == "fitq2-v200" or pick.get("codec_version") == "fitq2-v200"
    ) and os.environ.get("STRATA_QL_DENSE_NQ") is None:
        env.setdefault("STRATA_QL_DENSE_NQ", "0")
    # 12/12 エンジン 3: Linux CUDA のみ STRATA_AUX_CPUS=auto
    if not H.OS.IS_WIN and c.get("backend") not in ("hip", "vulkan") and str(_kind or H.engine_kind() or "").startswith("cuda") \
            and os.environ.get("STRATA_AUX_CPUS") is None:
        env.setdefault("STRATA_AUX_CPUS", "auto")
    if pick.get("launch_args"):
        _la = [str(x) for x in pick["launch_args"]]
        _i = 0
        while _i < len(_la):
            _k = _la[_i]
            if _k.startswith("--") and _i + 1 < len(_la) and not _la[_i + 1].startswith("--"):
                setarg(_k, _la[_i + 1])
                _i += 2
            else:
                if _k not in args:
                    args.append(_k)
                _i += 1
    if pick.get("launch_env"):
        for _lk, _lv in pick["launch_env"].items():
            if os.environ.get(_lk) is None:
                env[str(_lk)] = str(_lv)
    if (pick or {}).get("shape") in M5N_SHAPES:
        # 0.3.0 (Patch Set 27): 5-tier NVMe-first family shared_dir + capability-gated --shared-dir wiring
        _md = H._models_dir() if hasattr(H, "_models_dir") else ""
        _fam_id = pick.get("family") or "balt-v2"
        _fam_sd_rel = (H.family_shared_dirs().get(_fam_id) if hasattr(H, "family_shared_dirs") else None) or f"{_fam_id}-shared"
        _md_shared = os.path.join(_md, _fam_sd_rel) if _md else ""
        _sib_shared = os.path.join(os.path.dirname(os.path.abspath(pick["dir"])), _fam_sd_rel)
        _md_balt = os.path.join(_md, "balt-m") if _md else ""
        _extra_keys = {str(kv).split("=", 1)[0] for kv in (extra_env or [])}
        # 0) Resolve m5n shared directory (Tier 1 env -> Tier 3/4/5 sp['shared_dir'] -> models_dir/<fam_sd> -> pack-sibling <fam_sd>).
        #    For non-self_contained packs (e.g. balt-v2-m), prefer a directory that actually holds m5n-trunk-v2.gguf / m5n-trunk.gguf
        #    so a partial NVMe balt-v2-shared (with only dflash2/vision) never shadows a fallback dir holding m5n-trunk-v2.gguf!
        _m5n_sd = None
        _env_sd = (os.environ.get("STRATA_M5N_SHARED_DIR") or "").strip()
        if _env_sd and os.path.isdir(_env_sd):
            _m5n_sd = os.path.normpath(_env_sd)
        else:
            _pk_norm = os.path.normcase(os.path.abspath(pick["dir"]))
            _sd_cands = []
            for _sd_cand in ((sp or {}).get("shared_dir"), _md_shared, _sib_shared):
                if not _sd_cand or not os.path.isdir(str(_sd_cand)):
                    continue
                if os.path.normcase(os.path.abspath(str(_sd_cand))) == _pk_norm:
                    continue
                _sd_norm = os.path.normpath(str(_sd_cand))
                if not any(os.path.normcase(os.path.abspath(x)) == os.path.normcase(os.path.abspath(_sd_norm)) for x in _sd_cands):
                    _sd_cands.append(_sd_norm)
            if not pick.get("self_contained"):
                for _sd_cand in _sd_cands:
                    if any(os.path.isfile(os.path.join(_sd_cand, tn)) for tn in ("m5n-trunk-v2.gguf", "m5n-trunk.gguf")):
                        _m5n_sd = _sd_cand
                        break
            if _m5n_sd is None:
                for _sd_cand in _sd_cands:
                    _has_m5n_asset = any(
                        os.path.exists(os.path.join(_sd_cand, nm))
                        for nm in (
                            "m5n-trunk-v2.gguf", "m5n-trunk.gguf", "mtp", "tokenizer",
                            "balt-dflash2-q4q8.df2p", "NemoChonk-Nano-95B-A7B-DMTP5.strata",
                            "draft_vocab_m5n_65024_ja3x.bin",
                        )
                    )
                    if not pick.get("self_contained") or _has_m5n_asset:
                        _m5n_sd = _sd_cand
                        break
        if _m5n_sd:
            _sd_exe_ok = True
            if engine and os.path.isfile(str(engine)):
                try:
                    with open(str(engine), "rb") as _ef_sd:
                        _sd_exe_ok = b"--shared-dir" in _ef_sd.read()
                except OSError:
                    _sd_exe_ok = False
            if _sd_exe_ok and "--shared-dir" not in args:
                setarg("--shared-dir", _m5n_sd)
            c["shared_dir"] = _m5n_sd
            _pk_tok = os.path.join(pick["dir"], "tokenizer", "tokenizer.json")
            _sd_tok = os.path.join(_m5n_sd, "tokenizer")
            if not os.path.isfile(_pk_tok) and not c.get("tokenizer") and os.path.isfile(os.path.join(_sd_tok, "tokenizer.json")):
                c["tokenizer"] = _sd_tok
            if "--expert-profile" not in args:
                _sd_prof = os.path.join(_m5n_sd, "expert-profile.bin")
                if os.path.isfile(_sd_prof):
                    setarg("--expert-profile", _sd_prof)
        # 1) --mtp-draft-vocab: pack-local -> shared catalog -> models_dir/balt-v2-shared -> pack-sibling balt-v2-shared -> existing
        _dv_cur = args[args.index("--mtp-draft-vocab") + 1] if "--mtp-draft-vocab" in args[:-1] else None
        _dv_name = os.path.basename(_dv_cur) if _dv_cur else "draft_vocab_m5n_65024_ja3x.bin"
        for _dv_cand in (
            os.path.join(pick["dir"], _dv_name),
            (sp or {}).get("--mtp-draft-vocab"),
            os.path.join(_md_shared, _dv_name) if _md_shared else None,
            os.path.join(_sib_shared, _dv_name),
        ):
            if _dv_cand and os.path.isfile(str(_dv_cand)):
                setarg("--mtp-draft-vocab", str(_dv_cand))
                break
        else:
            # 12/27 エンジン 3: 一覧はファイルの名前だけを持つ．どこにも無ければ旗を外す（無いファイルを渡すとエンジンが起きない．
            # 外せば，下書きは語彙を絞らない＝答えは同じ）
            if _dv_cur and not os.path.isfile(_dv_cur):
                _dv_i = args.index("--mtp-draft-vocab")
                del args[_dv_i:_dv_i + 2]
        # 2) STRATA_M5N_MTP_PROFILE (w8mtp.txt) & STRATA_M5N_PIN_PROFILE (w8pin.txt)
        for _ek, _fname in (("STRATA_M5N_MTP_PROFILE", "w8mtp.txt"), ("STRATA_M5N_PIN_PROFILE", "w8pin.txt")):
            if os.environ.get(_ek) is None and _ek not in _extra_keys:
                for _pcand in (
                    os.path.join(pick["dir"], _fname),
                    os.path.join(_md_balt, _fname) if _md_balt else None,
                    os.path.join(_md_shared, _fname) if _md_shared else None,
                    os.path.join(_m5n_sd, _fname) if _m5n_sd else None,      # 12/27: エンジンに渡す共通の部品のフォルダー（名前が balt-v2-shared でない時）
                ):
                    if _pcand and os.path.isfile(str(_pcand)):
                        env[_ek] = str(_pcand)
                        break
                else:
                    # 12/27 エンジン 3: 上と同じ（無いファイルを渡すとエンジンが "cannot open RAM miss profile" で起きない）
                    if env.get(_ek) and not os.path.isfile(str(env[_ek])):
                        env.pop(_ek, None)
        # 3) dflash2 pack NVMe preference (pack-local -> sp -> models_dir shared -> pack-sibling shared)
        if not c.get("dflash2_pack"):
            for _df_cand in (
                os.path.join(pick["dir"], "balt-dflash2-q4q8.df2p"),
                (sp or {}).get("--dflash2"),
                os.path.join(_m5n_sd, "balt-dflash2-q4q8.df2p") if _m5n_sd else None,
                os.path.join(_md_shared, "balt-dflash2-q4q8.df2p") if _md_shared else None,
                os.path.join(_sib_shared, "balt-dflash2-q4q8.df2p") if _sib_shared else None,
            ):
                if _df_cand and os.path.isfile(str(_df_cand)):
                    c["dflash2_pack"] = str(_df_cand)
                    break
        # 3b) 12/27 エンジン 3: 下書きの DMTP-5．serve とエンジンは pack と共通のフォルダー（--shared-dir）で自分で見つける．そこに無く，同じ
        #     系統のほかの部品の置き場にある時（Balt v1 の pack など）だけ，その道を前からある環境変数 E1_W23_DMTP_PATH で渡す
        #     （前は，見つからない時に開発の PC の F: の決め打ちの道へ落ちていた）
        _dm_name = "NemoChonk-Nano-95B-A7B-DMTP5.strata"
        if (os.environ.get("E1_W23_DMTP_PATH") is None and "E1_W23_DMTP_PATH" not in _extra_keys and not env.get("E1_W23_DMTP_PATH")
                and not any(_d and os.path.isfile(os.path.join(_d, _dm_name)) for _d in (pick["dir"], _m5n_sd))):
            for _d in (_md_shared, _sib_shared, *[_e.get("local_dir") for _e in (H.catalog().get("shared") or []) if _e.get("family") == _fam_id]):
                if _d and os.path.isfile(os.path.join(str(_d), _dm_name)):
                    env["E1_W23_DMTP_PATH"] = os.path.normpath(os.path.join(str(_d), _dm_name))
                    break
            else:
                # どこにも無い PC: E1_W23_DMTP=1 のままだとエンジンが起きない（無いファイルを開こうとして止まる）．標準の下書き（pack の MTP 層か
                # DFlash2）で起こし，理由を起動の記録に残す（main の why）．利用者が自分で 1 にした時は，その指定のまま
                if env.get("E1_W23_DMTP") == "1" and os.environ.get("E1_W23_DMTP") is None and "E1_W23_DMTP" not in _extra_keys:
                    env["E1_W23_DMTP"] = "0"
                    pick["dmtp5_missing"] = True
        # 4) Honor 1M long_context or explicit user context setting on Balt (--ctx) while keeping --kv fp8 + --kv-grow
        if context:
            _ctx_i = int(context)
            _ctx_explicit = (H.settings_raw().get("context") not in (None, "auto")) if hasattr(H, "settings_raw") else False
            if pick.get("long_context") or _ctx_i >= 262144 or _ctx_explicit:
                setarg("--ctx", str(_ctx_i))
        # 5) Adaptive --kv-resident by VRAM & context (Patch Set 12: >=10 GiB 256K->262144, 1M->131072; <10 GiB->65536)
        _eff_ctx = int(args[args.index("--ctx") + 1]) if "--ctx" in args[:-1] else int(context or 262144)
        _vg_kv = None
        _vg_env = (os.environ.get("SYNC_VRAM_GIB") or "").strip()
        if _vg_env:
            try:
                _vg_kv = float(_vg_env) if float(_vg_env) > 0 else None
            except ValueError:
                _vg_kv = None
        if _vg_kv is None:
            for _cand_vg in ((pick or {}).get("vram_gib"), c.get("vram_gib")):
                try:
                    if _cand_vg is not None and float(_cand_vg) > 0:
                        _vg_kv = float(_cand_vg)
                        break
                except (TypeError, ValueError):
                    pass
        if _vg_kv is None:
            try:
                _sv = (H.spec() or {}).get("vram_gib")
                if _sv is not None and float(_sv) > 0:
                    _vg_kv = float(_sv)
            except Exception:
                pass
        _kvr = balt_m5n_kv_resident(_vg_kv, ctx=_eff_ctx, long_context=bool(pick.get("long_context")))
        setarg("--kv-resident", str(_kvr))
        # 6) Enforce --tail-scope token (keeps W22 Copy & MTP Exact active on R7/R4) & --kv-grow
        if "--tail-scope" not in args:
            setarg("--tail-scope", "token")
        if "--kv-grow" not in args:
            args.append("--kv-grow")
        # 6b) 12/30 0.3.0 P0 (Degima-R9700 gfx1201) + 0.3.1 P0-2 (GH #7 RX 9070 XT, K3 audit):
        #  - strata-m5n (`m5n_main.cpp:608-613`) ONLY accepts `--pcie-mode auto|dma`; always normalize `kernel` -> `dma`.
        #  - STRATA_M5N_PIN_STRICT12=1 requires CUDA (HIP rejects with `PIN_STRICT12 requires CUDA`); force "0" on all non-CUDA backends!
        #  - Windows Radeon HIP m5n: guard WDDM boot-prewarm graph timeout (702 / doorbell timeout) with `--graphs 0`
        #    unless user explicitly opts into graphs (`--graphs` / `SYNC_M5N_HIP_WIN_GRAPHS=1`).
        if "--pcie-mode" in args[:-1] and str(args[args.index("--pcie-mode") + 1]).strip().lower() == "kernel":
            setarg("--pcie-mode", "dma")
        if c.get("backend") not in (None, "cuda") and "STRATA_M5N_PIN_STRICT12" not in _extra_keys:
            env["STRATA_M5N_PIN_STRICT12"] = "0"
        if (H.OS.IS_WIN and c.get("backend") == "hip"
                and str(os.environ.get("SYNC_M5N_HIP_WIN_GRAPHS") or "").strip().lower() not in ("1", "true", "yes", "on")):
            # models.dist.json ships ["--graphs", "1"] and E1_W22_GRAPH="1" for Balt-v2-*; always override on Win HIP
            # unless user explicitly opts in via SYNC_M5N_HIP_WIN_GRAPHS=1.
            setarg("--graphs", "0")
            if "E1_W22_GRAPH" not in _extra_keys and os.environ.get("E1_W22_GRAPH") is None:
                env["E1_W22_GRAPH"] = "0"
            if isinstance(pick.get("limits"), dict):
                pick["limits"]["win_hip_m5n_graphs_off"] = True
        # 6c) 0.3.1 P0-1 (@Superkikki_kyo RTX 4060 8 GB + 32 GB RAM Balt-v2-M CUDA speculation):
        #  Cap W22 CUDA graphs from 6 -> 2 on <10 GiB Windows WDDM cards to reduce TDR pressure during speculation
        #  (user --env / os.environ E1_W22_MAX_GRAPHS always wins).
        if H.OS.IS_WIN and c.get("backend") in (None, "cuda") and _vg_kv is not None and 0.0 < _vg_kv < 10.0:
            if "E1_W22_MAX_GRAPHS" not in _extra_keys and os.environ.get("E1_W22_MAX_GRAPHS") is None:
                env.setdefault("E1_W22_MAX_GRAPHS", "2")
            pick["low_vram_balt_win_note"] = True
        # 7) Ensure all E1-D2 verified 0.3.0-beta.3 (Updated) Mega production default envs are present
        #    (respect user os.environ / --env; keep E1_W22_MAX_GRAPHS unset for Win32 default 8)
        for _mk, _mv in (
            ("STRATA_M5N_HITRATE_V1", "1"),
            ("STRATA_M5N_TIER_A_LOAN", "1"),
            ("E1_W23_BALANCE_AUTO", "1"),
            ("E1_W22_BAL_MIN1", "dma"),
            ("STRATA_M5N_PREFETCH_VM", "0"),
            ("E1_W23_DMTP_DCUT", "1.00"),
            ("E1_B3_KV_RESERVE_MIB", "960"),
            ("E1_B3_DMTP_COLD_OPT", "1"),
            ("E1_B3_DMTP_PIN_LRU", "1"),
            ("E1_B3_HITRATE_V2", "1"),
            ("E1_B3_ADAPTIVE_K", "0"),
            ("E1_B3_W22_COND", "0"),
            ("E1_B3_GRAPH_COND", "0"),
            ("E1_B3_GDP_WIDE", "1"),
            ("E1_W23_VRAM_SUPER", "24"),
            ("E1_B3_HOST_MMAP", "1"),
            ("E1_B3_MMAP_PREFETCH", "1"),
            ("E1_B3_MMAP_WARM", "1"),
            ("E1_B3_ELASTIC_KV12", "1"),
            ("E1_B3_TOPK_WIDE", "1"),
            ("E1_B3_IDX_DEC_OPT", "1"),
            ("E1_B3_IDX_DEC_TC", "1"),
            ("E1_W25_DSA_BATCH", "1"),
            ("STRATA_M5N_DSA_PAIR", "1"),
            ("E1_W19_JOIN", "1"),
            ("E1_W21_JOIN_GROUPS", "1"),
            ("E1_W22_JOIN_HITS", "1"),
            ("E1_B3_PAIRED19_COPY", "1"),
            ("E1_B3_DMTP_MQA64", "1"),
            ("E1_B3_DMTP_SINKS", "64"),
        ):
            if _mk not in _extra_keys:
                _ov = os.environ.get(_mk)
                env.setdefault(_mk, str(_ov).strip() if (_ov is not None and str(_ov).strip() != "") else _mv)
        # 8) 0.3.0-beta.4 safe default env flags (harmless no-ops on beta.3 rollback; user env/--env always wins)
        for _mk, _mv in (
            ("E1_B4_IDLE_KEEPWARM", "1"),
            ("E1_B4_SHORT_NO_LOAN", "32"),
            ("E1_B4_KV_SPILL_GATHER", "1"),
            ("E1_B4_KV_SHRINK", "1"),
            ("E1_W23_DMTP_WARM_S2", "64"),
            ("E1_B4_IDX_HIER", "0"),
            ("E1_B4_KV_TIER2", "0"),
        ):
            if _mk not in _extra_keys:
                _ov = os.environ.get(_mk)
                env.setdefault(_mk, str(_ov).strip() if (_ov is not None and str(_ov).strip() != "") else _mv)
        if _eff_ctx >= 65536:
            for _mk, _mv in (
            ("E1_B4_DMTP_CTX_SLOTS", "1280"),
            ("E1_W23_DMTP_WINDOW", "16384"),
            ):
                if _mk not in _extra_keys:
                    _ov = os.environ.get(_mk)
                    env.setdefault(_mk, str(_ov).strip() if (_ov is not None and str(_ov).strip() != "") else _mv)
        else:
            for _mk in ("E1_B4_DMTP_CTX_SLOTS", "E1_W23_DMTP_WINDOW"):
                if _mk not in _extra_keys and os.environ.get(_mk) is None:
                    env.pop(_mk, None)
        # 9) 0.3.0 Patch Set 30: NVML-safe Win32 <=14 GiB VRAM utilization (E1 P0 audit) & <=36 GiB KeepWarm floor.
        #    Runs AFTER launch_args / launch_env (which carry legacy 768/960 defaults) and BEFORE extra_env.
        _extra_map = {str(kv).split("=", 1)[0]: str(kv).partition("=")[2] for kv in (extra_env or [])}
        _res_explicit = bool(pick.get("reserve_explicit")) or (
            hasattr(H, "settings_raw") and H.settings_raw().get("vram_reserve_mib") not in (None, "", "auto")
        )
        if _res_explicit and pick.get("reserve") is not None:
            setarg("--vram-reserve-mib", str(int(pick["reserve"])))
        _gs_exe_ok = _b2c_exe = _b2c_ak_safe = _vk_ak_safe = False
        if engine and os.path.isfile(str(engine)):
            try:
                with open(str(engine), "rb") as _ef_gs:
                    _gs_blob = _ef_gs.read()
                _gs_exe_ok = (b"E1_B55_IDX_GRIDSTRIDE" in _gs_blob and b"E1_B55_DMTP_AUTO_LRU" in _gs_blob)
                _b2c_exe = b"E1_B2C_DMTP_CPU_COLD" in _gs_blob
                _has_c1 = (b"B2C_EXACT_C1" in _gs_blob or b"E1_B2C_EXACT_C1" in _gs_blob)
                _b2c_ak_safe = _b2c_exe and _has_c1
                _vk_ak_safe = (c.get("backend") == "vulkan") and _has_c1
            except OSError:
                _gs_exe_ok = _b2c_exe = _b2c_ak_safe = _vk_ak_safe = False
        if _b2c_exe:
            # 34.2.1 (P0-3 / P1-1): strip Warm-128/adapter/pin-lru on all B2c binaries, and strip DCUT=1.00,
            # CONF_CUT, DMTP_K, W22_COST, and E1_B3_ADAPTIVE_K ONLY when the binary embeds the C1 Exact
            # temp>0 fix marker (B2C_EXACT_C1 / E1_B2C_EXACT_C1) so pre-C1 builds stay at T=2 (DCUT=1.00).
            for _bk in (("E1_W23_DMTP_WARM_S2", "E1_W23_DMTP_ADAPTER", "E1_B3_DMTP_PIN_LRU") +
                        (("E1_W23_DMTP_CONF_CUT", "E1_W23_DMTP_DCUT", "E1_W23_DMTP_K", "E1_W22_COST") if _b2c_ak_safe else ())):
                if _bk not in _extra_keys and os.environ.get(_bk) is None:
                    env.pop(_bk, None)
            if _b2c_ak_safe:
                if "E1_B3_ADAPTIVE_K" not in _extra_keys and os.environ.get("E1_B3_ADAPTIVE_K") is None:
                    env.pop("E1_B3_ADAPTIVE_K", None)
            if (c.get("backend") in (None, "cuda", "hip")
                    and _vg_kv is not None and _vg_kv >= 22.0
                    and "E1_W23_DMTP_WARM_S2" not in _extra_keys
                    and os.environ.get("E1_W23_DMTP_WARM_S2") is None):
                # 12/30 0.3.0 RDNA4/5090/4090 silicon-proven (>20 GiB VRAM): hold all 448 DMTP-5 slots
                # static-warm (0.0 MiB extra VRAM, Cold-0, vram_g=1) so non-AVX-512 CPUs avoid 64+384 LRU thrash.
                env["E1_W23_DMTP_WARM_S2"] = "448"
        elif _vk_ak_safe:
            # 12/30 0.3.0 Option 1 Vulkan Balt: strata-m5n-vulkan embeds B2C_EXACT_C1 + E1_B3_ADAPTIVE_K
            # (without CUDA/HIP-only E1_B2C_DMTP_CPU_COLD). Strip catalog E1_B3_ADAPTIVE_K=0 and
            # DCUT=1.00/CONF_CUT so Balt Vulkan gets FuseSpec Adaptive-K ON cleanly.
            for _bk in ("E1_B3_ADAPTIVE_K", "E1_W23_DMTP_DCUT", "E1_W23_DMTP_CONF_CUT"):
                if _bk not in _extra_keys and os.environ.get(_bk) is None:
                    env.pop(_bk, None)
        if not (_b2c_ak_safe or _vk_ak_safe) and "E1_B55_K2_UNLOCK" not in _extra_keys and os.environ.get("E1_B55_K2_UNLOCK") is None:
            env["E1_B55_K2_UNLOCK"] = "0"   # 34.2.1 (P1-2): every pre-C1 engine (incl. 75a0b8d) guards temp>0 Exact
        _gs_disabled = (
            _extra_map.get("E1_B55_IDX_GRIDSTRIDE") == "0"
            or (os.environ.get("E1_B55_IDX_GRIDSTRIDE") or "").strip() == "0"
        )
        _dmtp_auto_explicit_on = (
            _extra_map.get("E1_B55_DMTP_AUTO_LRU") not in (None, "", "0")
            or (os.environ.get("E1_B55_DMTP_AUTO_LRU") or "").strip() not in ("", "0")
        )
        if H.OS.IS_WIN and _vg_kv is not None and 0.0 < _vg_kv <= 14.0 and _gs_exe_ok and not _gs_disabled:
            # E1 P0 NVML-safe VRAM reclaim (+~600 MiB / ~+280 slots on RTX 3080 12 GiB): keep DMTP at 138 slots
            # (E1_B55_DMTP_AUTO_LRU=0) so m5n_backend_cuda.cpp:747 skips the 1280 MiB floor while KEEPING
            # whole-card NVML free_mid cap active at 768 MiB (NEVER E1_W22_VRAM_RESERVE_MIB=0!).
            if "E1_B55_DMTP_AUTO_LRU" not in _extra_keys:
                _ov_da = os.environ.get("E1_B55_DMTP_AUTO_LRU")
                env["E1_B55_DMTP_AUTO_LRU"] = str(_ov_da).strip() if (_ov_da is not None and str(_ov_da).strip() != "") else "0"
            if not _dmtp_auto_explicit_on:
                # B2c-Margin v1.1 (Patch Set 34.2, Decision #24): respect Balt |m5n adaptive vram-reserve.json
                # only (never Sync/Melc pick["reserve_learned"]); explicit user vram_reserve_mib reaches all 3
                # knobs; unlearned defaults 512 (<=9G) / 768 (9-14G); ease floors 512 / 576 / 640; cap 1280;
                # SYNC_VRAM_LEARN=0 restores legacy B2-b (512/768/832); explicit env =0 always wins.
                _w22_long_ctx = (_eff_ctx >= 524288 or bool(pick.get("long_context")))
                _vram_small = (_vg_kv <= 9.0)
                _vram_learn_on = (os.environ.get("SYNC_VRAM_LEARN", "1").strip() != "0")
                _learned_res = None
                if _vram_learn_on:   # 34.2: Balt's own |m5n learned value only
                    _gpu_nm = pick.get("gpu_name")
                    if not _gpu_nm:
                        try:
                            _gpu_nm = (H.spec() or {}).get("gpu")
                        except Exception:
                            _gpu_nm = None
                    if _gpu_nm:
                        _learned_res = vram_learned(_gpu_nm, m5n=True)
                _m5n_ease_floor = 512 if _vram_small else (640 if _w22_long_ctx else 576)
                if _res_explicit and pick.get("reserve") is not None:
                    _eff_res = int(pick["reserve"])   # 34.2: explicit user setting reaches both engine switches
                elif not _vram_learn_on:
                    _eff_res = 512 if _vram_small else (832 if _w22_long_ctx else 768)
                elif _learned_res is not None and _learned_res > 0:
                    _eff_res = max(_m5n_ease_floor, min(VRAM_LEARN_MAX_M5N_MIB, int(_learned_res)))
                else:
                    _eff_res = 512 if _vram_small else 768
                _vram_res_target = str(_eff_res)
                for _vk in ("E1_B3_KV_RESERVE_MIB", "E1_W22_VRAM_RESERVE_MIB"):
                    if _vk not in _extra_keys:
                        _ov_v = os.environ.get(_vk)
                        env[_vk] = str(_ov_v).strip() if (_ov_v is not None and str(_ov_v).strip() != "") else _vram_res_target
                if not _res_explicit:
                    setarg("--vram-reserve-mib", _vram_res_target)
        elif H.OS.IS_WIN and _vg_kv is not None and _vg_kv > 14.0:
            # B2c-Margin (Patch Set 34.2, Decision #24): on >14 GiB GPUs (16-24+ GiB), propagate explicit
            # user vram_reserve_mib to all 3 knobs, or honor |m5n learned bumps (>768 MiB) without altering
            # unlearned defaults (960/768).
            if _res_explicit and pick.get("reserve") is not None:
                _exp_hi = str(int(pick["reserve"]))
                for _vk in ("E1_B3_KV_RESERVE_MIB", "E1_W22_VRAM_RESERVE_MIB"):
                    if _vk not in _extra_keys:
                        _ov_v = os.environ.get(_vk)
                        env[_vk] = str(_ov_v).strip() if (_ov_v is not None and str(_ov_v).strip() != "") else _exp_hi
            elif os.environ.get("SYNC_VRAM_LEARN", "1").strip() != "0":
                _gn_hi = pick.get("gpu_name")
                if not _gn_hi:
                    try:
                        _gn_hi = (H.spec() or {}).get("gpu")
                    except Exception:
                        _gn_hi = None
                _lr_hi = vram_learned(_gn_hi, m5n=True) if _gn_hi else None
                try:
                    _lr_hi = int(_lr_hi) if _lr_hi is not None else None
                except (TypeError, ValueError):
                    _lr_hi = None
                if _lr_hi is not None and _lr_hi > 768:
                    _hi_res = str(min(VRAM_LEARN_MAX_M5N_MIB, _lr_hi))
                    if "E1_W22_VRAM_RESERVE_MIB" not in _extra_keys:
                        _ov_w = os.environ.get("E1_W22_VRAM_RESERVE_MIB")
                        env["E1_W22_VRAM_RESERVE_MIB"] = str(_ov_w).strip() if (_ov_w is not None and str(_ov_w).strip() != "") else _hi_res
                    if "E1_B3_KV_RESERVE_MIB" not in _extra_keys and os.environ.get("E1_B3_KV_RESERVE_MIB") is None:
                        env["E1_B3_KV_RESERVE_MIB"] = str(max(960, int(_hi_res)))
                    setarg("--vram-reserve-mib", _hi_res)
        # B2c-Margin (Patch Set 34.2): remove forced E1_B4_KEEPWARM_FLOOR_GIB="1.5" on <=36 GiB RAM so engine's
        # mmap_warm_policy_for_host_ram() (1.50G <=36G / 1.75G 36-48G / 2.50G >=48G) governs;
        # explicit os.environ / --env E1_B4_KEEPWARM_FLOOR_GIB still overrides.
        _m5n_ram = None
        _m5n_ram_env = (os.environ.get("SYNC_HOST_RAM_GIB") or "").strip()
        if _m5n_ram_env:
            try:
                _m5n_ram = float(_m5n_ram_env)
            except ValueError:
                _m5n_ram = None
        if _m5n_ram is None:
            _raw_mrt = (pick or {}).get("ram_total_gib")
            if _raw_mrt is not None:
                try:
                    _m5n_ram = float(_raw_mrt)
                except (TypeError, ValueError):
                    _m5n_ram = None
        if _m5n_ram is None:
            try:
                _m5n_ram = float((H.spec() or {}).get("ram_gib") or 0) or None
            except Exception:
                _m5n_ram = None
        if "E1_B4_KEEPWARM_FLOOR_GIB" not in _extra_keys:
            _ov_kw = os.environ.get("E1_B4_KEEPWARM_FLOOR_GIB")
            if _ov_kw is not None and str(_ov_kw).strip() != "":
                env["E1_B4_KEEPWARM_FLOOR_GIB"] = str(_ov_kw).strip()
        if _m5n_ram is not None and 0.0 < _m5n_ram <= 36.0 and "E1_B6_BURST_WARM" not in _extra_keys:
            # Wave 1g Stage A: prevent E1_B6_BURST_WARM=1 (ws_floor=1.0 GiB) Windows WS trim on <=36 GiB hosts;
            # >=48 GiB hosts & Sync/Melc stay untouched, and explicit os.environ / --env override always wins.
            _ov_bw = os.environ.get("E1_B6_BURST_WARM")
            env["E1_B6_BURST_WARM"] = str(_ov_bw).strip() if (_ov_bw is not None and str(_ov_bw).strip() != "") else "0"
        # 10) 0.3.0 Patch Set 32: FITQ v2.0.0 defense-in-depth (omit legacy E1_B3_RELU2_A8=0 & stale Arm-0
        #     E1_W22_CPU_US=24 / E1_W22_KERN_US_PE=5.5 so Wave-1 C++ auto-enables b3_fitq2_relu2_a8_ & 36.0/3.5).
        _is_fitq2_v200 = (str((pick or {}).get("codec_version") or "").strip().lower() == "fitq2-v200")
        if not _is_fitq2_v200 and pick.get("dir"):
            _ne_p = os.path.join(str(pick["dir"]), "native_experts.txt")
            if os.path.isfile(_ne_p):
                try:
                    with open(_ne_p, "r", encoding="utf-8", errors="ignore") as _nef:
                        _is_fitq2_v200 = ("codec fitq2_v200" in _nef.read(512))
                except OSError:
                    pass
        if _is_fitq2_v200:
            for _v2_k, _stale_val in (
                ("E1_B3_RELU2_A8", "0"),
                ("E1_W22_CPU_US", "24"),
                ("E1_W22_KERN_US_PE", "5.5"),
            ):
                if _v2_k in _extra_keys:
                    continue
                _ov_v2 = os.environ.get(_v2_k)
                if _ov_v2 is not None and str(_ov_v2).strip() != "":
                    env[_v2_k] = str(_ov_v2).strip()
                elif env.get(_v2_k) == _stale_val:
                    env.pop(_v2_k, None)
            if _b2c_exe:
                # Patch Set 34.3 + 36 + 40 + 43 + 44 (Arm 3 + exe-b9r2-1227 Iron-Gate + user-approved PF2/PRIO: 14 flags on B2c + fitq2-v200):
                # - E1_B8_EVICT_BACKED="3", E1_B8_PF_RESIDENT="1", E1_B8_SHORT_READ_AUTO="1", 4 unconditional
                #   e2-GO B9 flags (E1_B9_TRUNK_STAGE2="1", E1_B9_SPILL_STAGE="1", E1_B9_SAVE_PIECES="1",
                #   E1_B9_RESTORE_PIECES="1"), plus user-approved E1_B9_PF2_STAGE2="1" & E1_B9_PRIO_NORMAL="1"
                #   on B2c + fitq2-v200 (user --env / os.environ always wins).
                # - E1_B9_PF2_FUSEQ="1" ONLY when E1_B9_PF2_STAGE2 is active (omitted if PF2_STAGE2 is overridden to 0).
                # - E1_B4_ADAPT_RAMP="0" when EVICT_BACKED is active.
                # - E1_B8_EVICT_SAVE="8", E1_B6_WS_CONSERVE="0", E1_B8_LEND_RELEASE="1" ONLY when >=28 GiB RAM and
                #   on_file_gib<=0.0 (WS_CONSERVE="0" & LEND_RELEASE="1" also gated on EVICT_BACKED active).
                # - STRICTLY HELD OFF (never set): E1_B9_SETTLE_TAIL, E1_B8_IDLE_SETTLE, E1_B9_VISION_LOW_MEM_PRIO.
                for _arm3_k, _arm3_v in (
                    ("E1_B8_EVICT_BACKED", "3"),
                    ("E1_B8_PF_RESIDENT", "1"),
                    ("E1_B8_SHORT_READ_AUTO", "1"),
                    ("E1_B9_TRUNK_STAGE2", "1"),
                    ("E1_B9_SPILL_STAGE", "1"),
                    ("E1_B9_SAVE_PIECES", "1"),
                    ("E1_B9_RESTORE_PIECES", "1"),
                    ("E1_B9_PF2_STAGE2", "1"),
                    ("E1_B9_PRIO_NORMAL", "1"),
                ):
                    if _arm3_k not in _extra_keys:
                        _ov_a3 = os.environ.get(_arm3_k)
                        if _ov_a3 is not None and str(_ov_a3).strip() != "":
                            env[_arm3_k] = str(_ov_a3).strip()
                        else:
                            env.setdefault(_arm3_k, _arm3_v)
                _pf2_eff = _extra_map.get("E1_B9_PF2_STAGE2", env.get("E1_B9_PF2_STAGE2"))
                _pf2_active = str(_pf2_eff or "").strip() not in ("", "0")
                if _pf2_active and "E1_B9_PF2_FUSEQ" not in _extra_keys:
                    _ov_fq = os.environ.get("E1_B9_PF2_FUSEQ")
                    if _ov_fq is not None and str(_ov_fq).strip() != "":
                        env["E1_B9_PF2_FUSEQ"] = str(_ov_fq).strip()
                    else:
                        env.setdefault("E1_B9_PF2_FUSEQ", "1")
                _eb_eff = _extra_map.get("E1_B8_EVICT_BACKED", env.get("E1_B8_EVICT_BACKED"))
                _eb_active = str(_eb_eff or "").strip() not in ("", "0")
                if _eb_active and "E1_B4_ADAPT_RAMP" not in _extra_keys:
                    _ov_ar = os.environ.get("E1_B4_ADAPT_RAMP")
                    if _ov_ar is not None and str(_ov_ar).strip() != "":
                        env["E1_B4_ADAPT_RAMP"] = str(_ov_ar).strip()
                    else:
                        env.setdefault("E1_B4_ADAPT_RAMP", "0")
                _on_file_v = float((pick or {}).get("on_file_gib") or 0.0)
                if _m5n_ram is not None and _m5n_ram >= 28.0 and _on_file_v <= 0.0:
                    if "E1_B8_EVICT_SAVE" not in _extra_keys:
                        _ov_es = os.environ.get("E1_B8_EVICT_SAVE")
                        if _ov_es is not None and str(_ov_es).strip() != "":
                            env["E1_B8_EVICT_SAVE"] = str(_ov_es).strip()
                        else:
                            env.setdefault("E1_B8_EVICT_SAVE", "8")
                    if _eb_active:
                        for _lr_k, _lr_v in (("E1_B6_WS_CONSERVE", "0"), ("E1_B8_LEND_RELEASE", "1")):
                            if _lr_k not in _extra_keys:
                                _ov_lr = os.environ.get(_lr_k)
                                if _ov_lr is not None and str(_ov_lr).strip() != "":
                                    env[_lr_k] = str(_ov_lr).strip()
                                else:
                                    env.setdefault(_lr_k, _lr_v)
    else:
        # 0.3.0-beta.4 cross-family Sync/Melc scaffolding (fitq2-qwen-port Split-Arena B1/Warmer/LEND + idle keepwarm;
        # E1_B3_DF2_SINKS intentionally omitted/engine-default 0 until StreamingLLM relative sink re-rotation is validated;
        # harmlessly ignored by legacy 0.2.x strata.exe)
        _sm_extra = {str(kv).split("=", 1)[0] for kv in (extra_env or [])}
        _sm_ram = None
        _sm_ram_env = (os.environ.get("SYNC_HOST_RAM_GIB") or "").strip()
        if _sm_ram_env:
            try:
                _sm_ram = float(_sm_ram_env)
            except ValueError:
                _sm_ram = None
        if _sm_ram is None:
            _raw_rt = (pick or {}).get("ram_total_gib")
            if _raw_rt is not None:
                try:
                    _sm_ram = float(_raw_rt)
                except (TypeError, ValueError):
                    _sm_ram = None
        if _sm_ram is None:
            try:
                _sm_ram = float((H.spec() or {}).get("ram_gib") or 0) or None
            except Exception:
                _sm_ram = None
        # Decision #35 + 0.3.0 C22 Q1: dynamic STRATA_SPLIT_ARENA (0 when commit headroom >= budget + 8 GiB -> 0 SSD fallback; 1 on tight-commit PCs; 0 on HIP)
        _sm_extra_map = {str(kv).split("=", 1)[0]: str(kv).partition("=")[2] for kv in (extra_env or [])}
        _sm_split_off = (_sm_extra_map.get("STRATA_SPLIT_ARENA") == "0" or os.environ.get("STRATA_SPLIT_ARENA") == "0")
        _sm_split_explicit_on = (
            _sm_extra_map.get("STRATA_SPLIT_ARENA") not in (None, "", "0")
            or os.environ.get("STRATA_SPLIT_ARENA") not in (None, "", "0")
        )
        _sm_commit_free = float((pick.get("limits") or {}).get("commit_free_gib") or 0.0)
        _sm_budget = float(pick.get("budget") or 0.0)
        _sm_commit_ok = (_sm_commit_free >= _sm_budget + 8.0)
        if not _sm_split_off and not _sm_split_explicit_on and H.OS.IS_WIN and (_sm_commit_ok or c.get("backend") == "hip"):
            env.setdefault("STRATA_SPLIT_ARENA", "0")
        elif not _sm_split_off and (_sm_split_explicit_on or (H.OS.IS_WIN and c.get("backend") not in ("hip", "vulkan") and _sm_ram is not None and _sm_ram <= 40.0)):
            if "STRATA_SPLIT_ARENA" not in _sm_extra and os.environ.get("STRATA_SPLIT_ARENA") is None:
                env.setdefault("STRATA_SPLIT_ARENA", "1")
            # Override engine-template.json:55 STRATA_QL_KEEP_UNBUFFERED=1 (Trap F) AND line 2192 STRATA_UNBUFFERED_LOAD=1
            # (Patch Set 26.1 Trap F-2) so expert_source.hpp:427 allows Split-Arena RO mmap + KeepWarm/Auto-Rewarm!
            for _ub_k in ("STRATA_QL_KEEP_UNBUFFERED", "STRATA_UNBUFFERED_LOAD"):
                if _ub_k not in _sm_extra:
                    _ub_os = os.environ.get(_ub_k)
                    env[_ub_k] = str(_ub_os).strip() if (_ub_os is not None and str(_ub_os).strip() != "") else "0"
        for _sk, _sv in (
            ("E1_B3_MMAP_WARM", "1"),
            ("E1_B3_MMAP_PREFETCH", "1"),
            ("E1_B4_IDLE_KEEPWARM", "1"),
            ("E1_B4_COLD_RECOVERY", "1"),
            ("E1_B55_AUTO_REWARM", "1"),
            ("E1_B55_KEEPWARM_V2", "1"),
            ("E1_B55_KV_SHRINK_HW", "1"),
            ("E1_B56_COLD_FIX", "1"),
            *(SYNC_FITQ2_ENV if pick.get("codec_version") == "fitq2-v200" else ()),
        ):
            if _sk not in _sm_extra and os.environ.get(_sk) is None:
                env.setdefault(_sk, _sv)
    args = low_vram_config(c, args, env, pick)      # 12/27: 小さい VRAM の型だけ．利用者の --env は下で上書きする
    # 0.3.1 P0-1 (GH #32 / X RTX 5080 / RTX 4060): Windows + CUDA with HAGS OFF (HwSchMode != 2) triggers
    # CUDA error 702 / doorbell timeout / flag B timeout under default CUDA graphs & DMA mode.
    # Auto-apply safe fallback (`--graphs 0` on m5n; `--pcie-mode kernel` on Sync/Melc & kernel-capable m5n)
    # unless user opts out via SYNC_IGNORE_HAGS_OFF=1.
    _hags_off, _hags_m = hags_off_cuda(c.get("backend"), pick.get("_hags_mode"))
    if _hags_off and c.get("backend") != "vulkan" and not is_vulkan_exe(engine):
        _hags_applied = []
        if shape in M5N_SHAPES:
            # strata-m5n accepts auto|dma only (never pass --pcie-mode kernel); --graphs 0 resolves HAGS-off CUDA 702 / doorbell timeout.
            # models.dist.json already puts ["--graphs", "1"] and E1_W22_GRAPH="1" on Balt-v2-*, so always override unconditionally
            # (opt-out is already handled above via SYNC_IGNORE_HAGS_OFF=1 in hags_off_cuda()).
            _hags_extra = {str(kv).split("=", 1)[0] for kv in (extra_env or [])}
            setarg("--graphs", "0")
            if "E1_W22_GRAPH" not in _hags_extra and os.environ.get("E1_W22_GRAPH") is None:
                env["E1_W22_GRAPH"] = "0"
            _hags_applied.append("--graphs 0")
        else:
            if pick.get("pcie_mode") != "dma":
                setarg("--pcie-mode", "kernel")
                _hags_applied.append("--pcie-mode kernel")
                if isinstance(pick.get("limits"), dict):
                    pick["limits"]["pcie_mode"] = {"mode": "kernel", "why": "auto:win-cuda-hags-off"}
        pick["hags_fallback"] = {"mode": _hags_m, "applied": _hags_applied}
        if isinstance(pick.get("limits"), dict):
            pick["limits"]["hags_off_fallback"] = pick["hags_fallback"]
    if c.get("backend") == "vulkan" or is_vulkan_exe(engine):
        # 12/30 0.3.0 Option 1 Vulkan: final sanitize BEFORE user --env overrides so launch_args/template
        # CUDA/HIP quirks (--pcie-frac, --pcie-mode, hardcoded --mtp-max-t 4, AUTO_ENV_CUDA_ONLY/HIP_ONLY)
        # never leak into strata_vulkan / strata-m5n-vulkan (62c6009 auto-applies iGPU --mtp-max-t 2).
        args = _strip_cli_flags(args, VULKAN_DROP_ARGS)
        # 12/31 0.3.0 (Finding #2): Vulkan sync/strata_vulkan(.exe) requires mtp-rt/experts.txt (absent in
        # sync-v2-shared/mtp-rt). Omit --mtp / --mtp-q4 when incompatible while keeping lookup speculation
        # (--spec / --lookup-max-t / --lookup-chain) intact; Melc (has experts.txt) & Balt (m5n) stay unchanged.
        for _mi in range(len(args) - 1):
            if str(args[_mi]) == "--mtp":
                _vk_mtp_val = args[_mi + 1]
                if not _vulkan_mtp_compatible(_vk_mtp_val, shape=shape):
                    args = _strip_cli_flags(args, {"--mtp": 1, "--mtp-q4": 1})
                    if isinstance(pick.get("limits"), dict):
                        pick["limits"]["vulkan_mtp_skipped"] = "missing_experts_txt"
                    print(f"[sync] note: vulkan engine omitted --mtp ({_vk_mtp_val}): experts.txt absent; using lookup speculation", file=sys.stderr)
                break
        # 12/30 0.3.0 P0 (RTX 3080 RC1 gate): Vulkan kVerifyMax=8 — clamp --lookup-max-t (template default 12)
        # and integer --spec (>8) down to 8 so W22_COPY never hits sequential fallback (`native ERR mtp: no window rows bound`).
        for _vk_flag in ("--lookup-max-t", "--spec"):
            for _fi in range(len(args) - 1):
                if str(args[_fi]) == _vk_flag:
                    try:
                        if int(str(args[_fi + 1]).strip()) > 8:
                            args[_fi + 1] = "8"
                    except ValueError:
                        pass
        # 12/31 0.3.0 Live Test #1 (Intel 155U Vulkan P0 #1 & #2):
        #  - strata_vulkan rejects non-0 STRATA_ROUTE_TAIL_SKIP (`only 0 is taken`); force "0" before extra_env overrides.
        #  - strata_vulkan keeps one conversation and requires `--conversation-cache-mib 0` (also safe for strata-m5n-vulkan);
        #    VULKAN_DROP_ARGS above already stripped --conversation-cache-{mib,min-free-mib,slots}.
        args.extend(["--conversation-cache-mib", "0"])
        for _vk_k in AUTO_ENV_VULKAN_STRIP:
            env.pop(_vk_k, None)
        # 0.3.1 P0-2B (GH #7, K3 audit): Strip ALL E1_W16_* / E1_W17_* / E1_W22_* CUDA-only switches (from
        # models.dist.json launch_env, M5N defaults, or inherited host os.environ) so strata-m5n-vulkan never
        # exits rc=2 (`W16 projection switches require CUDA`).
        for _vk_k in [k for k in list(env) if str(k).startswith(("E1_W16_", "E1_W17_", "E1_W22_"))]:
            env.pop(_vk_k, None)
        for _vk_k, _vk_v in os.environ.items():
            if str(_vk_k).startswith(("E1_W16_", "E1_W17_", "E1_W22_")) and str(_vk_v or "").strip() not in ("", "0"):
                env[_vk_k] = "0"
        env["STRATA_ROUTE_TAIL_SKIP"] = "0"
        _vk_dev = (os.environ.get("SYNC_VULKAN_DEVICE") or "").strip()
        if _vk_dev:
            env.setdefault("STRATA_VK_DEVICE", _vk_dev)
            env.setdefault("GGML_VK_VISIBLE_DEVICES", _vk_dev)
    for _gk, _gv in _gd_env.items():
        env[_gk] = _gv
    for kv in extra_env:
        k, _, v = kv.partition("=")
        env[k] = v
    # 0.2.1 #1（12/13 エンジン 3．エンジン 1 の bugs-0201-radeon-e1.md 5 節の b）: 拒否を減らすの 2 本目の方向（STRATA_QL_CVEC2）を
    # HIP のエンジンに渡す時は，STRATA_CVEC_FUSE=0 も渡す．エンジンは gfx12・gfx1151 の既定で CVEC_FUSE=1 を立て，2 本目があると
    # 制御ベクトルの読み込みで断って rc 2 で終わる（RX 9060 XT の 0.2.0 の 12 回の起動）．CVEC_FUSE は答えの変わらない旗で，既定が 0 の
    # GPU では何も変わらないので，GPU の種類（strata-device の arch）を見ずに HIP なら入れる（種類を読めない PC でも止まらないように）．
    # 利用者が --env か起動の道具の環境で CVEC_FUSE を決めた時は，その値のまま
    if c.get("backend") == "hip" and (env.get("STRATA_QL_CVEC2") or os.environ.get("STRATA_QL_CVEC2")) and os.environ.get(CVEC_FUSE_ENV) is None \
            and not any(str(kv).split("=", 1)[0] == CVEC_FUSE_ENV for kv in (extra_env or [])):
        env[CVEC_FUSE_ENV] = "0"
    # 11/22 0.1.5 候補（F．rdna4-9060xt-issue7.md 7.7）: エンジンは PCIe の割合を「pack・GPU・CPU・pcie-mode」のキーで覚え，PCIe を使えるかは
    # キーに無い．STRATA_QL_PCIE_MIXED=0（混合の層＝Sync-XS・S・M の全層で PCIe 分が 0）の起動では旗 B の待ちが 0 なので自動の調整が 1.0 まで上げて
    # 覚え，次の PCIe ありの起動がそこから始まって PCIe の量が 5〜10 倍になった（RX 9060 XT）．PCIe なしの起動の覚えは別のファイルに分ける
    # （覚えの置き場が起動の道具の既定のままのときだけ．--env で置き場を指した人の値は変えない）
    if env.get("STRATA_QL_PCIE_MIXED") == "0" and env.get("STRATA_QL_PCIE_AUTO_STATE") == H.path("run", "pcie-share.json"):
        env["STRATA_QL_PCIE_AUTO_STATE"] = H.path("run", "pcie-share-nopcie.json")
    # 11/22 レビュー L8: F の前の版（0.1.4）の PCIe なしの起動は，覚えを pcie-share.json に書いた（割合 1.0 まで上がった値）．前の起動の設定
    # （auto.json．この後で書き直す）が「PCIe なし・覚えの置き場は既定の pcie-share.json」で，PCIe なしの置き場がまだ無いときだけ，その覚えを
    # PCIe なしの置き場へ 1 回だけ移す．F の入った版の PCIe なしの起動の後（置き場が nopcie）や，--env で置き場を指した人は何もしない
    st, st_np = H.path("run", "pcie-share.json"), H.path("run", "pcie-share-nopcie.json")
    if os.path.exists(st) and not os.path.exists(st_np) and not dry:
        try:
            prev_env = (json.load(open(f"{ROOT}/cfg/auto.json", encoding="utf-8")) or {}).get("env") or {}
            same = lambda x: os.path.normcase(os.path.normpath(x))
            if prev_env.get("STRATA_QL_PCIE_MIXED") == "0" and same(prev_env.get("STRATA_QL_PCIE_AUTO_STATE") or st) == same(st):
                os.replace(st, st_np)
        except Exception:
            pass
    os.makedirs(f"{ROOT}/cfg", exist_ok=True)
    log = os.path.normpath(f"{ROOT}/strata-auto.log")    # 11/16: Windows は「\」，Linux は「/」のまま（前は Linux でも「\」に替えて 1 つのファイル名になっていた）
    c["model_name"] = (pick["id"] if shape else "qwen3.8-flash-next-" + pick["id"])   # API の /v1/models に出る名前を，実際に読み込む pack に合わせる（12/04: Melc は melc-l）
    if shape:
        c["shape"] = shape   # 12/04: 記録（serve は Qwen4 を型の中身で見分ける）
    if pick.get("base_name"):
        c["base_name"] = pick["base_name"]   # 12/05（② の下書き）: 記録．refusal_state がそのモデルの方向の有無を見る
    c["aliases"] = [c["model_name"]] if c.get("aliases") else []   # 11/18 係 A2: ひな形の別名は sync-s 固定だった（XS・M でも /v1/models に sync-s が並んだ）
    # 11/16: 会話の中継の SESSION_DIR と同じ置き場（前は別で，中継が古い控えを消せなかった）．新しい sync_home が無ければ前のまま
    slots = H.effective().get("sessions_dir") or LAY.get("slot_save_path") or os.path.dirname(H.path("engine-sessions", "x"))
    os.makedirs(slots, exist_ok=True)
    if _hyb1m_off and pick.get("kv_resident") and not any(str(kv).split("=", 1)[0] == "STRATA_QL_KV_GROW_RESIDENT" for kv in (extra_env or [])):
        env.pop("STRATA_QL_KV_GROW_RESIDENT", None)   # legacy fallback only when STRATA_QL_KV_HYBRID_1M=0
    c.update(args=args, env=env, exe=engine, log=log, port=PORT, slot_save_path=slots,
             note="起動の道具（launcher/sync_launch.py）が作った設定")
    # 12/31 0.3.0 Live Test #1 (Modern Standby S0ix / iGPU UMA keepawake):
    # Hold ES_CONTINUOUS | ES_SYSTEM_REQUIRED (never ES_DISPLAY_REQUIRED) on Windows while serve.server has
    # the engine loaded so S0ix/DRIPS cannot kill 10+ GiB UMA/VRAM contexts between requests; opt-out via SYNC_PREVENT_SLEEP=0.
    if H.OS.IS_WIN and "prevent_sleep" not in c:
        _ps_env = (os.environ.get("SYNC_PREVENT_SLEEP") or "").strip().lower()
        if _ps_env not in ("0", "false", "off", "no"):
            c["prevent_sleep"] = "always"
    # 11/16 本人の決定: 専門家の並びを各自の PC で学習させる．保存はモデルごとに SYNC_HOME の下（配布物には入らない）．
    # server.py（#477）が，保存した物が同じモデルの形ならそれを読み，そうでなければ --expert-profile（本家の物）を読む
    # 11/16 測りの後: 学習した並びは速くならなかったので既定は off（設定 expert_learning＝on のときだけ学習・保存する）
    if "--expert-profile" in args and (H.effective().get("expert_learning") or "off") == "on":
        c["expert_profile_save"] = learned_profile(pick["id"])
        c["expert_profile_save_every"] = 10
    # 11/16 夜 本人の決定（エンジン 1 の切り分け）: 取り出しの値を送らない依頼（dsh は温度も送らない＝greedy）に，
    # 繰り返しの罰則の既定を入れる．dsh の長い文脈＋greedy＋R4 で名詞の並びが輪に落ちた（同じ文 101 回・思考 51,000 字）のが，
    # repetition 1.05（直前 256）で消え，decode は揺れの内．依頼が自分の値を送れば，そちらが勝つ（server.py sampling_defaults_from_config）
    # モデルごとの強さ（11/16 20:2x: Sync-XS は 1.05 で効ききらず，1.10 を試して決める．決まるまでは全部 1.05）
    REP_PENALTY = {"sync-xs": 1.05, "sync-s": 1.05, "sync-m": 1.05, "sync-l": 1.05}   # 11/30: Sync-L も同じ 1.05
    samp = dict(c.get("sampling") or {})
    samp.setdefault("repetition_penalty", REP_PENALTY.get(pick["id"], 1.05))
    samp.setdefault("penalty_last_n", 256)
    if pick.get("default_min_p") is not None:      # 12/05・12/27: 既定の min_p は一覧の行に書く（依頼が自分の値を送ればそちらが勝つ）
        samp.setdefault("min_p", float(pick["default_min_p"]))
    c["sampling"] = samp
    # 12/02 案 B の 6: R10 の起動は，tail_skip の無い依頼（API を別のソフトから使う時）を R10（0）で走らせる（serve の default_tail_skip）．
    # R4・R7 は書かない（エンジンの起動の順位がそのまま既定．前と同じ設定）．--env で起動の順位を名指しした時も書かない（その値が既定）
    if _tail == 0 and not pick.get("tail_off") and not any(str(kv).split("=", 1)[0] == "STRATA_ROUTE_TAIL_SKIP" for kv in (extra_env or [])):
        c["default_tail_skip"] = 0
    else:
        c.pop("default_tail_skip", None)

    if extra_cfg:
        c.update(extra_cfg)          # 12/07: 言語混在防止の鍵（cli_settings.guard_config）と "once"（記録）
    path = f"{ROOT}/cfg/" + ("dry.json" if dry else "auto.json")
    json.dump(c, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if not dry and HEAD_FILE_PERSIST:
        write_engine_id(engine, c.get("args") or [], c.get("env") or {}, (pick or {}).get("effort_map"))     # 12/19: 深さの表も．12/10 15:5x: 中継の頭の控えを run をまたいで使う鍵（この設定で起きるエンジン）．12/15: env（2 本目の方向）も
    return path, log


def find_edge():
    """Edge の場所: いつもの 2 か所，無ければレジストリの App Paths"""
    pf = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles")]   # 11/15 夜: ドライブの道のりを書かない
    for edge in [os.path.join(x, "Microsoft", "Edge", "Application", "msedge.exe") for x in pf if x]:
        if os.path.exists(edge):
            return edge
    try:
        import winreg
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe") as k:
                    p = winreg.QueryValue(k, None)
                    if p and os.path.exists(p.strip('"')):
                        return p.strip('"')
            except OSError:
                pass
    except ImportError:
        pass
    return None


def gui_window(focus=False):
    """会話の画面の窓（題名が dsh のブラウザーの窓）が開いていれば True．focus なら最小化を戻して前に出す（gui_window.ps1）"""
    if not H.OS.IS_WIN:
        return False        # 11/16 S2: Linux では窓を探さない（開くたびに既定のブラウザーへ渡す）
    cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(HERE, "gui_window.ps1")]
    if focus:
        cmd.append("-Focus")
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=60, creationflags=0x08000000).stdout.decode("utf-8", "replace")
    except Exception:
        return False
    return out.strip().startswith("found")


def open_gui(dry=False, url=None):
    url = url or f"http://127.0.0.1:{H.effective()['relay_port']}/m/"      # 11/18 W12: 番号は設定から（前は 3081 固定）
    """会話の画面を開く．11/15 の直し: もう開いていれば前に出すだけ（二重に開かない），Edge を App Paths でも探す，
    Edge が無ければ既定のブラウザー．Edge はいつものプロファイル（ふだんのタブと同じログインのクッキーを使う）の独立した窓（--app）．
    返すのは何をしたかの 1 行．dry: 開かずに，何をするかだけ返す"""
    if gui_window(focus=not dry):
        return "会話の画面はもう開いています（前に出しました）" if not dry else "会話の画面はもう開いている（前に出すだけ）"
    edge = find_edge() if H.OS.IS_WIN else None
    if dry:
        return f"Edge の窓で開く（{edge}）" if edge else f"既定のブラウザーで開く（{url}）"
    if edge:
        subprocess.Popen([edge, f"--app={url}", "--window-size=1280,860", "--no-first-run", "--no-default-browser-check"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=0x00000008, close_fds=True)   # DETACHED_PROCESS
        return "会話の画面を Edge の窓で開きました"
    H.OS.open_url(url)
    return "会話の画面を既定のブラウザーで開きました" + ("（Edge が見つかりませんでした）" if H.OS.IS_WIN else "")


LOGIN_HINT = ("  ログインを求められたら: dsh の黒い窓の http://127.0.0.1:3080/?token=… の頭を http://127.0.0.1:3081 に替えて，"
              "Edge のふつうのタブで 1 回開く（30 日もつ．同じ Edge の窓にも効く）")


# 12/18 エンジン 3（Balt-M．本人 12/18 09:44：考えの「切」は選べない．serve は切を 400 で断る）: 一覧の行の efforts に切（none・off）の無い
# モデルでは，起動の道具の温め（warm と頭の温め）の「切」を low に替える．efforts の無い行（Sync・Melc-L）は今のまま（同じ物を返す）
OFF_EFFORTS = ("none", "off")


def think_off_ok(pick):
    effs = (pick or {}).get("efforts")
    return not effs or any(e in effs for e in OFF_EFFORTS)


def without_think_off(body, pick):
    if body is None or think_off_ok(pick):
        return body
    b = dict(body)
    if b.get("reasoning_effort") in OFF_EFFORTS or b.get("reasoning_effort") is False:
        b["reasoning_effort"] = "low"
    ctk = b.get("chat_template_kwargs")
    if isinstance(ctk, dict):
        ctk = dict(ctk)
        if "enable_thinking" in ctk and not ctk["enable_thinking"]:
            del ctk["enable_thinking"]
            b.setdefault("reasoning_effort", "low")
        if ctk.get("reasoning_effort") in OFF_EFFORTS:
            ctk["reasoning_effort"] = "low"
        b["chat_template_kwargs"] = ctk
    return b


def _proxy_json(proxy_port, endpoint, method="GET", body=None, timeout=3.0):
    """0.3.1 P1-10: Best-effort JSON call to local session-proxy. Returns dict or None on error/404."""
    if not proxy_port:
        return None
    try:
        data = body if (body is None or isinstance(body, (bytes, bytearray))) else json.dumps(body).encode("utf-8")
        hdr = {"Content-Type": "application/json"} if data is not None and len(data) > 0 else {}
        req = urllib.request.Request(f"http://127.0.0.1:{int(proxy_port)}{endpoint}", data=data, headers=hdr, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            return json.loads(raw) if raw.strip() else {}
    except Exception:
        return None


def _proxy_busy_or_live(proxy_port):
    """0.3.1 P1-10: Check whether session-proxy is already serving/queuing a real conversation or holds a live
    conversation on the current engine run. Returns (should_skip, reason, status_dict_or_none)."""
    st = _proxy_json(proxy_port, "/proxy/status", timeout=3.0)
    if st is None:
        return False, "no-proxy", None
    if st.get("busy") or int(st.get("queue") or 0) > 0:
        return True, "proxy-busy", st
    if st.get("live_this_run"):
        return True, "live-this-run", st
    cur = _proxy_json(proxy_port, "/proxy/current", timeout=2.0)
    if isinstance(cur, dict) and (cur.get("chat") or (cur.get("waiting") or [])):
        return True, "proxy-active-chat", st
    return False, "idle", st


def warm(R, key="", pick=None, proxy_port=None):
    """0.3.1 P1-10: Startup warm-up coordinated with session-proxy so warm() NEVER bypasses proxy and clobbers
    a live user conversation (e.g. 315K-tok KV cache wipe on restart).
    Returns True if warm-up ran, False if failed or safely skipped because a real conversation is active/live."""
    body = {"model": "strata", "stream": False, "max_tokens": 48, "temperature": 0.7, "reasoning_effort": "none",
            "chat_template_kwargs": {"enable_thinking": False}, "strata_tune": {"tail_skip": H.engine_tail(R)},
            "strata_checkpoint": False,   # 11/18 夕: 1 回きり＝会話の預け置きに入れない（実測で 1 つ 236 MB を取っていた）
            "messages": [{"role": "user", "content": "こんにちは．準備はできましたか？"}]}
    body = without_think_off(body, pick)            # 12/18: Balt-M の温めは low で（切は 400）
    hdr = {"Content-Type": "application/json"}
    if key:
        hdr["Authorization"] = "Bearer " + key
    target_url = f"http://127.0.0.1:{PORT}/v1/chat/completions"
    if proxy_port and listening(proxy_port):
        skip, why, st = _proxy_busy_or_live(proxy_port)
        if skip:
            quiet(f"  （起動ウォームアップをスキップしました: {why}）")
            return False
        # Lane B v0.3.1 coordination contract: when session-proxy advertises `startup_warm: true`,
        # route startup warm-up THROUGH session-proxy synchronously with `x-sync-warm-kind: startup`
        # so proxy serializes/skips atomically against incoming user traffic.
        if st and st.get("startup_warm"):
            target_url = f"http://127.0.0.1:{int(proxy_port)}/v1/chat/completions"
            hdr["x-sync-warm"] = "1"
            hdr["x-sync-warm-kind"] = "startup"
            hdr["x-sync-warm-sync"] = "1"
    req = urllib.request.Request(target_url, data=json.dumps(body).encode(), headers=hdr)
    try:
        raw = urllib.request.urlopen(req, timeout=300).read()
        try:
            j = json.loads(raw.decode("utf-8", "replace"))
            if isinstance(j, dict) and j.get("skipped"):
                return False
        except Exception:
            pass
        return True
    except Exception:
        return False


# 12/10 15:5x エンジン 3（管理 15:5x の 1．作者の決め 15:3x：起動の道具とハーネス側の変更だけで行う）: 中継の頭の控え（head-*.bin）を run をまたいで
# 使うための，エンジンの鍵．エンジン 1 15:44（F1）: restore はモデルのファイル・--kv・--max-context・--kv-resident などを照らすが，エンジンの版と
# tail skip は照らさない．なので鍵は エンジンの版（16:2x E2 中 1: 入れた先は state.json の engine-<種類>・engine の版，作者の PC は bin の全部の
# ファイルの sha）＋--kv・--max-context・--kv-resident・長い文脈の型＋GPU の名前（E2 低 2）．make_config が auto.json を
# 書くたびに run\head-engine-id.txt に書く（中継はファイルが変わるたびに読む．中継は起こし直さないまま，エンジンやモデルが替わる事がある）．
# bin の sha は（名前・大きさ・時刻・ctime・inode）が全部同じなら run\engine-sha.json の物を使う．HEAD_FILE_PERSIST=0: 書かない（中継も今のまま）．
HEAD_FILE_PERSIST = os.environ.get("HEAD_FILE_PERSIST") != "0"


def _bin_files_sig(bindir):
    """エンジンの bin の全部のファイルの（名前・大きさ・時刻・ctime・inode）．使い回しの照らし（E2 16:06 中 1: zip の時刻は全部 2026-01-01 なので，
    大きさと時刻だけでは同じ大きさの入れ替えを見落とす．展開や置き換えで ctime か inode が替わる）"""
    out = []
    for n in sorted(os.listdir(bindir)):
        p = os.path.join(bindir, n)
        if os.path.isfile(p):
            st = os.stat(p)
            out.append([n, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino])
    return out


def _engine_version_key(engine):
    """エンジンの版の鍵（E2 16:06 中 1）．入れた先: <入れた先>\\state\\state.json の components の engine-<種類>（exe の 2 つ上のフォルダーの名前）と
    engine（serve）の version（files_sha256 があれば頭 16 も）．組みの道具は同じ版の名前で中身の違う物を断る（refusal_guard.py）．
    入れた先でない（作者の PC）か記録に無い時: bin の全部のファイルの sha256（run\\engine-sha.json に _bin_files_sig と残し，同じなら読み直さない）．
    分からなければ空"""
    import hashlib
    exe = engine or ENGINE
    bindir = os.path.dirname(os.path.abspath(exe))
    comp = os.path.basename(os.path.dirname(bindir))
    try:
        if H.LAYOUT.get("kind") == "installed":
            st = json.load(open(os.path.join(os.path.dirname(H.APP), "state", "state.json"), encoding="utf-8-sig"))
            comps = st.get("components") or {}
            c, e = comps.get(comp) or {}, comps.get("engine") or {}
            if c.get("version"):
                # 12/26 エンジン 3（管理 21:47）: 試しの昇格（staged）の state.json は files_sha256 を持たず sha256（exe）だけ．前は版の名前だけの
                # 鍵になり，同じ「0.3.0」のまま中身を替えた昇格の後も，前の控えを使える物と見ていた（12/26 21:16 の初回の全読み）
                fsha = c.get("files_sha256") or c.get("sha256")
                fpart = ""
                if fsha:
                    fpart = ":" + hashlib.sha256(json.dumps(fsha, sort_keys=True).encode("utf-8")).hexdigest()[:16]
                return f"{comp}={c['version']}{fpart}" + (f" engine={e['version']}" if e.get("version") else "")
    except Exception:
        pass
    try:
        sig = _bin_files_sig(bindir)
        if not sig:
            return ""
        f = f"{ROOT}/engine-sha.json"
        try:
            old = json.load(open(f, encoding="utf-8"))
            if old.get("bindir") == os.path.normcase(bindir) and old.get("sig") == sig and old.get("sha16"):
                return "bin=" + old["sha16"]
        except Exception:
            pass
        h = hashlib.sha256()
        for n, *_ in sig:
            h.update(n.encode("utf-8") + b"\0")
            with open(os.path.join(bindir, n), "rb") as fh:
                for b in iter(lambda: fh.read(8 << 20), b""):
                    h.update(b)
        sha16 = h.hexdigest()[:16]
        os.makedirs(ROOT, exist_ok=True)
        json.dump({"bindir": os.path.normcase(bindir), "sig": sig, "sha16": sha16}, open(f, "w", encoding="utf-8"))
        return "bin=" + sha16
    except Exception:
        return ""


def _gpu_key():
    """GPU の名前（E2 16:06 低 2: 同じ exe でも GPU の世代で道が替わりうる．家を別の PC に写した時の保険）．sync_home.spec の gpu．無ければ -"""
    try:
        g = H.spec().get("gpu") or ""
    except Exception:
        g = ""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(g)).strip("_")[:48] or "-"


def _cvec_key(args, env=None):
    """12/15（draft-cvec-cache-1215 の a．エンジン 3．作者の決め 15:4x，管理 15:52）: 制御ベクトル（拒否を減らす）の鍵．エンジンの
    会話の控えの照合（generate.cpp の config fingerprint）は読み込んだ方向（中身・倍率・層の範囲・掛け方）を含むので，入と切では控えが合わず，
    中継が断られた控えを消していた．中継はこの鍵ごとに控えを残し，鍵の合う物だけを戻す．切は 0．入は，--control-vector* と --cvec-* の
    引数，方向のファイルの中身（64 MiB を超える時は大きさと時刻），2 本目（STRATA_QL_CVEC2）の道と中身の sha256 の頭 12（道は鍵に残さない）"""
    import hashlib
    args = [str(x) for x in (args or [])]
    if not any(a.startswith("--control-vector") for a in args):
        return "0"

    def sig(p):
        for q in (p, p.rpartition(":")[0]):      # --control-vector-scaled は「<道>:<倍率>」
            try:
                if q and os.path.isfile(q):
                    st = os.stat(q)
                    if st.st_size > 64 << 20:
                        return f"{st.st_size}:{st.st_mtime_ns}"
                    with open(q, "rb") as fh:
                        return hashlib.sha256(fh.read()).hexdigest()
            except OSError:
                pass
        return "-"
    parts, on = [], False
    for a in args:
        if a.startswith("--"):
            on = a.startswith("--control-vector") or a.startswith("--cvec")
            if on:
                parts.append(a)
        elif on:
            parts += [a, sig(a)]
    v2 = (env or {}).get("STRATA_QL_CVEC2") or os.environ.get("STRATA_QL_CVEC2") or ""
    if v2:
        parts += ["STRATA_QL_CVEC2", v2, sig(v2)]
    return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()[:12]


# 12/26 エンジン 3（管理 21:47）: 重みの鍵．エンジンの会話の控えの照らし（m5n_session.cpp の model_sig）は幹・専門家・DMTP-5 のファイルの
# 大きさと先頭・末尾 64 KiB を含む．同じ版の名前のまま幹だけ替えると（out6）控えは断られるのに，前の鍵は変わらなかった．
_WEIGHT_ARGS = ("--pack", "--shared-dir", "--native", "--mtp")
_WEIGHT_MIN = 64 << 20
_WEIGHT_SAMPLE = 64 << 10


def _weights_key(args):
    """重みのファイル（_WEIGHT_ARGS の指すファイルか，フォルダーの中の 64 MiB 以上の物）の名前・大きさ・先頭と末尾 64 KiB の sha256 の頭 12．
    置き場は鍵に入れない（写した先でも同じ）．画像の読み取り（mmproj）と DFlash2（.df2p）は控えに関わらないので外す．
    1 つも無ければ ""（鍵の行は前と同じ）．読めないファイルは大きさまで"""
    import hashlib
    args = [str(x) for x in (args or [])]
    files = {}
    for k in _WEIGHT_ARGS:
        if k not in args or args.index(k) + 1 >= len(args):
            continue
        p = args[args.index(k) + 1]
        try:
            cand = [p] if os.path.isfile(p) else [os.path.join(p, n) for n in os.listdir(p)] if os.path.isdir(p) else []
        except OSError:
            continue
        for q in cand:
            n = os.path.basename(q).lower()
            if "mmproj" in n or n.endswith(".df2p"):
                continue
            try:
                if os.path.isfile(q) and os.path.getsize(q) >= _WEIGHT_MIN:
                    files[os.path.normcase(os.path.realpath(q))] = (n, os.path.getsize(q), q)
            except OSError:
                pass
    if not files:
        return ""
    h = hashlib.sha256()
    for n, size, q in sorted(files.values()):
        h.update(f"{n}\0{size}\0".encode("utf-8"))
        try:
            with open(q, "rb") as fh:
                h.update(fh.read(_WEIGHT_SAMPLE))
                fh.seek(max(0, size - _WEIGHT_SAMPLE))
                h.update(fh.read(_WEIGHT_SAMPLE))
        except OSError:
            h.update(b"?")
    return h.hexdigest()[:12]


def _effort_map_key(effort_map):
    """12/19 エンジン 3（本人 12/19 10:37：モデルごとの思考の強さ）: 一覧の行の effort_map（dsh の深さの id → 送る深さ）の鍵．
    中継の頭の控えと会話の控えは dsh の id で照らすので，表が変わると，同じ id でも読ませる文が変わる（Melc-L の high は前は high，
    今は xhigh）．表をエンジンの鍵に入れて，前の表で読んだ控えを使わせない．表が無い・空なら ""（鍵の行は前と同じ）"""
    import hashlib
    m = {str(k): str(v) for k, v in (effort_map or {}).items()} if isinstance(effort_map, dict) else {}
    return hashlib.sha256(json.dumps(m, sort_keys=True).encode("utf-8")).hexdigest()[:12] if m else ""


def engine_identity(engine, args, env=None, effort_map=None):
    """エンジンの鍵の 1 行（版の鍵・--kv・--max-context・--kv-resident・長い文脈の型・GPU・12/15 制御ベクトル・12/19 深さの表）．版の鍵が分からなければ空"""
    ver = _engine_version_key(engine)
    if not ver:
        return ""
    args = [str(x) for x in (args or [])]
    val = lambda k: args[args.index(k) + 1] if k in args and args.index(k) + 1 < len(args) else "-"
    wt = _weights_key(args)      # 12/26: 重みの鍵．中継は行の頭 400 字を使うので，版のすぐ後に置く
    return (f"{ver}{' wt=' + wt if wt else ''} kv={val('--kv')} ctx={val('--max-context')} kvres={val('--kv-resident')} lc={'1' if '--kv-resident' in args else '0'}"
            f" gpu={_gpu_key()} cv={_cvec_key(args, env)}"      # 12/15（draft-cvec-cache-1215 の a）: cv＝制御ベクトルの鍵（切は 0）
            + (f" em={_effort_map_key(effort_map)}" if _effort_map_key(effort_map) else ""))   # 12/19: em＝深さの表の鍵（表が無ければ付けない）


def write_engine_id(engine, args, env=None, effort_map=None):
    """run\\head-engine-id.txt にエンジンの鍵を 1 行で書く（中身が同じなら書き直さない．書けなくても起動は続ける）"""
    try:
        text = engine_identity(engine, args, env, effort_map)
        if not text:
            return
        f = f"{ROOT}/head-engine-id.txt"
        if os.path.exists(f):
            with open(f, encoding="utf-8") as fh:
                if fh.read() == text + "\n":
                    return
        os.makedirs(ROOT, exist_ok=True)
        tmp = f + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            fh.write(text + "\n")
        os.replace(tmp, f)
    except Exception as _e:
        print(f"[sync] warn: write_engine_id failed: {_e}", file=sys.stderr)


# 12/18 エンジン 3（Balt-M．本人 12/18 09:50：画面の深さは Low・High・Max）: run\effort-map.json に {"model": 名前, "map": 一覧の行の effort_map}
# を書く（中継が dsh の頼み（strata-rN）の深さをこの表で読み替える．Balt-M は medium→high・high→max．Sync・Melc-L は {}）．中身が同じなら
# 書き直さない．書けなくても起動は続ける
def write_effort_map(name):
    try:
        em = next((c.get("effort_map") for c in PACKS if c["name"] == name), None) or {}
        effs = next((c.get("efforts") for c in PACKS if c["name"] == name), None)   # b: the efforts the relay prefetches (dsh ids)
        text = json.dumps({"model": name, "map": em, "efforts": effs}, ensure_ascii=False, sort_keys=True) + "\n"
        f = f"{ROOT}/effort-map.json"
        if os.path.exists(f):
            with open(f, encoding="utf-8") as fh:
                if fh.read() == text:
                    return
        os.makedirs(ROOT, exist_ok=True)
        tmp = f + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.replace(tmp, f)
    except Exception as _e:
        print(f"[sync] warn: write_effort_map failed: {_e}", file=sys.stderr)


def write_head_name(name=None):
    """11/18 W11: run\\head-model-name.txt に「Qwen3.8-Flash-Next <モデルの表示名>」を 1 行で書く（中継が頼みごとに読んで，dsh の頭の
    「strata-rN」をこの名前に替える）．name が None なら models-state\\choice.json の model（前の起動が残した id）から表示名を引く．
    分からなければ書かない（前のファイルのまま）．中身が同じなら書き直さない．書けなくても起動は続ける"""
    try:
        if name is None:
            _cp = H.path("models-state", "choice.json")
            if not os.path.exists(_cp):
                write_effort_map(None)
                return
            with open(_cp, encoding="utf-8") as fh:
                mid = json.load(fh).get("model")
            name = next((c["name"] for c in PACKS if c["id"] == mid), None)
        if not name:
            write_effort_map(None)   # 12/30 0.3.0 E2 P1-4: clear stale run\effort-map.json when model is unknown/rolled back
            return
        # 12/04 エンジン 3（管理の決め 17:27 の D）: 「元のモデル＋pack の名前」．元のモデルは一覧の行の base_name（Melc は
        # "Qwen4-35B-A3B"）．無い行は今までどおり Qwen3.8-Flash-Next
        base = next((c.get("base_name") for c in PACKS if c["name"] == name), None) or "Qwen3.8-Flash-Next"
        write_effort_map(name)                       # 12/18（Balt-M）: 同じモデルの深さの読み替え（中継が読む）
        text = f"{base} {name}\n"
        f = f"{ROOT}/head-model-name.txt"
        if os.path.exists(f):
            with open(f, encoding="utf-8") as fh:
                if fh.read() == text:
                    return
        os.makedirs(ROOT, exist_ok=True)
        tmp = f + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.replace(tmp, f)
    except Exception as _e:
        print(f"[sync] warn: write_head_name failed: {_e}", file=sys.stderr)


def long_context_pick(pick, why, s, pre, co=None, kv_set="auto"):
    """12/04 エンジン 3（長文脈の型．管理の決め 17:27 の E・17:31 の 5〜7）: 設定 long_context が入で，選んだのが形のあるモデル（Melc-L）なら，
    文脈 LC_CONTEXT（100 万トークン）・K/V LC_KV・--kv-resident LC_KV_RESIDENT で起こす．エンジンが起動時に固定する K/V（LC_PINNED_KV_GIB）を
    専門家の RAM の枠から先に引いて，同じモデルで選び直す（choose の keep_free_gib．VRAM の索引の鍵はエンジンが自分で引くので予約は前のまま）．
    s の context・kv_format も替える（make_config と dsh の窓がその値を使う）．入らない時（形の無いモデル・RAM が LC_MIN_RAM_GIB 未満・
    選び直しで同じモデルにならない）は，普通の長さのまま理由を 1 行足す．(pick, why) を返す．pick に long_context=True"""
    if not pick or s.get("long_context") != "on":
        return pick, why

    def refuse(msg, code, **nums):
        # 0.2.1 #5（12/13 エンジン 3．管理 19:31「断った訳を画面と status に出す」）: 断った訳を pick に残す（last.json に入り，
        # sync status・status --json・sync settings get --json＝会話の画面の設定が読む）．前は起動の文の 1 行だけで，--no-gui では
        # 見る所が無かった．画面は code と数から自分の言葉で文を組む（say は端末の文）
        pick["long_context_refused"] = {"code": code, "say": msg, **nums}
        return pick, why + [msg]
    if pick.get("low_vram"):     # 12/27: 索引の鍵だけで VRAM が約 1.25 GiB 要る
        return refuse("長い文脈（100 万トークン）は、この PC の VRAM では使えません。普通の長さで起動します。", "fit")
    if pick.get("shape") not in LC_SHAPES:     # 0.3.0-beta.2: Melc-L (q4_lite) + Balt (m5n)
        return refuse("長い文脈（100 万トークン）は Melc-L・Balt だけです。このモデルは普通の長さで起動します。", "shape")
    ram = float((pre.get("ram") or {}).get("installed_gib") or (pre.get("ram") or {}).get("total_gib") or 0)
    if ram < LC_MIN_RAM_GIB:
        return refuse(f"長い文脈（100 万トークン）には RAM が {LC_MIN_RAM_GIB} GB 以上要ります（この PC は {ram:g} GB）。普通の長さで起動します。",
                      "ram", need_gb=LC_MIN_RAM_GIB, have_gb=ram)
    if pick.get("shape") in M5N_SHAPES:
        # APP-P1-10: Balt (m5n) uses native --kv fp8 + --kv-grow + adaptive --kv-resident (65536 on <16 GiB, 131072 on >=16 GiB).
        # Validate RAM headroom via choose() and deduct BALT_LC_STARTUP_KV_GIB from conv_free_gib just like Melc.
        res = s["vram_reserve_mib"] if s.get("vram_reserve_mib") is not None else int(pick.get("reserve") or 0) or None
        pinned_b = BALT_LC_STARTUP_KV_GIB
        # 0.3.1: Pass BALT_LC_STARTUP_KV_GIB via lc_kv_gib (NOT coexist keep_free_gib!) so Balt --kv-grow
        # (0 B startup host KV until >65K tokens) keeps Patch Set 30 Split-Arena zero-SSD RAM ceiling + B8/B6 fast flags!
        p2, w2 = choose(pre, s.get("preset") or "quality", pick["id"], s.get("ram_max_gib"), res,
                        (co["keep_gib"] if co else 0.0), seat_ctx_kv=(LC_CONTEXT, "fp8"), lc_kv_gib=pinned_b)
        if not p2 or p2.get("id") != pick["id"] or float(p2.get("ram_room_raw_gib", 1.0)) <= 0:
            return refuse("長い文脈（100 万トークン）に要る RAM と VRAM を取れないので、普通の長さで起動します。", "fit")
        if s.get("vram_reserve_mib") is None:
            p2["reserve_explicit"] = bool(pick.get("reserve_explicit"))
        s["context"] = LC_CONTEXT
        p2["long_context"] = True
        if p2.get("conv_free_gib") is not None:
            p2["conv_free_gib"] = round(p2["conv_free_gib"] - pinned_b, 2)
            p2["conv_ram_tight"] = p2["conv_free_gib"] < CONV_RAM_NEED_GIB
        p2["fallback_from"] = pick.get("fallback_from")
        named_before = any(x.startswith("pack は指定どおり") for x in why)
        w2 = [x for x in w2 if named_before or not x.startswith("pack は指定どおり")]
        w2 += [x for x in why if "は使えないので" in x and x not in w2]
        return p2, w2 + [f"長い文脈（100 万トークン）で起動します（Balt 動的 KV、最大 {LC_CONTEXT:,} トークン）。"]
    kv = lc_kv(kv_set)                     # 12/10: 利用者の形，自動なら 23 GiB 以上の NVIDIA は int8，ほかは LC_KV
    auto_int8 = kv == "int8" and (not kv_set or kv_set == "auto")
    # 0.3.0 Step B: Hybrid 1M lazy host-KV startup footprint unless STRATA_QL_KV_HYBRID_1M=0
    res = s["vram_reserve_mib"] if s.get("vram_reserve_mib") is not None else int(pick.get("reserve") or 0) or None
    _hyb1m = (os.environ.get("STRATA_QL_KV_HYBRID_1M") or "").strip() != "0"
    _kv_map = LC_STARTUP_KV_GIB_BY if _hyb1m else LC_PINNED_KV_GIB_BY
    pinned = _kv_map[kv]
    p2, w2 = choose(pre, s.get("preset") or "quality", pick["id"], s.get("ram_max_gib"), res, (co["keep_gib"] if co else 0.0) + pinned,
                    seat_ctx_kv=(LC_CONTEXT, kv))

    def short(p):
        # 0.2.1 #5（12/13 管理 20:22「足してください」．線 28 の守り）: 選び直しで同じ型にならない時に加えて，固定の K/V を空きから引いた
        # 専門家の RAM の枠（choose の room_p）が 0 以下の時も「取れない」とする．前はその時も枠を下限 0.25 GiB にして起こし，専門家を
        # ほぼ SSD から読むか，固定が取れずに起動が落ちうった（エンジン 2 の照らし 20:21）
        return not p or p.get("id") != pick["id"] or float(p.get("ram_room_raw_gib", 1.0)) <= 0
    fell = False
    if auto_int8 and short(p2):
        # 12/10（エンジン 2 10:48 中 1）: 自動の int8 で RAM が足りない PC（24 GB のカードに RAM 32 GB など）は，今の k8v4 でもう 1 回．
        # 利用者が int8 を置いた時は選び直さない（今までどおり普通の長さに落ちる）
        kv, fell = LC_KV, True
        pinned = _kv_map[kv]
        p2, w2 = choose(pre, s.get("preset") or "quality", pick["id"], s.get("ram_max_gib"), res, (co["keep_gib"] if co else 0.0) + pinned,
                    seat_ctx_kv=(LC_CONTEXT, kv))
    if short(p2):
        return refuse("長い文脈（100 万トークン）に要る RAM と VRAM を取れないので、普通の長さで起動します。", "fit")
    if s.get("vram_reserve_mib") is None:
        p2["reserve_explicit"] = bool(pick.get("reserve_explicit"))
    if fell:
        w2 = w2 + ["RAM が足りないので、長い文脈の会話の記憶（K/V）は k8 でなく k8v4 で起動します。"]
    s["context"], s["kv_format"] = LC_CONTEXT, kv
    p2["kv_resident"] = LC_KV_RESIDENT
    p2["long_context"] = True
    if p2.get("conv_free_gib") is not None:     # 12/27: 起動時に RAM に固定する K/V の分は，エンジンが本当に使う
        p2["conv_free_gib"] = round(p2["conv_free_gib"] - pinned, 2)
        p2["conv_ram_tight"] = p2["conv_free_gib"] < CONV_RAM_NEED_GIB
    # 12/04（エンジン 2 のレビュー 18:33 の 2）: 選び直しは名指しなので，前の選びが代わり（手元の Sync が使えず Melc に落ちた）だった時の
    # 知らせを残す: fallback_from を引き継ぎ（main が「X は使えないので、Melc-L で起動します。」を出す），名指しでなかった時の
    # 「pack は指定どおり」は落とし，前の「使えないので」の行を残す
    p2["fallback_from"] = pick.get("fallback_from")
    named_before = any(x.startswith("pack は指定どおり") for x in why)
    w2 = [x for x in w2 if named_before or not x.startswith("pack は指定どおり")]
    w2 += [x for x in why if "は使えないので" in x and x not in w2]
    if kv_set == "q4_0":     # 12/10（管理 10:50）: 起動の記録に 1 行
        w2 = w2 + ["長い文脈では会話の記憶（K/V）の k4 を使わず、k8v4 で起動します。"]
    _lc_msg = (f"長い文脈（100 万トークン・ハイブリッド動的 K/V）で起動します。起動時 RAM は約 {pinned:g} GiB で、会話が伸びた分だけ動的に増えます。"
               if _hyb1m else f"長い文脈（100 万トークン）で起動します。RAM を約 {pinned:g} GiB 多く使い、起動に時間がかかります。")
    return p2, w2 + [_lc_msg]


def refusal_state():
    """12/04 エンジン 3（検閲解除の直し 1・2．管理の GO 17:31）: 設定 refusal_reduction と，最後の起動の設定（cfg\\auto.json．動いている
    エンジンはこの設定で起きた．sync up はエンジンが動いていれば使い回し，auto.json も書き直さない）が掛けた方向の本数．
    画面（setup.js）が「動いている Strata：入（方向 2 本）」と，設定と違う時に「起動し直すと効きます」を出すため．
    last_start: None＝起動の記録が無い．shape＝最後の起動が形の違うモデル（Melc-L．方向は掛けない）．vectors: 1 本目
    （--control-vector-scaled）と 2 本目（STRATA_QL_CVEC2．1 本目がある時だけ効く）の本数"""
    # available（12/04 エンジン 2 のレビュー 18:05 の 3）: 方向のファイル（1 本目）があるか．無ければ入でも掛けられない（make_config が足さない）
    # ので，「起動し直すと効きます」は言わない（言うと，押しても変わらない案内が出続ける）
    # 12/05 エンジン 3（② の下書き）: available と covered は，最後の起動のモデルの元（auto.json の base_name．前の版の auto.json で
    # 形のある物は一覧の同じ形の行の base_name）の方向（H.refusal_files）があるか．covered＝False の時，画面は状態を出さない（前の shape と同じ扱い）
    out = {"setting": H.effective().get("refusal_reduction") or "off", "available": bool(H.refusal_files(None)), "last_start": None}
    try:                                                      # 12/07（無検閲の直し 2．B2）: 判定の例外で設定の画面を止めない
        if RG:
            out["shared_off"] = RG.shared_projection_off(f"{ROOT}/cfg")           # True / False / None（読めない）
            _chk = RG.read_check(f"{ROOT}/cfg/refusal_check.json")
            out["notices"] = RG.notices(out["setting"] == "on", shared_off=out["shared_off"],
                                        exe_cvec2=False if _chk.get("engine_no_cvec2") else True,
                                        want_vectors=int(_chk.get("want_vectors") or 0),
                                        check=_chk.get("after_start"), parts_mismatch=_chk.get("parts_mismatch"))
    except Exception:                                         # noqa: BLE001
        pass
    try:
        c = json.load(open(f"{ROOT}/cfg/auto.json", encoding="utf-8"))
    except (OSError, ValueError):
        return out
    args = c.get("args") or []
    n = 1 if "--control-vector-scaled" in args else 0
    if n and (c.get("env") or {}).get("STRATA_QL_CVEC2"):
        n += 1
    base = c.get("base_name") or None
    if not base and c.get("shape"):   # 12/05（エンジン 2 のレビュー 13:15 の 2）: まず id＝model_name の行（形のある行の model_name は id），無ければ形で
        base = (next((p.get("base_name") for p in PACKS if p["id"] == c.get("model_name") and p.get("base_name")), None)
                or next((p.get("base_name") for p in PACKS if p.get("shape") == c["shape"] and p.get("base_name")), None))
    covered = bool(H.refusal_files(base, c.get("shape")))
    out["available"] = covered
    out["last_start"] = {"on": n > 0, "vectors": n, "shape": c.get("shape") or None, "model": c.get("model_name") or None,
                         "base": base, "covered": covered, "once": c.get("once") or {}}     # 12/07: sync up の旗（この起動だけ）
    try:                                                      # 12/07（cli-settings．エンジン 2 のレビュー M2）: last_start の後に作り直す．
        if RG:                                                # この起動だけの --refusal-reduction on（設定は切）も「入」と見る
            _chk = RG.read_check(f"{ROOT}/cfg/refusal_check.json")
            out["notices"] = RG.notices(out["setting"] == "on" or bool((out.get("last_start") or {}).get("on")),
                                        shared_off=out.get("shared_off"),
                                        exe_cvec2=False if _chk.get("engine_no_cvec2") else True,
                                        want_vectors=int(_chk.get("want_vectors") or 0),
                                        check=_chk.get("after_start"), parts_mismatch=_chk.get("parts_mismatch"))
    except Exception:                                         # noqa: BLE001  B2: 判定の例外で設定の画面を止めない
        pass
    return out


def refusal_differs(rs=None):
    """設定と最後の起動（動いているエンジン）が違うか（起動の記録が無い・そのモデルに方向のファイルが無い時は False）"""
    rs = rs or refusal_state()
    if CS:
        return CS.refusal_differs(rs)    # 12/07: この起動だけの --refusal-reduction は「まだ効いていない」と言わない
    ls = rs.get("last_start")
    return (bool(ls) and rs.get("available", True) and ls.get("covered", not ls.get("shape"))
            and ls.get("on") != (rs.get("setting") == "on"))


WARM_USER = "こんにちは．"      # 頭の温めの user の発言（短く．本物の頼みの頭は，最初の user の発言の前まで）
NEW_SESSION_EFFORT = "low"      # 12/09（直し 2・3）: 設定 new_session_effort が無い・auto の時（会話の画面の config.js の newSessionModel と同じ）


def warm_effort():
    """12/09 エンジン 3（直し 2・3）: 次の新しい会話が始まるエフォート．設定 new_session_effort（会話の画面が，最後に選んだエフォートを書く．
    composer.js の NewEffort）．無い・auto・読めない時は NEW_SESSION_EFFORT（画面の初回と同じ low）"""
    try:
        v = H.effective().get("new_session_effort")
    except Exception:
        v = None
    return v if isinstance(v, str) and v and v != "auto" else NEW_SESSION_EFFORT


def _head_effort(body):
    """12/09（直し 3）: 記録した頭のエフォート（dsh は reasoning_effort で送る．chat_template_kwargs の中にあればそれも見る）．無ければ None"""
    v = body.get("reasoning_effort")
    ctk = body.get("chat_template_kwargs")
    if v is None and isinstance(ctk, dict):
        v = ctk.get("reasoning_effort")
    return v


# 12/10 15:4x エンジン 3（管理 15:42 の 3．作者の決め 15:3x：エンジンは変えず，起動の道具とハーネス側の変更だけで行う）: 起こすモデルの頭で温める．
# 頭の記録（中継の warm-head.json）は，モデルごとに system の文の名乗り「powered by the <元のモデル> <pack の名前> model」だけが違う（中継が dsh の
# 「strata-rN」をその名前に替えた物．道具・model・エフォート・移した user の文は同じ）．起こすモデルの名前は write_head_name が温めの前に書く
# run\head-model-name.txt の 1 行目（中継が頼みごとに読む物と同じ）．
#  (1) その名前の頭の記録（中継が書く model_id．無い古い記録は，名乗りの句がちょうど 1 つあり，それがこの名前の物）から，今と同じ選び方で選ぶ．
#  (2) 無く，ほかのモデルの頭がある時は，今と同じ選び方で選んだ頭の名乗りの句（1 つだけ）の中の元のモデル名と pack 名だけを，起こすモデルの物に
#      替えて作る．古い名前（元のモデル名・pack 名）が system の文の中にそれぞれ 1 回（句の中）だけでない時，新しい句がもうある時，替えた後の
#      新しい句が 1 つでない時は作らない．
#  (3) どちらでもなければ今の選び（どのモデルの頭か問わず）．
# HEAD_WARM_BY_MODEL=0（中継も同じ変数を読む）: 今のまま（この関数を使わず，中継へ温めの選び方も送らない）．
HEAD_WARM_BY_MODEL = os.environ.get("HEAD_WARM_BY_MODEL") != "0"
WARM_HOW = ""                    # 温めの頭の選び方（recorded｜synthesized｜any）．warm_head が x-sync-warm-how で中継へ渡す
PERSONA_FMT = "powered by the {} model"
_PERSONA_RE = re.compile(r"powered by the (.+?) model")


def head_identity():
    """起こすモデルの名乗りの名前（run\\head-model-name.txt の 1 行目．中継の headModelName と同じ読み方）．無ければ空"""
    try:
        line = open(f"{ROOT}/head-model-name.txt", encoding="utf-8").read().splitlines()[0]
        return re.sub(r"[\x00-\x1f]", "", line).strip()[:80]
    except Exception:
        return ""


def _head_text_slots(body):
    """頭の先頭の system/developer の文（文字列か，部品の text）を (msg の番号, 部品の番号 or None, 文) で"""
    out = []
    for i, m in enumerate(body.get("messages") or []):
        if not isinstance(m, dict) or m.get("role") not in ("system", "developer"):
            break
        c = m.get("content")
        if isinstance(c, str):
            out.append((i, None, c))
        elif isinstance(c, list):
            for k, part in enumerate(c):
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    out.append((i, k, part["text"]))
    return out


def _head_model_of(h):
    """頭の記録のモデル: 中継が書いた model_id，無ければ system の文の名乗りの句（ちょうど 1 つ）の名前．分からなければ None"""
    if isinstance(h.get("model_id"), str) and h["model_id"]:
        return h["model_id"]
    names = [n for _, _, t in _head_text_slots(h["body"]) for n in _PERSONA_RE.findall(t)]
    return names[0] if len(names) == 1 else None


def _pick_head(hs, want):
    """今の head_warm_body と同じ選び（同じエフォートの頭のうち dsh の会話が最後に使った物．無ければ最後に使った頭のエフォートを替える）"""
    same = [h for h in hs if _head_effort(h["body"]) == want]
    h = max(same or hs, key=lambda x: (x.get("lastMain") or "", x.get("last") or "", x.get("count", 0)))
    body = json.loads(json.dumps(h["body"]))
    if not same:
        if "reasoning_effort" in body:
            body["reasoning_effort"] = want
        if isinstance(body.get("chat_template_kwargs"), dict) and "reasoning_effort" in body["chat_template_kwargs"]:
            body["chat_template_kwargs"] = dict(body["chat_template_kwargs"], reasoning_effort=want)
    return h, body


def synthesize_head(body, old, new):
    """body（頭）の名乗りの句の中の old（「元のモデル pack」）を new に替えた写し．替えられない時は (None, 訳)"""
    if not old or not new or old == new or " " not in old or " " not in new:
        return None, "names"
    po, pn = PERSONA_FMT.format(old), PERSONA_FMT.format(new)
    slots = _head_text_slots(body)
    joined = "\n".join(t for _, _, t in slots)
    if joined.count(po) != 1:
        return None, "the old phrase is not there exactly once"
    ob, on = old.rsplit(" ", 1)
    if joined.count(ob) != 1 or joined.count(on) != 1:
        return None, "an old name is also elsewhere"
    if pn in joined:
        return None, "the new phrase is there already"
    out = json.loads(json.dumps(body))
    for i, k, t in slots:
        if po in t:
            nt = t.replace(po, pn)
            if k is None:
                out["messages"][i]["content"] = nt
            else:
                out["messages"][i]["content"][k]["text"] = nt
    if "\n".join(t for _, _, t in _head_text_slots(out)).count(pn) != 1:
        return None, "ambiguous"
    return out, ""


def _head_warm_body_by_model():
    """起こすモデルの頭（(1) 記録 → (2) ほかのモデルの頭から作る）の温めの本体．どちらも無ければ None（今の選びへ）"""
    global WARM_HOW
    me = head_identity()
    if not me:
        return None
    j = json.load(open(f"{ROOT}/warm-head.json", encoding="utf-8"))
    hs = [h for h in j.get("heads", []) if isinstance(h, dict) and isinstance(h.get("body"), dict)
          and h["body"].get("messages") and h["body"].get("tools")]
    if not hs:
        return None
    want = warm_effort()
    mine = [h for h in hs if _head_model_of(h) == me]
    if mine:
        _, body = _pick_head(mine, want)
        WARM_HOW = "recorded"
    else:
        others = [h for h in hs if _head_model_of(h)]
        if not others:
            return None
        h, body = _pick_head(others, want)
        body, why = synthesize_head(body, _head_model_of(h), me)
        if body is None:
            return None
        WARM_HOW = "synthesized"
    n_head = len(body["messages"])
    body["messages"] = list(body["messages"]) + [{"role": "user", "content": WARM_USER}]
    body.update(stream=False, max_tokens=1, strata_prefix={"messages": n_head})
    return body


def _head_warm_body_today():
    """11/18 W11: 会話の中継が記録した dsh の頭（run\\warm-head.json．system の文・道具の定義・頭の形を変える引数）に，短い user の発言を足した
    温めの頼みの本体．最も使われた頭を選ぶ．記録が無い・読めない・形が違えば None（今の温めのまま）
    12/09 エンジン 3（直し 3．エンジン 2 の warmhead-reuse-e2-1209.md の案 A・mtp1204-refs-and-reuse0-e2-1209.md の意見．管理 16:42・16:47）:
    (1) 頭の選び: 温めで用意できるエフォートは 1 つだけなので，次の新しい会話のエフォート（warm_effort）と同じエフォートの頭のうち，最も使われた
        物にする（前は回数だけ．記録に low 640 回・medium 16 回の頭があれば，覚えたエフォートが medium でも low の頭で温めていた．エフォートの
        1 行は頭の 1〜8 トークン目なので，違うと tools まで全部読み直す）．同じエフォートの頭が記録に無い時は，最も使われた頭のエフォートの値だけを
        替える（dsh の文と tools はそのまま．新しい会話が送る頭と同じになる見込み）．頭にエフォートの鍵が無ければ，前と同じく最も使われた頭のまま．
        12/09（直し 4 の案 1）: 「最も使われた」を「dsh の会話が最後に使った」（lastMain → last → 回数の順）に替えた（下の max の鍵）．
    (2) strata_checkpoint=False（ckpt=0）をやめ，strata_prefix={"messages": 頭の system の数} を足す．serve が dsh の頭の終わりのトークン数に
        直して pin=N で渡し，エンジンはそこに固定の区切りを作る（ckpt=0 のままだと pin を無視する：generate.cpp の pin の段）．Qwen4 の型では
        根（最初の turn の印．5,622）が dsh の文の手前なので，温めの後の新しい会話が dsh の文を読み直していた．温めの会話は前と同じく中継が
        保存しない（job.warm）．温めの 1 turn の区切りがエンジンのキャッシュに 1 つ残る"""
    try:
        j = json.load(open(f"{ROOT}/warm-head.json", encoding="utf-8"))
        hs = [h for h in j.get("heads", []) if isinstance(h, dict) and isinstance(h.get("body"), dict)
              and h["body"].get("messages") and h["body"].get("tools")]
        if not hs:
            return None
        want = warm_effort()
        same = [h for h in hs if _head_effort(h["body"]) == want]
        # 12/09 エンジン 3（直し 4 の案 1）: 回数でなく，dsh の会話が最後に使った頭（中継が記録する lastMain．無い記録は last，同じなら回数）．
        # 12/09 の記録は low の頭が 640 回（12/08）・547 回・296 回で，その日の会話の頭が回数の一番多い物ではなく，温めの後の最初の会話が
        # dsh の文を読み直した（18:03:31 #2 が reused 5,622）．同じエフォートの頭が無い時は，最後に使った頭のエフォートだけを替える（下）
        h = max(same or hs, key=lambda x: (x.get("lastMain") or "", x.get("last") or "", x.get("count", 0)))
        body = dict(h["body"])
        if not same:                     # 同じエフォートの頭が無い: 最後に使った頭のエフォートの値だけを替える（鍵が無ければ触らない）
            if "reasoning_effort" in body:
                body["reasoning_effort"] = want
            if isinstance(body.get("chat_template_kwargs"), dict) and "reasoning_effort" in body["chat_template_kwargs"]:
                body["chat_template_kwargs"] = dict(body["chat_template_kwargs"], reasoning_effort=want)
        n_head = len(body["messages"])
        body["messages"] = list(body["messages"]) + [{"role": "user", "content": WARM_USER}]
        # 11/18 夕: 続きの来ない 1 回きり（ckpt=0）＝会話の預け置きに入れない．頭の終わりの checkpoint（根）は作られる（エンジン 1 の確認）
        # 12/09（直し 3）: ckpt=0 をやめて pin（上の (2)）．会話の預け置き（中継の保存）に入れないのは中継の job.warm が続けて守る
        body.update(stream=False, max_tokens=1, strata_prefix={"messages": n_head})
        return body
    except Exception:
        return None


# 12/10 16:4x エンジン 3（管理 16:2x の 4′．作者の決め 16:0x：記録が無い時のための頭の見本を置く）: 頭の記録（warm-head.json）が 1 つも無い家（入れた
# ばかり）は，OS ごとの頭の見本（launcher\head-samples\head-sample-<linux|windows>.json．試しの家の記録から tools\make_head_sample.py で
# 作った物．system/developer の文・道具・頭の形を変える欄だけで，user の文は無い）に，起こすモデルの名乗りの 2 つの名前・この家の作業
# フォルダー（SYNC_HOME\workspace．ensure_workspace が dsh に登録する物）・dsh の置き場（sync_home.DSH_ROOT）を入れて温める．
# どれかの差し込みの印がちょうど 1 つでない・名前が分からない時は使わない．HEAD_SAMPLE=0: 使わない（今のまま）．
HEAD_SAMPLE = os.environ.get("HEAD_SAMPLE") != "0"
SAMPLE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "head-samples")


def _no_head_record():
    """warm-head.json に使える頭が 1 つも無い（ファイルが無い・読めない・空）"""
    try:
        j = json.load(open(f"{ROOT}/warm-head.json", encoding="utf-8"))
    except Exception:
        return True
    return not [h for h in j.get("heads", []) if isinstance(h, dict) and isinstance(h.get("body"), dict)
                and h["body"].get("messages") and h["body"].get("tools")]


def head_sample_body(identity=None, workspace=None, dsh_dir=None, osname=None, dsh_port=None):
    """見本に差し込んだ頭（温めの短い文は足さない）．差し込めなければ None
    16:4x（E2 16:38 中 1）: dsh の番号（dsh の文の「Web GUI at http://127.0.0.1:<番号>」）も設定の dsh_port で埋める"""
    try:
        osname = osname or ("windows" if os.name == "nt" else "linux")
        smp = json.load(open(os.path.join(SAMPLE_DIR, f"head-sample-{osname}.json"), encoding="utf-8"))
        ph = smp["placeholders"]
        me = identity if identity is not None else head_identity()
        if not me or " " not in me:
            return None
        base, name = me.rsplit(" ", 1)
        ws = workspace if workspace is not None else os.path.join(H.home(), "workspace")
        dd = dsh_dir if dsh_dir is not None else H.DSH_ROOT
        dp = str(dsh_port if dsh_port is not None else H.effective()["dsh_port"])
        if not dp.isdigit():
            return None
        fill = {"base": base, "name": name, "ws": ws, "dsh": dd, "port": dp}
        if set(ph) != set(fill):          # 印の組が違う見本（古い 4 つの物など）は使わない
            return None
        body = json.loads(json.dumps(smp["body"]))
        msgs = body.get("messages") or []
        # 17:5x（管理 17:57）: system/developer の文（印を埋める）の後に，Windows の見本は dsh の技能の知らせ（user．同梱の技能だけ．作り手が
        # dsh の型と照らした物）が 1 通ある．それはそのまま送る（印は無い）
        n_lead = 0
        while n_lead < len(msgs) and msgs[n_lead].get("role") in ("system", "developer"):
            n_lead += 1
        lead, rest = msgs[:n_lead], msgs[n_lead:]
        if not lead or any(not isinstance(m.get("content"), str) for m in lead):
            return None
        if len(rest) > 1 or any(m.get("role") != "user" or "{{SYNC_" in json.dumps(m.get("content"), ensure_ascii=False) for m in rest):
            return None
        text = "\n".join(m["content"] for m in lead)
        if any(text.count(ph[k]) != 1 for k in fill):
            return None
        for m in lead:
            for k, v in fill.items():
                m["content"] = m["content"].replace(ph[k], v)
        return body
    except Exception:
        return None


def _head_warm_body_sample():
    """見本の温めの本体（エフォートは新しい会話の物，短い user の文，pin）．使えなければ None"""
    body = head_sample_body()
    if body is None:
        return None
    want = warm_effort()
    if "reasoning_effort" in body:
        body["reasoning_effort"] = want
    if isinstance(body.get("chat_template_kwargs"), dict) and "reasoning_effort" in body["chat_template_kwargs"]:
        body["chat_template_kwargs"] = dict(body["chat_template_kwargs"], reasoning_effort=want)
    n_head = len(body["messages"])
    body["messages"] = list(body["messages"]) + [{"role": "user", "content": WARM_USER}]
    body.update(stream=False, max_tokens=1, strata_prefix={"messages": n_head})
    return body


def head_warm_body():
    """温めの頼みの本体（12/10 15:4x から入口）．HEAD_WARM_BY_MODEL=0: 今のまま（_head_warm_body_today）．入（既定）: 起こすモデルの頭
    （_head_warm_body_by_model）→ 無ければ今の選び．どちらも strata_tune.tail_skip を 0 に（エンジン 1 15:44 の F3: serve も 0 で読む．
    頭の控えが，エンジンを起こした R によらず同じになる．中継も温めを 0 にする）"""
    global WARM_HOW
    if not HEAD_WARM_BY_MODEL:
        b = _head_warm_body_today()
        if b is None and HEAD_SAMPLE and _no_head_record():      # 16:4x: 記録が 1 つも無い家は見本で
            b = _head_warm_body_sample()
            WARM_HOW = "sample" if b is not None else ""
        return b
    WARM_HOW = ""
    try:
        b = _head_warm_body_by_model()
    except Exception:
        b = None
    if b is None:
        b = _head_warm_body_today()
        WARM_HOW = "any" if b is not None else ""
    if b is None and HEAD_SAMPLE and _no_head_record():          # 16:4x: 記録が 1 つも無い家は見本で（x-sync-warm-how sample）
        b = _head_warm_body_sample()
        WARM_HOW = "sample" if b is not None else ""
    if b is not None:
        b["strata_tune"] = dict(b.get("strata_tune") or {}, tail_skip=0)
    return b


def warm_head(s, key="", pick=None):
    """11/18 W11 + 0.3.1 P1-10: dsh の本物の頭で温める．会話の中継（dsh と同じ宛先）へ x-sync-warm の頼みを送ると，中継が受け付けて（202）順番に
    エンジンへ送る＝起動の道具は待たない（本物の頼みはその後ろに並び，頭が読み終われば使い回せる）．
    0.3.1 P1-10: 実会話がすでに動いている／待機中／この起動で読み込み済み（busy/queue/current/live_this_run）なら無条件スキップし，
    絶対に実会話の KV キャッシュを上書き破壊しない．
    返すのは (送ったか, 理由の 1 語)．記録が無い・中継が古い／止まっている／使用中／断られたときは (False, …)＝何もしない"""
    body = without_think_off(head_warm_body(), pick)   # 12/18: ほかのモデルの頭の「切」も Balt-M には low で
    if body is None:
        return False, "no-record"
    pp = s["proxy_port"]
    skip, why, st = _proxy_busy_or_live(pp)
    if st is None:
        return False, "no-proxy"
    if skip:
        return False, why
    if not st.get("warm_head"):
        return False, "old-proxy"      # 古い中継は x-sync-warm を知らず，頼みが終わるまで返らない
    hdr = {"Content-Type": "application/json", "x-sync-warm": "1", "x-sync-warm-kind": "head"}
    if WARM_HOW and (HEAD_WARM_BY_MODEL or WARM_HOW == "sample"):   # 16:4x: 見本（sample）は HEAD_WARM_BY_MODEL=0 でも
        hdr["x-sync-warm-how"] = WARM_HOW     # 12/10 15:4x: 中継が「warm head matched / differed (how)」に書く
    if key:
        hdr["Authorization"] = "Bearer " + key
    req = urllib.request.Request(f"http://127.0.0.1:{pp}/v1/chat/completions", data=json.dumps(body).encode(), headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read()
            try:
                j = json.loads(raw.decode("utf-8", "replace"))
                if isinstance(j, dict) and j.get("skipped"):
                    return False, str(j.get("why") or "skipped")
            except Exception:
                pass
            return resp.status == 202, "queued"
    except Exception:
        return False, "refused"


def stop_engine(port, fast=False, save_timeout=None):
    """エンジンを止める（11/15 app1115 + 0.3.1 P1-9）．自分で起こした偽物・ほかの物（procs.json の engine）は番号で，
    本物（serve\\server.py）は stop-strata.ps1 で（-Port を渡す）．
    0.3.1 P1-9: `fast=True`（または `SYNC_FAST_STOP=1`）時は `POST /proxy/save-live?fast=1` を短いタイムアウト（既定 5 秒）で呼び，
    読み込み中の 120 秒フリーズを防ぐ．通常停止時も既定タイムアウトを 30 秒に抑える（`SYNC_SAVE_LIVE_TIMEOUT` で変更可）．止めたら 0"""
    fast = bool(fast) or str(os.environ.get("SYNC_FAST_STOP") or "").strip().lower() in ("1", "true", "yes", "on")
    if save_timeout is None:
        if fast:
            save_timeout = 5.0
        else:
            try:
                save_timeout = float(os.environ.get("SYNC_SAVE_LIVE_TIMEOUT") or 30.0)
            except ValueError:
                save_timeout = 30.0
    rec = H.procs().get("engine")
    if rec and H.alive("engine") and not rec.get("real"):
        H.stop("engine")
        for _ in range(40):
            if not listening(port):
                return 0
            time.sleep(0.25)
        return 1
    if not listening(port):
        H.stop("engine")
        return 0
    if LAY.get("stop_ps1") and os.path.exists(LAY["stop_ps1"]):
        r = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", LAY["stop_ps1"], "-Port", str(port)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000)
        H.stop("engine")
        return r.returncode
    # 11/15 S2 + 0.3.1 P1-9: 入れた先（stop-strata.ps1 が無い）: 会話の中継に途中の会話を残させてから，記録した server.py とその子を番号で止める
    try:
        pp = H.effective()["proxy_port"]
        if listening(pp):
            ep = "/proxy/save-live?fast=1" if fast else "/proxy/save-live"
            urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{pp}{ep}", data=b"", method="POST"), timeout=save_timeout).read()
    except Exception:
        pass
    if not H.alive("engine"):
        return 1          # 自分で起こした物ではない（ほかの Strata）．止めない
    H.stop_tree("engine")
    for _ in range(120):
        if not listening(port):
            return 0
        time.sleep(0.25)
    return 1


def start_engine(cfg, s, key):
    """エンジンを起こす．試しのときは環境変数 SYNC_ENGINE_CMD（{port} と {config} を差し込む命令．偽の Strata など）を代わりに起こす"""
    port = s["api_port"]
    fake = os.environ.get("SYNC_ENGINE_CMD")
    child_env = dict(os.environ)
    if key:
        child_env["STRATA_API_KEY"] = key          # 引数に書かない（プロセスの一覧に出さない）
    if fake:
        import shlex
        cmd = [x.replace("{port}", str(port)).replace("{config}", os.path.normpath(cfg)) for x in shlex.split(fake, posix=False)]
        cmd = [x[1:-1] if len(x) > 1 and x[0] == x[-1] == '"' else x for x in cmd]
        sv = H.spawn("engine", cmd, env=child_env, log=f"{ROOT}/server.out", port=port)
        H._remember_key("engine", H._key_fp(child_env.get("STRATA_API_KEY") or ""))     # 0.2.2 #5
        return sv
    cmd = [PY, "-s", "-X", "utf8", SERVER_PY, "--engine", "strata", "--config", os.path.normpath(cfg), "--port", str(port)]
    if s["api_host"] not in ("127.0.0.1", "localhost"):
        cmd += ["--host", s["api_host"]]
    # 12/31 0.3.0 Live Test #1: explicit stdin=DEVNULL + file stdout/stderr + close_fds=True so piped callers
    # (`subprocess.run(..., capture_output=True)`) NEVER hang on inherited stdout/stderr pipe handles.
    with open(f"{ROOT}/server.out", "w", encoding="utf-8") as _srv_out:
        sv = subprocess.Popen(cmd, cwd=os.path.dirname(os.path.dirname(SERVER_PY)),
                              stdin=subprocess.DEVNULL, stdout=_srv_out, stderr=subprocess.STDOUT,
                              env=child_env, close_fds=True,
                              creationflags=(0x00000200 | 0x08000000) if H.OS.IS_WIN else 0)
    # 0.2.2 #5（GitHub #23）: 起きた時の鍵の指紋（鍵そのものは書かない）．会話の中継・dsh・画面の中継をこれに合わせる
    H.remember("engine", sv.pid, port, real=True, key_fp=H._key_fp(child_env.get("STRATA_API_KEY") or ""))
    return sv


def config_context(path):
    """起動の設定ファイルの --max-context（無ければ None）"""
    try:
        args = json.load(open(path, encoding="utf-8")).get("args") or []
        return int(args[args.index("--max-context") + 1])
    except (OSError, ValueError, IndexError):
        return None


START_ATTEMPTS = 4      # 11/17 F: 起動の試しの上限（最初を含む）


def start_once(cfg, log, s, key, pick):
    """エンジンを 1 回起こして /health を待つ（最大 420 秒）．学習した専門家の並びで起きなかったときは，それを退けてもう 1 回（11/16）．起きたら True"""
    H._sync_ctx.note_start(cfg, log)   # 11/15 係 C: 起こす設定と記録の大きさ（この起動の K/V の WARNING を探すため）
    t0 = time.time()
    _load_ram_begin()      # 11/27 B: 読み込みの間の空き RAM の最小（rampeak）
    sv = start_engine(cfg, s, key)
    while time.time() - t0 < 420 and not health():
        if sv.poll() is not None:
            break
        _load_ram_tick()
        time.sleep(1)
    _load_ram_tick()
    lp = learned_profile(pick["id"])
    if not health() and os.path.exists(lp) and not os.environ.get("SYNC_NO_PROFILE_RETRY"):
        # 11/16: 学習した並びでエンジンが起きなかった．その物を退けて，本家の並びでもう 1 回だけ起こす
        bad = lp + time.strftime(".bad-%m%d-%H%M%S")
        try:
            H.stop("engine")
            os.replace(lp, bad)
            say("  学習した設定で起動できなかったため、標準の設定で起動し直します。")
            quiet(f"  （退けたファイル: {os.path.basename(bad)}）")
            t0 = time.time()
            _load_ram_begin()
            sv = start_engine(cfg, s, key)
            while time.time() - t0 < 420 and not health():
                if sv.poll() is not None:
                    break
                _load_ram_tick()
                time.sleep(1)
            _load_ram_tick()
        except OSError:
            pass
    return health()


# 11/25 15:3x: ready の前に落ちた起動の側を見分ける印（engine_report の fail_side）．GPU の種類では分けない．
# RAM 側: 固定（page-lock）が尽きた・prompt のホストのバッファーが取れない・ホストの固定の確保の失敗（協力者の RX 9060 XT・11/24 の 3 回目，Issue #7 の 7800 XT）
# 11/26（Gemini のレビュー #9）: 大文字小文字を問わない（re.I）．ホストの固定の確保は hipHostRegister・cudaHostRegister とエラーの名前の形も拾う．
# 「固定を断られた」「固定できなかった」は，起動が通った記録にも出る回復済みの行なので，強い印（下の 2 つ）が無いときだけ使う（FAIL_RAM_SOFT_RE）．
# 「could not be page-locked: no bounce」は落ちない行なので数えない
FAIL_RAM_RE = (r"\[pinned-memory-exhausted\]|prefill: host buffers or events for a chunk"
               r"|(?:cudaHostAlloc|cudaHostRegister|cuMemHostAlloc|cuMemHostRegister|hipHostMalloc|hipHostRegister|hipHostAlloc)\w*[^\n]{0,80}"
               r"(?:out of memory|hipErrorOutOfMemory|cudaErrorMemoryAllocation|CUDA_ERROR_OUT_OF_MEMORY)")
FAIL_RAM_SOFT_RE = r"page-locking refused|could not be page-locked(?!: no bounce)"
# VRAM 側: GPU のメモリーの確保の失敗（エンジンの席の割り当て・デバイスの確保・頭の転送・文脈の作成．Issue #2 の 6900 XT，11/24 の
# 7800 XT r3，協力者の 11/19 の最初の起動は「ExpertCache: mapping X GiB of VRAM failed: out of memory」で終わった）
FAIL_VRAM_RE = (r"of VRAM failed: out of memory|ExpertCache: cudaMalloc failed: out of memory|DeviceArena out of memory"
                r"|native head upload: out of memory|cudaSetDevice\(\d+\) failed: out of memory|out of memory: cudaFuncSetAttribute"
                r"|CUDA error: out of memory|CUDA_ERROR_OUT_OF_MEMORY|hipErrorOutOfMemory"
                r"|(?:cudaMalloc|hipMalloc|cuMemAlloc|hipMemAlloc|cuMemCreate|hipMemCreate)\w*[^\n]{0,80}out of memory")


def engine_report(text):
    """11/17 F: この起動のエンジンの記録から，席の数・取れた RAM の枠・警告を読む（知り合いの PC の記録の行の形）"""
    r = {"slots": None, "prefilled": None, "granted_budget_gib": None, "warnings": [], "seat_short": False,
         "conv_cache_off": False}
    # 11/18 E1: 会話の預け置きが空きの不足で off（エンジンの起動の行．--conversation-cache-mib を渡さないときの自動の大きさ）
    if re.search(r"conversation cache off: not enough free RAM", text):
        r["conv_cache_off"] = True
    # 11/17: VRAM の席が足りず起きない形（知り合いの PC の 01:17・01:21．「verify: needs the profile-filled VRAM expert tier」
    # 「needs at least N slots」）．この形は予約を上げると席がさらに減るので，やり直しでは予約を下げる（loosen の seat_short）
    if re.search(r"needs the profile-filled VRAM expert tier|needs at least \d+ slots", text):
        r["seat_short"] = True
    m = re.findall(r"expert cache auto: .*?-> (\d+) slots", text)
    if m:
        r["slots"] = int(m[-1])
    m = re.findall(r"pre-filled (\d+) of (\d+) slots", text)
    if m:
        r["prefilled"] = [int(m[-1][0]), int(m[-1][1])]
        if r["slots"] is None:
            r["slots"] = int(m[-1][1])
    m = re.findall(r"exceeds available commit .*?: ([\d.]+) GiB", text)
    if m:
        r["granted_budget_gib"] = float(m[-1])
    # 11/25（launcher-retry-0115.md）: エンジンが枠を削った後の値（commit でも RAM でも）．ready の前に落ちたときのやり直しの枠（ram_taken）に使う．
    # granted_budget_gib（commit だけ．commit_restart が使う）はそのまま
    m = re.findall(r"--resident-budget-gib [\d.]+ exceeds available (?:commit|RAM) .*?: ([\d.]+) GiB", text)
    if m:
        r["clamped_budget_gib"] = float(m[-1])
    # 11/25 15:3x（作者の決め．launcher-retry-0115.md の 5 章）: 落ちた起動がどちら側で落ちたか（fail_side）．RAM 側の印が先
    # （固定の断りの "page-locking refused (out of memory)" も「out of memory」を含むため）．どちらの印も無ければ None（今の形＝RAM を下げる）
    # 11/26（レビュー #9）: 落ちた所は記録の末尾にあるので，強い印を末尾 40 行 → 全体の順に探す（前は全体の頭から探し，回復済みの固定の行に
    # 当たって VRAM で落ちた起動を RAM 側とみていた）．弱い印（固定を断られた）は強い印がどこにも無いときだけ
    tail = "\n".join(text.splitlines()[-40:])
    r["fail_side"] = None
    for side, pat, scope in (("ram", FAIL_RAM_RE, tail), ("vram", FAIL_VRAM_RE, tail), ("ram", FAIL_RAM_RE, text),
                             ("vram", FAIL_VRAM_RE, text), ("ram", FAIL_RAM_SOFT_RE, text)):
        m = re.search(pat, scope, re.I)
        if m:
            r["fail_side"], r["fail_mark"] = side, m.group(0)[:160]
            break
    if re.search(r"the Windows commit limit is [\d.]+ GiB.*?Raise the page file", text):
        r["warnings"].append("Windows のメモリの上限に近づいています。ページファイルを大きくしてください。")
    if re.search(r"VRAM free with everything loaded - LOW", text):
        r["warnings"].append("GPU のメモリに空きがありません。ほかのアプリを閉じると安定します。")
    # 11/22 P1: 固定（page-lock）が尽きて落ちた形と，RAM の写しの量・固定できた量（最後の行）
    if "[pinned-memory-exhausted]" in text:
        r["pin_exhausted"] = True
    m = re.findall(r"resident ([\d.]+) GiB, pinned ([\d.]+) GiB", text)
    if m:
        r["resident_gib"], r["pinned_gib"] = float(m[-1][0]), float(m[-1][1])
    # 11/27（4）: 混在 CPU（「hybrid CPU detected (8 P-cores / 16 threads, 12 E-cores), pool workers: 7, affinity: p-cores」）
    m = re.findall(r"hybrid CPU detected \((\d+) P-cores / \d+ threads, (\d+) E-cores\), pool workers: (\d+), affinity: ([\w-]+)", text)
    if m:
        r["hybrid"] = {"p": int(m[-1][0]), "e": int(m[-1][1]), "workers": int(m[-1][2]), "affinity": m[-1][3]}
    # 11/27 B: 写しの量のもう 1 つの行（generate.cpp の「resident RAM mode: X GiB of experts in RAM」．どの GPU でも出る）
    m = re.findall(r"resident RAM mode: ([\d.]+) GiB of experts in RAM", text)
    if m:
        r["copy_gib"] = float(m[-1])
    # 11/27（C の代わり．#669）: 貸す席（prefill の塊に貸す VRAM の席）のうち，専門家を RAM に置けた数（expert_source.cpp の lend region の行）
    # 11/28: エンジンの今の行は「FileExpertSource: N of the prompt path's M lendable slots keep their experts in RAM」
    # （expert_source.cpp 5356）．前の正規表現（lend region: N of its M slots）はこの形に当たらず，r["lend"] が取れていなかった．両方を読む
    m = (re.findall(r"the prompt path's lend region: (\d+) of its (\d+) slots keep their experts in RAM", text)
         or re.findall(r"(\d+) of the prompt path's (\d+) lendable slots keep their experts in RAM", text))
    if m:
        kept, slots = int(m[-1][0]), int(m[-1][1])
        r["lend"] = {"slots": slots, "kept": kept, "on_ssd_pct": round(100.0 * (slots - kept) / slots, 1) if slots else 0.0}
        # 11/27（2）: 貸す席の大きさ（「the prompt path borrows N CUDA0 cache slots (X GiB)」）と，RAM に入らなかった分
        mb = re.findall(r"the prompt path borrows (\d+) CUDA\d+ cache slots \(([\d.]+) GiB\)", text)
        if mb and int(mb[-1][0]) > 0:
            gib = float(mb[-1][1])
            r["lend"]["gib"] = gib
            r["lend"]["unkept_gib"] = round(gib * (slots - kept) / slots, 2) if slots else 0.0
    return r


# 11/22 0.1.5 候補（P2．rdna3-7800xt-issue7.md 6.3．#7 の RX 7800 XT で，ComfyUI が VRAM を約 8 GiB 持ったまま 8 回やり直して全部失敗）:
# Windows の Radeon は起動の前とやり直しの前に VRAM の空きを読み（sync_mem.radeon_vram_now．DXGI＋typeperf），ほかのアプリが持っていて
# 通る見込みが無ければ起動しない．要る量（総量からの空き）＝ base ＋ per_kv × K/V（sync_ctx.kv_gib）＋ 最小の席．base・per_kv は 2 つの記録の当てはめ
# （#7 の 9060 XT・#2 の 6900 XT の 262,144・k8v4 で席の外 約 8.7 GiB，Discord の 9060 XT の 32K・q4_0 で約 5.8 GiB）．見込み違いで起こせる PC を
# 止めないよう slack だけ甘く判定する．読めなければ止めない（今までどおり）
HIP_VRAM_NEED = {"base_gib": 5.55, "per_kv": 1.19, "min_seats_gib": 0.75, "slack_gib": 0.5}


def radeon_vram_block(gpu, cfg):
    """P2: 起こしても通る見込みが無いなら {"msg", ...}，そうでなければ None"""
    try:
        import sync_mem
        v = sync_mem.radeon_vram_now(gpu)
    except Exception:
        v = None
    if not v:
        return None
    try:
        args = json.load(open(cfg, encoding="utf-8")).get("args") or []
        ctx = int(args[args.index("--max-context") + 1]) if "--max-context" in args else 262144
        kv = args[args.index("--kv") + 1] if "--kv" in args else "k8v4"
        kvg = H._sync_ctx.kv_gib(ctx, kv)
    except Exception:
        ctx, kv, kvg = 262144, "k8v4", 2.65
    need = HIP_VRAM_NEED["base_gib"] + HIP_VRAM_NEED["per_kv"] * kvg + HIP_VRAM_NEED["min_seats_gib"]
    free = v["total_gib"] - v["used_gib"]
    if free + HIP_VRAM_NEED["slack_gib"] >= need:
        return None
    # 11/22 レビュー L4: 並べるのは 0.5 GiB 以上の普通のアプリだけ（dwm などシステムの物は閉じられない）．前のエンジン（strata）が残っていれば別の文
    apps = [a for a in v["apps"] if a["gib"] >= 0.5 and a["name"].lower() not in VRAM_SYSTEM_PROCS]
    left = [a for a in apps if a["name"].lower().startswith("strata")]
    others = [a for a in apps if a not in left]
    gname, sfree, sneed = gpu.get("name"), max(0.0, free), need
    if left and not others:
        msg = (f"前のエンジン（{left[0]['name']}）がまだ GPU（{gname}）のメモリを約 {left[0]['gib']:.1f} GiB 持っていて、空きが約 {sfree:.1f} GiB です"
               f"（エンジンには約 {sneed:.1f} GiB 要ります）。")
    else:
        who = "、".join(f"{a['name']}（約 {a['gib']:.1f} GiB）" for a in (others or apps)) or "ほかのアプリ"
        msg = (f"{who}が GPU（{gname}）のメモリを使っていて、空きが約 {sfree:.1f} GiB です（エンジンには約 {sneed:.1f} GiB 要ります）。")
    return {"msg": msg, "free_gib": round(free, 2), "need_gib": round(need, 2), "used_gib": v["used_gib"], "apps": apps,
            "context": ctx, "kv": kv}


# 11/22 レビュー B1: P2 は 0.1.5 では「文を出して続ける」（warn）．式は 16 GB の Radeon 3 台の記録からなので，実機（V2）で確かめるまで止めない．
# 環境変数 SYNC_VRAM_CHECK＝warn（既定）・block（足りなければ起こさない）・off（読まない）
VRAM_CHECK_MODES = ("warn", "block", "off")
VRAM_SYSTEM_PROCS = {"dwm", "csrss", "system", "explorer", "winlogon", "searchhost", "startmenuexperiencehost", "shellexperiencehost",
                     "textinputhost", "applicationframehost", "lockapp", "searchapp", "widgets", "phoneexperiencehost"}


def vram_check_mode():
    m = (os.environ.get("SYNC_VRAM_CHECK") or "warn").strip().lower()
    return m if m in VRAM_CHECK_MODES else "warn"


def radeon_assumed_gpu(ev):
    """Radeon（nvidia-smi が無い）の GPU の見込みの値．sync_env.check() の gpu（表示アダプターのレジストリの大きさ）から．"""
    g = (ev or {}).get("gpu") or {}
    vg = g.get("vram_gib")
    return {"name": g.get("name"), "display_active": "Enabled", "vram_free_mib": max(0, (float(vg) - 1.5) * 1024) if vg else 0,
            "vram_total_mib": float(vg) * 1024 if vg else 0, "assumed": True, "integrated": bool(g.get("integrated"))}


def vulkan_assumed_gpu(ev):
    """Vulkan GPU（Intel Arc/Xe・AMD 非 HIP など）の見込みの値．sync_env.check() の gpu から組み立てる．"""
    g = (ev or {}).get("gpu") or {}
    vg = g.get("vram_gib")
    return {"name": g.get("name"), "vendor": g.get("vendor"), "display_active": "Enabled",
            "vram_free_mib": max(0, (float(vg) - 1.5) * 1024) if vg else 0,
            "vram_total_mib": float(vg) * 1024 if vg else 0, "assumed": True,
            "integrated": bool(g.get("integrated")), "backend": "vulkan"}


def low_vram_config(c, args, env, pick):
    """12/27 エンジン 3（0.3.0）: 小さい VRAM の型（pick["low_vram"]）の起動の旗．線以上の PC では呼んでも何もしない．args を返す（c と env は直す）．
    外す物:
      --vram-reserve-mib  渡すと，VRAM が足りない時のエンジンの救いの道（予約を下げる・読みの塊を小さくする・出力の頭を RAM に移す）が全部
                          止まる（generate.cpp の vram_reserve_given）．利用者が置いた値（reserve_explicit）は渡す
      --mtp とその連れ     下書きの層は約 1 GiB．専門家の席か，幹の場所が無くなる．席を取れる PC（6 GB）は SYNC_LOWVRAM_MTP=1 で残せる
      --kv-grow           会話の記憶は専門家の席を削って伸びる．席が無いと伸ばせず，会話の途中でエンジンが止まる．始めに全部取る
      画像の GPU の読み手  VRAM を借りるため．RAM が 32 GB の段なら CPU の読み手，それ未満なら画像なし
    tail_off（low_tail_off の訳のどれか）は，エンジンの順位を 0 で起こす．会話ごとの R4・R7 もエンジンが無視する（起動時が 0 なら効かない決まり）"""
    if not pick.get("low_vram"):
        return args
    drop = {"--kv-grow": 0}
    if not pick.get("reserve_explicit"):
        drop["--vram-reserve-mib"] = 1
    if pick.get("tail_off") or (os.environ.get("SYNC_LOWVRAM_MTP") or "").strip() != "1":
        drop.update({"--mtp": 1, "--mtp-max-t": 1, "--mtp-q4": 1, "--draft": 1, "--draft-model": 1})
        for k in ("STRATA_SPEC_AUTO_PROBE", "STRATA_SPEC_AUTO_KCAL", "STRATA_SPEC_AUTO_LIVE",
                  "STRATA_SPEC_PROB", "STRATA_SPEC_PROB_GATE", "STRATA_SPEC_MIN_TEMP"):
            env.pop(k, None)
    env.pop("STRATA_QL_KV_GROW_RESIDENT", None)
    # 空きをカード全体で読む（Windows の NVIDIA．Balt の行には前から在る）．無いと，画面やほかのアプリの分を数えずに席を取り，VRAM が
    # あふれて RAM に移る（12/27 の測り: カードの空き 511 MiB を，エンジンは 5,074 MiB と読んだ）
    env.setdefault("STRATA_VRAM_FREE", "device")
    v = c.get("vision")
    if isinstance(v, dict) and ramtier.fits(float(pick.get("ram_total_gib") or 0), 32):
        if v.get("gpu"):
            v.update(exe=v.get("cpu_exe") or v.get("exe"), gpu=False, max_tokens=576, elastic_idle_s=120)
        v.pop("cpu_exe", None)
    else:
        c.pop("vision", None)
        drop["--vision"] = 0
    if pick.get("tail_off"):
        env["STRATA_ROUTE_TAIL_SKIP"] = "0"
    out, i = [], 0
    while i < len(args):
        n = drop.get(args[i])
        if n is None:
            out.append(args[i])
            n = 0
        i += 1 + n
    return out


def degraded_start(rep, seats_gib, vram_total_gib=0.0):
    """11/17 F: 通ったが遅い起動か．席の数が 100 個未満（VRAM 6 GiB 以上の PC．8 GB の PC は通常 1,000 個前後．知り合いの PC で 56 個・0 個が遅かった），
    または期待の席の数（VRAM の席の見積もり × 1024 ÷ 1 席の大きさ）の 25% 未満．VRAM が小さい PC は 100 個未満では判定しない"""
    n = rep.get("slots")
    if n is None:
        return False
    if float(vram_total_gib or 0) >= 6.0 and n < 100:
        return True
    expect = float(seats_gib) * 1024 / wintune.SLOT_MIB
    return expect >= 100 and n < 0.25 * expect


GPU_IDX = 0     # 11/18 係 A1: 選んだ NVIDIA の GPU の番号（main で決める．起動のやり直しの VRAM の待ちもその GPU を見る）


RADEON_ENGINE = False   # 11/22 0.1.5 候補（p-multi-gpu-ui）: main が Radeon を選んだとき True．画面用の NVIDIA の空きで待たない
VULKAN_ENGINE = False   # 12/30 0.3.0 Option 1: main が Vulkan を選んだとき True（NVIDIA VRAM 待ち・HIP DLL 照らしを飛ばす）


def vram_free_now():
    if RADEON_ENGINE or VULKAN_ENGINE:      # Radeon/Vulkan の空きは nvidia-smi で読めないため待たない
        return None
    g = wintune.nvidia()
    if not g:
        return None
    return (g[GPU_IDX] if 0 <= GPU_IDX < len(g) else g[0]).get("vram_free_mib")


def wait_vram_free(target_mib, timeout=90, poll=2.0):
    """11/17 F: エンジンが死んだ直後は VRAM が戻っていないことがある．空きが target_mib（直前の調べ − 256）に戻るか，3 回続けて変わらなくなるまで待つ（最大 timeout 秒）．
    nvidia-smi が無ければ待たない．戻り値は (待った秒, 最後の空き MiB か None)"""
    t0 = time.time()
    last, same = None, 0
    while True:
        f = vram_free_now()
        if f is None:
            return time.time() - t0, None
        if target_mib and f >= target_mib:
            return time.time() - t0, f
        same = same + 1 if last is not None and abs(f - last) < 16 else 0
        last = f
        if same >= 3 or time.time() - t0 >= timeout:
            return time.time() - t0, f
        time.sleep(poll)


RETRY_RAM_STEP_GIB = 1.0    # 11/25（本人の決定．launcher-retry-0115.md）: ready の前に落ちた起動の次の枠は，エンジンが取った写しの量からこれだけ下げる


def ram_taken(rep):
    """11/25: この起動でエンジンが実際に取った RAM の写しの量（GiB）と，読んだ行．「resident X GiB」（写し終えた量）→
    「--resident-budget-gib … exceeds available commit|RAM …: X GiB」（削った後の枠．写す前に落ちた起動）の順．読めなければ (None, None)"""
    if rep.get("resident_gib") is not None:
        return float(rep["resident_gib"]), "resident"
    if rep.get("clamped_budget_gib") is not None:
        return float(rep["clamped_budget_gib"]), "clamped"
    return None, None


def loosen(step, cur, seat_short=False, taken=None, side=None):
    """11/17 F: step 回目の起動に向けて cur（pick の写し）を緩める．戻り値は画面に出す内容．文脈の長さ・K/V の形式は触らない．
    seat_short（VRAM の席が足りない形．起きない・席が極端に少ない）は，2 回目に VRAM の予約 −512・3 回目からさらに −256（下限 256．11/26 レビュー #9）．
    予約を上げると席が減るので（11/17 エンジン 1・3 の見立て．起動できる限界まで攻めるという作者の方針に合わせた）．RAM の枠は席に効かないので触らない．
    11/25（本人の決定．launcher-retry-0115.md）: それ以外（ready の前に落ちた）は，2 回目から毎回，エンジンがこの起動で実際に取った RAM の
    写しの量（taken．ram_taken）から RETRY_RAM_STEP_GIB 下げた枠にする．VRAM の予約は上げない．どのモデル・GPU でも同じ．
    taken が読めないときは，実際の写しの量の見込み（この起動の前の回で読めた量と今の枠の小さい方．エンジンが削った行が無ければ，
    今の枠をそのまま取ったとみる）に ×0.8．
    前の作り（2 回目は同じ，3 回目に予約 +512，4 回目にさらに +512 と頼んだ枠 ×0.8）は，協力者の RX 9060 XT・RAM 32 GB（11/24）で
    逆に効いた: ×0.8 は頼んだ 22.5 GiB に掛かり，エンジンがコミットで削った写し（13.8 GiB）は減らず，予約を上げて VRAM の席が
    減った分だけ写しが増えた（→ 14.7 GiB）"""
    out = []
    if cur.get("low_vram") and (seat_short or side == "vram"):
        return out           # 12/27: 小さい VRAM の型は予約を渡していない（エンジンが自分で合わせる）ので，動かす物が無い
    if seat_short:
        # 11/26（レビュー #9）: 2 回目から下げる（前は 3 回目から．Radeon は VRAM の空きを待てず，2 回目が同じ設定の空回りになっていた）
        if step >= 2:
            new = max(256, int(cur["reserve"]) - (512 if step == 2 else 256))
            if new != cur["reserve"]:
                out.append(f"VRAM の予約を {cur['reserve']} MiB から {new} MiB に")
                cur["reserve"] = new
                cur["reserve_explicit"] = True
        return out
    if step < 2:
        return out
    if side == "vram":
        # 11/25 15:3x（作者の決め）: GPU のメモリーが取れずに落ちた（engine_report の fail_side）ときだけ，VRAM の予約を +512（上限 2,048）．
        # RAM の枠は変えない．席の足りない形（seat_short．予約を下げる）とは別．上限に達していれば何も変えない
        new = min(2048, int(cur["reserve"]) + 512)
        if new != cur["reserve"]:
            out.append(f"VRAM の予約を {cur['reserve']} MiB から {new} MiB に（GPU のメモリーが取れなかったため）")
            cur["reserve"] = new
            cur["reserve_explicit"] = True
        return out
    b = float(cur["budget"])
    if taken is not None:
        cur["ram_taken_gib"] = round(float(taken), 2)
        new = float(taken) - RETRY_RAM_STEP_GIB
        how = f"（エンジンが取った {float(taken):g} GiB から {RETRY_RAM_STEP_GIB:g} GiB 下げます）"
    else:
        base = min(b, float(cur["ram_taken_gib"])) if cur.get("ram_taken_gib") is not None else b
        new = base * 0.8
        how = f"（エンジンが取った量が読めなかったため、見込みの {base:g} GiB の 8 割に）"
    new = min(b, max(wintune.MIN_BUDGET_GIB, int(max(0.0, new) * 4) / 4.0))   # 11/27 Issue #11: 0 まで下げない
    if new < b:
        out.append(f"メモリの枠を {b:g} GiB から {new:g} GiB に{how}")
        cur["budget"] = new
        _refresh_on_file(cur, b)
    return out


JSON_OUT = False


def main(argv=None):
    """sync up の本体（11/15 app1115 で INTERFACE.md の 3 に合わせた）．
    窓は --open のときだけ開く（窓を開くのはアプリの枠の仕事）．設定は settings.json → 引数の順で上書き，auto は PC を調べて決める"""
    ap = argparse.ArgumentParser(prog="sync up")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--gui", action="store_true", help="エンジン＋dsh（既定．窓は開かない）")
    mode.add_argument("--no-gui", action="store_true", help="エンジン＋dsh（--gui と同じ．スマホから使う人向けの名前）")
    mode.add_argument("--api-only", action="store_true", help="エンジンだけ（dsh も会話の画面も起こさない）")
    ap.add_argument("--open", action="store_true", help="起こした後に会話の画面を Edge の窓で開く（端末から直接使う人向け）")
    ap.add_argument("--json", action="store_true", help="終わりに結果を 1 行の JSON で（途中の表示は標準エラーへ）")
    ap.add_argument("--preset", default=None, choices=("speed", "quality", "auto"), help="quality＝--tail-skip 7，speed＝--tail-skip 4 の別名")
    ap.add_argument("--tail-skip", default=None, help="起動時の tail skip 4・7・10（10＝省かない）か auto（PC のスペックで推奨の方）")
    ap.add_argument("--model", "--pack", dest="model", default=None, help="auto か一覧のモデルの id")
    ap.add_argument("--ram-max-gib", default=None)
    ap.add_argument("--vram-reserve-mib", default=None)
    ap.add_argument("--ram-squeeze", default=None, choices=("auto", "off"), help="起動・切り替えのときにほかのアプリの RAM を追い出すか（11/16 係 S4．auto＝追い出す）")
    ap.add_argument("--context", default=None)
    ap.add_argument("--kv", "--kv-format", dest="kv_format", default=None, help="会話の記憶（K/V）の量子化 k8v4・k8・k4 か auto（11/15 係 C）")
    ap.add_argument("--port", default=None, help="エンジン（API）の番号（設定 api_port）")
    ap.add_argument("--host", default=None, help="待ち受ける番地．127.0.0.1 以外には --api-key か環境変数 STRATA_API_KEY が要る")
    ap.add_argument("--api-key", default="", help="API の鍵（環境変数 STRATA_API_KEY で渡すのを勧める）")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--engine", default=ENGINE)
    ap.add_argument("--env", action="append", default=[])
    ap.add_argument("--pcie-mode", dest="pcie_mode", default=None, choices=("auto", "dma", "kernel"),
                    help="エンジンの PCIe の受け渡しの方式（この起動だけ．設定 pcie_mode より先．11/22 GitHub Issue #2 の試し）")
    ap.add_argument("--gpu-device", dest="gpu_device", default=None,
                    help="使う GPU の指定（auto または cuda:0・hip:0・vulkan:0．この起動だけ．設定 gpu_device より先．0.3.1 P2-5）")
    if CS:
        CS.add_once_args(ap)            # 12/07: --long-context --long-sessions --refusal-reduction --script-guard --script-guard-words --coexist
    ap.add_argument("--stop", action="store_true", help="（前からの名前）エンジンを止める．sync down --engine と同じ")
    ap.add_argument("--fast", "--force", dest="fast_stop", action="store_true", help="（--stop 時）保存の長い待機をせず素早く停止する（0.3.1 P1-9）")
    a = ap.parse_args(argv)
    _cli_explicit_engine = (a.engine != ENGINE)
    global PORT, JSON_OUT
    JSON_OUT = a.json
    try:
        s = H.effective({"preset": a.preset, "tail_skip": a.tail_skip, "model": a.model, "ram_max_gib": a.ram_max_gib, "vram_reserve_mib": a.vram_reserve_mib,
                         "context": a.context, "api_port": a.port, "api_host": a.host, "ram_squeeze": a.ram_squeeze,
                         "pcie_mode": a.pcie_mode,   # 11/22: --pcie-mode
                         "gpu_device": a.gpu_device,   # 0.3.1 P2-5: --gpu-device
                         **({k: getattr(a, k, None) for _, k, _, _ in CS.ONCE} if CS else {})})   # 12/07: この起動だけの切り替え
        H._sync_ctx.cli_kv(s, a.kv_format, H)   # 11/15 係 C: --kv
    except (ValueError, KeyError) as e:
        say(f"設定に誤りがあります：{e}")
        return 2
    _once = CS.once_given(a) if CS else {}      # 12/07: 渡した旗（auto も含む）．auto.json の "once" と会話の中継の LONG_SAVE_ONCE に使う
    s["_once"] = _once
    # 12/19 エンジン 3（0.3.0 P3a-b．design-0300\move-lock-table-e3.md の表 2 の 1 と 5）: データの置き場の移動が済んでいない間・移動の後で古い
    # 中継が生きている間・削除の途中は，エンジンを起こさない．訳は，何かを書く前（下の番号の付け替えの前）に聞く．sync.py が先に起動の印を
    # 書いているので，「自分の印を書く → 相手の印を読む」の順になっている
    import sync_move
    _why = None if a.dry else sync_move.why_not("start", os.path.dirname(H.path("models-state", "x")), os.path.dirname(H.path("run", "x")), H._proc_created)
    if not a.dry:        # 12/14 #18c: run を読み書きできなければ（0.2.0 の restrict の締め出し），ACL を戻して利用者の SID で絞り直す
        H.ensure_run_access(say)
    if not a.stop and not _why:       # P3a-b: 断る時は番号を settings.json に書き戻さない（切り替えと重ならないように）／11/18 W12: ふさがっている番号は空いている番号に替える（--stop は書かれている番号のまま止める．--dry は書かない）
        H.ensure_ports(s, say, persist=not a.dry)
    PORT = s["api_port"]
    want = "auto" if s["model"] in (None, "auto") else s["model"]
    gui = not a.api_only
    key, key_later = lan_setup(s, a.host, a.api_key, a.dry, say)   # 11/27 エンジン 3（m1127-use-lanapi）
    result = {"ok": False, "mode": "api-only" if a.api_only else "gui", "settings": s}

    def done(code, **more):
        result.update(more, ok=code == 0, code=code)
        if JSON_OUT:
            _out(json.dumps(result, ensure_ascii=False))   # 12/07（レビュー T2）: --json の結果も同じ守りで
        return code

    # P3a（表 2 の 1）: 断る時．--gui の時は dsh と画面の中継だけ起こして，画面で訳と「続ける・元に戻す」を見せる（会話の中継は start_dsh が
    # 飛ばす）．一部しか無い置き場でモデルを開かない
    if _why:
        say(sync_move.WHY_TEXT[_why] + "。")
        if gui and not a.no_gui:
            ok = H.start_dsh(s, say)
            return done(0 if ok else 6, moving=_why, engine=None, engine_started=False, url=f"http://127.0.0.1:{s['relay_port']}/m/",
                        **({} if ok else {"error": H.DSH_ERROR or "dsh か会話の画面の中継が起きませんでした"}))
        return done(5, moving=_why, error=sync_move.WHY_TEXT[_why])
    import sync_env      # 11/15 夜: 対応外の PC では起こさずに理由を返す（終了コード 8．アプリの枠の「起動の失敗」に出る）
    ev = sync_env.check()
    _gd_sel = s.get("gpu_device")
    if _gd_sel and _gd_sel != "auto" and not sync_env.requested_backend() and not _cli_explicit_engine:
        ev, _gd_ch, _gd_warn = sync_env.apply_gpu_device(ev, _gd_sel)
        if _gd_warn:
            say("  ！" + _gd_warn)
            result["gpu_device_warning"] = _gd_warn
        elif _gd_ch:
            say(f"  設定 gpu_device={_gd_ch['id']}（{_gd_ch['name']}）を使います。")
            result["gpu_device"] = _gd_ch["id"]
    if not ev["ok"]:
        for it in ev["blockers"]:
            say("この PC では使えません。" + sync_env.text(it, sync_i18n.lang()))
        envj = {k: ev[k] for k in ("ok", "blockers", "warnings")}
        if gui and not a.no_gui and not a.dry:
            # 11/15 夜: --gui は dsh と中継だけ起こし，会話の画面（/m/env）で理由を見せる（エンジンは起こさない．初回のモデルなしと同じ扱い）
            ok = H.start_dsh(s, say)
            url = f"http://127.0.0.1:{s['relay_port']}/m/"
            if ok and a.open:
                say("  " + open_gui(url=H.gui_url(s)))
            return done(0 if ok else 6, unsupported=True, engine=None, engine_started=False, env=envj, url=url,
                        **({} if ok else {"error": H.DSH_ERROR or "dsh か会話の画面の中継が起きませんでした"}))
        return done(sync_env.EXIT_UNSUPPORTED, error="unsupported", env=envj)
    for it in ev["warnings"]:
        say("  ！" + sync_env.text(it, sync_i18n.lang()))
    if s["api_host"] not in ("127.0.0.1", "localhost", "::1") and not key and not key_later:
        say("ほかの機器から使うには API の鍵が必要です。PC で sync key new と入力すると作れます。")
        quiet("（--api-key か環境変数 STRATA_API_KEY でも渡せます）")
        return done(2)
    os.makedirs(ROOT, exist_ok=True)
    if a.stop:
        return done(stop_engine(PORT, fast=bool(getattr(a, "fast_stop", False))))
    if health() and not a.dry:
        say("エンジンはすでに起動しています。")
        # 12/04 エンジン 3（検閲解除の直し 1．管理の GO 17:31）: 使い回すエンジンは前の設定のまま．「拒否を減らす」を変えた後なら，そう言う
        # （0.1.3・0.1.4 では黙って使い回し，入にしても効かないままになりえた）．文は下書き（本人の確認待ち）
        try:
            _rs = refusal_state()
            if refusal_differs(_rs):
                say("  「拒否を減らす」の設定は、動いているエンジンにはまだ効いていません。Strata を起動し直すと効きます。")
                result["refusal_pending"] = _rs
        except Exception:     # noqa: BLE001  知らせで起動を止めない
            pass
        if CS:                                   # 12/07: この起動だけの旗は，使い回すエンジン・会話の中継には届かない
            _na = CS.not_applied(_once, engine_reused=True, proxy_reused=gui and listening(s["proxy_port"]), relay_skipped=not gui)
            if _na:
                say("  ！" + CS.not_applied_text(_na))
                result["once_not_applied"] = [f for f, _ in _na]
        for line in api_info(s["api_host"], PORT, bool(key)):
            quiet(line)
        if gui:
            write_head_name(None)      # 11/18 W11: 動いているモデルは choice.json（前の起動が残した）から
            # 12/04 エンジン 3（長文脈の型）: 動いているエンジンが長い文脈で起きていれば，dsh の窓もその長さに（設定の context は普通の長さの
            # まま．start_dsh が窓の長さの変わった dsh を起こし直す）
            try:
                _run = H._sync_ctx.running(H)
                if _run and int(_run.get("context") or 0) > H.LONG_SESSION_TOKENS:
                    s["context"] = int(_run["context"])
                    s["kv_format"] = _run.get("kv_format") or s.get("kv_format")
            except Exception:     # noqa: BLE001
                pass
            if not H.start_dsh(s, say):
                return done(6, error=H.DSH_ERROR or "dsh か会話の画面の中継が起きませんでした")
            if a.open:
                say("  " + open_gui(url=H.gui_url(s)))
        return done(0, engine="already-up", url=f"http://127.0.0.1:{s['relay_port']}/m/" if gui else None)
    # 11/15 app1115: はじめて（モデルか共通の部品が無い）: GUI なら dsh と会話の画面だけ起こす（画面がダウンロードの案内を出す）
    ms = H.models_state()
    if not ms["ready"]:      # 12/04 エンジン 3（Melc）: 起動できるモデルが無い（前は「pack が無いか，任意でない部品が 1 つでも無い」）
        say("モデルがまだ入っていません。" if not ms["installed"] else "必要な部品がまだ入っていません。")
        quiet(f"（モデル: {', '.join(ms['installed']) or 'なし'}，足りない共通の部品: {', '.join(ms['missing_shared']) or 'なし'}）")
        if gui and not a.dry:
            ok = H.start_dsh(s, say)
            url = f"http://127.0.0.1:{s['relay_port']}/m/"
            if ok and a.open:
                say("  " + open_gui(url=H.gui_url(s)))
            if ok:
                say("  会話の画面からダウンロードしてください。")
            elif not H.DSH_ERROR:      # 12/14 #18: start_dsh が止まった訳（部品と番号）を出した時は，それを窓の最後の行（枠の赤い文）に残す
                say("  会話の画面を起動できませんでした。")
            return done(0 if ok else 6, first_run=True, engine=None, missing=ms, url=url,
                        **({} if ok else {"error": H.DSH_ERROR or "dsh か会話の画面の中継が起きませんでした"}))
        return done(4, first_run=True, error="モデルか共通の部品がまだありません（sync up --gui で画面を開いてダウンロード）", missing=ms)
    # 11/26 エンジン 3（0.2.0）: 部品の更新（models_patch）が当てている途中で止まっていたら，ネットを使わずに手元の分で前へ進めるか
    # 戻す．どちらもできなければエンジンを起こさない（元と新しいが混ざった重みで動かさない）
    if not a.dry:
        import models_patch
        if not models_patch.guard(H.catalog(), os.path.dirname(H.path("models-state", "x")), say=say):
            return done(8, error="部品の更新が途中で止まっていて、直せませんでした。共通の部品をダウンロードし直してください。")
        # 11/26 本人の決定（案 2）＋ strata-desktop（起動を待たせない）: アプリの更新・入れ直しの後の最初の起動だけ，まだ当てていない
        # 部品の差分を裏の別のプロセスで落とし始める（設定 update_parts．既定 on）．エンジンはこのまま前の部品で起こす
        try:
            models_patch.auto_after_update(H.catalog(), os.path.dirname(H.path("models-state", "x")),
                                           os.path.dirname(H.APP) if H._installed() else None,
                                           enabled=H.effective().get("update_parts", "on") != "off", say=say,
                                           spawn=lambda: models_patch.spawn_prepare(sys.executable, os.path.join(HERE, "sync.py")))
        except Exception as e:     # noqa: BLE001  部品の更新でアプリの起動を止めない
            say("  部品の更新を確認できませんでした。起動は続けます。")
            quiet(f"  （{e}）")
    step_mark(1)                       # 11/27 ⑧: メモリを空ける（10〜30 秒）から 1 段目に数える
    sq = apply_squeeze(s, a.dry)       # 11/16 係 S4: 追い出した後の空き RAM で，下の PC の調べ（RAM の枠）が決まる
    result["squeeze"] = {k: sq.get(k) for k in ("ran", "before_gib", "after_gib", "freed_gib", "seconds", "detail")}
    say_n(1, "PC を調べています（10 秒ほど）…")
    pre = wintune.preflight(PACKS[0]["dir"] if PACKS else None, do_ssd=False)
    if "error" in pre:
        say("PC の状態を読み取れませんでした。")
        quiet("  （" + pre["error"] + "）")
        return done(3, error=pre["error"])
    # 11/18: NVIDIA の GPU が複数のとき，sync_env が選んだ GPU（対応するキットがあり世代が新しく VRAM の大きい物）を先頭にする．
    # 自動設定（choose・起動のやり直しの VRAM の待ち）は先頭の GPU を見るので，選んだ GPU の VRAM で決まる．エンジンもその番号で起こす（make_config）
    _gi = ev["gpu"].get("index") if ev["gpu"].get("vendor") == "nvidia" else None
    if _gi is not None and len(pre.get("gpus") or []) > 1 and 0 <= int(_gi) < len(pre["gpus"]):
        pre["gpus"] = [pre["gpus"][int(_gi)]] + [g for i, g in enumerate(pre["gpus"]) if i != int(_gi)]
        global GPU_IDX
        GPU_IDX = int(_gi)
        say(f"  GPU が {len(pre['gpus'])} 枚あります。{pre['gpus'][0].get('name')} を使います。")
    if ev["gpu"].get("low_vram"):      # 12/27: 小さい VRAM の型で使えるエンジンの部品（choose が見る）
        pre["low_vram"] = ev["gpu"]["low_vram"]
    global RADEON_ENGINE, VULKAN_ENGINE
    _ev_bk = sync_env.backend_for_engine(ev.get("engine"))
    if _ev_bk == "vulkan":
        VULKAN_ENGINE = True
        RADEON_ENGINE = False
        if not pre.get("gpus") or ev["gpu"].get("vendor") != "nvidia" or ev.get("gpu_device"):
            vg = ev["gpu"].get("vram_gib")
            pre["gpus"] = [vulkan_assumed_gpu(ev)]
            say(f"  Vulkan（{ev['gpu'].get('name')}）の VRAM を {vg if vg else '不明'} GiB として設定します。")
    elif ev["gpu"].get("vendor") == "amd" and pre.get("gpus"):
        pre["gpus"] = []      # 11/18 W8: NVIDIA が全部対応外で Radeon を選んだとき，nvidia-smi の GPU（対応外）の値で決めない．下で Radeon の見込みの値を入れる
    if not pre.get("gpus") and ev["gpu"].get("vendor") == "amd" and _ev_bk == "hip":
        RADEON_ENGINE = True
        vg = ev["gpu"].get("vram_gib")
        pre["gpus"] = [radeon_assumed_gpu(ev)]      # 11/22: 診断（sync doctor）と同じ関数に
        say(f"  Radeon（{ev['gpu'].get('name')}）の VRAM を {vg if vg else '不明'} GiB として設定します。")
    _co = coexist_plan(pre) if s.get("coexist") == "on" else None    # 11/27: ほかのアプリと一緒に使う（既定は切）
    pick, why = choose(pre, s["preset"] or "quality", want, s["ram_max_gib"], s["vram_reserve_mib"], _co["keep_gib"] if _co else 0.0,
                       seat_ctx_kv=(s.get("context"), s.get("kv_format")))   # 0.2.1 #14
    # 0.2.2 段 2 の安全版（12/17 本人の決め 12:39）: 枠を決めた後，専門家がファイルに残る時だけ段 2．決め直しは stage2_rechoose_mode:
    # 空いた分で上げる（見張りが効いた回は上げない）か，殺した後も子が残る回は下げる．どちらも同じモデルの時だけ
    sq2 = stage2_after_choose(s, sq, pick, a.dry, pre=pre)
    if sq2 is not None:
        result["squeeze"]["stage2"] = {k: sq2.get(k) for k in ("ran", "need_gib", "floor_gib", "locked_gib", "before_gib", "after_gib", "freed_gib",
                                                              "seconds", "stopped", "tripped", "killed", "child_alive", "unsafe", "auto_off",
                                                              "min_avail_gib", "kernel_base", "kernel_after", "detail")}
        _rm = stage2_rechoose_mode(sq2)
        if _rm:
            pre2 = ram_after_stage2(pre, sq2, strict=_rm == "lower")
            p2, w2 = choose(pre2, s["preset"] or "quality", want, s["ram_max_gib"], s["vram_reserve_mib"], _co["keep_gib"] if _co else 0.0,
                            seat_ctx_kv=(s.get("context"), s.get("kv_format")))
            _b1, _b2 = float((pick or {}).get("budget") or 0), float((p2 or {}).get("budget") or 0)
            if p2 and pick and p2.get("id") == pick.get("id") and (_b2 > _b1 if _rm == "raise" else _b2 < _b1):
                result["squeeze"]["stage2"]["budget_gib"] = [pick.get("budget"), p2.get("budget")]
                pick, why, pre = p2, w2, pre2
            elif _rm == "raise" and p2 and pick and p2.get("id") == pick.get("id") and _b2 == _b1:
                # 0.3.0-beta.5.2 (E2-B52-2): headroom-triggered Stage 2 freed RAM while budget stayed capped (e.g. Balt 17.25 GiB):
                # refresh pre + why[0] so last.json and summary reflect the real post-Stage-2 avail_gib.
                pre = pre2
                if w2:
                    why[0] = w2[0]
            elif _rm == "lower" and pick:     # エンジン 2 13:04 の小 2: 子が残るのに決め直しで下がらなかった時は，選んだモデルの枠を直に下げる
                _p3 = stage2_lower_pick(pick, pre2)
                result["squeeze"]["stage2"]["budget_gib"] = [pick.get("budget"), _p3.get("budget")]
                pick, pre = _p3, pre2
    # 12/10: 長い文脈の型の K/V は利用者の形（sync up --kv，なければ設定の kv_format）．"auto" なら lc_kv の自動
    _kv_set = a.kv_format if a.kv_format is not None else (H.settings_raw().get("kv_format") or "auto")
    try:
        _kv_set = "auto" if str(_kv_set) == "auto" else H._sync_ctx.parse_kv(_kv_set)
    except (ValueError, AttributeError):
        _kv_set = "auto"
    pick, why = long_context_pick(pick, why, s, pre, _co, kv_set=_kv_set)   # 12/04 エンジン 3（長文脈の型）: 入で Melc-L なら 100 万語で選び直す
    if pick and _co:
        pick["coexist"] = _co
        # 11/27 本人の OK（確認箱 gui-coexist-lan-1127．案 A の短い形）: コアの数は画面には細かすぎるので出さない
        why.append(f"ほかのアプリと一緒に使う設定です。RAM を {_co['keep_gib']:g} GiB 残し、CPU と GPU を譲ります。")
    if pick and RADEON_ENGINE and H.OS.IS_WIN and not ev["gpu"].get("integrated"):      # 11/22 P1 + 12/30 E1-P1: skip discrete hip_pin_cap on UMA/integrated (Strix Halo)
        _rt = (pre.get("ram") or {}).get("total_gib")
        pick["hip_pin_cap"] = hip_pin_cap(_rt, ev["gpu"].get("name"))
        _lc = hip_pin_learned(ev["gpu"].get("name"), _rt)      # 11/22 レビュー E1: 前の起動で固定が尽きて下げた上限を引き継ぐ
        if _lc is not None and _lc < pick["hip_pin_cap"]:
            pick["hip_pin_cap"] = _lc
            why.append(f"前の起動で GPU から読める固定が足りなかったので、固定の上限を {_lc:.2f} GiB にします。")   # 11/23 本人の確認: 画面の文は「、。」
        # 11/26（レビュー #13）: 利用者が --ram-max-gib（設定 ram_max_gib）で枠を指したときは，その枠を黙って下げない
        _fx = hip_pin_fix(pick) if s["ram_max_gib"] is None else None
        if _fx:      # 11/22 レビュー L1: 画面には下の why の並びで 1 回だけ出す
            why = [w for w in why if not w.startswith(f"{pick['name']} は全部 RAM と VRAM に載る")]    # レビュー L2: 古くなった文を除く
            # 11/23 本人の確認: 単独の行は「…に**します**（…）。」（やり直しの行の中の並びは「…に（…）」のまま）．画面の文は「、。」
            why.append(_fx.replace(" GiB に（この PC で", " GiB にします（この PC で", 1)
                       + (f"。{pick['name']} の専門家の {shown_on_file(pick)[1]}%（{shown_on_file(pick)[0]} GiB）が SSD に残ります。"
                          if shown_on_file(pick)[0] > 0 else "。"))   # 12/12（(b) 案 1）
    # 11/15: 起動時の tail skip: 設定・引数の tail_skip → preset（7・4 の別名）→ PC のスペックで推奨（R4 か R7）
    sp = None
    if s["tail_skip"]:
        R, rwhy = int(s["tail_skip"]), "指定どおり"
    elif s["preset"]:
        R, rwhy = R_OF[s["preset"]], f"preset {s['preset']} の別名"
    else:
        sp = H.spec()
        if pick and pick.get("shape") in R_MELC_SHAPES and sp.get("recommended_r_melc"):   # 12/18: Melc の勧めは R_MELC_SHAPES の形だけ   # 12/08 エンジン 3（本人 12/06 の決め）: 形のあるモデル（Melc）は Melc の勧め
            R, rwhy = sp["recommended_r_melc"], sp["reason_melc"]
        elif pick and pick.get("shape") and pick.get("shape") not in R_MELC_SHAPES and pick.get("r_rule") != "sync":   # 12/19: Balt は下の Sync の決まり
            # 12/18（エンジン 2 の低 1）: R の勧めのまだ無い形（Mistral など）は省かない R10．Sync の勧めは別のモデルの物なので使わない
            R, rwhy = 10, "このモデルの R の勧めはまだ無いので，省かない"
        else:
            R, rwhy = sp["recommended_r"], sp["reason"]
    if pick and pick.get("tail_off"):      # 12/27: 専門家が VRAM に無い PC では，設定が R4・R7 でも省かない（low_vram_config が順位 0 で起こす）
        R, rwhy = 10, {"total": "この PC では専門家を VRAM に置けず、省くと品質が落ちるため",
                       "seats": "いまは GPU のメモリの空きが少なく、専門家を VRAM に置けないため",
                       "learned": "前の起動で、専門家を VRAM に置けなかったため"}[pick["tail_off"]]
        # 6 GB の PC: 画面には R4・R7 が出たままなので，窓でも言う
        if pick["tail_off"] == "seats":
            say("GPU のメモリの空きが少ないため、この起動では Tail-Skip（R4・R7）が効きません。GPU を使うほかのアプリを閉じて起動し直すと使えます。")
        elif pick["tail_off"] == "learned":
            say("前の起動で GPU のメモリが足りなかったため、この起動では Tail-Skip（R4・R7）が効きません。GPU のメモリに余裕があれば、次の起動から使えます。")
    if pick:
        pick["R"] = R
    why.append(f"起動時の tail skip は R{R}{'（省かない）' if R == 10 else ''}（{rwhy}）．API を別のソフトから使うときだけ効く（dsh の会話は会話ごとのモデルに従う）")
    if sq.get("why"):
        why.insert(1, sq["why"])
    elif sq.get("detail") and s.get("ram_squeeze") == "off":
        why.insert(1, "ほかのアプリの RAM は追い出していません（設定 ram_squeeze が off）")
    if sq2 and sq2.get("why"):      # 0.2.2 段 2 の安全版
        why.insert(2 if sq.get("why") else 1, sq2["why"])
    if in_gui_window():     # 11/27 ②（本人 OK）: 窓には利用者に要る行だけ．理由の内訳は記録に
        for w in why:
            quiet("  ・" + w)
        if pick:
            # 12/04（管理の決め 17:27 の A）: 名指しのモデルの代わりで起こす時は，窓にも必ず出す
            say(f"{pick['fallback_from']} は使えないので、{pick['name']} で起動します。" if pick.get("fallback_from") else f"{pick['name']} で起動します。")
            if shown_on_file(pick)[1] > ON_FILE_OK_PCT:     # 12/12（(b) 案 1）
                say("メモリが足りないため、モデルの一部を SSD から読みます。返事が遅くなることがあります。アプリを閉じると速くなります。")
        if pick and _co:
            say(f"ほかのアプリと一緒に使う設定です。RAM を {_co['keep_gib']:g} GiB 残し、CPU と GPU を譲ります。")
        _freed = float(sq.get("freed_gib") or 0) + float((sq2 or {}).get("freed_gib") or 0)     # 0.2.2: 段 2 の安全版の分も足す
        if (sq.get("ran") or (sq2 or {}).get("ran")) and _freed >= 0.1:
            say(f"メモリを {_freed:.1f} GiB 空けました。")
    else:
        for w in why:
            say("  ・" + w)
    notes = [
        x for x in pre.get("advice", [])
        if not x.startswith("Sync-M は")
        and not x.startswith("ただし")
        and "HwSchMode=" not in x
        and not x.startswith("有効化手順:")
        and not x.startswith("How to enable:")
    ]
    for x in notes:
        if not in_gui_window():
            say("  ！" + x)
            continue
        _m = re.match(r"(.+?)（.+?）が動いている:", x)     # 11/27 ②: 窓には動いているアプリと HDD だけ（短い文で）
        if _m:
            say(f"！{_m.group(1)} が動いています。閉じると速くなります。")
        elif x.startswith("モデルの置き場が HDD"):
            say("！モデルが HDD にあるため遅くなります。SSD に置くと速くなります。")
        else:
            quiet("  ！" + x)
    rec = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "preset": s["preset"], "pick": pick, "why": why, "advice": notes,
           "ram": pre.get("ram"), "gpu": (pre.get("gpus") or [{}])[0], "settings": s}
    if ENGINE_SKIPPED:       # 12/19（P1b-b）: 自動の選びがエンジンの無いモデルを外した（画面と --json の結果へ）
        result["engines_missing"] = list(ENGINE_SKIPPED)
    if VRAM_BLOCKED:         # 12/27: GPU のメモリが足りないモデル（画面と --json の結果へ）
        result["vram_blocked"] = list(VRAM_BLOCKED)
    if pick is None and VRAM_BLOCKED:
        _vt = float((pre.get("gpus") or [{}])[0].get("vram_total_mib") or 0) / 1024
        _b = next((b for b in VRAM_BLOCKED if b["id"] == want), None)
        _msg = vram_need_text(_b, _vt) if _b else "この PC の GPU で動くモデルが、まだ入っていません。会話の画面から、小さいモデルをダウンロードしてください。"
        say("  " + _msg)
        if not a.dry:
            json.dump(rec, open(f"{ROOT}/last.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        if gui and not a.no_gui and not a.dry:       # 対応外の GPU と同じ: 画面だけ起こして，そこで選び直せるようにする
            ok = H.start_dsh(s, say)
            _url = f"http://127.0.0.1:{s['relay_port']}/m/"
            if ok and a.open:
                say("  " + open_gui(url=H.gui_url(s)))
            return done(0 if ok else 6, engine=None, engine_started=False, why=why, url=_url,
                        error=_msg if ok else (H.DSH_ERROR or "dsh か会話の画面の中継が起きませんでした"))
        return done(sync_env.EXIT_UNSUPPORTED, error=_msg, why=why)
    if pick is None:
        json.dump(rec, open(f"{ROOT}/last.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        return done(4, error="手元にモデルがありません", why=why, first_run=True)
    # 12/04 エンジン 3（Melc．管理の決め 16:58）: 形の違うモデル（Melc-L＝q4_lite）は，その形のエンジン（engine-<種類>-<形>）で起こす．
    # 入っていない時と，要る共通の部品（一覧の needs）がそろっていない時は起こさない（本家の shape engine と同じく，起動では何も落とさない）．
    # --engine で exe を名指しした時は，その exe のまま（作者の試し）．下の Radeon の照らしは，この exe の置き場で効く
    _resolved_eng = resolve_engine_for_pick(
        pick,
        ev=ev,
        explicit_engine=(a.engine if _cli_explicit_engine else None),
        gpu_device=s.get("gpu_device"),
    )
    if _resolved_eng.get("backend") == "vulkan":
        VULKAN_ENGINE = True
        RADEON_ENGINE = False
    if pick.get("shape"):
        _se = ({"engine_exe": _resolved_eng["engine_exe"]} if _resolved_eng.get("engine_exe") else None) or H.shape_engine(pick["shape"])
        _part = _resolved_eng.get("part") or f"engine-{H.engine_kind() or LAY.get('engine_kind') or '?'}-{pick['shape']}"
        _no_engine = a.engine == ENGINE and not _se
        # 12/04（エンジン 2 のレビュー 17:23 の 2）: 形のモデルは要る部品を一覧に書く．無ければ起こさない（Sync の部品が渡らないように）
        _no_needs = not pick.get("needs") and not pick.get("self_contained")     # 12/19 (item-m5n-needs): self_contained needs no part
        _lack = H.missing_needs(pick.get("needs"), pack_dir=pick.get("dir"), family=pick.get("family"))
        _msg = (f"{pick['name']} は専用のエンジンで動きます。そのエンジン（{_part}）が入っていません。モデルの一覧から入れるか、sync engines install {_part} を流してください。"
                if _no_engine else
                f"{pick['name']} の一覧の行に、要る部品（needs）が書かれていません。一覧が直るまで起動しません。" if _no_needs else
                f"{pick['name']} に要る部品（{'・'.join(_lack)}）がそろっていません。モデルを落とし直してください。" if _lack else None)
        if _msg:
            say("  " + _msg)
            if not a.dry:
                json.dump(rec, open(f"{ROOT}/last.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            return done(7, error=_msg, missing=([_part] if _no_engine else ["needs"] if _no_needs else _lack))
        if a.engine == ENGINE:
            a.engine = _se["engine_exe"]
            quiet(f"  {pick['name']} は {_part} のエンジンで起こします（{a.engine}）")
    # 12/19 エンジン 3（0.3.0）+ 12/30 Vulkan: 形の無いモデル（Sync）も resolve_engine_for_pick で Vulkan へ解決
    if not pick.get("shape") and a.engine == ENGINE and _resolved_eng.get("engine_exe"):
        a.engine = _resolved_eng["engine_exe"]
    if not pick.get("shape") and a.engine == ENGINE and LAY.get("kind") == "installed" and not os.path.isfile(a.engine):
        _part = _resolved_eng.get("part") or f"engine-{LAY.get('engine_kind') or '?'}"
        _msg = f"{pick['name']} のエンジン（{_part}）が入っていません。モデルの一覧から入れるか、sync engines install {_part} を流してください。"
        say("  " + _msg)
        if not a.dry:
            json.dump(rec, open(f"{ROOT}/last.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        return done(7, error=_msg, missing=[_part])
    # 12/04 エンジン 3（エンジン 2 のレビュー 18:05 の 1）: 形の無いモデルも，要る部品（pick_parts のうち任意でない物）が欠けていれば起こさない
    # （choose は一覧の行のそろわない pack を選ばないので，ここに来るのは一覧に無い作者の packs_extra の行か，選んだ後に消えた時だけ）
    if not pick.get("shape"):
        _lack = H.missing_needs(pick_parts(pick), pack_dir=pick.get("dir"), family=pick.get("family"))
        if _lack:
            _msg = f"{pick['name']} に要る部品（{'・'.join(_lack)}）がそろっていません。会話の画面からダウンロードしてください。"
            say("  " + _msg)
            if not a.dry:
                json.dump(rec, open(f"{ROOT}/last.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            return done(7, error=_msg, missing=_lack)
    # 12/04 エンジン 3（形の照らし．管理の GO 20:28．本家 shape_engine と同じ考え）: 一覧の行の形（shape．無ければ flash_next）と，pack の
    # MANIFEST の shape（欄が無ければ flash_next）と，起こす exe の --geometry が揃うか．合わなければ起こさない（違う形の pack をエンジンに
    # 読ませない．Melc の exe で Sync を，Flash-Next の exe で Melc を起こす取り違えを起動の前に止める）．MANIFEST.json の無い pack は pack の
    # 照らしを，答えない exe（古い exe）と包み（SYNC_ENGINE_CMD）は exe の照らしを飛ばす．文は下書き（本人の確認待ち）
    _gw = pick.get("shape") or "flash_next"
    _gp = H.pack_shape(pick["dir"])
    _ge = None if os.environ.get("SYNC_ENGINE_CMD") else H.engine_geometry(a.engine, save=not a.dry)   # --dry は控えを書かない
    _gbad = [x for x in ((f"pack の形 {_gp}" if _gp is not None and _gp != _gw else None),
                         (f"エンジンの形 {_ge}" if _ge is not None and _ge != _gw else None)) if x]
    result["geometry"] = {"want": _gw, "pack": _gp, "engine": _ge}
    if _gbad:
        _msg = (f"{pick['name']} の形（{_gw}）と，{'・'.join(_gbad)} が合いません。起動しません。"
                f"Sync-Strata を更新するか、モデルを落とし直してください。")
        say("  " + _msg)
        if not a.dry:
            json.dump(rec, open(f"{ROOT}/last.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        return done(7, error=_msg, missing=["geometry"])
    # 12/07（draft-cli-settings-1207 P3）: 言語混在防止の鍵と，この起動だけの旗の記録（auto.json の "once"）．既定では空で auto.json は今と同じ
    _gcfg, _gnotes = CS.guard_config(s, CS.engine_features(LAY.get("server_py"))) if CS else ({}, [])
    for _n in _gnotes:
        say("  ！" + _n)
    _xcfg = dict(_gcfg, **({"once": _once} if _once else {}))
    # 12/04 エンジン 3（検閲解除の直し 3．管理の GO 17:31）: 起動の前の照らし（止めない．言うだけ．文は下書き＝本人の確認待ち）
    # (1)「拒否を減らす」が入なのに方向のファイル（engine\data）が無い（前は黙って付けなかった）・2 本目だけ無い（黙って 1 本だった）
    # 12/05（② の下書き）: 選んだモデルの元の方向（H.refusal_files）で照らす．形のあるモデルも同じ（前は形のあるモデルを照らさなかった）
    _rf0 = H.refusal_files(pick.get("base_name"), pick.get("shape")) if s.get("refusal_reduction") == "on" else None
    if s.get("refusal_reduction") == "on":
        if not _rf0:
            say("  ！「拒否を減らす」は入ですが、方向のファイルが見つからないので付けません。Sync-Strata を更新するか、入れ直してください。")
            result["refusal_files"] = "missing"
        elif not _rf0["vector_2"] and not _rf0.get("single_vector_expected") and pick.get("shape") not in M5N_SHAPES:
            say("  ！「拒否を減らす」の 2 本目の方向のファイルが見つからないので、1 本だけ付けます。Sync-Strata を更新するか、入れ直してください。")
            result["refusal_files"] = "one"
        try:                                                  # 12/07（無検閲の直し 2）: 共有の設定で方向が切られている
            if RG and RG.shared_projection_off(f"{ROOT}/cfg"):
                say("  ！Strata の画面で「Experimental speed projection」が切のまま「Use for other apps too」で保存されていて、会話の頼みごとに方向が切られています。")
                result["refusal_shared_off"] = True
        except Exception:                                     # noqa: BLE001
            pass
    # (2) engine（serve と engine\data）と，この PC の GPU の engine-<種類>（strata.exe）の版が違う（更新が GPU のエンジンを入れ替えずに
    # 終わった．0.1.0〜0.1.4 の update は黙って飛ばしえた）
    _mm = H.engine_parts_mismatch(a.engine)     # 12/19: これから起こすエンジンの部品と比べる（形のエンジンも）
    if _mm:
        say(f"  ！エンジンの部品の版がそろっていません（engine {_mm[0]}、engine-{_mm[1]} {_mm[2]}）。Sync-Strata の更新をもう一度流すか、sync engines install engine-{_mm[1]} を流してください。")
        result["engine_parts_mismatch"] = list(_mm)
    # 12/07（無検閲の直し 3．B2・C1）: 古い strata.exe（2 本目の方向を読まない）と部品の不一致を，画面へ届ける記録に書く
    _rcheck = None
    try:
        if RG:
            _want2 = bool(s.get("refusal_reduction") == "on" and _rf0 and _rf0.get("vector_2"))
            if _want2 and RG.exe_has_cvec2(a.engine) is False:
                say("  ！GPU のエンジン（strata.exe）が古く、2 本目の方向を読みません。Sync-Strata の更新をもう一度流してください。")
                result["engine_no_cvec2"] = True
            _rcheck = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "want_vectors": 2 if _want2 else (1 if _rf0 else 0),
                       "engine_no_cvec2": bool(result.get("engine_no_cvec2")), "parts_mismatch": result.get("engine_parts_mismatch"),
                       "shared_off": bool(result.get("refusal_shared_off"))}
            if not a.dry:                                     # C1: --dry では書かない
                RG.write_check(f"{ROOT}/cfg/refusal_check.json", _rcheck)
    except Exception:                                         # noqa: BLE001  B2: 照らしの例外で起動を止めない
        _rcheck = None
    # 11/26 0.1.5（本人の決定．audit-1119\volunteer-9060xt-c3test-1126-cause.md）: Windows の Radeon のエンジンは，exe の隣に同梱の HIP の
    # ランタイムが要る．Windows は DLL を「exe のフォルダー → System32 → PATH」の順に探すので，隣に無いと AMD のドライバーの
    # System32\amdhip64_7.dll（違う組み立て）を読み，起動の直後の GPU の処理で落ちる（協力者の試験版 4 回，上流の #468・#461・#1261）
    if H.OS.IS_WIN and (not VULKAN_ENGINE) and (not is_vulkan_exe(a.engine)) and (RADEON_ENGINE or str(LAY.get("engine_kind") or "").startswith("hip")) and not os.environ.get("SYNC_ENGINE_CMD"):
        _ed = os.path.dirname(os.path.abspath(a.engine))
        _miss = [n for n in HIP_RUNTIME_BESIDE if not os.path.isfile(os.path.join(_ed, n))]
        if _miss:
            _inst = os.path.dirname(os.path.abspath(ENGINE))
            msg = (f"Radeon のエンジン（{a.engine}）の隣に、同梱の HIP ランタイム（{'・'.join(_miss)}）がありません。このままでは AMD の"
                   f"ドライバーの別の版が読み込まれ、起動に失敗します。エンジンを {_inst} の中に別の名前で置くか、そのフォルダーの "
                   f"{'・'.join(HIP_RUNTIME_BESIDE)} を同じフォルダーに写してから、もう一度起動してください。")
            say("  Radeon 用の部品が見つかりません。Sync-Strata を入れ直してください。")
            quiet("  " + msg)
            if not a.dry:
                json.dump(rec, open(f"{ROOT}/last.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            return done(7, error=msg, missing=_miss)
    pick["kv_format"] = s.get("kv_format")   # 11/15 係 C
    pick["pcie_mode"] = s.get("pcie_mode")   # 11/22: 設定 pcie_mode・--pcie-mode（None＝auto．make_config が表 PCIE_MODE_AUTO で決める）
    pick["session_cache_mode"] = s.get("session_cache_mode")   # 12/27: 設定 session_cache_mode・--session-cache-mode（auto 以外は conv_ssd_first が変えない）
    pick["_hags_mode"] = pre.get("hags_mode")   # 0.3.1 P0-1: pass probed HwSchMode into make_config for CUDA HAGS-off guard
    pick["gpu_device"] = s.get("gpu_device")   # 0.3.1 P2-5: pass persistent/CLI gpu_device into make_config
    pick["_explicit_engine"] = _cli_explicit_engine
    prev_ctx = config_context(f"{ROOT}/cfg/auto.json")      # 11/17 G: 前の起動の文脈の長さ（変わったら画面に出す）
    cfg, log = make_config(pick, a.engine, a.env, s["context"], dry=a.dry, refusal=s.get("refusal_reduction"), extra_cfg=_xcfg, gpu_device=s.get("gpu_device"))
    # 0.3.1 P0-1: Emit clear HAGS OFF warning + Windows Settings enable steps (+ fallback note) on Windows CUDA
    if pick.get("hags_fallback"):
        _hf = pick["hags_fallback"]
        _fb_desc = ", ".join(_hf.get("applied") or []) or None
        for _hl in wintune.hags_warning_lines(_hf.get("mode"), lang=sync_i18n.lang(), fallback=_fb_desc):
            say("  ！" + _hl)
        result["hags_warning"] = _hf
    elif H.OS.IS_WIN and _ev_bk not in ("hip", "vulkan") and pre.get("hags_mode") is not None and pre.get("hags_mode") != 2:
        for _hl in wintune.hags_warning_lines(pre.get("hags_mode"), lang=sync_i18n.lang()):
            say("  ！" + _hl)
        result["hags_warning"] = {"mode": pre.get("hags_mode"), "applied": []}
    if pick.get("low_vram_balt_win_note") and not pick.get("hags_fallback"):
        quiet("  （VRAM 10 GiB 未満の Windows CUDA + Balt v2: WDDM TDR 回避のため E1_W22_MAX_GRAPHS=2 を適用．HAGS オンを推奨．推論中に CUDA error 702 が出る場合は --graphs 0 や Melc v2 をお試しください）")
    if pick.get("dmtp5_missing"):     # 12/27
        why.append("下書きの部品（DMTP-5）が無いので、標準の下書きで起動します。")
    if pick.get("conv_tier") == "ssd":     # 12/27
        why.append("設定どおり、会話のキャッシュは SSD に置きます。" if pick.get("session_cache_mode") == "ssd"
                   else "メモリの余裕が少ないので、会話のキャッシュは SSD に置きます。")
    new_ctx = config_context(cfg)
    if prev_ctx and new_ctx and prev_ctx != new_ctx:
        why.append(f"文脈の長さが前回の {prev_ctx} から {new_ctx} に変わっています。")
        say(f"  文脈の長さが {prev_ctx} から {new_ctx} に変わりました。")
    rec.update(config=cfg, download_if_missing=download_plan(pick))
    if not a.dry:      # 11/26（レビュー #18）: --dry は前の起動の記録（last.json）を書き換えない
        json.dump(rec, open(f"{ROOT}/last.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    picked = {"model": pick["id"], "r": pick["R"], "ram_budget_gib": pick["budget"], "vram_reserve_mib": pick["reserve"], "why": why}
    if a.dry:
        say(f"（--dry: 起動しません．設定は {cfg}）")
        if gui:
            say(f"  dsh {'動いている' if listening(s['dsh_port']) else '止まっている'}，会話の画面の中継（{s['relay_port']}）"
                f"{'動いている' if listening(s['relay_port']) else '止まっている'}．--open なら: {open_gui(dry=True, url=H.gui_url(s))}")
        return done(0, dry=True, pick=picked, config=cfg)
    save_choice(pick, s["relay_port"])
    step_mark(2)
    say_n(2, "dsh は起こしません（--api-only）" if not gui else "会話の画面を起動しています…")
    if CS:                                       # 12/07: エンジンは新しく起こすが，会話の中継は使い回す・起こさない時
        _na = CS.not_applied(_once, engine_reused=False, proxy_reused=gui and listening(s["proxy_port"]), relay_skipped=not gui)
        if _na:
            say("  ！" + CS.not_applied_text(_na))
            result["once_not_applied"] = [f for f, _ in _na]
    if gui:
        write_head_name(pick["name"])      # 11/18 W11: 中継が dsh の頭の「strata-rN」をこの名前に替える（R4・R7 で頭を共有）
        ok = H.start_dsh(s, say)
        quiet("  dsh: " + ("動いています" if ok else "起きませんでした"))   # 11/27 ②: 起きなかった訳は start_dsh が出した
        if not ok:      # 11/16: dsh が起きない（番号を別のプログラムが使っているなど）ならエンジンは起こさずに理由を返す
            return done(6, error=H.DSH_ERROR or "dsh か会話の画面の中継が起きませんでした", pick=picked)
    step_mark(3)
    say_n(3, f"{pick['name']} を読み込んでいます（30 秒〜2 分）…")
    fake = bool(os.environ.get("SYNC_ENGINE_CMD"))
    # 0.3.1 P1-10: Tell session-proxy that launcher startup (engine boot + warm + warm_head) is in progress so
    # pending held user requests stay paused until startup completes (harmless no-op on older proxies; always released).
    _startup_gate = {"on": False, "pp": s["proxy_port"]}

    def _release_startup_gate():
        if _startup_gate["on"]:
            _startup_gate["on"] = False
            _proxy_json(_startup_gate["pp"], "/proxy/startup-end", method="POST", body=b"", timeout=3.0)

    if gui and not fake and listening(s["proxy_port"]):
        if _proxy_json(s["proxy_port"], "/proxy/startup-begin", method="POST", body=b"", timeout=3.0) is not None:
            _startup_gate["on"] = True
            import atexit
            atexit.register(_release_startup_gate)
    # 11/17 F: 起動に失敗した（または席が極端に少ない遅い起動になった）ら，VRAM が空くのを待ち，設定を少しずつ緩めてやり直す（上限 START_ATTEMPTS 回）．
    # 緩めるのは VRAM の予約と RAM の枠だけ．文脈の長さ・K/V の形式は緩めない（本人の決まり）．モデルは替えない（使う人に聞いてから）
    cur = dict(pick)
    tries = []
    for attempt in range(1, START_ATTEMPTS + 1):
        vmode = vram_check_mode()
        if RADEON_ENGINE and H.OS.IS_WIN and not fake and vmode != "off":     # 11/22 P2: ほかのアプリが VRAM を持っていて足りなさそうなら知らせる
            blk = radeon_vram_block(ev["gpu"], cfg)
            for _ in range(2 if (blk and attempt > 1) else 0):   # 止めたばかりのエンジンの VRAM が戻るのを少し待つ
                time.sleep(5)
                blk = radeon_vram_block(ev["gpu"], cfg)
                if not blk:
                    break
            if blk and vmode == "block":
                say("  " + blk["msg"] + "そのアプリを閉じてから、もう一度起動してください。")
                tries.append({"attempt": attempt, "reason": "vram_taken", "free_gib": blk["free_gib"], "need_gib": blk["need_gib"],
                              "apps": blk["apps"], "changes": []})
                rec.update(retries=tries, vram_taken=blk)
                json.dump(rec, open(f"{ROOT}/last.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
                return done(5, error=blk["msg"] + "そのアプリを閉じてから、もう一度起動してください。", vram_taken=blk, pick=picked, retries=tries)
            if blk:      # 11/22 レビュー B1: warn（既定）は文を出して続ける．起動できなかったときは最後にもう一度出す
                if blk["msg"] != (rec.get("vram_warning") or {}).get("msg"):
                    say("  ！" + blk["msg"] + "起動に失敗したり遅くなったりした場合は、そのアプリを閉じてから、もう一度起動してください。")   # 11/23 本人の直し
                rec["vram_warning"] = blk
                result["vram_warning"] = blk
            else:      # 11/26（レビュー #12）: この回に VRAM を持つアプリが無ければ，前の回の警告を残さない
                rec.pop("vram_warning", None)
                result.pop("vram_warning", None)
        t0 = time.time()
        log0 = os.path.getsize(log) if os.path.exists(log) else 0   # 11/17 I-12: 記録は追記．この起動の分だけ読む（前の起動の行を拾って 3 モデルで同じ数字が出ていた）
        up = start_once(cfg, log, s, key, pick)
        text = open(log, "rb").read()[log0 if os.path.getsize(log) >= log0 else 0:].decode("utf-8", "replace") if os.path.exists(log) else ""
        rep = engine_report(text)
        slow = up and not fake and not cur.get("low_vram") and degraded_start(rep, cur.get("seats_gib") or 0, float((pre.get("gpus") or [{}])[0].get("vram_total_mib") or 0) / 1024)
        if up and not fake and RG and _rcheck is not None:   # 12/07（無検閲の直し 4．B1・B2）: 起動の記録で方向の行を照らす
            try:
                _cj = json.load(open(cfg, encoding="utf-8"))          # B1: その回の auto.json（args と env）
                _ac = RG.after_start_check(text, _cj.get("args") or [], _cj.get("env") or {})
                for p in _ac["problems"]:
                    say("  ！起動の記録で: " + p + "。")
                _rcheck["after_start"] = _ac
                RG.write_check(f"{ROOT}/cfg/refusal_check.json", _rcheck)
            except Exception:                                     # noqa: BLE001  B2
                pass
        if up:
            for w in rep.get("warnings", []):
                say("  " + w)
            # 11/27 B: 通った起動の読み込みの山を残す（次の起動の余白．rampeak）．写しの量が読めない・偽のエンジンのときは残さない
            _copy = rep.get("resident_gib") if rep.get("resident_gib") is not None else rep.get("copy_gib")
            if not fake and _copy is not None and LOAD_RAM.get("avail0") is not None:
                _row = rampeak.record(pick["id"], LOAD_RAM["avail0"], LOAD_RAM["min"], _copy, pre["ram"].get("installed_gib") or pre["ram"].get("total_gib"))
                if _row:
                    rec["ram_peak"] = _row
                    quiet(f"  （読み込みの間の空き RAM の最小 {_row['min_avail_gib']} GiB，起こす前 {_row['avail0_gib']} GiB，写し {_row['copy_gib']} GiB）")
            if rep.get("lend"):          # 11/27（C の代わり）: 貸す席のうち RAM に置けた数（#669）を記録に
                rec["lend"] = rep["lend"]
            if rep.get("granted_budget_gib") is not None and rep["granted_budget_gib"] + 0.25 < cur["budget"]:
                quiet(f"  ・メモリの枠は {cur['budget']} GiB を頼みましたが、エンジンは {rep['granted_budget_gib']} GiB しか取れませんでした。")
        # 11/18 E1（本人の決定）: エンジンがコミットで枠を削った PC は，コミットで削られた PC として 1 回だけ起こし直す（commit_restart）
        _cr = commit_restart(cur, rep) if (up and not fake and attempt < START_ATTEMPTS) else None
        if _cr is not None:
            cur.update(_cr)
            cur["commit_restarted"] = True
            hip_pin_fix(cur)      # 11/22 レビュー L7: コミットで下げた枠が固定の上限の少し上に入ったら上限まで（NVIDIA は何もしない）
            say("  Windows のメモリの上限が足りないため、設定を調整して起動し直します。")
            stop_engine(PORT)
            waited, vfree = wait_vram_free(((pre.get("gpus") or [{}])[0].get("vram_free_mib") or 0) - 256)
            tries.append({"attempt": attempt, "reason": "commit", "granted_budget_gib": rep.get("granted_budget_gib"),
                          "vram_wait_s": round(waited, 1), "vram_free_mib": vfree,
                          "changes": [f"RAM の枠 {cur['budget']} GiB", "ファイルの側をファイルのキャッシュ経由で読む",
                                      f"会話を預ける場所の分 {cur['conv_cache_extra_gib']} GiB"]})
            cfg, log = make_config(cur, a.engine, a.env, s["context"], refusal=s.get("refusal_reduction"), extra_cfg=_xcfg)
            picked.update(ram_budget_gib=cur["budget"], vram_reserve_mib=cur["reserve"])
            rec.update(pick=dict(cur), config=cfg, retries=tries)   # 11/26（レビュー #12）: やり直した枠を last.json・メモリの欄にも
            json.dump(rec, open(f"{ROOT}/last.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            continue
        if up and not fake and rep.get("conv_cache_off"):    # 11/18 E1: エンジンの記録で預け置きが off（起こし直しでは変わらない PC）
            say("  会話のキャッシュを置く場所が取れませんでした。別の会話に切り替えて戻ると、読み直しに時間がかかります。")
        if up and not slow:
            break
        if attempt == START_ATTEMPTS:
            if slow:        # 最後の回: 遅いが動いているので，止めずにそのまま使う
                say("  GPU のメモリが足りないため、いつもより遅くなります。")
                quiet(f"  （席 {rep.get('slots')} 個）")
            break
        _sc = serve_crash(f"{ROOT}/server.out") if not up and not fake else None
        if _sc:     # 11/29: serve が Python の例外で落ちた（置き場の抜けなど）．設定を緩めても直らないのでやり直さない
            say("  会話の窓口（serve）が起動の途中で止まりました。設定を変えても直らないため、やり直しません。")
            quiet("  （" + _sc + "）")
            rec["serve_crash"] = _sc
            tries.append({"attempt": attempt, "reason": "serve_crash", "detail": _sc, "changes": []})
            break
        why_fail = "遅い起動（GPU の席 %s 個）" % rep.get("slots") if slow else "起動に失敗"
        say(f"  起動が遅くなりそうなため、起動し直します（{attempt}/{START_ATTEMPTS} 回目）。" if slow
            else f"  起動できませんでした（{attempt}/{START_ATTEMPTS} 回目）。GPU のメモリが空くのを待っています…")
        quiet(f"  （{why_fail}）")
        stop_engine(PORT)
        waited, vfree = wait_vram_free(((pre.get("gpus") or [{}])[0].get("vram_free_mib") or 0) - 256)
        quiet(f"  GPU のメモリの空きは {vfree} MiB です（{waited:.0f} 秒待ちました）。" if vfree is not None else "  GPU のメモリの空きは調べられませんでした。")
        seat_short = slow or bool(rep.get("seat_short"))     # 11/17: 席が足りない形は予約を下げる向きに緩める
        if seat_short and not slow:
            why_fail = "GPU のメモリが足りず、専門家の席を作れませんでした"
        pin_changes = []
        if cur.get("hip_pin_cap") and rep.get("pin_exhausted"):     # 11/22 P1: 固定が尽きた（Windows の Radeon）
            why_fail = "GPU から読める固定のメモリが足りませんでした"
            pin_changes = hip_pin_after_exhausted(cur, rep)
            hip_pin_remember(ev["gpu"].get("name"), (pre.get("ram") or {}).get("total_gib"), cur["hip_pin_cap"])   # レビュー E1
        taken, taken_from = ram_taken(rep) if not up else (None, None)    # 11/25: この回にエンジンが実際に取った RAM の写し
        side = rep.get("fail_side") if not up else None                    # 11/25 15:3x: VRAM 側なら予約 +512，それ以外は RAM を下げる
        # 11/26（レビュー #9）: 固定が尽きて上限と枠を下げた回は，loosen でもう一度 RAM を削らない（前は 1 回のやり直しで二重に下げていた）
        changes = [] if pin_changes else loosen(attempt + 1, cur, seat_short, taken, side)
        _fx = hip_pin_fix(cur)       # 11/22 P1: 緩めた枠が固定の上限の少し上に入ったら上限まで（NVIDIA は何もしない）
        changes = pin_changes + changes + ([_fx] if _fx else [])
        say("  設定を調整して、もう一度起動します。")
        quiet("  （" + ("、".join(changes) if changes else "設定は同じ") + "）")
        tries.append({"attempt": attempt, "reason": why_fail, "slots": rep.get("slots"), "seat_short": seat_short, "vram_wait_s": round(waited, 1), "vram_free_mib": vfree,
                      "ram_taken_gib": taken, "ram_taken_from": taken_from, "fail_side": side, "fail_mark": rep.get("fail_mark") if side else None,
                      "changes": changes})
        if cur.get("low_vram") and (seat_short or side == "vram") and attempt >= 2:     # 12/27: 変える設定が無いので，同じ失敗を繰り返さない
            say("  GPU のメモリが足りません。GPU を使うほかのアプリを閉じてから、もう一度起動してください。")
            break
        cfg, log = make_config(cur, a.engine, a.env, s["context"], refusal=s.get("refusal_reduction"), extra_cfg=_xcfg)
        picked.update(ram_budget_gib=cur["budget"], vram_reserve_mib=cur["reserve"])
        rec.update(pick=dict(cur), config=cfg, retries=tries)   # 11/26（レビュー #12）: やり直した枠を last.json・メモリの欄にも
        json.dump(rec, open(f"{ROOT}/last.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if tries:
        result["retries"] = tries
        rec["retries"] = tries
    if not health():
        _stop = stop_reason.from_log(log, log0)     # 11/27 P5: エンジンが自分で止まったなら，その理由を短く（英語の詳しい行は端末と記録だけ）
        if _stop:
            say("  ！" + _stop["say"])
            quiet("  （" + _stop["code"] + ": " + _stop["detail"] + "）")
            rec["stop"] = _stop
        say("  起動できませんでした。")
        quiet("  記録: " + log)
        if tries:
            say(f"  {START_ATTEMPTS} 回試しましたが、起動できませんでした。")
            quiet("  試した内容: " + " ／ ".join(f"{t['attempt'] + 1} 回目 " + ("、".join(t["changes"]) or "同じ設定") for t in tries) + "。")
        json.dump(rec, open(f"{ROOT}/last.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        smaller = [c for c in PACKS if c["experts_gib"] < pick["experts_gib"] and _has_experts_bin(c["dir"])]
        _vw = rec.get("vram_warning")      # 11/22 レビュー B1: warn で続けて起きなかったときは，VRAM を持つアプリをもう一度知らせる
        if _vw:
            say("  ！" + _vw["msg"] + "そのアプリを閉じてから、もう一度起動してください。")
        _release_startup_gate()
        return done(5, error="エンジンが起きませんでした" + ("。" + _stop["say"].rstrip("。") if _stop else "")
                    + ("。" + _vw["msg"] + "そのアプリを閉じてから、もう一度起動してください。" if _vw else ""), stop=_stop,
                    log=log, pick=picked, suggest_model=smaller[0]["id"] if smaller else None)   # 軽いモデルは聞いてから（替えない）
    text = open(log, "rb").read()[log0 if os.path.getsize(log) >= log0 else 0:].decode("utf-8", "replace") if os.path.exists(log) else ""
    ms_ = re.findall(r"resident ([\d.]+) GiB, pinned ([\d.]+) GiB", text)
    m = ms_[-1] if ms_ else None      # 11/17 I-12: この起動の最後の行
    say(f"  読み込みが終わりました（{time.time() - t0:.0f} 秒）。")
    if m:
        quiet(f"  RAM の写し {m[0]} GiB（GPU から読める固定 {m[1]} GiB）")
    step_mark(4)
    if not fake:
        say_n(4, "最初の返事を速くする準備をしています…")
        ts = time.time()
        pr = av = None
        while time.time() - ts < 120:
            pr, av = page_reads()
            if pr is not None and pr < 300:
                break
        start = os.path.getsize(log)
        _wpp = s["proxy_port"] if gui else None
        _w1 = warm(pick["R"], key, pick, proxy_port=_wpp)
        if _w1:
            warm(pick["R"], key, pick, proxy_port=_wpp)
        d = wintune.diagnose(log, start)
        quiet("  " + (d.get("findings") or [d.get("error", "")])[0])
        # 11/27（4）: 混在 CPU の印と，この起動の腕の温めの測り（decode の tok/s・短い頼みの読みの tok/s）
        if not fake and (rep.get("hybrid") or pick.get("pool_arm")):
            try:
                pool_record(pool_state(), _engine_id(a.engine or ENGINE), rep.get("hybrid"), pick.get("pool_arm"),
                            d.get("tok_s"), read_tok_s(stop_reason.read_from(log, start)))
            except Exception as _e:
                print(f"[sync] warn: pool_record failed: {_e}", file=sys.stderr)
        # 11/30（管理の決め 03:06 の 3）: 1 つの束の腕の温めの測り（働いた形はこの起動の記録の 1 行で確かめる）
        if not fake and pick.get("onephase_arm"):
            try:
                onephase_record(pool_state(), _engine_id(a.engine or ENGINE), pick["onephase_arm"], stop_reason.read_from(log, log0),
                                d.get("tok_s"), read_tok_s(stop_reason.read_from(log, start)))
            except Exception:
                pass
        # 11/27（3）の温めの後の学び（古いエンジンの「Add --vram-reserve-mib」）は 11/30 に外した: rb のエンジンでは当たらず，学びは次の起動の
        # 前に前の起動の記録全体（温めの後の頼みも含む）で読む形（choose の vram_learn_runtime）に替えた
        _stop = stop_reason.from_log(log, start)    # 11/27 P5: 温めの間にエンジンが自分で止まった（見張り・転送の失敗）．前は何も出なかった
        if _stop:
            say("  ！" + _stop["say"])
            quiet("  （" + _stop["code"] + ": " + _stop["detail"] + "）")
            rec["stop"] = result["stop"] = _stop
        wh = warm_head(s, key, pick) if (gui and _w1) else (False, "api-only" if not gui else "warm-skipped")     # 11/18 W11 + 0.3.1 P1-10
        if wh[0]:
            quiet("  最初の会話に備えて，dsh の指示文を裏で読み込んでいます．")
        _release_startup_gate()
        rec.update(after={"page_reads_s": pr, "avail_mib": av, "diagnose": d, "warm_head": wh[1]})
        json.dump(rec, open(f"{ROOT}/last.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    else:
        _release_startup_gate()
    step_mark(5)
    for line in api_info(s["api_host"], PORT, bool(key)):
        quiet(line)
    if not gui:
        # 0.2.2 #5（GitHub #23．作者の決め 12/16 02:1x）: --api-only でエンジンを今の鍵で起こした時，前の普通の起動で動いている
        # 会話の中継・画面の中継・dsh の鍵の指紋が違えば，動いている物だけ起こし直す（止まっている物は起こさない）
        try:
            H.restart_running_for_new_key(s, say)
        except Exception as e:     # noqa: BLE001  起動の結果は変えない．訳は起動の記録に 1 行（エンジン 2 の 02:06 の小 1）
            H._window_log(f"--api-only の鍵の起こし直しで思わぬエラー: {type(e).__name__}: {' '.join(str(e).split())[:200]}")
        say_n(5, "API だけ起こしました．止めるのは: sync down --engine")
        return done(0, pick=picked)
    url = f"http://127.0.0.1:{s['relay_port']}/m/"
    if not listening(s["relay_port"]):
        say("  会話の画面の中継が動いていません。")
        quiet(f"  （番号 {s['relay_port']}）")
        return done(6, error="会話の画面の中継が動いていません", pick=picked)
    if a.open:
        say_n(5, open_gui(url=H.gui_url(s)))
    else:
        say("起動しました。" if in_gui_window() else f"5/5 起動しました。会話の画面: {url}（窓は開いていません。開くのは --open か sync gui-url の URL）")
    if pre["ram"]["total_gib"] <= 33:
        say("  ヒント：RAM が 32 GB 以下の PC では、スマホやタブレットから会話の画面を開くと速くなります。")
    return done(0, pick=picked, url=url)


if __name__ == "__main__":
    sys.exit(main())
