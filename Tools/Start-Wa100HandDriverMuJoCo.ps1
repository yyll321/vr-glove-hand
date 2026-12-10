param(
    [string]$Profile,
    [string]$Python,
    [int]$Port,
    [switch]$StandaloneLive,
    [switch]$ContinuousRetarget,
    [switch]$PinchTrial,
    [switch]$Replay,
    [string]$Capture,
    [int]$Take = 2,
    [switch]$Headless,
    [switch]$Admittance,
    [int]$ForwardPort,
    [double]$Duration,
    [string]$Report
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
if (!$Python) {
    $localPython = 'D:/软件/Miniconda3/python.exe'
    $Python = if (Test-Path -LiteralPath $localPython) {
        $localPython
    } else {
        (Get-Command python -ErrorAction Stop).Source
    }
}
if ($StandaloneLive -and ($Replay -or $Capture)) { throw 'Choose standalone live input or replay.' }
$standalone = $StandaloneLive -or $Replay -or $Capture
if ($standalone -and $ContinuousRetarget) { throw '-ContinuousRetarget uses the shared Unity and MuJoCo scene.' }
if ($PinchTrial -and !$ContinuousRetarget) { throw '-PinchTrial requires -ContinuousRetarget.' }
if (!$standalone -and (($Profile -and !$ContinuousRetarget) -or $Admittance -or $ForwardPort -or $Report)) {
    throw 'Use -ContinuousRetarget to load a profile in shared mode. Admittance, forwarding, and reports require standalone mode.'
}
if (($standalone -or $ContinuousRetarget) -and !$Profile) {
    $sessions = Join-Path $project 'Logs/MuJoCo/ObjectBridge/GloveAnchorsLive'
    if (Test-Path -LiteralPath $sessions) {
        $profiles = Get-ChildItem -LiteralPath $sessions -Recurse -File -Filter 'profile.json' |
            Sort-Object LastWriteTime -Descending
        if ($ContinuousRetarget) {
            $rangeProfiles = Get-ChildItem -LiteralPath $sessions -Recurse -File -Filter 'profile-opposition-range.json' |
                Sort-Object LastWriteTime -Descending
            $profiles = @($rangeProfiles) + @($profiles)
        }
        foreach ($candidate in $profiles) {
            try {
                $content = Get-Content -Raw -LiteralPath $candidate.FullName | ConvertFrom-Json
                if ($content.continuousReady -eq $true -and $content.synthetic -ne $true -and
                    (!$ContinuousRetarget -or $content.side -eq 'r')) {
                    $Profile = $candidate.FullName
                    break
                }
            } catch {
                continue
            }
        }
    }
    if (!$Profile) { throw 'Supply -Profile with a profile.json that passed continuous mapping validation.' }
}
if ($standalone) {
    $Profile = (Resolve-Path -LiteralPath $Profile).Path
    if (!$Port) { $Port = 5555 }
    $cli = @((Join-Path $project 'Sim/MuJoCo/handdriver_mujoco.py'), '--profile', $Profile, '--port', $Port)
    if ($StandaloneLive) { $cli += '--standalone-live' }
    if ($Replay -or $Capture) {
        if (!$Capture) { $Capture = Join-Path (Split-Path -Parent $Profile) 'capture.jsonl' }
        $cli += @('--replay', (Resolve-Path -LiteralPath $Capture).Path, '--take', $Take)
    }
    if ($Headless) { $cli += '--headless' }
    if ($Admittance) { $cli += '--admittance' }
    if ($ForwardPort) { $cli += @('--forward-port', $ForwardPort) }
    if ($Report) { $cli += @('--report', $Report) }
} else {
    if (!$Port) { $Port = 5560 }
    $cli = @((Join-Path $project 'Sim/MuJoCo/object_bridge.py'), '--port', $Port)
    if ($ContinuousRetarget) { $cli += @('--retarget-profile', (Resolve-Path -LiteralPath $Profile).Path) }
    if ($PinchTrial) { $cli += '--pinch-trial' }
    if (!$Headless) { $cli += '--viewer' }
}
if ($Duration) { $cli += @('--duration', $Duration) }

$previousPythonPath = $env:PYTHONPATH
$runtime = Join-Path $project 'Logs/MuJoCo/u1-runtime'
try {
    if (Test-Path -LiteralPath $runtime) {
        $env:PYTHONPATH = if ($previousPythonPath) {
            $runtime + [IO.Path]::PathSeparator + $previousPythonPath
        } else {
            $runtime
        }
    }
    & $Python @cli
    if ($LASTEXITCODE) { throw "WA100 HandDriver MuJoCo exited with code $LASTEXITCODE." }
} finally {
    $env:PYTHONPATH = $previousPythonPath
}
