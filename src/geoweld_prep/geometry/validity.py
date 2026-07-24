from __future__ import annotations

from OCP.BRepCheck import BRepCheck_Analyzer, BRepCheck_Status
from OCP.TopAbs import (
    TopAbs_EDGE,
    TopAbs_FACE,
    TopAbs_SHELL,
    TopAbs_VERTEX,
    TopAbs_WIRE,
)
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
from OCP.TopoDS import TopoDS_Shape


def _all_subshapes_valid(
    shape: TopoDS_Shape, analyzer: BRepCheck_Analyzer
) -> bool:
    for kind in (TopAbs_FACE, TopAbs_WIRE, TopAbs_EDGE, TopAbs_VERTEX):
        explorer = TopExp_Explorer(shape, kind)
        while explorer.More():
            if not analyzer.IsValid(explorer.Current()):
                return False
            explorer.Next()
    return True


def is_valid_geometry(
    shape: TopoDS_Shape, *, allow_non_manifold_surface: bool = False
) -> bool:
    """Accept intentional non-manifold shells without hiding damaged geometry."""
    analyzer = BRepCheck_Analyzer(shape)
    if analyzer.IsValid():
        return True
    if not allow_non_manifold_surface or not _all_subshapes_valid(shape, analyzer):
        return False

    has_not_connected_shell = False
    explorer = TopExp_Explorer(shape, TopAbs_SHELL)
    while explorer.More():
        shell = explorer.Current()
        if not analyzer.IsValid(shell):
            statuses = set(analyzer.Result(shell).Status())
            if statuses != {BRepCheck_Status.BRepCheck_NotConnected}:
                return False
            has_not_connected_shell = True
        explorer.Next()
    if not has_not_connected_shell:
        return False

    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    return any(
        edge_faces.FindFromIndex(index).Size() >= 3
        for index in range(1, edge_faces.Extent() + 1)
    )
