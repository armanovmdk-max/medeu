# Run the automated test suite (no paid requests)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$env:PYTHONUTF8 = "1"
& .\.venv\Scripts\python.exe -m pytest -n 4 @args
exit $LASTEXITCODE
