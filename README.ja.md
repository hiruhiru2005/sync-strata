# Sync-Strata

[English](README.md) | 日本語

Sync-Strata は、Qwen3.8-Flash-Next（125B の MoE）と Qwen4-35B-A3B を、家庭の PC 1 台で動かすアプリです。
エンジンは [Strata](https://github.com/Niko1221/Strata) のフォークです。モデルは、Qwen3.8-Flash-Next を本家の Gyro より速く動くように量子化し直した **Sync-XS・Sync-S・Sync-M・Sync-L** と、Qwen4-35B-A3B を量子化し直した **Melc-L** を使います。
会話の画面（[dsh](https://www.npmjs.com/package/@deepseek-ai/dsh)）とエンジンが同梱されていて、GUI・スマホ・CLI・OpenAI 互換の API から使えます。

> **試験版です。** Windows と Linux、NVIDIA の RTX 30・40 系に対応しています。RTX 50 系は、RTX 5090（Linux）で動作を確認しました（Windows では未確認です）。ほかの GPU は下の表を参照してください。モデルとエンジンの形式は、本家 Strata や llama.cpp とは互換がありません。

## 動作環境

| 種類 | 条件 |
|---|---|
| OS | Windows 11、Windows 10（1803 以降）、または 64 ビットの Linux（glibc 2.28 以降。Ubuntu 20.04・Debian 10・RHEL 8 以降など。作者の実機は Ubuntu 24.04 で、ほかのディストリビューションは未確認） |
| GPU | 下の「対応 GPU」の表 |
| NVIDIA のドライバー | R580 以上（CUDA 13。Linux は 580.95.05 以上）。GTX 10 系・V100・Titan V（CUDA 12 版）は Windows 576.57 以上・Linux 575.57.08 以上 |
| CPU | AVX2 が必要です。AVX-512 が無い CPU でも動きますが、会話の速さが 1 割ほど落ちます（作者の PC で AVX-512 を使わずに測定した値） |
| RAM | 32 GB を推奨します。積んでいる RAM に合うモデルは、下の「モデルの選択」の表を参照してください |
| 空き容量 | アプリ 約 2 GB（更新の間は前の版を 1 つ残すので、その分も）＋ モデル 1 つにつき約 28〜81 GB（Melc-L 約 28 GB、Sync-XS 約 58 GB、Sync-S 約 62 GB、Sync-M 約 68 GB、Sync-L 約 81 GB。画像の読み取りの部品を入れると約 1 GB 増えます）。モデルは NVMe の SSD に置くことを推奨します |
| 管理者の権限・Python・Node | 必要ありません（アプリに含まれています） |

### 対応 GPU

setup が PC の GPU を調べて、合うエンジンだけをダウンロードします（Windows・Linux とも）。

| GPU | 状態 |
|---|---|
| NVIDIA RTX 30 系・40 系 | 対応 |
| NVIDIA RTX 50 系 | RTX 5090（Linux）で動作を確認（Windows では未確認） |
| NVIDIA RTX 20 系・GTX 16 系 | 動く見込み（実機では未確認） |
| NVIDIA GTX 10 系・Tesla P100・Tesla V100・Titan V（CUDA 12 版のエンジン） | 試験的な機能（実機では未確認） |
| AMD Radeon RX 6000・7000・9000 系の単体の GPU（RX 7600M・RX 6700S などのノート用も。HIP 版のエンジン）。Windows・Linux とも | 試験的な機能（実機では未確認） |
| AMD Ryzen AI Max の内蔵 Radeon（Strix Halo。8060S・8050S・8040S）。Windows・Linux とも | 試験的な機能（実機では未確認） |
| A100 などのデータセンター向けの NVIDIA の GPU（Ampere） | 未確認（エンジンが起動しないことがあります） |
| 上のほかの内蔵 GPU・Intel の GPU（Intel Arc・内蔵） | 非対応（Windows の内蔵 Radeon は、文章の生成の最初で GPU が停止します。Linux でも、Strix Halo のほかの内蔵 Radeon は対応外です） |
| NVIDIA の Maxwell 以前（GTX 900 系以前） | 非対応 |
| メモリが 8 GB 未満の GPU | 非対応（エンジンが起動できないので、アプリが理由を出して停止します） |
| GPU が無い PC、AVX2 が無い CPU | 非対応 |

- GPU が何枚あっても、使うのは 1 枚だけです。対応する GPU のうち、メモリが一番多い GPU（同じなら新しい世代）を選びます（GPU のメモリが多いほど速いためです）。対応する NVIDIA の GPU を先に選び、NVIDIA が全部対応外のときは、対応する Radeon を使います。
- Mac には対応していません。
- WSL2（Windows の中の Linux）: 作者は NVIDIA の GPU で、Linux 版のエンジンを組んで確認するのに使いました。アプリをその中で動かすことは確認していません。
- 画面の無い PC（SSH でつなぐサーバーなど）は、`sync up --no-gui`（Linux は `./sync.sh up --no-gui`）で起動します。ウィンドウは開かず、エンジンと dsh だけを起動します。

## 導入

### Windows

1. [Releases](https://github.com/hiruhiru2005/sync-strata/releases) から `SyncStrata-<版>.zip` をダウンロードして展開します（パス名に日本語が含まれない場所を推奨します）。
2. 中の `setup.cmd` をダブルクリックします。足りないコンポーネントだけをインストールするので、何度実行しても同じ結果になります。
3. デスクトップの **Sync-Strata** を開きます。最初はモデルをダウンロードする案内が出るので、推奨されたモデルを選んでください（Hugging Face からダウンロードします）。

### Linux

1. [Releases](https://github.com/hiruhiru2005/sync-strata/releases) から `SyncStrata-<版>-linux.zip` をダウンロードして展開します。
2. 端末で `./setup.sh` を実行します。Windows と同じく、足りないコンポーネントだけをインストールします。
3. アプリのメニュー（デスクトップにも置きます）の **Sync-Strata** を開きます。アプリは `~/.local/share/SyncStrata` にインストールされ、設定と会話は `~/.config/SyncStrata` に保存されます。

細かい選択肢（インストール先・モデルの保存先・修復）は [docs/INSTALL.ja.md](docs/INSTALL.ja.md)、インストールした後に保存先を変える方法は [docs/STORAGE.ja.md](docs/STORAGE.ja.md) にあります。0.1.x からの更新は、下の「更新と削除」を参照してください。

## 使用方法

- **GUI**: デスクトップのアイコンから。ウィンドウを閉じるときに「GUI だけ閉じる／GUI と dsh を閉じる／全部閉じる」を選べます。GUI だけ閉じても、エンジンと dsh は動き続けます。
- **スマホ**: PC の画面の設定で「スマホからの接続」を「同じ Wi-Fi」にし、出てきた QR を同じ Wi-Fi のスマホで読み取ります。外出先からは [Tailscale](https://tailscale.com/) を使います。QR は 3 分・1 回きりの合い言葉で、長く使える鍵は PC の外に出ません。スマホのログインは QR を読んだ日から 30 日で切れ、残りが 7 日以内になるとスマホの画面と PC の「接続中の端末」に警告が出ます。端末は PC の「接続中の端末」から取り消せます。同じ Wi-Fi の中では通信は暗号化されません（[docs/REMOTE.ja.md](docs/REMOTE.ja.md)）。
- **CLI**: インストール先の `sync`（Linux では `./sync.sh`）から。全部のコマンドと引数は [docs/CLI.ja.md](docs/CLI.ja.md) にあります。
  ```
  sync up              # エンジンと dsh を起動する（ウィンドウは開かない）
  sync up --api-only   # API だけ
  sync status          # 動いているか・モデル・速さ
  sync chat            # 端末で会話する
  sync down            # 全部停止する
  ```
- **API**: `http://127.0.0.1:8080/v1`（8080 は既定のポート番号です。ほかのプログラムが使っていると空いているポート番号に変更されるので、実際のポート番号は `sync api` で分かります。OpenAI 互換の `/v1/chat/completions`・`/v1/responses`・`/v1/models`、Anthropic 互換の `/v1/messages`）。モデル名とつなぎ方の例は `sync api` で表示されます。ほかの機器からつなぐときは、設定「ほかの機器から使う（API）」を有効にし、鍵を使います（[docs/API.ja.md](docs/API.ja.md)）。

## モデルの選択

| PC に積んでいる RAM | 推奨モデル |
|---|---|
| 24 GB 以下 | **Sync-XS** |
| 32 GB | **Sync-S**（VRAM が 12 GB 未満なら Sync-XS） |
| 48 GB | **Sync-M** |
| 64 GB 以上 | **Sync-L** |

設定が「自動」（既定）なら、アプリが積んでいる RAM の量を調べて、手元にあるモデルからこの表の行のモデルを選びます。そのときの空き RAM が足りなくても、小さいモデルには切り替えません。代わりに、モデルの一部が SSD に残って遅くなること、閉じると RAM が戻るアプリがあることを注意として出します。

**Melc-L** は、Qwen4-35B-A3B を元にした別の系統のモデルで、モデルの一覧から選んで使います（RAM 32 GB 向け）。どの Sync も収まらない PC（RAM 16 GB など）では、画面は Melc-L を勧めます。

モデルの中身と大きさは Hugging Face の各ページにあります: [Sync-XS](https://huggingface.co/hiru2005/Sync-XS)・[Sync-S](https://huggingface.co/hiru2005/Sync-S)・[Sync-M](https://huggingface.co/sync-strata/Sync-M)・[Sync-L](https://huggingface.co/sync-strata/Sync-L)・[Melc-L](https://huggingface.co/sync-strata/Melc-L)。

## 設定

どの項目も「自動」が既定です。GUI（PC・スマホ）の「起動の設定」か、`sync settings set <名前> <値|auto>` で変えられます。次の起動から効きます。

| 項目 | 選べる値 | 説明 |
|---|---|---|
| tail skip（`tail_skip`） | 自動・R4・R7・R10 | 1 トークンごとに使う専門家の数を減らして速くします。R4 が最も速く、R10 は省きません（品質は R10 が最も高い）。自動は PC に合わせて R4 か R7 |
| 最大コンテキスト長（`context`） | 自動・32K・64K・128K・256K | 一度に扱える長さ。長いほど VRAM を使います。自動の値は下の表 |
| 量子化（`kv_format`） | 自動・k8v4・k8・k4 | 会話の記憶（K/V）の圧縮。ふだんは k8v4、k4 は VRAM がいちばん少なく済みます |
| RAM の上限（`ram_max_gib`） | 自動・数（GiB） | モデルのコピーに使う RAM の上限。ほかのアプリを並べて使うときに下げます |
| VRAM の空け（`vram_reserve_mib`） | 自動・数（MiB） | ほかのアプリのために空けておく VRAM |

自動のときのコンテキストと量子化は、VRAM で次のように決まります。

| VRAM | 最大コンテキスト長 | 量子化 |
|---|---|---|
| 12 GB 以上 | 256K | k8v4。NVIDIA の GPU で 23 GiB 以上は k8（int8） |
| 10〜11 GB | 128K | k8v4 |
| 8〜9 GB | 64K | k4 |

dsh の会話の要約は、文脈が 262,144 のとき 163,840 トークンから始まります（文脈の 9 割と、「文脈 － 返事の上限 65,536 － 余白 32,768」の小さい方）。この値は設定に合わせて起動のたびに決まり、会話の画面の「要約が始まる長さ」にも同じ値が出ます。

GUI では「起動の設定」→「コンテキスト設定」で選べ、「この設定だと約 N トークンまで」が出ます（`sync ctx` でも見られます）。VRAM に収まらない組み合わせは選べません。会話がこの長さを超えて VRAM が足りなくなると、遅くなってから停止し、エンジンが再起動されます。ほかの項目と、速さを出すための OS の設定は [docs/SETTINGS.ja.md](docs/SETTINGS.ja.md) にあります。0.2.0 で増えた設定（長い文脈・言語混在防止・拒否の低減・ほかのアプリとの併用・ほかの機器からの利用）は、[リリースノート](https://github.com/hiruhiru2005/sync-strata/releases/tag/v0.2.0) を参照してください。

## 起動と会話の仕組み

- **メモリの追い出し**: 起動のとき、そしてモデルを切り替えるときに 1 回だけ、各アプリの作業用のメモリを Windows に返させて、モデルに回します（Windows。既定で有効）。アプリは閉じません。追い出した量は起動の理由の欄に出ます。設定 `ram_squeeze` で無効にできます（下の「制限と既知の問題」も参照してください）。
- **会話のキャッシュ**: 会話の続きを速く始めるためのキャッシュ（K/V）は、モデルと同じドライブに置きます。合計の上限は、既定で 20 GiB と、そのドライブの空きの 1 割の小さい方です。長い会話のキャッシュが大きいときは、いちばん大きいキャッシュの 6 倍まで広げます（ドライブの空きは 10 GiB 以上残します）。超えると古い順に削除されます。保存先と上限は設定 `sessions_dir`・`sessions_max_gib` で変えられます。
- **ウェブ検索**: 会話の画面から検索を使えます。検索エンジンの [RustXNG](https://github.com/RustXNG/RustXNG)（AGPL-3.0）は配布物に含めず、初めて検索するときに、開発者が公開している GitLab から取得し、固定の SHA-256 で検証します。dsh への差し込み [dsh-rustxng](https://github.com/kgmkm/dsh-rustxng) は MIT です。

## 更新と削除

- **更新**: Windows はスタートメニューの「Sync-Strata の更新」、Linux はアプリのメニューの「Sync-Strata の更新」（`~/.local/share/SyncStrata/update.sh` でも同じ）。変わったコンポーネントだけを置き換え、前のバージョンを 1 つ残します（「前の版に戻す」で戻せます）。アプリを「全部閉じる」で閉じてから実行してください。0.1.x からも、この手順で 0.2.1 に更新できます（0.1.0-1115 からは、リリースのページの `update.cmd` をダウンロードして実行してください）。
- **削除**: Windows はスタートメニューの「Sync-Strata を消す」、Linux はアプリのメニューの「Sync-Strata を消す」（`~/.local/share/SyncStrata/uninstall.sh`）。モデルと設定・会話を削除するかは、その場で聞きます（既定は残す）。

モデル・設定・会話は、更新でも削除でも、聞かれない限り削除されません。

## 測定

下の表は、作者の PC で測定した 0.2.0 の値です（RTX 3080・Linux。速さの単位は tok/s）。本家 Strata の量子化との比較と、0.1.4 との比較は、[リリースノート](https://github.com/hiruhiru2005/sync-strata/releases/tag/v0.2.0) にあります。

| モデル | KL | decode | prefill 4k | prefill 32k |
|---|---:|---:|---:|---:|
| Melc-L | 0.1457 | 248.3 | 4,005 | 4,198 |
| Sync-XS | 0.2851 | 135.7 | 1,985 | 2,344 |
| Sync-S | 0.2268 | 128.2 | 1,884 | 2,315 |
| Sync-M | 0.1642 | 111.6 | 1,424 | 2,147 |
| Sync-L | 0.1025 | 37.4 | 974 | 1,955 |

- 測定環境：Ryzen 7 7800X3D、RAM 32 GB、RTX 3080 12 GB、Ubuntu 24.04。
- 設定：R10（tail skip 0＝層を飛ばさない設定）。STRATA_AUX_CPUS=auto（0.2.0 の Linux の既定）。
- 速さの測定方法：jbench。decode は 5 種類の生成（英語の文・日本語の文・コード・JSON・文の書き写し）を温度 0 と 0.7 で測った 10 項目の幾何平均、prefill は 4k・32k トークンの読み込みです。各値は 3 回（Sync-M の prefill は 2 回）の中央値（エンジンの時計）です。
- KL：同じ文章で、元のモデル（Q8_0）と各モデルが出す確率を比べた値です（小さいほど元のモデルに近い）。Qwen3.8-Flash-Next の Sync は 8 分野・1,400 か所、Qwen4-35B-A3B の Melc-L は 320 か所の文章で測定しました。元のモデルが違うので、Melc-L と Sync の KL は比べられません。
- RTX 5090（Linux）での値は、リリースノートにあります。
- 速さは PC（とくに RAM の量・SSD・裏で動くアプリ）で大きく変わります。

## 制限と既知の問題

- 対応を確認した GPU は、NVIDIA の RTX 30・40 系と RTX 5090（Linux）です。RTX 20・GTX 16 系、Windows の RTX 50 系、GTX 10 系、V100・Titan V、Radeon は実機で確認していません（上の表）。Mac・Intel の GPU・内蔵 GPU には対応していません（Ryzen AI Max の内蔵 Radeon〔Strix Halo。8060S など〕だけは Windows・Linux とも試験的に対応します）。Windows の内蔵 Radeon は、文章の生成の最初で GPU が停止します。単体の Radeon と内蔵 Radeon の両方がある PC では、単体の Radeon を使います。
- 画像の読み取りの部品は任意で、使う場合は画面からダウンロードします（約 1 GB）。画像は既定で CPU で読みます。最初の 1 枚は読み取りの部品を起動するため、数秒かかります。
- 長い会話では、R10 は R4・R7 より大きく遅くなることがあります（調査を続けています）。
- 0.2.1 から、メモリの追い出しは、各アプリの作業用のメモリを Windows に返させる段だけになりました（以前の、ほかのアプリのメモリを押し出す段の後に、まれに Windows が停止することがあったためです）。RAM の少ない PC で以前より遅くなった場合は、ユーザー環境変数 SYNC_RAM_SQUEEZE_STAGE2 を 1 に設定して（コマンドプロンプトで setx SYNC_RAM_SQUEEZE_STAGE2 1）、アプリを起動し直すと、以前の追い出しに戻ります。
- ほかのアプリが GPU やメモリ帯域を多く使うと、速さが大きく落ちます（CPU の取り合いには自動で対処します）。`sync doctor` で、いま使っているアプリが分かります。
- 画面を描く GPU と同じ GPU で動かすと、使える VRAM が減ります。
- Radeon（HIP 版）では、GPU の処理の順番がずれて返事が崩れる（すべて 0 になるなど）ことを、対応外の内蔵 Radeon（Ryzen 7000 系）の Linux での試しで確認しました。直るまでの避け方として、Linux の Radeon では処理ごとに完了を待つ設定（`AMD_SERIALIZE_KERNEL=2`）を既定で有効にしています（prompt の読み込みが少し遅くなることがあります）。単体の Radeon と Strix Halo で起きるかは未確認です。
- Windows の Radeon では、上の設定で最初のメッセージのときに止まること、RX 9000 系で GPU のメモリーの仕組み（VMM）が使えず起動できないことが、利用者の方の RX 9070 XT・RX 9060 XT で分かりました。0.1.2 から、Windows の Radeon では `AMD_SERIALIZE_KERNEL=0`・`STRATA_HIP_VMM=0`・`STRATA_QL_DMA_GPUFLAG=0` を既定にしています（作者の手元に Windows で動く Radeon が無いため、作者は試していません）。
- エンジンが Radeon で勧める `STRATA_HIP_PROMPT_F16=1` は、Sync のモデルでは返事が崩れるため使わないでください。
- 量子化の較正に使った文章の一部は、作者自身の会話の記録から作りました（下の「較正」）。

## 較正

モデルの量子化の較正には、公開されている文章（コード・文書・百科事典・多言語の文・エージェントの記録）と、作者自身の会話の記録から作った文章の一部を使いました。較正に使った文章は配布しません。

## 応援（任意）

Sync-Strata は無料で、これからも無料です。応援していただける方のために、寄付の窓口を用意しています（[Ko-fi](https://ko-fi.com/hiruhiru2005)）。

- 寄付は応援の気持ちとして受け取るだけで、対価（特典・優先対応・機能の約束・サポートの優先）はありません。
- 寄付の有無で、開発やサポートの内容は変わりません。
- 寄付は開発環境や学習の費用に充てる予定ですが、使い道は約束できません。
- いただいた寄付は、原則として返金できません。
- 寄付によって、アプリ・モデル・コンポーネントのライセンス（Qwen Community License 1.0 など）の条件が変わることはありません。

## 謝辞

- [Strata](https://github.com/Niko1221/Strata)（Niko1221 と Strata の貢献者、MIT）: エンジンとアプリはこのフォークです。
- ウェブ検索には [RustXNG](https://github.com/RustXNG/RustXNG)（AGPL-3.0）を使います。本体は配布物に含めず、初めて検索するときに、開発者が公開している GitLab から固定のファイルを取得し、SHA-256 で検証します。dsh への差し込み [dsh-rustxng](https://github.com/kgmkm/dsh-rustxng) は MIT です。
- [agentionai](https://huggingface.co/agentionai): Gyro の形式とカーネル、Gyro-S の重み（共通のコンポーネントはここから切り出しています）。
- [Qwen](https://huggingface.co/Qwen/Qwen3.8-Flash-Next): 元のモデル Qwen3.8-Flash-Next と [Qwen4-35B-A3B](https://huggingface.co/Qwen/Qwen4-35B-A3B)。
- [Unsloth](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF)（Apache-2.0）: Qwen4-35B-A3B の GGUF。Melc-L の共通の部品（[Melc-shared](https://huggingface.co/hiru2005/Melc-shared)）に、そのうちの 2 つのファイル（UD-Q4_K_XL の 2 つ目のファイルと、画像の読み取りの部品 mmproj-BF16）をそのまま含めています。
- [dsh](https://www.npmjs.com/package/@deepseek-ai/dsh)（DeepSeek、MIT）: 会話の画面。
- [llama.cpp / ggml](https://github.com/ggml-org/llama.cpp)（MIT）、[Project Maya](https://github.com/mw00/project-maya)（MIT）、[Tauri](https://tauri.app/)（MIT／Apache-2.0）、[Zen Kaku Gothic New](https://github.com/googlefonts/zen-kakugothic)（SIL OFL 1.1）。
- 同梱するすべてのコンポーネントとライセンスは [LICENSES.md](LICENSES.md) にあります。

## ライセンス

- Sync-Strata のコード: [MIT](LICENSE)（本家 Strata と同じ）。
- Sync のモデル（Sync-XS・Sync-S・Sync-M・Sync-L と共通のコンポーネント）: 元のモデルに合わせて [Qwen Community License 1.0](https://huggingface.co/Qwen/Qwen3.8-Flash-Next)。月間 1 億人か月 2,000 万ドルを超える商用の製品での表示の義務と、Model as a Service や AI のコーディング・事務の助手の事業での商用には Qwen の別の許諾が必要、という条件があります。全文は [Qwen3.8-Flash-Next のページ](https://huggingface.co/Qwen/Qwen3.8-Flash-Next) を読んでください。
- Melc-L と共通の部品（Melc-shared）: 元のモデル [Qwen4-35B-A3B](https://huggingface.co/Qwen/Qwen4-35B-A3B) に合わせて Apache-2.0。Melc-shared の Unsloth のファイルも Apache-2.0 です。
- 同梱のコンポーネント: それぞれのライセンス（[LICENSES.md](LICENSES.md)）。
