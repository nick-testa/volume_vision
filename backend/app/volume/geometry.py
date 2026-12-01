"""Pure numpy volume geometry.

Volume between two surfaces seen by a pinhole camera
----------------------------------------------------
The pixel at normalized image coordinates ``x = (u - ppx) / fx``,
``y = (v - ppy) / fy`` looks along the ray ``(x, y, 1)``. It subtends the solid
angle ``dω = (1/fx)(1/fy) / (1 + x² + y²)^{3/2}``, and a surface point at
z-depth ``z`` lies at range ``r = z·√(1 + x² + y²)``. The volume of that
pixel's cone between ranges ``r1 < r0`` is ``dω·(r0³ − r1³)/3``. Substituting,
the ray angle cancels:

    V_pixel = (z0³ − z1³) / (3·fx·fy)

Summed over the bowl's pixels, with ``z0`` from the empty-bowl scan and ``z1``
from the current frame, this is the volume between the two surfaces. It needs
no plane fit and does not depend on camera tilt. It measures what the camera
can see: material hidden under an overhang, or bowl interior hidden behind the
rim, is not counted.

Column model (optional)
-----------------------
The cone model counts everything between the visible surface and the reference
along each line of sight. Behind a steep wall that includes air the camera
cannot see into: the "shadow" a vertical-sided object casts away from the
optical axis. A 25 mm block 48 cm below a D415 reads about 6% high from that
alone, and taller or steeper objects read higher still. The column model
instead counts the column straight down (along the optical axis) beneath each
visible point, using the pixel's footprint at the surface's own depth:

    V_pixel = (z0 − z1) · z1² / (fx·fy)

That is exact for a steep-sided object standing on a flat reference (bench
checks with blocks on the table). It is NOT right for food in a bowl: each
pixel's reference depth ``z0`` is where its line of sight meets the empty bowl,
which near the walls is the wall rather than the floor directly below, so those
columns come out short. In a flat-floored 32 oz bowl that reads 2% low at a
quarter fill and 9% low when full, where the cone model is exact. It also
depends on tilt (its columns run along the optical axis, not gravity). The cone
model therefore stays the default; use the column model to check bench objects.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass
from typing import Optional

import cv2
import numpy as np

# Below this many valid pixels, the ring around the bowl is too small to
# estimate depth drift from
MIN_RING_PIXELS = 50
# A ring pixel differing from the empty scan by more than this counts as changed
RING_CHANGE_M = 0.005
# Rectangular ROIs: width of the band around the rectangle used as the drift
# ring, as a fraction of its shorter side (about the ring area an ellipse's
# corners give a round bowl)
RING_BAND_FRACTION = 0.06
MIN_RING_BAND_PX = 6
# Nothing inside the bowl region can lie much farther from the camera than the
# deepest real surface: the table a bowl stands on (median of the ring), or
# the floor of a pan whose ring lies on its rim, or is out of view (90th
# percentile of the empty scan inside; the floor is most of a pan). Depth more
# than this beyond the deeper of the two is a stereo mismatch, e.g. a
# reflection in shiny metal on a passive camera like the D405, and is treated
# as a hole. It matters because a pixel's volume grows with depth cubed: one
# bogus 3 m pixel over a 0.3 m bowl adds ~20 ml.
FAR_TOLERANCE_M = 0.02
FAR_INSIDE_PERCENTILE = 90
# fill_enclosed_holes: holes up to this many px across take the neighbour mean;
# larger ones get a plane fitted to a ring this wide around them
ENCLOSED_SMALL_RADIUS = 6
ENCLOSED_RING_PX = 6


@dataclass
class Rect:
    x: int
    y: int
    width: int
    height: int

    def clipped(self, width: int, height: int) -> "Rect":
        x0, y0 = max(0, self.x), max(0, self.y)
        x1, y1 = min(width, self.x + self.width), min(height, self.y + self.height)
        return Rect(x0, y0, max(0, x1 - x0), max(0, y1 - y0))

    def crop(self, image: np.ndarray) -> np.ndarray:
        return image[self.y:self.y + self.height, self.x:self.x + self.width]


@dataclass
class VolumeEstimate:
    volume_m3: float
    n_pixels: int  # pixels inside the bowl ellipse with a valid reference depth
    valid_fraction: float  # of those, the fraction with valid current depth (before hole filling)
    offset_m: Optional[float]  # median (current − reference) on the ring around the bowl
    ring_changed_fraction: Optional[float]  # ring pixels differing by > RING_CHANGE_M after the offset
    max_height_m: float  # P99 of (reference − current) inside the bowl, along the optical axis
    rejected_far: int = 0  # bowl pixels whose depth (reference or current) was beyond the table, treated as holes


def ellipse_mask(width: int, height: int) -> np.ndarray:
    """Boolean mask of the ellipse inscribed in a ``width × height`` rectangle."""
    ys, xs = np.mgrid[0:height, 0:width]
    nx = (xs + 0.5 - width / 2) / (width / 2)
    ny = (ys + 0.5 - height / 2) / (height / 2)
    return nx * nx + ny * ny <= 1.0


@dataclass
class Region:
    """Where the volume is summed, and the ring around it used for drift.
    ``inside`` and ``ring`` are boolean masks the size of ``rect`` (a crop,
    already clipped to the image)."""

    rect: Rect
    inside: np.ndarray
    ring: np.ndarray


def ellipse_region(rect: Rect, image_width: int, image_height: int) -> Region:
    """Round bowl: the ellipse inscribed in ``rect``; the ring is the corners."""
    r = rect.clipped(image_width, image_height)
    inside = ellipse_mask(r.width, r.height)
    return Region(r, inside, ~inside)


def rotated_rect_mask(xs: np.ndarray, ys: np.ndarray, cx: float, cy: float, width: float,
                      height: float, angle_deg: float) -> np.ndarray:
    """Pixel centres (xs + 0.5, ys + 0.5) inside a ``width × height`` rectangle
    centred on (cx, cy), its width axis turned ``angle_deg`` from +x towards +y."""
    a = np.radians(angle_deg)
    dx, dy = xs + 0.5 - cx, ys + 0.5 - cy
    u = dx * np.cos(a) + dy * np.sin(a)
    v = -dx * np.sin(a) + dy * np.cos(a)
    return (np.abs(u) <= width / 2) & (np.abs(v) <= height / 2)


def rect_region(cx: float, cy: float, width: float, height: float, angle_deg: float,
                image_width: int, image_height: int, band_px: Optional[float] = None) -> Region:
    """Rectangular pan: the (rotated) rectangle itself; the ring is a band
    ``band_px`` wide around it (default from ``RING_BAND_FRACTION``)."""
    if band_px is None:
        band_px = max(MIN_RING_BAND_PX, RING_BAND_FRACTION * min(width, height))
    a = np.radians(angle_deg)
    ow, oh = width + 2 * band_px, height + 2 * band_px
    hx = abs(ow / 2 * np.cos(a)) + abs(oh / 2 * np.sin(a))
    hy = abs(ow / 2 * np.sin(a)) + abs(oh / 2 * np.cos(a))
    x0, y0 = int(np.floor(cx - hx)), int(np.floor(cy - hy))
    r = Rect(x0, y0, int(np.ceil(cx + hx)) - x0, int(np.ceil(cy + hy)) - y0).clipped(image_width, image_height)
    ys, xs = np.mgrid[r.y:r.y + r.height, r.x:r.x + r.width]
    inside = rotated_rect_mask(xs, ys, cx, cy, width, height, angle_deg)
    outer = rotated_rect_mask(xs, ys, cx, cy, ow, oh, angle_deg)
    return Region(r, inside, outer & ~inside)


VOLUME_MODELS = ("cone", "column")


def column_volume_m3(z_ref: np.ndarray, z_cur: np.ndarray, fx: float, fy: float) -> float:
    """Volume of the columns straight down beneath the current surface (see the
    module docstring). Positive when the current surface is nearer the camera."""
    z0 = z_ref.astype(np.float64)
    z1 = z_cur.astype(np.float64)
    return float(((z0 - z1) * z1 * z1).sum() / (fx * fy))


def cone_volume_m3(z_ref: np.ndarray, z_cur: np.ndarray, fx: float, fy: float) -> float:
    """Volume between two depth surfaces over the same pixels (see module docstring).
    Positive when the current surface is nearer the camera than the reference."""
    z0 = z_ref.astype(np.float64)
    z1 = z_cur.astype(np.float64)
    return float((z0 ** 3 - z1 ** 3).sum() / (3.0 * fx * fy))


def fill_holes(depth_m: np.ndarray, radius: int = 5, passes: int = 3,
               deep_bias: float = 0.0) -> np.ndarray:
    """Fill invalid (0) pixels from the valid pixels in a ``(2·radius+1)²``
    window. Each pass fills holes up to about ``radius`` pixels further in;
    larger holes stay 0.

    ``deep_bias`` blends what a hole takes: 0 is the mean of its neighbours
    (normalized convolution), 1 is the deepest neighbour, and values between mix
    the two linearly. Stereo cameras lose depth beside steep edges, where a hole
    has the top surface on one side and the floor on the other; the mean fills it
    halfway up and adds volume, while the deepest neighbour fills it at the floor.
    """
    bias = float(np.clip(deep_bias, 0.0, 1.0))
    out = depth_m.astype(np.float32).copy()
    k = (2 * radius + 1, 2 * radius + 1)
    kernel = np.ones(k, np.uint8)
    for _ in range(passes):
        holes = out <= 0
        if not holes.any() or holes.all():
            break
        valid = (~holes).astype(np.float32)
        total = cv2.blur(out * valid, k, borderType=cv2.BORDER_REFLECT)
        count = cv2.blur(valid, k, borderType=cv2.BORDER_REFLECT)
        fill = holes & (count > 1e-6)
        value = total[fill] / count[fill]
        if bias > 0:
            # Invalid pixels are 0, so a max filter only ever picks a valid one
            deepest = cv2.dilate(out, kernel, borderType=cv2.BORDER_REFLECT)[fill]
            value = (1.0 - bias) * value + bias * deepest
        out[fill] = value
    return out


def fill_enclosed_holes(depth_m: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Fill every hole (0) that valid depth surrounds, however large, from its
    surroundings; holes touching the image border stay 0. Returns the filled
    depth and the mask of filled pixels.

    For the tare (reference) scan: a pixel with no reference depth is left out
    of the volume sum, so without this, material landing on a glare spot of an
    empty steel pan would never count. Holes on the border are left alone: the
    D405's left blind band (``fx × baseline / z`` px wide) never has depth.
    Small holes take their neighbours' mean; each larger one gets the plane
    fitted to the ring of depth around it (exact on a flat floor, tilted or not).
    """
    holes = depth_m <= 0
    if not holes.any():
        return depth_m, holes
    _, lab = cv2.connectedComponents(holes.astype(np.uint8), connectivity=8)
    border = np.unique(np.r_[lab[0], lab[-1], lab[:, 0], lab[:, -1]])
    enclosed = holes & ~np.isin(lab, border[border > 0])
    if not enclosed.any():
        return depth_m, enclosed
    out = depth_m.astype(np.float32).copy()
    small = fill_holes(out, ENCLOSED_SMALL_RADIUS, passes=1)
    # Holes the neighbour mean filled completely are small: take that
    n, lab, stats, _ = cv2.connectedComponentsWithStats(enclosed.astype(np.uint8), connectivity=8)
    h, w = out.shape
    kernel = np.ones((2 * ENCLOSED_RING_PX + 1,) * 2, np.uint8)
    done = np.zeros_like(enclosed)
    for i in range(1, n):
        x, y, bw, bh, area = stats[i]
        x0, y0 = max(0, x - ENCLOSED_RING_PX), max(0, y - ENCLOSED_RING_PX)
        x1, y1 = min(w, x + bw + ENCLOSED_RING_PX), min(h, y + bh + ENCLOSED_RING_PX)
        comp = lab[y0:y1, x0:x1] == i
        if max(bw, bh) <= ENCLOSED_SMALL_RADIUS:
            got = comp & (small[y0:y1, x0:x1] > 0)
            out[y0:y1, x0:x1][got] = small[y0:y1, x0:x1][got]
            done[y0:y1, x0:x1] |= got
            continue
        z = depth_m[y0:y1, x0:x1]
        ring = cv2.dilate(comp.astype(np.uint8), kernel).astype(bool) & (z > 0)
        if ring.sum() < 10:
            continue
        ys, xs = np.nonzero(ring)
        a = np.c_[xs, ys, np.ones(xs.size)]
        coef, *_ = np.linalg.lstsq(a, z[ring], rcond=None)
        r = a @ coef - z[ring]
        keep = np.abs(r) < max(0.003, 3 * float(np.std(r)))  # drop stray far/near pixels
        if keep.sum() >= 10:
            coef, *_ = np.linalg.lstsq(a[keep], z[ring][keep], rcond=None)
        cy, cx = np.nonzero(comp)
        vals = coef[0] * cx + coef[1] * cy + coef[2]
        ok = vals > 0
        out[y0:y1, x0:x1][cy[ok], cx[ok]] = vals[ok]
        done[y0:y1, x0:x1][cy[ok], cx[ok]] = True
    return out, done


SURFACE_TILT_START_M = 0.05  # initial inlier band around the median depth


def _fit_plane(depth_m: np.ndarray, fx: float, fy: float, ppx: float, ppy: float,
               mask: np.ndarray, max_points: int = 50_000):
    """Robust plane z = a·X + b·Y + c through the 3D points under ``mask``.
    Returns (coef, residuals of the inliers in m) or None if too few points."""
    v, u = np.nonzero(mask & (depth_m > 0))
    if u.size < 100:
        return None
    step = max(1, u.size // max_points)
    u, v = u[::step].astype(np.float64), v[::step].astype(np.float64)
    z = depth_m[v.astype(int), u.astype(int)].astype(np.float64)
    x, y = (u - ppx) / fx * z, (v - ppy) / fy * z
    # Start from points near the median depth: a few reflections metres away
    # would otherwise drag the first least-squares fit anywhere
    keep = np.abs(z - np.median(z)) < SURFACE_TILT_START_M
    if keep.sum() < 50:
        return None
    for _ in range(6):
        a = np.c_[x[keep], y[keep], np.ones(int(keep.sum()))]
        coef, *_ = np.linalg.lstsq(a, z[keep], rcond=None)
        r = coef[0] * x + coef[1] * y + coef[2] - z
        keep = np.abs(r) < max(0.003, 3 * float(np.std(r[keep])))
        if keep.sum() < 50:
            return None
    return coef, r[keep]


def surface_tilt(depth_m: np.ndarray, fx: float, fy: float, ppx: float, ppy: float,
                 mask: np.ndarray) -> Optional[tuple[float, float]]:
    """Tilt of the plane fitted to the depth under ``mask`` (full-image bool),
    relative to the camera: (degrees from square-on, direction in the image
    towards which it gets farther: 0 = right, 90 = down, ±180 = left, -90 = up).
    Robust to walls and stray pixels at the edge of the mask. None if too few points.

    Informational only: the volume is exact at any tilt and needs no correction.
    """
    fit = _fit_plane(depth_m, fx, fy, ppx, ppy, mask)
    if fit is None:
        return None
    gx, gy = float(fit[0][0]), float(fit[0][1])
    return float(np.degrees(np.arctan(np.hypot(gx, gy)))), float(np.degrees(np.arctan2(gy, gx)))


def plane_fit_rms(depth_m: np.ndarray, fx: float, fy: float, ppx: float, ppy: float,
                  mask: np.ndarray) -> Optional[float]:
    """RMS distance (m, along z) of the depth under ``mask`` from its best-fit
    plane, outliers excluded: the depth noise measure of Intel's tuning guide."""
    fit = _fit_plane(depth_m, fx, fy, ppx, ppy, mask)
    return None if fit is None else float(np.sqrt(np.mean(fit[1] ** 2)))


def stereo_subpixel(rms_m: float, z_m: float, fx: float, baseline_m: float) -> float:
    """Depth RMS expressed as stereo matching error in pixels:
    RMS = z² · subpixel / (fx · baseline). A well-calibrated D400 camera on a
    well-textured target gives < 0.1 (0.05–0.08); over ~0.2 suggests recalibrating."""
    return rms_m * fx * baseline_m / (z_m * z_m)


def estimate_volume(ref_m: np.ndarray, cur_m: np.ndarray, rect: Optional[Rect], fx: float, fy: float,
                    drift_correction: bool = True, hole_radius: int = 5,
                    model: str = "cone", fill_deep_bias: float = 0.0,
                    region: Optional[Region] = None) -> VolumeEstimate:
    """Volume of material in the bowl.

    ``ref_m`` is the empty-bowl depth and ``cur_m`` the current depth (full
    frames, meters, 0 = invalid). ``rect`` bounds a round bowl's rim: the
    volume is summed over its inscribed ellipse, and the corners outside the
    ellipse (table and rim, which should not change) are used to measure depth
    drift. Pass ``region`` instead for any other shape (``rect_region``).
    ``model`` is ``"cone"`` or ``"column"`` (module docstring); ``fill_deep_bias``
    is passed to :func:`fill_holes`.
    """
    if model not in VOLUME_MODELS:
        raise ValueError(f"Unknown volume model {model!r}; expected one of {VOLUME_MODELS}")
    if region is None:
        region = ellipse_region(rect, ref_m.shape[1], ref_m.shape[0])
    r = region.rect
    if r.width < 4 or r.height < 4:
        raise ValueError("Bowl ROI is empty")
    ref = r.crop(ref_m).astype(np.float32)
    cur = r.crop(cur_m).astype(np.float32)
    inside = region.inside

    # Reject depth beyond the deepest real surface (see FAR_TOLERANCE_M)
    deepest = []
    table = ref[region.ring & (ref > 0)]
    if table.size >= MIN_RING_PIXELS:
        deepest.append(float(np.median(table)))
    valid_in = ref[inside & (ref > 0)]
    if valid_in.size:
        deepest.append(float(np.percentile(valid_in, FAR_INSIDE_PERCENTILE)))
    far = max(deepest) + FAR_TOLERANCE_M if deepest else np.inf
    ref_far, cur_far = ref > far, cur > far
    rejected = int((inside & (ref_far | cur_far)).sum())
    if ref_far.any():
        # The empty bowl is smooth: fill its bad pixels from the neighbours
        # (only those: pixels the scan never had stay out of the sum)
        ref = np.where(ref_far, fill_holes(np.where(ref_far, 0, ref), hole_radius or 5), ref)
    cur = np.where(cur_far, 0, cur)

    offset = changed = None
    ring = region.ring & (ref > 0) & (cur > 0)
    if ring.sum() >= MIN_RING_PIXELS:
        diff = cur[ring] - ref[ring]
        offset = float(np.median(diff))
        changed = float(np.mean(np.abs(diff - offset) > RING_CHANGE_M))

    use = inside & (ref > 0)
    n = int(use.sum())
    if n == 0:
        raise ValueError("No valid reference depth inside the bowl ROI")
    holes = use & (cur <= 0)
    valid_fraction = 1.0 - holes.sum() / n
    if holes.any():
        if hole_radius > 0:
            cur = fill_holes(cur, hole_radius, deep_bias=fill_deep_bias)
        # Holes left unfilled contribute nothing
        cur = np.where(cur > 0, cur, ref)
    if drift_correction and offset is not None:
        cur = cur - offset

    z0, z1 = ref[use], cur[use]
    return VolumeEstimate(
        volume_m3=(column_volume_m3 if model == "column" else cone_volume_m3)(z0, z1, fx, fy),
        n_pixels=n,
        valid_fraction=float(valid_fraction),
        offset_m=offset,
        ring_changed_fraction=changed,
        rejected_far=rejected,
        max_height_m=float(np.percentile(z0 - z1, 99)),
    )


def median_depth_stack(depths: list[np.ndarray]) -> np.ndarray:
    """Per-pixel median over frames, ignoring invalid (0) pixels."""
    stack = np.stack(depths).astype(np.float32)
    stack[stack <= 0] = np.nan
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN pixels
        med = np.nanmedian(stack, axis=0)
    return np.nan_to_num(med, nan=0.0)
