param([string]$Python = "python")
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
$env:PYTHONUTF8 = '1'
& $Python -c "import sys;assert sys.version_info >= (3,10)"
if ($LASTEXITCODE) { throw 'Python 3.10+ required' }
if (!(Test-Path .venv/Scripts/python.exe)) {
    & $Python -m venv .venv
    if ($LASTEXITCODE) { throw 'venv failed' }
}
& .venv/Scripts/python.exe -m pip install --disable-pip-version-check -r agent/requirements.txt
if ($LASTEXITCODE) { throw 'dependency restore failed' }
