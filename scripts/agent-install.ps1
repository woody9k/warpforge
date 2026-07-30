# Warp Forge Worker Agent installer for Windows (PowerShell 5.1+ / pwsh 7+).
#
# One-liner (served by the coordinator with the URL pre-filled):
#   powershell -ExecutionPolicy Bypass -c "irm http://<coordinator>:8000/install/agent.ps1 | iex"
#
# Parameters via environment variables (iex cannot take arguments):
#   $env:WARP_FORGE_COORDINATOR   coordinator base URL (default: baked in)
#   $env:WARP_FORGE_ENROLL_TOKEN  one-time enrollment token (else prompted)
#   $env:WARP_FORGE_AGENT_NAME    worker display name (default: computer name)
#   $env:WARP_FORGE_AGENT_HOME    install prefix (default: %USERPROFILE%\.warp-forge-agent)
#   $env:WARP_FORGE_YES           "1" = non-interactive (accept preflight)
#   $env:WARP_FORGE_DAEMON        "1" = register the Scheduled Task without asking,
#                                 "0" = never register it
#   $env:WARP_FORGE_PLUGINS       semicolon-separated plugin distributions to
#                                 install into the agent venv (anything pip
#                                 accepts). The agent ships the platform only,
#                                 so a host needs the plugin that owns a job
#                                 type before it can run one.
#
# The installer only writes inside the prefix and, with your approval, one
# Windows Scheduled Task. It never installs system software — missing
# prerequisites are reported with the exact command to fix them.

$ErrorActionPreference = "Stop"

$Coordinator = if ($env:WARP_FORGE_COORDINATOR) { $env:WARP_FORGE_COORDINATOR } else { "__COORDINATOR_URL__" }
$Prefix      = if ($env:WARP_FORGE_AGENT_HOME) { $env:WARP_FORGE_AGENT_HOME } else { Join-Path $env:USERPROFILE ".warp-forge-agent" }
$Token       = $env:WARP_FORGE_ENROLL_TOKEN
$Name        = if ($env:WARP_FORGE_AGENT_NAME) { $env:WARP_FORGE_AGENT_NAME } else { $env:COMPUTERNAME.ToLower() }
$AssumeYes   = $env:WARP_FORGE_YES -eq "1"
$DaemonMode  = if ($env:WARP_FORGE_DAEMON) { $env:WARP_FORGE_DAEMON } else { "ask" }
$Plugins     = if ($env:WARP_FORGE_PLUGINS) { $env:WARP_FORGE_PLUGINS } else { "" }

function Say([string]$msg)  { Write-Host "[warp-forge] $msg" -ForegroundColor Cyan }
function Fail([string]$msg) { Write-Host "[warp-forge] $msg" -ForegroundColor Red; exit 1 }

function Ask([string]$q) {
    if ($AssumeYes) { return $true }
    $reply = Read-Host "$q [y/N]"
    return $reply -match '^[Yy]'
}

Say "Warp Forge Worker Agent installer (Windows)"
Say "coordinator: $Coordinator"
Say "prefix:      $Prefix"

# ------------------------------------------------------------ prerequisites
# candidates as arrays: PowerShell ranges run backwards, so slicing a
# one-element split would misfire — keep exe and pre-args separate
$PyExe = $null
$PyArgs = @()
foreach ($cand in @(@("py", "-3.13"), @("py", "-3.12"), @("python"))) {
    try {
        $exe = $cand[0]
        $pre = if ($cand.Length -gt 1) { $cand[1..($cand.Length - 1)] } else { @() }
        $v = & $exe @pre -c "import sys; print('%d.%d' % sys.version_info[:2]); sys.exit(0 if sys.version_info >= (3,12) else 1)" 2>$null
        if ($LASTEXITCODE -eq 0) { $PyExe = $exe; $PyArgs = $pre; $PyVersion = $v; break }
    } catch { }
}
if (-not $PyExe) {
    Fail "Python >= 3.12 not found. Install it first, e.g.:  winget install Python.Python.3.12  (or from python.org), then re-run."
}
Say "python:      $PyExe $($PyArgs -join ' ') ($PyVersion)"
if (-not (Get-Command tar -ErrorAction SilentlyContinue)) {
    Fail "tar.exe not found (ships with Windows 10 1803+). Update Windows or install bsdtar."
}

try { Invoke-RestMethod -TimeoutSec 10 "$Coordinator/api/v1/health" | Out-Null }
catch { Fail "coordinator not reachable at $Coordinator ($_)" }

# ------------------------------------------------------- download + verify
$Src   = Join-Path $Prefix "src"
$Venv  = Join-Path $Prefix "venv"
$State = Join-Path $Prefix "state"
New-Item -ItemType Directory -Force -Path $Prefix | Out-Null
$BundlePath = Join-Path $Prefix "agent-bundle.tar.gz"
Say "downloading agent bundle..."
Invoke-WebRequest "$Coordinator/install/agent-bundle.tar.gz" -OutFile $BundlePath
$Expected = (Invoke-RestMethod "$Coordinator/install/agent-bundle.sha256").Trim()
$Actual = (Get-FileHash -Algorithm SHA256 $BundlePath).Hash.ToLower()
if ($Expected -ne $Actual) { Fail "bundle checksum mismatch (expected $Expected, got $Actual)" }
Say "bundle sha256 verified: $($Actual.Substring(0,16))..."
if (Test-Path $Src) { Remove-Item -Recurse -Force $Src }
New-Item -ItemType Directory -Force -Path $Src | Out-Null
tar -xzf $BundlePath -C $Src
if ($LASTEXITCODE -ne 0) { Fail "bundle extraction failed" }

# --------------------------------------------------------------- virtualenv
$VenvPy = Join-Path $Venv "Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    Say "creating virtualenv..."
    & $PyExe @PyArgs -m venv $Venv
    if ($LASTEXITCODE -ne 0) { Fail "venv creation failed" }
}
Say "installing dependencies (this can take a few minutes on first install)..."
& $VenvPy -m pip install --quiet --upgrade pip
& $VenvPy -m pip install --quiet -r (Join-Path $Src "docker\requirements-agent.txt")
if ($LASTEXITCODE -ne 0) { Fail "dependency installation failed" }
& $VenvPy -m pip install --quiet --no-deps -e $Src

# Plugin distributions (backlog P-3). Installing one is an operator act: it
# is arbitrary code running as the agent user, never something the
# coordinator pushes. Split on ";" but guard the single-element case — a
# PowerShell array range runs backwards and slicing a maybe-single-element
# Split() is how this file has bitten before.
if ($Plugins -ne "") {
  foreach ($spec in @($Plugins.Split(";"))) {
    $spec = $spec.Trim()
    if ($spec -eq "") { continue }
    Say "installing plugin: $spec"
    & $VenvPy -m pip install --quiet $spec
    if ($LASTEXITCODE -ne 0) { Fail "plugin install failed: $spec" }
  }
}
if ($LASTEXITCODE -ne 0) { Fail "agent package installation failed" }

$env:PYTHONPATH = $Src

# ---------------------------------------------------------------- preflight
Say "running host eligibility preflight..."
& $VenvPy -m apps.agent.preflight --coordinator $Coordinator --scratch $env:TEMP
if ($LASTEXITCODE -ne 0) { Fail "host failed preflight - see report above" }
if (-not (Ask "Host is eligible. Proceed with enrollment?")) { Say "aborted."; exit 0 }

# --------------------------------------------------------------- enrollment
$StateFile = Join-Path $State "agent-state.json"
if (-not $Token -and -not (Test-Path $StateFile)) {
    $Token = Read-Host "Enrollment token (from the Workers page)"
}
Say "enrolling with coordinator (approve this host in the Workers view)..."
$enrollArgs = @("-m", "apps.agent.main", "--coordinator", $Coordinator,
                "--state-dir", $State, "--name", $Name, "--setup-only")
if ($Token) { $enrollArgs += "--enroll-token=$Token" }
& $VenvPy @enrollArgs
if ($LASTEXITCODE -ne 0) { Fail "enrollment/self-test did not complete" }

# ------------------------------------------------------------- daemonization
$TaskName = "WarpForgeAgent"
# a .ps1 starter avoids cmd's ANSI-encoding trouble with non-ASCII paths
$StartScript = Join-Path $Prefix "agent-start.ps1"
@"
`$env:PYTHONPATH = '$Src'
& '$VenvPy' -m apps.agent.main --coordinator '$Coordinator' --state-dir '$State' --name '$Name'
"@ | Set-Content -Path $StartScript -Encoding UTF8
$StartCmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$StartScript`""
Say "start script written to $StartScript"

# schtasks' /TR takes this StartCmd is a *second* quoting problem on top of it:
# passing a string that already contains an escaped inner double-quote as a
# single native-command argument is a known PowerShell/native-argv pitfall
# (the same family of bug CLAUDE.md already documents for this installer's
# array-slicing). A .cmd wrapper lets /TR point at one plain quoted path with
# no nested quoting at all, which is what actually failed for the first
# physical Windows run of this script.
$StartCmdFile = Join-Path $Prefix "agent-start.cmd"
@"
@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$StartScript"
"@ | Set-Content -Path $StartCmdFile -Encoding ASCII
$TaskAction = "`"$StartCmdFile`""

# Returns $true only if the task can actually be found afterward — not if
# /Create or /Run merely returned exit code 0. schtasks writes its own errors
# straight to stderr, which `| Out-Null` does not silence (that only redirects
# a native command's success stream), so a failed /Create was previously
# masked by an unconditional "registered ... and started" message while the
# real "ERROR: Access is denied." from schtasks itself still printed to the
# console right above it — confusing, and wrong either way.
function Install-Daemon {
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
               ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if ($isAdmin) {
        $createErr = (schtasks /Create /F /TN $TaskName /TR $TaskAction /SC ONSTART /RU SYSTEM 2>&1)
        schtasks /Run /TN $TaskName 2>&1 | Out-Null
    } else {
        $createErr = (schtasks /Create /F /TN $TaskName /TR $TaskAction /SC ONLOGON 2>&1)
        schtasks /Run /TN $TaskName 2>&1 | Out-Null
    }
    schtasks /Query /TN $TaskName 2>&1 | Out-Null
    $registered = $LASTEXITCODE -eq 0

    if ($registered) {
        if ($isAdmin) {
            Say "Scheduled Task '$TaskName' registered to run at system startup (as SYSTEM) and started."
        } else {
            Say "Scheduled Task '$TaskName' registered to run at your logon and started."
            Say "NOTE: run the installer from an elevated PowerShell to register it at"
            Say "system startup instead (runs without anyone logged in)."
        }
    } else {
        Write-Host "[warp-forge] Scheduled Task registration FAILED — the agent is NOT running." -ForegroundColor Red
        Write-Host "[warp-forge] schtasks said: $createErr" -ForegroundColor Red
        Say "start it yourself for now (foreground, this window):"
        Say "  $StartCmd"
        Say "then retry daemonization, or register the task manually — see docs/fabric-runbook.md."
    }
    return $registered
}

$Daemonized = $false
switch ($DaemonMode) {
    "1" { $Daemonized = Install-Daemon }
    "0" { Say "skipping daemonization; register later with the commands in the runbook, start script: $StartCmd" }
    default {
        if (Ask "Start the agent now and register it as a Scheduled Task (survives reboot)?") {
            $Daemonized = Install-Daemon
        } else {
            Say "not daemonized. Start manually with:"
            Say "  $StartCmd"
        }
    }
}

if ($Daemonized) {
    Say "done. This host appears in the Workers view; identity lives in $State"
} else {
    Say "enrollment done, but nothing is running yet — see above. Once started,"
    Say "this host's heartbeat will appear in the Workers view within 15s."
}
