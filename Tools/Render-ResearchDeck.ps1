param(
    [Parameter(Mandatory=$true)][string]$SourceRelative,
    [Parameter(Mandatory=$true)][string]$OutputRelative,
    [switch]$EditProbe
)
$ErrorActionPreference='Stop'
$researchDeckRoot=Split-Path -Parent $PSScriptRoot
$researchDeckSource=(Get-Item -LiteralPath (Join-Path $researchDeckRoot $SourceRelative)).FullName
$researchDeckOutput=Join-Path $researchDeckRoot $OutputRelative
New-Item -ItemType Directory -Force -Path $researchDeckOutput | Out-Null
$researchDeckOutput=(Get-Item -LiteralPath $researchDeckOutput).FullName
$researchDeckRenderer='C:\Users\ASUS\.codex\skills\editable-research-ppt\scripts\render_powerpoint.ps1'
& $researchDeckRenderer -Source $researchDeckSource -OutputDir $researchDeckOutput -EditProbe:$EditProbe *> (Join-Path $researchDeckOutput 'render-console.txt')
