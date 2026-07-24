from __future__ import annotations

from pathlib import Path

from OCP.BRep import BRep_Builder
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopoDS import TopoDS_Compound

from geoweld_prep.config import load_config
from geoweld_prep.geometry.step_io import read_step
from geoweld_prep.geometry.tessellation import tessellate
from geoweld_prep.services.project_service import ProjectService


def make_step(path: Path) -> None:
    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)
    builder.Add(compound, BRepPrimAPI_MakeBox(100, 60, 4).Shape())
    builder.Add(compound, BRepPrimAPI_MakeCylinder(6, 25).Shape())
    writer = STEPControl_Writer()
    assert writer.Transfer(compound, STEPControl_AsIs) == IFSelect_RetDone
    assert writer.Write(str(path)) == IFSelect_RetDone


def test_v0_import_persist_preview_export_and_reload(tmp_path: Path) -> None:
    source = tmp_path / "fixture.step"
    make_step(source)
    config = load_config()
    service = ProjectService(config)
    session = service.create(tmp_path / "project", "V0 Test")
    result = service.import_step(session, source)
    assert len(result.parts) == 2
    assert all(part.geometry_fingerprint for part in result.parts)
    assert all(Path(part.source_shape_ref).is_file() for part in result.parts)
    meshes = [
        tessellate(part.uid, result.shape_store.get(part.uid), part.color, 0.5, 0.35)
        for part in result.parts
    ]
    assert all(mesh.triangles for mesh in meshes)

    step_path, manifest_path = service.export(session)
    assert step_path.stat().st_size > 0
    assert manifest_path.stat().st_size > 0
    reloaded = read_step(step_path, tmp_path / "reloaded")
    assert len(reloaded.parts) == 2

    reopened = service.open(session.project.path)
    assert len(reopened.parts) == 2
    assert reopened.project.state.value == "EXPORTED"

