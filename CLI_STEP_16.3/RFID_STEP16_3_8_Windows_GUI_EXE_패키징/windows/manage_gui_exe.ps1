# Windows PowerShell 5.1+; run as the dedicated interactive RFID user.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('Register','DisableLegacy','Switch','Status','Enable','Disable','Start','Remove','Shortcut','RemoveShortcut')]
    [string]$Action,
    [string]$ExePath,
    [string]$ConfigPath,
    [switch]$ConfirmReady
)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Windows required.' }
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath
if ([string]::IsNullOrWhiteSpace($ExePath)) { $ExePath = Join-Path $root 'gui_dist\attendance_gui.exe' }
if ([string]::IsNullOrWhiteSpace($ConfigPath)) { $ConfigPath = Join-Path $root 'cli_config.json' }
$exe = [IO.Path]::GetFullPath($ExePath)
$config = [IO.Path]::GetFullPath($ConfigPath)
$work = [IO.Path]::GetDirectoryName($config)
$marker = 'RFID Attendance STEP16.3.8 interactive GUI supervisor v1'
$legacyExeMarker = 'RFID Attendance STEP16.2 interactive EXE supervisor v1'
$legacySourceMarker = 'RFID Attendance STEP15 interactive launcher v1'
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$taskName = 'RFID-Attendance-' + $identity.User.Value
$taskPath = '\'
$desktop = [Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)
$linkPath = if ([string]::IsNullOrWhiteSpace($desktop)) { $null } else { Join-Path $desktop 'RFID Attendance GUI.lnk' }

function Quote-NativeArgument([string]$Value) {
    if ($Value -match '["\x00-\x1f]' -or $Value.EndsWith('\')) { throw 'Unsupported argument.' }
    return '"' + $Value + '"'
}
$argumentLine = Quote-NativeArgument "--config=$config"

function Check-ExeConfig {
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf) -or
        [IO.Path]::GetFileName($exe) -ine 'attendance_gui.exe' -or
        -not (Test-Path -LiteralPath $config -PathType Leaf)) {
        throw 'Build attendance_gui.exe and keep the existing external cli_config.json first.'
    }
    $process = Start-Process -FilePath $exe -ArgumentList @($argumentLine, '--check') -WorkingDirectory $work -Wait -PassThru
    if ($process.ExitCode -ne 0) {
        throw "GUI preflight exit $($process.ExitCode): 4=CLI/GUI still running, 11=config/DB/startup error, 20=recovery or clock review required."
    }
}

function Test-GuiTask($Task) {
    return ($null -ne $Task -and $Task.Description -ceq $marker -and
        @($Task.Actions).Count -eq 1 -and $Task.Actions[0].Execute -ieq $exe -and
        $Task.Actions[0].Arguments -ceq $argumentLine -and $Task.Actions[0].WorkingDirectory -ieq $work)
}

function Test-LegacyTask($Task) {
    # Match only our known previous release and its exact project/config.
    if ($null -eq $Task -or @($Task.Actions).Count -ne 1) { return $false }
    $a = $Task.Actions[0]
    if ($Task.Description -ceq $legacyExeMarker) {
        return ($a.Execute -ieq (Join-Path $root 'cli_dist\cli.exe') -and
                $a.Arguments -ceq $argumentLine -and $a.WorkingDirectory -ieq $work)
    }
    if ($Task.Description -cne $legacySourceMarker -or $a.WorkingDirectory -ine $root -or
        [IO.Path]::GetFileName($a.Execute) -ine 'python.exe') { return $false }
    # STEP15 emits every argument as a quoted string. Reject unexpected
    # format rather than guessing, and require the same DB/branch/device/mode.
    if (-not (Test-Path -LiteralPath $config -PathType Leaf)) { return $false }
    $raw = Get-Content -LiteralPath $config -Raw -Encoding UTF8 | ConvertFrom-Json
    $tokens = @([regex]::Matches([string]$a.Arguments, '"([^"]*)"') | ForEach-Object { $_.Groups[1].Value })
    $reconstructed = ($tokens | ForEach-Object { Quote-NativeArgument $_ }) -join ' '
    if ($reconstructed -cne $a.Arguments -or $tokens.Count -lt 7 -or
        $tokens[0] -cne '-u' -or $tokens[1] -cne '-m' -or
        $tokens[2] -cne 'scripts.windows_autostart') { return $false }
    $dbValue = [string]$raw.db_path
    if ([string]::IsNullOrWhiteSpace($dbValue)) { return $false }
    if (-not [IO.Path]::IsPathRooted($dbValue)) { $dbValue = Join-Path $work $dbValue }
    $db = [IO.Path]::GetFullPath($dbValue)
    return (($tokens -icontains "--db=$db") -and
            ($tokens -ccontains "--branch-code=$($raw.branch_code)") -and
            ($tokens -ccontains "--device-code=$($raw.device_code)") -and
            ($tokens -ccontains "--mode=$($raw.mode)"))
}

function New-GuiTask([bool]$Replace) {
    $taskAction = New-ScheduledTaskAction -Execute $exe -Argument $argumentLine -WorkingDirectory $work
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
    $principal = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
    # Bounded worker restart is handled by the existing supervisor. Never
    # ask Scheduler to restart controlled failures or a normal X close.
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $parameters = @{
        TaskName=$taskName; TaskPath=$taskPath; Action=$taskAction; Trigger=$trigger;
        Principal=$principal; Settings=$settings; Description=$marker
    }
    if ($Replace) { $parameters['Force'] = $true }
    Register-ScheduledTask @parameters | Out-Null
    Write-Host "GUI task registered: $taskName. Starts at the next interactive user logon."
}

if ($Action -eq 'Shortcut' -or $Action -eq 'RemoveShortcut') {
    if ($null -eq $linkPath) { throw 'Current user Desktop not found.' }
    $shell = New-Object -ComObject WScript.Shell
    if (Test-Path -LiteralPath $linkPath) {
        $link = $shell.CreateShortcut($linkPath)
        if ($link.TargetPath -ine $exe -or $link.Arguments -cne $argumentLine -or
            $link.Description -cne $marker -or $link.WorkingDirectory -ine $work) {
            throw 'Existing shortcut belongs to another installation; refusing overwrite/remove.'
        }
        if ($Action -eq 'RemoveShortcut') {
            Remove-Item -LiteralPath $linkPath
            Write-Host "Removed shortcut: $linkPath"
        } else { Write-Host "Shortcut already exists: $linkPath" }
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
if ($Action -eq 'Status') {
    if ($null -eq $task) { Write-Host 'RFID task not registered.'; return }
    $task | Select-Object TaskName,State,Description
    Get-ScheduledTaskInfo -TaskName $taskName -TaskPath $taskPath | Select-Object LastRunTime,LastTaskResult,NextRunTime
    $task.Actions | Select-Object Execute,Arguments,WorkingDirectory
    Write-Host "GUI shortcut present: $($null -ne $linkPath -and (Test-Path -LiteralPath $linkPath))"
    return
}
if ($Action -eq 'Register') {
    if ($null -ne $task) { throw 'RFID task already exists. Use DisableLegacy/Switch or the corresponding manager.' }
    Check-ExeConfig
    New-GuiTask $false
    return
}
if ($Action -eq 'DisableLegacy' -or $Action -eq 'Switch') {
    if (-not (Test-LegacyTask $task)) {
        throw 'No matching STEP15/16.2 task from this project and config. Inspect Status; use the original manager if needed.'
    }
    if ($Action -eq 'DisableLegacy') {
        Disable-ScheduledTask -TaskName $taskName -TaskPath $taskPath | Out-Null
        Write-Host 'Old CLI automatic starts disabled. In the CLI press Ctrl+C while waiting for a tag; close every CLI process normally.'
        return
    }
    if (-not $ConfirmReady -or $task.State -ne 'Disabled' -or $task.Settings.Enabled) {
        throw 'First DisableLegacy, stop the CLI normally and confirm it has exited; then Switch -ConfirmReady.'
    }
    Check-ExeConfig
    # Preserve the old, disabled task definition before explicitly replacing
    # just this one verified task. No DB, executable, shortcut or data removal.
    $backupDir = Join-Path $root '.runtime\task-backups'
    New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
    $backup = Join-Path $backupDir ('cli-task-' + [Guid]::NewGuid().ToString('N') + '.xml')
    Export-ScheduledTask -TaskName $taskName -TaskPath $taskPath | Out-File -LiteralPath $backup -Encoding Unicode -NoClobber
    Write-Host "Previous disabled task XML saved: $backup"
    # Recheck identity after the preflight before replacing.
    $task = Get-ScheduledTask -TaskName $taskName -TaskPath $taskPath -ErrorAction Stop
    if (-not (Test-LegacyTask $task) -or $task.State -ne 'Disabled' -or $task.Settings.Enabled) {
        throw 'Task changed during migration; refusing overwrite.'
    }
    New-GuiTask $true
    return
}
if (-not (Test-GuiTask $task)) { throw 'No matching GUI task. Use Status to identify the current task.' }
switch ($Action) {
    'Start' {
        if (-not $ConfirmReady -or $task.State -eq 'Running' -or $task.State -eq 'Queued' -or $task.State -eq 'Disabled') {
            throw 'Task running/queued/disabled or missing -ConfirmReady.'
        }
        Check-ExeConfig
        Start-ScheduledTask -TaskName $taskName -TaskPath $taskPath
        Write-Host 'Start requested. Confirm GUI display, DB ready and RFID focus.'
    }
    'Enable' {
        Check-ExeConfig
        Enable-ScheduledTask -TaskName $taskName -TaskPath $taskPath | Out-Null
    }
    'Disable' {
        Disable-ScheduledTask -TaskName $taskName -TaskPath $taskPath | Out-Null
        Write-Host 'Future automatic starts disabled. Close the employee GUI using X when idle.'
    }
    'Remove' {
        if (-not $ConfirmReady -or $task.State -ne 'Disabled' -or $task.Settings.Enabled) {
            throw 'Disable task and close GUI normally first; then Remove -ConfirmReady.'
        }
        # A disabled task may still own a running process. Guard via EXE
        # preflight rather than forcibly stopping a possibly active DB write.
        Check-ExeConfig
        Unregister-ScheduledTask -TaskName $taskName -TaskPath $taskPath -Confirm:$false
        Write-Host 'GUI task removed. DB/config/logs untouched.'
    }
}
