from __future__ import annotations

from pathlib import Path

from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.STEPCAFControl import STEPCAFControl_Reader, STEPCAFControl_Writer
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDF import TDF_LabelSequence
from OCP.TDataStd import TDataStd_Name
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape
from OCP.XCAFDoc import XCAFDoc_ColorType, XCAFDoc_DocumentTool

from geoweld_prep.domain.assembly import AssemblyNode
from geoweld_prep.domain.part import PartRecord
from geoweld_prep.domain.weld import WeldSurfaceRecord, WeldType
from geoweld_prep.geometry.step_io import ShapeStore, _new_document
from geoweld_prep.geometry.validity import is_valid_geometry
from geoweld_prep.utils.exceptions import GeometryExportError
from geoweld_prep.weld_creation.topology_builder import (
    build_connected_topology,
    feature_match_statistics,
    source_feature_statistics,
)


WELD_COLORS: dict[WeldType, tuple[int, int, int]] = {
    WeldType.TEE: (230, 75, 75),
    WeldType.BUTT: (70, 150, 235),
    WeldType.LAP: (245, 175, 55),
}


def _empty_assembly(shape_tool: object, name: str) -> object:
    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)
    assembly = shape_tool.NewShape()
    shape_tool.SetShape(assembly, compound)
    TDataStd_Name.Set_s(assembly, TCollection_ExtendedString(name))
    return assembly


def _set_color(color_tool: object, label: object, rgb: tuple[int, int, int]) -> None:
    red, green, blue = (channel / 255.0 for channel in rgb)
    color_tool.SetColor(
        label,
        Quantity_Color(red, green, blue, Quantity_TOC_RGB),
        XCAFDoc_ColorType.XCAFDoc_ColorSurf,
    )


def _shape_distance(first: TopoDS_Shape, second: TopoDS_Shape) -> float:
    calculator = BRepExtrema_DistShapeShape(first, second)
    calculator.Perform()
    if not calculator.IsDone() or calculator.NbSolution() == 0:
        return float("inf")
    return float(calculator.Value())


def _label_connected_faces(
    shape_tool: object,
    color_tool: object,
    definition: object,
    connected: TopoDS_Shape,
    owners: list[tuple[str, tuple[int, int, int], TopoDS_Shape]],
) -> None:
    explorer = TopExp_Explorer(connected, TopAbs_FACE)
    ordinal = 0
    while explorer.More():
        ordinal += 1
        face = TopoDS.Face_s(explorer.Current())
        properties = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, properties)
        center = properties.CentreOfMass()
        vertex = BRepBuilderAPI_MakeVertex(center).Vertex()
        name, color, _ = min(
            owners,
            key=lambda owner: _shape_distance(vertex, owner[2]),
        )
        label = shape_tool.AddSubShape(definition, face)
        TDataStd_Name.Set_s(
            label,
            TCollection_ExtendedString(f"{name}__FACE_{ordinal:04d}"),
        )
        _set_color(color_tool, label, color)
        explorer.Next()


def _validate_connected_step(
    path: Path,
    source_shapes: list[TopoDS_Shape],
    weld_shapes: list[TopoDS_Shape],
    tolerance: float = 1e-5,
) -> None:
    """Reject a STEP that moved feature rails or broke its shell geometry."""
    document = _new_document()
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(True)
    prior_non_manifold = Interface_Static.IVal_s("read.step.nonmanifold")
    try:
        Interface_Static.SetIVal_s("read.step.nonmanifold", 1)
        if (
            reader.ReadFile(str(path)) != IFSelect_RetDone
            or not reader.Transfer(document)
        ):
            raise GeometryExportError("Connected STEP round-trip read failed.")
    finally:
        Interface_Static.SetIVal_s("read.step.nonmanifold", prior_non_manifold)
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    exported = shape_tool.GetOneShape()
    if exported.IsNull() or not is_valid_geometry(
        exported, allow_non_manifold_surface=True
    ):
        raise GeometryExportError("Connected STEP round-trip geometry is invalid.")
    matches = feature_match_statistics(
        exported, source_shapes, weld_shapes, tolerance
    )
    if matches.equivalent_rail_edge_count < matches.rail_edge_count:
        raise GeometryExportError(
            "Connected STEP moved or lost one or more weld feature edges."
        )
    source_features = source_feature_statistics(
        exported, source_shapes, weld_shapes
    )
    if (
        source_features.max_forward_error > tolerance
        or source_features.max_reverse_error > tolerance
        or source_features.relative_area_error > 1e-8
        or source_features.surface_type_mismatch_count > 0
    ):
        raise GeometryExportError(
            "Connected STEP changed a primary imported-surface feature."
        )


def write_complete_step(
    path: Path,
    assembly_tree: AssemblyNode,
    parts: list[PartRecord],
    source_store: ShapeStore,
    surfaces: list[WeldSurfaceRecord],
    weld_store: ShapeStore,
) -> None:
    """Write source geometry and weld surfaces into one complete STEP."""
    if not surfaces:
        raise GeometryExportError("There are no weld surfaces to export.")
    path.parent.mkdir(parents=True, exist_ok=True)
    document = _new_document()
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    color_tool = XCAFDoc_DocumentTool.ColorTool_s(document.Main())
    root = _empty_assembly(shape_tool, "GEOWELD_COMPLETE")
    if all(part.shape_type == "shell" for part in parts):
        connected, _ = build_connected_topology(
            parts, source_store, surfaces, weld_store
        )
        definition = shape_tool.AddShape(connected, False)
        connected_name = "GEOWELD_CONNECTED_TOPOLOGY"
        TDataStd_Name.Set_s(definition, TCollection_ExtendedString(connected_name))
        component = shape_tool.AddComponent(root, definition, TopLoc_Location())
        TDataStd_Name.Set_s(component, TCollection_ExtendedString(connected_name))
        owners = [
            (part.source_name, part.color, source_store.get(part.uid))
            for part in parts
        ] + [
            (
                surface.step_name,
                WELD_COLORS[surface.weld_type],
                weld_store.get(surface.uid),
            )
            for surface in surfaces
            if surface.status == "built"
        ]
        _label_connected_faces(
            shape_tool, color_tool, definition, connected, owners
        )
        shape_tool.UpdateAssemblies()
        temporary_path = path.with_name(f".{path.stem}.tmp{path.suffix}")
        prior_non_manifold = Interface_Static.IVal_s("write.step.nonmanifold")
        try:
            # XDE non-manifold mode drops product names in OCCT 7.8. The AsIs
            # representation still preserves the shared edge graph and labels.
            Interface_Static.SetIVal_s("write.step.nonmanifold", 0)
            writer = STEPCAFControl_Writer()
            writer.SetNameMode(True)
            writer.SetColorMode(True)
            if not writer.Transfer(document):
                raise GeometryExportError(
                    "Connected STEP/XDE transfer failed before writing."
                )
            status = writer.Write(str(temporary_path))
            if (
                status != IFSelect_RetDone
                or not temporary_path.is_file()
                or temporary_path.stat().st_size == 0
            ):
                raise GeometryExportError(
                    f"Connected STEP write failed: {temporary_path}"
                )
            _validate_connected_step(
                temporary_path,
                [source_store.get(part.uid) for part in parts],
                [
                    weld_store.get(surface.uid)
                    for surface in surfaces
                    if surface.status == "built"
                ],
            )
            temporary_path.replace(path)
        finally:
            Interface_Static.SetIVal_s(
                "write.step.nonmanifold", prior_non_manifold
            )
            temporary_path.unlink(missing_ok=True)
        return

    parts_by_uid = {part.uid: part for part in parts}

    def add_source_node(parent: object, node: AssemblyNode) -> int:
        if node.part_uid is not None:
            part = parts_by_uid[node.part_uid]
            definition = shape_tool.AddShape(source_store.get(part.uid), False)
            TDataStd_Name.Set_s(definition, TCollection_ExtendedString(part.source_name))
            component = shape_tool.AddComponent(parent, definition, TopLoc_Location())
            TDataStd_Name.Set_s(component, TCollection_ExtendedString(part.source_name))
            _set_color(color_tool, definition, part.color)
            _set_color(color_tool, component, part.color)
            return 1
        child_assembly = _empty_assembly(shape_tool, node.name)
        component = shape_tool.AddComponent(parent, child_assembly, TopLoc_Location())
        TDataStd_Name.Set_s(component, TCollection_ExtendedString(node.name))
        return sum(add_source_node(child_assembly, child) for child in node.children)

    source_count = sum(add_source_node(root, child) for child in assembly_tree.children)
    if source_count != len(parts):
        raise GeometryExportError(
            f"Complete STEP contains {source_count} source parts; expected {len(parts)}."
        )

    seam = _empty_assembly(shape_tool, "SEAM")
    seam_component = shape_tool.AddComponent(root, seam, TopLoc_Location())
    TDataStd_Name.Set_s(seam_component, TCollection_ExtendedString("SEAM"))
    for surface in surfaces:
        if surface.status != "built":
            continue
        definition = shape_tool.AddShape(weld_store.get(surface.uid), False)
        TDataStd_Name.Set_s(definition, TCollection_ExtendedString(surface.step_name))
        component = shape_tool.AddComponent(seam, definition, TopLoc_Location())
        TDataStd_Name.Set_s(component, TCollection_ExtendedString(surface.step_name))
        _set_color(color_tool, component, WELD_COLORS[surface.weld_type])
        _set_color(color_tool, definition, WELD_COLORS[surface.weld_type])
    components = TDF_LabelSequence()
    shape_tool.GetComponents_s(seam, components, False)
    if components.Length() != len(surfaces):
        raise GeometryExportError(
            f"SEAM assembly has {components.Length()} components; expected {len(surfaces)}."
        )
    shape_tool.UpdateAssemblies()
    writer = STEPCAFControl_Writer()
    writer.SetNameMode(True)
    writer.SetColorMode(True)
    if not writer.Transfer(document):
        raise GeometryExportError("Complete STEP/XDE transfer failed before writing.")
    status = writer.Write(str(path))
    if status != IFSelect_RetDone or not path.is_file() or path.stat().st_size == 0:
        raise GeometryExportError(f"Complete STEP write failed: {path}")
