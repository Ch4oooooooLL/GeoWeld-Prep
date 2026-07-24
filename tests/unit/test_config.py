from pathlib import Path

from geoweld_prep.config import load_config


def test_defaults_and_override(tmp_path: Path) -> None:
    override = tmp_path / "project.yaml"
    override.write_text("geometry:\n  linear_deflection: 0.25\n", encoding="utf-8")
    config = load_config([override])
    assert config.project.unit == "mm"
    assert config.geometry.linear_deflection == 0.25
    assert config.geometry.angular_deflection == 0.35

