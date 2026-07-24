from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from OCP.BRepTools import BRepTools
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.STEPCAFControl import STEPCAFControl_Reader, STEPCAFControl_Writer
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDF import TDF_Label, TDF_LabelSequence
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.TopoDS import TopoDS_Shape
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_ColorType, XCAFDoc_DocumentTool

from geoweld_prep.domain.assembly import AssemblyNode
from geoweld_prep.domain.part import PartRecord
from geoweld_prep.geometry.fingerprint import geometry_fingerprint, part_uid
from geoweld_prep.geometry.properties import shape_properties
from geoweld_prep.utils.exceptions import GeometryExportError, GeometryImportError


LOGGER = logging.getLogger("geoweld_prep.geometry.step_io")


@dataclass(slots=True)
class ShapeStore:
    shapes: dict[str, TopoDS_Shape] = field(default_factory=dict)

    def add(self, uid: str, shape: TopoDS_Shape) -> None:
        self.shapes[uid] = shape

    def get(self, uid: str) -> TopoDS_Shape:
        try:
            return self.shapes[uid]
        except KeyError as exc:
            raise GeometryImportError(f"Shape is not loaded: {uid}") from exc


@dataclass(slots=True)
class ImportResult:
    assembly: AssemblyNode
    parts: list[PartRecord]
    shape_store: ShapeStore
    document: TDocStd_Document
    warnings: list[str] = field(default_factory=list)


def _new_document() -> TDocStd_Document:
    application = XCAFApp_Application.GetApplication_s()
    document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
    application.NewDocument(TCollection_ExtendedString("BinXCAF"), document)
    return document


def _label_name(label: TDF_Label, fallback: str) -> tuple[str, bool]:
    attribute = TDataStd_Name()
    if label.FindAttribute(TDataStd_Name.GetID_s(), attribute):
        value = str(attribute.Get().ToExtString()).strip()
        if value:
            return value, False
    return fallback, True


def _label_color(color_tool: object, label: TDF_Label) -> tuple[int, int, int]:
    for color_type in (XCAFDoc_ColorType.XCAFDoc_ColorSurf, XCAFDoc_ColorType.XCAFDoc_ColorGen):
        color = Quantity_Color()
        try:
            if color_tool.GetColor(label, color_type, color):
                return tuple(round(channel * 255) for channel in (color.Red(), color.Green(), color.Blue()))
        except TypeError:
            continue
    return (155, 190, 225)


def read_step(path: Path, cache_dir: Path, precision_digits: int = 6) -> ImportResult:
    """Read a STEP assembly through XDE and build stable, traceable part records."""
    if not path.is_file():
        raise GeometryImportError(f"STEP file does not exist: {path}")
    document = _new_document()
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(True)
    reader.SetLayerMode(True)
    prior_non_manifold = Interface_Static.IVal_s("read.step.nonmanifold")
    try:
        Interface_Static.SetIVal_s("read.step.nonmanifold", 1)
        status = reader.ReadFile(str(path))
        if status != IFSelect_RetDone:
            raise GeometryImportError(
                f"Open CASCADE could not read STEP: {path.name}"
            )
        if not reader.Transfer(document):
            raise GeometryImportError(f"STEP transfer to XDE failed: {path.name}")
    finally:
        Interface_Static.SetIVal_s("read.step.nonmanifold", prior_non_manifold)

    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    color_tool = XCAFDoc_DocumentTool.ColorTool_s(document.Main())
    free_shapes = TDF_LabelSequence()
    shape_tool.GetFreeShapes(free_shapes)
    root = AssemblyNode(name=path.stem, path=f"/{path.stem}")
    parts: list[PartRecord] = []
    store = ShapeStore()
    warnings: list[str] = []
    cache_dir.mkdir(parents=True, exist_ok=True)

    def visit(label: TDF_Label, parent: AssemblyNode, ordinal: int) -> None:
        referred = TDF_Label()
        target = label
        if shape_tool.IsReference_s(label) and shape_tool.GetReferredShape_s(label, referred):
            target = referred
        fallback = f"Part_{ordinal:04d}"
        name, missing_name = _label_name(label, fallback)
        if missing_name and not target.IsEqual(label):
            name, missing_name = _label_name(target, fallback)
        node_path = f"{parent.path}/{name}"
        node = AssemblyNode(name=name, path=node_path)
        parent.children.append(node)

        assembly_label = target if shape_tool.IsAssembly_s(target) else label
        if shape_tool.IsAssembly_s(assembly_label):
            components = TDF_LabelSequence()
            shape_tool.GetComponents_s(assembly_label, components, False)
            for component_index in range(1, components.Length() + 1):
                visit(components.Value(component_index), node, component_index)
            return

        shape = shape_tool.GetShape_s(label)
        if shape.IsNull() and not target.IsEqual(label):
            shape = shape_tool.GetShape_s(target)
        if shape.IsNull():
            warnings.append(f"EMPTY_PART: {node_path}")
            return
        try:
            bbox, centroid, volume, area, faces, edges, shape_type, valid = shape_properties(shape)
        except Exception as exc:
            raise GeometryImportError(f"Geometry properties failed for {node_path}: {exc}") from exc
        fingerprint = geometry_fingerprint(
            node_path, name, centroid, volume, area, bbox, faces, edges, precision_digits
        )
        uid = part_uid(fingerprint)
        suffix = 1
        base_uid = uid
        while uid in store.shapes:
            suffix += 1
            uid = f"{base_uid}_{suffix}"
        part_warnings: list[str] = []
        if missing_name:
            part_warnings.append("MISSING_NAME")
        if not valid:
            part_warnings.append("INVALID_SHAPE")
        cache_path = cache_dir / f"{uid}.brep"
        if not BRepTools.Write_s(shape, str(cache_path)):
            part_warnings.append("BREP_CACHE_WRITE_FAILED")
        record = PartRecord(
            uid=uid,
            source_name=name,
            assembly_path=node_path,
            source_shape_ref=str(cache_path),
            working_shape_ref=str(cache_path),
            bbox=bbox,
            centroid=centroid,
            volume=volume,
            area=area,
            geometry_fingerprint=fingerprint,
            face_count=faces,
            edge_count=edges,
            color=_label_color(color_tool, label),
            shape_type=shape_type,
            warnings=part_warnings,
        )
        parts.append(record)
        store.add(uid, shape)
        node.part_uid = uid

    for index in range(1, free_shapes.Length() + 1):
        visit(free_shapes.Value(index), root, index)
    if not parts:
        raise GeometryImportError("STEP contains no importable solid or shell parts.")
    combined_shape = shape_tool.GetOneShape()
    for cache_name in ("source_model.brep", "working_model.brep"):
        if not BRepTools.Write_s(combined_shape, str(cache_dir.parent / cache_name)):
            warnings.append(f"BREP_CACHE_WRITE_FAILED: {cache_name}")
    LOGGER.info("Imported %s parts from %s", len(parts), path)
    return ImportResult(root, parts, store, document, warnings)


def write_step(path: Path, parts: list[PartRecord], store: ShapeStore) -> None:
    """Write loaded working shapes with stable names using STEP/XDE."""
    path.parent.mkdir(parents=True, exist_ok=True)
    document = _new_document()
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    color_tool = XCAFDoc_DocumentTool.ColorTool_s(document.Main())
    for part in parts:
        shape = store.get(part.uid)
        label = shape_tool.AddShape(shape, False)
        TDataStd_Name.Set_s(label, TCollection_ExtendedString(f"SOLID_{part.source_name}_{part.uid}"))
        r, g, b = (channel / 255.0 for channel in part.color)
        color_tool.SetColor(
            label,
            Quantity_Color(r, g, b, Quantity_TOC_RGB),
            XCAFDoc_ColorType.XCAFDoc_ColorSurf,
        )
    writer = STEPCAFControl_Writer()
    writer.SetNameMode(True)
    writer.SetColorMode(True)
    if not writer.Transfer(document):
        raise GeometryExportError("STEP/XDE transfer failed before writing.")
    status = writer.Write(str(path))
    if status != IFSelect_RetDone or not path.is_file() or path.stat().st_size == 0:
        raise GeometryExportError(f"STEP write failed: {path}")
    LOGGER.info("Exported %s parts to %s", len(parts), path)
