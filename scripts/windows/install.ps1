param([string]$PythonExecutable)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
if (-not $PythonExecutable) {
    $PythonExecutable = (& py -3.10 -c 'import sys; print(sys.executable)')
    if ($LASTEXITCODE -ne 0) { throw 'Install CPython 3.10 x64 or supply -PythonExecutable.' }
}
$version = & $PythonExecutable -c 'import sys,struct; print(f"{sys.version_info.major}.{sys.version_info.minor}:{struct.calcsize(chr(80))*8}")'
if ($LASTEXITCODE -ne 0 -or $version -ne '3.10:64') { throw 'The pinned Windows SDK wheel requires CPython 3.10 x64.' }
& $PythonExecutable -m venv (Join-Path $repo '.venv')
if ($LASTEXITCODE -ne 0) { throw 'Could not create the project environment.' }
$python = Join-Path $repo '.venv\Scripts\python.exe'
& $python -m pip install -r (Join-Path $repo 'requirements-windows.txt')
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
Write-Output 'Installed. Double-click Record-T265.cmd to open the recorder.'
