"""Pose and projection helpers. OpenCV convention (x right, y down, z forward), metres.
A pose (R, t) maps frame A to frame B: X_B = R @ X_A + t. The camera frame is the world frame."""
import cv2
import numpy as np


def project(K, X, R=None, t=None, dist=None):
    """X (N,3) in frame A -> pixels (N,2) in the frame B camera with intrinsics K."""
    R = np.eye(3) if R is None else R
    t = np.zeros(3) if t is None else t
    rv, _ = cv2.Rodrigues(np.asarray(R, np.float64))
    return cv2.projectPoints(np.asarray(X, np.float64).reshape(-1, 1, 3), rv, np.asarray(t, np.float64),
                             np.asarray(K, np.float64), dist)[0].reshape(-1, 2)


def cam_to_proj(X, R, t):
    """The only camera->projector transform: X_proj = R @ X_cam + t. X (N,3)."""
    return np.asarray(X) @ R.T + t


def proj_to_cam(X, R, t):
    return (np.asarray(X) - t) @ R


def invert(R, t):
    return R.T, -R.T @ t


def compose(Ra, ta, Rb, tb):
    """Apply (Ra, ta) first, then (Rb, tb)."""
    return Rb @ Ra, Rb @ ta + tb


def rot_angle_deg(Ra, Rb):
    c = (np.trace(Ra.T @ Rb) - 1) / 2
    return float(np.degrees(np.arccos(np.clip(c, -1, 1))))


def triangulate_rays(R, t, xc, xp, require_front=False):
    """Midpoint of the camera ray and the projector ray. xc, xp: (N,2) normalised (undistorted) coords.
    (R, t) maps the camera frame to the projector frame. Returns (N,3) in the camera frame.
    require_front: NaN for points behind either device or from near-parallel rays."""
    dc = np.c_[xc, np.ones(len(xc))]
    C = -R.T @ t  # projector centre in the camera frame
    dp = np.c_[xp, np.ones(len(xp))] @ R  # projector rays in the camera frame (R.T @ d, row form)
    # minimise |s*dc - (C + u*dp)|: normal equations per point
    a, b, c = (dc * dc).sum(1), (dc * dp).sum(1), (dp * dp).sum(1)
    d, e = dc @ C, dp @ C
    den = a * c - b * b
    with np.errstate(all="ignore"):
        s = (c * d - b * e) / den
        u = (b * d - a * e) / den
    X = 0.5 * (s[:, None] * dc + C + u[:, None] * dp)
    if require_front:
        with np.errstate(invalid="ignore"):
            X[~((s > 0) & (u > 0) & (den > 1e-9 * a * c))] = np.nan
    return X
