#Requires -Version 7.0
# Decode every offline MuJoCo frame with the project's real Unity editor protocol.
param([Parameter(Mandatory)][string]$Folder)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$editor = Join-Path $projectRoot 'Assets/Underwater/Editor'
$frames = Join-Path (Resolve-Path -LiteralPath $Folder).Path 'frames.jsonl'
$scene = Get-Content -LiteralPath (Join-Path $Folder 'anchors.json') -Raw | ConvertFrom-Json
$sceneFile = Join-Path $projectRoot 'Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity'
if ($scene.hands.Count -ne 2 -or (Get-FileHash -LiteralPath $sceneFile).Hash -ne $scene.scene_sha256) {
    throw 'Scene changed or hand anchors missing. Export the frames again.'
}
if (-not ('UnderwaterBaseline.Wa100U1Frame' -as [type])) {
    Add-Type -Path @((Join-Path $editor 'Wa100U1Protocol.cs'), (Join-Path $editor 'Wa100U3State.cs'))
}
$mapping = [UnderwaterBaseline.Wa100U1JointMap]::Load((Join-Path $projectRoot 'Sim/MuJoCo/u1_joint_map.json'))
function ConvertTo-Wa100Quaternion($xyzw) {
    if ($xyzw.Count -ne 4) { throw 'Expected a quaternion.' }
    return [Numerics.Quaternion]::new($xyzw[0], $xyzw[1], $xyzw[2], $xyzw[3])
}
$joints = foreach ($hand in $scene.hands) {
    for ($i = 0; $i -lt $mapping.Mapped.Length; $i++) {
        $anchor = $hand.joints.($mapping.Mapped[$i].Unity)
        $child = ConvertTo-Wa100Quaternion $anchor.child_anchor_xyzw
        $parent = ConvertTo-Wa100Quaternion $anchor.parent_anchor_xyzw
        $rest = [UnderwaterBaseline.Wa100U1Rotation]::Rest($parent, $child)
        $saved = ConvertTo-Wa100Quaternion $anchor.saved_rest_xyzw
        $delta = [Numerics.Quaternion]::Multiply([Numerics.Quaternion]::Inverse($saved), $rest)
        $xyz = [Numerics.Vector3]::new($delta.X, $delta.Y, $delta.Z)
        if (2 * [Math]::Atan2($xyz.Length(), [Math]::Abs($delta.W)) * 180 / [Math]::PI -ge .1) {
            throw 'Mismatch with the authored rest rotation.'
        }
        [PSCustomObject]@{Index=$i; Child=$child; Rest=$rest}
    }
}
$count = 0
$maxError = 0.0
foreach ($line in [IO.File]::ReadLines($frames)) {
    $frame = [UnderwaterBaseline.Wa100U1Frame]::Decode([Text.Encoding]::UTF8.GetBytes($line))
    $count++
    if ($frame.Run -ne 1 -or $frame.Step -ne $count * 20) { throw 'Unexpected U1 run, order or cadence.' }
    foreach ($joint in $joints) {
        $expected = $mapping.UnityDegrees($frame, $joint.Index)
        $rotation = [UnderwaterBaseline.Wa100U1Rotation]::Apply($joint.Rest, $joint.Child, $expected)
        $readback = [UnderwaterBaseline.Wa100U1Rotation]::ReadDegrees($joint.Rest, $joint.Child, $rotation)
        $maxError = [Math]::Max($maxError, [Math]::Abs($expected - $readback))
    }
}
if ($count -eq 0 -or -not [double]::IsFinite($maxError) -or $maxError -ge .1) { throw 'U1 readback failed.' }
[PSCustomObject]@{Source='Unity U1 C# offline'; Frames=$count; Hands=$scene.hands.Count;
                  JointChecks=$count*$joints.Count; MaxErrorDegrees=$maxError}
