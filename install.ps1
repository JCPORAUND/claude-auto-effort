<#
.SYNOPSIS
  Install claude-auto-effort for native Windows Claude Code.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install.ps1 -WriteSettings
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install.ps1 -Uninstall
#>
param(
  [switch]$WriteSettings,
  [switch]$Uninstall,
  [switch]$Help
)
$ErrorActionPreference = 'Stop'

if ($Help) {
  Write-Host "Usage: .\install.ps1 [-WriteSettings] [-Uninstall]"
  Write-Host "  (no switch)     copy skills + hook, print the settings.json snippet"
  Write-Host "  -WriteSettings  also merge the hook into settings.json (backup kept)"
  Write-Host "  -Uninstall      remove skills, hook and the settings.json entry (backup kept)"
  exit 0
}

$RepoDir   = Split-Path -Parent $MyInvocation.MyCommand.Path
$ClaudeHome = if ($env:CLAUDE_HOME) { $env:CLAUDE_HOME } else { Join-Path $env:USERPROFILE '.claude' }
$SkillsDst = Join-Path $ClaudeHome 'skills'
$HookDir   = Join-Path $ClaudeHome 'hooks\auto-effort'
$HookPath  = Join-Path $HookDir 'auto_effort.py'
$Settings  = Join-Path $ClaudeHome 'settings.json'
$Skills    = @('effort-low', 'effort-medium', 'effort-high', 'effort-xhigh', 'auto-effort', 'mythos-access')

function Find-Python {
  # 1) py launcher, 2) python, 3) python3 — skip the Microsoft Store stub (WindowsApps).
  if (Get-Command py -ErrorAction SilentlyContinue) {
    try {
      $p = (& py -3 -c "import sys;print(sys.executable)" 2>$null | Select-Object -First 1)
      if ($p -and (Test-Path $p) -and ($p -notmatch 'WindowsApps')) { return $p.Trim() }
    } catch { }
  }
  foreach ($name in @('python', 'python3')) {
    foreach ($c in @(Get-Command $name -All -ErrorAction SilentlyContinue)) {
      if ($c.Source -and ($c.Source -notmatch 'WindowsApps')) {
        try {
          $p = (& $c.Source -c "import sys;print(sys.executable)" 2>$null | Select-Object -First 1)
          if ($p -and (Test-Path $p)) { return $p.Trim() }
        } catch { }
      }
    }
  }
  return $null
}

function Edit-Settings([string]$Python, [string]$Mode, [string]$HookCmd) {
  # Merge/remove with Python json so other keys are kept untouched; UTF-8 without BOM.
  if (Test-Path $Settings) {
    $bak = "$Settings.bak-" + (Get-Date -Format 'yyyyMMddHHmmss')
    Copy-Item $Settings $bak
    Write-Host "Backed up settings to: $bak"
  }
  $code = @'
import json, os
# Values come via env vars: Windows PowerShell 5.1 strips embedded quotes and drops empty args.
path, mode, cmd = os.environ["AE_SETTINGS"], os.environ["AE_MODE"], os.environ.get("AE_CMD", "")
data = {}
if os.path.isfile(path):
    raw = open(path, encoding="utf-8-sig").read().strip()
    if raw:
        data = json.loads(raw)
hooks = data.setdefault("hooks", {})
entries = hooks.setdefault("UserPromptSubmit", [])
found = False
for entry in list(entries):
    subs = entry.get("hooks", []) if isinstance(entry, dict) else []
    for h in list(subs):
        c = str(h.get("command", "")) if isinstance(h, dict) else ""
        if "auto_effort.py" in c or "effort_nudge.py" in c:
            if mode == "install":
                h["command"] = cmd
                found = True
            else:
                subs.remove(h)
    if mode == "uninstall" and isinstance(entry, dict) and not entry.get("hooks"):
        entries.remove(entry)
if mode == "install" and not found:
    entries.append({"hooks": [{"type": "command", "command": cmd, "timeout": 5}]})
if not entries:
    hooks.pop("UserPromptSubmit", None)
if not hooks:
    data.pop("hooks", None)
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path, "w", encoding="utf-8", newline="\n") as fh:
    json.dump(data, fh, indent=2, ensure_ascii=False)
    fh.write("\n")
print("settings.json:", mode, "done")
'@
  $tmp = Join-Path $env:TEMP ("auto_effort_settings_" + [guid]::NewGuid().ToString('N') + '.py')
  [IO.File]::WriteAllText($tmp, $code, (New-Object Text.UTF8Encoding($false)))
  $env:AE_SETTINGS = $Settings; $env:AE_MODE = $Mode; $env:AE_CMD = $HookCmd
  try { & $Python $tmp } finally {
    Remove-Item $tmp -ErrorAction SilentlyContinue
    Remove-Item Env:AE_SETTINGS, Env:AE_MODE, Env:AE_CMD -ErrorAction SilentlyContinue
  }
}

$Python = Find-Python

if ($Uninstall) {
  foreach ($s in $Skills) {
    $d = Join-Path $SkillsDst $s
    if (Test-Path $d) { Remove-Item $d -Recurse -Force }
  }
  if (Test-Path $HookDir) { Remove-Item $HookDir -Recurse -Force }
  if ((Test-Path $Settings) -and $Python) { Edit-Settings $Python 'uninstall' '' }
  elseif (Test-Path $Settings) { Write-Host "Python not found: remove the auto_effort.py entry from $Settings by hand." }
  Write-Host "Uninstalled."
  exit 0
}

if (-not $Python) {
  throw "Python 3 not found. Install it from python.org (tick 'Add to PATH') or the 'py' launcher, then re-run."
}

foreach ($s in $Skills) {
  $d = Join-Path $SkillsDst $s
  New-Item -ItemType Directory -Force -Path $d | Out-Null
  Copy-Item (Join-Path $RepoDir "skills\$s\SKILL.md") (Join-Path $d 'SKILL.md') -Force
}
New-Item -ItemType Directory -Force -Path $HookDir | Out-Null
Copy-Item (Join-Path $RepoDir 'hooks\auto_effort.py') $HookPath -Force
Write-Host "Installed skills to: $SkillsDst"
Write-Host "Installed hook to:   $HookPath"
Write-Host "Python:              $Python"

$HookCmd = "`"$Python`" `"$HookPath`""

# Self-test: feed a UTF-8 payload on stdin and expect an effort-high nudge.
$sid = 'install-selftest-' + (Get-Date -Format 'yyyyMMddHHmmssfff')
$payload = '{"prompt":"deploy now","session_id":"' + $sid + '","effort":{"level":"medium"}}'
$psi = New-Object Diagnostics.ProcessStartInfo
$psi.FileName = $Python
$psi.Arguments = "`"$HookPath`""
$psi.UseShellExecute = $false
$psi.RedirectStandardInput = $true
$psi.RedirectStandardOutput = $true
$proc = [Diagnostics.Process]::Start($psi)
$bytes = [Text.Encoding]::UTF8.GetBytes($payload)
$proc.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length)
$proc.StandardInput.Close()
$out = $proc.StandardOutput.ReadToEnd()
$proc.WaitForExit()
if ($out -match 'effort-high') { Write-Host "Self-test: PASS" } else { Write-Host "Self-test: FAIL (output: $out)" }

if ($WriteSettings) {
  Edit-Settings $Python 'install' $HookCmd
} else {
  $esc = $HookCmd.Replace('\', '\\').Replace('"', '\"')
  Write-Host ""
  Write-Host "settings.json was not changed. Add this (or re-run with -WriteSettings):"
  Write-Host @"
{
  "hooks": {
    "UserPromptSubmit": [
      { "hooks": [ { "type": "command", "command": "$esc", "timeout": 5 } ] }
    ]
  }
}
"@
}
Write-Host "Start a new Claude Code session to load the skills."
