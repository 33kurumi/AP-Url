param([Parameter(Mandatory=$true)][string]$PlanFile, [ValidateRange(1,120)][int]$RetryCount=120)
$ErrorActionPreference = 'Stop'
$job = [IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($PlanFile))
$statusFile = Join-Path $job 'status.json'
$installed = $false
$applicationClosed = $false
$started = $null
$plan = $null
function Write-Status([string]$state, [string]$message) {
    $json = @{ state=$state; message=$message } | ConvertTo-Json -Compress
    [IO.File]::WriteAllText($statusFile, $json, [Text.UTF8Encoding]::new($false))
}
function Hash-File([string]$path) {
    $stream=[IO.File]::OpenRead($path)
    $sha=[Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-','').ToLowerInvariant() }
    finally { $stream.Dispose(); $sha.Dispose() }
}
function Swap-WithBackup([string]$source, [string]$destination, [string]$previous) {
    # Rename on the same volume; unlike File.Replace, this also works when the
    # account can replace its file but cannot merge security descriptors.
    [IO.File]::Move($destination,$previous)
    try { [IO.File]::Move($source,$destination) }
    catch {
        if (-not [IO.File]::Exists($destination)) { [IO.File]::Move($previous,$destination) }
        throw
    }
}
try {
    $plan = Get-Content -LiteralPath $PlanFile -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($plan.schema -ne 1) { throw 'Invalid update plan.' }
    $target = [IO.Path]::GetFullPath($plan.target)
    $candidate = [IO.Path]::GetFullPath($plan.candidate)
    $cache = [IO.Path]::GetFullPath($plan.cache).TrimEnd('\')
    $backup = [IO.Path]::GetFullPath($plan.backup)
    $installDir = [IO.Path]::GetDirectoryName($target)
    $backupRoot = Join-Path $installDir '.apurl-update-backups'
    if (-not $job.StartsWith($cache+'\jobs\',[StringComparison]::OrdinalIgnoreCase) -or
        -not $candidate.StartsWith($cache+'\downloads\',[StringComparison]::OrdinalIgnoreCase) -or
        [IO.Path]::GetDirectoryName($backup) -ne $backupRoot -or
        [IO.Path]::GetExtension($target) -ne '.exe' -or $candidate -eq $target) { throw 'Update paths are invalid.' }
    if ((Hash-File $candidate) -ne $plan.sha256 -or (Hash-File $target) -ne $plan.old_sha256) { throw 'Executable checksum changed.' }
    Write-Status 'waiting' 'Waiting for the application to close.'
    if ([int]$plan.pid -gt 0) {
        $running = Get-Process -Id ([int]$plan.pid) -ErrorAction SilentlyContinue
        if ($running) { $running | Wait-Process -Timeout 120 -ErrorAction Stop }
    }
    $applicationClosed = $true
    # Onefile's outer bootloader may still hold the EXE briefly after the UI exits.
    if ((Hash-File $candidate) -ne $plan.sha256) { throw 'Downloaded file changed before installation.' }
    if ((Hash-File $target) -ne $plan.old_sha256) { throw 'Installed application changed before replacement.' }
    [IO.Directory]::CreateDirectory($backupRoot) | Out-Null
    $incoming = Join-Path $installDir ('.apurl-incoming-'+[guid]::NewGuid().ToString('N')+'.exe')
    [IO.File]::Copy($candidate, $incoming, $false)
    if ((Hash-File $incoming) -ne $plan.sha256) { throw 'Staged file checksum failed.' }
    $lastFailure = $null
    for ($attempt=0; $attempt -lt $RetryCount; $attempt++) {
        try {
            Swap-WithBackup $incoming $target $backup
            $installed = $true
            break
        } catch {
            $lastFailure = $_
            Write-Status 'retrying' $_.Exception.Message
            Start-Sleep -Milliseconds 500
        }
    }
    if (-not $installed) { throw $lastFailure }
    Write-Status 'installed' 'Application replaced; personal data was not modified.'
    if ($plan.restart) {
        foreach ($name in @('_PYI_ARCHIVE_FILE','_PYI_PARENT_PROCESS_LEVEL','_PYI_APPLICATION_HOME_DIR',
                            '_MEIPASS2','PYTHONHOME','PYTHONPATH','QT_PLUGIN_PATH','QML2_IMPORT_PATH')) {
            [Environment]::SetEnvironmentVariable($name,$null,'Process')
        }
        $env:PYINSTALLER_RESET_ENVIRONMENT='1'
        $ready = Join-Path $job 'startup-ready.json'
        $env:APURL_UPDATE_READY_FILE = $ready
        $params = @{ FilePath=$target; WorkingDirectory=$installDir; PassThru=$true; WindowStyle='Normal' }
        if ($plan.arguments) { $params.ArgumentList=[string]$plan.arguments }
        $started = Start-Process @params
        $healthy = $false
        for ($attempt=0; $attempt -lt 240; $attempt++) {
            if (Test-Path -LiteralPath $ready) {
                try {
                    $health=Get-Content -LiteralPath $ready -Raw -Encoding UTF8 | ConvertFrom-Json
                    if ($health.version -eq $plan.version) { $healthy=$true; break }
                } catch { }
            }
            $started.Refresh()
            if ($started.HasExited) { throw 'New application exited before startup confirmation.' }
            Start-Sleep -Milliseconds 500
        }
        if (-not $healthy) { throw 'New application has not confirmed startup; the previous EXE is retained in the backup folder.' }
    }
    Write-Status 'complete' 'Update completed.'
} catch {
    $message=$_.Exception.Message
    # Roll back only when the new process is no longer running; never kill an active application.
    $canRollback=$true
    if ($started) { $started.Refresh(); $canRollback=$started.HasExited }
    if ($installed -and $canRollback -and (Test-Path -LiteralPath $backup)) {
        try {
            $failed=Join-Path $backupRoot ('failed-'+[guid]::NewGuid().ToString('N')+'.exe')
            Swap-WithBackup $backup $target $failed
            $message+=' Previous executable restored.'
        } catch { $message+=' Rollback failed: '+$_.Exception.Message }
    }
    Write-Status 'error' $message
    if ($applicationClosed -and $plan -and $plan.restart -and $canRollback -and (Test-Path -LiteralPath $plan.target)) {
        try {
            [Environment]::SetEnvironmentVariable('APURL_UPDATE_READY_FILE',$null,'Process')
            $env:PYINSTALLER_RESET_ENVIRONMENT='1'
            $params=@{ FilePath=$plan.target; WorkingDirectory=([IO.Path]::GetDirectoryName($plan.target)); WindowStyle='Normal' }
            if ($plan.arguments) { $params.ArgumentList=[string]$plan.arguments }
            Start-Process @params | Out-Null
        } catch { }
    }
    exit 1
} finally {
    if ($incoming -and (Test-Path -LiteralPath $incoming)) {
        try { [IO.File]::Delete($incoming) } catch { }
    }
}
