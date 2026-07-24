from pathlib import Path

from geoweld_prep.domain.part import PartRecord
from geoweld_prep.domain.project import ProjectRecord
from geoweld_prep.persistence.database import ProjectDatabase


def test_project_and_parts_round_trip(tmp_path: Path) -> None:
    database = ProjectDatabase(tmp_path / "project.sqlite")
    database.initialize()
    project = ProjectRecord(name="demo", root=str(tmp_path))
    part = PartRecord(
        uid="PART_1", source_name="Plate", assembly_path="/demo/Plate",
        source_shape_ref="a.brep", working_shape_ref="a.brep",
        bbox=(0, 0, 0, 1, 1, 1), centroid=(0.5, 0.5, 0.5), volume=1, area=6,
    )
    database.save_project(project)
    database.replace_parts([part])
    assert database.load_project() == project
    assert database.load_parts() == [part]

