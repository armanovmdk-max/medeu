# ASTRA QUANT — Windows setup (PowerShell 5.1+ / 7+)
# Usage (from the project folder):  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

function Find-Python {
    foreach ($v in "3.12", "3.13", "3.11") {
        try { & py "-$v" -c "import sys" 2>$null; if ($LASTEXITCODE -eq 0) { return @("py", "-$v") } } catch {}
    }
    try { & python -c "import sys; assert sys.version_info >= (3,11)" 2>$null; if ($LASTEXITCODE -eq 0) { return @("python") } } catch {}
    throw "Python 3.11-3.13 (64-bit) not found. Install from https://www.python.org/downloads/windows/ and tick 'Add python.exe to PATH'."
}

$py = Find-Python
Write-Host "Using: $($py -join ' ')"
if (-not (Test-Path ".venv")) {
    if ($py.Count -gt 1) { & $py[0] $py[1] -m venv .venv } else { & $py[0] -m venv .venv }
}
$venvPy = ".\.venv\Scripts\python.exe"
& $venvPy -m pip install --upgrade pip
& $venvPy -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env"; Write-Host "Created .env from .env.example" }

& $venvPy -m astra.cli init-db
& $venvPy -m astra.env_check --network
Write-Host "`nSetup finished. Start with: scripts\run.ps1"
