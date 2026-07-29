from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "diagnose_startup.ps1"
LAUNCHER = REPO_ROOT / "diagnose_startup.cmd"
APP_LAUNCHER = REPO_ROOT / "run_geoweld.cmd"
PYTHON_LAUNCHER = REPO_ROOT / "geoweld_launcher.py"


def _powershell() -> str:
    executable = shutil.which("powershell") or shutil.which("pwsh")
    assert executable is not None
    return executable


def test_diagnostic_script_has_valid_powershell_syntax() -> None:
    command = (
        "$errors = $null; "
        f"[void][System.Management.Automation.Language.Parser]::ParseFile('{SCRIPT}', "
        "[ref]$null, [ref]$errors); "
        "if ($errors.Count) { $errors | ForEach-Object { Write-Error $_ }; exit 1 }"
    )
    result = subprocess.run(
        [_powershell(), "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_diagnostic_script_keeps_logs_when_runtime_is_missing(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            _powershell(),
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(SCRIPT),
            "-SourceRoot",
            str(tmp_path),
            "-SkipLaunch",
            "-NoPause",
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert "python.exe" in (result.stdout + result.stderr)
    logs = list((tmp_path / "diagnostics").glob("startup-diagnostic-*.log"))
    assert len(logs) == 1
    assert "FAIL" in logs[0].read_text(encoding="utf-8-sig")


def test_diagnostic_script_checks_gui_and_geometry_dependencies() -> None:
    content = SCRIPT.read_text(encoding="utf-8-sig")

    assert "PySide6" in content
    assert "OCP" in content
    assert "MainWindow" in content
    assert "QT_DEBUG_PLUGINS" in content


def test_double_click_launcher_always_pauses_after_powershell_returns() -> None:
    content = LAUNCHER.read_text(encoding="utf-8-sig").lower()

    assert "executionpolicy bypass" in content
    assert "diagnose_startup.ps1" in content
    assert "-nopause" in content
    assert "pause" in content


def test_logger_does_not_use_repeated_add_content_and_has_temp_fallback() -> None:
    content = SCRIPT.read_text(encoding="utf-8-sig")

    assert "Add-Content" not in content
    assert "FileShare" in content
    assert "Fallback diagnostic log" in content
    assert "GetTempPath" in content


def test_app_launcher_uses_spawn_safe_file_and_inserts_source_path() -> None:
    command = APP_LAUNCHER.read_text(encoding="utf-8-sig")
    content = PYTHON_LAUNCHER.read_text(encoding="utf-8-sig")

    assert "geoweld_launcher.py" in command
    assert "GEOWELD_SOURCE" in content
    assert "sys.path.insert" in content
    assert "PYTHONPATH=" not in command


def test_diagnostics_bootstraps_source_path_before_importing_main_window() -> None:
    content = SCRIPT.read_text(encoding="utf-8-sig")

    assert '$env:GEOWELD_SOURCE = $sourceDirectory' in content
    assert 'sys.path.insert(0, os.environ["GEOWELD_SOURCE"])' in content


def test_portable_setup_writes_relative_source_path_to_embedded_pth() -> None:
    content = (REPO_ROOT / "scripts" / "setup_portable.ps1").read_text(encoding="utf-8-sig")

    assert "..\\..\\src" in content
