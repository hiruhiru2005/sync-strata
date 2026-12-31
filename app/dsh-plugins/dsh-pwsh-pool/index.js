// dsh-pwsh-pool (0.3.0 Patch Set 29, Option C per E1_SHELL_SPEEDUP_030_AUDIT_1225.md):
// 1st-party sandboxed persistent PowerShell worker pool implementing DSH's `ctx.shell` seam.
//
// Security & Isolation Guarantees:
//   - Spawns each persistent PowerShell worker ONCE inside the exact existing `ctx.sandbox.confine()`
//     (Windows WRITE_RESTRICTED + Low-integrity token + ConstrainedLanguage in read-only) and
//     `ctx.subprocess.spawn()` (Win32 Job Object containment) over inherited anonymous stdio pipes.
//   - Zero third-party binaries, zero localhost ports, zero named pipes.
//   - Pool key strictly isolates `(ownerKey, sandboxMode, canonicalWorkspaceRoot, resolvedPwshPath)`:
//     parallel sessions and subagents NEVER share workers.
//   - Every command executes in a fresh child scope (`& { ... }`), resets cwd (`Set-Location`),
//     restores `$env:*` and `$ErrorActionPreference`, and frames BOTH stdout and stderr with a
//     fresh 128-bit cryptographic nonce sentinel.
//   - Timeout / abort / kill immediately terminates the worker's Win32 Job Object (killing any
//     orphaned grandchild processes) and evicts the worker from the pool.
//   - Auto-recycles workers on command cap (200), memory cap (256 MiB WorkingSet64), or idle cap (10 min).
//   - Also fixes two live DSH bugs (both pooled & cold paths):
//       1) Eliminates `ENCODING_PREAMBLE` ConstrainedLanguage stderr leak on `read-only` mode.
//       2) Deprioritizes Microsoft Store `WindowsApps\pwsh.exe` (~1,537 ms) behind native pwsh 7 and PS 5.1.
import { createRequire } from "node:module";
import { randomBytes } from "node:crypto";
import { closeSync, lstatSync, mkdtempSync, openSync, realpathSync, rmdirSync, statSync, unlinkSync, writeSync, accessSync, constants } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve as pathResolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

/** Import a host DSH package from this plugin's tree, DSH's own entry point, or SYNC_DSH_ROOT. */
async function importHost(specifier) {
  try {
    return await import(specifier);
  } catch (first) {
    const bases = [];
    if (typeof process.argv[1] === "string" && process.argv[1] !== "") {
      bases.push(process.argv[1]);
      try { bases.push(realpathSync(process.argv[1])); } catch { /* ignore */ }
    }
    if (typeof process.env.SYNC_DSH_ROOT === "string" && process.env.SYNC_DSH_ROOT !== "") {
      bases.push(join(process.env.SYNC_DSH_ROOT, "package.json"));
    }
    const here = fileURLToPath(import.meta.url);
    // Support both app/dsh/plugins/dsh-pwsh-pool/index.js and app/pack/plugins/dsh-pwsh-pool/index.js
    bases.push(join(here, "..", "..", "..", "package.json"));
    bases.push(join(here, "..", "..", "..", "..", "dsh", "package.json"));
    for (const base of bases) {
      try {
        const resolved = createRequire(pathToFileURL(base)).resolve(specifier);
        return await import(pathToFileURL(resolved).href);
      } catch { /* try next base */ }
    }
    throw first;
  }
}

const sandboxPwshMod = await importHost("@deepseek-ai/dsh-pwsh-sandbox");
const pwshLocalMod = await importHost("@deepseek-ai/dsh-pwsh-local");
const sandboxMod = await importHost("@deepseek-ai/dsh-sandbox");
const timeoutMod = await importHost("@deepseek-ai/dsh-timeout");
const schemaMod = await importHost("@deepseek-ai/schemastery");

const SandboxPwshExecutor = sandboxPwshMod.SandboxPwshExecutor ?? sandboxPwshMod.default;
const { ENCODING_PREAMBLE, ENV_OVERRIDES } = pwshLocalMod;
const { SandboxUnavailableError } = sandboxMod;
const { deadline, timeoutOf } = timeoutMod;
const z = schemaMod.default ?? schemaMod;

const DEFAULT_MAX_WORKERS = 4;
const DEFAULT_MAX_PER_KEY = 2;
const DEFAULT_MAX_COMMANDS_PER_WORKER = 200;
const DEFAULT_MAX_IDLE_MS = 10 * 60 * 1000;
const DEFAULT_MAX_MEMORY_BYTES = 256 * 1024 * 1024;
const WORKER_MEM_CHECK_INTERVAL = 25;
const STREAM_HOLD_BYTES = 192;
const EXIT_SENTINEL = "__STRATA_PWSH_POOL_EXIT__";
const SCRIPT_PROLOGUE_RE = /^\s*(?:using\s+|param\s*\()/im;
const WINDOWS_APPS_RE = /[\\/]Microsoft[\\/]WindowsApps(?:[\\/]|$)/i;
const UTF8_PROBE_BYTES = Buffer.from("\u3042\u4e16", "utf8"); // "あ世"
const OEM_CP_TO_DECODER = {
  65001: "utf-8",
  932: "shift_jis",
  936: "gbk",
  950: "big5",
  949: "euc-kr",
  1252: "windows-1252",
  1251: "windows-1251",
  1250: "windows-1250",
  1254: "windows-1254",
  1256: "windows-1256",
  866: "ibm866",
};

let cachedOemCp;
async function getWindowsOemCp() {
  if (cachedOemCp !== undefined) return cachedOemCp;
  cachedOemCp = 65001;
  if (process.platform !== "win32") return cachedOemCp;
  try {
    const koffiMod = await importHost("koffi");
    const koffi = koffiMod.default ?? koffiMod;
    const k32 = koffi.load("kernel32.dll");
    const fn = k32.func("uint32 __stdcall GetOEMCP()");
    const cp = Number(fn());
    if (Number.isFinite(cp) && cp > 0) cachedOemCp = cp;
  } catch { /* fallback to utf-8 */ }
  return cachedOemCp;
}
const windowsOemCpPromise = getWindowsOemCp();
let resolvedOemCp = 65001;
windowsOemCpPromise.then((cp) => { resolvedOemCp = cp; }).catch(() => {});

function pickDecoderForProbe(probeBuf) {
  if (probeBuf.equals(UTF8_PROBE_BYTES)) return "utf-8";
  const mapped = OEM_CP_TO_DECODER[resolvedOemCp];
  if (mapped && mapped !== "utf-8") {
    try {
      if (new TextDecoder(mapped).decode(probeBuf) === "\u3042\u4e16") return mapped;
    } catch { /* ignore */ }
  }
  for (const enc of ["shift_jis", "gbk", "big5", "euc-kr"]) {
    try {
      if (new TextDecoder(enc).decode(probeBuf) === "\u3042\u4e16") return enc;
    } catch { /* ignore */ }
  }
  return "utf-8";
}

// ------------------------------------------------------------------ Executable Resolution (Bug Fix #2)
function candidateExists(candidate) {
  try {
    const st = lstatSync(candidate);
    return st.isFile() || st.isSymbolicLink();
  } catch {
    return false;
  }
}

/**
 * Prefer native `Program Files\PowerShell\7\pwsh.exe`, then non-Store PATH `pwsh.exe`,
 * then inbox Windows PowerShell 5.1 (`powershell.exe`), and ONLY last resort the slow
 * Microsoft Store App Execution Alias (`WindowsApps\pwsh.exe`, ~1,537 ms cold).
 */
export function resolveFastPwshPath(configured, env = process.env, platform = process.platform, existsFn = candidateExists) {
  if (configured !== undefined && configured.length > 0) return configured;
  if (platform !== "win32") return "pwsh";
  const programFiles = env.ProgramFiles ?? "C:\\Program Files";
  const systemRoot = env.SystemRoot ?? "C:\\Windows";
  const primary = [join(programFiles, "PowerShell", "7", "pwsh.exe")];
  const storeFallback = [];
  for (const entry of (env.PATH ?? "").split(";")) {
    const trimmed = entry.trim().replace(/^"|"$/g, "");
    if (!trimmed) continue;
    const cand = join(trimmed, "pwsh.exe");
    if (WINDOWS_APPS_RE.test(cand)) storeFallback.push(cand);
    else primary.push(cand);
  }
  primary.push(join(systemRoot, "System32", "WindowsPowerShell", "v1.0", "powershell.exe"));
  for (const cand of [...primary, ...storeFallback]) {
    if (existsFn(cand)) return cand;
  }
  return "pwsh";
}

function canonicalWorkspace(p) {
  const abs = pathResolve(String(p || process.cwd()));
  try {
    const real = realpathSync(abs);
    return process.platform === "win32" ? real.toLowerCase() : real;
  } catch {
    return process.platform === "win32" ? abs.toLowerCase() : abs;
  }
}

function envPoolEnabled() {
  const v = String(process.env.STRATA_PWSH_POOL ?? "1").trim().toLowerCase();
  return v !== "0" && v !== "off" && v !== "false" && v !== "no";
}

/** ASCII-only JSON serialization (\uXXXX escapes) so Read-Host in CLM is 100% immune to OEM codepages. */
function encodeJsonAscii(obj) {
  return JSON.stringify(obj).replace(/[^\x00-\x7f]/g, (ch) => `\\u${ch.charCodeAt(0).toString(16).padStart(4, "0")}`);
}

// ------------------------------------------------------------------ Bounded Output Collector w/ Spill
let spillSeq = 0;
let sharedSpillDir;
function getSpillDir() {
  sharedSpillDir ??= mkdtempSync(join(tmpdir(), "dsh-pwsh-pool-"));
  return sharedSpillDir;
}
process.once("exit", () => {
  if (!sharedSpillDir) return;
  try { rmdirSync(sharedSpillDir); } catch { /* retained spill files keep dir */ }
});

class BoundedCollector {
  constructor(maxBytes, maxSpillBytes, label) {
    this.maxBytes = maxBytes;
    this.maxSpillBytes = maxSpillBytes;
    this.label = label;
    this.chunks = [];
    this.bytes = 0;
    this.total = 0;
    this.dropped = false;
    this.spillFd = undefined;
    this.spillFile = undefined;
    this.spillDisabled = !(maxSpillBytes > 0);
  }
  pushText(str) {
    if (!str) return;
    this.push(Buffer.from(str, "utf8"));
  }
  push(chunk) {
    if (!chunk || chunk.length === 0) return;
    this.total += chunk.length;
    const overflows = this.bytes + chunk.length > this.maxBytes;
    if (!this.spillDisabled && (overflows || this.spillFd !== undefined)) {
      this._spill(chunk);
    }
    this.chunks.push(chunk);
    this.bytes += chunk.length;
    while (this.bytes > this.maxBytes) {
      const head = this.chunks[0];
      const excess = this.bytes - this.maxBytes;
      if (head.length <= excess) {
        this.chunks.shift();
        this.bytes -= head.length;
      } else {
        this.chunks[0] = head.subarray(excess);
        this.bytes -= excess;
      }
      this.dropped = true;
    }
  }
  _spill(chunk) {
    if (this.total > this.maxSpillBytes) {
      this._discardSpill();
      return;
    }
    try {
      if (this.spillFd === undefined) {
        const file = join(getSpillDir(), `dsh-pwsh-pool-${process.pid}-${++spillSeq}-${randomBytes(6).toString("hex")}-${this.label}.log`);
        this.spillFd = openSync(file, "wx", 0o600);
        this.spillFile = file;
        for (const prior of this.chunks) writeSync(this.spillFd, prior);
      }
      writeSync(this.spillFd, chunk);
    } catch {
      this._discardSpill();
    }
  }
  _discardSpill() {
    const fd = this.spillFd;
    const file = this.spillFile;
    this.spillFd = undefined;
    this.spillFile = undefined;
    this.spillDisabled = true;
    if (fd !== undefined) try { closeSync(fd); } catch { /* ignore */ }
    if (file !== undefined) try { unlinkSync(file); } catch { /* ignore */ }
  }
  seal() {
    if (this.spillFd === undefined) return;
    try { closeSync(this.spillFd); } catch { this.spillFile = undefined; }
    this.spillFd = undefined;
  }
  readFrom(fromByte) {
    const windowStart = this.total - this.bytes;
    const buf = this.chunks.length === 1 ? this.chunks[0] : Buffer.concat(this.chunks);
    const lossy = fromByte < windowStart;
    return {
      text: (lossy ? buf : buf.subarray(Math.max(0, fromByte - windowStart))).toString("utf8"),
      nextOffset: this.total,
      lossy,
      ...(this.spillFile !== undefined ? { spillPath: this.spillFile } : {}),
    };
  }
  finalOutput() {
    this.seal();
    const r = this.readFrom(0);
    return {
      text: r.text,
      truncated: this.dropped,
      ...(r.spillPath !== undefined ? { spillPath: r.spillPath } : {}),
    };
  }
}

// ------------------------------------------------------------------ Sandbox Classification Helpers
const EXECUTABLE_SPAWN_CODES = new Set(["EACCES", "ENOENT"]);
function isUsableWorkdir(dir) {
  try {
    if (!statSync(dir).isDirectory()) return false;
    accessSync(dir, constants.X_OK);
    return true;
  } catch {
    return false;
  }
}
function isRunnerSpawnFailure(error, runnerProgram, workdir) {
  if (runnerProgram === undefined || !isUsableWorkdir(workdir)) return false;
  if (typeof error !== "object" || error === null) return false;
  const { code, path, syscall } = error;
  if (typeof code !== "string" || !EXECUTABLE_SPAWN_CODES.has(code)) return false;
  if (typeof syscall !== "string") return false;
  const exact = `spawn ${runnerProgram}`;
  if (path === undefined) return syscall === exact;
  if (typeof path !== "string" || path.length === 0 || path !== runnerProgram) return false;
  return syscall === "spawn" || syscall === exact;
}
const PWSH_LOCALE_INVARIANT_DENIALS = [
  "permissiondenied:",
  "unauthorizedaccess",
];
function matchesSignature(exitCode, stderr, signatures) {
  if (exitCode === null || exitCode === 0 || !Array.isArray(signatures) || signatures.length === 0) return false;
  const raw = String(stderr || "").toLowerCase();
  // Collapse PowerShell 5.1 column-80 line wraps so split tokens (e.g. "Unauthorized \r\n   AccessException") still match
  const unwrapped = raw.replace(/\s*\r?\n\s+/g, "");
  const allSigs = [...signatures, ...PWSH_LOCALE_INVARIANT_DENIALS];
  return allSigs.some((sig) => {
    const s = String(sig).toLowerCase();
    return raw.includes(s) || unwrapped.includes(s);
  });
}
function classifyRunnerFailure(exitCode, stderr, rules) {
  if (exitCode === null || exitCode === 0 || !Array.isArray(rules) || rules.length === 0) return undefined;
  const lines = String(stderr || "").split(/\r?\n/);
  for (const rule of rules) {
    if (rule.allowedExitCodes !== undefined && !rule.allowedExitCodes.includes(exitCode)) continue;
    const info = new Set((rule.informationalLines ?? []).map((l) => l.toLowerCase()));
    const fatals = (rule.fatalSignatures ?? []).filter((s) => s.trim().length > 0).map((s) => s.toLowerCase());
    for (const line of lines) {
      const lowered = line.toLowerCase();
      if (info.has(lowered)) continue;
      if (fatals.some((sig) => lowered.includes(sig))) return { detail: line };
    }
  }
  return undefined;
}

// ------------------------------------------------------------------ PowerShell Persistent Worker Scripts
/**
 * Build worker argv for either ConstrainedLanguage (`read-only`) or FullLanguage (`workspace-write` / `danger-full-access`).
 * Uses `-Command` (plain text, zero CLIXML overhead) and pure cmdlets in CLM (zero `.NET` calls -> 0 preamble stderr!).
 */
export function buildWorkerArgv(pwshExe, isConstrained) {
  if (isConstrained) {
    // Run the entire worker loop inside an isolated anonymous New-Module SessionState while executing
    // user commands via a scriptblock created in the outer SessionState (`-ArgumentList`).
    // This guarantees ZERO dynamic-scope leak of `$r`, `$r.n` (128-bit nonce), `$ln`, or worker internals
    // across direct variable access and `Get-Variable -Scope 0..5`!
    const script = [
      "$ProgressPreference='SilentlyContinue'",
      "& (New-Module -ScriptBlock {}) {",
      "  param($__exec)",
      "  chcp 65001 > $null",
      "  $__cSLoc = Get-Command Set-Location -CommandType Cmdlet",
      "  $__cGci = Get-Command Get-ChildItem -CommandType Cmdlet",
      "  $__cSItm = Get-Command Set-Item -CommandType Cmdlet",
      "  $__cRItm = Get-Command Remove-Item -CommandType Cmdlet",
      "  $__cCfj = Get-Command ConvertFrom-Json -CommandType Cmdlet",
      "  $__cWOut = Get-Command Write-Output -CommandType Cmdlet",
      "  $__cWErr = Get-Command Write-Error -CommandType Cmdlet",
      "  $__cRHost = Get-Command Read-Host -CommandType Cmdlet",
      "  $__cIex = Get-Command Invoke-Expression -CommandType Cmdlet",
      "  $__cGProc = Get-Command Get-Process -CommandType Cmdlet",
      "  & $__cWOut ('__STRATA_ENC:' + (& $__cCfj '\"\\u3042\\u4e16\"') + '__')",
      "  $__home = $PWD.Path",
      "  $__baseEnv = @{}",
      "  foreach($__it in (& $__cGci Env:)){ $__baseEnv[$__it.Name] = $__it.Value }",
      "  $__cnt = 0",
      "  function __m($n1,$n2){$__ev=$global:ErrorView; $global:ErrorView='CategoryView'; & $__cWErr -Message 'x' -CategoryTargetName ('S1_' + $n1) -CategoryTargetType ('S2_' + $n2) -CategoryReason 'STRATA_EEND' -ErrorAction Continue; $global:ErrorView=$__ev}",
      "  function __e($er){& $__cWErr -ErrorRecord $er -ErrorAction Continue}",
      "  while($true){",
      "    $ln = & $__cRHost",
      `    if($null -eq $ln -or $ln -eq '${EXIT_SENTINEL}'){break}`,
      "    if($ln.Length -eq 0){continue}",
      "    $r = & $__cCfj -InputObject $ln",
      "    $__cnt++",
      "    $__prevEap = $global:ErrorActionPreference; if($null -eq $__prevEap){$__prevEap='Continue'}",
      "    $__prevEv = $global:ErrorView",
      "    $global:ErrorActionPreference = 'Continue'",
      "    $ErrorActionPreference = 'Continue'",
      "    $global:LASTEXITCODE = $null",
      "    $__st = @{ok=$true}",
      "    & $__cWOut ('__STRATA_BEG_' + $r.n + '__')",
      "    try {",
      "      if($null -ne $r.e){",
      "        foreach($__p in $r.e.PSObject.Properties){",
      "          $__v = [string]$__p.Value",
      "          if(-not $__baseEnv.ContainsKey($__p.Name) -or $__baseEnv[$__p.Name] -cne $__v){",
      "            & $__cSItm -LiteralPath ('Env:' + $__p.Name) -Value $__v -ErrorAction SilentlyContinue",
      "          }",
      "        }",
      "      }",
      "      if($PWD.Path -cne $r.c){ & $__cSLoc -LiteralPath $r.c -ErrorAction Stop }",
      "      & $__exec $r.s $__st $__cIex",
      "    } catch {",
      "      $__st.ok = $false",
      "      __e $_",
      "    } finally {",
      "      $global:ErrorActionPreference = $__prevEap",
      "      $ErrorActionPreference = 'Continue'",
      "      $global:ErrorView = $__prevEv",
      "      if($PWD.Path -cne $__home){ & $__cSLoc -LiteralPath $__home -ErrorAction SilentlyContinue }",
      "      $__seen = @{}; $__matched = 0",
      "      foreach($__it in (& $__cGci Env:)){",
      "        $__bv = $__baseEnv[$__it.Name]",
      "        if($null -eq $__bv -and -not $__baseEnv.ContainsKey($__it.Name)){",
      "          & $__cRItm -LiteralPath ('Env:' + $__it.Name) -ErrorAction SilentlyContinue",
      "        } else {",
      "          $__seen[$__it.Name] = $true; $__matched++",
      "          if($__it.Value -cne $__bv){",
      "            & $__cSItm -LiteralPath ('Env:' + $__it.Name) -Value $__bv -ErrorAction SilentlyContinue",
      "          }",
      "        }",
      "      }",
      "      if($__matched -lt $__baseEnv.Count){",
      "        foreach($__k in $__baseEnv.Keys){",
      "          if(-not $__seen.ContainsKey($__k)){",
      "            & $__cSItm -LiteralPath ('Env:' + $__k) -Value $__baseEnv[$__k] -ErrorAction SilentlyContinue",
      "          }",
      "        }",
      "      }",
      "    }",
      "    if($__st.ok){$__ec = 0}elseif($null -ne $global:LASTEXITCODE -and [int]$global:LASTEXITCODE -ne 0){$__ec = [int]$global:LASTEXITCODE}else{$__ec = 1}",
      `    $__ws = 0; if(($__cnt % ${WORKER_MEM_CHECK_INTERVAL}) -eq 0){ try { $__ws = (& $__cGProc -Id $PID -ErrorAction SilentlyContinue).WorkingSet64 } catch {} }`,
      "    & $__cWOut ''",
      "    & $__cWOut ('__STRATA_END_' + $r.n + ':' + $__ec + ':' + $__ws + '__')",
      "    __m $r.n.Substring(0,16) $r.n.Substring(16,16)",
      "  }",
      "} {",
      "  param($__strata_c,$__strata_h,$__strata_i)",
      "  $__strata_h.ok=$true",
      "  & { param($__c,$__h,$__i) & $__i -Command (\"do { try {`n\" + $__c + \"`n;`n} finally { `$__h.ok = `$? } } while (`$false)\") } $__strata_c $__strata_h $__strata_i",
      "}",
    ].join("\n");
    return [pwshExe, "-NoLogo", "-NoProfile", "-Command", script];
  }

  // FullLanguage worker: anonymous New-Module SessionState isolation + pure .NET [Environment] (0.07 ms!) + __STRATA_BEG framing.
  const script = [
    "$ProgressPreference='SilentlyContinue'",
    "& (New-Module -ScriptBlock {}) {",
    "  param($__exec)",
    "  $__u = [System.Text.UTF8Encoding]::new($false)",
    "  [Console]::InputEncoding = $__u; [Console]::OutputEncoding = $__u; $OutputEncoding = $__u",
    "  $__cSLoc = Get-Command Set-Location -CommandType Cmdlet",
    "  $__cCfj = Get-Command ConvertFrom-Json -CommandType Cmdlet",
    "  $__home = $PWD.Path",
    "  $__baseEnv = [System.Collections.Generic.Dictionary[string,string]]::new([System.StringComparer]::OrdinalIgnoreCase)",
    "  foreach($__de in [Environment]::GetEnvironmentVariables().GetEnumerator()){ $__baseEnv[[string]$__de.Key] = [string]$__de.Value }",
    "  $__cnt = 0",
    "  function __e($t){[Console]::Error.WriteLine([string]$t)}",
    "  while($true){",
    "    $ln = [Console]::In.ReadLine()",
    `    if($null -eq $ln -or $ln -eq '${EXIT_SENTINEL}'){break}`,
    "    if($ln.Length -eq 0){continue}",
    "    $r = & $__cCfj -InputObject $ln",
    "    $__cnt++",
    "    $__prevEap = $global:ErrorActionPreference; if($null -eq $__prevEap){$__prevEap='Continue'}",
    "    $__prevEv = $global:ErrorView",
    "    $global:ErrorActionPreference = 'Continue'",
    "    $ErrorActionPreference = 'Continue'",
    "    $global:LASTEXITCODE = $null",
    "    $__st = @{ok=$true}",
    "    [Console]::Out.WriteLine('__STRATA_BEG_' + $r.n + '__'); [Console]::Out.Flush()",
    "    try {",
    "      if($null -ne $r.e){",
    "        foreach($__p in $r.e.PSObject.Properties){",
    "          $__v = [string]$__p.Value",
    "          $__old = $null",
    "          if(-not $__baseEnv.TryGetValue($__p.Name, [ref]$__old) -or $__old -cne $__v){",
    "            [Environment]::SetEnvironmentVariable($__p.Name, $__v, 'Process')",
    "          }",
    "        }",
    "      }",
    "      if($PWD.Path -cne $r.c){ & $__cSLoc -LiteralPath $r.c -ErrorAction Stop }",
    "      & $__exec $r.s $__st",
    "    } catch {",
    "      $__st.ok = $false",
    "      __e $_",
    "    } finally {",
    "      $global:ErrorActionPreference = $__prevEap",
    "      $ErrorActionPreference = 'Continue'",
    "      $global:ErrorView = $__prevEv",
    "      if($PWD.Path -cne $__home){ & $__cSLoc -LiteralPath $__home -ErrorAction SilentlyContinue }",
    "      $__cur = [Environment]::GetEnvironmentVariables()",
    "      $__matched = 0",
    "      foreach($__de in $__cur.GetEnumerator()){",
    "        $__k = [string]$__de.Key; $__v = [string]$__de.Value; $__bv = $null",
    "        if(-not $__baseEnv.TryGetValue($__k, [ref]$__bv)){",
    "          [Environment]::SetEnvironmentVariable($__k, $null, 'Process')",
    "        } else {",
    "          $__matched++",
    "          if($__v -cne $__bv){ [Environment]::SetEnvironmentVariable($__k, $__bv, 'Process') }",
    "        }",
    "      }",
    "      if($__matched -lt $__baseEnv.Count){",
    "        foreach($__kv in $__baseEnv.GetEnumerator()){",
    "          if(-not $__cur.Contains($__kv.Key)){ [Environment]::SetEnvironmentVariable($__kv.Key, $__kv.Value, 'Process') }",
    "        }",
    "      }",
    "    }",
    "    if($__st.ok){$__ec = 0}elseif($null -ne $global:LASTEXITCODE -and [int]$global:LASTEXITCODE -ne 0){$__ec = [int]$global:LASTEXITCODE}else{$__ec = 1}",
    `    $__ws = 0; if(($__cnt % ${WORKER_MEM_CHECK_INTERVAL}) -eq 0){ try { $__ws = [System.Diagnostics.Process]::GetCurrentProcess().WorkingSet64 } catch {} }`,
    "    [Console]::Out.WriteLine(); [Console]::Out.WriteLine('__STRATA_END_' + $r.n + ':' + $__ec + ':' + $__ws + '__'); [Console]::Out.Flush()",
    "    [Console]::Error.WriteLine(); [Console]::Error.WriteLine('__STRATA_EEND_' + $r.n + '__'); [Console]::Error.Flush()",
    "  }",
    "} {",
    "  param($__strata_c,$__strata_h)",
    "  $__strata_h.ok=$true",
    "  & { param($__c,$__h) & ([scriptblock]::Create(\"do { try {`n\" + $__c + \"`n;`n} finally { `$__h.ok = `$? } } while (`$false)\")) } $__strata_c $__strata_h",
    "}",
  ].join("\n");
  return [pwshExe, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script];
}

// ------------------------------------------------------------------ Pooled Worker Lifecycle
class PooledWorker {
  constructor(pool, key, mode, isConstrained, handle, confined, workdir) {
    this.pool = pool;
    this.key = key;
    this.mode = mode;
    this.isConstrained = isConstrained;
    this.handle = handle;
    this.confined = confined; // { enforcement, denialSignatures, runnerFailureRules, argv } | undefined
    this.spawnWorkdir = workdir;
    this.busy = true; // Reserved synchronously at creation until first command completes (prevents ADV-1 double-assign)
    this.dead = false;
    this.commandsRun = 0;
    this.lastUsedAt = Date.now();
    this.idleTimer = undefined;
    this.active = null;
    this.outBuf = "";
    this.errBuf = "";
    this.bootStderr = "";
    this.encResolved = !isConstrained;
    this.probeRaw = Buffer.alloc(0);
    this.outDecoder = new TextDecoder("utf-8");
    this.errDecoder = new TextDecoder("utf-8");
    this.pendingErrChunks = [];

    handle.stdout?.on("data", (chunk) => this._onStdout(chunk));
    handle.stderr?.on("data", (chunk) => this._onStderr(chunk));
    handle.stdin?.on("error", () => { this._onDeath({ exitCode: 1, signal: null }, undefined); });
    handle.done.then(
      (outcome) => this._onDeath(outcome, undefined),
      (error) => this._onDeath(undefined, error),
    );
  }

  armIdleTimer(maxIdleMs) {
    this.clearIdleTimer();
    if (this.dead || this.busy || !(maxIdleMs > 0)) return;
    this.idleTimer = setTimeout(() => {
      if (!this.busy && !this.dead) this.destroy("idle");
    }, maxIdleMs);
    this.idleTimer.unref?.();
  }

  clearIdleTimer() {
    if (this.idleTimer !== undefined) {
      clearTimeout(this.idleTimer);
      this.idleTimer = undefined;
    }
  }

  destroy(reason = "dispose") {
    if (this.dead) return;
    this.dead = true;
    this.clearIdleTimer();
    this.pool._removeWorker(this);
    if (reason === "host-exit") {
      try { this.handle.terminateForHostExit?.(); } catch { /* ignore */ }
      return;
    }
    try {
      if (!this.busy && this.handle.stdin && !this.handle.stdin.destroyed) {
        this.handle.stdin.write(`${EXIT_SENTINEL}\n`);
        this.handle.stdin.end();
      }
    } catch { /* ignore */ }
    try { this.handle.terminate(); } catch { /* ignore */ }
  }

  _onStdout(chunk) {
    let rawBuf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(String(chunk), "utf8");
    if (!this.encResolved) {
      this.probeRaw = Buffer.concat([this.probeRaw, rawBuf]);
      const headMark = Buffer.from("__STRATA_ENC:", "ascii");
      const tailMark = Buffer.from("__", "ascii");
      const hi = this.probeRaw.indexOf(headMark);
      if (hi < 0) {
        if (this.probeRaw.length > 4096) this.encResolved = true;
        else return;
      } else {
        const afterHead = hi + headMark.length;
        const ti = this.probeRaw.indexOf(tailMark, afterHead);
        if (ti < 0) return;
        const probeBytes = this.probeRaw.subarray(afterHead, ti);
        const enc = pickDecoderForProbe(probeBytes);
        this.outDecoder = new TextDecoder(enc);
        this.errDecoder = new TextDecoder(enc);
        this.encResolved = true;
        let restStart = ti + tailMark.length;
        if (this.probeRaw[restStart] === 0x0d) restStart++;
        if (this.probeRaw[restStart] === 0x0a) restStart++;
        rawBuf = this.probeRaw.subarray(restStart);
        this.probeRaw = Buffer.alloc(0);
        if (this.pendingErrChunks.length > 0) {
          const queued = this.pendingErrChunks;
          this.pendingErrChunks = [];
          for (const q of queued) this._onStderr(q);
        }
        if (rawBuf.length === 0) return;
      }
    }
    const text = this.outDecoder.decode(rawBuf, { stream: true });
    const a = this.active;
    if (!a) {
      // Defense-in-depth (ADV-3): unexpected non-empty stdout while idle -> taint & immediately destroy worker!
      if (this.commandsRun > 0 && text.length > 0) this.destroy("unexpected-idle-stdout");
      return;
    }
    if (a.outDone) {
      if (text.length > 0) a.tainted = true;
      return;
    }
    this.outBuf += text;

    if (!a.begSeen) {
      const begMark = `__STRATA_BEG_${a.nonce}__`;
      const idx = this.outBuf.indexOf(begMark);
      if (idx < 0) {
        if (this.outBuf.length > begMark.length + 1024) {
          this.outBuf = this.outBuf.slice(-(begMark.length + 256));
        }
        return;
      }
      // In FullLanguage, ReadLine() never echoes stdin; stray pre-BEG bytes indicate desync/taint -> recycle after cmd
      if (!this.isConstrained && idx > 0) a.tainted = true;
      this.outBuf = this.outBuf.slice(idx + begMark.length).replace(/^\r?\n/, "");
      a.begSeen = true;
    }

    const endRe = a.outEndRe;
    const m = endRe.exec(this.outBuf);
    if (m) {
      // Both CLM (`Write-Output ''`) and FullLanguage (`[Console]::Out.WriteLine()`) emit a separator
      // newline immediately before the sentinel, so `m.index` trims ONLY the separator and preserves
      // user output verbatim (both with and without trailing newline).
      const body = this.outBuf.slice(0, m.index);
      const trailing = this.outBuf.slice(m.index + m[0].length);
      if (trailing.length > 0) a.tainted = true;
      this.outBuf = "";
      a.stdoutCollector.pushText(body);
      a.exitCode = Number(m[1]);
      a.wsBytes = Number(m[2]) || 0;
      a.outDone = true;
      this._tryComplete();
      return;
    }

    // Stream safe non-sentinel prefix bytes live into stdoutCollector for job_output parity!
    if (this.outBuf.length > STREAM_HOLD_BYTES) {
      const safeLen = this.outBuf.length - STREAM_HOLD_BYTES;
      a.stdoutCollector.pushText(this.outBuf.slice(0, safeLen));
      this.outBuf = this.outBuf.slice(safeLen);
    }
  }

  _onStderr(chunk) {
    const rawBuf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(String(chunk), "utf8");
    if (!this.encResolved) {
      this.pendingErrChunks.push(rawBuf);
      return;
    }
    const text = this.errDecoder.decode(rawBuf, { stream: true });
    const a = this.active;
    if (!a) {
      if (this.commandsRun > 0 && text.length > 0) {
        this.destroy("unexpected-idle-stderr");
        return;
      }
      this.bootStderr = (this.bootStderr + text).slice(-8192);
      return;
    }
    if (a.errDone) {
      if (text.length > 0) a.tainted = true;
      return;
    }
    this.errBuf += text;
    const m = a.errEndRe.exec(this.errBuf);
    if (m) {
      const body = this.errBuf.slice(0, m.index);
      const trailing = this.errBuf.slice(m.index + m[0].length);
      if (trailing.length > 0) a.tainted = true;
      this.errBuf = "";
      a.stderrCollector.pushText(body);
      a.errDone = true;
      this._tryComplete();
      return;
    }

    if (this.errBuf.length > STREAM_HOLD_BYTES) {
      const safeLen = this.errBuf.length - STREAM_HOLD_BYTES;
      a.stderrCollector.pushText(this.errBuf.slice(0, safeLen));
      this.errBuf = this.errBuf.slice(safeLen);
    }
  }

  _tryComplete() {
    const a = this.active;
    if (!a || !a.outDone || !a.errDone) return;
    this.active = null;
    this.commandsRun += 1;
    this.lastUsedAt = Date.now();
    this.outBuf = "";
    this.errBuf = "";
    const shouldRecycle =
      a.tainted ||
      this.commandsRun >= this.pool.maxCommandsPerWorker ||
      (a.wsBytes > 0 && a.wsBytes > this.pool.maxMemoryBytes);
    if (shouldRecycle) {
      this.destroy("recycle");
      this.busy = false;
    } else {
      this.busy = false;
      this.armIdleTimer(this.pool.maxIdleMs);
    }
    a.finish({ exitCode: a.exitCode, signal: null, providerError: undefined });
  }

  _onDeath(outcome, error) {
    if (this.dead && !this.active) return;
    this.dead = true;
    this.clearIdleTimer();
    this.pool._removeWorker(this);
    const a = this.active;
    if (!a) return;
    this.active = null;
    this.busy = false;
    // Flush any remaining buffered output (e.g. if user command ran `exit 42` before sentinel!)
    if (this.pendingErrChunks.length > 0) {
      for (const q of this.pendingErrChunks) {
        this.errBuf += this.errDecoder.decode(q, { stream: true });
      }
      this.pendingErrChunks = [];
    }
    const tailOut = this.outDecoder.decode();
    if (tailOut) this.outBuf += tailOut;
    const tailErr = this.errDecoder.decode();
    if (tailErr) this.errBuf += tailErr;
    if (this.outBuf.length > 0 && (!this.isConstrained || a.begSeen)) {
      a.stdoutCollector.pushText(this.outBuf);
    }
    if (this.errBuf.length > 0) {
      a.stderrCollector.pushText(this.errBuf);
    } else if (this.bootStderr.length > 0) {
      a.stderrCollector.pushText(this.bootStderr);
    }
    this.outBuf = "";
    this.errBuf = "";
    if (error !== undefined) {
      a.finish({ exitCode: null, signal: null, providerError: error });
    } else {
      a.finish({
        exitCode: outcome?.exitCode ?? null,
        signal: outcome?.signal ?? null,
        providerError: undefined,
      });
    }
  }

  runCommand(spec, stdoutCollector, stderrCollector, spawnSignal, classify, disarm) {
    this.clearIdleTimer();
    this.busy = true;
    this.outBuf = "";
    this.errBuf = "";
    const nonce = randomBytes(16).toString("hex");
    const n1 = nonce.slice(0, 16);
    const n2 = nonce.slice(16, 32);
    const outEndRe = new RegExp(`(?:^|\\r?\\n)__STRATA_END_${nonce}:(-?\\d+):(\\d+)__\\r?\\n`);
    const errEndRe = this.isConstrained
      ? new RegExp(`NotSpecified:\\s*\\(S1_${n1}:S2_${n2}\\)\\s*\\[Write-Error\\],\\s*STRATA_EEND[^\\r\\n]*\\r?\\n`)
      : new RegExp(`(?:^|\\r?\\n)__STRATA_EEND_${nonce}__\\r?\\n`);

    const envOverlay = {
      ...ENV_OVERRIDES,
      ...spec.env,
      ...spec.dshEnv,
    };
    const envDiff = {};
    let hasEnvDiff = false;
    for (const [k, v] of Object.entries(envOverlay)) {
      if (v === undefined) continue;
      const sv = String(v);
      if (ENV_OVERRIDES[k] !== sv) {
        envDiff[k] = sv;
        hasEnvDiff = true;
      }
    }
    const payload = encodeJsonAscii({
      n: nonce,
      c: spec.workdir,
      ...(hasEnvDiff ? { e: envDiff } : {}),
      s: spec.command,
    });

    const settled = Promise.withResolvers();
    let done = false;
    let providerFailure;
    let providerFailureReported = false;
    const consumeProviderFailure = () => {
      if (providerFailure === undefined || providerFailureReported) return "";
      providerFailureReported = true;
      return providerFailure.note;
    };

    const observedStderr = {
      readFrom: (fromByte) => {
        if (providerFailure === undefined) return stderrCollector.readFrom(fromByte);
        const note = Buffer.from(providerFailure.note, "utf8");
        return {
          text: note.subarray(Math.min(fromByte, note.length)).toString("utf8"),
          nextOffset: note.length,
          lossy: false,
        };
      },
    };

    let stdoutOffset = 0;
    let stderrOffset = 0;
    let resultPromise;

    const finish = ({ exitCode, signal, providerError }) => {
      if (done) return;
      done = true;
      spawnSignal?.removeEventListener("abort", onAbort);
      stdoutCollector.seal();
      stderrCollector.seal();
      disarm();
      if (providerError !== undefined) {
        if (proc.status === "killed" || spawnSignal?.aborted === true) {
          proc.status = "killed";
          this._stampSandbox(proc, stderrCollector.readFrom(0).text, false, undefined);
          settled.resolve();
          return;
        }
        proc.status = "killed";
        let detail = "unprintable provider failure";
        try { detail = String(providerError); } catch { /* ignore */ }
        providerFailure = { error: providerError, note: `subprocess failed before reporting an outcome: ${detail}` };
        this._stampSandbox(proc, providerFailure.note, true, providerError);
        settled.resolve();
        return;
      }
      if (proc.status === "running") {
        proc.status = spawnSignal?.aborted === true || signal !== null ? "killed" : "completed";
      }
      proc.exitCode = exitCode;
      proc.signal = signal;
      this._stampSandbox(proc, stderrCollector.readFrom(0).text, false, undefined);
      settled.resolve();
    };

    const killWorker = () => {
      if (proc.status !== "running") return false;
      proc.status = "killed";
      this.destroy("kill");
      const join = typeof this.handle.waitForExit === "function"
        ? Promise.race([
            this.handle.waitForExit().catch(() => {}),
            new Promise((resolve) => {
              const t = setTimeout(resolve, 1500);
              t.unref?.();
            }),
          ])
        : Promise.resolve();
      join.then(() => finish({ exitCode: null, signal: null, providerError: undefined }));
      return true;
    };

    const onAbort = () => { killWorker(); };
    spawnSignal?.addEventListener("abort", onAbort, { once: true });

    const proc = {
      status: "running",
      exitCode: null,
      signal: null,
      observed: {
        stdout: stdoutCollector,
        stderr: observedStderr,
      },
      done: settled.promise,
      readOutput: () => {
        const out = stdoutCollector.readFrom(stdoutOffset);
        const err = stderrCollector.readFrom(stderrOffset);
        stdoutOffset = out.nextOffset;
        stderrOffset = err.nextOffset;
        const pf = consumeProviderFailure();
        const fSep = err.text.length > 0 && !err.text.endsWith("\n") ? "\n" : "";
        const errText = err.text + (pf.length > 0 ? `${fSep}${pf}` : "");
        const sep = out.text.length > 0 && !out.text.endsWith("\n") ? "\n" : "";
        return {
          delta: out.text + (errText.length > 0 ? `${sep}[stderr]\n${errText}` : ""),
          lossy: out.lossy || err.lossy,
          ...(out.spillPath !== undefined ? { stdoutSpillPath: out.spillPath } : {}),
          ...(err.spillPath !== undefined ? { stderrSpillPath: err.spillPath } : {}),
        };
      },
      kill: killWorker,
      result: () => {
        resultPromise ??= proc.done.then(() => {
          if (providerFailure !== undefined) {
            if (spec.signal?.aborted === true) spec.signal.throwIfAborted();
            if (this.confined !== undefined && isRunnerSpawnFailure(providerFailure.error, this.confined.argv[0], spec.workdir)) {
              throw new SandboxUnavailableError(this.mode, String(providerFailure.error));
            }
            throw providerFailure.error;
          }
          const baseResult = {
            exitCode: proc.exitCode,
            signal: proc.signal,
            ...classify(),
            timeoutMs: spec.timeoutMs,
            stdout: stdoutCollector.finalOutput(),
            stderr: stderrCollector.finalOutput(),
          };
          if (this.mode === "danger-full-access" || this.confined === undefined) {
            return { ...baseResult, sandbox: { mode: this.mode, denied: false } };
          }
          const rf = classifyRunnerFailure(baseResult.exitCode, baseResult.stderr.text, this.confined.runnerFailureRules);
          if (rf !== undefined) throw new SandboxUnavailableError(this.mode, rf.detail);
          return {
            ...baseResult,
            sandbox: {
              mode: this.mode,
              denied: matchesSignature(baseResult.exitCode, baseResult.stderr.text, this.confined.denialSignatures),
              enforcement: this.confined.enforcement,
            },
          };
        });
        return resultPromise;
      },
    };

    this.active = {
      nonce,
      outEndRe,
      errEndRe,
      begSeen: false,
      tainted: false,
      stdoutCollector,
      stderrCollector,
      outDone: false,
      errDone: false,
      exitCode: 0,
      wsBytes: 0,
      finish,
    };

    if (spawnSignal?.aborted === true) {
      killWorker();
      return proc;
    }

    try {
      this.handle.stdin.write(`${payload}\n`);
    } catch (error) {
      this.destroy("write-error");
      finish({ exitCode: null, signal: null, providerError: error });
    }
    return proc;
  }

  _stampSandbox(proc, stderrText, providerRejected, providerError) {
    if (this.mode === "danger-full-access" || this.confined === undefined) return;
    const runnerFailed = providerRejected
      ? isRunnerSpawnFailure(providerError, this.confined.argv[0], this.spawnWorkdir)
      : classifyRunnerFailure(proc.exitCode, stderrText, this.confined.runnerFailureRules) !== undefined;
    proc.sandbox = {
      mode: this.mode,
      denied: !runnerFailed && matchesSignature(proc.exitCode, stderrText, this.confined.denialSignatures),
      enforcement: this.confined.enforcement,
      ...(runnerFailed ? { runnerFailed } : {}),
    };
  }
}

// ------------------------------------------------------------------ PooledSandboxPwshExecutor (ctx.shell)
const baseDict = SandboxPwshExecutor.Config?.dict ?? {};

export class PooledSandboxPwshExecutor extends SandboxPwshExecutor {
  static inject = SandboxPwshExecutor.inject;
  static Config = z.object({
    ...baseDict,
    poolEnabled: z.boolean().default(true).volatile(),
    maxWorkers: z.number().default(DEFAULT_MAX_WORKERS).volatile(),
    maxPerKey: z.number().default(DEFAULT_MAX_PER_KEY).volatile(),
    maxCommandsPerWorker: z.number().default(DEFAULT_MAX_COMMANDS_PER_WORKER).volatile(),
    maxIdleMs: z.number().default(DEFAULT_MAX_IDLE_MS).volatile(),
    maxMemoryBytes: z.number().default(DEFAULT_MAX_MEMORY_BYTES).volatile(),
  });

  constructor(ctx, config) {
    super(ctx, config);
    this._workers = new Set();
    this._byKey = new Map();
    this._spawningTotal = 0;
    this._spawningByKey = new Map();
    this._disposed = false;
    this._fastDeclared = undefined;
    this._fastResolved = undefined;
    this._onHostExit = () => {
      for (const w of [...this._workers]) w.destroy("host-exit");
    };
    process.once("exit", this._onHostExit);
    ctx.effect?.(() => () => {
      this.disposePool();
    });
    ctx.logger?.info?.(`dsh-pwsh-pool: started (enabled=${this.poolEnabled}, pwsh=${this.pwshPath})`);
  }

  get poolEnabled() {
    return process.platform === "win32" && this.config.poolEnabled.get() !== false && envPoolEnabled();
  }
  get maxWorkers() { return Math.max(1, Number(this.config.maxWorkers.get()) || DEFAULT_MAX_WORKERS); }
  get maxPerKey() { return Math.max(1, Number(this.config.maxPerKey.get()) || DEFAULT_MAX_PER_KEY); }
  get maxCommandsPerWorker() { return Math.max(1, Number(this.config.maxCommandsPerWorker.get()) || DEFAULT_MAX_COMMANDS_PER_WORKER); }
  get maxIdleMs() { return Math.max(1000, Number(this.config.maxIdleMs.get()) || DEFAULT_MAX_IDLE_MS); }
  get maxMemoryBytes() { return Math.max(32 * 1024 * 1024, Number(this.config.maxMemoryBytes.get()) || DEFAULT_MAX_MEMORY_BYTES); }

  /** Bug Fix #2: Deprioritize slow Microsoft Store WindowsApps\pwsh.exe unless explicitly configured. */
  get pwshPath() {
    const declared = this.config.pwshPath.get();
    if (declared !== this._fastDeclared || this._fastResolved === undefined) {
      this._fastResolved = resolveFastPwshPath(declared);
      this._fastDeclared = declared;
    }
    return this._fastResolved;
  }

  /** Fail-closed policy resolution (ADV-6): never default undefined sandboxPolicy to danger-full-access. */
  _resolvePolicy(spec) {
    const policy = spec.sandboxPolicy ?? this.ctx.sandboxPolicy?.resolve?.();
    if (!policy || typeof policy.mode !== "string" || policy.mode.length === 0) {
      throw new SandboxUnavailableError("unknown", "dsh-pwsh-pool: missing sandboxPolicy");
    }
    return policy;
  }

  /** Bug Fix #1 (also protects cold fallbacks): never prepend FullLanguage ENCODING_PREAMBLE in read-only CLM. */
  argv(spec) {
    const mode = spec.sandboxPolicy?.mode ?? this.ctx.sandboxPolicy?.defaultMode;
    const prefix = mode === "read-only" ? "" : ENCODING_PREAMBLE;
    return [this.pwshPath, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", `${prefix}${spec.command}`];
  }

  disposePool() {
    this._disposed = true;
    process.removeListener("exit", this._onHostExit);
    for (const w of [...this._workers]) w.destroy("dispose");
    this._workers.clear();
    this._byKey.clear();
  }

  _poolKey(spec, policy) {
    const mode = policy.mode;
    const wsRoot = canonicalWorkspace(policy.workspaceRoot ?? spec.workdir);
    const extraRoots = Array.isArray(policy.writableRoots)
      ? policy.writableRoots.map((r) => canonicalWorkspace(r)).sort()
      : [];
    return JSON.stringify([
      policy.sessionId ?? "",
      spec.dshEnv?.DSH_SESSION_ID ?? "",
      spec.dshEnv?.DSH_AGENT_ID ?? "",
      mode,
      wsRoot,
      this.pwshPath,
      ...extraRoots,
    ]);
  }

  _removeWorker(worker) {
    this._workers.delete(worker);
    const list = this._byKey.get(worker.key);
    if (list) {
      const idx = list.indexOf(worker);
      if (idx >= 0) list.splice(idx, 1);
      if (list.length === 0) this._byKey.delete(worker.key);
    }
  }

  _evictLruIdleIfFull() {
    while (this._workers.size + this._spawningTotal >= this.maxWorkers) {
      let oldest = null;
      for (const w of this._workers) {
        if (!w.busy && !w.dead && (oldest === null || w.lastUsedAt < oldest.lastUsedAt)) oldest = w;
      }
      if (!oldest) return false;
      oldest.destroy("lru-evict");
    }
    return true;
  }

  async _acquireWorker(spec, policy, spawnSignal) {
    if (this._disposed) return null;
    const key = this._poolKey(spec, policy);
    const list = this._byKey.get(key) ?? [];
    // ADV-1: reserve idle worker SYNCHRONOUSLY before returning so concurrent calls never double-assign!
    for (const w of list) {
      if (!w.busy && !w.dead) {
        w.busy = true;
        w.clearIdleTimer();
        return w;
      }
    }
    // ADV-2: enforce maxPerKey & maxWorkers SYNCHRONOUSLY including in-flight spawns before any `await`!
    const spawningForKey = this._spawningByKey.get(key) ?? 0;
    if (list.length + spawningForKey >= this.maxPerKey) return null; // Busy slots saturated -> safe cold fallback
    if (!this._evictLruIdleIfFull()) return null;

    this._spawningTotal += 1;
    this._spawningByKey.set(key, spawningForKey + 1);
    try {
      const mode = policy.mode;
      const isConstrained = mode === "read-only";
      const rawArgv = buildWorkerArgv(this.pwshPath, isConstrained);
      const spawnCwd = policy.workspaceRoot ? pathResolve(policy.workspaceRoot) : spec.workdir;

      let argv = rawArgv;
      let confined;
      if (mode !== "danger-full-access") {
        const signal = spawnSignal ?? new AbortController().signal;
        confined = await this.ctx.sandbox.confine(rawArgv, { ...policy, mode }, signal);
        signal.throwIfAborted();
        argv = confined.argv;
      }
      if (this._disposed) return null;

      const handle = this.ctx.subprocess.spawn({
        argv: [...argv],
        cwd: spawnCwd,
        stdio: { stdin: "pipe", stdout: "pipe", stderr: "pipe" },
        graceMs: this.config.graceMs.get(),
        env: { ...ENV_OVERRIDES },
      });
      if (!handle.stdin || !handle.stdout || !handle.stderr) {
        try { handle.terminate(); } catch { /* ignore */ }
        return null;
      }

      const worker = new PooledWorker(this, key, mode, isConstrained, handle, confined, spawnCwd);
      this._workers.add(worker);
      if (!this._byKey.has(key)) this._byKey.set(key, []);
      this._byKey.get(key).push(worker);
      return worker;
    } finally {
      this._spawningTotal = Math.max(0, this._spawningTotal - 1);
      const cur = (this._spawningByKey.get(key) ?? 1) - 1;
      if (cur <= 0) this._spawningByKey.delete(key);
      else this._spawningByKey.set(key, cur);
    }
  }

  async execute(spec) {
    // ADV-6: always fail-closed on sandboxPolicy resolution before either pooled or cold execution!
    const policy = this._resolvePolicy(spec);
    const effectiveSpec = spec.sandboxPolicy === policy ? spec : { ...spec, sandboxPolicy: policy };

    // Route non-poolable calls directly to cold SandboxPwshExecutor (with Bug Fixes #1 & #2 still active!)
    if (!this.poolEnabled || effectiveSpec.stdin !== undefined || SCRIPT_PROLOGUE_RE.test(String(effectiveSpec.command ?? ""))) {
      return super.execute(effectiveSpec);
    }

    let spawnSignal;
    let classify;
    let disarm = () => {};
    if (effectiveSpec.onExpiry === "kill") {
      const d = deadline(effectiveSpec.signal, effectiveSpec.timeoutMs, "BASH_TIMEOUT");
      spawnSignal = d.signal;
      classify = () => {
        const timedOut = timeoutOf(d.signal, "BASH_TIMEOUT") !== undefined;
        return { timedOut, aborted: d.signal.aborted && !timedOut };
      };
      disarm = () => { d[Symbol.dispose](); };
    } else {
      spawnSignal = effectiveSpec.signal;
      classify = () => ({ timedOut: false, aborted: effectiveSpec.signal?.aborted === true });
    }

    let worker;
    try {
      worker = await this._acquireWorker(effectiveSpec, policy, spawnSignal);
    } catch (error) {
      if (classify().timedOut) {
        disarm();
        const empty = { text: "", truncated: false };
        const emptyReader = { readFrom: () => ({ text: "", lossy: false, nextOffset: 0 }) };
        const proc = {
          status: "killed",
          exitCode: null,
          signal: null,
          observed: { stdout: emptyReader, stderr: emptyReader },
          done: Promise.resolve(),
          readOutput: () => ({ delta: "", lossy: false }),
          kill: () => false,
          result: () => Promise.resolve({
            exitCode: null,
            signal: null,
            timedOut: true,
            aborted: false,
            timeoutMs: effectiveSpec.timeoutMs,
            stdout: empty,
            stderr: empty,
            sandbox: { mode: policy.mode, denied: false },
          }),
        };
        return proc;
      }
      disarm();
      // Fail-closed: sandbox confinement errors MUST propagate (never downgrade to unconfined!)
      if (error instanceof SandboxUnavailableError || spawnSignal?.aborted === true) throw error;
      this.ctx.logger?.warn?.(`dsh-pwsh-pool: worker spawn failed, falling back to cold executor: ${String(error)}`);
      return super.execute(effectiveSpec);
    }

    if (!worker) {
      disarm();
      return super.execute(effectiveSpec);
    }

    try {
      const maxSpill = this.config.maxSpillBytes.get();
      const stdoutCollector = new BoundedCollector(effectiveSpec.stdoutMaxBytes, maxSpill, "stdout");
      const stderrCollector = new BoundedCollector(this.config.maxOutputBytes.get(), maxSpill, "stderr");
      return worker.runCommand(effectiveSpec, stdoutCollector, stderrCollector, spawnSignal, classify, disarm);
    } catch (error) {
      disarm();
      worker.destroy("post-acquire-error");
      throw error;
    }
  }
}

export const name = "dsh-pwsh-pool";
export const pluginFile = fileURLToPath(import.meta.url);
export default PooledSandboxPwshExecutor;
