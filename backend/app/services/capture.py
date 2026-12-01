"""Background camera capture with automatic reconnect.

A single ``CaptureService`` owns the camera. It runs one thread that opens the
camera, pulls frames into a lock-protected "latest frame" slot, and on any
device error closes the camera and retries every ``reconnect_interval_s``.
Everything else (REST, WebSocket) only reads from it.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Optional

from app.camera.base import CameraError, CameraInterface, FrameSet, NoDeviceError
from app.camera.factory import create_camera
from app.camera.filters import smooth_depth
from app.config import AppConfig, DisplayConfig, save_config
from app.services.encoding import colorize_depth, depth_stats, encode_jpeg_b64

logger = logging.getLogger(__name__)


@dataclass
class EncodedFrame:
    frame_number: int
    message: dict[str, Any]


class CaptureService:
    def __init__(self, config: AppConfig):
        self._config = config
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

        # guarded by _lock
        self._camera: Optional[CameraInterface] = None
        self._state = "stopped"  # stopped | connecting | streaming | waiting_for_device | error
        self._error: Optional[str] = None
        self._latest: Optional[FrameSet] = None
        self._frames_captured = 0
        self._fps = 0.0
        self._started_at: Optional[float] = None
        self._encoded: Optional[EncodedFrame] = None
        self._encoded_key: Optional[tuple] = None

    # ------------------------------------------------------------------ control

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="capture", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)
        self._thread = None
        with self._lock:
            self._state = "stopped"

    def restart(self, config: AppConfig) -> None:
        """Apply a new configuration by reopening the camera."""
        self.stop()
        with self._lock:
            self._config = config
            self._latest = None
            self._encoded = None
        self.start()

    def update_display(self, display: DisplayConfig) -> None:
        """Display settings apply immediately, without reopening the camera."""
        with self._lock:
            self._config = self._config.model_copy(update={"display": display})
            self._encoded = None

    def set_visual_preset(self, preset: Optional[str], persist: bool = True) -> Optional[dict[str, Any]]:
        """Switch the depth preset live, without reopening the camera. Returns
        the applied depth settings (None if the camera is not open; the preset
        then applies on the next open)."""
        with self._lock:
            cam = self._camera
            new = self._config.with_camera(
                self._config.camera.model_copy(update={"visual_preset": preset}))
        applied = cam.set_visual_preset(preset) if cam is not None else None
        with self._lock:
            self._config = new
        if persist:
            save_config(new)
        return applied

    def set_exposure(self, auto_exposure: Optional[bool], exposure_us: Optional[float],
                     gain: Optional[float], persist: bool = True) -> Optional[dict[str, Any]]:
        """Change the stereo exposure live (see CameraConfig.auto_exposure).
        Returns the applied settings, or None if the camera is not open."""
        update = dict(auto_exposure=auto_exposure, exposure_us=exposure_us, gain=gain)
        with self._lock:
            cam = self._camera
            new = self._config.with_camera(self._config.camera.model_copy(update=update))
        applied = cam.set_exposure(auto_exposure, exposure_us, gain) if cam is not None else None
        with self._lock:
            self._config = new
        if persist:
            save_config(new)
        return applied

    @property
    def config(self) -> AppConfig:
        with self._lock:
            return self._config

    # ------------------------------------------------------------------ thread

    def _set_state(self, state: str, error: Optional[str] = None) -> None:
        with self._lock:
            if state != self._state or error != self._error:
                log = logger.error if state == "error" else logger.info
                log("Camera state: %s%s", state, f" ({error})" if error else "")
            self._state, self._error = state, error

    def _run(self) -> None:
        while not self._stop.is_set():
            cam_cfg = self.config.camera
            camera: Optional[CameraInterface] = None
            try:
                self._set_state("connecting")
                camera = create_camera(cam_cfg)
                camera.start()
                with self._lock:
                    self._camera = camera
                    self._started_at = time.time()
                    self._fps = 0.0
                self._set_state("streaming")
                self._capture_loop(camera, cam_cfg)
            except NoDeviceError as e:
                self._set_state("waiting_for_device", str(e))
            except (CameraError, RuntimeError, ValueError) as e:
                msg = str(e)
                if "busy" in msg.lower():
                    msg += " — another process or container is probably using the camera"
                self._set_state("error", msg)
            except Exception as e:  # never let the thread die silently
                logger.exception("Unexpected capture error")
                self._set_state("error", repr(e))
            finally:
                if camera is not None:
                    camera.stop()
                with self._lock:
                    self._camera = None
            self._stop.wait(cam_cfg.reconnect_interval_s)

    def _capture_loop(self, camera: CameraInterface, cam_cfg) -> None:
        last = time.monotonic()
        f = cam_cfg.depth_filters
        while not self._stop.is_set():
            frames = camera.get_frames(timeout_ms=5000)
            if frames is None:
                continue
            if f.smoothing and frames.depth is not None:
                frames.depth = smooth_depth(frames.depth, f.smoothing_radius_px, f.smoothing_edge_mm / 1000)
            now = time.monotonic()
            dt, last = now - last, now
            with self._lock:
                self._latest = frames
                self._frames_captured += 1
                if dt > 0:
                    self._fps = 1 / dt if self._fps == 0 else 0.9 * self._fps + 0.1 / dt

    # ------------------------------------------------------------------ readers

    def latest(self) -> Optional[FrameSet]:
        with self._lock:
            return self._latest

    def depth_range(self) -> tuple[float, float]:
        with self._lock:
            d = self._config.display
            default = self._camera.default_depth_range if self._camera else (0.2, 4.0)
        return (d.depth_min_m if d.depth_min_m is not None else default[0],
                d.depth_max_m if d.depth_max_m is not None else default[1])

    def encoded_latest(self) -> Optional[EncodedFrame]:
        """Latest frame as a WebSocket message. Encoded once per frame and
        shared by all clients."""
        frames = self.latest()
        if frames is None:
            return None
        display = self.config.display
        key = (frames.frame_number, frames.timestamp)
        with self._lock:
            if self._encoded is not None and self._encoded_key == key:
                return self._encoded

        q = display.jpeg_quality
        dmin, dmax = self.depth_range()
        images: dict[str, str] = {}
        if frames.color is not None:
            images["color"] = encode_jpeg_b64(frames.color, q)
        if frames.depth is not None:
            images["depth"] = encode_jpeg_b64(
                colorize_depth(frames.depth, dmin, dmax, display.depth_colormap), q)
        if frames.infrared is not None:
            images["infrared"] = encode_jpeg_b64(frames.infrared, q)

        msg = {
            "type": "frame",
            "frame_number": frames.frame_number,
            "timestamp": frames.timestamp,
            "images": images,
            "sizes": {
                name: list(getattr(frames, name).shape[1::-1])
                for name in ("color", "depth", "infrared") if getattr(frames, name) is not None
            },
            "depth_aligned_to_color": frames.depth_aligned_to_color,
            "depth_range_m": [dmin, dmax],
            "depth_colormap": display.depth_colormap,
            "depth_stats": depth_stats(frames.depth) if frames.depth is not None else None,
        }
        encoded = EncodedFrame(frames.frame_number, msg)
        with self._lock:
            self._encoded, self._encoded_key = encoded, key
        return encoded

    def status(self) -> dict[str, Any]:
        with self._lock:
            cam = self._camera
            return {
                "state": self._state,
                "error": self._error,
                "camera_type": self._config.camera.type,
                "camera_name": self._config.active_camera,
                "fps": round(self._fps, 1),
                "frames_captured": self._frames_captured,
                "uptime_s": round(time.time() - self._started_at, 1)
                if cam and self._started_at else None,
                "device": cam.get_device_info() if cam else None,
                "streams": [s.to_dict() for s in cam.get_active_streams()] if cam else [],
                "default_depth_range_m": list(cam.default_depth_range) if cam else None,
                # Actual exposure of the latest frame (frame metadata), when the camera reports it
                "exposure": None if self._latest is None or self._latest.exposure_us is None else {
                    "exposure_us": self._latest.exposure_us, "gain": self._latest.gain},
            }

    def intrinsics(self) -> dict[str, Any]:
        with self._lock:
            cam = self._camera
            return {k: v.to_dict() for k, v in cam.get_intrinsics().items()} if cam else {}
