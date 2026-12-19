"""Numpy ray-casting projector+camera simulator.

Pinhole models, OpenCV convention (x right, y down, z forward), metres, arrays [row=y, col=x].
The camera frame is the world frame. Projector pose: X_proj = R @ X_cam + t.
Projector pixel i is lit over u in [i-0.5, i+0.5), so a point at u sees pixel round(u).
Scenes: Plane, Box (yaw-rotated, ray-box slab test) and Scene(parts) combining them.
Ground truth marks points the projector cannot see (occlusion / self-shadow) invalid.
"""
from dataclasses import dataclass, field
import cv2
import numpy as np
from scipy.ndimage import gaussian_filter


@dataclass
class Pinhole:
    fx: float
    fy: float
    cx: float
    cy: float
    w: int
    h: int
    R: np.ndarray = field(default_factory=lambda: np.eye(3))  # only used for the projector
    t: np.ndarray = field(default_factory=lambda: np.zeros(3))
    k1: float = 0.0  # OpenCV radial distortion of the camera image (camera only; 0 = ideal pinhole)


@dataclass
class Plane:
    n: np.ndarray  # camera-frame normal
    d: float       # n . X = d
    albedo: float = 0.8

    def hit(self, rays, o=np.zeros(3)):
        """rays[...,3] from origin o -> scale s per ray (X = o + s*ray), NaN if no hit."""
        den = rays @ self.n
        with np.errstate(divide="ignore", invalid="ignore"):
            s = (self.d - np.dot(o, self.n)) / den
        return np.where(s > 0, s, np.nan)


@dataclass
class Box:
    center: np.ndarray
    half: np.ndarray   # half extents along the box axes
    yaw_deg: float = 0.0  # rotation about the camera y axis
    albedo: float = 0.8

    def hit(self, rays, o=np.zeros(3)):
        c, s_ = np.cos(np.radians(self.yaw_deg)), np.sin(np.radians(self.yaw_deg))
        Rb = np.array([[c, 0, s_], [0, 1, 0], [-s_, 0, c]])  # columns = box axes in the world
        with np.errstate(all="ignore"):
            d, ol = rays @ Rb, (np.asarray(o) - self.center) @ Rb
            t1, t2 = (-self.half - ol) / d, (self.half - ol) / d
        tn, tf = np.minimum(t1, t2).max(-1), np.maximum(t1, t2).min(-1)
        return np.where((tn <= tf) & (tn > 0), tn, np.nan)


@dataclass
class Scene:
    parts: list
    albedo: float = 0.8

    def hit(self, rays, o=np.zeros(3)):
        return np.fmin.reduce([p.hit(rays, o) for p in self.parts])  # nearest non-NaN hit


def _rays(cam):
    v, u = np.mgrid[0:cam.h, 0:cam.w].astype(np.float64)
    if cam.k1:  # pixel grid is the distorted image: ray = undistorted normalised coords of each pixel
        K = np.array([[cam.fx, 0, cam.cx], [0, cam.fy, cam.cy], [0, 0, 1.0]])
        xy = cv2.undistortPoints(np.stack([u, v], -1).reshape(1, -1, 2), K, np.array([cam.k1, 0, 0, 0.0]),
                                 criteria=(cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 50, 1e-12))
        return np.concatenate([xy.reshape(cam.h, cam.w, 2), np.ones((cam.h, cam.w, 1))], -1)
    return np.stack([(u - cam.cx) / cam.fx, (v - cam.cy) / cam.fy, np.ones_like(u)], -1)


def ground_truth(scene, cam, proj):
    """-> {proj_xy f32[Hc,Wc,2] (integer pixel the point falls in; NaN invalid), xyz_cam f32[Hc,Wc,3], valid}."""
    rays = _rays(cam)
    with np.errstate(all="ignore"):
        s = scene.hit(rays)
        X = rays * s[..., None]
    C = -proj.R.T @ proj.t  # projector centre in the camera frame
    sp = scene.hit(np.nan_to_num(X - C), C)  # first surface along projector->point; ~1 if the point itself
    lit = sp > 1 - 1e-6
    with np.errstate(divide="ignore", invalid="ignore"):
        P = X @ proj.R.T + proj.t
        u = proj.fx * P[..., 0] / P[..., 2] + proj.cx
        v = proj.fy * P[..., 1] / P[..., 2] + proj.cy
    iu, iv = np.floor(u + 0.5), np.floor(v + 0.5)
    valid = np.isfinite(s) & lit & (P[..., 2] > 0) & (iu >= 0) & (iu < proj.w) & (iv >= 0) & (iv < proj.h)
    xy = np.where(valid[..., None], np.stack([iu, iv], -1), np.nan).astype(np.float32)
    return {"proj_xy": xy, "xyz_cam": np.where(valid[..., None], X, np.nan).astype(np.float32), "valid": valid}


def simulate_capture(scene, cam, proj, pattern, *, gamma=2.2, ambient=10.0, blur_sigma=0.0, noise_sigma=0.0, seed=0, gt=None):
    """Camera image (uint8) of `pattern` (uint8[Hp,Wp]) projected on the scene.
    DN = ambient + 255*albedo*(p/255)^gamma, then Gaussian blur, noise, round, clip."""
    gt = gt or ground_truth(scene, cam, proj)  # pass gt to reuse it across patterns
    ok = gt["valid"]
    iu = np.nan_to_num(gt["proj_xy"][..., 0]).astype(int)
    iv = np.nan_to_num(gt["proj_xy"][..., 1]).astype(int)
    light = np.where(ok, (pattern[iv, iu] / 255.0) ** gamma, 0.0)
    img = ambient + 255.0 * scene.albedo * light
    if blur_sigma > 0:
        img = gaussian_filter(img, blur_sigma)
    if noise_sigma > 0:
        img = img + np.random.default_rng(seed).normal(0, noise_sigma, img.shape)
    return np.clip(np.rint(img), 0, 255).astype(np.uint8)
