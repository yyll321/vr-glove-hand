param(
    [string]$UnityEditor,
    [Parameter(Mandatory = $true)][string]$Python,
    [switch]$TransportOnly
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$pythonExe = (Resolve-Path -LiteralPath $Python).Path
$logs = Join-Path $root 'Logs/B1'
$script = Join-Path $PSScriptRoot 'loopback.py'
if (-not $TransportOnly) {
    if (-not $UnityEditor) { throw 'Supply -UnityEditor or use -TransportOnly for the C# sender fixture.' }
    $unity = (Resolve-Path -LiteralPath $UnityEditor).Path
    if (Test-Path -LiteralPath (Join-Path $root 'Temp/UnityLockfile')) {
        throw 'The Unity project is already open. The batch check needs its own Editor instance.'
    }
}
New-Item -ItemType Directory -Path $logs -Force | Out-Null
$envBefore = $env:PYTHONPATH
$runtime = Join-Path $logs 'runtime'
if (Test-Path -LiteralPath $runtime) {
    $env:PYTHONPATH = if ($envBefore) { $runtime + [IO.Path]::PathSeparator + $envBefore } else { $runtime }
}
$server = $null
try {
    $serverLog = Join-Path $logs 'receiver_process.log'
    $serverError = Join-Path $logs 'receiver_process_error.log'
    $server = Start-Process -FilePath $pythonExe -ArgumentList @('-B', ('"{0}"' -f $script), 'serve') `
        -WorkingDirectory $root -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $serverLog -RedirectStandardError $serverError
    $ready = $false
    for ($attempt = 0; $attempt -lt 80; $attempt++) {
        if ($server.HasExited) { throw "Loopback receiver exited. See $serverError." }
        if (Select-String -LiteralPath $serverLog -Pattern 'B1_LOOPBACK_LISTENING' -Quiet) {
            $ready = $true
            break
        }
        Start-Sleep -Milliseconds 100
    }
    if (-not $ready) { throw "Loopback receiver did not bind. See $serverError." }

    $sender = 'unity'
    if ($TransportOnly) {
        $clientCode = Join-Path $root 'Assets/Underwater/Editor/B1DryRunClient.cs'
        Add-Type -Path $clientCode
        [UnderwaterBaseline.B1DryRunClient]::RunChecks((Join-Path $logs 'transport_fixture.jsonl'), [single]8.0, $false)
        $sender = 'transport'
    } else {
        $unityLog = Join-Path $logs 'unity_batch.log'
        $arguments = @('-batchmode', '-nographics', '-quit', '-projectPath', ('"{0}"' -f $root),
                       '-executeMethod', 'UnderwaterBaseline.B1RosbridgeDryRunCheck.Run',
                       '-logFile', ('"{0}"' -f $unityLog))
        $editorProcess = Start-Process -FilePath $unity -ArgumentList $arguments -WorkingDirectory $root `
            -WindowStyle Hidden -PassThru
        if (-not $editorProcess.WaitForExit(180000)) {
            Stop-Process -Id $editorProcess.Id
            throw "Unity batch verification timed out. See $unityLog."
        }
        if ($editorProcess.ExitCode -ne 0 -or -not (Select-String -LiteralPath $unityLog -Pattern 'B1_LOOPBACK_UNITY_PASS' -Quiet)) {
            throw "Unity did not complete the loopback test. See $unityLog."
        }
    }
    & $pythonExe -B $script verify --sender $sender
    if ($LASTEXITCODE -ne 0) { throw "Loopback verification failed. See $(Join-Path $logs 'report.json')." }
}
finally {
    if ($server -and -not $server.HasExited) { Stop-Process -Id $server.Id }
    $env:PYTHONPATH = $envBefore
}
