from __future__ import annotations

import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings, QSize, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QStatusBar,
    QStyle,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QToolBar,
    QToolButton,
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
        self.settings = QSettings("GeoWeld", "GeoWeld Prep")
        self.setWindowTitle("GeoWeld Prep — Weld Recognition & Creation")
        self.resize(1500, 900)
        self._build_ui()
        self._build_actions()
        self._apply_engineering_style()
        self._update_workflow_state()
        geometry = self.settings.value("mainWindow/geometry")
        state = self.settings.value("mainWindow/state")
        if geometry:
            self.restoreGeometry(geometry)
        if state:
            self.restoreState(state)
        self._set_busy(False)

    def _build_ui(self) -> None:
        self.setDockOptions(
            QMainWindow.AllowNestedDocks
            | QMainWindow.AllowTabbedDocks
            | QMainWindow.AnimatedDocks
        )
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Assembly / Part", "Type"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.itemSelectionChanged.connect(self._tree_selection_changed)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)

        self.tree_search = QLineEdit()
        self.tree_search.setPlaceholderText("Filter model browser  (Ctrl+F)")
        self.tree_search.setClearButtonEnabled(True)
        self.tree_search.textChanged.connect(self._filter_tree)

        self.viewer = CadViewer()
        self.viewer.setObjectName("cadViewer")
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
        self.properties.setAlternatingRowColors(True)
        self.properties.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)

        browser = QWidget()
        browser_layout = QVBoxLayout(browser)
        browser_layout.setContentsMargins(6, 6, 6, 6)
        browser_layout.setSpacing(6)
        browser_layout.addWidget(self.tree_search)
        browser_layout.addWidget(self.tree)
        self.browser_dock = QDockWidget("MODEL BROWSER", self)
        self.browser_dock.setObjectName("modelBrowserDock")
        self.browser_dock.setWidget(browser)
        self.browser_dock.setMinimumWidth(260)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.browser_dock)

        self.properties_dock = QDockWidget("PROPERTIES", self)
        self.properties_dock.setObjectName("propertiesDock")
        self.properties_dock.setWidget(self.properties)
        self.properties_dock.setMinimumWidth(280)
        self.addDockWidget(Qt.RightDockWidgetArea, self.properties_dock)

        self.workflow_bar = QFrame()
        self.workflow_bar.setObjectName("workflowBar")
        workflow_layout = QHBoxLayout(self.workflow_bar)
        workflow_layout.setContentsMargins(12, 7, 12, 7)
        workflow_layout.setSpacing(6)
        self.project_badge = QLabel("NO PROJECT")
        self.project_badge.setObjectName("projectBadge")
        workflow_layout.addWidget(self.project_badge)
        workflow_layout.addStretch(1)
        self.workflow_steps: list[QLabel] = []
        for index, label in enumerate(
            ("1  Project", "2  Import", "3  Recognize", "4  Review", "5  Export")
        ):
            step = QLabel(label)
            step.setProperty("workflowState", "pending")
            self.workflow_steps.append(step)
            workflow_layout.addWidget(step)
            if index < 4:
                separator = QLabel("›")
                separator.setObjectName("workflowSeparator")
                workflow_layout.addWidget(separator)

        center = QWidget()
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(0)
        center_layout.addWidget(self.workflow_bar)
        center_layout.addWidget(self.viewer, 1)
        self.viewer_hint = QLabel(
            "  LMB Select    •    MMB Rotate at cursor    •    RMB Pan    •    Wheel Zoom"
        )
        self.viewer_hint.setObjectName("viewerHint")
        center_layout.addWidget(self.viewer_hint)
        self.setCentralWidget(center)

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
        self.weld_table.setAlternatingRowColors(True)
        self.weld_table.setSortingEnabled(True)
        self.weld_table.horizontalHeader().setStretchLastSection(True)
        self.weld_table.itemSelectionChanged.connect(self._weld_selection_changed)
        self.weld_table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.weld_table.customContextMenuRequested.connect(self._weld_table_menu)
        self.weld_table.doubleClicked.connect(lambda _index: self.modify_selected_weld())

        candidate_page = QWidget()
        self.candidate_layout = QVBoxLayout(candidate_page)
        self.candidate_layout.setContentsMargins(6, 6, 6, 6)
        self.candidate_layout.setSpacing(5)
        candidate_controls = QHBoxLayout()
        self.candidate_filter = QComboBox()
        self.candidate_filter.addItem("All candidates", "all")
        for text, value in (
            ("Pending", "detected"),
            ("Accepted", "accepted"),
            ("Modified", "modified"),
            ("Rejected", "rejected"),
            ("Built", "built"),
            ("Failed", "failed"),
        ):
            self.candidate_filter.addItem(text, value)
        self.candidate_filter.currentIndexChanged.connect(self._filter_weld_table)
        self.candidate_summary = QLabel("0 candidates")
        candidate_controls.addWidget(QLabel("Status:"))
        candidate_controls.addWidget(self.candidate_filter)
        candidate_controls.addSpacing(12)
        candidate_controls.addWidget(self.candidate_summary)
        candidate_controls.addStretch(1)
        self.candidate_layout.addLayout(candidate_controls)
        self.candidate_layout.addWidget(self.weld_table)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(candidate_page, "Weld Candidates")
        self.tabs.addTab(self.issues, "Issues")
        self.tabs.addTab(self.log, "Activity Log")
        self.output_dock = QDockWidget("ENGINEERING DATA", self)
        self.output_dock.setObjectName("engineeringDataDock")
        self.output_dock.setWidget(self.tabs)
        self.output_dock.setMinimumHeight(180)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.output_dock)

        status = QStatusBar()
        self.status_label = QLabel("Create or open a project")
        self.selection_label = QLabel("Selection: 0")
        self.selection_label.setMinimumWidth(100)
        self.unit_label = QLabel("Unit: mm")
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setMaximumWidth(180)
        status.addWidget(self.status_label, 1)
        status.addPermanentWidget(self.selection_label)
        status.addPermanentWidget(self.unit_label)
        status.addPermanentWidget(self.progress)
        self.setStatusBar(status)

    def _build_actions(self) -> None:
        self.actions: dict[str, QAction] = {}

        def add(
            name: str,
            text: str,
            slot: Callable[[], None],
            shortcut: str = "",
            icon: QStyle.StandardPixmap | None = None,
            tooltip: str = "",
        ) -> QAction:
            action = QAction(
                self.style().standardIcon(icon) if icon is not None else text,
                text if icon is not None else self,
                self,
            ) if icon is not None else QAction(text, self)
            if shortcut:
                action.setShortcut(QKeySequence(shortcut))
            action.setToolTip(tooltip or text)
            action.setStatusTip(tooltip or text)
            action.triggered.connect(slot)
            self.actions[name] = action
            return action

        add("new", "New Project", self.new_project, "Ctrl+N", QStyle.SP_FileIcon)
        add("open", "Open Project", self.open_project, "Ctrl+O", QStyle.SP_DialogOpenButton)
        add("import", "Import STEP", self.import_step, "Ctrl+I", QStyle.SP_ArrowDown)
        add("save", "Save Project", self.save_project, "Ctrl+S", QStyle.SP_DialogSaveButton)
        add("show_all", "Show All", self._show_all, "Shift+H", QStyle.SP_DialogResetButton)
        add("hide_selected", "Hide Selected", self._hide_selected, "H", QStyle.SP_TitleBarShadeButton)
        add("isolate_selected", "Isolate Selected", self._isolate_selected, "I", QStyle.SP_TitleBarMaxButton)
        add("fit", "Fit All", self.viewer.fit_all, "F", QStyle.SP_DesktopIcon)
        view_menu = QMenu("Views", self)
        for key, label in (
            ("iso", "Isometric"), ("front", "Front"), ("back", "Back"),
            ("left", "Left"), ("right", "Right"), ("top", "Top"), ("bottom", "Bottom"),
        ):
            action = view_menu.addAction(label)
            action.triggered.connect(lambda checked=False, view=key: self.viewer.set_view(view))
        view_action = QAction(self.style().standardIcon(QStyle.SP_TitleBarNormalButton), "Views", self)
        view_action.setMenu(view_menu)
        self.actions["views"] = view_action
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
        seam_view_action = QAction(
            self.style().standardIcon(QStyle.SP_FileDialogDetailedView), "Seam View", self
        )
        seam_view_action.setMenu(seam_view_menu)
        self.actions["seam_view"] = seam_view_action
        add("screenshot", "Screenshot", self.screenshot, "Ctrl+Shift+S", QStyle.SP_DialogSaveButton)
        add(
            "detect_welds",
            "Recognize & Build",
            self.detect_welds,
            "Ctrl+R",
            QStyle.SP_MediaPlay,
            "Recognize candidates, accept them and build weld surfaces",
        )
        add("accept_welds", "Accept Selected", self.accept_selected_welds, "A", QStyle.SP_DialogApplyButton)
        add("accept_all_welds", "Accept All", self.accept_all_welds, "Ctrl+A")
        add("reject_welds", "Reject Selected", self.reject_selected_welds, "X", QStyle.SP_DialogCancelButton)
        add("modify_weld", "Edit Path", self.modify_selected_weld, "E", QStyle.SP_FileDialogContentsView)
        add("manual_weld", "Manual Weld", self.add_manual_weld, "Ctrl+M", QStyle.SP_FileDialogNewFolder)
        add("build_welds", "Build Accepted", self.build_welds, "Ctrl+B", QStyle.SP_ArrowForward)
        add("delete_weld", "Delete Weld", self.delete_selected_welds, "Delete", QStyle.SP_TrashIcon)
        add(
            "export_welds",
            "Export Complete STEP",
            self.export_welds,
            "Ctrl+E",
            QStyle.SP_DialogSaveButton,
        )
        add("exports", "Open Export Folder", self.open_exports, "", QStyle.SP_DirOpenIcon)

        file_menu = self.menuBar().addMenu("&File")
        for name in ("new", "open", "import", "save"):
            file_menu.addAction(self.actions[name])
        file_menu.addSeparator()
        file_menu.addAction(self.actions["export_welds"])
        file_menu.addAction(self.actions["exports"])
        file_menu.addSeparator()
        file_menu.addAction("Exit", self.close, QKeySequence.Quit)

        view_menu_bar = self.menuBar().addMenu("&View")
        for action in (
            self.actions["show_all"], self.actions["hide_selected"],
            self.actions["isolate_selected"], self.actions["fit"], view_action, seam_view_action,
        ):
            view_menu_bar.addAction(action)
        view_menu_bar.addSeparator()
        for dock in (self.browser_dock, self.properties_dock, self.output_dock):
            view_menu_bar.addAction(dock.toggleViewAction())
        view_menu_bar.addSeparator()
        view_menu_bar.addAction(self.actions["screenshot"])

        weld_menu = self.menuBar().addMenu("&Weld")
        for name in (
            "detect_welds", "manual_weld", "accept_welds", "accept_all_welds",
            "reject_welds", "modify_weld", "build_welds", "delete_weld",
        ):
            weld_menu.addAction(self.actions[name])

        project_toolbar = QToolBar("Project", self)
        project_toolbar.setObjectName("projectToolbar")
        project_toolbar.setIconSize(QSize(18, 18))
        project_toolbar.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        for name in ("new", "open", "import", "save"):
            project_toolbar.addAction(self.actions[name])
        self.addToolBar(project_toolbar)

        view_toolbar = QToolBar("View", self)
        view_toolbar.setObjectName("viewToolbar")
        view_toolbar.setIconSize(QSize(18, 18))
        for action in (
            self.actions["show_all"], self.actions["hide_selected"],
            self.actions["isolate_selected"], self.actions["fit"], view_action, seam_view_action,
        ):
            view_toolbar.addAction(action)
        self.addToolBar(view_toolbar)

        workflow_toolbar = QToolBar("Workflow", self)
        workflow_toolbar.setObjectName("workflowToolbar")
        workflow_toolbar.setIconSize(QSize(18, 18))
        workflow_toolbar.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        for name in ("detect_welds", "manual_weld", "export_welds"):
            workflow_toolbar.addAction(self.actions[name])
        self.addToolBar(workflow_toolbar)

        review_bar = QHBoxLayout()
        for name in ("accept_welds", "reject_welds", "modify_weld", "build_welds"):
            button = QToolButton()
            button.setDefaultAction(self.actions[name])
            button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            review_bar.addWidget(button)
        review_bar.addStretch(1)
        self.candidate_layout.insertLayout(1, review_bar)

        focus_search = QAction(self)
        focus_search.setShortcut(QKeySequence.Find)
        focus_search.triggered.connect(self._focus_tree_search)
        self.addAction(focus_search)
        self._update_action_states()

    def _apply_engineering_style(self) -> None:
        self.setStyleSheet(
            """
            QMainWindow, QDockWidget, QMenuBar, QMenu, QStatusBar {
                background: #202832; color: #dbe4ee;
            }
            QMenuBar { border-bottom: 1px solid #3b4654; }
            QMenuBar::item:selected, QMenu::item:selected { background: #176b92; }
            QToolBar { background: #293440; border: 0; border-bottom: 1px solid #3c4856; spacing: 3px; padding: 3px; }
            QToolButton { color: #e6edf4; padding: 5px 7px; border: 1px solid transparent; border-radius: 2px; }
            QToolButton:hover { background: #354554; border-color: #4c5d6d; }
            QToolButton:pressed { background: #176b92; }
            QToolButton:disabled { color: #71808e; }
            QDockWidget::title { background: #27313c; padding: 6px; border-bottom: 1px solid #3b4654; font-weight: 600; }
            QTreeWidget, QTableWidget, QTextEdit, QLineEdit, QComboBox {
                background: #172029; alternate-background-color: #1c2731;
                color: #d9e3ec; border: 1px solid #3a4653; selection-background-color: #176b92;
                selection-color: white;
            }
            QLineEdit, QComboBox { min-height: 25px; padding: 2px 6px; }
            QHeaderView::section { background: #2b3743; color: #dce6ef; border: 0; border-right: 1px solid #465361; padding: 5px; }
            QTabWidget::pane { border: 1px solid #3a4653; }
            QTabBar::tab { background: #26313c; color: #b9c6d2; padding: 7px 14px; border-right: 1px solid #3b4654; }
            QTabBar::tab:selected { background: #176b92; color: white; }
            QPushButton { background: #2e3b47; color: #e4edf4; border: 1px solid #4a5968; padding: 5px 10px; }
            QPushButton:hover { background: #3a4b5a; }
            QPushButton:disabled { color: #70808e; background: #26313a; }
            QStatusBar { border-top: 1px solid #3b4654; }
            QStatusBar QLabel { padding: 0 8px; }
            QProgressBar { border: 1px solid #4a5968; background: #172029; height: 12px; }
            QProgressBar::chunk { background: #1c91c0; }
            #workflowBar { background: #1c252e; border-bottom: 1px solid #3a4653; }
            #viewerHint { background: #18212a; color: #8fa1b1; border-top: 1px solid #33404c; padding: 4px; }
            #projectBadge { background: #0f668d; color: white; padding: 4px 9px; border-radius: 2px; font-weight: 600; }
            #workflowSeparator { color: #687887; padding: 0 2px; }
            QLabel[workflowState="pending"] { color: #748391; padding: 4px 8px; }
            QLabel[workflowState="done"] { color: #91d6a3; padding: 4px 8px; }
            QLabel[workflowState="active"] { color: white; background: #176b92; padding: 4px 8px; border-radius: 2px; font-weight: 600; }
            """
        )

    def _focus_tree_search(self) -> None:
        self.browser_dock.show()
        self.tree_search.setFocus()
        self.tree_search.selectAll()

    def _filter_tree(self, text: str) -> None:
        needle = text.strip().casefold()

        def apply(item: QTreeWidgetItem) -> bool:
            child_match = any(apply(item.child(index)) for index in range(item.childCount()))
            own_match = not needle or any(
                needle in item.text(column).casefold() for column in range(item.columnCount())
            )
            visible = own_match or child_match
            item.setHidden(not visible)
            if needle and child_match:
                item.setExpanded(True)
            return visible

        for index in range(self.tree.topLevelItemCount()):
            apply(self.tree.topLevelItem(index))

    def _filter_weld_table(self) -> None:
        status = self.candidate_filter.currentData()
        visible = 0
        for row in range(self.weld_table.rowCount()):
            item = self.weld_table.item(row, 7)
            matches = status == "all" or (item is not None and item.text().casefold() == status)
            self.weld_table.setRowHidden(row, not matches)
            visible += matches
        total = self.weld_table.rowCount()
        self.candidate_summary.setText(
            f"{visible} shown / {total} total" if visible != total else f"{total} candidates"
        )

    def _weld_table_menu(self, position: object) -> None:
        if not self._selected_candidate_uids():
            return
        menu = QMenu(self)
        for name in ("accept_welds", "reject_welds", "modify_weld"):
            menu.addAction(self.actions[name])
        menu.addSeparator()
        menu.addAction(self.actions["build_welds"])
        menu.exec(self.weld_table.viewport().mapToGlobal(position))

    def _update_workflow_state(self) -> None:
        if self.session is None:
            active = 0
            completed = -1
            self.project_badge.setText("NO PROJECT")
        else:
            state = self.session.project.state.value
            self.project_badge.setText(self.session.project.name.upper())
            if state == "CREATED":
                active, completed = 1, 0
            elif state == "IMPORTED":
                active, completed = 2, 1
            elif state in {"WELD_DETECTION", "WELD_REVIEW"}:
                active, completed = 3, 2
            elif state in {"WELD_CREATION", "EXPORT_VALIDATION"}:
                active, completed = 4, 3
            elif state == "EXPORTED":
                active, completed = 4, 4
            else:
                active, completed = 2, 1
        for index, step in enumerate(self.workflow_steps):
            value = "done" if index <= completed else "active" if index == active else "pending"
            step.setProperty("workflowState", value)
            step.style().unpolish(step)
            step.style().polish(step)

    def _update_action_states(self) -> None:
        if not hasattr(self, "actions"):
            return
        busy = bool(self.task and self.task.isRunning())
        has_session = self.session is not None
        parts = self.session.parts if self.session else []
        candidates = self.session.weld_candidates if self.session else []
        surfaces = self.session.weld_surfaces if self.session else []
        selected_candidates = self._selected_candidate_uids()
        selected_uids = self._selected_uids()
        surface_uids = {surface.uid for surface in surfaces}
        selected_surfaces = surface_uids.intersection(selected_uids)
        accepted = any(
            candidate.status in {WeldCandidateStatus.ACCEPTED, WeldCandidateStatus.MODIFIED}
            for candidate in candidates
        )
        rules = {
            "new": True,
            "open": True,
            "import": has_session,
            "save": has_session,
            "show_all": bool(parts),
            "hide_selected": bool(selected_uids),
            "isolate_selected": bool(selected_uids),
            "fit": bool(parts),
            "views": bool(parts),
            "seam_view": bool(parts),
            "screenshot": bool(parts),
            "detect_welds": bool(parts),
            "accept_welds": bool(selected_candidates),
            "accept_all_welds": bool(candidates),
            "reject_welds": bool(selected_candidates),
            "modify_weld": len(selected_candidates) == 1,
            "manual_weld": len([uid for uid in selected_uids if uid not in surface_uids]) == 2,
            "build_welds": accepted,
            "delete_weld": bool(selected_surfaces),
            "export_welds": any(surface.status == "built" for surface in surfaces),
            "exports": has_session,
        }
        for name, action in self.actions.items():
            action.setEnabled(not busy and rules.get(name, True))

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self.progress.setVisible(busy)
        if busy:
            for action in getattr(self, "actions", {}).values():
                action.setEnabled(False)
        else:
            self._update_action_states()
        if message:
            self.status_label.setText(message)
        if busy:
            QApplication.setOverrideCursor(Qt.WaitCursor)
        elif QApplication.overrideCursor() is not None:
            QApplication.restoreOverrideCursor()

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
        if self.session.parts and QMessageBox.question(
            self,
            "Replace project geometry",
            "Importing another STEP will replace the current parts, candidates and weld surfaces.\n\n"
            "The source file and project history remain available. Continue?",
            QMessageBox.Yes | QMessageBox.Cancel,
            QMessageBox.Cancel,
        ) != QMessageBox.Yes:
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
        self._report_mesh_recovery(meshes)
        self._activity(f"Geometry ready: {len(meshes)} parts")

    def _report_mesh_recovery(self, meshes: list[MeshData]) -> None:
        failed = [mesh for mesh in meshes if mesh.failed_face_count]
        if not failed:
            return
        details = "\n".join(
            f"{mesh.part_uid}: {mesh.failed_face_count} faces shown as boundary curves "
            "because OCCT could not triangulate them"
            for mesh in failed
        )
        existing = self.issues.toPlainText()
        self.issues.setPlainText(f"{existing}\n{details}".strip())
        self.tabs.setCurrentWidget(self.issues)
        self._activity(
            f"Preview recovery: {sum(mesh.failed_face_count for mesh in failed)} "
            "faces could not be triangulated; boundary curves remain visible"
        )

    def _refresh_project(self) -> None:
        self.tree.clear()
        self.items_by_uid.clear()
        self.properties.setRowCount(0)
        self.weld_table.setRowCount(0)
        self.issues.clear()
        if self.session is None:
            self.status_label.setText("Create or open a project")
            self.selection_label.setText("Selection: 0")
            self._update_workflow_state()
            self._update_action_states()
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
        compatible_count = 0
        for part in self.session.parts:
            for code in part.warnings:
                if code.startswith("CAE_COMPATIBLE_GEOMETRY"):
                    compatible_count += 1
                else:
                    issues.append(f"{part.source_name} ({part.uid}): {code}")
        if compatible_count:
            issues.insert(
                0,
                f"HyperMesh-compatible geometry retained: {compatible_count} components "
                "(not import failures)",
            )
        for candidate in self.session.weld_candidates:
            issues.extend(f"{candidate.uid}: {code}" for code in candidate.warning_codes)
        for surface in self.session.weld_surfaces:
            issues.extend(f"{surface.uid}: {code}" for code in surface.warning_codes)
        self.issues.setPlainText("\n".join(issues) if issues else "No import quality warnings.")
        self._refresh_weld_candidates()
        self.status_label.setText(
            f"{self.session.project.name} | {self.session.project.state.value} | "
            f"{len(self.session.parts)} parts | {len(self.session.weld_candidates)} weld candidates | "
            f"{len(self.session.weld_surfaces)} weld surfaces"
        )
        self.unit_label.setText(f"Unit: {self.session.project.unit}")
        self._filter_tree(self.tree_search.text())
        self._update_workflow_state()
        self._update_action_states()

    def _refresh_weld_candidates(self) -> None:
        if self.session is None:
            return
        parts = {part.uid: part.source_name for part in self.session.parts}
        self.weld_table.setSortingEnabled(False)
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
        self.weld_table.setSortingEnabled(True)
        self._filter_weld_table()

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
        self._show_candidate_properties(candidate)
        self.selection_label.setText(f"Selection: {len(selected)} weld")
        self._update_action_states()

    def _selected_uids(self) -> list[str]:
        return [
            uid for item in self.tree.selectedItems()
            if (uid := item.data(0, Qt.UserRole)) is not None
        ]

    def _tree_selection_changed(self) -> None:
        uids = self._selected_uids()
        uid = uids[-1] if uids else None
        self.selection_label.setText(f"Selection: {len(uids)}")
        self.viewer.select(uid)
        if uid and self.session:
            part = next((part for part in self.session.parts if part.uid == uid), None)
            if part:
                self._show_properties(part)
            else:
                surface = next(
                    (surface for surface in self.session.weld_surfaces if surface.uid == uid),
                    None,
                )
                if surface:
                    self._show_weld_properties(surface)
        elif uid is None:
            self.properties.setRowCount(0)
        self._update_action_states()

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

    def _show_candidate_properties(self, candidate: WeldCandidate) -> None:
        values = [
            ("UID", candidate.uid),
            ("Weld type", candidate.weld_type.value),
            ("Part A", candidate.part_a_uid),
            ("Part B", candidate.part_b_uid),
            ("Status", candidate.status.value),
            ("Confidence", f"{candidate.confidence:.1%}"),
            ("Length", f"{float(candidate.evidence.get('path_length', 0.0)):.6g} mm"),
            ("Minimum gap", f"{float(candidate.evidence.get('minimum_gap', 0.0)):.6g} mm"),
            ("Weld width", f"{candidate.weld_width:.6g} mm"),
            ("Warnings", ", ".join(candidate.warning_codes) or "None"),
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

    def _hide_selected(self) -> None:
        uids = self._selected_uids()
        if uids:
            self._set_visibility(uids, False)
            self._activity(f"Hidden {len(uids)} selected components")

    def _isolate_selected(self) -> None:
        uids = self._selected_uids()
        if uids:
            self.viewer.isolate(uids)
            self._activity(f"Isolated {len(uids)} selected components")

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
            return candidates, surfaces, self._make_weld_meshes()

        def done(
            payload: tuple[list[WeldCandidate], list[WeldSurfaceRecord], list[MeshData]]
        ) -> None:
            candidates, surfaces, weld_meshes = payload
            built_count = sum(surface.status == "built" for surface in surfaces)
            failed_count = len(surfaces) - built_count
            self._refresh_project()
            self.viewer.replace_weld_meshes(weld_meshes)
            self._report_mesh_recovery(weld_meshes)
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
            return surfaces, self._make_weld_meshes()

        def done(payload: tuple[object, list[MeshData]]) -> None:
            surfaces, weld_meshes = payload
            assert isinstance(surfaces, list)
            self._refresh_project()
            self.viewer.replace_weld_meshes(weld_meshes)
            self._report_mesh_recovery(weld_meshes)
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
        self.settings.setValue("mainWindow/geometry", self.saveGeometry())
        self.settings.setValue("mainWindow/state", self.saveState())
        event.accept()
