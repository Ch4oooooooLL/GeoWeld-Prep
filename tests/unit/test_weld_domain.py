from __future__ import annotations

from geoweld_prep.domain.weld import (
    WeldCandidate,
    WeldCandidateStatus,
    WeldSurfaceRecord,
    WeldType,
)
from geoweld_prep.weld_creation import weld_surface_step_name


def test_weld_records_round_trip_through_json_compatible_dicts() -> None:
    candidate = WeldCandidate(
        uid="WELD_1",
        weld_type=WeldType.TEE,
        part_a_uid="PART_A",
        part_b_uid="PART_B",
        path_points=[(0.0, 0.0, 0.0), (20.0, 0.0, 0.0)],
        confidence=0.9,
        status=WeldCandidateStatus.ACCEPTED,
        evidence={"minimum_gap": 0.2},
    )
    surface = WeldSurfaceRecord(
        uid="WS_1",
        candidate_uid=candidate.uid,
        weld_type=WeldType.TEE,
        step_name="WS_TEE_WELD_1",
        shape_ref="WS_1.brep",
        area=80.0,
        min_edge_length=4.0,
        valid=True,
    )

    assert WeldCandidate.from_dict(candidate.to_dict()) == candidate
    assert WeldSurfaceRecord.from_dict(surface.to_dict()) == surface


def test_seam_component_name_contains_both_connected_part_names() -> None:
    candidate = WeldCandidate(
        uid="WELD_ABC123",
        weld_type=WeldType.BUTT,
        part_a_uid="PART_A",
        part_b_uid="PART_B",
        path_points=[(0.0, 0.0, 0.0), (20.0, 0.0, 0.0)],
        confidence=1.0,
    )

    name = weld_surface_step_name(candidate, ("左侧 板", "RIGHT/PLATE"))

    assert name == "SEAM_BUTT_左侧_板__RIGHT_PLATE_ABC123"
