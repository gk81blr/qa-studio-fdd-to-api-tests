# Start QA Studio on http://127.0.0.1:8045 (needs the Job API running: scripts\start-api.ps1)
. "$PSScriptRoot\config.ps1"
Set-Location $Root
& $Py -m uvicorn studio.app:app --port 8045
