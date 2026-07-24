from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex, BRepBuilderAPI_Transform
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.BRepLProp import BRepLProp_SLProps
from OCP.BRepTools import BRepTools
from OCP.GProp import GProp_GProps
from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
from OCP.GeomAbs import GeomAbs_Line, GeomAbs_Plane
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Face, TopoDS_Shape
from OCP.gp import gp_Pnt, gp_Trsf, gp_Vec

from geoweld_prep.config.schemas import WeldConfig
from geoweld_prep.domain.part import BoundingBox, PartRecord, Vector3
from geoweld_prep.domain.weld import PartRelation, WeldCandidate, WeldType
from geoweld_prep.geometry.adjacency import (
    axis_interval,
    candidate_part_pairs,
    exact_shape_distance,
    interval_gap,
    interval_overlap,
)
from geoweld_prep.geometry.step_io import ShapeStore


@dataclass(frozen=True, slots=True)
class PlateFrame:
    normal_axis: int
    tangent_axes: tuple[int, int]
    thickness: float


@dataclass(frozen=True, slots=True)
class ProjectedStrip:
    source_points: list[Vector3]
    target_points: list[Vector3]
    closed: bool
    length: float
    normal_angle: float


def _axis_lengths(bbox: BoundingBox) -> tuple[float, float, float]:
    return tuple(bbox[axis + 3] - bbox[axis] for axis in range(3))  # type: ignore[return-value]


def _plate_frame(part: PartRecord, max_thickness: float) -> PlateFrame | None:
    lengths = _axis_lengths(part.bbox)
    normal_axis = min(range(3), key=lengths.__getitem__)
    ordered = sorted(lengths)
    if lengths[normal_axis] > max_thickness or lengths[normal_axis] > ordered[1] * 0.35:
        return None
    tangents = tuple(axis for axis in range(3) if axis != normal_axis)
    return PlateFrame(normal_axis, tangents, lengths[normal_axis])  # type: ignore[arg-type]


def _point(coordinates: dict[int, float]) -> Vector3:
    return (coordinates[0], coordinates[1], coordinates[2])


def _overlap_interval(first: BoundingBox, second: BoundingBox, axis: int) -> tuple[float, float]:
    first_range = axis_interval(first, axis)
    second_range = axis_interval(second, axis)
    return max(first_range[0], second_range[0]), min(first_range[1], second_range[1])


def _mid(interval: tuple[float, float]) -> float:
    return (interval[0] + interval[1]) * 0.5


def _candidate_uid(
    weld_type: WeldType, first: PartRecord, second: PartRecord, path: list[Vector3]
) -> str:
    payload = {
        "type": weld_type.value,
        "parts": sorted((first.uid, second.uid)),
        "path": [[round(value, 6) for value in point] for point in path],
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    return f"WELD_{digest.upper()}"


def _confidence(distance: float, max_gap: float, length: float, min_length: float) -> float:
    gap_score = 1.0 if max_gap == 0 else max(0.0, 1.0 - distance / max_gap)
    length_score = min(1.0, length / max(min_length * 2.0, 1e-9))
    return round(0.55 + 0.25 * gap_score + 0.20 * length_score, 4)


def _shape_faces(shape: TopoDS_Shape) -> list[TopoDS_Face]:
    faces: list[TopoDS_Face] = []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        faces.append(TopoDS.Face_s(explorer.Current()))
        explorer.Next()
    return faces


def _shape_edges(shape: TopoDS_Shape) -> list[TopoDS_Shape]:
    edges: list[TopoDS_Shape] = []
    explorer = TopExp_Explorer(shape, TopAbs_EDGE)
    while explorer.More():
        edges.append(TopoDS.Edge_s(explorer.Current()))
        explorer.Next()
    return edges


def _vector(point: gp_Pnt) -> Vector3:
    return (float(point.X()), float(point.Y()), float(point.Z()))


def _edge_length(edge: TopoDS_Shape) -> float:
    properties = GProp_GProps()
    BRepGProp.LinearProperties_s(edge, properties)
    return abs(float(properties.Mass()))


def _sample_edge(edge: TopoDS_Shape) -> tuple[list[Vector3], bool, float]:
    adaptor = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
    length = _edge_length(edge)
    closed = bool(adaptor.IsClosed())
    segment_count = max(1, min(96, math.ceil(length / 5.0)))
    if closed:
        segment_count = max(12, segment_count)
        fractions = [index / segment_count for index in range(segment_count)]
    else:
        fractions = [index / segment_count for index in range(segment_count + 1)]
    first = float(adaptor.FirstParameter())
    span = float(adaptor.LastParameter()) - first
    return (
        [_vector(adaptor.Value(first + span * fraction)) for fraction in fractions],
        closed,
        length,
    )


def _nearest_face(point: Vector3, shape: TopoDS_Shape) -> TopoDS_Face | None:
    vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*point)).Vertex()
    best: tuple[float, TopoDS_Face] | None = None
    for face in _shape_faces(shape):
        calculator = BRepExtrema_DistShapeShape(vertex, face)
        calculator.Perform()
        if not calculator.IsDone() or calculator.NbSolution() == 0:
            continue
        item = (float(calculator.Value()), face)
        if best is None or item[0] < best[0]:
            best = item
    return None if best is None else best[1]


def _face_normal(face: TopoDS_Face, point: Vector3 | None = None) -> Vector3 | None:
    adaptor = BRepAdaptor_Surface(face)
    if point is None:
        u_min, u_max, v_min, v_max = BRepTools.UVBounds_s(face)
        u = (float(u_min) + float(u_max)) * 0.5
        v = (float(v_min) + float(v_max)) * 0.5
    else:
        projector = GeomAPI_ProjectPointOnSurf(gp_Pnt(*point), BRep_Tool.Surface_s(face))
        if not projector.IsDone() or projector.NbPoints() == 0:
            return None
        u, v = projector.LowerDistanceParameters()
    properties = BRepLProp_SLProps(adaptor, float(u), float(v), 1, 1e-7)
    if not properties.IsNormalDefined():
        return None
    normal = properties.Normal()
    return (float(normal.X()), float(normal.Y()), float(normal.Z()))


def _normal_angle(first: Vector3 | None, second: Vector3 | None) -> float:
    if first is None or second is None:
        return 90.0
    dot = sum(a * b for a, b in zip(first, second, strict=True))
    first_length = math.sqrt(sum(value * value for value in first))
    second_length = math.sqrt(sum(value * value for value in second))
    cosine = max(-1.0, min(1.0, abs(dot) / max(first_length * second_length, 1e-12)))
    return math.degrees(math.acos(cosine))


def _project_point(
    point: Vector3, target: TopoDS_Shape
) -> tuple[float, Vector3, TopoDS_Face | None, bool] | None:
    vertex = BRepBuilderAPI_MakeVertex(gp_Pnt(*point)).Vertex()
    calculator = BRepExtrema_DistShapeShape(vertex, target)
    calculator.Perform()
    if not calculator.IsDone() or calculator.NbSolution() == 0:
        return None
    projected = _vector(calculator.PointOnShape2(1))
    support = calculator.SupportOnShape2(1)
    in_face = support.ShapeType() == TopAbs_FACE
    face = TopoDS.Face_s(support) if in_face else _nearest_face(projected, target)
    return float(calculator.Value()), projected, face, in_face


def _project_edge(
    edge: TopoDS_Shape,
    source: TopoDS_Shape,
    target: TopoDS_Shape,
    max_gap: float,
    tee_angle_min: float,
) -> ProjectedStrip | None:
    source_points, closed, length = _sample_edge(edge)
    projected = [_project_point(point, target) for point in source_points]
    if any(item is None for item in projected):
        return None
    results = [item for item in projected if item is not None]
    if max(item[0] for item in results) > max_gap + 1e-6:
        return None
    midpoint = len(source_points) // 2
    source_face = _nearest_face(source_points[midpoint], source)
    target_face = results[midpoint][2]
    angle = _normal_angle(
        None if source_face is None else _face_normal(source_face, source_points[midpoint]),
        None if target_face is None else _face_normal(target_face, results[midpoint][1]),
    )
    # End points often land on a trimming edge. Interior support proves a face
    # projection for lap boundaries. A generalized T may legitimately project
    # onto a seam or free edge (cylinder fin and hole/tube cases), so its local
    # perpendicular normals are the stronger discriminator.
    in_face_count = sum(item[3] for item in results)
    if in_face_count < max(1, len(results) // 2) and angle < tee_angle_min:
        return None
    return ProjectedStrip(
        source_points,
        [item[1] for item in results],
        closed,
        length,
        angle,
    )


def _strip_payload(strip: ProjectedStrip) -> dict[str, object]:
    return {
        "source_points": strip.source_points,
        "target_points": strip.target_points,
        "closed": strip.closed,
        "length": strip.length,
        "normal_angle": strip.normal_angle,
    }


def _representative_path(strips: list[ProjectedStrip]) -> list[Vector3]:
    strip = max(strips, key=lambda item: item.length)
    if strip.closed:
        return [strip.source_points[0], strip.source_points[len(strip.source_points) // 2]]
    return [strip.source_points[0], strip.source_points[-1]]


def _deduplicate_strips(strips: list[ProjectedStrip]) -> list[ProjectedStrip]:
    unique: dict[tuple[object, ...], ProjectedStrip] = {}
    for strip in strips:
        points = strip.source_points + strip.target_points
        bounds = tuple(
            round(reducer(point[axis] for point in points), 5)
            for axis in range(3)
            for reducer in (min, max)
        )
        key = (strip.closed, round(strip.length, 5), *bounds)
        unique.setdefault(key, strip)
    return list(unique.values())


def _single_planar_face(shape: TopoDS_Shape) -> TopoDS_Face | None:
    faces = _shape_faces(shape)
    if len(faces) != 1 or BRepAdaptor_Surface(faces[0]).GetType() != GeomAbs_Plane:
        return None
    return faces[0]


def _dot_vector(first: Vector3, second: Vector3) -> float:
    return sum(a * b for a, b in zip(first, second, strict=True))


def _line_segment(edge: TopoDS_Shape) -> tuple[Vector3, Vector3, Vector3] | None:
    adaptor = BRepAdaptor_Curve(TopoDS.Edge_s(edge))
    if adaptor.GetType() != GeomAbs_Line or adaptor.IsClosed():
        return None
    first = _vector(adaptor.Value(adaptor.FirstParameter()))
    second = _vector(adaptor.Value(adaptor.LastParameter()))
    length = math.dist(first, second)
    if length <= 1e-9:
        return None
    direction = tuple((b - a) / length for a, b in zip(first, second, strict=True))
    return first, second, direction  # type: ignore[return-value]


def _point_on_line(origin: Vector3, direction: Vector3, parameter: float) -> Vector3:
    offset = parameter - _dot_vector(origin, direction)
    return tuple(
        coordinate + offset * component
        for coordinate, component in zip(origin, direction, strict=True)
    )  # type: ignore[return-value]


def _common_edge_bridge(
    first_shape: TopoDS_Shape,
    second_shape: TopoDS_Shape,
    max_gap: float,
    min_length: float,
    normal_angle: float,
) -> ProjectedStrip | None:
    candidates: list[tuple[float, float, ProjectedStrip]] = []
    for first_edge in _shape_edges(first_shape):
        first_line = _line_segment(first_edge)
        if first_line is None:
            continue
        first_start, first_end, direction = first_line
        first_interval = sorted(
            (_dot_vector(first_start, direction), _dot_vector(first_end, direction))
        )
        for second_edge in _shape_edges(second_shape):
            second_line = _line_segment(second_edge)
            if second_line is None:
                continue
            second_start, second_end, second_direction = second_line
            if abs(_dot_vector(direction, second_direction)) < 1.0 - 1e-6:
                continue
            second_interval = sorted(
                (
                    _dot_vector(second_start, direction),
                    _dot_vector(second_end, direction),
                )
            )
            overlap_start = max(first_interval[0], second_interval[0])
            overlap_end = min(first_interval[1], second_interval[1])
            overlap_length = max(0.0, overlap_end - overlap_start)
            if overlap_length < min_length:
                continue
            first_points = [
                _point_on_line(first_start, direction, value)
                for value in (overlap_start, overlap_end)
            ]
            second_points = [
                _point_on_line(second_start, direction, value)
                for value in (overlap_start, overlap_end)
            ]
            edge_gap = max(
                math.dist(first_point, second_point)
                for first_point, second_point in zip(
                    first_points, second_points, strict=True
                )
            )
            if edge_gap > max_gap + 1e-6:
                continue
            candidates.append(
                (
                    overlap_length,
                    -edge_gap,
                    ProjectedStrip(
                        first_points,
                        second_points,
                        False,
                        overlap_length,
                        normal_angle,
                    ),
                )
            )
    return max(candidates, key=lambda item: (item[0], item[1]))[2] if candidates else None


def _planar_overlap_candidate(
    first: PartRecord,
    second: PartRecord,
    first_shape: TopoDS_Shape,
    second_shape: TopoDS_Shape,
    distance: float,
    closest_first: Vector3,
    closest_second: Vector3,
    config: WeldConfig,
) -> tuple[PartRelation, WeldCandidate] | None:
    first_face = _single_planar_face(first_shape)
    second_face = _single_planar_face(second_shape)
    if first_face is None or second_face is None or distance > config.lap.max_gap:
        return None
    first_normal = _face_normal(first_face)
    angle = _normal_angle(first_normal, _face_normal(second_face))
    if angle > config.lap.normal_angle_max:
        return None
    if first_normal is None:
        return None
    second_to_first = tuple(
        first_value - second_value
        for first_value, second_value in zip(
            closest_first, closest_second, strict=True
        )
    )
    normal_offset = _dot_vector(second_to_first, first_normal)
    if abs(normal_offset) <= 1e-6:
        return None
    translation = tuple(component * normal_offset for component in first_normal)
    transform = gp_Trsf()
    transform.SetTranslation(gp_Vec(*translation))
    moved_second = BRepBuilderAPI_Transform(second_face, transform, True).Shape()
    operation = BRepAlgoAPI_Common(first_face, moved_second)
    operation.Build()
    if not operation.IsDone():
        return None
    overlap = operation.Shape()
    properties = GProp_GProps()
    BRepGProp.SurfaceProperties_s(overlap, properties)
    overlap_area = abs(float(properties.Mass()))
    edge_bridge = _common_edge_bridge(
        first_shape,
        second_shape,
        config.lap.max_gap,
        config.lap.min_length,
        angle,
    )
    edge_bridge_mode = overlap_area < config.lap.min_overlap_area and edge_bridge is not None
    strips: list[ProjectedStrip] = [edge_bridge] if edge_bridge_mode and edge_bridge else []
    if not edge_bridge_mode:
        for edge in _shape_edges(overlap):
            common_points, closed, length = _sample_edge(edge)
            first_points: list[Vector3] = []
            second_points: list[Vector3] = []
            for point in common_points:
                first_projection = _project_point(point, first_shape)
                second_projection = _project_point(point, second_shape)
                if first_projection is None or second_projection is None:
                    break
                first_points.append(first_projection[1])
                second_points.append(second_projection[1])
            if len(first_points) == len(common_points):
                strips.append(
                    ProjectedStrip(first_points, second_points, closed, length, angle)
                )
    if not strips:
        return None
    longest_boundary = max(strip.length for strip in strips)
    if (
        overlap_area < config.lap.min_overlap_area
        and longest_boundary < config.lap.min_length
    ):
        return None
    path = _representative_path(strips)
    boundary_length = sum(strip.length for strip in strips)
    surface_mode = "edge_common_bridge" if edge_bridge_mode else "projected_overlap_boundary"
    relation_type = "lap_edge_common_bridge" if edge_bridge_mode else "lap_projected_overlap"
    confidence = _confidence(
        distance, config.lap.max_gap, longest_boundary, config.lap.min_length
    )
    evidence = {
        "minimum_gap": distance,
        "face_gap": distance,
        "overlap_area": overlap_area,
        "path_length": boundary_length,
        "normal_angle": angle,
        "surface_mode": surface_mode,
        "projection_strips": [_strip_payload(strip) for strip in strips],
        "closest_points": [closest_first, closest_second],
        "source_bboxes": [first.bbox, second.bbox],
    }
    relation = PartRelation(
        first.uid,
        second.uid,
        distance,
        overlap_area,
        boundary_length,
        angle,
        relation_type,
        confidence,
        evidence,
    )
    candidate = WeldCandidate(
        _candidate_uid(WeldType.LAP, first, second, path),
        WeldType.LAP,
        first.uid,
        second.uid,
        path,
        confidence,
        evidence=evidence,
    )
    return relation, candidate


def _projected_boundary_candidate(
    first: PartRecord,
    second: PartRecord,
    first_shape: TopoDS_Shape,
    second_shape: TopoDS_Shape,
    distance: float,
    closest_first: Vector3,
    closest_second: Vector3,
    config: WeldConfig,
) -> tuple[PartRelation, WeldCandidate] | None:
    max_gap = max(config.tee.max_gap, config.lap.max_gap)
    strips: list[ProjectedStrip] = []
    for source, target in ((first_shape, second_shape), (second_shape, first_shape)):
        for edge in _shape_edges(source):
            strip = _project_edge(
                edge, source, target, max_gap, config.tee.normal_angle_min
            )
            if strip is not None:
                strips.append(strip)
    strips = _deduplicate_strips(strips)
    tee_strips = [
        strip
        for strip in strips
        if config.tee.normal_angle_min
        <= strip.normal_angle
        <= config.tee.normal_angle_max
    ]
    lap_strips = [strip for strip in strips if strip not in tee_strips]
    if sum(strip.length for strip in tee_strips) >= config.tee.min_length:
        selected = tee_strips
        weld_type = WeldType.TEE
        minimum_length = config.tee.min_length
        allowed_gap = config.tee.max_gap
        relation_type = "tee_projected_boundary"
    elif sum(strip.length for strip in lap_strips) >= config.lap.min_length:
        selected = lap_strips
        weld_type = WeldType.LAP
        minimum_length = config.lap.min_length
        allowed_gap = config.lap.max_gap
        relation_type = "lap_projected_boundary"
    else:
        return None
    path = _representative_path(selected)
    path_length = sum(strip.length for strip in selected)
    angle = sum(strip.normal_angle * strip.length for strip in selected) / path_length
    confidence = _confidence(distance, allowed_gap, path_length, minimum_length)
    evidence = {
        "minimum_gap": distance,
        "average_gap": distance,
        "path_length": path_length,
        "normal_angle": angle,
        "surface_mode": "projected_boundary",
        "projection_strips": [_strip_payload(strip) for strip in selected],
        "closest_points": [closest_first, closest_second],
        "source_bboxes": [first.bbox, second.bbox],
    }
    relation = PartRelation(
        first.uid,
        second.uid,
        distance,
        0.0,
        path_length,
        angle,
        relation_type,
        confidence,
        evidence,
    )
    candidate = WeldCandidate(
        _candidate_uid(weld_type, first, second, path),
        weld_type,
        first.uid,
        second.uid,
        path,
        confidence,
        weld_width=config.tee.default_width if weld_type == WeldType.TEE else 4.0,
        evidence=evidence,
    )
    return relation, candidate


def _tee_candidate(
    first: PartRecord,
    second: PartRecord,
    first_frame: PlateFrame,
    second_frame: PlateFrame,
    distance: float,
    closest_first: Vector3,
    closest_second: Vector3,
    config: WeldConfig,
) -> tuple[PartRelation, WeldCandidate] | None:
    if first_frame.normal_axis == second_frame.normal_axis or distance > config.tee.max_gap:
        return None
    path_axis = next(
        axis
        for axis in range(3)
        if axis not in (first_frame.normal_axis, second_frame.normal_axis)
    )
    path_interval = _overlap_interval(first.bbox, second.bbox, path_axis)
    path_length = max(0.0, path_interval[1] - path_interval[0])
    if path_length < config.tee.min_length:
        return None
    coordinates = {
        first_frame.normal_axis: _mid(
            _overlap_interval(first.bbox, second.bbox, first_frame.normal_axis)
        ),
        second_frame.normal_axis: _mid(
            _overlap_interval(first.bbox, second.bbox, second_frame.normal_axis)
        ),
    }
    start_coordinates = dict(coordinates)
    end_coordinates = dict(coordinates)
    start_coordinates[path_axis] = path_interval[0]
    end_coordinates[path_axis] = path_interval[1]
    path = [_point(start_coordinates), _point(end_coordinates)]
    confidence = _confidence(distance, config.tee.max_gap, path_length, config.tee.min_length)
    first_normal_overlap = interval_overlap(
        axis_interval(first.bbox, first_frame.normal_axis),
        axis_interval(second.bbox, first_frame.normal_axis),
    )
    second_normal_overlap = interval_overlap(
        axis_interval(first.bbox, second_frame.normal_axis),
        axis_interval(second.bbox, second_frame.normal_axis),
    )
    strip_offset_axis = (
        first_frame.normal_axis
        if first_normal_overlap >= second_normal_overlap
        else second_frame.normal_axis
    )
    evidence = {
        "minimum_gap": distance,
        "average_gap": distance,
        "path_length": path_length,
        "normal_angle": 90.0,
        "path_axis": path_axis,
        "strip_offset_axis": strip_offset_axis,
        "closest_points": [closest_first, closest_second],
        "source_bboxes": [first.bbox, second.bbox],
    }
    relation = PartRelation(
        first.uid,
        second.uid,
        distance,
        0.0,
        path_length,
        90.0,
        "tee_candidate",
        confidence,
        evidence,
    )
    candidate = WeldCandidate(
        _candidate_uid(WeldType.TEE, first, second, path),
        WeldType.TEE,
        first.uid,
        second.uid,
        path,
        confidence,
        weld_width=config.tee.default_width,
        evidence=evidence,
    )
    return relation, candidate


def _butt_candidate(
    first: PartRecord,
    second: PartRecord,
    frame: PlateFrame,
    distance: float,
    closest_first: Vector3,
    closest_second: Vector3,
    config: WeldConfig,
) -> tuple[PartRelation, WeldCandidate] | None:
    if distance > config.butt.max_gap:
        return None
    tangent_gaps = {
        axis: interval_gap(axis_interval(first.bbox, axis), axis_interval(second.bbox, axis))
        for axis in frame.tangent_axes
    }
    separation_axis = max(frame.tangent_axes, key=tangent_gaps.__getitem__)
    path_axis = next(axis for axis in frame.tangent_axes if axis != separation_axis)
    gap = tangent_gaps[separation_axis]
    path_interval = _overlap_interval(first.bbox, second.bbox, path_axis)
    path_length = max(0.0, path_interval[1] - path_interval[0])
    normal_overlap = interval_overlap(
        axis_interval(first.bbox, frame.normal_axis),
        axis_interval(second.bbox, frame.normal_axis),
    )
    if gap > config.butt.max_gap or path_length < config.butt.min_length:
        return None
    if normal_overlap <= 0 and interval_gap(
        axis_interval(first.bbox, frame.normal_axis),
        axis_interval(second.bbox, frame.normal_axis),
    ) > 1e-6:
        return None
    first_range = axis_interval(first.bbox, separation_axis)
    second_range = axis_interval(second.bbox, separation_axis)
    if first_range[1] <= second_range[0]:
        edge_first, edge_second = first_range[1], second_range[0]
    elif second_range[1] <= first_range[0]:
        edge_first, edge_second = first_range[0], second_range[1]
    else:
        return None
    normal_coordinate = min(first.bbox[frame.normal_axis + 3], second.bbox[frame.normal_axis + 3])
    edge_a = [
        _point({separation_axis: edge_first, path_axis: value, frame.normal_axis: normal_coordinate})
        for value in path_interval
    ]
    edge_b = [
        _point({separation_axis: edge_second, path_axis: value, frame.normal_axis: normal_coordinate})
        for value in path_interval
    ]
    path = [
        tuple((a + b) * 0.5 for a, b in zip(first_point, second_point, strict=True))
        for first_point, second_point in zip(edge_a, edge_b, strict=True)
    ]
    confidence = _confidence(distance, config.butt.max_gap, path_length, config.butt.min_length)
    evidence = {
        "minimum_gap": distance,
        "edge_gap": gap,
        "path_length": path_length,
        "normal_angle": 0.0,
        "path_axis": path_axis,
        "separation_axis": separation_axis,
        "bridge_edge_a": edge_a,
        "bridge_edge_b": edge_b,
        "closest_points": [closest_first, closest_second],
        "source_bboxes": [first.bbox, second.bbox],
    }
    relation = PartRelation(
        first.uid,
        second.uid,
        distance,
        0.0,
        path_length,
        0.0,
        "butt_candidate",
        confidence,
        evidence,
    )
    candidate = WeldCandidate(
        _candidate_uid(WeldType.BUTT, first, second, path),
        WeldType.BUTT,
        first.uid,
        second.uid,
        path,
        confidence,
        evidence=evidence,
    )
    return relation, candidate


def _embedded_boundary(
    container: tuple[float, float], member: tuple[float, float]
) -> float | None:
    tolerance = 1e-6
    for value in member:
        if container[0] + tolerance < value < container[1] - tolerance:
            return value
    for value in container:
        if member[0] + tolerance < value < member[1] - tolerance:
            return value
    return None


def _lap_candidate(
    first: PartRecord,
    second: PartRecord,
    frame: PlateFrame,
    distance: float,
    closest_first: Vector3,
    closest_second: Vector3,
    config: WeldConfig,
) -> tuple[PartRelation, WeldCandidate] | None:
    normal_gap = interval_gap(
        axis_interval(first.bbox, frame.normal_axis),
        axis_interval(second.bbox, frame.normal_axis),
    )
    overlaps = {
        axis: interval_overlap(axis_interval(first.bbox, axis), axis_interval(second.bbox, axis))
        for axis in frame.tangent_axes
    }
    overlap_area = overlaps[frame.tangent_axes[0]] * overlaps[frame.tangent_axes[1]]
    if (
        distance > config.lap.max_gap
        or normal_gap > config.lap.max_gap
        or overlap_area < config.lap.min_overlap_area
    ):
        return None
    choices: list[tuple[float, int, int, float]] = []
    for boundary_axis in frame.tangent_axes:
        path_axis = next(axis for axis in frame.tangent_axes if axis != boundary_axis)
        boundary = _embedded_boundary(
            axis_interval(first.bbox, boundary_axis),
            axis_interval(second.bbox, boundary_axis),
        )
        if boundary is not None:
            choices.append((overlaps[path_axis], boundary_axis, path_axis, boundary))
    if not choices:
        return None
    path_length, boundary_axis, path_axis, boundary = max(choices)
    if path_length < config.lap.min_length:
        return None
    path_interval = _overlap_interval(first.bbox, second.bbox, path_axis)
    first_normal = axis_interval(first.bbox, frame.normal_axis)
    second_normal = axis_interval(second.bbox, frame.normal_axis)
    if first_normal[1] <= second_normal[0]:
        surface_first, surface_second = first_normal[1], second_normal[0]
    elif second_normal[1] <= first_normal[0]:
        surface_first, surface_second = first_normal[0], second_normal[1]
    else:
        surface_first = surface_second = _mid(_overlap_interval(first.bbox, second.bbox, frame.normal_axis))
    edge_a = [
        _point({boundary_axis: boundary, path_axis: value, frame.normal_axis: surface_first})
        for value in path_interval
    ]
    edge_b = [
        _point({boundary_axis: boundary, path_axis: value, frame.normal_axis: surface_second})
        for value in path_interval
    ]
    path = [
        tuple((a + b) * 0.5 for a, b in zip(first_point, second_point, strict=True))
        for first_point, second_point in zip(edge_a, edge_b, strict=True)
    ]
    confidence = _confidence(distance, config.lap.max_gap, path_length, config.lap.min_length)
    evidence = {
        "minimum_gap": distance,
        "face_gap": normal_gap,
        "overlap_area": overlap_area,
        "path_length": path_length,
        "normal_angle": 0.0,
        "path_axis": path_axis,
        "boundary_axis": boundary_axis,
        "bridge_edge_a": edge_a,
        "bridge_edge_b": edge_b,
        "closest_points": [closest_first, closest_second],
        "source_bboxes": [first.bbox, second.bbox],
    }
    relation = PartRelation(
        first.uid,
        second.uid,
        distance,
        overlap_area,
        path_length,
        0.0,
        "lap_candidate",
        confidence,
        evidence,
    )
    candidate = WeldCandidate(
        _candidate_uid(WeldType.LAP, first, second, path),
        WeldType.LAP,
        first.uid,
        second.uid,
        path,
        confidence,
        evidence=evidence,
    )
    return relation, candidate


def detect_weld_candidates(
    parts: list[PartRecord], shape_store: ShapeStore, config: WeldConfig
) -> tuple[list[PartRelation], list[WeldCandidate]]:
    """Detect weld candidates from projected B-Rep boundaries and plate fallbacks."""
    relations: list[PartRelation] = []
    candidates: list[WeldCandidate] = []
    for first, second in candidate_part_pairs(parts, config.adjacency.search_distance):
        first_frame = _plate_frame(first, config.plate_max_thickness)
        second_frame = _plate_frame(second, config.plate_max_thickness)
        distance, closest_first, closest_second = exact_shape_distance(
            first.uid, second.uid, shape_store
        )
        result: tuple[PartRelation, WeldCandidate] | None
        first_shape = shape_store.get(first.uid)
        second_shape = shape_store.get(second.uid)
        result = None
        if first.shape_type == "shell" and second.shape_type == "shell":
            result = _planar_overlap_candidate(
                first,
                second,
                first_shape,
                second_shape,
                distance,
                closest_first,
                closest_second,
                config,
            ) or _projected_boundary_candidate(
                first,
                second,
                first_shape,
                second_shape,
                distance,
                closest_first,
                closest_second,
                config,
            )
        if result is not None:
            relation, candidate = result
            relations.append(relation)
            candidates.append(candidate)
            continue
        if first_frame is None or second_frame is None:
            continue
        if first_frame.normal_axis != second_frame.normal_axis:
            result = _tee_candidate(
                first,
                second,
                first_frame,
                second_frame,
                distance,
                closest_first,
                closest_second,
                config,
            )
        else:
            result = _lap_candidate(
                first,
                second,
                first_frame,
                distance,
                closest_first,
                closest_second,
                config,
            ) or _butt_candidate(
                first,
                second,
                first_frame,
                distance,
                closest_first,
                closest_second,
                config,
            )
        if result is not None:
            relation, candidate = result
            relations.append(relation)
            candidates.append(candidate)
    return relations, candidates
