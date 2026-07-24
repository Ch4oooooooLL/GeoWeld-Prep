from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class AssemblyNode:
    name: str
    path: str
    part_uid: str | None = None
    children: list["AssemblyNode"] = field(default_factory=list)

    @property
    def is_part(self) -> bool:
        return self.part_uid is not None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AssemblyNode":
        return cls(
            name=data["name"],
            path=data["path"],
            part_uid=data.get("part_uid"),
            children=[cls.from_dict(child) for child in data.get("children", [])],
        )

