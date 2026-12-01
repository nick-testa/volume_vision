"""Volume calibration: bowl ROI, empty-bowl reference scan, measurement settings.

The metadata is persisted to ``calibration.yaml`` and the reference depth
image to ``reference_depth.npz``, both next to ``config.yaml``. They are kept
separate from ``config.yaml`` so saving camera settings never touches
calibration (and vice versa).
"""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Literal, Optional

import numpy as np
import yaml
from pydantic import BaseModel, Field

from app.config import CONFIG_PATH
from app.volume.geometry import Rect, Region, ellipse_region, rect_region

CALIBRATION_PATH = Path(os.environ.get("CALIBRATION_PATH", CONFIG_PATH.parent / "calibration.yaml"))
REFERENCE_PATH = Path(os.environ.get("REFERENCE_PATH", CONFIG_PATH.parent / "reference_depth.npz"))


def calibration_paths(camera: str) -> tuple[Path, Path]:
    """(calibration yaml, reference npz) for one camera setup. Each camera
    setup in config.yaml has its own bowl ROI and empty-bowl scan."""
    return (CALIBRATION_PATH.with_name(f"{CALIBRATION_PATH.stem}.{camera}{CALIBRATION_PATH.suffix}"),
            REFERENCE_PATH.with_name(f"{REFERENCE_PATH.stem}.{camera}{REFERENCE_PATH.suffix}"))


def adopt_legacy_calibration(serials: dict[str, Optional[str]], active: str) -> Optional[str]:
    """Rename the single-camera ``calibration.yaml``/``reference_depth.npz`` of
    older versions to one camera setup's files: the setup whose serial number
    took the scan, else ``active``. ``serials`` maps setup name → configured
    serial. Returns the setup it went to, or None if there was nothing to do."""
    if not CALIBRATION_PATH.exists():
        return None
    try:
        with open(CALIBRATION_PATH) as f:
            scan_serial = ((yaml.safe_load(f) or {}).get("reference") or {}).get("camera_serial")
    except (OSError, yaml.YAMLError, AttributeError):
        scan_serial = None
    target = next((n for n, s in serials.items() if scan_serial and s == str(scan_serial)), active)
    cal_path, ref_path = calibration_paths(target)
    if cal_path.exists() or ref_path.exists():
        return None
    os.replace(CALIBRATION_PATH, cal_path)
    if REFERENCE_PATH.exists():
        os.replace(REFERENCE_PATH, ref_path)
    return target


class Roi(BaseModel):
    """Bowl region in depth-image pixels, plus the image size it was drawn on
    (so it can be rescaled if the stream resolution changes).

    - ``shape="ellipse"`` (round bowl): the volume is summed over the ellipse
      inscribed in the rectangle; its corners are the drift ring.
    - ``shape="rect"`` (rectangular pan): the volume is summed over the whole
      rectangle, turned ``angle_deg`` about its centre (from +x towards +y);
      a band around it is the drift ring.
    """

    x: int
    y: int
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    image_width: int = Field(ge=1)
    image_height: int = Field(ge=1)
    shape: Literal["ellipse", "rect"] = "ellipse"
    angle_deg: float = Field(0.0, ge=-90, le=90)

    def scaled_to(self, width: int, height: int) -> "Roi":
        if (width, height) == (self.image_width, self.image_height):
            return self
        sx, sy = width / self.image_width, height / self.image_height
        return self.model_copy(update=dict(
            x=round(self.x * sx), y=round(self.y * sy),
            width=max(1, round(self.width * sx)), height=max(1, round(self.height * sy)),
            image_width=width, image_height=height))

    def region(self, width: int, height: int) -> Region:
        """Measured region and drift ring in a ``width × height`` depth image."""
        r = self.scaled_to(width, height)
        if r.shape == "rect":
            return rect_region(r.x + r.width / 2, r.y + r.height / 2, r.width, r.height,
                               r.angle_deg, width, height)
        return ellipse_region(Rect(r.x, r.y, r.width, r.height), width, height)


class RimCircle(BaseModel):
    """Outer edge of the bowl rim (from bowl detection), in depth-image pixels."""

    cx: float
    cy: float
    radius_px: float = Field(gt=0)
    px_per_mm: Optional[float] = Field(None, gt=0)  # image scale at the rim's depth
    image_width: int = Field(ge=1)
    image_height: int = Field(ge=1)

    def scaled_to(self, width: int, height: int) -> "RimCircle":
        if (width, height) == (self.image_width, self.image_height):
            return self
        sx, sy = width / self.image_width, height / self.image_height
        s = (sx + sy) / 2
        return RimCircle(cx=self.cx * sx, cy=self.cy * sy, radius_px=self.radius_px * s,
                         px_per_mm=None if self.px_per_mm is None else self.px_per_mm * s,
                         image_width=width, image_height=height)

    def roi(self, margin_mm: float) -> Roi:
        """Square ROI ``margin_mm`` outside the rim, clipped to the image."""
        r = self.radius_px + margin_mm * (self.px_per_mm or 0.0)
        x0, y0 = max(0, round(self.cx - r)), max(0, round(self.cy - r))
        x1, y1 = min(self.image_width, round(self.cx + r)), min(self.image_height, round(self.cy + r))
        return Roi(x=x0, y=y0, width=max(1, x1 - x0), height=max(1, y1 - y0),
                   image_width=self.image_width, image_height=self.image_height)


class PanRect(BaseModel):
    """Outer edge of a rectangular pan's rim (from pan detection), in depth-image pixels."""

    cx: float
    cy: float
    width_px: float = Field(gt=0)
    height_px: float = Field(gt=0)
    angle_deg: float = Field(0.0, ge=-90, le=90)  # width axis, from +x towards +y
    px_per_mm: Optional[float] = Field(None, gt=0)  # image scale at the rim's depth
    image_width: int = Field(ge=1)
    image_height: int = Field(ge=1)

    def scaled_to(self, width: int, height: int) -> "PanRect":
        if (width, height) == (self.image_width, self.image_height):
            return self
        sx, sy = width / self.image_width, height / self.image_height
        s = (sx + sy) / 2
        return self.model_copy(update=dict(
            cx=self.cx * sx, cy=self.cy * sy, width_px=self.width_px * s, height_px=self.height_px * s,
            px_per_mm=None if self.px_per_mm is None else self.px_per_mm * s,
            image_width=width, image_height=height))

    def roi(self, margin_mm: float) -> Roi:
        """Rectangular ROI ``margin_mm`` outside the rim, same rotation."""
        m = margin_mm * (self.px_per_mm or 0.0)
        w, h = self.width_px + 2 * m, self.height_px + 2 * m
        return Roi(x=round(self.cx - w / 2), y=round(self.cy - h / 2), width=max(1, round(w)),
                   height=max(1, round(h)), image_width=self.image_width, image_height=self.image_height,
                   shape="rect", angle_deg=self.angle_deg)


class ReferenceScan(BaseModel):
    """Metadata of the tare (zero) depth image: the empty bowl or pan, or one with
    contents already in it. The image itself is in REFERENCE_PATH."""

    frames: int
    captured_at: str
    image_width: int
    image_height: int
    fx: float
    fy: float
    ppx: float
    ppy: float
    orientation: int
    aligned_to_color: bool
    camera_serial: Optional[str] = None
    bowl_roi: Optional[Roi] = None  # ROI at scan time (for the stats below)
    bowl_valid_fraction: Optional[float] = None
    bowl_median_depth_m: Optional[float] = None
    # Share of the ROI with no depth in the scan but filled in from around it
    # (holes enclosed by valid depth, e.g. glare on steel); used when fill_holes is on
    bowl_filled_fraction: Optional[float] = None
    # Tilt of the tare surface (the floor, when tared empty) relative to the
    # camera, from the middle of the ROI: degrees, and the image direction it
    # gets farther towards (0 = right, 90 = down). Informational: volume is exact at any tilt
    surface_tilt_deg: Optional[float] = None
    surface_tilt_toward_deg: Optional[float] = None
    visual_preset: Optional[str] = None  # depth preset in use when scanned


class VolumeSettings(BaseModel):
    drift_correction: bool = Field(
        True, description="Subtract the depth offset measured on the table/rim around the bowl")
    fill_holes: bool = Field(
        True, description="Fill missing depth inside the bowl from neighbouring pixels: small holes in "
                          "each frame, and every hole surrounded by depth in the tare scan")
    scale_factor: float = Field(
        1.0, ge=0.5, le=2.0, description="Multiplier applied to every volume (from a known-volume check)")
    volume_model: Literal["cone", "column"] = Field(
        "cone", description="cone: everything along each line of sight between the empty bowl and the "
                            "surface (tilt-independent, but counts air hidden behind steep sides). "
                            "column: the column straight down beneath each visible point (exact for "
                            "steep-sided objects under a straight-down camera)")
    fill_deep_bias: float = Field(
        0.0, ge=0.0, le=1.0, description="Where filled holes take their depth: 0 = mean of neighbours, "
                                         "1 = deepest neighbour, between = a blend")
    live_smoothing_s: float = Field(
        1.0, ge=0.1, le=10.0, description="Seconds of frames in the live reading's rolling median. "
                                          "Longer is steadier but follows changes more slowly. "
                                          "Does not affect Measure")
    live_jump_ml: float = Field(
        15.0, ge=1.0, le=1000.0, description="The live window restarts when a frame differs from its "
                                             "median by more than this (or 10% of the median, if "
                                             "larger), so the reading follows real changes at once")


class Calibration(BaseModel):
    bowl_roi: Optional[Roi] = None
    bowl_rim: Optional[RimCircle] = None  # set when the ROI comes from round-bowl detection
    bowl_pan: Optional[PanRect] = None  # set when the ROI comes from pan detection
    reference: Optional[ReferenceScan] = None
    settings: VolumeSettings = VolumeSettings()


_lock = threading.Lock()


def load_calibration(path: Optional[Path] = None) -> Calibration:
    path = path or CALIBRATION_PATH
    with _lock:
        if not path.exists():
            return Calibration()
        with open(path) as f:
            return Calibration.model_validate(yaml.safe_load(f) or {})


def save_calibration(cal: Calibration, path: Optional[Path] = None) -> None:
    path = path or CALIBRATION_PATH
    with _lock:
        with open(path, "w") as f:
            f.write("# Written by the app (Calibration page). Safe to delete to reset.\n")
            yaml.safe_dump(cal.model_dump(), f, sort_keys=False)


def load_reference_depth(path: Optional[Path] = None) -> Optional[np.ndarray]:
    path = path or REFERENCE_PATH
    if not path.exists():
        return None
    with np.load(path) as data:
        return data["depth_m"].astype(np.float32)


def save_reference_depth(depth_m: np.ndarray, path: Optional[Path] = None) -> None:
    path = path or REFERENCE_PATH
    # Write then rename, so a crash never leaves a half-written reference
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        np.savez_compressed(f, depth_m=depth_m.astype(np.float32))
    os.replace(tmp, path)


def delete_reference_depth(path: Optional[Path] = None) -> None:
    path = path or REFERENCE_PATH
    path.unlink(missing_ok=True)
