from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from pathlib import Path

from OCP.BRep import BRep_Builder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakePolygon,
    BRepBuilderAPI_MakeWire,
)
from OCP.BRepPrimAPI import (
    BRepPrimAPI_MakeBox,
    BRepPrimAPI_MakeCylinder,
    BRepPrimAPI_MakePrism,
    BRepPrimAPI_MakeSphere,
    BRepPrimAPI_MakeWedge,
)
from OCP.IFSelect import IFSelect_RetDone
from OCP.GC import GC_MakeArcOfCircle
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDF import TDF_LabelSequence
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Shape, TopoDS_Shell
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDoc import XCAFDoc_ColorType, XCAFDoc_DocumentTool
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Vec


@dataclass(frozen=True)
class TestPart:
    name: str
    shape: TopoDS_Shape
    color: tuple[int, int, int]
    case: str


SHEET = (82, 150, 220)
CONNECTION = (238, 150, 62)
FASTENER = (145, 145, 155)
RETAINED_SOLID = (122, 178, 108)
NEGATIVE = (214, 78, 78)


def _fuse(*shapes: TopoDS_Shape) -> TopoDS_Shape:
    result = shapes[0]
    for shape in shapes[1:]:
        operation = BRepAlgoAPI_Fuse(result, shape)
        operation.Build()
        if not operation.IsDone():
            raise RuntimeError("Boolean fuse failed while building the fixture")
        result = operation.Shape()
    return result


def _cut(shape: TopoDS_Shape, tool: TopoDS_Shape) -> TopoDS_Shape:
    operation = BRepAlgoAPI_Cut(shape, tool)
    operation.Build()
    if not operation.IsDone():
        raise RuntimeError("Boolean cut failed while building the fixture")
    return operation.Shape()


def _box(x: float, y: float, z: float, dx: float, dy: float, dz: float) -> TopoDS_Shape:
    return BRepPrimAPI_MakeBox(gp_Pnt(x, y, z), dx, dy, dz).Shape()


def _cylinder(
    x: float,
    y: float,
    z: float,
    radius: float,
    height: float,
    direction: tuple[float, float, float] = (0.0, 0.0, 1.0),
) -> TopoDS_Shape:
    axis = gp_Ax2(gp_Pnt(x, y, z), gp_Dir(*direction))
    return BRepPrimAPI_MakeCylinder(axis, radius, height).Shape()


def _polygon_prism(
    points: list[tuple[float, float]], z: float, height: float
) -> TopoDS_Shape:
    polygon = BRepBuilderAPI_MakePolygon()
    for x, y in points:
        polygon.Add(gp_Pnt(x, y, z))
    polygon.Close()
    face = BRepBuilderAPI_MakeFace(polygon.Wire()).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0.0, 0.0, height)).Shape()


def _hex_prism(cx: float, cy: float, z: float, across_flats: float, height: float) -> TopoDS_Shape:
    # For a regular hexagon with vertices at angles 0, 60, ..., across-flats = sqrt(3) R.
    radius = across_flats / (3.0**0.5)
    points = [
        (
            cx + radius * math.cos(math.radians(angle)),
            cy + radius * math.sin(math.radians(angle)),
        )
        for angle in range(0, 360, 60)
    ]
    return _polygon_prism(points, z, height)


def _quarter_bend(
    center_x: float,
    y: float,
    center_z: float,
    width: float,
    inner_radius: float,
    thickness: float,
) -> TopoDS_Shape:
    """Extrude a true constant-thickness 90-degree annular bend along Y."""
    outer_radius = inner_radius + thickness
    diagonal = 2.0**-0.5
    outer_start = gp_Pnt(center_x + outer_radius, y, center_z)
    outer_mid = gp_Pnt(
        center_x + outer_radius * diagonal, y, center_z + outer_radius * diagonal
    )
    outer_end = gp_Pnt(center_x, y, center_z + outer_radius)
    inner_end = gp_Pnt(center_x, y, center_z + inner_radius)
    inner_mid = gp_Pnt(
        center_x + inner_radius * diagonal, y, center_z + inner_radius * diagonal
    )
    inner_start = gp_Pnt(center_x + inner_radius, y, center_z)

    wire = BRepBuilderAPI_MakeWire()
    wire.Add(BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(outer_start, outer_mid, outer_end).Value()).Edge())
    wire.Add(BRepBuilderAPI_MakeEdge(outer_end, inner_end).Edge())
    wire.Add(BRepBuilderAPI_MakeEdge(GC_MakeArcOfCircle(inner_end, inner_mid, inner_start).Value()).Edge())
    wire.Add(BRepBuilderAPI_MakeEdge(inner_start, outer_start).Edge())
    face = BRepBuilderAPI_MakeFace(wire.Wire()).Face()
    return BRepPrimAPI_MakePrism(face, gp_Vec(0.0, width, 0.0)).Shape()


def _open_box_shell(x: float, y: float, z: float) -> TopoDS_Shell:
    """Return a box shell with one face deliberately omitted (the negative test case)."""
    source = _box(x, y, z, 45.0, 35.0, 20.0)
    builder = BRep_Builder()
    shell = TopoDS_Shell()
    builder.MakeShell(shell)
    explorer = TopExp_Explorer(source, TopAbs_FACE)
    face_index = 0
    while explorer.More():
        face_index += 1
        if face_index != 6:
            builder.Add(shell, TopoDS.Face_s(explorer.Current()))
        explorer.Next()
    return shell


def build_parts() -> list[TestPart]:
    parts: list[TestPart] = []

    # Spec 30.1-30.6: representative equal-thickness sheet-metal forms.
    parts.append(TestPart("SHEET_FLAT_PLATE", _box(0, 0, 0, 100, 60, 2), SHEET, "01_flat"))
    l_center_x, l_center_z, l_radius, l_thickness = 190.0, 42.0, 5.0, 2.0
    l_bend = _fuse(
        _box(140, 0, l_center_z + l_radius, l_center_x - 140, 60, l_thickness),
        _box(
            l_center_x + l_radius,
            0,
            0,
            l_thickness,
            60,
            l_center_z,
        ),
        _quarter_bend(l_center_x, 0, l_center_z, 60, l_radius, l_thickness),
    )
    parts.append(TestPart("SHEET_L_BEND", l_bend, SHEET, "02_l_bend"))
    parts.append(
        TestPart(
            "SHEET_U_CHANNEL",
            _fuse(
                _box(270, 0, 0, 90, 60, 2),
                _box(270, 0, 0, 2, 60, 40),
                _box(358, 0, 0, 2, 60, 40),
            ),
            SHEET,
            "03_u_channel",
        )
    )
    parts.append(
        TestPart(
            "SHEET_Z_BEND",
            _fuse(
                _box(400, 0, 0, 45, 60, 2),
                _box(443, 0, 0, 2, 60, 32),
                _box(443, 0, 30, 47, 60, 2),
            ),
            SHEET,
            "04_z_bend",
        )
    )
    folds: list[TopoDS_Shape] = []
    x0 = 0.0
    z0 = 110.0
    for index in range(7):
        folds.append(_box(x0 + index * 32.0, 0, z0 + (index % 2) * 28.0, 34, 55, 2))
        if index < 6:
            folds.append(_box(x0 + (index + 1) * 32.0, 0, z0, 2, 55, 30))
    parts.append(TestPart("SHEET_SIX_BEND", _fuse(*folds), SHEET, "05_six_bend"))

    perforated = _fuse(_box(270, 0, 110, 110, 65, 2), _box(270, 0, 110, 2, 65, 38))
    round_hole = _cylinder(300, 22, 108, 7, 6)
    slot = _fuse(
        _cylinder(335, 38, 108, 5, 6),
        _cylinder(357, 38, 108, 5, 6),
        _box(335, 33, 108, 22, 10, 6),
    )
    parts.append(
        TestPart(
            "SHEET_BEND_ROUND_AND_SLOT_HOLES",
            _cut(_cut(perforated, round_hole), slot),
            SHEET,
            "06_perforated_bend",
        )
    )

    # Spec 30.7: a main plate and a separate welded stiffener.
    parts.extend(
        [
            TestPart("RIB_MAIN_PLATE", _box(420, 0, 110, 105, 70, 3), SHEET, "07_main_rib"),
            TestPart("RIB_INDEPENDENT_STIFFENER", _box(470, 8, 113, 3, 54, 42), CONNECTION, "07_main_rib"),
        ]
    )

    # Spec 30.8-30.10: two T joints, one butt joint, and one lap joint.
    parts.extend(
        [
            TestPart("TEE_01_BASE", _box(0, 130, 0, 95, 55, 3), CONNECTION, "08_two_tee"),
            TestPart("TEE_01_WEB", _box(45, 135, 3, 3, 45, 42), CONNECTION, "08_two_tee"),
            TestPart("TEE_02_BASE", _box(125, 130, 0, 95, 55, 3), CONNECTION, "08_two_tee"),
            TestPart("TEE_02_WEB", _box(135, 155, 3, 75, 3, 38), CONNECTION, "08_two_tee"),
            TestPart("BUTT_LEFT_PLATE", _box(260, 130, 0, 58, 55, 3), CONNECTION, "09_butt"),
            TestPart("BUTT_RIGHT_PLATE", _box(318.8, 130, 0, 58, 55, 3), CONNECTION, "09_butt"),
            TestPart("LAP_LOWER_PLATE", _box(410, 130, 0, 75, 55, 3), CONNECTION, "10_lap"),
            TestPart("LAP_UPPER_PLATE", _box(450, 130, 3.8, 75, 55, 3), CONNECTION, "10_lap"),
        ]
    )

    # Spec 30.11-30.12: retained casting-like and thick-wall solids.
    casting = _fuse(
        BRepPrimAPI_MakeSphere(gp_Pnt(45, 270, 22), 22).Shape(),
        _cylinder(45, 270, 0, 14, 44),
        _box(18, 243, 0, 54, 54, 8),
    )
    parts.append(TestPart("CAST_PUMP_HOUSING", casting, RETAINED_SOLID, "11_casting"))
    thick = _cut(_box(115, 235, 0, 85, 70, 35), _cylinder(157.5, 270, -2, 12, 39))
    parts.append(TestPart("SOLID_THICK_WALL_BLOCK", thick, RETAINED_SOLID, "12_thick_solid"))

    # Spec 30.13: name and geometry cues for bolt, nut, and washer classification.
    bolt = _fuse(_cylinder(260, 265, 0, 5, 38), _hex_prism(260, 265, 38, 17, 7))
    nut = _cut(_hex_prism(300, 265, 0, 17, 8), _cylinder(300, 265, -1, 5.5, 10))
    washer = _cut(_cylinder(335, 265, 0, 11, 2.5), _cylinder(335, 265, -1, 5.7, 5))
    parts.extend(
        [
            TestPart("FASTENER_BOLT_M10", bolt, FASTENER, "13_fasteners"),
            TestPart("FASTENER_HEX_NUT_M10", nut, FASTENER, "13_fasteners"),
            TestPart("FASTENER_WASHER_M10", washer, FASTENER, "13_fasteners"),
        ]
    )

    # Spec 30.14-30.15: explicit negative cases for QC and midsurface review.
    parts.append(
        TestPart("DEFECT_OPEN_BOX_SHELL", _open_box_shell(390, 240, 0), NEGATIVE, "14_open_shell")
    )
    wedge_axis = gp_Ax2(gp_Pnt(470, 240, 0), gp_Dir(0, 0, 1), gp_Dir(1, 0, 0))
    wedge = BRepPrimAPI_MakeWedge(wedge_axis, 65, 48, 14, 3).Shape()
    parts.append(
        TestPart(
            "ANOMALY_VARIABLE_THICKNESS_WEDGE",
            wedge,
            NEGATIVE,
            "15_midsurface_anomaly",
        )
    )
    return parts


def _new_document() -> TDocStd_Document:
    application = XCAFApp_Application.GetApplication_s()
    document = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
    application.NewDocument(TCollection_ExtendedString("BinXCAF"), document)
    return document


def write_step(
    parts: list[TestPart],
    path: Path,
    assembly_name: str = "GEOWELD_STANDARD_TEST_ASSEMBLY",
    group_names: dict[str, str] | None = None,
) -> None:
    document = _new_document()
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
    color_tool = XCAFDoc_DocumentTool.ColorTool_s(document.Main())
    builder = BRep_Builder()
    compound = TopoDS_Compound()
    builder.MakeCompound(compound)
    assembly = shape_tool.NewShape()
    shape_tool.SetShape(assembly, compound)
    TDataStd_Name.Set_s(assembly, TCollection_ExtendedString(assembly_name))

    group_labels = {}
    for part in parts:
        parent = assembly
        if group_names is not None:
            try:
                group_name = group_names[part.case]
            except KeyError as exc:
                raise RuntimeError(f"Missing XDE group name for case: {part.case}") from exc
            if part.case not in group_labels:
                group_compound = TopoDS_Compound()
                builder.MakeCompound(group_compound)
                group_label = shape_tool.NewShape()
                shape_tool.SetShape(group_label, group_compound)
                TDataStd_Name.Set_s(group_label, TCollection_ExtendedString(group_name))
                group_component = shape_tool.AddComponent(
                    assembly, group_label, TopLoc_Location()
                )
                TDataStd_Name.Set_s(
                    group_component, TCollection_ExtendedString(group_name)
                )
                group_labels[part.case] = group_label
            parent = group_labels[part.case]

        definition = shape_tool.AddShape(part.shape, False)
        TDataStd_Name.Set_s(definition, TCollection_ExtendedString(part.name))
        component = shape_tool.AddComponent(parent, definition, TopLoc_Location())
        TDataStd_Name.Set_s(component, TCollection_ExtendedString(part.name))
        r, g, b = (channel / 255.0 for channel in part.color)
        color = Quantity_Color(r, g, b, Quantity_TOC_RGB)
        color_tool.SetColor(component, color, XCAFDoc_ColorType.XCAFDoc_ColorSurf)
        color_tool.SetColor(definition, color, XCAFDoc_ColorType.XCAFDoc_ColorSurf)

    components = TDF_LabelSequence()
    shape_tool.GetComponents_s(assembly, components, False)
    expected_root_components = len(group_labels) if group_names is not None else len(parts)
    if components.Length() != expected_root_components:
        raise RuntimeError(
            f"XDE assembly has {components.Length()} components; "
            f"expected {expected_root_components}"
        )
    shape_tool.UpdateAssemblies()

    writer = STEPCAFControl_Writer()
    writer.SetNameMode(True)
    writer.SetColorMode(True)
    if not writer.Transfer(document):
        raise RuntimeError("STEP/XDE transfer failed")
    path.parent.mkdir(parents=True, exist_ok=True)
    if writer.Write(str(path)) != IFSelect_RetDone or path.stat().st_size == 0:
        raise RuntimeError(f"STEP write failed: {path}")


def write_manifest(parts: list[TestPart], step_path: Path, manifest_path: Path) -> None:
    cases: dict[str, list[str]] = {}
    for part in parts:
        cases.setdefault(part.case, []).append(part.name)
    payload = {
        "fixture": "GeoWeld Prep standard test assembly",
        "spec_reference": "GeoWeld_Prep_SPEC.md section 30",
        "step_file": step_path.name,
        "units": "mm",
        "part_count": len(parts),
        "case_count": len(cases),
        "cases": cases,
        "notes": {
            "14_open_shell": "Deliberately open shell; it must not be treated as a closed solid.",
            "15_midsurface_anomaly": "Variable-thickness wedge; expected to require manual review.",
            "09_butt": "Nominal plate-edge gap is 0.8 mm.",
            "10_lap": "Nominal face gap between plates is 0.8 mm.",
        },
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def generate(path: Path, manifest_path: Path | None = None) -> tuple[Path, Path | None]:
    parts = build_parts()
    write_step(parts, path)
    if manifest_path is not None:
        write_manifest(parts, path, manifest_path)
    return path, manifest_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate the section 30 GeoWeld Prep standard STEP test assembly"
    )
    parser.add_argument(
        "output",
        type=Path,
        nargs="?",
        default=Path("examples/geoweld_standard_test.step"),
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
