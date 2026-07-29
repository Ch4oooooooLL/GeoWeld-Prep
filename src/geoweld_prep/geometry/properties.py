from __future__ import annotations

from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.Bnd import Bnd_Box
from OCP.GProp import GProp_GProps
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.TopoDS import TopoDS_Shape

from geoweld_prep.domain.part import BoundingBox, Vector3
from geoweld_prep.geometry.validity import GeometryValidity, analyze_geometry


def count_subshapes(shape: TopoDS_Shape, kind: object) -> int:
    shape_map = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, shape_map)
    return shape_map.Extent()


def shape_properties(
    shape: TopoDS_Shape,
    validity: GeometryValidity | None = None,
) -> tuple[BoundingBox, Vector3, float, float, int, int, str, bool]:
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box, False)
    bbox = tuple(float(value) for value in box.Get())

    surface = GProp_GProps()
    try:
        BRepGProp.SurfaceProperties_s(shape, surface)
        area = abs(float(surface.Mass()))
    except (RuntimeError, TypeError, ValueError):
        area = 0.0

    volume_props = GProp_GProps()
    try:
        BRepGProp.VolumeProperties_s(shape, volume_props)
        volume = abs(float(volume_props.Mass()))
    except (RuntimeError, TypeError, ValueError):
        volume = 0.0
    if volume > 1e-12:
        center = volume_props.CentreOfMass()
        centroid = (float(center.X()), float(center.Y()), float(center.Z()))
    elif area > 1e-12:
        center = surface.CentreOfMass()
        centroid = (float(center.X()), float(center.Y()), float(center.Z()))
    else:
        centroid = tuple((bbox[axis] + bbox[axis + 3]) * 0.5 for axis in range(3))

    face_count = count_subshapes(shape, TopAbs_FACE)
    edge_count = count_subshapes(shape, TopAbs_EDGE)
    solid_count = count_subshapes(shape, TopAbs_SOLID)
    shell_count = count_subshapes(shape, TopAbs_SHELL)
    shape_type = "solid" if solid_count else "shell" if shell_count else "other"
    return (
        bbox,
        centroid,
        volume,
        area,
        face_count,
        edge_count,
        shape_type,
        (validity or analyze_geometry(shape)).usable,
    )
