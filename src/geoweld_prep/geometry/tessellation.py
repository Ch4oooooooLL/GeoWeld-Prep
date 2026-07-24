from __future__ import annotations

from dataclasses import dataclass

from OCP.BRep import BRep_Tool
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Shape


@dataclass(slots=True)
class MeshData:
    part_uid: str
    vertices: list[tuple[float, float, float]]
    triangles: list[tuple[int, int, int]]
    color: tuple[int, int, int]


def tessellate(
    part_uid: str,
    shape: TopoDS_Shape,
    color: tuple[int, int, int],
    linear_deflection: float,
    angular_deflection: float,
) -> MeshData:
    mesher = BRepMesh_IncrementalMesh(
        shape, linear_deflection, False, angular_deflection, True
    )
    mesher.Perform()
    vertices: list[tuple[float, float, float]] = []
    triangles: list[tuple[int, int, int]] = []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face_s(explorer.Current())
        location = TopLoc_Location()
        triangulation = BRep_Tool.Triangulation_s(face, location)
        if triangulation is not None:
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
        explorer.Next()
    return MeshData(part_uid=part_uid, vertices=vertices, triangles=triangles, color=color)

