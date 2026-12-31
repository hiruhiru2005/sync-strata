# Sync-Strata

English | [日本語](README.ja.md)

Sync-Strata runs Qwen3.8-Flash-Next (a 125B MoE model) and Qwen4-35B-A3B on a single home PC.
The engine is a fork of [Strata](https://github.com/Niko1221/Strata). The models are **Sync-XS, Sync-S, Sync-M and Sync-L**, Qwen3.8-Flash-Next re-quantized to run faster than upstream's Gyro, and **Melc-L**, a re-quantized Qwen4-35B-A3B.
A chat app ([dsh](https://www.npmjs.com/package/@deepseek-ai/dsh)) comes with the engine, and you can use it from the desktop app, your phone, the command line or an OpenAI-compatible API.

> **Experimental.** Windows and Linux, with NVIDIA RTX 30/40 series supported. The RTX 50 series was confirmed to work on an RTX 5090 (Linux); it has not been checked on Windows. For other GPUs, see the table below. The model and engine formats are not compatible with upstream Strata or llama.cpp.

## Requirements

| | |
|---|---|
| OS | Windows 11, Windows 10 (1803 or later), or 64-bit Linux (glibc 2.28 or later: Ubuntu 20.04, Debian 10, RHEL 8 or later, and so on. The author's machine runs Ubuntu 24.04; other distributions are not checked) |
| GPU | See "Supported GPUs" below |
| NVIDIA driver | R580 or newer (CUDA 13; on Linux 580.95.05 or newer). The GTX 10 series, V100 and Titan V (CUDA 12 engine) need 576.57 or newer on Windows and 575.57.08 or newer on Linux |
| CPU | AVX2 is required. CPUs without AVX-512 work, but chat speed drops by about 10% (measured on the author's PC with AVX-512 not used) |
| RAM | 32 GB is recommended. See the table under "Choosing a model" for the model that fits the RAM in your PC |
| Disk | About 2 GB for the app (plus room for the previous version, which is kept during an update), plus about 28-81 GB per model (Melc-L about 28 GB, Sync-XS about 58 GB, Sync-S about 62 GB, Sync-M about 68 GB, Sync-L about 81 GB; the image-reading part adds about 1 GB). An NVMe SSD is recommended for the models |
| Admin rights, Python, Node | Not needed (they are included) |

### Supported GPUs

Setup checks your GPU and downloads only the matching engine (Windows and Linux).

| GPU | Status |
|---|---|
| NVIDIA RTX 30 and 40 series | Supported |
| NVIDIA RTX 50 series | Confirmed to work on an RTX 5090 (Linux); not checked on Windows |
| NVIDIA RTX 20 and GTX 16 series | Expected to work (not checked on real hardware) |
| NVIDIA GTX 10 series, Tesla P100, Tesla V100 and Titan V (CUDA 12 engine) | Experimental (not checked on real hardware) |
| AMD Radeon RX 6000, 7000 and 9000 series, discrete cards including laptop ones such as the RX 7600M and RX 6700S (HIP engine), on Windows and Linux | Experimental (not checked on real hardware) |
| The integrated Radeon of AMD Ryzen AI Max (Strix Halo: 8060S, 8050S, 8040S), on Windows and Linux | Experimental (not checked on real hardware) |
| NVIDIA data-center Ampere cards such as the A100 | Not checked (the engine may not start) |
| Other integrated GPUs and Intel GPUs (Intel Arc and integrated) | Not supported (an integrated Radeon on Windows stops the GPU at the start of text generation; on Linux, integrated Radeons other than Strix Halo are not supported either) |
| NVIDIA Maxwell or older (GTX 900 series and earlier) | Not supported |
| A GPU with less than 8 GB of memory | Not supported (the engine cannot start, so the app stops with a message) |
| No GPU, or a CPU without AVX2 | Not supported |

- Only one GPU is used, even if the PC has several. Of the supported ones, the one with the most memory is chosen (the newer generation if the memory is the same), because more GPU memory is faster. A supported NVIDIA GPU comes first; if no NVIDIA GPU is supported, a supported Radeon is used.
- Macs are not supported.
- WSL2 (Linux on Windows): the author used it with an NVIDIA GPU to build and check the Linux engine. Running the app there is not checked.
- On a PC with no screen (a server over SSH), start with `sync up --no-gui` (`./sync.sh up --no-gui` on Linux). It starts the engine and dsh without opening a window.

## Install

### Windows

1. Download `SyncStrata-<version>.zip` from [Releases](https://github.com/hiruhiru2005/sync-strata/releases) and unzip it (a path without non-ASCII characters is recommended).
2. Double-click `setup.cmd` inside. It installs only what is missing, so running it again is safe.
3. Open **Sync-Strata** on the desktop. The first screen helps you install a model; pick the recommended one (it downloads from Hugging Face).

### Linux

1. Download `SyncStrata-<version>-linux.zip` from [Releases](https://github.com/hiruhiru2005/sync-strata/releases) and extract it.
2. Run `./setup.sh` in a terminal. Like on Windows, it installs only what is missing.
3. Open **Sync-Strata** from the application menu (an icon is also placed on the desktop). The app goes into `~/.local/share/SyncStrata`, and settings and chats into `~/.config/SyncStrata`.

Options (install location, model folder, repair): [docs/INSTALL.md](docs/INSTALL.md). Moving the app or the models after installing: [docs/STORAGE.md](docs/STORAGE.md). To update from 0.1.x, see "Update and uninstall" below.

## Use

- **Desktop app**: from the desktop icon. When you close the window you can choose "close the app only", "close the app and dsh" or "close everything". Closing only the app keeps the engine and dsh running.
- **Phone**: on the PC's screen, set "Phone connection" to "Same Wi-Fi" and scan the QR code that appears with a phone on the same Wi-Fi. From outside your home, use [Tailscale](https://tailscale.com/). The QR code is a one-time pass that expires in 3 minutes; the long-lived key never leaves the PC. A phone's login ends 30 days after the day it scanned the QR code; when 7 days or fewer are left, a warning appears on the phone's screen and in "Connected devices" on the PC, and you can take a device's login back there. On the same Wi-Fi the connection is not encrypted ([docs/REMOTE.md](docs/REMOTE.md)).
- **Command line**: `sync` in the install folder (`./sync.sh` on Linux). All commands and options are in [docs/CLI.md](docs/CLI.md).
  ```
  sync up              # start the engine and dsh (no window)
  sync up --api-only   # the API only
  sync status          # running? model, speed
  sync chat            # chat in the terminal
  sync down            # stop everything
  ```
- **API**: `http://127.0.0.1:8080/v1` (8080 is the default port; if another program is using it, the app moves to a free port, so `sync api` shows the actual one. OpenAI-compatible `/v1/chat/completions`, `/v1/responses`, `/v1/models`; Anthropic-compatible `/v1/messages`). `sync api` prints the model name and examples. To connect from another device, turn on the setting "Use from other devices (API)" and use the key ([docs/API.md](docs/API.md)).

## Choosing a model

| RAM installed in the PC | Recommended |
|---|---|
| 24 GB or less | **Sync-XS** |
| 32 GB | **Sync-S** (Sync-XS if the VRAM is less than 12 GB) |
| 48 GB | **Sync-M** |
| 64 GB or more | **Sync-L** |

With the default setting ("auto"), the app checks how much RAM is installed and picks the model for that row from the models you have. If the free RAM at that moment is not enough, it does not switch to a smaller model. Instead it warns you that part of the model stays on the SSD and runs slower, and that closing some apps would give RAM back.

**Melc-L** is a model of another family, based on Qwen4-35B-A3B; choose it from the model list (it is for 32 GB of RAM). On a PC where no Sync model fits (16 GB of RAM, for example), the app recommends Melc-L.

Contents and sizes are on each model page: [Sync-XS](https://huggingface.co/hiru2005/Sync-XS), [Sync-S](https://huggingface.co/hiru2005/Sync-S), [Sync-M](https://huggingface.co/sync-strata/Sync-M), [Sync-L](https://huggingface.co/sync-strata/Sync-L), [Melc-L](https://huggingface.co/sync-strata/Melc-L).

## Settings

Every setting defaults to "auto". Change them under "Start settings" in the app (PC or phone) or with `sync settings set <name> <value|auto>`. They apply from the next start.

| Setting | Values | What it does |
|---|---|---|
| tail skip (`tail_skip`) | auto, R4, R7, R10 | Uses fewer experts per token to run faster. R4 is the fastest; R10 skips none (highest quality). Auto picks R4 or R7 for your PC |
| Max context length (`context`) | auto, 32K, 64K, 128K, 256K | How much text the model can handle at once. Longer uses more VRAM. Auto: see the table below |
| Quantization (`kv_format`) | auto, k8v4, k8, k4 | Compression of the conversation memory (K/V). k8v4 is the usual; k4 uses the least VRAM |
| RAM limit (`ram_max_gib`) | auto, a number (GiB) | The most RAM used to hold the model. Lower it to run other apps alongside |
| VRAM to leave free (`vram_reserve_mib`) | auto, a number (MiB) | VRAM kept free for other apps |

With "auto", the context and quantization follow your VRAM:

| VRAM | Max context length | Quantization |
|---|---|---|
| 12 GB or more | 256K | k8v4; k8 (int8) on an NVIDIA GPU with 23 GiB or more |
| 10-11 GB | 128K | k8v4 |
| 8-9 GB | 64K | k4 |

dsh summarizes a chat starting at 163,840 tokens when the context is 262,144 (the smaller of 90% of the context and "context - 65,536 for one reply - 32,768 of margin"). This value is set at every start from your settings, and the same value is shown as "where summarizing starts" in the chat screen.

In the app: "Start settings", then "Context settings"; it shows "up to about N tokens" for the setting (`sync ctx` too). Combinations that do not fit in VRAM cannot be chosen. If a chat grows past the limit and VRAM runs out, it slows down, then stops, and the engine is restarted. Other settings, and OS settings that help speed: [docs/SETTINGS.md](docs/SETTINGS.md). For the settings added in 0.2.0 (long context, mixed-language prevention, refusal reduction, coexistence with other apps, access from other devices), see the [release notes](https://github.com/hiruhiru2005/sync-strata/releases/tag/v0.2.0).

## What happens at start and during chats

- **Memory squeeze**: at start, and once each time you switch models, the app asks each app to return its working memory to Windows and gives it to the model (Windows; on by default). It does not close any app. The amount is shown in the start reason. Turn it off with the `ram_squeeze` setting (see also "Limitations and known issues" below).
- **Chat saves**: the saved state (K/V) that lets a chat resume quickly is kept on the same drive as the models. The total is capped at the smaller of 20 GiB and 10% of the free space on that drive by default. When long chats make large saves, the cap is raised up to 6 times the largest save (at least 10 GiB of the drive is kept free). Beyond the cap, the oldest are deleted. Change the folder and the cap with the `sessions_dir` and `sessions_max_gib` settings.
- **Web search**: the chat screen can search the web. The search engine, [RustXNG](https://github.com/RustXNG/RustXNG) (AGPL-3.0), is not in the release: the first time you search, it is downloaded from the GitLab page its developer publishes and checked against a fixed SHA-256. The dsh plug-in that connects it, [dsh-rustxng](https://github.com/kgmkm/dsh-rustxng), is MIT.

## Update and uninstall

- **Update**: "Update Sync-Strata" in the Start menu on Windows, "Update Sync-Strata" in the application menu on Linux (`~/.local/share/SyncStrata/update.sh` does the same). It replaces only the parts that changed and keeps the previous version ("Roll back Sync-Strata" returns to it). Close the app with "close everything" first. Installs of 0.1.x can be updated to 0.2.1 this way too (from 0.1.0-1115, download `update.cmd` from the release page and run it).
- **Uninstall**: "Uninstall Sync-Strata" in the Start menu on Windows, or in the application menu on Linux (`~/.local/share/SyncStrata/uninstall.sh`). It asks whether to delete the models and your settings and chats (the default keeps them).

Updates and uninstalls never delete models, settings or chats unless you say so.

## Benchmarks

The table below shows 0.2.0 values measured on the author's PC (RTX 3080, Linux; speeds in tok/s). Comparisons with upstream Strata's quantizations and with 0.1.4 are in the [release notes](https://github.com/hiruhiru2005/sync-strata/releases/tag/v0.2.0).

| Model | KL | decode | prefill 4k | prefill 32k |
|---|---:|---:|---:|---:|
| Melc-L | 0.1457 | 248.3 | 4,005 | 4,198 |
| Sync-XS | 0.2851 | 135.7 | 1,985 | 2,344 |
| Sync-S | 0.2268 | 128.2 | 1,884 | 2,315 |
| Sync-M | 0.1642 | 111.6 | 1,424 | 2,147 |
| Sync-L | 0.1025 | 37.4 | 974 | 1,955 |

- Environment: Ryzen 7 7800X3D, 32 GB of RAM, RTX 3080 12 GB, Ubuntu 24.04.
- Settings: R10 (tail skip 0, no layers skipped). STRATA_AUX_CPUS=auto (the 0.2.0 default on Linux).
- Speed method: jbench. decode is the geometric mean of 10 items: five kinds of generation (English text, Japanese text, code, JSON, copying a text) at temperature 0 and 0.7. prefill is reading 4k and 32k tokens. Each value is the median of 3 runs (2 for Sync-M's prefill), by the engine's clock.
- KL: the same text is given to the original model (Q8_0) and to each model, and the probabilities they give are compared (smaller is closer to the original). The Sync models (Qwen3.8-Flash-Next) were measured on 1,400 places in 8 areas, Melc-L (Qwen4-35B-A3B) on 320 places. The original models differ, so the KL of Melc-L and of the Sync models cannot be compared.
- Values on an RTX 5090 (Linux) are in the release notes.
- Speed depends a lot on the PC, especially the amount of RAM, the SSD and what else is running.

## Limitations and known issues

- The GPUs checked are the NVIDIA RTX 30/40 series and the RTX 5090 (Linux). RTX 20, GTX 16, the RTX 50 series on Windows, GTX 10, V100, Titan V and Radeon are not checked on real hardware (table above). Mac, Intel GPUs and integrated GPUs are not supported (only the integrated Radeon of Ryzen AI Max, i.e. Strix Halo such as the 8060S, is supported experimentally on both Windows and Linux). An integrated Radeon on Windows stops the GPU at the start of text generation. On a PC with both a discrete Radeon and an integrated Radeon, the discrete one is used.
- The image-reading part is optional; to use it, download it from the app (about 1 GB). Images are read on the CPU by default. The first image takes a few seconds, because the image-reading part is started for it.
- In long conversations, R10 can become much slower than R4 and R7 (we are still looking into this).
- Since 0.2.1, the memory push-out only asks each app to return its working memory to Windows (rarely, Windows could stop after the earlier step that pushed other apps' memory out). If the app is slower than before on a PC with little RAM, set the user environment variable SYNC_RAM_SQUEEZE_STAGE2 to 1 (in Command Prompt: setx SYNC_RAM_SQUEEZE_STAGE2 1) and start the app again to go back to the previous push-out.
- Apps that use a lot of GPU or memory bandwidth slow it down a lot (CPU contention is handled automatically). `sync doctor` shows which apps are using them.
- Running on the GPU that also drives your display leaves less VRAM.
- On Radeon (the HIP engine), a test on an unsupported integrated Radeon (Ryzen 7000 series) on Linux showed that GPU work can run out of order and corrupt replies (for example, all zeros). Until this is fixed, Sync-Strata turns on a setting that waits for each GPU step to finish (`AMD_SERIALIZE_KERNEL=2`) on Radeon on Linux by default; reading prompts can be a little slower. Whether this happens on discrete Radeon cards and Strix Halo is not checked.
- On Radeon on Windows, users' RX 9070 XT and RX 9060 XT showed that the setting above stops at the first message, and that the RX 9000 series cannot start because GPU virtual memory (VMM) fails. From 0.1.2, Radeon on Windows uses `AMD_SERIALIZE_KERNEL=0`, `STRATA_HIP_VMM=0` and `STRATA_QL_DMA_GPUFLAG=0` by default (the author has no Radeon running Windows and has not tested this).
- Do not use `STRATA_HIP_PROMPT_F16=1`, which the engine suggests on Radeon: with the Sync models it corrupts replies.
- Part of the calibration text was made from the author's own chat logs (see "Calibration" below).

## Calibration

The models were calibrated on public text (code, documentation, encyclopedia articles, several languages, agent traces) and on some text made from the author's own chat logs. The calibration text is not distributed.

## Support (optional)

Sync-Strata is free and will stay free. If you would like to support it, there is a donation page ([Ko-fi](https://ko-fi.com/hiruhiru2005)).

- A donation is a thank-you only. You get nothing in return: no perks, no priority support, no feature promises.
- Development and support are the same whether or not you donate.
- Donations are meant for development and learning costs, but there is no promise on how they are used.
- Donations are generally non-refundable.
- Donating does not change the license terms of the app, the models or any component (including the Qwen Community License 1.0).

## Credits

- [Strata](https://github.com/Niko1221/Strata) by Niko1221 and the Strata contributors (MIT): the engine and the app are a fork of it.
- Web search uses [RustXNG](https://github.com/RustXNG/RustXNG) (AGPL-3.0). It is not in the release: the first time you search, a pinned file is downloaded from the GitLab page its developer publishes and checked against its SHA-256. The dsh plug-in that connects it, [dsh-rustxng](https://github.com/kgmkm/dsh-rustxng), is MIT.
- [agentionai](https://huggingface.co/agentionai): the Gyro format and kernels, and the Gyro-S weights (the shared parts are cut from them).
- [Qwen](https://huggingface.co/Qwen/Qwen3.8-Flash-Next): the original models, Qwen3.8-Flash-Next and [Qwen4-35B-A3B](https://huggingface.co/Qwen/Qwen4-35B-A3B).
- [Unsloth](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF) (Apache-2.0): the Qwen4-35B-A3B GGUF. The shared parts of Melc-L ([Melc-shared](https://huggingface.co/hiru2005/Melc-shared)) include two of its files as they are (the second file of UD-Q4_K_XL, and the image-reading part mmproj-BF16).
- [dsh](https://www.npmjs.com/package/@deepseek-ai/dsh) by DeepSeek (MIT): the chat app.
- [llama.cpp / ggml](https://github.com/ggml-org/llama.cpp) (MIT), [Project Maya](https://github.com/mw00/project-maya) (MIT), [Tauri](https://tauri.app/) (MIT / Apache-2.0), [Zen Kaku Gothic New](https://github.com/googlefonts/zen-kakugothic) (SIL OFL 1.1).
- Every bundled part and its license: [LICENSES.md](LICENSES.md).

## License

- Sync-Strata's code: [MIT](LICENSE), the same as upstream Strata.
- The Sync models (Sync-XS, Sync-S, Sync-M, Sync-L and the shared parts): the [Qwen Community License 1.0](https://huggingface.co/Qwen/Qwen3.8-Flash-Next) of the original model. It requires the model name to be shown in commercial products with more than 100 million monthly active users or US$20 million monthly revenue, and a separate license from Qwen for commercial use in a Model-as-a-Service or AI work assistant (coding or office) business. Read the full text on the [Qwen3.8-Flash-Next page](https://huggingface.co/Qwen/Qwen3.8-Flash-Next).
- Melc-L and its shared parts (Melc-shared): Apache-2.0, the license of the original model [Qwen4-35B-A3B](https://huggingface.co/Qwen/Qwen4-35B-A3B). The Unsloth files in Melc-shared are also under Apache-2.0.
- Bundled parts: their own licenses ([LICENSES.md](LICENSES.md)).
