param([ValidateSet('Pico','Restore')][string]$Action='Pico')
$audioPython = $env:UNDERWATER_PYTHON
if (!$audioPython -and (Test-Path -LiteralPath 'F:/UserData/softwaredownload/conda/python.exe')) {
    $audioPython = 'F:/UserData/softwaredownload/conda/python.exe'
}
if (!$audioPython) {
    $audioPython = Get-Command python.exe -CommandType Application -All -ErrorAction SilentlyContinue |
        Where-Object Source -NotLike '*\WindowsApps\python.exe' | Select-Object -First 1 -ExpandProperty Source
}
if (!$audioPython) { throw 'Set UNDERWATER_PYTHON to the full python.exe path.' }
& $audioPython (Join-Path $PSScriptRoot 'select_preview_audio_route.py') $Action
if ($LASTEXITCODE -ne 0) { throw 'Audio route switch failed.' }
& $audioPython (Join-Path $PSScriptRoot 'inspect_audio_route.py')
