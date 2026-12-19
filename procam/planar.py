"""Planar wall: robust camera->projector homography, wall mask, content warp, geometric consistency check."""
import cv2
import numpy as np

W, H = 1280, 720         # default projector size; every function takes proj_size=(w, h) to override
# Two inlier thresholds (projector px), deliberately different: the wall fit keeps a tight band so the mask
# hugs the plane; the consistency check is looser so sensor noise alone never trips the outlier-fraction test.
FIT_INLIER_PX = 2.0      # fit_wall: reprojection error below which a decoded pixel belongs to the wall
CHECK_INLIER_PX = 3.0    # check_consistency: error above which a decoded pixel counts as an outlier
MAX_OUTLIER_FRAC = 0.05  # consistency check: more outliers than this = swapped pair / bit error / not planar
FIT_SAMPLES = 20000      # RANSAC runs on a random subset; the final fit uses all inliers


def _fit(dec, thr, K=None, dist=None):
    """-> (H, err, cam, (vv, uu)); cam is the Nx2 camera pixel list, undistorted (P=K) when K, dist are given."""
    v = dec["valid"]
    vv, uu = np.nonzero(v)
    cam = np.stack([uu, vv], 1).astype(np.float32)
    proj = dec["proj_xy"][v].astype(np.float32)
    if len(cam) < 100:
        raise ValueError(f"only {len(cam)} decoded pixels, cannot fit a homography")
    if K is not None:
        cam = cv2.undistortPoints(cam[None].astype(np.float64), np.asarray(K, np.float64),
                                  np.asarray(dist, np.float64), P=np.asarray(K, np.float64)).reshape(-1, 2).astype(np.float32)
    sel = np.random.default_rng(0).choice(len(cam), min(FIT_SAMPLES, len(cam)), replace=False)
    Hm, _ = cv2.findHomography(cam[sel], proj[sel], cv2.RANSAC, thr)
    if Hm is None:
        raise ValueError("RANSAC found no homography")
    inl = _err(Hm, cam, proj) < thr
    Hm, _ = cv2.findHomography(cam[inl], proj[inl], 0)  # least squares on all inliers
    if Hm is None:
        raise ValueError(f"least-squares refit failed on {int(inl.sum())} RANSAC inliers (degenerate / collinear points)")
    return Hm, _err(Hm, cam, proj), cam, (vv, uu)


def _err(Hm, cam, proj):
    return np.linalg.norm(cv2.perspectiveTransform(cam[None], Hm)[0] - proj, axis=1)


def _mirrored(Hm, cam):
    """True if H flips orientation at the median camera pixel (sign of the 2x2 Jacobian, projective-correct)."""
    p = np.median(cam, axis=0)
    q = cv2.perspectiveTransform(np.array([[p, p + (1, 0), p + (0, 1)]], np.float64), Hm)[0]
    return np.linalg.det(np.stack([q[1] - q[0], q[2] - q[0]], 1)) < 0


def fit_wall(dec, thr=FIT_INLIER_PX, *, proj_size=(W, H), K=None, dist=None):
    """-> {H: f64[3,3] camera px -> projector px, mask: uint8[h,w] (255 = wall), report}.
    With K, dist (camera intrinsics) the decoded pixels are undistorted first, so H maps UNDISTORTED camera px.
    The mask is the camera's inlier region warped into the projector, then opened/closed (3x3 / 7x7).
    Report errors are over inliers; inlier_fraction is over all decoded pixels."""
    Hm, err, _, (vv, uu) = _fit(dec, thr, K, dist)
    inl = err < thr
    cam_mask = np.zeros(dec["valid"].shape, np.uint8)
    cam_mask[vv[inl], uu[inl]] = 255
    cam_mask = cv2.morphologyEx(cam_mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))  # fill isolated decode dropouts
    if K is not None:  # H expects undistorted camera coordinates, so put the mask there too
        cam_mask = cv2.undistort(cam_mask, np.asarray(K, np.float64), np.asarray(dist, np.float64), newCameraMatrix=np.asarray(K, np.float64))
        cam_mask = ((cam_mask > 127) * 255).astype(np.uint8)
    mask = cv2.warpPerspective(cam_mask, Hm, tuple(proj_size), flags=cv2.INTER_NEAREST)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    report = dict(median_px=float(np.median(err[inl])), p95_px=float(np.percentile(err[inl], 95)),
                  inlier_fraction=float(inl.mean()), n_valid=int(len(err)))
    return dict(H=Hm, mask=mask, report=report)


def warp_content(content, Hm, mask, proj_size=(W, H)):
    """Content is registered to the (undistorted, if fit with K) camera image of the wall; returns uint8[h,w] zeroed outside the mask."""
    out = cv2.warpPerspective(content, Hm, tuple(proj_size), flags=cv2.INTER_LINEAR)
    out[mask == 0] = 0
    return out


def check_consistency(dec, thr=CHECK_INLIER_PX, max_outlier_frac=MAX_OUTLIER_FRAC, *, allow_mirror=False, K=None, dist=None):
    """-> (ok, reason). Decoded proj_xy must be explained by ONE homography. A swapped pattern/inverse pair
    or a flipped bit makes blocks of the projector range mirror, so many pixels leave the fit.
    A column/row MSB swap mirrors a whole axis, which a homography absorbs, so H is also tested for orientation:
    negative Jacobian at the median camera pixel fails with 'mirrored' unless allow_mirror=True (rear projection,
    folding mirror or a mirroring camera driver; then ok and the reason still says 'mirrored')."""
    try:
        Hm, err, cam, _ = _fit(dec, thr, K, dist)
    except ValueError as e:
        return False, str(e)
    frac = float((err >= thr).mean())
    if frac > max_outlier_frac:
        return False, f"{frac:.1%} of decoded pixels deviate > {thr} px from the fitted homography (swapped pair / bit error / non-planar)"
    if _mirrored(Hm, cam):
        return allow_mirror, f"{frac:.1%} outliers; homography is mirrored (swapped MSB pair, rear projection or mirroring camera?)"
    return True, f"{frac:.1%} outliers"
