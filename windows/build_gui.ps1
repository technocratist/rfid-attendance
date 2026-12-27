# Windows PowerShell 5.1+. Build using the existing Windows development venv.
[CmdletBinding()]
param(
    [string]$PythonPath,
    [switch]$InstallDependencies
)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Build the Windows GUI executable on Windows.' }
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath
$destination = Join-Path $root 'gui_dist'
if (Test-Path -LiteralPath $destination) {
    throw 'gui_dist already exists. Disable GUI autostart, close all GUI processes, and move the old directory aside. No overwrite.'
}
if ([string]::IsNullOrWhiteSpace($PythonPath)) {
    $PythonPath = Join-Path $root '.venv\Scripts\python.exe'
}
$python = (Resolve-Path -LiteralPath $PythonPath).ProviderPath
if ([IO.Path]::GetFileName($python) -ine 'python.exe' -or -not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Existing python.exe required.' }
& $python -c "import sys, tkinter, sqlite3, winsound; assert sys.platform == 'win32' and sys.version_info >= (3,12); assert sqlite3.sqlite_version_info >= (3,38); print(sys.version, tkinter.Tcl().eval('info patchlevel'))"
if ($LASTEXITCODE -ne 0) { throw 'Windows Python 3.12+, Tcl/Tk and SQLite 3.38+ required.' }
$stage = Join-Path $root ('.gui-build-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stage | Out-Null
Push-Location -LiteralPath $root
$published = $false
try {
    if ($InstallDependencies) {
        & $python -m pip install -r (Join-Path $root 'requirements-step16.2-build.txt')
        if ($LASTEXITCODE -ne 0) { throw 'Build dependencies installation failed.' }
    }
    & $python -c "import PyInstaller; print(PyInstaller.__version__)"
    if ($LASTEXITCODE -ne 0) { throw 'Run with -InstallDependencies.' }
    & $python -m PyInstaller --noconfirm --distpath (Join-Path $stage 'dist') --workpath (Join-Path $stage 'work') (Join-Path $root 'attendance_gui.spec')
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed.' }
    $built = Join-Path $stage 'dist\attendance_gui'
    $exe = Join-Path $built 'attendance_gui.exe'
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw 'attendance_gui.exe not produced.' }
    $resource = Join-Path $built '_internal\app\database\schema_v1.sql'
    if (-not (Test-Path -LiteralPath $resource -PathType Leaf)) { throw 'Missing packaged schema SQL resource.' }
    $dbFiles = @(Get-ChildItem -LiteralPath $built -Recurse -File | Where-Object {
        $_.Name -match '\.db(?:-wal|-shm|-journal)?$|\.sqlite3?$|^cli_config\.json$|\.log$'
    })
    if ($dbFiles.Count -ne 0) { throw 'Unexpected operational DB/config/log file in distribution.' }
    # Verify the PE Optional Header Subsystem field (2 = Windows GUI).
    $stream = [IO.File]::OpenRead($exe)
    try {
        $reader = [IO.BinaryReader]::new($stream)
        $stream.Position = 0x3c
        $peOffset = $reader.ReadInt32()
        $stream.Position = $peOffset
        if ($reader.ReadUInt32() -ne 0x00004550) { throw 'Invalid PE signature.' }
        $stream.Position = $peOffset + 24 + 68
        if ($reader.ReadUInt16() -ne 2) { throw 'Executable is not a windowed GUI PE.' }
    } finally { $stream.Dispose() }
    # Do NOT use & $exe or LASTEXITCODE: PowerShell may not wait for GUI apps.
    $smoke = Start-Process -FilePath $exe -ArgumentList '--self-test' -WorkingDirectory $root -Wait -PassThru
    if ($smoke.ExitCode -ne 0) { throw "GUI EXE self-test failed (exit $($smoke.ExitCode))." }
    # Antivirus/indexing may hold fresh files briefly. Bounded publish retries.
    for ($attempt = 1; $attempt -le 5; $attempt++) {
        if (Test-Path -LiteralPath $destination) { throw 'Destination exists; refusing overwrite.' }
        try {
            [IO.Directory]::Move($built, $destination)
            $published = $true
            break
        } catch [IO.IOException] {
            if ($attempt -eq 5) { throw }
            Start-Sleep -Seconds $attempt
        } catch [UnauthorizedAccessException] {
            if ($attempt -eq 5) { throw }
            Start-Sleep -Seconds $attempt
        }
    }
    Write-Host "Build completed: $destination\attendance_gui.exe"
    Write-Host 'Keep the entire gui_dist folder including _internal. The DB/config/logs/backup remain external.'
} finally {
    Pop-Location
    if ($published) {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    } else {
        Write-Warning "Build staging retained for diagnosis: $stage"
    }
}
