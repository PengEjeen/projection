"""Projector pinhole K (OpenCV: x right, y down, z forward, pixel centres at integers)
-> OpenGL clip matrix. Points are given in the OpenCV projector frame; the matrix
folds in the y/z flip, so no extra view matrix is needed."""
import numpy as np


def gl_projection(K, w, h, near, far):
    fx, fy, cx, cy = K[0, 0], K[1, 1], K[0, 2], K[1, 2]
    return np.array([
        [2 * fx / w, 0, 2 * (cx + .5) / w - 1, 0],
        [0, -2 * fy / h, -(2 * (cy + .5) / h - 1), 0],
        [0, 0, (far + near) / (far - near), -2 * far * near / (far - near)],
        [0, 0, 1, 0]])


def project_pixels(K, pts):
    """(N,3) -> ((N,2) pixel u,v ; (N,) depth)."""
    pts = np.asarray(pts, float)
    z = pts[:, 2]
    return np.stack([K[0, 0] * pts[:, 0] / z + K[0, 2], K[1, 1] * pts[:, 1] / z + K[1, 2]], -1), z


def unproject_pixels(K, uv, depth):
    uv = np.asarray(uv, float)
    return np.stack([(uv[:, 0] - K[0, 2]) / K[0, 0] * depth, (uv[:, 1] - K[1, 2]) / K[1, 1] * depth, depth], -1)


def clip_to_pixels(P, pts, w, h):
    c = np.c_[pts, np.ones(len(pts))] @ P.T
    ndc = c[:, :3] / c[:, 3:]
    return np.stack([(ndc[:, 0] + 1) * w / 2 - .5, (1 - ndc[:, 1]) * h / 2 - .5], -1), ndc[:, 2], c[:, 3]


def project_gl_pixels(P, pts, w, h):
    return clip_to_pixels(P, pts, w, h)[0]
