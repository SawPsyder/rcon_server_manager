# Restart only the API and Vite launchers owned by this checkout.
# Usage (from repo root):  powershell -File scripts/dev.ps1
#
# Both processes write to .dev-logs/ so a failed start prints real stderr instead
# of claiming "ready" from a brief false-positive health check.
#
# Processes are spawned via Win32_Process.Create (parented by WMI, not this
# shell) so API/UI stay up after this script exits - including under job-object
# shells that tear down Start-Process children with the parent.
param(
  [ValidateRange(1, 65535)][int]$ApiPort = 8080,
  [ValidateRange(1, 65535)][int]$UiPort = 5173,
  [switch]$Stop
)
if ($ApiPort -eq $UiPort) { throw "API and UI ports must be different." }

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$logDir = Join-Path $root ".dev-logs"
if (-not (Test-Path $logDir)) {
  New-Item -ItemType Directory -Path $logDir | Out-Null
}
$apiOutLog = Join-Path $logDir "api.out.log"
$apiErrLog = Join-Path $logDir "api.err.log"
$uiLog = Join-Path $logDir "ui.log"
$apiPidFile = Join-Path $logDir "api.pid"
$uiPidFile = Join-Path $logDir "ui.pid"
$apiLauncher = Join-Path $logDir "run-api.cmd"
$uiLauncher = Join-Path $logDir "run-ui.cmd"

function Stop-DevLauncher([string]$PidFile, [string]$CommandLine) {
  if (-not (Test-Path -LiteralPath $PidFile)) { return }
  $launcherId = 0
  if (-not [int]::TryParse((Get-Content -LiteralPath $PidFile -Raw), [ref]$launcherId)) { return }
  if ($launcherId -le 0) { return }
  # PIDs get recycled. Require the exact command, including the absolute
  # checkout path, before terminating the launcher and its reload workers.
  $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$launcherId" -ErrorAction Stop
  if ($proc -and $proc.Name -eq "cmd.exe" -and $proc.CommandLine -eq $CommandLine) {
    Write-Host "Stopping dev launcher PID $launcherId"
    taskkill.exe /F /T /PID $launcherId | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not stop launcher PID $launcherId" }
  }
}

function Test-UrlReady([string]$Url) {
  try {
    $null = Invoke-WebRequest $Url -TimeoutSec 3 -UseBasicParsing
    return $true
  } catch {
    return $false
  }
}

function Test-PortListening([int]$Port) {
  # Require a live owner. Windows can keep LISTENING rows around after the
  # process is gone; treating those as "up" is how we used to print ready
  # for a corpse.
  $conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
  foreach ($c in $conns) {
    if ($c.OwningProcess -and (Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue)) {
      return $true
    }
  }
  return $false
}

function Show-LogTail([string]$Path, [int]$Lines = 50) {
  Write-Host ""
  if (-not (Test-Path $Path)) {
    Write-Host "  (no log yet: $Path)"
    return
  }
  $len = (Get-Item $Path -ErrorAction SilentlyContinue).Length
  if (-not $len) {
    Write-Host "  (empty log: $Path)"
    return
  }
  Write-Host "----- $Path (last $Lines lines) -----"
  Get-Content $Path -Tail $Lines -ErrorAction SilentlyContinue | ForEach-Object { Write-Host $_ }
  Write-Host "----- end -----"
}

function Start-DetachedProcess {
  param(
    [Parameter(Mandatory = $true)][string]$CommandLine,
    [Parameter(Mandatory = $true)][string]$WorkingDirectory,
    [Parameter(Mandatory = $true)][string]$Name
  )
  if (-not (Test-Path $WorkingDirectory)) {
    throw "$Name working directory missing: $WorkingDirectory"
  }
  # Parent is WmiPrvSE, not this shell - survives script exit and many job teardowns.
  # WMI otherwise ignores session overrides. Pass them in memory so keys,
  # passwords and values containing cmd metacharacters stay out of .cmd files.
  $startup = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{
    ShowWindow = [uint16]0
    EnvironmentVariables = [string[]](Get-ChildItem Env: | ForEach-Object { "$($_.Name)=$($_.Value)" })
  }
  $result = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
    CommandLine      = $CommandLine
    CurrentDirectory = $WorkingDirectory
    ProcessStartupInformation = $startup
  }
  if ($null -eq $result -or $result.ReturnValue -ne 0) {
    $code = if ($null -eq $result) { "null" } else { $result.ReturnValue }
    throw "$Name Win32_Process.Create failed (ReturnValue=$code). Command: $CommandLine"
  }
  $proc = Get-Process -Id $result.ProcessId -ErrorAction SilentlyContinue
  if (-not $proc) {
    throw "$Name started as PID $($result.ProcessId) but process handle is gone already."
  }
  return $proc
}

function Wait-DevServer {
  param(
    [string]$Name,
    [string]$Url,
    [int]$Port,
    [System.Diagnostics.Process]$Process,
    [string[]]$LogPaths,
    [int]$TimeoutSeconds = 45,
    [int]$SettleSeconds = 3
  )

  $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
  while ((Get-Date) -lt $deadline) {
    if ($null -ne $Process) {
      $Process.Refresh()
      if ($Process.HasExited) {
        $code = $Process.ExitCode
        Write-Host ""
        Write-Host "$Name process exited early (exit code $code)." -ForegroundColor Red
        foreach ($p in $LogPaths) { Show-LogTail $p }
        return $false
      }
    }

    if ((Test-UrlReady $Url) -and (Test-PortListening $Port)) {
      # Settle, then re-check process + URL + port so we never print "ready"
      # for a process that dies right after the first response.
      Start-Sleep -Seconds $SettleSeconds
      if ($null -ne $Process) {
        $Process.Refresh()
        if ($Process.HasExited) {
          $code = $Process.ExitCode
          Write-Host ""
          Write-Host "$Name died right after first response (exit code $code)." -ForegroundColor Red
          foreach ($p in $LogPaths) { Show-LogTail $p }
          return $false
        }
      }
      if (-not (Test-UrlReady $Url)) {
        Write-Host ""
        Write-Host "$Name answered once then stopped responding." -ForegroundColor Red
        foreach ($p in $LogPaths) { Show-LogTail $p }
        return $false
      }
      if (-not (Test-PortListening $Port)) {
        Write-Host ""
        Write-Host "$Name is no longer listening on port $Port." -ForegroundColor Red
        foreach ($p in $LogPaths) { Show-LogTail $p }
        return $false
      }
      return $true
    }

    Start-Sleep -Milliseconds 500
  }

  Write-Host ""
  Write-Host "$Name did not become ready within ${TimeoutSeconds}s." -ForegroundColor Red
  if ($null -ne $Process) {
    $Process.Refresh()
    if ($Process.HasExited) {
      Write-Host "  Process exit code: $($Process.ExitCode)"
    } else {
      Write-Host "  Process still running (PID $($Process.Id)) but URL never answered."
    }
  }
  foreach ($p in $LogPaths) { Show-LogTail $p }
  return $false
}

function Escape-CmdSetValue([string]$Value) {
  if ($null -eq $Value) { return "" }
  return ($Value -replace '"', '""')
}

function Write-ApiLauncher {
  param([string]$Path)
  # Optional one-shot override for self-tests: SSM_DEV_API_CMD = body after @echo off
  if ($env:SSM_DEV_API_CMD) {
    Set-Content -Path $Path -Value "@echo off`r`n$($env:SSM_DEV_API_CMD)`r`n" -Encoding ascii
    return
  }
  $lines = @(
    "@echo off"
    "cd /d `"$(Escape-CmdSetValue $root)`""
    "`"$(Escape-CmdSetValue $py)`" -m uvicorn app.main:app --reload --reload-dir backend --host 127.0.0.1 --port $ApiPort --app-dir backend --timeout-keep-alive 75 1>`"$(Escape-CmdSetValue $apiOutLog)`" 2>`"$(Escape-CmdSetValue $apiErrLog)`""
  )
  Set-Content -Path $Path -Value ($lines -join "`r`n") -Encoding ascii
}

function Write-UiLauncher {
  param([string]$Path)
  # Optional one-shot override for self-tests: SSM_DEV_UI_CMD = body after @echo off
  if ($env:SSM_DEV_UI_CMD) {
    Set-Content -Path $Path -Value "@echo off`r`n$($env:SSM_DEV_UI_CMD)`r`n" -Encoding ascii
    return
  }
  $lines = @(
    "@echo off"
    "cd /d `"$(Escape-CmdSetValue $frontendDir)`""
    "npm run dev 1>`"$(Escape-CmdSetValue $uiLog)`" 2>&1"
  )
  Set-Content -Path $Path -Value ($lines -join "`r`n") -Encoding ascii
}

$apiCmd = "cmd.exe /c `"$(Escape-CmdSetValue $apiLauncher)`""
$uiCmd = "cmd.exe /c `"$(Escape-CmdSetValue $uiLauncher)`""

Stop-DevLauncher $apiPidFile $apiCmd
Stop-DevLauncher $uiPidFile $uiCmd
if ($Stop) { exit 0 }
foreach ($port in @($ApiPort, $UiPort)) {
  if (Test-PortListening $port) {
    throw "Port $port is already in use. Choose unused ports with -ApiPort and -UiPort."
  }
}

$env:SSM_DEV_API_PORT = "$ApiPort"
$env:SSM_DEV_UI_PORT = "$UiPort"
$env:ADMIN_PASSWORD = if ($env:ADMIN_PASSWORD) { $env:ADMIN_PASSWORD } else { "admin" }
$env:DATA_DIR = if ($env:DATA_DIR) { $env:DATA_DIR } else { Join-Path $root "data" }
New-Item -ItemType Directory -Force -Path $env:DATA_DIR -ErrorAction Stop | Out-Null
if (-not $env:SECRET_KEY) {
  $keyPath = Join-Path $env:DATA_DIR ".dev_session_key"
  if (-not (Test-Path -LiteralPath $keyPath)) {
    [guid]::NewGuid().ToString("N") | Set-Content -LiteralPath $keyPath -Encoding ascii -ErrorAction Stop
  }
  $env:SECRET_KEY = (Get-Content -LiteralPath $keyPath -Raw -ErrorAction Stop).Trim()
}
$env:PUBLIC_BASE_URL = if ($env:PUBLIC_BASE_URL) { $env:PUBLIC_BASE_URL } else { "http://127.0.0.1:$UiPort" }

# Turnstile and SMTP stay off locally unless you export them before running this.
# To exercise the widget without registering localhost on the real widget, use
# Cloudflare's always-passes test pair:
#   $env:TURNSTILE_SITE_KEY = "1x00000000000000000000AA"
#   $env:TURNSTILE_SECRET   = "1x0000000000000000000000000000000AA"
if ($env:TURNSTILE_SITE_KEY -and $env:TURNSTILE_SECRET) {
  Write-Host "==> Turnstile ENABLED (site key $($env:TURNSTILE_SITE_KEY))"
}

$py = Join-Path $root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
  # Keep this file pure ASCII. Windows PowerShell 5.1 reads a BOM-less .ps1 as
  # ANSI, so a UTF-8 em-dash decodes to a curly quote - which PowerShell accepts
  # as a string delimiter, breaking the parse with errors pointing elsewhere.
  Write-Error "Missing backend venv at backend\.venv - create it and install requirements first."
  exit 1
}

# uvicorn --reload spawns its worker through multiprocessing, which on Windows
# uses sys._base_executable. For a venv built on the Microsoft Store Python that
# is the WindowsApps stub, not this venv - so the reload worker cannot import
# anything installed here and silently keeps serving the last good build.
# Putting the venv's site-packages on PYTHONPATH makes the worker whole again.
$sitePackages = Join-Path $root "backend\.venv\Lib\site-packages"
if (Test-Path $sitePackages) {
  $env:PYTHONPATH = if ($env:PYTHONPATH) { "$sitePackages;$env:PYTHONPATH" } else { $sitePackages }
}

# Fresh logs each run so a failure dumps only this attempt. Retry briefly:
# orphan workers can hold log handles a moment after taskkill.
function Reset-LogFile([string]$Path) {
  for ($i = 0; $i -lt 10; $i++) {
    try {
      if (Test-Path $Path) { Remove-Item $Path -Force -ErrorAction Stop }
      New-Item -ItemType File -Path $Path -Force -ErrorAction Stop | Out-Null
      return
    } catch {
      Start-Sleep -Milliseconds 200
    }
  }
  # Last resort: truncate in place if delete is denied.
  try {
    Set-Content -Path $Path -Value "" -Encoding ascii -ErrorAction Stop
  } catch {
    Write-Host "Warning: could not reset log $Path : $($_.Exception.Message)" -ForegroundColor Yellow
  }
}
foreach ($f in @($apiPidFile, $uiPidFile, $apiLauncher, $uiLauncher)) {
  if (Test-Path $f) { Remove-Item $f -Force -ErrorAction SilentlyContinue }
}
foreach ($f in @($apiOutLog, $apiErrLog, $uiLog)) {
  Reset-LogFile $f
}

$frontendDir = Join-Path $root "frontend"
Write-ApiLauncher -Path $apiLauncher
Write-UiLauncher -Path $uiLauncher

Write-Host "==> Starting API  http://127.0.0.1:$ApiPort"
Write-Host "    logs: $apiOutLog"
Write-Host "          $apiErrLog"
Write-Host "    launcher: $apiLauncher"
try {
  $apiProc = Start-DetachedProcess -CommandLine $apiCmd -WorkingDirectory $root -Name "API"
} catch {
  Write-Host "API spawn FAILED: $($_.Exception.Message)" -ForegroundColor Red
  exit 1
}
$apiProc.Id | Set-Content -Path $apiPidFile -Encoding ascii
Write-Host "    pid:  $($apiProc.Id)"

Write-Host "==> Starting UI   http://127.0.0.1:$UiPort"
Write-Host "    log:  $uiLog"
Write-Host "    launcher: $uiLauncher"
try {
  $uiProc = Start-DetachedProcess -CommandLine $uiCmd -WorkingDirectory $frontendDir -Name "UI"
} catch {
  Write-Host "UI spawn FAILED: $($_.Exception.Message)" -ForegroundColor Red
  Show-LogTail $uiLog
  if ($apiProc -and -not $apiProc.HasExited) {
    Stop-DevLauncher $apiPidFile $apiCmd
  }
  exit 1
}
$uiProc.Id | Set-Content -Path $uiPidFile -Encoding ascii
Write-Host "    pid:  $($uiProc.Id)"

Write-Host ""
Write-Host "Waiting for both servers (process + port + HTTP, with settle recheck)..."

$apiUp = Wait-DevServer -Name "API" -Url "http://127.0.0.1:$ApiPort/api/health" -Port $ApiPort `
  -Process $apiProc -LogPaths @($apiErrLog, $apiOutLog)
$uiUp = Wait-DevServer -Name "UI" -Url "http://127.0.0.1:$UiPort/" -Port $UiPort `
  -Process $uiProc -LogPaths @($uiLog)

Write-Host ""
if ($apiUp) {
  Write-Host "  API: http://127.0.0.1:$ApiPort/   ready (PID $($apiProc.Id))"
} else {
  Write-Host "  API: http://127.0.0.1:$ApiPort/   FAILED" -ForegroundColor Red
}
if ($uiUp) {
  Write-Host "  UI:  http://127.0.0.1:$UiPort/   ready (PID $($uiProc.Id))"
} else {
  Write-Host "  UI:  http://127.0.0.1:$UiPort/   FAILED" -ForegroundColor Red
}

if ($apiUp -and $uiUp) {
  Write-Host ""
  Write-Host "Hard-refresh the browser (Ctrl+Shift+R)."
  Write-Host "Logs keep writing under $logDir"
  exit 0
}

Write-Host ""
Write-Warning "One or both servers failed. Log tails are above; full logs under $logDir"
# Leave whichever process is still healthy running so a partial start is usable;
# only report failure via exit code.
exit 1
