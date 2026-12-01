"""Camera registry. Add new camera backends here."""
from __future__ import annotations

from typing import Any, Callable

from app.camera.base import CameraInterface
from app.config import CameraConfig


def _realsense(config: CameraConfig) -> CameraInterface:
    from app.camera.realsense import RealSenseCamera  # lazy: pyrealsense2 is heavy
    return RealSenseCamera(config)


def _mock(config: CameraConfig) -> CameraInterface:
    from app.camera.mock import MockCamera
    return MockCamera(config)


CAMERA_REGISTRY: dict[str, Callable[[CameraConfig], CameraInterface]] = {
    "realsense": _realsense,
    "mock": _mock,
}


def create_camera(config: CameraConfig) -> CameraInterface:
    try:
        factory = CAMERA_REGISTRY[config.type]
    except KeyError:
        raise ValueError(f"Unknown camera type {config.type!r}; "
                         f"options: {sorted(CAMERA_REGISTRY)}") from None
    return factory(config)


def list_devices(camera_type: str) -> list[dict[str, Any]]:
    if camera_type == "realsense":
        from app.camera.realsense import RealSenseCamera
        return RealSenseCamera.list_devices()
    if camera_type == "mock":
        return [{"name": "Mock Camera", "serial_number": "MOCK0001", "model": "mock"}]
    return []
