from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


Vector3 = tuple[float, float, float]
BoundingBox = tuple[float, float, float, float, float, float]


@dataclass(slots=True)
class PartRecord:
    uid: str
    source_name: str
    assembly_path: str
    source_shape_ref: str
    working_shape_ref: str
    bbox: BoundingBox
    centroid: Vector3
    volume: float
    area: float
    category: str = "unknown"
    classification_confidence: float = 0.0
    status: str = "imported"
    geometry_fingerprint: str = ""
    visible: bool = True
    selected: bool = False
    face_count: int = 0
    edge_count: int = 0
    color: tuple[int, int, int] = (155, 190, 225)
    shape_type: str = "solid"
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PartRecord":
        converted = dict(data)
        converted["bbox"] = tuple(converted["bbox"])
        converted["centroid"] = tuple(converted["centroid"])
        converted["color"] = tuple(converted.get("color", (155, 190, 225)))
        return cls(**converted)

