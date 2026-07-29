from __future__ import annotations

import logging
import json
from dataclasses import dataclass, field
from pathlib import Path

from OCP.BRep import BRep_Builder
from OCP.BRepTools import BRepTools
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.STEPCAFControl import STEPCAFControl_Reader, STEPCAFControl_Writer
from OCP.ShapeFix import ShapeFix_Shape
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDF import TDF_Label, TDF_LabelSequence
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import (
    TopAbs_COMPOUND,
    TopAbs_COMPSOLID,
    TopAbs_EDGE,
    TopAbs_FACE,
    TopAbs_SHELL,
    TopAbs_SOLID,
    TopAbs_VERTEX,
)
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.TopoDS import TopoDS_Compound, TopoDS_Iterator, TopoDS_Shape
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_ColorType, XCAFDoc_DocumentTool

from geoweld_prep.domain.assembly import AssemblyNode
from geoweld_prep.domain.part import PartRecord
from geoweld_prep.geometry.fingerprint import geometry_fingerprint, part_uid
from geoweld_prep.geometry.properties import count_subshapes, shape_properties
from geoweld_prep.geometry.validity import analyze_geometry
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


def _body_shapes(shape: TopoDS_Shape) -> list[TopoDS_Shape]:
    """Split container-only leaves emitted by CAE STEP writers into real bodies.

    HyperMesh commonly writes a flat compound/compsolid below a single product
    label. XDE therefore exposes one leaf even though the STEP contains many
    independent bodies. Keeping that container as one PartRecord loses the body
    structure needed by display, selection and weld adjacency.
    """
    if shape.ShapeType() not in (TopAbs_COMPOUND, TopAbs_COMPSOLID):
        return [shape]
    bodies: list[TopoDS_Shape] = []
    residual: list[TopoDS_Shape] = []
    pending = [shape]
    while pending:
        current = pending.pop()
        iterator = TopoDS_Iterator(current, True, True)
        children: list[TopoDS_Shape] = []
        while iterator.More():
            children.append(iterator.Value())
            iterator.Next()
        for child in reversed(children):
            if child.ShapeType() in (TopAbs_COMPOUND, TopAbs_COMPSOLID):
                pending.append(child)
            elif child.ShapeType() == TopAbs_SOLID:
                bodies.append(child)
            else:
                residual.append(child)
    # Multi-shell compounds are often intentional connected/non-manifold
    # midsurface features, so keep shell-only containers intact. In a mixed
    # export, however, retain ancillary shells/faces as an extra part instead
    # of making them disappear while splitting the solid bodies.
    if not bodies:
        return [shape]
    if len(residual) == 1:
        bodies.append(residual[0])
    elif residual:
        residual_shape = TopoDS_Compound()
        builder = BRep_Builder()
        builder.MakeCompound(residual_shape)
        for item in residual:
            builder.Add(residual_shape, item)
        bodies.append(residual_shape)
    return bodies


def _heal_shape(shape: TopoDS_Shape) -> TopoDS_Shape:
    fixer = ShapeFix_Shape(shape)
    fixer.Perform()
    healed = fixer.Shape()
    return shape if healed.IsNull() else healed


def _has_transferable_geometry(shape: TopoDS_Shape) -> bool:
    return any(
        TopExp_Explorer(shape, kind).More()
        for kind in (TopAbs_FACE, TopAbs_EDGE, TopAbs_VERTEX)
    )


def read_step(
    path: Path,
    cache_dir: Path,
    precision_digits: int = 6,
    *,
    heal_shapes: bool = True,
    create_brep_cache: bool = True,
) -> ImportResult:
    """Read a STEP assembly through XDE and build stable, traceable part records."""
    if not path.is_file():
        raise GeometryImportError(f"STEP file does not exist: {path}")
    document = _new_document()
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(True)
    reader.SetLayerMode(True)
    # HyperMesh can mix manifold solids, non-manifold shells and independent
    # surface/curve representations in one AP214 file. Make the intended
    # lossless modes explicit instead of depending on machine-wide OCCT state.
    integer_parameters = {
        "read.step.nonmanifold": 1,
        "read.step.product.mode": 1,
        "read.surfacecurve.mode": 0,
        "read.precision.mode": 0,
        "read.maxprecision.mode": 0,
    }
    text_parameters = {"read.step.shape.repr": "All"}
    prior_integers = {
        name: Interface_Static.IVal_s(name)
        for name in integer_parameters
        if Interface_Static.IsPresent_s(name)
    }
    prior_text = {
        name: Interface_Static.CVal_s(name)
        for name in text_parameters
        if Interface_Static.IsPresent_s(name)
    }
    try:
        for name, value in integer_parameters.items():
            if Interface_Static.IsPresent_s(name):
                Interface_Static.SetIVal_s(name, value)
        for name, value in text_parameters.items():
            if Interface_Static.IsPresent_s(name):
                Interface_Static.SetCVal_s(name, value)
        status = reader.ReadFile(str(path))
        if status != IFSelect_RetDone:
            raise GeometryImportError(
                f"Open CASCADE could not read STEP: {path.name}"
            )
        transfer_root_count = reader.NbRootsForTransfer()
        step_entity_count = reader.ChangeReader().Model().NbEntities()
        if not reader.Transfer(document):
            raise GeometryImportError(f"STEP transfer to XDE failed: {path.name}")
        translated_shape_count = reader.ChangeReader().NbShapes()
        raw_transferred_shape = reader.ChangeReader().OneShape()
    finally:
        for name, value in prior_integers.items():
            Interface_Static.SetIVal_s(name, value)
        for name, value in prior_text.items():
            Interface_Static.SetCVal_s(name, value)

    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    color_tool = XCAFDoc_DocumentTool.ColorTool_s(document.Main())
    free_shapes = TDF_LabelSequence()
    shape_tool.GetFreeShapes(free_shapes)
    root = AssemblyNode(name=path.stem, path=f"/{path.stem}")
    parts: list[PartRecord] = []
    store = ShapeStore()
    imported_source_shapes: list[TopoDS_Shape] = []
    warnings: list[str] = []
    validity_counts: dict[str, int] = {}
    cache_dir.mkdir(parents=True, exist_ok=True)

    def register_body(
        body: TopoDS_Shape,
        body_node: AssemblyNode,
        body_name: str,
        body_path: str,
        missing_name: bool,
        color: tuple[int, int, int],
    ) -> None:
        source_body = body
        healing_warning = ""
        healing_applied = False
        try:
            validity = analyze_geometry(body)
            properties = shape_properties(body, validity)
            if heal_shapes and not validity.usable:
                try:
                    healed = _heal_shape(body)
                    healed_validity = analyze_geometry(healed)
                    healed_properties = shape_properties(healed, healed_validity)
                    source_vertices = count_subshapes(body, TopAbs_VERTEX)
                    healed_vertices = count_subshapes(healed, TopAbs_VERTEX)
                    preserves_topology = (
                        healed_properties[4] >= properties[4]
                        and healed_properties[5] >= properties[5]
                        and healed_vertices >= source_vertices
                    )
                    if healed_validity.usable and preserves_topology:
                        body = healed
                        validity = healed_validity
                        properties = healed_properties
                        healing_applied = True
                    elif healed_validity.usable:
                        healing_warning = "HEALING_SKIPPED_TOPOLOGY_LOSS"
                except (RuntimeError, TypeError, ValueError):
                    healing_warning = "HEALING_FAILED_PRESERVED_SOURCE"
            bbox, centroid, volume, area, faces, edges, shape_type, _valid = properties
        except Exception as exc:
            raise GeometryImportError(
                f"Geometry properties failed for {body_path}: {exc}"
            ) from exc
        fingerprint = geometry_fingerprint(
            body_path,
            body_name,
            centroid,
            volume,
            area,
            bbox,
            faces,
            edges,
            precision_digits,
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
        if validity.warning_code:
            part_warnings.append(validity.warning_code)
        if healing_applied:
            part_warnings.append("SHAPE_REPAIRED_CONSERVATIVELY")
        if healing_warning:
            part_warnings.append(healing_warning)
        validity_counts[validity.classification] = (
            validity_counts.get(validity.classification, 0) + 1
        )
        cache_path = cache_dir / f"{uid}.brep"
        cache_ref = ""
        if create_brep_cache:
            cache_ref = str(cache_path)
            if not BRepTools.Write_s(body, cache_ref):
                part_warnings.append("BREP_CACHE_WRITE_FAILED")
        record = PartRecord(
            uid=uid,
            source_name=body_name,
            assembly_path=body_path,
            source_shape_ref=cache_ref,
            working_shape_ref=cache_ref,
            bbox=bbox,
            centroid=centroid,
            volume=volume,
            area=area,
            geometry_fingerprint=fingerprint,
            face_count=faces,
            edge_count=edges,
            color=color,
            shape_type=shape_type,
            warnings=part_warnings,
        )
        parts.append(record)
        store.add(uid, body)
        imported_source_shapes.append(source_body)
        body_node.part_uid = uid

    def visit(
        label: TDF_Label,
        parent: AssemblyNode,
        ordinal: int,
        parent_location: TopLoc_Location,
    ) -> None:
        referred = TDF_Label()
        target = label
        is_reference = shape_tool.IsReference_s(label)
        if is_reference and shape_tool.GetReferredShape_s(label, referred):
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
            assembly_location = parent_location
            if is_reference:
                assembly_location = parent_location.Multiplied(
                    shape_tool.GetLocation_s(label)
                )
            components = TDF_LabelSequence()
            shape_tool.GetComponents_s(assembly_label, components, False)
            for component_index in range(1, components.Length() + 1):
                visit(
                    components.Value(component_index),
                    node,
                    component_index,
                    assembly_location,
                )
            return

        shape = shape_tool.GetShape_s(label)
        if shape.IsNull() and not target.IsEqual(label):
            shape = shape_tool.GetShape_s(target)
        if shape.IsNull() or not _has_transferable_geometry(shape):
            warnings.append(f"EMPTY_PART: {node_path}")
            return
        # GetShape(component) includes the component's own placement but not
        # placements of ancestor assembly instances. HyperMesh uses nested
        # component transforms extensively; without composing ancestors, parts
        # from different modules collapse onto their definition coordinates.
        if not parent_location.IsIdentity():
            shape = shape.Moved(parent_location)
        bodies = _body_shapes(shape)
        if len(bodies) > 1:
            warnings.append(f"SPLIT_CONTAINER: {node_path} -> {len(bodies)} bodies")
        for body_index, body in enumerate(bodies, 1):
            body_name = name if len(bodies) == 1 else f"{name}_{body_index:04d}"
            body_path = node_path if len(bodies) == 1 else f"{node_path}/{body_name}"
            body_node = node
            if len(bodies) > 1:
                body_node = AssemblyNode(name=body_name, path=body_path)
                node.children.append(body_node)
            register_body(
                body,
                body_node,
                body_name,
                body_path,
                missing_name,
                _label_color(color_tool, label),
            )

    for index in range(1, free_shapes.Length() + 1):
        visit(free_shapes.Value(index), root, index, TopLoc_Location())
    xde_combined_shape = shape_tool.GetOneShape()
    combined_shape = (
        raw_transferred_shape
        if not raw_transferred_shape.IsNull()
        and _has_transferable_geometry(raw_transferred_shape)
        else xde_combined_shape
    )

    # XDE only creates labels for product/assembly structure. Some HyperMesh
    # files contain transferred roots, faces or curve sets that never receive
    # an XDE label. Use STEPControl_Reader.OneShape() as the authoritative
    # transfer result; comparing only ShapeTool.GetOneShape() cannot detect a
    # complete component already lost while the XDE tree was being built.
    represented_faces = TopTools_IndexedMapOfShape()
    represented_edges = TopTools_IndexedMapOfShape()
    represented_vertices = TopTools_IndexedMapOfShape()
    for source_shape in imported_source_shapes:
        TopExp.MapShapes_s(source_shape, TopAbs_FACE, represented_faces)
        TopExp.MapShapes_s(source_shape, TopAbs_EDGE, represented_edges)
        TopExp.MapShapes_s(source_shape, TopAbs_VERTEX, represented_vertices)
    all_faces = TopTools_IndexedMapOfShape()
    all_edges = TopTools_IndexedMapOfShape()
    all_vertices = TopTools_IndexedMapOfShape()
    all_solids = TopTools_IndexedMapOfShape()
    all_shells = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(combined_shape, TopAbs_SOLID, all_solids)
    TopExp.MapShapes_s(combined_shape, TopAbs_SHELL, all_shells)
    TopExp.MapShapes_s(combined_shape, TopAbs_FACE, all_faces)
    TopExp.MapShapes_s(combined_shape, TopAbs_EDGE, all_edges)
    TopExp.MapShapes_s(combined_shape, TopAbs_VERTEX, all_vertices)
    all_missing_faces = [
        all_faces(index)
        for index in range(1, all_faces.Extent() + 1)
        if not represented_faces.Contains(all_faces(index))
    ]
    covered_faces = TopTools_IndexedMapOfShape()
    covered_shells = TopTools_IndexedMapOfShape()
    missing_containers: list[TopoDS_Shape] = []
    for index in range(1, all_solids.Extent() + 1):
        solid = all_solids(index)
        solid_faces = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(solid, TopAbs_FACE, solid_faces)
        if solid_faces.Extent() and all(
            not represented_faces.Contains(solid_faces(face_index))
            for face_index in range(1, solid_faces.Extent() + 1)
        ):
            missing_containers.append(solid)
            TopExp.MapShapes_s(solid, TopAbs_FACE, covered_faces)
            TopExp.MapShapes_s(solid, TopAbs_SHELL, covered_shells)
    for index in range(1, all_shells.Extent() + 1):
        shell = all_shells(index)
        if covered_shells.Contains(shell):
            continue
        shell_faces = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(shell, TopAbs_FACE, shell_faces)
        if shell_faces.Extent() and all(
            not represented_faces.Contains(shell_faces(face_index))
            for face_index in range(1, shell_faces.Extent() + 1)
        ):
            missing_containers.append(shell)
            TopExp.MapShapes_s(shell, TopAbs_FACE, covered_faces)
    missing_faces = [
        face for face in all_missing_faces if not covered_faces.Contains(face)
    ]
    recovered_geometry_edges = TopTools_IndexedMapOfShape()
    for recovered_shape in [*missing_containers, *missing_faces]:
        TopExp.MapShapes_s(recovered_shape, TopAbs_EDGE, recovered_geometry_edges)
    missing_edges = [
        all_edges(index)
        for index in range(1, all_edges.Extent() + 1)
        if not represented_edges.Contains(all_edges(index))
        and not recovered_geometry_edges.Contains(all_edges(index))
    ]
    recovered_edge_vertices = TopTools_IndexedMapOfShape()
    for edge in [
        *missing_edges,
        *[
            recovered_geometry_edges(index)
            for index in range(1, recovered_geometry_edges.Extent() + 1)
        ],
    ]:
        TopExp.MapShapes_s(edge, TopAbs_VERTEX, recovered_edge_vertices)
    missing_vertices = [
        all_vertices(index)
        for index in range(1, all_vertices.Extent() + 1)
        if not represented_vertices.Contains(all_vertices(index))
        and not recovered_edge_vertices.Contains(all_vertices(index))
    ]
    if missing_containers or missing_faces or missing_edges or missing_vertices:
        recovered = TopoDS_Compound()
        builder = BRep_Builder()
        builder.MakeCompound(recovered)
        for shape in [
            *missing_containers,
            *missing_faces,
            *missing_edges,
            *missing_vertices,
        ]:
            builder.Add(recovered, shape)
        recovered_name = "RECOVERED_UNLABELED_GEOMETRY"
        recovered_path = f"{root.path}/{recovered_name}"
        recovered_node = AssemblyNode(name=recovered_name, path=recovered_path)
        root.children.append(recovered_node)
        recovered_bodies = _body_shapes(recovered)
        for body_index, recovered_body in enumerate(recovered_bodies, 1):
            body_name = (
                recovered_name
                if len(recovered_bodies) == 1
                else f"{recovered_name}_{body_index:04d}"
            )
            body_path = (
                recovered_path
                if len(recovered_bodies) == 1
                else f"{recovered_path}/{body_name}"
            )
            body_node = recovered_node
            if len(recovered_bodies) > 1:
                body_node = AssemblyNode(name=body_name, path=body_path)
                recovered_node.children.append(body_node)
            register_body(
                recovered_body,
                body_node,
                body_name,
                body_path,
                False,
                (235, 175, 70),
            )
        warnings.append(
            f"RECOVERED_UNLABELED_GEOMETRY: {len(missing_containers)} complete bodies, "
            f"{len(all_missing_faces)} faces, "
            f"{len(missing_edges)} standalone edges, "
            f"{len(missing_vertices)} standalone vertices"
        )
    if not parts:
        raise GeometryImportError("STEP contains no transferable geometry.")
    diagnostics = {
        "source": str(path),
        "source_size_bytes": path.stat().st_size,
        "step_entity_count": step_entity_count,
        "transfer_root_count": transfer_root_count,
        "translated_shape_count": translated_shape_count,
        "xde_free_shape_count": free_shapes.Length(),
        "imported_part_count": len(parts),
        "geometry_quality": validity_counts,
        "xde_topology": {
            "solids": count_subshapes(xde_combined_shape, TopAbs_SOLID),
            "faces": count_subshapes(xde_combined_shape, TopAbs_FACE),
            "edges": count_subshapes(xde_combined_shape, TopAbs_EDGE),
            "vertices": count_subshapes(xde_combined_shape, TopAbs_VERTEX),
        },
        "raw_transfer_topology": {
            "solids": count_subshapes(combined_shape, TopAbs_SOLID),
            "faces": all_faces.Extent(),
            "edges": all_edges.Extent(),
            "vertices": all_vertices.Extent(),
        },
        "full_topology": {
            "solids": count_subshapes(combined_shape, TopAbs_SOLID),
            "faces": all_faces.Extent(),
            "edges": all_edges.Extent(),
            "vertices": all_vertices.Extent(),
        },
        "recovered_unlabeled": {
            "faces": len(all_missing_faces),
            "edges": len(missing_edges),
            "vertices": len(missing_vertices),
        },
        "recovered_complete_bodies": len(missing_containers),
        "warnings": warnings,
    }
    diagnostics_path = cache_dir.parent / "import_diagnostics.json"
    try:
        diagnostics_path.write_text(
            json.dumps(diagnostics, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError as exc:
        warnings.append(f"IMPORT_DIAGNOSTICS_WRITE_FAILED: {exc}")
    for cache_name in ("source_model.brep", "working_model.brep"):
        if not BRepTools.Write_s(combined_shape, str(cache_dir.parent / cache_name)):
            warnings.append(f"BREP_CACHE_WRITE_FAILED: {cache_name}")
    LOGGER.info(
        "Imported %s parts from %s: roots=%d entities=%d shapes=%d "
        "solids=%d faces=%d edges=%d recovered=%d/%d/%d",
        len(parts),
        path,
        transfer_root_count,
        step_entity_count,
        translated_shape_count,
        diagnostics["full_topology"]["solids"],
        all_faces.Extent(),
        all_edges.Extent(),
        len(all_missing_faces),
        len(missing_edges),
        len(missing_vertices),
    )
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
