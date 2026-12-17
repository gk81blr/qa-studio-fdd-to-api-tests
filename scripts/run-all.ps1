# Command-line version of the studio steps 4-6.
# Needs the Job API running (scripts\start-api.ps1 in another terminal) and an approved rules spec
# (workspace\rules.json): upload + extract + approve in the studio first.
#  1 generate combinations   2 functional tests (single + bulk)   3 JMeter bulk load + HTML dashboard
param([int]$Batches = 200, [int]$Threads = 10)
. "$PSScriptRoot\config.ps1"
Set-Location $Root

Write-Host "`n== 1. Generate test data combinations ==" -ForegroundColor Cyan
& $Py -m testgen.generate --batches $Batches
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "`n== 2. Functional API tests ==" -ForegroundColor Cyan
& $Py -m pytest
$pytestExit = $LASTEXITCODE

Write-Host "`n== 3. JMeter bulk load ==" -ForegroundColor Cyan
& "$Root\mvnw.cmd" -q verify "-Dperf.threads=$Threads"
$jmeterExit = $LASTEXITCODE

Write-Host "`nFunctional report: $Root\reports\api_test_report.html"
Write-Host "JMeter dashboard:  $Root\target\jmeter\reports\ttoc_bulk_load\index.html"
if ($pytestExit -ne 0 -or $jmeterExit -ne 0) { Write-Host "FAILED" -ForegroundColor Red; exit 1 }
Write-Host "ALL PASSED" -ForegroundColor Green
