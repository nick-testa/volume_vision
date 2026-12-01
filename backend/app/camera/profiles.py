"""Per-model defaults for Intel RealSense cameras.

To support a new RealSense model, add a ``RealSenseProfile`` to ``PROFILES``.
Anything not listed here still works: it falls back to ``GENERIC_PROFILE`` and
stream settings are negotiated against what the device reports it supports.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass(frozen=True)
class StreamDefaults:
    width: int
    height: int
    fps: int


@dataclass(frozen=True)
class RealSenseProfile:
    model: str
    product_ids: tuple[str, ...]  # USB product IDs, upper-case hex
    color: StreamDefaults
    depth: StreamDefaults
    infrared: StreamDefaults
    depth_range_m: tuple[float, float]  # useful range for visualisation
    visual_preset: Optional[str] = None
    notes: str = ""
    has_projector: bool = True  # IR pattern projector (laser_power applies)
    # CameraConfig fields for a new camera setup of this model (the UI's
    # "Add camera"); anything not listed uses the CameraConfig default
    recommended: dict[str, Any] = field(default_factory=dict)


PROFILES: dict[str, RealSenseProfile] = {
    p.model: p
    for p in [
        RealSenseProfile(
            model="D415",
            product_ids=("0AD3",),
            color=StreamDefaults(640, 480, 30),
            depth=StreamDefaults(640, 480, 30),
            infrared=StreamDefaults(640, 480, 30),
            depth_range_m=(0.3, 3.0),
            notes="Rolling shutter, narrow FOV; best depth at 1280x720.",
            # Validated bowl setup: camera ~48 cm above the table. At 1280x720
            # the D415 only sees from ~45 cm, so disparity_shift brings MinZ to
            # ~35 cm (MaxZ ≈ 1.7 m).
            recommended=dict(
                visual_preset="Default", depth_units_m=0.0001, laser_power_mw=360.0,
                disparity_shift=30, align_depth_to_color=True,
                streams=dict(color=dict(width=1280, height=720, fps=30),
                             depth=dict(width=1280, height=720, fps=30),
                             infrared=dict(enabled=False)),
            ),
        ),
        RealSenseProfile(
            model="D435",
            product_ids=("0B07",),
            color=StreamDefaults(640, 480, 30),
            depth=StreamDefaults(640, 480, 30),
            infrared=StreamDefaults(640, 480, 30),
            depth_range_m=(0.2, 3.0),
            notes="Global shutter, wide FOV; best depth at 848x480.",
        ),
        RealSenseProfile(
            model="D435i",
            product_ids=("0B3A",),
            color=StreamDefaults(640, 480, 30),
            depth=StreamDefaults(640, 480, 30),
            infrared=StreamDefaults(640, 480, 30),
            depth_range_m=(0.2, 3.0),
            notes="D435 with IMU.",
        ),
        RealSenseProfile(
            model="D455",
            product_ids=("0B5C",),
            color=StreamDefaults(640, 480, 30),
            depth=StreamDefaults(640, 480, 30),
            infrared=StreamDefaults(640, 480, 30),
            depth_range_m=(0.4, 6.0),
            notes="Long baseline; best depth at 848x480.",
        ),
        RealSenseProfile(
            model="D405",
            product_ids=("0B5B",),
            color=StreamDefaults(640, 480, 30),
            depth=StreamDefaults(640, 480, 30),
            infrared=StreamDefaults(640, 480, 30),
            depth_range_m=(0.07, 0.5),
            notes="Short range (best 7–50 cm), no IR projector. Color comes from the depth "
                  "sensor (same viewpoint as depth). Short 18 mm baseline: depth noise at a "
                  "given distance is ~4x a D415's, so mount it closer (~25–30 cm).",
            has_projector=False,
            # disparity_shift must stay 0: the D405 already sees from ~7 cm, and
            # any shift caps its maximum range (30 would end it at ~40 cm)
            recommended=dict(
                visual_preset=None, depth_units_m=0.0001, laser_power_mw=None,
                disparity_shift=0, align_depth_to_color=True,
                streams=dict(color=dict(width=1280, height=720, fps=30),
                             depth=dict(width=1280, height=720, fps=30),
                             infrared=dict(enabled=False)),
                # OpenCV smoothing instead of rs.spatial_filter, which holds the
                # GIL and slows the live volume to ~1 update/s (camera/filters.py)
                depth_filters=dict(spatial=False, temporal=True, smoothing=True),
            ),
        ),
    ]
}

GENERIC_PROFILE = RealSenseProfile(
    model="generic",
    product_ids=(),
    color=StreamDefaults(640, 480, 30),
    depth=StreamDefaults(640, 480, 30),
    infrared=StreamDefaults(640, 480, 30),
    depth_range_m=(0.2, 4.0),
)


def profile_for_model(model: str) -> Optional[RealSenseProfile]:
    """Case-insensitive lookup by model name (e.g. ``"d415"``)."""
    for name, profile in PROFILES.items():
        if name.lower() == model.lower():
            return profile
    return None


def recommended_camera_config(model: str):
    """A ``CameraConfig`` for a new setup of ``model`` (RealSense or mock)."""
    from app.config import CameraConfig  # local: config must not depend on camera code

    if model.lower() == "mock":
        return CameraConfig(type="mock", model="auto")
    profile = profile_for_model(model)
    return CameraConfig.model_validate({
        "type": "realsense",
        "model": profile.model if profile else model,
        **(profile.recommended if profile else {}),
    })


def detect_profile(name: str, product_id: str) -> RealSenseProfile:
    """Pick a profile from a device's product ID, falling back to its name."""
    pid = product_id.upper()
    for profile in PROFILES.values():
        if pid in profile.product_ids:
            return profile
    # Longest match first so "D435I" beats "D435"
    upper_name = name.upper()
    for model in sorted(PROFILES, key=len, reverse=True):
        if model.upper() in upper_name:
            return PROFILES[model]
    return GENERIC_PROFILE
