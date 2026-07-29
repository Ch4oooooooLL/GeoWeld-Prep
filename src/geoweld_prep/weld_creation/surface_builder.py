from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakePolygon,
    BRepBuilderAPI_Sewing,
)
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepFill import BRepFill
from OCP.BRepGProp import BRepGProp
from OCP.BRepTools import BRepTools
from OCP.GProp import GProp_GProps
from OCP.Geom import Geom_Circle
from OCP.GeomAPI import GeomAPI_Interpolate
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.TColgp import TColgp_HArray1OfPnt
from OCP.TopoDS import TopoDS, TopoDS_Edge, TopoDS_Shape
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from geoweld_prep.config.schemas import GeometryQualityConfig
from geoweld_prep.domain.part import Vector3
from geoweld_prep.domain.weld import WeldCandidate, WeldSurfaceRecord, WeldType
from geoweld_prep.utils.exceptions import GeoWeldError


def _component_name_token(name: str) -> str:
    token = "".join(
        character if character.isalnum() or character == "_" else "_"
        for character in name.strip()
    )
    token = re.sub(r"_+", "_", token).strip("_")
    return (token or "PART")[:48]


def weld_surface_step_name(
    candidate: WeldCandidate,
    connected_part_names: tuple[str, str] | None = None,
) -> str:
    """Build a traceable SEAM component name containing both connected part names."""
    names = connected_part_names or (candidate.part_a_uid, candidate.part_b_uid)
    first = _component_name_token(names[0])
    second = _component_name_token(names[1])
    return (
        f"SEAM_{candidate.weld_type.value.upper()}_{first}__{second}_"
        f"{candidate.uid.removeprefix('WELD_')}"
    )


def _make_face(points: list[Vector3]) -> TopoDS_Shape:
    polygon = BRepBuilderAPI_MakePolygon()
    for point in points:
        polygon.Add(gp_Pnt(*point))
    polygon.Close()
    if not polygon.IsDone():
        raise GeoWeldError("Weld boundary construction failed.")
    maker = BRepBuilderAPI_MakeFace(polygon.Wire())
    if not maker.IsDone():
        raise GeoWeldError("Weld face construction failed.")
    return maker.Face()


def _strip_points(candidate: WeldCandidate) -> list[Vector3]:
    if len(candidate.path_points) != 2:
        raise GeoWeldError(f"{candidate.uid} requires exactly two path end points.")
    axis = int(candidate.evidence.get("strip_offset_axis", 0))
    offset = candidate.weld_width * 0.5
    start, end = candidate.path_points
    first_start = list(start)
    first_end = list(end)
    second_start = list(start)
    second_end = list(end)
    first_start[axis] -= offset
    first_end[axis] -= offset
    second_start[axis] += offset
    second_end[axis] += offset
    return [tuple(first_start), tuple(first_end), tuple(second_end), tuple(second_start)]


def _bridge_points(candidate: WeldCandidate) -> list[Vector3]:
    edge_a = [tuple(point) for point in candidate.evidence.get("bridge_edge_a", [])]
    edge_b = [tuple(point) for point in candidate.evidence.get("bridge_edge_b", [])]
    if len(edge_a) != 2 or len(edge_b) != 2:
        return _strip_points(candidate)
    return [edge_a[0], edge_a[1], edge_b[1], edge_b[0]]


def _subtract(first: Vector3, second: Vector3) -> Vector3:
    return tuple(a - b for a, b in zip(first, second, strict=True))  # type: ignore[return-value]


def _add(first: Vector3, second: Vector3) -> Vector3:
    return tuple(a + b for a, b in zip(first, second, strict=True))  # type: ignore[return-value]


def _scale(vector: Vector3, factor: float) -> Vector3:
    return tuple(value * factor for value in vector)  # type: ignore[return-value]


def _dot(first: Vector3, second: Vector3) -> float:
    return sum(a * b for a, b in zip(first, second, strict=True))


def _cross(first: Vector3, second: Vector3) -> Vector3:
    return (
        first[1] * second[2] - first[2] * second[1],
        first[2] * second[0] - first[0] * second[2],
        first[0] * second[1] - first[1] * second[0],
    )


def _norm(vector: Vector3) -> float:
    return math.sqrt(_dot(vector, vector))


def _line_edge(points: list[Vector3]) -> TopoDS_Edge | None:
    direction = _subtract(points[-1], points[0])
    length = _norm(direction)
    if length <= 1e-9:
        return None
    if any(_norm(_cross(_subtract(point, points[0]), direction)) / length > 1e-5 for point in points):
        return None
    return BRepBuilderAPI_MakeEdge(gp_Pnt(*points[0]), gp_Pnt(*points[-1])).Edge()


def _circle_edge(points: list[Vector3]) -> TopoDS_Edge | None:
    if len(points) < 6:
        return None
    origin = points[0]
    first = _subtract(points[len(points) // 3], origin)
    second = _subtract(points[(2 * len(points)) // 3], origin)
    normal = _cross(first, second)
    normal_squared = _dot(normal, normal)
    if normal_squared <= 1e-12:
        return None
    first_term = _scale(_cross(second, normal), _dot(first, first))
    second_term = _scale(_cross(normal, first), _dot(second, second))
    center = _add(origin, _scale(_add(first_term, second_term), 0.5 / normal_squared))
    radius = _norm(_subtract(origin, center))
    unit_normal = _scale(normal, 1.0 / math.sqrt(normal_squared))
    tolerance = max(1e-5, radius * 1e-4)
    if any(
        abs(_norm(_subtract(point, center)) - radius) > tolerance
        or abs(_dot(_subtract(point, center), unit_normal)) > tolerance
        for point in points
    ):
        return None
    x_direction = _scale(_subtract(origin, center), 1.0 / radius)
    circle = Geom_Circle(
        gp_Ax2(
            gp_Pnt(*center),
            gp_Dir(*unit_normal),
            gp_Dir(*x_direction),
        ),
        radius,
    )
    return BRepBuilderAPI_MakeEdge(circle).Edge()


def _interpolated_edge(points: list[Vector3], closed: bool) -> TopoDS_Edge:
    point_array = TColgp_HArray1OfPnt(1, len(points))
    for index, point in enumerate(points, start=1):
        point_array.SetValue(index, gp_Pnt(*point))
    interpolation = GeomAPI_Interpolate(point_array, closed, 1e-7)
    interpolation.Perform()
    if not interpolation.IsDone():
        raise GeoWeldError("Smooth weld boundary interpolation failed.")
    return BRepBuilderAPI_MakeEdge(interpolation.Curve()).Edge()


def _smooth_edge(points: list[Vector3], closed: bool) -> TopoDS_Edge:
    if not closed:
        line = _line_edge(points)
        if line is not None:
            return line
    else:
        circle = _circle_edge(points)
        if circle is not None:
            return circle
    return _interpolated_edge(points, closed)


def _projection_shell(candidate: WeldCandidate) -> TopoDS_Shape | None:
    payloads = candidate.evidence.get("projection_strips", [])
    if not isinstance(payloads, list) or not payloads:
        return None
    faces: list[TopoDS_Shape] = []
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        source = [tuple(point) for point in payload.get("source_points", [])]
        target = [tuple(point) for point in payload.get("target_points", [])]
        if len(source) != len(target) or len(source) < 2:
            continue
        if max(math.dist(first, second) for first, second in zip(source, target, strict=True)) <= 1e-7:
            continue
        closed = bool(payload.get("closed"))
        source_line = None if closed else _line_edge(source)
        target_line = None if closed else _line_edge(target)
        if source_line is not None and target_line is not None:
            face = _make_face([source[0], source[-1], target[-1], target[0]])
        else:
            source_edge = _smooth_edge(source, closed)
            target_edge = _smooth_edge(target, closed)
            face = BRepFill.Face_s(source_edge, target_edge)
        if face.IsNull() or not BRepCheck_Analyzer(face).IsValid():
            raise GeoWeldError("Smooth ruled weld surface construction failed.")
        faces.append(face)
    if not faces:
        return None
    sewing = BRepBuilderAPI_Sewing()
    sewing.SetTolerance(1e-6)
    for face in faces:
        sewing.Add(face)
    sewing.Perform()
    shape = sewing.SewedShape()
    return None if shape.IsNull() else shape


def evaluate_surface_quality(
    shape: TopoDS_Shape, config: GeometryQualityConfig
) -> tuple[float, float, bool, list[str]]:
    surface = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, surface)
    area = abs(float(surface.Mass()))
    min_edge_length = float("inf")
    has_degenerate_edge = False
    explorer = TopExp_Explorer(shape, TopAbs_EDGE)
    while explorer.More():
        edge = TopoDS.Edge_s(explorer.Current())
        has_degenerate_edge = has_degenerate_edge or bool(BRep_Tool.Degenerated_s(edge))
        linear = GProp_GProps()
        BRepGProp.LinearProperties_s(edge, linear)
        min_edge_length = min(min_edge_length, abs(float(linear.Mass())))
        explorer.Next()
    if min_edge_length == float("inf"):
        min_edge_length = 0.0
    valid = bool(BRepCheck_Analyzer(shape).IsValid()) and not has_degenerate_edge
    warnings: list[str] = []
    if not valid:
        warnings.append("INVALID_SHAPE")
    if area < config.min_face_area:
        warnings.append("FACE_AREA_BELOW_MINIMUM")
    if min_edge_length < config.min_edge_length:
        warnings.append("SHORT_EDGE")
    if min_edge_length < config.min_face_width:
        warnings.append("FACE_WIDTH_BELOW_MINIMUM")
    return area, min_edge_length, valid, warnings


def build_weld_surface(
    candidate: WeldCandidate,
    cache_dir: Path,
    quality_config: GeometryQualityConfig,
    connected_part_names: tuple[str, str] | None = None,
) -> tuple[WeldSurfaceRecord, TopoDS_Shape]:
    """Build editable weld geometry before final topology imprinting."""
    shape = _projection_shell(candidate)
    if shape is not None:
        pass
    elif candidate.weld_type == WeldType.TEE:
        points = _strip_points(candidate)
    elif candidate.weld_type in (WeldType.BUTT, WeldType.LAP):
        points = _bridge_points(candidate)
    else:
        raise GeoWeldError(f"Unsupported weld type: {candidate.weld_type.value}")
    if shape is None:
        shape = _make_face(points)
    area, min_edge_length, valid, warnings = evaluate_surface_quality(shape, quality_config)
    digest = hashlib.sha256(candidate.uid.encode("utf-8")).hexdigest()[:12].upper()
    surface_uid = f"WS_{digest}"
    step_name = weld_surface_step_name(candidate, connected_part_names)
    cache_dir.mkdir(parents=True, exist_ok=True)
    shape_ref = cache_dir / f"{surface_uid}.brep"
    if not BRepTools.Write_s(shape, str(shape_ref)):
        raise GeoWeldError(f"Could not cache weld surface {surface_uid}.")
    record = WeldSurfaceRecord(
        uid=surface_uid,
        candidate_uid=candidate.uid,
        weld_type=candidate.weld_type,
        step_name=step_name,
        shape_ref=str(shape_ref),
        area=area,
        min_edge_length=min_edge_length,
        valid=valid,
        warning_codes=warnings,
    )
    return record, shape


def build_weld_surface_cache_only(
    candidate: WeldCandidate,
    cache_dir: Path,
    quality_config: GeometryQualityConfig,
    connected_part_names: tuple[str, str] | None = None,
) -> tuple[WeldSurfaceRecord | None, str]:
    """Process-safe build entry point that returns metadata instead of an OCC shape."""
    try:
        record, _shape = build_weld_surface(
            candidate, cache_dir, quality_config, connected_part_names
        )
        return record, ""
    except Exception as exc:
        return None, str(exc)
