<#
Sync-Strata の配布物の本体．setup.cmd・update.cmd・uninstall.cmd から呼ばれ，同じ「調べて足りない物だけ入れる」処理を共有する．

  setup     : 版の一覧（manifest.json）の部品を 1 つずつ調べ，無い物・古い物・壊れた物だけ入れる．
              アイコン（デスクトップとスタートメニュー）を作り，モデルの置き場を探して SYNC_HOME の settings.json に書く．
  update    : 置き場（-Source，無ければ settings.json の update_feed，無ければ一覧の update_feed）の新しい一覧を見て，
              変わった部品だけ落として入れ替える．入れ替える前の版を 1 つ残す．モデルと SYNC_HOME には触れない．
  rollback  : 直前の update で入れ替えた部品を，残してある 1 つ前の版に戻す．
  uninstall : アプリと作ったアイコンを消す．モデルと SYNC_HOME は聞いてから（既定は残す）．
  status    : 入っている部品と版を出す．
  engines   : GPU 別のエンジンの部品を，名前を指して入れる（-Engines <部品の名前>,…）．エンジンはモデルを取る時に入れる
              （起動の道具の sync engines が呼ぶ）．置き場（-Source）の既定は，入れた版の一覧の写し（state\manifest.json）．zip は
              state\download に在ればそれを使い（大きさと sha256 は一覧と照らす），無ければこの版の置き場から取る．アプリは動いたままでよい．
              -Remove を付けると，指した GPU 別のエンジンの部品を消す（その部品の exe が動いていれば消さない．共通の部分 engine は消さない）．
              -MoveTo <フォルダー> を付けると，GPU 別のエンジンの部品の置き場をそこに移す（12/19 P3b．起動の道具の sync engines move と，
              データの置き場の移動が呼ぶ．入れ先の app を指すと入れ先に戻す．エンジンが動いていれば移さない＝7）．

置き場は 3 つ: アプリ（-AppDir．更新で入れ替える）／モデル（settings.json の models_dir．落とし直さない）／
利用者の物（SYNC_HOME．設定と会話．update と rollback は触らない）．
管理者の権限は使わない（PATH・レジストリ・Program Files に触れない）．何度流しても同じ結果になる．
終了コード: 0 済んだ（何もすることが無かったも含む），5 断った（sha256 の不一致・一覧の誤り），6 失敗（前の版のまま），7 動いているので入れ替えない，
            8 一部だけ入れ替えた（update で GPU を調べられず，GPU 別のエンジンは前の版．ほかの部品は新しい．もう一度 update を流す．12/04）．
            9 ほかの配布の道具（setup・update・rollback・uninstall・engines）が同じ入れ先で流れている（何もしていない．12/19）．
#>
param(
    [Parameter(Position = 0)][ValidateSet('setup', 'update', 'rollback', 'uninstall', 'status', 'engines')][string]$Command = 'setup',
    [string]$Source,        # 版の一覧の置き場（フォルダーか http(s) の URL）
    [string]$AppDir,        # アプリを入れる先（既定 %LOCALAPPDATA%\Programs\SyncStrata）
    [string]$SyncHome,      # 利用者の物の置き場（既定 $env:SYNC_HOME，無ければ %LOCALAPPDATA%\SyncStrata）
    [string]$ModelsDir,     # モデルの置き場を利用者が指す（setup だけ）
    [string]$Engines,       # engines: 入れる GPU 別のエンジンの部品の名前（, 区切り．例 engine-cuda13-q4_lite）
    [switch]$Remove,        # engines: 入れずに，指した GPU 別のエンジンの部品を消す（12/19 P2b）
    [string]$MoveTo,        # engines: GPU 別のエンジンの部品の置き場を，このフォルダーに移す（12/19 P3b．記録 state.json の engines_dir）
    [string]$ShortcutDir,   # 試し用: アイコンをデスクトップとスタートメニューではなく，このフォルダーの下に作る
    [switch]$NoShortcuts,   # アイコンを作らない
    [switch]$NoPath,        # ユーザー PATH へ app\launcher を登録しない（試し用など）
    [switch]$NoModelSearch, # モデルの置き場を探さない
    [switch]$Full,          # 入っている部品の全ファイルの sha256 を計り直す（既定は大きさか時刻が変わった物だけ）
    [switch]$Force,         # 12/13 #17 から使わない（戻した版も入れるのが既定．前の版の更新の道具が渡すので受ける）
    [switch]$Yes,           # uninstall で聞かない（-RemoveData が無ければモデルと SYNC_HOME は残す）
    [switch]$RemoveData,    # uninstall でモデルと SYNC_HOME も消す
    [string]$Report         # 結果を JSON でこのファイルに書く（試し用）
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'     # PowerShell 5.1 の進み具合の表示は Invoke-WebRequest をとても遅くする
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Utf8 = New-Object Text.UTF8Encoding $false   # 書くファイルは BOM なしの UTF-8（Python の json.load が BOM で止まるため）
$Clock = [Diagnostics.Stopwatch]::StartNew()
$Sha = [Security.Cryptography.SHA256]::Create()
$Results = New-Object Collections.ArrayList    # 最後に 1 行ずつ出す結果
$Comps = New-Object Collections.ArrayList      # -Report 用の部品ごとの数字

# ---------------------------------------------------------------- 置き場
if (-not $AppDir) { $AppDir = if ($env:SYNC_APP_DIR) { $env:SYNC_APP_DIR } else { Join-Path $env:LOCALAPPDATA 'Programs\SyncStrata' } }
$AppDir = [IO.Path]::GetFullPath($AppDir).TrimEnd('\')
if (-not $SyncHome) { $SyncHome = if ($env:SYNC_HOME) { $env:SYNC_HOME } else { Join-Path $env:LOCALAPPDATA 'SyncStrata' } }
$SyncHome = [IO.Path]::GetFullPath($SyncHome).TrimEnd('\')
$AppBin = Join-Path $AppDir 'app'              # 部品ごとに app\<id>\
$PrevDir = Join-Path $AppBin '.prev'           # 入れ替える前の版（部品ごとに 1 つ）
$StageDir = Join-Path $AppBin '.stage'         # 展開と確かめの作業場（確かめてから名前を変えて入れる）
$StateDir = Join-Path $AppDir 'state'
$StatePath = Join-Path $StateDir 'state.json'
$SettingsPath = Join-Path $SyncHome 'settings.json'

function Say([string]$s) { Write-Host $s }
function Add-Result([string]$tag, [string]$what) { [void]$Results.Add(('  [{0}] {1}' -f $tag, $what)) }
function Read-JsonFile([string]$p) { [IO.File]::ReadAllText($p, [Text.Encoding]::UTF8) | ConvertFrom-Json }
function Write-JsonFile($obj, [string]$p) {
    $d = Split-Path -Parent $p
    if (-not (Test-Path -LiteralPath $d)) { New-Item -ItemType Directory -Force $d | Out-Null }
    [IO.File]::WriteAllText("$p.tmp", ($obj | ConvertTo-Json -Depth 30), $Utf8)
    # p3b-i-d: 読み手（起動の道具の別の命令など）が今ちょうど $p を開いていると，置き換えは断られる（Python の open は「消してよい」の共有を
    # 付けない）．読みは一瞬なので，0.1 秒おきに 50 回まで（合わせて約 5 秒）やり直す．尽きたらそのまま上げる（この流れの「失敗」になる）
    for ($i = 0; ; $i++) {
        try { Move-Item -LiteralPath "$p.tmp" $p -Force -ErrorAction Stop; break } catch { if ($i -ge 49) { throw }; Start-Sleep -Milliseconds 100 }
    }
}
function Get-Sha256([string]$p) {
    $fs = [IO.File]::OpenRead($p)
    try { return ([BitConverter]::ToString($Sha.ComputeHash($fs))).Replace('-', '').ToLowerInvariant() } finally { $fs.Dispose() }
}
function Test-SafeRemoveDir([string]$p) {
    # APP-P1-11: Mirror sync_uninstall.py:is_unsafe_dir() so uninstall -RemoveData never deletes relative 'auto', drive roots, or user/system roots.
    if (-not $p) { return $false }
    $t = $p.Trim()
    if (-not $t -or $t -ieq 'auto') { return $false }
    if (-not [IO.Path]::IsPathRooted($t)) { return $false }
    try { $ap = [IO.Path]::GetFullPath($t).TrimEnd('\', '/') } catch { return $false }
    if (-not $ap -or $ap -match '^[A-Za-z]:$') { return $false }
    $deny = New-Object Collections.Generic.List[string]
    foreach ($ev in @($env:USERPROFILE, $env:LOCALAPPDATA, $env:APPDATA, $env:PROGRAMFILES, ${env:ProgramFiles(x86)}, $env:WINDIR, $env:SystemRoot, $env:TEMP, $env:TMP)) {
        if ($ev) {
            try { $deny.Add([IO.Path]::GetFullPath($ev).TrimEnd('\', '/')) } catch { }
        }
    }
    if ($env:USERPROFILE) {
        foreach ($sub in @('Desktop', 'Documents', 'Downloads')) {
            try { $deny.Add([IO.Path]::GetFullPath((Join-Path $env:USERPROFILE $sub)).TrimEnd('\', '/')) } catch { }
        }
    }
    foreach ($d0 in $deny) {
        if ($ap -ieq $d0) { return $false }
    }
    $parts = @($ap.Replace('/', '\').Split('\') | Where-Object { $_ })
    if ($parts.Count -le 2 -and $parts[0] -match '^[A-Za-z]:$') {
        if ($parts.Count -eq 1) { return $false }
        if ($parts[1] -iin @('users', 'windows', 'program files', 'program files (x86)', 'programdata')) { return $false }
    }
    return $true
}
function Remove-Tree([string]$p) {
    # Remove-Item -Recurse は数万ファイルで遅いので rmdir を使う（node_modules で 10 倍以上違う）
    if (Test-Path -LiteralPath $p) { cmd.exe /c "rmdir /s /q `"$p`"" | Out-Null }
    if (Test-Path -LiteralPath $p) { throw "消せなかった（使われているファイルがある）: $p" }
}
function Remove-StageDir {
    # 12/01: 終わりの片づけ．ほかの処理がまだつかんでいて消せなくても，記録（state.json）は書く（前はここで止まり，入れた部品が
    # 記録に載らなかった）．残った .stage は，次の流れで消える
    try { Remove-Tree $StageDir } catch { Say "   （.stage を消せなかった．次の流れで消える: $($_.Exception.Message)）" }
    if ($script:EnginesDir) { try { Clear-EngineStage $script:EnginesDir } catch { Say "   （エンジンの置き場の .stage を消せなかった．次の流れで消える: $($_.Exception.Message)）" } }     # P3b（この道具の物だけ）
}
function Get-Prop($o, [string]$name, $default = $null) {
    if ($null -ne $o -and $o.PSObject.Properties[$name]) { return $o.$name } else { return $default }
}
function Set-Prop($o, [string]$name, $value) { $o | Add-Member -Force -NotePropertyName $name -NotePropertyValue $value }
function Fmt-MB([double]$b) { return ('{0:N0} MB' -f ($b / 1MB)) }

# 版の比べ (SemVer 2.0.0 準拠．update_core.py の ver_key / is_older と 1:1 一致):
#   - '+build' は比較前に落とす
#   - 最初の '-' より前を core（'.' 区切り），後ろを prerelease（'.'・'-' 区切り）に分ける
#   - prerelease は常に同じ core の正式版より古い (0.3.0-beta.5.5 < 0.3.0-fitq < 0.3.0 < 0.3.0.1)
#   - 数字のみの識別子は数値比較，非数値より低い優先度（ordinal 比較）
function Split-SemVer([string]$v) {
    $s = if ($null -eq $v) { '' } else { $v.Trim() }
    $plus = $s.IndexOf('+')
    if ($plus -ge 0) { $s = $s.Substring(0, $plus) }
    if (-not $s) { return [pscustomobject]@{ core = @(); isRelease = 1; pre = @() } }
    $dash = $s.IndexOf('-')
    if ($dash -ge 0) {
        $coreStr = $s.Substring(0, $dash)
        $preStr = $s.Substring($dash + 1)
    } else {
        $coreStr = $s
        $preStr = ''
    }
    $core = @($coreStr -split '\.' | Where-Object { $_ -ne '' })
    if (-not $preStr) { return [pscustomobject]@{ core = $core; isRelease = 1; pre = @() } }
    $pre = @($preStr -split '[.\-]' | Where-Object { $_ -ne '' })
    return [pscustomobject]@{ core = $core; isRelease = 0; pre = $pre }
}
function Compare-VerParts([object[]]$pa, [object[]]$pb) {
    $n = [Math]::Min($pa.Count, $pb.Count)
    for ($i = 0; $i -lt $n; $i++) {
        $x = [string]$pa[$i]; $y = [string]$pb[$i]
        if ($x -ceq $y) { continue }
        $isNumX = ($x -match '^\d+$')
        $isNumY = ($y -match '^\d+$')
        if ($isNumX -and $isNumY) {
            $nx = [int64]0; $ny = [int64]0
            if ([int64]::TryParse($x, [ref]$nx) -and [int64]::TryParse($y, [ref]$ny)) {
                if ($nx -ne $ny) { return [Math]::Sign($nx - $ny) }
                continue
            }
            $bx = $x.TrimStart('0'); $by = $y.TrimStart('0')
            if ($bx.Length -ne $by.Length) { return [Math]::Sign($bx.Length - $by.Length) }
            $c = [string]::CompareOrdinal($bx, $by)
            if ($c -ne 0) { return [Math]::Sign($c) }
            continue
        }
        if ($isNumX -and -not $isNumY) { return -1 }
        if (-not $isNumX -and $isNumY) { return 1 }
        return [Math]::Sign([string]::CompareOrdinal($x, $y))
    }
    return [Math]::Sign($pa.Count - $pb.Count)
}
function Compare-Version([string]$a, [string]$b) {
    $va = Split-SemVer $a
    $vb = Split-SemVer $b
    $c = Compare-VerParts $va.core $vb.core
    if ($c -ne 0) { return $c }
    if ($va.isRelease -ne $vb.isRelease) { return [Math]::Sign($va.isRelease - $vb.isRelease) }
    return (Compare-VerParts $va.pre $vb.pre)
}
function Test-IsOlderVersion([string]$newVer, [string]$curVer) {
    $nv = if ($null -eq $newVer) { '' } else { $newVer.Trim() }
    $cv = if ($null -eq $curVer) { '' } else { $curVer.Trim() }
    if (-not ($nv -match '^\d') -or -not ($cv -match '^\d')) { return $false }
    return ((Compare-Version $nv $cv) -lt 0)
}

# ---------------------------------------------------------------- 記録（state.json）
function Read-State {
    if (Test-Path -LiteralPath $StatePath) {
        try {
            $s = Read-JsonFile $StatePath
            if ((Get-Prop $s 'product') -eq 'sync-strata') {
                foreach ($k in 'components', 'prev', 'skip') { if ($null -eq (Get-Prop $s $k)) { Set-Prop $s $k ([pscustomobject]@{}) } }
                foreach ($k in 'last_update', 'release', 'feed') { if (-not $s.PSObject.Properties[$k]) { Set-Prop $s $k $null } }
                if ($null -eq (Get-Prop $s 'shortcuts')) { Set-Prop $s 'shortcuts' @() }
                return $s
            }
        } catch { }
    }
    return [pscustomobject]@{ product = 'sync-strata'; schema = 1; release = ''; components = [pscustomobject]@{}; prev = [pscustomobject]@{};
        last_update = $null; skip = [pscustomobject]@{}; shortcuts = @(); feed = ''
    }
}
$State = Read-State

# ---------------------------------------------------------------- エンジンの置き場（12/19 エンジン 3．0.3.0 P3b．本人 12/19 10:33・10:52）
# GPU 別のエンジンの部品（engine-<…>．一覧で variant のある物）は，入れ先の app の外にも置ける．置き場は記録 state.json の engines_dir
# （無い＝入れ先の app．0.2.x から上げた PC は何も動かない）．書くのはこの道具だけ・鍵の中だけ．前の版の控え（.prev）と作業場（.stage）も，
# エンジンの分はその置き場の下に置く（名前の付け替えが同じドライブの中で済む）．engines_move は「移している最中」の印（Move-Engines）．
# 決めた紙: design-0300\move-engines-lock-order-e3.md（v2）の 3 節・7 節
$script:EnginesDir = ''
$script:CommonIds = $null
function Get-CommonIds {      # 入れた版の一覧の写しで「GPU の種類の無い部品」として載っている名前（名前の形だけでは見分けられない共通の部品）
    if ($null -eq $script:CommonIds) {
        $script:CommonIds = @()
        $mp = Join-Path $StateDir 'manifest.json'
        if (Test-Path -LiteralPath $mp) {
            try { $script:CommonIds = @((Read-JsonFile $mp).components | Where-Object { -not [string](Get-Prop $_ 'variant' '') } | ForEach-Object { [string]$_.id }) } catch { $script:CommonIds = @() }
        }
    }
    return $script:CommonIds
}
function Test-EnginePart([string]$id) { return ($id -match '^engine-[A-Za-z0-9._-]+$' -and @(Get-CommonIds) -notcontains $id) }
function Get-EnginesBin { if ($script:EnginesDir) { return $script:EnginesDir } else { return $AppBin } }
function Get-PartBin([string]$id) { if (Test-EnginePart $id) { return (Get-EnginesBin) } else { return $AppBin } }
function Get-PartDir([string]$id) { return (Join-Path (Get-PartBin $id) $id) }
function Get-PartPrev([string]$id) { return (Join-Path (Join-Path (Get-PartBin $id) '.prev') $id) }
function Get-PartStage([string]$id) { return (Join-Path (Get-PartBin $id) '.stage') }
function Read-EnginesDir {
    $d = [string](Get-Prop $State 'engines_dir' '')
    if ($d) { try { $d = [IO.Path]::GetFullPath($d).TrimEnd('\') } catch { $d = '' } }
    if ($d -and $d -ieq $AppBin) { $d = '' }
    $script:EnginesDir = $d
    $script:CommonIds = $null
}
Read-EnginesDir
# その置き場にあるエンジンの部品のフォルダー（今の版と .prev の前の版）．rel は置き場からの道のり
function Get-EngineDirs([string]$bin) {
    $out = New-Object Collections.ArrayList
    foreach ($d in @(Get-ChildItem -LiteralPath $bin -Directory -Force -ErrorAction SilentlyContinue | Where-Object { Test-EnginePart $_.Name })) { [void]$out.Add([pscustomobject]@{ rel = $d.Name; id = $d.Name; prev = $false }) }
    foreach ($d in @(Get-ChildItem -LiteralPath (Join-Path $bin '.prev') -Directory -Force -ErrorAction SilentlyContinue | Where-Object { Test-EnginePart $_.Name })) { [void]$out.Add([pscustomobject]@{ rel = ('.prev\' + $d.Name); id = $d.Name; prev = $true }) }
    return @($out)
}
function Get-TreeBytes([string]$dir) {
    if (-not (Test-Path -LiteralPath $dir)) { return [int64]0 }
    return [int64](@(Get-ChildItem -LiteralPath $dir -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum)
}
function Remove-IfEmpty([string]$dir) {
    try { if ((Test-Path -LiteralPath $dir) -and -not @(Get-ChildItem -LiteralPath $dir -Force).Count) { Remove-Item -LiteralPath $dir -Force } } catch { }
}
function Get-MoveStage([string]$to, [string]$rel) { return (Join-Path (Join-Path $to '.stage') ('move-' + ($rel -replace '\\', '+'))) }
# 別のドライブへ 1 つ写して確かめる．元が「そろっている」部品は，写しも全ファイルの sha256 を部品の一覧（_pkg\files.tsv）と照らす．元が壊れている
# 部品（直すのは engines の入れ直し）は，壊れたまま移す: ファイルの数と大きさの合計だけ照らす
function Copy-EnginePart([string]$src, [string]$stage) {
    Remove-Tree $stage
    New-Item -ItemType Directory -Force $stage | Out-Null
    & "$env:SystemRoot\System32\Robocopy.exe" $src $stage /E /COPY:DAT /DCOPY:T /R:2 /W:1 /XJ /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw ('写せなかった（robocopy {0}）: {1}' -f $LASTEXITCODE, $src) }
    $a = Test-Component $src '' $true
    if ($a.state -eq 'ok') {
        $b = Test-Component $stage '' $true
        if ($b.state -ne 'ok' -or $b.files_sha256 -ne $a.files_sha256) { throw ('写しが元と合わない（{0}．違うファイル {1}）: {2}' -f $b.state, $b.bad.Count, $src) }
    } else {
        $fa = @(Get-ChildItem -LiteralPath $src -Recurse -File -Force); $fb = @(Get-ChildItem -LiteralPath $stage -Recurse -File -Force)
        if ($fa.Count -ne $fb.Count -or (Get-TreeBytes $src) -ne (Get-TreeBytes $stage)) { throw ('写しが元と合わない（ファイルの数か大きさ）: {0}' -f $src) }
    }
}
# エンジンの置き場の作業場（.stage）の，この道具が作った物だけを消す（部品の名前・swap-<部品>・move-<…>）．利用者が選んだフォルダーなので，
# ほかの物には触らない（エンジン 2 の 14:35 の小 3）
function Clear-EngineStage([string]$bin) {
    $st = Join-Path $bin '.stage'
    foreach ($d in @(Get-ChildItem -LiteralPath $st -Directory -Force -ErrorAction SilentlyContinue)) {
        $n = $d.Name
        if ($n -like 'move-*' -or (Test-EnginePart $n) -or ($n -like 'swap-*' -and (Test-EnginePart $n.Substring(5)))) { Remove-Tree $d.FullName }
    }
    Remove-IfEmpty $st
}
# 「移している最中」の印（engines_move）がある時に，残りを終わらせる．印の段（stage）で続きが決まる（エンジン 2 の 14:35 の低 1・小 2）:
#   copying   別のドライブへ写している間に落ちた．記録は古い方のまま．新しい置き場の写しかけ（.stage\move-…）を消して印を外す
#   moving    フォルダーを新しい置き場の名前に付け替える（同じドライブ＝元から．別のドライブ＝確かめ済みの写しから．写しが無ければ写し直す）
#             → 記録を 1 回の書き込みで切り替える（同じドライブはここで印も外す．別のドライブは印を cleaning にして残す）
#   cleaning  記録はもう新しい方．古い方を消し，消し終えたら印を外す．消せない物がある間は印を残す（次の回がもう一度消す）
function Complete-EnginesMove {
    $mv = Get-Prop $State 'engines_move'
    if (-not $mv) { return }
    $F = [string]$mv.from; $T = [string]$mv.to; $same = [bool]$mv.same
    $stage = [string](Get-Prop $mv 'stage' 'moving')
    if ($stage -eq 'copying') {
        foreach ($rel in @($mv.rels)) { try { Remove-Tree (Get-MoveStage $T $rel) } catch { } }
        Remove-IfEmpty (Join-Path $T '.stage'); Remove-IfEmpty $T
        [void]$State.PSObject.Properties.Remove('engines_move')
        Write-JsonFile $State $StatePath
        Add-Result '注意' ('前のエンジンの置き場の移動は，写している途中で止まっていました．写しかけを消しました（エンジンは {0} のまま）' -f $F)
        return
    }
    if ($stage -ne 'cleaning') {
        # p3b-i-c（エンジン 2 の 15:05 の小 1・15:25 の小 2）: 付け替える前に，その部品のプログラムが動いていないかを見る（元の置き場と先の両方．
        # Get-AppProcesses）．動いていれば 7 で終わり，印は残る（次の回が続ける）．終わる訳を 1 行で言う
        $keep = $script:GuardIds
        $script:GuardIds = @(@($mv.rels) | Where-Object { -not ([string]$_).StartsWith('.prev\') })
        try {
            if ($script:GuardIds.Count -and -not (Assert-NotRunning '移せ')) {
                throw ('前のエンジンの置き場の移動が途中です（{0}）．エンジンが動いている間は続けられません．止めてから，もう一度流してください．' -f $stage)
            }
        } finally { $script:GuardIds = $keep }
        foreach ($rel in @($mv.rels)) {
            $dst = Join-Path $T $rel; $src = Join-Path $F $rel
            if (Test-Path -LiteralPath $dst) { continue }
            New-Item -ItemType Directory -Force (Split-Path -Parent $dst) | Out-Null
            if ($same) { if (Test-Path -LiteralPath $src) { Move-Dir $src $dst } }
            else {
                $st = Get-MoveStage $T $rel
                if (-not (Test-Path -LiteralPath $st)) { if (Test-Path -LiteralPath $src) { Copy-EnginePart $src $st } else { continue } }
                Move-Dir $st $dst
            }
        }
        if ($T -ieq $AppBin) { [void]$State.PSObject.Properties.Remove('engines_dir') } else { Set-Prop $State 'engines_dir' $T }
        if ($same) { [void]$State.PSObject.Properties.Remove('engines_move') } else { Set-Prop $mv 'stage' 'cleaning' }
        Write-JsonFile $State $StatePath          # ここから，エンジンは新しい置き場の物（別のドライブ: 印は「古い方を消している」の段で残る）
        Read-EnginesDir
        foreach ($rel in @($mv.rels)) {            # 速い調べの控え（大きさと時刻）を新しい置き場の物で書き直す
            $id = Split-Path -Leaf $rel; $pv = $rel.StartsWith('.prev\')
            try { Write-Scan (Join-Path $T $rel) (Join-Path $StateDir $(if ($pv) { "prev-$id.scan.tsv" } else { "$id.scan.tsv" })) } catch { }
        }
        Add-Result '移した' ('エンジン {0} 個: {1} → {2}' -f @($mv.rels).Count, $F, $T)
    }
    $left = @()
    if (-not $same) { foreach ($rel in @($mv.rels)) { try { Remove-Tree (Join-Path $F $rel) } catch { $left += (Join-Path $F $rel) } } }
    foreach ($d in @((Join-Path $T '.stage'), (Join-Path $F '.prev'), (Join-Path $F '.stage'))) { Remove-IfEmpty $d }
    if ($F -ine $AppBin) { Remove-IfEmpty $F }
    if (-not $left.Count -and (Get-Prop $State 'engines_move')) {
        [void]$State.PSObject.Properties.Remove('engines_move')
        Write-JsonFile $State $StatePath          # 古い方を消し終えた: 印を外す
    }
    foreach ($l in $left) { Add-Result '注意' ('古い置き場に残った（消せなかった．配布の道具の次の命令が，もう一度消す）: {0}' -f $l) }
}
# エンジンの置き場を $target に移す（入れ先の app を指すと「入れ先に戻す」）．もう そこなら何もしない．動いているエンジンがあれば 7 で $false．
# 断る形（入れ先の中・ドライブの根・移す先に同じ名前がある・空きが足りない）は Refused（5）で throw
function Move-Engines([string]$target) {
    if ($target -notmatch '^[A-Za-z]:\\') { $script:Refused = $true; throw "エンジンの置き場は，ドライブからの道のりで指す（例 D:\SyncStrata-data\engines）: $target" }
    $T = [IO.Path]::GetFullPath($target).TrimEnd('\')
    $F = Get-EnginesBin
    if ($T -ieq $F) { Add-Result '飛ばした' ('エンジンの置き場は もう {0}' -f $T); return $true }
    # 前の移動の印が残っている（鍵の後の続きでも古い置き場を消し切れなかった）: その置き場に自分の古い写しがあるので，新しい移動は始めない
    if (Get-Prop $State 'engines_move') { $script:Refused = $true; throw '前のエンジンの置き場の移動の片づけが終わっていない（古い置き場に消せない物が残っている）．その物を閉じてから，もう一度流してください．' }
    if ($T.Length -le 2) { $script:Refused = $true; throw "ドライブの根は指せない（フォルダーを指す）: $target" }
    if ($T -ine $AppBin -and ($T + '\').StartsWith($AppDir + '\', [StringComparison]::OrdinalIgnoreCase)) { $script:Refused = $true; throw "アプリを入れた先の中は指せない: $T" }
    if ($F -ine $AppBin -and ($T + '\').StartsWith($F + '\', [StringComparison]::OrdinalIgnoreCase)) { $script:Refused = $true; throw "今のエンジンの置き場の中は指せない: $T" }
    $items = @(Get-EngineDirs $F)
    foreach ($it in $items) {
        if (Test-Path -LiteralPath (Join-Path $T $it.rel)) { $script:Refused = $true; throw ('移す先に同じ名前のフォルダーがある（消すか，別の置き場を指す）: {0}' -f (Join-Path $T $it.rel)) }
    }
    $keep = $script:GuardIds
    $script:GuardIds = @($items | ForEach-Object { $_.id } | Select-Object -Unique)
    try { if ($script:GuardIds.Count -and -not (Assert-NotRunning '移せ')) { return $false } } finally { $script:GuardIds = $keep }
    $same = ([IO.Path]::GetPathRoot($T) -ieq [IO.Path]::GetPathRoot($F))
    if (-not $same -and $items.Count) {
        $need = [int64]0; foreach ($it in $items) { $need += Get-TreeBytes (Join-Path $F $it.rel) }
        $need += 64MB
        $free = [int64](New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($T))).AvailableFreeSpace
        if ($free -lt $need) { $script:Refused = $true; throw ('移す先の空きが足りない（要る {0}・今 {1}）: {2}' -f (Fmt-MB ([double]$need)), (Fmt-MB ([double]$free)), $T) }
    }
    # 印: ここからは，落ちても鍵を取る次の命令が続きをやる（Complete-EnginesMove）．別のドライブは「写している」の段から（写しかけの在りかが残る）
    Set-Prop $State 'engines_move' ([pscustomobject]@{ from = $F; to = $T; same = $same; rels = @($items | ForEach-Object { $_.rel }); stage = $(if ($same) { 'moving' } else { 'copying' }); at = (Get-Date).ToString('s') })
    Write-JsonFile $State $StatePath
    New-Item -ItemType Directory -Force $T | Out-Null
    if (-not $same) {
        try { foreach ($it in $items) { Say ('== {0}: 写して確かめる' -f $it.rel); Copy-EnginePart (Join-Path $F $it.rel) (Get-MoveStage $T $it.rel) } }
        catch {       # 写せなかった・写しが合わなかった: 写しかけを消して印を外す（記録は古い方のまま）
            $why = $_
            foreach ($it in $items) { try { Remove-Tree (Get-MoveStage $T $it.rel) } catch { } }
            Remove-IfEmpty (Join-Path $T '.stage'); Remove-IfEmpty $T
            [void]$State.PSObject.Properties.Remove('engines_move')
            Write-JsonFile $State $StatePath
            throw $why
        }
        Set-Prop (Get-Prop $State 'engines_move') 'stage' 'moving'
        Write-JsonFile $State $StatePath      # 写しは全部確かめた: ここからは前へ進める
    }
    Complete-EnginesMove
    return $true
}
# rollback が戻る先の版は，エンジンの置き場（engines_dir）を知っているか: 前の版の一覧の写し（state\manifest.prev.json）がその版の物で，
# "knows" に engines_dir がある時だけ知っている（エンジンの置き場を知る版からの一覧に入る．build_pack.py）
function Test-PrevKnowsEnginesDir([string]$release) {
    try {
        $p = Join-Path $StateDir 'manifest.prev.json'
        if (-not $release -or -not (Test-Path -LiteralPath $p)) { return $false }
        $m = Read-JsonFile $p
        return ([string]$m.release -eq $release -and @(Get-Prop $m 'knows' @()) -contains 'engines_dir')
    } catch { return $false }
}

# ---------------------------------------------------------------- 取り寄せ（11/17 H）
# GitHub のリリースが非公開のあいだは URL では落ちない（404）．gh（GitHub CLI）があり，その人に見える置き場なら gh release download で落とす．
function Get-GhRelease([string]$u) {
    if ($u -match '^https://github\.com/([^/]+)/([^/]+)/releases/(latest/download|download/([^/]+))/([^/?#]+)$') {
        return [pscustomobject]@{ repo = "$($Matches[1])/$($Matches[2])"; tag = $Matches[4]; name = [Uri]::UnescapeDataString($Matches[5]) }
    }
    return $null
}
function Invoke-Download([string]$u, [string]$out) {
    try { Invoke-WebRequest -Uri $u -OutFile $out -UseBasicParsing; return } catch { $why = $_.Exception.Message }
    $g = Get-GhRelease $u
    $gh = Get-Command gh -ErrorAction SilentlyContinue
    if (-not $g -or -not $gh) { throw "落とせなかった: $u（$why）" }
    $d = Join-Path ([IO.Path]::GetTempPath()) ('syncstrata-gh-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force $d | Out-Null
    try {
        $a = @('release', 'download')
        if ($g.tag) { $a += $g.tag }
        $a += @('-R', $g.repo, '-p', $g.name, '-D', $d)
        $ErrorActionPreference = 'Continue'      # gh の stderr を PowerShell 5.1 の止まる誤りにしない（この関数の中だけ）
        $msg = & $gh.Source @a 2>&1 | ForEach-Object { "$_" }
        $rc = $LASTEXITCODE
        $f = Join-Path $d $g.name
        if ($rc -ne 0 -or -not (Test-Path -LiteralPath $f)) { throw "落とせなかった: $u（URL: $why．gh: $((@($msg) + '?')[0])）" }
        Move-Item -LiteralPath $f $out -Force
    } finally { Remove-Item -LiteralPath $d -Recurse -Force -ErrorAction SilentlyContinue }
}

# ---------------------------------------------------------------- 版の一覧
# 11/17 H: 一覧の名前は OS ごと（manifest-windows-x64.json．GitHub のリリースは平らな置き場で，Linux の一覧とぶつかるため）．
# 無ければ 0.1.0-1115 までの manifest.json．別の OS の一覧は断る（前は確かめが無く，Linux の部品を入れてしまう作りだった）．
$Platform = 'windows-x64'
function Open-Feed([string]$src) {
    $isUrl = $src -match '^https?://'
    $names = @("manifest-$Platform.json", 'manifest.json')
    if ($isUrl) {
        $cands = if ($src -match '\.json$') { @($src) } else { @($names | ForEach-Object { $src.TrimEnd('/') + '/' + $_ }) }
        $tmpm = Join-Path ([IO.Path]::GetTempPath()) ('syncstrata-m-' + [Guid]::NewGuid().ToString('N') + '.json')
        $whys = @(); $murl = $null
        foreach ($c in $cands) {
            try { Invoke-Download $c $tmpm; $murl = $c; break } catch { $whys += $_.Exception.Message }
        }
        if (-not $murl) { throw ($whys -join ' / ') }
        try { $raw = [IO.File]::ReadAllText($tmpm, [Text.Encoding]::UTF8); $m = $raw | ConvertFrom-Json } finally { Remove-Item -LiteralPath $tmpm -Force -ErrorAction SilentlyContinue }
        $base = $murl.Substring(0, $murl.LastIndexOf('/') + 1)
    } else {
        $mp = if ($src -match '\.json$') { $src } else { @($names | ForEach-Object { Join-Path $src $_ } | Where-Object { Test-Path -LiteralPath $_ }) + @(Join-Path $src 'manifest.json') | Select-Object -First 1 }
        if (-not (Test-Path -LiteralPath $mp)) { throw "版の一覧が無い: $mp" }
        $base = [IO.Path]::GetFullPath((Split-Path -Parent $mp)).TrimEnd('\') + '\'
        $raw = [IO.File]::ReadAllText($mp, [Text.Encoding]::UTF8); $m = $raw | ConvertFrom-Json
    }
    if ((Get-Prop $m 'product') -ne 'sync-strata' -or (Get-Prop $m 'schema') -ne 1) { $script:Refused = $true; throw "Sync-Strata の版の一覧ではない（product・schema が違う）: $src" }
    $pf = [string](Get-Prop $m 'platform' '')
    if ($pf -and $pf -ne $Platform) { $script:Refused = $true; throw "この一覧は別の OS 用（$pf．この PC は $Platform）: $src" }
    return [pscustomobject]@{ url = $isUrl; base = $base; m = $m; where = $src; raw = $raw }     # 12/19: raw＝一覧の文そのまま（Save-Manifest）
}
# 12/19 エンジン 3（0.3.0）: 入れた版の一覧の写し（state\manifest.json）．後から入れるエンジン（engines）は，この写しの大きさと sha256 で
# 確かめる（後から取り直した一覧を信じる形にしない）．setup・update が最後まで済んだ時だけ書く．書けなくても続ける（engines が取り直す）
# 入れ替える前の写しは manifest.prev.json に 1 つ残す（rollback が版の名前を前に戻した時に，写しも前の版の物に戻す: Restore-Manifest）
function Save-Manifest($feed) {
    try {
        if (-not [string]$feed.raw) { return }
        New-Item -ItemType Directory -Force $StateDir | Out-Null
        $cur = Join-Path $StateDir 'manifest.json'
        if (Test-Path -LiteralPath $cur) {
            if ([IO.File]::ReadAllText($cur, [Text.Encoding]::UTF8) -ceq [string]$feed.raw) { return }
            Copy-Item -LiteralPath $cur (Join-Path $StateDir 'manifest.prev.json') -Force
        }
        [IO.File]::WriteAllText($cur, [string]$feed.raw, $Utf8)
    } catch { }
}
function Restore-Manifest([string]$release) {
    try {
        $cur = Join-Path $StateDir 'manifest.json'; $prev = Join-Path $StateDir 'manifest.prev.json'
        $ok = $false
        if (Test-Path -LiteralPath $prev) { try { $ok = ([string](Read-JsonFile $prev).release -eq $release) } catch { } }
        # 前の版の写しが無い・違う版なら，今の写しを消す（engines は入っている版の一覧だけを受ける．起動の道具が取り直す）
        if ($ok) { Move-Item -LiteralPath $prev $cur -Force } else { Remove-Item -LiteralPath $cur -Force -ErrorAction SilentlyContinue }
        $script:CommonIds = $null
    } catch { }
}

# 部品の zip を手元に用意して，大きさと sha256 を確かめる．フォルダーの置き場ならその場で確かめる（写さない）．
function Get-Archive($feed, $c) {
    $rel = [string]$c.archive
    if ($feed.url) {
        # 11/16 S2: URL の置き場（GitHub のリリース）は平らなので，ファイルの名前だけで取る
        $u = if ($rel -match '^https?://') { $rel } else { [string](New-Object Uri ((New-Object Uri $feed.base), [IO.Path]::GetFileName($rel))) }
        $dl = Join-Path $StateDir 'download'
        New-Item -ItemType Directory -Force $dl | Out-Null
        $p = Join-Path $dl ([IO.Path]::GetFileName(([Uri]$u).AbsolutePath))
        if (-not ((Test-Path -LiteralPath $p) -and (Get-Item -LiteralPath $p).Length -eq [int64]$c.size -and (Get-Sha256 $p) -eq $c.sha256)) {
            Invoke-Download $u $p
        }
    } else {
        $p = [IO.Path]::GetFullPath((Join-Path $feed.base ($rel -replace '/', '\')))
        if (-not $p.StartsWith($feed.base, [StringComparison]::OrdinalIgnoreCase)) { throw "一覧が置き場の外のファイルを指している: $rel" }
        # 0.2.1 #9（12/13 エンジン 3）: 公開のリリースと同じ平らな並び（make_release の置き場．components\ の段が無い）は，一覧の隣に名前だけで置いた zip
        if (-not (Test-Path -LiteralPath $p)) { $flat = Join-Path $feed.base ([IO.Path]::GetFileName($rel)); if (Test-Path -LiteralPath $flat -PathType Leaf) { $p = $flat } }
        if (-not (Test-Path -LiteralPath $p)) {
            # 11/16 S2: 手で落とした部品の zip を setup の隣（展開したフォルダーか，その 1 つ上）に置けば，それを使う（ネットに出られない人・取りこぼし）
            foreach ($dd in @($script:DistRoot, $(if ($script:DistRoot) { Split-Path -Parent $script:DistRoot }))) {
                if ($dd -and (Test-Path -LiteralPath (Join-Path $dd ([IO.Path]::GetFileName($rel))))) { $p = Join-Path $dd ([IO.Path]::GetFileName($rel)); break }
            }
        }
        if (-not (Test-Path -LiteralPath $p)) {
            $uf = [string](Get-Prop $feed.m 'release_feed' '')     # この版の zip の置き場（無ければ update_feed）
            if (-not $uf) { $uf = [string](Get-Prop $feed.m 'update_feed' '') }
            if ($uf -match '^https?://') {
                $u = $uf.TrimEnd('/') + '/' + [IO.Path]::GetFileName($rel)     # GitHub のリリースは平らな置き場（components\ の段が無い）
                $dl = Join-Path $StateDir 'download'
                New-Item -ItemType Directory -Force $dl | Out-Null
                $p = Join-Path $dl ([IO.Path]::GetFileName($rel))
                Say ('   {0} は手元に無いので更新の置き場から取ります（{1:N0} MB）' -f $c.id, ([double]$c.size / 1MB))
                # 12/19（0.3.0）: 大きさは合うのに中身が違う物（壊れた控え）は捨てて取り直す（setup.sh と同じ．前は残り，何度流しても同じ所で断った）
                if ((Test-Path -LiteralPath $p) -and (Get-Item -LiteralPath $p).Length -eq [int64]$c.size -and (Get-Sha256 $p) -ne $c.sha256) { Remove-Item -LiteralPath $p -Force }
                if (-not ((Test-Path -LiteralPath $p) -and (Get-Item -LiteralPath $p).Length -eq [int64]$c.size)) { Invoke-Download $u $p }
            } else { throw "部品の zip が無い: $p（更新の置き場も決まっていない）" }
        }
    }
    $len = (Get-Item -LiteralPath $p).Length
    if ($len -ne [int64]$c.size) { $script:Refused = $true; throw "$($c.id): zip の大きさが一覧と違う（$len，一覧 $($c.size)）" }
    $h = Get-Sha256 $p
    if ($h -ne $c.sha256) { $script:Refused = $true; throw "$($c.id): zip の sha256 が一覧と違う（$h）" }
    return $p
}

# ---------------------------------------------------------------- 部品を調べる
# 部品のフォルダー（app\<id>）には _pkg\component.json（id・版・files_sha256）と _pkg\files.tsv（道のり・大きさ・sha256）がある．
# 入れた直後の大きさと時刻を state\<id>.scan.tsv に控え，次からは大きさか時刻が変わったファイルだけ sha256 を計る（-Full で全部）．
function Read-Scan([string]$path) {
    $h = @{}
    if ($path -and (Test-Path -LiteralPath $path)) { foreach ($l in [IO.File]::ReadAllLines($path, [Text.Encoding]::UTF8)) { $i = $l.IndexOf("`t"); if ($i -gt 0) { $h[$l.Substring(0, $i)] = $l.Substring($i + 1) } } }
    return $h
}
function Write-Scan([string]$dir, [string]$path) {
    $list = [IO.File]::ReadAllLines((Join-Path $dir '_pkg\files.tsv'), [Text.Encoding]::UTF8)
    $out = New-Object Collections.Generic.List[string]
    foreach ($l in $list) {
        $f = $l.Split("`t"); $fi = New-Object IO.FileInfo (Join-Path $dir $f[0])
        if ($fi.Exists) { $out.Add(('{0}{1}{2}{1}{3}' -f $f[0], "`t", $fi.Length, $fi.LastWriteTimeUtc.Ticks)) }
    }
    New-Item -ItemType Directory -Force (Split-Path -Parent $path) | Out-Null
    [IO.File]::WriteAllLines($path, $out, $Utf8)
}
# $sizesOnly: 展開した直後に使う．zip の sha256 は一覧と照らし済みで，展開の誤りは zip の CRC で tar が止めるので，
# 大きさだけ見る（書いたばかりの数万ファイルを読み直すと，ウイルス対策の検査が乗って dsh で約 170 秒かかった）．
function Test-Component([string]$dir, [string]$scanPath, [bool]$full, [bool]$sizesOnly = $false) {
    $r = [pscustomobject]@{ state = 'missing'; version = ''; files_sha256 = ''; files = 0; bad = @(); hashed = 0; bytes = 0 }
    $meta = Join-Path $dir '_pkg\component.json'; $list = Join-Path $dir '_pkg\files.tsv'
    if (-not (Test-Path -LiteralPath $dir)) { return $r }
    if (-not ((Test-Path -LiteralPath $meta) -and (Test-Path -LiteralPath $list))) { $r.state = 'broken'; $r.bad = @('_pkg'); return $r }
    $m = Read-JsonFile $meta
    $r.version = [string]$m.version; $r.files_sha256 = [string]$m.files_sha256
    if ((Get-Sha256 $list) -ne $r.files_sha256) { $r.state = 'broken'; $r.bad = @('_pkg\files.tsv'); return $r }
    $scan = if ($full) { @{} } else { Read-Scan $scanPath }
    $bad = New-Object Collections.Generic.List[string]
    foreach ($l in [IO.File]::ReadAllLines($list, [Text.Encoding]::UTF8)) {
        $f = $l.Split("`t"); $r.files++
        $fi = New-Object IO.FileInfo (Join-Path $dir $f[0])
        if (-not $fi.Exists -or $fi.Length -ne [int64]$f[1]) { $bad.Add($f[0]); continue }
        $r.bytes += $fi.Length
        if ($sizesOnly) { continue }
        if ($scan[$f[0]] -eq ('{0}{1}{2}' -f $fi.Length, "`t", $fi.LastWriteTimeUtc.Ticks)) { continue }
        $r.hashed++
        if ((Get-Sha256 $fi.FullName) -ne $f[2]) { $bad.Add($f[0]) }
    }
    $r.bad = @($bad); $r.state = if ($bad.Count) { 'broken' } else { 'ok' }
    return $r
}

# 調べた結果と一覧から，何をするかを決める．
function Get-Plan($c, $have) {
    $id = [string]$c.id
    if ($have.state -eq 'missing') { return @('install', '新規') }
    if ($have.state -eq 'broken') {
        if ($have.version -eq $c.version) { return @('repair', ('壊れていた {0} ファイルを含めて入れ直す' -f $have.bad.Count)) }
        return @('install', ('壊れていた {0} を {1} に' -f $have.version, $c.version))
    }
    $cmp = Compare-Version $have.version ([string]$c.version)
    if ($cmp -gt 0) {
        # 12/19（P1a-b．エンジン 2 の低 1）: engines は，入っている版の一覧の物をそのまま入れる（新しくても）．更新の後に engines で足した
        # エンジンは rollback で戻らない（rollback は直前の update が入れ替えた部品だけを戻す）ので，戻した版の serve の隣に新しい版のまま残る
        if ($script:EngineOnly) { return @('install', ('{0} を，入っている版の一覧の {1} に入れ直す' -f $have.version, $c.version)) }
        return @('skip', ('入っている {0} の方が新しい' -f $have.version))
    }
    if ($cmp -lt 0) {
        # 12/13 0.2.1 #17（本人の決め 案 A）: rollback で戻した版（state の skip）も入れる．setup・update は利用者が流す物なので，戻した後に
        # 上げ直すと全部が新しい版になる（前は skip と同じ版を飛ばし，版の名前が上がった部品だけが古いまま残った．GitHub #7）．
        # skip を見るのは更新の知らせ（update_core の --check）だけ
        if ((Get-Prop $State.skip $id) -eq $c.version) { return @('install', ('{0} → {1}（前の版に戻していた部品を入れ直す）' -f $have.version, $c.version)) }
        return @('install', ('{0} → {1}' -f $have.version, $c.version))
    }
    if ($have.files_sha256 -ne $c.files_sha256) { return @('install', ('同じ版 {0} の作り直し' -f $c.version)) }
    return @('skip', 'そろっている')
}

# 確かめてから入れる: zip を作業場に展開 → 一覧の files_sha256 と全ファイルの sha256 → 前の版を .prev へ（同じ版の修理なら捨てる）→ 名前を変えて入れる．
# 12/01: 展開した直後のフォルダーを，ほかの処理（ウイルス対策の走査など）が一瞬つかんでいる事がある（update-sim で 3 回に 1 回，.stage\pack が
# Access denied）．10 回まで 0.5 秒おきに やり直す
function Move-Dir([string]$from, [string]$to) {
    for ($i = 0; ; $i++) {
        try { [IO.Directory]::Move($from, $to); return } catch { if ($i -ge 9) { throw }; Start-Sleep -Milliseconds 500 }
    }
}
function Install-Component($c, [string]$zip, [bool]$keepPrev) {
    $id = [string]$c.id
    $stage = Join-Path (Get-PartStage $id) $id      # P3b: エンジンの部品は，エンジンの置き場の下の .stage（同じドライブの中で名前を変えて入れる）
    Remove-Tree $stage
    New-Item -ItemType Directory -Force $stage | Out-Null
    & "$env:SystemRoot\System32\tar.exe" -xf $zip -C $stage
    if ($LASTEXITCODE -ne 0) { throw "$id の展開に失敗（tar $LASTEXITCODE）" }
    $t = Test-Component $stage '' $false $true
    if ($t.state -ne 'ok' -or $t.files_sha256 -ne $c.files_sha256 -or $t.version -ne $c.version) {
        Remove-Tree $stage; $script:Refused = $true
        throw "$id の中身が一覧と合わない（$($t.state)，違うファイル $($t.bad.Count)）"
    }
    $dest = Get-PartDir $id
    $partPrev = Split-Path -Parent (Get-PartPrev $id)
    New-Item -ItemType Directory -Force (Get-PartBin $id) | Out-Null
    if (Test-Path -LiteralPath $dest) {
        if ($keepPrev) {
            $p = Join-Path $partPrev $id
            New-Item -ItemType Directory -Force $partPrev | Out-Null
            Remove-Tree $p
            Move-Dir $dest $p
            $ps = Join-Path $StateDir "$id.scan.tsv"
            if (Test-Path -LiteralPath $ps) { Move-Item -LiteralPath $ps (Join-Path $StateDir "prev-$id.scan.tsv") -Force }
        } else { Remove-Tree $dest }
    }
    try { Move-Dir $stage $dest } catch {
        # 12/01: 新しい物を置けなかったら，.prev に移した前の版を元の場所に戻す（前は戻さず，部品が無くなった．
        # pack が無いと rollback.cmd も動かない）．戻せなかったら，その事も文に入れる
        $why = $_.Exception.Message
        if ($keepPrev -and -not (Test-Path -LiteralPath $dest) -and (Test-Path -LiteralPath (Join-Path $partPrev $id))) {
            try {
                Move-Dir (Join-Path $partPrev $id) $dest
                $ps = Join-Path $StateDir "prev-$id.scan.tsv"
                if (Test-Path -LiteralPath $ps) { Move-Item -LiteralPath $ps (Join-Path $StateDir "$id.scan.tsv") -Force }
            } catch { throw "$why  前の版も元の場所に戻せなかった（前の版は $(Join-Path $partPrev $id) にある）: $($_.Exception.Message)" }
        }
        throw $why
    }
    Write-Scan $dest (Join-Path $StateDir "$id.scan.tsv")
    return $t
}

# アプリの部品（app\ の下の exe）から動いているプロセスを探す（エンジン・dsh・中継・アプリの枠）．
# 12/19（0.3.0．engines）: $script:GuardIds（部品の名前）がある時は，その部品のフォルダーの exe だけ（エンジンを足す間，アプリは動いたまま）
$script:GuardIds = $null
function Get-AppProcesses {
    $roots = @($AppBin + '\')
    # P3b: 入れ先の外のエンジンの exe も．p3b-i-c: 移している最中（印）は，元と先の両方の置き場
    $eplaces = @($script:EnginesDir); $emv = Get-Prop $State 'engines_move'
    if ($emv) { $eplaces += @([string]$emv.from, [string]$emv.to) }
    $eplaces = @($eplaces | Where-Object { $_ -and $_ -ine $AppBin } | Select-Object -Unique)
    foreach ($ep in $eplaces) { $roots += @(Get-EngineDirs $ep | Where-Object { -not $_.prev } | ForEach-Object { (Join-Path $ep $_.rel) + '\' }) }
    $all = @(Get-CimInstance Win32_Process | Where-Object { $exe = $_.ExecutablePath; $exe -and @($roots | Where-Object { $exe.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) }).Count -gt 0 })
    if (-not $script:GuardIds) { return $all }
    $dirs = @($script:GuardIds | ForEach-Object { (Get-PartDir $_) + '\' })
    foreach ($ep in $eplaces) { $dirs += @($script:GuardIds | ForEach-Object { (Join-Path $ep $_) + '\' }) }
    @($all | Where-Object { $exe = $_.ExecutablePath; @($dirs | Where-Object { $exe.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) }).Count -gt 0 })
}
function Assert-NotRunning([string]$what) {
    $ps = @(Get-AppProcesses)     # 1 つだけのときも数えられるよう配列にする
    if ($ps.Count) {
        Say ''
        Say "!! Sync-Strata が動いているので$($what)ません（使っているファイルは入れ替えられない）:"
        foreach ($p in $ps) { Say ('     {0}（番号 {1}）{2}' -f $p.Name, $p.ProcessId, $(if ($p.ExecutablePath.StartsWith($AppBin + '\', [StringComparison]::OrdinalIgnoreCase)) { $p.ExecutablePath.Substring($AppBin.Length + 1) } else { $p.ExecutablePath })) }
        Say '   アプリの画面を「全て閉じる」で閉じるか，sync down --all で止めてから，もう一度流してください．'
        $script:ExitCode = 7
        return $false
    }
    return $true
}

# ---------------------------------------------------------------- 部品をそろえる（setup と update が共有する）
# 11/15 夜: 世代ごとのエンジン（一覧の部品に variant がある物．engine-cuda13・engine-cuda12・engine-hip-*）は，この PC の GPU に合う 1 つだけ入れる．
# 1 回目は variant の無い部品（Python と起動の道具を含む）．その後に起動の道具の sync env で GPU を調べ（表は sync_env.py の 1 か所），
# 2 回目にその variant の部品だけを入れる．合う物が無い（対応外）ときは入れない（最後の一覧に理由が出る）．
$script:EngineVariant = $null
$script:EngineCheck = $null     # 12/04: 'checked' = sync env が答えた（engine が空なら GPU に合う物が無い）／'failed' = 調べられなかった
$script:RunLastUpdate = $null   # 12/01: この流れで入れ替えた部品の記録（Sync-Components の 2 回分をまとめる）
function Get-EngineVariant {
    $script:EngineCheck = 'failed'
    $py = Join-Path $AppBin 'python\python.exe'; $sy = Join-Path $AppBin 'launcher\sync.py'
    if (-not ((Test-Path -LiteralPath $py) -and (Test-Path -LiteralPath $sy))) { return $null }
    try {
        $env:SYNC_HOME = $SyncHome
        $j = (& $py -s -X utf8 $sy env --json --ascii 2>$null | Select-Object -Last 1) | ConvertFrom-Json
        if ($j -and $j.PSObject.Properties['engine']) { $script:EngineCheck = 'checked' }
        return [string]$j.engine
    } catch { return $null }
}
# 12/04 エンジン 3（検閲解除の直し 3．管理の GO 17:31）: update で GPU 別のエンジン（engine-<種類>．strata.exe）を入れるかと，入れない時の知らせ．
# 0.1.0〜0.1.4 の update は，GPU の種類が取れないと何も言わずに飛ばし，前の版の strata.exe が新しい serve の隣に残りえた（setup だけが知らせた）．
#   調べられなかった（Python か起動の道具が無い・sync env が答えない）: 失敗（終了コード 8＝一部だけ入れ替えた．variant の無い部品は
#     1 回目で入れ替え済みで，GPU 別のエンジンだけ前の版．版の名前を新しくしないので，次の update でもう一度入れる．エンジン 2 のレビュー
#     18:17 の (f): 6 は「前の版のまま」の意味で使っているので分けた）
#   この PC の GPU に合う物が無い（sync env が答えて engine が空）: 飛ばした（対応外の理由は起動の道具が起動の時に言う）
#   版の一覧にその種類の部品が無い: 飛ばした
function Resolve-EngineVariant($feed) {
    if ($script:EngineCheck -ne 'checked') {
        Add-Result '失敗' 'エンジン（この PC の GPU を調べられず，GPU 別のエンジンを入れ替えられなかった．ほかの部品は新しくなった．もう一度 update を流す）'
        if (-not $script:ExitCode) { $script:ExitCode = 8 }     # 前の失敗（5・6）の番号は残す
        return $false
    }
    if (-not $script:EngineVariant) { Add-Result '飛ばした' 'エンジン（この PC の GPU に合う物が無い）'; return $false }
    if (-not @($feed.m.components | Where-Object { [string](Get-Prop $_ 'variant' '') -eq $script:EngineVariant }).Count) {
        Add-Result '飛ばした' ('エンジン（版の一覧に {0} 用の部品が無い）' -f $script:EngineVariant)
        return $false
    }
    return $true
}
# 12/19 エンジン 3（0.3.0．本人 12/19 10:33・10:52）: GPU 別のエンジンは，要る物だけ入れる（最初の zip にエンジンは入らない）．
#   形は部品の名前から読む: engine-<世代> は flash_next（Sync），engine-<世代>-<形> はその形（q4_lite＝Melc など）．起動の道具の shape_engine と同じ
#   setup  : もう入っている物（直す・入れ替える）と，手元にモデルがある形の物．モデルが無ければ入れない（モデルを取る時にアプリが入れる）
#   update : もう入っている物だけ（新しい形のエンジンは足さない．0.2.x から更新した PC は，入っているエンジンをそのまま新しくする）
#   engines: -Engines で指した物だけ
$script:ModelShapes = @()       # 手元にあるモデルの形（setup が Find-Models の後に入れる）
$script:EngineOnly = $null      # engines: 入れる部品の名前
$script:EngineLater = @()       # 入れなかった（モデルを取る時に入れる）この PC の世代のエンジン
function Get-EngineShape($c) {
    $id = [string]$c.id; $base = 'engine-' + [string](Get-Prop $c 'variant' '')
    if ($id -eq $base) { return 'flash_next' }
    if ($id.StartsWith($base + '-')) { return $id.Substring($base.Length + 1) }
    return ''
}
function Get-ModelShapes {
    $out = @()
    try {
        $cat = Join-Path $AppBin 'chat\models\models.dist.json'
        if (-not (Test-Path -LiteralPath $cat)) { return $out }
        $s = if (Test-Path -LiteralPath $SettingsPath) { Read-JsonFile $SettingsPath } else { $null }
        $d = [string](Get-Prop $s 'models_dir' 'auto')
        if (-not $d -or $d -eq 'auto') { $d = Join-Path $SyncHome 'models' }      # 起動の道具の既定と同じ
        $have = @((Test-ModelsDir $d).packs)
        foreach ($m in @((Read-JsonFile $cat).models)) {
            if ($have -notcontains [string]$m.local_dir) { continue }
            $sh = [string](Get-Prop $m 'engine_shape' '')
            if (-not $sh) { $sh = [string](Get-Prop $m 'shape' '') }
            if (-not $sh) { $sh = 'flash_next' }
            if ($out -notcontains $sh) { $out += $sh }
        }
    } catch { }
    return $out
}
function Test-EngineWanted($c, [bool]$isUpdate) {
    $id = [string]$c.id
    if ((Test-Path -LiteralPath (Get-PartDir $id)) -or $null -ne (Get-Prop $State.components $id)) { return $true }
    if ($isUpdate) { return $false }
    return (@($script:ModelShapes) -contains (Get-EngineShape $c))
}
# 12/19（P1a-b．エンジン 2 の低 1・小 2）+ 12/30（P1-2b）: 入っている GPU 別のエンジンのうち，版がこの版の一覧と違う物を 1 行ずつ知らせる
# （update の後: この PC の GPU と違う世代のエンジンは新しくならない．rollback の後: 更新の後に engines で足したエンジンは戻らない．
# state\manifest.json が無い v0.2.x への rollback 後や，戻した版の一覧に無い engine-*-m5n 等も state.components.engine と照らして知らせる）
function Show-EngineMismatch($m = $null) {
    try {
        $expectedById = @{}
        if ($m -and $m.components) {
            foreach ($c in @($m.components)) {
                if ([string](Get-Prop $c 'variant' '')) { $expectedById[[string]$c.id] = [string]$c.version }
            }
        }
        $engRec = Get-Prop $State.components 'engine'
        $engVer = [string](Get-Prop $engRec 'version' '')
        $seen = @{}
        foreach ($id in $expectedById.Keys) {
            $rec = Get-Prop $State.components $id
            if ($null -eq $rec -or -not (Test-Path -LiteralPath (Get-PartDir $id))) { continue }
            $seen[$id] = $true
            $hv = [string](Get-Prop $rec 'version' '')
            $want = $expectedById[$id]
            if ($hv -and $want -and $hv -ne $want) {
                Add-Result '注意' ('エンジン {0} は版が合っていません（入っている {1}・この版は {2}）．アプリのモデルの一覧から入れ直すか，sync engines install {0} を流してください．' -f $id, $hv, $want)
            }
        }
        foreach ($pr in @($State.components.PSObject.Properties)) {
            $id = [string]$pr.Name
            if ($seen[$id] -or -not (Test-EnginePart $id)) { continue }
            if (-not (Test-Path -LiteralPath (Get-PartDir $id))) { continue }
            $hv = [string](Get-Prop $pr.Value 'version' '')
            if (-not $hv) { continue }
            $refVer = if ($engVer) { $engVer } else { [string](Get-Prop $State 'release' '') }
            if ($refVer -and $hv -ne $refVer -and ((Compare-Version $hv $refVer) -gt 0 -or $null -eq $m)) {
                Add-Result '注意' ('エンジン {0} は版が合っていません（入っている {1}・共通エンジンは {2}）．戻した版には無いエンジンか，更新後に足したエンジンの可能性があります．不要なら sync engines rm {0}、入れ直すなら sync engines install {0} を流してください．' -f $id, $hv, $refVer)
            }
        }
    } catch { }
}
# 12/19（P1a-b．エンジン 2 の低 2）: 同じ入れ先で配布の道具が 2 つ同時に流れないようにする鍵（名前付きの Mutex．入れ先の道のりの sha256 の頭）．
# engines はアプリが動いたまま起動の道具から呼ばれるので，update や別の engines と重なりうる（片方の終わりの片づけが .stage をまるごと消し，
# 記録 state.json は後から書いた方が先の記録を消す）．取れなければ何もせずに 9．engines は少し待つ（既定 60 秒．SYNC_INSTALL_LOCK_WAIT で秒を替える）
$script:InstallLock = $null
function Enter-InstallLock([int]$waitSec) {
    $h = ([BitConverter]::ToString($Sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($AppDir.ToLowerInvariant())))).Replace('-', '').Substring(0, 16)
    $mx = New-Object Threading.Mutex($false, ('SyncStrataInstaller-' + $h))
    $ok = $false
    try { $ok = $mx.WaitOne([TimeSpan]::FromSeconds([Math]::Max(0, $waitSec))) } catch [Threading.AbandonedMutexException] { $ok = $true }   # 前の持ち主が落ちた: 取れている
    if ($ok) { $script:InstallLock = $mx } else { $mx.Dispose() }
    return $ok
}
function Exit-InstallLock {
    if ($script:InstallLock) { try { $script:InstallLock.ReleaseMutex() } catch { }; try { $script:InstallLock.Dispose() } catch { }; $script:InstallLock = $null }
}
function Sync-Components($feed, [bool]$isUpdate, [bool]$variants = $false) {
    $plans = @()
    if ($variants) { $script:EngineLater = @() }
    foreach ($c in $feed.m.components) {
        $v = [string](Get-Prop $c 'variant' '')
        if ($variants) {
            if (-not $v) { continue }
            if ($script:EngineOnly) { if ($script:EngineOnly -notcontains [string]$c.id) { continue } }
            elseif ($v -ne $script:EngineVariant) { continue }
            elseif (-not (Test-EngineWanted $c $isUpdate)) { $script:EngineLater += [string]$c.id; continue }
        } elseif ($v) { continue }
        $sw = [Diagnostics.Stopwatch]::StartNew()
        $have = Test-Component (Get-PartDir ([string]$c.id)) (Join-Path $StateDir "$($c.id).scan.tsv") ([bool]$Full)
        $p = Get-Plan $c $have
        $plans += [pscustomobject]@{ c = $c; have = $have; action = $p[0]; why = $p[1]; check_s = $sw.Elapsed.TotalSeconds }
    }
    if ($variants -and $script:EngineLater.Count) { Add-Result 'あとで' ('エンジン {0}（モデルをダウンロードする時に入れます）' -f ($script:EngineLater -join '，')) }
    $todo = @($plans | Where-Object { $_.action -ne 'skip' })
    if ($todo.Count -and -not (Assert-NotRunning '入れ替え')) {
        foreach ($x in $plans) { Add-Result ($(if ($x.action -eq 'skip') { '飛ばした' } else { '止めた' })) ('{0} {1}（{2}）' -f $x.c.id, $x.c.version, $x.why) }
        return
    }
    $changed = @(); $from = [pscustomobject]@{}; $to = [pscustomobject]@{}
    foreach ($x in $plans) {
        $c = $x.c; $id = [string]$c.id
        $rec = [ordered]@{ id = $id; action = $x.action; from = $x.have.version; to = [string]$c.version; check_s = [Math]::Round($x.check_s, 2);
            hashed_on_check = $x.have.hashed; files = [int]$c.files; bytes = [int64]$c.installed_bytes; install_s = 0
        }
        if ($x.action -eq 'skip') {
            # 11/21 0.1.4（#6）: 記録（state.json）が無い入れ先に setup を流し直したとき，入れ替えずに済んだ部品も記録に載せる
            # （載せないと，更新の道具が「入っていない」と見て全部を落とし直す）．中身は入っている物の版と files_sha256
            $rcd = Get-Prop $State.components $id
            # 12/01: 記録が書かれる前に止まった回の後（ディスクは新しいのに記録は古い）も，ここで記録をディスクに合わせる
            if ($x.have.version -and ($null -eq $rcd -or ($x.have.files_sha256 -eq $c.files_sha256 -and [string](Get-Prop $rcd 'files_sha256') -ne $x.have.files_sha256))) {
                Set-Prop $State.components $id ([pscustomobject]@{ version = [string]$x.have.version; files_sha256 = [string]$x.have.files_sha256;
                    sha256 = $(if ($x.have.files_sha256 -eq $c.files_sha256) { [string]$c.sha256 } else { '' }); at = (Get-Date).ToString('s') })
            }
            Add-Result '飛ばした' ('{0} {1}（{2}．調べ {3:N1} 秒）' -f $id, $c.version, $x.why, $x.check_s)
            [void]$Comps.Add([pscustomobject]$rec); continue
        }
        $sw = [Diagnostics.Stopwatch]::StartNew()
        try {
            Say ('== {0}（{1}）: {2}' -f $id, $c.name, $x.why)
            $zip = Get-Archive $feed $c
            $keep = ($x.action -eq 'install' -and $x.have.state -ne 'missing')   # 版が変わるときだけ前の版を残す
            [void](Install-Component $c $zip $keep)
            # 12/19（0.3.0）: 置き場から取った zip（state\download）は，フォルダーの置き場の時も入れたら消す（エンジンは 1 GB 近い．前は URL の置き場の時だけ
            # 消し，setup が取った GPU 別のエンジンの zip が残った．setup.sh は前から消す）
            if ($feed.url -or $zip.StartsWith((Join-Path $StateDir 'download') + '\', [StringComparison]::OrdinalIgnoreCase)) { Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue }
            if ($keep) {
                Set-Prop $State.prev $id ([pscustomobject]@{ version = $x.have.version; files_sha256 = $x.have.files_sha256 })
                $changed += $id; Set-Prop $from $id $x.have.version; Set-Prop $to $id ([string]$c.version)
            }
            Set-Prop $State.components $id ([pscustomobject]@{ version = [string]$c.version; files_sha256 = [string]$c.files_sha256; sha256 = [string]$c.sha256; at = (Get-Date).ToString('s') })
            if ([string](Get-Prop $State.skip $id) -eq [string]$c.version) { [void]$State.skip.PSObject.Properties.Remove($id) }   # 12/13 #17: 入れ直した版は，もう戻した版ではない
            $tag = @{ install = '入れた'; repair = '直した' }[$x.action]
            $rec.install_s = [Math]::Round($sw.Elapsed.TotalSeconds, 2)
            Add-Result $tag ('{0} {1}（{2}．{3:N0} ファイル {4}．{5:N1} 秒）' -f $id, $c.version, $x.why, [int]$c.files, (Fmt-MB ([double]$c.installed_bytes)), $sw.Elapsed.TotalSeconds)
        } catch {
            $rec.action = 'failed'
            Add-Result '失敗' ('{0} {1}: {2}（前の版のまま）' -f $id, $c.version, $_.Exception.Message)
            if (-not $script:ExitCode) { $script:ExitCode = $(if ($script:Refused) { 5 } else { 6 }) }
        }
        [void]$Comps.Add([pscustomobject]$rec)
    }
    if ($changed.Count -and -not $script:EngineOnly) {     # 12/19: engines は rollback の記録（last_update）に触らない
        # 12/01: 1 回の update で Sync-Components は 2 回流れる（共通の部品 → この PC の GPU のエンジン）．前は 2 回目が 1 回目の記録を
        # 上書きし，rollback がエンジンだけを戻した（11/15 からの形．日常の家の update-sim で見つけた）．同じ流れの 2 回目は 1 回目の記録に足す
        if ($script:RunLastUpdate) {
            $lu = $script:RunLastUpdate
            foreach ($cid in $changed) { Set-Prop $lu.from $cid (Get-Prop $from $cid); Set-Prop $lu.to $cid (Get-Prop $to $cid) }
            $lu.ids = @(@($lu.ids) + @($changed) | Select-Object -Unique)
        } else {
            # 12/13 #17: release_from＝入れ替える前の版の名前（rollback が全部戻せた時に state の release をこれに戻す）
            $lu = [pscustomobject]@{ at = (Get-Date).ToString('s'); ids = $changed; from = $from; to = $to; command = $Command; release_from = [string]$State.release }
        }
        $script:RunLastUpdate = $lu
        $State.last_update = $lu
    }
    Remove-StageDir
}

# ---------------------------------------------------------------- アイコン
function Get-ShortcutDirs {
    if ($ShortcutDir) { return @{ desktop = (Join-Path $ShortcutDir 'Desktop'); startmenu = (Join-Path $ShortcutDir 'StartMenu\Sync-Strata') } }
    return @{ desktop = [Environment]::GetFolderPath('Desktop'); startmenu = (Join-Path ([Environment]::GetFolderPath('Programs')) 'Sync-Strata') }
}
# 11/21 0.1.4（GitHub Issue #6）: アイコンの名前と説明は Windows の表示の言語で選ぶ（ja・zh．ほかは en）．
# 一覧の name・description が日本語，name_en・name_zh・description_en・description_zh が訳（無ければ日本語のまま）．
# 試しでは $env:SYNC_SHORTCUT_LANG（ja・en・zh）で選べる
function Get-ShortcutLang {
    $l = [string]$env:SYNC_SHORTCUT_LANG
    if ($l -in @('ja', 'en', 'zh')) { return $l }
    $n = ''; try { $n = [string](Get-UICulture).Name } catch { }
    if ($n -like 'ja*') { return 'ja' }
    if ($n -like 'zh*') { return 'zh' }
    return 'en'
}
function Get-ShortcutText($s, [string]$key, [string]$lang, [string]$fallback) {
    $t = ''
    if ($lang -ne 'ja') {
        $t = [string](Get-Prop $s ($key + '_' + $lang) '')
        if (-not $t) { $t = [string](Get-Prop $s ($key + '_en') '') }
    }
    if (-not $t) { $t = [string](Get-Prop $s $key $fallback) }
    return $t
}
function Test-Ansi([string]$t) { $e = [Text.Encoding]::Default; return ($e.GetString($e.GetBytes($t)) -eq $t) }
function Set-Shortcuts($m) {
    $dirs = Get-ShortcutDirs
    $lang = Get-ShortcutLang
    $made = @(); $had = 0; $ws = New-Object -ComObject WScript.Shell
    foreach ($s in @(Get-Prop $m 'shortcuts' @())) {
        $name = Get-ShortcutText $s 'name' $lang ([string]$s.name)
        $target = Join-Path $AppDir (([string]$s.target) -replace '/', '\')
        if (-not (Test-Path -LiteralPath $target)) { Add-Result '飛ばした' ('アイコン「{0}」（行き先 {1} がまだ無い）' -f $name, $s.target); continue }
        # 説明の欄も WScript.Shell がシステムの ANSI の文字コードに落とす（無い字は「?」になる）．落ちる字があれば英語の説明に，それも落ちれば空に
        $desc = Get-ShortcutText $s 'description' $lang $name
        if (-not (Test-Ansi $desc)) {
            $desc = [string](Get-Prop $s 'description_en' (Get-Prop $s 'name_en' ''))
            if (-not (Test-Ansi $desc)) { $desc = '' }
        }
        foreach ($w in @($s.where)) {
            $d = $dirs[[string]$w]; if (-not $d) { continue }
            New-Item -ItemType Directory -Force $d | Out-Null
            $lnk = Join-Path $d ($name + '.lnk')
            if (Test-Path -LiteralPath $lnk) { $had++ }
            # WScript.Shell は道のりもシステムの ANSI の文字コードに落とすので，英語などの Windows では日本語の名前が「?」になり，
            # Save() が失敗して setup が最後まで行かなかった（#6）．英数字の仮の名前で作ってから，Unicode のまま扱える PowerShell で名前を変える．
            # 1 つ作れなくても setup は止めない（注意に出す）
            $tmp = Join-Path $d ('~sync-strata-' + [Guid]::NewGuid().ToString('N') + '.lnk')
            try {
                $sc = $ws.CreateShortcut($tmp)
                $sc.TargetPath = $target; $sc.Arguments = [string](Get-Prop $s 'args' ''); $sc.WorkingDirectory = (Split-Path -Parent $target)
                $icon = Get-Prop $s 'icon'; if ($icon) { $sc.IconLocation = (Join-Path $AppDir ($icon -replace '/', '\')) }
                if ($desc) { $sc.Description = $desc }
                $sc.Save()
                Move-Item -LiteralPath $tmp -Destination $lnk -Force
                $made += $lnk
            } catch {
                Add-Result '注意' ('アイコン「{0}」を作れなかった: {1}' -f $name, $_.Exception.Message)
                Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
            }
        }
    }
    $State.shortcuts = @(@($State.shortcuts) + $made | Select-Object -Unique)
    if ($made.Count) { Add-Result $(if ($had -eq $made.Count) { 'そろえた' } else { '作った' }) ('アイコン {0} 個（うち前からあった {1} 個は同じ中身で書き直した: {2}）' -f $made.Count, $had, (($made | ForEach-Object { Split-Path -Leaf $_ }) -join '，')) }
}

# ---------------------------------------------------------------- モデルの置き場
# 11/15 S2: 並びはモデルの一覧（入れた chat の部品の models\models.dist.json）から読む: pack は models の local_dir のフォルダー
# （pending は除く．MANIFEST.json の大きさまで確かめる），共通の部品は shared の（任意でない）ファイルを models_dir からの道のりで．
# 一覧が無いとき（古い版）は下の既定の並び（一覧と同じ: native-gguf\・mtp-rt\・tokenizer\）．
$DefaultPacks = @('sync-s-sb', 'sync-r1q2-sb')
$SharedParts = @(
    @{ name = 'native-gguf'; files = @('native-gguf\Qwen3.8-Flash-Next-Sync-common.gguf') },
    @{ name = 'mtp-rt'; files = @('mtp-rt\experts.bin', 'mtp-rt\dense.bin', 'mtp-rt\draft_vocab.bin') },
    @{ name = 'tokenizer'; files = @('tokenizer\vocab.json') }
)
function Get-ModelLayout {
    $cat = Join-Path $AppBin 'chat\models\models.dist.json'
    if (-not (Test-Path -LiteralPath $cat)) { return @{ packs = $DefaultPacks; shared = $SharedParts; models = @() } }
    $c = Read-JsonFile $cat
    $models = @($c.models | Where-Object { -not (Get-Prop $_ 'pending' $false) })
    $packs = @($models | ForEach-Object { [string]$_.local_dir } | Where-Object { $_ } | Select-Object -Unique)
    $shared = @($c.shared | Where-Object { -not (Get-Prop $_ 'optional' $false) } | ForEach-Object {
        $e = $_
        @{ name = [string]$e.id; files = @($e.files | ForEach-Object { (Join-Path ([string]$e.local_dir) ([string]$_.path)) -replace '/', '\' -replace '^\.\\', '' }) }
    })
    return @{ packs = $packs; shared = $shared; models = $models }
}
function Test-FitqV2Pack([string]$pkDir, $modelEntry = $null) {
    if (-not (Test-Path -LiteralPath $pkDir -PathType Container)) { return $false }
    # (1) If catalog lists explicit files[] for this model, verify every listed file (or its declared split parts[]) with byte check.
    $catFiles = if ($null -ne $modelEntry) { @(Get-Prop $modelEntry 'files' @()) } else { @() }
    if ($catFiles.Count -gt 0) {
        $allOk = $true
        foreach ($f in $catFiles) {
            $rel = [string](Get-Prop $f 'path' '')
            if (-not $rel) { continue }
            $fp = Join-Path $pkDir ($rel -replace '/', '\')
            if (Test-Path -LiteralPath $fp -PathType Leaf) {
                $b = Get-Prop $f 'bytes'
                if ($null -ne $b -and [int64]$b -gt 0 -and (Get-Item -LiteralPath $fp).Length -ne [int64]$b) { $allOk = $false; break }
                continue
            }
            $parts = @(Get-Prop $f 'parts' @())
            if ($parts.Count -gt 0) {
                $partsOk = $true
                foreach ($pt in $parts) {
                    $pp = Join-Path $pkDir (([string](Get-Prop $pt 'path' '')) -replace '/', '\')
                    if (-not (Test-Path -LiteralPath $pp -PathType Leaf)) { $partsOk = $false; break }
                    $pb = Get-Prop $pt 'bytes'
                    if ($null -ne $pb -and [int64]$pb -gt 0 -and (Get-Item -LiteralPath $pp).Length -ne [int64]$pb) { $partsOk = $false; break }
                }
                if (-not $partsOk) { $allOk = $false; break }
                continue
            }
            $allOk = $false; break
        }
        if ($allOk) { return $true }
    }
    # (2) FITQ v2 marker check (Balt v2 / split v3 packs without MANIFEST.json or with empty catalog files[]):
    # requires fitq_pack_meta.json (valid JSON) + non-empty experts.v3.bin or experts.v3.bin.part00.
    $metaPath = Join-Path $pkDir 'fitq_pack_meta.json'
    if (-not (Test-Path -LiteralPath $metaPath -PathType Leaf)) { return $false }
    try { [void](Read-JsonFile $metaPath) } catch { return $false }
    foreach ($binName in @('experts.v3.bin', 'experts.v3.bin.part00')) {
        $bp = Join-Path $pkDir $binName
        if ((Test-Path -LiteralPath $bp -PathType Leaf) -and (Get-Item -LiteralPath $bp).Length -gt 0) {
            # If catalog files[] was provided and had a specific size for experts.v3.bin (and not a stub), ensure exact file wasn't truncated.
            if ($catFiles.Count -gt 0) {
                $matchF = @($catFiles | Where-Object { [string](Get-Prop $_ 'path' '') -eq $binName } | Select-Object -First 1)
                if ($matchF.Count -gt 0) {
                    $eb = Get-Prop $matchF[0] 'bytes'
                    if ($null -ne $eb -and [int64]$eb -gt 0 -and (Get-Item -LiteralPath $bp).Length -ne [int64]$eb) { return $false }
                }
            }
            return $true
        }
    }
    return $false
}
function Test-ModelsDir([string]$d) {
    $r = [pscustomobject]@{ dir = $d; packs = @(); missing_shared = @() }
    if (-not $d -or -not (Test-Path -LiteralPath $d -PathType Container)) { return $r }
    $lay = Get-ModelLayout
    foreach ($pk in $lay.packs) {
        $pkDir = Join-Path $d $pk
        if (-not (Test-Path -LiteralPath $pkDir -PathType Container)) { continue }
        $mp = Join-Path $pkDir 'MANIFEST.json'
        $ok = $false
        if (Test-Path -LiteralPath $mp -PathType Leaf) {
            $ok = $true
            try {
                $files = (Read-JsonFile $mp).files
                foreach ($pr in $files.PSObject.Properties) {
                    $fp = Join-Path $pkDir ($pr.Name -replace '/', '\')
                    if (-not (Test-Path -LiteralPath $fp)) { $ok = $false; break }
                    $b = Get-Prop $pr.Value 'bytes'
                    if ($null -ne $b -and (Get-Item -LiteralPath $fp).Length -ne [int64]$b) { $ok = $false; break }
                }
            } catch { $ok = $false }
        } else {
            $me = @($lay.models | Where-Object { [string]$_.local_dir -eq $pk } | Select-Object -First 1)
            $ok = Test-FitqV2Pack $pkDir $(if ($me.Count) { $me[0] } else { $null })
        }
        if ($ok) { $r.packs += $pk }
    }
    foreach ($s in $lay.shared) {
        foreach ($f in $s.files) { if (-not (Test-Path -LiteralPath (Join-Path $d $f))) { $r.missing_shared += $s.name; break } }
    }
    return $r
}
function Get-ModelCandidates {
    $c = New-Object Collections.Generic.List[string]
    if ($env:SYNC_MODELS) { $c.Add($env:SYNC_MODELS) }
    if ($script:DistRoot) { $c.Add((Join-Path $script:DistRoot 'models')); $c.Add((Join-Path (Split-Path -Parent $script:DistRoot) 'models')) }
    $c.Add((Join-Path $SyncHome 'models')); $c.Add((Join-Path $AppDir 'models'))
    foreach ($u in 'Downloads', 'Desktop', 'Documents', '') {
        $b = if ($u) { Join-Path $env:USERPROFILE $u } else { $env:USERPROFILE }
        foreach ($x in @(Get-ChildItem -LiteralPath $b -Directory -ErrorAction SilentlyContinue)) { $c.Add((Join-Path $x.FullName 'models')) }
    }
    $skip = '^(Windows|Program Files.*|ProgramData|\$.*|System Volume Information|Recovery|PerfLogs|Users)$'
    foreach ($dr in [IO.DriveInfo]::GetDrives()) {
        if ($dr.DriveType -ne 'Fixed' -or -not $dr.IsReady) { continue }
        $root = $dr.RootDirectory.FullName
        $c.Add((Join-Path $root 'models'))
        foreach ($a in @(Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -notmatch $skip })) {
            $c.Add((Join-Path $a.FullName 'models'))
            foreach ($b in @(Get-ChildItem -LiteralPath $a.FullName -Directory -ErrorAction SilentlyContinue)) { $c.Add((Join-Path $b.FullName 'models')) }
        }
    }
    return $c
}
# 11/15 夜: 対応環境の調べ（入れること自体は止めない．結果を最後の一覧に出す）．中身は起動の道具の sync env（sync_env.py）
function Show-EnvCheck {
    $py = Join-Path $AppBin 'python\python.exe'; $sy = Join-Path $AppBin 'launcher\sync.py'
    if (-not ((Test-Path -LiteralPath $py) -and (Test-Path -LiteralPath $sy))) { return }
    try {
        $env:SYNC_HOME = $SyncHome
        $line = & $py -s -X utf8 $sy env --json --ascii 2>$null | Select-Object -Last 1
        $j = $line | ConvertFrom-Json
        if ($j.ok) { Add-Result '対応' 'この PC で使えます' } else { Add-Result '対応外' 'この PC では使えません（アプリは入れました）' }
        foreach ($b in @($j.blockers)) { if ($b) { Add-Result '対応外' ([string]$b.text) } }
        foreach ($w in @($j.warnings) + @($j.notes)) { if ($w) { Add-Result '注意' ([string]$w.text) } }
    } catch { Add-Result '注意' ('対応環境を調べられませんでした: ' + $_.Exception.Message) }
}
function Get-MoveJournal {
    # 12/19 エンジン 3（0.3.0 P3a-i．design-0300\move-lock-table-e3.md の 9a・9c）: 起動の道具の「データの置き場の移動」の日誌
    # （<SYNC_HOME>\models-state\move.json）．済んでいない移動（確かめ中は 120 秒まで・写している・切り替え・古い方を消している）なら
    # @{ active = $true; dest = <新しい置き場> }．日誌があるのに読めない時も active（断る側に倒す）．無い・済み・取り消し済みは $null
    $p = Join-Path $SyncHome 'models-state\move.json'
    if (-not (Test-Path -LiteralPath $p)) { return $null }
    $j = $null
    try { $j = Read-JsonFile $p } catch { return @{ active = $true; dest = '' } }
    if ($null -eq $j) { return @{ active = $true; dest = '' } }
    $st = [string](Get-Prop $j 'state' '')
    $on = @('copying', 'switching', 'cleaning') -contains $st
    if ($st -eq 'checking') {
        $at = 0.0; [void][double]::TryParse([string](Get-Prop $j 'started_at' 0), [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$at)
        $on = ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - $at) -le 120
    }
    if (-not $on) { return $null }
    return @{ active = $true; dest = [string](Get-Prop $j 'dest' '') }
}
function Find-Models {
    if (Get-MoveJournal) {      # P3a-i（表の 9a）: 移動の途中は，古い方にも新しい方にも一部しか無い事がある．探さず，models_dir も書かない
        Add-Result '飛ばした' 'モデルの置き場を探す（データの置き場の移動が済んでいない．終わってから setup を流し直すと探す）'; return
    }
    $settings = if (Test-Path -LiteralPath $SettingsPath) { Read-JsonFile $SettingsPath } else { [pscustomobject]@{} }
    $cur = [string](Get-Prop $settings 'models_dir' 'auto')
    $sw = [Diagnostics.Stopwatch]::StartNew()
    if ($ModelsDir) {
        $found = Test-ModelsDir ([IO.Path]::GetFullPath($ModelsDir))
        if (-not $found.packs.Count) { Add-Result '注意' ('指したモデルの置き場 {0} にはまだモデルが無い（書いておくので，アプリの案内で落とせる）' -f $found.dir) }
    } elseif ($cur -ne 'auto' -and (Test-ModelsDir $cur).packs.Count) {
        $t = Test-ModelsDir $cur
        Add-Result '飛ばした' ('モデルの置き場（設定のまま {0}．pack: {1}）' -f $cur, ($t.packs -join '，'))
        return
    } elseif ($NoModelSearch) {
        Add-Result '飛ばした' 'モデルの置き場を探す（-NoModelSearch）'; return
    } else {
        $found = $null; $n = 0
        foreach ($d in (Get-ModelCandidates | Select-Object -Unique)) {
            $n++
            if (-not (Test-Path -LiteralPath $d -PathType Container)) { continue }
            $t = Test-ModelsDir $d
            if ($t.packs.Count) { $found = $t; break }
        }
        if (-not $found) {
            Add-Result 'なし' ('モデルの置き場は見つからなかった（{0} か所を {1:N1} 秒で見た．アプリの最初の画面の案内で落とす）' -f $n, $sw.Elapsed.TotalSeconds)
            return
        }
    }
    if ($cur -ne $found.dir) {
        Set-Prop $settings 'models_dir' $found.dir
        Write-JsonFile $settings $SettingsPath
    }
    $miss = if ($found.missing_shared.Count) { '．足りない共通の部品: ' + ($found.missing_shared -join '，') } else { '' }
    Add-Result '見つけた' ('モデルの置き場 {0}（pack: {1}{2}．settings.json の models_dir に書いた．落とし直さない）' -f $found.dir, ($(if ($found.packs.Count) { $found.packs -join '，' } else { 'なし' })), $miss)
}

# ---------------------------------------------------------------- dsh の設定のひな形（無いときだけ作る．ある物は触らない）
function Set-DshProfile {
    $tpl = Join-Path $AppBin 'pack\dsh-profile'
    if (-not (Test-Path -LiteralPath $tpl)) { return }
    $dst = Join-Path $SyncHome 'dsh-home\profiles\web'
    $made = @()
    foreach ($f in @(Get-ChildItem -LiteralPath $tpl -File)) {
        $name = $f.Name -replace '\.template$', ''
        $p = Join-Path $dst $name
        if (Test-Path -LiteralPath $p) { continue }
        New-Item -ItemType Directory -Force $dst | Out-Null
        $text = [IO.File]::ReadAllText($f.FullName, [Text.Encoding]::UTF8)
        [IO.File]::WriteAllText($p, $text, $Utf8)
        $made += $name
    }
    if ($made.Count) { Add-Result '作った' ('dsh の設定 {0}（{1}）' -f ($made -join '，'), $dst) } else { Add-Result '飛ばした' 'dsh の設定（もうある．触らない）' }
}

# ---------------------------------------------------------------- 入口（update.cmd・uninstall.cmd）
# 入れた先の update.cmd と uninstall.cmd は，入れ替えの途中で自分が書き換わらないよう，本体の写しを %TEMP% に置いて流す．
$StubTemplate = @'
@echo off
rem Sync-Strata: {0}. Runs a copy of the installer from %TEMP%, so that it can replace (or remove) this folder.
rem Everything is in one block: cmd has read it all before the installer changes or removes this file.
setlocal EnableDelayedExpansion
(
  set "SS_TMP=%TEMP%\SyncStrata-installer-%RANDOM%%RANDOM%"
  cd /d "%TEMP%"
  mkdir "!SS_TMP!" >nul 2>nul
  copy /y "%~dp0app\pack\installer.ps1" "!SS_TMP!\installer.ps1" >nul
  if errorlevel 1 (
    echo The installer is missing: run setup.cmd from the downloaded folder again.
    if not "%SS_NOPAUSE%"=="1" pause
    exit /b 1
  )
  powershell.exe -NoProfile -ExecutionPolicy Bypass -File "!SS_TMP!\installer.ps1" {1} -AppDir "%~dp0." %*
  set "SS_RC=!ERRORLEVEL!"
  rmdir /s /q "!SS_TMP!" >nul 2>nul
  if not "%SS_NOPAUSE%"=="1" pause
  exit /b !SS_RC!
)
'@
function Set-Stubs {
    $made = @()
    foreach ($x in @(@('update', 'update (only the changed parts)'), @('uninstall', 'uninstall'), @('rollback', 'go back to the version before the last update'))) {
        $p = Join-Path $AppDir ($x[0] + '.cmd')
        # 11/17 H: update.cmd は部品 pack の update.cmd（1 本で動く更新の道具．新しい一覧と新しい配布の道具を取ってから入れ替える）をそのまま写す
        $packUpd = Join-Path $AppBin 'pack\update.cmd'
        if ($x[0] -eq 'update' -and (Test-Path -LiteralPath $packUpd)) {
            $bytes = [IO.File]::ReadAllBytes($packUpd)
            if ((Test-Path -LiteralPath $p) -and ([Convert]::ToBase64String([IO.File]::ReadAllBytes($p)) -eq [Convert]::ToBase64String($bytes))) { continue }
            [IO.File]::WriteAllBytes($p, $bytes)
            $made += 'update.cmd'
            continue
        }
        $text = ($StubTemplate -replace '\{0\}', $x[1] -replace '\{1\}', $x[0]) -replace "`r?`n", "`r`n"
        if ((Test-Path -LiteralPath $p) -and ([IO.File]::ReadAllText($p) -eq $text)) { continue }
        [IO.File]::WriteAllText($p, $text, (New-Object Text.ASCIIEncoding))
        $made += ($x[0] + '.cmd')
    }
    if ($made.Count) { Add-Result '作った' ('入口 {0}' -f ($made -join '，')) }
}

# ---------------------------------------------------------------- ユーザー PATH 登録（0.3.1 P1-2: sync コマンド）
function Send-EnvChangeBroadcast {
    try {
        if (-not ('SyncStrata.NativeEnv' -as [type])) {
            Add-Type -Namespace SyncStrata -Name NativeEnv -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("user32.dll", SetLastError = true, CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
public static extern System.IntPtr SendMessageTimeoutW(
    System.IntPtr hWnd, uint Msg, System.UIntPtr wParam, string lParam,
    uint fuFlags, uint uTimeout, out System.UIntPtr lpdwResult);
'@ -ErrorAction Stop | Out-Null
        }
        $res = [UIntPtr]::Zero
        [void][SyncStrata.NativeEnv]::SendMessageTimeoutW([IntPtr]0xffff, 0x001A, [UIntPtr]::Zero, 'Environment', 0x0002, 2000, [ref]$res)
    } catch { }
}

function Set-UserPath {
    $launcherDir = [IO.Path]::GetFullPath((Join-Path $AppBin 'launcher')).TrimEnd('\')
    $syncCmd = Join-Path $launcherDir 'sync.cmd'
    if (-not (Test-Path -LiteralPath $launcherDir)) { return }
    if ($NoPath) {
        Add-Result '飛ばした' ("ユーザー PATH への登録（-NoPath 指定．コマンド実行はフルパス: `"$syncCmd`"）")
        return
    }
    try {
        $regKey = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $true)
        if ($null -eq $regKey) { $regKey = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey('Environment') }
        try {
            $raw = [string]$regKey.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
            $kind = [Microsoft.Win32.RegistryValueKind]::ExpandString
            if ($regKey.GetValueNames() -contains 'Path') {
                try { $kind = $regKey.GetValueKind('Path') } catch { $kind = [Microsoft.Win32.RegistryValueKind]::ExpandString }
            }
            $parts = @($raw -split ';' | Where-Object { $_ -and $_.Trim() -ne '' })
            $normTarget = $launcherDir.ToLowerInvariant()
            $exists = $false
            foreach ($p in $parts) {
                $exp = [Environment]::ExpandEnvironmentVariables($p.Trim()).TrimEnd('\').ToLowerInvariant()
                if ($exp -eq $normTarget) { $exists = $true; break }
            }
            if (-not $exists) {
                $newParts = @($parts) + @($launcherDir)
                $newVal = ($newParts -join ';')
                if ($kind -ne [Microsoft.Win32.RegistryValueKind]::ExpandString -and $newVal.Contains('%')) {
                    $kind = [Microsoft.Win32.RegistryValueKind]::ExpandString
                }
                $regKey.SetValue('Path', $newVal, $kind)
                Send-EnvChangeBroadcast
                Set-Prop $State 'path_entry' $launcherDir
                Add-Result '登録した' ("ユーザー PATH に追加: $launcherDir（新しいコマンドプロンプト / PowerShell を開き直すと sync が使えます。今すぐ使う場合はフルパス: `"$syncCmd`"）")
            } else {
                Set-Prop $State 'path_entry' $launcherDir
                Add-Result '確認' ("ユーザー PATH 登録済み: $launcherDir（新しいコマンドプロンプト / PowerShell を開き直すと sync が使えます。今すぐ使う場合はフルパス: `"$syncCmd`"）")
            }
        } finally {
            $regKey.Close()
        }
    } catch {
        Add-Result '注意' ("ユーザー PATH への登録を飛ばしました（$($_.Exception.Message)）。sync を使う場合はフルパスで実行してください: `"$syncCmd`"")
    }
}

function Remove-UserPath {
    $entry = [string](Get-Prop $State 'path_entry' '')
    if (-not $entry) { $entry = Join-Path $AppBin 'launcher' }
    if (-not $entry) { return }
    try {
        $normTarget = [IO.Path]::GetFullPath($entry).TrimEnd('\').ToLowerInvariant()
        $regKey = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $true)
        if ($null -eq $regKey) { return }
        try {
            if (-not ($regKey.GetValueNames() -contains 'Path')) { return }
            $raw = [string]$regKey.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
            $kind = [Microsoft.Win32.RegistryValueKind]::ExpandString
            try { $kind = $regKey.GetValueKind('Path') } catch { }
            $parts = @($raw -split ';' | Where-Object { $_ -and $_.Trim() -ne '' })
            $kept = @()
            $removed = $false
            foreach ($p in $parts) {
                $exp = [Environment]::ExpandEnvironmentVariables($p.Trim()).TrimEnd('\').ToLowerInvariant()
                if ($exp -eq $normTarget) { $removed = $true; continue }
                $kept += $p
            }
            if ($removed) {
                $regKey.SetValue('Path', ($kept -join ';'), $kind)
                Send-EnvChangeBroadcast
                Add-Result '消した' "ユーザー PATH から削除: $entry"
            }
        } finally {
            $regKey.Close()
        }
    } catch {
        Add-Result '注意' ("ユーザー PATH の片づけを飛ばしました: $($_.Exception.Message)")
    }
}

function Clear-RollbackArtifacts([string]$targetRelease) {
    # 12/30 (P0-3): Strip legacy persistent dsh-pwsh-pool block from cordis.patch.yml so v0.2.x never sees disabled pwsh-sandbox / missing plugin.
    try {
        $settings = if (Test-Path -LiteralPath $SettingsPath) { Read-JsonFile $SettingsPath } else { $null }
        $dshHome = [string](Get-Prop $settings 'dsh_home' '')
        if (-not $dshHome -or $dshHome -eq 'auto') { $dshHome = Join-Path $SyncHome 'dsh-home' }
        $cordisPatch = Join-Path $dshHome 'profiles\web\cordis.patch.yml'
        if (Test-Path -LiteralPath $cordisPatch) {
            $raw = [IO.File]::ReadAllText($cordisPatch, [Text.Encoding]::UTF8)
            $beginMark = '# >>> sync-strata: pwsh worker pool (dsh-pwsh-pool). The launcher rewrites this block on every start; do not edit.'
            $endMark = '# <<< sync-strata: pwsh worker pool'
            $a = $raw.IndexOf($beginMark, [StringComparison]::Ordinal)
            if ($a -ge 0) {
                $b = $raw.IndexOf($endMark, $a, [StringComparison]::Ordinal)
                $head = $raw.Substring(0, $a).TrimEnd("`r", "`n")
                $tail = if ($b -ge 0) { $raw.Substring($b + $endMark.Length).TrimStart("`r", "`n") } else { '' }
                $nl = if ($raw.Contains("`r`n")) { "`r`n" } else { "`n" }
                $cleaned = if ($head -and $tail) { $head + $nl + $tail } elseif ($head) { $head + $nl } else { $tail }
                [IO.File]::WriteAllText("$cordisPatch.tmp", $cleaned, $Utf8)
                Move-Item -LiteralPath "$cordisPatch.tmp" $cordisPatch -Force
                Add-Result '掃除' 'dsh の cordis.patch.yml から dsh-pwsh-pool の塊を外した'
            }
        }
    } catch { Add-Result '注意' ('cordis.patch.yml の片づけを飛ばした: ' + $_.Exception.Message) }

    # 12/30 (P1-4): Reset stale run\effort-map.json and remove run\head-model-name.txt so rolled-back v0.2.x never remaps off->low on Sync/Melc.
    try {
        $runDir = Join-Path $SyncHome 'run'
        $emPath = Join-Path $runDir 'effort-map.json'
        if (Test-Path -LiteralPath $emPath) {
            [IO.File]::WriteAllText("$emPath.tmp", '{"model": "", "map": {}}', $Utf8)
            Move-Item -LiteralPath "$emPath.tmp" $emPath -Force
            Add-Result '掃除' 'run\effort-map.json を空に戻した'
        }
        $hmPath = Join-Path $runDir 'head-model-name.txt'
        if (Test-Path -LiteralPath $hmPath) {
            Remove-Item -LiteralPath $hmPath -Force -ErrorAction SilentlyContinue
            Add-Result '掃除' 'run\head-model-name.txt を消した'
        }
    } catch { Add-Result '注意' ('run の古いファイルの片づけを飛ばした: ' + $_.Exception.Message) }

    # 12/30 (P1-4): Warn if settings.json pins a model ID missing from the rolled-back catalog.
    try {
        if (Test-Path -LiteralPath $SettingsPath) {
            $stSet = Read-JsonFile $SettingsPath
            $selModel = [string](Get-Prop $stSet 'model' 'auto')
            $catPath = Join-Path $AppBin 'chat\models\models.dist.json'
            if ($selModel -and $selModel -ne 'auto' -and (Test-Path -LiteralPath $catPath)) {
                $catIds = @((Read-JsonFile $catPath).models | ForEach-Object { [string]$_.id })
                if ($catIds.Count -and ($catIds -notcontains $selModel)) {
                    Add-Result '注意' ('設定のモデル「{0}」は戻した版（{1}）の一覧にありません（起動時は別のモデルに自動で切り替わります．必要なら sync settings set model auto を流してください）' -f $selModel, $(if ($targetRelease) { $targetRelease } else { '前の版' }))
                }
            }
        }
    } catch { }
}

# ---------------------------------------------------------------- 命令
function Write-Summary {
    Say ''
    Say ('結果（{0}．{1:N1} 秒）:' -f $Command, $Clock.Elapsed.TotalSeconds)
    foreach ($l in $Results) { Say $l }
    if ($Report) {
        $o = [ordered]@{ command = $Command; exit = [int]$script:ExitCode; seconds = [Math]::Round($Clock.Elapsed.TotalSeconds, 2); lines = @($Results); components = @($Comps) }
        Write-JsonFile ([pscustomobject]$o) $Report
    }
}

$script:ExitCode = 0; $script:Refused = $false; $script:DistRoot = $null
try {
    if ($AppDir.Length -gt 80) { Say "注意: 入れる先の道のりが長い（$($AppDir.Length) 字）．dsh の部品は Windows の 260 字の上限に近いので，短い場所を勧める．" }
    if ($Command -ne 'status') {     # 12/19（P1a-b）: 書く命令は 1 つずつ
        $lw = 0
        if ($Command -eq 'engines') { $lw = 60; if ($env:SYNC_INSTALL_LOCK_WAIT -match '^\d+$') { $lw = [int]$env:SYNC_INSTALL_LOCK_WAIT } }
        if (-not (Enter-InstallLock $lw)) {
            $script:ExitCode = 9
            throw 'ほかの Sync-Strata の配布の道具（setup・update・rollback・uninstall・engines）が，同じ入れ先で流れています．終わってから，もう一度流してください．'
        }
        # P1a-c（エンジン 2 の低 1）: 記録（state.json）は鍵を取った後に読み直す．スクリプトの頭で読んだ物は，鍵を待つ間に前の持ち主
        # （別の engines・update）が書いた記録を知らない．そのまま終わりに書くと，前の持ち主の記録を消す
        $State = Read-State
        Read-EnginesDir
        # P3b: 前の回が「エンジンを移している最中」で落ちていたら，まず終わらせる（uninstall は，終わらなくても消しに進む）
        if ($Command -eq 'uninstall') { try { Complete-EnginesMove } catch { Add-Result '注意' ('エンジンの置き場の移動の続きは終わらなかった: ' + $_.Exception.Message) } }
        else { Complete-EnginesMove }
    }
    switch ($Command) {
        'setup' {
            if (-not $Source) { throw 'setup には -Source（版の一覧の置き場）が要る．setup.cmd から流してください．' }
            if ($Source -notmatch '^https?://') { $script:DistRoot = Split-Path -Parent ([IO.Path]::GetFullPath($Source).TrimEnd('\')) }
            Say "Sync-Strata の setup: 入れる先 $AppDir"
            $feed = Open-Feed $Source
            New-Item -ItemType Directory -Force $AppBin, $StateDir | Out-Null
            # 11/21 0.1.4（GitHub Issue #6）: 部品を入れた後の仕上げ（アイコン・dsh の設定・モデル探し・対応環境の調べ）のどれかが失敗しても，
            # 更新・前の版に戻す・消すが見る記録（state.json）は必ず書く．前は最後の 1 行だったので，英語などの Windows でアイコンの作成が
            # 失敗すると記録が残らず，入れたのに update.cmd と画面の「更新」が「入っていない」と言っていた．
            # 何も入れずに終わった（動いているので止めた）入れ先で記録が無かったときは，空の記録を作らない（作ると全部を落とし直す更新になる）
            try {
                Sync-Components $feed $false
                # 12/19（0.3.0）: モデルの置き場を先に探す（入れるエンジンは，手元にあるモデルの形で決まる．前は部品を全部入れた後だった）
                # P1a-b（エンジン 2 の低 3）: ここで誤りが出ても（壊れた settings.json など），エンジン・版の名前・入口・アイコンまで進む（#6 の直しの向き）
                if ($script:ExitCode -ne 7) {
                    try { New-Item -ItemType Directory -Force $SyncHome | Out-Null; Find-Models }
                    catch { Add-Result '注意' ('モデルの置き場を調べられませんでした（エンジンは，アプリでモデルを取る時に入ります）: ' + $_.Exception.Message) }
                    $script:ModelShapes = @(Get-ModelShapes)
                }
                $script:EngineVariant = Get-EngineVariant
                if ($script:EngineVariant -and $script:ExitCode -ne 7) { Sync-Components $feed $false $true }
                elseif (-not $script:EngineVariant) { Add-Result '飛ばした' 'エンジン（この PC の GPU に合う物が無い．下の「対応外」を見る）' }
                if (-not $script:ExitCode) { $State.release = [string]$feed.m.release; [void]$State.PSObject.Properties.Remove('rolled_back'); Save-Manifest $feed }     # 12/01: 途中で失敗した回は，版の名前を新しくしない．12/13 #17: 入れ直したら「戻した版」の印も消す
                if ($script:ExitCode -ne 7) {
                    Set-Stubs
                    Set-UserPath
                    $State.feed = Get-Prop $feed.m 'update_feed' ''
                    if (-not $NoShortcuts) { Set-Shortcuts $feed.m }
                    New-Item -ItemType Directory -Force $SyncHome | Out-Null
                    Set-DshProfile
                    Show-EnvCheck
                }
            } finally {
                if ($script:ExitCode -ne 7 -or @($State.components.PSObject.Properties).Count -gt 0 -or (Test-Path -LiteralPath $StatePath)) { Write-JsonFile $State $StatePath }
            }
        }
        'update' {
            if (-not (Test-Path -LiteralPath $StatePath)) { throw "Sync-Strata が入っていない（$AppDir）．先に setup.cmd を流してください．" }
            if (-not $Source) {
                $s = if (Test-Path -LiteralPath $SettingsPath) { Read-JsonFile $SettingsPath } else { $null }
                $Source = [string](Get-Prop $s 'update_feed' 'auto')
                if (-not $Source -or $Source -eq 'auto') { $Source = [string]$State.feed }
            }
            if (-not $Source) { throw '更新の置き場が決まっていない: settings.json の update_feed にフォルダーか URL を書くか，update.cmd -Source <置き場> で．' }
            Say "Sync-Strata の update: 置き場 $Source"
            if (Get-MoveJournal) { Add-Result '注意' 'データの置き場の移動が済んでいません（終わらせるのは sync models move --resume，取り消しは --abort）．更新は進めます．' }     # P3b（表の 4）
            $feed = Open-Feed $Source
            # 12/30 (P1-2c): Direct installer.ps1 update downgrade refusal guard (aligned 1:1 with update_core.py is_older).
            $curRel = [string](Get-Prop $State 'release' '')
            $newRel = [string](Get-Prop $feed.m 'release' '')
            if (Test-IsOlderVersion $newRel $curRel) {
                Say ('   置き場の版 {0} は，いまの版 {1} より古いので何も入れ替えません．前の版に戻すときは rollback.cmd を流してください．' -f $newRel, $curRel)
                Add-Result '飛ばした' ('置き場の版 {0} は，いまの版 {1} より古いので何も入れ替えません（前の版に戻すときは rollback.cmd）' -f $newRel, $curRel)
                break
            }
            # 12/01: 前の update が途中で失敗していて，同じ版の続きなら，前の記録に足す（前は 2 回目の分だけになり，rollback が 1 回目の
            # 部品を戻さなかった）
            $old = $State.last_update
            if ($old -and (Get-Prop $old 'incomplete' $false) -and [string](Get-Prop $old 'release') -eq [string]$feed.m.release) { $script:RunLastUpdate = $old }
            Sync-Components $feed $true
            $script:EngineVariant = Get-EngineVariant
            if ($script:ExitCode -ne 7 -and (Resolve-EngineVariant $feed)) { Sync-Components $feed $true $true }   # 12/04: 飛ばす時は言う
            if (-not $script:ExitCode) { $State.release = [string]$feed.m.release; [void]$State.PSObject.Properties.Remove('rolled_back'); Save-Manifest $feed }     # 12/01: 途中で失敗した回は，版の名前を新しくしない．12/13 #17: 入れ直したら「戻した版」の印も消す
            if ($script:RunLastUpdate) {
                Set-Prop $script:RunLastUpdate 'release' ([string]$feed.m.release)
                Set-Prop $script:RunLastUpdate 'incomplete' ([bool]$script:ExitCode)
            }
            if ($script:ExitCode -ne 7) { Set-Stubs }      # 11/17 H: 新しい部品 pack の update.cmd を入れた先へ（前は setup のときだけ）
            if ($script:ExitCode -ne 7) { Show-EngineMismatch $feed.m }     # P1a-b: 版が合わないエンジン（この PC の GPU と違う世代の物）を知らせる
            Write-JsonFile $State $StatePath
        }
        'engines' {
            # 12/19 エンジン 3（0.3.0．本人 12/19 10:33・10:52）: GPU 別のエンジンの部品を，指した物だけ入れる（モデルを取る時に起動の道具が呼ぶ）．
            # アプリは動いたままでよい（指した部品のフォルダーの exe が動いている時だけ断る）．入っている版の一覧だけを受ける（別の版の
            # エンジンを新しい serve・古い serve と混ぜない）．zip の大きさと sha256 は一覧と照らす（Get-Archive）
            if (-not (Test-Path -LiteralPath $StatePath)) { throw "Sync-Strata が入っていない（$AppDir）．先に setup.cmd を流してください．" }
            if ($MoveTo) {
                # 12/19 エンジン 3（0.3.0 P3b）: GPU 別のエンジンの部品の置き場を移す（記録 state.json の engines_dir）．-Engines は要らない
                Say ('Sync-Strata の engines（移す）: {0}' -f $MoveTo)
                [void](Move-Engines $MoveTo)
                break
            }
            $script:EngineOnly = @(([string]$Engines) -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
            if (-not $script:EngineOnly.Count) { throw 'engines には -Engines <部品の名前>（, 区切り）が要る．' }
            if ($Remove) {
                # 12/19 エンジン 3（0.3.0 P2b．本人 12/19 10:33・10:52）: 指した GPU 別のエンジンの部品を消す．共通の部分（engine）や，名前が
                # engine-<…> の形でない物は断る．その部品のフォルダーの exe が動いていれば消さない（7）．「その形のモデルが手元にあるか」は
                # 起動の道具（sync engines rm）が確かめる．一覧（manifest）は要らない
                foreach ($eid in $script:EngineOnly) {
                    if ($eid -notmatch '^engine-[A-Za-z0-9._-]+$') { $script:Refused = $true; throw "GPU 別のエンジンの部品の名前ではない: $eid" }
                }
                # P2-b（エンジン 2 の p2b の小 1）: 入れた版の一覧の写しがある時は，その名前が「GPU の種類の無い部品」として載っていれば断る
                # （名前の形だけでは見分けられない共通の部品）．一覧に無い名前（前の版のエンジンの残り）は消せる
                $ml = $null
                $mlp = Join-Path $StateDir 'manifest.json'
                if (Test-Path -LiteralPath $mlp) { try { $ml = Read-JsonFile $mlp } catch { $ml = $null } }
                if ($ml) {
                    foreach ($eid in $script:EngineOnly) {
                        $hit = @($ml.components | Where-Object { [string]$_.id -eq $eid })
                        if ($hit.Count -and -not [string](Get-Prop $hit[0] 'variant' '')) { $script:Refused = $true; throw "GPU 別のエンジンの部品ではない: $eid" }
                    }
                }
                Say ('Sync-Strata の engines（消す）: {0}' -f ($script:EngineOnly -join '，'))
                $script:GuardIds = $script:EngineOnly
                if (Assert-NotRunning '消し') {
                    foreach ($eid in $script:EngineOnly) {
                        $dir = Get-PartDir $eid
                        if (-not ((Test-Path -LiteralPath $dir) -or $null -ne (Get-Prop $State.components $eid))) { Add-Result '飛ばした' ('{0}（入っていない）' -f $eid); continue }
                        try {
                            $bytes = [int64]0
                            if (Test-Path -LiteralPath $dir) { $bytes = [int64](@(Get-ChildItem -LiteralPath $dir -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum) }
                            Remove-Tree $dir
                            try { Remove-Tree (Get-PartPrev $eid) } catch { }
                            foreach ($f in @("$eid.scan.tsv", "prev-$eid.scan.tsv")) { Remove-Item -LiteralPath (Join-Path $StateDir $f) -Force -ErrorAction SilentlyContinue }
                            foreach ($k in 'components', 'prev', 'skip') { $o = Get-Prop $State $k; if ($o -and $o.PSObject.Properties[$eid]) { [void]$o.PSObject.Properties.Remove($eid) } }
                            $lu = $State.last_update      # rollback が，消した部品を戻そうとしないように
                            if ($lu -and @($lu.ids) -contains $eid) {
                                $lu.ids = @(@($lu.ids) | Where-Object { $_ -ne $eid })
                                foreach ($k in 'from', 'to') { $o = Get-Prop $lu $k; if ($o -and $o.PSObject.Properties[$eid]) { [void]$o.PSObject.Properties.Remove($eid) } }
                            }
                            Add-Result '消した' ('{0}（{1}）' -f $eid, (Fmt-MB ([double]$bytes)))
                        } catch {
                            Add-Result '失敗' ('{0}: {1}' -f $eid, $_.Exception.Message)
                            if (-not $script:ExitCode) { $script:ExitCode = 6 }
                        }
                    }
                }
                Write-JsonFile $State $StatePath
                break
            }
            if (-not $Source) {
                $Source = Join-Path $StateDir 'manifest.json'
                # P2b（エンジン 2 の p1a-l の小 2）: 写しが無い時は断る（5．setup.sh と同じ番号．前は「一覧が無い」の失敗 6）
                if (-not (Test-Path -LiteralPath $Source)) { $script:Refused = $true; throw '入れた版の一覧の写し（state\manifest.json）が無い．-Source <置き場> で指してください．' }
            }
            $feed = Open-Feed $Source
            if (-not [string]$State.release -or [string]$feed.m.release -ne [string]$State.release) {
                $script:Refused = $true
                throw "一覧の版（$($feed.m.release)）が，入っている版（$($State.release)）と違う．エンジンは入っている版の物だけを入れる．"
            }
            foreach ($eid in $script:EngineOnly) {
                $hit = @($feed.m.components | Where-Object { [string]$_.id -eq $eid -and [string](Get-Prop $_ 'variant' '') })
                if (-not $hit.Count) { $script:Refused = $true; throw "GPU 別のエンジンの部品ではない: $eid" }
            }
            Say ('Sync-Strata の engines: {0}' -f ($script:EngineOnly -join '，'))
            $script:GuardIds = $script:EngineOnly
            Sync-Components $feed $true $true
            Write-JsonFile $State $StatePath
        }
        'rollback' {
            $lu = $State.last_update
            if (-not $lu -or -not @($lu.ids).Count) { Say '戻せる物が無い（直前の update で入れ替えた部品が無い）．'; break }
            if (-not (Assert-NotRunning '戻し')) { break }
            if (Get-MoveJournal) { Add-Result '注意' 'データの置き場の移動が済んでいません（終わらせるのは sync models move --resume，取り消しは --abort）．戻すのは進めます．' }     # P3b（表の 4）
            # P3b（表 7-2）: 戻る先の版がエンジンの置き場（engines_dir）を知らない時は，先にエンジンを入れ先の app に戻す（戻った起動の道具は
            # 入れ先の app の下しか探さない）．戻せなければ（空き・同じ名前），ここで throw して何も入れ替えない
            if ($script:EnginesDir -and -not (Test-PrevKnowsEnginesDir ([string](Get-Prop $lu 'release_from' '')))) {
                Say 'エンジンを入れ先に戻す（戻る先の版は，エンジンの置き場を別にできない）'
                if (-not (Move-Engines $AppBin)) { break }
            }
            $notBack = @()
            foreach ($id in @($lu.ids)) {
                $sw = [Diagnostics.Stopwatch]::StartNew()
                $cur = Get-PartDir $id; $prev = Get-PartPrev $id
                $t = Test-Component $prev '' $true
                if ($t.state -ne 'ok') { Add-Result '失敗' ('{0}: 前の版が残っていない・壊れている（{1}）' -f $id, $t.state); $script:ExitCode = 6; continue }
                $now = (Test-Component $cur '' $false)
                $tmp = Join-Path (Get-PartStage $id) "swap-$id"
                New-Item -ItemType Directory -Force (Get-PartStage $id) | Out-Null
                Remove-Tree $tmp
                # 12/01: 途中で動かせなかったら今の版を元に戻し，その部品は last_update に残す（もう一度 rollback できる）
                try {
                    if (Test-Path -LiteralPath $cur) { Move-Dir $cur $tmp }
                    try { Move-Dir $prev $cur } catch {
                        if ((Test-Path -LiteralPath $tmp) -and -not (Test-Path -LiteralPath $cur)) { Move-Dir $tmp $cur }
                        throw
                    }
                    # 今の版は もう前の版に戻っている．新しい版を .prev に置けなくても，戻した事は記録する（置けなかった物は .stage と一緒に消える）
                    if (Test-Path -LiteralPath $tmp) { try { Move-Dir $tmp $prev } catch { Say ('   （{0}: 新しい版を .prev に残せなかった: {1}）' -f $id, $_.Exception.Message) } }
                } catch {
                    Add-Result '失敗' ('{0}: 戻せなかった（{1}）' -f $id, $_.Exception.Message); $script:ExitCode = 6; $notBack += $id; continue
                }
                Write-Scan $cur (Join-Path $StateDir "$id.scan.tsv"); if (Test-Path -LiteralPath $prev) { Write-Scan $prev (Join-Path $StateDir "prev-$id.scan.tsv") }
                Set-Prop $State.skip $id $now.version
                Set-Prop $State.prev $id ([pscustomobject]@{ version = $now.version; files_sha256 = $now.files_sha256 })
                Set-Prop $State.components $id ([pscustomobject]@{ version = $t.version; files_sha256 = $t.files_sha256; at = (Get-Date).ToString('s') })
                [void]$Comps.Add([pscustomobject]@{ id = $id; action = 'rollback'; from = $now.version; to = $t.version; install_s = [Math]::Round($sw.Elapsed.TotalSeconds, 2) })
                Add-Result '戻した' ('{0} {1} → {2}（{3:N1} 秒．{1} は更新の知らせに出さない．入れ直すときは更新を流す）' -f $id, $now.version, $t.version, $sw.Elapsed.TotalSeconds)
            }
            if ($notBack.Count) { $lu.ids = @($notBack); Set-Prop $lu 'incomplete' $false; $State.last_update = $lu } else {
                $State.last_update = $null
                # 12/13 #17（管理の判断 22:5x．作者の決め（0.2.1 で直す）の内）: 全部戻せた時は版の名前も前の版に戻す（前は新しい版の名前のままで，
                # アプリの版の表示が中身と違った．GitHub #7）．戻した版の名前は rolled_back に残し，更新の知らせ（update_core の --check）は
                # その版を出さない．前の版の名前が記録に無い（12/13 より前の update の記録）時は，前のとおり名前を変えない
                $from = [string](Get-Prop $lu 'release_from' '')
                if ($from) { Set-Prop $State 'rolled_back' ([string]$State.release); $State.release = $from; Restore-Manifest $from }     # 12/19: 一覧の写しも前の版に
                # 12/30 (P1-2b): Run Show-EngineMismatch unconditionally (even when Restore-Manifest deleted state\manifest.json for v0.2.x).
                $mp = Join-Path $StateDir 'manifest.json'
                $rbManifest = $null
                if ($from -and (Test-Path -LiteralPath $mp)) { try { $rbManifest = Read-JsonFile $mp } catch { $rbManifest = $null } }
                Show-EngineMismatch $rbManifest
                # 12/30 (P1-2a, P0-3, P1-4): Resync root stubs (update.cmd) with rolled-back app\pack and strip v0.3.0 rollback artifacts.
                Set-Stubs
                Clear-RollbackArtifacts $from
            }
            Remove-StageDir
            Write-JsonFile $State $StatePath
        }
        'uninstall' {
            if (-not (Test-Path -LiteralPath $StatePath)) { throw "Sync-Strata の記録（state\state.json）が無いので消さない: $AppDir" }
            if (-not (Assert-NotRunning '消し')) { break }
            $settings = if (Test-Path -LiteralPath $SettingsPath) { Read-JsonFile $SettingsPath } else { $null }
            $md = [string](Get-Prop $settings 'models_dir' '')
            $dropModels = $false; $dropHome = $false
            if ($RemoveData) { $dropModels = $true; $dropHome = $true }
            elseif (-not $Yes) {
                if ($md -and $md -ne 'auto' -and (Test-Path -LiteralPath $md)) { $dropModels = (Read-Host "モデル（$md）も消しますか？ 消すと次は落とし直しになります [y/N]") -match '^[yY]' }
                if (Test-Path -LiteralPath $SyncHome) { $dropHome = (Read-Host "設定と会話（$SyncHome）も消しますか？ [y/N]") -match '^[yY]' }
            }
            # P3a-i-b: 上の if／elseif の連なりの後に置く（間に置くと elseif がこの if に付く．エンジン 2 の 13:39 の低 1）
            $mvj = Get-MoveJournal      # P3a-i（表の 9c）: 移動の途中だった新しい置き場は，追いかけて消さない．名前だけ出す
            if ($mvj -and $mvj.dest) { Add-Result '注意' ('データの置き場の移動が途中でした．新しい置き場に写しかけが残っています（消していません）: {0}' -f $mvj.dest) }
            foreach ($l in @($State.shortcuts)) { if ($l -and (Test-Path -LiteralPath $l)) { Remove-Item -LiteralPath $l -Force } }
            Add-Result '消した' ('アイコン {0} 個' -f @($State.shortcuts).Count)
            Remove-UserPath
            foreach ($d in (Get-ShortcutDirs).Values) {
                if ((Split-Path -Leaf $d) -eq 'Sync-Strata' -and (Test-Path -LiteralPath $d) -and -not (Get-ChildItem -LiteralPath $d -Force)) { Remove-Item -LiteralPath $d -Force }
            }
            # P3b: 入れ先の外のエンジンの置き場の，この道具の部品（名前が engine-<…> で，中に _pkg がある物）と，作業場のこの道具の物を消す．ほかの物は消さない
            $eplaces = @($script:EnginesDir)
            $emv = Get-Prop $State 'engines_move'
            if ($emv) { $eplaces += @([string]$emv.from, [string]$emv.to) }
            foreach ($ep in @($eplaces | Where-Object { $_ -and $_ -ine $AppBin } | Select-Object -Unique)) {
                foreach ($it in @(Get-EngineDirs $ep)) {
                    $ed = Join-Path $ep $it.rel
                    if (-not (Test-Path -LiteralPath (Join-Path $ed '_pkg'))) { Add-Result '残した' "$ed（この道具の部品に見えない）"; continue }
                    try { Remove-Tree $ed } catch { Add-Result '注意' ('エンジンを消せなかった: ' + $ed) }
                }
                try { Clear-EngineStage $ep } catch { }
                Remove-IfEmpty (Join-Path $ep '.prev'); Remove-IfEmpty $ep
                Add-Result '消した' "エンジン $ep"
            }
            # 流れている uninstall.cmd（cmd が読み続ける）だけを残して消し，cmd が終わった後に隠れた窓で残りを消す
            $stub = Join-Path $AppDir 'uninstall.cmd'
            $parent = Get-CimInstance Win32_Process -Filter "ProcessId=$PID" | ForEach-Object { Get-CimInstance Win32_Process -Filter "ProcessId=$($_.ParentProcessId)" }
            $later = ($parent -and $parent.Name -eq 'cmd.exe' -and (Test-Path -LiteralPath $stub))
            foreach ($x in @(Get-ChildItem -LiteralPath $AppDir -Force)) {
                if ($later -and $x.FullName -eq $stub) { continue }
                if ($x.PSIsContainer) { Remove-Tree $x.FullName } else { Remove-Item -LiteralPath $x.FullName -Force }
            }
            if ($later) {
                $cmdline = "Wait-Process -Id $($parent.ProcessId) -ErrorAction SilentlyContinue; Start-Sleep -Milliseconds 500; cmd.exe /c rmdir /s /q `"$AppDir`""
                Start-Process -WindowStyle Hidden -FilePath powershell.exe -ArgumentList @('-NoProfile', '-Command', $cmdline) | Out-Null
                Add-Result '消した' "アプリ $AppDir（最後の uninstall.cmd は，この窓を閉じた後に消える）"
            } else {
                Remove-Tree $AppDir
                Add-Result '消した' "アプリ $AppDir"
            }
            if ($dropModels -and $md -and $md -ne 'auto' -and (Test-Path -LiteralPath $md)) {
                if (Test-SafeRemoveDir $md) { Remove-Tree $md; Add-Result '消した' "モデル $md" }
                else { Add-Result '注意' "安全のためモデル置き場は消しませんでした: $md" }
            } elseif (-not $dropModels -and $md -and $md -ne 'auto' -and (Test-Path -LiteralPath $md)) { Add-Result '残した' "モデル $md" }
            if ($dropHome -and (Test-Path -LiteralPath $SyncHome)) {
                if (Test-SafeRemoveDir $SyncHome) { Remove-Tree $SyncHome; Add-Result '消した' "設定と会話 $SyncHome" }
                else { Add-Result '注意' "安全のため設定と会話は消しませんでした: $SyncHome" }
            } elseif (-not $dropHome -and (Test-Path -LiteralPath $SyncHome)) { Add-Result '残した' "設定と会話 $SyncHome" }
        }
        'status' {
            $dirs = @(Get-ChildItem -LiteralPath $AppBin -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -notlike '.*' })
            if ($script:EnginesDir) {     # P3b: 入れ先の外のエンジン
                $dirs += @(Get-ChildItem -LiteralPath $script:EnginesDir -Directory -ErrorAction SilentlyContinue | Where-Object { Test-EnginePart $_.Name })
                Add-Result '置き場' ('エンジン: {0}' -f $script:EnginesDir)
            }
            if (Get-Prop $State 'engines_move') { Add-Result '注意' ('エンジンの置き場の移動が途中です（{0}．次の engines・update・rollback が終わらせます）' -f [string](Get-Prop (Get-Prop $State 'engines_move') 'stage' 'moving')) }
            foreach ($d in $dirs) {
                $t = Test-Component $d.FullName (Join-Path $StateDir "$($d.Name).scan.tsv") ([bool]$Full)
                $pv = Get-Prop $State.prev $d.Name
                Add-Result $t.state ('{0} {1}（{2:N0} ファイル{3}）' -f $d.Name, $t.version, $t.files, $(if ($pv) { "．前の版 $($pv.version) を残している" } else { '' }))
            }
        }
    }
} catch {
    Add-Result '失敗' $_.Exception.Message
    if (-not $script:ExitCode) { $script:ExitCode = $(if ($script:Refused) { 5 } else { 6 }) }
}
Write-Summary
Exit-InstallLock
exit $script:ExitCode
