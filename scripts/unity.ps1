param(
    [ValidateSet("import","prepare","test","playtest","build","open","probe")] [string]$Task="prepare",
    [string]$Editor=$env:UNITY_EDITOR
)
$ErrorActionPreference="Stop"
Set-Location (Split-Path $PSScriptRoot)
$project=(Resolve-Path "unity/Yining-Ever-With-You").Path
$run=(New-Item -ItemType Directory -Force runtime).FullName
if ($Task -eq "probe") {
    $env:PYTHONUTF8='1'
    & .venv/Scripts/python.exe evaluation/scripts/player.py
    if ($LASTEXITCODE) { throw "Player checks failed" }
    return
}
if (!$Editor) {
    $Editor="$env:ProgramFiles\Unity\Hub\Editor\6000.7.0f1\Editor\Unity.exe"
    $generated="$project/Assembly-CSharp.csproj"
    if (!(Test-Path $Editor) -and (Test-Path $generated)) {
        $found=Select-String -Path $generated -Pattern '<HintPath>(.*?6000\.7\.0f1[\\/]Editor)[\\/]Data[\\/]' | Select-Object -First 1
        if ($found) { $Editor=Join-Path $found.Matches[0].Groups[1].Value "Unity.exe" }
    }
}
if (!(Test-Path -LiteralPath $Editor)) {throw "Set UNITY_EDITOR to your 6000.7.0f1 Editor Unity.exe"}
if (Get-Process Unity -ErrorAction SilentlyContinue | Where-Object { $_.Path -like '*Editor\Unity.exe' }) {
    throw "Close the Unity Editor before running this command"
}
$argsList="-projectPath `"$project`" -force-d3d11 -job-worker-count 2"
$stamp=Join-Path $project "Library/YiningVrmImport-v1"
if ($Task -eq 'import' -or !(Test-Path -LiteralPath $stamp)) {
    $importLog="$run/import.log"
    $importArgs=$argsList+" -batchmode -nographics -logFile `"$importLog`" -executeMethod Yining.YiningCharacterSetup.EnsureImported -quit"
    $check=Start-Process -FilePath $Editor -ArgumentList $importArgs -WindowStyle Hidden -PassThru
    $check.WaitForExit()
    if ($check.ExitCode -ne 0 -or !(Select-String -SimpleMatch 'YINING_IMPORT ready' -Path $importLog -Quiet)) {
        throw "VRM import failed. Inspect $importLog and retry scripts/unity.ps1 import after checking packages"
    }
    New-Item -ItemType File -Force -Path $stamp | Out-Null
    Write-Output "Unity VRM import OK - $importLog"
    if ($Task -eq 'import') {return}
}
if ($Task -eq "open") {
    Start-Process -FilePath $Editor -ArgumentList $argsList
    return
}
$log="$run/$Task.log"
$argsList+=" -batchmode -nographics -logFile `"$log`""
switch ($Task) {
    "prepare" {$argsList+=" -executeMethod Yining.YiningBuild.Prepare -quit"}
    "build" {$argsList+=" -executeMethod Yining.YiningBuild.Windows -quit"}
    "test" {
        $xml="$run/edit-$([guid]::NewGuid().ToString('N')).xml"
        $argsList+=" -runTests -testPlatform EditMode -assemblyNames Yining.Editor.Tests -testResults `"$xml`""
    }
    "playtest" {
        $xml="$run/play-$([guid]::NewGuid().ToString('N')).xml"
        $argsList+=" -runTests -testPlatform PlayMode -assemblyNames Yining.Play.Tests -testResults `"$xml`""
    }
}
$p=Start-Process -FilePath $Editor -ArgumentList $argsList -WindowStyle Hidden -PassThru
$p.WaitForExit()
if ($p.ExitCode -ne 0) {throw "Unity failed $($p.ExitCode). See $log"}
if ($Task -in "test","playtest") {
    [xml]$report=Get-Content $xml -Raw
    if ($report.'test-run'.result -ne "Passed" -or [int]$report.'test-run'.passed -lt 1) {throw "Tests failed $xml"}
    $reportName=if ($Task -eq 'test') {'edit'} else {'play'}
    Copy-Item $xml "$run/$reportName.xml" -Force
    Write-Output "$($report.'test-run'.passed) passed"
}
Write-Output "Unity $Task OK - $log"
