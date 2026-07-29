from pydantic import BaseModel, ConfigDict, Field


class ProjectConfig(BaseModel):
    unit: str = "mm"


class GeometryConfig(BaseModel):
    linear_deflection: float = Field(default=0.5, gt=0)
    angular_deflection: float = Field(default=0.35, gt=0)
    precision_digits: int = Field(default=6, ge=3, le=12)


class ViewerConfig(BaseModel):
    background_top: tuple[int, int, int] = (37, 48, 65)
    background_bottom: tuple[int, int, int] = (15, 20, 29)
    default_color: tuple[int, int, int] = (155, 190, 225)
    selection_color: tuple[int, int, int] = (255, 183, 77)
    edge_color: tuple[int, int, int] = (42, 56, 73)


class ImportConfig(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    heal_shapes: bool = True
    create_brep_cache: bool = True
    missing_name_prefix: str = "Part"


class AdjacencyConfig(BaseModel):
    search_distance: float = Field(default=5.0, gt=0)


class TeeWeldConfig(BaseModel):
    max_gap: float = Field(default=3.0, ge=0)
    min_length: float = Field(default=20.0, gt=0)
    normal_angle_min: float = Field(default=60.0, ge=0, le=180)
    normal_angle_max: float = Field(default=120.0, ge=0, le=180)
    default_width: float = Field(default=4.0, gt=0)


class ButtWeldConfig(BaseModel):
    max_gap: float = Field(default=5.0, ge=0)
    min_length: float = Field(default=20.0, gt=0)
    normal_angle_max: float = Field(default=15.0, ge=0, le=90)


class LapWeldConfig(BaseModel):
    max_gap: float = Field(default=3.0, ge=0)
    min_length: float = Field(default=20.0, gt=0)
    min_overlap_area: float = Field(default=100.0, gt=0)
    normal_angle_max: float = Field(default=15.0, ge=0, le=90)


class WeldConfig(BaseModel):
    parallel_workers: int = Field(default=0, ge=0)
    parallel_cpu_fraction: float = Field(default=2 / 3, gt=0, le=1)
    plate_max_thickness: float = Field(default=10.0, gt=0)
    adjacency: AdjacencyConfig = AdjacencyConfig()
    tee: TeeWeldConfig = TeeWeldConfig()
    butt: ButtWeldConfig = ButtWeldConfig()
    lap: LapWeldConfig = LapWeldConfig()


class GeometryQualityConfig(BaseModel):
    min_edge_length: float = Field(default=1.0, gt=0)
    min_face_width: float = Field(default=0.5, gt=0)
    min_face_area: float = Field(default=5.0, gt=0)


class AppConfig(BaseModel):
    project: ProjectConfig = ProjectConfig()
    geometry: GeometryConfig = GeometryConfig()
    viewer: ViewerConfig = ViewerConfig()
    import_: ImportConfig = Field(default_factory=ImportConfig, alias="import")
    weld: WeldConfig = WeldConfig()
    geometry_quality: GeometryQualityConfig = GeometryQualityConfig()
