from __future__ import annotations

from dataclasses import dataclass

from OCP.BRepCheck import BRepCheck_Analyzer, BRepCheck_Status
from OCP.TopAbs import (
    TopAbs_EDGE,
    TopAbs_FACE,
    TopAbs_SHELL,
    TopAbs_VERTEX,
    TopAbs_WIRE,
)
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopTools import (
    TopTools_IndexedDataMapOfShapeListOfShape,
    TopTools_IndexedMapOfShape,
)
from OCP.TopoDS import TopoDS_Shape


@dataclass(frozen=True, slots=True)
class GeometryValidity:
    strict_valid: bool
    topology_valid: bool
    usable: bool
    classification: str
    statuses: tuple[str, ...] = ()

    @property
    def warning_code(self) -> str:
        if self.strict_valid:
            return ""
        if self.statuses == ("BRepCheck_NotConnected",):
            return ""
        details = ",".join(self.statuses) or "UNSPECIFIED"
        if self.usable:
            return f"CAE_COMPATIBLE_GEOMETRY: {self.classification}: {details}"
        return f"INVALID_SHAPE: {details}"


_CAE_COMPATIBLE_STATUSES = {
    "BRepCheck_BadOrientation",
    "BRepCheck_BadOrientationOfSubshape",
    "BRepCheck_FreeEdge",
    "BRepCheck_InvalidCurveOnSurface",
    "BRepCheck_InvalidDegeneratedFlag",
    "BRepCheck_InvalidImbricationOfWires",
    "BRepCheck_InvalidMultiConnexity",
    "BRepCheck_InvalidSameParameterFlag",
    "BRepCheck_InvalidSameRangeFlag",
    "BRepCheck_InvalidToleranceValue",
    "BRepCheck_InvalidWire",
    "BRepCheck_IntersectingWires",
    "BRepCheck_NotClosed",
    "BRepCheck_NotConnected",
    "BRepCheck_RedundantEdge",
    "BRepCheck_RedundantWire",
    "BRepCheck_SelfIntersectingWire",
    "BRepCheck_UnorientableShape",
}


def _status_names(shape: TopoDS_Shape, analyzer: BRepCheck_Analyzer) -> tuple[str, ...]:
    shapes = TopTools_IndexedMapOfShape()
    shapes.Add(shape)
    TopExp.MapShapes_s(shape, shapes)
    statuses: set[str] = set()
    for index in range(1, shapes.Extent() + 1):
        subshape = shapes(index)
        try:
            result = analyzer.Result(subshape)
            if result is None:
                continue
            statuses.update(
                status.name
                for status in result.Status()
                if status != BRepCheck_Status.BRepCheck_NoError
            )
            result.InitContextIterator()
            while result.MoreShapeInContext():
                context = result.ContextualShape()
                statuses.update(
                    status.name
                    for status in result.StatusOnShape(context)
                    if status != BRepCheck_Status.BRepCheck_NoError
                )
                result.NextShapeInContext()
        except (AttributeError, RuntimeError, TypeError):
            statuses.add("BRepCheck_CheckFail")
    return tuple(sorted(statuses))


def analyze_geometry(shape: TopoDS_Shape) -> GeometryValidity:
    """Classify strict OCCT defects separately from CAE-usable geometry."""
    try:
        strict_analyzer = BRepCheck_Analyzer(shape, True, True)
        strict_valid = bool(strict_analyzer.IsValid())
    except (RuntimeError, TypeError, ValueError):
        return GeometryValidity(
            False, False, False, "damaged", ("BRepCheck_CheckFail",)
        )
    if strict_valid:
        return GeometryValidity(True, True, True, "strict")
    statuses = _status_names(shape, strict_analyzer)
    try:
        topology_analyzer = BRepCheck_Analyzer(shape, False, True)
        topology_valid = bool(topology_analyzer.IsValid())
    except (RuntimeError, TypeError, ValueError):
        topology_valid = False
        statuses = tuple(sorted({*statuses, "BRepCheck_CheckFail"}))
    if topology_valid:
        return GeometryValidity(
            False, True, True, "exchange_parameterization", statuses
        )
    if statuses and set(statuses) <= _CAE_COMPATIBLE_STATUSES:
        return GeometryValidity(False, False, True, "cae_surface_topology", statuses)
    return GeometryValidity(False, topology_valid, False, "damaged", statuses)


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
