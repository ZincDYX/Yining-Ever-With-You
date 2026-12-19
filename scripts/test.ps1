$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)
$env:PYTHONUTF8='1'
$env:PYTHONPATH='agent/src'
$env:YINING_PROVIDER='chat'
if (!(Test-Path .venv/Scripts/python.exe)) {throw 'Run scripts/setup.ps1 first'}
& .venv/Scripts/python.exe scripts/export_contracts.py --check
if ($LASTEXITCODE) {throw 'Contract drift'}
& .venv/Scripts/python.exe -m pytest -q agent/tests
if ($LASTEXITCODE) {throw 'Tests failed'}
