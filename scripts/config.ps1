# Python to use. Default: the payroll_kg venv (already has fastapi, uvicorn, httpx, pytest).
# Own venv instead:  python -m venv .venv ; .venv\Scripts\pip install -r requirements.txt
$Root = Split-Path $PSScriptRoot -Parent
$Py = if (Test-Path "$Root\.venv\Scripts\python.exe") { "$Root\.venv\Scripts\python.exe" }
      else { "C:\Users\Geetanjali\edureka\payroll_kg\.venv\Scripts\python.exe" }
