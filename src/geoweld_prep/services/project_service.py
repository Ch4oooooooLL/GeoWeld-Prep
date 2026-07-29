from __future__ import annotations

import json
import hashlib
import logging
import shutil
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from OCP.BRep import BRep_Builder
from OCP.BRepTools import BRepTools
from OCP.TopoDS import TopoDS_Shape

from geoweld_prep.config.schemas import AppConfig
from geoweld_prep.domain.assembly import AssemblyNode
from geoweld_prep.domain.part import PartRecord
from geoweld_prep.domain.project import ProjectRecord, ProjectState
from geoweld_prep.domain.weld import (
    PartRelation,
    WeldCandidate,
    WeldCandidateStatus,
    WeldSurfaceRecord,
    WeldType,
)
from geoweld_prep.geometry.step_io import (
    ImportResult,
    ShapeStore,
    _new_document,
    read_step,
    write_step,
)
from geoweld_prep.geometry.validity import analyze_geometry
from geoweld_prep.geometry.weld_step_io import write_complete_step
from geoweld_prep.persistence.database import ProjectDatabase
from geoweld_prep.persistence.manifest import build_v0_manifest, write_manifest
from geoweld_prep.utils.exceptions import ProjectError
from geoweld_prep.utils.logging import configure_logging
from geoweld_prep.utils.parallel import worker_count
from geoweld_prep.weld_creation import (
    build_weld_surface,
    build_weld_surface_cache_only,
    weld_surface_step_name,
)
from geoweld_prep.weld_creation.topology_builder import (
    TopologyViewData,
    build_topology_view_data,
)
from geoweld_prep.weld_recognition import detect_weld_candidates


LOGGER = logging.getLogger("geoweld_prep.services.project_service")


@dataclass(slots=True)
class ProjectSession:
    project: ProjectRecord
    assembly: AssemblyNode
    parts: list[PartRecord] = field(default_factory=list)
    shape_store: ShapeStore = field(default_factory=ShapeStore)
    relations: list[PartRelation] = field(default_factory=list)
    weld_candidates: list[WeldCandidate] = field(default_factory=list)
    weld_surfaces: list[WeldSurfaceRecord] = field(default_factory=list)
    weld_shape_store: ShapeStore = field(default_factory=ShapeStore)


class ProjectService:
    PROJECT_FILE = "project.json"

    def __init__(self, config: AppConfig) -> None:
        self.config = config

    @staticmethod
    def _directories(root: Path) -> list[Path]:
        return [
            root / "source",
            root / "cache" / "parts",
            root / "cache" / "tessellation",
            root / "cache" / "weld_surfaces",
            root / "database",
            root / "exports",
            root / "logs",
            root / "snapshots",
        ]

    def create(self, root: Path, name: str) -> ProjectSession:
        if not name.strip():
            raise ProjectError("Project name cannot be empty.")
        root = root.resolve()
        root.mkdir(parents=True, exist_ok=True)
        for directory in self._directories(root):
            directory.mkdir(parents=True, exist_ok=True)
        project = ProjectRecord(name=name.strip(), root=str(root), unit=self.config.project.unit)
        configure_logging(root / "logs" / "project.log").info("Creating project %s", project.name)
        session = ProjectSession(project, AssemblyNode(name=name.strip(), path=f"/{name.strip()}"))
        database = self.database(session)
        database.initialize()
        self.save(session)
        database.record_action("create_project", {"name": project.name})
        return session

    def open(self, root: Path) -> ProjectSession:
        project_file = root.resolve() / self.PROJECT_FILE
        if not project_file.is_file():
            raise ProjectError(f"Not a GeoWeld Prep project: {root}")
        payload = json.loads(project_file.read_text(encoding="utf-8"))
        project = ProjectRecord.from_dict(payload["project"])
        project.root = str(root.resolve())
        portable_source = root.resolve() / "source" / "source_model.step"
        if portable_source.is_file():
            project.source_file = str(portable_source)
        configure_logging(root / "logs" / "project.log").info("Opening project %s", project.name)
        assembly = AssemblyNode.from_dict(payload.get("assembly", {"name": project.name, "path": "/"}))
        database = ProjectDatabase(root / "database" / "project.sqlite")
        database.initialize()
        parts = database.load_parts()
        candidates = database.load_weld_candidates()
        surfaces = database.load_weld_surfaces()
        return ProjectSession(
            project,
            assembly,
            parts,
            weld_candidates=candidates,
            weld_surfaces=surfaces,
        )

    def database(self, session: ProjectSession) -> ProjectDatabase:
        return ProjectDatabase(session.project.path / "database" / "project.sqlite")

    def save(self, session: ProjectSession) -> None:
        session.project.updated_at = datetime.now(UTC).isoformat()
        payload = {
            "schema_version": "1.0",
            "project": session.project.to_dict(),
            "assembly": session.assembly.to_dict(),
        }
        project_file = session.project.path / self.PROJECT_FILE
        project_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        database = self.database(session)
        database.initialize()
        database.save_project(session.project)
        database.replace_parts(session.parts)
        database.replace_weld_candidates(session.weld_candidates)
        database.replace_weld_surfaces(session.weld_surfaces)

    def import_step(self, session: ProjectSession, source: Path) -> ImportResult:
        extension = source.suffix.lower()
        if extension not in {".step", ".stp"}:
            raise ProjectError("GeoWeld Prep supports STEP files (.step/.stp) only.")
        target = session.project.path / "source" / "source_model.step"
        # Read beside the original file first. STEP assemblies may use relative
        # external references; copying only the main file before translation
        # makes those otherwise valid HyperMesh components disappear.
        import_source = source.resolve()
        result = read_step(
            import_source,
            session.project.path / "cache" / "parts",
            self.config.geometry.precision_digits,
            heal_shapes=self.config.import_.heal_shapes,
            create_brep_cache=self.config.import_.create_brep_cache,
        )
        if import_source != target.resolve():
            shutil.copy2(import_source, target)
        session.project.source_file = str(target)
        session.project.state = ProjectState.IMPORTED
        session.project.warnings = result.warnings
        session.assembly = result.assembly
        session.parts = result.parts
        session.shape_store = result.shape_store
        session.relations = []
        session.weld_candidates = []
        session.weld_surfaces = []
        session.weld_shape_store = ShapeStore()
        self.save(session)
        database = self.database(session)
        database.record_action("import_step", {"source": str(source), "parts": len(result.parts)})
        database.snapshot(ProjectState.IMPORTED.value, {"part_uids": [p.uid for p in result.parts]})
        return result

    def reload_geometry(self, session: ProjectSession) -> ImportResult:
        if not session.project.source_file:
            raise ProjectError("Project has no source STEP file.")
        cache_dir = session.project.path / "cache" / "parts"
        cached_store = ShapeStore()
        cache_complete = bool(session.parts)
        builder = BRep_Builder()
        for part in session.parts:
            cache_path = cache_dir / f"{part.uid}.brep"
            if not cache_path.is_file():
                cache_complete = False
                break
            shape = TopoDS_Shape()
            if not BRepTools.Read_s(shape, str(cache_path), builder):
                cache_complete = False
                break
            part.source_shape_ref = str(cache_path)
            part.working_shape_ref = str(cache_path)
            part.warnings = [
                warning
                for warning in part.warnings
                if not warning.startswith(("INVALID_SHAPE", "CAE_COMPATIBLE_GEOMETRY"))
            ]
            current_warning = analyze_geometry(shape).warning_code
            if current_warning:
                part.warnings.append(current_warning)
            cached_store.add(part.uid, shape)
        if cache_complete:
            session.shape_store = cached_store
            return ImportResult(
                session.assembly,
                session.parts,
                cached_store,
                _new_document(),
                list(session.project.warnings),
            )
        result = read_step(
            Path(session.project.source_file),
            session.project.path / "cache" / "parts",
            self.config.geometry.precision_digits,
            heal_shapes=self.config.import_.heal_shapes,
            create_brep_cache=self.config.import_.create_brep_cache,
        )
        prior = {part.geometry_fingerprint: part for part in session.parts}
        for part in result.parts:
            saved = prior.get(part.geometry_fingerprint)
            if saved:
                part.visible = saved.visible
                part.selected = saved.selected
        session.assembly = result.assembly
        session.parts = result.parts
        session.shape_store = result.shape_store
        return result

    def _ensure_geometry_loaded(self, session: ProjectSession) -> None:
        if not session.shape_store.shapes:
            self.reload_geometry(session)

    @staticmethod
    def _path_offset_axis(path_points: list[tuple[float, float, float]]) -> int:
        direction = [abs(path_points[1][axis] - path_points[0][axis]) for axis in range(3)]
        path_axis = max(range(3), key=direction.__getitem__)
        return next(axis for axis in range(3) if axis != path_axis)

    def load_weld_surface_shapes(self, session: ProjectSession) -> ShapeStore:
        if session.weld_shape_store.shapes:
            return session.weld_shape_store
        builder = BRep_Builder()
        for surface in session.weld_surfaces:
            if surface.status != "built" or not surface.shape_ref:
                continue
            portable_ref = (
                session.project.path / "cache" / "weld_surfaces" / f"{surface.uid}.brep"
            )
            if portable_ref.is_file():
                surface.shape_ref = str(portable_ref)
            shape = TopoDS_Shape()
            if not BRepTools.Read_s(shape, surface.shape_ref, builder):
                raise ProjectError(f"Cannot reload weld surface cache: {surface.shape_ref}")
            session.weld_shape_store.add(surface.uid, shape)
        return session.weld_shape_store

    def build_topology_view(self, session: ProjectSession) -> TopologyViewData:
        """Build the same owner-aware topology diagnostics used by export."""
        self._ensure_geometry_loaded(session)
        self.load_weld_surface_shapes(session)
        built = [
            surface
            for surface in session.weld_surfaces
            if surface.status == "built"
        ]
        if not built:
            raise ProjectError("Build weld surfaces before opening Topology View.")
        preview_dir = session.project.path / "cache" / "topology_view"
        preview_step = preview_dir / "topology_preview.step"
        write_complete_step(
            preview_step,
            session.assembly,
            session.parts,
            session.shape_store,
            built,
            session.weld_shape_store,
        )
        reloaded = read_step(preview_step, preview_dir / "round_trip")
        if len(reloaded.parts) != 1:
            raise ProjectError("Topology preview did not round-trip as one model.")
        connected = reloaded.shape_store.get(reloaded.parts[0].uid)
        return build_topology_view_data(
            connected,
            [session.shape_store.get(part.uid) for part in session.parts],
            [session.weld_shape_store.get(surface.uid) for surface in built],
        )

    def detect_welds(self, session: ProjectSession) -> list[WeldCandidate]:
        self._ensure_geometry_loaded(session)
        session.project.state = ProjectState.WELD_DETECTION
        relations, candidates = detect_weld_candidates(
            session.parts, session.shape_store, self.config.weld
        )
        session.relations = relations
        session.weld_candidates = candidates
        session.weld_surfaces = []
        session.weld_shape_store = ShapeStore()
        session.project.state = ProjectState.WELD_REVIEW
        self.save(session)
        database = self.database(session)
        database.record_action(
            "detect_welds",
            {
                "relation_count": len(relations),
                "candidate_uids": [candidate.uid for candidate in candidates],
            },
        )
        database.snapshot(
            ProjectState.WELD_REVIEW.value,
            {"weld_candidates": [candidate.to_dict() for candidate in candidates]},
        )
        return candidates

    def detect_and_build_welds(
        self, session: ProjectSession
    ) -> tuple[list[WeldCandidate], list[WeldSurfaceRecord]]:
        """Run the direct UI workflow: detect, accept all, and build every candidate."""
        candidates = self.detect_welds(session)
        if not candidates:
            return [], []
        for candidate in candidates:
            candidate.status = WeldCandidateStatus.ACCEPTED
        self.save(session)
        self.database(session).record_action(
            "auto_accept_weld_candidates",
            {"candidate_uids": [candidate.uid for candidate in candidates]},
        )
        return candidates, self.build_weld_surfaces(session)

    def review_weld_candidate(
        self,
        session: ProjectSession,
        candidate_uid: str,
        status: WeldCandidateStatus,
        *,
        path_points: list[tuple[float, float, float]] | None = None,
        weld_width: float | None = None,
    ) -> WeldCandidate:
        if status not in {
            WeldCandidateStatus.ACCEPTED,
            WeldCandidateStatus.REJECTED,
            WeldCandidateStatus.MODIFIED,
        }:
            raise ProjectError(f"Unsupported review status: {status.value}")
        candidate = next(
            (item for item in session.weld_candidates if item.uid == candidate_uid), None
        )
        if candidate is None:
            raise ProjectError(f"Unknown weld candidate: {candidate_uid}")
        before = candidate.to_dict()
        if path_points is not None:
            if len(path_points) != 2 or path_points[0] == path_points[1]:
                raise ProjectError("A weld path requires two distinct end points.")
            candidate.path_points = [tuple(point) for point in path_points]
            candidate.evidence.pop("bridge_edge_a", None)
            candidate.evidence.pop("bridge_edge_b", None)
            candidate.evidence.pop("projection_strips", None)
            candidate.evidence.pop("surface_mode", None)
            candidate.evidence["strip_offset_axis"] = self._path_offset_axis(
                candidate.path_points
            )
            candidate.evidence["decision_source"] = "manual_review"
            status = WeldCandidateStatus.MODIFIED
        if weld_width is not None:
            if weld_width <= 0:
                raise ProjectError("Weld width must be positive.")
            candidate.weld_width = float(weld_width)
            status = WeldCandidateStatus.MODIFIED
        candidate.status = status
        stale_surface_uids = {
            surface.uid
            for surface in session.weld_surfaces
            if surface.candidate_uid == candidate_uid
        }
        session.weld_surfaces = [
            surface
            for surface in session.weld_surfaces
            if surface.candidate_uid != candidate_uid
        ]
        for surface_uid in stale_surface_uids:
            session.weld_shape_store.shapes.pop(surface_uid, None)
        candidate.weld_surface_uid = ""
        session.project.state = ProjectState.WELD_REVIEW
        self.save(session)
        self.database(session).record_action(
            "review_weld_candidate",
            {"candidate_uid": candidate_uid, "before": before, "after": candidate.to_dict()},
        )
        return candidate

    def add_manual_weld_candidate(
        self,
        session: ProjectSession,
        weld_type: WeldType,
        part_a_uid: str,
        part_b_uid: str,
        path_points: list[tuple[float, float, float]],
        *,
        weld_width: float = 4.0,
        evidence: dict[str, object] | None = None,
    ) -> WeldCandidate:
        known_parts = {part.uid for part in session.parts}
        if part_a_uid == part_b_uid or {part_a_uid, part_b_uid} - known_parts:
            raise ProjectError("Manual weld candidates require two known, distinct parts.")
        if len(path_points) != 2 or path_points[0] == path_points[1] or weld_width <= 0:
            raise ProjectError("Manual weld candidate path or width is invalid.")
        identity = json.dumps(
            [weld_type.value, sorted((part_a_uid, part_b_uid)), path_points], sort_keys=True
        )
        uid = f"WELD_MANUAL_{hashlib.sha256(identity.encode('utf-8')).hexdigest()[:12].upper()}"
        candidate_evidence = {
            "decision_source": "manual",
            "strip_offset_axis": self._path_offset_axis(path_points),
            **(evidence or {}),
        }
        candidate = WeldCandidate(
            uid=uid,
            weld_type=weld_type,
            part_a_uid=part_a_uid,
            part_b_uid=part_b_uid,
            path_points=[tuple(point) for point in path_points],
            confidence=1.0,
            status=WeldCandidateStatus.MODIFIED,
            weld_width=weld_width,
            evidence=candidate_evidence,
        )
        session.weld_candidates = [item for item in session.weld_candidates if item.uid != uid]
        session.weld_candidates.append(candidate)
        session.project.state = ProjectState.WELD_REVIEW
        self.save(session)
        self.database(session).record_action("add_manual_weld_candidate", candidate.to_dict())
        return candidate

    def build_weld_surfaces(self, session: ProjectSession) -> list[WeldSurfaceRecord]:
        started = time.perf_counter()
        targets = [
            candidate
            for candidate in session.weld_candidates
            if candidate.status
            in {
                WeldCandidateStatus.ACCEPTED,
                WeldCandidateStatus.MODIFIED,
                WeldCandidateStatus.BUILT,
            }
        ]
        if not targets:
            raise ProjectError("Accept or modify at least one weld candidate before building.")
        session.project.state = ProjectState.WELD_CREATION
        session.weld_surfaces = []
        session.weld_shape_store = ShapeStore()
        cache_dir = session.project.path / "cache" / "weld_surfaces"
        part_names = {part.uid: part.source_name for part in session.parts}
        cache_dir.mkdir(parents=True, exist_ok=True)

        def build(candidate: WeldCandidate):
            connected_names = (
                part_names[candidate.part_a_uid],
                part_names[candidate.part_b_uid],
            )
            try:
                record, shape = build_weld_surface(
                    candidate,
                    cache_dir,
                    self.config.geometry_quality,
                    connected_names,
                )
                return record, shape, ""
            except Exception as exc:
                return None, None, str(exc)

        workers = worker_count(
            len(targets),
            self.config.weld.parallel_workers,
            self.config.weld.parallel_cpu_fraction,
        )
        build_work = sum(
            len(strip.get("source_points", [])) + len(strip.get("target_points", []))
            for candidate in targets
            for strip in candidate.evidence.get("projection_strips", [])
            if isinstance(strip, dict)
        )
        use_processes = workers > 1 and (
            self.config.weld.parallel_workers > 1
            or len(targets) >= 64
            or build_work >= 5_000
        )
        if not use_processes:
            results = [build(candidate) for candidate in targets]
        else:
            connected_names = [
                (part_names[item.part_a_uid], part_names[item.part_b_uid]) for item in targets
            ]
            with ProcessPoolExecutor(max_workers=workers) as pool:
                cached_results = list(
                    pool.map(
                        build_weld_surface_cache_only,
                        targets,
                        [cache_dir] * len(targets),
                        [self.config.geometry_quality] * len(targets),
                        connected_names,
                    )
                )
            results = []
            for record, error in cached_results:
                if record is None:
                    results.append((None, None, error))
                    continue
                shape = TopoDS_Shape()
                if not BRepTools.Read_s(shape, record.shape_ref, BRep_Builder()):
                    results.append((None, None, f"Cannot reload {record.shape_ref}"))
                else:
                    results.append((record, shape, ""))

        for candidate, (record, shape, error) in zip(targets, results, strict=True):
            connected_names = (
                part_names[candidate.part_a_uid],
                part_names[candidate.part_b_uid],
            )
            if record is not None and shape is not None:
                session.weld_surfaces.append(record)
                session.weld_shape_store.add(record.uid, shape)
                candidate.status = WeldCandidateStatus.BUILT
                candidate.weld_surface_uid = record.uid
            else:
                candidate.status = WeldCandidateStatus.FAILED
                candidate.warning_codes.append(f"BUILD_FAILED: {error}")
                digest = hashlib.sha256(candidate.uid.encode("utf-8")).hexdigest()[:12].upper()
                session.weld_surfaces.append(
                    WeldSurfaceRecord(
                        uid=f"WS_{digest}",
                        candidate_uid=candidate.uid,
                        weld_type=candidate.weld_type,
                        step_name=weld_surface_step_name(candidate, connected_names),
                        shape_ref="",
                        area=0.0,
                        min_edge_length=0.0,
                        valid=False,
                        status="failed",
                        warning_codes=[f"BUILD_FAILED: {error}"],
                    )
                )
        self.save(session)
        database = self.database(session)
        database.record_action(
            "build_weld_surfaces",
            {"surface_uids": [surface.uid for surface in session.weld_surfaces]},
        )
        database.snapshot(
            ProjectState.WELD_CREATION.value,
            {"weld_surfaces": [surface.to_dict() for surface in session.weld_surfaces]},
        )
        LOGGER.info(
            "Weld surface build completed: targets=%d built=%d workers=%d mode=%s "
            "estimated_work=%d elapsed=%.3fs",
            len(targets),
            sum(surface.status == "built" for surface in session.weld_surfaces),
            workers,
            "process" if use_processes else "serial",
            build_work,
            time.perf_counter() - started,
        )
        return session.weld_surfaces

    def delete_weld_surfaces(
        self, session: ProjectSession, surface_uids: list[str]
    ) -> list[WeldSurfaceRecord]:
        """Remove selected SEAM components while retaining BREP caches for recovery."""
        requested = set(surface_uids)
        removed = [surface for surface in session.weld_surfaces if surface.uid in requested]
        missing = requested - {surface.uid for surface in removed}
        if missing:
            raise ProjectError(f"Unknown weld surfaces: {', '.join(sorted(missing))}")
        if not removed:
            raise ProjectError("Select at least one weld surface to delete.")
        candidates_by_uid = {
            candidate.uid: candidate for candidate in session.weld_candidates
        }
        before_candidates: list[dict[str, object]] = []
        for surface in removed:
            candidate = candidates_by_uid[surface.candidate_uid]
            before_candidates.append(candidate.to_dict())
            candidate.status = WeldCandidateStatus.REJECTED
            candidate.weld_surface_uid = ""
            session.weld_shape_store.shapes.pop(surface.uid, None)
        session.weld_surfaces = [
            surface for surface in session.weld_surfaces if surface.uid not in requested
        ]
        session.project.state = ProjectState.WELD_REVIEW
        self.save(session)
        database = self.database(session)
        database.record_action(
            "delete_weld_surfaces",
            {
                "surfaces": [surface.to_dict() for surface in removed],
                "candidates_before": before_candidates,
                "cache_preserved": True,
            },
        )
        database.snapshot(
            ProjectState.WELD_REVIEW.value,
            {
                "deleted_surface_uids": sorted(requested),
                "remaining_surface_uids": [
                    surface.uid for surface in session.weld_surfaces
                ],
            },
        )
        return removed

    def export_welds(self, session: ProjectSession) -> Path:
        built_candidate_uids = {
            candidate.uid
            for candidate in session.weld_candidates
            if candidate.status == WeldCandidateStatus.BUILT
        }
        built = [
            surface
            for surface in session.weld_surfaces
            if surface.status == "built" and surface.candidate_uid in built_candidate_uids
        ]
        if not built:
            raise ProjectError("Build at least one valid weld surface before exporting.")
        self._ensure_geometry_loaded(session)
        self.load_weld_surface_shapes(session)
        export_dir = session.project.path / "exports"
        for legacy_name in (
            "model_weld.step",
            "model_weld.manifest.json",
            "model_weld.report.json",
            "model_cae_ready.step",
            "model_cae_ready.manifest.json",
        ):
            (export_dir / legacy_name).unlink(missing_ok=True)
        step_path = export_dir / "model_complete.step"
        write_complete_step(
            step_path,
            session.assembly,
            session.parts,
            session.shape_store,
            built,
            session.weld_shape_store,
        )
        session.project.state = ProjectState.EXPORTED
        self.save(session)
        database = self.database(session)
        database.record_action(
            "export_welds",
            {"step": str(step_path), "source_parts": len(session.parts), "weld_surfaces": len(built)},
        )
        database.snapshot(
            ProjectState.EXPORTED.value,
            {"step": str(step_path), "surface_count": len(built)},
        )
        return step_path

    def set_visibility(self, session: ProjectSession, uids: list[str], visible: bool) -> None:
        targets = set(uids)
        for part in session.parts:
            if part.uid in targets:
                part.visible = visible
        self.save(session)
        self.database(session).record_action(
            "set_visibility", {"part_uids": sorted(targets), "visible": visible}
        )

    def export(self, session: ProjectSession) -> tuple[Path, Path]:
        if not session.parts or not session.shape_store.shapes:
            raise ProjectError("Load a STEP model before exporting.")
        export_dir = session.project.path / "exports"
        step_path = export_dir / "model_cae_ready.step"
        manifest_path = export_dir / "model_cae_ready.manifest.json"
        write_step(step_path, session.parts, session.shape_store)
        session.project.state = ProjectState.EXPORTED
        manifest = build_v0_manifest(session.project, session.parts)
        write_manifest(manifest_path, manifest)
        self.save(session)
        self.database(session).record_action(
            "export_v0", {"step": str(step_path), "manifest": str(manifest_path)}
        )
        self.database(session).snapshot(
            ProjectState.EXPORTED.value, {"step": str(step_path), "part_count": len(session.parts)}
        )
        return step_path, manifest_path
