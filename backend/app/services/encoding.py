"""Turn raw frames into things a browser can display."""
from __future__ import annotations

import base64
from typing import Optional

import cv2
import numpy as np

COLORMAPS = {
    "turbo": cv2.COLORMAP_TURBO,
    "jet": cv2.COLORMAP_JET,
    "viridis": cv2.COLORMAP_VIRIDIS,
    "inferno": cv2.COLORMAP_INFERNO,
    "bone": cv2.COLORMAP_BONE,
}


def colorize_depth(depth_m: np.ndarray, min_m: float, max_m: float, colormap: str) -> np.ndarray:
    """Map depth to a color image with a *fixed* range, so colors mean the same
    distance frame to frame. Near = warm, far = cool; invalid (0) pixels are black."""
    span = max(max_m - min_m, 1e-6)
    norm = np.clip((depth_m - min_m) / span, 0.0, 1.0)
    img = cv2.applyColorMap(((1.0 - norm) * 255).astype(np.uint8),
                            COLORMAPS.get(colormap, cv2.COLORMAP_TURBO))
    img[depth_m <= 0] = 0
    return img


def encode_jpeg_b64(image: np.ndarray, quality: int) -> str:
    ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("JPEG encode failed")
    return base64.b64encode(buf).decode("ascii")


def median_depth(depth_m: np.ndarray, x: int, y: int, radius: int = 2) -> Optional[float]:
    """Median of valid depth in a (2r+1)² patch — single pixels are too noisy."""
    h, w = depth_m.shape
    if not (0 <= x < w and 0 <= y < h):
        return None
    patch = depth_m[max(0, y - radius):y + radius + 1, max(0, x - radius):x + radius + 1]
    valid = patch[patch > 0]
    return float(np.median(valid)) if valid.size else None


def depth_stats(depth_m: np.ndarray) -> dict:
    valid = depth_m[depth_m > 0]
    h, w = depth_m.shape
    return {
        "valid_fraction": round(float(valid.size) / depth_m.size, 4),
        "min_m": round(float(valid.min()), 4) if valid.size else None,
        "max_m": round(float(valid.max()), 4) if valid.size else None,
        "center_m": median_depth(depth_m, w // 2, h // 2, radius=5),
    }
