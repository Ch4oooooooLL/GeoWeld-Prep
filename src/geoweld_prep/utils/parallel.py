from __future__ import annotations

import os


def worker_count(
    task_count: int, configured: int = 0, cpu_fraction: float = 2 / 3
) -> int:
    """Return a task-bounded worker count while reserving CPU for the desktop."""
    if task_count <= 1:
        return 1
    available = max(1, os.cpu_count() or 1)
    automatic = max(1, int(available * cpu_fraction))
    requested = configured if configured > 0 else automatic
    return max(1, min(task_count, requested))
