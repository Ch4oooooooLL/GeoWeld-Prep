from __future__ import annotations

from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.TopAbs import TopAbs_EDGE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

from geoweld_prep.domain.part import PartRecord
from geoweld_prep.geometry.properties import shape_properties
from geoweld_prep.geometry.step_io import _body_shapes
from geoweld_prep.geometry.step_io import ShapeStore
from geoweld_prep.geometry.validity import analyze_geometry
from geoweld_prep.weld_recognition.detector import (
    _edge_compound,
    _nominal_thickness,
    _pair_search_distance,
    _project_edge,
    _project_point_to_underlying_surface,
    _robust_pair_distance,
    _shape_edges,
)
from geoweld_prep.weld_recognition import detector


def test_hypermesh_style_nested_solid_container_is_split_into_bodies() -> None:
    builder = BRep_Builder()
    inner = TopoDS_Compound()
    outer = TopoDS_Compound()
    builder.MakeCompound(inner)
    builder.MakeCompound(outer)
    builder.Add(inner, BRepPrimAPI_MakeBox(10, 10, 2).Shape())
    builder.Add(inner, BRepPrimAPI_MakeBox(gp_Pnt(20, 0, 0), 10, 10, 2).Shape())
    builder.Add(outer, inner)

    bodies = _body_shapes(outer)

    assert len(bodies) == 2
    assert all(body.ShapeType() == TopAbs_SOLID for body in bodies)


def test_projection_keeps_local_contact_segment_of_long_edge() -> None:
    source = BRepBuilderAPI_MakeFace(
        gp_Pln(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 0, 100, 0, 20
    ).Shape()
    target = BRepBuilderAPI_MakeFace(
        gp_Pln(gp_Pnt(0, 0, 1.5), gp_Dir(0, 0, 1)), 40, 60, -10, 10
    ).Shape()
    source_edge = max(_shape_edges(source), key=lambda edge: _edge_span(edge))

    strips = _project_edge(
        source_edge,
        source,
        target,
        _edge_compound(_shape_edges(target)),
        3.0,
        60.0,
    )

    assert strips
    assert 15.0 <= max(strip.length for strip in strips) <= 25.0


def test_remote_edge_is_rejected_before_point_projection(monkeypatch) -> None:
    source = BRepBuilderAPI_MakeFace(
        gp_Pln(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 0, 100, 0, 20
    ).Shape()
    target = BRepBuilderAPI_MakeFace(
        gp_Pln(gp_Pnt(0, 0, 100), gp_Dir(0, 0, 1)), 0, 100, 0, 20
    ).Shape()
    calls = 0

    def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return None

    monkeypatch.setattr(detector, "_project_point", counted)
    strips = _project_edge(
        _shape_edges(source)[0],
        source,
        target,
        _edge_compound(_shape_edges(target)),
        3.0,
        60.0,
    )

    assert strips == []
    assert calls == 0


def test_exchange_parameter_flag_is_cae_usable_instead_of_invalid() -> None:
    shape = BRepPrimAPI_MakeBox(10, 10, 1).Shape()
    edge = TopoDS.Edge_s(TopExp_Explorer(shape, TopAbs_EDGE).Current())
    BRep_Builder().SameParameter(edge, False)

    validity = analyze_geometry(shape)

    assert not validity.strict_valid
    assert validity.usable
    assert validity.classification == "cae_surface_topology"
    assert "BRepCheck_InvalidSameParameterFlag" in validity.statuses
    assert validity.warning_code.startswith("CAE_COMPATIBLE_GEOMETRY")


def test_hypermesh_style_self_intersecting_trim_is_cae_usable() -> None:
    polygon = BRepBuilderAPI_MakePolygon()
    for x, y in ((0, 0), (10, 10), (0, 10), (10, 0)):
        polygon.Add(gp_Pnt(x, y, 0))
    polygon.Close()
    face = BRepBuilderAPI_MakeFace(polygon.Wire()).Face()

    validity = analyze_geometry(face)

    assert not validity.strict_valid
    assert validity.usable
    assert "BRepCheck_SelfIntersectingWire" in validity.statuses
    assert validity.warning_code.startswith("CAE_COMPATIBLE_GEOMETRY")


def test_distance_falls_back_to_face_compounds_for_imperfect_shapes(monkeypatch) -> None:
    first_shape = BRepPrimAPI_MakeBox(10, 10, 1).Shape()
    second_shape = BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 2), 10, 10, 1).Shape()
    store = ShapeStore({"A": first_shape, "B": second_shape})
    first = _part("A", first_shape)
    second = _part("B", second_shape)

    def fail_exact(*args, **kwargs):
        raise RuntimeError("simulated invalid-shape extrema failure")

    monkeypatch.setattr(detector, "exact_shape_distance", fail_exact)
    distance, _first_point, _second_point, mode = _robust_pair_distance(
        first, second, first_shape, second_shape, store
    )

    assert distance == 1.0
    assert mode == "face_compound"


def test_hypermesh_part_names_expand_mid_surface_contact_search() -> None:
    first_shape = BRepPrimAPI_MakeBox(10, 10, 1).Shape()
    first = _part("A", first_shape, "FRAME_T16_Q355")
    second = _part("B", first_shape, "BRACKET_T20_Q355")

    assert _nominal_thickness(first) == 16.0
    assert _pair_search_distance(first, second, detector.WeldConfig()) == 23.0


def test_invalid_trim_can_project_to_bounded_underlying_surface() -> None:
    polygon = BRepBuilderAPI_MakePolygon()
    for x, y in ((0, 0), (10, 10), (0, 10), (10, 0)):
        polygon.Add(gp_Pnt(x, y, 0))
    polygon.Close()
    face = BRepBuilderAPI_MakeFace(polygon.Wire()).Face()

    result = _project_point_to_underlying_surface((5.0, 5.0, 2.0), face)

    assert result is not None
    assert result[0] == 2.0
    assert result[1] == (5.0, 5.0, 0.0)


def test_thickness_offset_parallel_shell_edges_are_detected() -> None:
    first_shape = BRepBuilderAPI_MakeFace(
        gp_Pln(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 0, 100, 0, 20
    ).Shape()
    second_shape = BRepBuilderAPI_MakeFace(
        gp_Pln(gp_Pnt(0, 0, 18), gp_Dir(0, 0, 1)), 0, 100, 0, 20
    ).Shape()
    first = _part("A", first_shape, "FRAME_T16_Q355")
    second = _part("B", second_shape, "BRACKET_T20_Q355")

    _relations, candidates = detector.detect_weld_candidates(
        [first, second],
        ShapeStore({"A": first_shape, "B": second_shape}),
        detector.WeldConfig(parallel_workers=1),
    )

    assert len(candidates) == 1
    assert candidates[0].evidence["thickness_gap_allowance"] == 18.0


def _edge_span(edge) -> float:
    from geoweld_prep.weld_recognition.detector import _sample_edge

    return _sample_edge(edge)[2]


def _part(uid: str, shape, source_name: str | None = None) -> PartRecord:
    bbox, centroid, volume, area, faces, edges, shape_type, _valid = shape_properties(shape)
    return PartRecord(
        uid,
        source_name or uid,
        f"/{uid}",
        "",
        "",
        bbox,
        centroid,
        volume,
        area,
        face_count=faces,
        edge_count=edges,
        shape_type=shape_type,
    )
