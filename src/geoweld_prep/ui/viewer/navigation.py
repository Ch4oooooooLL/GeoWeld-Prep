from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

from vtkmodules.vtkInteractionStyle import vtkInteractorStyleTrackballCamera
from vtkmodules.vtkRenderingCore import vtkCellPicker, vtkRenderer


Vector3 = tuple[float, float, float]

HYPERMESH_MOUSE_BINDINGS = {
    "left_click": "select",
    "wheel": "zoom",
    "middle_drag": "rotate_at_cursor",
    "right_drag": "pan",
}


@dataclass(frozen=True, slots=True)
class CameraPose:
    position: Vector3
    focal_point: Vector3
    view_up: Vector3


def _subtract(first: Vector3, second: Vector3) -> Vector3:
    return tuple(a - b for a, b in zip(first, second, strict=True))  # type: ignore[return-value]


def _add(first: Vector3, second: Vector3) -> Vector3:
    return tuple(a + b for a, b in zip(first, second, strict=True))  # type: ignore[return-value]


def _scale(vector: Vector3, factor: float) -> Vector3:
    return tuple(value * factor for value in vector)  # type: ignore[return-value]


def _dot(first: Vector3, second: Vector3) -> float:
    return sum(a * b for a, b in zip(first, second, strict=True))


def _cross(first: Vector3, second: Vector3) -> Vector3:
    return (
        first[1] * second[2] - first[2] * second[1],
        first[2] * second[0] - first[0] * second[2],
        first[0] * second[1] - first[1] * second[0],
    )


def _normalize(vector: Vector3) -> Vector3:
    length = math.sqrt(_dot(vector, vector))
    if length <= 1e-12:
        raise ValueError("Cannot normalize a zero-length navigation vector.")
    return _scale(vector, 1.0 / length)


def rotate_vector(vector: Vector3, axis: Vector3, angle_degrees: float) -> Vector3:
    """Rotate a vector around an axis using Rodrigues' formula."""
    unit_axis = _normalize(axis)
    angle = math.radians(angle_degrees)
    cosine = math.cos(angle)
    sine = math.sin(angle)
    return _add(
        _add(_scale(vector, cosine), _scale(_cross(unit_axis, vector), sine)),
        _scale(unit_axis, _dot(unit_axis, vector) * (1.0 - cosine)),
    )


def rotate_point(
    point: Vector3, pivot: Vector3, axis: Vector3, angle_degrees: float
) -> Vector3:
    return _add(pivot, rotate_vector(_subtract(point, pivot), axis, angle_degrees))


def rotate_camera_pose(
    pose: CameraPose,
    pivot: Vector3,
    yaw_degrees: float,
    pitch_degrees: float,
) -> CameraPose:
    """Orbit a full camera frame around an arbitrary world-space pivot."""
    yaw_axis = _normalize(pose.view_up)
    position = rotate_point(pose.position, pivot, yaw_axis, yaw_degrees)
    focal_point = rotate_point(pose.focal_point, pivot, yaw_axis, yaw_degrees)
    view_up = rotate_vector(pose.view_up, yaw_axis, yaw_degrees)

    direction = _normalize(_subtract(focal_point, position))
    pitch_axis = _normalize(_cross(direction, view_up))
    position = rotate_point(position, pivot, pitch_axis, pitch_degrees)
    focal_point = rotate_point(focal_point, pivot, pitch_axis, pitch_degrees)
    view_up = _normalize(rotate_vector(view_up, pitch_axis, pitch_degrees))
    return CameraPose(position, focal_point, view_up)


class HyperMeshInteractorStyle(vtkInteractorStyleTrackballCamera):
    """HyperMesh-like mouse mapping with cursor-anchored middle-button orbit."""

    ROTATION_DEGREES_PER_PIXEL = 0.35

    def __init__(
        self,
        renderer: vtkRenderer,
        pick_callback: Callable[[int, int], None],
    ) -> None:
        super().__init__()
        self.renderer = renderer
        self.pick_callback = pick_callback
        self._rotating = False
        self._pivot: Vector3 = (0.0, 0.0, 0.0)
        self._last_position = (0, 0)
        self.AddObserver("LeftButtonPressEvent", self._on_left_button_down)
        self.AddObserver("MiddleButtonPressEvent", self._on_middle_button_down)
        self.AddObserver("MiddleButtonReleaseEvent", self._on_middle_button_up)
        self.AddObserver("RightButtonPressEvent", self._on_right_button_down)
        self.AddObserver("RightButtonReleaseEvent", self._on_right_button_up)
        self.AddObserver("MouseMoveEvent", self._on_mouse_move)
        self.AddObserver("MouseWheelForwardEvent", self._on_wheel_forward)
        self.AddObserver("MouseWheelBackwardEvent", self._on_wheel_backward)

    def _event_position(self) -> tuple[int, int]:
        interactor = self.GetInteractor()
        return interactor.GetEventPosition() if interactor is not None else (0, 0)

    def _on_left_button_down(self, caller: object, event: str) -> None:
        del caller, event
        self.pick_callback(*self._event_position())

    def _fallback_pivot(self, x: int, y: int) -> Vector3:
        camera = self.renderer.GetActiveCamera()
        focal_point = camera.GetFocalPoint()
        self.renderer.SetWorldPoint(*focal_point, 1.0)
        self.renderer.WorldToDisplay()
        display_depth = self.renderer.GetDisplayPoint()[2]
        self.renderer.SetDisplayPoint(x, y, display_depth)
        self.renderer.DisplayToWorld()
        world = self.renderer.GetWorldPoint()
        if abs(world[3]) <= 1e-12:
            return tuple(float(value) for value in focal_point)  # type: ignore[return-value]
        return tuple(float(world[index] / world[3]) for index in range(3))  # type: ignore[return-value]

    def _cursor_pivot(self, x: int, y: int) -> Vector3:
        picker = vtkCellPicker()
        picker.SetTolerance(0.0005)
        if picker.Pick(x, y, 0, self.renderer):
            return tuple(float(value) for value in picker.GetPickPosition())  # type: ignore[return-value]
        return self._fallback_pivot(x, y)

    def _on_middle_button_down(self, caller: object, event: str) -> None:
        del caller, event
        x, y = self._event_position()
        self.FindPokedRenderer(x, y)
        self._pivot = self._cursor_pivot(x, y)
        self._last_position = (x, y)
        self._rotating = True

    def _on_middle_button_up(self, caller: object, event: str) -> None:
        del caller, event
        self._rotating = False

    def _on_right_button_down(self, caller: object, event: str) -> None:
        del caller, event
        x, y = self._event_position()
        self.FindPokedRenderer(x, y)
        self.StartPan()

    def _on_right_button_up(self, caller: object, event: str) -> None:
        del caller, event
        if self.GetState() != 0:
            self.EndPan()

    def _on_mouse_move(self, caller: object, event: str) -> None:
        del caller, event
        if not self._rotating:
            if self.GetState() != 0:
                self.OnMouseMove()
            return
        x, y = self._event_position()
        delta_x = x - self._last_position[0]
        delta_y = y - self._last_position[1]
        self._last_position = (x, y)
        if delta_x == 0 and delta_y == 0:
            return
        camera = self.renderer.GetActiveCamera()
        pose = CameraPose(
            tuple(float(value) for value in camera.GetPosition()),
            tuple(float(value) for value in camera.GetFocalPoint()),
            tuple(float(value) for value in camera.GetViewUp()),
        )
        rotated = rotate_camera_pose(
            pose,
            self._pivot,
            -delta_x * self.ROTATION_DEGREES_PER_PIXEL,
            -delta_y * self.ROTATION_DEGREES_PER_PIXEL,
        )
        camera.SetPosition(*rotated.position)
        camera.SetFocalPoint(*rotated.focal_point)
        camera.SetViewUp(*rotated.view_up)
        camera.OrthogonalizeViewUp()
        self.renderer.ResetCameraClippingRange()
        interactor = self.GetInteractor()
        if interactor is not None:
            interactor.Render()

    def _on_wheel_forward(self, caller: object, event: str) -> None:
        del caller, event
        x, y = self._event_position()
        self.FindPokedRenderer(x, y)
        self.OnMouseWheelForward()

    def _on_wheel_backward(self, caller: object, event: str) -> None:
        del caller, event
        x, y = self._event_position()
        self.FindPokedRenderer(x, y)
        self.OnMouseWheelBackward()
