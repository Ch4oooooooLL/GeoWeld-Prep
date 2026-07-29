from __future__ import annotations

import shutil
import subprocess
import zipfile
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SCRIPT = REPO_ROOT / "scripts" / "package_runtime.ps1"
CODE_SCRIPT = REPO_ROOT / "scripts" / "package_code.ps1"


def _powershell() -> str:
    executable = shutil.which("powershell") or shutil.which("pwsh")
    assert executable is not None, "PowerShell is required to test the Windows packaging script"
    return executable


def test_packaging_scripts_have_valid_powershell_syntax() -> None:
    for script in (RUNTIME_SCRIPT, CODE_SCRIPT):
        command = (
            "$errors = $null; "
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{script}', "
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


def test_runtime_packaging_reports_a_missing_portable_runtime(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    output = tmp_path / "output"

    result = subprocess.run(
        [
            _powershell(),
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(RUNTIME_SCRIPT),
            "-SourceRoot",
            str(tmp_path),
            "-OutputDirectory",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert "portable runtime" in (result.stdout + result.stderr).lower()
    assert not output.exists()


def test_runtime_is_distributed_as_a_plain_directory_without_zip_archives() -> None:
    script = RUNTIME_SCRIPT.read_text(encoding="utf-8-sig")

    assert "CreateFromDirectory" not in script
    assert "Get-ChildItem" in script and "*.zip" in script
    assert "runtime directory" in script.lower()
    assert "'*.pyc'" not in script
    assert "tar.exe" in script
    assert ".tar.gz" in script


def test_portable_setup_unpacks_the_embedded_standard_library() -> None:
    script = (REPO_ROOT / "scripts" / "setup_portable.ps1").read_text(encoding="utf-8-sig")

    assert "Expand-Archive" in script
    assert "python*.zip" in script
    assert "'Lib'" in script


def test_code_packaging_does_not_require_a_runtime(tmp_path: Path) -> None:
    source = tmp_path / "source"
    (source / "src" / "example").mkdir(parents=True)
    (source / "src" / "example" / "__init__.py").write_text("", encoding="utf-8")
    (source / "run_geoweld.cmd").write_text("@echo off\n", encoding="ascii")
    (source / "geoweld_launcher.py").write_text("# launcher\n", encoding="ascii")
    (source / "diagnose_startup.ps1").write_text("Write-Host diagnostics\n", encoding="utf-8")
    (source / "diagnose_startup.cmd").write_text("@echo off\npause\n", encoding="ascii")
    (source / "pyproject.toml").write_text(
        '[project]\nname = "example"\nversion = "1.2.3"\n', encoding="utf-8"
    )
    output = tmp_path / "output"

    result = subprocess.run(
        [
            _powershell(),
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(CODE_SCRIPT),
            "-SourceRoot",
            str(source),
            "-OutputDirectory",
            str(output),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    archives = list(output.glob("GeoWeld-Prep-code-1.2.3-????????-??????.zip"))
    assert len(archives) == 1
    archive = archives[0]
    assert archive.is_file()
    assert not Path(f"{archive}.sha256").read_text().startswith("  ")
    with zipfile.ZipFile(archive) as package:
        assert "GeoWeld-Prep/src/example/__init__.py" in {
            name.replace("\\", "/") for name in package.namelist()
        }
        assert "GeoWeld-Prep/diagnose_startup.ps1" in {
            name.replace("\\", "/") for name in package.namelist()
        }
        assert "GeoWeld-Prep/diagnose_startup.cmd" in {
            name.replace("\\", "/") for name in package.namelist()
        }
        assert "GeoWeld-Prep/geoweld_launcher.py" in {
            name.replace("\\", "/") for name in package.namelist()
        }
        assert not any("/runtime/" in name.replace("\\", "/") for name in package.namelist())
