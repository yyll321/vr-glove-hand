param(
    [string]$Profile,
    [string]$Python,
    [int]$Port = 5555,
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
if (!$Profile) {
    $sessions = Join-Path $project 'Logs/MuJoCo/ObjectBridge/GloveAnchorsLive'
    if (Test-Path -LiteralPath $sessions) {
        $profiles = Get-ChildItem -LiteralPath $sessions -Recurse -File -Filter 'profile.json' |
            Sort-Object LastWriteTime -Descending
        foreach ($candidate in $profiles) {
            try {
                $content = Get-Content -Raw -LiteralPath $candidate.FullName | ConvertFrom-Json
                if ($content.continuousReady -eq $true -and $content.synthetic -ne $true) {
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
$Profile = (Resolve-Path -LiteralPath $Profile).Path
$cli = @((Join-Path $project 'Sim/MuJoCo/handdriver_mujoco.py'), '--profile', $Profile, '--port', $Port)
if ($Replay -or $Capture) {
    if (!$Capture) { $Capture = Join-Path (Split-Path -Parent $Profile) 'capture.jsonl' }
    $cli += @('--replay', (Resolve-Path -LiteralPath $Capture).Path, '--take', $Take)
}
if ($Headless) { $cli += '--headless' }
if ($Admittance) { $cli += '--admittance' }
if ($ForwardPort) { $cli += @('--forward-port', $ForwardPort) }
if ($Duration) { $cli += @('--duration', $Duration) }
if ($Report) { $cli += @('--report', $Report) }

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
