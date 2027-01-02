# Sync-Strata

[English](README.md) | 日本語

![Sync-Strata v0.3.0](docs/v0.3.0/00-teaser-0300-front.png)

Sync-Strata は、**Mistral-5-Nano（95B の MoE）**・**Qwen3.8-Flash-Next（~128B の MoE）**・**Qwen4-35B-A3B** を、家庭の PC 1 台で動かすアプリです。
エンジンは [Strata](https://github.com/Niko1221/Strata) のフォークです。v0.3.0 では量子化とエンジンを **FITQ v2.0.0** へ刷新し、**Balt v2**（Mistral-5-Nano）・**Sync v2**（Qwen3.8-Flash-Next）・**Melc v2**（Qwen4-35B-A3B）の **3 系統 × 4 サイズ（S / M / L / XL、計 12 モデル）** を用意しています。
会話の画面（[dsh](https://www.npmjs.com/package/@deepseek-ai/dsh)）とエンジンが同梱されていて、GUI・スマホ・CLI・OpenAI 互換の API から使えます。

> **v0.3.1 の対応状況**: Windows と Linux に対応し、**NVIDIA CUDA 13**（RTX 30 / 40 / 50 系、`sm_80+`）・**AMD Radeon HIP**（RDNA 2 / 3 / 4、7 ターゲット `-generic` 構成で RX 9060 XT / R9700 等もネイティブ起動）・**Vulkan**（RTX 20 / GTX 16 を含む NVIDIA / AMD / Intel 単体 GPU で **Balt v2**・**Sync v2**・**Melc v2** の全 3 系統に対応、さらに Intel Xe-LPG / AMD Radeon 680M などの内蔵 GPU にも対応）を利用できます。FITQ v2.0.0 のモデルパックは Sync-Strata 0.3.0 以降専用で、本家 Strata や llama.cpp とは互換がありません。

## 動作環境

| 種類 | 条件 |
|---|---|
| OS | Windows 11、Windows 10（1803 以降）、または 64 ビットの Linux（glibc 2.28 以降。Ubuntu 24.04 等で確認） |
| GPU | 下の「対応 GPU」の表（NVIDIA CUDA / AMD Radeon HIP / Vulkan のいずれか） |
| NVIDIA のドライバー | R580 以上（CUDA 13。Linux は 580.95.05 以上）。GTX 10 系・V100・Titan V（CUDA 12 版）は Windows 576.57 以上・Linux 575.57.08 以上 |
| CPU | AVX2 が必要です。AVX-512 や AVX-VNNI がある環境では自動で最適化されます |
| RAM | 32 GB を推奨します（16 GB RAM や内蔵 GPU 環境では Melc v2 S/M が使えます。下の「モデルの選択」を参照） |
| 空き容量 | アプリ 約 2 GB（更新の間は前の版を 1 つ残す分も含む）＋ モデル容量（**Melc v2**: 共有約 14 GiB + パック 7〜16 GiB、**Balt v2**: 共有約 6 GiB + パック 18〜42 GiB、**Sync v2**: 共有約 31 GiB + パック 27〜58 GiB。`Sync-v2-XL` は 2 分割結合のため初回約 115 GiB の空きが必要）。モデルは NVMe の SSD に置くことを推奨します |
| 管理者の権限・Python・Node | 必要ありません（アプリに含まれています） |

### 対応 GPU

setup が PC の GPU を調べて、合うエンジンだけをダウンロードします（Windows・Linux とも）。

| GPU | バックエンド | 状態 |
|---|---|---|
| NVIDIA RTX 30 系・40 系・50 系（`sm_80+`） | CUDA 13（公式バイナリ） | 対応（RTX 3080 12 GB・RTX 3060 Ti 8 GB・RTX 5090 で実機確認済。NVIDIA Vulkan でも **Balt v2**・**Sync v2**・**Melc v2** の全 3 系統に対応） |
| NVIDIA RTX 20 系・GTX 16 系（`sm_75`） | Vulkan（公式バイナリ） | Vulkan 経由で全 3 系統（**Balt v2**・**Sync v2**・**Melc v2**）に対応（Vulkan 環境は Vision 非対応）。公式 CUDA 13 バイナリは `sm_80+` 必須のため、CUDA で試す場合は [sync-strata-engine](https://github.com/hiruhiru2005/sync-strata-engine) から `-DCMAKE_CUDA_ARCHITECTURES=75` でローカルビルドするか `v0.2.1` をご利用ください |
| NVIDIA GTX 10 系・Tesla P100・V100・Titan V | CUDA 12 | 試験的な機能（実機では未確認） |
| AMD Radeon RX 6000 / 7000 / 9000 系・R9700（単体 GPU） | HIP（7 ターゲット `-generic`） | 対応（Linux で R9700 32 GB `gfx1201`・RX 9060 XT 16 GB `gfx1200` を `HSA_OVERRIDE` なしで実機確認済。Windows 版は HIP エンジン提供） |
| AMD Ryzen AI Max 内蔵 Radeon（Strix Halo: 8060S 等） | HIP（UMA 対応） | 対応（UMA メモリ二重計上防止・専用設定を統合） |
| Intel Arc / Intel 内蔵 GPU（Xe-LPG 等）・AMD 内蔵 GPU（Radeon 680M 等） | Vulkan（Option A / C1） | 対応（Intel Core Ultra 7 155U Xe-LPG・Ryzen 7 7735U 680M APU で実機確認済。Vulkan 環境は Vision 非対応） |
| NVIDIA Maxwell 以前（GTX 900 系以前）・AVX2 が無い CPU | — | 非対応 |

- **NVIDIA Vulkan の全 3 系統対応**: 公式の Vulkan バイナリは、NVIDIA GPU（公式 CUDA 13 バイナリが `sm_80+` 必須となる RTX 20 / GTX 16 `sm_75` を含む）および AMD / Intel GPU のいずれでも **Balt v2**・**Sync v2**・**Melc v2** の全 3 系統に対応しています（Vulkan 環境は Vision 非対応）。
- GPU が何枚あっても、使うのは 1 枚だけです。既定では対応する単体 GPU（NVIDIA → AMD HIP → Vulkan）を優先し、Ryzen iGPU と単体 Radeon が混在する環境でも単体 GPU を自動選択します（v0.3.1 以降は設定画面から利用する GPU を手動選択することもできます）。
- Mac には対応していません。
- 画面の無い PC（SSH でつなぐサーバーなど）は、`sync up --no-gui`（Linux は `./sync.sh up --no-gui`）で起動します。ウィンドウは開かず、エンジンと dsh だけを起動します。

## 導入

### Windows

1. [Releases](https://github.com/hiruhiru2005/sync-strata/releases) から `SyncStrata-<版>.zip` をダウンロードして展開します（日本語を含むパスでも動作を確認していますが、短めのパスを推奨します）。
2. 中の `setup.cmd` をダブルクリックします。足りないコンポーネントだけをインストールするので何度実行しても安全で、v0.3.1 以降はランチャーのフォルダをユーザー環境変数 `PATH` へ自動登録します。
3. デスクトップの **Sync-Strata** を開きます。最初は PC の RAM・VRAM に合わせたおすすめモデルの案内が出ます（Hugging Face からダウンロードします）。

> **Windows で `sync` コマンドが見つからない場合**: v0.3.1 の `setup.cmd` はユーザー `PATH` を自動登録しますが、実行前から開いていたコマンドプロンプトや PowerShell には即時には反映されません。新しい端末を開き直すか、`"%LOCALAPPDATA%\Programs\SyncStrata\app\launcher\sync.cmd"` を直接実行してください。

### Linux

1. [Releases](https://github.com/hiruhiru2005/sync-strata/releases) から `SyncStrata-<版>-linux.zip` をダウンロードして展開します。
2. 端末で `./setup.sh` を実行します。Windows と同じく、足りないコンポーネントだけをインストールします。
3. アプリのメニュー（デスクトップにも置きます）の **Sync-Strata** を開きます。アプリは `~/.local/share/SyncStrata` にインストールされ、設定と会話は `~/.config/SyncStrata` に保存されます。

細かい選択肢（インストール先・モデルの保存先・修復）は [docs/INSTALL.ja.md](docs/INSTALL.ja.md)、インストールした後に保存先を変える方法は [docs/STORAGE.ja.md](docs/STORAGE.ja.md) にあります。0.2.x からの更新は下の「更新と削除」を参照してください。

## 使用方法

- **GUI**: デスクトップのアイコンから。ウィンドウを閉じるときに「GUI だけ閉じる／GUI と dsh を閉じる／全部閉じる」を選べます。GUI だけ閉じても、エンジンと dsh は動き続けます。
- **スマホ**: PC の画面の設定で「スマホからの接続」を「同じ Wi-Fi」にし、出てきた QR を同じ Wi-Fi のスマホで読み取ります。外出先からは [Tailscale](https://tailscale.com/) を使います（`sync remote-url` で URL を確認できます）。QR は 3 分・1 回きりの合い言葉で、長く使える鍵は PC の外に出ません（[docs/REMOTE.ja.md](docs/REMOTE.ja.md)）。
- **CLI**: インストール先の `sync`（Linux では `./sync.sh`）から。全部のコマンドと引数は [docs/CLI.ja.md](docs/CLI.ja.md) にあります。
  ```
  sync up              # エンジンと dsh を起動する（ウィンドウは開かない）
  sync up --api-only   # API だけ
  sync status          # 動いているか・モデル・速さ
  sync chat            # 端末で会話する
  sync remote-url      # LAN / Tailscale 接続用の URL を表示する
  sync down            # 全部停止する
  ```
- **API**: `http://127.0.0.1:8080/v1`（OpenAI 互換の `/v1/chat/completions`・`/v1/responses`・`/v1/models`、Anthropic 互換の `/v1/messages`）。実際のポート番号と接続例は `sync api` で表示されます（[docs/API.ja.md](docs/API.ja.md)）。

## モデルの選択

v0.3.0 では、搭載 RAM・dGPU VRAM・iGPU/UMA 構成の組み合わせから自動で最適モデルと適合バッジ（おすすめ / 快適 / SSD併用 / メモリ不足）を案内します。

| 搭載 RAM | iGPU / VRAM 8 GB 以下 | VRAM 10〜16 GB | VRAM 24 GB 以上 |
|---|---|---|---|
| **16 GB** | **Melc v2 S** | **Melc v2 M**（16 GB 時） | **Melc v2 L** |
| **24 GB** | **Melc v2 M** | **Melc v2 L** | **Melc v2 XL** |
| **32 GB** | **Balt v2 S** *(iGPU は Melc v2 L も軽量)* | **Balt v2 M** | **Balt v2 L** |
| **48 GB** | **Balt v2 M** | **Balt v2 L**（8 GB 以上） | **Balt v2 XL** |
| **64 GB** | **Balt v2 L** | **Balt v2 XL**（8 GB 以上） | **Balt v2 XL** |
| **96 GB 以上** | **Balt v2 XL** | **Balt v2 XL** | **Balt v2 XL** |

- **Balt v2**（`Mistral-5-Nano` 95B）: [S](https://huggingface.co/sync-strata/Balt-v2-S) / [M](https://huggingface.co/sync-strata/Balt-v2-M) / [L](https://huggingface.co/sync-strata/Balt-v2-L) / [XL](https://huggingface.co/sync-strata/Balt-v2-XL)（共有: [Balt-v2-shared](https://huggingface.co/sync-strata/Balt-v2-shared)）
- **Sync v2**（`Qwen3.8-Flash-Next` ~128B）: [S](https://huggingface.co/sync-strata/Sync-v2-S) / [M](https://huggingface.co/sync-strata/Sync-v2-M) / [L](https://huggingface.co/sync-strata/Sync-v2-L) / [XL](https://huggingface.co/sync-strata/Sync-v2-XL)（共有: [Sync-v2-shared](https://huggingface.co/sync-strata/Sync-v2-shared)）
- **Melc v2**（`Qwen4-35B-A3B`）: [S](https://huggingface.co/sync-strata/Melc-v2-S) / [M](https://huggingface.co/sync-strata/Melc-v2-M) / [L](https://huggingface.co/sync-strata/Melc-v2-L) / [XL](https://huggingface.co/sync-strata/Melc-v2-XL)（共有: [Melc-v2-shared](https://huggingface.co/sync-strata/Melc-v2-shared)）
- 0.2.x 以前の v1 モデル（`sync-xs/s/m/l`, `melc-l`）は新規一覧には出ませんが、すでに導入済みの場合は UI からそのまま起動・削除できます。

## 設定

どの項目も「自動」が既定です。GUI（PC・スマホ）の「起動の設定」か、`sync settings set <名前> <値|auto>` で変えられます。

| 項目 | 選べる値 | 説明 |
|---|---|---|
| tail skip（`tail_skip`） | 自動・R4・R7・R10 | 1 トークンごとに使う専門家の数を減らして速くします。R10 は省かず最高品質。自動はモデル系統と VRAM に合わせて決定（例：Balt v2 は 10 GB 以上で R10、8 GB で R7、iGPU/8 GB 未満で R4。SSD 併用時は自動で 1 段下げ） |
| 最大コンテキスト長（`context`） | 自動・32K〜256K（Melc v2 は 1M 選択可） | 一度に扱える長さ。VRAM に応じて自動決定（12 GB 以上は 256K、10〜11 GB は 128K、8〜9 GB は 64K） |
| 量子化（`kv_format`） | 自動・fp8・k8v4・k8・k4 | 会話の記憶（K/V）の圧縮。Balt v2 は FP8 KV に対応 |
| RAM の上限 / VRAM の空け | 自動・数値 | ほかのアプリと並べて使うときに調整 |

そのほかの設定（長い文脈 100 万トークン・言語混在防止 `--script-guard auto`・拒否の低減 `--refusal-reduction`・GPU Vision・API 公開など）は [docs/SETTINGS.ja.md](docs/SETTINGS.ja.md) および [v0.3.0 リリースノート](https://github.com/hiruhiru2005/sync-strata/releases/tag/v0.3.0) を参照してください。

## 起動と会話の仕組み

- **メモリの追い出し**: 起動時・モデル切替時に各アプリの作業用メモリを Windows に返させてモデルに回します（既定で有効、`ram_squeeze` で無効化可）。
- **スリープ抑止（Windows Modern Standby / S0ix）**: v0.3.0 から生成・ダウンロード中は `ES_SYSTEM_REQUIRED` で省電力停止を抑止します（無効にする場合は環境変数 `SYNC_PREVENT_SLEEP=0`）。
- **会話のキャッシュ**: K/V キャッシュはモデルと同じドライブに保存されます（既定上限は 20 GiB とドライブ空きの 1 割の小さい方）。
- **ウェブ検索**: 会話の画面から検索を使えます。検索エンジンの [RustXNG](https://github.com/RustXNG/RustXNG)（AGPL-3.0）は配布物に含めず、初めて検索するときに公式の GitHub Releases（`v1.0.0`）から取得し、固定の SHA-256 で検証します。dsh への差し込み [dsh-rustxng](https://github.com/kgmkm/dsh-rustxng) は MIT です。

## 更新と削除

- **更新**: Windows はスタートメニューの「Sync-Strata の更新」、Linux はアプリのメニューの「Sync-Strata の更新」（`~/.local/share/SyncStrata/update.sh`）。変わったコンポーネントだけを置き換え、前の版を 1 つ残します（`rollback.cmd` / 「前の版に戻す」で安全に戻せます）。アプリを「全部閉じる」で閉じてから実行してください。
- **削除**: Windows はスタートメニューの「Sync-Strata を消す」、Linux はアプリのメニューの「Sync-Strata を消す」（`~/.local/share/SyncStrata/uninstall.sh`）。モデル・設定・会話を残すか消すかはその場で選べます。

## 測定

下の表とグラフは v0.3.0 の実機測定値です（Windows 11・RTX 3080 12 GB + RAM 32 GB・CUDA 13、速さの単位は tok/s）。Linux RTX 3080 12 GB フル 3R ベンチマークおよび Balt ライバル比較図は公開直後に追記予定です。

![3系統 12モデルの品質比較（KL vs 容量）](docs/v0.3.0/26-summary-quality-3families.png)

![3系統 12モデルの実行速度比較（RTX 3080・Windows）](docs/v0.3.0/27-summary-speed-3families-3080.png)

![AMD Radeon・Vulkan・省メモリ環境の実機性能](docs/v0.3.0/22-cross-backend-radeon-vulkan.png)

<details>
<summary>詳細ベンチマークグラフ（15 枚：KL vs 容量 / Windows RTX 3080 / Linux RTX 5090）</summary>

![Balt v2 KL vs 容量](docs/v0.3.0/01-kl-size-balt.png)
![Sync v2 KL vs 容量](docs/v0.3.0/02-kl-size-flashnext.png)
![Melc v2 KL vs 容量](docs/v0.3.0/03-kl-size-qwen4.png)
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

| モデル | KL | decode | prefill 4k | prefill 32k |
|---|---:|---:|---:|---:|
| **Balt-v2-S** | 0.0886 | 234.8 | 2,691 | 3,718 |
| **Balt-v2-M** *(32 GB 推奨)* | 0.0400 | 191.4 | 2,115 | 3,572 |
| **Balt-v2-L** | 0.0164 | 80.8 | 726 | 2,858 |
| **Balt-v2-XL** | 0.0068 | 35.3 | 502 | 2,004 |
| **Sync-v2-S** *(32 GB 推奨)* | 0.2543 | 155.7 | 1,882 | 2,723 |
| **Sync-v2-M** | 0.1719 | 101.5 | 1,415 | 2,738 |
| **Sync-v2-L** | 0.1066 | 57.4† | 807† | 2,301† |
| **Sync-v2-XL** | 0.0734 | 33.9 | 535 | 1,916 |
| **Melc-v2-S** | 0.3428 | 370.7 | 4,650 | 5,739 |
| **Melc-v2-M** | 0.2314 | 305.9 | 4,627 | 5,580 |
| **Melc-v2-L** | 0.1426 | 302.1 | 5,196 | 5,751 |
| **Melc-v2-XL** | 0.0962 | 242.5 | 3,763 | 5,368 |

- 測定条件：R10（tail skip 0）・`--refusal-reduction off`・3 回中央値。decode は 10 項目（5 分野 × 温度 2 種）の幾何平均、prefill は 4k / 32k トークン文（キャッシュ無）。
- KL は各系統の元モデルに対する次トークン確率のずれ（Balt v2: BF16 320 窓、Sync v2: Q8_0 1,400 窓、Melc v2: Q8_0 320 窓）。元モデルが異なるため系統をまたいだ KL 比較はできません。
- †`Sync-v2-L` の Win 3080 実測は空き RAM 16 GB 時の値です（空き RAM 19.75 GB 確保時は decode 68.8 / PF32k 2,548 tok/s）。
- Linux RTX 3060 Ti 8 GB（16 GB RAM）では `Melc-v2-S` が 182.3 tok/s、AMD R9700 32 GB HIP では `Balt-v2-M` が 122.4 tok/s、AMD RX 9060 XT 16 GB HIP では `C26` により `Balt-v2-M` 32k prefill が 883 tok/s（3.50 倍）に達しています。

## 制限と既知の問題

- **Vulkan バックエンドでの画像入力（Vision）**: 現バージョンの Vulkan バックエンドでは画像入力は非対応です（Vulkan 環境では不要な `mmproj` のダウンロードを自動スキップします）。
- **`Sync-v2-XL` の初回ダウンロード空き容量**: 2 分割ファイル（`.part00` + `.part01`）を結合・SHA-256 検証してから分割ファイルを削除するため、初回は約 115 GiB の空き容量が必要です。
- **FITQ v2.0.0 の互換性**: v0.3.0 のモデルパックは v0.2.x エンジンでは読み込めません。
- ほかのアプリが GPU やメモリ帯域を多く使うと速さが落ちます（`sync doctor` で確認できます）。
- 量子化の較正に使った文章の一部は、公開データと作者自身の会話記録から作りました（下の「較正」）。

## 較正

モデルの量子化の較正には、公開されている文章（コード・文書・百科事典・多言語の文・エージェントの記録）と、作者自身の会話の記録から作った文章の一部を使いました。較正に使った文章は配布しません。

## 応援（任意）

Sync-Strata は無料で、これからも無料です。応援していただける方のために、寄付の窓口を用意しています（[Ko-fi](https://ko-fi.com/hiruhiru2005)）。

- 寄付は応援の気持ちとして受け取るだけで、対価（特典・優先対応・機能の約束・サポートの優先）はありません。
- 寄付の有無で、開発やサポートの内容は変わりません。
- 寄付は開発環境や学習の費用に充てる予定ですが、使い道は約束できません。
- いただいた寄付は、原則として返金できません。
- 寄付によって、アプリ・モデル・コンポーネントのライセンス条件が変わることはありません。

## 謝辞

- [Strata](https://github.com/Niko1221/Strata)（Niko1221 と Strata の貢献者、MIT）: エンジンとアプリはこのフォークです。
- ウェブ検索には [RustXNG](https://github.com/RustXNG/RustXNG)（AGPL-3.0）を使います。本体は配布物に含めず、初めて検索するときに公式の GitHub Releases（`v1.0.0`）から固定のファイルを取得し、SHA-256 で検証します（PR #30 の `@rima-sayan` さんに感謝します）。dsh への差し込み [dsh-rustxng](https://github.com/kgmkm/dsh-rustxng) は MIT です。
- [Mistral AI](https://mistral.ai/)（Apache-2.0、Attribution: `2026 - Mistral`）: Balt v2 の元モデル `Mistral-5-Nano`。
- [Qwen](https://huggingface.co/Qwen): Sync v2 の元モデル `Qwen3.8-Flash-Next` と Melc v2 の元モデル `Qwen4-35B-A3B`。
- [agentionai](https://huggingface.co/agentionai): Gyro の形式・カーネルおよび共有コンポーネント。
- [Unsloth](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF)（Apache-2.0）: Qwen4-35B-A3B の GGUF（PLE 表・mmproj）。
- [dsh](https://www.npmjs.com/package/@deepseek-ai/dsh)（DeepSeek、MIT）: 会話の画面。
- [llama.cpp / ggml](https://github.com/ggml-org/llama.cpp)（MIT）、[Project Maya](https://github.com/mw00/project-maya)（MIT）、[Tauri](https://tauri.app/)（MIT／Apache-2.0）、[Zen Kaku Gothic New](https://github.com/googlefonts/zen-kakugothic)（SIL OFL 1.1）。
- 実機テストや RX 9060 XT での検証・最適化フィードバックをくださったコミュニティの皆さま。
- 同梱するすべてのコンポーネントとライセンスは [LICENSES.md](LICENSES.md) にあります。

## ライセンス

- Sync-Strata のコード: [MIT](LICENSE)（本家 Strata と同じ）。
- **Balt v2** と共有部品（`Balt-v2-shared`）: 元のモデルに合わせて **Apache-2.0**（Attribution: **`2026 - Mistral`**）。
- **Sync v2**（および既存 v1 Sync）と共有部品: 元のモデルに合わせて [Qwen Community License 1.0](https://huggingface.co/Qwen/Qwen3.8-Flash-Next)。月間 1 億人か月 2,000 万ドルを超える商用の製品での表示の義務と、Model as a Service や AI のコーディング・事務の助手の事業での商用には Qwen の別の許諾が必要、という条件があります。全文は [Qwen3.8-Flash-Next のページ](https://huggingface.co/Qwen/Qwen3.8-Flash-Next) を読んでください。
- **Melc v2**（および既存 Melc-L）と共有部品: 元のモデル [Qwen4-35B-A3B](https://huggingface.co/Qwen/Qwen4-35B-A3B) に合わせて **Apache-2.0**。
- 同梱のコンポーネント: それぞれのライセンス（[LICENSES.md](LICENSES.md)）。
