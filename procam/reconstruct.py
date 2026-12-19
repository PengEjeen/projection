"""Decode result -> points.npz (xyz in the projector frame) + mesh.ply.
Calibration: X_proj = R @ X_cam + t, so the camera centre is t in the projector frame."""
import cv2
import numpy as np
from .geometry import cam_to_proj, triangulate_rays
from .io import save_npz

JUMP_M = 0.02  # neighbouring pixels further apart in depth than this are a different surface


def _normalised(K, dist, xy):
    return cv2.undistortPoints(np.ascontiguousarray(xy, np.float64).reshape(-1, 1, 2), np.asarray(K, np.float64), dist).reshape(-1, 2)


def triangulate(dec, K_cam, K_proj, *, R_cam_to_proj, t_cam_to_proj_m, dist_cam=None, dist_proj=None, smooth=0):
    """Midpoint of the shortest segment between the camera ray (through the subpixel cam_xy_of_proj) and the
    projector ray through each projector pixel centre. dist_*: OpenCV distortion coefficients (None = none), removed
    before the rays are built. The projector pixel centre is only good to +-0.5 px, so xyz is
    averaged over the (2*smooth+1)^2 window, using neighbours within 2 cm in depth (default smooth=0: raw; it blurs steps under 2 cm). -> xyz f32[H,W,3] (NaN invalid), normal f32, err_px f32
    (the midpoint's reprojection residual in camera pixels, undistorted)."""
    cxy = dec["cam_xy_of_proj"].astype(np.float64)
    h, w = cxy.shape[:2]
    R, t = np.asarray(R_cam_to_proj, float), np.asarray(t_cam_to_proj_m, float)
    v, u = np.nonzero(np.isfinite(cxy).all(-1))
    xc = _normalised(K_cam, dist_cam, cxy[v, u])
    Xc = triangulate_rays(R, t, xc, _normalised(K_proj, dist_proj, np.c_[u, v]), require_front=True)
    X = np.full((h, w, 3), np.nan)
    res = np.full((h, w), np.nan)
    X[v, u] = cam_to_proj(Xc, R, t)
    with np.errstate(all="ignore"):
        res[v, u] = np.hypot(K_cam[0, 0] * (Xc[:, 0] / Xc[:, 2] - xc[:, 0]), K_cam[1, 1] * (Xc[:, 1] / Xc[:, 2] - xc[:, 1]))
    if smooth:
        X = _smooth(X, smooth)
    return dict(xyz=X.astype(np.float32), normal=_normals(X).astype(np.float32), err_px=res.astype(np.float32))


def _smooth(X, k):
    acc, cnt = np.zeros_like(X), np.zeros(X.shape[:2])
    P = np.pad(X, ((k, k), (k, k), (0, 0)), constant_values=np.nan)
    h, w = X.shape[:2]
    for dy in range(2 * k + 1):
        for dx in range(2 * k + 1):
            N = P[dy:dy + h, dx:dx + w]
            with np.errstate(invalid="ignore"):
                m = np.abs(N[..., 2] - X[..., 2]) < JUMP_M  # False for NaN either side
            acc += np.where(m[..., None], N, 0)
            cnt += m
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(cnt[..., None] > 0, acc / cnt[..., None], np.nan)


def _normals(X, k=2, min_pts=6):
    """Plane fit over the valid points of a (2k+1)^2 window (holes are fine), facing the projector.
    NaN where the window has < min_pts points or spans a depth step > 2 cm."""
    from scipy.ndimage import maximum_filter, minimum_filter, uniform_filter
    v = np.isfinite(X[..., 2])
    Z = np.where(v[..., None], X, 0.0)
    size = (2 * k + 1, 2 * k + 1)
    box = lambda a: uniform_filter(a, size, mode="constant") * size[0] * size[1]
    n = box(v.astype(float))
    mean = np.stack([box(Z[..., i]) for i in range(3)], -1) / np.maximum(n, 1)[..., None]
    cov = np.stack([np.stack([box(Z[..., i] * Z[..., j]) for j in range(3)], -1) for i in range(3)], -2)
    cov = cov / np.maximum(n, 1)[..., None, None] - mean[..., :, None] * mean[..., None, :]
    zr = maximum_filter(np.where(v, X[..., 2], -np.inf), size) - minimum_filter(np.where(v, X[..., 2], np.inf), size)
    ok = v & (n >= min_pts) & (zr <= 2 * JUMP_M)
    out = np.full(X.shape, np.nan)
    nm = np.linalg.eigh(cov[ok])[1][..., 0]  # smallest eigenvalue's vector
    out[ok] = np.where((nm * X[ok]).sum(-1, keepdims=True) > 0, -nm, nm)
    return out


def write_mesh(path, xyz):
    """ASCII PLY over the projector grid; triangles with an invalid vertex or a depth jump > 2 cm are dropped."""
    h, w = xyz.shape[:2]
    ok = np.isfinite(xyz[..., 2])
    vid = np.cumsum(ok.ravel()).reshape(h, w) - 1
    z = xyz[..., 2]
    a, b, c, d = (vid[:-1, :-1], vid[:-1, 1:], vid[1:, :-1], vid[1:, 1:])  # quad corners tl, tr, bl, br
    za, zb, zc, zd = z[:-1, :-1], z[:-1, 1:], z[1:, :-1], z[1:, 1:]
    oa, ob, oc, od = ok[:-1, :-1], ok[:-1, 1:], ok[1:, :-1], ok[1:, 1:]

    def good(*zs_oks):
        zs = np.stack([q[0] for q in zs_oks])
        with np.errstate(invalid="ignore"):  # a NaN vertex also fails the ok mask
            return np.logical_and.reduce([q[1] for q in zs_oks]) & (zs.max(0) - zs.min(0) <= JUMP_M)
    t1 = good((za, oa), (zb, ob), (zc, oc))
    t2 = good((zb, ob), (zd, od), (zc, oc))
    faces = np.concatenate([np.stack([a, b, c], -1)[t1], np.stack([b, d, c], -1)[t2]])
    with open(path, "w") as f:
        f.write(f"ply\nformat ascii 1.0\nelement vertex {int(ok.sum())}\nproperty float x\nproperty float y\nproperty float z\n"
                f"element face {len(faces)}\nproperty list uchar int vertex_indices\nend_header\n")
        np.savetxt(f, xyz[ok], fmt="%.5f")
        np.savetxt(f, np.c_[np.full(len(faces), 3), faces], fmt="%d")


def reconstruct_to_dir(dec, K_cam, K_proj, out_dir, *, R_cam_to_proj, t_cam_to_proj_m, dist_cam=None, dist_proj=None, smooth=0):
    from pathlib import Path
    out = Path(out_dir)
    pts = triangulate(dec, K_cam, K_proj, R_cam_to_proj=R_cam_to_proj, t_cam_to_proj_m=t_cam_to_proj_m,
                      dist_cam=dist_cam, dist_proj=dist_proj, smooth=smooth)
    save_npz(out / "points.npz", **pts)
    write_mesh(out / "mesh.ply", pts["xyz"])
    return pts
