from __future__ import annotations

import math
import json
from pathlib import Path

import pytest
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeVertex
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Compound
from OCP.XCAFDoc import XCAFDoc_DocumentTool
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

from geoweld_prep.geometry.step_io import _new_document, read_step
from geoweld_prep.geometry.tessellation import tessellate


def _assembly(shape_tool: object, name: str):
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    label = shape_tool.AddShape(compound, True)
    TDataStd_Name.Set_s(label, TCollection_ExtendedString(name))
    return label


def test_nested_hypermesh_component_locations_are_composed(tmp_path: Path) -> None:
    document = _new_document()
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    root = _assembly(shape_tool, "FRAME")
    module = _assembly(shape_tool, "FRONT_MODULE")
    definition = shape_tool.AddShape(BRepPrimAPI_MakeBox(2, 2, 2).Shape(), False)
    TDataStd_Name.Set_s(definition, TCollection_ExtendedString("BRACKET"))

    local_transform = gp_Trsf()
    local_transform.SetTranslation(gp_Vec(10, 0, 0))
    shape_tool.AddComponent(module, definition, TopLoc_Location(local_transform))
    parent_transform = gp_Trsf()
    parent_transform.SetRotation(
        gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), math.pi / 2
    )
    shape_tool.AddComponent(root, module, TopLoc_Location(parent_transform))
    shape_tool.UpdateAssemblies()

    step_path = tmp_path / "nested_hypermesh.step"
    writer = STEPCAFControl_Writer()
    assert writer.Transfer(document)
    assert writer.Write(str(step_path)) == IFSelect_RetDone

    imported = read_step(step_path, tmp_path / "cache")

    assert len(imported.parts) == 1
    assert imported.parts[0].centroid == pytest.approx((-1.0, 11.0, 1.0))
    assert imported.parts[0].bbox == pytest.approx((-2.0, 10.0, 0.0, 0.0, 12.0, 2.0), abs=2e-6)
    diagnostics = json.loads((tmp_path / "import_diagnostics.json").read_text(encoding="utf-8"))
    assert diagnostics["transfer_root_count"] == 1
    assert diagnostics["full_topology"]["solids"] == 1
    assert diagnostics["raw_transfer_topology"] == diagnostics["xde_topology"]
    assert diagnostics["recovered_unlabeled"] == {"faces": 0, "edges": 0, "vertices": 0}


def test_curve_only_step_detail_remains_visible(tmp_path: Path) -> None:
    edge = BRepBuilderAPI_MakeEdge(gp_Pnt(0, 0, 0), gp_Pnt(25, 5, 0)).Shape()
    step_path = tmp_path / "curve_detail.step"
    writer = STEPControl_Writer()
    assert writer.Transfer(edge, STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(step_path)) == IFSelect_RetDone

    imported = read_step(step_path, tmp_path / "curve_cache")
    part = imported.parts[0]
    mesh = tessellate(part.uid, imported.shape_store.get(part.uid), part.color, 0.5, 0.35)

    assert part.shape_type == "other"
    assert not mesh.triangles
    assert mesh.lines
    assert len(mesh.vertices) > 2


def test_standalone_datum_point_remains_visible() -> None:
    vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(12, 34, 56)).Shape()

    mesh = tessellate("DATUM", vertex, (255, 200, 80), 0.5, 0.35)

    assert mesh.points == [0]
    assert mesh.vertices == [(12.0, 34.0, 56.0)]
