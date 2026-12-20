# Analyse this Windows machine for ASTRA QUANT (add --network to test provider hosts)
Set-Location (Split-Path -Parent $PSScriptRoot)
& .\.venv\Scripts\python.exe -m astra.env_check @args
