from __future__ import annotations

import hashlib
import json

from geoweld_prep.domain.part import BoundingBox, Vector3


def geometry_fingerprint(
    assembly_path: str,
    source_name: str,
    centroid: Vector3,
    volume: float,
    area: float,
    bbox: BoundingBox,
    face_count: int,
    edge_count: int,
    digits: int = 6,
) -> str:
    """Return a stable fingerprint without relying on temporary OCCT topology IDs."""
    payload = {
        "path": assembly_path,
        "name": source_name,
        "centroid": [round(value, digits) for value in centroid],
        "volume": round(volume, digits),
        "area": round(area, digits),
        "bbox": [round(value, digits) for value in bbox],
        "faces": face_count,
        "edges": edge_count,
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def part_uid(fingerprint: str) -> str:
    return f"PART_{fingerprint[:16].upper()}"

