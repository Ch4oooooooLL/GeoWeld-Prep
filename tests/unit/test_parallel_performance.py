from __future__ import annotations

from geoweld_prep.domain.part import PartRecord
from geoweld_prep.geometry import adjacency
from geoweld_prep.utils.parallel import worker_count


def _part(uid: str, x: float) -> PartRecord:
    return PartRecord(
        uid=uid,
        source_name=uid,
        assembly_path=f"/{uid}",
        source_shape_ref="",
        working_shape_ref="",
        bbox=(x, 0.0, 0.0, x + 1.0, 1.0, 1.0),
        centroid=(x + 0.5, 0.5, 0.5),
        volume=1.0,
        area=6.0,
    )


def test_sweep_broad_phase_keeps_uid_order_and_near_pairs() -> None:
    parts = [_part("C", 20.0), _part("A", 0.0), _part("B", 1.5)]

    pairs = list(adjacency.candidate_part_pairs(parts, 1.0))

    assert [(first.uid, second.uid) for first, second in pairs] == [("A", "B")]


def test_sweep_broad_phase_skips_quadratic_checks_for_separated_parts(monkeypatch) -> None:
    parts = [_part(f"P{index:04d}", index * 100.0) for index in range(200)]
    calls = 0
    original = adjacency.aabb_distance

    def counted(first, second):
        nonlocal calls
        calls += 1
        return original(first, second)

    monkeypatch.setattr(adjacency, "aabb_distance", counted)

    assert list(adjacency.candidate_part_pairs(parts, 5.0)) == []
    assert calls == 0


def test_worker_count_uses_configured_limit(monkeypatch) -> None:
    monkeypatch.setattr("geoweld_prep.utils.parallel.os.cpu_count", lambda: 24)

    assert worker_count(100) == 16
    assert worker_count(3) == 3
    assert worker_count(100, configured=4) == 4
    assert worker_count(1, configured=4) == 1
    assert worker_count(100, cpu_fraction=0.5) == 12
