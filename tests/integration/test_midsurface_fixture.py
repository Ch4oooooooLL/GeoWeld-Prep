from __future__ import annotations

import json
from pathlib import Path

import pytest
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

from geoweld_prep.geometry.step_io import read_step
from scripts.generate_midsurface_test_step import generate


def test_midsurface_fixture_contains_only_shells_and_covers_all_cases(tmp_path: Path) -> None:
    step_path = tmp_path / "midsurface.step"
    manifest_path = tmp_path / "midsurface.manifest.json"
    generate(step_path, manifest_path)

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["geometry_representation"] == "shell_only"
    assert manifest["expected_solid_count"] == 0
    assert manifest["case_count"] == 15
    assert manifest["part_count"] == 23
    assert manifest["relation_geometry_mm"]["08_two_tee"]["midsurface_gap"] == 1.5
    assert manifest["relation_geometry_mm"]["10_lap"]["midsurface_gap"] == 2.8

    result = read_step(step_path, tmp_path / "cache")
    assert len(result.parts) == 23
    assert {part.shape_type for part in result.parts} == {"shell"}
    for shape in result.shape_store.shapes.values():
        assert not TopExp_Explorer(shape, TopAbs_SOLID).More()

    l_bend = next(part for part in result.parts if part.source_name == "MID_SHEET_L_BEND")
    explorer = TopExp_Explorer(result.shape_store.get(l_bend.uid), TopAbs_FACE)
    cylinder_faces = 0
    while explorer.More():
        face = TopoDS.Face_s(explorer.Current())
        cylinder_faces += BRepAdaptor_Surface(face).GetType() == GeomAbs_Cylinder
        explorer.Next()
    assert cylinder_faces >= 1

    perforated = next(
        part
        for part in result.parts
        if part.source_name == "MID_SHEET_BEND_ROUND_AND_SLOT_HOLES"
    )
    # Count unique OCCT edges; repeated face-use occurrences are not new topology.
    assert perforated.edge_count >= 13

    by_name = {part.source_name: part for part in result.parts}
    rib_gap = (
        by_name["MID_RIB_INDEPENDENT_STIFFENER"].bbox[2]
        - by_name["MID_RIB_MAIN_PLATE"].bbox[5]
    )
    tee_01_gap = by_name["MID_TEE_01_WEB"].bbox[2] - by_name["MID_TEE_01_BASE"].bbox[5]
    tee_02_gap = by_name["MID_TEE_02_WEB"].bbox[2] - by_name["MID_TEE_02_BASE"].bbox[5]
    butt_edge_gap = (
        by_name["MID_BUTT_RIGHT_PLATE"].bbox[0] - by_name["MID_BUTT_LEFT_PLATE"].bbox[3]
    )
    lap_midplane_gap = (
        by_name["MID_LAP_UPPER_PLATE"].bbox[2] - by_name["MID_LAP_LOWER_PLATE"].bbox[5]
    )
    assert rib_gap == pytest.approx(1.5, abs=1e-5)
    assert tee_01_gap == pytest.approx(1.5, abs=1e-5)
    assert tee_02_gap == pytest.approx(1.5, abs=1e-5)
    assert butt_edge_gap == pytest.approx(0.8, abs=1e-5)
    assert lap_midplane_gap == pytest.approx(2.8, abs=1e-5)
