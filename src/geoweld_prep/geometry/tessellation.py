from __future__ import annotations

import math
from dataclasses import dataclass, field

from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.Bnd import Bnd_Box
from OCP.GProp import GProp_GProps
from OCP.ShapeFix import ShapeFix_Face
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_REVERSED, TopAbs_VERTEX
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.TopoDS import TopoDS, TopoDS_Shape


@dataclass(slots=True)
class MeshData:
    part_uid: str
    vertices: list[tuple[float, float, float]]
    triangles: list[tuple[int, int, int]]
    color: tuple[int, int, int]
    lines: list[tuple[int, ...]] = field(default_factory=list)
    points: list[int] = field(default_factory=list)
    failed_face_count: int = 0


def _append_face_mesh(
    face: object,
    vertices: list[tuple[float, float, float]],
    triangles: list[tuple[int, int, int]],
) -> bool:
    location = TopLoc_Location()
    triangulation = BRep_Tool.Triangulation_s(face, location)
    if triangulation is None:
        return False
    offset = len(vertices)
    transform = location.Transformation()
    for index in range(1, triangulation.NbNodes() + 1):
        point = triangulation.Node(index).Transformed(transform)
        vertices.append((float(point.X()), float(point.Y()), float(point.Z())))
    reversed_face = face.Orientation() == TopAbs_REVERSED
    for index in range(1, triangulation.NbTriangles() + 1):
        a, b, c = triangulation.Triangle(index).Get()
        if reversed_face:
            b, c = c, b
        triangles.append((offset + a - 1, offset + b - 1, offset + c - 1))
    return triangulation.NbTriangles() > 0


def _append_edge_lines(
    shape: TopoDS_Shape,
    vertices: list[tuple[float, float, float]],
    lines: list[tuple[int, ...]],
    linear_deflection: float,
) -> None:
    explorer = TopExp_Explorer(shape, TopAbs_EDGE)
    while explorer.More():
        edge = TopoDS.Edge_s(explorer.Current())
        adaptor = BRepAdaptor_Curve(edge)
        properties = GProp_GProps()
        BRepGProp.LinearProperties_s(edge, properties)
        length = abs(float(properties.Mass()))
        segments = max(1, min(256, int(length / max(linear_deflection, 0.05)) + 1))
        first = float(adaptor.FirstParameter())
        last = float(adaptor.LastParameter())
        if not (math.isfinite(first) and math.isfinite(last)):
            explorer.Next()
            continue
        indices: list[int] = []
        for index in range(segments + 1):
            point = adaptor.Value(first + (last - first) * index / segments)
            indices.append(len(vertices))
            vertices.append((float(point.X()), float(point.Y()), float(point.Z())))
        if len(indices) >= 2:
            lines.append(tuple(indices))
        explorer.Next()


def _append_standalone_points(
    shape: TopoDS_Shape,
    vertices: list[tuple[float, float, float]],
    points: list[int],
) -> None:
    edge_vertices = TopTools_IndexedMapOfShape()
    edge_explorer = TopExp_Explorer(shape, TopAbs_EDGE)
    while edge_explorer.More():
        TopExp.MapShapes_s(edge_explorer.Current(), TopAbs_VERTEX, edge_vertices)
        edge_explorer.Next()
    all_vertices = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_VERTEX, all_vertices)
    for index in range(1, all_vertices.Extent() + 1):
        vertex = all_vertices(index)
        if edge_vertices.Contains(vertex):
            continue
        point = BRep_Tool.Pnt_s(TopoDS.Vertex_s(vertex))
        points.append(len(vertices))
        vertices.append((float(point.X()), float(point.Y()), float(point.Z())))


def tessellate(
    part_uid: str,
    shape: TopoDS_Shape,
    color: tuple[int, int, int],
    linear_deflection: float,
    angular_deflection: float,
) -> MeshData:
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box, False)
    if box.IsVoid():
        effective_linear_deflection = linear_deflection
    else:
        bounds = box.Get()
        diagonal = math.sqrt(
            sum((bounds[axis + 3] - bounds[axis]) ** 2 for axis in range(3))
        )
        # Absolute 0.5 mm preview tolerance is too coarse for clips, holes and
        # embossments on otherwise valid HyperMesh parts. Scale down for small
        # geometry while retaining the configured cap on large assemblies.
        effective_linear_deflection = min(
            linear_deflection, max(diagonal * 0.002, 1e-4)
        )
    mesher = BRepMesh_IncrementalMesh(
        shape, effective_linear_deflection, False, angular_deflection, True
    )
    mesher.Perform()
    vertices: list[tuple[float, float, float]] = []
    triangles: list[tuple[int, int, int]] = []
    lines: list[tuple[int, ...]] = []
    points: list[int] = []
    failed_face_count = 0
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face_s(explorer.Current())
        if not _append_face_mesh(face, vertices, triangles):
            # Retry a skipped face independently, then on a repaired preview
            # copy. Source B-Rep topology remains untouched.
            BRepMesh_IncrementalMesh(
                face,
                max(effective_linear_deflection * 0.25, 1e-4),
                False,
                max(angular_deflection * 0.5, 0.05),
                True,
            ).Perform()
            if not _append_face_mesh(face, vertices, triangles):
                fixer = ShapeFix_Face(face)
                fixer.Perform()
                preview_face = fixer.Face()
                BRepMesh_IncrementalMesh(
                    preview_face,
                    max(effective_linear_deflection * 0.25, 1e-4),
                    False,
                    max(angular_deflection * 0.5, 0.05),
                    True,
                ).Perform()
                if not _append_face_mesh(preview_face, vertices, triangles):
                    failed_face_count += 1
        explorer.Next()
    if failed_face_count or not triangles:
        _append_edge_lines(shape, vertices, lines, effective_linear_deflection)
    _append_standalone_points(shape, vertices, points)
    return MeshData(
        part_uid=part_uid,
        vertices=vertices,
        triangles=triangles,
        color=color,
        lines=lines,
        points=points,
        failed_face_count=failed_face_count,
    )

