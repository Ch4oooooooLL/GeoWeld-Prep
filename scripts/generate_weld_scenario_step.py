from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakePolygon,
    BRepBuilderAPI_MakeWire,
)
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.Geom import Geom_Circle
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape, TopoDS_Shell
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from generate_standard_test_step import (  # noqa: E402
    CONNECTION,
    SHEET,
    TestPart,
    write_step,
)


SIMPLE_T_GAP = 1.5
BENT_T_GAP = 1.5
TRIANGLE_T_GAP = 1.5
IRREGULAR_LAP_GAP = 2.5
EDGE_LAP_NORMAL_GAP = 2.5
EDGE_LAP_LATERAL_OFFSET = 1.0
HOLE_RADIUS = 10.0
TUBE_RADIUS = 7.0
CYLINDER_FIN_GAP = 1.5

FEATURE_GROUP_NAMES = {
    "01_simple_t": "FEATURE_01_SIMPLE_T",
    "02_folded_t": "FEATURE_02_FOLDED_T",
    "03_triangle_three_t": "FEATURE_03_TRIANGLE_THREE_T",
    "04_irregular_perforated_lap": "FEATURE_04_IRREGULAR_PERFORATED_LAP",
    "05_unequal_parallel_edge_lap": "FEATURE_05_UNEQUAL_PARALLEL_EDGE_LAP",
    "06_tube_through_hole": "FEATURE_06_TUBE_THROUGH_HOLE",
    "07_cylinder_fin_generalized_t": "FEATURE_07_CYLINDER_FIN_GENERALIZED_T",
}


def _shell_from_faces(faces: list[TopoDS_Shape]) -> TopoDS_Shell:
    builder = BRep_Builder()
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    for face in faces:
        builder.Add(shell, face)
    return shell


def _all_faces(shape: TopoDS_Shape) -> list[TopoDS_Shape]:
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    faces: list[TopoDS_Shape] = []
    while explorer.More():
        faces.append(TopoDS.Face_s(explorer.Current()))
        explorer.Next()
    if not faces:
        raise RuntimeError("Expected at least one face")
    return faces


def _as_shell(shape: TopoDS_Shape) -> TopoDS_Shell:
    if shape.ShapeType() == TopAbs_SHELL:
        return TopoDS.Shell_s(shape)
    return _shell_from_faces(_all_faces(shape))


def _face_shell(points: list[tuple[float, float, float]]) -> TopoDS_Shell:
    polygon = BRepBuilderAPI_MakePolygon()
    for point in points:
        polygon.Add(gp_Pnt(*point))
    polygon.Close()
    return _shell_from_faces([BRepBuilderAPI_MakeFace(polygon.Wire()).Face()])


def _polyline_prism(
    points_xz: list[tuple[float, float]], y: float, width: float
) -> TopoDS_Shell:
    polygon = BRepBuilderAPI_MakePolygon()
    for x, z in points_xz:
        polygon.Add(gp_Pnt(x, y, z))
    return _as_shell(BRepPrimAPI_MakePrism(polygon.Wire(), gp_Vec(0.0, width, 0.0)).Shape())


def _cut(shape: TopoDS_Shape, tool: TopoDS_Shape) -> TopoDS_Shell:
    operation = BRepAlgoAPI_Cut(shape, tool)
    operation.Build()
    if not operation.IsDone():
        raise RuntimeError("Surface cut failed")
    return _as_shell(operation.Shape())


def _cutter(cx: float, cy: float, z: float, radius: float, height: float) -> TopoDS_Shape:
    return BRepPrimAPI_MakeCylinder(
        gp_Ax2(gp_Pnt(cx, cy, z), gp_Dir(0.0, 0.0, 1.0)), radius, height
    ).Shape()


def _cylindrical_shell(
    cx: float, cy: float, z: float, radius: float, height: float
) -> TopoDS_Shell:
    circle = Geom_Circle(
        gp_Ax2(gp_Pnt(cx, cy, z), gp_Dir(0.0, 0.0, 1.0)), radius
    )
    edge = BRepBuilderAPI_MakeEdge(circle).Edge()
    wire = BRepBuilderAPI_MakeWire(edge).Wire()
    return _as_shell(BRepPrimAPI_MakePrism(wire, gp_Vec(0.0, 0.0, height)).Shape())


def _offset_polyline(
    points: list[tuple[float, float]], distance: float
) -> list[tuple[float, float]]:
    """Offset an open XZ polyline to its left, intersecting adjacent offset segments."""
    shifted: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for first, second in zip(points, points[1:]):
        dx = second[0] - first[0]
        dz = second[1] - first[1]
        length = math.hypot(dx, dz)
        nx, nz = -dz / length * distance, dx / length * distance
        shifted.append(
            ((first[0] + nx, first[1] + nz), (second[0] + nx, second[1] + nz))
        )

    result = [shifted[0][0]]
    for previous, following in zip(shifted, shifted[1:]):
        p1, p2 = previous
        p3, p4 = following
        d1 = (p2[0] - p1[0], p2[1] - p1[1])
        d2 = (p4[0] - p3[0], p4[1] - p3[1])
        denominator = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(denominator) < 1e-9:
            result.append(p2)
            continue
        delta = (p3[0] - p1[0], p3[1] - p1[1])
        factor = (delta[0] * d2[1] - delta[1] * d2[0]) / denominator
        result.append((p1[0] + factor * d1[0], p1[1] + factor * d1[1]))
    result.append(shifted[-1][1])
    return result


def _profile_rib(
    lower_profile: list[tuple[float, float]], y: float, top_z: float
) -> TopoDS_Shell:
    points = [(x, y, z) for x, z in lower_profile]
    points.extend(
        [
            (lower_profile[-1][0], y, top_z),
            (lower_profile[0][0], y, top_z),
        ]
    )
    return _face_shell(points)


def _triangle_wall(
    first: tuple[float, float],
    second: tuple[float, float],
    lower_z: float,
    height: float,
) -> TopoDS_Shell:
    return _face_shell(
        [
            (first[0], first[1], lower_z),
            (second[0], second[1], lower_z),
            (second[0], second[1], lower_z + height),
            (first[0], first[1], lower_z + height),
        ]
    )


def _irregular_perforated_shell() -> TopoDS_Shell:
    z = 2.5
    outline = [
        (20, 190, z),
        (110, 185, z),
        (140, 205, z),
        (135, 260, z),
        (115, 285, z),
        (70, 280, z),
        (50, 295, z),
        (15, 270, z),
        (22, 240, z),
        (8, 215, z),
    ]
    result: TopoDS_Shape = _face_shell(outline)
    holes = [
        (35, 210, 3.0),
        (58, 207, 6.5),
        (84, 205, 2.0),
        (112, 215, 5.0),
        (30, 238, 5.5),
        (58, 235, 3.0),
        (86, 238, 7.5),
        (116, 242, 4.0),
        (43, 268, 2.5),
        (68, 262, 5.0),
        (94, 267, 3.0),
        (116, 268, 5.5),
    ]
    for cx, cy, radius in holes:
        result = _cut(result, _cutter(cx, cy, 0.0, radius, 6.0))
    return _as_shell(result)


def _plane_with_round_hole() -> TopoDS_Shell:
    plane = _face_shell(
        [(400, 180, 0), (520, 180, 0), (520, 290, 0), (400, 290, 0)]
    )
    return _cut(plane, _cutter(460, 235, -2.0, HOLE_RADIUS, 4.0))


def build_parts() -> list[TestPart]:
    parts = [
        # 01: simple planar T; the 1.5 mm gap represents half of a 3 mm base thickness.
        TestPart(
            "SC01_SIMPLE_T_BASE",
            _face_shell([(0, 0, 0), (100, 0, 0), (100, 70, 0), (0, 70, 0)]),
            SHEET,
            "01_simple_t",
        ),
        TestPart(
            "SC01_SIMPLE_T_WEB",
            _face_shell([(50, 10, 1.5), (50, 60, 1.5), (50, 60, 46.5), (50, 10, 46.5)]),
            CONNECTION,
            "01_simple_t",
        ),
    ]

    # 02: folded base and a rib whose lower profile is a true 1.5 mm polyline offset.
    folded_profile = [(150.0, 0.0), (195.0, 0.0), (213.0, 14.0), (260.0, 14.0)]
    rib_profile = _offset_polyline(folded_profile, BENT_T_GAP)
    parts.extend(
        [
            TestPart(
                "SC02_FOLDED_T_BASE",
                _polyline_prism(folded_profile, 0.0, 70.0),
                SHEET,
                "02_folded_t",
            ),
            TestPart(
                "SC02_FOLDED_T_PROFILE_WEB",
                _profile_rib(rib_profile, 35.0, 58.0),
                CONNECTION,
                "02_folded_t",
            ),
        ]
    )

    # 03: all three triangle edges have corresponding vertical shell panels.
    triangle = [(320.0, 10.0), (425.0, 15.0), (365.0, 100.0)]
    parts.append(
        TestPart(
            "SC03_TRIANGLE_BASE",
            _face_shell([(x, y, 0.0) for x, y in triangle]),
            SHEET,
            "03_triangle_three_t",
        )
    )
    for index, (first, second) in enumerate(
        zip(triangle, triangle[1:] + triangle[:1]), start=1
    ):
        parts.append(
            TestPart(
                f"SC03_TRIANGLE_WEB_{index}",
                _triangle_wall(first, second, TRIANGLE_T_GAP, 32.0),
                CONNECTION,
                "03_triangle_three_t",
            )
        )

    # 04: overlapping parallel shells; the smaller shell has an irregular outline and 12 holes.
    parts.extend(
        [
            TestPart(
                "SC04_LAP_LARGE_PLANE",
                _face_shell([(0, 175, 0), (155, 175, 0), (155, 305, 0), (0, 305, 0)]),
                SHEET,
                "04_irregular_perforated_lap",
            ),
            TestPart(
                "SC04_LAP_SMALL_IRREGULAR_PERFORATED",
                _irregular_perforated_shell(),
                CONNECTION,
                "04_irregular_perforated_lap",
            ),
        ]
    )

    # 05: close parallel free edges, unequal lengths, non-coplanar faces, and 1 mm overlap.
    parts.extend(
        [
            TestPart(
                "SC05_EDGE_LAP_LONG_PLANE",
                _face_shell([(220, 180, 0), (300, 180, 0), (300, 230, 0), (220, 230, 0)]),
                SHEET,
                "05_unequal_parallel_edge_lap",
            ),
            TestPart(
                "SC05_EDGE_LAP_SHORT_PLANE",
                _face_shell([(299, 190, 2.5), (360, 190, 2.5), (360, 220, 2.5), (299, 220, 2.5)]),
                CONNECTION,
                "05_unequal_parallel_edge_lap",
            ),
        ]
    )

    # 06: a radius-7 tube through a radius-10 hole, leaving a 3 mm radial clearance.
    parts.extend(
        [
            TestPart(
                "SC06_PLANE_WITH_R10_HOLE",
                _plane_with_round_hole(),
                SHEET,
                "06_tube_through_hole",
            ),
            TestPart(
                "SC06_R7_TUBE_SURFACE",
                _cylindrical_shell(460, 235, -25, TUBE_RADIUS, 50),
                CONNECTION,
                "06_tube_through_hole",
            ),
        ]
    )

    # 07: a radial fin beside a cylindrical midsurface; both are open shells.
    parts.extend(
        [
            TestPart(
                "SC07_CYLINDER_SURFACE_R20",
                _cylindrical_shell(600, 235, 0, 20, 55),
                SHEET,
                "07_cylinder_fin_generalized_t",
            ),
            TestPart(
                "SC07_RADIAL_FIN",
                _face_shell([(621.5, 235, 7), (665, 235, 7), (665, 235, 48), (621.5, 235, 48)]),
                CONNECTION,
                "07_cylinder_fin_generalized_t",
            ),
        ]
    )

    non_shell = [part.name for part in parts if part.shape.ShapeType() != TopAbs_SHELL]
    if non_shell:
        raise RuntimeError(f"Non-shell test shapes: {', '.join(non_shell)}")
    return parts


def write_manifest(parts: list[TestPart], step_path: Path, manifest_path: Path) -> None:
    cases: dict[str, list[str]] = {}
    for part in parts:
        cases.setdefault(part.case, []).append(part.name)
    payload = {
        "fixture": "GeoWeld Prep focused post-midsurface weld scenarios",
        "step_file": step_path.name,
        "units": "mm",
        "geometry_representation": "shell_only",
        "expected_solid_count": 0,
        "part_count": len(parts),
        "case_count": len(cases),
        "cases": cases,
        "feature_groups": [
            {
                "feature_id": f"FEATURE_{index:02d}",
                "assembly_name": FEATURE_GROUP_NAMES[case],
                "case": case,
                "parts": cases[case],
            }
            for index, case in enumerate(cases, start=1)
        ],
        "expected_geometry": {
            "01_simple_t": {"base_to_web_edge_gap": SIMPLE_T_GAP},
            "02_folded_t": {
                "profile_offset": BENT_T_GAP,
                "profile_type": "three line segments with one inclined fold",
            },
            "03_triangle_three_t": {
                "base_to_each_web_edge_gap": TRIANGLE_T_GAP,
                "expected_t_edges": 3,
            },
            "04_irregular_perforated_lap": {
                "normal_gap": IRREGULAR_LAP_GAP,
                "hole_count": 12,
                "smaller_boundary": "irregular decagon",
            },
            "05_unequal_parallel_edge_lap": {
                "normal_gap": EDGE_LAP_NORMAL_GAP,
                "lateral_edge_offset": EDGE_LAP_LATERAL_OFFSET,
                "corresponding_edge_distance": math.hypot(
                    EDGE_LAP_NORMAL_GAP, EDGE_LAP_LATERAL_OFFSET
                ),
                "long_edge_length": 50.0,
                "short_edge_length": 30.0,
                "projected_overlap": 1.0,
            },
            "06_tube_through_hole": {
                "hole_radius": HOLE_RADIUS,
                "tube_radius": TUBE_RADIUS,
                "radial_clearance": HOLE_RADIUS - TUBE_RADIUS,
            },
            "07_cylinder_fin_generalized_t": {
                "cylinder_radius": 20.0,
                "cylinder_to_fin_edge_gap": CYLINDER_FIN_GAP,
            },
        },
        "notes": {
            "gap_policy": "T gaps represent midsurface offsets rather than zero-gap solid contact.",
            "generalized_cases": "Folded T, triangle walls, tube-hole, and cylinder-fin cases intentionally exercise nontrivial weld paths.",
        },
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def generate(path: Path, manifest_path: Path | None = None) -> tuple[Path, Path | None]:
    parts = build_parts()
    write_step(
        parts,
        path,
        assembly_name="GEOWELD_FOCUSED_WELD_SCENARIOS",
        group_names=FEATURE_GROUP_NAMES,
    )
    if manifest_path is not None:
        write_manifest(parts, path, manifest_path)
    return path, manifest_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate focused shell-only post-midsurface weld scenarios"
    )
    parser.add_argument(
        "output",
        type=Path,
        nargs="?",
        default=Path("examples/geoweld_weld_scenarios.step"),
        help="output STEP path",
    )
    parser.add_argument("--manifest", type=Path, help="optional explicit manifest path")
    parser.add_argument("--no-manifest", action="store_true")
    args = parser.parse_args()
    output = args.output.resolve()
    manifest = None if args.no_manifest else (args.manifest or output.with_suffix(".manifest.json"))
    step_path, manifest_path = generate(output, manifest.resolve() if manifest else None)
    print(step_path)
    if manifest_path:
        print(manifest_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
