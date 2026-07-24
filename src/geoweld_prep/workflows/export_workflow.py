from __future__ import annotations

from pathlib import Path

from geoweld_prep.services.project_service import ProjectService, ProjectSession


def run_export(service: ProjectService, session: ProjectSession) -> tuple[Path, Path]:
    return service.export(session)

