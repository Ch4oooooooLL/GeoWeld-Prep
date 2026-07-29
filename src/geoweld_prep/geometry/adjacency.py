from __future__ import annotations

from collections.abc import Callable, Iterator

from OCP.BRepExtrema import BRepExtrema_DistShapeShape

from geoweld_prep.domain.part import BoundingBox, PartRecord, Vector3
from geoweld_prep.geometry.step_io import ShapeStore
from geoweld_prep.utils.exceptions import GeoWeldError


def axis_interval(bbox: BoundingBox, axis: int) -> tuple[float, float]:
    return bbox[axis], bbox[axis + 3]


def interval_overlap(first: tuple[float, float], second: tuple[float, float]) -> float:
    return max(0.0, min(first[1], second[1]) - max(first[0], second[0]))


def interval_gap(first: tuple[float, float], second: tuple[float, float]) -> float:
    if first[1] < second[0]:
        return second[0] - first[1]
    if second[1] < first[0]:
        return first[0] - second[1]
    return 0.0


def aabb_distance(first: BoundingBox, second: BoundingBox) -> float:
    gaps = [interval_gap(axis_interval(first, axis), axis_interval(second, axis)) for axis in range(3)]
    return sum(gap * gap for gap in gaps) ** 0.5


def candidate_part_pairs(
    parts: list[PartRecord],
    search_distance: float,
    pair_search_distance: Callable[[PartRecord, PartRecord], float] | None = None,
) -> Iterator[tuple[PartRecord, PartRecord]]:
    """Yield deterministic AABB-near pairs using an X-axis sweep broad phase."""
    by_x = sorted(parts, key=lambda part: (part.bbox[0], part.uid))
    active: list[PartRecord] = []
    nearby: list[tuple[PartRecord, PartRecord]] = []
    for current in by_x:
        x_limit = current.bbox[0] - search_distance
        active = [part for part in active if part.bbox[3] >= x_limit]
        for other in active:
            allowed_distance = (
                search_distance
                if pair_search_distance is None
                else pair_search_distance(other, current)
            )
            if aabb_distance(other.bbox, current.bbox) <= allowed_distance:
                first, second = sorted((other, current), key=lambda part: part.uid)
                nearby.append((first, second))
        active.append(current)
    yield from sorted(nearby, key=lambda pair: (pair[0].uid, pair[1].uid))


def exact_shape_distance(
    first_uid: str,
    second_uid: str,
    shape_store: ShapeStore,
    *,
    multi_thread: bool = False,
) -> tuple[float, Vector3, Vector3]:
    calculator = BRepExtrema_DistShapeShape(
        shape_store.get(first_uid), shape_store.get(second_uid)
    )
    calculator.SetMultiThread(multi_thread)
    calculator.Perform()
    if not calculator.IsDone() or calculator.NbSolution() == 0:
        raise GeoWeldError(f"Exact distance failed for {first_uid} and {second_uid}.")
    first_point = calculator.PointOnShape1(1)
    second_point = calculator.PointOnShape2(1)
    return (
        float(calculator.Value()),
        (float(first_point.X()), float(first_point.Y()), float(first_point.Z())),
        (float(second_point.X()), float(second_point.Y()), float(second_point.Z())),
    )
