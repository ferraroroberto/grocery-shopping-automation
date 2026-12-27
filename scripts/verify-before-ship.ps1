#Requires -Version 5.1
<#
.SYNOPSIS
    Pre-ship verification gate for grocery-shopping-automation. One pass/fail pipeline.

.DESCRIPTION
    Runs, fail-fast: the runtime write probe snapshot, the unit tests, the browser
    suite as far as the diff reaches, the runtime write probe, then the static, docs, comment, structure, instruction, doc-refs, dead-code,
    conventions, runtime write, usage track, UX surface, request budget, windows-only, probe fake, port host,
    clean tree and personal data ratchets. Every stage, its baseline and
    what makes it fail is described in docs/running/testing.md, the one full description;
    a detector or scan that cannot run (exit 3) fails as NOT CONFIRMED, never a pass.

    Anchors to the repo root, so run it from anywhere:  & .\scripts\verify-before-ship.ps1

    Verdict line: the last line on stdout is `GATE-RESULT: PASS` or
    `GATE-RESULT: FAIL`, on every path that can still run code. Never pipe the
    gate when its exit code matters (a pipeline reports its last command's
    status, so `... | tail -40` turns a red run green); a caller that cannot
    avoid a pipe asserts on that line. A run with no such line is not a pass.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

# gate-verdict:begin
# The verdict is the last stdout line of every path that can still run code. A
# terminating error under the "Stop" preference above would otherwise print to
# stderr only and exit 1, leaving a piped caller an empty, apparently clean run,
# so the trap reports it on stdout first. Exit codes stay 0 (pass) and 1 (fail).
function Write-GateResult($verdict) {
    Write-Host "GATE-RESULT: $verdict"
}

function Complete-Gate([int]$Code) {
    Write-GateResult $(if ($Code -eq 0) { "PASS" } else { "FAIL" })
    exit $Code
}

trap {
    Write-Host ""
    Write-Host "[FAIL] the gate aborted on an unhandled error:" -ForegroundColor Red
    Write-Host ("       {0}" -f $_.Exception.Message) -ForegroundColor Red
    Complete-Gate 1
}

function Invoke-Stage {
    param([string]$Name, [scriptblock]$Body)
    Write-Host ""
    Write-Host ">> $Name" -ForegroundColor Cyan
    & $Body
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[FAIL] $Name (exit $LASTEXITCODE)" -ForegroundColor Red
        Complete-Gate 1
    }
    Write-Host "[PASS] $Name" -ForegroundColor Green
}
# gate-verdict:end

Set-Location (Join-Path $PSScriptRoot "..")

$py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "[FAIL] .venv not found at $py" -ForegroundColor Red
    Write-Host "       Create it and run: $py -m pip install -r requirements.txt" -ForegroundColor Red
    Complete-Gate 1
}

. (Join-Path $PSScriptRoot "box_lock_gate.ps1"); Enter-BoxLockGate

# Runtime write probe, first half: what already sits untracked or ignored under
# the code folders, so the probe after the tests names only what they wrote.
$runtimeSnapshot = Join-Path ([IO.Path]::GetTempPath()) "runtime-write-snapshot-$PID.json"
Invoke-Stage "runtime write probe (snapshot)" { & $py -m fleet_ratchets.runtime_write_ratchet --snapshot $runtimeSnapshot }
# Each pytest stage runs inside scripts/tools/temp_leak_guard.py: its own empty temp folder, and a
# folder or file a test leaves there fails the stage by name.
$tempGuard = "scripts/tools/temp_leak_guard.py"
Invoke-Stage "pytest (unit, non-e2e)" { & $py $tempGuard -- $py -m pytest --ignore=tests/e2e }

# e2e-routing:begin
# The browser suite runs as far as the diff reaches: scripts/classify_e2e.py maps the
# files changed against main to a tier from .fleet.toml [e2e]. CI, or a classifier
# with no verdict, runs the whole suite.
$tier = "full"; $e2eTarget = "tests/e2e"; $e2eBrowsers = ""; $routeReason = ""
if ($env:CI -eq "true") {
    $routeReason = "CI always runs the full e2e suite"
} else {
    $classifyOut = & $py "scripts/classify_e2e.py"
    $kv = @{}
    foreach ($line in $classifyOut) {
        if ($line -match '^(E2E_[A-Z_]+)=(.*)$') { $kv[$matches[1]] = $matches[2] }
    }
    if ($kv.ContainsKey("E2E_TIER") -and $kv["E2E_TIER"]) {
        $tier = $kv["E2E_TIER"]
        $e2eTarget = $kv["E2E_PYTEST_TARGET"]
        $e2eBrowsers = $kv["E2E_BROWSERS"]
        $routeReason = $kv["E2E_REASON"]
    } else {
        $routeReason = "classifier gave no verdict -- defaulting to full (fail-safe)"
    }
}

if ($tier -eq "skip") {
    Write-Host ""
    Write-Host ">> e2e routing: SKIP browser suite (no e2e surface touched)" -ForegroundColor Cyan
    Write-Host "   reason: $routeReason" -ForegroundColor DarkGray
    Write-Host "[PASS] pytest (e2e) - skipped, diff touches no e2e surface" -ForegroundColor Green
} else {
    Write-Host ""
    Write-Host ">> e2e routing: $tier" -ForegroundColor Cyan
    Write-Host "   reason: $routeReason" -ForegroundColor DarkGray
    # A `surface` tier names several targets, space-separated -- split them into
    # separate pytest args (one arg "a.py b.py" is a missing path).
    $e2eArgs = @($e2eTarget -split '\s+' | Where-Object { $_ })
    foreach ($b in ($e2eBrowsers -split ',' | Where-Object { $_ })) {
        $e2eArgs += @("--browser", $b)
    }
    $label = if ($e2eBrowsers) { $e2eBrowsers } else { "suite-default" }
    # The JUnit XML is the browser suite's timing record (.fleet.toml [e2e] junit_xml),
    # read by fleet-config's /e2e-audit. Full tier only: a slice would overwrite the
    # whole suite's timing with a few modules'.
    if ($tier -eq "full") { $e2eArgs += "--junitxml=.pytest_cache/e2e-junit.xml" }
    Invoke-Stage "pytest e2e (${tier}: $e2eTarget, $label)" { & $py $tempGuard -- $py -m pytest @e2eArgs }

    if ($tier -eq "static") {
        Write-Host "[SKIP] request budget on webkit - an inert-asset diff runs only the smoke target" -ForegroundColor DarkGray
    } else {
        # The Mac nightly runs the request-budget tests on WebKit. 0 passes; 4 (WebKit
        # not installed) and 5 (no budget test) are "not run", printed as such and never
        # as a pass; anything else, 3 (not confirmed) included, fails the gate.
        Write-Host ""
        Write-Host ">> request budget on webkit" -ForegroundColor Cyan
        & $py "scripts/tools/webkit_budget_check.py"
        $webkitBudget = $LASTEXITCODE
        if ($webkitBudget -eq 0) {
            Write-Host "[PASS] request budget on webkit" -ForegroundColor Green
        } elseif ($webkitBudget -eq 4) {
            Write-Host "[NOT RUN] request budget on webkit - WebKit is not installed here, so the nightly's engine was not checked" -ForegroundColor Yellow
        } elseif ($webkitBudget -eq 5) {
            Write-Host "[NOT RUN] request budget on webkit - no request-budget test in this repo" -ForegroundColor Yellow
        } else {
            Write-Host "[FAIL] request budget on webkit (exit $webkitBudget)" -ForegroundColor Red
            Complete-Gate 1
        }
    }
}
# e2e-routing:end
Invoke-Stage "runtime write probe" { & $py -m fleet_ratchets.runtime_write_ratchet --probe $runtimeSnapshot }
Invoke-Stage "static ratchet"  { & $py -m scripts.gates.static_ratchet_gate }
Invoke-Stage "docs ratchet"    { & $py -m scripts.gates.docs_ratchet_gate }
Invoke-Stage "comment ratchet" { & $py -m scripts.gates.comment_ratchet_gate }
Invoke-Stage "structure ratchet" { & $py -m scripts.gates.structure_ratchet_gate }
Invoke-Stage "instruction ratchet" { & $py -m scripts.gates.instruction_ratchet_gate }
Invoke-Stage "doc-refs ratchet" { & $py -m scripts.gates.doc_refs_ratchet_gate }
Invoke-Stage "dead-code ratchet" { & $py -m scripts.gates.dead_code_ratchet_gate }
Invoke-Stage "conventions ratchet" { & $py -m scripts.gates.conventions_ratchet_gate }
Invoke-Stage "runtime write ratchet" { & $py -m fleet_ratchets.runtime_write_ratchet }
Invoke-Stage "usage track ratchet" { & $py -m fleet_ratchets.usage_track_ratchet }
Invoke-Stage "ux surface ratchet" { & $py -m fleet_ratchets.ux_surface_ratchet }
# Design lint: a new design-system contract finding, or a vendored UI file edited here, fails the ship; exit 3 (not confirmed) fails too.
Invoke-Stage "design lint ratchet" { & $py -m fleet_ratchets.design_lint_ratchet }
Invoke-Stage "request budget ratchet" { & $py -m fleet_ratchets.request_budget_ratchet }
Invoke-Stage "windows-only ratchet" { & $py -m fleet_ratchets.windows_only_ratchet }
Invoke-Stage "probe fake ratchet" { & $py -m fleet_ratchets.probe_fake_ratchet }
Invoke-Stage "glossary ratchet" { & $py -m fleet_ratchets.glossary_ratchet }
Invoke-Stage "port host ratchet" { & $py -m fleet_ratchets.port_host_ratchet }
Invoke-Stage "clean tree ratchet" { & $py -m fleet_ratchets.clean_tree_ratchet }
Invoke-Stage "personal data ratchet" { & $py -m fleet_ratchets.personal_data_ratchet }
Invoke-Stage "security ratchet" { & $py -m fleet_ratchets.security_ratchet }

Write-Host ""
Write-Host "[PASS] verify-before-ship" -ForegroundColor Green
Complete-Gate 0
