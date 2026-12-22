# Run this harness from the changed ClewKit checkout. Before contains the
# earlier clewkit and host checkouts. Both runs use the same interpreter.
param(
    [Parameter(Mandatory)][string]$Before,
    [string]$HostRoot = $(if ($env:CLEW_HOST_ROOT) { $env:CLEW_HOST_ROOT } else { "$PWD/../host" }),
    [string]$Python = "$HostRoot/.venv/Scripts/python.exe",
    [string]$Output = "$env:TEMP/clew-delegation",
    [string]$MassiveArchive
)
$ErrorActionPreference = "Stop"
$prior = @{}
foreach ($name in "PYTHONPATH","CLEW_HOST_ROOT","QT_QPA_PLATFORM","HF_HUB_OFFLINE","PYTHONUTF8") {
    $prior[$name] = [Environment]::GetEnvironmentVariable($name, "Process")
}

function Select-ClewRevision([string]$Revision) {
    $core = "$PWD"
    $app = $HostRoot
    if ($Revision -eq "before") {
        $core = "$Before/clewkit"
        $app = "$Before/host"
    }
    $core = (Resolve-Path -LiteralPath $core).Path
    $app = (Resolve-Path -LiteralPath $app).Path
    if (-not (Test-Path -LiteralPath "$core/src/clew/planning.py") -or
        -not (Test-Path -LiteralPath "$app/benchmarks/fast_path_fixtures.py")) {
        throw "Missing ClewKit or host checkout for $Revision"
    }
    $env:PYTHONPATH = "$core/src;$app/src;$app/benchmarks"
    $env:CLEW_HOST_ROOT = $app
}

function Invoke-ClewComparison([string]$Module) {
    & $Python -u -m "benchmarks.splitter.$Module" @args
    if ($LASTEXITCODE -ne 0) { throw "Comparison failed in $Module" }
}

try {
    $env:HF_HUB_OFFLINE = "1"
    $env:QT_QPA_PLATFORM = "offscreen"
    $env:PYTHONUTF8 = "1"
    New-Item -ItemType Directory -Path $Output -Force | Out-Null
    $screens = "$Output/rebased-before.jsonl"
    Select-ClewRevision "before"
    Invoke-ClewComparison generalization.production $screens --include-start
    foreach ($run in "now-t1","before-t1","before-t2","now-t2") {
        Select-ClewRevision ($run.Split("-")[0])
        Invoke-ClewComparison delegation.measure "$Output/$run.jsonl" --screens $screens --repeats 11
    }
    Select-ClewRevision "new"
    Invoke-ClewComparison generalization.production "$Output/final.jsonl" --include-start
    Invoke-ClewComparison delegation.check "$Output/final-ui.jsonl" --execute
    Select-ClewRevision "before"
    Invoke-ClewComparison delegation.check "$Output/rebased-ui-before.jsonl" --execute
    foreach ($revision in "new","before") {
        Select-ClewRevision $revision
        Invoke-ClewComparison delegation.measure "$Output/rewrites-$revision.jsonl"
        Invoke-ClewComparison delegation.measure "$Output/split-$revision.jsonl" --screens $screens --splitting
        Invoke-ClewComparison delegation.measure "$Output/modified-$revision.jsonl" --screens $screens --modified
        Invoke-ClewComparison delegation.withheld "$Output/$revision-hide.jsonl"
        if ($MassiveArchive) {
            Invoke-ClewComparison delegation.display $MassiveArchive "$Output/display-$revision.jsonl"
        }
    }
    Select-ClewRevision "new"
    Invoke-ClewComparison delegation.chat "$Output/chat.jsonl" --repeats 11
    if ($MassiveArchive) {
        Invoke-ClewComparison delegation.report $Output --display --chat --splitting
    } else {
        Invoke-ClewComparison delegation.report $Output --chat --splitting
    }
} finally {
    foreach ($name in $prior.Keys) {
        [Environment]::SetEnvironmentVariable($name, $prior[$name], "Process")
    }
}
