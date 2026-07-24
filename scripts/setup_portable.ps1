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

    $pthFile = Get-ChildItem -LiteralPath $pythonRoot -Filter 'python*._pth' | Select-Object -First 1
    if (-not $pthFile) { throw 'Embedded Python path configuration was not found.' }
    $pth = Get-Content -LiteralPath $pthFile.FullName
    $pth = $pth -replace '^#import site$', 'import site'
    Set-Content -LiteralPath $pthFile.FullName -Value $pth -Encoding ASCII

    Invoke-WebRequest -Uri 'https://bootstrap.pypa.io/get-pip.py' -OutFile $getPip
    & $pythonExe $getPip --no-warn-script-location
    if ($LASTEXITCODE -ne 0) { throw 'pip bootstrap failed.' }
}

$requirements = if ($Dev) { 'requirements\dev.txt' } else { 'requirements\base.txt' }
Write-Host "Installing project-local dependencies from $requirements ..."
& $pythonExe -m pip install --disable-pip-version-check --no-warn-script-location -r (Join-Path $repoRoot $requirements)
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }

& $pythonExe -m pip install --disable-pip-version-check --no-warn-script-location --no-deps -e $repoRoot
if ($LASTEXITCODE -ne 0) { throw 'Editable project installation failed.' }

Write-Host "Portable runtime ready: $pythonExe"
Write-Host 'Start with run_geoweld.cmd'

