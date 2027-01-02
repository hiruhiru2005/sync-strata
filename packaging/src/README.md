# Sync-Strata v0.3.1（Windows）の導入・更新・削除

Sync-Strata は、自分の PC の GPU で動くローカルの LLM のアプリです。会話の画面（dsh）と FITQ v2.0.0 エンジンが一緒に入っています。

## 1. 動作環境

| 項目 | 条件 |
|---|---|
| OS | Windows 10（1803 以降）か Windows 11、64 ビット |
| GPU | **NVIDIA**: RTX 30 / 40 / 50 系（CUDA 13、ドライバー 580 以降）。RTX 20 / GTX 16 / GTX 10 系や旧ドライバー環境は自動で **Vulkan** へフォールバック<br>**AMD Radeon**: RX 6000 / 7000 / 9000 系・Strix Halo（HIP 7ターゲット `-generic`、Radeon 680M 等の iGPU は Vulkan）<br>**Intel**: Arc dGPU・Core Ultra Xe-LPG iGPU（Vulkan、導入不要で同梱） |
| RAM | 32 GB を推奨（16 GB 環境は `Melc v2 S/M` が動作） |
| 空き容量 | アプリ本体約 0.6〜2 GB（更新の間は前の版を 1 つ残すため余裕が必要）＋モデル 1 つにつき約 18〜94 GB（`Melc v2` 系統・`Balt v2` 系統・`Sync v2` 系統の 3 系統 × S/M/L/XL 計 12 モデル。共有ファイルは同系統内で 1 回のみ取得）。モデルの保存先は高速な SSD（NVMe）を推奨 |
| 管理者の権限・PC の Python や Node | 不要（全てアプリに同梱） |
| ネットワーク | GPU 専用エンジン（CUDA 13 / HIP）は初回モデル選択時または導入時に自動取得（Vulkan は同梱済み）。モデルの取得時と更新時に必要 |

## 2. 導入（初回・修復・別の PC への導入は同じ手順）

1. 落とした `SyncStrata-0.3.1.zip` を展開する（例: `D:\Downloads\SyncStrata-0.3.1\`）。
2. 中の `setup.cmd` をダブルクリック。
   - すでに入っている物を調べ、**足りない物・古い物・壊れた物だけ**を入れます。何度流しても同じ結果になります。
   - 最後に、部品ごとに「入れた／直した／飛ばした」を 1 行ずつ出します。
   - GPU 別のエンジン（CUDA 13・HIP）は、手元にモデルがある形かモデル選択時に必要な分だけ更新の置き場から取得します（Vulkan エンジンは `engine` 部品に同梱）。
   - アプリは `%LOCALAPPDATA%\Programs\SyncStrata` に入ります。別の場所にするときは、コマンドプロンプトで
     `setup.cmd -AppDir D:\SyncStrata` のように指定してください。
3. デスクトップの **Sync-Strata** をダブルクリック。モデルがまだ無いときは、最初の画面に PC 構成に合ったおすすめモデルの案内が出ます。

### 手元のモデルの利用

すでに落としたモデル（`models\` の中に `balt-v2-m\` や `melc-v2-l\` や `sync-v2-s\` がある並び）があれば、setup が探して見つけ、
**落とし直さずに**その場所を使います。別の場所を使いたいときは `setup.cmd -ModelsDir D:\SyncStrata-models` のように指定してください。

## 3. 更新

スタートメニューの **Sync-Strata の更新**（入れた先の `update.cmd`）をダブルクリック。

- 新しい版の一覧を見て、**変わった部品だけ**を落として入れ替えます（SHA-256 検証済み）。
- モデルと、設定・会話（`SYNC_HOME`）には触れません。
- 新しい版があるときは、入れ替える前にアプリを止めます（`sync down --all`）。
- 入れ替える前の版を 1 つ残します。新しい版で困ったら、スタートメニューの **Sync-Strata を前の版に戻す**（`rollback.cmd`）。
- 置き場を直接指すときは `update.cmd -Source D:\Downloads\SyncStrata-0.3.1.zip` のように指定できます。

## 4. 削除

スタートメニューの **Sync-Strata を消す**（入れた先の `uninstall.cmd`）。

- アプリと、setup が作ったアイコンを消します。
- モデルと、設定・会話（`SYNC_HOME`、既定 `%LOCALAPPDATA%\SyncStrata`）は、消すかどうかを確認します（既定は残します）。

## 5. 保存場所

| 保存場所 | 内容 | 更新時の扱い |
|---|---|---|
| アプリ（`%LOCALAPPDATA%\Programs\SyncStrata`） | アプリの枠・起動の道具・会話の画面・エンジン・Python・Node・dsh | 入れ替え（前の版を 1 つ保持） |
| モデル（`settings.json` の `models_dir`） | モデルのファイル | 変更なし |
| 利用者のデータ（`SYNC_HOME`、既定 `%LOCALAPPDATA%\SyncStrata`） | `settings.json`・dsh の設定と会話（`dsh-home\`） | 変更なし |

## 6. 問題への対処

- 「動いているので入れ替えません」: アプリの画面を「全て閉じる」で閉じるか、`sync down --all` を実行してください。
- 「sha256 が一覧と違う」: 落とした zip が壊れています。落とし直して `setup.cmd` をもう一度実行してください。
- 部品の破損が疑われる場合: `setup.cmd -Full` で全ファイルを検証し、壊れた部品だけ入れ直します。
