"""Camera setups in config.yaml."""
import pytest
from pydantic import ValidationError

from app.camera.profiles import recommended_camera_config
from app.config import AppConfig, CameraConfig


def test_legacy_single_camera_migrates():
    cfg = AppConfig.model_validate({"camera": {"model": "D415", "laser_power_mw": 360}})
    assert cfg.active_camera == "D415"
    assert list(cfg.cameras) == ["D415"]
    assert cfg.camera.laser_power_mw == 360
    assert "camera" not in cfg.model_dump()


def test_legacy_auto_model_is_named_default():
    assert AppConfig.model_validate({"camera": {}}).active_camera == "default"
    assert AppConfig().camera == CameraConfig()


def test_active_must_exist():
    with pytest.raises(ValidationError, match="not one of"):
        AppConfig.model_validate({"active_camera": "D405", "cameras": {"D415": {}}})


def test_names_are_file_safe():
    with pytest.raises(ValidationError, match="Camera setup name"):
        AppConfig.model_validate({"active_camera": "a/b", "cameras": {"a/b": {}}})


def test_with_camera_replaces_only_active():
    cfg = AppConfig.model_validate({"active_camera": "a", "cameras": {"a": {}, "b": {"orientation": 90}}})
    new = cfg.with_camera(cfg.camera.model_copy(update={"visual_preset": "Default"}))
    assert new.cameras["a"].visual_preset == "Default"
    assert new.cameras["b"].orientation == 90


def test_d405_recommended_settings():
    c = recommended_camera_config("d405")
    assert c.model == "D405" and c.type == "realsense"
    assert c.disparity_shift == 0  # any shift caps the D405's range
    assert c.depth_filters.smoothing and not c.depth_filters.spatial
    assert c.laser_power_mw is None  # no projector
    assert c.streams.depth.width == 1280


def test_d415_recommended_matches_validated_setup():
    c = recommended_camera_config("D415")
    assert (c.disparity_shift, c.laser_power_mw, c.depth_units_m) == (30, 360.0, 0.0001)


def test_mock_recommended():
    assert recommended_camera_config("mock").type == "mock"
