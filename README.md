# Sync-Strata

English | [日本語](README.ja.md)

![Sync-Strata v0.3.0](docs/v0.3.0/00-teaser-0300-front.png)

Sync-Strata runs **Mistral-5-Nano (95B MoE)**, **Qwen3.8-Flash-Next (~128B MoE)**, and **Qwen4-35B-A3B** on a single home PC.
The engine is a fork of [Strata](https://github.com/Niko1221/Strata). In v0.3.0, the quantization format and engine have been upgraded to **FITQ v2.0.0**, offering **3 families × 4 sizes (12 models total)**: **Balt v2** (`Mistral-5-Nano`), **Sync v2** (`Qwen3.8-Flash-Next`), and **Melc v2** (`Qwen4-35B-A3B`).
A chat app ([dsh](https://www.npmjs.com/package/@deepseek-ai/dsh)) comes with the engine, and you can use it from the desktop app, your phone, the command line, or an OpenAI-compatible API.

> **v0.3.1 platform status**: Supports Windows and Linux across **NVIDIA CUDA 13** (RTX 30/40/50 series, `sm_80+`), **AMD Radeon HIP** (RDNA 2/3/4 with 7-arch `-generic` native support, verified on RX 9060 XT / R9700 with zero `HSA_OVERRIDE_GFX_VERSION`), and portable **Vulkan** (discrete NVIDIA/AMD/Intel GPUs including RTX 20 / GTX 16 across all 3 families **Balt v2**, **Sync v2**, and **Melc v2**, plus Intel Xe-LPG / AMD Radeon 680M iGPUs). FITQ v2.0.0 model packs require Sync-Strata 0.3.0+ and are not compatible with upstream Strata or llama.cpp.

## Requirements

| | |
|---|---|
| OS | Windows 11, Windows 10 (1803 or later), or 64-bit Linux (glibc 2.28 or later; verified on Ubuntu 24.04) |
| GPU | See "Supported GPUs" below (NVIDIA CUDA, AMD Radeon HIP, or Vulkan) |
| NVIDIA driver | R580 or newer (CUDA 13; on Linux 580.95.05 or newer). GTX 10 series, V100 and Titan V (CUDA 12 engine) need 576.57+ on Windows and 575.57.08+ on Linux |
| CPU | AVX2 is required. AVX-512 and AVX-VNNI are used automatically when available |
| RAM | 32 GB is recommended (16 GB RAM and iGPU systems can run Melc v2 S/M; see "Choosing a model" below) |
| Disk | About 2 GB for the app (plus room for the previous version kept during updates), plus model storage (**Melc v2**: ~14 GiB shared + 7–16 GiB pack; **Balt v2**: ~6 GiB shared + 18–42 GiB pack; **Sync v2**: ~31 GiB shared + 27–58 GiB pack; `Sync-v2-XL` needs ~115 GiB free during initial 2-part merge). An NVMe SSD is recommended |
| Admin rights, Python, Node | Not needed (they are included) |

### Supported GPUs

Setup probes your GPU and downloads only the matching engine (Windows and Linux).

| GPU | Backend | Status |
|---|---|---|
| NVIDIA RTX 30, 40 and 50 series (`sm_80+`) | CUDA 13 (official binary) | Supported (verified on real RTX 3080 12 GB, RTX 3060 Ti 8 GB, and RTX 5090; NVIDIA Vulkan is also supported across **Balt v2**, **Sync v2**, and **Melc v2**) |
| NVIDIA RTX 20 and GTX 16 series (`sm_75`) | Vulkan (official binary) | Supported via Vulkan across all 3 families (**Balt v2**, **Sync v2**, **Melc v2**; Vision not supported on Vulkan). The official CUDA 13 binary requires `sm_80+` — local `-DCMAKE_CUDA_ARCHITECTURES=75` builds from [sync-strata-engine](https://github.com/hiruhiru2005/sync-strata-engine) or staying on `v0.2.1` are also possible |
| NVIDIA GTX 10 series, Tesla P100, V100, Titan V | CUDA 12 | Experimental (not checked on real hardware) |
| AMD Radeon RX 6000 / 7000 / 9000 series & R9700 (discrete) | HIP (7-arch `-generic`) | Supported (verified natively on Linux R9700 32 GB `gfx1201` and RX 9060 XT 16 GB `gfx1200` with zero `HSA_OVERRIDE`; Windows HIP builds included) |
| AMD Ryzen AI Max integrated Radeon (Strix Halo: 8060S, etc.) | HIP (UMA-aware) | Supported (includes UMA memory de-duplication and dedicated launch guards) |
| Intel Arc / Intel iGPU (Xe-LPG, etc.) & AMD APU (Radeon 680M, etc.) | Vulkan (Option A / C1) | Supported (verified on real Intel Core Ultra 7 155U Xe-LPG & Ryzen 7 7735U 680M APU; Vision not supported on Vulkan) |
| NVIDIA Maxwell or older (GTX 900 and earlier), CPUs without AVX2 | — | Not supported |

- **NVIDIA Vulkan across all 3 families**: Official Vulkan binaries support **Balt v2**, **Sync v2**, and **Melc v2** on NVIDIA GPUs (including RTX 20 / GTX 16 `sm_75` where the prebuilt CUDA 13 binary requires `sm_80+`), as well as AMD and Intel GPUs (Vision is not supported on Vulkan).
- Only one GPU is used even when multiple GPUs are present. By default, discrete supported GPUs are prioritized (`NVIDIA → AMD HIP → Vulkan`), including systems with both a Ryzen iGPU and a discrete Radeon; starting in v0.3.1 you can also pick a specific GPU manually in Settings.
- Macs are not supported.
- On headless machines (e.g. over SSH), start with `sync up --no-gui` (`./sync.sh up --no-gui` on Linux).

## Install

### Windows

1. Download `SyncStrata-<version>.zip` from [Releases](https://github.com/hiruhiru2005/sync-strata/releases) and unzip it (verified even in non-ASCII paths, though a shorter path is recommended).
2. Double-click `setup.cmd` inside. It installs only what is missing (so re-running it is safe) and registers the launcher directory in your user `PATH` automatically (`v0.3.1+`).
3. Open **Sync-Strata** on the desktop. First launch recommends the best model for your RAM and VRAM (downloaded from Hugging Face).

> **CLI `sync` troubleshooting (Windows)**: Because `setup.cmd` updates your user `PATH` (`v0.3.1+`), if `sync` is not recognized in an already-open terminal, close and reopen Command Prompt / PowerShell, or run `"%LOCALAPPDATA%\Programs\SyncStrata\app\launcher\sync.cmd"` directly.

### Linux

1. Download `SyncStrata-<version>-linux.zip` from [Releases](https://github.com/hiruhiru2005/sync-strata/releases) and extract it.
2. Run `./setup.sh` in a terminal. Like Windows, it installs only what is missing.
3. Open **Sync-Strata** from the application menu (or desktop icon). The app installs into `~/.local/share/SyncStrata`, and settings and chats live in `~/.config/SyncStrata`.

Options (install location, model folder, repair): [docs/INSTALL.md](docs/INSTALL.md). Moving the app or models after installing: [docs/STORAGE.md](docs/STORAGE.md).

## Use

- **Desktop app**: from the desktop icon. On window close you can choose "close the app only", "close the app and dsh", or "close everything".
- **Phone / Remote**: set "Phone connection" to "Same Wi-Fi" and scan the QR code, or use [Tailscale](https://tailscale.com/) remotely (`sync remote-url` prints the URL; [docs/REMOTE.md](docs/REMOTE.md)).
- **Command line**: `sync` in the install folder (`./sync.sh` on Linux; [docs/CLI.md](docs/CLI.md)).
  ```
  sync up              # start the engine and dsh (no window)
  sync up --api-only   # API only
  sync status          # running? model, speed
  sync chat            # chat in the terminal
  sync remote-url      # show LAN / Tailscale URL
  sync down            # stop everything
  ```
- **API**: `http://127.0.0.1:8080/v1` (OpenAI-compatible `/v1/chat/completions`, `/v1/responses`, `/v1/models`; Anthropic-compatible `/v1/messages`). Run `sync api` for the active port and examples ([docs/API.md](docs/API.md)).

## Choosing a model

In v0.3.0, the app automatically recommends the best model and shows per-model fit badges across all 12 models based on your RAM, discrete VRAM, and iGPU/UMA configuration:

| Installed RAM | iGPU / <=8 GB VRAM | 10–16 GB VRAM | 24 GB+ VRAM |
|---|---|---|---|
| **16 GB** | **Melc v2 S** | **Melc v2 M** (16 GB VRAM) | **Melc v2 L** |
| **24 GB** | **Melc v2 M** | **Melc v2 L** | **Melc v2 XL** |
| **32 GB** | **Balt v2 S** *(Melc v2 L is lighter on iGPU)* | **Balt v2 M** | **Balt v2 L** |
| **48 GB** | **Balt v2 M** | **Balt v2 L** (>=8 GB VRAM) | **Balt v2 XL** |
| **64 GB** | **Balt v2 L** | **Balt v2 XL** (>=8 GB VRAM) | **Balt v2 XL** |
| **96 GB+** | **Balt v2 XL** | **Balt v2 XL** | **Balt v2 XL** |

- **Balt v2** (`Mistral-5-Nano` 95B): [S](https://huggingface.co/sync-strata/Balt-v2-S) / [M](https://huggingface.co/sync-strata/Balt-v2-M) / [L](https://huggingface.co/sync-strata/Balt-v2-L) / [XL](https://huggingface.co/sync-strata/Balt-v2-XL) (shared: [Balt-v2-shared](https://huggingface.co/sync-strata/Balt-v2-shared))
- **Sync v2** (`Qwen3.8-Flash-Next` ~128B): [S](https://huggingface.co/sync-strata/Sync-v2-S) / [M](https://huggingface.co/sync-strata/Sync-v2-M) / [L](https://huggingface.co/sync-strata/Sync-v2-L) / [XL](https://huggingface.co/sync-strata/Sync-v2-XL) (shared: [Sync-v2-shared](https://huggingface.co/sync-strata/Sync-v2-shared))
- **Melc v2** (`Qwen4-35B-A3B`): [S](https://huggingface.co/sync-strata/Melc-v2-S) / [M](https://huggingface.co/sync-strata/Melc-v2-M) / [L](https://huggingface.co/sync-strata/Melc-v2-L) / [XL](https://huggingface.co/sync-strata/Melc-v2-XL) (shared: [Melc-v2-shared](https://huggingface.co/sync-strata/Melc-v2-shared))
- Legacy v0.2.x models (`sync-xs/s/m/l`, `melc-l`) are hidden from new downloads, but remain launchable and deletable from the UI if already installed.

## Settings

Every setting defaults to "auto" and can be changed under "Start settings" or via `sync settings set <name> <value|auto>`.

| Setting | Values | What it does |
|---|---|---|
| tail skip (`tail_skip`) | auto, R4, R7, R10 | Skips low-rank experts for higher speed; R10 skips none (highest quality). Auto picks per model family & VRAM (e.g., Balt v2: R10 on >=10 GB VRAM, R7 on 8 GB, R4 on iGPU/<8 GB; auto-steps down 1 tier on SSD spill) |
| Max context length (`context`) | auto, 32K–256K (1M option on Melc v2) | Auto follows VRAM (256K on >=12 GB, 128K on 10–11 GB, 64K on 8–9 GB) |
| Quantization (`kv_format`) | auto, fp8, k8v4, k8, k4 | KV cache compression; Balt v2 supports FP8 KV |
| RAM limit / VRAM reserve | auto, number | Tune headroom when running other apps alongside |

Additional settings (1M context, `--script-guard auto`, `--refusal-reduction`, GPU Vision, API sharing) are documented in [docs/SETTINGS.md](docs/SETTINGS.md) and the [v0.3.0 release notes](https://github.com/hiruhiru2005/sync-strata/releases/tag/v0.3.0).

## What happens at start and during chats

- **Memory squeeze**: on Windows, asks running apps to trim working sets to RAM on start/model switch (on by default; disable with `ram_squeeze`).
- **Modern Standby (S0ix) keep-awake**: on Windows, v0.3.0 uses `ES_SYSTEM_REQUIRED` during generation and downloads to prevent unexpected sleep (opt out via `SYNC_PREVENT_SLEEP=0`).
- **Chat saves**: K/V state cache is stored on the model drive (capped by default at the smaller of 20 GiB and 10% free space).
- **Web search**: the chat screen can search the web using [RustXNG](https://github.com/RustXNG/RustXNG) (AGPL-3.0). It is not bundled in the release: on first search, a pinned release archive is downloaded from official GitHub Releases (`v1.0.0`) and verified against its SHA-256. The dsh plug-in [dsh-rustxng](https://github.com/kgmkm/dsh-rustxng) is MIT.

## Update and uninstall

- **Update**: "Update Sync-Strata" in the Start / application menu (`~/.local/share/SyncStrata/update.sh` on Linux). Replaces only changed components and keeps the previous version (`rollback.cmd` / "Roll back Sync-Strata" restores it cleanly). Close the app with "close everything" first.
- **Uninstall**: "Uninstall Sync-Strata" in the Start / application menu (`~/.local/share/SyncStrata/uninstall.sh`). Lets you choose whether to keep or remove models, settings, and chats.

## Benchmarks

The table and charts below show v0.3.0 real-silicon measurements on **Windows 11, RTX 3080 12 GB + 32 GB DDR5 (CUDA 13)** (speeds in `tok/s`), along with RTX 5090, AMD Radeon R9700 / RX 9060 XT HIP, Vulkan, Intel Xe-LPG, and Ryzen 680M APU highlights. Full Linux RTX 3080 12 GB 3-round benchmarks and Balt rival comparison charts will be appended shortly after release.

![3-Family 12-Model Quality Comparison (KL vs Size)](docs/v0.3.0/26-summary-quality-3families.png)

![3-Family 12-Model Decode Speed Comparison (RTX 3080 Windows)](docs/v0.3.0/27-summary-speed-3families-3080.png)

![AMD Radeon HIP, Vulkan & Low-Memory Real-Hardware Highlights](docs/v0.3.0/22-cross-backend-radeon-vulkan.png)

<details>
<summary>Detailed Benchmark Charts (15 charts: KL vs Size / Windows RTX 3080 / Linux RTX 5090)</summary>

![Balt v2 KL vs Size](docs/v0.3.0/01-kl-size-balt.png)
![Sync v2 KL vs Size](docs/v0.3.0/02-kl-size-flashnext.png)
![Melc v2 KL vs Size](docs/v0.3.0/03-kl-size-qwen4.png)
![Balt v2 Decode RTX 3080 Win](docs/v0.3.0/04-kl-decode-balt-3080-windows.png)
![Balt v2 Decode RTX 5090 Linux](docs/v0.3.0/06-kl-decode-balt-5090-linux.png)
![Sync v2 Decode RTX 3080 Win](docs/v0.3.0/07-kl-decode-flashnext-3080-windows.png)
![Sync v2 Decode RTX 5090 Linux](docs/v0.3.0/09-kl-decode-flashnext-5090-linux.png)
![Melc v2 Decode RTX 3080 Win](docs/v0.3.0/10-kl-decode-qwen4-3080-windows.png)
![Melc v2 Decode RTX 5090 Linux](docs/v0.3.0/12-kl-decode-qwen4-5090-linux.png)
![Balt v2 Prefill 32k RTX 3080 Win](docs/v0.3.0/13-kl-prefill32k-balt-3080-windows.png)
![Balt v2 Prefill 32k RTX 5090 Linux](docs/v0.3.0/15-kl-prefill32k-balt-5090-linux.png)
![Sync v2 Prefill 32k RTX 3080 Win](docs/v0.3.0/16-kl-prefill32k-flashnext-3080-windows.png)
![Sync v2 Prefill 32k RTX 5090 Linux](docs/v0.3.0/18-kl-prefill32k-flashnext-5090-linux.png)
![Melc v2 Prefill 32k RTX 3080 Win](docs/v0.3.0/19-kl-prefill32k-qwen4-3080-windows.png)
![Melc v2 Prefill 32k RTX 5090 Linux](docs/v0.3.0/21-kl-prefill32k-qwen4-5090-linux.png)

</details>

| Model | KL | decode | prefill 4k | prefill 32k |
|---|---:|---:|---:|---:|
| **Balt-v2-S** | 0.0886 | 234.8 | 2,691 | 3,718 |
| **Balt-v2-M** *(32 GB rec.)* | 0.0400 | 191.4 | 2,115 | 3,572 |
| **Balt-v2-L** | 0.0164 | 80.8 | 726 | 2,858 |
| **Balt-v2-XL** | 0.0068 | 35.3 | 502 | 2,004 |
| **Sync-v2-S** *(32 GB rec.)* | 0.2543 | 155.7 | 1,882 | 2,723 |
| **Sync-v2-M** | 0.1719 | 101.5 | 1,415 | 2,738 |
| **Sync-v2-L** | 0.1066 | 57.4† | 807† | 2,301† |
| **Sync-v2-XL** | 0.0734 | 33.9 | 535 | 1,916 |
| **Melc-v2-S** | 0.3428 | 370.7 | 4,650 | 5,739 |
| **Melc-v2-M** | 0.2314 | 305.9 | 4,627 | 5,580 |
| **Melc-v2-L** | 0.1426 | 302.1 | 5,196 | 5,751 |
| **Melc-v2-XL** | 0.0962 | 242.5 | 3,763 | 5,368 |

- Protocol: `R10` (`tail_skip=0`), `--refusal-reduction off`, 3-round medians. Decode is the 10-case geometric mean (5 tasks × 2 temperatures); prefill is uncached 4k / 32k prompt ingestion.
- KL measures next-token divergence against each family's teacher (`Balt v2`: BF16 320w, `Sync v2`: Q8_0 1,400w, `Melc v2`: Q8_0 320w); KL values cannot be compared across different base models.
- †`Sync-v2-L` Win 3080 figure was measured with 16 GB free RAM (`68.8 tok/s` decode / `2,548` PF32k with 19.75 GB free RAM).
- Other verified silicon highlights: Linux RTX 3060 Ti 8 GB (`Melc-v2-S` `182.3 tok/s`), AMD R9700 32 GB HIP (`Balt-v2-M` `122.4 tok/s`), AMD RX 9060 XT 16 GB HIP (`Balt-v2-M` 32k prefill `883 tok/s`, **3.50×** with C26), RTX 3080 Vulkan Option C1 (`Balt-v2-M` 4k prefill `490 tok/s`, **3.66×**).

## Limitations and known issues

- **Vision on Vulkan**: Image input (`strata-vision`) is not yet supported on the Vulkan backend (Vulkan systems automatically skip downloading `mmproj` files).
- **`Sync-v2-XL` initial disk headroom**: Downloading and merging the 2-part split pack (`.part00` + `.part01`) before removing part files requires ~115 GiB of free space during first install.
- **FITQ v2.0.0 compatibility**: v0.3.0 packs cannot be loaded by v0.2.x engines.
- Heavy GPU or memory-bandwidth usage from other apps lowers speed (`sync doctor` helps diagnose).
- Part of the calibration text was built from public datasets plus excerpts from the author's own chat logs (not distributed).

## Calibration

Models were calibrated on public text (code, documentation, encyclopedia articles, multilingual text, agent traces) and selected excerpts from the author's own chat logs. Calibration text is not distributed.

## Support (optional)

Sync-Strata is free and will stay free. If you would like to support it, there is a donation page ([Ko-fi](https://ko-fi.com/hiruhiru2005)).

- Donations are a thank-you only (no perks, priority support, or feature promises).
- Development and support are identical regardless of donations.
- Donations are generally non-refundable and do not alter any software or model license terms.

## Credits

- [Strata](https://github.com/Niko1221/Strata) by Niko1221 and contributors (MIT): engine and app foundation.
- Web search uses [RustXNG](https://github.com/RustXNG/RustXNG) (AGPL-3.0), downloaded on first search from official GitHub Releases (`v1.0.0`) and checked against its pinned SHA-256 (thanks to `@rima-sayan` for PR #30). The dsh plug-in [dsh-rustxng](https://github.com/kgmkm/dsh-rustxng) is MIT.
- [Mistral AI](https://mistral.ai/) (Apache-2.0, Attribution: `2026 - Mistral`): base model `Mistral-5-Nano` for Balt v2.
- [Qwen](https://huggingface.co/Qwen): base models `Qwen3.8-Flash-Next` (Sync v2) and `Qwen4-35B-A3B` (Melc v2).
- [agentionai](https://huggingface.co/agentionai): Gyro format, kernels, and shared components.
- [Unsloth](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF) (Apache-2.0): Qwen4-35B-A3B GGUF (PLE table & mmproj).
- [dsh](https://www.npmjs.com/package/@deepseek-ai/dsh) by DeepSeek (MIT): chat UI.
- [llama.cpp / ggml](https://github.com/ggml-org/llama.cpp) (MIT), [Project Maya](https://github.com/mw00/project-maya) (MIT), [Tauri](https://tauri.app/) (MIT / Apache-2.0), [Zen Kaku Gothic New](https://github.com/googlefonts/zen-kakugothic) (SIL OFL 1.1).
- Community testers who ran hardware verification and provided RX 9060 XT testing & optimization feedback.
- Full bundled dependency list and licenses: [LICENSES.md](LICENSES.md).

## License

- Sync-Strata code: [MIT](LICENSE).
- **Balt v2** and `Balt-v2-shared`: **Apache-2.0** (Attribution: **`2026 - Mistral`**).
- **Sync v2** (and legacy v1 Sync) and shared parts: [Qwen Community License 1.0](https://huggingface.co/Qwen/Qwen3.8-Flash-Next). Read the full license text on the [Qwen3.8-Flash-Next page](https://huggingface.co/Qwen/Qwen3.8-Flash-Next).
- **Melc v2** (and legacy Melc-L) and shared parts: **Apache-2.0** ([Qwen4-35B-A3B](https://huggingface.co/Qwen/Qwen4-35B-A3B)).
- Bundled components: their respective licenses ([LICENSES.md](LICENSES.md)).
