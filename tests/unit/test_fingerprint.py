from geoweld_prep.geometry.fingerprint import geometry_fingerprint, part_uid


def test_fingerprint_is_stable_and_not_topology_id_based() -> None:
    args = ("/Asm/Plate", "Plate", (1.0, 2.0, 3.0), 12.0, 40.0, (0, 0, 0, 2, 4, 6), 6, 12)
    first = geometry_fingerprint(*args)
    second = geometry_fingerprint(*args)
    assert first == second
    assert part_uid(first).startswith("PART_")
    assert len(part_uid(first)) == 21

