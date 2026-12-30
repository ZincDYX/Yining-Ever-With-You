param([switch]$XR, [switch]$Sim, [switch]$StickTravel, [switch]$RoomScaleOnly, [switch]$LocalVoice, [switch]$AzureVoice, [switch]$NoAgent, [switch]$Grounded, [switch]$Continuity)
$ErrorActionPreference="Stop"

function Assert-YiningAutoMode {
    if ($env:YINING_PROVIDER -and $env:YINING_PROVIDER -cne 'chat') {
        throw 'Gameplay requires YINING_PROVIDER=chat. Run scripts/model.cmd to configure a model.'
    }
}

function Initialize-YiningLauncher {
    if (Test-Path -LiteralPath '.venv/Scripts/python.exe') {
        # A failed first download can leave an empty venv. Do not get stuck there.
        & .venv/Scripts/python.exe -c "import importlib.util, sys; sys.exit(not all(importlib.util.find_spec(m) for m in ('fastapi','httpx','pydantic','uvicorn','opencc')))"
        if ($LASTEXITCODE -ne 0) { & "$PSScriptRoot/setup.ps1" -Python '.venv/Scripts/python.exe' }
        return
    }
    # Prefer an interpreter supported by both the launcher and the Qing worker.
    $versionCheck='import sys, tkinter; assert (3,10) <= sys.version_info[:2] <= (3,13) and sys.maxsize>2**32; print(sys.executable)'
    $pythonPath=$null
    if (Get-Command py.exe -ErrorAction SilentlyContinue) {
        foreach ($version in @('-3.12', '-3.11', '-3.13', '-3.10')) {
            try { $pythonPath=& py.exe $version -c $versionCheck 2>$null }
            catch { $pythonPath=$null; continue }
            if ($LASTEXITCODE -eq 0 -and $pythonPath) { break }
        }
    }
    if (!$pythonPath -and (Get-Command python.exe -ErrorAction SilentlyContinue)) {
        $pythonPath=& python.exe -c $versionCheck
    }
    if (!$pythonPath -or $LASTEXITCODE -ne 0) { throw 'Install 64-bit Python 3.10-3.13 with Tk, then run Start.cmd again.' }
    Write-Host 'First launch: installing the project dependencies into .venv ...'
    & "$PSScriptRoot/setup.ps1" -Python $pythonPath
}

function Assert-YiningAgentHealth {
    param($Info, [bool]$VoiceRequested)
    $hint='Stop the previous Yining server with Ctrl+C. For a hidden process, verify the Yining listener on port 8765 in Resource Monitor before ending it, then retry.'
    if ($null -eq $Info.story_revision -or $Info.protocol_version -cne '1.0' -or $Info.status -cne 'ok' -or
        $Info.source -cne 'unity' -or $Info.mode -cne 'FullSystem' -or
        $Info.provider -isnot [string] -or $Info.provider -cnotmatch '^chat:.+$') {
        throw "Port 8765 is not serving the expected model Agent. $hint"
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
Assert-YiningAutoMode
if ($XR -and $Sim) {throw "Choose XR or Sim"}
if ($LocalVoice -and $AzureVoice) {throw "Choose one voice"}
$flags=@()
if ($StickTravel -and !$XR) {throw "Use -StickTravel with -XR"}
if ($XR) {$flags+="--xr"}
if ($RoomScaleOnly -and (!$XR -or $StickTravel)) {throw "Use -RoomScaleOnly with -XR and without -StickTravel"}
if ($RoomScaleOnly) {$flags+="--room-scale-only"}
if ($StickTravel) {$flags+="--stick-travel"}
if ($Sim) {$flags+="--xr-sim"}
if ($AzureVoice) {$flags+="--azure-voice"}
if ($Grounded -and $Continuity) {throw "Select one agent runtime"}
if (($Grounded -or $Continuity) -and $NoAgent) {throw "Select a runtime with the built-in agent"}
if (!$NoAgent) {
    if ($Grounded) {$flags+="--grounded"}
    if ($Continuity) {$flags+="--continuity"}
    Initialize-YiningLauncher
    & .venv/Scripts/python.exe scripts/model_window.py @flags
    if ($LASTEXITCODE) {throw 'Launcher failed'}
    return
}
Assert-YiningAgentHealth -Info (Get-YiningAgentHealth) -VoiceRequested $LocalVoice.IsPresent
if ($LocalVoice) {$flags+="--local-voice"}
$flags+="--whisper"
$env:PYTHONUTF8='1'
& .venv/Scripts/python.exe -c "import sys;sys.path.insert(0,'scripts');import model_session;model_session.play(sys.argv[1:])" @flags
if ($LASTEXITCODE) {throw 'Failed to start Player'}
