import numpy as np

from app.camera.filters import smooth_depth


def _step_scene(seed=0):
    rng = np.random.default_rng(seed)
    clean = np.full((240, 320), 0.30, np.float32)
    clean[:, 160:] = 0.28  # 20 mm step
    noisy = clean + rng.normal(0, 0.001, clean.shape).astype(np.float32)
    return clean, noisy


def test_smoothing_reduces_noise_and_keeps_edges():
    clean, noisy = _step_scene()
    out = smooth_depth(noisy, 3, 0.004)
    flat = (slice(None), slice(20, 140))
    assert np.std(out[flat] - clean[flat]) < 0.4 * np.std(noisy[flat] - clean[flat])
    # The step stays sharp: pixels next to it are within 1 mm of their own side
    assert np.all(np.abs(out[:, 158:162] - clean[:, 158:162]) < 0.0015)


def test_smoothing_keeps_holes_and_ignores_outliers():
    clean, noisy = _step_scene()
    noisy[100:110, 50:60] = 0
    noisy[50, 50] = 4.0  # reflection read metres away
    out = smooth_depth(noisy, 3, 0.004)
    assert np.all(out[100:110, 50:60] == 0)
    around = out[48:53, 48:53].copy()
    around[2, 2] = 0.30
    assert np.all(np.abs(around - 0.30) < 0.003)  # neither holes nor the outlier bleed
    assert np.all(np.abs(out[95:100, 50:60] - 0.30) < 0.003)

