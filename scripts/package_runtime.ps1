[CmdletBinding()]
param(
    [string]$OutputDirectory,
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
$pythonRoot = Join-Path $SourceRoot 'runtime\python'
$pythonExe = Join-Path $pythonRoot 'python.exe'

if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) {
    throw "Portable runtime is missing: $pythonExe`nRun scripts\setup_portable.ps1 on an online computer first."
}
if (-not $OutputDirectory) { $OutputDirectory = Join-Path $SourceRoot 'dist' }
$OutputDirectory = [IO.Path]::GetFullPath($OutputDirectory)

$pythonVersion = (& $pythonExe -c 'import platform; print(platform.python_version())').Trim()
if ($LASTEXITCODE -ne 0) { throw 'Unable to read the portable Python version.' }
$requirementsFile = Join-Path $SourceRoot 'requirements\base.txt'
$dependencyTag = if (Test-Path -LiteralPath $requirementsFile) {
    (Get-Sha256 -Path $requirementsFile).Substring(0, 12).ToLowerInvariant()
} else { 'unknown-deps' }

$runtimeDirectoryName = "GeoWeld-Prep-runtime-py$pythonVersion-$dependencyTag-win64"
$runtimeOutputPath = Join-Path $OutputDirectory $runtimeDirectoryName
$archiveName = "$runtimeDirectoryName.tar.gz"
$archivePath = Join-Path $OutputDirectory $archiveName
if (((Test-Path -LiteralPath $runtimeOutputPath) -or (Test-Path -LiteralPath $archivePath)) -and -not $Force) {
    throw "Runtime output already exists in: $OutputDirectory`nUse -Force to replace it."
}

$stagingParent = $null
try {
    New-Item -ItemType Directory -Force -Path $OutputDirectory | Out-Null
    # Keep staging paths short: PySide6 contains deeply nested QML assets and
    # Windows PowerShell 5.1 still has legacy path-length limits in some cmdlets.
    $stagingParent = Join-Path $OutputDirectory ('.rt-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
    $deliveryRoot = $stagingParent
    $packageRoot = Join-Path $deliveryRoot 'GeoWeld-Prep'
    $stagedRuntime = Join-Path $packageRoot 'runtime\python'
    New-Item -ItemType Directory -Force -Path $stagedRuntime | Out-Null

    Write-Host "Packing portable Python $pythonVersion and all installed dependencies ..."
    $copyArguments = @(
        $pythonRoot, $stagedRuntime, '/E', '/R:2', '/W:1',
        '/NFL', '/NDL', '/NJH', '/NJS', '/NP',
        '/XD', '__pycache__', '.pytest_cache', '.ruff_cache',
        '/XF', '*.pyo', '*.log'
    )
    & robocopy @copyArguments | Out-Null
    if ($LASTEXITCODE -gt 7) { throw "Failed to copy runtime (robocopy exit code $LASTEXITCODE)." }

    $runtimeInfo = @"
GeoWeld Prep portable runtime
Python: $pythonVersion (Windows x64)
Dependency fingerprint: $dependencyTag

Copy the GeoWeld-Prep directory once. Then extract each GeoWeld-Prep code
package into the same parent directory and allow files to be replaced.
Rebuild this runtime package whenever requirements/base.txt changes.
"@
    Set-Content -LiteralPath (Join-Path $packageRoot 'RUNTIME_INFO.txt') -Value $runtimeInfo -Encoding UTF8

    Write-Host 'Validating the copied runtime ...'
    & (Join-Path $stagedRuntime 'python.exe') -c 'import OCP; import numpy; import pydantic; import PySide6; import yaml'
    if ($LASTEXITCODE -ne 0) { throw 'The copied runtime failed dependency validation.' }
    Write-Host 'Runtime validation passed.'

    $zipFiles = @(Get-ChildItem -LiteralPath $deliveryRoot -Recurse -File -Filter '*.zip')
    if ($zipFiles.Count -ne 0) {
        throw "Runtime must not contain ZIP files: $($zipFiles[0].FullName)"
    }

    Write-Host 'Writing per-file SHA-256 manifest ...'
    $manifestPath = Join-Path $deliveryRoot 'SHA256SUMS.txt'
    $manifestLines = Get-ChildItem -LiteralPath $deliveryRoot -Recurse -File |
        Where-Object { $_.FullName -ne $manifestPath } |
        Sort-Object FullName |
        ForEach-Object {
            $relativePath = $_.FullName.Substring($deliveryRoot.Length + 1).Replace('\', '/')
            $fileHash = Get-Sha256 -Path $_.FullName
            "$fileHash  $relativePath"
        }
    Set-Content -LiteralPath $manifestPath -Value $manifestLines -Encoding ASCII

    if ((Test-Path -LiteralPath $runtimeOutputPath) -and $Force) {
        $outputPrefix = [IO.Path]::GetFullPath($OutputDirectory).TrimEnd('\') + '\'
        $existingPath = [IO.Path]::GetFullPath($runtimeOutputPath)
        if (-not $existingPath.StartsWith($outputPrefix, [StringComparison]::OrdinalIgnoreCase)) {
            throw "Refusing to replace runtime directory outside output directory: $existingPath"
        }
        Remove-Item -LiteralPath $existingPath -Recurse -Force
    }
    Move-Item -LiteralPath $deliveryRoot -Destination $runtimeOutputPath
    $runtimeSize = (Get-ChildItem -LiteralPath $runtimeOutputPath -Recurse -File |
        Measure-Object -Property Length -Sum).Sum
    Write-Host "Runtime directory ready: $runtimeOutputPath"
    Write-Host ('Size: {0:N2} GB' -f ($runtimeSize / 1GB))
    Write-Host 'No ZIP files are present in the runtime directory.'

    if ((Test-Path -LiteralPath $archivePath) -and $Force) {
        Remove-Item -LiteralPath $archivePath -Force
    }
    Write-Host 'Creating TAR.GZ archive (this can take several minutes) ...'
    & tar.exe -czf $archivePath -C $OutputDirectory $runtimeDirectoryName
    if ($LASTEXITCODE -ne 0) { throw "tar.exe failed with exit code $LASTEXITCODE." }

    $archiveEntries = @(& tar.exe -tzf $archivePath)
    if ($LASTEXITCODE -ne 0) { throw 'The TAR.GZ archive could not be read back.' }
    $zipEntry = $archiveEntries | Where-Object { $_ -match '(?i)\.zip$' } | Select-Object -First 1
    if ($zipEntry) { throw "Runtime archive unexpectedly contains a ZIP file: $zipEntry" }

    $archiveHash = Get-Sha256 -Path $archivePath
    Set-Content `
        -LiteralPath "$archivePath.sha256" `
        -Value "$archiveHash  $archiveName" `
        -Encoding ASCII
    $archiveSize = (Get-Item -LiteralPath $archivePath).Length
    Write-Host "Runtime archive ready: $archivePath"
    Write-Host ('Compressed size: {0:N2} GB' -f ($archiveSize / 1GB))
    Write-Host "SHA-256: $archiveHash"

    # The uncompressed directory is only an intermediate artifact. The archive
    # extracts back to this same directory name on the offline computer.
    Remove-Item -LiteralPath $runtimeOutputPath -Recurse -Force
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
