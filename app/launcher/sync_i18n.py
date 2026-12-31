#!/usr/bin/env python3
"""起動の道具の出力の言語（11/17 I-10）．文字だけの画面（Linux の TERM=linux のコンソール）は日本語を描けず全部化けるので，英語にする．

判定（use_en）: 環境変数 SYNC_LANG=en|ja が最優先．無ければ，Windows 以外で TERM が linux・dumb・vt100・vt220・cons25 のとき英語．
              それ以外（普通の端末・Windows）は日本語のまま．コマンドの引数 --lang en|ja（sync.py が先に読んで SYNC_LANG に入れる）でも切り替えられる．
英語の文: 作りは「日本語の行 → 英語の行」の正規表現の表（RULES）．書いたコードの日本語の文はそのまま残し，出す直前（say・print）にここを通す．
          表に無い行は，ASCII の部分（コマンド・数字・パス）だけ残して先頭に [ja only] を付ける（化けた文字を出さない）．
          新しい日本語の文を足したら，ここの RULES に英語を 1 行足す（足さなくても動く）．
"""
import os, re

IS_WIN = os.name == "nt"
_TERMS = ("linux", "dumb", "vt100", "vt220", "cons25")


def use_en():
    v = (os.environ.get("SYNC_LANG") or "").strip().lower()
    if v.startswith("en"):
        return True
    if v.startswith("ja"):
        return False
    return (not IS_WIN) and (os.environ.get("TERM") or "").strip().lower() in _TERMS


def lang():
    return "en" if use_en() else "ja"


def set_from_argv(argv):
    """--lang en|ja（無ければ何もしない）を SYNC_LANG に入れる．引数の並びは変えない"""
    for i, a in enumerate(argv):
        if a == "--lang" and i + 1 < len(argv):
            os.environ["SYNC_LANG"] = argv[i + 1]
        elif a.startswith("--lang="):
            os.environ["SYNC_LANG"] = a.split("=", 1)[1]


N = r"(-?[\d.,]+)"          # 数
S = r"(.+?)"                # 文字（短く）
# (日本語の行の全体に合う正規表現, 英語)．英語の \1 \2 は取った部分．行頭の空白と記号（・！×）は，外してから照らして，付け直す
RULES = [
    # 11/27 P5（エンジン 3．stop_reason.py の SAY．確認箱で本人の確認の前）: エンジンが自分で止まった理由
    (r"処理が進まなくなったため、エンジンが停止しました。", r"The engine stopped because processing stopped making progress."),
    (r"VRAM がいっぱいで処理が進まなくなったため、エンジンが停止しました。VRAM を使うほかのアプリを閉じてください。",
     r"The engine stopped because the VRAM was full and processing stopped making progress. Close other apps that use VRAM."),
    (r"GPU へのデータの転送ができなかったため、エンジンが停止しました。", r"The engine stopped because data could not be sent to the GPU."),
    (r"このモデルは、このエンジンでは読めない古い形式です。モデルを更新してください。", r"This model is in an older format this engine cannot read. Please update the model."),
    (r"エンジンが停止しました。", r"The engine stopped."),
    (r"前回の停止の理由:", r"Reason for the last stop:"),
    (r"この起動の後、エンジンが (\d+) 回停止し、起動し直しました。", r"Since this start, the engine stopped \1 time(s) and was started again."),
    (r"最後の理由:", r"Last reason:"),
    (r"（([A-Za-z0-9_-]+): ([\x20-\x7e]*)）", r"(\1: \2)"),   # 詳しい行はエンジンの英語だけ（日本語の入る「（dry: …）」などは下の規則で）
    # 11/27 ②（本人 OK．audit-1121/startup-texts-1127.md）: 起動中の文の直した案．端末では頭に「k/5 」が付く（窓では付かない）
    (r"(\d/\d )?PC を調べています（10 秒ほど）…", r"\1Checking this PC (about 10 s)..."),
    (r"(\d/\d )?dsh は起こしません（--api-only）", r"\1Not starting dsh (--api-only)"),
    (r"(\d/\d )?会話の画面を起動しています…", r"\1Starting the chat screen..."),
    (r"(\d/\d )?(.+) を読み込んでいます（30 秒〜2 分）…", r"\1Loading \2 (30 s to 2 min)..."),
    (r"(\d/\d )?最初の返事を速くする準備をしています…", r"\1Getting ready to answer quickly..."),
    (r"(\d/\d )?API だけ起こしました．止めるのは: (.+)", r"\1The API is up (engine only). To stop: \2"),
    (r"5/5 起動しました。会話の画面: (\S+)（窓は開いていません。開くのは --open か sync gui-url の URL）",
     r"5/5 Started. Chat screen: \1 (no window opened; use --open or the URL from sync gui-url)"),
    (r"起動しました。", r"Started."),
    (r"読み込みが終わりました（" + N + r" 秒）。", r"Loaded (\1 s)."),
    (r"RAM の写し " + N + r" GiB（GPU から読める固定 " + N + r" GiB）", r"RAM copy \1 GiB (pinned for the GPU \2 GiB)"),
    (r"(\d+) 回試しましたが、起動できませんでした。", r"Tried \1 times but could not start."),
    (r"起動できませんでした。", r"Could not start."),
    (r"記録: (.+)", r"Log: \1"),
    (r"エンジンはすでに起動しています。", r"The engine is already running."),
    (r"ポート (\d+)（エンジン）は使用中のため、(\d+) を使います。", r"Port \1 (engine) is in use, so \2 is used."),
    (r"ポート (\d+)（会話の中継）は使用中のため、(\d+) を使います。", r"Port \1 (chat proxy) is in use, so \2 is used."),
    (r"ポート (\d+)（dsh）は使用中のため、(\d+) を使います。", r"Port \1 (dsh) is in use, so \2 is used."),
    (r"ポート (\d+)（会話の画面の中継）は使用中のため、(\d+) を使います。", r"Port \1 (chat screen relay) is in use, so \2 is used."),
    (r"ポート (\d+)（エンジン）が重なっているため、(\d+) を使います。", r"Port \1 (engine) overlaps, so \2 is used."),
    (r"ポート (\d+)（会話の中継）が重なっているため、(\d+) を使います。", r"Port \1 (chat proxy) overlaps, so \2 is used."),
    (r"ポート (\d+)（dsh）が重なっているため、(\d+) を使います。", r"Port \1 (dsh) overlaps, so \2 is used."),
    (r"ポート (\d+)（会話の画面の中継）が重なっているため、(\d+) を使います。", r"Port \1 (chat screen relay) overlaps, so \2 is used."),
    (r"ポート (\d+)（会話の中継）がほかのアプリに使われています。", r"Port \1 (chat proxy) is used by another app."),
    (r"ポート (\d+)（dsh）がほかのアプリに使われています。", r"Port \1 (dsh) is used by another app."),
    (r"ポート (\d+)（会話の画面の中継）がほかのアプリに使われています。", r"Port \1 (chat screen relay) is used by another app."),
    # 12/14 #18: start_dsh の思わぬエラーの 1 文と，離れた帯でのやり直し
    (r"会話の中継（ポート (\d+)）の起動中に止まりました。", r"The chat proxy (port \1) stopped while starting."),
    (r"dsh（ポート (\d+)）の起動中に止まりました。", r"dsh (port \1) stopped while starting."),
    (r"会話の画面の中継（ポート (\d+)）の起動中に止まりました。", r"The chat screen relay (port \1) stopped while starting."),
    (r"会話の画面の起動の準備中に止まりました。", r"Stopped while getting the chat screen ready."),
    (r"ポートを離れた番号（(\d+)・(\d+)・(\d+)）に替えて、もう一度起動します。", r"Moving the ports to distant numbers (\1, \2, \3) and starting again."),
    (r"ほかの機器から使うための API の鍵を作りました。鍵は PC で sync key show と入力すると見られます。",
     r"Made an API key for use from other devices. Type sync key show on the PC to see it."),
    (r"（ほかの機器では Authorization: Bearer <鍵> に入れます）", r"(On other devices, put it in Authorization: Bearer <key>)"),
    (r"Windows のファイアウォールが尋ねたら、プライベート ネットワークだけを許可してください。", r"If Windows Firewall asks, allow private networks only."),
    (r"（API の番号 (\d+)）", r"(API port \1)"),
    (r"ほかの機器から使うには API の鍵が必要です。PC で sync key new と入力すると作れます。",
     r"An API key is needed to use it from other devices. Type sync key new on the PC to make one."),
    (r"（--api-key か環境変数 STRATA_API_KEY でも渡せます）", r"(It can also be given with --api-key or the STRATA_API_KEY environment variable)"),
    (r"設定に誤りがあります：(.+)", r"A setting is wrong: \1"),
    (r"この PC では使えません。(.+)", r"This PC cannot be used. \1"),
    (r"(.+) には VRAM (\d+) GB 以上の GPU が必要です（この PC は (\d+) GB）。", r"\1 needs a GPU with \2 GB of VRAM or more (this PC has \3 GB)."),
    (r"この PC の GPU で動くモデルが、まだ入っていません。会話の画面から、小さいモデルをダウンロードしてください。",
     r"No model that runs on this PC's GPU is installed yet. Download a small model from the chat screen."),
    (r"GPU のメモリが足りません。GPU を使うほかのアプリを閉じてから、もう一度起動してください。",
     r"Not enough GPU memory. Close other apps that use the GPU, then start again."),
    (r"GPU のメモリの空きが少ないため、この起動では Tail-Skip（R4・R7）が効きません。GPU を使うほかのアプリを閉じて起動し直すと使えます。",
     r"GPU memory is short, so Tail-Skip (R4 and R7) has no effect this time. Close other apps that use the GPU and start again to use it."),
    (r"前の起動で GPU のメモリが足りなかったため、この起動では Tail-Skip（R4・R7）が効きません。GPU のメモリに余裕があれば、次の起動から使えます。",
     r"GPU memory was short at the last start, so Tail-Skip (R4 and R7) has no effect this time. It works from the next start if there is room."),
    (r"長い文脈（100 万トークン）は、この PC の VRAM では使えません。普通の長さで起動します。",
     r"Long context (1M tokens) does not fit this PC's VRAM. Starting with the normal length."),
    (r"モデルがまだ入っていません。", r"No model is installed yet."),
    (r"必要な部品がまだ入っていません。", r"Some required parts are not installed yet."),
    (r"（モデル: (.+)，足りない共通の部品: (.+)）", r"(models: \1; missing shared parts: \2)"),
    (r"会話の画面からダウンロードしてください。", r"Download one from the chat screen."),
    (r"会話の画面を起動できませんでした。", r"Could not start the chat screen."),
    (r"部品の更新を確認できませんでした。起動は続けます。", r"Could not check for parts updates. Starting anyway."),
    (r"PC の状態を読み取れませんでした。", r"Could not read the state of this PC."),
    (r"GPU が (\d+) 枚あります。(.+) を使います。", r"There are \1 GPUs. Using \2."),
    (r"Radeon（(.+)）の VRAM を (\S+) GiB として設定します。", r"Treating the VRAM of the Radeon (\1) as \2 GiB."),
    (r"メモリが足りないため、モデルの一部を SSD から読みます。返事が遅くなることがあります。アプリを閉じると速くなります。",
     r"Not enough memory, so part of the model is read from the SSD. Replies may be slower. Closing apps makes it faster."),
    (r"メモリを " + N + r" GiB 空けました。", r"Freed \1 GiB of memory."),
    (r"(.+) が動いています。閉じると速くなります。", r"\1 is running. Closing it makes things faster."),
    (r"モデルが HDD にあるため遅くなります。SSD に置くと速くなります。", r"The model is on an HDD, so it is slower. It is faster on an SSD."),
    (r"Radeon 用の部品が見つかりません。Sync-Strata を入れ直してください。", r"The parts for the Radeon were not found. Please reinstall Sync-Strata."),
    (r"文脈の長さが (\d+) から (\d+) に変わりました。", r"The context length changed from \1 to \2."),
    (r"学習した設定で起動できなかったため、標準の設定で起動し直します。", r"Could not start with the learned settings, so starting again with the standard settings."),
    (r"（退けたファイル: (.+)）", r"(set aside: \1)"),
    (r"Windows のメモリの上限に近づいています。ページファイルを大きくしてください。", r"Windows is close to its memory limit. Please make the page file larger."),
    (r"GPU のメモリに空きがありません。ほかのアプリを閉じると安定します。", r"The GPU memory is full. Closing other apps makes it more stable."),
    (r"Windows のメモリの上限が足りないため、設定を調整して起動し直します。", r"The Windows memory limit is too low, so the settings are adjusted and it starts again."),
    (r"会話のキャッシュを置く場所が取れませんでした。別の会話に切り替えて戻ると、読み直しに時間がかかります。",
     r"No room for the chat cache. Switching to another chat and back takes time to read again."),
    (r"GPU のメモリが足りないため、いつもより遅くなります。", r"Not enough GPU memory, so it is slower than usual."),
    (r"起動が遅くなりそうなため、起動し直します（(\d+)/(\d+) 回目）。", r"It looks like a slow start, so starting again (try \1 of \2)."),
    (r"API の鍵が変わったため、会話の中継・画面の中継・dsh を起動し直します。", r"The API key changed, so the chat proxy, the chat screen relay and dsh are started again."),   # 0.2.2 #5
    (r"新しい API の鍵は、エンジンを起動し直した後に効きます。", r"The new API key takes effect after the engine is started again."),   # 0.2.2 #5
    (r"起動できませんでした（(\d+)/(\d+) 回目）。GPU のメモリが空くのを待っています…", r"Could not start (try \1 of \2). Waiting for GPU memory to free up..."),
    (r"設定を調整して、もう一度起動します。", r"Adjusting the settings and starting again."),
    (r"会話の窓口（serve）が起動の途中で止まりました。設定を変えても直らないため、やり直しません。", r"The chat server (serve) stopped while starting. Changing the settings will not fix this, so it is not retried."),
    (r"会話の画面の中継が動いていません。", r"The chat screen relay is not running."),
    (r"（番号 (\d+)）", r"(port \1)"),
    (r"ヒント：RAM が 32 GB 以下の PC では、スマホやタブレットから会話の画面を開くと速くなります。",
     r"Tip: on a PC with 32 GB of RAM or less, opening the chat screen from a phone or tablet is faster."),
    (r"メモリを空けています（10〜30 秒）。アプリは閉じません。", r"Freeing memory (10-30 s). No app is closed."),     # 0.2.0 までの文（古い記録の英語）
    (r"メモリを空けています。アプリは閉じません。", r"Freeing memory. No app is closed."),     # 12/13 0.2.1（本人 OK）
    (r"古い会話のキャッシュを (\d+) 個削除しました。", r"Deleted \1 old chat caches."),
    (r"書きかけのまま残った会話のキャッシュを (\d+) 個（([\d.]+) GiB）削除しました。", r"Deleted \1 unfinished chat cache files (\2 GiB)."),   # 0.2.1 #10
    (r"ウェブ検索の部品を入れ直します。", r"Reinstalling the web search part."),
    (r"ウェブ検索は今は使えません（配布元が停止中）。会話はふつうに使えます。", r"Web search is not available now (its source is offline). Chats work as usual."),
    (r"会話の画面の安全設定を書き込めないため、起動を中止しました。", r"Could not write the chat screen's safety settings, so the start was stopped."),
    (r"保存先のドライブ の空きが " + N + r" GiB 未満のため、会話のキャッシュは保存しません。", r"Less than \1 GiB is free on the save drive, so chat caches are not saved."),
    (r"(\S+) の空きが " + N + r" GiB 未満のため、会話のキャッシュは保存しません。", r"Less than \2 GiB is free on \1, so chat caches are not saved."),
    (r"会話の中継を起動できませんでした。", r"Could not start the chat proxy."),
    (r"会話の画面の中継を起動できませんでした。", r"Could not start the chat screen relay."),
    (r"作業フォルダーを登録できませんでした。会話の画面の「フォルダーを追加」から追加できます。",
     r'Could not register the work folder. You can add it with "Add folder" in the chat screen.'),
    (r"前回の部品の更新が途中で止まっていました。修復しています…", r"The last parts update stopped halfway. Repairing..."),
    (r"部品の更新を修復できませんでした。共通の部品をダウンロードし直してください。", r"Could not repair the parts update. Please download the shared parts again."),
    (r"ダウンロードした部品を適用しています…", r"Applying the downloaded parts..."),
    (r"部品を適用できませんでした。今の部品のまま起動します。", r"Could not apply the parts. Starting with the current parts."),
    (r"部品の更新があります。会話の画面の「更新」から適用できます。", r'A parts update is available. Apply it from "Updates" in the chat screen.'),
    (r"部品の更新を裏でダウンロードしています。会話はそのまま使えます。次の起動から使われます。",
     r"Downloading the parts update in the background. Chats work as usual. It is used from the next start."),
    (r"部品の更新を始められませんでした。今の部品のまま使えます。", r"Could not start the parts update. The current parts keep working."),
    (r"(\S+) で起動します。", r"Starting \1."),
    # 11/27 ②: ここまで
    (r"1/5 PC を調べています（10 秒ほど）\.\.\.", r"1/5 Checking this PC (about 10 s)..."),
    (r"2/5 dsh は起こしません（--api-only）", r"2/5 Not starting dsh (--api-only)"),
    (r"2/5 dsh を起こしています\.\.\.", r"2/5 Starting dsh..."),
    (r"dsh: 動いています", r"dsh: running"),
    (r"dsh: 起きませんでした", r"dsh: did not start"),
    (r"3/5 (.+) を読み込んでいます（30 秒〜2 分）\.\.\.", r"3/5 Loading \1 (30 s to 2 min)..."),
    (r"4/5 落ち着くのを待って，温めています\.\.\.", r"4/5 Waiting for things to settle, then warming up..."),
    (r"読み込み " + N + r" 秒，RAM の写し " + N + r" GiB（GPU から読める固定 " + N + r" GiB）", r"Loaded in \1 s, RAM copy \2 GiB (pinned for GPU \3 GiB)"),
    (r"読み込み " + N + r" 秒", r"Loaded in \1 s"),
    (r"5/5 API だけ起こしました．止めるのは: (.+)", r"5/5 The API is up (engine only). To stop: \1"),
    (r"5/5 起きました．会話の画面: (\S+)（窓は開いていません．開くのは --open か sync gui-url の URL）", r"5/5 Up. Chat page: \1 (no window opened; use --open or the URL from sync gui-url)"),
    (r"5/5 会話の画面を (.+) で開きました", r"5/5 Opened the chat page in \1"),
    (r"起動できませんでした．記録: (.+)", r"The engine did not start. Log: \1"),
    (r"Strata はもう動いています．", r"Strata is already running."),
    # 11/18 W12: ふさがっている番号の付け替え
    (r"番号 (\d+)（エンジン）はほかのプログラムが使っているので，(\d+) にしました．", r"Port \1 (engine) is used by another program, so \2 is used instead."),
    (r"番号 (\d+)（エンジン）がほかの部品と重なっているので，(\d+) にしました．", r"Port \1 (engine) overlaps another part, so \2 is used instead."),
    (r"番号 (\d+)（会話の中継）はほかのプログラムが使っているので，(\d+) にしました．", r"Port \1 (chat proxy) is used by another program, so \2 is used instead."),
    (r"番号 (\d+)（会話の中継）がほかの部品と重なっているので，(\d+) にしました．", r"Port \1 (chat proxy) overlaps another part, so \2 is used instead."),
    (r"番号 (\d+)（dsh）はほかのプログラムが使っているので，(\d+) にしました．", r"Port \1 (dsh) is used by another program, so \2 is used instead."),
    (r"番号 (\d+)（dsh）がほかの部品と重なっているので，(\d+) にしました．", r"Port \1 (dsh) overlaps another part, so \2 is used instead."),
    (r"番号 (\d+)（会話の画面の中継）はほかのプログラムが使っているので，(\d+) にしました．", r"Port \1 (chat page relay) is used by another program, so \2 is used instead."),
    (r"番号 (\d+)（会話の画面の中継）がほかの部品と重なっているので，(\d+) にしました．", r"Port \1 (chat page relay) overlaps another part, so \2 is used instead."),
    (r"番号 (\d+)（エンジン）はほかのプログラムが使っているので，(\d+) にしました．", r"Port \1 (engine) is used by another program, so \2 is used instead."),
    (r"番号 (\d+)（エンジン）がほかの部品と重なっているので，(\d+) にしました．", r"Port \1 (engine) overlaps another part, so \2 is used instead."),
    (r"番号 (\d+)（会話の中継）はほかのプログラムが使っているので，(\d+) にしました．", r"Port \1 (chat proxy) is used by another program, so \2 is used instead."),
    (r"番号 (\d+)（会話の中継）がほかの部品と重なっているので，(\d+) にしました．", r"Port \1 (chat proxy) overlaps another part, so \2 is used instead."),
    (r"番号 (\d+)（dsh）はほかのプログラムが使っているので，(\d+) にしました．", r"Port \1 (dsh) is used by another program, so \2 is used instead."),
    (r"番号 (\d+)（dsh）がほかの部品と重なっているので，(\d+) にしました．", r"Port \1 (dsh) overlaps another part, so \2 is used instead."),
    (r"番号 (\d+)（会話の画面の中継）はほかのプログラムが使っているので，(\d+) にしました．", r"Port \1 (chat page relay) is used by another program, so \2 is used instead."),
    (r"番号 (\d+)（会話の画面の中継）がほかの部品と重なっているので，(\d+) にしました．", r"Port \1 (chat page relay) overlaps another part, so \2 is used instead."),
    (r"番号 (\d+)（エンジン）はほかのプログラムが使っているので，(\d+) にしました．", r"Port \1 (engine) is used by another program, so \2 is used instead."),
    (r"番号 (\d+)（エンジン）がほかの部品と重なっているので，(\d+) にしました．", r"Port \1 (engine) overlaps another part, so \2 is used instead."),
    (r"番号 (\d+)（会話の中継）はほかのプログラムが使っているので，(\d+) にしました．", r"Port \1 (chat proxy) is used by another program, so \2 is used instead."),
    (r"番号 (\d+)（会話の中継）がほかの部品と重なっているので，(\d+) にしました．", r"Port \1 (chat proxy) overlaps another part, so \2 is used instead."),
    (r"番号 (\d+)（dsh）はほかのプログラムが使っているので，(\d+) にしました．", r"Port \1 (dsh) is used by another program, so \2 is used instead."),
    (r"番号 (\d+)（dsh）がほかの部品と重なっているので，(\d+) にしました．", r"Port \1 (dsh) overlaps another part, so \2 is used instead."),
    (r"番号 (\d+)（会話の画面の中継）はほかのプログラムが使っているので，(\d+) にしました．", r"Port \1 (chat page relay) is used by another program, so \2 is used instead."),
    (r"番号 (\d+)（会話の画面の中継）がほかの部品と重なっているので，(\d+) にしました．", r"Port \1 (chat page relay) overlaps another part, so \2 is used instead."),
    (r"番号 (\d+)（エンジン）はほかのプログラムが使っているので，(\d+) にしました．", r"Port \1 (engine) is used by another program, so \2 is used instead."),
    (r"番号 (\d+)（エンジン）がほかの部品と重なっているので，(\d+) にしました．", r"Port \1 (engine) overlaps another part, so \2 is used instead."),
    (r"番号 (\d+)（会話の中継）はほかのプログラムが使っているので，(\d+) にしました．", r"Port \1 (chat proxy) is used by another program, so \2 is used instead."),
    (r"番号 (\d+)（会話の中継）がほかの部品と重なっているので，(\d+) にしました．", r"Port \1 (chat proxy) overlaps another part, so \2 is used instead."),
    (r"番号 (\d+)（dsh）はほかのプログラムが使っているので，(\d+) にしました．", r"Port \1 (dsh) is used by another program, so \2 is used instead."),
    (r"番号 (\d+)（dsh）がほかの部品と重なっているので，(\d+) にしました．", r"Port \1 (dsh) overlaps another part, so \2 is used instead."),
    (r"番号 (\d+)（会話の画面の中継）はほかのプログラムが使っているので，(\d+) にしました．", r"Port \1 (chat page relay) is used by another program, so \2 is used instead."),
    (r"番号 (\d+)（会話の画面の中継）がほかの部品と重なっているので，(\d+) にしました．", r"Port \1 (chat page relay) overlaps another part, so \2 is used instead."),
    (r"ヒント: この PC は RAM が 32 GB 以下です．.*", r"Tip: this PC has 32 GB of RAM or less. Open the chat page from a phone or tablet (a browser on this PC uses RAM and the GPU)."),
    (r"空き RAM " + N + r" GiB（エンジンに " + N + r"，余白 " + N + r" を除くと専門家に " + N + r" GiB），VRAM の席 約 " + N + r" GiB，画面は(この GPU|別／なし)（予約 (\d+) MiB）",
     r"Free RAM \1 GiB (\4 GiB for experts after \2 for the engine and \3 margin), about \5 GiB of VRAM for expert slots, display on \6 (VRAM reserve \7 MiB)"),
    (r"pack は指定どおり (.+)", r"Model as requested: \1"),
    (r"積んでいる RAM (\d+) GB（見える量 " + N + r" GiB） なので (.+)（RAM (\d+) GB 向け）", r"Installed RAM \1 GB (visible \2 GiB), so \3 (meant for RAM \4 GB)"),
    (r"見える RAM " + N + r" GiB（積んでいる量は読めなかった） なので (.+)（RAM (\d+) GB 向け）", r"Visible RAM \1 GiB (installed amount unknown), so \2 (meant for RAM \3 GB)"),
    (r"積んでいる RAM (\d+) GB（見える量 " + N + r" GiB），VRAM " + N + r" GiB（(.+) は VRAM (\d+) GB 以上向け） なので (.+)（RAM (\d+) GB 向け）",
     r"Installed RAM \1 GB (visible \2 GiB), VRAM \3 GiB (\4 needs VRAM \5 GB or more), so \6 (meant for RAM \7 GB)"),
    (r"見える RAM " + N + r" GiB（積んでいる量は読めなかった），VRAM " + N + r" GiB（(.+) は VRAM (\d+) GB 以上向け） なので (.+)（RAM (\d+) GB 向け）",
     r"Visible RAM \1 GiB (installed amount unknown), VRAM \2 GiB (\3 needs VRAM \4 GB or more), so \5 (meant for RAM \6 GB)"),
    (r"(.+) に合う段のモデルが手元に無いので，手元のいちばん小さい (.+)", r"No model on this PC fits (\1); using the smallest one, \2"),
    (r"速度重視なので 1 つ小さい (.+)", r"Speed preset: one size smaller, \1"),
    (r"(.+) は全部 RAM と VRAM に載る（SSD に残る " + N + r"%）", r"\1 fits in RAM and VRAM (\2% left on the SSD)"),
    (r"いまは空き RAM が足りず，(.+) の専門家の " + N + r"%（" + N + r" GiB）が SSD に残る（.*", r"Not enough free RAM now: \2% of \1's experts (\3 GiB) stay on the SSD (conversations wait on the SSD and get slower). Closing apps frees RAM. Not switching to a smaller model."),
    (r"RAM の枠は設定どおり " + N + r" GiB まで", r"RAM budget capped at \1 GiB by your setting"),
    (r"VRAM の予約は設定どおり " + N + r" MiB", r"VRAM reserve set to \1 MiB by your setting"),
    (r"RAM の枠 " + N + r" GiB，輪なし", r"RAM budget \1 GiB, no ring"),
    (r"起動時の tail skip は R(\d+)(?:（省かない）)?（.*）．API を別のソフトから使うときだけ効く.*", r"Tail skip at start: R\1 (matters only when another program uses the API; dsh chats follow the per-chat model)"),
    (r"ほかのアプリの RAM を追い出しています（10〜30 秒ほど．アプリは閉じません）\.\.\.", r"Pushing other apps' RAM out to disk (10-30 s; no app is closed)..."),
    (r"ほかのアプリの RAM は追い出していません（設定 ram_squeeze が off）", r"Other apps' RAM was not pushed out (setting ram_squeeze is off)"),
    # 0.2.2 段 2 の安全版（12/17 本人 13:07 の決め: 英語訳を足す．ramsqueeze.run_stage2_safe の why）．止めた訳（\1）は PHRASES の頭の 3 組で英語にする
    (r"前の起動でメモリを強く空ける処理（段 2）を途中で止めたので，今回は流しません", r"Stage 2 of freeing memory was stopped partway at an earlier start, so it is not run this time"),
    (r"さらに " + N + r" GiB を追い出しました（段 2．空き RAM " + N + r" → " + N + r" GiB）", r"Pushed out \1 GiB more (stage 2; free RAM \2 -> \3 GiB)"),
    (r"メモリを強く空ける処理（段 2）は，(.+?)ので途中で止めました．次からの起動では流しません", r"Stage 2 of freeing memory was stopped partway because \1. It will not run from the next start"),
    (r"さらに " + N + r" GiB を追い出しました（段 2．空き RAM " + N + r" → " + N + r" GiB）．メモリを強く空ける処理（段 2）は，(.+?)ので途中で止めました．次からの起動では流しません",
     r"Pushed out \1 GiB more (stage 2; free RAM \2 -> \3 GiB). Stage 2 of freeing memory was stopped partway because \4. It will not run from the next start"),
    # 12/18（段 2 の総点検の F4）: sync doctor の行
    (r"前の起動で，メモリを強く空ける処理（段 2）を途中で止めたので，今は流していません．もう一度試すには，(.+) を消してから起動し直してください",
     r"Stage 2 of freeing memory was stopped partway at an earlier start, so it is not run now. To try it again, delete \1 and start the app again"),
    (r"1 窓 " + N + r" ms = GPU の待ち " + N + r" \+ CPU 側 " + N + r"（計画 " + N + r"・量子化 " + N + r"・SSD の待ち " + N + r"・専門家 " + N + r"）\s*\+ 下書き " + N + r" \+ ほか " + N + r"．1 窓で " + N + r" トークン（下書きの当たり " + N + r"%）→ " + N + r" tok/s．",
     r"1 window \1 ms = GPU wait \2 + CPU side \3 (plan \4, quantize \5, SSD wait \6, experts \7) + draft \8 + other \9. \10 tokens per window (draft hit \11%) -> \12 tok/s."),
    (r"API: (\S+)   モデル名: (\S+)", r"API: \1   model name: \2"),
    (r"OpenAI 互換: (.+)", r"OpenAI-compatible: \1"),
    (r"Anthropic 互換: (.+)", r"Anthropic-compatible: \1"),
    (r"鍵: なし（何を入れても通る）．送り方は (.+)", r"Key: none (anything is accepted). Send it as \1"),
    (r"鍵: 起動のときに渡した鍵（環境変数 STRATA_API_KEY）．送り方は (.+)", r"Key: the one given at start (environment variable STRATA_API_KEY). Send it as \1"),
    (r"多くのハーネスは環境変数で: (.+)", r"Most harnesses take environment variables: \1"),
    (r"curl の例: (.+)", r"curl example: \1"),
    (r"日本語を curl で送るとき.*", r"Sending Japanese with curl (Windows): put the body in a UTF-8 file and use --data-binary @body.json."),
    (r"速さと品質を依頼ごとに変える: 本文に (.+)", r"Per-request speed/quality: put \1 in the body (4 = speed, 7 = quality, 0 = off; default is the preset at start)"),
    (r"まだ入っていない物があります（モデル: (.+)，足りない共通の部品: (.+)）．", r"Some parts are not installed yet (models: \1; missing shared parts: \2)."),
    (r"手元にモデルがありません", r"No model on this PC"),
    (r"設定が正しくありません: (.+)", r"Invalid setting: \1"),
    (r"この PC では使えません: (.+)", r"This PC is not supported: \1"),
    (r"調べられませんでした: (.+)", r"Could not check this PC: \1"),
    (r"学習した専門家の並びで起きなかったので，それを退けて（(.+)）本家の並びで起こし直します", r"Did not start with the learned expert order; set it aside (\1) and restarting with the default order"),
    (r"（--dry: 起動しません．設定は (.+)）", r"(--dry: not starting. Config: \1)"),
    (r"127\.0\.0\.1 以外で待ち受けるには鍵が要ります.*", r"A key is needed to listen beyond 127.0.0.1 (sync key new, --api-key, or the STRATA_API_KEY environment variable)."),   # 11/27: sync key
    # 11/17 G・F（画面の文．design-GF-1117.md の 4 章）
    (r"メモリの枠を " + N + r" GiB から " + N + r" GiB に下げました。Windows のメモリの上限（コミット）の空きが " + N + r" GiB しかないためです。",
     r"Lowered the memory budget from \1 GiB to \2 GiB: only \3 GiB is left under the Windows commit limit (RAM plus page file)."),
    (r"専門家の " + N + r"% が SSD に残ります。会話が遅くなることがあります。", r"\1% of the experts stay on the SSD. Conversations may be slower."),
    (r"ページファイルを「システム管理」にすると、枠を戻せます。(?:（いまは " + N + r" GiB）)?", r"Setting the page file to 'System managed' lets the budget go back up. (now \1 GiB)"),
    (r"コミットの多いアプリを閉じても戻せます。(.+)。", r"Closing apps that use a lot of commit also helps: \1."),
    (r"会話を預ける場所が取れないため、別の会話から戻ると、最初から読み直します。",   # 11/18 E1
     r"There is no room to keep conversations, so going back from another conversation reads it again from the start."),
    (r"Windows のメモリの上限（コミット）が足りないため、会話を預ける場所を空けて、もう一度起動します。",   # 11/18 E1
     r"The Windows commit limit is short, so starting again with room kept for parked conversations."),
    (r"VRAM が少ないので、予約を " + N + r" MiB にしました。", r"VRAM is small, so the reserve is now \1 MiB."),
    (r"下書きの部品（DMTP-5）が無いので、標準の下書きで起動します。", r"The DMTP-5 drafter is not on this PC, so the standard drafter is used."),   # 12/27
    (r"文脈の長さが前回の (\d+) から (\d+) に変わっています。", r"The context length changed from \1 (last time) to \2."),
    (r"メモリの余裕が少ないので、会話のキャッシュは SSD に置きます。", r"Memory is tight, so the conversation cache is kept on the SSD."),   # 12/27
    (r"設定どおり、会話のキャッシュは SSD に置きます。", r"The conversation cache is kept on the SSD, as set."),   # 12/27
    (r"エンジンの警告: コミットの上限に近づいています。ページファイルを大きくしてください。", r"Engine warning: close to the commit limit. Please enlarge the page file."),
    (r"エンジンの警告: GPU のメモリの空きがありません。VRAM の予約を増やすと安定します。", r"Engine warning: no GPU memory is free. A larger VRAM reserve is more stable."),
    (r"メモリの枠は " + N + r" GiB を頼みましたが、エンジンは " + N + r" GiB しか取れませんでした。", r"Asked for a \1 GiB memory budget, but the engine got only \2 GiB."),
    (r"席が (\d+) 個です。このまま使いますが、遅くなります。", r"Only \1 GPU slots. Using it as is; it will be slow."),
    (r"(遅い起動（GPU の席 \S+ 個）|起動に失敗)（(\d+)/(\d+)）。(もう一度やり直します。|GPU のメモリが空くのを待ちます。)",
     r"\1 (\2/\3). \4"),
    (r"GPU のメモリの空きは " + N + r" MiB です（" + N + r" 秒待ちました）。", r"GPU memory free: \1 MiB (waited \2 s)."),
    (r"GPU のメモリの空きは調べられませんでした。", r"Could not read the GPU memory free."),
    (r"設定を少し緩めて、もう一度起動します。(.*)", r"Loosening the settings a little and starting again. \1"),
    (r"(\d+) 回やっても起動できませんでした。試した内容: (.+)。", r"Could not start after \1 tries. Tried: \2."),
    # wintune の勧め
    (r"RAM が 32 GB 以下: 会話の画面は.*", r"RAM is 32 GB or less: open the chat page from a phone or tablet. A browser on this PC uses 1-3 GiB of RAM, and drawing on the same GPU slows decode."),
    (r"閉じると RAM が戻るもの: (.+)", r"Closing these gives RAM back: \1"),
    (r"ページファイルがモデルと同じ SSD にある.*", r"The page file is on the same SSD as the model: when RAM runs short, model reads and paging fight for that SSD."),
    (r"画面をこの GPU が映している.*?VRAM の予約は ([\d,]+) MiB.*", r"This GPU also drives the display: VRAM reserve is \1 MiB, and browser drawing uses the same GPU as decode."),
    (r"内蔵 GPU がある: .*", r"An integrated GPU exists: plug the monitor into the motherboard to free 0.5-1 GiB of VRAM and stop drawing from competing with decode."),
    (r"PCIe の幅が x(\d+): .*", r"PCIe width is x\1: the path for the GPU to read RAM experts is narrow (the automatic split sends more work to the CPU)."),
    (r"いまページの読み込みが毎秒 (\d+) 回ある.*", r"Page reads are \1 per second now (quiet is about 10): wait until it settles before starting or measuring."),
    (r"モデルの置き場が HDD: .*", r"The model folder is on an HDD: experts read from the disk make it slow. Putting the model on an SSD makes it faster."),
    # API の鍵と LAN（11/27 エンジン 3．apikey.py・sync_launch.py）
    (r"127\.0\.0\.1 以外で待ち受けるには鍵が要ります（sync key new，--api-key か 環境変数 STRATA_API_KEY）．",
     r"A key is needed to listen beyond 127.0.0.1 (sync key new, --api-key, or the STRATA_API_KEY environment variable)."),
    (r"LAN に開くので API の鍵を作りました（sync key show で見られます．ほかの機器の Authorization: Bearer <鍵> に入れます）",
     r"The API is opened to the LAN, so an API key was made (see it with sync key show; other devices send it as Authorization: Bearer <key>)."),
    (r"Windows のファイアウォールが尋ねたら，プライベート ネットワークだけを許可してください（番号 (\d+)）",
     r"If the Windows firewall asks, allow private networks only (port \1)."),
    (r"（dry: 起動のときに API の鍵を作ります）", r"(dry: an API key will be made at the start)"),
    (r"ほかのアプリと一緒に使う設定です。RAM を (\S+) GiB 残し、CPU と GPU を譲ります。",
     r"Set to share the PC with other apps: \1 GiB of RAM is left to them, and the CPU and GPU give way to them."),
    (r"鍵: あり（置き場）", r"Key: set (stored)"),
    (r"鍵: あり（環境変数 STRATA_API_KEY）", r"Key: set (STRATA_API_KEY)"),
    (r"鍵: なし", r"Key: none"),
    (r"（この鍵は，ほかの機器の Authorization: Bearer <鍵> に入れます．次の起動から効きます）",
     r"(Other devices send this key as Authorization: Bearer <key>. It takes effect from the next start.)"),
    (r"鍵を入れました（次の起動から効きます）", r"The key is set (it takes effect from the next start)."),
    (r"鍵を入れられませんでした: 鍵は空白なしの 16 文字以上", r"The key could not be set: a key is 16 or more characters without spaces"),
    (r"鍵はありません", r"There is no key."),
    (r"鍵を消しました", r"The key was removed."),
    (r"鍵はありませんでした", r"There was no key."),
    (r"使い方: sync key status\|new\|set\|show\|clear", r"Usage: sync key status|new|set|show|clear"),
    # sync_ctx.py（11/27 エンジン 3）
    (r"(\s*)（dsh の要約の始まりを合わせられませんでした．dsh の既定のまま起こします）", r"\1(dsh's compaction threshold could not be fitted to the context; dsh starts with its defaults)"),
    (r"(\s*)（dsh の要約の部品（(\S+?)）を読み込めなかったので，dsh の元の要約で起こします: (.*)）",
     r"\1(dsh's compaction component (\2) could not be loaded, so dsh starts with its own compaction: \3)"),
    # sync.py
    (r"止まっています（sync up で起こす）", r"Stopped (start with: sync up)"),
    # 0.2.1 #5: the three long-context refusals (the start's lines and sync status)
    (r"長い文脈（100 万トークン）は Melc-L(?:・Balt)? だけです。このモデルは普通の長さで起動します。", r"Long context (1M tokens) is for Melc-L / Balt only. This model starts with the normal length."),
    (r"長い文脈（100 万トークン）には RAM が (\d+) GB 以上要ります（この PC は ([\d.]+) GB）。普通の長さで起動します。",
     r"Long context (1M tokens) needs \1 GB of RAM or more (this PC has \2 GB). It starts with the normal length."),
    (r"長い文脈（100 万トークン）に要る RAM と VRAM を取れないので、普通の長さで起動します。", r"Not enough RAM and VRAM for long context (1M tokens), so it starts with the normal length."),
    (r"止まっています: エンジンが落ちました（窓口 (\S+) は動いています．次の頼みで起き直さない時は sync down と sync up で起こし直す）",
     r"Stopped: the engine ended (the server at \1 is up; if the next request does not start it again, run sync down and sync up)"),   # 0.2.1 #3
    (r"動いています: (\S+)  モデル (\S+)  画像 (可|不可)  鍵 (あり|なし)", r"Running: \1  model \2  images \3  key \4"),
    (r"エンジンを止めました．", r"Engine stopped."),
    (r"エンジンを止められませんでした（(.+)）", r"Could not stop the engine (\1)"),
    (r"止めました: (.+)", r"Stopped: \1"),
    (r"止めた dsh はありません（自分で起こした物が無い）", r"No dsh to stop (none was started by this tool)"),
    (r"止まっています．先に sync up --api-only（または sync up）", r"Stopped. Run sync up --api-only (or sync up) first."),
    (r"（空行か Ctrl-C で終わり）", r"(An empty line or Ctrl-C ends)"),
    (r"（いまは止まっています．sync up --api-only で API だけ起こせます）", r"(Stopped now. sync up --api-only starts just the API.)"),
    (r"Python（openai の部品）の例:", r"Python (openai package) example:"),
    (r"勧める pack: (.+)", r"Recommended model: \1"),
    (r"RAM (\S+) GiB（空き (\S+) GiB）／GPU (.+)（VRAM の空き (\S+) MiB，画面 (.+)）", r"RAM \1 GiB (\2 GiB free) / GPU \3 (VRAM free \4 MiB, display \5)"),
    # 0.2.1 #16 (the author's decision 12/13 20:27 through the manager: add a GPU-unknown line): sync doctor's GPU line when the GPU has no name or none was found
    (r"RAM (\S+) GiB（空き (\S+) GiB）／GPU 不明$", r"RAM \1 GiB (\2 GiB free) / GPU unknown"),
    (r"RAM (\S+) GiB（空き (\S+) GiB）／GPU 不明（VRAM (\S+) GiB，空きの見込み (\S+) MiB．Radeon は空きを読めないので見込み）", r"RAM \1 GiB (\2 GiB free) / GPU unknown (VRAM \3 GiB, about \4 MiB free; estimated: a Radeon's free VRAM cannot be read)"),
    (r"RAM (\S+) GiB（空き (\S+) GiB）／GPU 不明（VRAM 不明．Radeon は空きを読めないので見込み）", r"RAM \1 GiB (\2 GiB free) / GPU unknown (VRAM unknown; estimated: a Radeon's free VRAM cannot be read)"),
    (r"RAM (\S+) GiB（空き (\S+) GiB）／GPU (.+?)（VRAM (\S+) GiB，空きの見込み (\S+) MiB．Radeon は空きを読めないので見込み）", r"RAM \1 GiB (\2 GiB free) / GPU \3 (VRAM \4 GiB, about \5 MiB free; estimated: a Radeon's free VRAM cannot be read)"),
    (r"RAM (\S+) GiB（空き (\S+) GiB）／GPU (.+?)（VRAM 不明．Radeon は空きを読めないので見込み）", r"RAM \1 GiB (\2 GiB free) / GPU \3 (VRAM unknown; estimated: a Radeon's free VRAM cannot be read)"),
    (r"(\S+) = (.+)（次の起動から効きます）", r"\1 = \2 (takes effect from the next start)"),
    (r"使い方: sync settings get \[--json\] ／ sync settings set <名前> <値\|auto>", r"Usage: sync settings get [--json] / sync settings set <name> <value|auto>"),
    # 11/23 C4（本人の決定 17:2x の日本語から訳した．訳の文は本人がまだ見ていない）: sync settings get の pcie_mode の行
    # 11/24（本人の決定 9:0x．Linux の Radeon も kernel）: 日本語から「Windows の」を外し，訳も合わせた（訳の文は本人がまだ見ていない）
    (r"(pcie_mode\s+\S+\s+)PCIe の受け渡しの方式 auto（既定）・dma・kernel。auto は Radeon では kernel、ほかの GPU では dma。次の起動から効く",
     r"\1PCIe transfer mode: auto (default), dma or kernel. auto uses kernel on Radeon GPUs and dma on other GPUs. Takes effect from the next start."),
    (r"Sync: Qwen3\.8-Flash-Next をこの PC で動かす（11/15 の試作）", r"Sync: run Qwen3.8-Flash-Next on this PC"),
    (r"1  始める（品質重視．会話の画面まで開く）", r"1  Start (quality; also opens the chat page)"),
    (r"2  始める（速度重視．会話の画面まで開く）", r"2  Start (speed; also opens the chat page)"),
    (r"3  API だけ始める（自分のハーネスをつなぐ人向け）", r"3  Start the API only (for your own harness)"),
    (r"4  止める（エンジンと，自分で起こした dsh）", r"4  Stop (the engine and the dsh this tool started)"),
    (r"5  状態を見る（動いているか・直近の速さ）", r"5  Status (running? recent speed)"),
    (r"6  PC の調べと勧め", r"6  Check this PC and advice"),
    (r"7  コマンドの使い方", r"7  How to use the commands"),
    (r"1〜7 の番号を入れてください．", r"Enter a number from 1 to 7."),
    (r"あなた> ", r"you> "),
    # 11/22 エンジン 3（0.1.5 の候補）: RustXNG の配布元が消えたときの 1 行（sync_home.SEARCH_GONE_SAY．本人の案 B）
    (r"ウェブ検索は現在使用できません（検索部品の配布元が公開停止中のため）。会話は通常どおり使用できます。配布元が復旧すると、次回の起動から自動で使用できるようになります。",
     r"Web search is currently unavailable (the publisher of the search component has stopped distributing it). Chat works as usual. Once the publisher is back, web search will be available again automatically from the next start."),
    # 11/23 エンジン 3（0.1.5 の候補）: P1・P2（Windows の Radeon）の画面の文．本人が確認した日本語から訳した
    (r"メモリの枠を " + N + r" GiB から " + N + r" GiB にします（この PC で GPU から読める固定の上限、約 " + N + r" GiB に合わせます）。(\S+) の専門家の " + N + r"%（" + N + r" GiB）が SSD に残ります。",
     r"Memory budget \1 GiB -> \2 GiB (to this PC's limit for memory pinned for the GPU, about \3 GiB). \5% (\6 GiB) of \4's experts stay on the SSD."),
    (r"メモリの枠を " + N + r" GiB から " + N + r" GiB にします（この PC で GPU から読める固定の上限、約 " + N + r" GiB に合わせます）。",
     r"Memory budget \1 GiB -> \2 GiB (to this PC's limit for memory pinned for the GPU, about \3 GiB)."),
    (r"前の起動で GPU から読める固定が足りなかったので、固定の上限を " + N + r" GiB にします。",
     r"The last start ran out of memory pinned for the GPU, so the pinned limit is \1 GiB."),
    (r"エンジンが起きませんでした。前のエンジン（" + S + r"）がまだ GPU（" + S + r"）のメモリを約 " + N + r" GiB 持っていて、空きが約 " + N + r" GiB です（エンジンには約 " + N + r" GiB 要ります）。そのアプリを閉じてから、もう一度起動してください。",
     r"The engine did not start. The previous engine (\1) still holds about \3 GiB of GPU memory on \2; about \4 GiB is free (the engine needs about \5 GiB). Close it and start again."),
    (r"エンジンが起きませんでした。" + S + r"が GPU（" + S + r"）のメモリを使っていて、空きが約 " + N + r" GiB です（エンジンには約 " + N + r" GiB 要ります）。そのアプリを閉じてから、もう一度起動してください。",
     r"The engine did not start. \1 is using GPU memory on \2; about \3 GiB is free (the engine needs about \4 GiB). Close that app and start again."),
    (r"前のエンジン（" + S + r"）がまだ GPU（" + S + r"）のメモリを約 " + N + r" GiB 持っていて、空きが約 " + N + r" GiB です（エンジンには約 " + N + r" GiB 要ります）。起動に失敗したり遅くなったりした場合は、そのアプリを閉じてから、もう一度起動してください。",
     r"The previous engine (\1) still holds about \3 GiB of GPU memory on \2; about \4 GiB is free (the engine needs about \5 GiB). If the start fails or is slow, close it and start again."),
    (r"前のエンジン（" + S + r"）がまだ GPU（" + S + r"）のメモリを約 " + N + r" GiB 持っていて、空きが約 " + N + r" GiB です（エンジンには約 " + N + r" GiB 要ります）。そのアプリを閉じてから、もう一度起動してください。",
     r"The previous engine (\1) still holds about \3 GiB of GPU memory on \2; about \4 GiB is free (the engine needs about \5 GiB). Close it and start again."),
    (S + r"が GPU（" + S + r"）のメモリを使っていて、空きが約 " + N + r" GiB です（エンジンには約 " + N + r" GiB 要ります）。起動に失敗したり遅くなったりした場合は、そのアプリを閉じてから、もう一度起動してください。",
     r"\1 is using GPU memory on \2; about \3 GiB is free (the engine needs about \4 GiB). If the start fails or is slow, close that app and start again."),
    (S + r"が GPU（" + S + r"）のメモリを使っていて、空きが約 " + N + r" GiB です（エンジンには約 " + N + r" GiB 要ります）。そのアプリを閉じてから、もう一度起動してください。",
     r"\1 is using GPU memory on \2; about \3 GiB is free (the engine needs about \4 GiB). Close that app and start again."),
    # 11/26 夜 エンジン 3（0.2.0 の候補）: 部品の更新（models_patch・sync_launch）の起動の時の文．日本語は strata-desktop の直し案（仮．
    # 11/26 21:2x 本人の直しで決まった）．英語はその日本語から訳した
    (r"部品の更新が途中で止まっていました。手元の分で直します…", r"The parts update had stopped halfway. Fixing it from the files on this PC..."),
    (r"部品の更新を終えました。", r"The parts update is finished."),
    (r"部品を更新の前に戻しました。", r"The part is back to the one before the update."),
    (r"部品の更新を直せませんでした：" + S, r"Could not fix the parts update: \1"),
    (r"ダウンロードした部品を適用しています（" + N + r" GiB）…", r"Applying the downloaded part (\1 GiB)..."),
    (r"部品を適用しました。", r"The part is applied."),
    (r"部品を適用できませんでした。今の部品のまま起動します：" + S, r"Could not apply the part. Starting with the current part: \1"),
    (r"部品の更新があります（" + S + r"）。sync models update で適用できます。", r"A parts update is available (\1). Apply it with sync models update."),
    (r"アプリの更新の続きで、部品の差分（" + N + r" GiB）を裏でダウンロードしています。会話はそのまま使用できます。次の起動から適用します。",
     r"Continuing the app update: downloading the parts update (\1 GiB) in the background. Chat can be used as usual. It is applied from the next start."),
    (r"部品の更新を始められませんでした。今の部品のまま使用できます：" + S, r"Could not start the parts update. The current parts can still be used: \1"),
    (r"部品の更新が途中で止まっていて、直せませんでした。共通の部品をダウンロードし直してください。",
     r"The parts update stopped halfway and could not be fixed. Download the shared part again."),
    (r"部品の更新を確かめられませんでした。起動は続けます：" + S, r"Could not check the parts update. The start goes on: \1"),
    # 12/09（draft-cli-settings-1207 P7・draft-guard-cc-1208）: cli_settings の not_applied_text と guard_config の文．英文は HELP_EN の言い方
    (r"この起動だけの旗: (.+)", r"Flags for this start only, not applied (a running engine or session relay keeps its own: sync down --engine / --dsh, then sync up again; --api-only starts no relay): \1"),
    (r"このエンジンは言語混在防止を持っていないので、その設定は効きません。", r"This engine has no script guard, so that setting has no effect."),
]
PHRASES = [(r"Windows の核のページが RAM から外れかけた", "Windows kernel pages were starting to leave RAM"),     # 0.2.2 段 2 の安全版の止めた訳（上の RULES の \1）
           (r"20 秒で終わらなかった", "it did not finish in 20 s"), (r"見張りが読めなくなった", "its watch could no longer be read"),
           (r"遅い起動（GPU の席 (\S+) 個）", r"Slow start (\1 GPU slots)"), (r"起動に失敗", "Start failed"), (r"もう一度やり直します。", "Trying again."),
           (r"GPU のメモリが空くのを待ちます。", "Waiting for GPU memory to free up."), (r"VRAM の予約を (\d+) MiB から (\d+) MiB に", r"VRAM reserve \1 MiB -> \2 MiB"),
           # 11/23 P1（汎用の行より前）．文の頭（「. 」の後＝やり直しの行の 2 文目）は大文字
           (r"\. メモリの枠を ([\d.]+) GiB から ([\d.]+) GiB に（この PC で GPU から読める固定の上限、約 ([\d.]+) GiB に合わせます）",
            r". Memory budget \1 GiB -> \2 GiB (pinned limit about \3 GiB)"),
           (r"メモリの枠を ([\d.]+) GiB から ([\d.]+) GiB に（この PC で GPU から読める固定の上限、約 ([\d.]+) GiB に合わせます）",
            r"memory budget \1 GiB -> \2 GiB (pinned limit about \3 GiB)"),
           (r"\. GPU から読める固定を ([\d.]+) GiB から ([\d.]+) GiB に", r". Pinned limit \1 GiB -> \2 GiB"),
           (r"GPU から読める固定を ([\d.]+) GiB から ([\d.]+) GiB に", r"pinned limit \1 GiB -> \2 GiB"),
           (r"（約 ([\d.]+) GiB）", r" (about \1 GiB)"),
           (r"^ほかのアプリ", "Another app"), (r"\. ほかのアプリ", ". Another app"), (r"ほかのアプリ", "another app"),   # P2 の「ほかのアプリが GPU（…）」
           (r"メモリの枠を ([\d.]+) GiB から ([\d.]+) GiB に", r"memory budget \1 GiB -> \2 GiB"), (r"設定は同じです。", "Same settings."),
           (r"(\d+) 回目 ", r"try \1: "), (r"同じ設定", "same settings"), (r"、", ", "), (r" ０ ", " "), (r" ／ ", "; "), (r"。$", "."), (r"<鍵>", "<key>"), (r" か ", " or "), (r"（stream 可）", " (streaming OK)"), (r"，(POST|GET) ", r", \1 "),
           (r"（Anthropic 形式なら (.+?)）", r" (for the Anthropic format: \1)"), (r"別／なし", "another GPU or none"), (r"この GPU", "this GPU")]
_PHR = [(re.compile(a), b) for a, b in PHRASES]
_RULES = [(re.compile(p + r"\Z", re.S), e) for p, e in RULES]
_JA = re.compile(r"[　-ヿ㐀-鿿＀-￯]")
_LEAD = re.compile(r"^(\s*(?:[・！×]\s*)?)(.*?)(\s*)$", re.S)
_BULLET = {"・": "* ", "！": "! ", "×": "x "}


def tr(s):
    """英語にする．日本語を含まない行・日本語の画面のときはそのまま返す（複数行は 1 行ずつ）"""
    if not isinstance(s, str) or not _JA.search(s):
        return s
    if "\n" in s.rstrip("\n"):
        return "\n".join(tr(x) for x in s.split("\n"))
    m = _LEAD.match(s)
    lead, body, tail = m.group(1), m.group(2), m.group(3)
    lead = re.sub(r"[・！×]\s*", lambda x: _BULLET[x.group(0)[0]], lead)
    for rx, en in _RULES:
        mm = rx.match(body)
        if mm:
            out = mm.expand(en)
            for pr, rep in _PHR:
                out = pr.sub(rep, out)
            if _JA.search(out):          # 取った部分に日本語（アプリの説明など）が残るとき: 日本語の（）を落とし，まだ残れば残りの日本語を落とす
                out = re.sub(r"\s*（[^）]*）", "", out)
                out = re.sub(r"\s+", " ", _JA.sub("", out)).strip()
            return lead + out + tail
    # 表に無い行: 日本語の部分を落とし，ASCII の部分（コマンド・数字・パス）だけ残す
    skel = re.sub(r"\s+", " ", _JA.sub(" ", body)).strip(" .,;:()")
    if re.search(r"[A-Za-z0-9]{3,}", skel):
        return lead + "[ja only] " + skel + tail
    return lead + "[message in Japanese; set SYNC_LANG=ja on a terminal that can show it]" + tail


def t(s):
    """say・print の入口．日本語の画面なら何もしない"""
    return tr(s) if use_en() else s
