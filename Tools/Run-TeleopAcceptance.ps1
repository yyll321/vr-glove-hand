param(
    [ValidatePattern('^[a-zA-Z0-9_-]+$')][string]$Phase = 'after',
    [switch]$ApplySceneFixes,
    [string]$UnityEditor,
    [ValidateRange(10,3600)][int]$TimeoutSeconds = 240
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Resolve-LocalEditor.ps1')
$UnityEditor = Resolve-UnderwaterEditor -UnityEditor $UnityEditor -AllowInternational
$teleopProject = Split-Path -Parent $PSScriptRoot
$teleopFolder = Join-Path $teleopProject ('Logs\TeleopAcceptance\' + $Phase)
New-Item -ItemType Directory -Path $teleopFolder -Force | Out-Null
$teleopReport = Join-Path $teleopFolder 'results.json'
$teleopLog = Join-Path $teleopFolder 'editor.log'
$teleopMethod = if ($ApplySceneFixes) { 'UnderwaterBaseline.Editor.UnderwaterTeleopAcceptanceUpgrade.ApplyAndRunBatch' } else { 'UnderwaterBaseline.Editor.UnderwaterTeleopAcceptanceChecks.RunBatch' }
$teleopStarted = Get-Date
$teleopArgs = @('-batchmode','-nographics','-projectPath',('"' + $teleopProject + '"'),'-executeMethod',$teleopMethod,'-acceptancePhase',$Phase,'-logFile',('"' + $teleopLog + '"'))
$teleopChild = Start-Process -FilePath $UnityEditor -ArgumentList $teleopArgs -WindowStyle Hidden -PassThru
Write-Output ('Task 1 headless Unity PID: ' + $teleopChild.Id)
$teleopResultAt = $null
try {
    while (-not $teleopChild.WaitForExit(1000)) {
        if ((Test-Path -LiteralPath $teleopReport) -and (Get-Item -LiteralPath $teleopReport).LastWriteTime -gt $teleopStarted) {
            if ($null -eq $teleopResultAt) { $teleopResultAt = Get-Date }
            if (((Get-Date) - $teleopResultAt).TotalSeconds -gt 15) {
                # Stop only the exact child started above. Unity can finish its
                # report and shutdown yet remain held by a provider/network thread.
                Stop-Process -Id $teleopChild.Id -ErrorAction SilentlyContinue
                Write-Output 'Report saved; stopped owned headless process after shutdown grace period.'
                break
            }
        }
        if (((Get-Date) - $teleopStarted).TotalSeconds -gt $TimeoutSeconds) { throw ('Headless test timed out. See ' + $teleopLog) }
    }
    if (-not (Test-Path -LiteralPath $teleopReport) -or (Get-Item -LiteralPath $teleopReport).LastWriteTime -lt $teleopStarted) {
        throw ('No new test report. See ' + $teleopLog)
    }
    $teleopResult = Get-Content -LiteralPath $teleopReport -Raw | ConvertFrom-Json
    Write-Output ('Checks: ' + $teleopResult.checks.Count + ' passed / ' + $teleopResult.failures.Count + ' failed')
    $teleopResult.failures | ForEach-Object { Write-Output $_ }
    Write-Output $teleopReport
    if (-not $teleopResult.passed) { exit 1 }
}
finally {
    if (-not $teleopChild.HasExited) { Stop-Process -Id $teleopChild.Id -ErrorAction SilentlyContinue }
    $teleopChild.Dispose()
}
