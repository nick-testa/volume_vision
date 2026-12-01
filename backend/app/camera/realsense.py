"""Intel RealSense implementation of ``CameraInterface``.

Works with any RealSense depth camera supported by librealsense. Model-specific
defaults come from ``profiles.py``; requested stream settings are checked
against what the connected device actually supports, falling back to the
closest supported mode.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Optional

import numpy as np
import pyrealsense2 as rs

from app.camera.base import (
    ActiveStream,
    CameraError,
    CameraInterface,
    FrameSet,
    NoDeviceError,
    StreamIntrinsics,
)
from app.camera.orientation import rotate_image, rotate_intrinsics
from app.camera.profiles import (
    RealSenseProfile,
    StreamDefaults,
    detect_profile,
    profile_for_model,
)
from app.config import CameraConfig, StreamConfig

logger = logging.getLogger(__name__)

# stream name -> (rs stream, rs format, stream index)
_STREAMS = {
    "color": (rs.stream.color, rs.format.bgr8, -1),
    "depth": (rs.stream.depth, rs.format.z16, -1),
    "infrared": (rs.stream.infrared, rs.format.y8, 1),
}


def _device_summary(dev: rs.device) -> dict[str, Any]:
    def info(key):
        return dev.get_info(key) if dev.supports(key) else None

    name = info(rs.camera_info.name) or "Unknown"
    product_id = info(rs.camera_info.product_id) or ""
    return {
        "name": name,
        "serial_number": info(rs.camera_info.serial_number),
        "firmware_version": info(rs.camera_info.firmware_version),
        "product_id": product_id,
        "usb_type": info(rs.camera_info.usb_type_descriptor),
        "model": detect_profile(name, product_id).model,
    }


class RealSenseCamera(CameraInterface):
    def __init__(self, config: CameraConfig):
        self.config = config
        self._pipeline: Optional[rs.pipeline] = None
        self._align: Optional[rs.align] = None
        self._filters: list = []
        self._device_info: dict[str, Any] = {}
        self._profile: Optional[RealSenseProfile] = None
        self._active_streams: list[ActiveStream] = []
        self._intrinsics: dict[str, StreamIntrinsics] = {}
        self._depth_scale = 0.001
        self._device = None
        self._depth_sensor = None

    # ------------------------------------------------------------------ discovery

    @staticmethod
    def list_devices() -> list[dict[str, Any]]:
        return [_device_summary(d) for d in rs.context().query_devices()]

    def _select_device(self) -> rs.device:
        devices = list(rs.context().query_devices())
        if not devices:
            raise NoDeviceError("No RealSense devices connected")

        summaries = [(d, _device_summary(d)) for d in devices]
        serial = self.config.serial_number
        model = self.config.model

        if serial:
            for dev, s in summaries:
                if s["serial_number"] == serial:
                    return dev
            raise NoDeviceError(
                f"No RealSense with serial {serial}; connected: "
                f"{[s['serial_number'] for _, s in summaries]}"
            )

        if model and model.lower() != "auto":
            for dev, s in summaries:
                if s["model"].lower() == model.lower():
                    return dev
            raise NoDeviceError(
                f"No connected RealSense {model}; connected: "
                f"{[s['model'] for _, s in summaries]}"
            )

        if len(summaries) > 1:
            logger.warning("Multiple RealSense devices found, using the first. "
                           "Set camera.serial_number to choose.")
        return summaries[0][0]

    @staticmethod
    def _supported_modes(dev: rs.device) -> set[tuple]:
        modes = set()
        for sensor in dev.query_sensors():
            for p in sensor.get_stream_profiles():
                if p.is_video_stream_profile():
                    vp = p.as_video_stream_profile()
                    modes.add((vp.stream_type(), vp.stream_index(), vp.format(),
                               vp.width(), vp.height(), vp.fps()))
        return modes

    @staticmethod
    def _resolve_mode(name: str, modes: set[tuple], req: StreamConfig,
                      default: StreamDefaults) -> Optional[tuple[int, int, int]]:
        stream, fmt, index = _STREAMS[name]
        candidates = {(w, h, fps) for (s, i, f, w, h, fps) in modes
                      if s == stream and f == fmt and (index == -1 or i == index)}
        if not candidates:
            return None
        target = (req.width or default.width, req.height or default.height, req.fps or default.fps)
        if target in candidates:
            return target
        best = min(candidates, key=lambda c: (abs(c[0] * c[1] - target[0] * target[1]),
                                              abs(c[2] - target[2])))
        logger.warning("%s %dx%d@%d not supported by this device, using %dx%d@%d",
                       name, *target, *best)
        return best

    @staticmethod
    def _streams_on_depth_sensor(dev: rs.device) -> set[str]:
        """Names of the streams the depth sensor also provides. D4xx: infrared;
        D405: infrared and color (it has no separate RGB sensor)."""
        for sensor in dev.query_sensors():
            types = {p.stream_type() for p in sensor.get_stream_profiles()}
            if rs.stream.depth in types:
                return {n for n, (s, _, _) in _STREAMS.items() if s in types}
        return set()

    @staticmethod
    def _constrain_to_depth(name: str, req: StreamConfig,
                            depth: tuple[int, int, int]) -> StreamConfig:
        """Streams on the depth sensor run at depth's fps; infrared also at its
        resolution (same imagers)."""
        dw, dh, dfps = depth
        if name == "infrared":
            if (req.width, req.height, req.fps) not in ((None, None, None), (dw, dh, dfps)):
                logger.warning("infrared must match depth mode; using %dx%d@%d", dw, dh, dfps)
            return StreamConfig(width=dw, height=dh, fps=dfps)
        if req.fps not in (None, dfps):
            logger.warning("%s shares the depth sensor and must match its %d fps", name, dfps)
        return StreamConfig(width=req.width or dw, height=req.height or dh, fps=dfps)

    def _build_rs_config(self, resolved: dict[str, tuple[int, int, int]]) -> rs.config:
        rs_config = rs.config()
        rs_config.enable_device(self._device_info["serial_number"])
        for stream_name, (w, h, fps) in resolved.items():
            stream, fmt, index = _STREAMS[stream_name]
            if index == -1:
                rs_config.enable_stream(stream, w, h, fmt, fps)
            else:
                rs_config.enable_stream(stream, index, w, h, fmt, fps)
        return rs_config

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> None:
        dev = self._select_device()
        self._device_info = _device_summary(dev)
        name, pid = self._device_info["name"], self._device_info["product_id"]
        self._profile = profile_for_model(self._device_info["model"]) or detect_profile(name, pid)
        logger.info("Opening %s (serial %s, fw %s, USB %s) using profile %s",
                    name, self._device_info["serial_number"],
                    self._device_info["firmware_version"],
                    self._device_info["usb_type"], self._profile.model)

        modes = self._supported_modes(dev)
        on_depth_sensor = self._streams_on_depth_sensor(dev)
        resolved: dict[str, tuple[int, int, int]] = {}
        # Depth first: streams that share its sensor are constrained by its mode
        for stream_name in ("depth", "color", "infrared"):
            req: StreamConfig = getattr(self.config.streams, stream_name)
            if not req.enabled:
                continue
            if stream_name != "depth" and stream_name in on_depth_sensor and "depth" in resolved:
                req = self._constrain_to_depth(stream_name, req, resolved["depth"])
            mode = self._resolve_mode(stream_name, modes, req, getattr(self._profile, stream_name))
            if mode is None:
                logger.warning("Device does not provide a %s stream; skipping", stream_name)
                continue
            resolved[stream_name] = mode

        if not resolved:
            raise CameraError("No streams enabled")

        self._pipeline = rs.pipeline()
        rs_config = self._build_rs_config(resolved)
        if (not rs_config.can_resolve(rs.pipeline_wrapper(self._pipeline))
                and "color" in on_depth_sensor and {"color", "depth"} <= set(resolved)
                and resolved["color"] != resolved["depth"]):
            # Color from the depth sensor (D405): fall back to depth's exact mode
            logger.warning("color %dx%d@%d cannot run with depth on the same sensor; using %dx%d@%d",
                           *resolved["color"], *resolved["depth"])
            resolved["color"] = resolved["depth"]
            rs_config = self._build_rs_config(resolved)
        if not rs_config.can_resolve(rs.pipeline_wrapper(self._pipeline)):
            self._pipeline = None
            raise CameraError("Device cannot run this stream combination together: " + ", ".join(
                f"{n} {w}x{h}@{fps}" for n, (w, h, fps) in resolved.items())
                + " (try lower resolution/fps or disable a stream)")
        enabled = list(resolved)
        try:
            pipeline_profile = self._pipeline.start(rs_config)
        except RuntimeError as e:
            self._pipeline = None
            raise CameraError(f"Failed to start pipeline: {e}") from e

        device = pipeline_profile.get_device()
        if "depth" in enabled:
            depth_sensor = device.first_depth_sensor()
            self._device, self._depth_sensor = device, depth_sensor
            # The preset first: it resets other depth options
            self._apply_visual_preset(depth_sensor)
            self._apply_depth_options(device, depth_sensor)
            self._depth_scale = depth_sensor.get_depth_scale()  # after depth_units

        self._align = (rs.align(rs.stream.color)
                       if self.config.align_depth_to_color and {"color", "depth"} <= set(enabled)
                       else None)

        f = self.config.depth_filters
        self._filters = []
        if "depth" in enabled:
            if f.spatial:
                self._filters.append(rs.spatial_filter())
            if f.temporal:
                self._filters.append(rs.temporal_filter())
            if f.hole_filling:
                self._filters.append(rs.hole_filling_filter())

        self._active_streams = []
        self._intrinsics = {}
        for sp in pipeline_profile.get_streams():
            vp = sp.as_video_stream_profile()
            stream_name = next(n for n, (s, _, _) in _STREAMS.items() if s == vp.stream_type())
            self._active_streams.append(ActiveStream(
                name=stream_name, width=vp.width(), height=vp.height(),
                fps=vp.fps(), format=str(vp.format()).split(".")[-1]))
            i = vp.get_intrinsics()
            intr = StreamIntrinsics(width=i.width, height=i.height, fx=i.fx, fy=i.fy,
                                    ppx=i.ppx, ppy=i.ppy, model=str(i.model).split(".")[-1],
                                    coeffs=list(i.coeffs))
            self._intrinsics[stream_name] = rotate_intrinsics(intr, self.config.orientation)
        if self._align is not None:
            # After alignment, depth pixels share the color camera's intrinsics
            self._intrinsics["depth"] = self._intrinsics["color"]

        logger.info("Streaming: %s", ", ".join(
            f"{s.name} {s.width}x{s.height}@{s.fps} {s.format}" for s in self._active_streams))

        for _ in range(self.config.warmup_frames):  # let auto-exposure settle
            self._pipeline.wait_for_frames(5000)

    def _apply_visual_preset(self, depth_sensor) -> None:
        preset = self.config.visual_preset or self._profile.visual_preset
        if not preset or not depth_sensor.supports(rs.option.visual_preset):
            return
        rng = depth_sensor.get_option_range(rs.option.visual_preset)
        available = {}
        for v in range(int(rng.min), int(rng.max) + 1):
            desc = depth_sensor.get_option_value_description(rs.option.visual_preset, v)
            available[desc.lower()] = v
        if preset.lower() in available:
            depth_sensor.set_option(rs.option.visual_preset, available[preset.lower()])
            logger.info("Visual preset: %s", preset)
        else:
            logger.warning("Unknown visual preset %r; available: %s", preset, list(available))

    def set_visual_preset(self, preset: Optional[str]) -> dict[str, Any]:
        if self._depth_sensor is None:
            raise CameraError("Depth is not streaming")
        self.config = self.config.model_copy(update={"visual_preset": preset})
        self._apply_visual_preset(self._depth_sensor)
        # The preset resets depth units, laser power and the depth table
        self._apply_depth_options(self._device, self._depth_sensor)
        self._depth_scale = self._depth_sensor.get_depth_scale()
        return self._device_info["depth_settings"]

    def _set_option(self, sensor, option, value: float, name: str) -> Optional[float]:
        """Set an option clamped to its range; returns the value read back."""
        if not sensor.supports(option):
            logger.warning("Depth sensor does not support %s; skipping", name)
            return None
        rng = sensor.get_option_range(option)
        clamped = min(max(value, rng.min), rng.max)
        if clamped != value:
            logger.warning("%s=%s outside device range [%s, %s]; using %s", name, value, rng.min, rng.max, clamped)
        try:
            sensor.set_option(option, clamped)
        except RuntimeError as e:
            logger.warning("Could not set %s=%s: %s", name, clamped, e)
        return sensor.get_option(option)

    def _apply_depth_options(self, device, depth_sensor) -> None:
        c = self.config
        applied: dict[str, Any] = {"visual_preset": c.visual_preset or self._profile.visual_preset}
        if c.depth_units_m is not None:
            applied["depth_units_m"] = self._set_option(
                depth_sensor, rs.option.depth_units, c.depth_units_m, "depth_units")
        if c.laser_power_mw is not None and not self._profile.has_projector:
            logger.info("%s has no IR projector; ignoring laser_power_mw", self._profile.model)
        elif c.laser_power_mw is not None:
            if depth_sensor.supports(rs.option.emitter_enabled):
                depth_sensor.set_option(rs.option.emitter_enabled, 1)
            applied["laser_power_mw"] = self._set_option(
                depth_sensor, rs.option.laser_power, c.laser_power_mw, "laser_power")
        if c.disparity_shift is not None:
            applied["disparity_shift"] = self._set_disparity_shift(device, c.disparity_shift)
        applied.update(self._apply_exposure(depth_sensor))
        if depth_sensor.supports(rs.option.stereo_baseline):
            self._device_info["stereo_baseline_mm"] = round(float(depth_sensor.get_option(rs.option.stereo_baseline)), 3)
        self._device_info["depth_settings"] = applied
        logger.info("Depth settings: %s", applied)

    def _apply_exposure(self, depth_sensor) -> dict[str, Any]:
        """Apply auto_exposure / exposure_us / gain; returns what the device reports."""
        c = self.config
        if c.auto_exposure is not None and depth_sensor.supports(rs.option.enable_auto_exposure):
            depth_sensor.set_option(rs.option.enable_auto_exposure, 1 if c.auto_exposure else 0)
        out: dict[str, Any] = {}
        auto = (bool(depth_sensor.get_option(rs.option.enable_auto_exposure))
                if depth_sensor.supports(rs.option.enable_auto_exposure) else None)
        if not auto:
            if c.exposure_us is not None:
                self._set_option(depth_sensor, rs.option.exposure, c.exposure_us, "exposure")
            if c.gain is not None:
                self._set_option(depth_sensor, rs.option.gain, c.gain, "gain")
        out["auto_exposure"] = auto
        for name, opt in (("exposure_us", rs.option.exposure), ("gain", rs.option.gain)):
            out[name] = float(depth_sensor.get_option(opt)) if depth_sensor.supports(opt) else None
        return out

    def set_exposure(self, auto_exposure: Optional[bool], exposure_us: Optional[float],
                     gain: Optional[float]) -> dict[str, Any]:
        if self._depth_sensor is None:
            raise CameraError("Depth is not streaming")
        self.config = self.config.model_copy(update=dict(
            auto_exposure=auto_exposure, exposure_us=exposure_us, gain=gain))
        applied = self._apply_exposure(self._depth_sensor)
        self._device_info["depth_settings"] = {**self._device_info.get("depth_settings", {}), **applied}
        return self._device_info["depth_settings"]

    def _set_disparity_shift(self, device, shift: int) -> Optional[int]:
        try:
            adv = rs.rs400_advanced_mode(device)
        except RuntimeError as e:
            logger.warning("Disparity shift needs D400 advanced mode, unavailable: %s", e)
            return None
        if not adv.is_enabled():
            if shift == 0:
                return 0  # the depth table can only differ from 0 in advanced mode
            # Persistent on the device; it re-enumerates, and the capture service reconnects
            logger.warning("Enabling D400 advanced mode for disparity_shift; the camera restarts once")
            adv.toggle_advanced_mode(True)
            raise CameraError("Enabling advanced mode (camera restarting)")
        table = adv.get_depth_table()
        if table.disparityShift != shift:
            table.disparityShift = shift
            adv.set_depth_table(table)
        return int(adv.get_depth_table().disparityShift)

    def stop(self) -> None:
        if self._pipeline is not None:
            try:
                self._pipeline.stop()
            except RuntimeError:
                pass
            self._pipeline = None
        self._device = self._depth_sensor = None

    # ------------------------------------------------------------------ frames

    def get_frames(self, timeout_ms: int = 5000) -> Optional[FrameSet]:
        if self._pipeline is None:
            raise CameraError("Camera not started")
        try:
            frames = self._pipeline.wait_for_frames(timeout_ms)
        except RuntimeError as e:
            raise CameraError(f"No frames from device: {e}") from e
        exposure = gain = None
        raw_depth = frames.get_depth_frame()
        if raw_depth:
            md = rs.frame_metadata_value
            if raw_depth.supports_frame_metadata(md.actual_exposure):
                exposure = float(raw_depth.get_frame_metadata(md.actual_exposure))
            if raw_depth.supports_frame_metadata(md.gain_level):
                gain = float(raw_depth.get_frame_metadata(md.gain_level))

        # Filter before aligning (Intel's recommended order)
        for flt in self._filters:
            frames = flt.process(frames).as_frameset()
        if self._align is not None:
            frames = self._align.process(frames)

        orientation = self.config.orientation
        out = FrameSet(timestamp=time.time(), frame_number=frames.get_frame_number(),
                       depth_aligned_to_color=self._align is not None, exposure_us=exposure, gain=gain)

        color = frames.get_color_frame()
        if color:
            out.color = rotate_image(np.asanyarray(color.get_data()).copy(), orientation)
        depth = frames.get_depth_frame()
        if depth:
            meters = np.asanyarray(depth.get_data()).astype(np.float32) * self._depth_scale
            out.depth = rotate_image(meters, orientation)
        ir = frames.get_infrared_frame(1)
        if ir:
            out.infrared = rotate_image(np.asanyarray(ir.get_data()).copy(), orientation)
        return out

    # ------------------------------------------------------------------ info

    def get_device_info(self) -> dict[str, Any]:
        return {
            **self._device_info,
            "depth_scale": self._depth_scale,
            "profile_notes": self._profile.notes if self._profile else "",
        }

    def get_active_streams(self) -> list[ActiveStream]:
        return list(self._active_streams)

    def get_intrinsics(self) -> dict[str, StreamIntrinsics]:
        return dict(self._intrinsics)

    @property
    def default_depth_range(self) -> tuple[float, float]:
        return self._profile.depth_range_m if self._profile else (0.2, 4.0)
