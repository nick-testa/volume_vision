"""Tare (reference) scan and volume measurement on top of ``CaptureService``.

Volume = what the camera sees between the empty-bowl surface (reference scan)
and the current surface, summed over the ellipse inscribed in the bowl ROI.
See ``geometry.py`` for the formula.
"""
from __future__ import annotations

import logging
import statistics
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any, Optional

import cv2
import numpy as np

from app.camera.base import FrameSet, StreamIntrinsics
from app.services.capture import CaptureService
from app.services.encoding import colorize_depth
from app.volume.calibration import (
    Calibration,
    PanRect,
    ReferenceScan,
    RimCircle,
    Roi,
    VolumeSettings,
    adopt_legacy_calibration,
    calibration_paths,
    delete_reference_depth,
    load_calibration,
    load_reference_depth,
    save_calibration,
    save_reference_depth,
)
from app.volume.detect import detect_pans, detect_rims
from app.volume.geometry import (VolumeEstimate, estimate_volume, fill_enclosed_holes, median_depth_stack,
                                 plane_fit_rms, rotated_rect_mask, stereo_subpixel, surface_tilt)

logger = logging.getLogger(__name__)

ML_PER_M3 = 1e6
# The live reading is the median of the frames from the last
# VolumeSettings.live_smoothing_s seconds. The window restarts when a frame
# differs from its median by more than VolumeSettings.live_jump_ml (or this
# fraction of the median), so the reading follows real changes fast
LIVE_JUMP_FRACTION = 0.1
LIVE_MAX_FRAMES = 600  # hard cap on the window (10 s at 60 fps)
# Warnings
MIN_VALID_FRACTION = 0.9
MAX_OFFSET_M = 0.003
MAX_RING_CHANGED = 0.02
HOLE_RADIUS = 5  # px
# Rim candidates standing less than this above their surroundings are
# ignored (e.g. a circle traced on the table)
MIN_RIM_STEP_M = 0.005
# Width of the band inside the rim's outer edge reported as "rim" coverage
RIM_BAND_MM = 10.0


class CalibrationError(RuntimeError):
    pass


class VolumeService:
    def __init__(self, capture: CaptureService):
        self._capture = capture
        self._lock = threading.Lock()
        self._version = 0  # bumped on every calibration change (cache key)
        self._cache_key: Optional[tuple] = None
        self._cache: Optional[dict[str, Any]] = None
        # live (timestamp s, volume ml unscaled) pairs
        self._window: deque[tuple[float, float]] = deque(maxlen=LIVE_MAX_FRAMES)
        self._busy = threading.Lock()  # one reference scan / measurement at a time
        self._camera_name: Optional[str] = None
        with self._lock:
            self._sync_camera_locked()

    # ------------------------------------------------------------------ calibration state

    def _sync_camera_locked(self) -> None:
        """Load the calibration of the active camera setup if it changed.
        Call with ``_lock`` held."""
        config = self._capture.config
        name = config.active_camera
        if name == self._camera_name:
            return
        adopted = adopt_legacy_calibration(
            {n: c.serial_number for n, c in config.cameras.items()}, name)
        if adopted:
            logger.info("Moved the single-camera calibration files to camera setup %r", adopted)
        self._cal_path, self._ref_path = calibration_paths(name)
        cal = load_calibration(self._cal_path)
        ref = load_reference_depth(self._ref_path) if cal.reference else None
        if cal.reference and ref is None:
            logger.warning("%s has a reference scan but the depth file is missing", self._cal_path.name)
            cal = cal.model_copy(update={"reference": None})
        self._calibration = cal
        self._set_reference_locked(ref)
        self._camera_name = name
        self._version += 1
        self._window.clear()
        logger.info("Using calibration of camera setup %r", name)

    def _set_reference_locked(self, ref: Optional[np.ndarray]) -> None:
        """Store the tare depth and its hole-filled copy (see fill_enclosed_holes)."""
        self._reference = ref
        self._reference_filled = None if ref is None else fill_enclosed_holes(ref)[0]

    @property
    def camera_name(self) -> str:
        with self._lock:
            self._sync_camera_locked()
            return self._camera_name

    @property
    def calibration(self) -> Calibration:
        with self._lock:
            self._sync_camera_locked()
            return self._calibration

    def _update(self, **changes) -> Calibration:
        """Apply calibration changes. Passing ``reference`` (metadata or None)
        requires ``reference_depth`` to match."""
        depth = changes.pop("reference_depth", None)
        camera = changes.pop("camera", None)
        with self._lock:
            self._sync_camera_locked()
            if camera is not None and camera != self._camera_name:
                raise CalibrationError(f"The active camera changed (now {self._camera_name!r}); "
                                       "nothing was saved")
            self._calibration = self._calibration.model_copy(update=changes)
            if "reference" in changes:
                self._set_reference_locked(depth)
                if depth is None:
                    delete_reference_depth(self._ref_path)
                else:
                    save_reference_depth(depth, self._ref_path)
            self._version += 1
            self._window.clear()
            cal = self._calibration
            save_calibration(cal, self._cal_path)
        return cal

    def set_bowl_roi(self, roi: Optional[Roi]) -> Calibration:
        """A hand-drawn ROI (or None); forgets any detected rim or pan."""
        return self._update(bowl_roi=roi, bowl_rim=None, bowl_pan=None)

    def set_bowl_rim(self, rim: RimCircle, margin_mm: float) -> Calibration:
        """Use a detected round rim: the ROI is the rim circle plus ``margin_mm``."""
        return self._update(bowl_rim=rim, bowl_pan=None, bowl_roi=rim.roi(margin_mm))

    def set_bowl_pan(self, pan: PanRect, margin_mm: float) -> Calibration:
        """Use a detected pan: the ROI is its rim rectangle plus ``margin_mm``."""
        return self._update(bowl_pan=pan, bowl_rim=None, bowl_roi=pan.roi(margin_mm))

    def set_settings(self, settings: VolumeSettings) -> Calibration:
        return self._update(settings=settings)

    def clear_reference(self) -> Calibration:
        return self._update(reference=None)

    # ------------------------------------------------------------------ helpers

    def _depth_intrinsics(self) -> StreamIntrinsics:
        intr = self._capture.intrinsics().get("depth")
        if not intr:
            raise CalibrationError("Camera is not streaming depth")
        return StreamIntrinsics(**intr)

    def _camera_serial(self) -> Optional[str]:
        device = self._capture.status().get("device") or {}
        return device.get("serial_number")

    def _collect(self, n_frames: int, timeout_s: float = 15.0) -> list[FrameSet]:
        frames: list[FrameSet] = []
        last = None
        deadline = time.monotonic() + timeout_s
        while len(frames) < n_frames:
            if time.monotonic() > deadline:
                raise CalibrationError(f"Timed out collecting frames ({len(frames)}/{n_frames})")
            f = self._capture.latest()
            if f is not None and f.depth is not None and f.frame_number != last:
                frames.append(f)
                last = f.frame_number
            time.sleep(0.005)
        return frames

    def _reference_problem(self, ref: ReferenceScan, depth: np.ndarray, intr: StreamIntrinsics,
                           aligned: bool) -> Optional[str]:
        """Why the reference scan can't be compared with the current frames, if it can't."""
        h, w = depth.shape
        if (w, h) != (ref.image_width, ref.image_height):
            return (f"The tare was taken at {ref.image_width}×{ref.image_height}, depth is now "
                    f"{w}×{h}. Tare again.")
        orientation = self._capture.config.camera.orientation
        if ref.orientation != orientation:
            return (f"The tare was taken at {ref.orientation}° orientation, camera is now at "
                    f"{orientation}°. Tare again.")
        if ref.aligned_to_color != aligned:
            return "'Align depth to color' changed since the tare. Tare again."
        serial = self._camera_serial()
        if ref.camera_serial and serial and ref.camera_serial != serial:
            return (f"The tare was taken with camera {ref.camera_serial}, current camera is "
                    f"{serial}. Tare again.")
        if abs(intr.fx - ref.fx) > 0.005 * ref.fx or abs(intr.ppx - ref.ppx) > 1 or abs(intr.ppy - ref.ppy) > 1:
            return "Camera intrinsics changed since the tare. Tare again."
        return None

    def coverage(self, cal: Calibration, depth: np.ndarray) -> Optional[dict[str, Optional[float]]]:
        """Fraction of pixels with depth in the bowl interior and on the rim.
        With a hand-drawn ROI, "interior" is the whole measured region and rim is None."""
        if cal.bowl_roi is None:
            return None
        h, w = depth.shape
        valid = depth > 0
        frac = lambda v, m: round(float(v[m].mean()), 4) if m.any() else None
        if cal.bowl_rim is not None and cal.bowl_rim.px_per_mm:
            rim = cal.bowl_rim.scaled_to(w, h)
            band = RIM_BAND_MM * rim.px_per_mm
            r_out = rim.radius_px
            x0, x1 = max(0, int(rim.cx - r_out)), min(w, int(rim.cx + r_out) + 1)
            y0, y1 = max(0, int(rim.cy - r_out)), min(h, int(rim.cy + r_out) + 1)
            ys, xs = np.mgrid[y0:y1, x0:x1]
            rr = np.hypot(xs - rim.cx, ys - rim.cy)
            v = valid[y0:y1, x0:x1]
            interior, rim_band = rr < r_out - band, (rr >= r_out - band) & (rr < r_out)
            return {"interior": frac(v, interior), "rim": frac(v, rim_band)}
        if cal.bowl_pan is not None and cal.bowl_pan.px_per_mm:
            pan = cal.bowl_pan.scaled_to(w, h)
            band = RIM_BAND_MM * pan.px_per_mm
            region = pan.roi(0.0).region(w, h)  # the rim rectangle itself
            r = region.rect
            ys, xs = np.mgrid[r.y:r.y + r.height, r.x:r.x + r.width]
            interior = rotated_rect_mask(xs, ys, pan.cx, pan.cy, pan.width_px - 2 * band,
                                         pan.height_px - 2 * band, pan.angle_deg)
            v = r.crop(valid)
            return {"interior": frac(v, interior), "rim": frac(v, region.inside & ~interior)}
        region = cal.bowl_roi.region(w, h)
        return {"interior": frac(region.rect.crop(valid), region.inside), "rim": None}

    def _warnings(self, est: VolumeEstimate, settings: VolumeSettings,
                  reference: Optional[ReferenceScan] = None) -> list[str]:
        out = []
        current = self._capture.config.camera.visual_preset
        if reference is not None and (reference.visual_preset or None) != (current or None):
            out.append(f"The tare used the {reference.visual_preset or 'device default'} depth preset; "
                       f"the camera now uses {current or 'the device default'}. Tare again.")
        if est.valid_fraction < MIN_VALID_FRACTION:
            filled = "filled from neighbouring pixels" if settings.fill_holes else "counted as empty"
            out.append(f"{(1 - est.valid_fraction) * 100:.0f}% of bowl pixels have no depth ({filled}).")
        if est.offset_m is None and settings.drift_correction:
            out.append("Drift correction can't run: too little of the area around the measured region is in "
                       "view (e.g. a pan filling the view). Turn it off in Settings to hide this.")
        if est.offset_m is not None and abs(est.offset_m) > MAX_OFFSET_M:
            corrected = " (corrected)" if settings.drift_correction else ""
            out.append(f"Depth has drifted {est.offset_m * 1000:+.1f} mm since the tare{corrected}. "
                       "If this keeps growing, let the camera warm up and tare again.")
        if est.ring_changed_fraction is not None and est.ring_changed_fraction > MAX_RING_CHANGED:
            out.append(f"{est.ring_changed_fraction * 100:.0f}% of the area around the bowl differs from the "
                       "tare. Is the bowl on its mark, and the rim and table clear?")
        return out

    @staticmethod
    def _estimate_fields(est: VolumeEstimate) -> dict[str, Any]:
        return {
            "n_pixels": est.n_pixels,
            "valid_fraction": round(est.valid_fraction, 4),
            "offset_mm": None if est.offset_m is None else round(est.offset_m * 1000, 2),
            "ring_changed_fraction": None if est.ring_changed_fraction is None
            else round(est.ring_changed_fraction, 4),
            "max_height_mm": round(est.max_height_m * 1000, 1),
        }

    def _prepare(self) -> tuple[Calibration, np.ndarray, int]:
        """Calibration, reference depth and version, or raise with a state for the UI."""
        with self._lock:
            self._sync_camera_locked()
            cal, version = self._calibration, self._version
            ref = self._reference_filled if cal.settings.fill_holes else self._reference
        if cal.bowl_roi is None:
            raise _Unavailable("no_roi", "No bowl ROI. Draw one on the Calibration page.")
        if cal.reference is None or ref is None:
            raise _Unavailable("not_calibrated", "No tare yet. Tare (zero) on the Calibration page.")
        return cal, ref, version

    def _estimate(self, cal: Calibration, ref: np.ndarray, depth: np.ndarray,
                  intr: StreamIntrinsics) -> VolumeEstimate:
        h, w = depth.shape
        s = cal.settings
        try:
            return estimate_volume(ref, depth, None, intr.fx, intr.fy, drift_correction=s.drift_correction,
                                   hole_radius=HOLE_RADIUS if s.fill_holes else 0,
                                   model=s.volume_model, fill_deep_bias=s.fill_deep_bias,
                                   region=cal.bowl_roi.region(w, h))
        except ValueError as e:
            raise _Unavailable("no_data", str(e)) from e

    # ------------------------------------------------------------------ reference scan

    def scan_reference(self, frames: int = 30) -> ReferenceScan:
        """Tare: per-pixel median of several frames of what is in view now (the
        empty bowl or pan, or one with contents, to measure what is added next). Blocking."""
        if not self._busy.acquire(blocking=False):
            raise CalibrationError("A scan or measurement is already running")
        try:
            camera = self.camera_name
            intr = self._depth_intrinsics()
            collected = self._collect(frames)
            depth = median_depth_stack([f.depth for f in collected])
            h, w = depth.shape
            roi = self.calibration.bowl_roi
            bowl_valid = bowl_median = bowl_filled = tilt = None
            if roi is not None:
                roi = roi.scaled_to(w, h)
                region = roi.region(w, h)
                inside = region.rect.crop(depth)[region.inside]
                valid = inside[inside > 0]
                bowl_valid = round(valid.size / max(inside.size, 1), 4)
                bowl_median = float(np.median(valid)) if valid.size else None
                filled = region.rect.crop(fill_enclosed_holes(depth)[1])[region.inside]
                bowl_filled = round(float(filled.mean()), 4) if filled.size else None
                # Tilt from the middle 60% of the ROI (away from walls and rim)
                r = region.rect
                mid = np.zeros((h, w), bool)
                mid[r.y + int(0.2 * r.height):r.y + int(0.8 * r.height),
                    r.x + int(0.2 * r.width):r.x + int(0.8 * r.width)] = True
                inside_full = np.zeros((h, w), bool)
                inside_full[r.y:r.y + r.height, r.x:r.x + r.width] = region.inside
                tilt = surface_tilt(depth, intr.fx, intr.fy, intr.ppx, intr.ppy, mid & inside_full)
            meta = ReferenceScan(
                frames=frames,
                captured_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                image_width=w, image_height=h,
                fx=intr.fx, fy=intr.fy, ppx=intr.ppx, ppy=intr.ppy,
                orientation=self._capture.config.camera.orientation,
                aligned_to_color=collected[-1].depth_aligned_to_color,
                camera_serial=self._camera_serial(),
                bowl_roi=roi, bowl_valid_fraction=bowl_valid, bowl_median_depth_m=bowl_median,
                bowl_filled_fraction=bowl_filled,
                surface_tilt_deg=None if tilt is None else round(tilt[0], 2),
                surface_tilt_toward_deg=None if tilt is None else round(tilt[1], 1),
                visual_preset=self._capture.config.camera.visual_preset,
            )
            self._update(reference=meta, reference_depth=depth, camera=camera)
            logger.info("Tare scanned: %d frames, %dx%d, bowl valid=%s",
                        frames, w, h, bowl_valid)
            return meta
        finally:
            self._busy.release()

    # ------------------------------------------------------------------ depth quality

    def depth_quality(self, frames: int = 15) -> dict[str, Any]:
        """Depth noise on a flat surface (the empty pan floor), the way Intel's
        tuning guide measures it: per-frame plane-fit RMS over the middle of the
        ROI (or of the image), as mm and as stereo subpixel error, plus each
        pixel's frame-to-frame noise and the fill rate. Point it at something
        flat; a bowl's curved floor reads high. Blocking."""
        intr = self._depth_intrinsics()
        if not self._busy.acquire(blocking=False):
            raise CalibrationError("A scan or measurement is already running")
        try:
            collected = self._collect(max(2, frames))
        finally:
            self._busy.release()
        depths = [f.depth for f in collected]
        h, w = depths[0].shape
        mask = np.zeros((h, w), bool)
        roi = self.calibration.bowl_roi
        if roi is not None:
            region = roi.scaled_to(w, h).region(w, h)
            r = region.rect
            inside = np.zeros((h, w), bool)
            inside[r.y:r.y + r.height, r.x:r.x + r.width] = region.inside
            box = (r.y + int(0.3 * r.height), r.y + int(0.7 * r.height),
                   r.x + int(0.3 * r.width), r.x + int(0.7 * r.width))
        else:
            inside = np.ones((h, w), bool)
            box = (int(0.3 * h), int(0.7 * h), int(0.3 * w), int(0.7 * w))
        mask[box[0]:box[1], box[2]:box[3]] = True
        mask &= inside
        rms = [x for x in (plane_fit_rms(d, intr.fx, intr.fy, intr.ppx, intr.ppy, mask) for d in depths)
               if x is not None]
        stack = np.stack([d[mask] for d in depths])
        valid = stack > 0
        all_valid = valid.all(axis=0)
        temporal = float(np.median(stack[:, all_valid].std(axis=0, ddof=1))) if all_valid.any() else None
        z = float(np.median(stack[valid])) if valid.any() else None
        rms_m = float(np.median(rms)) if rms else None
        baseline_mm = ((self._capture.status().get("device") or {}).get("stereo_baseline_mm"))
        baseline = abs(baseline_mm) / 1000 if baseline_mm else None
        cam = self._capture.config.camera
        last = collected[-1]
        return {
            "frames": len(depths),
            "pixels": int(mask.sum()),
            "distance_mm": None if z is None else round(z * 1000, 1),
            "fill_rate": round(float(valid.mean()), 4),
            "plane_rms_mm": None if rms_m is None else round(rms_m * 1000, 3),
            "temporal_noise_mm": None if temporal is None else round(temporal * 1000, 3),
            "subpixel": None if rms_m is None or baseline is None or not z
            else round(stereo_subpixel(rms_m, z, intr.fx, baseline), 3),
            # What a healthy camera gives here (subpixel 0.08, the guide's reference)
            "expected_rms_mm": None if baseline is None or not z
            else round(z * z * 0.08 / (intr.fx * baseline) * 1000, 3),
            "baseline_mm": baseline_mm,
            "exposure_us": last.exposure_us,
            "gain": last.gain,
            "filters": cam.depth_filters.model_dump(),
            "visual_preset": cam.visual_preset,
        }

    # ------------------------------------------------------------------ bowl detection

    def detect_bowl(self, frames: int = 5, shape: str = "circle") -> dict[str, Any]:
        """Round rims (``shape="circle"``) or rectangular pan rims
        (``shape="rectangle"``) in the median of a few frames, most bowl-like
        first. Coordinates are depth-image pixels."""
        intr = self._depth_intrinsics()
        collected = self._collect(frames)
        depth = median_depth_stack([f.depth for f in collected])
        h, w = depth.shape
        mm = lambda m: None if m is None else round(m * 1000, 1)
        if shape == "rectangle":
            pans = detect_pans(depth, intr.fx, min_step_m=MIN_RIM_STEP_M)
            return {"image_width": w, "image_height": h, "shape": "rectangle", "candidates": [{
                "cx": round(c.cx, 2), "cy": round(c.cy, 2),
                "width_px": round(c.width_px, 2), "height_px": round(c.height_px, 2),
                "angle_deg": round(c.angle_deg, 2),
                "width_mm": mm(c.width_m), "height_mm": mm(c.height_m),
                "rim_step_mm": mm(c.rim_step_m), "inside_depth_mm": mm(c.inside_depth_m),
                "px_per_mm": None if c.px_per_m is None else round(c.px_per_m / 1000, 4),
                "kind": c.kind, "clipped": c.clipped,
            } for c in pans]}
        last = collected[-1]
        color = last.color if last.depth_aligned_to_color else None
        found = detect_rims(depth, intr.fx, color, min_step_m=MIN_RIM_STEP_M)
        return {"image_width": w, "image_height": h, "shape": "circle", "candidates": [{
            "cx": round(c.cx, 2), "cy": round(c.cy, 2), "radius_px": round(c.radius_px, 2),
            "diameter_mm": mm(c.diameter_m), "rim_step_mm": mm(c.rim_step_m),
            "px_per_mm": None if c.px_per_m is None else round(c.px_per_m / 1000, 4),
            "sources": c.sources,
        } for c in found]}

    # ------------------------------------------------------------------ live volume

    def compute(self) -> dict[str, Any]:
        """Volume for the latest frame (cached per frame + calibration version),
        with a rolling median over the last few frames."""
        frames = self._capture.latest()
        with self._lock:
            self._sync_camera_locked()
            key = (frames.frame_number, frames.timestamp, self._version) if frames else None
            if key is not None and key == self._cache_key:
                return self._cache

        result: dict[str, Any] = {"state": "ok", "message": None, "warnings": [], "volume_ml": None,
                                  "frame_number": frames.frame_number if frames else None,
                                  "timestamp": frames.timestamp if frames else time.time(),
                                  "coverage": None}
        if frames is not None and frames.depth is not None:
            result["coverage"] = self.coverage(self.calibration, frames.depth)
        try:
            cal, ref, version = self._prepare()
            if frames is None or frames.depth is None:
                raise _Unavailable("no_data", "No depth frame available")
            try:
                intr = self._depth_intrinsics()
            except CalibrationError as e:
                raise _Unavailable("no_data", str(e)) from e
            problem = self._reference_problem(cal.reference, frames.depth, intr, frames.depth_aligned_to_color)
            if problem:
                raise _Unavailable("invalid_calibration", problem)
            est = self._estimate(cal, ref, frames.depth, intr)
        except _Unavailable as e:
            result.update(state=e.state, message=str(e))
            return result

        ml = est.volume_m3 * ML_PER_M3
        with self._lock:
            if version != self._version:  # calibration changed mid-compute
                return result
            window = self._live_window(frames.timestamp, ml, cal.settings)
            window_s = self._window[-1][0] - self._window[0][0]
        scale = cal.settings.scale_factor
        spread = statistics.pstdev(window) if len(window) > 1 else None
        result.update(
            volume_ml=round(statistics.median(window) * scale, 1),
            frame_volume_ml=round(ml * scale, 1),
            spread_ml=None if spread is None else round(spread * scale, 1),
            window=len(window),
            window_s=round(window_s, 2),
            smoothing_s=cal.settings.live_smoothing_s,
            roi=cal.bowl_roi.model_dump(),
            warnings=self._warnings(est, cal.settings, cal.reference),
            **self._estimate_fields(est),
        )
        with self._lock:
            self._cache_key, self._cache = key, result
        return result

    def _live_window(self, ts: float, ml: float, settings: VolumeSettings) -> list[float]:
        """Add a frame's volume to the live window and return the window's volumes.
        Call under ``_lock``."""
        w = self._window
        if w and ts < w[-1][0]:  # clock went backwards (camera reopened)
            w.clear()
        while w and ts - w[0][0] > settings.live_smoothing_s:
            w.popleft()
        if w:
            med = statistics.median(v for _, v in w)
            if abs(ml - med) > max(settings.live_jump_ml, LIVE_JUMP_FRACTION * abs(med)):
                w.clear()
        w.append((ts, ml))
        return [v for _, v in w]

    # ------------------------------------------------------------------ measurement

    def measure(self, frames: int = 30) -> dict[str, Any]:
        """Volume from the per-pixel median of several frames, plus the spread of
        the per-frame volumes. This is the reading to record. Blocking."""
        try:
            cal, ref, _ = self._prepare()
        except _Unavailable as e:
            raise CalibrationError(str(e)) from e
        if not self._busy.acquire(blocking=False):
            raise CalibrationError("A scan or measurement is already running")
        try:
            camera = self.camera_name
            intr = self._depth_intrinsics()
            collected = self._collect(frames)
            depth = collected[-1].depth
            problem = self._reference_problem(cal.reference, depth, intr, collected[-1].depth_aligned_to_color)
            if problem:
                raise CalibrationError(problem)
            h, w = depth.shape
            r = cal.bowl_roi.region(w, h).rect
            # Median only over the ROI and its ring; the rest of the frame is not used
            median = np.zeros_like(depth)
            median[r.y:r.y + r.height, r.x:r.x + r.width] = median_depth_stack([r.crop(f.depth) for f in collected])
            try:
                est = self._estimate(cal, ref, median, intr)
                per_frame = [self._estimate(cal, ref, f.depth, intr).volume_m3 * ML_PER_M3 for f in collected]
            except _Unavailable as e:
                raise CalibrationError(str(e)) from e
        finally:
            self._busy.release()

        scale = cal.settings.scale_factor
        raw = est.volume_m3 * ML_PER_M3
        return {
            "volume_ml": round(raw * scale, 1),
            "raw_volume_ml": round(raw, 1),
            "scale_factor": scale,
            # Recorded with the reading, since both change what it means
            "volume_model": cal.settings.volume_model,
            "fill_deep_bias": cal.settings.fill_deep_bias if cal.settings.fill_holes else None,
            "frame_std_ml": round(float(np.std(per_frame)) * scale, 1),
            "frames": frames,
            "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "warnings": self._warnings(est, cal.settings, cal.reference),
            **self._estimate_fields(est),
        }

    # ------------------------------------------------------------------ difference map

    def difference_map_jpeg(self, range_m: float, quality: int = 85) -> bytes:
        """How far the latest depth is in front of the tare scan, colorized
        over [0, range] (warm = more material). Invalid pixels are black."""
        with self._lock:
            self._sync_camera_locked()
            ref = self._reference
            cal = self._calibration
        if ref is None:
            raise CalibrationError("No tare yet")
        frames = self._capture.latest()
        if frames is None or frames.depth is None:
            raise CalibrationError("No depth frame available")
        if frames.depth.shape != ref.shape:
            raise CalibrationError("Depth resolution changed since the tare")
        diff = ref - frames.depth
        valid = (ref > 0) & (frames.depth > 0)
        # colorize_depth draws near = warm, so feed it "range − height"
        shown = np.where(valid, np.clip(range_m - diff, 1e-4, range_m), 0).astype(np.float32)
        img = colorize_depth(shown, 0.0, range_m, self._capture.config.display.depth_colormap)
        if cal.bowl_roi is not None:
            # Dim everything outside the measured region
            h, w = ref.shape
            region = cal.bowl_roi.region(w, h)
            r = region.rect
            outside = np.ones((h, w), bool)
            outside[r.y:r.y + r.height, r.x:r.x + r.width] = ~region.inside
            img[outside] = (img[outside] * 0.35).astype(np.uint8)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:
            raise CalibrationError("JPEG encode failed")
        return buf.tobytes()


class _Unavailable(Exception):
    def __init__(self, state: str, message: str):
        super().__init__(message)
        self.state = state
