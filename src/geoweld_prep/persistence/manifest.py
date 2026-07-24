from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from geoweld_prep import __version__
from geoweld_prep.domain.part import PartRecord
from geoweld_prep.domain.project import ProjectRecord
from geoweld_prep.domain.weld import WeldCandidate, WeldSurfaceRecord


def build_v0_manifest(project: ProjectRecord, parts: list[PartRecord]) -> dict[str, object]:
    solids = [part for part in parts if part.shape_type == "solid"]
    shells = [part for part in parts if part.shape_type == "shell"]
    warnings = list(project.warnings)
    for part in parts:
        warnings.extend(f"{part.uid}: {warning}" for warning in part.warnings)
    return {
        "schema_version": "1.0",
        "generated_at": datetime.now(UTC).isoformat(),
        "application": {"name": "GeoWeld Prep", "version": __version__, "stage": "V0"},
        "project": {
            "name": project.name,
            "unit": project.unit,
            "state": project.state.value,
        },
        "source_model": {"file": project.source_file},
        "processing_parameters": {},
        "removed_parts": [],
        "retained_solids": [part.to_dict() for part in solids],
        "midsurfaces": [],
        "weld_surfaces": [],
        "solid_sheet_candidates": [],
        "warnings": warnings,
        "statistics": {
            "part_count": len(parts),
            "solid_count": len(solids),
            "shell_count": len(shells),
            "invalid_shape_count": sum("INVALID_SHAPE" in part.warnings for part in parts),
            "missing_name_count": sum("MISSING_NAME" in part.warnings for part in parts),
        },
    }


def write_manifest(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def build_weld_manifest(
    project: ProjectRecord,
    candidates: list[WeldCandidate],
    surfaces: list[WeldSurfaceRecord],
    processing_parameters: dict[str, object],
) -> dict[str, object]:
    warnings = list(project.warnings)
    for candidate in candidates:
        warnings.extend(f"{candidate.uid}: {warning}" for warning in candidate.warning_codes)
    for surface in surfaces:
        warnings.extend(f"{surface.uid}: {warning}" for warning in surface.warning_codes)
    candidates_by_uid = {candidate.uid: candidate for candidate in candidates}
    surface_payloads: list[dict[str, object]] = []
    for surface in surfaces:
        candidate = candidates_by_uid[surface.candidate_uid]
        source_bboxes = candidate.evidence.get("source_bboxes", [{}, {}])
        surface_payloads.append(
            {
                "weld_uid": candidate.uid,
                "surface_uid": surface.uid,
                "type": candidate.weld_type.value,
                "part_a_uid": candidate.part_a_uid,
                "part_b_uid": candidate.part_b_uid,
                "reference_a": {
                    "part_uid": candidate.part_a_uid,
                    "source_bbox": source_bboxes[0] if len(source_bboxes) > 0 else {},
                },
                "reference_b": {
                    "part_uid": candidate.part_b_uid,
                    "source_bbox": source_bboxes[1] if len(source_bboxes) > 1 else {},
                },
                "step_name": surface.step_name,
                "confidence": candidate.confidence,
                "topology_mode": candidate.topology_mode,
                "path_points": candidate.path_points,
                "status": surface.status,
                "quality": {
                    "valid": surface.valid,
                    "area": surface.area,
                    "min_edge_length": surface.min_edge_length,
                },
                "warnings": surface.warning_codes,
            }
        )
    return {
        "schema_version": "1.1",
        "generated_at": datetime.now(UTC).isoformat(),
        "application": {"name": "GeoWeld Prep", "version": __version__, "stage": "W2"},
        "project": {
            "name": project.name,
            "unit": project.unit,
            "state": project.state.value,
        },
        "source_model": {"file": project.source_file},
        "weld_assembly": {
            "name": "SEAM",
            "component_count": sum(surface.status == "built" for surface in surfaces),
        },
        "processing_parameters": processing_parameters,
        "weld_candidates": [candidate.to_dict() for candidate in candidates],
        "weld_surfaces": surface_payloads,
        "warnings": warnings,
        "statistics": {
            "candidate_count": len(candidates),
            "accepted_count": sum(
                candidate.status.value in {"accepted", "modified", "built"}
                for candidate in candidates
            ),
            "rejected_count": sum(candidate.status.value == "rejected" for candidate in candidates),
            "built_surface_count": sum(surface.status == "built" for surface in surfaces),
            "failed_surface_count": sum(surface.status == "failed" for surface in surfaces),
            "warning_count": len(warnings),
        },
    }
