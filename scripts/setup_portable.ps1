[CmdletBinding()]
param(
    [switch]$Force,
    [switch]$Dev
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$runtimeRoot = Join-Path $repoRoot 'runtime'
$pythonRoot = Join-Path $runtimeRoot 'python'
$pythonExe = Join-Path $pythonRoot 'python.exe'
$pythonVersion = '3.11.9'
$pythonZip = Join-Path $runtimeRoot "python-$pythonVersion-embed-amd64.zip"
$pythonUrl = "https://www.python.org/ftp/python/$pythonVersion/python-$pythonVersion-embed-amd64.zip"
$getPip = Join-Path $runtimeRoot 'get-pip.py'

function Set-PortablePathConfiguration {
    param([string]$Root)
    $pthFile = Get-ChildItem -LiteralPath $Root -Filter 'python*._pth' | Select-Object -First 1
    if (-not $pthFile) { throw 'Embedded Python path configuration was not found.' }
    $pth = Get-Content -LiteralPath $pthFile.FullName
    $pth = $pth -replace '^python\d+\.zip$', 'Lib'
    $pth = $pth -replace '^#import site$', 'import site'
    if ($pth -notcontains '..\..\src') {
        $updated = New-Object 'System.Collections.Generic.List[string]'
        foreach ($line in $pth) {
            if ($line -eq 'import site') { $updated.Add('..\..\src') }
            $updated.Add($line)
        }
        $pth = $updated.ToArray()
    }
    Set-Content -LiteralPath $pthFile.FullName -Value $pth -Encoding ASCII
}

if ($Force -and (Test-Path -LiteralPath $pythonRoot)) {
    $resolvedRuntime = [IO.Path]::GetFullPath($runtimeRoot)
    $resolvedPython = [IO.Path]::GetFullPath($pythonRoot)
    if (-not $resolvedPython.StartsWith($resolvedRuntime, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to remove path outside runtime: $resolvedPython"
    }
    Remove-Item -LiteralPath $pythonRoot -Recurse -Force
}

New-Item -ItemType Directory -Force -Path $runtimeRoot | Out-Null
if (-not (Test-Path -LiteralPath $pythonExe)) {
    Write-Host "Downloading portable Python $pythonVersion ..."
    Invoke-WebRequest -Uri $pythonUrl -OutFile $pythonZip
    New-Item -ItemType Directory -Force -Path $pythonRoot | Out-Null
    Expand-Archive -LiteralPath $pythonZip -DestinationPath $pythonRoot -Force
    Remove-Item -LiteralPath $pythonZip -Force

    $standardLibraryZip = Get-ChildItem -LiteralPath $pythonRoot -Filter 'python*.zip' |
        Select-Object -First 1
    if (-not $standardLibraryZip) { throw 'Embedded Python standard-library ZIP was not found.' }
    $standardLibrary = Join-Path $pythonRoot 'Lib'
    New-Item -ItemType Directory -Force -Path $standardLibrary | Out-Null
    Expand-Archive -LiteralPath $standardLibraryZip.FullName -DestinationPath $standardLibrary -Force
    Remove-Item -LiteralPath $standardLibraryZip.FullName -Force

    Set-PortablePathConfiguration -Root $pythonRoot

    Invoke-WebRequest -Uri 'https://bootstrap.pypa.io/get-pip.py' -OutFile $getPip
    & $pythonExe $getPip --no-warn-script-location
    if ($LASTEXITCODE -ne 0) { throw 'pip bootstrap failed.' }
}

# Migrate an existing embedded runtime away from pythonNNN.zip. Some managed
# environments automatically encrypt ZIP files, which makes Python fail at startup.
$existingStandardLibraryZip = Get-ChildItem -LiteralPath $pythonRoot -Filter 'python*.zip' |
    Select-Object -First 1
if ($existingStandardLibraryZip) {
    $standardLibrary = Join-Path $pythonRoot 'Lib'
    New-Item -ItemType Directory -Force -Path $standardLibrary | Out-Null
    Expand-Archive `
        -LiteralPath $existingStandardLibraryZip.FullName `
        -DestinationPath $standardLibrary `
        -Force
    Remove-Item -LiteralPath $existingStandardLibraryZip.FullName -Force
}
if (Test-Path -LiteralPath $pythonZip) {
    Remove-Item -LiteralPath $pythonZip -Force
}
Set-PortablePathConfiguration -Root $pythonRoot

$requirements = if ($Dev) { 'requirements\dev.txt' } else { 'requirements\base.txt' }
Write-Host "Installing project-local dependencies from $requirements ..."
& $pythonExe -m pip install --disable-pip-version-check --no-warn-script-location -r (Join-Path $repoRoot $requirements)
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }

& $pythonExe -m pip install --disable-pip-version-check --no-warn-script-location --no-deps -e $repoRoot
if ($LASTEXITCODE -ne 0) { throw 'Editable project installation failed.' }

Write-Host "Portable runtime ready: $pythonExe"
Write-Host 'Start with run_geoweld.cmd'

