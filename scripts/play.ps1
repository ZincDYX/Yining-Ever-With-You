param([switch]$XR, [switch]$Sim, [switch]$LocalVoice, [switch]$NoAgent)
$ErrorActionPreference="Stop"
Set-Location (Split-Path $PSScriptRoot)
$exe=(Resolve-Path 'runtime/Windows/Yining.exe').Path
$flags=@("-force-d3d11", "-screen-fullscreen", "0", "-screen-width", "1280", "-screen-height", "720")
if ($XR -and $Sim) {throw "Choose XR or Sim"}
if ($XR) {$flags+="--xr"}
if ($Sim) {$flags+="--xr-sim"}
if ($LocalVoice) {$flags+="--local-voice"}
if (!$NoAgent) {
    $health='http://127.0.0.1:8765/health'
    $listeners=[Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
    if ($listeners.Port -notcontains 8765) {
        if (!(Test-Path .venv/Scripts/python.exe)) {throw 'Run scripts/setup.ps1'}
        $env:PYTHONUTF8='1'
        $env:PYTHONPATH='agent/src'
        $env:YINING_LOCAL_VOICE=if ($LocalVoice) {'1'} else {'0'}
        $server=Start-Process -FilePath '.venv/Scripts/python.exe' -ArgumentList '-m uvicorn yining_agent.api:server --factory --host 127.0.0.1 --port 8765 --no-access-log --no-proxy-headers' -WindowStyle Hidden -PassThru
        Write-Output "Local Agent started (PID $($server.Id)). It stays running for the next visit."
    }
    $ready=$false
    for ($i=0;$i -lt 15;$i++) {
        try {
            $info=Invoke-RestMethod $health -TimeoutSec 2
            if ($info.protocol_version -eq '1.0' -and $info.status -eq 'ok' -and $info.source -eq 'unity') { $ready=$true; break }
        } catch { Start-Sleep -Milliseconds 400 }
    }
    if (!$ready) { throw 'Agent unavailable on 8765. Check scripts/start-agent.ps1' }
}
Start-Process -FilePath $exe -ArgumentList $flags
