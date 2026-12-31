# Sync-Strata v0.3.0（Linux）の導入・更新・削除

Sync-Strata は、自分の PC の GPU で動くローカルの LLM のアプリです。会話の画面（dsh）と FITQ v2.0.0 エンジンが一緒に入っています。

## 1. 動作環境

| 項目 | 条件 |
|---|---|
| OS | 64 ビットの Linux（glibc 2.27 以降・Ubuntu 22.04 / 24.04 等） |
| GPU | **NVIDIA**: RTX 30 / 40 / 50 系（CUDA 13、ドライバー 580.95.05 以降）。RTX 20 / GTX 16 / GTX 10 系や旧ドライバー環境は自動で **Vulkan** へフォールバック<br>**AMD Radeon**: RX 6000 / 7000 / 9000 系・Strix Halo・Ryzen `gfx1036` iGPU（HIP 7ターゲット `-generic`、`HSA_OVERRIDE_GFX_VERSION` 不要、ROCm 10.2 + `rocm/lib` 同梱）<br>**Intel**: Arc dGPU・Core Ultra Xe-LPG iGPU（Vulkan、導入不要で同梱） |
| RAM | 32 GB を推奨（16 GB 環境は `Melc v2 S/M` が動作） |
| 空き容量 | アプリ本体約 0.6〜2 GB（更新の間は前の版を 1 つ残すため余裕が必要）＋モデル 1 つにつき約 18〜94 GB（`Melc v2`・`Balt v2`・`Sync v2` 3 系統 × S/M/L/XL 計 12 モデル） |
| 管理者の権限（sudo） | 不要 |
| 道具 | unzip か python3 のどちらか。curl か wget は取得時のみ必要 |
| ネットワーク | GPU 専用エンジン（CUDA 13 / HIP）は初回モデル選択時または導入時に自動取得（Vulkan は同梱済み）。モデルの取得時と更新時のみ必要 |

## 2. 導入（初回・修復・別の PC への導入は同じ手順）

1. 落とした `SyncStrata-0.3.0-linux.zip` を展開する（例: `~/Downloads/SyncStrata-0.3.0-linux/`）。
2. 端末でそのフォルダーに入り `./setup.sh`（実行できないときは `sh setup.sh`）。`./setup.sh --help` で使い方。
   - すでに入っている物を調べ、**足りない物・古い物・壊れた物だけ**を入れます。何度流しても同じ結果になります。
   - アプリは `~/.local/share/SyncStrata` に、設定と会話は `~/.config/SyncStrata` に入ります。別の場所にするときは `./setup.sh --app-dir ~/apps/SyncStrata`。
   - GPU 別のエンジン（CUDA 13・HIP）は、手元にモデルがある形かモデル選択時に必要な分だけ更新の置き場から取得します（Vulkan エンジンは `engine` 部品に同梱）。
3. アプリの一覧（またはデスクトップ）の **Sync-Strata** を開くか、`~/.local/share/SyncStrata/app/launcher/sync.sh up --gui --open` を実行してください。

### 手元のモデルの利用

`models/` の中に `balt-v2-m/` や `melc-v2-l/` や `sync-v2-s/` がある並びがあれば、setup が探して見つけ、**落とし直さずに**使います。別の場所は `./setup.sh --models-dir /data/models`。

## 3. 更新・前の版への復元・削除

- 更新: `~/.local/share/SyncStrata/update.sh`（変わった部品だけを取得し SHA-256 検証後に入れ替え。モデルと設定・会話には触れません）。
- 前の版への復元: `rollback.sh`。
- 削除: `uninstall.sh`（モデルと設定・会話は確認してから。既定は残します）。
- 端末からの操作: `~/.local/share/SyncStrata/app/launcher/sync.sh up --api-only` / `sync.sh down --all` / `sync.sh status` / `sync.sh env --json`。
