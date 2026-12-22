# Run from ClewKit with a sibling host checkout. No network access is required.
param(
    [string]$HostRoot = $(if ($env:CLEW_HOST_ROOT) { $env:CLEW_HOST_ROOT } else { "$PWD/../host" }),
    [string]$Python = "$HostRoot/.venv/Scripts/python.exe",
    [string]$Output = "$env:TEMP/clew-wording",
    [string]$MassiveArchive,
    [switch]$Production,
    [int]$Workers = 3
)
$ErrorActionPreference = "Stop"
$env:PYTHONPATH = "$PWD/src;$HostRoot/src;$HostRoot/benchmarks"
$env:HF_HUB_OFFLINE = "1"
$env:QT_QPA_PLATFORM = "offscreen"
$env:CLEW_HOST_ROOT = $HostRoot
$env:PYTHONUTF8 = "1"
New-Item -ItemType Directory -Path $Output -Force | Out-Null

function Invoke-WordingExperiment([string]$Module) {
    & $Python -u -m "benchmarks.splitter.generalization.$Module" @args
    if ($LASTEXITCODE -ne 0) { throw "$Module failed" }
}

if ($Production) {
    Invoke-WordingExperiment production "$Output/production.jsonl"
    return
}

Invoke-WordingExperiment text $Output --reserved
Invoke-WordingExperiment ui "$Output/check.jsonl" --workers $Workers
Invoke-WordingExperiment ui "$Output/generated.jsonl" --generated --workers $Workers
Invoke-WordingExperiment timing $Output
Invoke-WordingExperiment ui "$Output/wall.jsonl" --timing 2
Invoke-WordingExperiment ui "$Output/overall.jsonl" --timing 2 --baseline previous
if ($MassiveArchive) {
    Invoke-WordingExperiment transfer $MassiveArchive $Output
    Invoke-WordingExperiment report $Output --transfer
} else {
    Invoke-WordingExperiment report $Output
}
