[CmdletBinding()]
param(
    [switch]$SkipLaunch,
    [switch]$NoPause,
    [Parameter(DontShow = $true)]
    [string]$SourceRoot
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version 2.0

if (-not $SourceRoot) { $SourceRoot = $PSScriptRoot }
$SourceRoot = [IO.Path]::GetFullPath($SourceRoot)
$diagnosticDirectory = Join-Path $SourceRoot 'diagnostics'
$timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$logPath = Join-Path $diagnosticDirectory "startup-diagnostic-$timestamp.log"
$failureCount = 0
$logWriter = $null
$usingFallbackLog = $false
$logBuffer = New-Object 'System.Collections.Generic.List[string]'

function New-DiagnosticLogWriter {
    param([string]$Path)
    $parent = Split-Path -Parent $Path
    New-Item -ItemType Directory -Force -Path $parent | Out-Null
    $stream = [IO.File]::Open(
        $Path,
        [IO.FileMode]::Create,
        [IO.FileAccess]::Write,
        [IO.FileShare]::Read
    )
    $encoding = New-Object Text.UTF8Encoding($true)
    $writer = New-Object IO.StreamWriter($stream, $encoding)
    $writer.AutoFlush = $true
    return $writer
}

try {
    $logWriter = New-DiagnosticLogWriter -Path $logPath
}
catch {
    $usingFallbackLog = $true
    $logPath = Join-Path ([IO.Path]::GetTempPath()) "GeoWeld-Prep-startup-diagnostic-$timestamp.log"
    $logWriter = New-DiagnosticLogWriter -Path $logPath
}
$logWriter.WriteLine('GeoWeld Prep startup diagnostics')

function Write-Diagnostic {
    param([string]$Message = '')
    Write-Host $Message
    $script:logBuffer.Add($Message)
    if (-not $script:logWriter) { return }
    try {
        $script:logWriter.WriteLine($Message)
    }
    catch {
        # Endpoint security software may replace/encrypt a log while it is being
        # written. Logging must never abort the actual startup diagnostics.
        $logError = $_.Exception.Message
        try { $script:logWriter.Dispose() } catch { }
        $script:logWriter = $null
        if (-not $script:usingFallbackLog) {
            $script:usingFallbackLog = $true
            $fallbackPath = Join-Path `
                ([IO.Path]::GetTempPath()) `
                "GeoWeld-Prep-startup-diagnostic-$script:timestamp.log"
            try {
                $script:logPath = $fallbackPath
                $script:logWriter = New-DiagnosticLogWriter -Path $fallbackPath
                $script:logWriter.WriteLine('GeoWeld Prep startup diagnostics')
                foreach ($bufferedLine in $script:logBuffer) {
                    $script:logWriter.WriteLine($bufferedLine)
                }
                Write-Host "[WARN] Primary log failed: $logError"
                Write-Host "[WARN] Fallback diagnostic log: $fallbackPath"
            }
            catch {
                $script:logWriter = $null
                Write-Host "[WARN] Diagnostic logging is unavailable: $($_.Exception.Message)"
                Write-Host '[WARN] Checks will continue and remain visible in this window.'
            }
        }
        else {
            Write-Host "[WARN] Fallback diagnostic log failed: $logError"
            Write-Host '[WARN] Checks will continue and remain visible in this window.'
        }
    }
}

function Write-Section {
    param([string]$Name)
    Write-Diagnostic ''
    Write-Diagnostic "===== $Name ====="
}

function Write-Pass {
    param([string]$Message)
    Write-Diagnostic "[PASS] $Message"
}

function Write-Fail {
    param([string]$Message)
    $script:failureCount++
    Write-Diagnostic "[FAIL] $Message"
}

function Finish-Diagnostics {
    param([int]$ExitCode)
    Write-Section 'RESULT'
    if ($ExitCode -eq 0) {
        Write-Diagnostic '[PASS] No startup error was detected.'
    }
    else {
        Write-Diagnostic "[FAIL] Diagnostics finished with exit code $ExitCode."
    }
    Write-Diagnostic "Diagnostic log: $script:logPath"
    if ($script:logWriter) {
        try {
            $script:logWriter.Flush()
            $script:logWriter.Dispose()
        }
        catch {
            Write-Host "[WARN] Could not close the diagnostic log cleanly: $($_.Exception.Message)"
        }
        $script:logWriter = $null
    }
    if (-not $script:NoPause) {
        Write-Diagnostic ''
        [void](Read-Host 'Press Enter to close this window')
    }
    exit $ExitCode
}

function Invoke-PythonCheck {
    param(
        [string]$Name,
        [string]$Code,
        [switch]$EnableQtPluginDebug
    )

    Write-Section $Name
    $oldQtDebug = $env:QT_DEBUG_PLUGINS
    $oldErrorActionPreference = $ErrorActionPreference
    try {
        if ($EnableQtPluginDebug) { $env:QT_DEBUG_PLUGINS = '1' }
        # Passing multiline code through -c is unreliable in Windows
        # PowerShell 5.1 because embedded quotes are rewritten. Stdin is safe.
        $ErrorActionPreference = 'Continue'
        $output = $Code | & $script:pythonExe -X faulthandler - 2>&1
        $exitCode = $LASTEXITCODE
        $ErrorActionPreference = $oldErrorActionPreference
        foreach ($line in $output) { Write-Diagnostic ([string]$line) }
        if ($exitCode -eq 0) {
            Write-Pass $Name
        }
        else {
            Write-Fail "$Name (python exit code $exitCode)"
        }
    }
    catch {
        Write-Fail "$Name threw a PowerShell error: $($_.Exception.Message)"
    }
    finally {
        $ErrorActionPreference = $oldErrorActionPreference
        $env:QT_DEBUG_PLUGINS = $oldQtDebug
    }
}

Write-Section 'SYSTEM'
Write-Diagnostic "Timestamp: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss K')"
Write-Diagnostic "Project root: $SourceRoot"
Write-Diagnostic "Current directory: $([Environment]::CurrentDirectory)"
Write-Diagnostic "Windows: $([Environment]::OSVersion.VersionString)"
Write-Diagnostic "Architecture: $([Environment]::GetEnvironmentVariable('PROCESSOR_ARCHITECTURE'))"
Write-Diagnostic "PowerShell: $($PSVersionTable.PSVersion)"
Write-Diagnostic "User: $([Environment]::UserName)"

$script:pythonExe = Join-Path $SourceRoot 'runtime\python\python.exe'
$sourceDirectory = Join-Path $SourceRoot 'src'
$pthFiles = @(Get-ChildItem -LiteralPath (Join-Path $SourceRoot 'runtime\python') -Filter 'python*._pth' -ErrorAction SilentlyContinue)

Write-Section 'REQUIRED FILES'
$requiredPaths = @(
    $script:pythonExe,
    $sourceDirectory,
    (Join-Path $sourceDirectory 'geoweld_prep\app.py'),
    (Join-Path $SourceRoot 'runtime\python\Lib\encodings\__init__.pyc'),
    (Join-Path $SourceRoot 'runtime\python\vcruntime140.dll')
)
foreach ($path in $requiredPaths) {
    if (Test-Path -LiteralPath $path) {
        Write-Pass $path
    }
    else {
        Write-Fail "Missing: $path"
    }
}

if (-not (Test-Path -LiteralPath $script:pythonExe -PathType Leaf)) {
    Write-Diagnostic 'The portable Python executable is unavailable; remaining Python checks cannot run.'
    Finish-Diagnostics -ExitCode 1
}

Write-Section 'RUNTIME LAYOUT'
if ($pthFiles.Count -eq 0) {
    Write-Fail 'No python*._pth file was found.'
}
else {
    foreach ($pthFile in $pthFiles) {
        Write-Diagnostic "Path configuration: $($pthFile.FullName)"
        Get-Content -LiteralPath $pthFile.FullName | ForEach-Object { Write-Diagnostic "  $_" }
    }
}
$zipFiles = @(Get-ChildItem -LiteralPath (Join-Path $SourceRoot 'runtime') -Recurse -File -Filter '*.zip' -ErrorAction SilentlyContinue)
if ($zipFiles.Count -eq 0) {
    Write-Pass 'Runtime contains no ZIP files.'
}
else {
    foreach ($zipFile in $zipFiles) { Write-Fail "Unexpected runtime ZIP: $($zipFile.FullName)" }
}

$blockedFiles = @()
try {
    $blockedFiles = @(Get-ChildItem -LiteralPath $SourceRoot -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object { Get-Item -LiteralPath $_.FullName -Stream Zone.Identifier -ErrorAction SilentlyContinue } |
        Select-Object -First 20)
}
catch {
    Write-Diagnostic "Zone.Identifier check was unavailable: $($_.Exception.Message)"
}
if ($blockedFiles.Count -gt 0) {
    foreach ($blockedFile in $blockedFiles) {
        Write-Fail "Windows may have blocked this file: $($blockedFile.FullName)"
    }
}
else {
    Write-Pass 'No blocked-file marker was detected.'
}

$env:PYTHONPATH = $sourceDirectory
$env:GEOWELD_SOURCE = $sourceDirectory
$env:PYTHONUTF8 = '1'
$env:QT_API = 'pyside6'

$pythonEnvironmentCheck = @'
import encodings
import os
import platform
import sys
sys.path.insert(0, os.environ["GEOWELD_SOURCE"])
print("executable:", sys.executable)
print("version:", platform.python_version())
print("encodings:", encodings.__file__)
print("PYTHONPATH:", os.environ.get("PYTHONPATH"))
print("sys.path:")
for item in sys.path:
    print("  ", item)
'@
Invoke-PythonCheck -Name 'PYTHON CORE' -Code $pythonEnvironmentCheck

$dependencyCheck = @'
import OCP
import numpy
import pydantic
import PySide6
import yaml
print("OCP:", OCP.__file__)
print("NumPy:", numpy.__version__, numpy.__file__)
print("Pydantic:", pydantic.__version__, pydantic.__file__)
print("PySide6:", PySide6.__version__, PySide6.__file__)
print("PyYAML:", yaml.__version__, yaml.__file__)
'@
Invoke-PythonCheck -Name 'THIRD-PARTY DEPENDENCIES' -Code $dependencyCheck

$qtCheck = @'
from PySide6.QtCore import QLibraryInfo, qVersion
from PySide6.QtWidgets import QApplication
app = QApplication([])
print("Qt version:", qVersion())
print("Qt plugins:", QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath))
print("Qt platform:", app.platformName())
app.quit()
'@
Invoke-PythonCheck -Name 'QT PLATFORM PLUGIN' -Code $qtCheck -EnableQtPluginDebug

$windowCheck = @'
import os
import sys
sys.path.insert(0, os.environ["GEOWELD_SOURCE"])
from PySide6.QtWidgets import QApplication
from geoweld_prep.bootstrap import prepare_runtime
from geoweld_prep.config import load_config
from geoweld_prep.ui import MainWindow
root = prepare_runtime()
app = QApplication.instance() or QApplication([])
window = MainWindow(load_config())
window.show()
app.processEvents()
print("Repository root:", root)
print("MainWindow constructed and processed events successfully.")
window.close()
app.quit()
'@
Invoke-PythonCheck -Name 'GEOWELD MAIN WINDOW SMOKE TEST' -Code $windowCheck

if ($failureCount -eq 0 -and -not $SkipLaunch) {
    Write-Section 'ACTUAL APPLICATION LAUNCH'
    Write-Diagnostic 'The application will now start. Close it normally to finish diagnostics.'
    try {
        $applicationCode = @'
import os
import sys
sys.path.insert(0, os.environ["GEOWELD_SOURCE"])
from geoweld_prep.app import main
raise SystemExit(main())
'@
        $applicationCode | & $script:pythonExe -X faulthandler - 2>&1 |
            ForEach-Object { Write-Diagnostic ([string]$_) }
        $applicationExitCode = $LASTEXITCODE
        Write-Diagnostic "Application exit code: $applicationExitCode"
        if ($applicationExitCode -ne 0) {
            Write-Fail "Application returned exit code $applicationExitCode."
        }
        else {
            Write-Pass 'Application exited normally.'
        }
    }
    catch {
        Write-Fail "Application launch failed: $($_.Exception.Message)"
    }
}
elseif ($SkipLaunch) {
    Write-Section 'ACTUAL APPLICATION LAUNCH'
    Write-Diagnostic 'Skipped because -SkipLaunch was supplied.'
}
else {
    Write-Section 'ACTUAL APPLICATION LAUNCH'
    Write-Diagnostic 'Skipped because one or more preflight checks failed.'
}

$finalExitCode = 0
if ($failureCount -gt 0) { $finalExitCode = 1 }
Finish-Diagnostics -ExitCode $finalExitCode
