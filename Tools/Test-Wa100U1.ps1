param(
    [Parameter(Mandatory = $true)][string]$Python,
    [string]$UnityEditor
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$pythonExe = (Resolve-Path -LiteralPath $Python).Path
$streamScript = Join-Path $root 'Sim/MuJoCo/u1_stream.py'
$logDir = Join-Path $root 'Logs/MuJoCo/U1'
$runtime = Join-Path $root 'Logs/MuJoCo/u1-runtime'
$originalPythonPath = $env:PYTHONPATH
if (Test-Path -LiteralPath $runtime) {
    $env:PYTHONPATH = if ($originalPythonPath) { $runtime + [IO.Path]::PathSeparator + $originalPythonPath } else { $runtime }
}
function Convert-Quaternion($vector) {
    return [Numerics.Quaternion]::new($vector[0], $vector[1], $vector[2], $vector[3])
}

$receiver = $null
$publisher = $null
try {
    & $pythonExe -B $streamScript --verify
    if ($LASTEXITCODE) { throw 'MuJoCo U1 fixture failed.' }
    $protocolPath = Join-Path $root 'Assets/Underwater/Editor/Wa100U1Protocol.cs'
    $mapPath = Join-Path $root 'Sim/MuJoCo/u1_joint_map.json'
    if (-not ('UnderwaterBaseline.Wa100U1Frame' -as [type])) { Add-Type -Path $protocolPath }
    $map = [UnderwaterBaseline.Wa100U1JointMap]::Load($mapPath)
    $full = [UnderwaterBaseline.Wa100U1Frame]::Decode([IO.File]::ReadAllBytes((Join-Path $logDir 'full_frame.json')))
    $scene = Get-Content -Raw -LiteralPath (Join-Path $logDir 'unity_scene_anchors.json') | ConvertFrom-Json

    $handResults = foreach ($hand in $scene.hands) {
        Write-Output ("Managed rotation using authored anchors | mapper {0}" -f $hand.mapper_file_id) | Out-Host
        Write-Output 'MuJoCo joint          Unity joint           MuJoCo deg    Unity target    Managed readback     Error deg' | Out-Host
        $results = for ($i = 0; $i -lt $map.Mapped.Length; $i++) {
            $entry = $map.Mapped[$i]
            $anchors = $hand.joints.($entry.Unity)
            $parent = Convert-Quaternion $anchors.parent_anchor_xyzw
            $child = Convert-Quaternion $anchors.child_anchor_xyzw
            $saved = Convert-Quaternion $anchors.saved_rest_xyzw
            $rest = [UnderwaterBaseline.Wa100U1Rotation]::Rest($parent, $child)
            $delta = [Numerics.Quaternion]::Multiply([Numerics.Quaternion]::Inverse($saved), $rest)
            $vector = [Numerics.Vector3]::new($delta.X, $delta.Y, $delta.Z)
            $restError = 2 * [Math]::Atan2($vector.Length(), [Math]::Abs($delta.W)) * 180 / [Math]::PI
            $expected = $map.UnityDegrees($full, $i)
            $applied = [UnderwaterBaseline.Wa100U1Rotation]::Apply($rest, $child, $expected)
            $actual = [UnderwaterBaseline.Wa100U1Rotation]::ReadDegrees($rest, $child, $applied)
            $errorDeg = [Math]::Abs($actual - $expected)
            $mujocoDeg = $full.QposRad[$i] * 180 / [Math]::PI
            ('{0,-21} {1,-20} {2,12:F6} {3,15:F6} {4,19:F6} {5,13:F8}' -f `
                $entry.Mujoco, $entry.Unity, $mujocoDeg, $expected, $actual, $errorDeg) | Out-Host
            [ordered]@{mujoco_joint=$entry.Mujoco; unity_joint=$entry.Unity; mujoco_rad=$full.QposRad[$i];
                       mujoco_deg=$mujocoDeg; expected_unity_deg=$expected; managed_unity_deg=$actual;
                       error_deg=$errorDeg; rest_vs_authored_deg=$restError}
        }
        $maxError = ($results | ForEach-Object { $_.error_deg } | Measure-Object -Maximum).Maximum
        $maxRestError = ($results | ForEach-Object { $_.rest_vs_authored_deg } | Measure-Object -Maximum).Maximum
        if ($maxError -ge .1 -or $maxRestError -ge .1) { throw 'U1 angle or authored neutral check failed.' }
        [ordered]@{mapper_file_id=$hand.mapper_file_id; pitch_status='unmapped';
                   max_error_deg=$maxError; max_rest_vs_authored_deg=$maxRestError; joints=@($results)}
    }

    $receiver = [UnderwaterBaseline.Wa100U1Receiver]::new(0)
    $publisher = Start-Process -FilePath $pythonExe -ArgumentList @('-B', ('"{0}"' -f $streamScript), '--port',
        $receiver.LocalPort, '--steps', '1000') -WorkingDirectory $root -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $logDir 'sender.log') -RedirectStandardError (Join-Path $logDir 'sender_error.log')
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $frames = 0
    $maxRad = 0.0
    while ($watch.Elapsed.TotalSeconds -lt 12) {
        if ($receiver.Poll()) {
            $received = $receiver.Latest
            if ($received.Step % 20 -ne 0) { throw 'Unexpected U1 publish cadence.' }
            foreach ($angle in $received.QposRad) { $maxRad = [Math]::Max($maxRad, [Math]::Abs($angle)) }
            $frames++
            if ($received.Step -eq 1000) { break }
        }
        if ($publisher.HasExited -and $publisher.ExitCode -ne 0) { throw 'MuJoCo sender failed. See sender_error.log.' }
        Start-Sleep -Milliseconds 4
    }
    if ($frames -lt 2 -or $receiver.Latest.Step -ne 1000 -or $maxRad -lt 0.1 -or $receiver.Rejected) {
        throw "U1 loopback failed. Updates=$frames, last step=$($receiver.Latest.Step), max angle=$maxRad rad, rejected=$($receiver.Rejected). See sender.log and sender_error.log."
    }
    [ordered]@{status='pass'; source='managed_rotation_from_unity_scene_yaml'; unity_editor_exercised=$false;
               scene_absolute_path=$scene.scene_absolute_path; scene_sha256=$scene.scene_sha256;
               max_error_deg=($handResults | ForEach-Object { $_.max_error_deg } | Measure-Object -Maximum).Maximum;
               transport=[ordered]@{status='pass'; observed_updates=$frames; last_step=$receiver.Latest.Step;
                                    sim_time_s=$receiver.Latest.SimTimeSeconds; max_angle_rad=$maxRad};
               hands=@($handResults)} | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath (Join-Path $logDir 'managed_report.json') -Encoding UTF8
    Write-Output "U1 managed angle and loopback checks PASS. Evidence in $logDir."

    if ($UnityEditor) {
        if (Test-Path -LiteralPath (Join-Path $root 'Temp/UnityLockfile')) { throw 'Close the existing Unity editor before running the batch check.' }
        $editor = (Resolve-Path -LiteralPath $UnityEditor).Path
        $unityLog = Join-Path $logDir 'unity_batch.log'
        $arguments = @('-batchmode', '-nographics', '-quit', '-projectPath', ('"{0}"' -f $root),
            '-executeMethod', 'UnderwaterBaseline.Wa100U1Display.VerifyFull', '-logFile', ('"{0}"' -f $unityLog))
        $process = Start-Process -FilePath $editor -ArgumentList $arguments -WorkingDirectory $root -WindowStyle Hidden -PassThru
        if (-not $process.WaitForExit(180000)) {
            Stop-Process -Id $process.Id
            throw "Unity verification timed out. See $unityLog."
        }
        $completed = $process.ExitCode -eq 0 -and (Select-String -LiteralPath $unityLog -Pattern 'U1_UNITY_FULL_PASS' -Quiet)
        $noLicense = !$completed -and (Select-String -LiteralPath $unityLog -SimpleMatch -Pattern 'No valid Unity Editor license found' -Quiet)
        $status = if ($completed) { 'pass' } elseif ($noLicense) { 'blocked' } else { 'fail' }
        [ordered]@{status=$status; unity_editor_exercised=$completed; exit_code=$process.ExitCode;
                   reason=if ($noLicense) { 'No valid Unity Editor license found' } else { $null }} |
            ConvertTo-Json | Set-Content -LiteralPath (Join-Path $logDir 'unity_batch_status.json') -Encoding UTF8
        if (!$completed) {
            throw "Unity did not complete the native angle verification. See $unityLog."
        }
        Write-Output "U1 native Unity angle check PASS. See $unityLog."
    }
}
finally {
    if ($publisher -and -not $publisher.HasExited) { Stop-Process -Id $publisher.Id }
    if ($receiver) { $receiver.Dispose() }
    $env:PYTHONPATH = $originalPythonPath
}
