"""VolumeService end to end, with a fake capture that renders the bowl scene."""
import numpy as np
import pytest

from app.camera.base import FrameSet, StreamIntrinsics
from app.camera.scene import BowlScene
from app.config import AppConfig
from app.volume import calibration
from app.volume.calibration import RimCircle, Roi, VolumeSettings
from app.volume.service import CalibrationError, VolumeService

INTR = StreamIntrinsics(width=640, height=480, fx=576, fy=576, ppx=320, ppy=240)


class FakeCapture:
    def __init__(self):
        self.config = AppConfig()
        self.scene = BowlScene()
        self.intr = INTR
        self.n = 0
        self.rng = np.random.default_rng(0)
        self.holes_in_rim = None  # RimCircle: blank out the outer 10 mm inside it
        self.glare = None  # (y0, y1, x0, x1): no depth there (e.g. a reflection)

    def latest(self):
        self.n += 1
        depth, _ = self.scene.render(self.intr)
        depth = depth + self.rng.normal(0, 0.0005, depth.shape).astype(np.float32)
        if self.holes_in_rim is not None:
            c = self.holes_in_rim
            ys, xs = np.mgrid[0:depth.shape[0], 0:depth.shape[1]]
            rr = np.hypot(xs - c.cx, ys - c.cy)
            depth[(rr < c.radius_px) & (rr > c.radius_px - 8 * c.px_per_mm)] = 0
        if self.glare is not None:
            y0, y1, x0, x1 = self.glare
            depth[y0:y1, x0:x1] = 0
        return FrameSet(timestamp=float(self.n), frame_number=self.n, depth=depth, depth_aligned_to_color=True)

    def intrinsics(self):
        return {"depth": self.intr.to_dict()}

    def status(self):
        return {"device": {"serial_number": "TEST"}}


@pytest.fixture
def svc(tmp_path, monkeypatch):
    monkeypatch.setattr(calibration, "CALIBRATION_PATH", tmp_path / "calibration.yaml")
    monkeypatch.setattr(calibration, "REFERENCE_PATH", tmp_path / "reference_depth.npz")
    cap = FakeCapture()
    s = VolumeService(cap)
    # Rim is ~84 mm radius at 0.372 m → ~130 px; draw ~1 cm outside it
    s.set_bowl_roi(Roi(x=175, y=95, width=290, height=290, image_width=640, image_height=480))
    return s, cap


def test_states_before_calibration(tmp_path, monkeypatch):
    monkeypatch.setattr(calibration, "CALIBRATION_PATH", tmp_path / "c.yaml")
    monkeypatch.setattr(calibration, "REFERENCE_PATH", tmp_path / "r.npz")
    s = VolumeService(FakeCapture())
    assert s.compute()["state"] == "no_roi"
    s.set_bowl_roi(Roi(x=0, y=0, width=10, height=10, image_width=640, image_height=480))
    assert s.compute()["state"] == "not_calibrated"
    with pytest.raises(CalibrationError):
        s.measure(3)


def test_scan_measure_and_persist(svc):
    s, cap = svc
    s.scan_reference(frames=5)
    assert s.calibration.reference.bowl_valid_fraction == 1.0

    cap.scene.fill_height_m = cap.scene.fill_height_for(250e-6)
    m = s.measure(frames=5)
    assert m["volume_ml"] == pytest.approx(cap.scene.fill_volume_m3 * 1e6, abs=3)
    assert m["warnings"] == []

    live = s.compute()
    assert live["state"] == "ok"
    assert live["volume_ml"] == pytest.approx(250, abs=5)

    # Reloads from disk
    s2 = VolumeService(cap)
    assert s2.calibration.reference is not None
    assert s2.measure(frames=3)["volume_ml"] == pytest.approx(250, abs=3)


def test_scale_factor(svc):
    s, cap = svc
    s.scan_reference(frames=3)
    cap.scene.fill_height_m = cap.scene.fill_height_for(100e-6)
    s.set_settings(VolumeSettings(scale_factor=1.1))
    m = s.measure(frames=3)
    assert m["volume_ml"] == pytest.approx(m["raw_volume_ml"] * 1.1, abs=0.2)


def test_live_window_follows_settings(svc):
    s, cap = svc  # FakeCapture frames are 1 s apart
    s.scan_reference(frames=3)
    s.set_settings(VolumeSettings(live_smoothing_s=3))
    assert [s.compute()["window"] for _ in range(6)] == [1, 2, 3, 4, 4, 4]
    r = s.compute()
    assert r["window_s"] == 3 and r["smoothing_s"] == 3

    # A jump over live_jump_ml restarts the window...
    cap.scene.fill_height_m = cap.scene.fill_height_for(100e-6)
    r = s.compute()
    assert r["window"] == 1 and r["volume_ml"] == pytest.approx(100, abs=5)
    # ...unless the threshold is above it
    s.set_settings(VolumeSettings(live_smoothing_s=3, live_jump_ml=500))
    s.compute()
    cap.scene.fill_height_m = 0
    assert s.compute()["window"] == 2

    # A shorter window drops old frames at once
    s.set_settings(VolumeSettings(live_smoothing_s=0.5))
    assert [s.compute()["window"] for _ in range(3)] == [1, 1, 1]


def test_resolution_change_invalidates_reference(svc):
    s, cap = svc
    s.scan_reference(frames=3)
    cap.intr = StreamIntrinsics(width=848, height=480, fx=610, fy=610, ppx=424, ppy=240)
    r = s.compute()
    assert r["state"] == "invalid_calibration"
    with pytest.raises(CalibrationError, match="Tare again"):
        s.measure(3)


def test_clear_reference(svc):
    s, _ = svc
    s.scan_reference(frames=3)
    s.clear_reference()
    assert not calibration.calibration_paths("default")[1].exists()
    assert s.compute()["state"] == "not_calibrated"


def test_detect_bowl(svc):
    s, cap = svc
    found = s.detect_bowl(frames=3)
    assert (found["image_width"], found["image_height"]) == (640, 480)
    best = found["candidates"][0]
    # Mock intrinsics: rim outer edge ~91.7 mm radius at 0.372 m → ~142 px, centred
    assert abs(best["cx"] - 320) < 1.5 and abs(best["cy"] - 240) < 1.5
    assert best["radius_px"] == pytest.approx(0.0917 * 576 / 0.372, abs=2)
    assert best["diameter_mm"] == pytest.approx(183, abs=4)


def test_bowl_rim_sets_roi_and_coverage(svc):
    s, cap = svc
    best = s.detect_bowl(frames=3)["candidates"][0]
    rim = RimCircle(cx=best["cx"], cy=best["cy"], radius_px=best["radius_px"], px_per_mm=best["px_per_mm"],
                    image_width=640, image_height=480)
    cal = s.set_bowl_rim(rim, margin_mm=10)
    roi = cal.bowl_roi
    assert roi.width == pytest.approx(2 * (best["radius_px"] + 10 * best["px_per_mm"]), abs=2)
    assert abs(roi.x + roi.width / 2 - best["cx"]) <= 1
    cov = s.compute()["coverage"]
    assert cov["interior"] == pytest.approx(1.0, abs=0.01) and cov["rim"] == pytest.approx(1.0, abs=0.01)
    # Holes in the rim band show up in the rim figure only
    cap.holes_in_rim = rim
    cov = s.compute()["coverage"]
    assert cov["rim"] < 0.5 and cov["interior"] > 0.99
    # Drawing an ROI by hand forgets the rim
    assert s.set_bowl_roi(roi).bowl_rim is None
    assert s.compute()["coverage"]["rim"] is None


def test_preset_mismatch_warns(svc):
    s, cap = svc
    cap.config = AppConfig.model_validate({"camera": {"visual_preset": "High Accuracy"}})
    s.scan_reference(frames=3)
    assert s.calibration.reference.visual_preset == "High Accuracy"
    assert s.measure(frames=3)["warnings"] == []
    cap.config = AppConfig.model_validate({"camera": {"visual_preset": "Default"}})
    assert any("Tare again" in w for w in s.measure(frames=3)["warnings"])


def test_calibration_per_camera_setup(svc):
    s, cap = svc
    s.scan_reference(frames=3)
    assert s.compute()["state"] == "ok"
    cal_path, ref_path = calibration.calibration_paths("default")
    assert cal_path.exists() and ref_path.exists()

    # Switching to another camera setup starts from an empty calibration...
    cap.config = AppConfig.model_validate({
        "active_camera": "D405",
        "cameras": {"default": {}, "D405": {"model": "D405"}}})
    assert s.compute()["state"] == "no_roi"
    assert s.calibration.reference is None
    s.set_bowl_roi(Roi(x=0, y=0, width=10, height=10, image_width=640, image_height=480))
    assert calibration.calibration_paths("D405")[0].exists()

    # ...and switching back restores the first one
    cap.config = cap.config.model_copy(update={"active_camera": "default"})
    assert s.compute()["state"] == "ok"
    assert s.calibration.bowl_roi.width == 290


def test_scan_aborts_if_camera_switches(svc, monkeypatch):
    s, cap = svc
    other = AppConfig.model_validate({"active_camera": "b", "cameras": {"default": {}, "b": {}}})
    orig = s._collect

    def collect_then_switch(n):
        frames = orig(n)
        cap.config = other
        return frames

    monkeypatch.setattr(s, "_collect", collect_then_switch)
    with pytest.raises(CalibrationError, match="active camera changed"):
        s.scan_reference(frames=3)
    assert not calibration.calibration_paths("b")[1].exists()


def test_legacy_calibration_adopted(tmp_path, monkeypatch):
    monkeypatch.setattr(calibration, "CALIBRATION_PATH", tmp_path / "calibration.yaml")
    monkeypatch.setattr(calibration, "REFERENCE_PATH", tmp_path / "reference_depth.npz")
    calibration.save_calibration(calibration.Calibration(
        bowl_roi=Roi(x=1, y=2, width=30, height=30, image_width=640, image_height=480)))
    cap = FakeCapture()
    cap.config = AppConfig.model_validate({"camera": {"model": "D415"}})
    s = VolumeService(cap)
    assert s.calibration.bowl_roi.x == 1
    assert not (tmp_path / "calibration.yaml").exists()
    assert (tmp_path / "calibration.D415.yaml").exists()


def test_legacy_calibration_goes_to_scanning_camera(tmp_path, monkeypatch):
    monkeypatch.setattr(calibration, "CALIBRATION_PATH", tmp_path / "calibration.yaml")
    monkeypatch.setattr(calibration, "REFERENCE_PATH", tmp_path / "reference_depth.npz")
    ref = calibration.ReferenceScan(frames=3, captured_at="x", image_width=640, image_height=480,
                                    fx=1, fy=1, ppx=0, ppy=0, orientation=0, aligned_to_color=True,
                                    camera_serial="111")
    calibration.save_calibration(calibration.Calibration(reference=ref))
    calibration.save_reference_depth(np.ones((480, 640), np.float32))
    cap = FakeCapture()
    # The D405 is active, but the scan came from the D415 (serial 111)
    cap.config = AppConfig.model_validate({"active_camera": "D405", "cameras": {
        "D415": {"serial_number": "111"}, "D405": {"serial_number": "222"}}})
    s = VolumeService(cap)
    assert s.calibration.reference is None
    assert calibration.calibration_paths("D415")[0].exists()
    assert calibration.calibration_paths("D415")[1].exists()


def test_rectangular_pan_end_to_end(tmp_path, monkeypatch):
    from app.camera.scene import PanScene
    from app.volume.calibration import PanRect

    monkeypatch.setattr(calibration, "CALIBRATION_PATH", tmp_path / "calibration.yaml")
    monkeypatch.setattr(calibration, "REFERENCE_PATH", tmp_path / "reference_depth.npz")
    cap = FakeCapture()
    cap.scene = PanScene(angle_deg=15)
    s = VolumeService(cap)
    found = s.detect_bowl(frames=3, shape="rectangle")
    assert found["shape"] == "rectangle"
    c = found["candidates"][0]
    assert c["width_mm"] == pytest.approx(250, abs=4) and c["height_mm"] == pytest.approx(200, abs=4)
    assert c["angle_deg"] == pytest.approx(15, abs=1)
    pan = PanRect(cx=c["cx"], cy=c["cy"], width_px=c["width_px"], height_px=c["height_px"],
                  angle_deg=c["angle_deg"], px_per_mm=c["px_per_mm"], image_width=640, image_height=480)
    cal = s.set_bowl_pan(pan, margin_mm=10)
    assert cal.bowl_roi.shape == "rect" and cal.bowl_rim is None
    s.scan_reference(frames=3)
    cap.scene.fill_height_m = cap.scene.fill_height_for(500e-6)
    m = s.measure(frames=5)
    assert m["volume_ml"] == pytest.approx(500, abs=8)
    cov = s.compute()["coverage"]
    assert cov["interior"] > 0.99 and cov["rim"] is not None
    # Round detection on the same frame is still available
    assert s.detect_bowl(frames=3)["shape"] == "circle"
    # Picking a round rim forgets the pan
    rim = RimCircle(cx=320, cy=240, radius_px=100, px_per_mm=1.5, image_width=640, image_height=480)
    assert s.set_bowl_rim(rim, 10).bowl_pan is None


def test_tare_with_contents_measures_the_addition(svc):
    s, cap = svc
    cap.scene.fill_height_m = cap.scene.fill_height_for(100e-6)
    s.scan_reference(frames=3)
    cap.scene.fill_height_m = cap.scene.fill_height_for(250e-6)
    assert s.measure(frames=3)["volume_ml"] == pytest.approx(150, abs=3)


def test_glare_hole_in_the_tare_still_counts_material_on_it(svc):
    s, cap = svc
    cap.glare = (215, 265, 295, 345)  # 50 px glare spot on the bowl floor, empty bowl only
    s.scan_reference(frames=3)
    assert s.calibration.reference.bowl_filled_fraction > 0.02
    cap.glare = None  # material now covers it
    cap.scene.fill_height_m = cap.scene.fill_height_for(250e-6)
    assert s.measure(frames=3)["volume_ml"] == pytest.approx(250, abs=4)
    # Without filling, the spot is left out of the sum and the reading is low
    s.set_settings(VolumeSettings(fill_holes=False))
    assert s.measure(frames=3)["volume_ml"] < 240


def test_depth_quality_on_a_flat_surface(svc):
    s, cap = svc
    # ROI on a flat patch of table in the corner, away from the bowl
    s.set_bowl_roi(Roi(x=0, y=0, width=150, height=150, image_width=640, image_height=480, shape="rect"))
    q = s.depth_quality(frames=10)
    assert q["frames"] == 10 and q["fill_rate"] > 0.99
    # FakeCapture adds 0.5 mm of noise per frame (median per-pixel sd of 10
    # samples sits a little below σ)
    assert q["temporal_noise_mm"] == pytest.approx(0.5, abs=0.06)
    assert q["plane_rms_mm"] == pytest.approx(0.5, abs=0.05)
    assert q["subpixel"] is None  # no stereo baseline from a fake camera
