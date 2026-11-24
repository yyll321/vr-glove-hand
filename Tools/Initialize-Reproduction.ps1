[CmdletBinding()]
param(
    [string]$OfflineRoot,
    [string]$UnityEditor,
    [switch]$FetchPackages,
    [switch]$AllowInternational,
    [switch]$RunRegression
)
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$packages = Join-Path $project 'LocalPackages'
if (!$OfflineRoot) { $OfflineRoot = Join-Path (Split-Path -Parent $project) 'Offline' }
$toolList = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'MigrationPackages.json') -Raw | ConvertFrom-Json

function Test-LocalPackage($Path, $Spec) {
    $descriptor = Join-Path $Path 'package.json'
    if (!(Test-Path -LiteralPath $descriptor -PathType Leaf)) { return $false }
    $metadata = Get-Content -LiteralPath $descriptor -Raw | ConvertFrom-Json
    return ($metadata.name -eq $Spec.name -and $metadata.version -eq $Spec.version)
}

$null = New-Item -ItemType Directory -Path $packages -Force
foreach ($spec in $toolList) {
    $target = Join-Path $packages $spec.name
    if (Test-LocalPackage $target $spec) { continue }
    if (Test-Path -LiteralPath $target) { throw "Wrong or incomplete package at $target. Move it aside and retry." }

    $source = Join-Path (Join-Path $OfflineRoot 'PICO') $spec.name
    $scratch = Join-Path $packages ('.restore-' + [guid]::NewGuid().ToString('N'))
    $null = New-Item -ItemType Directory -Path $scratch
    try {
        if (!(Test-LocalPackage $source $spec)) {
            if (!$FetchPackages) { throw "Need $($spec.name) $($spec.version). Supply -OfflineRoot or opt into -FetchPackages." }
            $archive = Join-Path $scratch 'package.zip'
            Invoke-WebRequest -UseBasicParsing -Uri $spec.url -OutFile $archive
            $download = Get-FileHash -LiteralPath $archive -Algorithm SHA256
            if ($download.Hash -ne $spec.sha256) {
                throw "Checksum differs for $($spec.name). Use the matching offline directory."
            }
            $extracted = Join-Path $scratch 'extracted'
            Expand-Archive -LiteralPath $archive -DestinationPath $extracted
            $source = @($extracted) + @(Get-ChildItem -LiteralPath $extracted -Directory | ForEach-Object FullName)
            $source = $source | Where-Object { Test-LocalPackage $_ $spec } | Select-Object -First 1
            if (!$source) { throw "Could not locate package.json for $($spec.name) $($spec.version) in the archive." }
        }
        $prepared = Join-Path $scratch 'ready'
        Copy-Item -LiteralPath $source -Destination $prepared -Recurse
        if (!(Test-LocalPackage $prepared $spec)) { throw "Copy failed for $($spec.name)." }
        Move-Item -LiteralPath $prepared -Destination $target
        Write-Output "Restored $($spec.name) $($spec.version)"
    } finally {
        $checkedScratch = [IO.Path]::GetFullPath($scratch)
        $expectedPrefix = [IO.Path]::GetFullPath($packages).TrimEnd('\') + '\.restore-'
        if ($checkedScratch.StartsWith($expectedPrefix, [StringComparison]::OrdinalIgnoreCase) -and (Test-Path -LiteralPath $checkedScratch)) {
            Remove-Item -LiteralPath $checkedScratch -Recurse -Force
        }
    }
}

$portalEditor = Join-Path $packages 'com.unity.xr.picoxr/Editor/PXR_SDKSettingEditor.cs'
$portalMarker = 'private sealed class PortalSettingsPostprocessor : AssetPostprocessor'
if (!(Select-String -LiteralPath $portalEditor -Pattern $portalMarker -SimpleMatch -Quiet)) {
    $portalPatch = Join-Path $PSScriptRoot 'Patches/PICO-3.4.0-PortalStartup.patch'
    $git = (Get-Command git -CommandType Application).Source
    & $git -C $project apply --ignore-space-change -- $portalPatch
    if ($LASTEXITCODE -ne 0 -or !(Select-String -LiteralPath $portalEditor -Pattern $portalMarker -SimpleMatch -Quiet)) {
        throw 'Could not apply the PICO 3.4.0 portal startup fix. Check that the local SDK matches the migration package.'
    }
    Write-Output 'Applied PICO 3.4.0 portal startup fix'
}

. (Join-Path $PSScriptRoot 'Resolve-LocalEditor.ps1')
$editor = Resolve-UnderwaterEditor -UnityEditor $UnityEditor -AllowInternational:$AllowInternational
Write-Output "Unity: $editor"
Write-Output "Project: $project"
if ($RunRegression) {
    & (Join-Path $PSScriptRoot 'Run-TeleopAcceptance.ps1') -Phase migration -UnityEditor $editor -TimeoutSeconds 1200
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
