"""Camera abstraction shared by every camera backend."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

import numpy as np


@dataclass
class StreamIntrinsics:
    """Pinhole intrinsics for one stream (pixels)."""

    width: int
    height: int
    fx: float
    fy: float
    ppx: float
    ppy: float
    model: str = "none"
    coeffs: list[float] = field(default_factory=lambda: [0.0] * 5)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ActiveStream:
    """A stream as it is actually running on the device."""

    name: str  # color | depth | infrared
    width: int
    height: int
    fps: int
    format: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FrameSet:
    """One synchronized capture from the camera.

    - ``color``: BGR uint8 (H, W, 3)
    - ``depth``: float32 meters (H, W); 0 means no data. Aligned to color when
      ``depth_aligned_to_color`` is true.
    - ``infrared``: uint8 (H, W)
    """

    timestamp: float
    frame_number: int
    color: Optional[np.ndarray] = None
    depth: Optional[np.ndarray] = None
    infrared: Optional[np.ndarray] = None
    depth_aligned_to_color: bool = False
    # Actual stereo exposure and gain of this frame (frame metadata), when known
    exposure_us: Optional[float] = None
    gain: Optional[float] = None


class CameraError(RuntimeError):
    """Raised when a camera cannot be opened or stops delivering frames."""


class NoDeviceError(CameraError):
    """Raised when no matching device is connected."""


class CameraInterface(ABC):
    """Interface every camera implementation must provide.

    Implementations are registered in ``app.camera.factory.CAMERA_REGISTRY``.
    """

    @abstractmethod
    def start(self) -> None:
        """Open the device and start streaming. Raises ``CameraError``."""

    @abstractmethod
    def stop(self) -> None:
        """Stop streaming and release the device. Must be safe to call twice."""

    @abstractmethod
    def get_frames(self, timeout_ms: int = 5000) -> Optional[FrameSet]:
        """Block for the next frame set. Raises ``CameraError`` on device loss."""

    @abstractmethod
    def get_device_info(self) -> dict[str, Any]:
        """Name, serial, firmware, detected model, etc."""

    @abstractmethod
    def get_active_streams(self) -> list[ActiveStream]:
        """Streams that are actually running (after resolution/fallback)."""

    @abstractmethod
    def get_intrinsics(self) -> dict[str, StreamIntrinsics]:
        """Intrinsics per stream name, *after* orientation is applied."""

    def set_visual_preset(self, preset: Optional[str]) -> dict[str, Any]:
        """Change the depth preset while streaming; returns the applied depth
        settings. Cameras without presets raise ``NotImplementedError``."""
        raise NotImplementedError("This camera has no depth presets")

    def set_exposure(self, auto_exposure: Optional[bool], exposure_us: Optional[float],
                     gain: Optional[float]) -> dict[str, Any]:
        """Change the stereo exposure while streaming; returns the applied
        settings. Cameras without exposure control raise ``NotImplementedError``."""
        raise NotImplementedError("This camera has no exposure control")

    @property
    @abstractmethod
    def default_depth_range(self) -> tuple[float, float]:
        """Sensible (min, max) meters for visualising depth on this model."""
