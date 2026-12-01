"""Ray-cast a bowl on a table, for the mock camera and the volume tests.

The bowl's inner surface is a spherical cap (sphere radius ``bowl_radius_m``,
``bowl_depth_m`` deep), and the material in it is flat at ``fill_height_m``
above the inner bottom, so the fill volume is known exactly. The camera looks
down at the table from ``camera_height_m``, optionally tilted.

World frame = camera frame before tilt: z points away from the camera, and the
table is the plane z = camera_height_m.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from functools import lru_cache

import numpy as np

from app.camera.base import StreamIntrinsics

TABLE, RIM, BOWL, FOOD = 0, 1, 2, 3


@lru_cache(maxsize=4)
def _rays(width: int, height: int, fx: float, fy: float, ppx: float, ppy: float,
          tilt_deg: float) -> np.ndarray:
    """(H, W, 3) world ray directions. In the camera frame they have z = 1, so
    the ray parameter t of a hit point is its camera z-depth."""
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float64)
    dc = np.stack([(xs - ppx) / fx, (ys - ppy) / fy, np.ones_like(xs)], -1)
    a = math.radians(tilt_deg)
    rot = np.array([[1, 0, 0], [0, math.cos(a), -math.sin(a)], [0, math.sin(a), math.cos(a)]])
    d = dc @ rot.T
    d.flags.writeable = False  # shared between calls
    return d


@dataclass
class BowlScene:
    camera_height_m: float = 0.45
    # Defaults: about 0.95 L at the brim, 16.7 cm across (a 32 oz bowl)
    bowl_radius_m: float = 0.085
    bowl_depth_m: float = 0.07
    base_m: float = 0.008  # inner bottom above the table
    rim_width_m: float = 0.008
    center_xy_m: tuple[float, float] = (0.0, 0.0)  # bowl axis relative to the optical axis
    tilt_deg: float = 0.0  # camera rotation about its x axis
    fill_height_m: float = 0.0  # flat fill level above the inner bottom

    @property
    def opening_radius_m(self) -> float:
        r, d = self.bowl_radius_m, self.bowl_depth_m
        return math.sqrt(r * r - (r - d) ** 2)

    @property
    def fill_volume_m3(self) -> float:
        """Exact volume of the fill: a spherical cap of height h."""
        h = min(max(self.fill_height_m, 0.0), self.bowl_depth_m)
        return math.pi * h * h * (3 * self.bowl_radius_m - h) / 3

    def fill_height_for(self, volume_m3: float) -> float:
        """Fill height giving ``volume_m3`` (bisection)."""
        lo, hi = 0.0, self.bowl_depth_m
        for _ in range(60):
            mid = (lo + hi) / 2
            if math.pi * mid * mid * (3 * self.bowl_radius_m - mid) / 3 < volume_m3:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2

    def render(self, intr: StreamIntrinsics) -> tuple[np.ndarray, np.ndarray]:
        """Depth (float32 m, along the camera's optical axis) and a surface label
        (TABLE, RIM, BOWL, FOOD) per pixel."""
        d = _rays(intr.width, intr.height, intr.fx, intr.fy, intr.ppx, intr.ppy, self.tilt_deg)

        z_bottom = self.camera_height_m - self.base_m
        z_rim = z_bottom - self.bowl_depth_m
        center = np.array([*self.center_xy_m, z_bottom - self.bowl_radius_m])
        a_open = self.opening_radius_m

        def radial(t: np.ndarray) -> np.ndarray:
            p = d * t[..., None]
            return np.hypot(p[..., 0] - center[0], p[..., 1] - center[1])

        depth = self.camera_height_m / d[..., 2]  # table
        label = np.full(depth.shape, TABLE, np.uint8)

        t_rim = z_rim / d[..., 2]
        r_rim = radial(t_rim)
        on_rim = (r_rim >= a_open) & (r_rim < a_open + self.rim_width_m)
        depth[on_rim], label[on_rim] = t_rim[on_rim], RIM

        # Inside the opening: far intersection with the sphere is the bowl surface
        inside = r_rim < a_open
        dd = np.einsum("...i,...i", d, d)
        dcen = d @ center
        disc = np.maximum(dcen ** 2 - dd * (center @ center - self.bowl_radius_m ** 2), 0)
        t_bowl = (dcen + np.sqrt(disc)) / dd
        depth[inside], label[inside] = t_bowl[inside], BOWL

        h = min(self.fill_height_m, self.bowl_depth_m)
        if h > 0:
            t_food = (z_bottom - h) / d[..., 2]
            p = d * t_food[..., None]
            in_sphere = np.linalg.norm(p - center, axis=-1) <= self.bowl_radius_m
            food = inside & in_sphere
            depth[food], label[food] = t_food[food], FOOD

        return depth.astype(np.float32), label


@dataclass
class PanScene:
    """A rectangular pan on the table, camera straight down.

    The inside is a frustum: a flat floor ``bottom_m`` (length × width), walls
    flaring linearly to the opening ``top_m`` over ``depth_m``, then a flat rim
    ``rim_width_m`` wide. ``angle_deg`` turns the pan about its vertical axis
    (its length axis from image +x towards +y). The fill is flat at
    ``fill_height_m`` above the floor, so its volume is known exactly.
    Ray-cast against the pan's height field.
    """

    camera_height_m: float = 0.45
    # Defaults: a 9 × 7 in brownie pan, 5 cm deep (about 1.9 L to the brim)
    top_m: tuple[float, float] = (0.230, 0.180)
    bottom_m: tuple[float, float] = (0.210, 0.160)
    depth_m: float = 0.05
    base_m: float = 0.004  # floor above the table
    rim_width_m: float = 0.010
    center_xy_m: tuple[float, float] = (0.0, 0.0)
    angle_deg: float = 0.0
    fill_height_m: float = 0.0
    tilt_deg: float = 0.0  # camera rotation about its x axis (the pan stays level)
    _cache: dict = field(default_factory=dict, repr=False, compare=False)

    def _area(self, z: float) -> float:
        """Inner cross-section area at height z above the floor."""
        f = z / self.depth_m
        (lt, wt), (lb, wb) = self.top_m, self.bottom_m
        return (lb + (lt - lb) * f) * (wb + (wt - wb) * f)

    def volume_to(self, h: float) -> float:
        """Exact volume below height h above the floor (Simpson is exact: the
        area is quadratic in z)."""
        h = min(max(h, 0.0), self.depth_m)
        return h / 6 * (self._area(0) + 4 * self._area(h / 2) + self._area(h))

    @property
    def fill_volume_m3(self) -> float:
        return self.volume_to(self.fill_height_m)

    def fill_height_for(self, volume_m3: float) -> float:
        lo, hi = 0.0, self.depth_m
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if self.volume_to(mid) < volume_m3 else (lo, mid)
        return (lo + hi) / 2

    def _height(self, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Surface height above the table and label at world (x, y)."""
        a = math.radians(self.angle_deg)
        dx, dy = x - self.center_xy_m[0], y - self.center_xy_m[1]
        u = np.abs(dx * math.cos(a) + dy * math.sin(a))
        v = np.abs(-dx * math.sin(a) + dy * math.cos(a))
        (lt, wt), (lb, wb) = self.top_m, self.bottom_m
        rim_top = self.base_m + self.depth_m
        height = np.zeros(x.shape)
        label = np.full(x.shape, TABLE, np.uint8)
        on_pan = (u <= lt / 2 + self.rim_width_m) & (v <= wt / 2 + self.rim_width_m)
        height[on_pan], label[on_pan] = rim_top, RIM
        inside = (u < lt / 2) & (v < wt / 2)
        wall = np.maximum.reduce([np.zeros(x.shape), (u - lb / 2) / ((lt - lb) / 2), (v - wb / 2) / ((wt - wb) / 2)])
        inner = self.base_m + self.depth_m * np.minimum(wall, 1.0)
        height[inside], label[inside] = inner[inside], BOWL
        h = min(self.fill_height_m, self.depth_m)
        if h > 0:
            food = inside & (inner < self.base_m + h)
            height[food], label[food] = self.base_m + h, FOOD
        return height, label

    def render(self, intr: StreamIntrinsics) -> tuple[np.ndarray, np.ndarray]:
        """Depth (float32 m) and surface label per pixel. The empty pan is
        ray-cast once per geometry; the flat fill is laid over it, which is exact:
        a ray shows the fill where it reaches the fill plane inside the opening
        before any part of the empty pan."""
        key = (intr.width, intr.height, intr.fx, intr.fy, intr.ppx, intr.ppy, self.camera_height_m,
               self.top_m, self.bottom_m, self.depth_m, self.base_m, self.rim_width_m,
               self.center_xy_m, self.angle_deg, self.tilt_deg)
        if key not in self._cache:
            self._cache.clear()
            self._cache[key] = self._render_empty(intr)
        empty, label = self._cache[key]
        h = min(self.fill_height_m, self.depth_m)
        if h <= 0:
            return empty.copy(), label.copy()
        d = _rays(intr.width, intr.height, intr.fx, intr.fy, intr.ppx, intr.ppy, self.tilt_deg)
        dz = d[..., 2]
        s_food = self.camera_height_m - self.base_m - h  # world depth of the fill plane
        _, at_plane = self._height(d[..., 0] / dz * s_food, d[..., 1] / dz * s_food)
        food = (empty * dz > s_food) & ((at_plane == FOOD) | (at_plane == BOWL))
        depth, label = empty.copy(), label.copy()
        depth[food], label[food] = (s_food / dz[food]).astype(np.float32), FOOD
        return depth, label

    def _render_empty(self, intr: StreamIntrinsics) -> tuple[np.ndarray, np.ndarray]:
        # Marched in world depth s (straight down); a ray reaches world depth s at
        # (dx, dy)·s, and its camera z-depth there is s / dz
        d = _rays(intr.width, intr.height, intr.fx, intr.fy, intr.ppx, intr.ppy, self.tilt_deg)
        dz = d[..., 2]
        dx, dy = d[..., 0] / dz, d[..., 1] / dz
        empty = replace(self, fill_height_m=0.0, _cache={})
        H = self.camera_height_m
        top = H - self.base_m - self.depth_m - 1e-4
        step = 1e-3
        # Only rays that can reach the pan are marched; the rest see the table.
        # (A ray moves sideways by at most (H − top)·|d_xy| while above the rim.)
        reach = np.hypot(self.top_m[0] / 2 + self.rim_width_m, self.top_m[1] / 2 + self.rim_width_m)
        lateral = (H - top) * np.hypot(dx, dy)
        near = np.hypot(dx * H - self.center_xy_m[0], dy * H - self.center_xy_m[1]) < reach + lateral + 0.005
        px, py = dx[near], dy[near]
        # March down each ray to the first point below the surface...
        hit = np.full(px.shape, H)
        found = np.zeros(px.shape, bool)
        for t in np.arange(top, H + step, step):
            below = ~found & (H - t <= empty._height(px * t, py * t)[0])
            hit[below] = t
            found |= below
        # ...then bisect back to the surface
        lo, hi_near = hit - step, hit.copy()
        for _ in range(22):
            mid = (lo + hi_near) / 2
            below = H - mid <= empty._height(px * mid, py * mid)[0]
            hi_near, lo = np.where(below, mid, hi_near), np.where(below, lo, mid)
        hi = np.full(dx.shape, H)
        hi[near] = hi_near
        _, label = empty._height(dx * hi, dy * hi)
        return (hi / dz).astype(np.float32), label
