from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any

from geoweld_prep.domain.part import Vector3


class WeldType(StrEnum):
    TEE = "tee"
    BUTT = "butt"
    LAP = "lap"
    UNKNOWN = "unknown"


class WeldCandidateStatus(StrEnum):
    DETECTED = "detected"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    MODIFIED = "modified"
    BUILT = "built"
    FAILED = "failed"


@dataclass(slots=True)
class PartRelation:
    part_a_uid: str
    part_b_uid: str
    min_distance: float
    overlap_area: float
    edge_face_length: float
    normal_angle: float
    relation_type: str
    confidence: float
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PartRelation":
        return cls(**data)


@dataclass(slots=True)
class WeldCandidate:
    uid: str
    weld_type: WeldType
    part_a_uid: str
    part_b_uid: str
    path_points: list[Vector3]
    confidence: float
    status: WeldCandidateStatus = WeldCandidateStatus.DETECTED
    topology_mode: str = "shared"
    weld_width: float = 4.0
    evidence: dict[str, Any] = field(default_factory=dict)
    warning_codes: list[str] = field(default_factory=list)
    weld_surface_uid: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["weld_type"] = self.weld_type.value
        payload["status"] = self.status.value
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WeldCandidate":
        payload = dict(data)
        payload["weld_type"] = WeldType(payload["weld_type"])
        payload["status"] = WeldCandidateStatus(payload.get("status", "detected"))
        payload["path_points"] = [tuple(point) for point in payload.get("path_points", [])]
        return cls(**payload)


@dataclass(slots=True)
class WeldSurfaceRecord:
    uid: str
    candidate_uid: str
    weld_type: WeldType
    step_name: str
    shape_ref: str
    area: float
    min_edge_length: float
    valid: bool
    status: str = "built"
    warning_codes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["weld_type"] = self.weld_type.value
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WeldSurfaceRecord":
        payload = dict(data)
        payload["weld_type"] = WeldType(payload["weld_type"])
        return cls(**payload)
