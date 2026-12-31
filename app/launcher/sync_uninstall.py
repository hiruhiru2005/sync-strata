#!/usr/bin/env python3
"""Safe Sync-Strata full uninstall helper (CLI `sync uninstall` and GUI `/m/uninstall/*`).

Standard library only. Supports:
  sync uninstall [--keep-data | --all] [--dry-run] [--yes] [--detach] [--json] [--root <app_dir>] [--lang ja|en|zh]

Safety invariants:
- Refuses to touch anything unless `<root>/state/state.json` exists with `product == "sync-strata"`.
- Refuses unsafe root/home/system paths (never removes `/`, drive roots, `$HOME`, `%LOCALAPPDATA%`, etc.).
- `--dry-run` (or omitting `--yes`) NEVER stops processes, NEVER modifies disk, NEVER spawns detached helpers.
- Default mode is `--keep-data` (removes app, external engines, shortcuts, auto-start; preserves models and SYNC_HOME).
- `--all` (alias `--remove-data`) additionally removes `models_dir` and `SYNC_HOME` (chats, settings, logs).
- Detached execution copies installer + helper into `%TEMP%/syncstrata-uninstall-run-*` (or `$TMPDIR`) so
  Windows never fails with "directory in use" when deleting `<root>`.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

IS_WIN = os.name == "nt"
RUN_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_REG_NAME = "SyncStrata"


def _opt(argv, name, default=None):
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else default


def _read_json(p):
    try:
        with open(p, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _is_strict_subpath(parent, child):
    try:
        cp = os.path.normcase(os.path.commonpath([parent, child]))
    except ValueError:
        return False
    return cp == os.path.normcase(parent) and os.path.normcase(child) != os.path.normcase(parent)


def _tree_stats(d):
    files = 0
    total = 0
    if not d or not os.path.isdir(d):
        return 0, 0
    for base, dirs, names in os.walk(d):
        dirs[:] = [x for x in dirs if not os.path.islink(os.path.join(base, x))]
        for n in names:
            p = os.path.join(base, n)
            if os.path.islink(p):
                continue
            try:
                total += os.path.getsize(p)
                files += 1
            except OSError:
                pass
    return files, total


def is_unsafe_dir(p):
    """Return True if path is a dangerous top-level/system/user-root folder that must never be deleted."""
    if not p:
        return True
    ap = os.path.normcase(os.path.abspath(str(p)).rstrip("\\/"))
    if not ap or ap in ("/", "\\") or re.fullmatch(r"[a-z]:", ap):
        return True
    home = os.path.normcase(os.path.abspath(os.path.expanduser("~")).rstrip("\\/"))
    if ap == home:
        return True
    for env_k in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "PROGRAMFILES", "PROGRAMFILES(X86)", "WINDIR", "SYSTEMROOT", "TEMP", "TMP"):
        v = os.environ.get(env_k)
        if v and ap == os.path.normcase(os.path.abspath(v).rstrip("\\/")):
            return True
    if not IS_WIN and ap in ("/home", "/mnt", "/media", "/opt", "/srv", "/usr", "/var", "/etc", "/tmp", "/data"):
        return True
    if IS_WIN:
        parts = [x for x in ap.replace("/", "\\").split("\\") if x]
        if len(parts) <= 2 and parts[0].endswith(":"):
            # e.g. C:\Users or C:\Windows or C:\Program Files
            if len(parts) == 2 and parts[1] in ("users", "windows", "program files", "program files (x86)", "programdata"):
                return True
    return False


def install_root(argv=()):
    r = _opt(list(argv), "--root") or os.environ.get("SYNC_APP_ROOT")
    if r:
        return os.path.abspath(r)
    try:
        import sync_home as H
        return os.path.dirname(H.APP) if H._installed() else None
    except Exception:  # noqa: BLE001
        return None


def sync_home_dir(argv=()):
    v = _opt(list(argv), "--sync-home") or os.environ.get("SYNC_HOME")
    if v:
        return os.path.abspath(v)
    try:
        import sync_home as H
        return os.path.abspath(H.home())
    except Exception:  # noqa: BLE001
        if IS_WIN:
            return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "SyncStrata")
        return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config"), "SyncStrata")


def autostart_entry():
    """Read-only check for Windows HKCU Run\\SyncStrata auto-start value (returns string or None)."""
    if not IS_WIN:
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_KEY, 0, winreg.KEY_READ) as k:
            val, _ = winreg.QueryValueEx(k, RUN_REG_NAME)
            return str(val) if val else None
    except OSError:
        return None


def build_plan(root, home_dir=None, remove_data=False):
    """Build a read-only, deterministic uninstall plan without touching any files or processes."""
    if not root:
        return {"ok": False, "kind": "not_installed", "error": "Sync-Strata is not installed here", "blockers": ["not_installed"]}
    root = os.path.abspath(root)
    home_dir = os.path.abspath(home_dir) if home_dir else sync_home_dir()
    state_path = os.path.join(root, "state", "state.json")
    st = _read_json(state_path)
    if not isinstance(st, dict) or st.get("product") != "sync-strata":
        return {"ok": False, "kind": "not_installed", "root": root, "error": f"No Sync-Strata state.json at {state_path}", "blockers": ["not_installed"]}
    if is_unsafe_dir(root):
        return {"ok": False, "kind": "unsafe_path", "root": root, "error": f"Refusing unsafe app directory: {root}", "blockers": ["unsafe_path"]}

    settings = _read_json(os.path.join(home_dir, "settings.json")) or {}
    md = str(settings.get("models_dir") or "").strip()
    if md == "auto":
        md = ""
    if md and not os.path.isdir(md):
        md = ""
    default_models = os.path.join(home_dir, "models")
    models_dirs = []
    for d in (md, default_models):
        if d and os.path.isdir(d):
            ad = os.path.abspath(d)
            if not any(os.path.normcase(ad) == os.path.normcase(x) for x in models_dirs):
                models_dirs.append(ad)

    app_bin = os.path.join(root, "app")
    eplaces = []
    ed = st.get("engines_dir")
    if ed:
        eplaces.append(os.path.abspath(str(ed)))
    emv = st.get("engines_move")
    if isinstance(emv, dict):
        for k in ("from", "to"):
            if emv.get(k):
                eplaces.append(os.path.abspath(str(emv[k])))
    ext_engines = []
    for ep in eplaces:
        if os.path.normcase(ep) != os.path.normcase(app_bin) and os.path.isdir(ep):
            if not any(os.path.normcase(ep) == os.path.normcase(x) for x in ext_engines):
                ext_engines.append(ep)

    shortcuts = [str(x) for x in (st.get("shortcuts") or []) if x and os.path.exists(str(x))]
    autostart = autostart_entry()

    # Check active move journal (read-only)
    move_journal = _read_json(os.path.join(home_dir, "models-state", "move.json"))
    move_active = isinstance(move_journal, dict) and move_journal.get("state") in ("checking", "copying", "switching", "cleaning")

    remove_items = []
    keep_items = []

    af, ab = _tree_stats(root)
    remove_items.append({"kind": "app", "path": root, "files": af, "bytes": ab})
    for ep in ext_engines:
        ef, eb = _tree_stats(ep)
        remove_items.append({"kind": "engines", "path": ep, "files": ef, "bytes": eb})
    if shortcuts:
        remove_items.append({"kind": "shortcuts", "paths": shortcuts, "count": len(shortcuts), "bytes": 0})
    if autostart:
        remove_items.append({"kind": "autostart", "key": f"HKCU\\{RUN_REG_KEY}\\{RUN_REG_NAME}", "value": autostart, "bytes": 0})

    for mdir in models_dirs:
        mf, mb = _tree_stats(mdir)
        entry = {"kind": "models", "path": mdir, "files": mf, "bytes": mb}
        if remove_data and not is_unsafe_dir(mdir):
            remove_items.append(entry)
        else:
            keep_items.append(entry)

    if os.path.isdir(home_dir):
        hf, hb = _tree_stats(home_dir)
        # Avoid double-counting bytes if models_dir is inside home_dir (cross-drive safe on Windows)
        inside_models_bytes = sum(
            _tree_stats(m)[1] for m in models_dirs
            if _is_strict_subpath(home_dir, m)
        )
        entry = {"kind": "home", "path": home_dir, "files": hf, "bytes": max(0, hb - inside_models_bytes)}
        if remove_data and not is_unsafe_dir(home_dir):
            remove_items.append(entry)
        else:
            keep_items.append(entry)

    installer = os.path.join(root, "app", "pack", "installer.ps1" if IS_WIN else "setup.sh")
    blockers = []
    if move_active:
        blockers.append("moving")
    if not os.path.isfile(installer):
        blockers.append("no_installer")

    total_remove_bytes = sum(int(x.get("bytes") or 0) for x in remove_items)
    total_keep_bytes = sum(int(x.get("bytes") or 0) for x in keep_items)
    return {
        "ok": not blockers,
        "mode": "all" if remove_data else "keep-data",
        "release": str(st.get("release") or ""),
        "root": root,
        "home": home_dir,
        "installer": installer,
        "remove": remove_items,
        "keep": keep_items,
        "remove_bytes": total_remove_bytes,
        "keep_bytes": total_keep_bytes,
        "blockers": blockers,
    }


PS1_HELPER = r'''# Sync-Strata detached uninstall helper (runs from %TEMP% so <Root> can be removed cleanly).
param([string]$Root, [string]$InstallerCopy, [string]$SyncHome, [string]$Lang = 'ja', [switch]$RemoveData, [switch]$NoWait)
$ErrorActionPreference = 'Continue'
$ja = $Lang -like 'ja*'
function Say([string]$j, [string]$e) { if ($ja) { Write-Host $j } else { Write-Host $e } }
try { $Host.UI.RawUI.WindowTitle = 'Sync-Strata uninstall' } catch { }
[Environment]::CurrentDirectory = $env:TEMP; Set-Location -LiteralPath $env:TEMP
$App = Join-Path $Root 'app'
$appRoots = @($App.TrimEnd('\') + '\')
try {
    $stPath = Join-Path $Root 'state\state.json'
    if (Test-Path -LiteralPath $stPath) {
        $stObj = Get-Content -LiteralPath $stPath -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($cand in @($stObj.engines_dir, $(if ($stObj.engines_move) { $stObj.engines_move.from }), $(if ($stObj.engines_move) { $stObj.engines_move.to }))) {
            if ($cand -and ($cand -is [string]) -and $cand.Trim()) {
                $p2 = $cand.Trim().TrimEnd('\') + '\'
                if ($appRoots -notcontains $p2) { $appRoots += $p2 }
            }
        }
    }
} catch { }
function Get-AppProcs {
    @(Get-CimInstance Win32_Process | Where-Object {
        $ep = $_.ExecutablePath
        $ep -and $_.ProcessId -ne $PID -and (@($appRoots | Where-Object { $ep.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) }).Count -gt 0)
    })
}
Say 'Sync-Strata をアンインストールします。' 'Uninstalling Sync-Strata.'
if (-not $NoWait) { Start-Sleep -Seconds 3 }

# 1. Gracefully stop engine, dsh, and relay
$py = Join-Path $App 'python\python.exe'; $sy = Join-Path $App 'launcher\sync.py'
if ((Test-Path -LiteralPath $py) -and (Test-Path -LiteralPath $sy)) {
    Say '稼働中のプロセスを停止しています…' 'Stopping running processes...'
    $env:SYNC_HOME = $SyncHome
    & $py -s -X utf8 $sy down --all | Out-Null
}
# 2. Close desktop shell window if still open
$shellDir = (Join-Path $App 'shell') + '\'
foreach ($p in @(Get-AppProcs | Where-Object { $_.ExecutablePath.StartsWith($shellDir, [StringComparison]::OrdinalIgnoreCase) })) {
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
}
for ($i = 0; $i -lt 30 -and (Get-AppProcs).Count; $i++) { Start-Sleep -Seconds 1 }
foreach ($p in @(Get-AppProcs)) {
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Milliseconds 500

# 3. Clean HKCU Run auto-start entry if present
try {
    $rk = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
    if (Get-ItemProperty -Path $rk -Name 'SyncStrata' -ErrorAction SilentlyContinue) {
        Remove-ItemProperty -Path $rk -Name 'SyncStrata' -ErrorAction SilentlyContinue
    }
} catch { }

# 4. Run copied installer.ps1 uninstall from %TEMP%
$env:SS_NOPAUSE = '1'
$env:SYNC_HOME = $SyncHome
$argsList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $InstallerCopy, 'uninstall', '-AppDir', $Root, '-SyncHome', $SyncHome, '-Yes')
if ($RemoveData) { $argsList += '-RemoveData' }
& powershell.exe @argsList
$rc = $LASTEXITCODE

# 5. Clean up temp helper directory (APP-P1-12: double-escape single quotes for paths like C:\Users\O'Brien\...)
try {
    if ((Split-Path -Leaf $PSScriptRoot) -like 'syncstrata-uninstall-run-*') {
        $escapedSelf = $PSScriptRoot.Replace("'", "''")
        Start-Process -WindowStyle Hidden -FilePath powershell.exe -ArgumentList @('-NoProfile', '-Command', "Start-Sleep -Seconds 2; Remove-Item -LiteralPath '$escapedSelf' -Recurse -Force -ErrorAction SilentlyContinue") | Out-Null
    }
} catch { }
exit $rc
'''

SH_HELPER = r'''#!/bin/sh
# Sync-Strata detached uninstall helper (runs from $TMPDIR so <Root> can be removed cleanly).
ROOT="$1"
INST_COPY="$2"
SYNC_HOME="$3"
REMOVE_DATA="$4"
NOWAIT="$5"
SELF_DIR=$(dirname "$0")
cd "${TMPDIR:-/tmp}" || exit 1
[ "$NOWAIT" = "1" ] || sleep 3
app_procs() {
  for p in /proc/[0-9]*; do
    pid="${p#/proc/}"
    [ "$pid" = "$$" ] && continue
    e=$(readlink "$p/exe" 2>/dev/null) || continue
    case "$e" in "$ROOT"/app/*) printf '%s %s\n' "$pid" "$e" ;; esac
  done
}
if [ -x "$ROOT/app/python/bin/python3" ] && [ -f "$ROOT/app/launcher/sync.py" ]; then
  SYNC_HOME="$SYNC_HOME" "$ROOT/app/python/bin/python3" -s -X utf8 "$ROOT/app/launcher/sync.py" down --all >/dev/null 2>&1 || true
fi
# APP-P1-12: Close desktop shell and wait up to 30s for all <ROOT>/app/* processes to exit (matching sync_update.py SH)
for p in /proc/[0-9]*; do
  pid="${p#/proc/}"
  [ "$pid" = "$$" ] && continue
  e=$(readlink "$p/exe" 2>/dev/null) || continue
  case "$e" in "$ROOT"/app/shell/*) kill "$pid" 2>/dev/null || true ;; esac
done
pkill -x sync-strata 2>/dev/null || true
i=0
while [ $i -lt 30 ] && [ -n "$(app_procs)" ]; do
  sleep 1
  i=$((i + 1))
done
for pid in $(app_procs | awk '{print $1}'); do
  kill -9 "$pid" 2>/dev/null || true
done
sleep 1
if [ "$REMOVE_DATA" = "1" ]; then
  SYNC_HOME="$SYNC_HOME" sh "$INST_COPY" uninstall --app-dir "$ROOT" --sync-home "$SYNC_HOME" --yes --remove-data
else
  SYNC_HOME="$SYNC_HOME" sh "$INST_COPY" uninstall --app-dir "$ROOT" --sync-home "$SYNC_HOME" --yes
fi
rc=$?
case "$(basename "$SELF_DIR")" in
  syncstrata-uninstall-run-*) rm -rf "$SELF_DIR" >/dev/null 2>&1 || true ;;
esac
exit $rc
'''


def stage_helper(plan, temp_base=None):
    """Copy installer and write detached helper into a temp folder outside <root>. Returns (run_dir, helper_path, inst_copy)."""
    base = temp_base or tempfile.gettempdir()
    run_dir = tempfile.mkdtemp(prefix="syncstrata-uninstall-run-", dir=base)
    inst_src = plan["installer"]
    inst_name = "installer.ps1" if IS_WIN else "setup.sh"
    inst_copy = os.path.join(run_dir, inst_name)
    shutil.copy2(inst_src, inst_copy)
    if IS_WIN:
        helper = os.path.join(run_dir, "run_uninstall.ps1")
        with open(helper, "w", encoding="utf-8-sig", newline="\r\n") as f:
            f.write(PS1_HELPER)
    else:
        helper = os.path.join(run_dir, "run_uninstall.sh")
        with open(helper, "w", encoding="utf-8", newline="\n") as f:
            f.write(SH_HELPER)
        os.chmod(helper, 0o700)
    return run_dir, helper, inst_copy


def launch_uninstall(plan, detach=False, lang="ja", spawner=None):
    """Stage helper in temp directory and execute (detached for GUI, synchronous for CLI)."""
    if not plan.get("ok"):
        return {"ok": False, "started": False, "kind": "blocked", "blockers": plan.get("blockers") or [], "plan": plan}
    run_dir, helper, inst_copy = stage_helper(plan)
    remove_data = plan.get("mode") == "all"
    if IS_WIN:
        cmd = [
            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", helper,
            "-Root", plan["root"], "-InstallerCopy", inst_copy, "-SyncHome", plan["home"], "-Lang", lang,
        ]
        if remove_data:
            cmd.append("-RemoveData")
        if not detach:
            cmd.append("-NoWait")
    else:
        cmd = ["sh", helper, plan["root"], inst_copy, plan["home"], "1" if remove_data else "0", "0" if detach else "1"]

    if spawner is not None:
        return spawner(cmd, detach=detach, run_dir=run_dir, plan=plan)

    if detach:
        kwargs = {"cwd": tempfile.gettempdir(), "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if IS_WIN:
            kwargs["creationflags"] = 0x00000010 | 0x00000200  # CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(cmd, **kwargs)
        return {"ok": True, "started": True, "detached": True, "mode": plan["mode"], "plan": plan}

    r = subprocess.run(cmd, cwd=tempfile.gettempdir())
    return {"ok": r.returncode == 0, "started": True, "detached": False, "rc": r.returncode, "mode": plan["mode"], "plan": plan}


def _gib(n):
    return f"{(n or 0) / (1024 ** 3):,.2f} GiB"


def main(argv, spawner=None):
    js = "--json" in argv
    dry = "--dry-run" in argv
    yes = "--yes" in argv
    detach = "--detach" in argv
    if "--all" in argv and "--keep-data" in argv:
        msg = "Cannot pass both --all and --keep-data"
        print(json.dumps({"ok": False, "kind": "usage", "error": msg}) if js else msg, file=sys.stderr)
        return 2
    remove_data = ("--all" in argv) or ("--remove-data" in argv)
    lang = _opt(argv, "--lang") or os.environ.get("SYNC_LANG") or "ja"
    root = install_root(argv)
    home_dir = sync_home_dir(argv)
    plan = build_plan(root, home_dir=home_dir, remove_data=remove_data)

    if not plan.get("ok"):
        if js:
            print(json.dumps({"ok": False, "applied": False, "plan": plan}, ensure_ascii=False))
        else:
            print(f"アンインストールできません: {plan.get('error') or ', '.join(plan.get('blockers') or [])}", file=sys.stderr)
        return 5 if plan.get("kind") != "not_installed" else 2

    if dry or not yes:
        if js:
            print(json.dumps({"ok": True, "applied": False, "dry_run": dry, "plan": plan}, ensure_ascii=False))
        else:
            print(f"Sync-Strata アンインストール計画（モード: {plan['mode']} / 版: {plan['release'] or '-'}）")
            print("  削除対象:")
            for it in plan["remove"]:
                label = it.get("path") or it.get("key") or f"{it.get('count', 0)} 個"
                print(f"    - [{it['kind']}] {label} ({_gib(it.get('bytes'))})")
            if plan["keep"]:
                print("  残すデータ:")
                for it in plan["keep"]:
                    print(f"    - [{it['kind']}] {it.get('path')} ({_gib(it.get('bytes'))})")
            print(f"  削除合計: {_gib(plan['remove_bytes'])} / 残す合計: {_gib(plan['keep_bytes'])}")
            print("実行するには --yes を付けてください（モデル・会話も消す場合は --all --yes）。")
        return 0

    res = launch_uninstall(plan, detach=detach, lang=lang, spawner=spawner)
    if js:
        print(json.dumps(res, ensure_ascii=False))
    elif res.get("ok"):
        print("アンインストールを開始しました。" if res.get("detached") else "アンインストールが完了しました。")
    else:
        print(f"アンインストールに失敗しました: {res}", file=sys.stderr)
    return 0 if res.get("ok") else 6


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
