<#
.SYNOPSIS
  Run the H22 sims assays (probe, then cook) in headless hython with CPU OpenCL and
  throwaway prefs/scene folders. Writes two JSON receipts to -OutDir.

.DESCRIPTION
  Never starts the Houdini GUI: only the given hython runs.
  Never touches the user's prefs: HOUDINI_USER_PREF_DIR points at a temp folder.
  Asks for the processor unless -Device GPU is given: HOUDINI_OCL_DEVICETYPE (and
  HOUDINI_USE_HFS_OCL=1 for the CPU OpenCL driver that ships with Houdini). Both variables are UNVERIFIED against the
  local H22 help; the cook assay records the device the session actually reports (before
  and after the cooks) and fails the MPM cook items if it is not a CPU. MPM runs on
  OpenCL: if this machine has no CPU OpenCL device, pass -AllowNonCpu to let it use the
  graphics card (close anything else holding the GPU first).
  Cache writes go through synapse.sims.cache_control only (the assay gives the yes the
  artist would give); the TOPs wedge is built and its items generated, never cooked.
  Never writes into a project: the cook assay saves its scene into a temp folder, so
  $HIP and $JOB (and every cache) live there; the folder is deleted at the end unless
  -KeepTemp is given. HOUDINI_PATH, HOUDINI_PACKAGE_DIR and HSITE are cleared and backups
  go to the scene's own "backup" folder, inside the temp root.
  Before anything runs, this runner's earlier receipts in -OutDir are replaced by not_run
  stubs carrying this run's id. A file of that name it does not recognize stops the run.
  Environment changes are made in this PowerShell process only and restored on exit.

.PARAMETER Hython
  Full path to hython.exe. Houdini 22.0.508 only; any other build is refused.

.PARAMETER OutDir
  Folder for the receipts (created if absent).

.PARAMETER CacheCheckOnly
  Run only tests\assay_h22_sim_cache.py, under the same throwaway environment (its temp
  scene folder is also made inside the temp root).

.PARAMETER SmartCacheOnly
  Run only tests\assay_h22_smart_cache.py (smart file cache: live against live, pre-cook,
  kept frames, cached against live, out of date, forecast against actual). Receipt:
  smart_cache_<build>_<device>.json, plus live samples for a CPU/GPU comparison.

.PARAMETER SmartStatesOnly
  Run only tests\probe_h22_smart_cache_states.py: what the smart cache counts as upstream in
  each state of one scene (load, cook, edit, undo, reopen, moves, Save As). CPU OpenCL,
  caches nothing. Receipt: smart_cache_states_<build>.json.

.PARAMETER SmartHipOnly
  Run only tests\probe_h22_hip_growth.py: what a smart cache reading (and, for comparison,
  cooking) adds to the scene's next save. Caches nothing. Receipt:
  smart_cache_hip_growth_<build>.json.

.PARAMETER Device
  CPU (default) or GPU OpenCL. GPU needs the card free. The sand and soft-body cooks have
  to pass on both.

.PARAMETER CompareWith
  With -SmartCacheOnly: the other device's live samples file, to compare against.

.PARAMETER CookTimeoutSeconds
  0 (default): two recipe budgets + two cache waits + 900 s.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\run_sims_assays.ps1 `
    -Hython "C:\Program Files\Side Effects Software\Houdini 22.0.508\bin\hython.exe" `
    -OutDir harness\notes
#>
[CmdletBinding()]
param(
    [string]$Hython = "C:\Program Files\Side Effects Software\Houdini 22.0.508\bin\hython.exe",
    [Parameter(Mandatory = $true)][string]$OutDir,
    [int]$Frames = 24,
    [int]$WedgeFrames = 8,
    [string]$WedgeValues = "20,45",
    [int]$BudgetSeconds = 900,
    [int]$ProbeTimeoutSeconds = 600,
    [int]$CacheTimeoutSeconds = 900,
    [int]$CookTimeoutSeconds = 0,
    [int]$CacheCheckTimeoutSeconds = 1800,
    [switch]$CacheCheckOnly,
    [switch]$SmartCacheOnly,
    [switch]$SmartStatesOnly,
    [switch]$SmartHipOnly,
    [ValidateSet("CPU", "GPU")][string]$Device = "CPU",
    [string]$CompareWith = "",
    [int]$SmartFrames = 48,
    [int]$SmartTimeoutSeconds = 5400,
    [switch]$KeepTemp,
    [switch]$AllowNonCpu
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath $Hython -PathType Leaf)) {
    throw "hython not found: $Hython"
}
if ([IO.Path]::GetFileNameWithoutExtension($Hython) -ne "hython") {
    throw "-Hython must point at hython(.exe), not another Houdini binary: $Hython"
}

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Probe = Join-Path $RepoRoot "tests\assay_h22_sims_probe.py"
$Cook = Join-Path $RepoRoot "tests\assay_h22_sims_cook.py"
$CacheCheck = Join-Path $RepoRoot "tests\assay_h22_sim_cache.py"
$Smart = Join-Path $RepoRoot "tests\assay_h22_smart_cache.py"
$States = Join-Path $RepoRoot "tests\probe_h22_smart_cache_states.py"
$HipGrowth = Join-Path $RepoRoot "tests\probe_h22_hip_growth.py"
if ($CookTimeoutSeconds -le 0) {
    $CookTimeoutSeconds = 2 * $BudgetSeconds + 2 * $CacheTimeoutSeconds + 900
}
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutDir = (Resolve-Path -LiteralPath $OutDir).Path

# Build tag for receipt names, read from the hython path. Only 22.0.508 is supported.
$Build = "unknown"
if ($Hython -match "Houdini\s+(\d+\.\d+\.\d+)") { $Build = $Matches[1] }
if ($Build -ne "22.0.508") {
    throw "Only Houdini 22.0.508 is supported; -Hython points at build '$Build': $Hython"
}

# Receipts: remove only our own earlier ones, then leave a not_run stub for each step.
$RunId = [guid]::NewGuid().ToString("N")
$ProbeOut = Join-Path $OutDir "sims_h22_probe_assay_$Build.json"
$CookOut = Join-Path $OutDir "sims_h22_cook_assay_$Build.json"
$CacheOut = Join-Path $OutDir "sim_cache_$Build.json"
$SmartOut = Join-Path $OutDir ("smart_cache_{0}_{1}.json" -f $Build, $Device.ToLower())
$SamplesOut = Join-Path $OutDir ("smart_cache_live_samples_{0}.json" -f $Device.ToLower())
$StatesOut = Join-Path $OutDir "smart_cache_states_$Build.json"
$HipOut = Join-Path $OutDir "smart_cache_hip_growth_$Build.json"
if ($SmartHipOnly) {
    $Stubs = [ordered]@{
        $HipOut = [ordered]@{ schema = "smart_cache_hip_growth_probe/v1"; run_id = $RunId
                              exit_status = "not_run"; items = @() }
    }
} elseif ($SmartStatesOnly) {
    $Stubs = [ordered]@{
        $StatesOut = [ordered]@{ schema = "smart_cache_states_probe/v1"; run_id = $RunId
                                 exit_status = "not_run"; states = @() }
    }
} elseif ($SmartCacheOnly) {
    $Stubs = [ordered]@{
        $SmartOut = [ordered]@{ schema = "smart_cache_h22_assay/v1"; run_id = $RunId
                                exit_status = "not_run"; items = @() }
    }
} elseif ($CacheCheckOnly) {
    $Stubs = [ordered]@{
        $CacheOut = [ordered]@{ houdini = "unknown"; passed = $false; checks = @()
                                status = "not_run"; run_id = $RunId }
    }
} else {
    $Stubs = [ordered]@{
        $ProbeOut = [ordered]@{ schema = "sims_h22_probe_assay/v1"; run_id = $RunId
                                exit_status = "not_run"; items = @() }
        $CookOut  = [ordered]@{ schema = "sims_h22_cook_assay/v1"; run_id = $RunId
                                exit_status = "not_run"; items = @() }
    }
}
foreach ($path in $Stubs.Keys) {
    if (-not (Test-Path -LiteralPath $path)) { continue }
    $old = $null
    try { $old = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json } catch { }
    $ours = if ($CacheCheckOnly) {
        $old -and $old.PSObject.Properties["houdini"] -and
        $old.PSObject.Properties["passed"] -and $old.PSObject.Properties["checks"]
    } else {
        $old -and $old.schema -eq $Stubs[$path].schema
    }
    if (-not $ours) { throw "Not a receipt this runner wrote; move it first: $path" }
}
foreach ($path in $Stubs.Keys) {
    if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
    [IO.File]::WriteAllText($path, (ConvertTo-Json $Stubs[$path]))
}

$Root = Join-Path ([IO.Path]::GetTempPath()) ("synapse_sims_" + [guid]::NewGuid().ToString("N"))
$Work = Join-Path $Root "cook"
$Prefs = Join-Path $Root "prefs__HVER__"
$HTemp = Join-Path $Root "htemp"
New-Item -ItemType Directory -Force -Path $Work, $HTemp | Out-Null

$EnvSet = [ordered]@{
    HOUDINI_OCL_DEVICETYPE  = $Device        # recorded in the receipt
    HOUDINI_USE_HFS_OCL     = "1"            # UNVERIFIED: Houdini's bundled CPU OpenCL
    HOUDINI_USER_PREF_DIR   = $Prefs         # throwaway prefs, never the user's
    HOUDINI_TEMP_DIR        = $HTemp
    HOUDINI_NO_ENV_FILE     = "1"            # do not read the user's houdini.env
    HOUDINI_PATH            = $null          # cleared: no user or studio tools
    HOUDINI_PACKAGE_DIR     = $null
    HSITE                   = $null
    HOUDINI_BACKUP_DIR      = "backup"       # relative to $HIP, which is in the temp root
}
if ($CacheCheckOnly) {                       # that check makes its own folder under TEMP
    $EnvSet.TEMP = $HTemp
    $EnvSet.TMP = $HTemp
}
# A plain $null reaches .NET as "", which newer PowerShell keeps as an empty variable.
function Set-ProcessEnv([string]$Name, $Value) {
    if ($null -eq $Value) { $Value = [NullString]::Value }
    [Environment]::SetEnvironmentVariable($Name, $Value, "Process")
}
$Saved = @{}
foreach ($k in $EnvSet.Keys) {
    $Saved[$k] = [Environment]::GetEnvironmentVariable($k, "Process")
    Set-ProcessEnv $k $EnvSet[$k]
}

function Invoke-Hython([string[]]$ArgList, [int]$TimeoutSeconds, [string]$Label) {
    $quoted = $ArgList | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }
    $p = Start-Process -FilePath $Hython -ArgumentList $quoted -NoNewWindow -PassThru `
        -WorkingDirectory $Root
    $null = $p.Handle   # Windows PowerShell 5.1 only reports ExitCode if the handle was read
    if (-not $p.WaitForExit($TimeoutSeconds * 1000)) {
        Write-Warning "$Label exceeded $TimeoutSeconds s; stopping it"
        # The whole tree: the background cache job is a child of hython.
        try { & taskkill.exe /T /F /PID $p.Id | Out-Null } catch { Write-Warning "taskkill: $_" }
        if (-not $p.WaitForExit(30000)) {
            Write-Warning "$Label is still running after taskkill"
            try { $p.Kill() } catch { }
        }
        return 124
    }
    return $p.ExitCode
}

$codes = @{}
try {
    if ($SmartHipOnly) {
        Write-Host "== what a reading adds to the next save (CPU OpenCL, temp `$HIP) =="
        $codes.hip = Invoke-Hython @($HipGrowth, "--out", $HipOut, "--tmp", $Work) `
            $SmartTimeoutSeconds "hip growth probe"
    } elseif ($SmartStatesOnly) {
        Write-Host "== smart cache states probe (CPU OpenCL, temp `$HIP, caches nothing) =="
        $codes.states = Invoke-Hython @($States, "--out", $StatesOut, "--tmp", $Work,
            "--frames", "$SmartFrames") $SmartTimeoutSeconds "states probe"
    } elseif ($SmartCacheOnly) {
        Write-Host "== smart cache ($Device OpenCL, temp `$HIP) =="
        $smartArgs = @($Smart, "--out", $SmartOut, "--tmp", $Work, "--frames", "$SmartFrames",
            "--device-label", $Device.ToLower(), "--samples-out", $SamplesOut,
            "--cache-timeout", "$CacheTimeoutSeconds")
        if ($CompareWith) { $smartArgs += @("--compare-with", (Resolve-Path -LiteralPath $CompareWith).Path) }
        $codes.smart = Invoke-Hython $smartArgs $SmartTimeoutSeconds "smart cache"
    } elseif ($CacheCheckOnly) {
        Write-Host "== cache check (temp prefs and scene) =="
        $codes.cache = Invoke-Hython @($CacheCheck, $CacheOut) $CacheCheckTimeoutSeconds "cache check"
    } else {
        Write-Host "== probe (read-only) =="
        $codes.probe = Invoke-Hython @($Probe, "--run-root", $Root, "--run-id", $RunId,
            "--out", $ProbeOut) `
            $ProbeTimeoutSeconds "probe"

        Write-Host "== cook ($Device OpenCL, temp `$HIP) =="
        $cookArgs = @($Cook, "--run-root", $Root, "--tmp", $Work, "--out", $CookOut,
            "--frames", "$Frames", "--wedge-frames", "$WedgeFrames", "--wedge-values", $WedgeValues,
            "--budget", "$BudgetSeconds", "--cache-timeout", "$CacheTimeoutSeconds",
            "--run-id", $RunId)
        if ($KeepTemp) { $cookArgs += "--keep-temp" }
        if ($AllowNonCpu -or $Device -eq "GPU") { $cookArgs += "--allow-non-cpu" }
        $codes.cook = Invoke-Hython $cookArgs $CookTimeoutSeconds "cook"
    }
}
finally {
    foreach ($k in $EnvSet.Keys) {
        Set-ProcessEnv $k $Saved[$k]
    }
    if (-not $KeepTemp) {
        Remove-Item -LiteralPath $Root -Recurse -Force -ErrorAction SilentlyContinue
        if (Test-Path -LiteralPath $Root) { Write-Warning "temp folder still present: $Root" }
    } else {
        Write-Host "temp kept: $Root"
    }
}

$summary = ($codes.Keys | ForEach-Object { "$_ exit=$($codes[$_])" }) -join " "
Write-Host "$summary; receipts in $OutDir"
if (@($codes.Values | Where-Object { $_ -ne 0 }).Count) { exit 1 }
exit 0
