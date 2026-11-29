# Build the AP-Url.exe launcher (tiny exe; Python / Qt are NOT bundled).
# Requires .NET Framework 4.x csc.exe, which ships with Windows 10 / 11.
# Usage (in project root):  .\build_launcher.ps1
#
# NOTE: keep this file pure ASCII. Windows PowerShell 5.1 reads BOM-less
# UTF-8 as ANSI (GBK here), which turns Chinese comments into garbage and
# breaks the parser. ASCII only => works on 5.1 and 7 alike.

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

# ---- locate csc.exe ----
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $csc)) {
    $csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe'
}
if (-not (Test-Path -LiteralPath $csc)) {
    Write-Host '[ERROR] csc.exe not found - install .NET Framework 4.x.' -ForegroundColor Red
    exit 1
}

# ---- icon check: csc needs a multi-size .ico that includes small BMP entries ----
$iconRel = 'assets\icon.ico'
$iconFull = $null
if (Test-Path -LiteralPath $iconRel) {
    $iconFull = (Resolve-Path -LiteralPath $iconRel).Path
    $count = [BitConverter]::ToUInt16([System.IO.File]::ReadAllBytes($iconFull), 4)
    Write-Host ('icon: ' + $iconRel + ' (' + $count + ' sizes)')
    if ($count -lt 2) {
        Write-Host '[WARN] icon has only one size; csc may reject it.' -ForegroundColor Yellow
        Write-Host '       Fix: rebuild assets\icon.ico with sizes 256/128/64/48/32/16, see README.' -ForegroundColor Yellow
    }
} else {
    Write-Host ('[WARN] ' + $iconRel + ' missing - building without a custom icon.') -ForegroundColor Yellow
}

# ---- compile ----
$cscArgs = New-Object 'System.Collections.Generic.List[string]'
$cscArgs.Add('/nologo')
$cscArgs.Add('/codepage:65001')     # launcher.cs is UTF-8 without BOM; csc would read it as GBK otherwise
$cscArgs.Add('/target:winexe')
$cscArgs.Add('/win32manifest:launcher.manifest')
$cscArgs.Add('/optimize+')
$cscArgs.Add('/out:AP-Url.exe')
$cscArgs.Add('/r:System.dll')
$cscArgs.Add('/r:System.Windows.Forms.dll')
$cscArgs.Add('/r:System.Drawing.dll')
if ($iconFull) { $cscArgs.Add('/win32icon:' + $iconFull) }
$cscArgs.Add('launcher.cs')

& $csc $cscArgs.ToArray()

if ($LASTEXITCODE -ne 0) {
    Write-Host ('[ERROR] compile failed, exit code ' + $LASTEXITCODE) -ForegroundColor Red
    exit $LASTEXITCODE
}

$exe = Join-Path $PSScriptRoot 'AP-Url.exe'
$kb = [math]::Round((Get-Item -LiteralPath $exe).Length / 1KB, 1)
Write-Host ('OK: ' + $exe + ' (' + $kb + ' KB)') -ForegroundColor Green
