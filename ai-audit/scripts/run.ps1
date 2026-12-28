# Start AI Audit Command Center at http://127.0.0.1:8100
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$env:PYTHONUTF8 = "1"
& .\.venv\Scripts\python.exe -m audit serve
exit $LASTEXITCODE
