param([string]$Adb, [string]$Python, [string]$Serial)
$ErrorActionPreference = 'Stop'
$traceProject=Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'Resolve-LocalEditor.ps1')
$traceAdb = $Adb
if (!$traceAdb) {
    $pdcAdb = Join-Path $env:APPDATA 'PICO_Developer_Center_Downloads/global/adb/platform-tools/adb.exe'
    if (Test-Path -LiteralPath $pdcAdb) { $traceAdb = $pdcAdb }
}
if (!$traceAdb) {
    $traceAdb = Join-Path (Split-Path -Parent (Resolve-UnderwaterEditor -AllowInternational)) 'Data/PlaybackEngines/AndroidPlayer/SDK/platform-tools/adb.exe'
}
if (!(Test-Path -LiteralPath $traceAdb -PathType Leaf)) { throw 'Install Android platform-tools or pass -Adb.' }
$tracePython = $Python
if (!$tracePython) { $tracePython = $env:UNDERWATER_PYTHON }
if (!$tracePython -and (Test-Path -LiteralPath 'F:/UserData/softwaredownload/conda/python.exe')) {
    $tracePython = 'F:/UserData/softwaredownload/conda/python.exe'
}
if (!$tracePython) { $tracePython = (Get-Command python.exe -ErrorAction Stop).Source }
Set-Content (Join-Path $traceProject 'Logs/UnderwaterCommand.txt') 'previewcheck'
& (Join-Path $PSScriptRoot 'Run-UnderwaterResearchChecks.ps1') -Action Refresh
Start-Sleep -Seconds 6
& $tracePython (Join-Path $PSScriptRoot 'inspect_audio_sessions.py')
$adbArgs = @()
if ($Serial) { $adbArgs += @('-s', $Serial) }
$traceHeadset = & $traceAdb @adbArgs shell dumpsys audio
if ($LASTEXITCODE -ne 0) { throw 'ADB failed. Connect and authorize one headset or pass -Serial.' }
$traceHeadset | Set-Content (Join-Path $traceProject 'Logs/UnderwaterPresence/headset-audio-playing.txt')
$traceHeadset | Select-String -Pattern 'state:started|event:started|event:stopped' | Select-Object -Last 8
Get-Content 'C:/Program Files/Streaming Service/ps_server.log' -Tail 180 | Select-String -Pattern 'audio|Audio|sound|Sound' | Select-Object -Last 22
Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'Unity.exe|PICO Streaming Service.exe|ps_server.exe' } | Select-Object Name,ProcessId
