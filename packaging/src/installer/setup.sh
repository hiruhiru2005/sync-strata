#!/bin/sh
# Sync-Strata の setup（Linux．係 L，11/16）．Windows の installer/installer.ps1 と同じ働きを sh だけで持つ．
#
#   ./setup.sh [setup]   入っている物を調べ，無い物・古い物・壊れた物だけ入れる（初回・修理・別の PC のどれも同じ 1 つ）
#   ./setup.sh update    更新の置き場の新しい一覧を見て，変わった部品だけ入れ替える（前の版を 1 つ残す）
#   ./setup.sh rollback  直前の update で入れ替えた部品を前の版に戻す
#   ./setup.sh uninstall アプリとアイコンを消す（モデルと SYNC_HOME は聞いてから．既定は残す）
#   ./setup.sh status    入っている部品と版
#   ./setup.sh engines --engines <部品>[,<部品>]   GPU 別のエンジンを，名前を指して入れる（0.3.0: エンジンはモデルを取る時に入れる．
#                        起動の道具の sync engines が呼ぶ）．置き場の既定は入れた版の一覧の写し（state/manifest.json）．アプリは動いたままでよい
#                        --remove を付けると，指した GPU 別のエンジンの部品を消す（動いていれば消さない．共通の部分 engine は消さない）
#   ./setup.sh engines --move-to <フォルダー>      GPU 別のエンジンの部品の置き場をそこに移す（12/19 P3b．記録 state.json の engines_dir．起動の道具の
#                        sync engines move と，データの置き場の移動が呼ぶ．入れ先の app を指すと入れ先に戻す．エンジンが動いていれば移さない＝7）
#   オプション: --source <置き場> --app-dir DIR --sync-home DIR --models-dir DIR --shortcut-dir DIR --no-shortcuts
#              --no-model-search --full --force --yes --remove-data --apply-nice --report FILE --lang ja|en
#
# 置き場（INTERFACE.md の 8「Linux 版」）:
#   アプリ   --app-dir（既定 $SYNC_APP_DIR，無ければ $XDG_DATA_HOME/SyncStrata＝~/.local/share/SyncStrata）の app/<部品>/
#   利用者   SYNC_HOME（--sync-home，$SYNC_HOME，無ければ $XDG_CONFIG_HOME/SyncStrata＝~/.config/SyncStrata）．update・rollback は触らない
#   モデル   settings.json の models_dir（setup が探して書く．既定は ~/.local/share/SyncStrata/models）．落とし直さない・消さない
# 部品の zip の中: _pkg/component.json（id・版・files_sha256），_pkg/files.tsv（道のり \ 区切り・大きさ・sha256），_pkg/exec.txt（chmod +x）．
# 世代ごとのエンジン（一覧の variant）は，下の表で GPU を見分けて合う 1 つだけ入れる（起動の道具の sync env とも照らす）．
# 手元に無い zip は，setup の隣（展開したフォルダーかその 1 つ上）→ 一覧の update_feed（URL）の順に探す．
# 要る物: sh・awk・find・sha256sum（どれも標準），展開に unzip か python3（どちらか），落とすときだけ curl か wget．root は要らない．
# 終了コード: 0＝済んだ（何もすることが無かったも含む），5＝一覧と合わない zip を断った，6＝失敗（前の版のまま），7＝動いているので入れ替えなかった，2＝引数の誤り，
#   8＝一部だけ入れ替えた（update で GPU を調べられず，GPU 別のエンジンは前の版．ほかの部品は新しい．もう一度 update を流す．12/04）．
#   9＝ほかの setup が同じ入れ先で流れている（何もしていない．12/19）．
# 試すときの入口: SYNC_ENV_OVERRIDE（GPU などの調べを差し替える JSON．起動の道具の sync_env.py と同じ形＋Linux の鍵 glibc・kfd・amdgpu・adapters[].device），
#   SYNC_SETUP_UNZIP（unzip｜py｜bsdtar），SYNC_SETUP_DOWNLOADER（curl｜wget｜python｜none），SYNC_SETUP_AWK，SYNC_SETUP_SUDO・SYNC_SETUP_ETC_ROOT（--apply-nice の試し）．
# shellcheck disable=SC3043,SC2059
#   SC3043: local（dash・bash・busybox の sh は持つ）．SC2059: printf の書式は下の文の表から取る．

# ============================================================================ 表（変えるのはここだけ）
# NVIDIA: compute_cap の範囲 [下, 上) → エンジン 種類．launcher/sync_env.py の ENGINE_BY_CC と同じ（変えるときは両方）
NV_TABLE='12.0 99.0 cuda13 untested
8.6 12.0 cuda13 ok
8.0 8.6 cuda13 untested
7.5 7.6 cuda13 turing
6.0 7.5 cuda12 experimental'   # 11/18 W8: V100・Titan V（7.0）を足した．11/18 夕: P100（6.0）も試しで入れた
TURING=warn            # RTX 20・GTX 16（7.5）: warn＝動く見込みとして通す／block＝断る
# NVIDIA のドライバーの下限（Linux．11/16 エンジン 3）: driver_version を「.」で分けて数で比べる（575.51.03 ＜ 575.57.08）
DRIVER_MIN='cuda13 580.95.05
cuda12 575.57.08'
# Radeon: PCI の device ID の範囲 → エンジン（古い pci.ids で名前が出ない PC でも見分けられるよう，名前より先に見る）
#   rdna2 のキットは gfx1030〜1032・gfx1034（11/16 エンジン 3 が gfx1032・gfx1034 を足して組む）
RADEON_IDS='0x7550 0x755f hip-rx9070 RX-9070系-Navi48-gfx1201
0x7590 0x759f hip-rx9070 RX-9060系-Navi44-gfx1200
0x7440 0x745f hip-rdna3 RX-7900系-Navi31-gfx1100
0x7470 0x747f hip-rdna3 RX-7800・7700系-Navi32-gfx1101
0x7480 0x749f hip-rdna3 RX-7600系-Navi33-gfx1102
0x73a0 0x73bf hip-rdna2 RX-6800・6900系-Navi21-gfx1030
0x73c0 0x73df hip-rdna2 RX-6700系-Navi22-gfx1031
0x73e0 0x73ff hip-rdna2 RX-6600・6650系-Navi23-gfx1032
0x7420 0x743f hip-rdna2 RX-6500・6400系-Navi24-gfx1034
0x1586 0x1586 hip-rdna3 Ryzen-AI-Max-Strix-Halo-gfx1151'
# 名前（ID が表に無いとき．sync_env.py の RADEON と同じ見方．小文字にして照らす）: エンジン 拡張正規表現
RADEON_NAMES='hip-rx9070 rx.?9[0-9][0-9][0-9]m?s?([^a-z0-9]|$)
hip-rdna3 rx.?7[0-9][0-9][0-9]m?s?([^a-z0-9]|$)
hip-rdna2 rx.?6[0-9][0-9][0-9]m?s?([^a-z0-9]|$)
hip-rdna3 radeon *(\(tm\))? *80[456]0s'
# 内蔵の Radeon（対応外の理由を「内蔵」にする）: device ID と名前
AMD_IGPU_IDS='0x15d8 0x15dd 0x1636 0x1638 0x164c 0x15e7 0x1681 0x164e 0x15bf 0x15c8 0x150e 0x1506 0x163f 0x13c0'
IGPU_NAME_RE='radeon *\(tm\) *graphics|radeon graphics|vega [0-9]+ graphics|radeon *(\(tm\))? *[0-9][0-9][0-9]m([^a-z]|$)'
VRAM_WARN_GIB=12       # これ未満は注意（sync_env.py と同じ）
RAM_WARN_GIB=32
GLIBC_MIN=2.28         # エンジンのキット・Node 24 の下限
NICE_LIMIT=-10         # CPU の優先度の許可（--apply-nice）

# ============================================================================ 文（英語と日本語．setup_sh_texts.md はここから作る）
# 1 行 1 つ: 鍵) E='英語'; J='日本語' ;;   %s は値．日本語の句読点は「、。」．
tx() {
  case $1 in
    tag_installed) E='installed'; J='入れた' ;;
    tag_repaired) E='repaired'; J='直した' ;;
    tag_skipped) E='skipped'; J='飛ばした' ;;
    tag_stopped) E='not done'; J='止めた' ;;
    tag_failed) E='failed'; J='失敗' ;;
    tag_created) E='created'; J='作った' ;;
    tag_found) E='found'; J='見つけた' ;;
    tag_chosen) E='chosen'; J='選んだ' ;;
    tag_none) E='none'; J='なし' ;;
    tag_note) E='note'; J='注意' ;;
    tag_engine) E='engine'; J='エンジン' ;;
    tag_ok) E='supported'; J='対応' ;;
    tag_ng) E='not supported'; J='対応外' ;;
    tag_removed) E='removed'; J='消した' ;;
    tag_kept) E='kept'; J='残した' ;;
    tag_moved) E='moved'; J='移した' ;;
    tag_place) E='place'; J='置き場' ;;
    hdr_engines_mv) E='Sync-Strata engines (move): %s'; J='Sync-Strata の engines（移す）: %s' ;;
    emv_already) E='the engines are already in %s'; J='エンジンの置き場は、もう %s です' ;;
    emv_pending) E='the clean-up of an earlier move of the engines is not finished (something in the old place cannot be removed). Close what uses it and run this again.'; J='前のエンジンの置き場の移動の片づけが終わっていません（古い置き場に消せない物が残っています）。その物を閉じてから、もう一度流してください。' ;;
    emv_bad_path) E='the place of the engines must be the full path of a folder: %s'; J='エンジンの置き場は、フォルダーの完全な道のりで指してください: %s' ;;
    emv_in_app) E='a folder inside the app folder cannot be used: %s'; J='アプリを入れた先の中は指せません: %s' ;;
    emv_in_place) E='a folder inside the present place of the engines cannot be used: %s'; J='今のエンジンの置き場の中は指せません: %s' ;;
    emv_conflict) E='the target already has a folder of that name (remove it, or give another place): %s'; J='移す先に同じ名前のフォルダーがあります（消すか、別の置き場を指してください）: %s' ;;
    emv_space) E='not enough free space in the target (needed %s MB, free %s MB): %s'; J='移す先の空きが足りません（要る %s MB・今 %s MB）: %s' ;;
    emv_copy) E='== %s: copying and checking'; J='== %s: 写して確かめます' ;;
    emv_copy_fail) E='could not copy: %s'; J='写せませんでした: %s' ;;
    emv_copy_bad) E='the copy does not match the original: %s'; J='写しが元と合いません: %s' ;;
    emv_copy_exec) E='that place cannot keep the may-be-run mark of the programs (it was lost in the copy): %s'; J='その置き場は、プログラムの実行の印を持てません（写しで印が落ちました）: %s' ;;
    emv_in_use) E='left in the old place because a program of it is running (the next run removes it): %s'; J='その中のプログラムが動いているので、古い置き場に残しました（次の回が消します）: %s' ;;
    emv_waits) E='An earlier move of the engines is unfinished (%s) and cannot go on while an engine is running. Stop it, then run this again.'; J='前のエンジンの置き場の移動が途中です（%s）。エンジンが動いている間は続けられません。止めてから、もう一度流してください。' ;;
    emv_fail) E='the engines could not be moved: %s'; J='エンジンを移せませんでした: %s' ;;
    emv_done) E='%s engine folders: %s -> %s'; J='エンジン %s 個: %s → %s' ;;
    emv_left) E='left in the old place (could not be removed; the next run tries again): %s'; J='古い置き場に残りました（消せませんでした。次の回がもう一度消します）: %s' ;;
    emv_undone) E='an earlier move of the engines had stopped while copying. The partial copies were removed (the engines are still in %s).'; J='前のエンジンの置き場の移動は、写している途中で止まっていました。写しかけを消しました（エンジンは %s のままです）。' ;;
    emv_back) E='Moving the engines back into the app folder (the release to go back to cannot keep them elsewhere).'; J='エンジンを入れ先に戻します（戻る先の版は、エンジンの置き場を別にできません）。' ;;
    emv_place) E='engines: %s'; J='エンジン: %s' ;;
    emv_mark) E='a move of the engines is unfinished (%s). The next engines, update or rollback finishes it.'; J='エンジンの置き場の移動が途中です（%s）。次の engines・update・rollback が終わらせます。' ;;
    move_unfinished) E='A move of the data location is unfinished (finish it with sync models move --resume, undo it with --abort). This goes on.'; J='データの置き場の移動が済んでいません（終わらせるのは sync models move --resume、取り消しは --abort）。このまま進めます。' ;;
    un_engines) E='engines %s'; J='エンジン %s' ;;
    un_not_ours) E='%s (does not look like a part of this tool)'; J='%s（この道具の部品に見えません）' ;;
    tag_rolledback) E='rolled back'; J='戻した' ;;
    tag_later) E='later'; J='あとで' ;;
    engine_later) E='engine %s (installed when you download a model)'; J='エンジン %s（モデルをダウンロードする時に入れます）' ;;
    engine_mismatch) E='engine %s does not fit this release (installed %s, this release has %s). Install it again from the model list in the app, or run: sync engines install %s'; J='エンジン %s は版が合っていません（入っている %s・この版は %s）。アプリのモデルの一覧から入れ直すか、sync engines install %s を流してください。' ;;
    why_engines_reinstall) E='%s is replaced by %s of the installed release'; J='%s を、入っている版の一覧の %s に入れ直す' ;;
    hdr_engines) E='Sync-Strata engines: %s'; J='Sync-Strata の engines: %s' ;;
    err_engines_need) E='engines needs --engines <part>[,<part>].'; J='engines には --engines <部品の名前>（, 区切り）が要ります。' ;;
    err_engines_release) E='the list is of release %s, the installed release is %s. engines installs only the engines of the installed release.'; J='一覧の版（%s）が、入っている版（%s）と違います。エンジンは入っている版の物だけを入れます。' ;;
    err_engines_part) E='not a GPU engine part: %s'; J='GPU 別のエンジンの部品ではありません: %s' ;;
    err_no_saved_list) E='the saved list of the installed release (state/manifest.json) is missing. Give --source <place>.'; J='入れた版の一覧の写し（state/manifest.json）がありません。--source <置き場> で指してください。' ;;
    hdr_engines_rm) E='Sync-Strata engines (remove): %s'; J='Sync-Strata の engines（消す）: %s' ;;
    engines_rm_none) E='%s (not installed)'; J='%s（入っていません）' ;;
    engines_rm_done) E='%s (%s MB)'; J='%s（%s MB）' ;;
    tag_optional) E='optional'; J='任意' ;;
    tag_st_ok) E='ok'; J='そろっている' ;;
    tag_st_broken) E='broken'; J='壊れている' ;;
    tag_st_missing) E='missing'; J='ない' ;;
    why_new) E='new'; J='新規' ;;
    why_repair) E='reinstalling, %s file(s) were broken'; J='壊れていた %s ファイルを入れ直す' ;;
    why_broken_upgrade) E='%s was broken, installing %s'; J='壊れていた %s を %s に' ;;
    why_newer_installed) E='the installed %s is newer'; J='入っている %s の方が新しい' ;;
    why_rolled_back) E='%s -> %s (a part you had rolled back)'; J='%s → %s（前の版に戻していた部品を入れ直す）' ;;
    why_upgrade) E='%s -> %s'; J='%s → %s' ;;
    why_rebuild) E='rebuild of the same version %s'; J='同じ版 %s の作り直し' ;;
    why_same) E='up to date'; J='そろっている' ;;
    line_skip) E='%s %s (%s, checked in %s s)'; J='%s %s（%s、調べ %s 秒）' ;;
    line_done) E='%s %s (%s, %s file(s), %s MB, %s s)'; J='%s %s（%s、%s ファイル、%s MB、%s 秒）' ;;
    line_fail) E='%s %s: %s (the previous version is kept)'; J='%s %s: %s（前の版のまま）' ;;
    line_stopped) E='%s %s (%s)'; J='%s %s（%s）' ;;
    hdr_comp) E='== %s (%s): %s'; J='== %s（%s）: %s' ;;
    hdr_setup) E='Sync-Strata setup: installing to %s'; J='Sync-Strata の setup: 入れる先 %s' ;;
    hdr_update) E='Sync-Strata update: from %s'; J='Sync-Strata の update: 置き場 %s' ;;
    result_head) E='Result (%s, %s s):'; J='結果（%s、%s 秒）:' ;;
    say_fetch) E='   %s is not here, so it is downloaded from the update place (%s MB).'; J='   %s は手元にないので、更新の置き場から取ります（%s MB）。' ;;
    err_zip_size) E='%s: the zip size differs from the list (%s, list %s)'; J='%s: zip の大きさが一覧と違います（%s、一覧 %s）' ;;
    err_zip_sha) E='%s: the zip sha256 differs from the list'; J='%s: zip の sha256 が一覧と違います' ;;
    err_zip_missing) E='zip not found: %s (no update place is set)'; J='部品の zip がありません: %s（更新の置き場も決まっていません）' ;;
    err_zip_outside) E='the list points outside its folder: %s'; J='一覧が置き場の外を指しています: %s' ;;
    err_content) E='%s: the contents do not match the list (%s, %s files differ)'; J='%s: 中身が一覧と合いません（%s、違うファイル %s）' ;;
    err_unzip) E='%s: could not unpack the zip'; J='%s: zip を展開できませんでした' ;;
    err_badpath) E='%s: the zip has a bad path: %s'; J='%s: zip の中の道のりがおかしいです: %s' ;;
    err_download) E='could not download %s'; J='%s を取れませんでした' ;;
    err_no_downloader) E='curl or wget is needed to download %s'; J='%s を取るには curl か wget が要ります' ;;
    err_move) E='could not replace %s (a file may be in use)'; J='%s を入れ替えられませんでした（使われているファイルがあるかもしれません）' ;;
    err_no_source) E='No release list was found next to setup.sh. Run setup.sh in the unpacked folder, or give --source <place>.'; J='setup.sh の隣に版の一覧がありません。展開したフォルダーの setup.sh を流すか、--source <置き場> を付けてください。' ;;
    err_no_manifest) E='release list not found: %s'; J='版の一覧がありません: %s' ;;
    err_bad_manifest) E='this is not a Sync-Strata release list: %s'; J='Sync-Strata の版の一覧ではありません: %s' ;;
    err_platform) E='this release list is for %s. Use the setup of that package.'; J='この一覧は %s 用です。その配布物の setup を使ってください。' ;;
    err_no_unzip) E='unzip or python3 is needed to unpack the files. Install one (for example: sudo apt install unzip) and run setup.sh again.'; J='展開に unzip か python3 が要ります。どちらかを入れて（例: sudo apt install unzip）、もう一度 setup.sh を流してください。' ;;
    err_tool) E='this command is needed but was not found: %s'; J='このコマンドが要りますが、見つかりません: %s' ;;
    err_locked) E='another setup is running (pid %s).'; J='ほかの setup が動いています（番号 %s）。' ;;
    err_args) E='unknown option: %s (see: setup.sh --help)'; J='知らないオプションです: %s（setup.sh --help を見てください）' ;;
    err_home) E='HOME is not set.'; J='HOME が決まっていません。' ;;
    running_head) E='Sync-Strata is running, so nothing was changed (files in use cannot be replaced):'; J='Sync-Strata が動いているので、何も変えませんでした（使っているファイルは入れ替えられません）:' ;;
    running_item) E='     pid %s  %s'; J='     番号 %s  %s' ;;
    running_hint) E='   Close the app with "Close all", or run: %s down --all. Then run this again.'; J='   アプリを「全て閉じる」で閉じるか、%s down --all を流してから、もう一度流してください。' ;;
    engine_none) E='engine (no engine fits the GPU of this PC; see "not supported" below)'; J='エンジン（この PC の GPU に合う物がありません。下の「対応外」を見てください）' ;;
    engine_none_up) E='engine (no engine fits the GPU of this PC)'; J='エンジン（この PC の GPU に合う物がありません）' ;;
    engine_no_part) E='engine (the list of versions has no part for %s)'; J='エンジン（版の一覧に %s 用の部品がありません）' ;;
    engine_unchecked) E='engine (the GPU of this PC could not be checked, so the GPU engine was not replaced; the other parts are new. Run the update again)'; J='エンジン（この PC の GPU を調べられず、GPU 別のエンジンを入れ替えられませんでした。ほかの部品は新しくなりました。もう一度 update を流してください）' ;;
    stubs_made) E='commands %s'; J='入口 %s' ;;
    sc_made) E='%s shortcut(s): %s'; J='アイコン %s 個: %s' ;;
    sc_missing) E='shortcut "%s" (its target %s is not there yet)'; J='アイコン「%s」（行き先 %s がまだありません）' ;;
    sc_main_name) E='Sync-Strata'; J='Sync-Strata' ;;
    sc_main_comment) E='Local LLM on this PC'; J='この PC で動くローカルの LLM' ;;
    sc_update_name) E='Update Sync-Strata'; J='Sync-Strata の更新' ;;
    sc_rollback_name) E='Sync-Strata: back to the previous version'; J='Sync-Strata を前の版に戻す' ;;
    sc_uninstall_name) E='Uninstall Sync-Strata'; J='Sync-Strata を消す' ;;
    stub_missing) E='The setup is missing. Run setup.sh in the downloaded folder again.'; J='setup がありません。落としたフォルダーの setup.sh をもう一度流してください。' ;;
    stub_pause) E='Press Enter to close.'; J='Enter で閉じます。' ;;
    dsh_made) E='dsh settings %s (%s)'; J='dsh の設定 %s（%s）' ;;
    dsh_kept) E='dsh settings (already there, left as is)'; J='dsh の設定（もうあるので触りません）' ;;
    models_kept) E='models folder (as set: %s, packs: %s)'; J='モデルの置き場（設定のまま %s。pack: %s）' ;;
    models_given_empty) E='the models folder %s has no models yet (saved, so the app can download them there)'; J='指したモデルの置き場 %s にはまだモデルがありません（書いておくので、アプリの案内で落とせます）' ;;
    models_nosearch) E='searching for models (--no-model-search)'; J='モデルの置き場を探す（--no-model-search）' ;;
    models_moving) E='searching for models (a move of the data location is not finished; run setup again afterwards)'; J='モデルの置き場を探す（データの置き場の移動が済んでいません。終わってから setup を流し直すと探します）' ;;
    move_left) E='A move of the data location was not finished. Partial copies are left in the new place (not removed): %s'; J='データの置き場の移動が途中でした。新しい置き場に写しかけが残っています（消していません）: %s' ;;
    models_found) E='models folder %s (packs: %s%s; saved in settings.json, nothing is downloaded again)'; J='モデルの置き場 %s（pack: %s%s。settings.json に書きました。落とし直しません）' ;;
    models_missing_shared) E='; missing shared parts: %s'; J='。足りない共通の部品: %s' ;;
    models_notfound) E='no models found (looked at %s places in %s s). The first screen of the app downloads them.'; J='モデルは見つかりませんでした（%s か所を %s 秒で見ました）。アプリの最初の画面の案内で落とします。' ;;
    models_default_ok) E='models will be downloaded to %s (%s GB free)'; J='モデルは %s に落とします（空き %s GB）' ;;
    models_chosen) E='models folder %s (%s GB free; the default place has only %s GB free). Saved in settings.json.'; J='モデルの置き場 %s（空き %s GB。既定の置き場は空き %s GB で足りないため）。settings.json に書きました。' ;;
    models_no_space) E='not enough free space for the models (about %s GB is needed; the most is %s GB at %s)'; J='モデルを入れる空きが足りません（約 %s GB 要ります。いちばん多いのは %s GB（%s））' ;;
    env_ok) E='This PC can run Sync-Strata.'; J='この PC で使えます。' ;;
    env_ng) E='This PC cannot run Sync-Strata.'; J='この PC では使えません。' ;;
    env_engine) E='%s (%s)'; J='%s（%s）' ;;
    env_app_only) E='The app was installed, but no engine was installed.'; J='アプリは入れましたが、エンジンは入れていません。' ;;
    env_no_gpu) E='No supported GPU was found. An NVIDIA GTX 10 series or newer, or an AMD Radeon RX 6000 series or newer is needed.'; J='対応する GPU が見つかりません。NVIDIA の GTX 10 シリーズ以降か、Radeon の RX 6000 シリーズ以降が必要です。' ;;
    env_gpu_too_old) E='This GPU (%s) is not supported. An NVIDIA GTX 10 series or newer, or a Radeon RX 6000 series or newer is needed.'; J='この GPU（%s）には対応していません。NVIDIA の GTX 10 シリーズ以降か、Radeon の RX 6000 シリーズ以降が必要です。' ;;
    env_gpu_p100) E='This GPU (%s) is not supported. The CUDA 12 engine has no code for the Tesla P100 (compute capability 6.0).'; J='この GPU（%s）には対応していません。CUDA 12 版のエンジンに Tesla P100（compute capability 6.0）向けのコードが入っていません。' ;;
    env_igpu_only) E='Built-in graphics (%s) are not supported. A separate NVIDIA or Radeon graphics card is needed.'; J='内蔵の GPU（%s）には対応していません。NVIDIA か Radeon のグラフィックボードが必要です。' ;;
    env_gpu_turing_pending) E='Support for the RTX 20 series (%s) is still being checked.'; J='RTX 20 シリーズ（%s）への対応は確認中です。' ;;
    env_driver_old) E='Please update the NVIDIA driver (now %s; %s or later is needed).'; J='NVIDIA のドライバーを更新してください（今は %s、%s 以降が必要です）。' ;;
    env_nvidia_no_driver) E='An NVIDIA GPU (%s) was found, but its driver is not working (nvidia-smi gives no answer). Install the NVIDIA driver 580 or later.'; J='NVIDIA の GPU（%s）はありますが、ドライバーが動いていません（nvidia-smi が答えません）。NVIDIA のドライバー 580 以降を入れてください。' ;;
    env_amdgpu_missing) E='The Radeon is not using the amdgpu driver (now: %s). The amdgpu driver is needed.'; J='Radeon が amdgpu のドライバーで動いていません（今: %s）。amdgpu のドライバーが必要です。' ;;
    env_kfd_missing) E='/dev/kfd was not found, so the Radeon cannot be used for computing. A newer kernel with the amdgpu driver is needed.'; J='/dev/kfd がないため、Radeon で計算できません。amdgpu のドライバーが入った新しいカーネルが必要です。' ;;
    env_kfd_denied) E='You have no access to the Radeon (/dev/kfd). Run: sudo usermod -aG render,video %s  then log out and log in again.'; J='Radeon（/dev/kfd）を使う許可がありません。sudo usermod -aG render,video %s を流し、ログインし直してください。' ;;
    env_no_avx2) E='This CPU does not support AVX2, which is required.'; J='この CPU は AVX2 に対応していないため使えません。' ;;
    env_glibc_old) E='This Linux is too old (glibc %s). glibc 2.28 or later is needed (Ubuntu 20.04, Debian 10, RHEL 8 or later).'; J='この Linux は古いため使えません（glibc %s）。glibc 2.28 以降が必要です（Ubuntu 20.04、Debian 10、RHEL 8 以降）。' ;;
    env_no_glibc) E='glibc was not found. Linux without glibc (such as Alpine) is not supported.'; J='glibc が見つかりません。glibc のない Linux（Alpine など）には対応していません。' ;;
    env_gpu_untested) E='This GPU (%s) should work, but it has not been tested yet.'; J='この GPU（%s）は動く見込みですが、まだ確認していません。' ;;
    env_gpu_experimental) E='Support for this GPU (%s) is experimental. It has not been tested on a real PC.'; J='この GPU（%s）への対応は試験的な機能です。実機では確認していません。' ;;
    env_vram_low) E='The GPU has only %s GB of memory, so it may be slow (12 GB or more is recommended).'; J='GPU のメモリが %s GB と少ないため、遅くなることがあります（12 GB 以上を推奨）。' ;;
    env_vram_unknown) E='The amount of GPU memory could not be read. Settings will be on the safe side.'; J='GPU のメモリの量を読めませんでした。設定は控えめにします。' ;;
    env_ram_low) E='This PC has only %s GB of memory, so it may be slow (32 GB or more is recommended).'; J='PC のメモリが %s GB と少ないため、遅くなることがあります（32 GB 以上を推奨）。' ;;
    env_no_avx512) E='This CPU has no AVX-512. It works, but expect it to be about 10%% slower.'; J='この CPU は AVX-512 に対応していません。動きますが、1 割ほど遅くなる見込みです。' ;;
    env_no_downloader) E='Neither curl nor wget was found. Updates and some engines cannot be downloaded.'; J='curl も wget も見つかりません。更新と一部のエンジンは落とせません。' ;;
    env_launcher_engine) E='The app picks the engine %s (setup picked %s). %s was installed.'; J='アプリはエンジン %s を選びます（setup の見立ては %s）。%s を入れました。' ;;
    env_check_failed) E='Could not check this PC.'; J='この PC を調べられませんでした。' ;;
    nice_ok) E='CPU priority permission: yes (ulimit -e is %s)'; J='CPU の優先度を上げる許可: あり（ulimit -e が %s）' ;;
    nice_hint) E='Keeps the speed when other apps use the CPU (needs sudo). Run these commands; they work after a restart:'; J='ほかのアプリが CPU を使っているときの速さの落ちを抑えます（sudo が要ります）。次のコマンドを流すと、PC の起動し直しの後に効きます:' ;;
    nice_check) E='Check after the restart: ulimit -e shows 30. Or run: %s --apply-nice'; J='確かめ: 起動し直した後に ulimit -e が 30 になります。%s --apply-nice でも書けます。' ;;
    nice_applied) E='CPU priority permission written. It works after a restart (check: ulimit -e shows 30).'; J='CPU の優先度の許可を書きました。PC を起動し直すと効きます（確かめ: ulimit -e が 30）。' ;;
    nice_failed) E='could not write the CPU priority permission (%s)'; J='CPU の優先度の許可を書けませんでした（%s）' ;;
    rb_nothing) E='Nothing to roll back (the last update replaced nothing).'; J='戻せる物がありません（直前の update で入れ替えた部品がありません）。' ;;
    rb_fail) E='%s: the previous version is missing or broken (%s)'; J='%s: 前の版が残っていないか、壊れています（%s）' ;;
    rb_done) E='%s %s -> %s (%s s). Update notices will not offer %s again; run an update to install it again.'; J='%s %s → %s（%s 秒）。%s は更新の知らせに出しません。入れ直すときは更新を流してください。' ;;
    up_not_installed) E='Sync-Strata is not installed (%s). Run setup.sh first.'; J='Sync-Strata が入っていません（%s）。先に setup.sh を流してください。' ;;
    up_no_feed) E='No update place is set. Put a folder or URL in update_feed of settings.json, or run: update.sh --source <place>'; J='更新の置き場が決まっていません。settings.json の update_feed にフォルダーか URL を書くか、update.sh --source <置き場> で流してください。' ;;
    un_no_state) E='The record of Sync-Strata (state/state.json) was not found, so nothing was removed: %s'; J='Sync-Strata の記録（state/state.json）がないので、消しません: %s' ;;
    un_unsafe) E='%s is not a Sync-Strata folder, so it was not removed.'; J='%s は Sync-Strata の置き場ではないので、消しません。' ;;
    un_ask_models) E='Also remove the models (%s)? You will need to download them again. [y/N] '; J='モデル（%s）も消しますか？ 消すと次は落とし直しになります。[y/N] ' ;;
    un_ask_home) E='Also remove the settings and chats (%s)? [y/N] '; J='設定と会話（%s）も消しますか？ [y/N] ' ;;
    un_shortcuts) E='%s shortcut(s)'; J='アイコン %s 個' ;;
    un_app) E='app %s'; J='アプリ %s' ;;
    un_models) E='models %s'; J='モデル %s' ;;
    un_home) E='settings and chats %s'; J='設定と会話 %s' ;;
    st_line) E='%s %s (%s file(s)%s)'; J='%s %s（%s ファイル%s）' ;;
    st_prev) E=', keeping the previous version %s'; J='。前の版 %s を残しています' ;;
    st_none) E='Nothing is installed (%s).'; J='何も入っていません（%s）。' ;;
    usage) E='Usage: setup.sh [setup|update|rollback|uninstall|status|engines] [options]\n  setup      install only what is missing, old or broken (safe to run again)\n  update     replace only the changed parts (keeps the previous version)\n  rollback   go back to the version before the last update\n  uninstall  remove the app and shortcuts (asks about models and settings)\n  status     show the installed parts\nOptions: --source PLACE  --app-dir DIR  --sync-home DIR  --models-dir DIR  --no-shortcuts\n         --no-model-search  --full  --force  --yes  --remove-data  --apply-nice  --report FILE  --lang ja|en\n'; J='使い方: setup.sh [setup|update|rollback|uninstall|status|engines] [オプション]\n  setup      足りない物・古い物・壊れた物だけ入れます（何度流しても同じ）\n  update     変わった部品だけ入れ替えます（前の版を残します）\n  rollback   直前の update の前の版に戻します\n  uninstall  アプリとアイコンを消します（モデルと設定は聞きます）\n  status     入っている部品を出します\nオプション: --source 置き場  --app-dir DIR  --sync-home DIR  --models-dir DIR  --no-shortcuts\n         --no-model-search  --full  --force  --yes  --remove-data  --apply-nice  --report FILE  --lang ja|en\n' ;;
    *) E=$1; J=$1 ;;
  esac
}

# ============================================================================ 下回り
US=$(printf '\037')        # 中の表の区切り（空の欄を潰さないよう，空白でない文字）
AWK=${SYNC_SETUP_AWK:-awk}
case "${SYNC_LANG:-${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}}" in ja*|JA*) LJ=1 ;; *) LJ=0 ;; esac
TO=; TO_LONG=
if command -v timeout >/dev/null 2>&1; then TO="timeout 20"; TO_LONG="timeout 180"; fi

t() { # 鍵 値… → 今の言葉の文（%s の数より値が多いと printf は書式を繰り返すので，数をそろえて渡す）
  local k="$1" f r c=0; shift; tx "$k"
  if [ "$LJ" = 1 ]; then f=$J; else f=$E; fi
  r=$f; while :; do case $r in *%s*) r=${r#*%s}; c=$((c + 1)) ;; *) break ;; esac; done
  case $c in
    0) printf "$f" ;; 1) printf "$f" "${1-}" ;; 2) printf "$f" "${1-}" "${2-}" ;; 3) printf "$f" "${1-}" "${2-}" "${3-}" ;;
    4) printf "$f" "${1-}" "${2-}" "${3-}" "${4-}" ;; 5) printf "$f" "${1-}" "${2-}" "${3-}" "${4-}" "${5-}" ;;
    *) printf "$f" "${1-}" "${2-}" "${3-}" "${4-}" "${5-}" "${6-}" ;;
  esac
}
say() { printf '%s\n' "$*"; }
add() { printf '  [%s] %s\n' "$(t "tag_$1")" "$2" >> "$RES"; }        # 最後に出す結果の 1 行
addraw() { printf '%s\n' "$1" >> "$RES"; }
now() { date +%s.%N 2>/dev/null || date +%s; }
elapsed() { LC_ALL=C $AWK -v a="$1" -v b="$(now)" 'BEGIN { printf "%.1f", b - a }'; }
fsize() { stat -c %s "$1" 2>/dev/null || wc -c < "$1" | tr -d ' '; }
sha256() { sha256sum "$1" 2>/dev/null | cut -d ' ' -f 1; }
mb() { LC_ALL=C $AWK -v b="${1:-0}" 'BEGIN { printf "%.0f", b / 1048576 }'; }
jstr() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }          # JSON の文字列の中身
abspath() { case $1 in /*) printf '%s' "${1%/}" ;; *) printf '%s/%s' "$(pwd)" "${1%/}" ;; esac; }
is_url() { case $1 in http://*|https://*) return 0 ;; esac; return 1; }
die() { add failed "$1"; [ "$EXIT" = 0 ] && EXIT=${2:-6}; finish; }

# JSON → 1 行 1 葉「道のり<TAB>型<TAB>値」（道のりの区切りは \034，型 s n b z(null) o(空の物) a(空の並び)）．
# 文字列の \uXXXX は UTF-8 に，制御文字は空白に（値はいつも 1 行）．壊れた JSON は終了コード 3．
AWK_JFLAT='
function ws(   c) { while (i <= n) { c = substr(s, i, 1); if (c == " " || c == "\t" || c == "\n" || c == "\r") i++; else return } }
function hexv(h,   k, v, c) { v = 0; h = tolower(h); for (k = 1; k <= length(h); k++) { c = index("0123456789abcdef", substr(h, k, 1)); if (c == 0) return -1; v = v * 16 + c - 1 } return v }
function u8(cp) {
  if (cp < 128) return sprintf("%c", cp)
  if (cp < 2048) return sprintf("%c%c", 192 + int(cp / 64), 128 + cp % 64)
  if (cp < 65536) return sprintf("%c%c%c", 224 + int(cp / 4096), 128 + int(cp / 64) % 64, 128 + cp % 64)
  return sprintf("%c%c%c%c", 240 + int(cp / 262144), 128 + int(cp / 4096) % 64, 128 + int(cp / 64) % 64, 128 + cp % 64)
}
function pstr(   o, c, j, cp, lo) {
  i++; o = ""
  while (i <= n) {
    c = substr(s, i, 1)
    if (c == "\"") { i++; return o }
    if (c == "\\") {
      c = substr(s, i + 1, 1)
      if (c == "u") {
        cp = hexv(substr(s, i + 2, 4)); i += 6
        if (cp >= 55296 && cp < 56320 && substr(s, i, 2) == "\\u") { lo = hexv(substr(s, i + 2, 4)); if (lo >= 56320 && lo < 57344) { cp = 65536 + (cp - 55296) * 1024 + (lo - 56320); i += 6 } }
        if (cp < 32) cp = 32
        o = o u8(cp); continue
      }
      if (c == "n" || c == "r" || c == "t" || c == "b" || c == "f") c = " "
      o = o c; i += 2; continue
    }
    j = i
    while (j <= n) { c = substr(s, j, 1); if (c == "\"" || c == "\\") break; j++ }
    o = o substr(s, i, j - i); i = j
  }
  err = 1; return o
}
function emit(p, ty, v) { printf "%s\t%s\t%s\n", p, ty, v }
function sub_(p, k) { if (p == "") return k; return p SEP k }
function pval(p,   c, key, idx, st) {
  ws(); if (i > n) { err = 1; return }
  c = substr(s, i, 1)
  if (c == "{") {
    i++; ws()
    if (i <= n && substr(s, i, 1) == "}") { i++; emit(p, "o", ""); return }
    while (i <= n) {
      ws(); if (substr(s, i, 1) != "\"") { err = 1; return }
      key = pstr(); ws()
      if (substr(s, i, 1) != ":") { err = 1; return }
      i++; pval(sub_(p, key)); if (err) return
      ws(); c = substr(s, i, 1); i++
      if (c == "}") return
      if (c != ",") { err = 1; return }
    }
    err = 1; return
  }
  if (c == "[") {
    i++; ws()
    if (i <= n && substr(s, i, 1) == "]") { i++; emit(p, "a", ""); return }
    idx = 0
    while (i <= n) {
      pval(sub_(p, idx)); if (err) return
      idx++; ws(); c = substr(s, i, 1); i++
      if (c == "]") return
      if (c != ",") { err = 1; return }
    }
    err = 1; return
  }
  if (c == "\"") { emit(p, "s", pstr()); return }
  if (substr(s, i, 4) == "true") { i += 4; emit(p, "b", "true"); return }
  if (substr(s, i, 5) == "false") { i += 5; emit(p, "b", "false"); return }
  if (substr(s, i, 4) == "null") { i += 4; emit(p, "z", ""); return }
  st = i
  while (i <= n && index("+-0123456789.eE", substr(s, i, 1)) > 0) i++
  if (i == st) { err = 1; return }
  emit(p, "n", substr(s, st, i - st))
}
BEGIN { SEP = "\034" }
{ s = s $0 "\n" }
END { n = length(s); i = 1; if (substr(s, 1, 3) == "\357\273\277") i = 4; ws(); if (i > n) exit 3; pval(""); if (err) exit 3 }
'
jflat() { LC_ALL=C $AWK "$AWK_JFLAT" "$1"; }
# 平らにした JSON から 1 つ取る（道のりは . 区切り．鍵に . を含まない物だけ）
jget() { LC_ALL=C $AWK -F '\t' -v p="$2" 'BEGIN { gsub(/\./, "\034", p) } $1 == p { print $3; exit }' "$1"; }
# 頭の段の鍵があるか
jhas() { LC_ALL=C $AWK -F '\t' -v k="$2" '{ split($1, q, "\034"); if (q[1] == k) { f = 1; exit } } END { exit !f }' "$1"; }

# JSON のファイルの頭の段の鍵 K の値を V（JSON の値の文字列）にする．ほかの鍵・並び・書き方は触らない．無ければ足す．
AWK_SETTOP='
function skipstr() { i++; while (i <= n) { c = substr(s, i, 1); if (c == "\\") { i += 2; continue } i++; if (c == "\"") return } }
function skipval(   d) {
  c = substr(s, i, 1)
  if (c == "\"") { skipstr(); return }
  if (c == "{" || c == "[") { d = 0; while (i <= n) { c = substr(s, i, 1); if (c == "\"") { skipstr(); continue } if (c == "{" || c == "[") d++; else if (c == "}" || c == "]") { d--; if (d == 0) { i++; return } } i++ } return }
  while (i <= n && index(",}] \t\r\n", substr(s, i, 1)) == 0) i++
}
function isws(x) { return x == " " || x == "\t" || x == "\r" || x == "\n" }
{ s = s $0 "\n" }
END {
  key = ENVIRON["SK"]; val = ENVIRON["SV"]
  n = length(s); i = 1; depth = 0; found = 0; first = 0
  while (i <= n) {
    c = substr(s, i, 1)
    if (c == "\"") {
      st = i; skipstr()
      if (depth == 1) {
        tok = substr(s, st + 1, i - st - 2); j = i
        while (j <= n && isws(substr(s, j, 1))) j++
        if (j <= n && substr(s, j, 1) == ":" && tok == key) { j++; while (j <= n && isws(substr(s, j, 1))) j++; vs = j; i = j; skipval(); ve = i; found = 1; break }
      }
      continue
    }
    if (c == "{" || c == "[") { depth++; if (depth == 1 && c == "{" && !first) first = i }
    else if (c == "}" || c == "]") depth--
    i++
  }
  if (found) { printf "%s%s%s", substr(s, 1, vs - 1), val, substr(s, ve); exit }
  if (first) {
    j = first + 1; while (j <= n && isws(substr(s, j, 1))) j++
    if (j <= n && substr(s, j, 1) == "}") printf "%s\n \"%s\": %s\n%s", substr(s, 1, first), key, val, substr(s, j)
    else printf "%s\n \"%s\": %s,%s", substr(s, 1, first), key, val, substr(s, first + 1)
    exit
  }
  printf "{\n \"%s\": %s\n}\n", key, val
}
'
json_set_top() { # ファイル 鍵 値（文字列）
  local f="$1"
  mkdir -p "$(dirname "$f")" || return 1
  [ -f "$f" ] || : > "$f"
  SK=$2 SV="\"$(jstr "$3")\"" LC_ALL=C $AWK "$AWK_SETTOP" "$f" > "$f.tmp" && mv -f "$f.tmp" "$f"
}

# ============================================================================ 引数と置き場
ENGINE_ONLY='' GUARD_IDS='' IS_UPDATE=0 MODEL_SHAPES='' MANIFEST_PATH=''     # 12/19（0.3.0）: engines・要るエンジンだけ・一覧の写し
CMD=setup
case ${1:-} in
  setup|update|rollback|uninstall|status|engines) CMD=$1; shift ;;
esac
SRC='' O_APP='' O_HOME='' O_MODELS='' O_SCDIR='' O_REPORT='' O_ENGINES='' O_MOVETO='' REMOVE=0 NO_SC=0 NO_MS=0 FULL=0 FORCE=0 YES=0 RMDATA=0 APPLY_NICE=0 PAUSE=0
while [ $# -gt 0 ]; do
  a=$1; v=
  case $a in --*=*) v=${a#*=}; a=${a%%=*} ;; esac
  case $a in
    --source|--app-dir|--sync-home|--models-dir|--shortcut-dir|--report|--lang|--engines|--move-to)
      if [ -z "$v" ]; then
        if [ $# -lt 2 ]; then t err_args "$a"; echo; exit 2; fi
        v=$2; shift
      fi
      case $a in
        --source) SRC=$v ;; --app-dir) O_APP=$v ;; --sync-home) O_HOME=$v ;; --models-dir) O_MODELS=$v ;;
        --shortcut-dir) O_SCDIR=$v ;; --report) O_REPORT=$v ;; --lang) case $v in ja*) LJ=1 ;; *) LJ=0 ;; esac ;;
        --engines) O_ENGINES=$v ;;
        --move-to) O_MOVETO=$v ;;
      esac ;;
    --no-shortcuts) NO_SC=1 ;; --no-model-search) NO_MS=1 ;; --full) FULL=1 ;; --force) FORCE=1 ;;
    --remove) REMOVE=1 ;;
    --yes|-y) YES=1 ;; --remove-data) RMDATA=1 ;; --apply-nice) APPLY_NICE=1 ;; --pause) PAUSE=1 ;;
    -h|--help|help) t usage; exit 0 ;;
    *) t err_args "$a"; echo; exit 2 ;;
  esac
  shift
done

LSEP=", "; [ "$LJ" = 1 ] && LSEP="、"        # 並びの区切り（画面の日本語は「、」）
[ -n "${HOME:-}" ] || { t err_home; echo; exit 2; }
SELF_DIR=$(cd "$(dirname "$0")" && pwd)
SELF="$SELF_DIR/$(basename "$0")"
XDG_DATA=${XDG_DATA_HOME:-$HOME/.local/share}
XDG_CONF=${XDG_CONFIG_HOME:-$HOME/.config}
APP=$(abspath "${O_APP:-${SYNC_APP_DIR:-$XDG_DATA/SyncStrata}}")
BIN=$APP/app                     # 部品ごとに app/<id>/
PREV=$BIN/.prev                  # 入れ替える前の版（部品ごとに 1 つ）
STAGE=$BIN/.stage                # 展開と確かめの作業場（確かめてから名前を変えて入れる）
STATE_DIR=$APP/state
STATE_PATH=$STATE_DIR/state.json
DEFAULT_MODELS=$XDG_DATA/SyncStrata/models     # 起動の道具の既定（oscompat.default_models_dir と同じ）
CHECK_MODE=scan; [ "$FULL" = 1 ] && CHECK_MODE=full

TMPD=$(mktemp -d "${TMPDIR:-/tmp}/syncstrata-setup.XXXXXX") || exit 6
RES=$TMPD/results.txt; COMPREC=$TMPD/comps.txt; ST=$TMPD/state.tsv; ENVF=$TMPD/env.tsv; LUACC=$TMPD/lu.txt
: > "$RES"; : > "$COMPREC"; : > "$ST"; : > "$ENVF"; : > "$LUACC"
EXIT=0; REFUSED=0; ENGINE=; LOCKED=0; T_START=$(now); ENV_DONE=0
trap 'rm -rf "$TMPD"; [ "$LOCKED" = 1 ] && rm -rf "$STATE_DIR/setup.lock"' EXIT
trap 'exit 130' INT TERM

# ============================================================================ 記録（state.json．installer.py と同じ形）
AWK_STATE_IN='
BEGIN { US = "\037" }
{ n = split($1, k, "\034"); ty = $2; v = $3 }
k[1] == "product" { prod = v }
n == 1 && (k[1] == "release" || k[1] == "feed" || k[1] == "sync_home" || k[1] == "rolled_back" || k[1] == "engines_dir") { out = out k[1] US v "\n" }
k[1] == "engines_move" {
  if (n == 2 && (k[2] == "from" || k[2] == "to" || k[2] == "same" || k[2] == "stage" || k[2] == "at")) emv[k[2]] = v
  else if (n == 3 && k[2] == "rels") emrel[++ne] = v
}
n == 3 && k[1] == "components" { if (!(k[2] in cid)) { cid[k[2]] = 1; cord[++nc] = k[2] } c[k[2], k[3]] = v }
n == 3 && k[1] == "prev" { if (!(k[2] in pid)) { pid[k[2]] = 1; pord[++np] = k[2] } p[k[2], k[3]] = v }
n == 2 && k[1] == "skip" { out = out "skip" US k[2] US v "\n" }
n == 2 && k[1] == "shortcuts" && ty == "s" { out = out "short" US v "\n" }
k[1] == "last_update" {
  if (n == 2 && (k[2] == "at" || k[2] == "command" || k[2] == "release" || k[2] == "incomplete" || k[2] == "release_from")) lu[k[2]] = v
  else if (n == 3 && k[2] == "ids") luids[++nl] = v
  else if (n == 3 && (k[2] == "from" || k[2] == "to")) lu[k[2], k[3]] = v
}
END {
  if (prod != "sync-strata") exit
  printf "%s", out
  for (j = 1; j <= nc; j++) { id = cord[j]; print "comp" US id US c[id, "version"] US c[id, "files_sha256"] US c[id, "sha256"] US c[id, "at"] }
  for (j = 1; j <= np; j++) { id = pord[j]; print "prev" US id US p[id, "version"] US p[id, "files_sha256"] }
  if (nl > 0) { print "lu" US lu["at"] US lu["command"] US lu["release"] US lu["incomplete"] US lu["release_from"]; for (j = 1; j <= nl; j++) print "luid" US luids[j] US lu["from", luids[j]] US lu["to", luids[j]] }
  if (emv["from"] != "" && emv["to"] != "") { print "emv" US emv["from"] US emv["to"] US emv["same"] US emv["stage"] US emv["at"]; for (j = 1; j <= ne; j++) print "emvrel" US emrel[j] }
}
'
AWK_ESC='
function esc(x,   m, q, k, o) {
  m = split(x, q, "\\"); o = q[1]; for (k = 2; k <= m; k++) o = o "\\\\" q[k]; x = o
  m = split(x, q, "\""); o = q[1]; for (k = 2; k <= m; k++) o = o "\\\"" q[k]; x = o
  m = split(x, q, "\t"); o = q[1]; for (k = 2; k <= m; k++) o = o "\\t" q[k]
  return o
}
function qq(x) { return "\"" esc(x) "\"" }
function join(a, m, sep,   o, k) { o = ""; for (k = 1; k <= m; k++) o = o (k > 1 ? sep : "") a[k]; return o }
'
AWK_STATE_OUT="$AWK_ESC"'
BEGIN { FS = "\037" }
$1 == "release" { rel = $2 }
$1 == "feed" { feed = $2 }
$1 == "sync_home" { sh = $2; hassh = 1 }
$1 == "rolled_back" { rb = $2; hasrb = 1 }
$1 == "engines_dir" { ed = $2; hased = 1 }
$1 == "emv" { ef = $2; et = $3; es = $4; eg = $5; ea = $6; hasemv = 1 }
$1 == "emvrel" { ne++; er[ne] = qq($2) }
$1 == "comp" { nc++; c[nc] = qq($2) ": {\"version\": " qq($3) ", \"files_sha256\": " qq($4) ", \"sha256\": " qq($5) ", \"at\": " qq($6) "}" }
$1 == "prev" { np++; p[np] = qq($2) ": {\"version\": " qq($3) ", \"files_sha256\": " qq($4) "}" }
$1 == "skip" { ns++; sk[ns] = qq($2) ": " qq($3) }
$1 == "short" { nh++; h[nh] = qq($2) }
$1 == "lu" { luat = $2; lucmd = $3; lurel = $4; luinc = $5; lufrom = $6; haslu = 1 }
$1 == "luid" { nl++; li[nl] = qq($2); lf[nl] = qq($2) ": " qq($3); lt[nl] = qq($2) ": " qq($4) }
END {
  print "{"
  print " \"product\": \"sync-strata\","
  print " \"schema\": 1,"
  print " \"release\": " qq(rel) ","
  print " \"components\": {" (nc ? "\n  " join(c, nc, ",\n  ") "\n " : "") "},"
  print " \"prev\": {" (np ? "\n  " join(p, np, ",\n  ") "\n " : "") "},"
  if (haslu && nl) print " \"last_update\": {\"at\": " qq(luat) ", \"ids\": [" join(li, nl, ", ") "], \"from\": {" join(lf, nl, ", ") "}, \"to\": {" join(lt, nl, ", ") "}, \"command\": " qq(lucmd) ", \"release\": " qq(lurel) ", \"incomplete\": " (luinc == "true" ? "true" : "false") ", \"release_from\": " qq(lufrom) "},"
  else print " \"last_update\": null,"
  print " \"skip\": {" join(sk, ns, ", ") "},"
  print " \"shortcuts\": [" join(h, nh, ", ") "],"
  if (hassh) print " \"sync_home\": " qq(sh) ","
  if (hasrb) print " \"rolled_back\": " qq(rb) ","
  if (hased) print " \"engines_dir\": " qq(ed) ","
  if (hasemv) print " \"engines_move\": {\"from\": " qq(ef) ", \"to\": " qq(et) ", \"same\": " (es == "true" ? "true" : "false") ", \"rels\": [" join(er, ne, ", ") "], \"stage\": " qq(eg) ", \"at\": " qq(ea) "},"
  print " \"feed\": " qq(feed)
  print "}"
}
'
st_load() {
  : > "$ST"
  if [ -f "$STATE_PATH" ] && jflat "$STATE_PATH" > "$TMPD/state.flat" 2>/dev/null; then
    LC_ALL=C $AWK -F '\t' "$AWK_STATE_IN" "$TMPD/state.flat" > "$ST"
  fi
}
st_save() { mkdir -p "$STATE_DIR" && LC_ALL=C $AWK "$AWK_STATE_OUT" "$ST" > "$STATE_PATH.tmp" && mv -f "$STATE_PATH.tmp" "$STATE_PATH"; }
st_get() { LC_ALL=C $AWK -F "$US" -v ty="$1" -v id="$2" '$1 == ty && $2 == id { print $3; exit }' "$ST"; }
st_get1() { LC_ALL=C $AWK -F "$US" -v ty="$1" '$1 == ty { print $2; exit }' "$ST"; }
st_del() { # 型 [id]（id を省くとその型を全部）
  LC_ALL=C $AWK -F "$US" -v ty="$1" -v id="${2-}" -v all="${2+x}" '!($1 == ty && (all == "" || $2 == id))' "$ST" > "$ST.tmp" && mv -f "$ST.tmp" "$ST"
}
st_put() { st_del "$1" "$2"; printf '%s\n' "$1$US$2${3:+$US$3}" >> "$ST"; }       # 型 id 残り（US 区切り）
st_set1() { st_del "$1"; printf '%s\n' "$1$US$2" >> "$ST"; }

# ============================================================================ 版の一覧（manifest.json）
AWK_COMPS='
BEGIN { US = "\037" }
{ n = split($1, k, "\034") }
n == 3 && k[1] == "components" { v[k[2], k[3]] = $3; if (k[2] + 1 > cnt) cnt = k[2] + 1 }
END { for (j = 0; j < cnt; j++) print j US v[j, "id"] US v[j, "version"] US v[j, "files_sha256"] US v[j, "archive"] US v[j, "size"] US v[j, "sha256"] US v[j, "files"] US v[j, "installed_bytes"] US v[j, "variant"] US v[j, "name"] }
'
open_feed() { # 置き場（フォルダー・manifest.json・URL）→ FEED_URL FEED_BASE FEED_FLAT COMPS REL UPDATE_FEED
  local src="$1" mp
  FEED_FLAT=$TMPD/manifest.flat; COMPS=$TMPD/comps.tsv
  # 11/17 H: 一覧の名前は OS ごと（manifest-linux-x64.json．GitHub のリリースは平らな置き場で Windows の一覧とぶつかるため）．
  # 無ければ 0.1.0-1115 までの manifest.json（別の OS の一覧なら下の platform の確かめで断る）
  if is_url "$src"; then
    FEED_URL=1
    case $src in
      *.json) mp=$src; fetch "$mp" "$TMPD/manifest.json" || die "$(t err_download "$mp")" ;;
      *) mp=
         for n in manifest-linux-x64.json manifest.json; do
           if fetch "${src%/}/$n" "$TMPD/manifest.json"; then mp=${src%/}/$n; break; fi
         done
         [ -n "$mp" ] || die "$(t err_download "${src%/}/manifest-linux-x64.json")" ;;
    esac
    FEED_BASE=${mp%/*}/
    mp=$TMPD/manifest.json
  else
    FEED_URL=0
    case $src in
      *.json) mp=$src ;;
      *) mp=${src%/}/manifest-linux-x64.json; [ -f "$mp" ] || mp=${src%/}/manifest.json ;;
    esac
    [ -f "$mp" ] || die "$(t err_no_manifest "$mp")"
    FEED_BASE=$(cd "$(dirname "$mp")" && pwd)
    mp=$FEED_BASE/$(basename "$mp")
  fi
  jflat "$mp" > "$FEED_FLAT" 2>/dev/null || { REFUSED=1; die "$(t err_bad_manifest "$src")" 5; }
  MANIFEST_PATH=$mp      # 12/19: 一覧のファイルそのまま（save_manifest が写す）
  if [ "$(jget "$FEED_FLAT" product)" != sync-strata ] || [ "$(jget "$FEED_FLAT" schema)" != 1 ]; then REFUSED=1; die "$(t err_bad_manifest "$src")" 5; fi
  case $(jget "$FEED_FLAT" platform) in ''|linux-x64) ;; *) die "$(t err_platform "$(jget "$FEED_FLAT" platform)")" 5 ;; esac
  # 部品 python を先に（PC に python3 が無いとき，残りの展開に同梱の Python を使えるように）
  LC_ALL=C $AWK -F '\t' "$AWK_COMPS" "$FEED_FLAT" | LC_ALL=C $AWK -F "$US" '$2 == "python" { print; next } { r = r $0 "\n" } END { printf "%s", r }' > "$COMPS"
  REL=$(jget "$FEED_FLAT" release)
  UPDATE_FEED=$(jget "$FEED_FLAT" update_feed)
  # 置き場の 2 つの形（GitHub のリリースは版ごとに平ら）: この版の zip は版の名前の入った置き場（FEED_THIS），
  # update が見るのは版の名前の入っていない最新の置き場（FEED_LATEST＝…/releases/latest/download．state の feed に書く）．
  # 一覧の update_feed がどちらの形でも，もう片方を作る．release_feed（任意）があれば FEED_THIS はそれ
  FEED_THIS=$(jget "$FEED_FLAT" release_feed)
  FEED_LATEST=$(latest_of "$UPDATE_FEED")
  if [ -z "$FEED_THIS" ]; then
    case ${UPDATE_FEED%/} in
      */releases/latest/download) FEED_THIS="${UPDATE_FEED%/releases/latest/download*}/releases/download/v$REL" ;;
      *) FEED_THIS=$UPDATE_FEED ;;
    esac
  fi
}
# 12/19 エンジン 3（0.3.0．installer.ps1 の Save-Manifest・Restore-Manifest・Show-EngineMismatch と同じ）: 入れた版の一覧の写し
# （state/manifest.json）．後から入れるエンジン（engines）は，この写しの大きさと sha256 で確かめる．入れ替える前の写しは manifest.prev.json に
# 1 つ残し，rollback が版の名前を前に戻した時に写しも戻す（戻せなければ写しを消す: engines は入っている版の一覧だけを受ける）
save_manifest() {
  local cur="$STATE_DIR/manifest.json"
  { [ -n "${MANIFEST_PATH:-}" ] && [ -f "$MANIFEST_PATH" ]; } || return 0
  [ "$MANIFEST_PATH" = "$cur" ] && return 0
  mkdir -p "$STATE_DIR" 2>/dev/null || return 0
  if [ -f "$cur" ]; then
    [ "$(sha256 "$MANIFEST_PATH")" = "$(sha256 "$cur")" ] && return 0
    cp -f "$cur" "$STATE_DIR/manifest.prev.json" 2>/dev/null
  fi
  cp -f "$MANIFEST_PATH" "$cur.tmp" 2>/dev/null && mv -f "$cur.tmp" "$cur"
  return 0
}
restore_manifest() { # 戻した版の名前
  local cur="$STATE_DIR/manifest.json" prev="$STATE_DIR/manifest.prev.json" r=
  [ -f "$prev" ] && jflat "$prev" > "$TMPD/mprev.flat" 2>/dev/null && r=$(jget "$TMPD/mprev.flat" release)
  if [ -n "$r" ] && [ "$r" = "$1" ]; then mv -f "$prev" "$cur"; else rm -f "$cur"; fi
  return 0
}
engine_mismatch() { # 一覧のファイル: 入っている GPU 別のエンジンのうち，版がこの一覧と違う物を「注意」で 1 行ずつ
  local idx cid ver fsha arch size sha nfiles ibytes variant cname hv
  { [ -n "${1:-}" ] && [ -f "$1" ] && jflat "$1" > "$TMPD/mm.flat" 2>/dev/null; } || return 0
  LC_ALL=C $AWK -F '\t' "$AWK_COMPS" "$TMPD/mm.flat" > "$TMPD/mm.tsv"
  while IFS=$US read -r idx cid ver fsha arch size sha nfiles ibytes variant cname <&4; do
    part_dirs "$cid"
    { [ -n "$variant" ] && [ -d "$P_DIR" ]; } || continue
    hv=$(st_get comp "$cid")
    if [ -n "$hv" ] && [ "$hv" != "$ver" ]; then add note "$(t engine_mismatch "$cid" "$hv" "$ver" "$cid")"; fi
  done 4< "$TMPD/mm.tsv"
  return 0
}
latest_of() { # 版の名前の入った GitHub のリリースの置き場 → 最新の置き場（ほかはそのまま）
  case $1 in
    */releases/download/*) printf '%s' "${1%/releases/download/*}/releases/latest/download" ;;
    *) printf '%s' "$1" ;;
  esac
}

# ============================================================================ 展開と取り寄せの道具
# 展開の道具: python3 の zipfile（日本語などの名前を正しく扱う）→ unzip → bsdtar．
# Debian・Ubuntu の unzip は Windows で作った zip の UTF-8 の名前を CP437 として読んで化かすので，-O UTF-8 が使えれば付ける．
# PC に python3 が無いときは，同梱の Python（部品 python．先に入れる）が入った後はそれを使う（py_ok で確かめる）．
py_ok() { [ -x "$1" ] && [ "$("$1" -I -c 'import sys, zipfile; print("ok" if sys.version_info >= (3, 4) else "old")' 2>/dev/null)" = ok ]; }
pick_unzip() {
  local p
  UNZIP_O=''
  if command -v unzip >/dev/null 2>&1 && unzip -h 2>&1 | grep -q 'O CHARSET'; then UNZIP_O='-O UTF-8'; fi
  case ${SYNC_SETUP_UNZIP:-} in
    unzip) UNZIP=unzip; return 0 ;; bsdtar) UNZIP=bsdtar; return 0 ;;
  esac
  for p in python3 /usr/libexec/platform-python python; do
    [ -n "${SYNC_SETUP_NO_SYSPY:-}" ] && break              # 試し: PC に python3 が無い場合
    p=$(command -v "$p" 2>/dev/null) || continue
    if py_ok "$p"; then UNZIP=py; PYX=$p; return 0; fi
  done
  if py_ok "$BIN/python/bin/python3"; then UNZIP=py; PYX=$BIN/python/bin/python3; return 0; fi    # 前に入れた同梱の Python
  [ "${SYNC_SETUP_UNZIP:-}" = py ] && return 1
  if command -v unzip >/dev/null 2>&1; then UNZIP=unzip; return 0; fi
  if command -v bsdtar >/dev/null 2>&1; then UNZIP=bsdtar; return 0; fi
  return 1
}
use_bundled_python() { # 部品 python を入れた後: PC の python3 が無くて unzip などで展開していたなら，同梱の Python に替える
  [ "$UNZIP" = py ] && return 0
  [ -n "${SYNC_SETUP_UNZIP:-}" ] && return 0
  if py_ok "$BIN/python/bin/python3"; then UNZIP=py; PYX=$BIN/python/bin/python3; fi
  [ -n "${PYX:-}" ] || return 0
  [ "$DL" = none ] && DL=python
  return 0
}
zip_names() {
  case $UNZIP in
    unzip) unzip -Z1 "$1" ;;
    py) "$PYX" -I -c 'import sys, zipfile
for n in zipfile.ZipFile(sys.argv[1]).namelist(): print(n)' "$1" ;;
    bsdtar) bsdtar -tf "$1" ;;
  esac
}
# shellcheck disable=SC2086
unpack() { # zip 先（$UNZIP_O は引用しない: 空か「-O UTF-8」）
  local rc
  case $UNZIP in
    unzip) unzip $UNZIP_O -qq -o "$1" -d "$2" < /dev/null; rc=$?; [ "$rc" -le 1 ] ;;
    py) "$PYX" -I -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' "$1" "$2" < /dev/null ;;
    bsdtar) bsdtar -xf "$1" -C "$2" < /dev/null ;;
  esac
}
pick_downloader() {
  DL=${SYNC_SETUP_DOWNLOADER:-}
  [ -n "$DL" ] && return 0
  if command -v curl >/dev/null 2>&1; then DL=curl
  elif command -v wget >/dev/null 2>&1; then DL=wget
  elif [ -n "${PYX:-}" ] || PYX=$(command -v python3 2>/dev/null); then DL=python
  else DL=none; fi
}
fetch() { # URL 先（途中の物は .part．済んだら名前を変える）．11/17 H: URL で落ちなければ gh で（fetch_gh）
  local tmp="$2.part" prog=-sS
  mkdir -p "$(dirname "$2")" || return 1
  rm -f "$tmp"
  [ -t 2 ] && prog=-#
  case $DL in
    curl) curl -fL --retry 2 --connect-timeout 30 $prog -o "$tmp" "$1" < /dev/null ;;
    wget) wget -q -O "$tmp" "$1" < /dev/null ;;
    python) "$PYX" -I -c 'import shutil, sys, urllib.request
with urllib.request.urlopen(sys.argv[1], timeout=120) as r, open(sys.argv[2], "wb") as f: shutil.copyfileobj(r, f, 1 << 23)' "$1" "$tmp" < /dev/null ;;
    *) false ;;
  esac && { mv -f "$tmp" "$2"; return 0; }
  rm -f "$tmp"
  fetch_gh "$1" "$2"
}
# 11/17 H: GitHub のリリースが非公開のあいだは URL では落ちない（404）．gh（GitHub CLI）があり，その人に見える置き場なら
# gh release download で落とす（…/releases/latest/download/<名前> は最新の版，…/releases/download/<版>/<名前> はその版）．
# gh が無い・ログインしていない・見えないアカウントなら 1（呼んだ側が手で置く案内を出す）
fetch_gh() { # URL 先
  local rest repo tag name d
  command -v gh >/dev/null 2>&1 || return 1
  case $1 in https://github.com/*/*/releases/*/*) ;; *) return 1 ;; esac
  rest=${1#https://github.com/}
  repo=$(printf '%s' "$rest" | cut -d/ -f1-2)
  name=${1##*/}
  case $rest in
    */releases/latest/download/*) tag= ;;
    */releases/download/*/*) tag=$(printf '%s' "$rest" | cut -d/ -f5) ;;
    *) return 1 ;;
  esac
  d=$(mktemp -d "$TMPD/gh.XXXXXX") || return 1
  if gh release download $tag -R "$repo" -p "$name" -D "$d" < /dev/null > /dev/null 2> "$d.err" && [ -f "$d/$name" ]; then
    mv -f "$d/$name" "$2"; rm -rf "$d" "$d.err"; return 0
  fi
  rm -rf "$d" "$d.err"
  return 1
}

# ============================================================================ 部品を調べる
# 部品のフォルダー（app/<id>）の _pkg/files.tsv と照らす．入れた直後の大きさと時刻を state/<id>.scan.tsv に控え，
# 次からは大きさか時刻が変わったファイルだけ sha256 を計る（--full で全部．sizes は展開した直後: zip は sha256 と CRC で確かめ済み）．
AWK_TC='
BEGIN { FS = "\t" }
function ns(t,   q, f) { split(t, q, "."); f = substr(q[2] "000000000", 1, 9); return q[1] f }
FILENAME == ARGV[1] { as[$1] = $2; am[$1] = ns($3); next }
FILENAME == ARGV[2] { sc[$1] = $2 "\t" $3; next }
{
  rel = $1; gsub(/\\/, "/", rel); files++
  if (!(rel in as) || as[rel] != $2) { print rel > badf; bad++; next }
  bytes += $2
  if (mode == "sizes") next
  if (mode == "scan" && (rel in sc) && sc[rel] == $2 "\t" am[rel]) next
  hashed++; print $3 "  " rel > listf
}
END { printf "%d %d %d %.0f\n", files, bad, hashed, bytes }
'
test_component() { # フォルダー 控え 方式（full|scan|sizes）→ TC_STATE TC_VERSION TC_FSHA TC_FILES TC_BAD TC_HASHED
  local d="$1" scan="$2" mode="$3" h r
  TC_STATE=missing TC_VERSION='' TC_FSHA='' TC_FILES=0 TC_BAD=0 TC_HASHED=0
  : > "$TMPD/bad.txt"; : > "$TMPD/hash.lst"
  [ -d "$d" ] || return 0
  if [ ! -f "$d/_pkg/component.json" ] || [ ! -f "$d/_pkg/files.tsv" ]; then TC_STATE=broken; TC_BAD=1; return 0; fi
  if ! jflat "$d/_pkg/component.json" > "$TMPD/cj.flat" 2>/dev/null; then TC_STATE=broken; TC_BAD=1; return 0; fi
  TC_VERSION=$(jget "$TMPD/cj.flat" version); TC_FSHA=$(jget "$TMPD/cj.flat" files_sha256)
  h=$(sha256 "$d/_pkg/files.tsv")
  if [ "$h" != "$TC_FSHA" ]; then TC_STATE=broken; TC_BAD=1; return 0; fi
  find "$d" -type f -printf '%P\t%s\t%T@\n' > "$TMPD/actual.tsv" 2>/dev/null
  [ "$mode" = scan ] && [ -f "$scan" ] || scan=/dev/null
  r=$(LC_ALL=C $AWK -v mode="$mode" -v listf="$TMPD/hash.lst" -v badf="$TMPD/bad.txt" "$AWK_TC" "$TMPD/actual.tsv" "$scan" "$d/_pkg/files.tsv")
  # shellcheck disable=SC2086
  set -- $r
  TC_FILES=${1:-0} TC_BAD=${2:-0} TC_HASHED=${3:-0}
  if [ "$TC_HASHED" -gt 0 ]; then
    (cd "$d" && LC_ALL=C sha256sum -c --quiet "$TMPD/hash.lst" 2>/dev/null) | sed -n 's/: FAILED.*$//p' >> "$TMPD/bad.txt"
    TC_BAD=$(wc -l < "$TMPD/bad.txt" | tr -d ' ')
  fi
  if [ "$TC_BAD" -gt 0 ]; then TC_STATE=broken; else TC_STATE=ok; fi
}
write_scan() { # フォルダー 控え（files.tsv にある物の「道のり 大きさ 時刻(ns)」）
  mkdir -p "$(dirname "$2")"
  find "$1" -type f -printf '%P\t%s\t%T@\n' > "$TMPD/ws.tsv" 2>/dev/null
  LC_ALL=C $AWK -F '\t' '
    function ns(t,   q, f) { split(t, q, "."); f = substr(q[2] "000000000", 1, 9); return q[1] f }
    FILENAME == ARGV[1] { a[$1] = $2 "\t" ns($3); next }
    { rel = $1; gsub(/\\/, "/", rel); if (rel in a) print rel "\t" a[rel] }' "$TMPD/ws.tsv" "$1/_pkg/files.tsv" > "$2"
}
cmp_version() { # SemVer 2.0.0 準拠（installer.ps1 Compare-Version・update_core.py ver_key と 1:1 一致．1・0・-1）
  LC_ALL=C $AWK -v a="$1" -v b="$2" '
    function isn(x) { return x ~ /^[0-9]+$/ }
    function trim(s) { gsub(/^[ \t\r\n]+|[ \t\r\n]+$/, "", s); return s }
    function cmp_parts(pa, na, pb, nb,   m, k, x, y, bx, by) {
      m = na < nb ? na : nb
      for (k = 1; k <= m; k++) {
        x = pa[k]; y = pb[k]
        if (x == y) continue
        if (isn(x) && isn(y)) {
          bx = x; sub(/^0+/, "", bx); if (bx == "") bx = "0"
          by = y; sub(/^0+/, "", by); if (by == "") by = "0"
          if (length(bx) != length(by)) return (length(bx) > length(by)) ? 1 : -1
          if (bx != by) return (bx > by) ? 1 : -1
          continue
        }
        if (isn(x) && !isn(y)) return -1
        if (!isn(x) && isn(y)) return 1
        return (x "" > y "") ? 1 : -1
      }
      if (na != nb) return (na > nb) ? 1 : -1
      return 0
    }
    BEGIN {
      sa = trim(a); sub(/\+.*$/, "", sa)
      sb = trim(b); sub(/\+.*$/, "", sb)
      da = index(sa, "-"); if (da > 0) { ca = substr(sa, 1, da - 1); ra = substr(sa, da + 1) } else { ca = sa; ra = "" }
      db = index(sb, "-"); if (db > 0) { cb = substr(sb, 1, db - 1); rb = substr(sb, db + 1) } else { cb = sb; rb = "" }
      na = (ca == "") ? 0 : split(ca, pca, /\./)
      nb = (cb == "") ? 0 : split(cb, pcb, /\./)
      c = cmp_parts(pca, na, pcb, nb); if (c != 0) { print c; exit }
      ira = (ra == "") ? 1 : 0; irb = (rb == "") ? 1 : 0
      if (ira != irb) { print (ira > irb) ? 1 : -1; exit }
      if (ira == 1) { print 0; exit }
      npa = split(ra, ppa, /[.\-]/); npb = split(rb, ppb, /[.\-]/)
      print cmp_parts(ppa, npa, ppb, npb)
    }'
}
is_older_version() { # new cur → new < cur なら 0（真）
  case "$1" in [0-9]*) ;; *) return 1 ;; esac
  case "$2" in [0-9]*) ;; *) return 1 ;; esac
  [ "$(cmp_version "$1" "$2")" -lt 0 ]
}
plan_for() { # id 版 files_sha256（TC_* を見て PL_ACT PL_WHY）
  local c sk
  case $TC_STATE in
    missing) PL_ACT=install; PL_WHY=$(t why_new); return ;;
    broken)
      if [ "$TC_VERSION" = "$2" ]; then PL_ACT=repair; PL_WHY=$(t why_repair "$TC_BAD")
      else PL_ACT=install; PL_WHY=$(t why_broken_upgrade "${TC_VERSION:-?}" "$2"); fi
      return ;;
  esac
  c=$(cmp_version "$TC_VERSION" "$2")
  if [ "$c" -gt 0 ]; then
    # 12/19（0.3.0）: engines は，入っている版の一覧の物をそのまま入れる（新しくても）．更新の後に engines で足したエンジンは rollback で
    # 戻らないので，戻した版の serve の隣に新しい版のまま残る（installer.ps1 の P1a-b の B1 と同じ）
    if [ -n "$ENGINE_ONLY" ]; then PL_ACT=install; PL_WHY=$(t why_engines_reinstall "$TC_VERSION" "$2"); return; fi
    PL_ACT=skip; PL_WHY=$(t why_newer_installed "$TC_VERSION"); return
  fi
  if [ "$c" -lt 0 ]; then
    # 12/13 0.2.1 #17（本人の決め 案 A）: rollback で戻した版（state の skip）も入れる．setup・update は利用者が流す物なので，戻した後に
    # 上げ直すと全部が新しい版になる（前は skip と同じ版を飛ばし，版の名前が上がった部品だけが古いまま残った．GitHub #7）．
    # skip を見るのは更新の知らせ（update_core の --check）だけ．--force は前の版の更新の道具が渡すので受けるが，もう要らない
    sk=$(st_get skip "$1")
    if [ "$sk" = "$2" ]; then PL_ACT=install; PL_WHY=$(t why_rolled_back "$TC_VERSION" "$2"); return; fi
    PL_ACT=install; PL_WHY=$(t why_upgrade "$TC_VERSION" "$2"); return
  fi
  if [ "$TC_FSHA" != "$3" ]; then PL_ACT=install; PL_WHY=$(t why_rebuild "$2"); return; fi
  PL_ACT=skip; PL_WHY=$(t why_same)
}

# ============================================================================ 部品を入れる
# 部品の zip を手元に用意して大きさと sha256 を確かめる（C_ID C_ARCH C_SIZE C_SHA を使う）→ ZIP ZIP_TMP．だめなら FAIL を書いて 1
get_archive() {
  local name="${C_ARCH##*/}" dl="$STATE_DIR/download" p dd uf u ok
  ZIP='' ZIP_TMP=0
  if [ "$FEED_URL" = 1 ]; then
    p=$dl/$name
    u=$FEED_BASE$name; is_url "$C_ARCH" && u=$C_ARCH        # 一覧が URL で指していればそれ．ほかは一覧の隣（リリースは平ら）
    if ! { [ -f "$p" ] && [ "$(fsize "$p")" = "$C_SIZE" ] && [ "$(sha256 "$p")" = "$C_SHA" ]; }; then
      [ "$DL" = none ] && { FAIL=$(t err_no_downloader "$name"); return 1; }
      fetch "$u" "$p" || { FAIL=$(t err_download "$u"); return 1; }
    fi
    ZIP_TMP=1
  else
    case "/$C_ARCH/" in */../*) FAIL=$(t err_zip_outside "$C_ARCH"); REFUSED=1; return 1 ;; esac
    p=$FEED_BASE/$C_ARCH
    # 0.2.1 #9（12/13 エンジン 3）: 公開のリリースと同じ平らな並び（components/ の段が無い）は，一覧の隣に名前だけで置いた zip
    if [ ! -f "$p" ] && [ -f "$FEED_BASE/$name" ]; then p=$FEED_BASE/$name; fi
    if [ ! -f "$p" ]; then
      # 手で落とした zip を setup の隣（展開したフォルダーか，その 1 つ上）に置けば，それを使う
      for dd in "$DIST_ROOT" "$(dirname "$DIST_ROOT")"; do
        if [ -n "$DIST_ROOT" ] && [ -f "$dd/$name" ]; then p=$dd/$name; break; fi
      done
    fi
    if [ ! -f "$p" ]; then
      { is_url "$FEED_THIS" || is_url "$FEED_LATEST"; } || { FAIL=$(t err_zip_missing "$p"); return 1; }
      p=$dl/$name
      say "$(t say_fetch "$C_ID" "$(mb "$C_SIZE")")"
      if [ -f "$p" ] && [ "$(fsize "$p")" = "$C_SIZE" ] && [ "$(sha256 "$p")" != "$C_SHA" ]; then rm -f "$p"; fi
      if ! { [ -f "$p" ] && [ "$(fsize "$p")" = "$C_SIZE" ]; }; then
        [ "$DL" = none ] && { FAIL=$(t err_no_downloader "$name"); return 1; }
        ok=0
        for uf in "$FEED_THIS" "$FEED_LATEST"; do          # この版の置き場 → 最新の置き場（同じ版の zip が残っていれば）
          is_url "$uf" || continue
          if fetch "${uf%/}/$name" "$p"; then ok=1; break; fi
        done
        [ "$ok" = 1 ] || { FAIL=$(t err_download "${FEED_THIS%/}/$name"); return 1; }
      fi
      ZIP_TMP=1        # 入れたら消す（エンジンは 1 GB 近い）
    fi
  fi
  if [ "$(fsize "$p")" != "$C_SIZE" ]; then REFUSED=1; FAIL=$(t err_zip_size "$C_ID" "$(fsize "$p")" "$C_SIZE"); [ "$ZIP_TMP" = 1 ] && rm -f "$p"; return 1; fi
  if [ "$(sha256 "$p")" != "$C_SHA" ]; then REFUSED=1; FAIL=$(t err_zip_sha "$C_ID"); [ "$ZIP_TMP" = 1 ] && rm -f "$p"; return 1; fi
  ZIP=$p
}
# 確かめてから入れる: 作業場に展開 → 一覧の版・files_sha256 と全ファイルの大きさ → 実行の印 → 前の版を .prev へ（同じ版の修理なら捨てる）→ 名前を変えて入れる
# 12/01: ほかの処理が一瞬つかんでいる時のために，10 回まで 1 秒おきにやり直す．行き先が在るときは動かさない（中に入ってしまうため）
mv_dir() { # 元 先
  local n=0
  while :; do
    [ -e "$2" ] && return 1
    mv "$1" "$2" 2>/dev/null && return 0
    n=$((n + 1)); [ "$n" -ge 10 ] && return 1
    sleep 1
  done
}
install_component() { # id 版 files_sha256 zip 前を残す(0|1)
  local cid="$1" stage dest prev bad l
  part_dirs "$1"; stage=$P_STAGE/$1; dest=$P_DIR; prev=$P_PREV      # P3b: エンジンの部品は，エンジンの置き場とその下の .stage・.prev
  mkdir -p "$P_BIN" 2>/dev/null
  rm -rf "$stage"; mkdir -p "$stage" || { FAIL=$(t err_move "$stage"); return 1; }
  bad=$(zip_names "$4" | LC_ALL=C $AWK '/^\// || /(^|\/)\.\.(\/|$)/ { print; exit }')
  if [ -n "$bad" ]; then rm -rf "$stage"; REFUSED=1; FAIL=$(t err_badpath "$cid" "$bad"); return 1; fi
  unpack "$4" "$stage" || { rm -rf "$stage"; FAIL=$(t err_unzip "$cid"); return 1; }
  test_component "$stage" "" sizes
  if [ "$TC_STATE" != ok ] || [ "$TC_FSHA" != "$3" ] || [ "$TC_VERSION" != "$2" ]; then
    rm -rf "$stage"; REFUSED=1; FAIL=$(t err_content "$cid" "$TC_STATE" "$TC_BAD"); return 1
  fi
  if [ -f "$stage/_pkg/exec.txt" ]; then
    while IFS= read -r l || [ -n "$l" ]; do
      [ -n "$l" ] && [ -f "$stage/$l" ] && chmod +x "$stage/$l"
    done < "$stage/_pkg/exec.txt"
  fi
  if [ -e "$dest" ]; then
    if [ "$5" = 1 ]; then
      mkdir -p "$(dirname "$prev")"; rm -rf "${prev:?}"
      mv_dir "$dest" "$prev" || { rm -rf "$stage"; FAIL=$(t err_move "$dest"); return 1; }
      [ -f "$STATE_DIR/$cid.scan.tsv" ] && mv -f "$STATE_DIR/$cid.scan.tsv" "$STATE_DIR/prev-$cid.scan.tsv"
    else
      rm -rf "$dest"
      [ -e "$dest" ] && { rm -rf "$stage"; FAIL=$(t err_move "$dest"); return 1; }
    fi
  fi
  if ! mv_dir "$stage" "$dest"; then
    # 12/01: 新しい物を置けなかったら，.prev に移した前の版を元の場所に戻す（前は戻さず，部品が無くなった）
    FAIL=$(t err_move "$dest")
    if [ "$5" = 1 ] && [ ! -e "$dest" ] && [ -e "$prev" ]; then
      if mv_dir "$prev" "$dest"; then
        [ -f "$STATE_DIR/prev-$cid.scan.tsv" ] && mv -f "$STATE_DIR/prev-$cid.scan.tsv" "$STATE_DIR/$cid.scan.tsv"
      else
        FAIL="$FAIL [$prev]"
      fi
    fi
    rm -rf "$stage"
    return 1
  fi
  write_scan "$dest" "$STATE_DIR/$cid.scan.tsv"
}

# 今の版と .prev の前の版を入れ替える（rollback）．途中で動かせなかったら今の版を元に戻して 1 を返す
swap_component() { # id
  part_dirs "$1"      # P3b
  if [ -e "$P_DIR" ]; then mv_dir "$P_DIR" "$P_STAGE/swap-$1" || return 1; fi
  if ! mv_dir "$P_PREV" "$P_DIR"; then
    [ -e "$P_STAGE/swap-$1" ] && [ ! -e "$P_DIR" ] && mv_dir "$P_STAGE/swap-$1" "$P_DIR"
    return 1
  fi
  [ -e "$P_STAGE/swap-$1" ] && mv_dir "$P_STAGE/swap-$1" "$P_PREV"
  return 0
}

# 入れた先の app/ の下の実行ファイルで動いているプロセス（エンジン・dsh・中継・アプリの枠・同梱の Python）
app_processes() {
  local real p e g
  [ -d "$BIN" ] || return 0
  real=$(cd "$BIN" && pwd -P)
  find /proc -mindepth 2 -maxdepth 2 -name exe -lname "$real/*" 2>/dev/null | while IFS= read -r p; do
    e=$(readlink "$p" 2>/dev/null) || continue
    # 12/19（0.3.0．engines）: GUARD_IDS（, 区切りの部品の名前）がある時は，その部品のフォルダーの物だけ（エンジンを足す間，アプリは動いたまま）
    if [ -n "$GUARD_IDS" ]; then g=${e#"$real"/}; case ",$GUARD_IDS," in *",${g%%/*},"*) ;; *) continue ;; esac; fi
    p=${p#/proc/}; printf '%s %s\n' "${p%/exe}" "${e#"$real"/}"
  done
  # P3b: 入れ先の外のエンジンの置き場（移している最中は，元と先の両方）の，エンジンの部品のフォルダーの物
  engine_roots > "$TMPD/eroots.txt" 2>/dev/null
  while IFS= read -r real <&5; do
    [ -d "$real" ] || continue
    real=$(cd "$real" && pwd -P)
    find /proc -mindepth 2 -maxdepth 2 -name exe -lname "$real/engine-*" 2>/dev/null | while IFS= read -r p; do
      e=$(readlink "$p" 2>/dev/null) || continue
      g=${e#"$real"/}
      is_engine_part "${g%%/*}" || continue
      if [ -n "$GUARD_IDS" ]; then case ",$GUARD_IDS," in *",${g%%/*},"*) ;; *) continue ;; esac; fi
      p=${p#/proc/}; printf '%s %s\n' "${p%/exe}" "$e"
    done
  done 5< "$TMPD/eroots.txt"
}
assert_not_running() {
  local ps pid exe
  ps=$(app_processes)
  [ -z "$ps" ] && return 0
  say ""
  say "!! $(t running_head)"
  printf '%s\n' "$ps" | while read -r pid exe; do say "$(t running_item "$pid" "$exe")"; done
  say "$(t running_hint "$BIN/launcher/sync.sh")"
  EXIT=7
  return 1
}

comp_rec() { printf '%s\n' "$1$US$2$US$3$US$4$US$5$US$6$US$7$US$8$US$9" >> "$COMPREC"; }   # id 何をした 前 後 調べ秒 計った数 ファイル数 大きさ 入れ秒

# ============================================================================ 部品をそろえる（setup と update が共有する）
# 1 回目は variant の無い部品（起動の道具・Python を含む）．2 回目は GPU に合う variant（engine-<種類>）だけ．
# 12/04 エンジン 3（検閲解除の直し 3．管理の GO 17:31．installer.ps1 の Resolve-EngineVariant と同じ）: update の 2 回目（GPU 別のエンジン）．
# 0.1.0〜0.1.4 の update は，GPU が分からないと何も言わずに飛ばし，前の版の strata が新しい serve の隣に残りえた．
#   GPU を調べられなかった（G_KIND unknown．起動の道具の sync env も答えなかった）: 失敗．終了コード 8（一部だけ入れ替えた: variant の無い
#     部品は 1 回目で入れ替え済み．版の名前を新しくしないので，次の update でもう一度入れる．前の失敗の番号は残す）
#   この PC の GPU に合う物が無い: 飛ばした．版の一覧にその種類の部品が無い: 飛ばした
engine_variant_pass() {
  if [ -n "$ENGINE" ]; then
    if LC_ALL=C $AWK -F "$US" -v e="$ENGINE" '$10 == e { f = 1 } END { exit !f }' "$COMPS"; then sync_components variant
    else add skipped "$(t engine_no_part "$ENGINE")"; fi
  elif [ "${G_KIND:-unknown}" = unknown ]; then
    add failed "$(t engine_unchecked)"
    [ "$EXIT" = 0 ] && EXIT=8
  else
    add skipped "$(t engine_none_up)"
  fi
  return 0
}
# 12/19 エンジン 3（0.3.0．本人 12/19 10:33・10:52．installer.ps1 の Test-EngineWanted・Get-ModelShapes と同じ）: GPU 別のエンジンは，
# 要る物だけ入れる（最初の zip にエンジンは入らない）．形は部品の名前から読む: engine-<世代> は flash_next（Sync），engine-<世代>-<形> はその形．
#   setup  : もう入っている物（直す・入れ替える）と，手元にモデルがある形の物．モデルが無ければ入れない（モデルを取る時にアプリが入れる）
#   update : もう入っている物だけ（新しい形のエンジンは足さない）      engines: --engines で指した物だけ
engine_shape() { # 部品の名前 variant
  case $1 in
    "engine-$2") printf flash_next ;;
    "engine-$2-"*) printf '%s' "${1#"engine-$2-"}" ;;
  esac
}
engine_wanted() { # 部品の名前 variant
  part_dirs "$1"
  if [ -d "$P_DIR" ] || [ -n "$(st_get comp "$1")" ]; then return 0; fi
  [ "$IS_UPDATE" = 1 ] && return 1
  case " $MODEL_SHAPES " in *" $(engine_shape "$1" "$2") "*) return 0 ;; esac
  return 1
}
model_shapes() { # → MODEL_SHAPES（空白区切り．手元にそろっているモデルの形）
  local d='' ld sh
  MODEL_SHAPES=''
  [ -s "$TMPD/cat.flat" ] || return 0
  [ -f "$SETTINGS" ] && jflat "$SETTINGS" > "$TMPD/set.flat" 2>/dev/null && d=$(jget "$TMPD/set.flat" models_dir)
  if [ -z "$d" ] || [ "$d" = auto ]; then d=$DEFAULT_MODELS; fi      # 起動の道具の既定と同じ
  [ -d "$d" ] || return 0
  LC_ALL=C $AWK -F '\t' "$AWK_SHAPES" "$TMPD/cat.flat" > "$TMPD/shapes.tsv"
  while IFS=$US read -r ld sh <&4; do
    { [ -n "$ld" ] && pack_ok "$d/$ld"; } || continue
    case " $MODEL_SHAPES " in *" $sh "*) ;; *) MODEL_SHAPES="${MODEL_SHAPES:+$MODEL_SHAPES }$sh" ;; esac
  done 4< "$TMPD/shapes.tsv"
  return 0
}
sync_components() { # base|variant
  local pass="$1" plan="$TMPD/plan.$1" todo=0 t0 chk chk2 keep tag at later=''
  local idx cid ver fsha arch size sha nfiles ibytes variant cname act why hst hver hfsha hh
  : > "$plan"
  while IFS=$US read -r idx cid ver fsha arch size sha nfiles ibytes variant cname <&3; do
    [ -n "$cid" ] || continue
    if [ "$pass" = variant ]; then
      [ -n "$variant" ] || continue
      if [ -n "$ENGINE_ONLY" ]; then case ",$ENGINE_ONLY," in *",$cid,"*) ;; *) continue ;; esac      # engines: 指した物だけ
      elif [ "$variant" != "$ENGINE" ]; then continue
      elif ! engine_wanted "$cid" "$variant"; then later="${later:+$later$LSEP}$cid"; continue; fi      # 要る物だけ．ほかはモデルを取る時に
    else [ -z "$variant" ] || continue; fi
    t0=$(now)
    part_dirs "$cid"
    test_component "$P_DIR" "$STATE_DIR/$cid.scan.tsv" "$CHECK_MODE"
    plan_for "$cid" "$ver" "$fsha"
    chk=$(elapsed "$t0")
    [ "$PL_ACT" = skip ] || todo=1
    printf '%s\n' "$idx$US$cid$US$ver$US$fsha$US$arch$US$size$US$sha$US$nfiles$US$ibytes$US$variant$US$cname$US$PL_ACT$US$PL_WHY$US$TC_STATE$US$TC_VERSION$US$TC_FSHA$US$TC_HASHED$US$chk" >> "$plan"
  done 3< "$COMPS"
  if [ -n "$later" ]; then add later "$(t engine_later "$later")"; fi
  if [ "$todo" = 1 ] && ! assert_not_running; then
    while IFS=$US read -r idx cid ver fsha arch size sha nfiles ibytes variant cname act why hst hver hfsha hh chk <&3; do
      if [ "$act" = skip ]; then add skipped "$(t line_stopped "$cid" "$ver" "$why")"; else add stopped "$(t line_stopped "$cid" "$ver" "$why")"; fi
    done 3< "$plan"
    return
  fi
  while IFS=$US read -r idx cid ver fsha arch size sha nfiles ibytes variant cname act why hst hver hfsha hh chk <&3; do
    if [ "$act" = skip ]; then
      # 12/01: 記録が書かれる前に止まった回の後（ディスクは新しいのに記録は古い）は，ここで記録をディスクに合わせる
      if [ "$hfsha" = "$fsha" ] && [ "$(LC_ALL=C $AWK -F "$US" -v id="$cid" '$1 == "comp" && $2 == id { print $4; exit }' "$ST")" != "$fsha" ]; then
        st_put comp "$cid" "$ver$US$fsha$US$sha$US$(date +%Y-%m-%dT%H:%M:%S)"
      fi
      add skipped "$(t line_skip "$cid" "$ver" "$why" "$chk")"
      comp_rec "$cid" skip "$hver" "$ver" "$chk" "$hh" "$nfiles" "$ibytes" 0
      continue
    fi
    t0=$(now); FAIL=
    say "$(t hdr_comp "$cid" "$cname" "$why")"
    keep=0; [ "$act" = install ] && [ "$hst" != missing ] && keep=1      # 版が変わるときだけ前の版を残す
    C_ID=$cid C_ARCH=$arch C_SIZE=$size C_SHA=$sha
    if get_archive && install_component "$cid" "$ver" "$fsha" "$ZIP" "$keep"; then
      [ "$ZIP_TMP" = 1 ] && rm -f "$ZIP"
      if [ "$keep" = 1 ]; then
        st_put prev "$cid" "$hver$US$hfsha"
        printf '%s\n' "$cid$US$hver$US$ver" >> "$LUACC"
      fi
      at=$(date +%Y-%m-%dT%H:%M:%S)
      st_put comp "$cid" "$ver$US$fsha$US$sha$US$at"
      if [ "$(st_get skip "$cid")" = "$ver" ]; then st_del skip "$cid"; fi     # 12/13 #17: 入れ直した版は，もう戻した版ではない
      [ "$cid" = python ] && use_bundled_python
      tag=installed; [ "$act" = repair ] && tag=repaired
      chk2=$(elapsed "$t0")
      add "$tag" "$(t line_done "$cid" "$ver" "$why" "$nfiles" "$(mb "$ibytes")" "$chk2")"
      comp_rec "$cid" "$act" "$hver" "$ver" "$chk" "$hh" "$nfiles" "$ibytes" "$chk2"
    else
      add failed "$(t line_fail "$cid" "$ver" "$FAIL")"
      if [ "$EXIT" = 0 ]; then if [ "$REFUSED" = 1 ]; then EXIT=5; else EXIT=6; fi; fi
      comp_rec "$cid" failed "$hver" "$ver" "$chk" "$hh" "$nfiles" "$ibytes" "$(elapsed "$t0")"
    fi
  done 3< "$plan"
  rm -rf "$STAGE"
  [ "$EBIN" = "$BIN" ] || clear_engine_stage "$EBIN"      # P3b: エンジンの置き場の作業場は，この道具の物だけ
}
# このコマンドで版を入れ替えた部品を last_update に（1 回目と 2 回目の両方．rollback が戻す物）
commit_last_update() {
  # 12/01: 途中で失敗した update の続き（同じ版）は，前の記録に足す（前は 2 回目の分だけになり，rollback が 1 回目の部品を戻さなかった）
  local inc=false rel= old=0 from
  from=$(st_get1 release)     # 12/13 #17: 入れ替える前の版の名前（rollback が全部戻せた時に release をこれに戻す）
  if [ "$CMD" = update ]; then rel=${REL-}; [ "$EXIT" = 0 ] || inc=true; fi
  if [ "$CMD" = update ] && LC_ALL=C $AWK -F "$US" -v r="$rel" '$1 == "lu" && $4 == r && $5 == "true" { f = 1 } END { exit !f }' "$ST"; then
    old=1
    LC_ALL=C $AWK -F "$US" -v US="$US" '$1 == "luid" { print $2 US $3 US $4 }' "$ST" > "$LUACC.old"
  else
    : > "$LUACC.old"
  fi
  [ -s "$LUACC" ] || [ "$old" = 1 ] || return 0
  st_del lu; st_del luid
  printf '%s\n' "lu$US$(date +%Y-%m-%dT%H:%M:%S)$US$CMD$US$rel$US$inc$US$from" >> "$ST"
  LC_ALL=C $AWK -F "$US" -v US="$US" '!s[$1]++ { print "luid" US $0 }' "$LUACC.old" "$LUACC" >> "$ST"
}

# ============================================================================ 対応環境の調べ（GPU とエンジンの選び方・依存）
# 調べは起動の道具の sync_env.py と同じ鍵．SYNC_ENV_OVERRIDE（JSON）があれば，その鍵の値で置き換える（gpus・adapters・avx2・avx512・ram_gib・glibc・kfd・amdgpu）．
AWK_PICK='
BEGIN { FS = "\037"; US = "\037"
  nt = split(ENVIRON["NV_TABLE"], L, "\n"); for (j = 1; j <= nt; j++) { split(L[j], f, " "); lo[j] = f[1]; hi[j] = f[2]; en[j] = f[3]; kd[j] = f[4] }
  nr = split(ENVIRON["RADEON_IDS"], L, "\n"); for (j = 1; j <= nr; j++) { split(L[j], f, " "); rlo[j] = hex(f[1]); rhi[j] = hex(f[2]); ren[j] = f[3] }
  nn = split(ENVIRON["RADEON_NAMES"], L, "\n"); for (j = 1; j <= nn; j++) { split(L[j], f, " "); nen[j] = f[1]; nre[j] = substr(L[j], length(f[1]) + 2) }
  ni = split(ENVIRON["AMD_IGPU_IDS"], f, " "); for (j = 1; j <= ni; j++) igid[hex(f[j])] = 1
  igre = ENVIRON["IGPU_NAME_RE"]
}
function hex(h,   k, v, c) { h = tolower(h); sub(/^0x/, "", h); if (h == "") return -1; v = 0; for (k = 1; k <= length(h); k++) { c = index("0123456789abcdef", substr(h, k, 1)); if (!c) return -1; v = v * 16 + c - 1 } return v }
function intable(cc,   m) { for (m = 1; m <= nt; m++) if (cc + 0 >= lo[m] + 0 && cc + 0 < hi[m] + 0) return m; return 0 }
function expl(cc,   m) { m = intable(cc); return (m > 0 && kd[m] == "experimental") ? 1 : 0 }
FILENAME == ARGV[1] { ng++; gn[ng] = $1; gc[ng] = $2; gd[ng] = $3; gv[ng] = $4; next }
{ na++; an[na] = $1; av[na] = $2; adev[na] = $3; adrv[na] = $4; aven[na] = $5 }
END {
  if (ng) {
    # 11/18 W8: launcher の _pick_nvidia と同じ順（対応するか → 試験的でない物を先に → VRAM → cc）
    best = 0
    for (j = 1; j <= ng; j++) { it = intable(gc[j]) > 0; nx = it && !expl(gc[j])
      if (!best || it > bit || (it == bit && (nx > bnx || (nx == bnx && (gv[j] + 0 > bv + 0 || (gv[j] + 0 == bv + 0 && gc[j] + 0 > bc + 0)))))) { best = j; bit = it; bnx = nx; bc = gc[j]; bv = gv[j] } }
    j = best; m = intable(gc[j])
    if (m) { print en[m] US kd[m] US gn[j] US "nvidia" US gv[j] US gd[j] US "" US ""; exit }
    # 全部対応外: 対応する Radeon があればそれ（下の探し）．無ければこの断りを出す（Tesla P100＝cc 6.0 は理由つき）
    nvres = "" US ((gc[j] + 0 >= 6.0 && gc[j] + 0 < 6.1) ? "p100" : "too_old") US gn[j] US "nvidia" US gv[j] US gd[j] US "" US ""
  }
  first = 0
  for (j = 1; j <= na; j++) {
    ln = tolower(an[j]); vend = tolower(aven[j])
    if (!(vend == "0x1002" || (vend == "" && ln ~ /radeon|(^|[^a-z])amd([^a-z]|$)/))) continue
    if (!first) first = j
    d = hex(adev[j])
    if (d >= 0) for (m = 1; m <= nr; m++) if (d >= rlo[m] && d <= rhi[m]) { print ren[m] US "experimental" US an[j] US "amd" US av[j] US "" US adev[j] US adrv[j]; exit }
    for (m = 1; m <= nn; m++) if (ln ~ nre[m]) { print nen[m] US "experimental" US an[j] US "amd" US av[j] US "" US adev[j] US adrv[j]; exit }
  }
  if (nvres != "") { print nvres; exit }
  if (first) { j = first; d = hex(adev[j]); k = ((d >= 0 && (d in igid)) || tolower(an[j]) ~ igre) ? "igpu" : "too_old"
    print "" US k US an[j] US "amd" US av[j] US "" US adev[j] US adrv[j]; exit }
  for (j = 1; j <= na; j++) if (tolower(aven[j]) == "0x10de") { print "" US "nodriver" US an[j] US "nvidia" US av[j] US "" US adev[j] US adrv[j]; exit }
  print "" US "none" US "" US "" US "" US "" US "" US ""
}
'
ov_get() { [ -s "$OVF" ] && jget "$OVF" "$1"; }
ov_has() { [ -s "$OVF" ] && jhas "$OVF" "$1"; }
probe_nvidia() { # → 名前 US cc US ドライバー US VRAM(GiB)
  local smi=nvidia-smi c
  if ! command -v nvidia-smi >/dev/null 2>&1; then          # PATH に無くても決まった場所（WSL は /usr/lib/wsl/lib）
    smi=
    for c in /usr/bin/nvidia-smi /usr/lib/wsl/lib/nvidia-smi /usr/local/bin/nvidia-smi /opt/bin/nvidia-smi; do [ -x "$c" ] && { smi=$c; break; }; done
    [ -n "$smi" ] || return 0
  fi
  $TO "$smi" --query-gpu=name,compute_cap,driver_version,memory.total --format=csv,noheader,nounits 2>/dev/null < /dev/null |
    LC_ALL=C $AWK -F ', *' -v US="$US" 'NF >= 4 && $2 ~ /^[0-9]+\.[0-9]+$/ { v = ($4 ~ /^[0-9]/) ? sprintf("%.1f", $4 / 1024) : ""; print $1 US $2 US $3 US v }'
}
probe_adapters() { # /sys/class/drm の表示アダプター → 名前 US VRAM US device US ドライバー US vendor
  local c dev vendor device drv slot vram name
  for c in /sys/class/drm/card[0-9]*; do
    case ${c##*/} in *-*) continue ;; esac
    dev=$c/device
    [ -r "$dev/vendor" ] || continue
    vendor=$(cat "$dev/vendor" 2>/dev/null); device=$(cat "$dev/device" 2>/dev/null)
    drv=$(readlink "$dev/driver" 2>/dev/null); drv=${drv##*/}
    slot=$(readlink -f "$dev" 2>/dev/null); slot=${slot##*/}
    vram=
    [ -r "$dev/mem_info_vram_total" ] && vram=$(LC_ALL=C $AWK '{ printf "%.1f", $1 / 1073741824 }' "$dev/mem_info_vram_total" 2>/dev/null)
    name=
    command -v lspci >/dev/null 2>&1 && name=$(lspci -mm -s "$slot" 2>/dev/null | LC_ALL=C $AWK -F '"' 'NR == 1 { print $4 " " $6 }')
    [ -z "$name" ] && [ -r "$dev/product_name" ] && name=$(cat "$dev/product_name" 2>/dev/null)
    [ -z "$name" ] && case $vendor in 0x1002) name="AMD Radeon ($device)" ;; 0x10de) name="NVIDIA GPU ($device)" ;; *) name="GPU $vendor:$device" ;; esac
    printf '%s\n' "$name$US$vram$US$device$US$drv$US$vendor"
  done
}
env_add() { printf '%s\n' "$1$US$2$US${3:-}$US${4:-}$US${5:-}" >> "$ENVF"; }   # 型(B 止める|W 注意|N 覚え) 鍵 値…
driver_min() { printf '%s\n' "$DRIVER_MIN" | LC_ALL=C $AWK -v e="$1" '$1 == e { print $2 }'; }
detect_env() {
  local ov="${SYNC_ENV_OVERRIDE:-}" g x avx2 avx512 ram glibc kfd need user
  OVF=$TMPD/ov.flat; : > "$OVF"; : > "$ENVF"
  if [ -n "$ov" ]; then printf '%s' "$ov" > "$TMPD/ov.json"; jflat "$TMPD/ov.json" > "$OVF" 2>/dev/null || : > "$OVF"; fi
  # GPU
  if ov_has gpus; then
    LC_ALL=C $AWK -F '\t' -v US="$US" '{ n = split($1, k, "\034") } n == 3 && k[1] == "gpus" { v[k[2], k[3]] = $3; if (k[2] + 1 > c) c = k[2] + 1 }
      END { for (j = 0; j < c; j++) print v[j, "name"] US v[j, "cc"] US v[j, "driver"] US v[j, "vram_gib"] }' "$OVF" > "$TMPD/gpus.tsv"
  else probe_nvidia > "$TMPD/gpus.tsv"; fi
  if ov_has adapters; then
    LC_ALL=C $AWK -F '\t' -v US="$US" '{ n = split($1, k, "\034") } n == 3 && k[1] == "adapters" { v[k[2], k[3]] = $3; if (k[2] + 1 > c) c = k[2] + 1 }
      END { for (j = 0; j < c; j++) print v[j, "name"] US v[j, "vram_gib"] US v[j, "device"] US v[j, "driver"] US v[j, "vendor"] }' "$OVF" > "$TMPD/ads.tsv"
  else probe_adapters > "$TMPD/ads.tsv"; fi
  g=$(NV_TABLE=$NV_TABLE RADEON_IDS=$RADEON_IDS RADEON_NAMES=$RADEON_NAMES AMD_IGPU_IDS=$AMD_IGPU_IDS IGPU_NAME_RE=$IGPU_NAME_RE \
      LC_ALL=C $AWK "$AWK_PICK" "$TMPD/gpus.tsv" "$TMPD/ads.tsv")
  IFS=$US read -r G_ENGINE G_KIND G_NAME G_VENDOR G_VRAM G_DRIVER G_DEVICE G_ADRV <<EOF
$g
EOF
  [ -n "$G_KIND" ] || { G_KIND=unknown; env_add W check_failed; }
  if [ -z "$G_NAME" ] && [ "$G_VENDOR" = amd ]; then G_NAME="AMD Radeon ($G_DEVICE)"; fi
  ENGINE=$G_ENGINE
  case $G_KIND in
    none) env_add B no_gpu ;;
    igpu) env_add B igpu_only "$G_NAME" ;;
    too_old) env_add B gpu_too_old "$G_NAME" ;;
    p100) env_add B gpu_p100 "$G_NAME" ;;
    nodriver) env_add B nvidia_no_driver "$G_NAME" ;;
    turing) if [ "$TURING" = block ]; then env_add B gpu_turing_pending "$G_NAME"; else env_add W gpu_untested "$G_NAME"; fi ;;
    untested) env_add W gpu_untested "$G_NAME" ;;
    experimental) env_add W gpu_experimental "$G_NAME" ;;
  esac
  if [ "$G_VENDOR" = nvidia ] && [ -n "$ENGINE" ]; then
    need=$(driver_min "$ENGINE")
    if [ -n "$need" ] && LC_ALL=C $AWK -v d="${G_DRIVER:-0}" -v n="$need" 'BEGIN {
          a = split(d, x, "."); b = split(n, y, "."); m = a > b ? a : b; lt = 0
          for (k = 1; k <= m; k++) { p = (k <= a) ? x[k] + 0 : 0; q = (k <= b) ? y[k] + 0 : 0; if (p != q) { lt = (p < q); break } }
          exit !lt }'; then env_add B driver_old "${G_DRIVER:-?}" "$need"; fi
  fi
  if [ "$G_VENDOR" = amd ] && [ -n "$ENGINE" ]; then
    x=$G_ADRV; [ -z "$x" ] && [ "$(ov_get amdgpu)" = false ] && x=none
    if [ -n "$x" ] && [ "$x" != amdgpu ]; then env_add B amdgpu_missing "$x"; fi
    kfd=$(ov_get kfd)
    if [ -z "$kfd" ]; then
      if [ ! -e /dev/kfd ]; then kfd=missing; elif [ -r /dev/kfd ] && [ -w /dev/kfd ]; then kfd=ok; else kfd=denied; fi
    fi
    user=$(id -un 2>/dev/null || echo "$USER")
    case $kfd in missing) env_add B kfd_missing ;; denied) env_add B kfd_denied "$user" ;; esac
  fi
  if [ -n "$ENGINE" ]; then
    if [ -z "$G_VRAM" ]; then env_add W vram_unknown
    elif LC_ALL=C $AWK -v v="$G_VRAM" -v w="$VRAM_WARN_GIB" 'BEGIN { exit !(v + 0.5 < w) }'; then env_add W vram_low "$G_VRAM"; fi
  fi
  # CPU・RAM・glibc
  avx2=$(ov_get avx2); avx512=$(ov_get avx512); ram=$(ov_get ram_gib); glibc=$(ov_get glibc)
  if [ -z "$avx2" ]; then if grep -qw avx2 /proc/cpuinfo 2>/dev/null; then avx2=true; else avx2=false; fi; fi
  if [ -z "$avx512" ]; then if grep -qw avx512f /proc/cpuinfo 2>/dev/null; then avx512=true; else avx512=false; fi; fi
  [ -z "$ram" ] && ram=$(LC_ALL=C $AWK '/^MemTotal:/ { printf "%.1f", $2 / 1048576 }' /proc/meminfo 2>/dev/null)
  if ! ov_has glibc; then glibc=$(getconf GNU_LIBC_VERSION 2>/dev/null | LC_ALL=C $AWK '{ print $2 }'); fi
  [ "$avx2" = false ] && env_add B no_avx2
  if [ -z "$glibc" ]; then env_add B no_glibc
  elif LC_ALL=C $AWK -v g="$glibc" -v m="$GLIBC_MIN" 'BEGIN { split(g, a, "."); split(m, b, "."); exit !((a[1] + 0) * 1000 + a[2] < (b[1] + 0) * 1000 + b[2]) }'; then env_add B glibc_old "$glibc"; fi
  if [ -n "$ram" ] && LC_ALL=C $AWK -v r="$ram" -v w="$RAM_WARN_GIB" 'BEGIN { exit !(r + 1 < w) }'; then env_add W ram_low "$ram"; fi
  [ "$avx512" = false ] && env_add N no_avx512
  [ "$DL" = none ] && env_add W no_downloader
  ENV_DONE=1
}
# 起動の道具（sync env）がいれば照らす．起動の道具の見立てが動くときに使われるので，違えばそちらのエンジンを入れる
launcher_check() {
  local sy="$BIN/launcher/sync.py" py le
  [ -f "$sy" ] || return 0
  py=$BIN/python/bin/python3
  [ -x "$py" ] || py=$(command -v python3 2>/dev/null) || return 0
  SYNC_HOME=$SYNC_HOME $TO_LONG "$py" -s -X utf8 "$sy" env --json --ascii 2>/dev/null < /dev/null | tail -n 1 > "$TMPD/le.json"
  [ -s "$TMPD/le.json" ] || return 0
  le=$(jflat "$TMPD/le.json" 2>/dev/null | LC_ALL=C $AWK -F '\t' '$1 == "engine" && $2 == "s" { print $3 }')
  if [ -n "$le" ] && [ "$le" != "$ENGINE" ]; then
    env_add N launcher_engine "$le" "${ENGINE:-none}" "$le"
    ENGINE=$le
  fi
}
env_report() {
  local ty key a b c n_b
  n_b=$(LC_ALL=C $AWK -F "$US" '$1 == "B"' "$ENVF" | wc -l | tr -d ' ')
  if [ "$n_b" = 0 ]; then add ok "$(t env_ok)"; else add ng "$(t env_ng)"; fi
  if [ -n "$ENGINE" ]; then add engine "$(t env_engine "$ENGINE" "${G_NAME:-?}")"; elif [ "$CMD" = setup ]; then add ng "$(t env_app_only)"; fi
  for ty in B W N; do
    while IFS=$US read -r x key a b c <&4; do
      [ "$x" = "$ty" ] || continue
      if [ "$ty" = B ]; then add ng "$(t "env_$key" "$a" "$b" "$c")"; else add note "$(t "env_$key" "$a" "$b" "$c")"; fi
    done 4< "$ENVF"
  done
}

# ============================================================================ アイコン（.desktop）・入口（update.sh など）・dsh の設定のひな形
desktop_dir() {
  local d
  d=$(xdg-user-dir DESKTOP 2>/dev/null)
  [ -n "$d" ] && [ "$d" != "$HOME" ] && [ -d "$d" ] && { printf '%s' "$d"; return; }
  [ -d "$HOME/Desktop" ] && printf '%s' "$HOME/Desktop"
}
dq() { printf '"%s"' "$(printf '%s' "$1" | sed 's/[\\"`$]/\\&/g; s/%/%%/g')"; }    # .desktop の Exec の引用
AWK_SHORTCUTS='
BEGIN { US = "\037" }
{ n = split($1, k, "\034") }
n == 3 && k[1] == "shortcuts" { v[k[2], k[3]] = $3; if (k[2] + 1 > c) c = k[2] + 1 }
n == 4 && k[1] == "shortcuts" && k[3] == "where" { w[k[2]] = w[k[2]] " " $3; if (k[2] + 1 > c) c = k[2] + 1 }
END { for (j = 0; j < c; j++) print v[j, "name"] US v[j, "file"] US v[j, "target"] US v[j, "fallback"] US v[j, "args"] US w[j] US v[j, "description"] US v[j, "terminal"] US v[j, "target_args"] US v[j, "fallback_args"] }
'
# 一覧に shortcuts が無いとき（古い版）の既定．sources.json の shortcuts_linux と同じ
DEFAULT_SHORTCUTS="Sync-Strata${US}sync-strata${US}app/shell/sync-strata${US}app/launcher/sync.sh${US}up --gui --open${US} desktop startmenu${US}${US}${US}${US}
Sync-Strata の更新${US}sync-strata-update${US}update.sh${US}${US}${US} startmenu${US}${US}true${US}${US}
Sync-Strata を前の版に戻す${US}sync-strata-rollback${US}rollback.sh${US}${US}${US} startmenu${US}${US}true${US}${US}
Sync-Strata を消す${US}sync-strata-uninstall${US}uninstall.sh${US}${US}${US} startmenu${US}${US}true${US}${US}"
set_shortcuts() {
  local list="$TMPD/shortcuts.tsv" dk ap made='' n=0 name file target fb args where desc term targs fargs exe argv ic w dir f nk en ja cm cmj
  LC_ALL=C $AWK -F '\t' "$AWK_SHORTCUTS" "$FEED_FLAT" > "$list"
  [ -s "$list" ] || printf '%s\n' "$DEFAULT_SHORTCUTS" > "$list"
  if [ -n "$O_SCDIR" ]; then dk=$O_SCDIR/Desktop; ap=$O_SCDIR/applications; mkdir -p "$dk" "$ap"
  else dk=$(desktop_dir); ap=$XDG_DATA/applications; fi
  ic=
  for f in "$BIN/shell/icon.png" "$BIN/shell/sync-strata.png" "$BIN/launcher/icon.png" "$BIN/pack/icon.png"; do [ -f "$f" ] && { ic=$f; break; }; done
  while IFS=$US read -r name file target fb args where desc term targs fargs <&4; do
    [ -n "$name" ] || continue
    [ -n "$file" ] || file=$(printf '%s' "$name" | LC_ALL=C tr -c 'A-Za-z0-9._-' '-')
    # 行き先: 一覧の target（アプリの枠）→ app/shell/*.AppImage → fallback（sync.sh up --gui --open）
    exe=$APP/$target; argv=$targs; [ -z "$fb" ] && argv=$args
    if [ ! -e "$exe" ] && [ -n "$fb" ]; then
      for f in "$BIN"/shell/*.AppImage; do [ -f "$f" ] && { exe=$f; break; }; done
    fi
    if [ ! -e "$exe" ] && [ -n "$fb" ]; then exe=$APP/$fb; argv=${fargs:-$args}; fi
    if [ ! -e "$exe" ]; then add skipped "$(t sc_missing "$name" "$target")"; continue; fi
    [ -x "$exe" ] || chmod +x "$exe" 2>/dev/null
    [ "$term" = true ] && argv="${argv:+$argv }--pause"
    case $file in
      sync-strata) nk=sc_main_name ;; sync-strata-update) nk=sc_update_name ;; sync-strata-rollback) nk=sc_rollback_name ;;
      sync-strata-uninstall) nk=sc_uninstall_name ;; *) nk= ;;
    esac
    if [ -n "$nk" ]; then tx "$nk"; en=$E; ja=$J; else en=$name; ja=$name; fi
    tx sc_main_comment; cm=$E; cmj=${desc:-$J}
    for w in $where; do
      case $w in desktop) dir=$dk ;; startmenu) dir=$ap ;; *) dir= ;; esac
      [ -n "$dir" ] || continue
      mkdir -p "$dir" 2>/dev/null || continue
      f=$dir/$file.desktop
      {
        printf '[Desktop Entry]\nType=Application\nVersion=1.0\n'
        printf 'Name=%s\nName[ja]=%s\n' "$en" "$ja"
        printf 'Comment=%s\nComment[ja]=%s\n' "$cm" "$cmj"
        printf 'Exec=%s%s\n' "$(dq "$exe")" "${argv:+ $argv}"
        printf 'Terminal=%s\n' "$([ "$term" = true ] && echo true || echo false)"
        [ -n "$ic" ] && printf 'Icon=%s\n' "$ic"
        printf 'Categories=Utility;\nStartupNotify=true\n'
      } > "$f.tmp" && mv -f "$f.tmp" "$f" || continue
      chmod 755 "$f"
      [ "$w" = desktop ] && command -v gio >/dev/null 2>&1 && gio set "$f" metadata::trusted true >/dev/null 2>&1
      st_put short "$f"
      made="${made:+$made$LSEP}${f##*/}"; n=$((n + 1))
    done
  done 4< "$list"
  command -v update-desktop-database >/dev/null 2>&1 && [ -z "$O_SCDIR" ] && update-desktop-database "$ap" >/dev/null 2>&1
  [ "$n" -gt 0 ] && add created "$(t sc_made "$n" "$made")"
}
# 入れた先の update.sh・rollback.sh・uninstall.sh: 入れ替えの途中で自分が書き換わらないよう，setup の写しを一時フォルダーに置いて流す
make_stub() { # 命令 説明
  tx stub_missing; m1="$E / $J"; tx stub_pause; m2="$E / $J"
  cat <<EOF
#!/bin/sh
# Sync-Strata: $2. Runs a copy of the setup from a temporary folder, so that it can replace (or remove) this folder.
D="\$(cd "\$(dirname "\$0")" && pwd)"
S="\$D/app/pack/setup.sh"; [ -f "\$S" ] || S="\$D/state/setup.sh"
P=0; if [ "\${1:-}" = "--pause" ]; then P=1; shift; fi
T="\$(mktemp -d)" || exit 1
if ! cp "\$S" "\$T/setup.sh" 2>/dev/null; then echo "$m1"; rm -rf "\$T"; [ "\$P" = 1 ] && { printf '%s' "$m2"; read -r _; }; exit 1; fi
sh "\$T/setup.sh" $1 --app-dir "\$D" "\$@"
RC=\$?
rm -rf "\$T"
if [ "\$P" = 1 ]; then printf '\n%s' "$m2"; read -r _; fi
exit \$RC
EOF
}
set_stubs() {
  local made='' c p d
  for c in update rollback uninstall; do
    p=$APP/$c.sh
    case $c in update) d='update (only the changed parts)' ;; rollback) d='go back to the version before the last update' ;; uninstall) d='uninstall' ;; esac
    # 11/17 H: update.sh は部品 pack の update.sh（1 本で動く更新の道具．新しい一覧と新しい setup.sh を取ってから入れ替える）をそのまま写す
    if [ "$c" = update ] && [ -f "$BIN/pack/update.sh" ]; then cp "$BIN/pack/update.sh" "$TMPD/stub"; else make_stub "$c" "$d" > "$TMPD/stub"; fi
    if [ -f "$p" ] && cmp -s "$TMPD/stub" "$p"; then continue; fi
    # 11/17 H: 名前を変えて入れる（流れている update.sh をその場で書き換えると，sh が続きを新しい中身から読んでしまう）
    cp "$TMPD/stub" "$p.tmp" && chmod 755 "$p.tmp" && mv -f "$p.tmp" "$p" && made="${made:+$made$LSEP}$c.sh"
  done
  # 入口が流す setup の写し（部品 pack に setup.sh が入れば，そちらが先に使われる）
  if [ -f "$SELF" ] && ! cmp -s "$SELF" "$STATE_DIR/setup.sh" 2>/dev/null; then
    cp "$SELF" "$STATE_DIR/setup.sh.tmp" && mv -f "$STATE_DIR/setup.sh.tmp" "$STATE_DIR/setup.sh"
  fi
  [ -n "$made" ] && add created "$(t stubs_made "$made")"
}
set_dsh_profile() {
  local tpl="$BIN/pack/dsh-profile" dst="$SYNC_HOME/dsh-home/profiles/web" made='' f name
  [ -d "$tpl" ] || return 0
  for f in "$tpl"/*; do
    [ -f "$f" ] || continue
    name=${f##*/}; name=${name%.template}
    [ -e "$dst/$name" ] && continue
    mkdir -p "$dst" && cp "$f" "$dst/$name" && made="${made:+$made$LSEP}$name"
  done
  if [ -n "$made" ]; then add created "$(t dsh_made "$made" "$dst")"; else add skipped "$(t dsh_kept)"; fi
}

# ============================================================================ モデルの置き場
# 並びは入れた chat の部品の models/models.dist.json から読む（pack は models の local_dir．pending は除く．MANIFEST.json の大きさまで確かめる．
# 共通の部品は shared の任意でないファイル）．一覧が無いときは既定の並び．
# 12/19（0.3.0）: 一覧のモデルの行 → 「local_dir US 形」（形の無い行は flash_next．pending は除く）
AWK_SHAPES='
BEGIN { US = "\037" }
{ n = split($1, k, "\034") }
k[1] == "models" && n == 3 && k[3] == "local_dir" { md[k[2]] = $3; if (k[2] + 1 > nm) nm = k[2] + 1 }
k[1] == "models" && n == 3 && k[3] == "pending" { pend[k[2]] = ($3 == "true") }
k[1] == "models" && n == 3 && k[3] == "engine_shape" { esh[k[2]] = $3 }
k[1] == "models" && n == 3 && k[3] == "shape" { sh[k[2]] = $3 }
END { for (j = 0; j < nm; j++) if (!pend[j] && md[j] != "") { s = (esh[j] != "") ? esh[j] : sh[j]; print md[j] US (s == "" ? "flash_next" : s) } }'
AWK_LAYOUT='
BEGIN { US = "\037" }
{ n = split($1, k, "\034") }
k[1] == "models" && n == 3 && k[3] == "local_dir" { md[k[2]] = $3; if (k[2] + 1 > nm) nm = k[2] + 1 }
k[1] == "models" && n == 3 && k[3] == "pending" { pend[k[2]] = ($3 == "true") }
k[1] == "models" && n == 5 && k[3] == "files" && k[5] == "bytes" { mb[k[2]] += $3 }
k[1] == "shared" && n == 3 && k[3] == "id" { sid[k[2]] = $3; if (k[2] + 1 > ns) ns = k[2] + 1 }
k[1] == "shared" && n == 3 && k[3] == "local_dir" { sld[k[2]] = $3 }
k[1] == "shared" && n == 3 && k[3] == "optional" { sopt[k[2]] = ($3 == "true") }
k[1] == "shared" && n == 5 && k[3] == "files" && k[5] == "path" { sp[k[2], k[4]] = $3; if (k[4] + 1 > sn[k[2]]) sn[k[2]] = k[4] + 1 }
k[1] == "shared" && n == 5 && k[3] == "files" && k[5] == "bytes" { sb[k[2]] += $3 }
END {
  small = -1
  for (j = 0; j < nm; j++) if (!pend[j] && md[j] != "") { print "pack" US md[j] US sprintf("%.0f", mb[j]); if (small < 0 || mb[j] < small) small = mb[j] }
  tot = 0
  for (j = 0; j < ns; j++) { if (sopt[j]) continue; tot += sb[j]
    for (m = 0; m < sn[j]; m++) { p = sp[j, m]; d = sld[j]; if (d != "" && d != ".") p = d "/" p; sub(/^\.\//, "", p); print "shared" US sid[j] US p } }
  if (small < 0) small = 0
  print "need" US sprintf("%.0f", small + tot)
}
'
DEFAULT_LAYOUT="pack${US}sync-s-sb${US}0
pack${US}sync-r1q2-sb${US}0
shared${US}native-gguf${US}native-gguf/Qwen3.8-Flash-Next-Sync-common.gguf
shared${US}mtp-rt${US}mtp-rt/experts.bin
shared${US}mtp-rt${US}mtp-rt/dense.bin
shared${US}mtp-rt${US}mtp-rt/draft_vocab.bin
shared${US}tokenizer${US}tokenizer/vocab.json
need${US}64424509440"
load_layout() {
  LAYOUT=$TMPD/layout.tsv
  if [ -f "$BIN/chat/models/models.dist.json" ] && jflat "$BIN/chat/models/models.dist.json" > "$TMPD/cat.flat" 2>/dev/null; then
    LC_ALL=C $AWK -F '\t' "$AWK_LAYOUT" "$TMPD/cat.flat" > "$LAYOUT"
  fi
  grep -q "^pack$US" "$LAYOUT" 2>/dev/null || printf '%s\n' "$DEFAULT_LAYOUT" > "$LAYOUT"
}
pack_ok() { # pack のフォルダー: MANIFEST.json があれば files 照合，無ければ FITQ v2 印（fitq_pack_meta.json + 非空 experts.v3.bin/.part00）
  [ -d "$1" ] || return 1
  if [ -f "$1/MANIFEST.json" ]; then
    jflat "$1/MANIFEST.json" > "$TMPD/pm.flat" 2>/dev/null || return 1
    find -H "$1" -type f -printf '%P\t%s\n' > "$TMPD/pm.act" 2>/dev/null
    LC_ALL=C $AWK -F '\t' 'FILENAME == ARGV[1] { a[$1] = $2; next }
      { n = split($1, k, "\034"); if (k[1] != "files" || n < 2) next; need[k[2]] = 1
        if (n == 3 && k[3] == "bytes" && (!(k[2] in a) || a[k[2]] != $3)) bad = 1 }
      END { for (x in need) if (!(x in a)) bad = 1; exit bad }' "$TMPD/pm.act" "$TMPD/pm.flat"
    return $?
  fi
  [ -f "$1/fitq_pack_meta.json" ] || return 1
  jflat "$1/fitq_pack_meta.json" > /dev/null 2>&1 || return 1
  [ -s "$1/experts.v3.bin" ] || [ -s "$1/experts.v3.bin.part00" ]
}
test_models_dir() { # フォルダー → TM_PACKS TM_MISSING（読点区切り）
  local kind x y
  TM_PACKS='' TM_MISSING=''
  [ -d "$1" ] || return 1
  while IFS=$US read -r kind x y <&4; do
    case $kind in
      pack) pack_ok "$1/$x" && TM_PACKS="${TM_PACKS:+$TM_PACKS$LSEP}$x" ;;
      shared) if [ ! -e "$1/$y" ]; then case "$LSEP$TM_MISSING$LSEP" in *"$LSEP$x$LSEP"*) ;; *) TM_MISSING="${TM_MISSING:+$TM_MISSING$LSEP}$x" ;; esac; fi ;;
    esac
  done 4< "$LAYOUT"
  [ -n "$TM_PACKS" ]
}
looks_models() { # 速い下見: どれかの pack の MANIFEST.json か fitq_pack_meta.json がある
  local kind x y
  [ -d "$1" ] || return 1
  while IFS=$US read -r kind x y <&4; do [ "$kind" = pack ] && { [ -f "$1/$x/MANIFEST.json" ] || [ -f "$1/$x/fitq_pack_meta.json" ]; } && return 0; done 4< "$LAYOUT"
  return 1
}
real_mounts() { # 実の置き場（ext4・xfs・btrfs・NTFS など）のマウント先．/proc・/sys・/boot などは外す
  LC_ALL=C $AWK '$3 ~ /^(ext[234]|xfs|btrfs|f2fs|zfs|ntfs|ntfs3|fuseblk|exfat|vfat|bcachefs|jfs|reiserfs|nilfs2)$/ {
      m = $2; gsub(/\\040/, " ", m); gsub(/\\011/, "\t", m)
      if (m ~ /^\/(proc|sys|dev|run|boot|snap|efi|var\/lib\/(docker|snapd|containers))(\/|$)/) next
      if (!s[m]++) print m }' /proc/self/mounts 2>/dev/null
}
ROOT_SKIP=' bin boot dev etc lib lib32 lib64 libx32 lost+found proc root run sbin snap sys tmp usr var home efi '
model_candidates() {
  local b x y m
  [ -n "${SYNC_MODELS:-}" ] && printf '%s\n' "$SYNC_MODELS"
  [ -n "$DIST_ROOT" ] && printf '%s\n%s\n' "$DIST_ROOT/models" "$(dirname "$DIST_ROOT")/models"
  printf '%s\n%s\n%s\n' "$DEFAULT_MODELS" "$SYNC_HOME/models" "$APP/models"
  for b in "$HOME/Downloads" "$HOME/Desktop" "$HOME/Documents" "$HOME"; do
    printf '%s\n' "$b/models"
    for x in "$b"/*/; do [ -d "$x" ] && printf '%s\n' "${x%/}/models"; done
  done
  real_mounts | while IFS= read -r m; do
    m=${m%/}
    printf '%s\n' "$m/models"
    for x in "$m"/*/; do
      [ -d "$x" ] || continue
      if [ -z "$m" ]; then case $ROOT_SKIP in *" $(basename "$x") "*) continue ;; esac; fi
      printf '%s\n' "${x%/}/models"
      for y in "$x"*/; do [ -d "$y" ] && printf '%s\n' "${y%/}/models"; done
    done
  done
}
free_gib() { # 置き場（無ければ在る親）の空き（GiB）
  local p="$1"
  while [ ! -e "$p" ] && [ "$p" != / ]; do p=$(dirname "$p"); done
  df -Pk "$p" 2>/dev/null | LC_ALL=C $AWK 'NR == 2 { printf "%.0f", $4 / 1048576 }'
}
# 12/19 エンジン 3（0.3.0 P3a-i．design-0300/move-lock-table-e3.md の 9a・9c．installer.ps1 の Get-MoveJournal と同じ）: 起動の道具の
# 「データの置き場の移動」の日誌（$SYNC_HOME/models-state/move.json）が，済んでいない移動を言っているか（確かめ中は 120 秒まで・写して
# いる・切り替え・古い方を消している）．日誌があるのに読めない時も「済んでいない」（断る側）．MOVE_DEST に新しい置き場を入れる
move_active() {
  local p st at
  MOVE_DEST=
  p=$SYNC_HOME/models-state/move.json
  [ -f "$p" ] || return 1
  jflat "$p" > "$TMPD/mv.flat" 2>/dev/null || return 0
  [ -s "$TMPD/mv.flat" ] || return 0
  st=$(jget "$TMPD/mv.flat" state)
  MOVE_DEST=$(jget "$TMPD/mv.flat" dest)
  case $st in
    copying|switching|cleaning) return 0 ;;
    checking) at=$(jget "$TMPD/mv.flat" started_at)
              LC_ALL=C $AWK -v at="${at:-0}" -v now="$(date +%s)" 'BEGIN { exit !(now - at <= 120) }' && return 0 ;;
  esac
  MOVE_DEST=
  return 1
}
find_models() {
  local cur found='' n=0 t0 d need fr bestm='' bestf=0 m f msg
  if move_active; then      # P3a-i（表の 9a）: 移動の途中は探さず，models_dir も書かない
    add skipped "$(t models_moving)"; return
  fi
  t0=$(now)
  load_layout
  cur=; [ -f "$SETTINGS" ] && jflat "$SETTINGS" > "$TMPD/set.flat" 2>/dev/null && cur=$(jget "$TMPD/set.flat" models_dir)
  [ "$cur" = auto ] && cur=
  if [ -n "$O_MODELS" ]; then
    found=$(abspath "$O_MODELS")
    test_models_dir "$found" || add note "$(t models_given_empty "$found")"
  elif [ -n "$cur" ] && test_models_dir "$cur"; then
    add skipped "$(t models_kept "$cur" "$TM_PACKS")"; return
  elif [ "$NO_MS" = 1 ]; then
    add skipped "$(t models_nosearch)"; return
  else
    model_candidates | LC_ALL=C $AWK '!s[$0]++' > "$TMPD/cand.txt"
    while IFS= read -r d <&4; do
      n=$((n + 1))
      looks_models "$d" || continue
      if test_models_dir "$d"; then found=$d; break; fi
    done 4< "$TMPD/cand.txt"
    if [ -z "$found" ]; then
      add none "$(t models_notfound "$n" "$(elapsed "$t0")")"
      # 見つからないとき: 既定の置き場の空きが足りなければ，空きのいちばん大きい置き場を選ぶ
      need=$(LC_ALL=C $AWK -F "$US" '$1 == "need" { printf "%.0f", $2 / 1073741824 + 5 }' "$LAYOUT")
      [ -n "$need" ] || need=65
      fr=$(free_gib "$DEFAULT_MODELS"); fr=${fr:-0}
      if [ "$fr" -ge "$need" ]; then add note "$(t models_default_ok "$DEFAULT_MODELS" "$fr")"; return; fi
      real_mounts > "$TMPD/mounts.txt"
      while IFS= read -r m <&4; do
        [ "$m" = / ] && continue
        [ -w "$m" ] || continue
        f=$(free_gib "$m"); f=${f:-0}
        [ "$f" -gt "$bestf" ] && { bestf=$f; bestm=$m; }
      done 4< "$TMPD/mounts.txt"
      if [ -n "$bestm" ] && [ "$bestf" -ge "$need" ] && mkdir -p "$bestm/SyncStrata/models" 2>/dev/null; then
        json_set_top "$SETTINGS" models_dir "$bestm/SyncStrata/models"
        add chosen "$(t models_chosen "$bestm/SyncStrata/models" "$bestf" "$fr")"
      elif [ "$bestf" -gt "$fr" ]; then add note "$(t models_no_space "$need" "$bestf" "$bestm")"
      else add note "$(t models_no_space "$need" "$fr" "$DEFAULT_MODELS")"; fi
      return
    fi
  fi
  [ "$cur" != "$found" ] && json_set_top "$SETTINGS" models_dir "$found"
  msg=; [ -n "$TM_MISSING" ] && msg=$(t models_missing_shared "$TM_MISSING")
  [ -n "$TM_PACKS" ] && add found "$(t models_found "$found" "$TM_PACKS" "$msg")"
}

# ============================================================================ CPU の優先度の許可（任意．sudo が要る．効くのは起動し直しの後）
nice_files() { # 道のり 中身（\n は printf の書式）
  printf '%s\n' "/etc/systemd/system/user@.service.d/90-sync-strata-nice.conf${US}[Service]\nLimitNICE=$NICE_LIMIT\n"
  printf '%s\n' "/etc/systemd/user.conf.d/90-sync-strata-nice.conf${US}[Manager]\nDefaultLimitNICE=$NICE_LIMIT\n"
  printf '%s\n' "/etc/security/limits.d/90-sync-strata.conf$US$1 - nice $NICE_LIMIT\n"
}
nice_hint() {
  local lim user p body root="${SYNC_SETUP_ETC_ROOT:-}" sudo="${SYNC_SETUP_SUDO-sudo}" ok=1
  lim=$(LC_ALL=C $AWK '/^Max nice priority/ { print $4 }' /proc/self/limits 2>/dev/null)
  if [ "$APPLY_NICE" != 1 ] && [ -n "$lim" ] && [ "$lim" != unlimited ] && [ "$lim" -ge $((20 - NICE_LIMIT)) ] 2>/dev/null; then
    add optional "$(t nice_ok "$lim")"; return
  fi
  user=$(id -un 2>/dev/null || echo "$USER")
  nice_files "$user" > "$TMPD/nice.tsv"
  if [ "$APPLY_NICE" = 1 ]; then
    while IFS=$US read -r p body <&4; do
      # shellcheck disable=SC2016
      $sudo sh -c 'mkdir -p "$(dirname "$1")" && printf "$2" > "$1"' _ "$root$p" "$body" || { ok=0; add failed "$(t nice_failed "$root$p")"; break; }
    done 4< "$TMPD/nice.tsv"
    [ "$ok" = 1 ] && add optional "$(t nice_applied)"
    return
  fi
  add optional "$(t nice_hint)"
  while IFS=$US read -r p body <&4; do
    addraw "      sudo mkdir -p $(dirname "$p") && printf '$body' | sudo tee $p >/dev/null"
  done 4< "$TMPD/nice.tsv"
  addraw "      $(t nice_check "$DIST_ROOT_SETUP")"
}

# ============================================================================ 終わり（結果・報告）
AWK_REPORT="$AWK_ESC"'
BEGIN { FS = "\037" }
FILENAME == ARGV[1] { nl++; L[nl] = qq($0); next }
{ nc++; C[nc] = "{\"id\": " qq($1) ", \"action\": " qq($2) ", \"from\": " qq($3) ", \"to\": " qq($4) ", \"check_s\": " ($5 + 0) ", \"hashed_on_check\": " ($6 + 0) ", \"files\": " ($7 + 0) ", \"bytes\": " sprintf("%.0f", $8 + 0) ", \"install_s\": " ($9 + 0) "}" }
END {
  printf "{\"command\": %s, \"exit\": %d, \"seconds\": %s, \"engine\": %s, \"env_ok\": %s, \"blockers\": [%s], \"warnings\": [%s], \"unzip\": %s,\n \"lines\": [\n  %s\n ],\n \"components\": [\n  %s\n ]\n}\n", qq(ENVIRON["R_CMD"]), ENVIRON["R_EXIT"], ENVIRON["R_SEC"], (ENVIRON["R_ENGINE"] == "" ? "null" : qq(ENVIRON["R_ENGINE"])), ENVIRON["R_OK"], ENVIRON["R_B"], ENVIRON["R_W"], qq(ENVIRON["R_UNZIP"]), join(L, nl, ",\n  "), join(C, nc, ",\n  ")
}
'
finish() {
  local sec okv b w
  sec=$(elapsed "$T_START")
  say ""
  say "$(t result_head "$CMD" "$sec")"
  cat "$RES"
  if [ -n "$O_REPORT" ]; then
    okv=null; b=; w=
    if [ "$ENV_DONE" = 1 ]; then
      okv=true; LC_ALL=C $AWK -F "$US" '$1 == "B" { f = 1 } END { exit !f }' "$ENVF" && okv=false
      b=$(LC_ALL=C $AWK -F "$US" '$1 == "B" { printf "%s\"%s\"", (n++ ? ", " : ""), $2 }' "$ENVF")
      w=$(LC_ALL=C $AWK -F "$US" '$1 != "B" { printf "%s\"%s\"", (n++ ? ", " : ""), $2 }' "$ENVF")
    fi
    mkdir -p "$(dirname "$O_REPORT")" 2>/dev/null
    R_CMD=$CMD R_EXIT=$EXIT R_SEC=$sec R_ENGINE=$ENGINE R_OK=$okv R_B=$b R_W=$w R_UNZIP="${UNZIP:-} ${PYX:-}" LC_ALL=C $AWK "$AWK_REPORT" "$RES" "$COMPREC" > "$O_REPORT"
  fi
  if [ "$PAUSE" = 1 ] && [ -t 0 ]; then tx stub_pause; printf '\n%s / %s' "$E" "$J"; read -r _; fi
  exit "$EXIT"
}

pid_start() { # 番号 → そのプロセスの生まれた時刻（/proc/<番号>/stat の 22 番目．名前に空白や括弧があっても数えられるよう，最後の「) 」の後ろから）
  sed 's/.*) //' "/proc/$1/stat" 2>/dev/null | LC_ALL=C $AWK '{ print $20; exit }'
}
# 12/19 エンジン 3（0.3.0 P2b．installer.ps1 の engines -Remove と同じ）: 指した GPU 別のエンジンの部品を消す．共通の部分（engine）や，名前が
# engine-<…> の形でない物は断る．その部品のフォルダーの物が動いていれば消さない（7）．「その形のモデルが手元にあるか」は起動の道具
# （sync engines rm）が確かめる．一覧は要らない．rollback の記録（luid）からも外す
engines_remove() {
  local cid sz
  for cid in $(printf '%s' "$ENGINE_ONLY" | tr ',' ' '); do
    case $cid in
      engine-|engine-*[!A-Za-z0-9._-]*) REFUSED=1; die "$(t err_engines_part "$cid")" 5 ;;
      engine-*) ;;
      *) REFUSED=1; die "$(t err_engines_part "$cid")" 5 ;;
    esac
  done
  # P2-b（エンジン 2 の p2b の小 1）: 入れた版の一覧の写しがある時は，その名前が「GPU の種類の無い部品」として載っていれば断る（名前の形
  # だけでは見分けられない共通の部品）．一覧に無い名前（前の版のエンジンの残り）は消せる．写しが読めない時は名前の形だけ
  if [ -f "$STATE_DIR/manifest.json" ] && jflat "$STATE_DIR/manifest.json" > "$TMPD/rm.flat" 2>/dev/null; then
    LC_ALL=C $AWK -F '\t' "$AWK_COMPS" "$TMPD/rm.flat" > "$TMPD/rm.comps"
    for cid in $(printf '%s' "$ENGINE_ONLY" | tr ',' ' '); do
      if LC_ALL=C $AWK -F "$US" -v id="$cid" '$2 == id && $10 == "" { f = 1 } END { exit !f }' "$TMPD/rm.comps"; then
        REFUSED=1; die "$(t err_engines_part "$cid")" 5
      fi
    done
  fi
  say "$(t hdr_engines_rm "$ENGINE_ONLY")"
  lock
  GUARD_IDS=$ENGINE_ONLY
  if assert_not_running; then
    for cid in $(printf '%s' "$ENGINE_ONLY" | tr ',' ' '); do
      part_dirs "$cid"      # P3b
      if [ ! -d "$P_DIR" ] && [ -z "$(st_get comp "$cid")" ]; then add skipped "$(t engines_rm_none "$cid")"; continue; fi
      sz=$(du -sb "$P_DIR" 2>/dev/null | LC_ALL=C $AWK '{ print $1; exit }')
      rm -rf "$P_DIR" 2>/dev/null
      if [ -e "$P_DIR" ]; then
        add failed "$(t err_move "$cid")"; [ "$EXIT" = 0 ] && EXIT=6
        continue
      fi
      rm -rf "$P_PREV" 2>/dev/null
      rm -f "$STATE_DIR/$cid.scan.tsv" "$STATE_DIR/prev-$cid.scan.tsv"
      st_del comp "$cid"; st_del prev "$cid"; st_del skip "$cid"; st_del luid "$cid"
      add removed "$(t engines_rm_done "$cid" "$(mb "${sz:-0}")")"
    done
  fi
  st_save
}
lock() {
  local pid pst p2 s2 me ino last='' lw=0 lt=0 ln=0 lv=0
  mkdir -p "$STATE_DIR" || die "$(t err_move "$STATE_DIR")"
  # 12/19 エンジン 3（0.3.0．installer.ps1 の Enter-InstallLock と同じ）: engines はアプリが動いたまま起動の道具から呼ばれるので，update や
  # 別の engines と重なりうる．engines は少し待つ（既定 60 秒．SYNC_INSTALL_LOCK_WAIT で秒を替える）．取れなければ何もせずに 9（前は 6）
  if [ "$CMD" = engines ]; then lw=60; case ${SYNC_INSTALL_LOCK_WAIT:-} in ''|*[!0-9]*) ;; *) lw=$SYNC_INSTALL_LOCK_WAIT ;; esac; fi
  me="$$ $(pid_start $$)"      # 鍵に書く物: 自分の番号と，生まれた時刻（番号の再利用を見分ける）
  while :; do
    if mkdir "$STATE_DIR/setup.lock" 2>/dev/null; then
      echo "$me" > "$STATE_DIR/setup.lock/pid.new.$$" 2>/dev/null && mv -f "$STATE_DIR/setup.lock/pid.new.$$" "$STATE_DIR/setup.lock/pid" 2>/dev/null
    else
      pid=; pst=
      ino=$(stat -c %i "$STATE_DIR/setup.lock" 2>/dev/null)
      { read -r pid pst < "$STATE_DIR/setup.lock/pid"; } 2>/dev/null
      # 鍵のフォルダーを作った直後（番号をまだ書いていない一瞬）の持ち主を，居ない持ち主と見ない（1 秒おいて読み直す）．
      # P2-b（エンジン 2 の p2b の低 3）: 1 秒の間に鍵が別のフォルダーに替わっていたら（前の持ち主が放し，次の持ち主が作ったばかり），
      # それは「1 秒たっても番号が無い鍵」ではない．輪の頭から見直す
      if [ -z "$pid" ]; then
        sleep 1
        [ "$(stat -c %i "$STATE_DIR/setup.lock" 2>/dev/null)" = "$ino" ] || continue
        { read -r pid pst < "$STATE_DIR/setup.lock/pid"; } 2>/dev/null
      fi
      # P2-c（エンジン 2 の p2-b の小 1）: 鍵の番号が自分の「番号 時刻」なら，それは自分の鍵（番号を書いた後の読み直しが，鍵のフォルダーを
      # 一瞬動かされて外れ，輪に戻って来た時）．前は自分を「生きている持ち主」と見て待ち，9 で終わった
      if [ "$pid $pst" = "$me" ]; then break; fi
      # P2b（エンジン 2 の p1a-l の小 1）: 番号が同じでも，生まれた時刻が違えば別のプロセス（番号の再利用）．時刻の無い鍵（前の版の setup）は番号だけで見る
      if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null && { [ -z "$pst" ] || [ "$(pid_start "$pid")" = "$pst" ]; }; then
        if [ "$lt" -ge "$lw" ]; then die "$(t err_locked "$pid")" 9; fi
        sleep 1; lt=$((lt + 1)); continue
      fi
      # 居ない持ち主の鍵の取り直し．同じ鍵（同じ番号と時刻）に 20 回当たっても取れない時は，動かせない置き場と見て諦める（回り続けない）
      if [ "$pid $pst" = "$last" ]; then ln=$((ln + 1)); else ln=1; last="$pid $pst"; fi
      if [ "$ln" -gt 20 ]; then die "$(t err_locked "?")" 9; fi
      if [ -n "$pid" ]; then
        # P2b（エンジン 2 の p1a-l の低 1）: 前は「フォルダーを消して作り直す」で，同時に来た 2 つのうち後の方が，先の方の作り直した鍵を消して，
        # 2 つとも取れた．今は鍵のフォルダーは消さず，中の番号のファイルを自分だけの名前に mv する（通るのは 1 つ）．動かした物が「さっき読んだ
        # 居ない持ち主の番号」なら，用意しておいた自分の番号を置く．違えば（読んだ後に誰かが取り直した＝生きている持ち主の番号）戻して待つ．
        # 番号のファイルが無い一瞬，ほかの者は上の「1 秒おいて読み直す」で待つ
        echo "$me" > "$STATE_DIR/setup.lock/pid.new.$$" 2>/dev/null || continue
        if ! mv "$STATE_DIR/setup.lock/pid" "$STATE_DIR/setup.lock/pid.$$" 2>/dev/null; then rm -f "$STATE_DIR/setup.lock/pid.new.$$"; continue; fi
        p2=; s2=
        { read -r p2 s2 < "$STATE_DIR/setup.lock/pid.$$"; } 2>/dev/null
        if [ "$p2 $s2" != "$pid $pst" ]; then
          mv "$STATE_DIR/setup.lock/pid.$$" "$STATE_DIR/setup.lock/pid" 2>/dev/null; rm -f "$STATE_DIR/setup.lock/pid.new.$$"; continue
        fi
        mv -f "$STATE_DIR/setup.lock/pid.new.$$" "$STATE_DIR/setup.lock/pid" 2>/dev/null; rm -f "$STATE_DIR/setup.lock/pid.$$"
      else
        # 1 秒たっても番号が無い，同じフォルダーの鍵（番号を書く前に死んだ持ち主）: フォルダーを自分だけの名前に mv する．動かした後に中を
        # 見て，その一瞬に生きている持ち主が番号を書いていたら戻す（P2-b）．そうでなければ消して，輪の頭の mkdir からやり直す
        if mv "$STATE_DIR/setup.lock" "$STATE_DIR/setup.lock.dead.$$" 2>/dev/null; then
          p2=; s2=
          { read -r p2 s2 < "$STATE_DIR/setup.lock.dead.$$/pid"; } 2>/dev/null
          if [ -n "$p2" ] && kill -0 "$p2" 2>/dev/null && { [ -z "$s2" ] || [ "$(pid_start "$p2")" = "$s2" ]; } \
             && [ ! -e "$STATE_DIR/setup.lock" ] && mv "$STATE_DIR/setup.lock.dead.$$" "$STATE_DIR/setup.lock" 2>/dev/null; then :
          else rm -rf "$STATE_DIR/setup.lock.dead.$$"; fi
        fi
        continue
      fi
    fi
    # P2-b（エンジン 2 の p2b の低 3）: 取れたかは，鍵の番号を読み直して決める．自分の番号と時刻でなければ取れていない（番号を書く前に
    # 鍵のフォルダーを持って行かれた・書けなかった）．輪の頭からやり直す．20 回続けば諦める
    p2=; s2=
    { read -r p2 s2 < "$STATE_DIR/setup.lock/pid"; } 2>/dev/null
    if [ "$p2 $s2" = "$me" ]; then break; fi
    lv=$((lv + 1))
    if [ "$lv" -gt 20 ]; then die "$(t err_locked "?")" 9; fi
  done
  LOCKED=1
  st_load        # 記録（state.json）は鍵を取った後に読み直す（待つ間に前の持ち主が書いた記録を，終わりの書き込みで消さない）
  read_engines_dir
  # P3b: 前の回が「エンジンを移している最中」で落ちていたら，まず終わらせる（uninstall は，終わらなくても消しに進む）
  complete_engines_move
  case $? in
    1) [ "$CMD" = uninstall ] || die "$(t emv_fail "$FAIL")" 6 ;;
    2) [ "$CMD" = uninstall ] || { add note "$(t emv_waits "$(emv_get 5)")"; finish; } ;;      # p3b-il-b（小 2）: 7 の訳を 1 行
  esac
}
need_tools() {
  local c
  for c in "$AWK" find sha256sum mktemp; do command -v "$c" >/dev/null 2>&1 || die "$(t err_tool "$c")"; done
  find /dev/null -maxdepth 0 -printf '' >/dev/null 2>&1 || die "$(t err_tool "GNU find")"
}

# ============================================================================ エンジンの置き場（12/19 エンジン 3．0.3.0 P3b．installer.ps1 と同じ）
# GPU 別のエンジンの部品（engine-<…>．一覧で variant のある物）は，入れ先の app の外にも置ける．置き場は記録 state.json の engines_dir
# （無い＝入れ先の app．0.2.x から上げた PC は何も動かない）．書くのはこの道具だけ・鍵の中だけ．前の版の控え（.prev）と作業場（.stage）も，
# エンジンの分はその置き場の下に置く（名前の付け替えが同じファイルシステムの中で済む）．engines_move は「移している最中」の印で，段を持つ:
#   copying（別のファイルシステムへ写している）→ moving（付け替え）→ cleaning（記録は新しい方．古い方を消している）→ 印なし
# 決めた紙: design-0300\move-engines-lock-order-e3.md（v2）の 3 節・7 節
EBIN=$BIN; COMMON_IDS=$US
read_engines_dir() { # 記録の engines_dir → EBIN．入れた版の一覧の写しで「GPU の種類の無い部品」の名前 → COMMON_IDS（US で挟んだ並び）
  local d
  d=$(st_get1 engines_dir)
  case $d in /*) EBIN=${d%/} ;; *) EBIN=$BIN ;; esac
  COMMON_IDS=$US
  if [ -f "$STATE_DIR/manifest.json" ] && jflat "$STATE_DIR/manifest.json" > "$TMPD/ci.flat" 2>/dev/null; then
    COMMON_IDS=$US$(LC_ALL=C $AWK -F '\t' "$AWK_COMPS" "$TMPD/ci.flat" | LC_ALL=C $AWK -F "$US" -v ORS="$US" '$10 == "" && $2 != "" { print $2 }')
  fi
}
is_engine_part() { # 名前: GPU 別のエンジンの部品か（engine-<…> の形で，入れた版の一覧に GPU の種類の無い部品として載っていない）
  case $1 in engine-|engine-*[!A-Za-z0-9._-]*) return 1 ;; engine-*) ;; *) return 1 ;; esac
  case $COMMON_IDS in *"$US$1$US"*) return 1 ;; esac
  return 0
}
part_dirs() { # 名前 → P_BIN（その部品の置き場）P_DIR P_PREV P_STAGE
  if is_engine_part "$1"; then P_BIN=$EBIN; else P_BIN=$BIN; fi
  P_DIR=$P_BIN/$1; P_PREV=$P_BIN/.prev/$1; P_STAGE=$P_BIN/.stage
}
engine_rels() { # 置き場 → そこにあるエンジンの部品の道のり（今の版と，.prev/ の前の版）を 1 行ずつ
  local d n
  for d in "$1"/engine-*/ "$1"/.prev/engine-*/; do
    [ -d "$d" ] || continue
    n=$(basename "$d")
    is_engine_part "$n" || continue
    case $d in "$1"/.prev/*) printf '.prev/%s\n' "$n" ;; *) printf '%s\n' "$n" ;; esac
  done
}
existing_dir() { local p=$1; while [ ! -e "$p" ] && [ "$p" != / ] && [ -n "$p" ]; do p=$(dirname "$p"); done; printf '%s' "$p"; }
same_fs() { [ "$(stat -c %d "$(existing_dir "$1")" 2>/dev/null)" = "$(stat -c %d "$(existing_dir "$2")" 2>/dev/null)" ]; }
tree_bytes() { find "$1" -type f -printf '%s\n' 2>/dev/null | LC_ALL=C $AWK '{ s += $1 } END { printf "%.0f", s + 0 }'; }
tree_files() { find "$1" -type f 2>/dev/null | wc -l | tr -d ' '; }
move_stage() { printf '%s/.stage/move-%s' "$1" "$(printf '%s' "$2" | tr '/' '+')"; }      # 置き場 道のり → 写しの作業場
emv_get() { LC_ALL=C $AWK -F "$US" -v n="$1" '$1 == "emv" { print $n; exit }' "$ST"; }     # 印の 2 from・3 to・4 same・5 stage
emv_put() { st_del emv; printf '%s\n' "emv$US$1$US$2$US$3$US$4$US$(date +%Y-%m-%dT%H:%M:%S)" >> "$ST"; }      # from to same stage
emv_stage() { emv_put "$(emv_get 2)" "$(emv_get 3)" "$(emv_get 4)" "$1"; }
engine_roots() { # エンジンのある（移している最中は，ありうる）置き場のうち，入れ先の app でない物を 1 行ずつ
  { [ "$EBIN" != "$BIN" ] && printf '%s\n' "$EBIN"; emv_get 2; echo; emv_get 3; echo; } | LC_ALL=C $AWK -v b="$BIN" 'length($0) && $0 != b && !seen[$0]++'
}
# 別のファイルシステムへ 1 つ写して確かめる．元が「そろっている」部品は，写しも全ファイルの sha256 を部品の一覧と照らす．元が壊れている部品
# （直すのは engines の入れ直し）は壊れたまま移す: ファイルの数と大きさの合計だけ照らす．cp -a なので実行の印も持って行く
copy_engine_part() { # 元 写しの先 → 0｜1（FAIL に訳）
  local a_state a_fsha
  rm -rf "$2"; mkdir -p "$(dirname "$2")" 2>/dev/null || { FAIL=$(t err_move "$2"); return 1; }
  cp -a "$1" "$2" 2>/dev/null || { rm -rf "$2"; FAIL=$(t emv_copy_fail "$1"); return 1; }
  test_component "$1" "" full; a_state=$TC_STATE; a_fsha=$TC_FSHA
  if [ "$a_state" = ok ]; then
    test_component "$2" "" full
    if [ "$TC_STATE" != ok ] || [ "$TC_FSHA" != "$a_fsha" ]; then rm -rf "$2"; FAIL=$(t emv_copy_bad "$1"); return 1; fi
  elif [ "$(tree_files "$1")" != "$(tree_files "$2")" ] || [ "$(tree_bytes "$1")" != "$(tree_bytes "$2")" ]; then
    rm -rf "$2"; FAIL=$(t emv_copy_bad "$1"); return 1
  fi
  # p3b-il-b（エンジン 2 の 15:25 の低 1）: 実行の印．元で実行できるファイルは，写しでも実行できる事（中身の確かめは通っても，印を持てない
  # 置き場では起動が落ちる）．「同じ一覧」でなく「落ちた物が無い」で見る（WSL から見た Windows のドライブは全部が実行できる形に見える）
  if [ -n "$(lost_exec "$1" "$2")" ]; then rm -rf "$2"; FAIL=$(t emv_copy_exec "$2"); return 1; fi
  return 0
}
lost_exec() { # 元 写し → 元で実行できて，写しで実行できないファイルの 1 つ目（無ければ空）
  ( cd "$1" 2>/dev/null && find . -type f -perm -u+x -print 2>/dev/null ) | while IFS= read -r f; do
    [ -x "$2/$f" ] || { printf '%s\n' "$f"; break; }
  done
}
dir_in_use() { # フォルダー → その中のプログラムが動いているか
  local real
  [ -d "$1" ] || return 1
  real=$(cd "$1" && pwd -P)
  [ -n "$(find /proc -mindepth 2 -maxdepth 2 -name exe -lname "$real/*" 2>/dev/null | head -n 1)" ]
}
# エンジンの置き場の作業場（.stage）の，この道具が作った物だけを消す（部品の名前・swap-<部品>・move-<…>）．利用者が選んだフォルダーなので，
# ほかの物には触らない
clear_engine_stage() { # 置き場
  local d n
  for d in "$1"/.stage/*/; do
    [ -d "$d" ] || continue
    n=$(basename "$d")
    case $n in
      move-*) rm -rf "$d" ;;
      swap-*) is_engine_part "${n#swap-}" && rm -rf "$d" ;;
      *) is_engine_part "$n" && rm -rf "$d" ;;
    esac
  done
  rmdir "$1/.stage" 2>/dev/null
  return 0
}
# 印（engines_move）がある時に，残りを終わらせる（段で続きが決まる．installer.ps1 の Complete-EnginesMove と同じ）．
# 戻り: 0 済んだ・印が無い／1 失敗（FAIL に訳）／2 エンジンが動いているので付け替えない（EXIT は 7．エンジン 2 の 15:05 の小 1）
complete_engines_move() {
  local F T same stage rel dst src st left='' id n=0 keep ids='' inuse=0
  grep -q "^emv$US" "$ST" || return 0
  F=$(emv_get 2); T=$(emv_get 3); same=$(emv_get 4); stage=$(emv_get 5); [ -n "$stage" ] || stage=moving
  LC_ALL=C $AWK -F "$US" '$1 == "emvrel" { print $2 }' "$ST" > "$TMPD/emv.rels"
  if [ "$stage" = copying ]; then      # 写している間に落ちた: 記録は古い方のまま．写しかけを消して印を外す
    while IFS= read -r rel <&4; do rm -rf "$(move_stage "$T" "$rel")"; done 4< "$TMPD/emv.rels"
    rmdir "$T/.stage" "$T" 2>/dev/null
    st_del emv; st_del emvrel; st_save
    add note "$(t emv_undone "$F")"
    return 0
  fi
  if [ "$stage" != cleaning ]; then
    while IFS= read -r rel <&4; do case $rel in .prev/*) ;; *) ids="${ids:+$ids,}$rel" ;; esac; done 4< "$TMPD/emv.rels"
    keep=$GUARD_IDS; GUARD_IDS=$ids
    if [ -n "$ids" ] && ! assert_not_running; then GUARD_IDS=$keep; return 2; fi
    GUARD_IDS=$keep
    while IFS= read -r rel <&4; do
      dst=$T/$rel; src=$F/$rel; n=$((n + 1))
      [ -e "$dst" ] && continue
      mkdir -p "$(dirname "$dst")" 2>/dev/null || { FAIL=$(t err_move "$dst"); return 1; }
      if [ "$same" = true ]; then
        if [ -e "$src" ]; then mv_dir "$src" "$dst" || { FAIL=$(t err_move "$src"); return 1; }; fi
      else
        st=$(move_stage "$T" "$rel")
        if [ ! -e "$st" ]; then
          [ -e "$src" ] || continue
          copy_engine_part "$src" "$st" || return 1
        fi
        mv_dir "$st" "$dst" || { FAIL=$(t err_move "$dst"); return 1; }
      fi
    done 4< "$TMPD/emv.rels"
    if [ "$T" = "$BIN" ]; then st_del engines_dir; else st_set1 engines_dir "$T"; fi
    if [ "$same" = true ]; then st_del emv; st_del emvrel; else emv_stage cleaning; fi
    st_save          # ここから，エンジンは新しい置き場の物（別のファイルシステム: 印は「古い方を消している」の段で残る）
    EBIN=$T
    while IFS= read -r rel <&4; do      # 速い調べの控え（大きさと時刻）を新しい置き場の物で書き直す
      id=$(basename "$rel"); [ -f "$T/$rel/_pkg/files.tsv" ] || continue
      case $rel in .prev/*) write_scan "$T/$rel" "$STATE_DIR/prev-$id.scan.tsv" ;; *) write_scan "$T/$rel" "$STATE_DIR/$id.scan.tsv" ;; esac
    done 4< "$TMPD/emv.rels"
    add moved "$(t emv_done "$n" "$F" "$T")"
  fi
  if [ "$same" != true ]; then
    while IFS= read -r rel <&4; do
      if dir_in_use "$F/$rel"; then      # p3b-il-b（小 1）: 動いているプログラムのフォルダーは消さない（印は残り，次の回が消す）
        add note "$(t emv_in_use "$F/$rel")"; inuse=1; continue
      fi
      rm -rf "${F:?}/$rel" 2>/dev/null
      [ -e "$F/$rel" ] && left="$left$F/$rel
"
    done 4< "$TMPD/emv.rels"
  fi
  rmdir "$T/.stage" "$F/.prev" "$F/.stage" 2>/dev/null
  [ "$F" = "$BIN" ] || rmdir "$F" 2>/dev/null
  if [ -z "$left" ] && [ "$inuse" = 0 ] && grep -q "^emv$US" "$ST"; then st_del emv; st_del emvrel; st_save; fi      # 古い方を消し終えた: 印を外す
  if [ -n "$left" ]; then printf '%s' "$left" | while IFS= read -r rel; do [ -n "$rel" ] && add note "$(t emv_left "$rel")"; done; fi
  return 0
}
# エンジンの置き場を移す（入れ先の app を指すと「入れ先に戻す」）．もうそこなら何もしない．戻り: 0 済んだ／1 エンジンが動いている（EXIT は 7）．
# 断る形（道のりの形・入れ先の中・移す先に同じ名前がある・空きが足りない・前の移動の片づけが残っている）は 5 で終わる
move_engines() { # 移す先
  local T=$1 F=$EBIN rel same need free keep ids=''
  case $T in /*) ;; *) REFUSED=1; die "$(t emv_bad_path "$T")" 5 ;; esac
  T=${T%/}
  case $T in ''|/|"$HOME"|"$XDG_DATA"|"$XDG_CONF"|/mnt|/media|/home|/data|/srv|/opt|/tmp) REFUSED=1; die "$(t emv_bad_path "$1")" 5 ;; esac
  if [ "$T" = "$F" ]; then add skipped "$(t emv_already "$T")"; return 0; fi
  if grep -q "^emv$US" "$ST"; then REFUSED=1; die "$(t emv_pending)" 5; fi
  if [ "$T" != "$BIN" ]; then case $T/ in "$APP"/*) REFUSED=1; die "$(t emv_in_app "$T")" 5 ;; esac; fi
  if [ "$F" != "$BIN" ]; then case $T/ in "$F"/*) REFUSED=1; die "$(t emv_in_place "$T")" 5 ;; esac; fi
  engine_rels "$F" > "$TMPD/mv.rels"
  while IFS= read -r rel <&4; do
    if [ -e "$T/$rel" ]; then REFUSED=1; die "$(t emv_conflict "$T/$rel")" 5; fi
    case $rel in .prev/*) ;; *) ids="${ids:+$ids,}$rel" ;; esac
  done 4< "$TMPD/mv.rels"
  keep=$GUARD_IDS; GUARD_IDS=$ids
  if [ -n "$ids" ] && ! assert_not_running; then GUARD_IDS=$keep; return 1; fi
  GUARD_IDS=$keep
  if same_fs "$F" "$T"; then same=true; else same=false; fi
  if [ "$same" = false ] && [ -s "$TMPD/mv.rels" ]; then
    need=0
    while IFS= read -r rel <&4; do need=$((need + $(tree_bytes "$F/$rel"))); done 4< "$TMPD/mv.rels"
    need=$((need + 67108864))
    free=$(df -PB1 "$(existing_dir "$T")" 2>/dev/null | LC_ALL=C $AWK 'NR == 2 { print $4 }')
    if [ -n "$free" ] && [ "$free" -lt "$need" ]; then REFUSED=1; die "$(t emv_space "$(mb "$need")" "$(mb "$free")" "$T")" 5; fi
  fi
  # 印: ここからは，落ちても鍵を取る次の命令が続きをやる．別のファイルシステムは「写している」の段から（写しかけの在りかが残る）
  if [ "$same" = true ]; then emv_put "$F" "$T" true moving; else emv_put "$F" "$T" false copying; fi
  st_del emvrel
  while IFS= read -r rel <&4; do printf '%s\n' "emvrel$US$rel" >> "$ST"; done 4< "$TMPD/mv.rels"
  st_save
  mkdir -p "$T" 2>/dev/null || { st_del emv; st_del emvrel; st_save; die "$(t err_move "$T")" 6; }
  if [ "$same" = false ]; then
    while IFS= read -r rel <&4; do
      say "$(t emv_copy "$rel")"
      if ! copy_engine_part "$F/$rel" "$(move_stage "$T" "$rel")"; then      # 写せなかった・合わなかった: 写しかけを消して印を外す（記録は古い方のまま）
        while IFS= read -r rel <&5; do rm -rf "$(move_stage "$T" "$rel")"; done 5< "$TMPD/mv.rels"
        rmdir "$T/.stage" "$T" 2>/dev/null
        st_del emv; st_del emvrel; st_save
        die "$(t emv_fail "$FAIL")" 6
      fi
    done 4< "$TMPD/mv.rels"
    emv_stage moving; st_save          # 写しは全部確かめた: ここからは前へ進める
  fi
  complete_engines_move
  case $? in 1) die "$(t emv_fail "$FAIL")" 6 ;; 2) return 1 ;; esac
  return 0
}
# rollback が戻る先の版は，エンジンの置き場（engines_dir）を知っているか: 前の版の一覧の写し（state/manifest.prev.json）がその版の物で，
# "knows" に engines_dir がある時だけ知っている（0.3.0 からの一覧に入る．build_pack.py）
prev_knows() { # 戻る先の版の名前
  local p="$STATE_DIR/manifest.prev.json"
  { [ -n "$1" ] && [ -f "$p" ] && jflat "$p" > "$TMPD/pk.flat" 2>/dev/null; } || return 1
  [ "$(jget "$TMPD/pk.flat" release)" = "$1" ] || return 1
  LC_ALL=C $AWK -F '\t' '{ n = split($1, k, "\034") } n == 2 && k[1] == "knows" && $3 == "engines_dir" { f = 1 } END { exit !f }' "$TMPD/pk.flat"
}

# ============================================================================ 命令
st_load
read_engines_dir
H=${O_HOME:-${SYNC_HOME:-}}                       # --sync-home → 環境変数 SYNC_HOME → 入れたときの記録 → 既定
[ -n "$H" ] || H=$(st_get1 sync_home)
[ -n "$H" ] || H=$XDG_CONF/SyncStrata
SYNC_HOME=$(abspath "$H")
SETTINGS=$SYNC_HOME/settings.json
DIST_ROOT=; DIST_ROOT_SETUP=$SELF
case $CMD in
  setup)
    need_tools
    if [ -z "$SRC" ]; then
      if [ -f "$SELF_DIR/feed/manifest.json" ]; then SRC=$SELF_DIR/feed
      elif [ -f "$SELF_DIR/../feed/manifest.json" ]; then SRC=$(cd "$SELF_DIR/.." && pwd)/feed
      else die "$(t err_no_source)" 2; fi
    fi
    if ! is_url "$SRC"; then SRC=$(abspath "$SRC"); d=$SRC; case $d in *.json) d=$(dirname "$d") ;; esac; DIST_ROOT=$(dirname "$d"); fi
    pick_unzip || die "$(t err_no_unzip)"
    pick_downloader
    say "$(t hdr_setup "$APP")"
    lock
    open_feed "$SRC"; use_bundled_python
    mkdir -p "$BIN" "$STATE_DIR"
    detect_env
    sync_components base
    if [ "$EXIT" != 7 ]; then
      launcher_check
      # 12/19（0.3.0）: モデルの置き場を先に探す（入れるエンジンは，手元にあるモデルの形で決まる．前は部品を全部入れた後だった）
      mkdir -p "$SYNC_HOME"
      find_models
      model_shapes
      if [ -n "$ENGINE" ]; then sync_components variant; else add skipped "$(t engine_none)"; fi
    fi
    commit_last_update
    if [ "$EXIT" != 7 ]; then
      set_stubs
      st_set1 feed "$FEED_LATEST"
      [ "$NO_SC" = 1 ] || set_shortcuts
      mkdir -p "$SYNC_HOME"
      set_dsh_profile
      env_report
      nice_hint
    fi
    [ "$EXIT" = 0 ] && [ -n "$REL" ] && { st_set1 release "$REL"; st_del rolled_back; save_manifest; }     # 12/01: 途中で失敗した回は，版の名前を新しくしない．12/13 #17: 「戻した版」の印も消す
    st_set1 sync_home "$SYNC_HOME"
    st_save
    ;;
  update)
    need_tools
    [ -f "$STATE_PATH" ] || die "$(t up_not_installed "$APP")"
    if [ -z "$SRC" ]; then
      if [ -f "$SETTINGS" ] && jflat "$SETTINGS" > "$TMPD/set.flat" 2>/dev/null; then SRC=$(jget "$TMPD/set.flat" update_feed); fi
      [ "$SRC" = auto ] && SRC=
      [ -n "$SRC" ] || SRC=$(st_get1 feed)
      SRC=$(latest_of "$SRC")         # 記録が版の名前の入った置き場（古い setup）でも，最新の置き場を見る（--source で指したときはそのまま）
    fi
    [ -n "$SRC" ] || die "$(t up_no_feed)"
    is_url "$SRC" || SRC=$(abspath "$SRC")
    pick_unzip || die "$(t err_no_unzip)"
    pick_downloader
    say "$(t hdr_update "$SRC")"
    lock
    if move_active; then add note "$(t move_unfinished)"; fi      # P3b（表の 4）
    open_feed "$SRC"; use_bundled_python
    cur_rel=$(st_get1 release)
    if is_older_version "$REL" "$cur_rel"; then
      say "   source release $REL is older than installed $cur_rel; skipping downgrade (use rollback.sh to roll back)."
      add skipped "older release $REL < $cur_rel"
      st_save
      finish
    fi
    detect_env
    sync_components base
    if [ "$EXIT" != 7 ]; then
      launcher_check
      IS_UPDATE=1               # 12/19（0.3.0）: update は入っているエンジンだけ
      engine_variant_pass       # 12/04: 前は [ -n "$ENGINE" ] && sync_components variant（入れない時は何も言わなかった）
      set_stubs
      engine_mismatch "$MANIFEST_PATH"     # 12/19: 版が合わないエンジン（この PC の GPU と違う世代の物）を知らせる
    fi
    commit_last_update
    [ "$EXIT" = 0 ] && [ -n "$REL" ] && { st_set1 release "$REL"; st_del rolled_back; save_manifest; }     # 12/01: 途中で失敗した回は，版の名前を新しくしない．12/13 #17: 「戻した版」の印も消す
    st_save
    ;;
  engines)
    # 12/19 エンジン 3（0.3.0．本人 12/19 10:33・10:52．installer.ps1 の engines と同じ）: GPU 別のエンジンの部品を，指した物だけ入れる（モデルを
    # 取る時に起動の道具が呼ぶ）．アプリは動いたままでよい（指した部品のフォルダーの物が動いている時だけ断る）．入っている版の一覧だけを受ける
    # （別の版のエンジンを混ぜない）．zip の大きさと sha256 は一覧と照らす（get_archive）．rollback の記録（last_update）には触らない
    need_tools
    [ -f "$STATE_PATH" ] || die "$(t up_not_installed "$APP")"
    if [ -n "$O_MOVETO" ]; then      # 12/19 エンジン 3（0.3.0 P3b）: GPU 別のエンジンの部品の置き場を移す（記録 state.json の engines_dir）．--engines は要らない
      say "$(t hdr_engines_mv "$O_MOVETO")"
      lock
      move_engines "$O_MOVETO"
      finish
    fi
    ENGINE_ONLY=$(printf '%s' "$O_ENGINES" | tr -d ' ')
    [ -n "$ENGINE_ONLY" ] || die "$(t err_engines_need)"
    if [ "$REMOVE" = 1 ]; then engines_remove; finish; fi      # 12/19（P2b）: 消す時は一覧も展開の道具も要らない
    if [ -z "$SRC" ]; then SRC=$STATE_DIR/manifest.json; [ -f "$SRC" ] || die "$(t err_no_saved_list)" 5; fi
    is_url "$SRC" || SRC=$(abspath "$SRC")
    pick_unzip || die "$(t err_no_unzip)"
    pick_downloader
    say "$(t hdr_engines "$ENGINE_ONLY")"
    lock
    open_feed "$SRC"; use_bundled_python
    rel_have=$(st_get1 release)
    if [ -z "$rel_have" ] || [ "$REL" != "$rel_have" ]; then REFUSED=1; die "$(t err_engines_release "$REL" "$rel_have")" 5; fi
    for cid in $(printf '%s' "$ENGINE_ONLY" | tr ',' ' '); do
      LC_ALL=C $AWK -F "$US" -v id="$cid" '$2 == id && $10 != "" { f = 1 } END { exit !f }' "$COMPS" || { REFUSED=1; die "$(t err_engines_part "$cid")" 5; }
    done
    GUARD_IDS=$ENGINE_ONLY
    IS_UPDATE=1
    sync_components variant
    st_save
    ;;
  rollback)
    [ -f "$STATE_PATH" ] || die "$(t up_not_installed "$APP")"
    lock
    if ! grep -q "^luid$US" "$ST"; then say "$(t rb_nothing)"
    elif assert_not_running; then
      if move_active; then add note "$(t move_unfinished)"; fi      # P3b（表の 4）
      # P3b（表 7-2）: 戻る先の版がエンジンの置き場（engines_dir）を知らない時は，先にエンジンを入れ先の app に戻す（戻った起動の道具は入れ先の
      # app の下しか探さない）．戻せなければ（空き・同じ名前），move_engines が 5 で終わり，何も入れ替えない
      rb_ok=1
      if [ "$EBIN" != "$BIN" ] && ! prev_knows "$(LC_ALL=C $AWK -F "$US" '$1 == "lu" { print $6; exit }' "$ST")"; then
        say "$(t emv_back)"
        move_engines "$BIN" || rb_ok=0
      fi
      if [ "$rb_ok" = 1 ]; then
      LC_ALL=C $AWK -F "$US" '$1 == "luid" { print $2 }' "$ST" > "$TMPD/rb.txt"; : > "$TMPD/rb.left"
      while IFS= read -r cid <&4; do
        t0=$(now)
        part_dirs "$cid"      # P3b
        test_component "$P_PREV" "" full
        if [ "$TC_STATE" != ok ]; then add failed "$(t rb_fail "$cid" "$TC_STATE")"; EXIT=6; continue; fi
        p_ver=$TC_VERSION; p_fsha=$TC_FSHA
        test_component "$P_DIR" "$STATE_DIR/$cid.scan.tsv" scan
        n_ver=$TC_VERSION; n_fsha=$TC_FSHA
        mkdir -p "$P_STAGE"; rm -rf "$P_STAGE/swap-$cid"
        if swap_component "$cid"; then
          write_scan "$P_DIR" "$STATE_DIR/$cid.scan.tsv"; [ -d "$P_PREV" ] && write_scan "$P_PREV" "$STATE_DIR/prev-$cid.scan.tsv"
          st_put skip "$cid" "$n_ver"
          st_put prev "$cid" "$n_ver$US$n_fsha"
          st_put comp "$cid" "$p_ver$US$p_fsha$US$US$(date +%Y-%m-%dT%H:%M:%S)"
          s=$(elapsed "$t0")
          comp_rec "$cid" rollback "$n_ver" "$p_ver" 0 0 0 0 "$s"
          add rolledback "$(t rb_done "$cid" "$n_ver" "$p_ver" "$s" "$n_ver")"
        else
          add failed "$(t err_move "$cid")"; EXIT=6; printf '%s\n' "$cid" >> "$TMPD/rb.left"
        fi
      done 4< "$TMPD/rb.txt"
      if [ -s "$TMPD/rb.left" ]; then      # 戻せなかった部品だけを記録に残す（もう一度 rollback できる）
        LC_ALL=C $AWK -F "$US" -v OFS="$US" -v lf="$TMPD/rb.left" 'BEGIN { while ((getline l < lf) > 0) keep[l] = 1 }
          $1 == "luid" && !($2 in keep) { next } $1 == "lu" { $5 = "false" } { print }' "$ST" > "$ST.tmp" && mv -f "$ST.tmp" "$ST"
      else
        # 12/13 #17（管理の判断 22:5x）: 全部戻せた時は版の名前も前の版に戻す（前は新しい版の名前のままで，表示が中身と違った）．
        # 戻した版の名前は rolled_back に残し，更新の知らせ（update_core の --check）はその版を出さない．前の名前が記録に無ければ変えない
        rbfrom=$(LC_ALL=C $AWK -F "$US" '$1 == "lu" { print $6; exit }' "$ST")
        st_del lu; st_del luid
        if [ -n "$rbfrom" ]; then
          rbcur=$(st_get1 release); [ -n "$rbcur" ] && st_set1 rolled_back "$rbcur"; st_set1 release "$rbfrom"
          # 12/19（0.3.0）: 一覧の写しも前の版に．更新の後に engines で足したエンジンは戻らないので，版が合わない物を知らせる
          restore_manifest "$rbfrom"
          engine_mismatch "$STATE_DIR/manifest.json"
        fi
        set_stubs
        rm -f "$SYNC_HOME/run/effort-map.json" "$SYNC_HOME/run/head-model-name.txt" 2>/dev/null || true
      fi
      rm -rf "$STAGE"
      [ "$EBIN" = "$BIN" ] || clear_engine_stage "$EBIN"
      st_save
      fi
    fi
    ;;
  uninstall)
    if [ ! -f "$STATE_PATH" ] || [ "$(jflat "$STATE_PATH" 2>/dev/null | LC_ALL=C $AWK -F '\t' '$1 == "product" { print $3 }')" != sync-strata ]; then die "$(t un_no_state "$APP")"; fi
    case $APP in /|"$HOME"|"$XDG_DATA"|"$XDG_CONF") die "$(t un_unsafe "$APP")" ;; esac
    lock      # P3b-il（エンジン 2 の 14:17 の 5）: uninstall もほかの命令と同じ鍵を取る（前は取っていなかった．engines の入れと重なりうる）
    if assert_not_running; then
      # モデルの置き場: 設定の models_dir と既定の置き場（~/.local/share/SyncStrata/models）の在る物
      md=; [ -f "$SETTINGS" ] && jflat "$SETTINGS" > "$TMPD/set.flat" 2>/dev/null && md=$(jget "$TMPD/set.flat" models_dir)
      [ "$md" = auto ] && md=
      [ -n "$md" ] && [ ! -d "$md" ] && md=
      md2=; [ -d "$DEFAULT_MODELS" ] && [ "$DEFAULT_MODELS" != "$md" ] && md2=$DEFAULT_MODELS
      drop_m=$RMDATA; drop_h=$RMDATA
      if move_active && [ -n "$MOVE_DEST" ]; then add note "$(t move_left "$MOVE_DEST")"; fi      # P3a-i（表の 9c）: 追いかけて消さない
      if [ "$RMDATA" != 1 ] && [ "$YES" != 1 ] && [ -t 0 ]; then
        if [ -n "$md$md2" ]; then t un_ask_models "$md${md:+${md2:+$LSEP}}$md2"; read -r ans; case $ans in y*|Y*) drop_m=1 ;; esac; fi
        if [ -d "$SYNC_HOME" ]; then t un_ask_home "$SYNC_HOME"; read -r ans; case $ans in y*|Y*) drop_h=1 ;; esac; fi
      fi
      unsafe() { case ${1%/} in ''|/|auto|"$HOME"|"$HOME/Desktop"|"$HOME/Documents"|"$HOME/Downloads"|"$XDG_DATA"|"$XDG_CONF"|/mnt|/media|/home|/data|/srv|/opt|/usr|/etc|/var|/tmp|/root) return 0 ;; esac; return 1; }
      n=0
      LC_ALL=C $AWK -F "$US" '$1 == "short" { print $2 }' "$ST" > "$TMPD/short.txt"
      while IFS= read -r f <&4; do
        [ -f "$f" ] && rm -f "$f" && n=$((n + 1))
      done 4< "$TMPD/short.txt"
      add removed "$(t un_shortcuts "$n")"
      # 消すのはこの setup が作った物だけ（既定のモデルの置き場 ~/.local/share/SyncStrata/models は同じフォルダーの中にあるので残す）
      # P3b: 入れ先の外のエンジンの置き場の，この道具の部品（名前が engine-<…> で，中に _pkg がある物）と，作業場のこの道具の物を消す．ほかの物は消さない
      engine_roots > "$TMPD/un.roots" 2>/dev/null
      while IFS= read -r ep <&4; do
        [ -d "$ep" ] || continue
        engine_rels "$ep" > "$TMPD/un.rels"
        while IFS= read -r rel <&5; do
          if [ -d "$ep/$rel/_pkg" ]; then rm -rf "${ep:?}/$rel"; else add kept "$(t un_not_ours "$ep/$rel")"; fi
        done 5< "$TMPD/un.rels"
        clear_engine_stage "$ep"
        rmdir "$ep/.prev" "$ep" 2>/dev/null
        add removed "$(t un_engines "$ep")"
      done 4< "$TMPD/un.roots"
      rm -rf "$BIN" "$STATE_DIR" "$APP/update.sh" "$APP/rollback.sh" "$APP/uninstall.sh"
      rmdir "$APP" 2>/dev/null
      add removed "$(t un_app "$APP")"
      for d in "$md" "$md2"; do
        [ -n "$d" ] || continue
        if [ "$drop_m" = 1 ] && ! unsafe "$d"; then rm -rf "$d"; rmdir "$APP" 2>/dev/null; add removed "$(t un_models "$d")"
        elif [ "$drop_m" = 1 ]; then add kept "$(t un_unsafe "$d")"
        else add kept "$(t un_models "$d")"; fi
      done
      if [ "$drop_h" = 1 ] && ! unsafe "$SYNC_HOME"; then rm -rf "$SYNC_HOME"; add removed "$(t un_home "$SYNC_HOME")"
      elif [ -d "$SYNC_HOME" ]; then add kept "$(t un_home "$SYNC_HOME")"; fi
      LOCKED=0
    fi
    ;;
  status)
    n=0
    for d in "$BIN"/*/; do
      [ -d "$d" ] || continue
      cid=$(basename "$d")
      test_component "$BIN/$cid" "$STATE_DIR/$cid.scan.tsv" "$CHECK_MODE"
      pv=$(st_get prev "$cid"); x=; [ -n "$pv" ] && x=$(t st_prev "$pv")
      add "st_$TC_STATE" "$(t st_line "$cid" "$TC_VERSION" "$TC_FILES" "$x")"
      n=$((n + 1))
    done
    if [ "$EBIN" != "$BIN" ]; then      # P3b: 入れ先の外のエンジン
      add place "$(t emv_place "$EBIN")"
      for d in "$EBIN"/engine-*/; do
        [ -d "$d" ] || continue
        cid=$(basename "$d"); is_engine_part "$cid" || continue
        test_component "$EBIN/$cid" "$STATE_DIR/$cid.scan.tsv" "$CHECK_MODE"
        pv=$(st_get prev "$cid"); x=; [ -n "$pv" ] && x=$(t st_prev "$pv")
        add "st_$TC_STATE" "$(t st_line "$cid" "$TC_VERSION" "$TC_FILES" "$x")"
        n=$((n + 1))
      done
    fi
    if grep -q "^emv$US" "$ST"; then add note "$(t emv_mark "$(emv_get 5)")"; fi
    [ "$n" = 0 ] && say "$(t st_none "$APP")"
    ;;
esac
finish
