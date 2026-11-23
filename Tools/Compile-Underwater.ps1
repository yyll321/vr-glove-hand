param([string]$UnityData)
. (Join-Path $PSScriptRoot 'Resolve-LocalEditor.ps1')
if (!$UnityData) { $UnityData = Join-Path (Split-Path -Parent (Resolve-UnderwaterEditor -AllowInternational)) 'Data' }
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$compileRoot = Join-Path $projectRoot 'Logs/PhysicsReview/Compile'
New-Item -ItemType Directory -Path $compileRoot -Force | Out-Null
function Compile-UnityAssembly([string]$assemblyName, [string[]]$extraSources) {
    [xml]$projectXml = Get-Content -LiteralPath (Join-Path $projectRoot ($assemblyName + '.csproj')) -Raw
    $namespace = New-Object System.Xml.XmlNamespaceManager($projectXml.NameTable)
    $namespace.AddNamespace('p', 'http://schemas.microsoft.com/developer/msbuild/2003')
    $options = New-Object 'System.Collections.Generic.List[string]'
    $options.Add('/nologo'); $options.Add('/target:library'); $options.Add('/langversion:9.0'); $options.Add('/nostdlib+')
    $options.Add('/out:"' + (Join-Path $compileRoot ($assemblyName + '.dll')) + '"')
    $defines = $projectXml.SelectSingleNode('//p:DefineConstants', $namespace).InnerText
    $options.Add('/define:' + $defines)
    foreach ($reference in $projectXml.SelectNodes('//p:Reference/p:HintPath', $namespace)) {
        $refPath = $reference.InnerText
        if (-not [IO.Path]::IsPathRooted($refPath)) { $refPath = Join-Path $projectRoot $refPath }
        if (Test-Path -LiteralPath $refPath) { $options.Add('/reference:"' + $refPath + '"') }
        else { throw ('Missing compiler reference ' + $refPath) }
    }
    foreach ($reference in $projectXml.SelectNodes('//p:ProjectReference/p:Name', $namespace)) {
        $refPath = Join-Path $compileRoot ($reference.InnerText + '.dll')
        if (-not (Test-Path -LiteralPath $refPath)) { $refPath = Join-Path $projectRoot ('Library/ScriptAssemblies/' + $reference.InnerText + '.dll') }
        if (-not (Test-Path -LiteralPath $refPath)) { throw ('Missing project reference ' + $refPath) }
        $options.Add('/reference:"' + $refPath + '"')
    }
    $sources = @($projectXml.SelectNodes('//p:Compile', $namespace) | ForEach-Object { $_.Include }) + $extraSources
    # Unity's generated csproj can retain a renamed/deleted source until IDE
    # synchronization. Compile the actual source files collected above.
    $normalizedSources = $sources | ForEach-Object { [IO.Path]::GetFullPath((Join-Path $projectRoot $_)) } | Sort-Object -Unique | Where-Object { Test-Path -LiteralPath $_ }
    foreach ($source in $normalizedSources) { $options.Add('"' + $source + '"') }
    $responseFile = Join-Path $compileRoot ($assemblyName + '.rsp')
    [IO.File]::WriteAllLines($responseFile, $options, (New-Object Text.UTF8Encoding($false)))
    & (Join-Path $UnityData 'NetCoreRuntime/dotnet.exe') (Join-Path $UnityData 'DotNetSdkRoslyn/csc.dll') ('@' + $responseFile) 2>&1 |
        Tee-Object -FilePath (Join-Path $compileRoot ($assemblyName + '.txt'))
    if ($LASTEXITCODE -ne 0) { throw ($assemblyName + ' compile failed with exit code ' + $LASTEXITCODE) }
}
Compile-UnityAssembly 'HandDriver.Runtime' @()
Compile-UnityAssembly 'Assembly-CSharp' @((Get-ChildItem -LiteralPath (Join-Path $projectRoot 'Assets/Underwater/Runtime') -Filter '*.cs') | ForEach-Object { 'Assets/Underwater/Runtime/' + $_.Name })
Compile-UnityAssembly 'Assembly-CSharp-Editor' @((Get-ChildItem -LiteralPath (Join-Path $projectRoot 'Assets/Underwater/Editor') -Filter '*.cs') | ForEach-Object { 'Assets/Underwater/Editor/' + $_.Name })
Write-Output 'PASS runtime and editor assemblies compiled using Unity Roslyn. This does not run Unity or verify HMD rendering.'
