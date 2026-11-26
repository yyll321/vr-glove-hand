[CmdletBinding()]
param(
    [string]$ScenePath,
    [string]$BackupPath,
    [string]$EvidencePath,
    [string]$Python = 'python',
    [switch]$Apply
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
# The verifier returns 1 for the known pre-patch Unity mismatch.
$PSNativeCommandUseErrorActionPreference = $false

$root = Split-Path -Parent $PSScriptRoot
$officialPath = Join-Path $root 'Assets/Underwater/Scenes/UnderwaterRadarSurveyEditable.unity'
if (!$ScenePath) { $ScenePath = $officialPath }
$scene = (Resolve-Path -LiteralPath $ScenePath).ProviderPath
$official = $scene -eq (Resolve-Path -LiteralPath $officialPath).ProviderPath
$source = if ($official) { 'official' } else { 'temp_copy' }
if (!$BackupPath) {
    $backupRoot = if ($official) { $root } else { Split-Path -Parent $scene }
    $BackupPath = Join-Path $backupRoot 'Logs/MuJoCo/WA100-limit-before.unity.bak'
}
if (!$EvidencePath) { $EvidencePath = Join-Path $root "Sim/MuJoCo/unity_limit_$source.json" }
$backup = [IO.Path]::GetFullPath($BackupPath)
$evidence = [IO.Path]::GetFullPath($EvidencePath)
$verify = Join-Path $root 'Sim/MuJoCo/verify_wa100.py'
if (@($scene, $backup, $evidence | Select-Object -Unique).Count -ne 3) {
    throw 'Scene, backup and evidence must use distinct paths.'
}

$bytes = [IO.File]::ReadAllBytes($scene)
$hasBom = $bytes.Length -ge 3 -and $bytes[0] -eq 0xef -and $bytes[1] -eq 0xbb -and $bytes[2] -eq 0xbf
$utf8 = [Text.UTF8Encoding]::new($hasBom, $true)
$offset = if ($hasBom) { 3 } else { 0 }
$text = $utf8.GetString($bytes, $offset, $bytes.Length - $offset)
$guidLine = Get-Content -LiteralPath (Join-Path $root 'Assets/Runtime/Scripts/Wa100UdexRealArticulationMapper.cs.meta') |
    Where-Object { $_ -match '^guid: [a-f0-9]+$' }
$mapperGuid = $guidLine.Substring(6)
$headers = [regex]::Matches($text, '(?m)^--- !u!(\d+) &(-?\d+)[^\r\n]*\r?\n')
$docs = @{}
for ($i = 0; $i -lt $headers.Count; $i++) {
    $header = $headers[$i]
    $start = $header.Index + $header.Length
    $end = if ($i + 1 -lt $headers.Count) { $headers[$i + 1].Index } else { $text.Length }
    $id = $header.Groups[2].Value
    if ($docs.ContainsKey($id)) { throw "Duplicate Unity fileID $id" }
    $docs[$id] = [pscustomobject]@{
        Id = $id
        Class = $header.Groups[1].Value
        Start = $start
        Text = $text.Substring($start, $end - $start)
    }
}
$mappers = @($docs.Values | Where-Object { $_.Class -eq '114' -and $_.Text.Contains("guid: $mapperGuid,") } |
    Sort-Object Start)
if ($mappers.Count -ne 2) { throw "Expected 2 WA100 mappers, found $($mappers.Count)." }

function Get-RequiredMatch([string]$Body, [string]$Pattern, [string]$Label) {
    $hits = [regex]::Matches($Body, $Pattern)
    if ($hits.Count -ne 1) { throw "Expected 1 $Label, found $($hits.Count)." }
    return $hits[0]
}

function Get-LimitEdits([string]$Body, [int]$Start, [string]$Lower, [string]$Upper, [int]$Indent) {
    $padding = ' ' * $Indent
    $targets = [ordered]@{ $Lower = '-89.95438'; $Upper = '0' }
    foreach ($field in $targets.Keys) {
        $found = Get-RequiredMatch $Body "(?m)^$padding$($field): (?<value>-?\d+(?:\.\d+)?)(?=\r?$)" $field
        $number = $found.Groups['value']
        [pscustomobject]@{
            Index = $Start + $number.Index
            Old = $number.Value
            New = $targets[$field]
        }
    }
}

$articulationIds = [Collections.Generic.HashSet[string]]::new()
$edits = @(foreach ($mapper in $mappers) {
    $row = Get-RequiredMatch $mapper.Text '(?ms)^  - JointName: (?<name>Thumb_J1_Yaw)\r?\n.*?(?=^  - JointName:|\z)' "Thumb_J1_Yaw in mapper $($mapper.Id)"
    Write-Host "Matched joint $($row.Groups['name'].Value) in mapper $($mapper.Id)."
    $null = Get-RequiredMatch $row.Value '(?m)^    LinkName: Thumb_L1\r?$' 'Thumb_L1 link'
    $null = Get-RequiredMatch $row.Value '(?m)^    Axis: 0\r?$' 'Thumb_J1_Yaw X axis'
    $id = (Get-RequiredMatch $row.Value '(?m)^    Joint: \{fileID: (-?\d+)\}\r?$' 'ArticulationBody reference').Groups[1].Value
    if (!$articulationIds.Add($id) -or !$docs.ContainsKey($id) -or $docs[$id].Class -ne '171741748') {
        throw "Invalid or shared Thumb_J1_Yaw ArticulationBody $id."
    }
    $articulation = $docs[$id]
    $null = Get-RequiredMatch $articulation.Text '(?m)^  m_ArticulationJointType: 2\r?$' 'revolute joint'
    $xDrive = Get-RequiredMatch $articulation.Text '(?ms)^  m_XDrive:\r?\n.*?(?=^  m_YDrive:)' 'X drive'
    $mapperEdits = @(Get-LimitEdits $row.Value ($mapper.Start + $row.Index) 'LowerLimitDegrees' 'UpperLimitDegrees' 4)
    $driveEdits = @(Get-LimitEdits $xDrive.Value ($articulation.Start + $xDrive.Index) 'lowerLimit' 'upperLimit' 4)
    foreach ($setting in @($mapperEdits, $driveEdits)) {
        $old = $setting.Old -join ', '
        $new = $setting.New -join ', '
        if ($old -notin @('-45, 45', $new)) { throw "Unexpected limits [$old] for Thumb_J1_Yaw." }
    }
    Write-Host "  ArticulationBody $id mapper [$($mapperEdits.Old -join ', ')] -> [-89.95438, 0] deg"
    Write-Host "  ArticulationBody $id xDrive [$($driveEdits.Old -join ', ')] -> [-89.95438, 0] deg"
    $mapperEdits
    $driveEdits
})
$changes = @($edits | Where-Object { $_.Old -ne $_.New })
if ($changes.Count -ne 0 -and $changes.Count -ne 8) { throw 'Partially patched scene. Expected all 8 fields or none.' }
if (!$Apply) {
    Write-Host "Dry-run. $($changes.Count) fields would change in $scene."
    return
}
if (!$changes.Count) {
    Write-Host "Both Thumb_J1_Yaw limits are already applied."
    return
}
if ((Test-Path -LiteralPath $backup) -or (Test-Path -LiteralPath $evidence)) {
    throw 'Backup or evidence already exists. Preserve it and select another path for a new application.'
}
if ([IO.Path]::GetPathRoot($backup) -ne [IO.Path]::GetPathRoot($scene)) {
    throw 'Backup staging and the scene must be on the same volume.'
}

function Read-Verification {
    $reportPath = [IO.Path]::GetTempFileName()
    try {
        & $Python -B $verify --scene $scene --scene-source $source --report $reportPath --skip-render | Out-Host
        if ($LASTEXITCODE -notin @(0, 1)) { throw "Verifier exited with $LASTEXITCODE." }
        $report = Get-Content -LiteralPath $reportPath -Raw | ConvertFrom-Json
        if ($report.scene_source -ne $source -or $report.scene_absolute_path -ne $scene -or
            $report.scene_sha256 -ne (Get-FileHash -LiteralPath $scene -Algorithm SHA256).Hash) {
            throw 'Verifier scene provenance does not match the file being patched.'
        }
        $alignment = $report.checks.unity_pose_alignment
        if (@($alignment.hands).Count -ne 2 -or $null -eq $alignment.full.max_orientation_error_deg) {
            throw 'Both hands must have a measurable full-pose result.'
        }
        [pscustomobject]@{
            scene_source = $report.scene_source
            scene_absolute_path = $report.scene_absolute_path
            scene_sha256 = $report.scene_sha256
            full = $alignment.full
            unity_pose_alignment_status = $alignment.status
            hands = @($alignment.hands | ForEach-Object {
                [pscustomobject]@{ mapper_file_id = $_.mapper_file_id; full = $_.poses.full }
            })
        }
    }
    finally {
        Remove-Item -LiteralPath $reportPath
    }
}

$before = Read-Verification
if ($before.full.status -ne 'fail' -or [math]::Abs($before.full.max_orientation_error_deg - 30.0) -gt 0.001) {
    throw "Expected 30.0 deg baseline mismatch, got $($before.full.max_orientation_error_deg) deg."
}
$candidate = $text
foreach ($edit in $changes | Sort-Object Index -Descending) {
    $candidate = $candidate.Remove($edit.Index, $edit.Old.Length).Insert($edit.Index, $edit.New)
}
$backupDirectory = Split-Path -Parent $backup
[IO.Directory]::CreateDirectory($backupDirectory) | Out-Null
$staging = Join-Path $backupDirectory ([guid]::NewGuid().ToString() + '.tmp')
$sha = [Security.Cryptography.SHA256]::Create()
try { $originalHash = [BitConverter]::ToString($sha.ComputeHash($bytes)).Replace('-', '') }
finally { $sha.Dispose() }
if ($originalHash -ne $before.scene_sha256) { throw 'Scene changed during dry-run.' }
$stream = [IO.File]::Open($backup, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
try { $stream.Write($bytes, 0, $bytes.Length) }
finally { $stream.Dispose() }
if ((Get-FileHash -LiteralPath $backup -Algorithm SHA256).Hash -ne $originalHash) {
    throw 'Backup failed its SHA256 check.'
}
Write-Host "Backup verified at $backup."
$replacementHash = $null
try {
    [IO.File]::WriteAllText($staging, $candidate, $utf8)
    $candidateHash = (Get-FileHash -LiteralPath $staging -Algorithm SHA256).Hash
    if ((Get-FileHash -LiteralPath $scene -Algorithm SHA256).Hash -ne $originalHash) {
        throw 'Scene changed before replacement.'
    }
    [IO.File]::Replace($staging, $scene, [NullString]::Value)
    $replacementHash = $candidateHash
    $after = Read-Verification
    $passed = $after.full.status -eq 'pass' -and $after.full.max_orientation_error_deg -le 0.05
    $summary = [ordered]@{
        status = if ($passed) { 'pass' } else { 'fail' }
        scene_source = $source
        backup_sha256 = $originalHash.ToLowerInvariant()
        before = $before
        after = $after
    }
    [IO.Directory]::CreateDirectory((Split-Path -Parent $evidence)) | Out-Null
    [IO.File]::WriteAllText($evidence, ($summary | ConvertTo-Json -Depth 15) + [Environment]::NewLine,
        [Text.UTF8Encoding]::new($false))
    if (!$passed) { throw "Full pose gate failed at $($after.full.max_orientation_error_deg) deg. Details in $evidence." }
    Write-Host "Verified $source full pose $($before.full.max_orientation_error_deg) -> $($after.full.max_orientation_error_deg) deg."
}
catch {
    if ($replacementHash -and (Get-FileHash -LiteralPath $scene -Algorithm SHA256).Hash -eq $replacementHash) {
        [IO.File]::Copy($backup, $staging, $true)
        [IO.File]::Replace($staging, $scene, [NullString]::Value)
        Write-Warning 'Restored the original scene from the verified backup.'
    }
    throw
}
finally {
    if (Test-Path -LiteralPath $staging) { Remove-Item -LiteralPath $staging }
}
