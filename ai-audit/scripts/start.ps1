# One double click on START.bat: installs what is missing, starts the program and opens the browser.
param([switch]$NoBrowser)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$check = "import sys; assert (3, 11) <= sys.version_info[:2] < (3, 14) and sys.maxsize > 2**32; print(sys.executable)"

function Test-Python($exe, $arguments) {
    try {
        $out = & $exe @arguments -c $check 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) { return "$out".Trim() }
    } catch {}
}
function Find-Python {
    foreach ($v in "3.12", "3.13", "3.11") { if ($p = Test-Python "py" @("-$v")) { return $p } }
    if ($p = Test-Python "python" @()) { return $p }
    foreach ($d in "$env:LOCALAPPDATA\Programs\Python", $env:ProgramFiles) {
        foreach ($v in "312", "313", "311") {
            if ((Test-Path "$d\Python$v\python.exe") -and ($p = Test-Python "$d\Python$v\python.exe" @())) { return $p }
        }
    }
}
function Install-Python {
    Write-Host "Для работы нужен бесплатный Python 3.12, на этом компьютере его нет."
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        $a = Read-Host "Установить его сейчас с условиями лицензии Python? Введите Д и нажмите Enter"
        if ($a -match "^[дДlLyY]") {
            & winget install --exact --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Host
            if ($p = Find-Python) { return $p }
        }
    }
    Start-Process "https://www.python.org/downloads/windows/"
    throw "Установите Python 3.12 (64-bit) с открывшейся страницы, отметьте 'Add python.exe to PATH' и запустите START ещё раз."
}

try {
    $venv = Join-Path $root ".venv"
    $venvPy = Join-Path $venv "Scripts\python.exe"
    $stamp = Join-Path $venv "installed.txt"
    $want = (Get-FileHash -LiteralPath (Join-Path $root "requirements.txt") -Algorithm SHA256).Hash + " " + $root
    $have = if (Test-Path -LiteralPath $stamp) { "$(Get-Content -LiteralPath $stamp -Raw -Encoding UTF8)".Trim() } else { "" }
    if ($have -ne $want -or -not (Test-Python $venvPy @())) {
        Write-Host "Первый запуск: устанавливаю программу. Это займёт несколько минут, нужен интернет."
        $py = Find-Python
        if (-not $py) { $py = Install-Python }
        & $py -m venv --clear $venv
        if ($LASTEXITCODE -ne 0) { throw "Не удалось подготовить папку .venv." }
        & $venvPy -m pip install --disable-pip-version-check -q -r (Join-Path $root "requirements.txt")
        if ($LASTEXITCODE -ne 0) { throw "Не удалось скачать части программы. Проверьте интернет и запустите START ещё раз." }
        $desktop = [Environment]::GetFolderPath("Desktop")
        if ($desktop) {
            try {
                # WScript.Shell cannot write Cyrillic paths on an English Windows, Shell.Application can fill an empty file
                [IO.File]::WriteAllBytes((Join-Path $desktop "AI Audit.lnk"), @())
                $link = (New-Object -ComObject Shell.Application).NameSpace($desktop).ParseName("AI Audit.lnk").GetLink
                $link.Path = Join-Path $root "START.bat"
                $link.WorkingDirectory = $root
                $link.SetIconLocation((Join-Path $root "frontend\icon.ico"), 0)
                $link.Save()
                Write-Host "На рабочем столе появился ярлык AI Audit."
            } catch {
                Remove-Item -LiteralPath (Join-Path $desktop "AI Audit.lnk") -ErrorAction SilentlyContinue
                Write-Host "Ярлык создать не удалось, запускайте файл START. ($($_.Exception.Message))"
            }
        }
        [IO.File]::WriteAllText($stamp, $want)
    }
    $more = @()
    if ($NoBrowser) { $more += "--no-browser" }
    & $venvPy -m audit start @more
    exit $LASTEXITCODE
} catch {
    Write-Host ""
    Write-Host $_.Exception.Message -ForegroundColor Yellow
    exit 1
}
