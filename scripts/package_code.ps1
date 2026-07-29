[CmdletBinding()]
param(
    [string]$OutputDirectory,
    [switch]$IncludeTests,
    [switch]$Force,
    [Parameter(DontShow = $true)]
    [string]$SourceRoot
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

function Get-Sha256 {
    param([Parameter(Mandatory = $true)][string]$Path)
    $algorithm = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($Path)
    try {
        return ([BitConverter]::ToString($algorithm.ComputeHash($stream))).Replace('-', '')
    }
    finally {
        $stream.Dispose()
        $algorithm.Dispose()
    }
}

if (-not $SourceRoot) { $SourceRoot = Split-Path -Parent $PSScriptRoot }
$SourceRoot = [IO.Path]::GetFullPath($SourceRoot)
$sourceDirectory = Join-Path $SourceRoot 'src'
$launcher = Join-Path $SourceRoot 'run_geoweld.cmd'
$pythonLauncher = Join-Path $SourceRoot 'geoweld_launcher.py'
$pyproject = Join-Path $SourceRoot 'pyproject.toml'

if (-not (Test-Path -LiteralPath $sourceDirectory -PathType Container)) {
    throw "Application source directory is missing: $sourceDirectory"
}
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
    throw "Application launcher is missing: $launcher"
}
if (-not (Test-Path -LiteralPath $pythonLauncher -PathType Leaf)) {
    throw "Python application launcher is missing: $pythonLauncher"
}
if (-not (Test-Path -LiteralPath $pyproject -PathType Leaf)) {
    throw "Project metadata is missing: $pyproject"
}
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $SourceRoot 'dist' }
$OutputDirectory = [IO.Path]::GetFullPath($OutputDirectory)

$versionMatch = [regex]::Match(
    (Get-Content -LiteralPath $pyproject -Raw),
    '(?m)^version\s*=\s*"([^"]+)"'
)
if (-not $versionMatch.Success) { throw 'Unable to read the project version from pyproject.toml.' }
$version = $versionMatch.Groups[1].Value
$timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$archiveName = "GeoWeld-Prep-code-$version-$timestamp.zip"
$archivePath = Join-Path $OutputDirectory $archiveName
if ((Test-Path -LiteralPath $archivePath) -and -not $Force) {
    throw "Code package already exists: $archivePath`nUse -Force to replace it."
}

function Copy-CleanDirectory {
    param([string]$Source, [string]$Destination)
    if (-not (Test-Path -LiteralPath $Source -PathType Container)) { return }
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    $copyArguments = @(
        $Source, $Destination, '/E', '/R:2', '/W:1',
        '/NFL', '/NDL', '/NJH', '/NJS', '/NP',
        '/XD', '__pycache__', '.pytest_cache', '.ruff_cache',
        '/XF', '*.pyc', '*.pyo', '*.log'
    )
    & robocopy @copyArguments | Out-Null
    if ($LASTEXITCODE -gt 7) {
        throw "Failed to copy '$Source' (robocopy exit code $LASTEXITCODE)."
    }
}

$stagingParent = $null
try {
    New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
    $stagingParent = Join-Path $OutputDirectory ('.code-staging-' + [guid]::NewGuid().ToString('N'))
    $packageRoot = Join-Path $stagingParent 'GeoWeld-Prep'
    New-Item -ItemType Directory -Force -Path $packageRoot | Out-Null

    Write-Host "Packing GeoWeld Prep code $version (runtime is not included) ..."
    foreach ($directory in @('src', 'scripts', 'requirements', 'docs', 'examples')) {
        Copy-CleanDirectory `
            -Source (Join-Path $SourceRoot $directory) `
            -Destination (Join-Path $packageRoot $directory)
    }
    if ($IncludeTests) {
        Copy-CleanDirectory `
            -Source (Join-Path $SourceRoot 'tests') `
            -Destination (Join-Path $packageRoot 'tests')
    }

    foreach ($file in @(
        'run_geoweld.cmd',
        'geoweld_launcher.py',
        'run_tests.cmd',
        'diagnose_startup.ps1',
        'diagnose_startup.cmd',
        'README.md',
        'LICENSE',
        'pyproject.toml'
    )) {
        $sourceFile = Join-Path $SourceRoot $file
        if (Test-Path -LiteralPath $sourceFile -PathType Leaf) {
            Copy-Item -LiteralPath $sourceFile -Destination $packageRoot
        }
    }

    $updateInfo = @"
GeoWeld Prep code update $version

This package does not contain Python or third-party dependencies.
Extract it into the same parent directory as the runtime package and allow
existing files to be replaced. Start the application with run_geoweld.cmd.

If requirements/base.txt changed, install a matching new runtime package too.
"@
    Set-Content -LiteralPath (Join-Path $packageRoot 'CODE_UPDATE_INFO.txt') -Value $updateInfo -Encoding UTF8

    if ((Test-Path -LiteralPath $archivePath) -and $Force) { Remove-Item -LiteralPath $archivePath -Force }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::CreateFromDirectory(
        $packageRoot, $archivePath, [IO.Compression.CompressionLevel]::Optimal, $true
    )

    $hash = Get-Sha256 -Path $archivePath
    Set-Content -LiteralPath "$archivePath.sha256" -Value "$hash  $archiveName" -Encoding ASCII
    Write-Host "Code package ready: $archivePath"
    Write-Host "SHA-256: $hash"
}
finally {
    if ($stagingParent -and (Test-Path -LiteralPath $stagingParent)) {
        $outputPrefix = [IO.Path]::GetFullPath($OutputDirectory).TrimEnd('\') + '\'
        $stagingPath = [IO.Path]::GetFullPath($stagingParent)
        if (-not $stagingPath.StartsWith($outputPrefix, [StringComparison]::OrdinalIgnoreCase)) {
            throw "Refusing to remove staging path outside output directory: $stagingPath"
        }
        Remove-Item -LiteralPath $stagingPath -Recurse -Force
    }
}
