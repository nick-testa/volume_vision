import math

import numpy as np
import pytest

from app.camera.base import StreamIntrinsics
from app.camera.scene import BowlScene
from app.volume.calibration import Roi
from app.volume.geometry import (Rect, ellipse_mask, estimate_volume, fill_enclosed_holes, fill_holes,
                                 median_depth_stack)

# Roughly a D415 at 848x480
INTR = StreamIntrinsics(width=848, height=480, fx=610, fy=610, ppx=424, ppy=240)
ML = 1e-6  # m³ per ml


def bowl_rect(scene: BowlScene, intr: StreamIntrinsics = INTR, margin_m: float = 0.012) -> Rect:
    """Image rectangle around the bowl rim (top-down camera)."""
    z = scene.camera_height_m - scene.base_m - scene.bowl_depth_m
    r = scene.opening_radius_m + margin_m
    cx = intr.ppx + scene.center_xy_m[0] / z * intr.fx
    cy = intr.ppy + scene.center_xy_m[1] / z * intr.fy
    rx, ry = r / z * intr.fx, r / z * intr.fy
    return Rect(round(cx - rx), round(cy - ry), round(2 * rx), round(2 * ry))


def measure(scene: BowlScene, ml: float, **kw) -> tuple[float, float]:
    """(measured ml, true ml) for a flat fill of about ``ml``."""
    empty, _ = scene.render(INTR)
    scene.fill_height_m = scene.fill_height_for(ml * ML)
    full, _ = scene.render(INTR)
    est = estimate_volume(empty, full, bowl_rect(scene), INTR.fx, INTR.fy, **kw)
    return est.volume_m3 / ML, scene.fill_volume_m3 / ML


def test_default_scene_is_a_32oz_bowl():
    s = BowlScene()
    s.fill_height_m = s.bowl_depth_m
    assert 900 < s.fill_volume_m3 / ML < 1000


@pytest.mark.parametrize("ml", [30, 250, 900])
def test_flat_fill_volume_top_down(ml):
    got, true = measure(BowlScene(), ml)
    assert got == pytest.approx(true, rel=0.01, abs=1.0)


def test_volume_independent_of_bowl_offset_and_camera_tilt():
    # Bowl off-centre and camera tilted 5°: the whole interior is still visible
    scene = BowlScene(center_xy_m=(0.04, -0.02), tilt_deg=5)
    empty, _ = scene.render(INTR)
    scene.fill_height_m = scene.fill_height_for(400 * ML)
    full, labels = scene.render(INTR)
    # Tilt moves the bowl in the image; bound it from the rendered labels
    ys, xs = np.nonzero(labels > 0)
    rect = Rect(xs.min() - 5, ys.min() - 5, xs.max() - xs.min() + 10, ys.max() - ys.min() + 10)
    est = estimate_volume(empty, full, rect, INTR.fx, INTR.fy)
    assert est.volume_m3 / ML == pytest.approx(scene.fill_volume_m3 / ML, rel=0.015)


def test_empty_bowl_reads_zero_with_noise_and_holes():
    scene = BowlScene()
    empty, _ = scene.render(INTR)
    rng = np.random.default_rng(0)
    cur = empty + rng.normal(0, 0.001, empty.shape).astype(np.float32)  # 1 mm noise
    cur[rng.random(cur.shape) < 0.05] = 0  # 5% holes
    est = estimate_volume(empty, cur, bowl_rect(scene), INTR.fx, INTR.fy)
    assert abs(est.volume_m3 / ML) < 1.0
    assert 0.93 < est.valid_fraction < 0.97


def test_noisy_small_fill():
    scene = BowlScene()
    empty, _ = scene.render(INTR)
    scene.fill_height_m = scene.fill_height_for(30 * ML)
    full, _ = scene.render(INTR)
    rng = np.random.default_rng(1)
    full = full + rng.normal(0, 0.001, full.shape).astype(np.float32)
    est = estimate_volume(empty, full, bowl_rect(scene), INTR.fx, INTR.fy)
    assert est.volume_m3 / ML == pytest.approx(scene.fill_volume_m3 / ML, abs=2.0)


def test_drift_correction_removes_depth_offset():
    scene = BowlScene()
    empty, _ = scene.render(INTR)
    scene.fill_height_m = scene.fill_height_for(100 * ML)
    full, _ = scene.render(INTR)
    drifted = full + np.float32(0.002)  # the whole scene reads 2 mm farther
    rect = bowl_rect(scene)
    true = scene.fill_volume_m3 / ML

    fixed = estimate_volume(empty, drifted, rect, INTR.fx, INTR.fy, drift_correction=True)
    raw = estimate_volume(empty, drifted, rect, INTR.fx, INTR.fy, drift_correction=False)
    assert fixed.offset_m == pytest.approx(0.002, abs=1e-5)
    assert fixed.volume_m3 / ML == pytest.approx(true, abs=1.0)
    assert raw.volume_m3 / ML < true - 20  # 2 mm over a 17 cm bowl is ~40 ml


def test_ring_flags_moved_bowl():
    scene = BowlScene()
    empty, _ = scene.render(INTR)
    rect = bowl_rect(scene)
    same = estimate_volume(empty, empty, rect, INTR.fx, INTR.fy)
    scene.center_xy_m = (0.01, 0.0)  # bowl 1 cm off its spot
    moved, _ = scene.render(INTR)
    est = estimate_volume(empty, moved, rect, INTR.fx, INTR.fy)
    assert same.ring_changed_fraction == 0.0
    assert est.ring_changed_fraction > 0.05


def test_ellipse_mask_area():
    m = ellipse_mask(400, 300)
    assert m.sum() / m.size == pytest.approx(math.pi / 4, rel=0.01)
    assert m[150, 200] and not m[0, 0]


def test_median_stack_ignores_invalid():
    a = np.array([[1.0, 0.0]], np.float32)
    b = np.array([[3.0, 0.0]], np.float32)
    c = np.array([[0.0, 2.0]], np.float32)
    assert np.allclose(median_depth_stack([a, b, c]), [[2.0, 2.0]])


def test_roi_rescale():
    roi = Roi(x=64, y=48, width=320, height=240, image_width=640, image_height=480)
    s = roi.scaled_to(1280, 720)
    assert (s.x, s.y, s.width, s.height) == (128, 72, 640, 360)


# ---------------------------------------------------------------- column model

# The real rig: table 482 mm below the lens, D415 at 1280x720
RIG = StreamIntrinsics(width=1280, height=720, fx=963, fy=963, ppx=640, ppy=360)
TABLE_M = 0.482


def render_block(intr: StreamIntrinsics, size_m: tuple[float, float, float],
                 center_m: tuple[float, float] = (0.0, 0.0), table_m: float = TABLE_M) -> np.ndarray:
    """Z-depth of a rectangular block (width, length, height) on a table, seen
    by a pinhole camera looking straight down. Ray-cast, so the block's walls
    and the table hidden behind them come out as the camera would see them."""
    w, l, h = size_m
    x0, x1 = center_m[0] - w / 2, center_m[0] + w / 2
    y0, y1 = center_m[1] - l / 2, center_m[1] + l / 2
    v, u = np.mgrid[0:intr.height, 0:intr.width].astype(np.float64)
    x = (u + 0.5 - intr.ppx) / intr.fx  # ray (x, y, 1)
    y = (v + 0.5 - intr.ppy) / intr.fy
    depth = np.full(x.shape, table_m)
    top = table_m - h

    def hit(z, along, lo, hi):
        """Rays reaching the wall at z-depth ``z``, within the wall's extent."""
        ok = (z >= top) & (z <= table_m) & (along >= lo) & (along <= hi)
        return np.where(ok, z, np.inf)

    with np.errstate(divide="ignore", invalid="ignore"):
        walls = np.minimum.reduce([
            hit(x0 / x, y * x0 / x, y0, y1), hit(x1 / x, y * x1 / x, y0, y1),
            hit(y0 / y, x * y0 / y, x0, x1), hit(y1 / y, x * y1 / y, x0, x1),
        ])
    depth = np.minimum(depth, walls)
    on_top = (x * top >= x0) & (x * top <= x1) & (y * top >= y0) & (y * top <= y1)
    depth[on_top] = top
    return depth.astype(np.float32)


def block_volume(size_m, center_m=(0.0, 0.0), **kw) -> float:
    table = np.full((RIG.height, RIG.width), TABLE_M, np.float32)
    cur = render_block(RIG, size_m, center_m)
    rect = Rect(140, 0, 1000, 720)  # wide enough to hold the block and its shadow
    est = estimate_volume(table, cur, rect, RIG.fx, RIG.fy, drift_correction=False, **kw)
    return est.volume_m3 / ML


BLOCK = (0.0793, 0.0857, 0.025)  # the engineering test block, 169.9 ml


def test_column_model_is_exact_for_a_centred_block():
    assert block_volume(BLOCK, model="column") == pytest.approx(169.9, rel=0.01)
    stacked = (0.0793, 0.0857, 0.050)
    assert block_volume(stacked, model="column") == pytest.approx(339.8, rel=0.01)


def test_cone_model_counts_the_air_hidden_behind_steep_sides():
    # Matches the bench reading of a single block on the table (180 ml)
    cone = block_volume(BLOCK, model="cone")
    d, h = TABLE_M, BLOCK[2]
    frustum = BLOCK[0] * BLOCK[1] * (d ** 3 - (d - h) ** 3) / (3 * (d - h) ** 2) / ML
    assert cone == pytest.approx(frustum, rel=0.01)
    assert cone > 169.9 * 1.04


def test_column_model_off_axis_counts_the_visible_wall():
    # Off the optical axis the column model also counts the wall facing the
    # lens, so a tall block reads a little high there; keep objects near centre
    near = block_volume(BLOCK, center_m=(0.02, 0.0), model="column")
    far_tall = block_volume((0.0857, 0.025, 0.0793), center_m=(0.06, 0.0), model="column")
    assert near == pytest.approx(169.9, rel=0.02)
    assert 169.9 < far_tall < 169.9 * 1.15


def test_column_model_reads_food_low_against_bowl_walls():
    # Near the walls a pixel's reference depth is the wall along its line of
    # sight, not the bottom directly below, so the columns are short. This is why
    # the cone model is the default: it stays exact here.
    for ml in (250, 900):
        cone, true = measure(BowlScene(), ml, model="cone")
        column, _ = measure(BowlScene(), ml, model="column")
        assert cone == pytest.approx(true, rel=0.01)
        assert 0.85 * true < column < 0.99 * true


def test_unknown_model_is_rejected():
    table = np.full((RIG.height, RIG.width), TABLE_M, np.float32)
    with pytest.raises(ValueError):
        estimate_volume(table, table, Rect(0, 0, 100, 100), RIG.fx, RIG.fy, model="prism")


# ---------------------------------------------------------------- edge fill

def test_fill_bias_picks_between_mean_and_deepest():
    # A hole column between a raised top (0.45 m) and the table (0.48 m)
    depth = np.full((20, 21), 0.48, np.float32)
    depth[:, :10] = 0.45
    depth[:, 10] = 0.0
    mean = fill_holes(depth, radius=1, passes=1, deep_bias=0.0)[10, 10]
    half = fill_holes(depth, radius=1, passes=1, deep_bias=0.5)[10, 10]
    deep = fill_holes(depth, radius=1, passes=1, deep_bias=1.0)[10, 10]
    assert mean == pytest.approx(0.465, abs=1e-6)
    assert deep == pytest.approx(0.48, abs=1e-6)
    assert half == pytest.approx((mean + deep) / 2, abs=1e-6)


def test_deep_fill_adds_no_volume_at_a_block_edge():
    table = np.full((RIG.height, RIG.width), TABLE_M, np.float32)
    cur = render_block(RIG, BLOCK)
    # Knock out a 4 px band of depth along one long edge, as a stereo camera does
    ys, xs = np.nonzero(cur < TABLE_M - 0.001)
    edge = xs.max()
    holed = cur.copy()
    holed[ys.min():ys.max() + 1, edge - 1:edge + 3] = 0
    rect = Rect(140, 0, 1000, 720)
    vol = lambda b: estimate_volume(table, holed, rect, RIG.fx, RIG.fy, drift_correction=False,
                                    model="column", fill_deep_bias=b).volume_m3 / ML
    assert vol(1.0) < vol(0.5) < vol(0.0)
    assert vol(1.0) == pytest.approx(169.9, rel=0.01)


# ---------------------------------------------------------------- rectangular pans

from app.camera.scene import PanScene  # noqa: E402
from app.volume.geometry import rect_region, rotated_rect_mask  # noqa: E402


def pan_region(scene: PanScene, margin_m: float = 0.01):
    """Measured region around the pan rim (top-down camera)."""
    z = scene.camera_height_m - scene.base_m - scene.depth_m
    k = INTR.fx / z
    cx = INTR.ppx + scene.center_xy_m[0] * k
    cy = INTR.ppy + scene.center_xy_m[1] * k
    w = (scene.top_m[0] + 2 * (scene.rim_width_m + margin_m)) * k
    h = (scene.top_m[1] + 2 * (scene.rim_width_m + margin_m)) * k
    return rect_region(cx, cy, w, h, scene.angle_deg, INTR.width, INTR.height)


def test_pan_scene_volume_is_a_frustum():
    s = PanScene(top_m=(0.2, 0.1), bottom_m=(0.2, 0.1), depth_m=0.05)
    assert s.volume_to(0.02) == pytest.approx(0.2 * 0.1 * 0.02)
    s = PanScene()
    assert 1800 < s.volume_to(s.depth_m) / ML < 2000


@pytest.mark.parametrize("kw", [{}, {"angle_deg": 25}, {"center_xy_m": (0.04, -0.03), "angle_deg": -10}])
def test_pan_flat_fill_volume(kw):
    scene = PanScene(**kw)
    empty, _ = scene.render(INTR)
    for ml in (50, 600, 1600):
        scene.fill_height_m = scene.fill_height_for(ml * ML)
        full, _ = scene.render(INTR)  # the empty pan is cached; only the fill changes
        est = estimate_volume(empty, full, None, INTR.fx, INTR.fy, region=pan_region(scene))
        assert est.volume_m3 / ML == pytest.approx(scene.fill_volume_m3 / ML, rel=0.01, abs=1.0)
        assert est.offset_m == pytest.approx(0.0, abs=1e-6)  # the ring is all table


def test_pan_drift_and_moved_pan():
    scene = PanScene()
    empty, _ = scene.render(INTR)
    region = pan_region(scene)
    # 2 mm drift everywhere is measured on the ring and removed
    est = estimate_volume(empty, empty + 0.002, None, INTR.fx, INTR.fy, region=region)
    assert est.offset_m == pytest.approx(0.002, abs=1e-5)
    assert abs(est.volume_m3 / ML) < 1.0
    # The pan moved 15 mm: its rim now lies across the ring
    moved, _ = PanScene(center_xy_m=(0.015, 0.0)).render(INTR)
    est = estimate_volume(empty, moved, None, INTR.fx, INTR.fy, region=region)
    assert est.ring_changed_fraction > 0.02


def test_rect_region_masks():
    reg = rect_region(200.0, 150.0, 120.0, 60.0, 30.0, 400, 300)
    assert reg.inside.sum() == pytest.approx(120 * 60, rel=0.02)
    band = max(6, 0.06 * 60)
    assert reg.ring.sum() == pytest.approx((120 + 2 * band) * (60 + 2 * band) - 120 * 60, rel=0.05)
    assert not (reg.inside & reg.ring).any()
    # Clipped at the image edge: masks stay the crop's size
    reg = rect_region(10.0, 10.0, 60.0, 40.0, 0.0, 400, 300)
    assert reg.rect.x == 0 and reg.inside.shape == (reg.rect.height, reg.rect.width)


def test_rotated_rect_mask_axis():
    ys, xs = np.mgrid[0:100, 0:100]
    m = rotated_rect_mask(xs, ys, 50, 50, 80, 10, 90)  # width axis turned onto +y
    assert m[50, 46] and m[10, 50] and not m[50, 10]


def test_rect_roi_rescale_and_region():
    roi = Roi(x=64, y=48, width=320, height=240, image_width=640, image_height=480, shape="rect", angle_deg=12)
    s = roi.scaled_to(1280, 960)
    assert (s.x, s.width, s.shape, s.angle_deg) == (128, 640, "rect", 12)
    reg = roi.region(640, 480)
    assert reg.inside.sum() == pytest.approx(320 * 240, rel=0.02)
    # Round bowls keep the inscribed ellipse
    reg = Roi(x=0, y=0, width=100, height=100, image_width=640, image_height=480).region(640, 480)
    assert reg.inside.sum() == pytest.approx(math.pi * 50 ** 2, rel=0.02)


def test_far_outliers_are_rejected():
    # A passive stereo camera can report a reflection in shiny metal as metres
    # away. Depth is cubed, so a few such pixels used to add hundreds of ml.
    scene = BowlScene()
    empty, _ = scene.render(INTR)
    scene.fill_height_m = scene.fill_height_for(250 * ML)
    full, _ = scene.render(INTR)
    rect = bowl_rect(scene)
    clean = estimate_volume(empty, full, rect, INTR.fx, INTR.fy).volume_m3 / ML
    rng = np.random.default_rng(1)
    bad_ref, bad_cur = empty.copy(), full.copy()
    for img in (bad_ref, bad_cur):  # 300 bogus pixels inside the bowl each, 0.6–4 m away
        ys = rng.integers(rect.y + rect.height // 4, rect.y + 3 * rect.height // 4, 300)
        xs = rng.integers(rect.x + rect.width // 4, rect.x + 3 * rect.width // 4, 300)
        img[ys, xs] = rng.uniform(0.6, 4.0, 300)
    est = estimate_volume(bad_ref, bad_cur, rect, INTR.fx, INTR.fy)
    assert est.volume_m3 / ML == pytest.approx(clean, abs=2.0)
    assert 500 < est.rejected_far <= 600


def test_far_outliers_rejected_in_a_pan():
    scene = PanScene()
    empty, _ = scene.render(INTR)
    region = pan_region(scene)
    bad = empty.copy()
    bad[200:204, 400:404] = 3.0  # a reflection in the empty scan
    est = estimate_volume(bad, empty, None, INTR.fx, INTR.fy, region=region)
    assert abs(est.volume_m3 / ML) < 1.0


def test_pan_with_ring_on_its_rim_keeps_its_floor():
    # ROI on the inner edge of the rim (as from wall detection): the ring lies on
    # the rim, 5 cm above the floor. The floor must not be rejected as "far".
    scene = PanScene()
    empty, _ = scene.render(INTR)
    region = pan_region(scene, margin_m=-scene.rim_width_m)
    scene.fill_height_m = scene.fill_height_for(400 * ML)
    full, _ = scene.render(INTR)
    est = estimate_volume(empty, full, None, INTR.fx, INTR.fy, region=region)
    assert est.rejected_far == 0
    assert est.volume_m3 / ML == pytest.approx(400, rel=0.01)
    bogus = full.copy()
    bogus[240, 300:310] = 3.0  # reflections still rejected
    assert estimate_volume(empty, bogus, None, INTR.fx, INTR.fy, region=region).rejected_far == 10


def test_fill_enclosed_holes_bridges_large_holes_but_not_the_border():
    h, w = 300, 400
    ys, xs = np.mgrid[0:h, 0:w]
    plane = (0.28 + 0.00002 * xs + 0.00003 * ys).astype(np.float32)  # tilted floor
    depth = plane.copy()
    depth[100:180, 150:260] = 0  # glare spot, 80 × 110 px
    depth[:, :20] = 0  # blind band on the left edge
    out, filled = fill_enclosed_holes(depth)
    assert filled.sum() == 80 * 110
    assert np.all(out[:, :20] == 0)
    assert np.abs(out[100:180, 150:260] - plane[100:180, 150:260]).max() < 0.0005


def test_whole_view_roi_without_ring():
    # A hotel pan filling the view, measured over the whole image: no ring, so no
    # drift correction, and the floor must not be rejected as "far"
    scene = PanScene(camera_height_m=0.40, top_m=(0.50, 0.30), bottom_m=(0.47, 0.27), depth_m=0.065)
    empty, _ = scene.render(INTR)
    region = rect_region(INTR.width / 2, INTR.height / 2, INTR.width, INTR.height, 0.0, INTR.width, INTR.height)
    scene.fill_height_m = 0.01  # a layer covering the floor (and the visible walls' bottom)
    full, _ = scene.render(INTR)
    est = estimate_volume(empty, full, None, INTR.fx, INTR.fy, region=region)
    assert est.offset_m is None and est.rejected_far == 0
    # Exact for the layer inside the view: 1 cm over the floor's visible part
    z = scene.camera_height_m - scene.base_m
    floor_view = min(scene.bottom_m[0], INTR.width * z / INTR.fx) * min(scene.bottom_m[1], INTR.height * z / INTR.fy)
    assert est.volume_m3 == pytest.approx(floor_view * 0.01, rel=0.05)


@pytest.mark.parametrize("tilt_deg,toward", [(0.0, None), (5.0, 90.0), (12.0, 180.0), (3.0, -45.0)])
def test_surface_tilt(tilt_deg, toward):
    from app.volume.geometry import surface_tilt
    # A plane 0.28 m away on the axis, tilted so it gets farther towards `toward`
    t = math.tan(math.radians(tilt_deg))
    a = math.radians(toward or 0.0)
    gx, gy = t * math.cos(a), t * math.sin(a)  # z = 0.28 + gx·X + gy·Y
    v, u = np.mgrid[0:INTR.height, 0:INTR.width]
    xn, yn = (u - INTR.ppx) / INTR.fx, (v - INTR.ppy) / INTR.fy
    z = (0.28 / (1 - gx * xn - gy * yn)).astype(np.float32)
    z[100:110, :] = 0.2  # a stray ridge (outliers) is ignored
    z[300:305, 100:400] = 6.5  # and reflections read metres away
    got = surface_tilt(z, INTR.fx, INTR.fy, INTR.ppx, INTR.ppy, np.ones(z.shape, bool))
    assert got[0] == pytest.approx(tilt_deg, abs=0.05)
    if toward is not None:
        assert got[1] == pytest.approx(toward, abs=0.5) or abs(abs(got[1]) - 180) < 0.5 and abs(toward) == 180


def test_plane_fit_rms_and_subpixel():
    from app.volume.geometry import plane_fit_rms, stereo_subpixel
    rng = np.random.default_rng(0)
    v, u = np.mgrid[0:INTR.height, 0:INTR.width]
    xn = (u - INTR.ppx) / INTR.fx
    z = 0.30 / (1 - 0.1 * xn)  # tilted plane
    noisy = (z + rng.normal(0, 0.001, z.shape)).astype(np.float32)
    noisy[50:60, :] = 5.0  # reflections are not counted
    rms = plane_fit_rms(noisy, INTR.fx, INTR.fy, INTR.ppx, INTR.ppy, np.ones(z.shape, bool))
    assert rms == pytest.approx(0.001, rel=0.05)
    # D405 at 30 cm with fx 650: 1 mm RMS is about 0.13 px of matching error
    assert stereo_subpixel(0.001, 0.30, 650, 0.018) == pytest.approx(0.13, abs=0.001)
