from __future__ import annotations

import os
import sys
from pathlib import Path


def prepare_runtime() -> Path:
    """Validate that the application is running from the repository portable runtime."""
    executable = Path(sys.executable).resolve()
    repo_root = Path(__file__).resolve().parents[2]
    portable_root = (repo_root / "runtime" / "python").resolve()
    if portable_root not in executable.parents:
        if os.environ.get("GEOWELD_ALLOW_SYSTEM_PYTHON") != "1":
            raise RuntimeError(
                "GeoWeld Prep must use its project-local portable Python. "
                "Run scripts\\setup_portable.ps1, then launch run_geoweld.cmd."
            )
    os.environ.setdefault("QT_API", "pyside6")
    return repo_root

