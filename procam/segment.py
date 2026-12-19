"""points.npz -> labels.npz (u16[720,1280], 0 = none) + objects.json. Everything is in the projector frame.

Accuracy bounds (tests/test_segment.py) assume smooth=0, the pipeline default of triangulate/reconstruct_to_dir. Box extents are
good to ~3-5 mm on typical layouts and ~9 mm worst case measured (top face aligned with the projector rows at a grazing angle).
Boxes whose edges align with projector rows lose about 1.5 rows of the top face in the decode (about 9 to 14 mm).
smooth=1 is better on two layouts and worse on 0/45 (14.4 mm); it is not tested."""
import json
from pathlib import Path
import cv2
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from .io import load_npz, save_npz

JUMP_M = 0.02        # depth step that splits objects
FLOOR_TOL_M = 0.01   # distance to the floor plane below which a point is floor
MIN_PX = 200         # smaller components are noise
MIN_HEIGHT_M = 0.01
TOP_TOL_M = 0.005    # points this close to the top height form the top face
GAP_M = 0.001        # a gap this wide in the outer 2% of the footprint cuts off the stragglers beyond it
BOX_COVER = 0.8      # top-face hull area / hull area of all the object's points: a two-level object is not a box
BOX_FILL = 0.9       # convex-hull area / min-area-rect area of the footprint


def _plane3(P):
    n = np.cross(P[1] - P[0], P[2] - P[0])
    nn = np.linalg.norm(n)
    return None if nn < 1e-9 else (n / nn, P[0])


def fit_floor(pts, seed=0, iters=300, tol=FLOOR_TOL_M):
    """RANSAC largest plane -> [a, b, c, d] with a x + b y + c z + d = 0, normal facing the origin (d > 0).
    shortcut: the largest plane is assumed to be the floor; a wall that fills more of the view is taken as the floor and the
    real floor plus the objects merge into one "other" object (tests/test_segment.py::test_wall_larger_than_floor, xfail).
    Upgrade: pick the plane by orientation (e.g. a known up direction) instead of by size."""
    rng = np.random.default_rng(seed)
    sub = pts[rng.choice(len(pts), min(len(pts), 20000), replace=False)]
    best, best_n = None, -1
    for _ in range(iters):
        m = _plane3(sub[rng.choice(len(sub), 3, replace=False)])
        if m is None:
            continue
        n, p0 = m
        k = (np.abs((sub - p0) @ n) < tol).sum()
        if k > best_n:
            best, best_n = (n, p0), k
    if best is None:
        raise ValueError("no plane found")
    n, p0 = best
    for _ in range(2):  # least-squares refit on the inliers
        inl = pts[np.abs((pts - p0) @ n) < tol]
        p0 = inl.mean(0)
        n = np.linalg.svd(inl - p0, full_matrices=False)[2][-1]
    d = -n @ p0
    if d < 0:
        n, d = -n, -d
    return np.array([*n, d])


def _components(xyz, mask):
    """Connected components of `mask` (4-neighbour) that never cross a depth step > 2 cm."""
    h, w = mask.shape
    idx = np.arange(h * w).reshape(h, w)
    z = xyz[..., 2]
    rows, cols = [], []
    for sl_a, sl_b in [((slice(None), slice(None, -1)), (slice(None), slice(1, None))),
                       ((slice(None, -1), slice(None)), (slice(1, None), slice(None)))]:
        with np.errstate(invalid="ignore"):
            e = mask[sl_a] & mask[sl_b] & (np.abs(z[sl_a] - z[sl_b]) <= JUMP_M)
        rows.append(idx[sl_a][e]); cols.append(idx[sl_b][e])
    r, c = np.concatenate(rows), np.concatenate(cols)
    _, lab = connected_components(coo_matrix((np.ones(len(r)), (r, c)), shape=(h * w, h * w)), directed=False)
    return np.where(mask, lab.reshape(h, w) + 1, 0)


def _gap_clip(v, gap=GAP_M, frac=0.02):
    """(lo, hi) of v after dropping outliers separated from the bulk by a gap > `gap` inside the outer `frac` of points."""
    v = np.sort(v)
    m = max(int(frac * len(v)), 1)
    gl, gh = np.nonzero(np.diff(v[:m + 1]) > gap)[0], np.nonzero(np.diff(v[-m - 1:]) > gap)[0]
    return (v[gl[-1] + 1] if len(gl) else v[0]), (v[len(v) - m - 1 + gh[0]] if len(gh) else v[-1])


def _obb(P, plane):
    n, d = plane[:3], plane[3]
    e1 = np.cross(n, [1.0, 0, 0] if abs(n[0]) < 0.9 else [0, 1.0, 0])
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(n, e1)
    q = np.stack([P @ e1, P @ e2], 1).astype(np.float32)
    hgt = P @ n + d  # height above the floor, positive towards the projector

    def axes(q):
        a = np.radians(cv2.minAreaRect(q)[2])
        return np.array([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]])  # rows = footprint axes

    def clip(q):  # drop sparse stragglers beyond a gap, per footprint axis
        s = q @ axes(q).T
        lim = [_gap_clip(s[:, j]) for j in range(2)]
        return q[np.all([(s[:, j] >= lim[j][0]) & (s[:, j] <= lim[j][1]) for j in range(2)], 0)]
    # the footprint is the top face (sides are vertical; edge and side pixels are mixed or extrapolated), clipped, then
    # the rectangle is refit; the all-points hull used for `cover` is clipped the same way so flying edge pixels do not shrink it
    top = np.median(hgt[hgt > np.percentile(hgt, 99) - 0.02])
    all_area = cv2.contourArea(cv2.convexHull(clip(q)))
    q = clip(q[np.abs(hgt - top) < TOP_TOL_M])
    ax = axes(q)
    s = q @ ax.T
    lo, hi = s.min(0), s.max(0)
    c2 = ((lo + hi) / 2) @ ax
    area = cv2.contourArea(cv2.convexHull(q))
    fill, cover = area / max(float(np.prod(hi - lo)), 1e-9), area / max(all_area, 1e-9)
    center = c2[0] * e1 + c2[1] * e2 + n * (-d + top / 2)
    A1, A2 = ax[0, 0] * e1 + ax[0, 1] * e2, ax[1, 0] * e1 + ax[1, 1] * e2
    return dict(center=center.tolist(), R=np.stack([A1, A2, n], 1).tolist(),
                extents_m=[float(hi[0] - lo[0]), float(hi[1] - lo[1]), float(top)]), fill, cover, top


def segment(xyz, seed=0):
    """-> (labels u16[H,W], objects). Object 1 is the floor (kind plane); the rest are components above it."""
    ok = np.isfinite(xyz[..., 2])
    X = xyz[ok].astype(np.float64)
    if len(X) < 3:
        raise ValueError("no valid points")
    floor = fit_floor(X, seed)
    dist = np.full(ok.shape, np.nan)
    dist[ok] = X @ floor[:3] + floor[3]
    is_floor = ok & (np.abs(dist) < FLOOR_TOL_M)
    labels = np.zeros(ok.shape, np.uint16)
    labels[is_floor] = 1
    objects = [dict(id=1, kind="plane", plane=floor.tolist(), obb=None)]
    comp = _components(xyz, ok & ~is_floor & (dist > 0))  # below the floor is a mis-triangulation, not an object
    size = np.bincount(comp.ravel())
    for k in np.nonzero(size >= MIN_PX)[0]:
        if k == 0:
            continue
        m = comp == k
        obb, fill, cover, top = _obb(xyz[m].astype(np.float64), floor)
        kind = "box" if fill >= BOX_FILL and cover >= BOX_COVER and top >= MIN_HEIGHT_M else "other"
        labels[m] = len(objects) + 1
        objects.append(dict(id=len(objects) + 1, kind=kind, plane=None, obb=obb))
    return labels, objects


def segment_to_dir(points_path, out_dir, seed=0):
    labels, objects = segment(load_npz(points_path)["xyz"], seed)
    save_npz(Path(out_dir) / "labels.npz", labels=labels)
    (Path(out_dir) / "objects.json").write_text(json.dumps(objects, indent=1))
    return labels, objects
