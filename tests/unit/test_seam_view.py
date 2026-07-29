from geoweld_prep.ui.viewer import (
    TOPOLOGY_LINE_STYLES,
    SeamViewMode,
    seam_view_styles,
)
from vtkmodules.vtkRenderingCore import vtkTextRenderer


def test_topology_legend_has_a_registered_text_renderer() -> None:
    """Rendering the topology legend must not enter VTK without a backend."""
    assert vtkTextRenderer.GetInstance() is not None


def test_seam_visualization_modes_keep_welds_fully_rendered() -> None:
    normal_source, normal_weld = seam_view_styles(SeamViewMode.NORMAL)
    translucent_source, translucent_weld = seam_view_styles(SeamViewMode.TRANSLUCENT)
    wireframe_source, wireframe_weld = seam_view_styles(SeamViewMode.WIREFRAME)
    topology_source, topology_weld = seam_view_styles(SeamViewMode.TOPOLOGY)

    assert normal_source.representation == "surface"
    assert normal_source.opacity == 1.0
    assert normal_source.edges
    assert translucent_source.representation == "surface"
    assert 0.0 < translucent_source.opacity < 1.0
    assert translucent_source.edges
    assert wireframe_source.representation == "surface"
    assert wireframe_source.opacity == 0.0
    assert wireframe_source.edges
    assert normal_weld == translucent_weld == wireframe_weld
    assert wireframe_weld.representation == "surface"
    assert wireframe_weld.opacity == 1.0
    assert 0.0 < topology_source.opacity < topology_weld.opacity < 1.0
    assert not topology_source.edges
    assert not topology_weld.edges


def test_topology_view_colors_encode_unique_adjacent_face_count() -> None:
    assert TOPOLOGY_LINE_STYLES["free"][0] == (0.95, 0.18, 0.16)
    assert TOPOLOGY_LINE_STYLES["feature_two_face"][0] == (0.12, 1.0, 0.25)
    assert TOPOLOGY_LINE_STYLES["feature_three_face"][0] == (1.0, 0.92, 0.0)
    assert TOPOLOGY_LINE_STYLES["feature_multi_face"][0] == (0.88, 0.35, 1.0)
    assert TOPOLOGY_LINE_STYLES["feature_equivalent"][0] == (1.0, 0.48, 0.0)
    assert TOPOLOGY_LINE_STYLES["feature_failed"][0] == (1.0, 0.0, 0.72)
