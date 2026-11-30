# Build the standalone Windows x64 release; the old small launcher stays intact.
param([string]$Python = '', [switch]$SourceZip)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not $Python) {
    $venv = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venv) { $Python = $venv }
    elseif (Get-Command py -ErrorAction SilentlyContinue) {
        $Python = (& py -3.12 -c 'import sys; print(sys.executable)').Trim()
    } else { $Python = (Get-Command python -ErrorAction Stop).Source }
}
& $Python -m PyInstaller --version
if ($LASTEXITCODE -ne 0) { throw 'Install build dependencies: python -m pip install -r requirements-build.txt' }
$builderArgs = @('scripts/build_release.py')
if ($SourceZip) { $builderArgs += '--source-zip' }
& $Python @builderArgs
if ($LASTEXITCODE -ne 0) { throw 'Standalone build failed; inspect the output above.' }
