from __future__ import annotations

import argparse
from pathlib import Path

from OCP.BRep import BRep_Builder
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
from OCP.TopoDS import TopoDS_Compound


def generate(path: Path) -> Path:
    builder = BRep_Builder()
    assembly = TopoDS_Compound()
    builder.MakeCompound(assembly)
    builder.Add(assembly, BRepPrimAPI_MakeBox(100.0, 60.0, 4.0).Shape())
    builder.Add(assembly, BRepPrimAPI_MakeCylinder(6.0, 25.0).Shape())
    writer = STEPControl_Writer()
    if writer.Transfer(assembly, STEPControl_AsIs) != IFSelect_RetDone:
        raise RuntimeError("Sample STEP transfer failed")
    path.parent.mkdir(parents=True, exist_ok=True)
    if writer.Write(str(path)) != IFSelect_RetDone:
        raise RuntimeError("Sample STEP write failed")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the GeoWeld Prep V0 STEP fixture")
    parser.add_argument("output", type=Path, nargs="?", default=Path("examples/v0_sample.step"))
    args = parser.parse_args()
    print(generate(args.output.resolve()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

