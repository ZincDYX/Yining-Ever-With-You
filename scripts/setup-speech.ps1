# Installs the optional local Mandarin engine in the Agent environment.
[CmdletBinding()]
param([string]$Archive)
$ErrorActionPreference = 'Stop'
if ($Archive) { $Archive = (Resolve-Path -LiteralPath $Archive).Path }
Set-Location (Split-Path $PSScriptRoot)
$python = '.venv/Scripts/python.exe'
if (!(Test-Path -LiteralPath $python)) { throw 'Run scripts/setup.ps1 first.' }
$name = 'kokoro-multi-lang-v1_1'
$hash = 'b78e1ac42b852e839cceaafbe88f66806bf5860992d1d7b9a3f2ad1198427aed'
$root = (New-Item -ItemType Directory -Force -Path 'runtime/voices').FullName
$destination = Join-Path $root $name
if (!(Test-Path -LiteralPath "$destination/model.onnx")) {
    if (!$Archive) {
        $Archive = "$root/$name.tar.bz2"
        $url = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/$name.tar.bz2"
        & curl.exe --fail --location --retry 3 --continue-at - --output $Archive $url
        if ($LASTEXITCODE) { throw 'Model download interrupted. Re-run to resume.' }
    }
    if ((Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash -ne $hash) {
        throw 'Voice archive checksum mismatch. Check the archive before retrying.'
    }
    $stage = New-Item -ItemType Directory -Path (Join-Path $root ([guid]::NewGuid().ToString('N')))
    & tar.exe -xjf $Archive -C $stage.FullName
    if ($LASTEXITCODE) { throw 'Could not extract voice archive.' }
    if (Test-Path -LiteralPath $destination) { throw 'Voice folder is incomplete. Back it up and retry.' }
    Move-Item -LiteralPath (Join-Path $stage.FullName $name) -Destination $destination
    Remove-Item -LiteralPath $stage.FullName
}
& $python -m pip install --disable-pip-version-check 'sherpa-onnx==2.0.4' 'opencc-python-reimplemented==0.1.7' 'numpy>=1.26,<3'
if ($LASTEXITCODE) { throw 'Could not install the CPU voice dependencies.' }
& $python -c "import sys; sys.path.insert(0,'agent/src'); from yining_agent.speech import engine; tts,_=engine(); assert tts.sample_rate == 24000"
if ($LASTEXITCODE) { throw 'Could not load the local voice.' }
Write-Output 'Kokoro Mandarin is ready. Restart the Agent to use the local voice.'
