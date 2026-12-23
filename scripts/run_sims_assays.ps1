<#
.SYNOPSIS
  Run the H22 sims assays (probe, then cook) in headless hython with CPU OpenCL and
  throwaway prefs/scene folders. Writes two JSON receipts to -OutDir.

.DESCRIPTION
  Never starts the Houdini GUI: only the given hython runs.
  Never touches the user's prefs: HOUDINI_USER_PREF_DIR points at a temp folder.
  Never asks for a GPU: HOUDINI_OCL_DEVICETYPE=CPU (and HOUDINI_USE_HFS_OCL=1 for the
  CPU OpenCL driver that ships with Houdini). Both variables are UNVERIFIED against the
  local H22 help; the cook assay records the device the session actually reports (before
  and after the cooks) and fails the MPM cook items if it is not a CPU. MPM runs on
  OpenCL: if this machine has no CPU OpenCL device, pass -AllowNonCpu to let it use the
  graphics card (close anything else holding the GPU first).
  Cache writes go through synapse.sims.cache_control only (the assay gives the yes the
  artist would give); the TOPs wedge is built and its items generated, never cooked.
  Never writes into a project: the cook assay saves its scene into a temp folder, so
  $HIP and $JOB (and every cache) live there; the folder is deleted at the end unless
  -KeepTemp is given.
  Environment changes are made in this PowerShell process only and restored on exit.

.PARAMETER Hython
  Full path to hython.exe. Houdini 22.0.508 only; any other build is refused.

.PARAMETER OutDir
  Folder for the receipts (created if absent).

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
    [int]$CookTimeoutSeconds = 3600,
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
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutDir = (Resolve-Path -LiteralPath $OutDir).Path

# Build tag for receipt names, read from the hython path. Only 22.0.508 is supported.
$Build = "unknown"
if ($Hython -match "Houdini\s+(\d+\.\d+\.\d+)") { $Build = $Matches[1] }
if ($Build -ne "22.0.508") {
    throw "Only Houdini 22.0.508 is supported; -Hython points at build '$Build': $Hython"
}

$Root = Join-Path ([IO.Path]::GetTempPath()) ("synapse_sims_" + [guid]::NewGuid().ToString("N"))
$Work = Join-Path $Root "cook"
$Prefs = Join-Path $Root "prefs__HVER__"
$HTemp = Join-Path $Root "htemp"
New-Item -ItemType Directory -Force -Path $Work, $HTemp | Out-Null

$EnvSet = [ordered]@{
    HOUDINI_OCL_DEVICETYPE  = "CPU"          # UNVERIFIED: recorded in the cook receipt
    HOUDINI_USE_HFS_OCL     = "1"            # UNVERIFIED: Houdini's bundled CPU OpenCL
    HOUDINI_USER_PREF_DIR   = $Prefs         # throwaway prefs, never the user's
    HOUDINI_TEMP_DIR        = $HTemp
    HOUDINI_NO_ENV_FILE     = "1"            # do not read the user's houdini.env
}
$Saved = @{}
foreach ($k in $EnvSet.Keys) {
    $Saved[$k] = [Environment]::GetEnvironmentVariable($k, "Process")
    [Environment]::SetEnvironmentVariable($k, $EnvSet[$k], "Process")
}

function Invoke-Hython([string[]]$ArgList, [int]$TimeoutSeconds, [string]$Label) {
    $quoted = $ArgList | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }
    $p = Start-Process -FilePath $Hython -ArgumentList $quoted -NoNewWindow -PassThru `
        -WorkingDirectory $Root
    $null = $p.Handle   # Windows PowerShell 5.1 only reports ExitCode if the handle was read
    if (-not $p.WaitForExit($TimeoutSeconds * 1000)) {
        Write-Warning "$Label exceeded $TimeoutSeconds s; stopping it"
        try { $p.Kill($true) } catch { $p.Kill() }
        return 124
    }
    return $p.ExitCode
}

$codes = @{}
try {
    Write-Host "== probe (read-only) =="
    $codes.probe = Invoke-Hython @($Probe, "--run-root", $Root,
        "--out", (Join-Path $OutDir "sims_h22_probe_assay_$Build.json")) `
        $ProbeTimeoutSeconds "probe"

    Write-Host "== cook (CPU OpenCL, temp `$HIP) =="
    $cookArgs = @($Cook, "--run-root", $Root, "--tmp", $Work, "--out", (Join-Path $OutDir "sims_h22_cook_assay_$Build.json"),
        "--frames", "$Frames", "--wedge-frames", "$WedgeFrames", "--wedge-values", $WedgeValues,
        "--budget", "$BudgetSeconds")
    if ($KeepTemp) { $cookArgs += "--keep-temp" }
    if ($AllowNonCpu) { $cookArgs += "--allow-non-cpu" }
    $codes.cook = Invoke-Hython $cookArgs $CookTimeoutSeconds "cook"
}
finally {
    foreach ($k in $EnvSet.Keys) {
        [Environment]::SetEnvironmentVariable($k, $Saved[$k], "Process")
    }
    if (-not $KeepTemp) {
        Remove-Item -LiteralPath $Root -Recurse -Force -ErrorAction SilentlyContinue
    } else {
        Write-Host "temp kept: $Root"
    }
}

Write-Host ("probe exit={0} cook exit={1}; receipts in {2}" -f $codes.probe, $codes.cook, $OutDir)
if ($codes.probe -ne 0 -or $codes.cook -ne 0) { exit 1 }
exit 0
