# Start ASTRA QUANT API + dashboard at http://127.0.0.1:8000
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
& .\.venv\Scripts\python.exe -m astra.cli serve @args
