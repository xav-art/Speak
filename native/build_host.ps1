<#
.SYNOPSIS
    Compiles Speak's native Win11 frameless WebView2 desktop host (Speak.exe) locally
    using Windows' built-in .NET Framework 4.x C# compiler (csc.exe) and Microsoft's
    official Microsoft.Web.WebView2 NuGet package. Zero prebuilt .exe in git.
#>
param(
    [string] $RootDir = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

$nativeDir = Join-Path $RootDir 'native'
$sourceCs = Join-Path $nativeDir 'SpeakHost.cs'
$configSrc = Join-Path $nativeDir 'Speak.exe.config'
$outExe = Join-Path $RootDir 'Speak.exe'
$outCfg = Join-Path $RootDir 'Speak.exe.config'
$iconFile = Join-Path $RootDir 'assets\speak.ico'

$coreDll = Join-Path $nativeDir 'Microsoft.Web.WebView2.Core.dll'
$wfDll = Join-Path $nativeDir 'Microsoft.Web.WebView2.WinForms.dll'
$loaderDll = Join-Path $nativeDir 'WebView2Loader.dll'
$runtimeLoader = Join-Path $RootDir 'runtimes\win-x64\native\WebView2Loader.dll'

if (-not (Test-Path -LiteralPath $sourceCs)) {
    throw "Missing source file: $sourceCs"
}

$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $csc)) {
    throw "Windows .NET Framework C# compiler not found at $csc"
}

# Fetch official Microsoft.Web.WebView2 NuGet package if assemblies are not present yet
if (-not ((Test-Path -LiteralPath $coreDll) -and (Test-Path -LiteralPath $wfDll) -and (Test-Path -LiteralPath $loaderDll))) {
    $pkgVer = '1.0.2903.40'
    $nupkgUrl = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$pkgVer/microsoft.web.webview2.$pkgVer.nupkg"
    $tmpZip = Join-Path $env:TEMP "speak-webview2-$pkgVer.zip"
    $tmpDir = Join-Path $env:TEMP "speak-webview2-$pkgVer-extract"
    Invoke-WebRequest -Uri $nupkgUrl -OutFile $tmpZip -UseBasicParsing
    if (Test-Path -LiteralPath $tmpDir) { Remove-Item -LiteralPath $tmpDir -Recurse -Force }
    Expand-Archive -LiteralPath $tmpZip -DestinationPath $tmpDir -Force

    New-Item -ItemType Directory -Force -Path $nativeDir, (Split-Path -Parent $runtimeLoader) | Out-Null
    Copy-Item -LiteralPath (Join-Path $tmpDir 'lib\net462\Microsoft.Web.WebView2.Core.dll') -Destination $coreDll -Force
    Copy-Item -LiteralPath (Join-Path $tmpDir 'lib\net462\Microsoft.Web.WebView2.WinForms.dll') -Destination $wfDll -Force
    Copy-Item -LiteralPath (Join-Path $tmpDir 'runtimes\win-x64\native\WebView2Loader.dll') -Destination $loaderDll -Force
    Copy-Item -LiteralPath (Join-Path $tmpDir 'runtimes\win-x64\native\WebView2Loader.dll') -Destination $runtimeLoader -Force
    Remove-Item -LiteralPath $tmpZip, $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
}

if (Test-Path -LiteralPath $configSrc) {
    Copy-Item -LiteralPath $configSrc -Destination $outCfg -Force
}

$args = @(
    '/nologo',
    '/target:winexe',
    '/platform:x64',
    '/optimize+',
    "/out:$outExe",
    '/reference:System.dll',
    '/reference:System.Drawing.dll',
    '/reference:System.Windows.Forms.dll',
    "/reference:$coreDll",
    "/reference:$wfDll"
)
if (Test-Path -LiteralPath $iconFile) {
    $args += "/win32icon:$iconFile"
}
$args += $sourceCs

& $csc @args
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $outExe)) {
    throw "csc.exe failed with exit code $LASTEXITCODE"
}
Write-Host "Built native host: $outExe" -ForegroundColor Green
