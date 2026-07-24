from __future__ import annotations

import math

import pytest
from vtkmodules.vtkRenderingCore import vtkRenderer

from geoweld_prep.ui.viewer.navigation import (
    HYPERMESH_MOUSE_BINDINGS,
    CameraPose,
    HyperMeshInteractorStyle,
    rotate_camera_pose,
)


def _distance(first: tuple[float, float, float], second: tuple[float, float, float]) -> float:
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(first, second, strict=True)))


def test_hypermesh_mouse_mapping_and_event_registration() -> None:
    assert HYPERMESH_MOUSE_BINDINGS == {
        "left_click": "select",
        "wheel": "zoom",
        "middle_drag": "rotate_at_cursor",
        "right_drag": "pan",
    }
    style = HyperMeshInteractorStyle(vtkRenderer(), lambda _x, _y: None)
    for event in (
        "LeftButtonPressEvent",
        "MiddleButtonPressEvent",
        "MiddleButtonReleaseEvent",
        "RightButtonPressEvent",
        "RightButtonReleaseEvent",
        "MouseMoveEvent",
        "MouseWheelForwardEvent",
        "MouseWheelBackwardEvent",
    ):
        assert style.HasObserver(event)


def test_cursor_pivot_camera_rotation_preserves_orbit_geometry() -> None:
    pose = CameraPose(
        position=(12.0, -18.0, 10.0),
        focal_point=(2.0, 3.0, 1.0),
        view_up=(0.0, 0.0, 1.0),
    )
    pivot = (5.0, 4.0, 2.0)
    rotated = rotate_camera_pose(pose, pivot, yaw_degrees=31.0, pitch_degrees=-17.0)

    assert _distance(rotated.position, pivot) == pytest.approx(
        _distance(pose.position, pivot)
    )
    assert _distance(rotated.focal_point, pivot) == pytest.approx(
        _distance(pose.focal_point, pivot)
    )
    assert _distance(rotated.position, rotated.focal_point) == pytest.approx(
        _distance(pose.position, pose.focal_point)
    )
    assert _distance(rotated.view_up, (0.0, 0.0, 0.0)) == pytest.approx(1.0)
