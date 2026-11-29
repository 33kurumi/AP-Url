# Build runtime\ : a renamed copy of pythonw.exe so Task Manager shows "AP-Url.exe".
#
# Why: when the launcher starts the system pythonw.exe, the process (and the
# window) belongs to pythonw.exe - Task Manager says "pythonw.exe", not us.
# Copying pythonw.exe under our own name fixes the process name. The copy is
# told where the already-installed stdlib / site-packages live through
# python3XX._pth, so nothing gets duplicated (whole folder is ~7 MB).
#
# Re-run this after upgrading / moving Python.
# Keep this file pure ASCII (PowerShell 5.1 reads BOM-less UTF-8 as ANSI).

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

function Find-PythonHome {
    $cands = New-Object 'System.Collections.Generic.List[string]'
    if ($env:APURL_PYTHON) { $cands.Add($env:APURL_PYTHON) }
    if (Test-Path 'python.txt') {
        Get-Content 'python.txt' | ForEach-Object {
            $line = $_.Trim()
            if ($line -and -not $line.StartsWith('#')) { $cands.Add($line) }
        }
    }
    $local = Join-Path $env:LOCALAPPDATA 'Programs\Python'
    if (Test-Path $local) {
        Get-ChildItem $local -Directory -Filter 'Python3*' | Sort-Object Name -Descending | ForEach-Object {
            $cands.Add((Join-Path $_.FullName 'python.exe'))
        }
    }
    foreach ($c in $cands) {
        if ($c -and (Test-Path -LiteralPath $c)) { return [System.IO.Path]::GetDirectoryName($c) }
    }
    return $null
}

$home2 = Find-PythonHome
if (-not $home2) {
    Write-Host '[ERROR] python.exe not found. Set APURL_PYTHON or create python.txt.' -ForegroundColor Red
    exit 1
}
$sp = Join-Path $home2 'Lib\site-packages'
Write-Host ('python home : ' + $home2)

$coreDll = Get-ChildItem (Join-Path $home2 'python3*.dll') |
    Where-Object { $_.Name -match '^python3\d+\.dll$' } | Select-Object -First 1
if (-not $coreDll) {
    Write-Host '[ERROR] python3XX.dll not found next to python.exe' -ForegroundColor Red
    exit 2
}

New-Item -ItemType Directory -Path 'runtime' -Force | Out-Null
Copy-Item (Join-Path $home2 'pythonw.exe') 'runtime\AP-Url.exe' -Force

# Carry the DLLs too (~6.8 MB total). The exe imports python3XX.dll by name,
# so with a copy sitting next to it DLL lookup does not depend on PATH.
# Stdlib and site-packages still use absolute paths in _pth below: this is
# a machine-specific runtime, not a portable Python distribution.
Get-ChildItem (Join-Path $home2 'python3*.dll') | ForEach-Object {
    Copy-Item $_.FullName ('runtime\' + $_.Name) -Force
}
foreach ($d in 'vcruntime140.dll', 'vcruntime140_1.dll') {
    $src = Join-Path $home2 $d
    if (Test-Path -LiteralPath $src) { Copy-Item $src ('runtime\' + $d) -Force }
    else { Write-Host ('[WARN] ' + $d + ' missing') -ForegroundColor Yellow }
}

# Swap the Python icon inside the copy for our own. Task Manager's "Details" tab
# reads the exe's PE resources, so a plain byte copy still shows the Python logo
# even though the process name is already ours. Uses UpdateResource via
# scripts\set_exe_icon.py - no rcedit, nothing to download.
$icoFile = Join-Path $PSScriptRoot 'assets\icon.ico'
$iconScript = Join-Path $PSScriptRoot 'scripts\set_exe_icon.py'
$pyExe = Join-Path $home2 'python.exe'
if ((Test-Path -LiteralPath $icoFile) -and (Test-Path -LiteralPath $iconScript) -and (Test-Path -LiteralPath $pyExe)) {
    Write-Host 'patching exe icon ...'
    & $pyExe $iconScript $icoFile (Join-Path $PSScriptRoot 'runtime\AP-Url.exe')
    if ($LASTEXITCODE -ne 0) {
        Write-Host '[WARN] icon patch failed - exe still works, icon stays Python-s' -ForegroundColor Yellow
    }
} else {
    Write-Host '[WARN] icon.ico / set_exe_icon.py missing, skipped icon patch' -ForegroundColor Yellow
}

# -pth: isolated mode, so list every path we need explicitly. pywin32 needs its
# win32 / win32\lib / Pythonwin folders or "import win32api" fails.
$pthLines = @(
    (Join-Path $home2 'Lib'),
    (Join-Path $home2 'DLLs'),
    $sp,
    (Join-Path $sp 'win32'),
    (Join-Path $sp 'win32\lib'),
    (Join-Path $sp 'Pythonwin')
)
$pthName = Join-Path 'runtime' ($coreDll.BaseName + '._pth')
Set-Content -LiteralPath $pthName -Value ($pthLines -join "`r`n") -Encoding ascii

$size = [math]::Round(((Get-ChildItem 'runtime' -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), 2)
Write-Host ('OK: runtime\AP-Url.exe  (' + $size + ' MB total, DLLs included)') -ForegroundColor Green
Write-Host ('     _pth: ' + (Split-Path $pthName -Leaf))
Write-Host '     test: .\AP-Url.exe'
