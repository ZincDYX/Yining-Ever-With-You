# Input is signed 16-bit mono PCM at 16 kHz, sent over stdin by the local editor.
# Never open a microphone or write an audio file from this process.
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$engine = $audio = $null
try {
    Add-Type -AssemblyName System.Speech
    $engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new([cultureinfo]'zh-CN')
    $engine.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
    $audio = [IO.MemoryStream]::new()
    [Console]::OpenStandardInput().CopyTo($audio)
    if ($audio.Length -lt 6400 -or $audio.Length -gt 1600000 -or $audio.Length % 2) {
        throw "invalid_pcm"
    }
    $audio.Position = 0
    $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(
        16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
        [System.Speech.AudioFormat.AudioChannel]::Mono)
    $engine.SetInputToAudioStream($audio, $format)
    $phrases = [Collections.Generic.List[string]]::new()
    for ($i = 0; $i -lt 64; $i++) {
        $part = $engine.Recognize([TimeSpan]::FromSeconds(50))
        if ($null -eq $part) {break}
        if ($part.Text) {$phrases.Add($part.Text.Trim())}
    }
    [Console]::WriteLine((ConvertTo-Json -InputObject $phrases.ToArray() -Compress))
} catch {
    exit 1
} finally {
    if ($engine) {$engine.Dispose()}
    if ($audio) {$audio.Dispose()}
}
