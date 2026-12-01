import cv2
import numpy as np
import pytest

from app.camera.base import StreamIntrinsics
from app.camera.scene import BowlScene
from app.volume.detect import detect_rims

INTR = StreamIntrinsics(width=848, height=480, fx=610, fy=610, ppx=424, ppy=240)
# Tan bowl on a light table: little color contrast
PALETTE = np.array([[90, 130, 150], [160, 190, 205], [170, 200, 215], [170, 215, 235]], np.uint8)


def render(scene: BowlScene, seed: int = 0):
    depth, label = scene.render(INTR)
    rng = np.random.default_rng(seed)
    depth = depth + rng.normal(0, 0.0007, depth.shape).astype(np.float32)
    depth[rng.random(depth.shape) < 0.03] = 0
    return depth, PALETTE[label].copy(), label


def truth(scene: BowlScene):
    z = scene.camera_height_m - scene.base_m - scene.bowl_depth_m
    r = (scene.opening_radius_m + scene.rim_width_m) * INTR.fx / z
    return INTR.ppx + scene.center_xy_m[0] / z * INTR.fx, INTR.ppy + scene.center_xy_m[1] / z * INTR.fy, r


@pytest.mark.parametrize("kw", [{}, {"center_xy_m": (0.05, -0.03)}, {"fill_height_m": 0.03}])
def test_finds_outer_rim(kw):
    scene = BowlScene(**kw)
    depth, color, _ = render(scene)
    found = detect_rims(depth, INTR.fx, color, min_step_m=0.005)
    cx, cy, r = truth(scene)
    best = found[0]
    assert np.hypot(best.cx - cx, best.cy - cy) < 1.0
    assert best.radius_px == pytest.approx(r, abs=1.5)
    assert best.rim_step_m == pytest.approx(scene.bowl_depth_m + scene.base_m, abs=0.005)
    assert best.diameter_m == pytest.approx(2 * (scene.opening_radius_m + scene.rim_width_m), rel=0.02)


def test_depth_alone_is_enough():
    scene = BowlScene()
    depth, _, _ = render(scene)
    found = detect_rims(depth, INTR.fx, None, min_step_m=0.005)
    cx, cy, r = truth(scene)
    assert found and found[0].sources == ["depth"]
    assert np.hypot(found[0].cx - cx, found[0].cy - cy) < 1.0


def test_flat_circle_on_table_is_not_a_bowl():
    # A traced outline on the table: visible in color, flat in depth
    scene = BowlScene(center_xy_m=(0.0, 0.0))
    depth, color, label = render(scene)
    cv2.circle(color, (700, 240), 90, (40, 40, 40), 3)
    found = detect_rims(depth, INTR.fx, color, min_step_m=0.005)
    assert all(np.hypot(c.cx - 700, c.cy - 240) > 20 for c in found)
    assert len(found) >= 1


def test_object_across_rim_does_not_move_centre():
    scene = BowlScene()
    depth, color, _ = render(scene)
    cx, cy, r = truth(scene)
    # A spoon handle lying across the right side of the rim, 1 cm above it
    z_rim = scene.camera_height_m - scene.base_m - scene.bowl_depth_m
    y0 = int(cy) - 6
    depth[y0:y0 + 12, int(cx + r - 40):int(cx + r + 40)] = z_rim - 0.01
    found = detect_rims(depth, INTR.fx, color, min_step_m=0.005)
    assert np.hypot(found[0].cx - cx, found[0].cy - cy) < 1.5
    assert found[0].radius_px == pytest.approx(r, abs=2)


def test_stereo_shadow_beside_rim():
    # D400 cameras leave a band with no depth on the table just outside a raised
    # edge (here 8 px on the left). The edge belongs at the rim, not past the gap.
    scene = BowlScene()
    depth, _, label = render(scene)
    cx, cy, r = truth(scene)
    ys, xs = np.mgrid[0:depth.shape[0], 0:depth.shape[1]]
    rr = np.hypot(xs - cx, ys - cy)
    depth[(rr > r) & (rr < r + 8) & (xs < cx)] = 0
    found = detect_rims(depth, INTR.fx, None, min_step_m=0.005)
    assert np.hypot(found[0].cx - cx, found[0].cy - cy) < 1.0
    assert found[0].radius_px == pytest.approx(r, abs=1.5)


def test_far_background_does_not_hide_the_rim():
    # A big region far beyond the table (floor past the table edge) used to
    # squash the depth contrast so the rim vanished from the Hough image
    scene = BowlScene()
    depth, _, _ = render(scene)
    depth[:, :150] = 1.7
    found = detect_rims(depth, INTR.fx, None, min_step_m=0.005)
    cx, cy, r = truth(scene)
    assert found and np.hypot(found[0].cx - cx, found[0].cy - cy) < 1.0


# ---------------------------------------------------------------- rectangular pans

from app.camera.scene import PanScene  # noqa: E402
from app.volume.detect import detect_pans  # noqa: E402


def pan_truth(scene: PanScene):
    z = scene.camera_height_m - scene.base_m - scene.depth_m
    k = INTR.fx / z
    return (INTR.ppx + scene.center_xy_m[0] * k, INTR.ppy + scene.center_xy_m[1] * k,
            (scene.top_m[0] + 2 * scene.rim_width_m) * k, (scene.top_m[1] + 2 * scene.rim_width_m) * k)


def noisy_pan(scene: PanScene, seed: int = 0):
    depth, _ = scene.render(INTR)
    rng = np.random.default_rng(seed)
    depth = depth + rng.normal(0, 0.0007, depth.shape).astype(np.float32)
    depth[rng.random(depth.shape) < 0.03] = 0
    return depth


SMALL_PAN = dict(top_m=(0.18, 0.13), bottom_m=(0.165, 0.115))


@pytest.mark.parametrize("kw", [{}, {"angle_deg": 20}, {"angle_deg": -35, "center_xy_m": (0.05, 0.01), **SMALL_PAN},
                                {"fill_height_m": 0.02}])
def test_finds_pan(kw):
    scene = PanScene(**kw)
    found = detect_pans(noisy_pan(scene), INTR.fx, min_step_m=0.005)
    cx, cy, w, h = pan_truth(scene)
    best = found[0]
    assert np.hypot(best.cx - cx, best.cy - cy) < 2.0
    assert best.width_px == pytest.approx(w, abs=3) and best.height_px == pytest.approx(h, abs=3)
    assert best.angle_deg == pytest.approx(scene.angle_deg, abs=1.0)
    assert best.width_m == pytest.approx(scene.top_m[0] + 2 * scene.rim_width_m, rel=0.02)
    assert best.rim_step_m == pytest.approx(scene.depth_m + scene.base_m, abs=0.004)


def test_square_pan_angle_stays_in_range():
    scene = PanScene(top_m=(0.15, 0.15), bottom_m=(0.135, 0.135), angle_deg=40)
    best = detect_pans(noisy_pan(scene), INTR.fx, min_step_m=0.005)[0]
    # A square turned 40° is the same as one turned -50°; either side is fine
    assert -45 < best.angle_deg <= 45
    assert best.width_px == pytest.approx(best.height_px, rel=0.03)


def test_hollow_pan_ranks_above_a_solid_box():
    scene = PanScene(center_xy_m=(-0.06, 0.0), top_m=(0.16, 0.12), bottom_m=(0.15, 0.11))
    depth = noisy_pan(scene)
    # A solid box (e.g. a keyboard) beside the pan, 4 cm tall
    depth[150:330, 640:780] = scene.camera_height_m - 0.04
    found = detect_pans(depth, INTR.fx, min_step_m=0.005)
    cx, cy, _, _ = pan_truth(scene)
    assert len(found) >= 2
    assert np.hypot(found[0].cx - cx, found[0].cy - cy) < 2.0
    assert found[0].inside_depth_m > 0.03


def test_flat_sheet_on_table_is_not_a_pan():
    scene = PanScene()
    depth, _ = scene.render(INTR)
    flat = np.full_like(depth, scene.camera_height_m)
    flat[100:300, 100:400] -= 0.002  # a 2 mm cutting board
    assert detect_pans(flat, INTR.fx, min_step_m=0.005) == []


def test_pan_cut_by_image_edge_is_skipped():
    scene = PanScene(center_xy_m=(0.2, 0.0))
    assert detect_pans(noisy_pan(scene), INTR.fx, min_step_m=0.005) == []


# A full-size hotel pan, 65 mm deep, close enough to fill the view (no table)
HOTEL = dict(camera_height_m=0.40, top_m=(0.50, 0.30), bottom_m=(0.47, 0.27), depth_m=0.065)


def test_hotel_pan_filling_the_view_is_found_by_its_walls():
    scene = PanScene(**HOTEL)  # every rim just out of view
    found = detect_pans(noisy_pan(scene), INTR.fx, min_step_m=0.005)
    assert len(found) == 1
    c = found[0]
    assert c.kind == "walls" and c.clipped
    assert c.width_px >= INTR.width - 3 and c.height_px >= INTR.height - 3
    assert 0.03 <= c.rim_step_m <= 0.07


def test_hotel_pan_walls_stop_at_a_visible_rim():
    scene = PanScene(**HOTEL, center_xy_m=(0.04, 0.0))  # left rim in view, table beyond it
    c = detect_pans(noisy_pan(scene), INTR.fx, min_step_m=0.005)[0]
    z = scene.camera_height_m - scene.base_m - scene.depth_m
    left = INTR.ppx + (scene.center_xy_m[0] - scene.top_m[0] / 2) * INTR.fx / z  # inner rim edge
    assert c.kind == "walls" and c.clipped
    # Stops within a wall step below the rim, not on the table beyond it
    assert left - 2 <= c.cx - c.width_px / 2 <= left + 12
    assert c.rim_step_m == pytest.approx(scene.depth_m, abs=0.008)


def test_pan_on_table_keeps_the_outer_rim_outline():
    scene = PanScene()
    found = detect_pans(noisy_pan(scene), INTR.fx, min_step_m=0.005)
    assert found[0].kind == "rim"
    assert all(c.kind == "rim" for c in found)  # the inner (walls) outline is a duplicate


def test_flat_table_has_no_walls():
    from app.volume.detect import detect_pan_walls
    rng = np.random.default_rng(0)
    flat = (0.4 + rng.normal(0, 0.001, (INTR.height, INTR.width))).astype(np.float32)
    assert detect_pan_walls(flat, INTR.fx) == []


@pytest.mark.parametrize("tilt_deg", [9.0, -9.0, 15.0])
def test_tilted_view_detect_then_measure(tilt_deg):
    # Camera tilted (or pan mounted at an angle) with the pan centred in view:
    # detection, ROI and volume all hold; the volume needs no tilt correction
    import math
    from app.volume.calibration import PanRect
    from app.volume.geometry import estimate_volume, surface_tilt
    h_cam = 0.62
    scene = PanScene(camera_height_m=h_cam, top_m=(0.50, 0.30), bottom_m=(0.47, 0.27), depth_m=0.065,
                     tilt_deg=tilt_deg, center_xy_m=(0.0, -h_cam * math.tan(math.radians(tilt_deg))))
    empty = noisy_pan(scene)
    c = detect_pans(empty, INTR.fx, min_step_m=0.005)[0]
    assert not c.clipped and c.rectangularity > 0.9
    clean, _ = scene.render(INTR)
    mid = np.zeros(clean.shape, bool)
    mid[150:330, 250:600] = True
    assert surface_tilt(clean, INTR.fx, INTR.fy, INTR.ppx, INTR.ppy, mid)[0] == pytest.approx(abs(tilt_deg), abs=0.05)
    region = PanRect(cx=c.cx, cy=c.cy, width_px=c.width_px, height_px=c.height_px, angle_deg=c.angle_deg,
                     px_per_mm=c.px_per_m / 1000, image_width=INTR.width,
                     image_height=INTR.height).roi(10).region(INTR.width, INTR.height)
    for ml in (200, 4000):
        scene.fill_height_m = scene.fill_height_for(ml * 1e-6)
        full, _ = scene.render(INTR)
        est = estimate_volume(clean, full, None, INTR.fx, INTR.fy, region=region)
        assert est.volume_m3 / 1e-6 == pytest.approx(scene.fill_volume_m3 / 1e-6, rel=0.003)
