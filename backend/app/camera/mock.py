"""Synthetic camera for developing the UI without hardware (``camera.type: mock``)."""
from __future__ import annotations

import math
import time
from typing import Any, Optional

import cv2
import numpy as np

from app.camera.base import ActiveStream, CameraInterface, FrameSet, StreamIntrinsics
from app.camera.orientation import rotate_image, rotate_intrinsics
from app.camera.scene import BowlScene, PanScene
from app.config import CameraConfig

MOCK_CYCLE_S = 40.0
MOCK_MAX_ML = 700.0


class MockCamera(CameraInterface):
    def __init__(self, config: CameraConfig):
        self.config = config
        s = config.streams
        self.width = s.color.width or s.depth.width or 640
        self.height = s.color.height or s.depth.height or 480
        self.fps = s.color.fps or s.depth.fps or 15  # rendering the scene is not free
        self._frame_number = 0
        self._started = False
        self._next_frame = 0.0
        # Pan: turned a little, so detection has to find the rotation
        self._scene = PanScene(angle_deg=8.0) if config.mock_scene == "pan" else BowlScene()
        self._rng = np.random.default_rng()
        f = self.width * 0.9
        # Unrotated intrinsics, for rendering
        self._intrinsics = StreamIntrinsics(self.width, self.height, f, f, self.width / 2, self.height / 2)

    def start(self) -> None:
        self._started = True
        self._next_frame = time.monotonic()

    def stop(self) -> None:
        self._started = False

    def get_frames(self, timeout_ms: int = 5000) -> Optional[FrameSet]:
        # Pace to the configured fps like a real device would
        self._next_frame += 1 / self.fps
        delay = self._next_frame - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        else:
            self._next_frame = time.monotonic()
        self._frame_number += 1

        t = time.time()
        # A 32 oz bowl (or a brownie pan), below the camera, that fills and empties on a 40 s cycle.
        # It stays empty for half the cycle, long enough to scan the empty bowl.
        level = max(0.0, math.sin(2 * math.pi * t / MOCK_CYCLE_S))
        self._scene.fill_height_m = self._scene.fill_height_for(level * MOCK_MAX_ML * 1e-6)
        clean, label = self._scene.render(self._intrinsics)
        depth = clean + self._rng.normal(0, 0.0005, clean.shape).astype(np.float32)  # 0.5 mm noise
        depth[self._rng.random(depth.shape) < 0.01] = 0  # 1% holes

        # BGR: wood table, grey rim, white bowl, rice-coloured fill
        palette = np.array([[60, 100, 150], [170, 170, 170], [235, 235, 235], [170, 215, 235]], np.uint8)
        color = palette[label]
        shade = np.clip(1.3 - (clean - clean.min()) * 4, 0.6, 1.0)[..., None]  # deeper = darker
        color = (color * shade).astype(np.uint8)
        cv2.putText(color, f"MOCK  #{self._frame_number}  true fill {self._scene.fill_volume_m3 * 1e6:.0f} ml",
                    (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
        ir = cv2.cvtColor(color, cv2.COLOR_BGR2GRAY)

        o = self.config.orientation
        s = self.config.streams
        return FrameSet(
            timestamp=t,
            frame_number=self._frame_number,
            color=rotate_image(color, o) if s.color.enabled else None,
            depth=rotate_image(depth, o) if s.depth.enabled else None,
            infrared=rotate_image(ir, o) if s.infrared.enabled else None,
            depth_aligned_to_color=True,
        )

    def get_device_info(self) -> dict[str, Any]:
        return {"name": "Mock Camera", "serial_number": "MOCK0001", "model": "mock",
                "firmware_version": None, "product_id": None, "usb_type": None,
                "depth_scale": 0.001, "profile_notes": f"Synthetic {self.config.mock_scene} scene",
                "depth_settings": {"visual_preset": self.config.visual_preset}}

    def set_visual_preset(self, preset: Optional[str]) -> dict[str, Any]:
        self.config = self.config.model_copy(update={"visual_preset": preset})  # no effect on synthetic depth
        return {"visual_preset": preset}

    def set_exposure(self, auto_exposure, exposure_us, gain) -> dict[str, Any]:
        self.config = self.config.model_copy(update=dict(
            auto_exposure=auto_exposure, exposure_us=exposure_us, gain=gain))  # no effect on synthetic depth
        return {"auto_exposure": auto_exposure, "exposure_us": exposure_us, "gain": gain}

    def get_active_streams(self) -> list[ActiveStream]:
        s = self.config.streams
        fmts = {"color": "bgr8", "depth": "z16", "infrared": "y8"}
        return [ActiveStream(n, self.width, self.height, self.fps, fmts[n])
                for n in ("color", "depth", "infrared") if getattr(s, n).enabled]

    def get_intrinsics(self) -> dict[str, StreamIntrinsics]:
        intr = rotate_intrinsics(self._intrinsics, self.config.orientation)
        return {s.name: intr for s in self.get_active_streams()}

    @property
    def default_depth_range(self) -> tuple[float, float]:
        return (0.3, 0.6)
