from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any


class ProjectState(StrEnum):
    CREATED = "CREATED"
    IMPORTED = "IMPORTED"
    CLEANUP_REVIEW = "CLEANUP_REVIEW"
    CLEANUP_APPLIED = "CLEANUP_APPLIED"
    SHEET_REVIEW = "SHEET_REVIEW"
    MIDSURFACE_RUNNING = "MIDSURFACE_RUNNING"
    MIDSURFACE_REVIEW = "MIDSURFACE_REVIEW"
    WELD_DETECTION = "WELD_DETECTION"
    WELD_REVIEW = "WELD_REVIEW"
    WELD_CREATION = "WELD_CREATION"
    EXPORT_VALIDATION = "EXPORT_VALIDATION"
    EXPORTED = "EXPORTED"


@dataclass(slots=True)
class ProjectRecord:
    name: str
    root: str
    state: ProjectState = ProjectState.CREATED
    unit: str = "mm"
    source_file: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    warnings: list[str] = field(default_factory=list)

    @property
    def path(self) -> Path:
        return Path(self.root)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["state"] = self.state.value
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProjectRecord":
        converted = dict(data)
        converted["state"] = ProjectState(converted.get("state", "CREATED"))
        return cls(**converted)
