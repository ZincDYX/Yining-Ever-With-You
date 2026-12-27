# Windows PowerShell 5.1. No text in arguments, no microphone, files, or HTTP.
[CmdletBinding()]
param([switch]$ListVoices)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false, $true)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)

function Wait-YiningOperation {
    param($Operation, [Type]$ResultType)
    $wrapper = $script:asTask.MakeGenericMethod($ResultType)
    $pending = $wrapper.Invoke($null, @($Operation))
    if (-not $pending.Wait(15000)) { throw "timeout" }
    return $pending.GetAwaiter().GetResult()
}

function Get-YiningNumber {
    param($Body, [string]$Name, [double]$Minimum, [double]$Maximum)
    $value = $Body.$Name
    if ($null -eq $value) { return 1.0 }
    # Windows PowerShell can parse JSON fractions as Decimal, including 1.0.
    # Only accept JSON numbers. Casting strings or booleans would hide bad requests.
    if (($value -isnot [double] -and $value -isnot [decimal] -and
         $value -isnot [int] -and $value -isnot [long]) -or
        $value -lt $Minimum -or $value -gt $Maximum -or [double]::IsNaN($value)) {
        throw "invalid_option"
    }
    return [double]$value
}

$synth = $audio = $reader = $null
$stage = "windows_speech_unavailable"
$exitCode = 0
try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() |
        Where-Object { $_.Name -eq "AsTask" -and $_.GetParameters().Count -eq 1 -and
            $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } |
        Select-Object -First 1
    $synthType = [Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType=WindowsRuntime]
    $voices = @($synthType::AllVoices)
    if ($ListVoices) {
        $rows = @($voices | ForEach-Object {
            [pscustomobject]@{ voice = $_.DisplayName; locale = $_.Language; gender = $_.Gender.ToString() }
        })
        [Console]::WriteLine((ConvertTo-Json -InputObject $rows -Compress))
    }
    else {
        $stage = "invalid_input"
        $line = [Console]::ReadLine()
        if ([string]::IsNullOrWhiteSpace($line) -or $line.Length -gt 8192 -or
            -not $line.TrimStart().StartsWith("{")) { throw "invalid_request" }
        $stage = "invalid_json"
        $body = ConvertFrom-Json -InputObject $line
        $stage = "invalid_text"
        if ($body.text -isnot [string] -or [string]::IsNullOrWhiteSpace($body.text) -or
            $body.text.Length -gt 600 -or $body.text -match '[\x00-\x08\x0b\x0c\x0e-\x1f]') {
            throw "invalid_text"
        }
        $stage = "invalid_voice_name"
        $locale = if ($null -eq $body.locale) { "zh-CN" } else { $body.locale }
        $voice = if ($null -eq $body.voice) { "Microsoft Huihui" } else { $body.voice }
        if ($voice -isnot [string] -or $locale -isnot [string]) { throw "invalid_voice" }
        $stage = "invalid_prosody"
        $rate = Get-YiningNumber $body "rate" 0.5 2.0
        $pitch = Get-YiningNumber $body "pitch" 0.5 2.0
        $volume = Get-YiningNumber $body "volume" 0.0 1.0

        $stage = "voice_unavailable"
        $chosen = $voices | Where-Object { $_.Language -eq $locale -and $_.DisplayName -eq $voice } |
            Select-Object -First 1
        if ($null -eq $chosen) { throw "voice_unavailable" }
        $synth = $synthType::new()
        $synth.Voice = $chosen
        $stage = "synthesis_failed"
        $synth.Options.SpeakingRate = $rate
        $synth.Options.AudioPitch = $pitch
        $synth.Options.AudioVolume = $volume
        $streamType = [Windows.Media.SpeechSynthesis.SpeechSynthesisStream, Windows.Media.SpeechSynthesis, ContentType=WindowsRuntime]
        $audio = Wait-YiningOperation ($synth.SynthesizeTextToStreamAsync($body.text)) $streamType
        $stage = "invalid_audio"
        if ($audio.Size -lt 44 -or $audio.Size -gt 16777216) { throw "invalid_length" }
        $reader = [Windows.Storage.Streams.DataReader, Windows.Storage.Streams, ContentType=WindowsRuntime]::new($audio.GetInputStreamAt(0))
        $count = Wait-YiningOperation ($reader.LoadAsync([uint32]$audio.Size)) ([uint32])
        if ($count -ne $audio.Size) { throw "incomplete_audio" }
        $bytes = [byte[]]::new($count)
        $reader.ReadBytes($bytes)
        if ([Text.Encoding]::ASCII.GetString($bytes, 0, 4) -ne "RIFF" -or
            [Text.Encoding]::ASCII.GetString($bytes, 8, 4) -ne "WAVE") { throw "not_wave" }
        [Console]::WriteLine([Convert]::ToBase64String($bytes))
    }
}
catch {
    # Do not echo raw exceptions or player text.
    [Console]::Error.WriteLine($stage)
    $exitCode = 1
}
finally {
    foreach ($resource in @($reader, $audio, $synth)) {
        if ($resource -is [IDisposable]) { $resource.Dispose() }
    }
}
exit $exitCode
