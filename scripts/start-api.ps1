# Start the Job API (stand-in for the API development provides) on http://127.0.0.1:8040
. "$PSScriptRoot\config.ps1"
Set-Location $Root
& $Py -m uvicorn api.main:app --port 8040
