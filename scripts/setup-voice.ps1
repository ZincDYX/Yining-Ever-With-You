param([string]$Python, [switch]$Azure)
$ErrorActionPreference='Stop'
Set-Location (Split-Path $PSScriptRoot)
$services=@('asr')
if ($Azure) { $services+='tts' }
foreach ($name in $services) {
    $dir=".venv-$name"
    $exe="$dir/Scripts/python.exe"
    if (!(Test-Path $exe)) {
        if ($Python) { & $Python -m venv $dir }
        else { py -3.13 -m venv $dir }
        if ($LASTEXITCODE) {throw "Install Python 3.13 or provide -Python"}
    }
    & $exe -m pip install -r "scripts/requirements-$name.txt"
    if ($LASTEXITCODE) {throw "Failed to install $name"}
}
& .venv-asr/Scripts/python.exe scripts/install_mandarin.py
if ($LASTEXITCODE) {
    Write-Warning "Streaming model unavailable. Using Whisper base instead. Rerun setup-voice.ps1 to retry."
    if (Test-Path runtime/whisper-base/model.bin) { return }
    & .venv-asr/Scripts/python.exe -c "from faster_whisper import WhisperModel; WhisperModel('base',device='cpu',compute_type='int8')"
    if ($LASTEXITCODE) {throw 'Whisper model download failed'}
}
