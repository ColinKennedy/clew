# Run from the ClewKit root with a sibling host checkout.
param(
    [string]$HostRoot = $(if ($env:CLEW_HOST_ROOT) { $env:CLEW_HOST_ROOT } else { "$PWD/../host" }),
    [string]$Python = "$HostRoot/.venv/Scripts/python.exe",
    [string]$Output = "$env:TEMP/clew-fast-study",
    [switch]$Phrases,
    [switch]$Accuracy,
    [switch]$InstantScroll,
    [switch]$Sol
)
$ErrorActionPreference = "Stop"
$env:PYTHONPATH = "$PWD/src;$HostRoot/src;$HostRoot/benchmarks"
$env:HF_HUB_OFFLINE = "1"
$env:QT_QPA_PLATFORM = "offscreen"
$env:CLEW_HOST_ROOT = $HostRoot
New-Item -ItemType Directory -Path $Output -Force | Out-Null
function Invoke-FastStudy([string]$Module) {
    & $Python -u -m "benchmarks.splitter.fast_path.$Module" @args
    if ($LASTEXITCODE -ne 0) { throw "$Module failed" }
}
$options = @()
if ($Accuracy) {
    if ($Phrases -or $InstantScroll -or $Sol) {
        throw "Run -Accuracy by itself to keep the comparison unchanged."
    }
    Invoke-FastStudy checks
    Invoke-FastStudy evaluate_accuracy $Output --holdout
    return
}
$run = "local"
$audit = "audit"
if ($Phrases) {
    $options += "--phrases"
    $run = "phrases"
    $audit = "phrases-audit"
}
if ($InstantScroll) {
    $options += "--instant-scroll"
    $run += "-instant"
    $audit += "-instant"
}
Invoke-FastStudy checks
Invoke-FastStudy study "$Output/$run.jsonl" @options
Invoke-FastStudy audit "$Output/$run.jsonl" "$Output/$audit.jsonl"
if ($Sol) {
    Invoke-FastStudy judge "$Output/votes.json" "$Output/$run.jsonl"
}
