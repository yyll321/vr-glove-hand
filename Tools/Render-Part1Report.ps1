param()
$ErrorActionPreference = 'Stop'
$part1Root = Split-Path -Parent $PSScriptRoot
$part1Source = (Get-Item -LiteralPath (Join-Path $part1Root 'Documentation\part1-two-slide-source\part1-report.pptx')).FullName
$part1Preview = (Get-Item -LiteralPath (Join-Path $part1Root 'Documentation\part1-two-slide-preview')).FullName
$part1Renderer = 'C:\Users\ASUS\.codex\skills\editable-research-ppt\scripts\render_powerpoint.ps1'
$part1Log = Join-Path $part1Preview 'render-console.txt'
('Source: '+$part1Source) | Set-Content -LiteralPath $part1Log
('Exists: '+[IO.File]::Exists($part1Source)) | Add-Content -LiteralPath $part1Log
& $part1Renderer -Source $part1Source -OutputDir $part1Preview -EditProbe *>> $part1Log
