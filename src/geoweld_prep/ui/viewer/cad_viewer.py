from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

os.environ.setdefault("QT_API", "pyside6")

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget
from vtkmodules.qt.QVTKRenderWindowInteractor import QVTKRenderWindowInteractor
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import (
    vtkCellArray,
    vtkPolyData,
    vtkPolyLine,
    vtkTriangle,
    vtkVertex,
)
from vtkmodules.vtkIOImage import vtkPNGWriter
from vtkmodules.vtkFiltersCore import vtkFeatureEdges, vtkPolyDataNormals
from vtkmodules.vtkRenderingCore import (
    vtkActor,
    vtkCellPicker,
    vtkPolyDataMapper,
    vtkRenderer,
    vtkTextActor,
)
from vtkmodules.vtkRenderingCore import vtkWindowToImageFilter

# VTK discovers its text renderer through module registration.  Importing only
# vtkRenderingCore leaves vtkTextActor without a backend in the portable runtime
# and can cause a native access violation when the topology legend is rendered.
from vtkmodules import vtkRenderingFreeType as _vtkRenderingFreeType  # noqa: F401

from geoweld_prep.geometry.tessellation import MeshData
from geoweld_prep.ui.viewer.navigation import HyperMeshInteractorStyle
from geoweld_prep.weld_creation.topology_builder import TopologyViewData


class SeamViewMode(StrEnum):
    NORMAL = "normal"
    TRANSLUCENT = "translucent"
    WIREFRAME = "wireframe"
    TOPOLOGY = "topology"


@dataclass(frozen=True, slots=True)
class ActorStyle:
    representation: str
    opacity: float
    edges: bool
    edge_opacity: float
    line_width: float


TOPOLOGY_LINE_STYLES = {
    "free": ((0.95, 0.18, 0.16), 1.0),
    "two_face": ((0.12, 0.88, 0.22), 1.2),
    "three_face": ((1.0, 0.9, 0.0), 1.8),
    "multi_face": ((0.78, 0.38, 1.0), 2.0),
    "feature_two_face": ((0.12, 1.0, 0.25), 3.0),
    "feature_three_face": ((1.0, 0.92, 0.0), 3.4),
    "feature_multi_face": ((0.88, 0.35, 1.0), 3.6),
    "feature_equivalent": ((1.0, 0.48, 0.0), 3.0),
    "feature_failed": ((1.0, 0.0, 0.72), 4.0),
}


def seam_view_styles(mode: SeamViewMode) -> tuple[ActorStyle, ActorStyle]:
    """Return source-geometry and SEAM styles for a visualization mode."""
    weld_style = ActorStyle("surface", 1.0, True, 1.0, 2.0)
    if mode == SeamViewMode.TRANSLUCENT:
        return ActorStyle("surface", 0.12, True, 0.85, 1.0), weld_style
    if mode == SeamViewMode.WIREFRAME:
        return ActorStyle("surface", 0.0, True, 1.0, 1.0), weld_style
    if mode == SeamViewMode.TOPOLOGY:
        return (
            ActorStyle("surface", 0.16, False, 0.0, 1.0),
            ActorStyle("surface", 0.24, False, 0.0, 1.0),
        )
    return ActorStyle("surface", 1.0, True, 1.0, 1.2), weld_style


class CadViewer(QWidget):
    partPicked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.interactor = QVTKRenderWindowInteractor(self)
        layout.addWidget(self.interactor)
        self.renderer = vtkRenderer()
        self.renderer.GradientBackgroundOn()
        self.renderer.SetBackground(0.06, 0.08, 0.11)
        self.renderer.SetBackground2(0.16, 0.21, 0.28)
        self.interactor.GetRenderWindow().AddRenderer(self.renderer)
        self.actors: dict[str, vtkActor] = {}
        self.edge_actors: dict[str, vtkActor] = {}
        self.edge_enabled: dict[str, bool] = {}
        self.actor_uids: dict[int, str] = {}
        self.actor_colors: dict[str, tuple[float, float, float]] = {}
        self.weld_uids: set[str] = set()
        self.topology_actors: list[vtkActor] = []
        self.topology_legend: vtkTextActor | None = None
        self.selected_uid: str | None = None
        self.navigation_style = HyperMeshInteractorStyle(self.renderer, self._pick_at)
        self.interactor.SetInteractorStyle(self.navigation_style)
        self.interactor.Initialize()

    def clear(self) -> None:
        self.renderer.RemoveAllViewProps()
        self.actors.clear()
        self.edge_actors.clear()
        self.edge_enabled.clear()
        self.actor_uids.clear()
        self.actor_colors.clear()
        self.weld_uids.clear()
        self.topology_actors.clear()
        self.topology_legend = None
        self.selected_uid = None
        self.render()

    def set_meshes(self, meshes: list[MeshData]) -> None:
        self.clear()
        for mesh in meshes:
            self._add_mesh(mesh)
        self.renderer.ResetCamera()
        self.set_view("iso")

    def _add_mesh(self, mesh: MeshData) -> None:
        points = vtkPoints()
        for vertex in mesh.vertices:
            points.InsertNextPoint(*vertex)
        cells = vtkCellArray()
        for indices in mesh.triangles:
            triangle = vtkTriangle()
            for position, vertex_index in enumerate(indices):
                triangle.GetPointIds().SetId(position, vertex_index)
            cells.InsertNextCell(triangle)
        line_cells = vtkCellArray()
        for indices in mesh.lines:
            polyline = vtkPolyLine()
            polyline.GetPointIds().SetNumberOfIds(len(indices))
            for position, vertex_index in enumerate(indices):
                polyline.GetPointIds().SetId(position, vertex_index)
            line_cells.InsertNextCell(polyline)
        point_cells = vtkCellArray()
        for vertex_index in mesh.points:
            vertex = vtkVertex()
            vertex.GetPointIds().SetId(0, vertex_index)
            point_cells.InsertNextCell(vertex)
        polydata = vtkPolyData()
        polydata.SetPoints(points)
        polydata.SetPolys(cells)
        polydata.SetLines(line_cells)
        polydata.SetVerts(point_cells)
        normals = vtkPolyDataNormals()
        normals.SetInputData(polydata)
        normals.SetFeatureAngle(30.0)
        normals.ConsistencyOn()
        normals.AutoOrientNormalsOn()
        normals.SplittingOn()
        mapper = vtkPolyDataMapper()
        mapper.SetInputConnection(normals.GetOutputPort())
        actor = vtkActor()
        actor.SetMapper(mapper)
        display_color = tuple(channel / 255.0 for channel in mesh.color)
        actor.GetProperty().SetColor(*display_color)
        actor.GetProperty().SetLineWidth(1.5)
        actor.GetProperty().SetPointSize(5.0)
        actor.GetProperty().EdgeVisibilityOff()
        self.renderer.AddActor(actor)
        feature_edges = vtkFeatureEdges()
        feature_edges.SetInputData(polydata)
        feature_edges.BoundaryEdgesOn()
        feature_edges.FeatureEdgesOn()
        feature_edges.NonManifoldEdgesOn()
        feature_edges.ManifoldEdgesOff()
        feature_edges.SetFeatureAngle(30.0)
        edge_mapper = vtkPolyDataMapper()
        edge_mapper.SetInputConnection(feature_edges.GetOutputPort())
        edge_actor = vtkActor()
        edge_actor.SetMapper(edge_mapper)
        edge_actor.GetProperty().SetColor(0.08, 0.11, 0.14)
        edge_actor.GetProperty().SetLineWidth(1.2)
        edge_actor.SetVisibility(True)
        self.renderer.AddActor(edge_actor)
        self.actors[mesh.part_uid] = actor
        self.edge_actors[mesh.part_uid] = edge_actor
        self.edge_enabled[mesh.part_uid] = True
        self.actor_uids[id(actor)] = mesh.part_uid
        self.actor_uids[id(edge_actor)] = mesh.part_uid
        self.actor_colors[mesh.part_uid] = display_color

    def replace_weld_meshes(self, meshes: list[MeshData]) -> None:
        """Replace SEAM actors without rebuilding unchanged source geometry."""
        self.remove_meshes(list(self.weld_uids), render=False)
        for mesh in meshes:
            existing = mesh.part_uid in self.actors
            if existing:
                self.remove_meshes([mesh.part_uid], render=False)
            self._add_mesh(mesh)
        self.render()

    def clear_topology_view(self, *, render: bool = True) -> None:
        for actor in self.topology_actors:
            self.renderer.RemoveActor(actor)
        self.topology_actors.clear()
        if self.topology_legend is not None:
            self.renderer.RemoveActor2D(self.topology_legend)
            self.topology_legend = None
        if render:
            self.render()

    def set_topology_view(self, data: TopologyViewData) -> None:
        """Overlay kernel topology using the same classification as export."""
        self.clear_topology_view(render=False)
        for category, (color, width) in TOPOLOGY_LINE_STYLES.items():
            category_lines = [
                line for line in data.polylines if line.category == category
            ]
            if not category_lines:
                continue
            points = vtkPoints()
            cells = vtkCellArray()
            for line in category_lines:
                polyline = vtkPolyLine()
                polyline.GetPointIds().SetNumberOfIds(len(line.points))
                for index, point in enumerate(line.points):
                    point_id = points.InsertNextPoint(*point)
                    polyline.GetPointIds().SetId(index, point_id)
                cells.InsertNextCell(polyline)
            polydata = vtkPolyData()
            polydata.SetPoints(points)
            polydata.SetLines(cells)
            mapper = vtkPolyDataMapper()
            mapper.SetInputData(polydata)
            actor = vtkActor()
            actor.SetMapper(mapper)
            actor.GetProperty().SetColor(*color)
            actor.GetProperty().SetLineWidth(width)
            actor.SetPickable(False)
            self.renderer.AddActor(actor)
            self.topology_actors.append(actor)
        legend = vtkTextActor()
        legend.SetInput(
            "TOPOLOGY  red=1 face  green=2 faces  yellow=3 faces\n"
            "purple=4+ faces  orange=equivalent  magenta=failed"
        )
        legend.SetPosition(12, 12)
        legend.GetTextProperty().SetFontSize(15)
        legend.GetTextProperty().SetColor(0.95, 0.95, 0.95)
        self.renderer.AddActor2D(legend)
        self.topology_legend = legend
        self.render()

    def _pick_at(self, x: int, y: int) -> None:
        uid: str | None = None
        if self.weld_uids:
            seam_picker = vtkCellPicker()
            seam_picker.SetTolerance(0.0005)
            seam_picker.PickFromListOn()
            for weld_uid in self.weld_uids:
                actor = self.actors.get(weld_uid)
                edge_actor = self.edge_actors.get(weld_uid)
                if actor is not None:
                    seam_picker.AddPickList(actor)
                if edge_actor is not None:
                    seam_picker.AddPickList(edge_actor)
            if seam_picker.Pick(x, y, 0, self.renderer):
                uid = self.actor_uids.get(id(seam_picker.GetActor()))
        if uid is None:
            picker = vtkCellPicker()
            picker.SetTolerance(0.0005)
            if picker.Pick(x, y, 0, self.renderer):
                uid = self.actor_uids.get(id(picker.GetActor()))
        if uid is not None:
            self.select(uid)
            self.partPicked.emit(uid)

    def select(self, uid: str | None) -> None:
        if self.selected_uid in self.actors:
            previous = self.actors[self.selected_uid]
            previous.GetProperty().SetColor(*self.actor_colors[self.selected_uid])
            self.edge_actors[self.selected_uid].GetProperty().SetColor(0.08, 0.11, 0.14)
        self.selected_uid = uid
        if uid in self.actors:
            actor = self.actors[uid]
            actor.GetProperty().SetColor(1.0, 0.55, 0.12)
            edge_actor = self.edge_actors.get(uid)
            if edge_actor is not None:
                edge_actor.GetProperty().SetColor(1.0, 0.7, 0.2)
        self.render()

    def set_visible(self, uids: list[str], visible: bool) -> None:
        for uid in uids:
            if uid in self.actors:
                self.actors[uid].SetVisibility(visible)
                self.edge_actors[uid].SetVisibility(visible and self.edge_enabled[uid])
        self.render()

    def remove_meshes(self, uids: list[str], *, render: bool = True) -> None:
        """Remove preview actors without rebuilding unaffected source geometry."""
        for uid in uids:
            actor = self.actors.pop(uid, None)
            edge_actor = self.edge_actors.pop(uid, None)
            if actor is not None:
                self.renderer.RemoveActor(actor)
                self.actor_uids.pop(id(actor), None)
            if edge_actor is not None:
                self.renderer.RemoveActor(edge_actor)
                self.actor_uids.pop(id(edge_actor), None)
            self.edge_enabled.pop(uid, None)
            self.actor_colors.pop(uid, None)
            self.weld_uids.discard(uid)
            if self.selected_uid == uid:
                self.selected_uid = None
        if render:
            self.render()

    def isolate(self, uids: list[str]) -> None:
        selected = set(uids)
        for uid, actor in self.actors.items():
            visible = uid in selected
            actor.SetVisibility(visible)
            self.edge_actors[uid].SetVisibility(visible and self.edge_enabled[uid])
        self.fit_all()

    def show_all(self) -> None:
        for uid, actor in self.actors.items():
            actor.SetVisibility(True)
            self.edge_actors[uid].SetVisibility(self.edge_enabled[uid])
        self.fit_all()

    def set_transparency(self, uids: list[str], opacity: float) -> None:
        for uid in uids:
            if uid in self.actors:
                self.actors[uid].GetProperty().SetOpacity(opacity)
        self.render()

    @staticmethod
    def _apply_actor_style(
        actor: vtkActor, edge_actor: vtkActor, style: ActorStyle
    ) -> None:
        properties = actor.GetProperty()
        if style.representation == "wireframe":
            properties.SetRepresentationToWireframe()
        else:
            properties.SetRepresentationToSurface()
        properties.SetOpacity(style.opacity)
        properties.EdgeVisibilityOff()
        actor.SetPickable(style.opacity > 0.0)
        edge_properties = edge_actor.GetProperty()
        edge_properties.SetOpacity(style.edge_opacity)
        edge_properties.SetColor(0.08, 0.11, 0.14)
        edge_properties.SetLineWidth(style.line_width)
        edge_actor.SetVisibility(style.edges and bool(actor.GetVisibility()))
        edge_actor.SetPickable(style.edges)

    def set_seam_view(
        self,
        mode: SeamViewMode,
        source_uids: list[str],
        weld_uids: list[str],
    ) -> None:
        """Dim or wireframe source geometry while keeping every SEAM face fully rendered."""
        if mode != SeamViewMode.TOPOLOGY:
            self.clear_topology_view(render=False)
        self.weld_uids = set(weld_uids)
        source_style, weld_style = seam_view_styles(mode)
        for uid in source_uids:
            actor = self.actors.get(uid)
            if actor is not None:
                self.edge_enabled[uid] = source_style.edges
                self._apply_actor_style(actor, self.edge_actors[uid], source_style)
        for uid in weld_uids:
            actor = self.actors.get(uid)
            if actor is not None:
                self.edge_enabled[uid] = weld_style.edges
                self._apply_actor_style(actor, self.edge_actors[uid], weld_style)
        self.render()

    def fit_all(self) -> None:
        self.renderer.ResetCamera()
        self.renderer.ResetCameraClippingRange()
        self.render()

    def set_view(self, direction: str) -> None:
        camera = self.renderer.GetActiveCamera()
        focal = camera.GetFocalPoint()
        distance = max(camera.GetDistance(), 1.0)
        vectors = {
            "front": (0, -1, 0),
            "back": (0, 1, 0),
            "left": (-1, 0, 0),
            "right": (1, 0, 0),
            "top": (0, 0, 1),
            "bottom": (0, 0, -1),
            "iso": (1, -1, 1),
        }
        vector = vectors[direction]
        length = sum(value * value for value in vector) ** 0.5
        camera.SetPosition(
            *(focal[i] + distance * vector[i] / length for i in range(3))
        )
        camera.SetViewUp(0, 1, 0 if direction not in {"front", "back"} else 1)
        if direction in {"front", "back"}:
            camera.SetViewUp(0, 0, 1)
        self.renderer.ResetCamera()
        self.render()

    def save_screenshot(self, path: Path) -> None:
        capture = vtkWindowToImageFilter()
        capture.SetInput(self.interactor.GetRenderWindow())
        capture.SetScale(2)
        capture.ReadFrontBufferOff()
        capture.Update()
        writer = vtkPNGWriter()
        writer.SetFileName(str(path))
        writer.SetInputConnection(capture.GetOutputPort())
        writer.Write()

    def render(self) -> None:
        self.interactor.GetRenderWindow().Render()
