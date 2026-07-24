from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from OCP.BOPAlgo import BOPAlgo_Splitter
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeVertex,
    BRepBuilderAPI_Sewing,
)
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import GeomAbs_Line, GeomAbs_Plane
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopTools import (
    TopTools_IndexedDataMapOfShapeListOfShape,
    TopTools_IndexedMapOfShape,
)
from OCP.TopoDS import TopoDS, TopoDS_Edge, TopoDS_Face, TopoDS_Shape
from OCP.gp import gp_Pnt

from geoweld_prep.domain.part import PartRecord
from geoweld_prep.domain.weld import WeldSurfaceRecord
from geoweld_prep.geometry.step_io import ShapeStore
from geoweld_prep.utils.exceptions import GeoWeldError


@dataclass(frozen=True, slots=True)
class TopologyStatistics:
    face_count: int
    edge_count: int
    shared_edge_count: int
    non_manifold_edge_count: int


@dataclass(frozen=True, slots=True)
class FeatureMatchStatistics:
    rail_edge_count: int
    equivalent_rail_edge_count: int
    shared_rail_edge_count: int
    max_equivalence_error: float
    max_shared_error: float


class FeatureEdgeStatus(StrEnum):
    SHARED = "shared"
    EQUIVALENT = "equivalent"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class FeatureEdgeDiagnostic:
    rail: TopoDS_Edge
    status: FeatureEdgeStatus
    max_error: float
    adjacent_face_count: int
    weld_shape_index: int


@dataclass(frozen=True, slots=True)
class SourceFeatureStatistics:
    max_forward_error: float
    max_reverse_error: float
    relative_area_error: float
    surface_type_mismatch_count: int


@dataclass(frozen=True, slots=True)
class TopologyPolyline:
    category: str
    points: tuple[tuple[float, float, float], ...]


@dataclass(frozen=True, slots=True)
class TopologyViewData:
    polylines: tuple[TopologyPolyline, ...]
    topology: TopologyStatistics
    features: FeatureMatchStatistics
    source_features: SourceFeatureStatistics


@dataclass(frozen=True, slots=True)
class _OutputEdgeRecord:
    edge: TopoDS_Edge
    owner_kinds: frozenset[str]
    face_count: int


def _unique_shapes(shapes: Iterable[TopoDS_Shape]) -> list[TopoDS_Shape]:
    """Return topologically unique shapes from an OCCT list-like object."""
    unique: list[TopoDS_Shape] = []
    for shape in shapes:
        if not any(shape.IsSame(existing) for existing in unique):
            unique.append(shape)
    return unique


def _faces(shape: TopoDS_Shape) -> list[TopoDS_Face]:
    face_map = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_FACE, face_map)
    return [
        TopoDS.Face_s(face_map.FindKey(index))
        for index in range(1, face_map.Extent() + 1)
    ]


def _edges(shape: TopoDS_Shape) -> list[TopoDS_Edge]:
    result: list[TopoDS_Edge] = []
    explorer = TopExp_Explorer(shape, TopAbs_EDGE)
    while explorer.More():
        result.append(TopoDS.Edge_s(explorer.Current()))
        explorer.Next()
    return result


def _distance(first: TopoDS_Shape, second: TopoDS_Shape) -> float:
    calculator = BRepExtrema_DistShapeShape(first, second)
    calculator.Perform()
    if not calculator.IsDone() or calculator.NbSolution() == 0:
        return float("inf")
    return float(calculator.Value())


def _edge_is_closed(edge: TopoDS_Edge) -> bool:
    return bool(BRepAdaptor_Curve(edge).IsClosed())


def _sample_vertices(
    edge: TopoDS_Edge, fractions: tuple[float, ...]
) -> list[TopoDS_Shape]:
    adaptor = BRepAdaptor_Curve(edge)
    first = adaptor.FirstParameter()
    span = adaptor.LastParameter() - first
    vertices: list[TopoDS_Shape] = []
    for fraction in fractions:
        point = adaptor.Value(first + span * fraction)
        vertices.append(
            BRepBuilderAPI_MakeVertex(
                gp_Pnt(point.X(), point.Y(), point.Z())
            ).Vertex()
        )
    return vertices


def _endpoint_vertices(edge: TopoDS_Edge) -> list[TopoDS_Shape]:
    return _sample_vertices(edge, (0.0, 1.0))


def _edge_lies_on_shape(
    edge: TopoDS_Edge, shape: TopoDS_Shape, tolerance: float
) -> bool:
    return all(
        _distance(vertex, shape) <= tolerance
        for vertex in _sample_vertices(edge, (0.0, 0.5, 1.0))
    )


def _edge_lies_on_existing_boundary(
    edge: TopoDS_Edge, source_edges: list[TopoDS_Edge], tolerance: float
) -> bool:
    return all(
        any(_distance(vertex, source_edge) <= tolerance for source_edge in source_edges)
        for vertex in _sample_vertices(edge, (0.0, 0.5, 1.0))
    )


def _endpoints_lie_on_boundaries(
    edge: TopoDS_Edge, source_edges: list[TopoDS_Edge], tolerance: float
) -> bool:
    return all(
        any(_distance(vertex, source_edge) <= tolerance for source_edge in source_edges)
        for vertex in _endpoint_vertices(edge)
    )


def _edge_belongs_to_closed_chain(
    edge: TopoDS_Edge,
    weld_shape: TopoDS_Shape,
    source: TopoDS_Shape,
    tolerance: float,
) -> bool:
    """Return true when adjacent weld edges continue both ends on the source."""
    neighbours = [
        candidate
        for candidate in _edges(weld_shape)
        if not candidate.IsSame(edge)
        and _edge_lies_on_shape(candidate, source, tolerance)
    ]
    return all(
        any(_distance(endpoint, neighbour) <= tolerance for neighbour in neighbours)
        for endpoint in _endpoint_vertices(edge)
    )


def _requires_extended_cutter(
    weld_face: TopoDS_Face,
    weld_shape: TopoDS_Shape,
    source_shapes: list[TopoDS_Shape],
    tolerance: float,
) -> bool:
    if BRepAdaptor_Surface(weld_face).GetType() != GeomAbs_Plane:
        return False
    for source in source_shapes:
        source_edges = _edges(source)
        for edge in _edges(weld_face):
            if not _edge_lies_on_shape(edge, source, tolerance) or _edge_is_closed(edge):
                continue
            if _edge_lies_on_existing_boundary(edge, source_edges, tolerance):
                continue
            if _endpoints_lie_on_boundaries(edge, source_edges, tolerance):
                continue
            if _edge_belongs_to_closed_chain(
                edge, weld_shape, source, tolerance
            ):
                continue
            return True
    return False


def _extended_planar_face(face: TopoDS_Face) -> TopoDS_Face:
    surface = BRep_Tool.Surface_s(face)
    return BRepBuilderAPI_MakeFace(
        surface,
        -100000.0,
        100000.0,
        -100000.0,
        100000.0,
        1e-7,
    ).Face()


def topology_statistics(shape: TopoDS_Shape) -> TopologyStatistics:
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    ancestor_counts = [
        len(_unique_shapes(edge_faces.FindFromIndex(index)))
        for index in range(1, edge_faces.Extent() + 1)
    ]
    return TopologyStatistics(
        face_count=len(_faces(shape)),
        edge_count=edge_faces.Extent(),
        shared_edge_count=sum(count >= 2 for count in ancestor_counts),
        non_manifold_edge_count=sum(count >= 3 for count in ancestor_counts),
    )


def _shared_edges(shape: TopoDS_Shape) -> list[TopoDS_Edge]:
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    return [
        TopoDS.Edge_s(edge_faces.FindKey(index))
        for index in range(1, edge_faces.Extent() + 1)
        if len(_unique_shapes(edge_faces.FindFromIndex(index))) >= 2
    ]


def _face_owner_kind(
    face: TopoDS_Face,
    source_shapes: list[TopoDS_Shape],
    weld_shapes: list[TopoDS_Shape],
) -> str:
    samples = _face_sample_vertices(face)
    source_distance = min(
        (
            max(_distance(sample, shape) for sample in samples)
            for shape in source_shapes
        ),
        default=float("inf"),
    )
    weld_distance = min(
        (
            max(_distance(sample, shape) for sample in samples)
            for shape in weld_shapes
        ),
        default=float("inf"),
    )
    return "weld" if weld_distance < source_distance else "source"


def _face_sample_vertices(face: TopoDS_Face) -> list[TopoDS_Shape]:
    """Sample trimmed face geometry; a mass centroid may lie inside a hole."""
    mesher = BRepMesh_IncrementalMesh(face, 0.5, False, 0.2, True)
    mesher.Perform()
    location = TopLoc_Location()
    triangulation = BRep_Tool.Triangulation_s(face, location)
    if triangulation is None or triangulation.NbNodes() == 0:
        properties = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, properties)
        return [BRepBuilderAPI_MakeVertex(properties.CentreOfMass()).Vertex()]
    transform = location.Transformation()
    node_count = triangulation.NbNodes()
    stride = max(1, node_count // 8)
    indices = list(range(1, node_count + 1, stride))
    if indices[-1] != node_count:
        indices.append(node_count)
    return [
        BRepBuilderAPI_MakeVertex(
            triangulation.Node(index).Transformed(transform)
        ).Vertex()
        for index in indices
    ]


def _output_edge_records(
    shape: TopoDS_Shape,
    source_shapes: list[TopoDS_Shape],
    weld_shapes: list[TopoDS_Shape],
) -> list[_OutputEdgeRecord]:
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    owner_cache: dict[int, str] = {}

    def owner_kind(face: TopoDS_Face) -> str:
        key = hash(face)
        if key not in owner_cache:
            owner_cache[key] = _face_owner_kind(
                face, source_shapes, weld_shapes
            )
        return owner_cache[key]

    records: list[_OutputEdgeRecord] = []
    for index in range(1, edge_faces.Extent() + 1):
        ancestor_faces = _unique_shapes(edge_faces.FindFromIndex(index))
        owner_kinds = frozenset(
            owner_kind(TopoDS.Face_s(face))
            for face in ancestor_faces
        )
        records.append(
            _OutputEdgeRecord(
                TopoDS.Edge_s(edge_faces.FindKey(index)),
                owner_kinds,
                len(ancestor_faces),
            )
        )
    return records


def _record_lies_on_rail(
    record: _OutputEdgeRecord, rail: TopoDS_Edge, tolerance: float
) -> bool:
    return all(
        _distance(point, rail) <= tolerance
        for point in _sample_vertices(
            record.edge, (0.0, 0.125, 0.25, 0.5, 0.75, 0.875, 1.0)
        )
    )


def _endpoint_has_owner(
    endpoint: TopoDS_Shape,
    records: list[_OutputEdgeRecord],
    owner: str,
    tolerance: float,
) -> bool:
    return any(
        owner in record.owner_kinds
        and any(
            _distance(endpoint, candidate_endpoint) <= tolerance
            for candidate_endpoint in _endpoint_vertices(record.edge)
        )
        for record in records
    )


def feature_edge_diagnostics(
    shape: TopoDS_Shape,
    source_shapes: list[TopoDS_Shape],
    weld_shapes: list[TopoDS_Shape],
    tolerance: float,
) -> list[FeatureEdgeDiagnostic]:
    """Classify full rail coverage with source/weld ownership and endpoint checks."""
    rails = [
        (edge, weld_shape_index)
        for weld_shape_index, weld_shape in enumerate(weld_shapes)
        for edge in _edges(weld_shape)
        if any(
            _edge_lies_on_shape(edge, source, tolerance)
            for source in source_shapes
        )
    ]
    output_records = _output_edge_records(shape, source_shapes, weld_shapes)
    diagnostics: list[FeatureEdgeDiagnostic] = []
    for rail, weld_shape_index in rails:
        candidates = [
            record
            for record in output_records
            if _record_lies_on_rail(record, rail, tolerance)
        ]
        rail_points = _sample_vertices(
            rail,
            (
                0.0,
                0.0625,
                0.125,
                0.25,
                0.375,
                0.5,
                0.625,
                0.75,
                0.875,
                0.9375,
                1.0,
            ),
        )
        max_error = max(
            (
                min(_distance(point, record.edge) for record in candidates)
                if candidates
                else float("inf")
            )
            for point in rail_points
        )
        shared_coverage = all(
            any(
                {"source", "weld"} <= record.owner_kinds
                and _distance(point, record.edge) <= tolerance
                for record in candidates
            )
            for point in rail_points
        )
        equivalent_coverage = all(
            all(
                any(
                    owner in record.owner_kinds
                    and _distance(point, record.edge) <= tolerance
                    for record in candidates
                )
                for owner in ("source", "weld")
            )
            for point in rail_points
        )
        endpoints = _endpoint_vertices(rail)
        shared_endpoints = all(
            any(
                {"source", "weld"} <= record.owner_kinds
                and any(
                    _distance(endpoint, candidate_endpoint) <= tolerance
                    for candidate_endpoint in _endpoint_vertices(record.edge)
                )
                for record in candidates
            )
            for endpoint in endpoints
        )
        equivalent_endpoints = all(
            all(
                _endpoint_has_owner(
                    endpoint, candidates, owner, tolerance
                )
                for owner in ("source", "weld")
            )
            for endpoint in endpoints
        )
        interior_points = _sample_vertices(
            rail, (0.125, 0.25, 0.5, 0.75, 0.875)
        )
        cardinalities = [
            {
                record.face_count
                for record in candidates
                if {"source", "weld"} <= record.owner_kinds
                and _distance(point, record.edge) <= tolerance
            }
            for point in interior_points
        ]
        adjacent_face_count = (
            next(iter(cardinalities[0]))
            if cardinalities
            and len(cardinalities[0]) == 1
            and all(values == cardinalities[0] for values in cardinalities)
            else 0
        )
        if shared_coverage and shared_endpoints:
            status = (
                FeatureEdgeStatus.SHARED
                if adjacent_face_count >= 2
                else FeatureEdgeStatus.FAILED
            )
        elif equivalent_coverage and equivalent_endpoints:
            status = FeatureEdgeStatus.EQUIVALENT
        else:
            status = FeatureEdgeStatus.FAILED
        diagnostics.append(
            FeatureEdgeDiagnostic(
                rail,
                status,
                max_error,
                adjacent_face_count,
                weld_shape_index,
            )
        )
    return diagnostics


def feature_match_statistics(
    shape: TopoDS_Shape,
    source_shapes: list[TopoDS_Shape],
    weld_shapes: list[TopoDS_Shape],
    tolerance: float,
) -> FeatureMatchStatistics:
    """Summarize robust, owner-aware feature-line diagnostics."""
    diagnostics = feature_edge_diagnostics(
        shape, source_shapes, weld_shapes, tolerance
    )
    equivalent_errors = [
        item.max_error
        for item in diagnostics
        if item.status in {FeatureEdgeStatus.SHARED, FeatureEdgeStatus.EQUIVALENT}
    ]
    shared_errors = [
        item.max_error
        for item in diagnostics
        if item.status == FeatureEdgeStatus.SHARED
    ]
    return FeatureMatchStatistics(
        rail_edge_count=len(diagnostics),
        equivalent_rail_edge_count=sum(
            item.status != FeatureEdgeStatus.FAILED for item in diagnostics
        ),
        shared_rail_edge_count=sum(
            item.status == FeatureEdgeStatus.SHARED for item in diagnostics
        ),
        max_equivalence_error=max(equivalent_errors, default=0.0),
        max_shared_error=max(shared_errors, default=0.0),
    )


def _surface_area(shape: TopoDS_Shape) -> float:
    properties = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, properties)
    return abs(float(properties.Mass()))


def source_feature_statistics(
    shape: TopoDS_Shape,
    source_shapes: list[TopoDS_Shape],
    weld_shapes: list[TopoDS_Shape],
) -> SourceFeatureStatistics:
    """Verify that topology work only trims source faces and never deforms them."""
    original_faces = [face for source in source_shapes for face in _faces(source)]
    output_source_faces = [
        face
        for face in _faces(shape)
        if _face_owner_kind(face, source_shapes, weld_shapes) == "source"
    ]
    forward_errors: list[float] = []
    type_mismatches = 0
    for face in output_source_faces:
        samples = _face_sample_vertices(face)
        fits = [
            max(_distance(sample, original) for sample in samples)
            for original in original_faces
        ]
        if not fits:
            forward_errors.append(float("inf"))
            type_mismatches += 1
            continue
        owner = original_faces[min(range(len(fits)), key=fits.__getitem__)]
        forward_errors.append(min(fits))
        if BRepAdaptor_Surface(face).GetType() != BRepAdaptor_Surface(owner).GetType():
            type_mismatches += 1

    reverse_errors = [
        min(
            _distance(sample, output_face)
            for output_face in output_source_faces
        )
        if output_source_faces
        else float("inf")
        for original in original_faces
        for sample in _face_sample_vertices(original)
    ]
    original_area = sum(_surface_area(source) for source in source_shapes)
    output_area = sum(_surface_area(face) for face in output_source_faces)
    return SourceFeatureStatistics(
        max_forward_error=max(forward_errors, default=0.0),
        max_reverse_error=max(reverse_errors, default=0.0),
        relative_area_error=(
            abs(output_area - original_area) / original_area
            if original_area > 0.0
            else 0.0
        ),
        surface_type_mismatch_count=type_mismatches,
    )


def _edge_polyline(edge: TopoDS_Edge) -> tuple[tuple[float, float, float], ...]:
    adaptor = BRepAdaptor_Curve(edge)
    sample_count = 2 if adaptor.GetType() == GeomAbs_Line else 49
    first = adaptor.FirstParameter()
    span = adaptor.LastParameter() - first
    return tuple(
        (
            float(point.X()),
            float(point.Y()),
            float(point.Z()),
        )
        for index in range(sample_count)
        for point in [adaptor.Value(first + span * index / (sample_count - 1))]
    )


def build_topology_view_data(
    shape: TopoDS_Shape,
    source_shapes: list[TopoDS_Shape],
    weld_shapes: list[TopoDS_Shape],
    tolerance: float = 1e-5,
) -> TopologyViewData:
    """Create the visual topology overlay from the same export diagnostics."""
    polylines: list[TopologyPolyline] = []
    edge_faces = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_faces)
    for index in range(1, edge_faces.Extent() + 1):
        ancestor_count = len(
            _unique_shapes(edge_faces.FindFromIndex(index))
        )
        category = (
            "free"
            if ancestor_count == 1
            else "two_face"
            if ancestor_count == 2
            else "three_face"
            if ancestor_count == 3
            else "multi_face"
        )
        edge = TopoDS.Edge_s(edge_faces.FindKey(index))
        polylines.append(TopologyPolyline(category, _edge_polyline(edge)))

    diagnostics = feature_edge_diagnostics(
        shape, source_shapes, weld_shapes, tolerance
    )
    for diagnostic in diagnostics:
        if diagnostic.status == FeatureEdgeStatus.SHARED:
            category = (
                "feature_two_face"
                if diagnostic.adjacent_face_count == 2
                else "feature_three_face"
                if diagnostic.adjacent_face_count == 3
                else "feature_multi_face"
            )
        else:
            category = f"feature_{diagnostic.status.value}"
        polylines.append(
            TopologyPolyline(
                category,
                _edge_polyline(diagnostic.rail),
            )
        )
    return TopologyViewData(
        polylines=tuple(polylines),
        topology=topology_statistics(shape),
        features=feature_match_statistics(
            shape, source_shapes, weld_shapes, tolerance
        ),
        source_features=source_feature_statistics(
            shape, source_shapes, weld_shapes
        ),
    )


def _sew_with_equivalence(
    shape: TopoDS_Shape, tolerance: float
) -> TopoDS_Shape:
    sewing = BRepBuilderAPI_Sewing()
    sewing.SetTolerance(tolerance)
    sewing.SetMinTolerance(tolerance)
    sewing.SetMaxTolerance(tolerance)
    sewing.SetLocalTolerancesMode(False)
    sewing.SetSameParameterMode(True)
    sewing.SetNonManifoldMode(True)
    for face in _faces(shape):
        sewing.Add(face)
    sewing.Perform()
    return sewing.SewedShape()


def build_connected_topology(
    parts: list[PartRecord],
    source_store: ShapeStore,
    surfaces: list[WeldSurfaceRecord],
    weld_store: ShapeStore,
    tolerance: float = 1e-6,
) -> tuple[TopoDS_Shape, TopologyStatistics]:
    """Imprint weld boundaries and sew all shell faces into shared topology."""
    source_shapes = [source_store.get(part.uid) for part in parts]
    weld_shapes = [
        weld_store.get(surface.uid) for surface in surfaces if surface.status == "built"
    ]
    splitter = BOPAlgo_Splitter()
    for shape in source_shapes + weld_shapes:
        splitter.AddArgument(shape)
    for weld_shape in weld_shapes:
        for weld_face in _faces(weld_shape):
            if _requires_extended_cutter(
                weld_face, weld_shape, source_shapes, tolerance
            ):
                splitter.AddTool(_extended_planar_face(weld_face))
    splitter.SetFuzzyValue(tolerance)
    splitter.Perform()
    if splitter.HasErrors():
        raise GeoWeldError("Source/weld topology imprint failed.")

    result = splitter.Shape()
    connected = _sew_with_equivalence(result, tolerance)
    if connected.IsNull():
        raise GeoWeldError("Source/weld topology sewing failed.")
    feature_tolerance = max(tolerance * 10.0, 1e-5)
    feature_matches = feature_match_statistics(
        connected, source_shapes, weld_shapes, feature_tolerance
    )
    if feature_matches.equivalent_rail_edge_count < feature_matches.rail_edge_count:
        connected = _sew_with_equivalence(result, feature_tolerance)
        feature_matches = feature_match_statistics(
            connected, source_shapes, weld_shapes, feature_tolerance
        )
    if feature_matches.equivalent_rail_edge_count < feature_matches.rail_edge_count:
        raise GeoWeldError(
            "Edge equivalence could not match every weld rail without changing geometry."
        )
    if not BRepCheck_Analyzer(connected).IsValid():
        raise GeoWeldError("Connected source/weld topology is invalid before STEP export.")
    export_shape = connected
    export_matches = feature_match_statistics(
        export_shape, source_shapes, weld_shapes, feature_tolerance
    )
    if export_matches.equivalent_rail_edge_count < export_matches.rail_edge_count:
        raise GeoWeldError(
            "STEP fallback could not preserve every weld feature edge."
        )
    source_features = source_feature_statistics(
        export_shape, source_shapes, weld_shapes
    )
    if (
        source_features.max_forward_error > feature_tolerance
        or source_features.max_reverse_error > feature_tolerance
        or source_features.relative_area_error > 1e-8
        or source_features.surface_type_mismatch_count > 0
    ):
        raise GeoWeldError(
            "Topology operation changed a primary source-surface feature."
        )
    statistics = topology_statistics(export_shape)
    if statistics.shared_edge_count == 0:
        raise GeoWeldError("Connected model contains no shared topology edges.")
    return export_shape, statistics
