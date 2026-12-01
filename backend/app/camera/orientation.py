"""Rotation helpers for cameras mounted at 90° increments."""
from __future__ import annotations

from dataclasses import replace

import cv2
import numpy as np

from app.camera.base import StreamIntrinsics

_CV_ROTATIONS = {
    90: cv2.ROTATE_90_CLOCKWISE,
    180: cv2.ROTATE_180,
    270: cv2.ROTATE_90_COUNTERCLOCKWISE,
}


def rotate_image(image: np.ndarray, orientation: int) -> np.ndarray:
    if orientation == 0:
        return image
    return cv2.rotate(image, _CV_ROTATIONS[orientation])


def rotate_intrinsics(intr: StreamIntrinsics, orientation: int) -> StreamIntrinsics:
    """Intrinsics of the rotated image, so pixel→3D stays consistent."""
    w, h = intr.width, intr.height
    if orientation == 0:
        return intr
    if orientation == 90:  # (x, y) -> (h-1-y, x)
        return replace(intr, width=h, height=w, fx=intr.fy, fy=intr.fx,
                       ppx=h - 1 - intr.ppy, ppy=intr.ppx)
    if orientation == 180:
        return replace(intr, ppx=w - 1 - intr.ppx, ppy=h - 1 - intr.ppy)
    if orientation == 270:  # (x, y) -> (y, w-1-x)
        return replace(intr, width=h, height=w, fx=intr.fy, fy=intr.fx,
                       ppx=intr.ppy, ppy=w - 1 - intr.ppx)
    raise ValueError(f"Unsupported orientation: {orientation}")
