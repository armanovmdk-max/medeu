# One small paid request to the real Claude API with the saved key
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$env:PYTHONUTF8 = "1"
& .\.venv\Scripts\python.exe -m audit check-claude
exit $LASTEXITCODE
