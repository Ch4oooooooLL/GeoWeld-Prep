from __future__ import annotations

import json
from pathlib import Path

from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

from geoweld_prep.geometry.step_io import read_step
from scripts.generate_standard_test_step import generate


def test_standard_fixture_covers_spec_section_30_and_round_trips(tmp_path: Path) -> None:
    step_path = tmp_path / "standard.step"
    manifest_path = tmp_path / "standard.manifest.json"
    generate(step_path, manifest_path)

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["case_count"] == 15
    assert manifest["part_count"] == 23

    result = read_step(step_path, tmp_path / "cache")
    assert len(result.parts) == 23
    names = {part.source_name for part in result.parts}
    assert "FASTENER_BOLT_M10" in names
    assert "TEE_01_BASE" in names
    assert "BUTT_LEFT_PLATE" in names
    assert "LAP_UPPER_PLATE" in names
    assert "ANOMALY_VARIABLE_THICKNESS_WEDGE" in names

    open_shell = next(part for part in result.parts if part.source_name == "DEFECT_OPEN_BOX_SHELL")
    assert open_shell.shape_type == "shell"

    l_bend = next(part for part in result.parts if part.source_name == "SHEET_L_BEND")
    explorer = TopExp_Explorer(result.shape_store.get(l_bend.uid), TopAbs_FACE)
    cylinder_faces = 0
    while explorer.More():
        face = TopoDS.Face_s(explorer.Current())
        cylinder_faces += BRepAdaptor_Surface(face).GetType() == GeomAbs_Cylinder
        explorer.Next()
    assert cylinder_faces >= 2
