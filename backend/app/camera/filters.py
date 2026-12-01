"""Depth filters that run in numpy/OpenCV instead of librealsense.

librealsense's post-processing filters (``rs.spatial_filter`` in particular)
hold Python's GIL while they run. At 1280×720 the spatial filter kept it for
most of every frame, so the live volume computation, which needs the GIL
between numpy calls, got about one frame a second. OpenCV releases the GIL
inside its functions, so this filter runs alongside everything else.
"""
from __future__ import annotations

import cv2
import numpy as np


def smooth_depth(depth: np.ndarray, radius_px: int, edge_m: float) -> np.ndarray:
    """Edge-preserving (bilateral) smoothing of float32 metre depth, 0 = invalid.

    Neighbours within ``radius_px`` are averaged with weights that fall off with
    their depth difference (Gaussian, sigma ``edge_m``), so noise is smoothed but
    depth steps much larger than ``edge_m`` stay sharp. Invalid pixels (0) are
    tens of centimetres from any real depth, so they get no weight and are not
    pulled into their neighbours; they stay 0 (this is not hole filling).
    """
    if depth.dtype != np.float32:
        depth = depth.astype(np.float32)
    out = cv2.bilateralFilter(depth, 2 * radius_px + 1, float(edge_m), float(radius_px))
    out[depth <= 0] = 0
    return out
