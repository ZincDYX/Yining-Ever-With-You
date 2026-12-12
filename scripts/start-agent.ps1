param([int]$Port=8765, [switch]$Cli, [switch]$LocalVoice)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot)
$env:PYTHONUTF8='1'
$env:PYTHONPATH='agent/src'
$env:YINING_LOCAL_VOICE=if ($LocalVoice) { '1' } else { '0' }
if (!(Test-Path .venv/Scripts/python.exe)) {throw 'Run scripts/setup.ps1 first'}
if ($Cli) {
    & .venv/Scripts/python.exe -m yining_agent.cli
} else {
    if ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $Port) {
        throw "Port $Port already in use"
    }
    & .venv/Scripts/python.exe -m uvicorn yining_agent.api:server --factory --host 127.0.0.1 --port $Port --no-access-log --no-proxy-headers
}
if ($LASTEXITCODE) {throw "Agent exit $LASTEXITCODE"}
