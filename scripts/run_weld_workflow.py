from __future__ import annotations

import argparse
from pathlib import Path

from geoweld_prep.config import load_config
from geoweld_prep.domain.weld import WeldCandidateStatus
from geoweld_prep.services.project_service import ProjectService


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the GeoWeld Prep W1/W2 workflow on a STEP assembly."
    )
    parser.add_argument(
        "input",
        nargs="?",
        type=Path,
        default=Path("examples/geoweld_standard_test.step"),
    )
    parser.add_argument(
        "--project",
        type=Path,
        default=Path("build/weld_workflow_demo"),
        help="Project directory used for caches, state and exports.",
    )
    parser.add_argument(
        "--accept-all",
        action="store_true",
        help="Accept every detected candidate, build surfaces and export results.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    source = args.input.resolve()
    if not source.is_file():
        raise SystemExit(f"STEP file does not exist: {source}")
    config = load_config()
    service = ProjectService(config)
    session = service.create(args.project.resolve(), args.project.name)
    service.import_step(session, source)
    candidates = service.detect_welds(session)
    names = {part.uid: part.source_name for part in session.parts}
    print(f"Detected {len(candidates)} weld candidates:")
    for candidate in candidates:
        print(
            f"  {candidate.uid} {candidate.weld_type.value}: "
            f"{names[candidate.part_a_uid]} <-> {names[candidate.part_b_uid]} | "
            f"gap={candidate.evidence.get('minimum_gap', 0.0):.4g} mm | "
            f"length={candidate.evidence.get('path_length', 0.0):.4g} mm | "
            f"confidence={candidate.confidence:.1%}"
        )
    if not args.accept_all:
        print("Detection state saved. Review candidates in the app or rerun with --accept-all.")
        return 0
    for candidate in candidates:
        service.review_weld_candidate(
            session, candidate.uid, WeldCandidateStatus.ACCEPTED
        )
    surfaces = service.build_weld_surfaces(session)
    step_path = service.export_welds(session)
    print(f"Built {sum(surface.status == 'built' for surface in surfaces)} weld surfaces.")
    print(f"STEP: {step_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
