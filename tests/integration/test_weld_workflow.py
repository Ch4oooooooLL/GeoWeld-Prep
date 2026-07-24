from __future__ import annotations

from pathlib import Path

from geoweld_prep.config import load_config
from geoweld_prep.domain.weld import WeldCandidateStatus, WeldType
from geoweld_prep.geometry.step_io import read_step
from geoweld_prep.services.project_service import ProjectService
from geoweld_prep.weld_creation import build_weld_surface
from geoweld_prep.weld_recognition import detect_weld_candidates


def test_standard_fixture_detects_builds_persists_and_exports_welds(tmp_path: Path) -> None:
    config = load_config()
    service = ProjectService(config)
    session = service.create(tmp_path / "weld_project", "Weld Workflow")
    service.import_step(session, Path("examples/geoweld_standard_test.step"))

    candidates, surfaces = service.detect_and_build_welds(session)
    parts_by_uid = {part.uid: part.source_name for part in session.parts}
    detected = {
        (
            candidate.weld_type,
            frozenset(
                (parts_by_uid[candidate.part_a_uid], parts_by_uid[candidate.part_b_uid])
            ),
        )
        for candidate in candidates
    }
    assert (
        WeldType.TEE,
        frozenset(("TEE_01_BASE", "TEE_01_WEB")),
    ) in detected
    assert (
        WeldType.TEE,
        frozenset(("TEE_02_BASE", "TEE_02_WEB")),
    ) in detected
    assert (
        WeldType.BUTT,
        frozenset(("BUTT_LEFT_PLATE", "BUTT_RIGHT_PLATE")),
    ) in detected
    assert (
        WeldType.LAP,
        frozenset(("LAP_LOWER_PLATE", "LAP_UPPER_PLATE")),
    ) in detected

    assert len(surfaces) == len(candidates)
    assert all(surface.valid and surface.area > 0 for surface in surfaces)
    candidates_by_uid = {candidate.uid: candidate for candidate in candidates}
    for surface in surfaces:
        candidate = candidates_by_uid[surface.candidate_uid]
        assert surface.step_name.startswith(f"SEAM_{candidate.weld_type.value.upper()}_")
        assert parts_by_uid[candidate.part_a_uid] in surface.step_name
        assert parts_by_uid[candidate.part_b_uid] in surface.step_name

    deleted_surface = surfaces[0]
    assert Path(deleted_surface.shape_ref).is_file()
    removed = service.delete_weld_surfaces(session, [deleted_surface.uid])
    assert removed == [deleted_surface]
    invalidated_uid = deleted_surface.candidate_uid
    assert all(
        surface.candidate_uid != invalidated_uid for surface in session.weld_surfaces
    )
    assert candidates_by_uid[invalidated_uid].status == WeldCandidateStatus.REJECTED
    assert Path(deleted_surface.shape_ref).is_file()
    deleted_step_path = service.export_welds(session)
    deleted_round_trip = read_step(deleted_step_path, tmp_path / "deleted_round_trip")
    deleted_complete = deleted_round_trip.assembly.children[0]
    deleted_seam = next(child for child in deleted_complete.children if child.name == "SEAM")
    assert len(deleted_seam.children) == len(candidates) - 1
    assert deleted_surface.step_name not in {
        part.source_name for part in deleted_round_trip.parts
    }
    service.review_weld_candidate(
        session, invalidated_uid, WeldCandidateStatus.ACCEPTED
    )
    surfaces = service.build_weld_surfaces(session)
    assert len(surfaces) == len(candidates)

    for legacy_name in (
        "model_weld.step",
        "model_weld.manifest.json",
        "model_weld.report.json",
    ):
        (session.project.path / "exports" / legacy_name).write_text("stale")
    step_path = service.export_welds(session)
    assert step_path.stat().st_size > 0
    assert step_path.name == "model_complete.step"
    assert [path.name for path in step_path.parent.iterdir()] == ["model_complete.step"]

    round_trip = read_step(step_path, tmp_path / "weld_round_trip")
    assert len(round_trip.parts) == len(session.parts) + len(candidates)
    assert len(round_trip.assembly.children) == 1
    complete_assembly = round_trip.assembly.children[0]
    assert complete_assembly.name == "GEOWELD_COMPLETE"
    seam_assembly = next(
        child for child in complete_assembly.children if child.name == "SEAM"
    )
    assert seam_assembly.name == "SEAM"
    assert len(seam_assembly.children) == len(candidates)
    exported_names = {part.source_name for part in round_trip.parts}
    assert {part.source_name for part in session.parts} <= exported_names
    assert {surface.step_name for surface in surfaces} <= exported_names

    reopened = service.open(session.project.path)
    assert len(reopened.weld_candidates) == len(candidates)
    assert len(reopened.weld_surfaces) == len(candidates)
    action_types = [
        action["action_type"] for action in service.database(reopened).load_actions()
    ]
    assert "detect_welds" in action_types
    assert "auto_accept_weld_candidates" in action_types
    assert "delete_weld_surfaces" in action_types
    assert "review_weld_candidate" in action_types
    assert "build_weld_surfaces" in action_types
    assert "export_welds" in action_types


def test_shell_only_fixture_detects_and_builds_all_three_weld_types(tmp_path: Path) -> None:
    config = load_config()
    imported = read_step(
        Path("examples/geoweld_midsurface_test.step"), tmp_path / "shell_cache"
    )
    _, candidates = detect_weld_candidates(
        imported.parts, imported.shape_store, config.weld
    )

    assert len(candidates) == 5
    assert {candidate.weld_type for candidate in candidates} == {
        WeldType.TEE,
        WeldType.BUTT,
        WeldType.LAP,
    }
    surfaces = [
        build_weld_surface(candidate, tmp_path / "weld_cache", config.geometry_quality)[0]
        for candidate in candidates
    ]
    assert all(surface.valid and surface.area > 0 for surface in surfaces)
