"""Synthetic board / card views for calibration tests. Reuses procam_sim's Pinhole and ray caster.
Board pose (R, t) maps the board frame to the camera frame (= world). The board is a plane lit by the projector."""
import numpy as np
import cv2
from .procam_sim import Box, Pinhole, Plane, Scene, ground_truth
from procam.geometry import project


def default_rig():
    """Camera 1280x720 f=900; projector 1280x720 f=1500 with lens shift (cy=500), 0.3 m to the side, toed in 8 deg."""
    cam = Pinhole(900, 900, 640, 360, 1280, 720)
    c, s = np.cos(np.radians(8)), np.sin(np.radians(8))
    R = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    return cam, Pinhole(1500, 1500, 640, 500, 1280, 720, R=R, t=np.array([-0.3, 0.0, 0.0]))


def board_obj(cols, rows, sq, centre=True):
    """Inner corners of a cols x rows-square checkerboard, row-major, z=0 (matches procam.calib.card)."""
    c, r = np.meshgrid(np.arange(cols - 1), np.arange(rows - 1))
    p = np.c_[c.ravel(), r.ravel(), np.zeros(c.size)] * sq
    return p - p.mean(0) if centre else p


def random_poses(n, seed, z=(0.9, 1.3), xy=0.12, tilt=(10, 35)):
    """n board poses facing roughly at the camera, tilted by tilt degrees about a random in-plane axis."""
    g = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        ang, ax = np.radians(g.uniform(*tilt)), g.uniform(0, 2 * np.pi)
        rv = ang * np.array([np.cos(ax), np.sin(ax), 0]) + np.array([0, 0, g.uniform(-0.3, 0.3)])
        out.append((cv2.Rodrigues(rv)[0], np.array([g.uniform(-xy, xy), g.uniform(-xy, xy), g.uniform(*z)])))
    return out


def camera_corners(K, dist, obj, poses, noise=0.0, seed=0):
    """Detected corner pixels per pose (with lens distortion `dist` and Gaussian noise in px)."""
    g = np.random.default_rng(seed)
    return [project(K, obj, R, t, dist) + g.normal(0, noise, (len(obj), 2)) for R, t in poses]


def decode_dict(gt):
    """procam.decode-shaped dict from simulator ground truth (decoded integer pixel, like the real decoder)."""
    valid = gt["valid"]
    xy = gt["proj_xy"]
    return dict(proj_xy=xy, valid=valid, contrast=np.where(valid, 200.0, 0.0).astype(np.float32),
                bits_used=np.array([11, 10], np.int32))


def board_decode(cam, proj, R, t):
    """Decode map of a plane through the board pose (R, t) as seen by cam, lit by proj."""
    n = R[:, 2]
    return decode_dict(ground_truth(Plane(n, float(n @ t)), cam, proj))


def K_of(p):
    return np.array([[p.fx, 0, p.cx], [0, p.fy, p.cy], [0, 0, 1.0]])


def card_scene(card, R, t, box=False, depth=1.0):
    """Plane containing the card, optionally with a box in front of it (non-planar scene for the dense refinement)."""
    n = R[:, 2]
    parts = [Plane(n, float(n @ t))]
    if box:
        parts.append(Box(np.array([-0.2, 0.0, 0.85]) * depth, np.array([0.13, 0.3, 0.13]) * depth, yaw_deg=30))
    return Scene(parts), (R @ card.obj.T).T + t
