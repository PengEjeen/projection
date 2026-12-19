import cv2
import numpy as np
import pytest
from procam.decode import decode
from procam.patterns import NCOL
from procam.planar import check_consistency, fit_wall, warp_content


@pytest.fixture(scope="module")
def wall(rig, capture):
    dec = decode(capture(noise_sigma=2.0, blur_sigma=0.6, seed=3))
    return dec, fit_wall(dec)


def test_homography_matches_ground_truth(rig, wall):
    cam, proj, _, gt = rig
    dec, res = wall
    v = gt["valid"] & dec["valid"]
    X = gt["xyz_cam"][v].astype(np.float64)
    P = X @ proj.R.T + proj.t  # continuous GT projector coordinates
    true = np.stack([proj.fx * P[:, 0] / P[:, 2] + proj.cx, proj.fy * P[:, 1] / P[:, 2] + proj.cy], 1)
    vv, uu = np.nonzero(v)
    pred = cv2.perspectiveTransform(np.stack([uu, vv], 1)[None].astype(np.float64), res["H"])[0]
    err = np.linalg.norm(pred - true, axis=1)
    print(f"homography vs GT: median {np.median(err):.3f} px, p95 {np.percentile(err, 95):.3f} px; report {res['report']}")
    assert np.median(err) < 0.5
    assert res["report"]["inlier_fraction"] > 0.95 and res["report"]["median_px"] < 0.7


def _footprint(rig):
    """Analytic: projector pixels whose ray hits the plane inside the camera image."""
    cam, proj, scene, gt = rig
    v, u = np.mgrid[0:proj.h, 0:proj.w].astype(np.float64)
    r = np.stack([(u - proj.cx) / proj.fx, (v - proj.cy) / proj.fy, np.ones_like(u)], -1) @ proj.R  # dir in cam frame
    C = -proj.R.T @ proj.t
    s = (scene.d - C @ scene.n) / (r @ scene.n)
    X = C + r * s[..., None]
    uc, vc = cam.fx * X[..., 0] / X[..., 2] + cam.cx, cam.fy * X[..., 1] / X[..., 2] + cam.cy
    return (s > 0) & (uc >= -0.5) & (uc < cam.w - 0.5) & (vc >= -0.5) & (vc < cam.h - 0.5)


def test_wall_mask(rig, wall):
    _, proj, _, gt = rig
    mask = wall[1]["mask"]
    assert mask.shape == (720, 1280) and mask.dtype == np.uint8
    m = mask > 0
    hit = np.zeros(m.shape, bool)
    xy = gt["proj_xy"][gt["valid"]].astype(int)
    hit[xy[:, 1], xy[:, 0]] = True
    cover = m[hit].mean()
    false = (m & ~_footprint(rig)).sum() / m.sum()
    print(f"wall mask: covers {cover:.4f} of GT-hit projector pixels, false {false:.4f} of mask")
    assert cover >= 0.98 and false <= 0.01


def test_warped_content_stays_inside_mask(rig, wall):
    cam = rig[0]
    mask = wall[1]["mask"] > 0
    content = np.tile(np.linspace(50, 255, cam.w).astype(np.uint8), (cam.h, 1))
    out = warp_content(content, wall[1]["H"], wall[1]["mask"])
    assert out.shape == (720, 1280) and out.dtype == np.uint8
    assert not (out[~mask] > 0).any()
    assert (out[mask] > 0).mean() > 0.95  # content actually fills the wall region


def test_consistency_passes_clean_and_detects_swapped_pair(rig, capture):
    clean = capture(noise_sigma=2.0, seed=3)
    ok, reason = check_consistency(decode(clean))
    assert ok, reason
    bad = list(clean)
    bad[2 + 2 * 3], bad[3 + 2 * 3] = bad[3 + 2 * 3], bad[2 + 2 * 3]  # column bit 3: pattern/inverse swapped
    ok, reason = check_consistency(decode(bad))
    print("swapped pair:", ok, reason)
    assert not ok and "deviate" in reason


def test_mirror_guard_fails_msb_swaps_unless_allowed(capture):
    clean = capture(noise_sigma=2.0, seed=3)
    ok, reason = check_consistency(decode(clean))
    assert ok and "mirrored" not in reason
    for a, b in [(2, 3), (2 + 2 * NCOL, 3 + 2 * NCOL)]:  # column MSB pair, then row MSB pair
        bad = list(clean)
        bad[a], bad[b] = bad[b], bad[a]
        ok, reason = check_consistency(decode(bad))
        print("msb swap", a, b, ok, reason)
        assert not ok and "mirrored" in reason
        ok, reason = check_consistency(decode(bad), allow_mirror=True)
        assert ok and "mirrored" in reason


def test_proj_size_parameter(wall):
    res = fit_wall(wall[0], proj_size=(640, 360))
    assert res["mask"].shape == (360, 640)
    assert warp_content(np.ones((720, 1280), np.uint8), res["H"], res["mask"], (640, 360)).shape == (360, 640)
