"""Application configuration, loaded from YAML (``CONFIG_PATH`` env var)."""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Literal, Optional

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

# Default: <repo>/config/config.yaml (the container sets CONFIG_PATH explicitly)
CONFIG_PATH = Path(os.environ.get(
    "CONFIG_PATH", Path(__file__).resolve().parents[2] / "config" / "config.yaml"))


class StreamConfig(BaseModel):
    enabled: bool = True
    # null → use the camera model's profile default
    width: Optional[int] = None
    height: Optional[int] = None
    fps: Optional[int] = None


class StreamsConfig(BaseModel):
    color: StreamConfig = StreamConfig()
    depth: StreamConfig = StreamConfig()
    infrared: StreamConfig = StreamConfig(enabled=False)


class DepthFiltersConfig(BaseModel):
    spatial: bool = True
    temporal: bool = True
    hole_filling: bool = False
    # Edge-preserving smoothing in OpenCV (camera/filters.py). Unlike the
    # RealSense spatial filter it does not hold the GIL, so it does not slow
    # the live volume down
    smoothing: bool = False
    smoothing_radius_px: int = Field(3, ge=1, le=4)
    smoothing_edge_mm: float = Field(4.0, ge=1.0, le=20.0)


class CameraConfig(BaseModel):
    type: str = "realsense"  # key in CAMERA_REGISTRY
    model: str = "auto"  # auto | D415 | D435 | D435i | D455 | D405 | ...
    serial_number: Optional[str] = None
    orientation: Literal[0, 90, 180, 270] = 0
    align_depth_to_color: bool = True
    visual_preset: Optional[str] = None  # e.g. "High Accuracy"; null → profile/device default
    # Depth sensor options, applied after the preset; null → leave the device's value.
    # depth_units_m: size of one z16 step (device default 0.001 = 1 mm; 0.0001 = 0.1 mm,
    # which limits range to 6.55 m).
    depth_units_m: Optional[float] = Field(None, gt=0, le=0.01)
    # Projector power (mW); clamped to the device's maximum (360 on D415/D435)
    laser_power_mw: Optional[float] = Field(None, ge=0)
    # D400 advanced mode: shifts the disparity search window to see closer.
    # MinZ ≈ fx·baseline / (126 + shift), MaxZ ≈ fx·baseline / shift. Enabling
    # advanced mode the first time restarts the camera once.
    disparity_shift: Optional[int] = Field(None, ge=0, le=511)
    # Stereo imager exposure (the depth sensor's; on the D405 also the color
    # image). null → leave the device's setting. Poor exposure is the main cause
    # of bad depth: prefer raising exposure over gain (16 = lowest on D4xx).
    # exposure_us and gain apply when auto_exposure is false.
    auto_exposure: Optional[bool] = None
    exposure_us: Optional[float] = Field(None, ge=1, le=200000)
    gain: Optional[float] = Field(None, ge=0, le=512)
    warmup_frames: int = 15
    mock_scene: Literal["bowl", "pan"] = "bowl"  # type: mock only: round bowl or rectangular pan
    reconnect_interval_s: float = 2.0
    streams: StreamsConfig = StreamsConfig()
    depth_filters: DepthFiltersConfig = DepthFiltersConfig()

    @field_validator("serial_number", mode="before")
    @classmethod
    def _serial_as_str(cls, v):
        # YAML parses bare serials like 012345678901 as ints
        return None if v in (None, "") else str(v)


class DisplayConfig(BaseModel):
    jpeg_quality: int = Field(80, ge=10, le=100)
    max_fps: float = Field(30, gt=0, le=90)
    depth_colormap: str = "turbo"
    # null → use the camera model's default range
    depth_min_m: Optional[float] = None
    depth_max_m: Optional[float] = None


CAMERA_NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,32}")


class AppConfig(BaseModel):
    """Named camera setups (one per camera you own), of which one is active.

    Each setup carries its own settings, and the volume calibration (bowl ROI,
    empty-bowl scan) is stored per setup too, so switching cameras doesn't lose
    either. Only the active setup's camera is opened.
    """

    active_camera: str = "default"
    cameras: dict[str, CameraConfig] = Field(default_factory=lambda: {"default": CameraConfig()})
    display: DisplayConfig = DisplayConfig()

    @model_validator(mode="before")
    @classmethod
    def _migrate_single_camera(cls, data):
        # Older configs had a single top-level ``camera:`` section
        if isinstance(data, dict) and "camera" in data:
            data = dict(data)
            legacy = data.pop("camera") or {}
            if "cameras" not in data:
                model = str(legacy.get("model") or "auto")
                name = model if model.lower() != "auto" else "default"
                data["cameras"] = {name: legacy}
                data.setdefault("active_camera", name)
        return data

    @field_validator("cameras")
    @classmethod
    def _check_names(cls, v: dict[str, CameraConfig]):
        # Names end up in calibration file names
        for name in v:
            if not CAMERA_NAME_RE.fullmatch(name):
                raise ValueError(f"Camera setup name {name!r}: use letters, digits, '-' or '_' "
                                 "(up to 32 characters)")
        return v

    @model_validator(mode="after")
    def _check_active(self):
        if not self.cameras:
            raise ValueError("cameras must contain at least one camera setup")
        if self.active_camera not in self.cameras:
            raise ValueError(f"active_camera {self.active_camera!r} is not one of "
                             f"the camera setups {sorted(self.cameras)}")
        return self

    @property
    def camera(self) -> CameraConfig:
        """Settings of the active camera setup."""
        return self.cameras[self.active_camera]

    def with_camera(self, camera: CameraConfig) -> "AppConfig":
        """Copy with the active setup's settings replaced."""
        return self.model_copy(update={"cameras": {**self.cameras, self.active_camera: camera}})


_lock = threading.Lock()


def load_config(path: Path = CONFIG_PATH) -> AppConfig:
    with _lock:
        if not path.exists():
            return AppConfig()
        with open(path) as f:
            return AppConfig.model_validate(yaml.safe_load(f) or {})


def save_config(config: AppConfig, path: Path = CONFIG_PATH) -> None:
    with _lock:
        with open(path, "w") as f:
            yaml.safe_dump(config.model_dump(), f, sort_keys=False)
