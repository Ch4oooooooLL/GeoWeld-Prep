from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from geoweld_prep.domain.part import PartRecord
from geoweld_prep.domain.project import ProjectRecord
from geoweld_prep.domain.weld import WeldCandidate, WeldSurfaceRecord


SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS project (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS parts (
    uid TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS weld_candidates (
    uid TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS weld_surfaces (
    uid TEXT PRIMARY KEY,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action_type TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    state TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


class ProjectDatabase:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(SCHEMA)

    def save_project(self, project: ProjectRecord) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO project(id, payload) VALUES(1, ?) "
                "ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                (json.dumps(project.to_dict(), ensure_ascii=False),),
            )

    def load_project(self) -> ProjectRecord | None:
        with self.connect() as connection:
            row = connection.execute("SELECT payload FROM project WHERE id=1").fetchone()
        return ProjectRecord.from_dict(json.loads(row["payload"])) if row else None

    def replace_parts(self, parts: list[PartRecord]) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM parts")
            connection.executemany(
                "INSERT INTO parts(uid, payload) VALUES(?, ?)",
                [
                    (part.uid, json.dumps(part.to_dict(), ensure_ascii=False))
                    for part in parts
                ],
            )

    def load_parts(self) -> list[PartRecord]:
        with self.connect() as connection:
            rows = connection.execute("SELECT payload FROM parts ORDER BY uid").fetchall()
        return [PartRecord.from_dict(json.loads(row["payload"])) for row in rows]

    def replace_weld_candidates(self, candidates: list[WeldCandidate]) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM weld_candidates")
            connection.executemany(
                "INSERT INTO weld_candidates(uid, payload) VALUES(?, ?)",
                [
                    (candidate.uid, json.dumps(candidate.to_dict(), ensure_ascii=False))
                    for candidate in candidates
                ],
            )

    def load_weld_candidates(self) -> list[WeldCandidate]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM weld_candidates ORDER BY uid"
            ).fetchall()
        return [WeldCandidate.from_dict(json.loads(row["payload"])) for row in rows]

    def replace_weld_surfaces(self, surfaces: list[WeldSurfaceRecord]) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM weld_surfaces")
            connection.executemany(
                "INSERT INTO weld_surfaces(uid, payload) VALUES(?, ?)",
                [
                    (surface.uid, json.dumps(surface.to_dict(), ensure_ascii=False))
                    for surface in surfaces
                ],
            )

    def load_weld_surfaces(self) -> list[WeldSurfaceRecord]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM weld_surfaces ORDER BY uid"
            ).fetchall()
        return [WeldSurfaceRecord.from_dict(json.loads(row["payload"])) for row in rows]

    def load_actions(self) -> list[dict[str, object]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id, action_type, payload, created_at FROM actions ORDER BY id"
            ).fetchall()
        return [
            {
                "id": row["id"],
                "action_type": row["action_type"],
                "payload": json.loads(row["payload"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def record_action(self, action_type: str, payload: dict[str, object]) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO actions(action_type, payload) VALUES(?, ?)",
                (action_type, json.dumps(payload, ensure_ascii=False)),
            )

    def snapshot(self, state: str, payload: dict[str, object]) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO snapshots(state, payload) VALUES(?, ?)",
                (state, json.dumps(payload, ensure_ascii=False)),
            )
