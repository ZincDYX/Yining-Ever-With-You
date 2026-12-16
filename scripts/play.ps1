param([switch]$XR, [switch]$Sim, [switch]$LocalVoice, [switch]$NoAgent)
$ErrorActionPreference="Stop"

function Assert-YiningAutoMode {
    if ($env:YINING_PROVIDER -and $env:YINING_PROVIDER -cne 'mock') {
        throw 'Auto-start supports local mock only. For chat, verify your provider settings and start scripts/start-agent.ps1 in the foreground. Use scripts/play.ps1 -NoAgent in a second window. Add -LocalVoice to both for speech.'
    }
}

function Assert-YiningAgentHealth {
    param($Info, [bool]$VoiceRequested)
    $hint='Stop the previous Yining server with Ctrl+C. For a hidden process, verify the Yining listener on port 8765 in Resource Monitor before ending it, then retry.'
    if ($null -eq $Info.story_revision -or $Info.protocol_version -cne '1.0' -or $Info.status -cne 'ok' -or
        $Info.source -cne 'unity' -or $Info.mode -cne 'FullSystem' -or
        $Info.provider -isnot [string] -or $Info.provider -cne 'mock:rules-v1') {
        throw "Port 8765 is not serving the expected local mock Agent. $hint"
    }
    if ($Info.local_voice_enabled -isnot [bool] -or $Info.local_voice_enabled -ne $VoiceRequested) {
        throw "Agent speech setting does not match -LocalVoice or could not be verified. $hint"
    }
}

function Get-YiningAgentHealth {
    Add-Type -AssemblyName System.Net.Http
    $handler=[System.Net.Http.HttpClientHandler]::new()
    $handler.UseProxy=$false
    $handler.AllowAutoRedirect=$false
    $client=[System.Net.Http.HttpClient]::new($handler)
    $client.Timeout=[TimeSpan]::FromSeconds(2)
    $client.MaxResponseContentBufferSize=4096
    try {
        for ($i=0;$i -lt 15;$i++) {
            try {
                $body=$client.GetStringAsync('http://127.0.0.1:8765/health').GetAwaiter().GetResult()
                return ConvertFrom-Json -InputObject $body -ErrorAction Stop
            } catch {
                # Never include a foreign service's response or URL in errors.
                Start-Sleep -Milliseconds 400
            }
        }
        throw 'Agent unavailable on 8765. Check scripts/start-agent.ps1'
    } finally {
        $client.Dispose()
    }
}

Set-Location (Split-Path $PSScriptRoot)
$exe=(Resolve-Path 'runtime/Windows/Yining.exe').Path
$flags=@("-force-d3d11", "-screen-fullscreen", "0", "-screen-width", "1280", "-screen-height", "720")
if ($XR -and $Sim) {throw "Choose XR or Sim"}
if ($XR) {$flags+="--xr"}
if ($Sim) {$flags+="--xr-sim"}
if ($LocalVoice) {$flags+="--local-voice"}
if (!$NoAgent) {
    Assert-YiningAutoMode
    $listeners=[Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
    if ($listeners.Port -notcontains 8765) {
        if (!(Test-Path .venv/Scripts/python.exe)) {throw 'Run scripts/setup.ps1'}
        $env:PYTHONUTF8='1'
        $env:PYTHONPATH='agent/src'
        $env:YINING_LOCAL_VOICE=if ($LocalVoice) {'1'} else {'0'}
        $server=Start-Process -FilePath '.venv/Scripts/python.exe' -ArgumentList '-m uvicorn yining_agent.api:server --factory --host 127.0.0.1 --port 8765 --no-access-log --no-proxy-headers' -WindowStyle Hidden -PassThru
        Write-Output "Local Agent started (PID $($server.Id)). It stays running for the next visit."
    }
    Assert-YiningAgentHealth -Info (Get-YiningAgentHealth) -VoiceRequested $LocalVoice.IsPresent
}
Start-Process -FilePath $exe -ArgumentList $flags
