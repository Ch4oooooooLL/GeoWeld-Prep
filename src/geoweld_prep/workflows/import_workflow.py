from __future__ import annotations

from pathlib import Path

from geoweld_prep.geometry.step_io import ImportResult
from geoweld_prep.services.project_service import ProjectService, ProjectSession


def run_import(
    service: ProjectService, session: ProjectSession, source: Path
) -> ImportResult:
    return service.import_step(session, source)

