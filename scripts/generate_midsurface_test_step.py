from __future__ import annotations

import argparse
import json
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
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakePrism
from OCP.GC import GC_MakeArcOfCircle
from OCP.TopAbs import TopAbs_FACE, TopAbs_SHELL
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Shape, TopoDS_Shell
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from generate_standard_test_step import (  # noqa: E402
    CONNECTION,
    FASTENER,
    NEGATIVE,
    RETAINED_SOLID,
    SHEET,
    TestPart,
    build_parts as build_solid_reference_parts,
    write_step,
)


def _shell_from_faces(faces: list[TopoDS_Shape]) -> TopoDS_Shell:
    builder = BRep_Builder()
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    for face in faces:
        builder.Add(shell, face)
    return shell


def _face_shell(points: list[tuple[float, float, float]]) -> TopoDS_Shell:
    polygon = BRepBuilderAPI_MakePolygon()
    for point in points:
        polygon.Add(gp_Pnt(*point))
    polygon.Close()
    face = BRepBuilderAPI_MakeFace(polygon.Wire()).Face()
    return _shell_from_faces([face])


def _first_face(shape: TopoDS_Shape) -> TopoDS_Shape:
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    if not explorer.More():
        raise RuntimeError("Expected a face in midsurface shape")
    return TopoDS.Face_s(explorer.Current())


def _all_faces(shape: TopoDS_Shape) -> list[TopoDS_Shape]:
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    faces: list[TopoDS_Shape] = []
    while explorer.More():
        faces.append(TopoDS.Face_s(explorer.Current()))
        explorer.Next()
    if not faces:
        raise RuntimeError("Expected faces in midsurface shape")
    return faces


def _polyline_prism(
    points_xz: list[tuple[float, float]], y: float, width: float
) -> TopoDS_Shape:
    polygon = BRepBuilderAPI_MakePolygon()
    for x, z in points_xz:
        polygon.Add(gp_Pnt(x, y, z))
    return BRepPrimAPI_MakePrism(polygon.Wire(), gp_Vec(0.0, width, 0.0)).Shape()


def _rounded_l_midsurface() -> TopoDS_Shape:
    center_x, center_z, radius = 190.0, 42.0, 6.0
    start = gp_Pnt(140.0, 0.0, center_z + radius)
    arc_start = gp_Pnt(center_x, 0.0, center_z + radius)
    arc_mid = gp_Pnt(
        center_x + radius * 2.0**-0.5,
        0.0,
        center_z + radius * 2.0**-0.5,
    )
    arc_end = gp_Pnt(center_x + radius, 0.0, center_z)
    end = gp_Pnt(center_x + radius, 0.0, 0.0)
    wire = BRepBuilderAPI_MakeWire()
    wire.Add(BRepBuilderAPI_MakeEdge(start, arc_start).Edge())
    wire.Add(BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(arc_start, arc_mid, arc_end).Value()).Edge())
    wire.Add(BRepBuilderAPI_MakeEdge(arc_end, end).Edge())
    return BRepPrimAPI_MakePrism(wire.Wire(), gp_Vec(0.0, 60.0, 0.0)).Shape()


def _cylinder(
    x: float,
    y: float,
    z: float,
    radius: float,
    height: float,
    direction: tuple[float, float, float] = (0.0, 0.0, 1.0),
) -> TopoDS_Shape:
    return BRepPrimAPI_MakeCylinder(
        gp_Ax2(gp_Pnt(x, y, z), gp_Dir(*direction)), radius, height
    ).Shape()


def _cut(shape: TopoDS_Shape, tool: TopoDS_Shape) -> TopoDS_Shape:
    operation = BRepAlgoAPI_Cut(shape, tool)
    operation.Build()
    if not operation.IsDone():
        raise RuntimeError("Surface cut failed while building the midsurface fixture")
    return operation.Shape()


def _perforated_l_midsurface() -> TopoDS_Shape:
    shell = _polyline_prism([(270.0, 148.0), (270.0, 110.0), (380.0, 110.0)], 0.0, 65.0)
    round_hole = _cylinder(300.0, 22.0, 107.0, 7.0, 6.0)
    slot = BRepPrimAPI_MakeBox(gp_Pnt(335.0, 33.0, 107.0), 22.0, 10.0, 6.0).Shape()
    # Union is unnecessary for a surface cut; apply the rectangular and round ends separately.
    result = _cut(shell, round_hole)
    result = _cut(result, slot)
    result = _cut(result, _cylinder(335.0, 38.0, 107.0, 5.0, 6.0))
    result = _cut(result, _cylinder(357.0, 38.0, 107.0, 5.0, 6.0))
    return _shell_from_faces(_all_faces(result))


def _outer_shell(shape: TopoDS_Shape, name: str) -> TopoDS_Shell:
    if shape.ShapeType() == TopAbs_SHELL:
        return TopoDS.Shell_s(shape)
    explorer = TopExp_Explorer(shape, TopAbs_SHELL)
    shells: list[TopoDS_Shell] = []
    while explorer.More():
        shells.append(TopoDS.Shell_s(explorer.Current()))
        explorer.Next()
    if len(shells) != 1:
        raise RuntimeError(f"{name} has {len(shells)} shells; expected exactly one")
    return shells[0]


def _reference_shells() -> dict[str, TopoDS_Shell]:
    wanted = {
        "CAST_PUMP_HOUSING",
        "SOLID_THICK_WALL_BLOCK",
        "FASTENER_BOLT_M10",
        "FASTENER_HEX_NUT_M10",
        "FASTENER_WASHER_M10",
        "DEFECT_OPEN_BOX_SHELL",
    }
    return {
        part.name: _outer_shell(part.shape, part.name)
        for part in build_solid_reference_parts()
        if part.name in wanted
    }


def build_parts() -> list[TestPart]:
    plate_thickness = 3.0
    half_thickness = plate_thickness / 2.0
    base_midplane_z = half_thickness
    contact_surface_z = plate_thickness

    parts: list[TestPart] = [
        TestPart(
            "MID_SHEET_FLAT_PLATE",
            _polyline_prism([(0.0, 0.0), (100.0, 0.0)], 0.0, 60.0),
            SHEET,
            "01_flat",
        ),
        TestPart("MID_SHEET_L_BEND", _rounded_l_midsurface(), SHEET, "02_l_bend"),
        TestPart(
            "MID_SHEET_U_CHANNEL",
            _polyline_prism([(270.0, 40.0), (270.0, 0.0), (360.0, 0.0), (360.0, 40.0)], 0.0, 60.0),
            SHEET,
            "03_u_channel",
        ),
        TestPart(
            "MID_SHEET_Z_BEND",
            _polyline_prism([(400.0, 0.0), (445.0, 0.0), (445.0, 30.0), (490.0, 30.0)], 0.0, 60.0),
            SHEET,
            "04_z_bend",
        ),
        TestPart(
            "MID_SHEET_SIX_BEND",
            _polyline_prism(
                [
                    (0.0, 110.0),
                    (32.0, 110.0),
                    (32.0, 140.0),
                    (64.0, 140.0),
                    (64.0, 110.0),
                    (96.0, 110.0),
                    (96.0, 140.0),
                    (128.0, 140.0),
                    (128.0, 110.0),
                    (160.0, 110.0),
                    (160.0, 140.0),
                    (192.0, 140.0),
                    (192.0, 110.0),
                    (224.0, 110.0),
                ],
                0.0,
                55.0,
            ),
            SHEET,
            "05_six_bend",
        ),
        TestPart(
            "MID_SHEET_BEND_ROUND_AND_SLOT_HOLES",
            _perforated_l_midsurface(),
            SHEET,
            "06_perforated_bend",
        ),
        TestPart(
            "MID_RIB_MAIN_PLATE",
            _face_shell(
                [(420, 0, 111.5), (525, 0, 111.5), (525, 70, 111.5), (420, 70, 111.5)]
            ),
            SHEET,
            "07_main_rib",
        ),
        TestPart(
            "MID_RIB_INDEPENDENT_STIFFENER",
            _face_shell([(471.5, 8, 113), (471.5, 62, 113), (471.5, 62, 155), (471.5, 8, 155)]),
            CONNECTION,
            "07_main_rib",
        ),
    ]

    parts.extend(
        [
            TestPart(
                "MID_TEE_01_BASE",
                _face_shell(
                    [
                        (0, 130, base_midplane_z),
                        (95, 130, base_midplane_z),
                        (95, 185, base_midplane_z),
                        (0, 185, base_midplane_z),
                    ]
                ),
                CONNECTION,
                "08_two_tee",
            ),
            TestPart(
                "MID_TEE_01_WEB",
                _face_shell(
                    [
                        (46.5, 135, contact_surface_z),
                        (46.5, 180, contact_surface_z),
                        (46.5, 180, 45),
                        (46.5, 135, 45),
                    ]
                ),
                CONNECTION,
                "08_two_tee",
            ),
            TestPart(
                "MID_TEE_02_BASE",
                _face_shell(
                    [
                        (125, 130, base_midplane_z),
                        (220, 130, base_midplane_z),
                        (220, 185, base_midplane_z),
                        (125, 185, base_midplane_z),
                    ]
                ),
                CONNECTION,
                "08_two_tee",
            ),
            TestPart(
                "MID_TEE_02_WEB",
                _face_shell(
                    [
                        (135, 156.5, contact_surface_z),
                        (210, 156.5, contact_surface_z),
                        (210, 156.5, 41),
                        (135, 156.5, 41),
                    ]
                ),
                CONNECTION,
                "08_two_tee",
            ),
            TestPart(
                "MID_BUTT_LEFT_PLATE",
                _face_shell([(260, 130, 1.5), (318, 130, 1.5), (318, 185, 1.5), (260, 185, 1.5)]),
                CONNECTION,
                "09_butt",
            ),
            TestPart(
                "MID_BUTT_RIGHT_PLATE",
                _face_shell(
                    [(318.8, 130, 1.5), (376.8, 130, 1.5), (376.8, 185, 1.5), (318.8, 185, 1.5)]
                ),
                CONNECTION,
                "09_butt",
            ),
            TestPart(
                "MID_LAP_LOWER_PLATE",
                _face_shell([(410, 130, 1.0), (485, 130, 1.0), (485, 185, 1.0), (410, 185, 1.0)]),
                CONNECTION,
                "10_lap",
            ),
            TestPart(
                "MID_LAP_UPPER_PLATE",
                _face_shell([(450, 130, 3.8), (525, 130, 3.8), (525, 185, 3.8), (450, 185, 3.8)]),
                CONNECTION,
                "10_lap",
            ),
        ]
    )

    reference = _reference_shells()
    parts.extend(
        [
            TestPart("SURF_CAST_PUMP_HOUSING", reference["CAST_PUMP_HOUSING"], RETAINED_SOLID, "11_casting"),
            TestPart("SURF_THICK_WALL_BLOCK", reference["SOLID_THICK_WALL_BLOCK"], RETAINED_SOLID, "12_thick_solid"),
            TestPart("SURF_FASTENER_BOLT_M10", reference["FASTENER_BOLT_M10"], FASTENER, "13_fasteners"),
            TestPart("SURF_FASTENER_HEX_NUT_M10", reference["FASTENER_HEX_NUT_M10"], FASTENER, "13_fasteners"),
            TestPart("SURF_FASTENER_WASHER_M10", reference["FASTENER_WASHER_M10"], FASTENER, "13_fasteners"),
            TestPart("DEFECT_OPEN_BOX_SHELL", reference["DEFECT_OPEN_BOX_SHELL"], NEGATIVE, "14_open_shell"),
        ]
    )

    anomaly = _shell_from_faces(
        [
            _first_face(
                _face_shell([(470, 240, 0), (535, 240, 0), (535, 288, 0), (470, 288, 0)])
            ),
            _first_face(
                _face_shell([(490, 250, 0), (525, 250, 0), (525, 278, 0), (490, 278, 0)])
            ),
        ]
    )
    parts.append(TestPart("ANOMALY_OVERLAPPING_MIDSURFACES", anomaly, NEGATIVE, "15_midsurface_anomaly"))
    return parts


def write_manifest(parts: list[TestPart], step_path: Path, manifest_path: Path) -> None:
    cases: dict[str, list[str]] = {}
    for part in parts:
        cases.setdefault(part.case, []).append(part.name)
    payload = {
        "fixture": "GeoWeld Prep shell-only post-midsurface test assembly",
        "spec_reference": "GeoWeld_Prep_SPEC.md section 30",
        "step_file": step_path.name,
        "units": "mm",
        "geometry_representation": "shell_only",
        "expected_solid_count": 0,
        "expected_shell_count": len(parts),
        "part_count": len(parts),
        "case_count": len(cases),
        "cases": cases,
        "relation_geometry_mm": {
            "07_main_rib": {
                "base_midplane_z": 111.5,
                "rib_lower_edge_z": 113.0,
                "midsurface_gap": 1.5,
            },
            "08_two_tee": {
                "base_midplane_z": 1.5,
                "web_lower_edge_z": 3.0,
                "midsurface_gap": 1.5,
            },
            "09_butt": {"midplane_z": 1.5, "edge_gap": 0.8},
            "10_lap": {
                "source_plate_thickness": 2.0,
                "lower_midplane_z": 1.0,
                "upper_midplane_z": 3.8,
                "midsurface_gap": 2.8,
                "source_surface_gap": 0.8,
            },
        },
        "notes": {
            "sheet_parts": "Zero-thickness open shells representing extracted midsurfaces.",
            "11_casting": "Closed surface shell proxy; no TopoDS_Solid is written.",
            "12_thick_solid": "Closed surface shell proxy; no TopoDS_Solid is written.",
            "13_fasteners": "Closed surface shell proxies retained only for regression coverage.",
            "14_open_shell": "Deliberately incomplete box shell.",
            "15_midsurface_anomaly": "Overlapping faces intended to trigger manual review.",
            "07_main_rib": "The rib lower edge is offset from the base midsurface by half the 3 mm base thickness.",
            "08_two_tee": "Web lower edges are offset from base midsurfaces by half the 3 mm base thickness.",
            "09_butt": "Coplanar midsurfaces with a nominal 0.8 mm edge gap.",
            "10_lap": "For 2 mm source plates with a 0.8 mm face gap, the extracted midsurfaces are 2.8 mm apart.",
        },
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def generate(path: Path, manifest_path: Path | None = None) -> tuple[Path, Path | None]:
    parts = build_parts()
    non_shell = [part.name for part in parts if part.shape.ShapeType() != TopAbs_SHELL]
    if non_shell:
        raise RuntimeError(f"Fixture contains non-shell shapes: {', '.join(non_shell)}")
    write_step(parts, path)
    if manifest_path is not None:
        write_manifest(parts, path, manifest_path)
    return path, manifest_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate the shell-only post-midsurface GeoWeld Prep STEP fixture"
    )
    parser.add_argument(
        "output",
        type=Path,
        nargs="?",
        default=Path("examples/geoweld_midsurface_test.step"),
        help="output STEP path",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        help="manifest path (default: same path with .manifest.json suffix)",
    )
    parser.add_argument("--no-manifest", action="store_true", help="do not write a JSON case map")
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
