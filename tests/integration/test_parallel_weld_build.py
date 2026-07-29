from __future__ import annotations

from pathlib import Path

from geoweld_prep.config import load_config
from geoweld_prep.domain.part import PartRecord
from geoweld_prep.domain.weld import WeldCandidate, WeldCandidateStatus, WeldType
from geoweld_prep.geometry.step_io import read_step
from geoweld_prep.services.project_service import ProjectService
from geoweld_prep.weld_recognition import detect_weld_candidates


def _part(uid: str) -> PartRecord:
    return PartRecord(
        uid=uid,
        source_name=uid,
        assembly_path=f"/{uid}",
        source_shape_ref="",
        working_shape_ref="",
        bbox=(0.0, 0.0, 0.0, 20.0, 20.0, 1.0),
        centroid=(10.0, 10.0, 0.5),
        volume=400.0,
        area=880.0,
    )


def test_configured_process_workers_build_and_reload_surfaces(tmp_path: Path) -> None:
    config = load_config()
    config.weld.parallel_workers = 2
    service = ProjectService(config)
    session = service.create(tmp_path / "parallel_build", "Parallel build")
    session.parts = [_part("A"), _part("B")]
    session.weld_candidates = [
        WeldCandidate(
            uid=f"WELD_{index}",
            weld_type=WeldType.TEE,
            part_a_uid="A",
            part_b_uid="B",
            path_points=[(0.0, float(index * 10), 0.0), (20.0, float(index * 10), 0.0)],
            confidence=1.0,
            status=WeldCandidateStatus.ACCEPTED,
            evidence={"strip_offset_axis": 1},
        )
        for index in range(2)
    ]

    surfaces = service.build_weld_surfaces(session)

    assert len(surfaces) == 2
    assert all(surface.status == "built" and Path(surface.shape_ref).is_file() for surface in surfaces)
    assert set(session.weld_shape_store.shapes) == {surface.uid for surface in surfaces}


def test_configured_process_detection_matches_serial_results(tmp_path: Path) -> None:
    imported = read_step(
        Path("examples/geoweld_midsurface_test.step"), tmp_path / "part_cache"
    )
    config = load_config().weld

    serial = detect_weld_candidates(
        imported.parts,
        imported.shape_store,
        config.model_copy(update={"parallel_workers": 1}),
    )
    parallel = detect_weld_candidates(
        imported.parts,
        imported.shape_store,
        config.model_copy(update={"parallel_workers": 2}),
    )

    assert [item.to_dict() for item in parallel[0]] == [item.to_dict() for item in serial[0]]
    assert [item.to_dict() for item in parallel[1]] == [item.to_dict() for item in serial[1]]
