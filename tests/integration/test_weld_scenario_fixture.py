from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape

from geoweld_prep.config import load_config
from geoweld_prep.domain.weld import WeldType
from geoweld_prep.geometry.step_io import read_step
from geoweld_prep.geometry.validity import is_valid_geometry
from geoweld_prep.services.project_service import ProjectService
from geoweld_prep.weld_creation import build_weld_surface
from geoweld_prep.weld_creation.topology_builder import (
    build_topology_view_data,
    feature_edge_diagnostics,
    feature_match_statistics,
    source_feature_statistics,
    topology_statistics,
)
from geoweld_prep.weld_recognition import detect_weld_candidates
from scripts.generate_weld_scenario_step import generate


def test_focused_weld_fixture_is_shell_only_and_preserves_engineering_gaps(
    tmp_path: Path,
) -> None:
    step_path = tmp_path / "weld_scenarios.step"
    manifest_path = tmp_path / "weld_scenarios.manifest.json"
    generate(step_path, manifest_path)

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["geometry_representation"] == "shell_only"
    assert manifest["case_count"] == 7
    assert manifest["part_count"] == 16
    assert [group["feature_id"] for group in manifest["feature_groups"]] == [
        f"FEATURE_{index:02d}" for index in range(1, 8)
    ]

    result = read_step(step_path, tmp_path / "cache")
    assert len(result.parts) == 16
    assert {part.shape_type for part in result.parts} == {"shell"}
    focused_assembly = result.assembly.children[0]
    assert focused_assembly.name == "GEOWELD_FOCUSED_WELD_SCENARIOS"
    assert [group.name for group in focused_assembly.children] == [
        "FEATURE_01_SIMPLE_T",
        "FEATURE_02_FOLDED_T",
        "FEATURE_03_TRIANGLE_THREE_T",
        "FEATURE_04_IRREGULAR_PERFORATED_LAP",
        "FEATURE_05_UNEQUAL_PARALLEL_EDGE_LAP",
        "FEATURE_06_TUBE_THROUGH_HOLE",
        "FEATURE_07_CYLINDER_FIN_GENERALIZED_T",
    ]
    assert [len(group.children) for group in focused_assembly.children] == [2, 2, 4, 2, 2, 2, 2]
    for shape in result.shape_store.shapes.values():
        assert not TopExp_Explorer(shape, TopAbs_SOLID).More()

    by_name = {part.source_name: part for part in result.parts}

    def distance(first_name: str, second_name: str) -> float:
        first = result.shape_store.get(by_name[first_name].uid)
        second = result.shape_store.get(by_name[second_name].uid)
        return BRepExtrema_DistShapeShape(first, second).Value()

    assert distance("SC01_SIMPLE_T_BASE", "SC01_SIMPLE_T_WEB") == pytest.approx(1.5)
    assert distance(
        "SC02_FOLDED_T_BASE", "SC02_FOLDED_T_PROFILE_WEB"
    ) == pytest.approx(1.5)
    for index in range(1, 4):
        assert distance(
            "SC03_TRIANGLE_BASE", f"SC03_TRIANGLE_WEB_{index}"
        ) == pytest.approx(1.5)

    assert distance(
        "SC04_LAP_LARGE_PLANE", "SC04_LAP_SMALL_IRREGULAR_PERFORATED"
    ) == pytest.approx(2.5)
    perforated = by_name["SC04_LAP_SMALL_IRREGULAR_PERFORATED"]
    assert perforated.face_count == 1
    assert perforated.edge_count == 22  # 10 outer edges plus 12 circular holes.

    assert distance(
        "SC05_EDGE_LAP_LONG_PLANE", "SC05_EDGE_LAP_SHORT_PLANE"
    ) == pytest.approx(2.5)
    long_plane = by_name["SC05_EDGE_LAP_LONG_PLANE"]
    short_plane = by_name["SC05_EDGE_LAP_SHORT_PLANE"]
    assert long_plane.bbox[4] - long_plane.bbox[1] == pytest.approx(50.0, abs=1e-5)
    assert short_plane.bbox[4] - short_plane.bbox[1] == pytest.approx(30.0, abs=1e-5)
    assert long_plane.bbox[3] - short_plane.bbox[0] == pytest.approx(1.0, abs=1e-5)

    assert distance(
        "SC06_PLANE_WITH_R10_HOLE", "SC06_R7_TUBE_SURFACE"
    ) == pytest.approx(3.0)
    assert distance(
        "SC07_CYLINDER_SURFACE_R20", "SC07_RADIAL_FIN"
    ) == pytest.approx(1.5)

    expected_edge_distance = math.hypot(2.5, 1.0)
    edge_lap = manifest["expected_geometry"]["05_unequal_parallel_edge_lap"]
    assert edge_lap["normal_gap"] == 2.5
    assert edge_lap["corresponding_edge_distance"] == pytest.approx(
        expected_edge_distance
    )


def test_requested_features_use_projected_boundaries_and_build_continuous_shells(
    tmp_path: Path,
) -> None:
    imported = read_step(
        Path("examples/geoweld_weld_scenarios.step"), tmp_path / "projection_cache"
    )
    config = load_config()
    _, candidates = detect_weld_candidates(
        imported.parts, imported.shape_store, config.weld
    )
    names = {part.uid: part.source_name for part in imported.parts}
    by_pair = {
        frozenset((names[item.part_a_uid], names[item.part_b_uid])): item
        for item in candidates
    }
    expected = {
        frozenset(("SC01_SIMPLE_T_BASE", "SC01_SIMPLE_T_WEB")): (
            WeldType.TEE,
            "projected_boundary",
            1,
        ),
        frozenset(("SC02_FOLDED_T_BASE", "SC02_FOLDED_T_PROFILE_WEB")): (
            WeldType.TEE,
            "projected_boundary",
            3,
        ),
        frozenset(
            ("SC04_LAP_LARGE_PLANE", "SC04_LAP_SMALL_IRREGULAR_PERFORATED")
        ): (WeldType.LAP, "projected_overlap_boundary", 22),
        frozenset(("SC05_EDGE_LAP_LONG_PLANE", "SC05_EDGE_LAP_SHORT_PLANE")): (
            WeldType.LAP,
            "edge_common_bridge",
            1,
        ),
        frozenset(("SC06_PLANE_WITH_R10_HOLE", "SC06_R7_TUBE_SURFACE")): (
            WeldType.TEE,
            "projected_boundary",
            1,
        ),
        frozenset(("SC07_CYLINDER_SURFACE_R20", "SC07_RADIAL_FIN")): (
            WeldType.TEE,
            "projected_boundary",
            1,
        ),
    }
    assert expected.keys() <= by_pair.keys()

    folded_t = by_pair[
        frozenset(("SC02_FOLDED_T_BASE", "SC02_FOLDED_T_PROFILE_WEB"))
    ]
    folded_strips = folded_t.evidence["projection_strips"]
    source_feature_points = {
        tuple(round(value, 6) for value in point)
        for strip in folded_strips
        for point in (strip["source_points"][0], strip["source_points"][-1])
    }
    target_feature_points = {
        tuple(round(value, 6) for value in point)
        for strip in folded_strips
        for point in (strip["target_points"][0], strip["target_points"][-1])
    }
    assert source_feature_points == {
        (150.0, 35.0, 1.5),
        (194.485338, 35.0, 1.5),
        (212.485338, 35.0, 15.5),
        (260.0, 35.0, 15.5),
    }
    assert target_feature_points == {
        (150.0, 35.0, 0.0),
        (195.0, 35.0, 0.0),
        (213.0, 35.0, 14.0),
        (260.0, 35.0, 14.0),
    }

    for pair, (weld_type, mode, strip_count) in expected.items():
        candidate = by_pair[pair]
        assert candidate.weld_type == weld_type
        assert candidate.evidence["surface_mode"] == mode
        assert len(candidate.evidence["projection_strips"]) == strip_count
        surface, shape = build_weld_surface(
            candidate, tmp_path / "weld_surfaces", config.geometry_quality
        )
        assert surface.valid
        assert surface.area > config.geometry_quality.min_face_area

        face_count = 0
        face_explorer = TopExp_Explorer(shape, TopAbs_FACE)
        while face_explorer.More():
            face_count += 1
            face_explorer.Next()
        assert face_count == strip_count

        if face_count > 1:
            edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
            TopExp.MapShapesAndAncestors_s(
                shape, TopAbs_EDGE, TopAbs_FACE, edge_faces
            )
            assert any(
                edge_faces.FindFromIndex(index).Size() >= 2
                for index in range(1, edge_faces.Extent() + 1)
            )

    perforated = by_pair[
        frozenset(("SC04_LAP_LARGE_PLANE", "SC04_LAP_SMALL_IRREGULAR_PERFORATED"))
    ]
    assert sum(
        bool(strip["closed"])
        for strip in perforated.evidence["projection_strips"]
    ) == 12
    partial_overlap = by_pair[
        frozenset(("SC05_EDGE_LAP_LONG_PLANE", "SC05_EDGE_LAP_SHORT_PLANE"))
    ]
    assert partial_overlap.evidence["overlap_area"] == pytest.approx(30.0)
    assert partial_overlap.evidence["path_length"] == pytest.approx(30.0)
    partial_surface, _ = build_weld_surface(
        partial_overlap, tmp_path / "partial_edge_weld", config.geometry_quality
    )
    assert partial_surface.area == pytest.approx(
        30.0 * math.hypot(2.5, 1.0), rel=1e-6
    )


def test_complete_shell_export_has_valid_shared_topology(tmp_path: Path) -> None:
    config = load_config()
    service = ProjectService(config)
    session = service.create(tmp_path / "connected_project", "Connected topology")
    service.import_step(session, Path("examples/geoweld_weld_scenarios.step"))
    candidates, surfaces = service.detect_and_build_welds(session)

    assert len(candidates) == len(surfaces) == 11
    assert {candidate.topology_mode for candidate in candidates} == {"shared"}

    step_path = service.export_welds(session)
    assert [item.name for item in step_path.parent.iterdir()] == [
        "model_complete.step"
    ]
    reloaded = read_step(step_path, tmp_path / "connected_round_trip")
    assert len(reloaded.parts) == 1
    assert reloaded.parts[0].source_name == "GEOWELD_CONNECTED_TOPOLOGY"
    assert reloaded.parts[0].warnings == []

    connected = reloaded.shape_store.get(reloaded.parts[0].uid)
    assert is_valid_geometry(connected, allow_non_manifold_surface=True)
    statistics = topology_statistics(connected)
    assert statistics.shared_edge_count >= 2 * len(surfaces)
    assert statistics.non_manifold_edge_count > 0
    feature_matches = feature_match_statistics(
        connected,
        [session.shape_store.get(part.uid) for part in session.parts],
        [session.weld_shape_store.get(surface.uid) for surface in surfaces],
        1e-5,
    )
    # Feature 2 contributes all six source/target rails once its fold endpoint
    # is snapped to the original base feature edge (the old projection lost one).
    assert feature_matches.rail_edge_count == 64
    assert (
        feature_matches.equivalent_rail_edge_count
        == feature_matches.rail_edge_count
    )
    assert feature_matches.max_equivalence_error <= 1e-5
    assert feature_matches.shared_rail_edge_count == feature_matches.rail_edge_count
    source_features = source_feature_statistics(
        connected,
        [session.shape_store.get(part.uid) for part in session.parts],
        [session.weld_shape_store.get(surface.uid) for surface in surfaces],
    )
    assert source_features.max_forward_error <= 1e-5
    assert source_features.max_reverse_error <= 1e-5
    assert source_features.relative_area_error <= 1e-8
    assert source_features.surface_type_mismatch_count == 0
    topology_view = build_topology_view_data(
        connected,
        [session.shape_store.get(part.uid) for part in session.parts],
        [session.weld_shape_store.get(surface.uid) for surface in surfaces],
    )
    categories = {line.category for line in topology_view.polylines}
    assert "feature_two_face" in categories
    assert "feature_three_face" in categories
    assert "feature_equivalent" not in categories
    assert "feature_failed" not in categories

    diagnostics = feature_edge_diagnostics(
        connected,
        [session.shape_store.get(part.uid) for part in session.parts],
        [session.weld_shape_store.get(surface.uid) for surface in surfaces],
        1e-5,
    )
    part_names = {part.uid: part.source_name for part in session.parts}
    folded_t_index = next(
        index
        for index, surface in enumerate(surfaces)
        if surface.candidate_uid == next(
            candidate.uid
            for candidate in candidates
            if {
                part_names[candidate.part_a_uid],
                part_names[candidate.part_b_uid],
            }
            == {"SC02_FOLDED_T_BASE", "SC02_FOLDED_T_PROFILE_WEB"}
        )
    )
    folded_t_counts = sorted(
        item.adjacent_face_count
        for item in diagnostics
        if item.weld_shape_index == folded_t_index
    )
    assert folded_t_counts == [2, 2, 2, 3, 3, 3]

    perforated_lap_index = next(
        index
        for index, surface in enumerate(surfaces)
        if surface.candidate_uid == next(
            candidate.uid
            for candidate in candidates
            if {
                part_names[candidate.part_a_uid],
                part_names[candidate.part_b_uid],
            }
            == {
                "SC04_LAP_LARGE_PLANE",
                "SC04_LAP_SMALL_IRREGULAR_PERFORATED",
            }
        )
    )
    perforated_lap_counts = sorted(
        item.adjacent_face_count
        for item in diagnostics
        if item.weld_shape_index == perforated_lap_index
    )
    assert perforated_lap_counts == [2] * 22 + [3] * 22
