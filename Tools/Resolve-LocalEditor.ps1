function Resolve-UnderwaterEditor {
    param([string]$UnityEditor, [switch]$AllowInternational)
    $preferred = '2022.3.15f1c1'
    $accepted = @($preferred)
    if ($AllowInternational) { $accepted += '2022.3.15f1' }
    $reportedCandidates = @()
    if ($UnityEditor) {
        $candidates = @($UnityEditor)
    } elseif ($env:UNDERWATER_UNITY_EDITOR) {
        $candidates = @($env:UNDERWATER_UNITY_EDITOR)
    } else {
        $roots = @("$env:ProgramFiles\Unity\Hub\Editor","$env:ProgramFiles\Unity","F:\UserData\softwaredownload\unity")
        $candidates = foreach ($root in $roots) {
            foreach ($version in @($preferred, '2022.3.15f1')) {
                Join-Path $root "$version\Editor\Unity.exe"
            }
            Join-Path $root 'Editor\Unity.exe'
        }
    }
    foreach ($candidate in $candidates) {
        if (!(Test-Path -LiteralPath $candidate -PathType Leaf)) { continue }
        $item = Get-Item -LiteralPath $candidate
        $actual = ($item.VersionInfo.ProductVersion -split '[_ (]')[0]
        if ($actual -in $accepted) { return $item.FullName }
        $reportedCandidates += "$actual ($($item.FullName))"
    }
    throw "Expected Unity $($accepted -join ' or '). Found: $($reportedCandidates -join '; '). Supply -UnityEditor with the full Unity.exe path."
}
