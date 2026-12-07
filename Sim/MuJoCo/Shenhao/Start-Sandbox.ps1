[CmdletBinding()]
param(
    [string]$Python,
    [string]$Source,
    [switch]$Headless,
    [switch]$NoPanel,
    [double]$Seconds = 0
)

$ErrorActionPreference = 'Stop'
if (-not $Python) {
    $localPython = 'D:\软件\Miniconda3\python.exe'
    if (Test-Path -LiteralPath $localPython -PathType Leaf) {
        $Python = $localPython
    } else {
        $Python = (Get-Command python -ErrorAction Stop).Source
    }
}

$sandboxArguments = @('-B', 'sandbox.py')
if ($Source) { $sandboxArguments += @('--source', $Source) }
if ($Headless) { $sandboxArguments += '--headless' }
if ($Seconds -gt 0) { $sandboxArguments += @('--seconds', [string]$Seconds) }

$panelProcess = $null
Push-Location -LiteralPath $PSScriptRoot
try {
    if (-not $Headless -and -not $NoPanel) {
        $panelProcess = Start-Process -FilePath $Python -WorkingDirectory $PSScriptRoot `
            -ArgumentList @('-B', 'control_panel.py') -WindowStyle Hidden -PassThru
    }
    & $Python @sandboxArguments
    if ($LASTEXITCODE -ne 0) { throw "Shenhao sandbox exited with code $LASTEXITCODE." }
} finally {
    if ($panelProcess) {
        $panelProcess.Refresh()
        if (-not $panelProcess.HasExited) {
            $panelProcess.CloseMainWindow() | Out-Null
        }
        $panelProcess.Dispose()
    }
    Pop-Location
}
