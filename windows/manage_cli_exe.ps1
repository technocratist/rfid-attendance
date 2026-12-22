# Windows PowerShell 5.1 / same dedicated attendance user as STEP15.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('Register','Shortcut','Status','Enable','Disable','Start','Remove','RemoveShortcut')]
    [string]$Action,
    [string]$ExePath,
    [string]$ConfigPath,
    [switch]$ConfirmReady
)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Windows required.' }
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath
if ([string]::IsNullOrWhiteSpace($ExePath)) { $ExePath = Join-Path $root 'cli_dist\cli.exe' }
if ([string]::IsNullOrWhiteSpace($ConfigPath)) { $ConfigPath = Join-Path $root 'cli_config.json' }
$exe = [IO.Path]::GetFullPath($ExePath)
$config = [IO.Path]::GetFullPath($ConfigPath)
$work = [IO.Path]::GetDirectoryName($config)
$marker = 'RFID Attendance STEP16.2 interactive EXE supervisor v1'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$taskName = 'RFID-Attendance-' + $identity.User.Value
$taskPath = '\'
$linkName = 'RFID Attendance.lnk'
$desktop = [Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)
if ([string]::IsNullOrWhiteSpace($desktop)) { throw 'Current user desktop not found.' }
$linkPath = Join-Path $desktop $linkName

function Quote-NativeArgument([string]$Value) {
    if ($Value -match '["\x00-\x1f]' -or $Value.EndsWith('\')) { throw 'Unsupported argument.' }
    return '"' + $Value + '"'
}
$argumentLine = Quote-NativeArgument "--config=$config"
function Check-ExeConfig {
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf) -or
        [IO.Path]::GetFileName($exe) -ine 'cli.exe' -or
        -not (Test-Path -LiteralPath $config -PathType Leaf)) {
        throw 'Existing cli.exe and external cli_config.json required. Build and configure first.'
    }
    & $exe "--config=$config" '--check'
    if ($LASTEXITCODE -ne 0) { throw "EXE preflight failed (exit $LASTEXITCODE)." }
}
# Only manage shortcuts matching our explicit executable and config.
if ($Action -eq 'Shortcut' -or $Action -eq 'RemoveShortcut') {
    $shell = New-Object -ComObject WScript.Shell
    if (Test-Path -LiteralPath $linkPath) {
        $link = $shell.CreateShortcut($linkPath)
        if ($link.TargetPath -ine $exe -or $link.Arguments -cne $argumentLine -or
            $link.Description -ne $marker) { throw 'Existing shortcut belongs to another installation; refusing overwrite/remove.' }
        if ($Action -eq 'RemoveShortcut') {
            Remove-Item -LiteralPath $linkPath
            Write-Host "Removed shortcut: $linkPath"
        } else {
            Check-ExeConfig
            Write-Host "Shortcut already exists: $linkPath"
        }
        return
    }
    if ($Action -eq 'RemoveShortcut') { Write-Host 'Shortcut does not exist.'; return }
    Check-ExeConfig
    $link = $shell.CreateShortcut($linkPath)
    $link.TargetPath = $exe
    $link.Arguments = $argumentLine
    $link.WorkingDirectory = $work
    $link.WindowStyle = 1
    $link.Description = $marker
    $link.IconLocation = "$exe,0"
    $link.Save()
    Write-Host "Created desktop shortcut: $linkPath"
    return
}

Import-Module ScheduledTasks -ErrorAction Stop
$task = Get-ScheduledTask -TaskName $taskName -TaskPath $taskPath -ErrorAction SilentlyContinue
if ($Action -eq 'Register') {
    if ($null -ne $task) {
        throw 'Task already exists (including STEP15). Disable/stop/remove it using its own manager first.'
    }
    Check-ExeConfig
    $taskAction = New-ScheduledTaskAction -Execute $exe -Argument $argumentLine -WorkingDirectory $work
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
    $principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
    # Supervisor handles bounded worker restart. Scheduler restart on failure is
    # intentionally not used to avoid loops or re-opening after user closes CMD.
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName $taskName -TaskPath $taskPath -Action $taskAction `
        -Trigger $trigger -Principal $principal -Settings $settings -Description $marker | Out-Null
    Write-Host "Task registered: $taskName. Starts at next user logon."
    return
}
if ($null -eq $task) {
    if ($Action -eq 'Status') { Write-Host 'EXE autostart task not registered.'; return }
    throw 'Task not registered.'
}
if ($task.Description -ne $marker -or @($task.Actions).Count -ne 1 -or
    $task.Actions[0].Execute -ine $exe -or $task.Actions[0].Arguments -cne $argumentLine -or
    $task.Actions[0].WorkingDirectory -ine $work) {
    throw 'Task identity or location mismatch. If STEP15, use manage_autostart.ps1.'
}
switch ($Action) {
    'Status' {
        $task | Select-Object TaskName,State,Description
        Get-ScheduledTaskInfo -TaskName $taskName -TaskPath $taskPath | Select-Object LastRunTime,LastTaskResult,NextRunTime
        $task.Actions | Select-Object Execute,Arguments,WorkingDirectory
        Write-Host "Shortcut present: $(Test-Path -LiteralPath $linkPath)"
    }
    'Start' {
        if (-not $ConfirmReady) { throw 'Check DB/logs and previous exit; use -ConfirmReady.' }
        if ($task.State -eq 'Running' -or $task.State -eq 'Queued' -or $task.State -eq 'Disabled') {
            throw 'Task running, queued or disabled.'
        }
        Check-ExeConfig
        Start-ScheduledTask -TaskName $taskName -TaskPath $taskPath
        Write-Host 'Check visible RFID console and focus.'
    }
    'Enable' { Enable-ScheduledTask -TaskName $taskName -TaskPath $taskPath | Out-Null }
    'Disable' {
        Disable-ScheduledTask -TaskName $taskName -TaskPath $taskPath | Out-Null
        Write-Host 'Future starts disabled. Press Ctrl+C in the RFID console while waiting for a tag.'
    }
    'Remove' {
        if (-not $ConfirmReady -or $task.State -eq 'Running' -or $task.State -eq 'Queued') {
            throw 'Disable and stop all CLI processes; confirm with -ConfirmReady.'
        }
        Unregister-ScheduledTask -TaskName $taskName -TaskPath $taskPath -Confirm:$false
        Write-Host 'Task removed; DB/config/logs untouched.'
    }
}
