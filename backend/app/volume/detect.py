"""Find bowl-rim circles (round bowls) and rim rectangles (pans) in the depth image.

Candidates come from Hough circle detection on a contrast-stretched depth
image, and on the color image when depth is aligned to it. Each candidate's
radius is then refined from depth alone: going outward from the centre, the
outer edge of the rim is where the median depth jumps from rim level down to
the table, the largest outward increase in depth. A real bowl gives a jump
of about its height; flat markings on the table give none.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import cv2
import numpy as np

from app.volume.geometry import fill_holes, rotated_rect_mask

# Physical rim diameters searched for (m)
MIN_DIAMETER_M, MAX_DIAMETER_M = 0.06, 0.40
STEP_WINDOW = 3  # px averaged on each side of a candidate edge
SECTORS = 64  # directions sampled when fitting the rim's centre
# Depth window used for Hough, relative to the table (most common depth)
STRETCH_ABOVE_M, STRETCH_BELOW_M = 0.12, 0.02
MAX_CANDIDATES = 8


@dataclass
class RimCandidate:
    cx: float
    cy: float
    radius_px: float  # outer edge of the rim, in depth-image pixels
    sources: list[str] = field(default_factory=list)  # "depth" and/or "color"
    rim_step_m: Optional[float] = None  # depth jump from rim to its surroundings
    rim_depth_m: Optional[float] = None  # camera z of the rim
    px_per_m: Optional[float] = None  # image scale at the rim's depth (fx / z)

    @property
    def diameter_m(self) -> Optional[float]:
        return 2 * self.radius_px / self.px_per_m if self.px_per_m else None


def _to_u8(depth_m: np.ndarray, table_z: float) -> np.ndarray:
    """Depth stretched to 0..255 over a window around the table distance (holes
    filled). A frame-wide stretch would let distant background (the floor past
    the table edge) squash the few centimetres between rim and table."""
    filled = fill_holes(depth_m, radius=3)
    lo, hi = table_z - STRETCH_ABOVE_M, table_z + STRETCH_BELOW_M
    norm = np.clip((filled - lo) / (hi - lo), 0, 1)
    norm[filled <= 0] = 1  # unfilled holes read as far
    return (norm * 255).astype(np.uint8)


def _hough(gray: np.ndarray, min_r: int, max_r: int) -> np.ndarray:
    blurred = cv2.GaussianBlur(gray, (5, 5), 1.5)
    found = cv2.HoughCircles(blurred, cv2.HOUGH_GRADIENT_ALT, dp=1.5, minDist=max(8, min_r // 2),
                             param1=150, param2=0.7, minRadius=min_r, maxRadius=max_r)
    return np.empty((0, 3)) if found is None else found.reshape(-1, 3)


def best_step(prof: np.ndarray, r_lo: int, r_hi: int, k: int = STEP_WINDOW
              ) -> Optional[tuple[float, float, float]]:
    """Largest outward depth increase in a radial profile (NaN = no depth).

    Steps are measured between valid samples, across any gap: the stereo
    shadow next to a raised edge leaves a band with no depth on the far
    (table) side. The edge is placed just after the last valid sample before
    the jump, because that shadow always falls outside the rim.
    Returns (edge radius px, step m, mean depth just inside m)."""
    radii = np.flatnonzero(~np.isnan(prof))
    vals = prof[radii]
    best = None
    for p in range(k, len(radii) - k + 1):
        edge = radii[p - 1] + 1
        if not r_lo <= edge < r_hi:
            continue
        inner = vals[p - k:p].mean()
        step = float(vals[p:p + k].mean() - inner)
        if best is None or step > best[1]:
            best = (float(edge), step, float(inner))
    return best


def radial_profile(depth_m: np.ndarray, cx: float, cy: float, r_max: int) -> np.ndarray:
    """Median valid depth in 1-px rings around (cx, cy), radii 0..r_max-1
    (NaN where a ring has no valid depth)."""
    h, w = depth_m.shape
    x0, x1 = max(0, int(cx - r_max)), min(w, int(cx + r_max) + 1)
    y0, y1 = max(0, int(cy - r_max)), min(h, int(cy + r_max) + 1)
    ys, xs = np.mgrid[y0:y1, x0:x1]
    z = depth_m[y0:y1, x0:x1]
    r = np.floor(np.hypot(xs - cx, ys - cy)).astype(int)
    keep = (z > 0) & (r < r_max)
    r, z = r[keep], z[keep]
    prof = np.full(r_max, np.nan)
    if r.size == 0:
        return prof
    order = np.argsort(r, kind="stable")
    r, z = r[order], z[order]
    bins, starts = np.unique(r, return_index=True)
    for b, part in zip(bins, np.split(z, starts[1:])):
        prof[b] = np.median(part)
    return prof


def refine_rim(depth_m: np.ndarray, cx: float, cy: float, r0: float,
               search: tuple[float, float] = (0.6, 1.4)) -> Optional[tuple[float, float, float]]:
    """(outer rim radius px, depth step m, rim depth m) near ``r0``, or None."""
    r_lo = max(STEP_WINDOW, int(r0 * search[0]))
    r_hi = int(r0 * search[1]) + 1
    # Room past r_hi for the shadow gap plus the outer window
    prof = radial_profile(depth_m, cx, cy, int(r_hi * 1.15) + 2 * STEP_WINDOW + 2)
    return best_step(prof, r_lo, r_hi)


def _sector_edges(depth_m: np.ndarray, cx: float, cy: float, r0: float, k: int = STEP_WINDOW,
                  band: float = 0.15) -> np.ndarray:
    """(N, 2) rim-edge points: in each angular sector, the radius within
    ``r0 ± band·r0`` where median depth jumps most."""
    h, w = depth_m.shape
    r_hi = int(r0 * (1 + 1.5 * band)) + 2 * k + 1  # room past the band for a shadow gap
    x0, x1 = max(0, int(cx - r_hi)), min(w, int(cx + r_hi) + 1)
    y0, y1 = max(0, int(cy - r_hi)), min(h, int(cy + r_hi) + 1)
    ys, xs = np.mgrid[y0:y1, x0:x1]
    z = depth_m[y0:y1, x0:x1]
    dx, dy = xs - cx, ys - cy
    r = np.floor(np.hypot(dx, dy)).astype(int)
    lo = max(k, int(r0 * (1 - band)))
    keep = (z > 0) & (r >= lo - k) & (r < r_hi)
    sector = ((np.arctan2(dy, dx) + np.pi) / (2 * np.pi) * SECTORS).astype(int) % SECTORS
    # Mean depth per (sector, radius); sectors are thin, so the mean of few pixels
    n_r = r_hi
    idx = sector[keep] * n_r + r[keep]
    sums = np.bincount(idx, z[keep], SECTORS * n_r).reshape(SECTORS, n_r)
    counts = np.bincount(idx, None, SECTORS * n_r).reshape(SECTORS, n_r)
    with np.errstate(invalid="ignore", divide="ignore"):
        prof = sums / counts
    pts = []
    band_hi = int(r0 * (1 + band)) + 1
    for s in range(SECTORS):
        best = best_step(prof[s], lo, band_hi, k)
        if best is not None and best[1] > 0:
            a = (s + 0.5) / SECTORS * 2 * np.pi - np.pi
            pts.append((cx + best[0] * np.cos(a), cy + best[0] * np.sin(a)))
    return np.asarray(pts, float).reshape(-1, 2)


def fit_circle(pts: np.ndarray) -> tuple[float, float, float]:
    """Least-squares (Kåsa) circle fit: (cx, cy, r)."""
    x, y = pts[:, 0], pts[:, 1]
    a = np.column_stack([x, y, np.ones_like(x)])
    (b0, b1, b2), *_ = np.linalg.lstsq(a, x * x + y * y, rcond=None)
    cx, cy = b0 / 2, b1 / 2
    return float(cx), float(cy), float(np.sqrt(b2 + cx * cx + cy * cy))


def refine_center(depth_m: np.ndarray, cx: float, cy: float, r0: float,
                  iterations: int = 2) -> tuple[float, float, float]:
    """Re-centre a rough circle on the rim's outer edge (falls back to the input)."""
    for _ in range(iterations):
        pts = _sector_edges(depth_m, cx, cy, r0)
        if len(pts) < SECTORS // 2:
            break
        for _ in range(2):  # drop outliers (gaps in the rim, a hand, a spoon)
            fx, fy, fr = fit_circle(pts)
            resid = np.abs(np.hypot(pts[:, 0] - fx, pts[:, 1] - fy) - fr)
            keep = resid < max(2.0, 2.5 * np.median(resid))
            if keep.sum() < SECTORS // 3:
                break
            pts = pts[keep]
        cx, cy, r0 = fit_circle(pts)
    return cx, cy, r0


def detect_rims(depth_m: np.ndarray, fx: float, color: Optional[np.ndarray] = None,
                min_step_m: float = 0.0) -> list[RimCandidate]:
    """Rim candidates, most bowl-like (largest rim step) first. ``color`` is
    used only if it is pixel-aligned with ``depth_m``."""
    h, w = depth_m.shape
    valid = depth_m[depth_m > 0]
    if valid.size == 0:
        return []
    z = float(np.median(valid))
    min_r = max(8, int(MIN_DIAMETER_M / 2 * fx / z))
    max_r = min(int(MAX_DIAMETER_M / 2 * fx / z), min(h, w) // 2)

    raw: list[tuple[float, float, float, str]] = [(*c, "depth") for c in _hough(_to_u8(depth_m, z), min_r, max_r)]
    if color is not None and color.shape[:2] == depth_m.shape:
        gray = cv2.cvtColor(color, cv2.COLOR_BGR2GRAY) if color.ndim == 3 else color
        raw += [(*c, "color") for c in _hough(gray, min_r, max_r)]

    out: list[RimCandidate] = []
    for cx, cy, r, source in raw:
        coarse = refine_rim(depth_m, cx, cy, r)
        if coarse is None:
            continue
        cx, cy, _ = refine_center(depth_m, cx, cy, coarse[0])
        refined = refine_rim(depth_m, cx, cy, coarse[0], search=(0.9, 1.1))
        if refined is None or refined[1] < min_step_m:
            continue
        radius, step, rim_z = refined
        cand = RimCandidate(cx=float(cx), cy=float(cy), radius_px=radius, sources=[source],
                            rim_step_m=step, rim_depth_m=rim_z, px_per_m=fx / rim_z if rim_z > 0 else None)
        # Several Hough hits on the same rim (inner/outer edge, depth/color) collapse into one
        for other in out:
            if (np.hypot(other.cx - cand.cx, other.cy - cand.cy) < 0.1 * other.radius_px
                    and abs(other.radius_px - cand.radius_px) < 0.05 * other.radius_px + 2):
                if source not in other.sources:
                    other.sources.append(source)
                break
        else:
            out.append(cand)
    out.sort(key=lambda c: (c.rim_step_m or 0.0, len(c.sources)), reverse=True)
    return out[:MAX_CANDIDATES]


# ---------------------------------------------------------------- rectangular pans

# Physical pan sides searched for (m)
MIN_SIDE_M, MAX_SIDE_M = 0.06, 0.60
# Contour area / fitted-rectangle area; pans with rounded corners give > 0.95
MIN_RECTANGULARITY = 0.85  # a circle gives π/4 ≈ 0.785
# Heights above the table (m) at which the depth image is cut into "raised"
# regions. Several, because one cut can merge a pan with something touching it.
PAN_CUTS_M = (0.005, 0.012, 0.025)
# A pan whose inside is this much below its rim counts as hollow (ranked first)
HOLLOW_M = 0.008
# Wall following (detect_pan_walls), for a pan that fills the view: heights
# above the floor plane are cut every WALL_STEP_M up to MAX_PAN_DEPTH_M (a 6"
# hotel pan is 150 mm deep)
WALL_STEP_M = 0.005
MAX_PAN_DEPTH_M = 0.20
MIN_WALL_M = 0.02  # walls lower than this are not a pan
FLOOR_TOLERANCE_M = 0.004  # floor-plane inlier band (at least; 3σ if larger)
# Per step, as a fraction of the image: growth below WALL_SATURATED means the
# wall top is reached; growth above max(WALL_LEAK, 3 × typical) means the
# region spilled over the rim
WALL_SATURATED = 0.004
WALL_LEAK = 0.06
WALL_MIN_GROWTH = 0.03  # walls must add at least this much of the image
WALL_SPILL = 0.004  # newly joined pixels far below the cut, fraction of the image (a rim spill gave 0.014–0.043)


@dataclass
class PanCandidate:
    cx: float
    cy: float
    width_px: float  # outer edge of the rim, along the rotated width axis
    height_px: float
    angle_deg: float  # width axis, from +x towards +y, in (-45, 45]
    rim_step_m: float  # rim height above the surrounding table
    rim_depth_m: float  # camera z of the rim
    inside_depth_m: Optional[float]  # how far the middle lies below the rim (hollow > 0)
    rectangularity: float
    px_per_m: Optional[float] = None
    # "rim": outer edge of the rim, found standing above the table.
    # "walls": inner edge of the rim, found by following the walls up from the floor
    kind: str = "rim"
    clipped: bool = False  # the outline runs past the image edge (part of the pan is out of view)

    @property
    def width_m(self) -> Optional[float]:
        return self.width_px / self.px_per_m if self.px_per_m else None

    @property
    def height_m(self) -> Optional[float]:
        return self.height_px / self.px_per_m if self.px_per_m else None


def _box_params(box) -> tuple[float, float, float, float, float]:
    """(cx, cy, width, height, angle_deg) of a ``cv2.minAreaRect`` result, with
    the angle normalised to (-45, 45]."""
    pts = cv2.boxPoints(box).astype(np.float64)
    e1, e2 = pts[1] - pts[0], pts[2] - pts[1]
    w, h = float(np.hypot(*e1)), float(np.hypot(*e2))
    angle = float(np.degrees(np.arctan2(e1[1], e1[0])))
    while angle > 45:
        angle -= 90
        w, h = h, w
    while angle <= -45:
        angle += 90
        w, h = h, w
    cx, cy = pts.mean(axis=0)
    return float(cx), float(cy), w, h, angle


def _pan_levels(depth_m: np.ndarray, cx: float, cy: float, w: float, h: float,
                angle: float) -> Optional[tuple[float, float, Optional[float]]]:
    """(rim z, table z, middle z or None) from bands around a fitted rectangle."""
    hh, ww = depth_m.shape
    band = max(3.0, 0.05 * min(w, h))
    gap = max(3.0, 0.02 * min(w, h))  # skip the stereo shadow just outside the rim
    a = np.radians(angle)
    ext = (w + 2 * (gap + band)) / 2, (h + 2 * (gap + band)) / 2
    hx = abs(ext[0] * np.cos(a)) + abs(ext[1] * np.sin(a))
    hy = abs(ext[0] * np.sin(a)) + abs(ext[1] * np.cos(a))
    x0, x1 = max(0, int(cx - hx)), min(ww, int(cx + hx) + 1)
    y0, y1 = max(0, int(cy - hy)), min(hh, int(cy + hy) + 1)
    ys, xs = np.mgrid[y0:y1, x0:x1]
    z = depth_m[y0:y1, x0:x1]
    m = lambda bw, bh: rotated_rect_mask(xs, ys, cx, cy, bw, bh, angle)
    rim = m(w, h) & ~m(w - 2 * band, h - 2 * band) & (z > 0)
    table = m(w + 2 * (gap + band), h + 2 * (gap + band)) & ~m(w + 2 * gap, h + 2 * gap) & (z > 0)
    middle = m(w * 0.5, h * 0.5) & (z > 0)
    if rim.sum() < 20 or table.sum() < 20:
        return None
    # The rim band also holds the inner wall; its top is the nearest part
    rim_z = float(np.percentile(z[rim], 15))
    mid_z = float(np.median(z[middle])) if middle.sum() >= 20 else None
    return rim_z, float(np.median(z[table])), mid_z


def detect_pans(depth_m: np.ndarray, fx: float, min_step_m: float = 0.0) -> list[PanCandidate]:
    """Rectangular pans (outer edge of the rim, possibly rotated), hollow ones
    first, then by rim height. Depth only: every region standing above the
    table is outlined, and a minimum-area rectangle is fitted to each outline."""
    h, w = depth_m.shape
    valid = depth_m[depth_m > 0]
    if valid.size == 0:
        return []
    table_z = float(np.median(valid))
    min_px = MIN_SIDE_M * fx / table_z
    max_px = MAX_SIDE_M * fx / (table_z - 0.1)
    # Holes are closed morphologically rather than filled from neighbours:
    # filling blends rim and table depth at the edge and grows the outline
    close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))

    out: list[PanCandidate] = []
    for cut in sorted({max(c, min_step_m) for c in PAN_CUTS_M}):
        raised = ((depth_m > 0) & (depth_m < table_z - cut)).astype(np.uint8)
        raised = cv2.morphologyEx(raised, cv2.MORPH_CLOSE, close)
        contours, _ = cv2.findContours(raised, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in contours:
            area = cv2.contourArea(c)
            if area < min_px * min_px:
                continue
            bx, by, bw, bh = cv2.boundingRect(c)
            if bx <= 1 or by <= 1 or bx + bw >= w - 1 or by + bh >= h - 1:
                continue  # cut off by the image edge
            cx, cy, rw, rh, angle = _box_params(cv2.minAreaRect(c))
            if min(rw, rh) < min_px or max(rw, rh) > max_px:
                continue
            rectangularity = area / (rw * rh)
            if rectangularity < MIN_RECTANGULARITY:
                continue
            levels = _pan_levels(depth_m, cx, cy, rw, rh, angle)
            if levels is None:
                continue
            rim_z, table_local, mid_z = levels
            step = table_local - rim_z
            if step < max(min_step_m, 0.0):
                continue
            cand = PanCandidate(cx=cx, cy=cy, width_px=rw, height_px=rh, angle_deg=angle,
                                rim_step_m=step, rim_depth_m=rim_z,
                                inside_depth_m=None if mid_z is None else mid_z - rim_z,
                                rectangularity=float(rectangularity),
                                px_per_m=fx / rim_z if rim_z > 0 else None)
            # The same pan found at several cuts: keep the largest outline (lowest cut)
            if not any(np.hypot(o.cx - cx, o.cy - cy) < 0.1 * min(o.width_px, o.height_px)
                       and abs(o.width_px * o.height_px - rw * rh) < 0.15 * o.width_px * o.height_px
                       for o in out):
                out.append(cand)
    out.sort(key=lambda c: ((c.inside_depth_m or 0.0) > HOLLOW_M, c.rim_step_m), reverse=True)
    # A pan filling the view (no table around it) is found from inside, by its
    # walls. When its rim was also found from outside, that outline is kept.
    for c in detect_pan_walls(depth_m, fx):
        if not any(np.hypot(o.cx - c.cx, o.cy - c.cy) < 0.1 * min(c.width_px, c.height_px)
                   and c.width_px * c.height_px <= o.width_px * o.height_px * 1.05 for o in out):
            out.append(c)
    return out[:MAX_CANDIDATES]


def _floor_plane(depth_m: np.ndarray) -> Optional[np.ndarray]:
    """Camera z of the plane fitted to the middle of the image (the pan floor),
    for every pixel, or None if the middle isn't flat. A plane's 1/z is affine
    in pixel coordinates, so the fit is linear."""
    h, w = depth_m.shape
    ys, xs = np.mgrid[0:h:3, 0:w:3]
    z = depth_m[::3, ::3]
    central = (z > 0) & (np.abs(xs - w / 2) < w / 4) & (np.abs(ys - h / 2) < h / 4)
    n_central = int(central.sum())
    if n_central < 200:
        return None
    m = central
    for _ in range(4):
        a = np.c_[xs[m], ys[m], np.ones(int(m.sum()))]
        coef, *_ = np.linalg.lstsq(a, 1.0 / z[m], rcond=None)
        zf = 1.0 / (coef[0] * xs + coef[1] * ys + coef[2])
        r = zf - z
        m = central & (np.abs(r) < max(FLOOR_TOLERANCE_M, 3 * float(np.std(r[m]))))
        if m.sum() < 0.5 * n_central:
            return None  # the middle is not one flat surface
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    inv = coef[0] * xx + coef[1] * yy + coef[2]
    if np.any(inv <= 0):
        return None
    return (1.0 / inv).astype(np.float32)


def detect_pan_walls(depth_m: np.ndarray, fx: float) -> list[PanCandidate]:
    """A pan seen from inside: its floor fills the middle of the image and its
    walls rise towards the edges, possibly past them (no table in view, which
    ``detect_pans`` needs). The floor is fitted as a plane, then the region
    joined to the middle and less than c above the floor is grown in steps of
    c. It grows steadily up the walls and stops growing at the wall top (or
    jumps, when it spills over a visible rim onto the table); the rectangle
    fitted to it there is the inner edge of the rim. Returns 0 or 1 candidate."""
    h, w = depth_m.shape
    floor = _floor_plane(depth_m)
    if floor is None:
        return []
    valid = depth_m > 0
    height = np.where(valid, floor - depth_m, np.inf)
    # Only a light closing: a wider one bridges the rim itself where it is seen
    # edge-on (the far end of a tilted pan), joining the floor to the table
    # beyond. Holes inside the floor are filled from the outline instead.
    close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    centre = (slice(int(h * 0.4), int(h * 0.6)), slice(int(w * 0.4), int(w * 0.6)))

    def region(cut: float) -> Optional[np.ndarray]:
        r = cv2.morphologyEx((height < cut).astype(np.uint8), cv2.MORPH_CLOSE, close)
        _, lab = cv2.connectedComponents(r)
        seeds = lab[centre][lab[centre] > 0]
        if seeds.size == 0:
            return None
        comp = (lab == np.bincount(seeds).argmax()).astype(np.uint8)
        # Fill holes inside it (specular spots without depth)
        contours, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        filled = np.zeros_like(comp)
        cv2.drawContours(filled, contours, -1, 1, thickness=cv2.FILLED)
        return filled

    top, top_cut, prev, growth, first = None, None, None, [], None
    for cut in np.arange(2 * WALL_STEP_M, MAX_PAN_DEPTH_M + 1e-9, WALL_STEP_M):
        reg = region(float(cut))
        if reg is None:
            return []
        area = float(reg.mean())
        if first is None:
            first = area
            if area > 1 - WALL_MIN_GROWTH:
                return []  # the floor already fills the image: no walls in view
        if prev is not None:
            inc = area - prev
            if inc > max(WALL_LEAK, 3 * float(np.median(growth)) if growth else 0.0):
                break  # spilled over the rim: the previous level was the wall top
            # Climbing a wall adds pixels just below the cut; spilling over the
            # rim adds the table beyond it, far below the cut and outside the
            # region so far. (Low pockets inside it, cut off by holes until
            # the region grows round them, are not a spill.)
            bx, by, bw, bh = cv2.boundingRect(top)
            outside = np.ones_like(reg, dtype=bool)
            outside[by:by + bh, bx:bx + bw] = False
            low = (reg > 0) & outside & (height < cut - 3 * WALL_STEP_M)
            if cut > MIN_WALL_M and low.mean() > WALL_SPILL:  # no rim is lower than MIN_WALL_M
                break
            if inc < WALL_SATURATED and cut >= MIN_WALL_M:
                top, top_cut = reg, float(cut)
                break
            growth.append(inc)
        top, top_cut, prev = reg, float(cut), area
    if top is None or top_cut < MIN_WALL_M or prev - first < WALL_MIN_GROWTH:
        return []  # no walls rose around the floor (e.g. the middle is the table)

    contours, _ = cv2.findContours(top, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    c = max(contours, key=cv2.contourArea)
    cx, cy, rw, rh, angle = _box_params(cv2.minAreaRect(c))
    # Convex hull: steep steel walls without depth notch the outline, which
    # isn't a sign of a non-rectangular pan (a circle still gives π/4)
    rectangularity = cv2.contourArea(cv2.convexHull(c)) / max(rw * rh, 1.0)
    floor_z = float(floor[int(round(min(max(cy, 0), h - 1))), int(round(min(max(cx, 0), w - 1)))])
    rim_z = floor_z - top_cut
    if rectangularity < MIN_RECTANGULARITY or rim_z <= 0 or min(rw, rh) < MIN_SIDE_M * fx / rim_z:
        return []
    bx, by, bw, bh = cv2.boundingRect(c)
    return [PanCandidate(cx=cx, cy=cy, width_px=rw, height_px=rh, angle_deg=angle,
                         rim_step_m=top_cut, rim_depth_m=rim_z, inside_depth_m=top_cut,
                         rectangularity=float(rectangularity), px_per_m=fx / rim_z, kind="walls",
                         clipped=bx <= 1 or by <= 1 or bx + bw >= w - 1 or by + bh >= h - 1)]
