from __future__ import annotations

import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFileDialog,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from geoweld_prep.config.schemas import AppConfig
from geoweld_prep.domain.assembly import AssemblyNode
from geoweld_prep.domain.part import PartRecord
from geoweld_prep.domain.weld import (
    WeldCandidate,
    WeldCandidateStatus,
    WeldSurfaceRecord,
    WeldType,
)
from geoweld_prep.geometry.tessellation import MeshData, tessellate
from geoweld_prep.geometry.weld_step_io import WELD_COLORS
from geoweld_prep.services.project_service import ProjectService, ProjectSession
from geoweld_prep.ui.viewer import CadViewer, SeamViewMode
from geoweld_prep.weld_creation.topology_builder import TopologyViewData


class TaskThread(QThread):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, function: Callable[[], Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.function = function

    def run(self) -> None:
        try:
            self.succeeded.emit(self.function())
        except Exception:
            self.failed.emit(traceback.format_exc())


class MainWindow(QMainWindow):
    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self.config = config
        self.service = ProjectService(config)
        self.session: ProjectSession | None = None
        self.task: TaskThread | None = None
        self.items_by_uid: dict[str, QTreeWidgetItem] = {}
        self.seam_view_mode = SeamViewMode.NORMAL
        self.setWindowTitle("GeoWeld Prep — Weld Recognition & Creation")
        self.resize(1500, 900)
        self._build_ui()
        self._build_actions()
        self._set_busy(False)

    def _build_ui(self) -> None:
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Assembly / Part", "Type"])
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.itemSelectionChanged.connect(self._tree_selection_changed)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)

        self.viewer = CadViewer()
        self.viewer.setToolTip(
            "Left click: select | Wheel: zoom | Middle drag: rotate at cursor | "
            "Right drag: pan"
        )
        self.viewer.partPicked.connect(self._viewer_picked)

        self.properties = QTableWidget(0, 2)
        self.properties.setHorizontalHeaderLabels(["Property", "Value"])
        self.properties.horizontalHeader().setStretchLastSection(True)
        self.properties.verticalHeader().hide()
        self.properties.setEditTriggers(QAbstractItemView.NoEditTriggers)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(4, 4, 4, 4)
        left_layout.addWidget(QLabel("Assembly"))
        left_layout.addWidget(self.tree)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(4, 4, 4, 4)
        right_layout.addWidget(QLabel("Part properties"))
        right_layout.addWidget(self.properties)

        horizontal = QSplitter(Qt.Horizontal)
        horizontal.addWidget(left)
        horizontal.addWidget(self.viewer)
        horizontal.addWidget(right)
        horizontal.setSizes([300, 900, 300])

        self.issues = QTextEdit()
        self.issues.setReadOnly(True)
        self.issues.setPlaceholderText("Import warnings and quality issues appear here.")
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.weld_table = QTableWidget(0, 8)
        self.weld_table.setHorizontalHeaderLabels(
            ["UID", "Type", "Part A", "Part B", "Length", "Gap", "Confidence", "Status"]
        )
        self.weld_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.weld_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.weld_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.weld_table.horizontalHeader().setStretchLastSection(True)
        self.weld_table.itemSelectionChanged.connect(self._weld_selection_changed)
        tabs = QTabWidget()
        tabs.addTab(self.weld_table, "Weld candidates")
        tabs.addTab(self.issues, "Issues")
        tabs.addTab(self.log, "Activity")
        vertical = QSplitter(Qt.Vertical)
        vertical.addWidget(horizontal)
        vertical.addWidget(tabs)
        vertical.setSizes([760, 140])
        self.setCentralWidget(vertical)

        status = QStatusBar()
        self.status_label = QLabel("Create or open a project")
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setMaximumWidth(180)
        status.addWidget(self.status_label, 1)
        status.addPermanentWidget(self.progress)
        self.setStatusBar(status)

    def _build_actions(self) -> None:
        toolbar = QToolBar("Main")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)
        self.actions: dict[str, QAction] = {}

        def add(name: str, text: str, slot: Callable[[], None], shortcut: str = "") -> QAction:
            action = QAction(text, self)
            if shortcut:
                action.setShortcut(shortcut)
            action.triggered.connect(slot)
            toolbar.addAction(action)
            self.actions[name] = action
            return action

        add("new", "New Project", self.new_project, "Ctrl+N")
        add("open", "Open Project", self.open_project, "Ctrl+O")
        add("import", "Import STEP", self.import_step, "Ctrl+I")
        add("save", "Save", self.save_project, "Ctrl+S")
        toolbar.addSeparator()
        add("show_all", "Show All", self._show_all)
        add("fit", "Fit All", self.viewer.fit_all, "F")
        view_menu = QMenu("Views", self)
        for key, label in (
            ("iso", "Isometric"), ("front", "Front"), ("back", "Back"),
            ("left", "Left"), ("right", "Right"), ("top", "Top"), ("bottom", "Bottom"),
        ):
            action = view_menu.addAction(label)
            action.triggered.connect(lambda checked=False, view=key: self.viewer.set_view(view))
        view_action = QAction("Views", self)
        view_action.setMenu(view_menu)
        toolbar.addAction(view_action)
        seam_view_menu = QMenu("Seam visualization", self)
        self.seam_view_group = QActionGroup(self)
        self.seam_view_group.setExclusive(True)
        self.seam_view_actions: dict[SeamViewMode, QAction] = {}
        for mode, label in (
            (SeamViewMode.NORMAL, "Normal geometry"),
            (SeamViewMode.TRANSLUCENT, "SEAM + translucent source"),
            (SeamViewMode.WIREFRAME, "SEAM + source wireframe"),
            (SeamViewMode.TOPOLOGY, "Topology diagnostics"),
        ):
            mode_action = seam_view_menu.addAction(label)
            mode_action.setCheckable(True)
            mode_action.setChecked(mode == self.seam_view_mode)
            mode_action.triggered.connect(
                lambda checked=False, selected_mode=mode: self.set_seam_visualization(
                    selected_mode
                )
                if checked
                else None
            )
            self.seam_view_group.addAction(mode_action)
            self.seam_view_actions[mode] = mode_action
        seam_view_action = QAction("Seam View", self)
        seam_view_action.setMenu(seam_view_menu)
        toolbar.addAction(seam_view_action)
        self.actions["seam_view"] = seam_view_action
        add("screenshot", "Screenshot", self.screenshot)
        toolbar.addSeparator()
        add("detect_welds", "Detect Welds", self.detect_welds)
        add("accept_welds", "Accept Selected", self.accept_selected_welds)
        add("accept_all_welds", "Accept All", self.accept_all_welds)
        add("reject_welds", "Reject Selected", self.reject_selected_welds)
        add("modify_weld", "Modify Path", self.modify_selected_weld)
        add("manual_weld", "Add Manual Weld", self.add_manual_weld)
        add("build_welds", "Build Weld Surfaces", self.build_welds)
        add("delete_weld", "Delete Weld", self.delete_selected_welds, "Delete")
        add("export_welds", "Export Complete STEP", self.export_welds, "Ctrl+E")
        toolbar.addSeparator()
        add("exports", "Open Exports", self.open_exports)

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self.progress.setVisible(busy)
        for action in getattr(self, "actions", {}).values():
            action.setEnabled(not busy)
        if message:
            self.status_label.setText(message)
        QApplication.setOverrideCursor(Qt.WaitCursor) if busy else QApplication.restoreOverrideCursor()

    def _run_task(
        self,
        function: Callable[[], Any],
        success: Callable[[Any], None],
        message: str,
    ) -> None:
        if self.task and self.task.isRunning():
            return
        self._set_busy(True, message)
        self.task = TaskThread(function, self)

        def done(result: Any) -> None:
            self._set_busy(False)
            success(result)
            if self.task:
                self.task.deleteLater()
                self.task = None

        def failed(details: str) -> None:
            self._set_busy(False, "Operation failed")
            self.log.append(details)
            QMessageBox.critical(self, "GeoWeld Prep", details.strip().splitlines()[-1])
            if self.task:
                self.task.deleteLater()
                self.task = None

        self.task.succeeded.connect(done)
        self.task.failed.connect(failed)
        self.task.start()

    def new_project(self) -> None:
        parent = QFileDialog.getExistingDirectory(self, "Choose projects folder")
        if not parent:
            return
        name, accepted = QInputDialog.getText(self, "New GeoWeld Prep project", "Project name:")
        if not accepted or not name.strip():
            return
        try:
            self.session = self.service.create(Path(parent) / name.strip(), name.strip())
            self.set_seam_visualization(SeamViewMode.NORMAL, announce=False)
            self._refresh_project()
            self._activity(f"Project created: {self.session.project.root}")
        except Exception as exc:
            QMessageBox.critical(self, "Create project", str(exc))

    def open_project(self) -> None:
        directory = QFileDialog.getExistingDirectory(self, "Open GeoWeld Prep project")
        if not directory:
            return
        try:
            self.session = self.service.open(Path(directory))
            self.set_seam_visualization(SeamViewMode.NORMAL, announce=False)
        except Exception as exc:
            QMessageBox.critical(self, "Open project", str(exc))
            return
        if self.session.project.source_file:
            self._run_task(self._reload_and_mesh, self._geometry_ready, "Reloading project geometry...")
        else:
            self._refresh_project()

    def import_step(self) -> None:
        if self.session is None:
            QMessageBox.information(self, "Import STEP", "Create or open a project first.")
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, "Import STEP", "", "STEP files (*.step *.stp)"
        )
        if not filename:
            return

        def work() -> tuple[object, list[MeshData]]:
            assert self.session is not None
            result = self.service.import_step(self.session, Path(filename))
            return result, self._make_meshes()

        self._run_task(work, self._geometry_ready, "Importing STEP and building preview...")

    def _reload_and_mesh(self) -> tuple[object, list[MeshData]]:
        assert self.session is not None
        result = self.service.reload_geometry(self.session)
        meshes = self._make_meshes()
        if self.session.weld_surfaces:
            self.service.load_weld_surface_shapes(self.session)
            meshes.extend(self._make_weld_meshes())
        return result, meshes

    def _make_meshes(self) -> list[MeshData]:
        assert self.session is not None
        return [
            tessellate(
                part.uid,
                self.session.shape_store.get(part.uid),
                part.color,
                self.config.geometry.linear_deflection,
                self.config.geometry.angular_deflection,
            )
            for part in self.session.parts
        ]

    def _make_weld_meshes(self) -> list[MeshData]:
        assert self.session is not None
        return [
            tessellate(
                surface.uid,
                self.session.weld_shape_store.get(surface.uid),
                WELD_COLORS[surface.weld_type],
                self.config.geometry.linear_deflection,
                self.config.geometry.angular_deflection,
            )
            for surface in self.session.weld_surfaces
            if surface.status == "built"
        ]

    def _geometry_ready(self, payload: tuple[object, list[MeshData]]) -> None:
        _, meshes = payload
        self._refresh_project()
        self.viewer.set_meshes(meshes)
        self._apply_seam_visualization()
        assert self.session is not None
        for part in self.session.parts:
            if not part.visible:
                self.viewer.set_visible([part.uid], False)
        self._activity(f"Geometry ready: {len(meshes)} parts")

    def _refresh_project(self) -> None:
        self.tree.clear()
        self.items_by_uid.clear()
        self.properties.setRowCount(0)
        self.weld_table.setRowCount(0)
        self.issues.clear()
        if self.session is None:
            return

        def add_node(node: AssemblyNode, parent: QTreeWidgetItem | None = None) -> None:
            item = QTreeWidgetItem([node.name, "Part" if node.part_uid else "Assembly"])
            item.setData(0, Qt.UserRole, node.part_uid)
            (parent.addChild(item) if parent else self.tree.addTopLevelItem(item))
            if node.part_uid:
                self.items_by_uid[node.part_uid] = item
            for child in node.children:
                add_node(child, item)

        add_node(self.session.assembly)
        if self.session.weld_surfaces:
            seam_item = QTreeWidgetItem(["SEAM", "Assembly"])
            self.tree.addTopLevelItem(seam_item)
            for surface in self.session.weld_surfaces:
                surface_item = QTreeWidgetItem(
                    [surface.step_name, f"Weld Surface ({surface.status})"]
                )
                surface_item.setData(0, Qt.UserRole, surface.uid)
                seam_item.addChild(surface_item)
                self.items_by_uid[surface.uid] = surface_item
        self.tree.expandToDepth(2)
        issues = list(self.session.project.warnings)
        for part in self.session.parts:
            issues.extend(f"{part.source_name} ({part.uid}): {code}" for code in part.warnings)
        for candidate in self.session.weld_candidates:
            issues.extend(f"{candidate.uid}: {code}" for code in candidate.warning_codes)
        for surface in self.session.weld_surfaces:
            issues.extend(f"{surface.uid}: {code}" for code in surface.warning_codes)
        self.issues.setPlainText("\n".join(issues) if issues else "No import quality warnings.")
        self._refresh_weld_candidates()
        self.status_label.setText(
            f"{self.session.project.name} | {self.session.project.state.value} | "
            f"{len(self.session.parts)} parts | {len(self.session.weld_candidates)} weld candidates | "
            f"{len(self.session.weld_surfaces)} weld surfaces | unit: {self.session.project.unit}"
        )

    def _refresh_weld_candidates(self) -> None:
        if self.session is None:
            return
        parts = {part.uid: part.source_name for part in self.session.parts}
        self.weld_table.setRowCount(len(self.session.weld_candidates))
        for row, candidate in enumerate(self.session.weld_candidates):
            values = [
                candidate.uid,
                candidate.weld_type.value,
                parts.get(candidate.part_a_uid, candidate.part_a_uid),
                parts.get(candidate.part_b_uid, candidate.part_b_uid),
                f"{float(candidate.evidence.get('path_length', 0.0)):.4g}",
                f"{float(candidate.evidence.get('minimum_gap', 0.0)):.4g}",
                f"{candidate.confidence:.1%}",
                candidate.status.value,
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setData(Qt.UserRole, candidate.uid)
                self.weld_table.setItem(row, column, item)
        self.weld_table.resizeColumnsToContents()

    def _selected_candidate_uids(self) -> list[str]:
        return list(
            dict.fromkeys(
                item.data(Qt.UserRole)
                for item in self.weld_table.selectedItems()
                if item.data(Qt.UserRole)
            )
        )

    def _weld_selection_changed(self) -> None:
        if self.session is None:
            return
        selected = self._selected_candidate_uids()
        if not selected:
            return
        candidate = next(
            item for item in self.session.weld_candidates if item.uid == selected[-1]
        )
        self.tree.clearSelection()
        for part_uid in (candidate.part_a_uid, candidate.part_b_uid):
            item = self.items_by_uid.get(part_uid)
            if item:
                item.setSelected(True)
        self.viewer.select(candidate.part_a_uid)

    def _selected_uids(self) -> list[str]:
        return [
            uid for item in self.tree.selectedItems()
            if (uid := item.data(0, Qt.UserRole)) is not None
        ]

    def _tree_selection_changed(self) -> None:
        uids = self._selected_uids()
        uid = uids[-1] if uids else None
        self.viewer.select(uid)
        if uid and self.session:
            part = next((part for part in self.session.parts if part.uid == uid), None)
            if part:
                self._show_properties(part)
                return
            surface = next(
                (surface for surface in self.session.weld_surfaces if surface.uid == uid),
                None,
            )
            if surface:
                self._show_weld_properties(surface)

    def _viewer_picked(self, uid: str) -> None:
        item = self.items_by_uid.get(uid)
        if item:
            self.tree.clearSelection()
            item.setSelected(True)
            if item.parent() is not None:
                item.parent().setExpanded(True)
            self.tree.scrollToItem(item)

    def _show_properties(self, part: PartRecord) -> None:
        values = [
            ("UID", part.uid), ("Name", part.source_name), ("Assembly path", part.assembly_path),
            ("Shape type", part.shape_type), ("Volume", f"{part.volume:.6g} mm³"),
            ("Area", f"{part.area:.6g} mm²"),
            ("Centroid", ", ".join(f"{value:.4g}" for value in part.centroid)),
            ("Bounding box", ", ".join(f"{value:.4g}" for value in part.bbox)),
            ("Faces", str(part.face_count)), ("Edges", str(part.edge_count)),
            ("Fingerprint", part.geometry_fingerprint), ("Visible", str(part.visible)),
        ]
        self.properties.setRowCount(len(values))
        for row, (name, value) in enumerate(values):
            self.properties.setItem(row, 0, QTableWidgetItem(name))
            self.properties.setItem(row, 1, QTableWidgetItem(value))

    def _show_weld_properties(self, surface: WeldSurfaceRecord) -> None:
        values = [
            ("UID", surface.uid),
            ("STEP name", surface.step_name),
            ("Candidate", surface.candidate_uid),
            ("Weld type", surface.weld_type.value),
            ("Status", surface.status),
            ("Valid", str(surface.valid)),
            ("Area", f"{surface.area:.6g} mm²"),
            ("Minimum edge", f"{surface.min_edge_length:.6g} mm"),
            ("Warnings", ", ".join(surface.warning_codes) or "None"),
        ]
        self.properties.setRowCount(len(values))
        for row, (name, value) in enumerate(values):
            self.properties.setItem(row, 0, QTableWidgetItem(name))
            self.properties.setItem(row, 1, QTableWidgetItem(value))

    def _tree_menu(self, position: object) -> None:
        uids = self._selected_uids()
        if not uids:
            return
        menu = QMenu(self)
        menu.addAction("Show", lambda: self._set_visibility(uids, True))
        menu.addAction("Hide", lambda: self._set_visibility(uids, False))
        menu.addAction("Isolate", lambda: self.viewer.isolate(uids))
        menu.addSeparator()
        menu.addAction("Opaque", lambda: self.viewer.set_transparency(uids, 1.0))
        menu.addAction("50% transparent", lambda: self.viewer.set_transparency(uids, 0.5))
        surface_uids = (
            {surface.uid for surface in self.session.weld_surfaces}
            if self.session
            else set()
        )
        selected_surfaces = [uid for uid in uids if uid in surface_uids]
        if selected_surfaces:
            menu.addSeparator()
            menu.addAction(
                "Delete weld",
                lambda: self.delete_selected_welds(selected_surfaces),
            )
        menu.exec(self.tree.viewport().mapToGlobal(position))

    def _set_visibility(self, uids: list[str], visible: bool) -> None:
        if self.session:
            self.service.set_visibility(self.session, uids, visible)
            self.viewer.set_visible(uids, visible)

    def _show_all(self) -> None:
        if self.session:
            uids = [part.uid for part in self.session.parts]
            self.service.set_visibility(self.session, uids, True)
            self.viewer.show_all()
            self._apply_seam_visualization()

    def set_seam_visualization(
        self, mode: SeamViewMode, *, announce: bool = True
    ) -> None:
        if mode == SeamViewMode.TOPOLOGY:
            if self.session is None or not self.session.weld_surfaces:
                QMessageBox.information(
                    self,
                    "Topology View",
                    "Build weld surfaces before opening topology diagnostics.",
                )
                return
            self.seam_view_mode = mode
            action = getattr(self, "seam_view_actions", {}).get(mode)
            if action is not None and not action.isChecked():
                action.setChecked(True)

            def done(data: TopologyViewData) -> None:
                self.viewer.set_topology_view(data)
                self._apply_seam_visualization()
                self._activity(
                    "Topology: "
                    f"{data.features.shared_rail_edge_count} shared, "
                    f"{data.features.equivalent_rail_edge_count - data.features.shared_rail_edge_count} "
                    "equivalent, "
                    f"{data.features.rail_edge_count - data.features.equivalent_rail_edge_count} failed; "
                    f"source deviation {max(data.source_features.max_forward_error, data.source_features.max_reverse_error):.3g} mm"
                )

            assert self.session is not None
            self._run_task(
                lambda: self.service.build_topology_view(self.session),
                done,
                "Building topology diagnostics...",
            )
            return
        self.seam_view_mode = mode
        action = getattr(self, "seam_view_actions", {}).get(mode)
        if action is not None and not action.isChecked():
            action.setChecked(True)
        self._apply_seam_visualization()
        if announce:
            labels = {
                SeamViewMode.NORMAL: "normal geometry",
                SeamViewMode.TRANSLUCENT: "SEAM focus with translucent source geometry",
                SeamViewMode.WIREFRAME: "SEAM focus with source wireframe",
                SeamViewMode.TOPOLOGY: "topology diagnostics",
            }
            self._activity(f"Visualization: {labels[mode]}")

    def _apply_seam_visualization(self) -> None:
        if self.session is None:
            return
        self.viewer.set_seam_view(
            self.seam_view_mode,
            [part.uid for part in self.session.parts],
            [
                surface.uid
                for surface in self.session.weld_surfaces
                if surface.status == "built"
            ],
        )

    def detect_welds(self) -> None:
        if self.session is None or not self.session.parts:
            QMessageBox.information(self, "Detect welds", "Import a STEP assembly first.")
            return

        def work() -> tuple[list[WeldCandidate], list[WeldSurfaceRecord], list[MeshData]]:
            assert self.session is not None
            candidates, surfaces = self.service.detect_and_build_welds(self.session)
            meshes = self._make_meshes() + self._make_weld_meshes()
            return candidates, surfaces, meshes

        def done(
            payload: tuple[list[WeldCandidate], list[WeldSurfaceRecord], list[MeshData]]
        ) -> None:
            candidates, surfaces, meshes = payload
            built_count = sum(surface.status == "built" for surface in surfaces)
            failed_count = len(surfaces) - built_count
            self._refresh_project()
            self.viewer.set_meshes(meshes)
            if built_count:
                self.set_seam_visualization(SeamViewMode.TRANSLUCENT, announce=False)
            else:
                self.set_seam_visualization(SeamViewMode.NORMAL, announce=False)
            self._activity(
                f"Detected {len(candidates)} candidates; built {built_count} SEAM components; "
                f"failed {failed_count}"
            )

        self._run_task(
            work,
            done,
            "Detecting and building all T, butt and lap welds...",
        )

    def delete_selected_welds(self, surface_uids: list[str] | None = None) -> None:
        if self.session is None:
            return
        known_surfaces = {surface.uid for surface in self.session.weld_surfaces}
        selected = surface_uids or [
            uid for uid in self._selected_uids() if uid in known_surfaces
        ]
        if not selected:
            QMessageBox.information(
                self,
                "Delete weld",
                "Select one or more weld components under SEAM first.",
            )
            return
        try:
            removed = self.service.delete_weld_surfaces(self.session, selected)
        except Exception as exc:
            QMessageBox.critical(self, "Delete weld", str(exc))
            return
        removed_uids = [surface.uid for surface in removed]
        self.viewer.remove_meshes(removed_uids)
        self._refresh_project()
        if self.session.weld_surfaces:
            self._apply_seam_visualization()
        else:
            self.set_seam_visualization(SeamViewMode.NORMAL, announce=False)
        self._activity(f"Deleted {len(removed)} SEAM components")

    def _review_welds(self, candidate_uids: list[str], status: WeldCandidateStatus) -> None:
        if self.session is None or not candidate_uids:
            QMessageBox.information(self, "Weld review", "Select at least one weld candidate.")
            return
        for candidate_uid in candidate_uids:
            self.service.review_weld_candidate(self.session, candidate_uid, status)
        self._refresh_project()
        self._activity(f"Marked {len(candidate_uids)} weld candidates as {status.value}")

    def accept_selected_welds(self) -> None:
        self._review_welds(
            self._selected_candidate_uids(), WeldCandidateStatus.ACCEPTED
        )

    def accept_all_welds(self) -> None:
        if self.session is None:
            return
        self._review_welds(
            [
                candidate.uid
                for candidate in self.session.weld_candidates
                if candidate.status
                not in {WeldCandidateStatus.REJECTED, WeldCandidateStatus.BUILT}
            ],
            WeldCandidateStatus.ACCEPTED,
        )

    def reject_selected_welds(self) -> None:
        self._review_welds(
            self._selected_candidate_uids(), WeldCandidateStatus.REJECTED
        )

    @staticmethod
    def _parse_path(text: str) -> list[tuple[float, float, float]]:
        try:
            points = [
                tuple(float(value.strip()) for value in point.split(","))
                for point in text.split(";")
            ]
        except ValueError as exc:
            raise ValueError("Use x,y,z;x,y,z for the weld path.") from exc
        if len(points) != 2 or any(len(point) != 3 for point in points):
            raise ValueError("Use x,y,z;x,y,z for the weld path.")
        return [tuple(point) for point in points]  # type: ignore[list-item]

    def modify_selected_weld(self) -> None:
        if self.session is None:
            return
        selected = self._selected_candidate_uids()
        if len(selected) != 1:
            QMessageBox.information(self, "Modify weld", "Select exactly one weld candidate.")
            return
        candidate = next(item for item in self.session.weld_candidates if item.uid == selected[0])
        current = ";".join(",".join(f"{value:.6g}" for value in point) for point in candidate.path_points)
        text, accepted = QInputDialog.getText(
            self, "Modify weld path", "Path endpoints (x,y,z;x,y,z):", text=current
        )
        if not accepted:
            return
        width, accepted = QInputDialog.getDouble(
            self, "Modify weld width", "Weld width (mm):", candidate.weld_width, 0.01, 1000.0, 3
        )
        if not accepted:
            return
        try:
            path = self._parse_path(text)
            self.service.review_weld_candidate(
                self.session,
                candidate.uid,
                WeldCandidateStatus.MODIFIED,
                path_points=path,
                weld_width=width,
            )
        except Exception as exc:
            QMessageBox.critical(self, "Modify weld", str(exc))
            return
        self._refresh_project()
        self._activity(f"Modified weld candidate {candidate.uid}")

    def add_manual_weld(self) -> None:
        if self.session is None:
            return
        part_uids = self._selected_uids()
        if len(part_uids) != 2:
            QMessageBox.information(
                self, "Add manual weld", "Select exactly two parts in the assembly tree first."
            )
            return
        weld_type_text, accepted = QInputDialog.getItem(
            self, "Add manual weld", "Weld type:", ["tee", "butt", "lap"], 0, False
        )
        if not accepted:
            return
        text, accepted = QInputDialog.getText(
            self, "Add manual weld", "Path endpoints (x,y,z;x,y,z):"
        )
        if not accepted:
            return
        width, accepted = QInputDialog.getDouble(
            self, "Add manual weld", "Weld width (mm):", 4.0, 0.01, 1000.0, 3
        )
        if not accepted:
            return
        try:
            candidate = self.service.add_manual_weld_candidate(
                self.session,
                WeldType(weld_type_text),
                part_uids[0],
                part_uids[1],
                self._parse_path(text),
                weld_width=width,
            )
        except Exception as exc:
            QMessageBox.critical(self, "Add manual weld", str(exc))
            return
        self._refresh_project()
        self._activity(f"Added manual weld candidate {candidate.uid}")

    def build_welds(self) -> None:
        if self.session is None:
            return

        def work() -> tuple[object, list[MeshData]]:
            surfaces = self.service.build_weld_surfaces(self.session)
            return surfaces, self._make_meshes() + self._make_weld_meshes()

        def done(payload: tuple[object, list[MeshData]]) -> None:
            surfaces, meshes = payload
            assert isinstance(surfaces, list)
            self._refresh_project()
            self.viewer.set_meshes(meshes)
            self.set_seam_visualization(SeamViewMode.TRANSLUCENT, announce=False)
            self._activity(f"Built {len(surfaces)} weld surface records")

        self._run_task(work, done, "Building and checking weld surfaces...")

    def export_welds(self) -> None:
        if self.session is None:
            return

        def done(path: Path) -> None:
            self._refresh_project()
            self._activity(f"Exported complete STEP: {path.name}")
            QMessageBox.information(
                self,
                "Complete STEP export",
                f"Source model and SEAM were exported together:\n\n{path}",
            )

        self._run_task(
            lambda: self.service.export_welds(self.session),
            done,
            "Writing complete source + SEAM STEP...",
        )

    def save_project(self) -> None:
        if self.session:
            self.service.save(self.session)
            self._activity("Project saved")

    def export_model(self) -> None:
        if not self.session:
            return

        def work() -> tuple[Path, Path]:
            assert self.session is not None
            return self.service.export(self.session)

        def done(paths: tuple[Path, Path]) -> None:
            self._refresh_project()
            self._activity(f"Exported: {paths[0].name}, {paths[1].name}")
            QMessageBox.information(self, "Export complete", f"STEP:\n{paths[0]}\n\nManifest:\n{paths[1]}")

        self._run_task(work, done, "Writing STEP and Manifest...")

    def screenshot(self) -> None:
        if not self.session:
            return
        filename, _ = QFileDialog.getSaveFileName(
            self, "Save screenshot", str(self.session.project.path / "exports" / "preview.png"), "PNG (*.png)"
        )
        if filename:
            self.viewer.save_screenshot(Path(filename))
            self._activity(f"Screenshot saved: {filename}")

    def open_exports(self) -> None:
        if self.session:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.session.project.path / "exports")))

    def _activity(self, message: str) -> None:
        self.log.append(message)
        self.statusBar().showMessage(message, 5000)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.task and self.task.isRunning():
            QMessageBox.warning(self, "GeoWeld Prep", "A geometry task is still running.")
            event.ignore()
            return
        if self.session:
            self.service.save(self.session)
        event.accept()
