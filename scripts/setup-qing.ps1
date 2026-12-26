# Qing uses an isolated environment. The chat launcher and microphone keep their own dependencies.
[CmdletBinding()]
param([switch]$Cpu, [string]$Python = ".venv/Scripts/python.exe")
$ErrorActionPreference = "Stop"
$saved = @{}
foreach ($name in @('TEMP', 'TMP', 'PYTHONUTF8', 'PIP_DISABLE_PIP_VERSION_CHECK', 'PIP_NO_CACHE_DIR')) {
    $saved[$name] = [Environment]::GetEnvironmentVariable($name)
}
Push-Location (Split-Path $PSScriptRoot)
try {
    $env:PYTHONUTF8 = "1"
    if (!(Test-Path -LiteralPath $Python)) { throw "Run scripts/setup.ps1 first." }
    $environment = "runtime/qing-env"
    $exe = "$environment/Scripts/python.exe"
    if (!(Test-Path -LiteralPath $exe)) {
        & $Python -m venv $environment
        if ($LASTEXITCODE) { throw "Unable to create Qing environment." }
    }
    & $exe -c "import sys; assert (3,10) <= sys.version_info[:2] <= (3,13) and sys.maxsize>2**32"
    if ($LASTEXITCODE) { throw "Use 64-bit Python 3.10-3.13." }
    $engine = "cpu"
    if (!$Cpu -and (Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue)) {
        $gpu = if ($env:CUDA_VISIBLE_DEVICES) { $env:CUDA_VISIBLE_DEVICES.Split(',')[0] } else { '0' }
        $cap = & nvidia-smi.exe -i $gpu --query-gpu=compute_cap --format=csv,noheader,nounits 2>$null
        if ($LASTEXITCODE -eq 0 -and $cap -and [int]($cap.Split('.')[0]) -ge 8) { $engine = "cu128" }
    }
    Write-Output "QING $engine"
    Write-Output "Installing local Qing voice ($engine). Model weights are about 4.54 GB."
    $env:PIP_DISABLE_PIP_VERSION_CHECK = "1"
    $env:PIP_NO_CACHE_DIR = "1"
    $env:TEMP = (New-Item -ItemType Directory -Path 'runtime/qing-tmp' -Force).FullName
    $env:TMP = $env:TEMP
    & $exe -m pip install --upgrade "pip>=24.3,<27" "setuptools<81" wheel
    if ($LASTEXITCODE) { throw "Python packaging tools unavailable." }
    & $exe -m pip install "torch==2.7.1+$engine" "torchaudio==2.7.1+$engine" --index-url "https://download.pytorch.org/whl/$engine"
    if ($LASTEXITCODE) { throw "PyTorch install failed. Retry with -Cpu if CUDA is unavailable." }
    Write-Output "QING packages"
    & $exe -m pip install -r scripts/requirements-qing.txt
    if ($LASTEXITCODE) { throw "Qing voice dependencies failed." }
    & $exe -m pip check
    if ($LASTEXITCODE) { throw "Qing dependency check failed." }
    Write-Output "QING weights"
    & $exe scripts/install_qing.py
    if ($LASTEXITCODE) { throw "Check the model files or connection. Run setup-qing.ps1 again to resume." }
    Write-Output "QING load"
    Write-Output "Qing is ready. Open the launcher to listen."
} finally {
    Pop-Location
    foreach ($name in $saved.Keys) {
        [Environment]::SetEnvironmentVariable($name, $saved[$name])
    }
}
