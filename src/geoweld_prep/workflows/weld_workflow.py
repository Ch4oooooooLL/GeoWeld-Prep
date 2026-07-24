from __future__ import annotations

from pathlib import Path

from geoweld_prep.domain.weld import WeldCandidate, WeldCandidateStatus, WeldSurfaceRecord
from geoweld_prep.services.project_service import ProjectService, ProjectSession


def run_weld_detection(
    service: ProjectService, session: ProjectSession
) -> list[WeldCandidate]:
    return service.detect_welds(session)


def accept_weld_candidates(
    service: ProjectService, session: ProjectSession, candidate_uids: list[str]
) -> list[WeldCandidate]:
    accepted = []
    for candidate_uid in candidate_uids:
        accepted.append(
            service.review_weld_candidate(
                session, candidate_uid, WeldCandidateStatus.ACCEPTED
            )
        )
    return accepted


def run_weld_creation(
    service: ProjectService, session: ProjectSession
) -> list[WeldSurfaceRecord]:
    return service.build_weld_surfaces(session)


def run_weld_export(
    service: ProjectService, session: ProjectSession
) -> Path:
    return service.export_welds(session)
