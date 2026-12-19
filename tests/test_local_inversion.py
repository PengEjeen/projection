import numpy as np
from procam.decode import decode


def _true_cam_of_proj(rig):
    """Analytic: projector ray through each projector pixel, hit the plane, project into the camera."""
    cam, proj, scene, _ = rig
    py, px = np.mgrid[0:proj.h, 0:proj.w].astype(np.float64)
    ray = np.stack([(px - proj.cx) / proj.fx, (py - proj.cy) / proj.fy, np.ones_like(px)], -1)
    C = -proj.R.T @ proj.t
    rc = ray @ proj.R  # projector ray rotated into the camera frame (R^T applied to row vectors)
    s = (scene.d - C @ scene.n) / (rc @ scene.n)
    X = C + rc * s[..., None]
    return np.stack([cam.fx * X[..., 0] / X[..., 2] + cam.cx, cam.fy * X[..., 1] / X[..., 2] + cam.cy], -1)


def test_local_inversion_fills_holes_and_is_accurate(rig, capture):
    cam = rig[0]
    out = decode(capture())
    truth = _true_cam_of_proj(rig)
    m = 6  # stay clear of the hull border
    mask = (truth[..., 0] > m) & (truth[..., 0] < cam.w - 1 - m) & (truth[..., 1] > m) & (truth[..., 1] < cam.h - 1 - m)
    new, old = out["cam_xy_of_proj"], out["cam_xy_of_proj_centroid"]
    hole_new = np.isnan(new[..., 0])[mask].mean()
    hole_old = np.isnan(old[..., 0])[mask].mean()
    ok = mask & ~np.isnan(new[..., 0])
    err = np.linalg.norm(new[ok] - truth[ok], axis=-1)
    print(f"hole old={hole_old:.4f} new={hole_new:.4f}  err median={np.median(err):.4f} p95={np.percentile(err, 95):.4f}")
    assert hole_new <= 0.02
    assert hole_old > 0.3          # the premise: plain centroid leaves most pixels empty
    assert np.median(err) <= 0.15
    filled = out["cam_xy_filled"]  # with max_off=1 px a few edge pixels fall back to the centroid map instead of being extrapolated
    print(f"inside the mask: {np.mean(~filled[ok]):.4f} of the finite pixels use the centroid fallback")
    assert filled.dtype == bool and np.isfinite(new[..., 0][filled]).all() and np.mean(filled[ok]) > 0.995
    assert np.array_equal(np.isnan(old[..., 0]), out["count_of_proj"] == 0)
