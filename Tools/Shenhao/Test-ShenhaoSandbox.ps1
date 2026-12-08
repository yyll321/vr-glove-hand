[CmdletBinding()]
param(
    [string]$UnityEditor = 'D:\软件\Unity-2022.3.15f1c1\Editor\Unity.exe',
    [string]$Python = 'D:\软件\Miniconda3\python.exe',
    [string]$Source,
    [ValidateRange(1024, 65535)][int]$CommandPort = 18851,
    [ValidateRange(1024, 65535)][int]$FeedbackPort = 18852
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$editorDirectory = Split-Path (Get-Item -LiteralPath $UnityEditor).FullName -Parent
$monoDirectory = Join-Path $editorDirectory 'Data/MonoBleedingEdge'
$mono = (Get-Item -LiteralPath (Join-Path $monoDirectory 'bin/mono.exe')).FullName
$csc = (Get-Item -LiteralPath (Join-Path $monoDirectory 'lib/mono/4.5/csc.exe')).FullName
$pythonPath = (Get-Command $Python -CommandType Application).Source

if ($CommandPort -eq $FeedbackPort -or $CommandPort -in (14550..14552) -or $FeedbackPort -in (14550..14552)) {
    throw 'Choose two distinct test ports outside the normal Shenhao ports 14550–14552.'
}
foreach ($port in @($CommandPort, $FeedbackPort)) {
    $probe = [Net.Sockets.UdpClient]::new([Net.Sockets.AddressFamily]::InterNetwork)
    try {
        $probe.ExclusiveAddressUse = $true
        $probe.Client.Bind([Net.IPEndPoint]::new([Net.IPAddress]::Loopback, $port))
    } finally {
        $probe.Dispose()
    }
}

$logs = (New-Item -ItemType Directory -Path (Join-Path $repo 'Logs/Shenhao/MonoSmoke') -Force).FullName
$testExe = Join-Path $logs 'ShenhaoSandboxSmoke.exe'
$stdout = Join-Path $logs 'sandbox.stdout.log'
$stderr = Join-Path $logs 'sandbox.stderr.log'
$runtime = Join-Path $repo 'Assets/Shenhao/Runtime'
& $mono $csc '/nologo' '/langversion:7.3' "/out:$testExe" `
    (Join-Path $runtime 'ShenhaoUdp.cs') (Join-Path $runtime 'ShenhaoLatency.cs') `
    (Join-Path $PSScriptRoot 'ShenhaoSandboxSmoke.cs')
if ($LASTEXITCODE -ne 0) { throw 'Mono transport smoke compilation failed.' }

$plantArguments = @('-B', 'Sim/MuJoCo/Shenhao/sandbox.py', '--headless', '--no-discovery',
    '--bind', '127.0.0.1', '--command-port', $CommandPort, '--feedback-port', $FeedbackPort, '--seconds', '25')
if ($Source) {
    $resolvedSource = (Resolve-Path -LiteralPath $Source).Path.TrimEnd('\', '/')
    $plantArguments += @('--source', ('"' + $resolvedSource + '"'))
}

$plant = Start-Process -FilePath $pythonPath -ArgumentList $plantArguments -WorkingDirectory $repo `
    -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
try {
    $startup = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($plant.HasExited) { throw 'MuJoCo exited during startup.' }
        $ready = Select-String -Pattern 'Shenhao sandbox ready' -LiteralPath $stdout -Quiet
        if (-not $ready) { Start-Sleep -Milliseconds 100 }
    } until ($ready -or $startup.Elapsed.TotalSeconds -ge 8)
    if (-not $ready) { throw 'Timed out waiting for the sandbox startup message.' }

    & $mono $testExe $CommandPort $FeedbackPort
    if ($LASTEXITCODE -ne 0) { throw 'Shenhao sandbox smoke failed.' }
} catch {
    Get-Content -LiteralPath $stdout, $stderr -ErrorAction SilentlyContinue
    throw
} finally {
    if (-not $plant.HasExited) {
        $plant.Kill()
        $plant.WaitForExit(5000) | Out-Null
    }
    $plant.Dispose()
}
