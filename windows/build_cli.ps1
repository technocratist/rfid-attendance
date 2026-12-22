# Windows PowerShell 5.1. Run from this project's Windows development machine.
[CmdletBinding()]
param(
    [string]$PythonPath,
    [switch]$InstallDependencies
)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Build the Windows executable on Windows.' }
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).ProviderPath
$destination = Join-Path $root 'cli_dist'
if (Test-Path -LiteralPath $destination) {
    throw 'cli_dist already exists. After disabling the task and stopping ALL CLI processes, move the old folder aside. Never overwrite a running build.'
}
if ([string]::IsNullOrWhiteSpace($PythonPath)) {
    $PythonPath = Join-Path $root '.venv\Scripts\python.exe'
}
$python = (Resolve-Path -LiteralPath $PythonPath).ProviderPath
if ([IO.Path]::GetFileName($python) -ine 'python.exe' -or -not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Existing python.exe required.' }
& $python -c "import sys; assert sys.platform == 'win32' and sys.version_info >= (3, 12)"
if ($LASTEXITCODE -ne 0) { throw 'Windows Python 3.12+ required.' }
$stage = Join-Path $root ('.cli-build-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stage | Out-Null
Push-Location -LiteralPath $root
try {
    if ($InstallDependencies) {
        & $python -m pip install -r (Join-Path $root 'requirements-step16.2-build.txt')
        if ($LASTEXITCODE -ne 0) { throw 'Build dependencies installation failed.' }
    }
    & $python -c "import PyInstaller, rich; print('Build packages available')"
    if ($LASTEXITCODE -ne 0) { throw 'Run with -InstallDependencies, or install requirements-step16.2-build.txt.' }
    & $python -m PyInstaller --noconfirm --distpath (Join-Path $stage 'dist') --workpath (Join-Path $stage 'work') (Join-Path $root 'cli.spec')
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed.' }
    $built = Join-Path $stage 'dist\cli'
    $exe = Join-Path $built 'cli.exe'
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw 'cli.exe not produced.' }
    $resource = Join-Path $built '_internal\app\database\schema_v1.sql'
    if (-not (Test-Path -LiteralPath $resource -PathType Leaf)) { throw 'Missing packaged schema resource.' }
    $dbFiles = @(Get-ChildItem -LiteralPath $built -Recurse -File | Where-Object {
        $_.Name -match '\.db(?:-wal|-shm|-journal)?$|\.sqlite3?$'
    })
    if ($dbFiles.Count -ne 0) { throw 'Unexpected database file in distribution.' }
    & $exe --version
    if ($LASTEXITCODE -ne 0) { throw 'EXE startup smoke test failed.' }
    & $exe --self-test
    if ($LASTEXITCODE -ne 0) { throw 'EXE bundled dependencies/schema smoke failed.' }
    if (Test-Path -LiteralPath $destination) { throw 'Destination appeared during build; refusing overwrite.' }
        # Windows 파일 잠금 해제 대기
        Start-Sleep -Seconds 2

    for ($attempt = 1; $attempt -le 10; $attempt++) {
        if (Test-Path -LiteralPath $destination) {
            throw 'Destination already exists. Refusing overwrite.'
        }

        try {
            [IO.Directory]::Move($built, $destination)
            break
        } catch {
            if ($attempt -eq 10) {
                throw
            }

            Write-Warning "Directory move failed. Retry $attempt/10"
            Start-Sleep -Seconds 2
        }
    }

    Write-Host "Build completed: $destination\cli.exe"
    Write-Host 'Keep the entire cli_dist directory, including _internal.'

} finally {
    Pop-Location
    Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
}