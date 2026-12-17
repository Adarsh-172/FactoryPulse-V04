$ErrorActionPreference = 'Stop'
$projectPython = Join-Path $PSScriptRoot 'rag\Scripts\python.exe'
if (Test-Path (Join-Path $PSScriptRoot '.venv\Scripts\python.exe')) {
    $projectPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
}
if (-not (Test-Path $projectPython)) {
    throw 'Create a Python environment first. See README.md for setup commands.'
}
$serverScript = Join-Path $PSScriptRoot 'rag\project_files\server.py'
& $projectPython $serverScript
