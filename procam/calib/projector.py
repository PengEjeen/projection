"""Projector intrinsics: the projector is an inverse camera. For each board corner a homography fitted
to the decoded (camera pixel -> projector pixel) pairs in a small window gives the corner's projector
coordinate (Moreno-Taubin); then ordinary calibrateCamera on those coordinates."""
import cv2
import numpy as np
from . import camera

# calibrateCamera's tangent/k3 terms are not constrained by a handful of soft-focus poses
DEFAULT_FLAGS = cv2.CALIB_ZERO_TANGENT_DIST | cv2.CALIB_FIX_K3


def corner_proj_coords(dec, cam_corners, win=7, min_samples=30):
    """Projector coordinate (N,2) of each camera-pixel corner; NaN where the window has < min_samples decoded pixels."""
    h, w = dec["valid"].shape
    out = np.full((len(cam_corners), 2), np.nan)
    for k, (cu, cv) in enumerate(np.asarray(cam_corners, float)):
        if not (np.isfinite(cu) and np.isfinite(cv)):
            continue
        x0, x1 = max(int(round(cu)) - win, 0), min(int(round(cu)) + win + 1, w)
        y0, y1 = max(int(round(cv)) - win, 0), min(int(round(cv)) + win + 1, h)
        if x1 <= x0 or y1 <= y0:
            continue
        m = dec["valid"][y0:y1, x0:x1]
        if m.sum() < min_samples:
            continue
        vv, uu = np.nonzero(m)
        src = np.c_[uu + x0, vv + y0].astype(np.float64)
        dst = dec["proj_xy"][y0:y1, x0:x1][m].astype(np.float64)
        H, _ = cv2.findHomography(src, dst, cv2.RANSAC, 1.0)
        if H is None:
            continue
        p = H @ [cu, cv, 1.0]
        out[k] = p[:2] / p[2]
    return out


def calibrate(obj_pts, cam_corners, decs, size, flags=DEFAULT_FLAGS, K0=None, min_corners=8):
    """One entry per board pose: obj_pts (N,3), cam_corners (N,2) camera pixels, decs decode dicts.
    Poses with < min_corners decodable corners are dropped (reported in 'used'); returns camera.calibrate's dict + used."""
    O, P, used = [], [], []
    for k, (o, c, d) in enumerate(zip(obj_pts, cam_corners, decs)):
        p = corner_proj_coords(d, c)
        ok = np.isfinite(p).all(1)
        if ok.sum() >= min_corners:
            O.append(np.asarray(o)[ok]); P.append(p[ok]); used.append(k)
    if len(used) < 3:
        raise ValueError(f"only {len(used)} board poses have >= {min_corners} decodable corners; need >= 3")
    res = camera.calibrate(O, P, size, flags, K0)
    res["used"] = used
    return res
