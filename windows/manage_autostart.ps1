# Windows PowerShell 5.1 / Windows 11. Run as the dedicated attendance user.
# No elevation, password, force overwrite or forced termination.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('Register', 'Status', 'Start', 'Enable', 'Disable', 'Remove')]
    [string]$Action,
    [string]$DbPath,
    [string]$BranchCode,
    [string]$DeviceCode,
    [ValidateSet('TEST', 'HID')]
    [string]$Mode,
    [string]$PythonPath,
    [switch]$NoSound,
    [string]$BackupDir,
    [ValidateRange(1,10080)]
    [int]$BackupIntervalMinutes = 60,
    [ValidateRange(1,10000)]
    [int]$BackupKeep = 168,
    [switch]$ConfirmReady
)
$ErrorActionPreference = 'Stop'
Import-Module ScheduledTasks -ErrorAction Stop
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$user = $identity.Name
$taskName = 'RFID-Attendance-' + $identity.User.Value
$taskPath = '\'
$marker = 'RFID Attendance STEP15 interactive launcher v1'
$task = Get-ScheduledTask -TaskPath $taskPath -TaskName $taskName -ErrorAction SilentlyContinue

# The arguments are passed directly to python.exe, never through cmd.exe.
# Exclude embedded quotes/control chars and trailing backslashes to avoid
# ambiguous argument quoting in Windows PowerShell 5.1 native invocation.
function Quote-NativeArgument([string]$Value) {
    if ($Value -match '["\x00-\x1f]' -or $Value.EndsWith('\')) {
        throw 'Unsupported quote, control character or trailing backslash in argument.'
    }
    return '"' + $Value + '"'
}

if ($Action -eq 'Register') {
    if ($null -ne $task) {
        throw 'Task already exists. Use Status, or stop CLI and Remove before registering new settings.'
    }
    if ([string]::IsNullOrWhiteSpace($DbPath) -or
        [string]::IsNullOrWhiteSpace($BranchCode) -or
        [string]::IsNullOrWhiteSpace($DeviceCode) -or
        [string]::IsNullOrWhiteSpace($Mode)) {
        throw 'Register requires DbPath, BranchCode, DeviceCode and explicit Mode TEST or HID.'
    }
    if ([string]::IsNullOrWhiteSpace($PythonPath)) {
        $PythonPath = Join-Path $root '.venv\Scripts\python.exe'
    }
    $python = (Resolve-Path -LiteralPath $PythonPath).ProviderPath
    $db = (Resolve-Path -LiteralPath $DbPath).ProviderPath
    if (-not (Test-Path -LiteralPath $python -PathType Leaf) -or
        [IO.Path]::GetFileName($python) -ine 'python.exe' -or
        -not (Test-Path -LiteralPath $db -PathType Leaf) -or
        -not (Test-Path -LiteralPath (Join-Path $root 'attendance_cli.py') -PathType Leaf)) {
        throw 'Existing console python.exe, DB file and attendance_cli.py are required.'
    }

    $launchArgs = @('-u', '-m', 'scripts.windows_autostart',
        "--db=$db", "--branch-code=$BranchCode", "--device-code=$DeviceCode",
        "--mode=$($Mode.ToUpperInvariant())")
    if ($NoSound) { $launchArgs += '--no-sound' }
    if (-not [string]::IsNullOrWhiteSpace($BackupDir)) {
        $backupPath = (Resolve-Path -LiteralPath $BackupDir).ProviderPath
        if (-not (Test-Path -LiteralPath $backupPath -PathType Container)) {
            throw 'BackupDir must be an existing local directory.'
        }
        $launchArgs += "--backup-dir=$backupPath"
    }
    $launchArgs += "--backup-interval-minutes=$BackupIntervalMinutes"
    $launchArgs += "--backup-keep=$BackupKeep"
    $argumentLine = ($launchArgs | ForEach-Object { Quote-NativeArgument $_ }) -join ' '

    # No registration if the Python/DB/branch/device configuration fails.
    Push-Location -LiteralPath $root
    try {
        & $python @launchArgs '--check'
        if ($LASTEXITCODE -ne 0) {
            throw "Launcher preflight failed (exit $LASTEXITCODE)."
        }
    } finally {
        Pop-Location
    }
    $taskAction = New-ScheduledTaskAction -Execute $python -Argument $argumentLine -WorkingDirectory $root
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries

    # Do not set RestartCount/RestartInterval: an unknown COMMIT must be
    # investigated before a fresh CLI session. No boot trigger or SYSTEM account.
    Register-ScheduledTask -TaskName $taskName -TaskPath $taskPath -Action $taskAction `
        -Trigger $trigger -Principal $principal -Settings $settings -Description $marker | Out-Null
    Write-Host "Registered: $taskName ($Mode). Starts at next logon; use Start to test now."
    Write-Host 'Keep the RFID console focused and unlocked. TEST mode writes review events, not normal attendance.'
    return
}

if ($null -eq $task) {
    if ($Action -eq 'Status') { Write-Host 'RFID autostart task is not registered.'; return }
    throw 'Task not registered for the current user.'
}
# Refuse to operate on unrelated tasks or on a task from another project.
if ($task.Description -ne $marker -or @($task.Actions).Count -ne 1 -or
    $task.Actions[0].WorkingDirectory -ine $root) {
    throw 'Task identity or project location does not match. Inspect Task Scheduler manually.'
}

switch ($Action) {
    'Status' {
        $info = Get-ScheduledTaskInfo -TaskPath $taskPath -TaskName $taskName
        $task | Select-Object TaskName, TaskPath, State, Description
        $info | Select-Object LastRunTime, LastTaskResult, NextRunTime, NumberOfMissedRuns
        $task.Actions | Select-Object Execute, Arguments, WorkingDirectory
        Write-Host 'Running only indicates a process, not working/focused RFID input.'
    }
    'Start' {
        if (-not $ConfirmReady) {
            throw 'Use -ConfirmReady after confirming previous exit and DB/logs (or first test start).'
        }
        if ($task.State -eq 'Running' -or $task.State -eq 'Queued') {
            throw 'Task already running or queued.'
        }
        if ($task.State -eq 'Disabled') { throw 'Enable the task first.' }
        Start-ScheduledTask -TaskName $taskName -TaskPath $taskPath
        Write-Host 'Start requested. Confirm visible console, DB_READY and RFID focus.'
    }
    'Enable' {
        Enable-ScheduledTask -TaskPath $taskPath -TaskName $taskName | Out-Null
        Write-Host 'Enabled for next logon.'
    }
    'Disable' {
        Disable-ScheduledTask -TaskPath $taskPath -TaskName $taskName | Out-Null
        Write-Host 'Disabled future starts. If CLI is running, press Ctrl+C while waiting for a tag.'
    }
    'Remove' {
        if (-not $ConfirmReady) { throw 'Confirm the console has exited using -ConfirmReady.' }
        if ($task.State -eq 'Running' -or $task.State -eq 'Queued') {
            throw 'Disable, then stop CLI normally and confirm exit before removing.'
        }
        Unregister-ScheduledTask -TaskPath $taskPath -TaskName $taskName -Confirm:$false
        Write-Host 'Task removed. No database, logs or Python files deleted.'
    }
}
