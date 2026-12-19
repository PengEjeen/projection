"""Pure geometry for grid_map: grid layout, Catmull-Rom patch evaluation, Grid editing state, picking,
canvas<->screen mapping, coordinate/key helpers and the grid save/load files. No tkinter, glfw, moderngl or cv2.
"""
import math
import os
import shutil
from datetime import datetime

import numpy as np

from settings import atomic_write_json

PICK_RADIUS = 40.0
PANEL_PICK = 12.0  # pick radius in control-panel canvas px
STEPS = (0.25, 1, 5, 20)
DIRS = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}
SUBDIV = 16
INSET = 0.08
MODES = {1: "alignment grid", 2: "white", 3: "colour bars", 4: "ripple", 5: "collapse", 6: "checker", 7: "video"}


# ---- pure geometry (points: float array [rows, cols, 2], screen px, y down) ----

def grid_layout(w, h, cols, rows, inset=INSET):
    xs = np.linspace(w * inset, w * (1 - inset), cols)
    ys = np.linspace(h * inset, h * (1 - inset), rows)
    return np.stack(np.meshgrid(xs, ys), axis=-1).astype(float)


def pick(points, x, y, radius=PICK_RADIUS, allowed=None):
    """Flat index (row*cols+col) of the nearest allowed point within radius, else None."""
    flat = points.reshape(-1, 2)
    idx = np.arange(len(flat)) if allowed is None else np.asarray(list(allowed), dtype=int)
    if not len(idx):
        return None
    d = np.hypot(flat[idx, 0] - x, flat[idx, 1] - y)
    k = int(np.argmin(d))
    return int(idx[k]) if d[k] <= radius else None


def points_in_rect(points, rect):
    """Flat indices of points inside rect (x0, y0, x1, y1; any corner order, edges inclusive)."""
    x0, y0, x1, y1 = rect
    f = points.reshape(-1, 2)
    m = (f[:, 0] >= min(x0, x1)) & (f[:, 0] <= max(x0, x1)) & (f[:, 1] >= min(y0, y1)) & (f[:, 1] <= max(y0, y1))
    return [int(i) for i in np.flatnonzero(m)]


def move_points(points, indices, dx, dy, w, h):
    """Copy of points with the group moved rigidly by (dx, dy); the delta is clamped once for the whole
    group so no point leaves [0,w]x[0,h] and the shape is preserved."""
    q = points.copy()
    idx = list(indices)
    if idx:
        p = q.reshape(-1, 2)
        lo, hi = p[idx].min(axis=0), p[idx].max(axis=0)
        dx = min(max(dx, -lo[0]), w - hi[0])
        dy = min(max(dy, -lo[1]), h - hi[1])
        p[idx] += (dx, dy)
    return q


class View:
    """Canvas view of a w x h screen: fitted to the canvas keeping the aspect (letterbox), plus zoom 1x-8x and pan."""
    MAX_ZOOM = 8.0

    def __init__(self, w, h, cw, ch):
        self.w, self.h = w, h
        self.zoom, self.ox, self.oy = 1.0, 0.0, 0.0
        self.resize(cw, ch)

    def resize(self, cw, ch):
        self.cw, self.ch = cw, ch
        self.base = min(cw / self.w, ch / self.h)
        self._clamp()

    @property
    def scale(self):
        return self.base * self.zoom

    def reset(self):
        self.zoom, self.ox, self.oy = 1.0, 0.0, 0.0
        self._clamp()

    def _clamp(self):
        """Centre an axis that is smaller than the canvas; keep the screen covering the canvas on the others."""
        s = self.scale
        for a, size, cs in (("ox", self.w, self.cw), ("oy", self.h, self.ch)):
            extent = size * s
            setattr(self, a, (cs - extent) / 2 if extent <= cs else min(max(getattr(self, a), cs - extent), 0.0))

    def to_canvas(self, x, y):
        return x * self.scale + self.ox, y * self.scale + self.oy

    def to_screen(self, cx, cy):
        return (cx - self.ox) / self.scale, (cy - self.oy) / self.scale

    def zoom_at(self, cx, cy, factor):
        """Zoom by factor (total clamped to 1..8) keeping the screen point under canvas point (cx, cy) fixed."""
        x, y = self.to_screen(cx, cy)
        self.zoom = min(max(self.zoom * factor, 1.0), self.MAX_ZOOM)
        self.ox, self.oy = cx - x * self.scale, cy - y * self.scale
        self._clamp()

    def pan(self, dcx, dcy):
        self.ox, self.oy = self.ox + dcx, self.oy + dcy
        self._clamp()


def parse_num(text):
    """Entry text -> float; ValueError if not a finite number (float() alone accepts nan and inf)."""
    v = float(text)
    if not math.isfinite(v):
        raise ValueError(f"not a number: {text!r}")
    return v


def parse_coord(text, hi):
    """Entry text -> float clamped to [0, hi]; ValueError if not a finite number."""
    return min(max(parse_num(text), 0.0), float(hi))


def key_step(shift, ctrl):
    return 10 if shift else 0.25 if ctrl else 1


def nudge_delta(direction, step):
    dx, dy = DIRS[direction]
    return dx * step, dy * step


def move_point(points, idx, dx, dy, w, h):
    """Copy of points with point idx moved by (dx, dy), clamped to [0,w]x[0,h]."""
    q = points.copy()
    p = q.reshape(-1, 2)
    p[idx] = np.clip(p[idx] + (dx, dy), (0, 0), (w, h))
    return q


def corner_interp(points):
    """Rebuild every point bilinearly from the 4 corners (corner-pin)."""
    rows, cols = points.shape[:2]
    u = np.linspace(0, 1, cols)[None, :, None]
    v = np.linspace(0, 1, rows)[:, None, None]
    tl, tr, bl, br = points[0, 0], points[0, -1], points[-1, 0], points[-1, -1]
    return (1 - v) * ((1 - u) * tl + u * tr) + v * ((1 - u) * bl + u * br)


def _cr_weights(n, sub):
    """[(n-1)*sub+1, n+2] Catmull-Rom weights over a control line padded with a ghost point each end."""
    m = (n - 1) * sub + 1
    out = np.zeros((m, n + 2))
    for k in range(m):
        c = min(k // sub, n - 2)
        s = (k - c * sub) / sub
        out[k, c:c + 4] = 0.5 * np.array([-s**3 + 2 * s**2 - s, 3 * s**3 - 5 * s**2 + 2,
                                          -3 * s**3 + 4 * s**2 + s, s**3 - s**2])
    return out


def _pad(p, axis):
    a = np.take(p, [0], axis)
    b = np.take(p, [1], axis)
    y = np.take(p, [-1], axis)
    z = np.take(p, [-2], axis)
    return np.concatenate([2 * a - b, p, 2 * y - z], axis=axis)  # linear ghosts keep a regular grid exact


def eval_patch(points, sub=SUBDIV):
    """Catmull-Rom patch through the control points -> (verts [N,2] px, uv [N,2] with v down, tri indices [M*3])."""
    rows, cols = points.shape[:2]
    pp = _pad(_pad(points, 0), 1)
    verts = np.einsum("vr,rcd,uc->vud", _cr_weights(rows, sub), pp, _cr_weights(cols, sub), optimize=True)
    nv, nu = verts.shape[:2]
    uv = np.stack(np.meshgrid(np.linspace(0, 1, nu), np.linspace(0, 1, nv)), axis=-1)
    i = np.arange(nv - 1)[:, None] * nu + np.arange(nu - 1)[None, :]
    idx = np.stack([i, i + 1, i + nu, i + 1, i + nu + 1, i + nu], axis=-1)
    return verts.reshape(-1, 2), uv.reshape(-1, 2), idx.ravel().astype(np.uint32)


def boundary_indices(nv, nu):
    """Closed loop of vertex indices around an nv x nu vertex grid."""
    top = list(range(nu))
    right = [r * nu + nu - 1 for r in range(1, nv)]
    bottom = [(nv - 1) * nu + c for c in range(nu - 2, -1, -1)]
    left = [r * nu for r in range(nv - 2, -1, -1)]
    return top + right + bottom + left


class Grid:
    def __init__(self, w, h, cols, rows):
        self.w, self.h, self.cols, self.rows = w, h, cols, rows
        self.corner_only = False
        self.selset = [0]  # ordered selected point indices; sel is the primary one and always a valid index
        self._sel = 0
        self._drag = None  # (idx, offset)
        self.reset()

    def reset(self):
        self.points = grid_layout(self.w, self.h, self.cols, self.rows)

    @property
    def sel(self):
        return self._sel

    @sel.setter
    def sel(self, i):  # the old single-select behaviour: choosing a primary point selects only it
        self._sel, self.selset = i, [i]

    def _allowed(self, idx):
        ok = set(self.selectable())
        return [i for i in dict.fromkeys(idx) if i in ok]

    def select_only(self, i):
        if i in self.selectable():
            self.sel = i

    def toggle(self, i):
        if i not in self.selectable():
            return
        if i in self.selset:
            self.selset.remove(i)
            if i == self._sel and self.selset:
                self._sel = self.selset[-1]
        else:
            self.selset.append(i)
            self._sel = i

    def add_indices(self, idx):
        new = [i for i in self._allowed(idx) if i not in self.selset]
        self.selset += new
        if new:
            self._sel = new[-1]

    def add_rect(self, rect, replace=False):
        if replace:
            self.selset = []
        self.add_indices(points_in_rect(self.points, rect))

    def select_all(self):
        self.selset = []
        self.add_indices(self.selectable())

    def clear_selection(self):
        self.selset = []

    def select_row(self, r, add=False):
        self.selset = self.selset if add else []
        self.add_indices(range(r * self.cols, (r + 1) * self.cols))

    def select_col(self, c, add=False):
        self.selset = self.selset if add else []
        self.add_indices(range(c, self.cols * self.rows, self.cols))

    def move_selected(self, dx, dy):
        """Move the whole selection rigidly (clamped as one group); corner mode re-interpolates."""
        self.points = move_points(self.points, self.selset, dx, dy, self.w, self.h)
        if self.corner_only:
            self.points = corner_interp(self.points)

    def corners(self):
        n = self.cols * self.rows
        return [0, self.cols - 1, n - self.cols, n - 1]

    def selectable(self):
        return self.corners() if self.corner_only else list(range(self.cols * self.rows))

    def toggle_corner(self):
        self.corner_only = not self.corner_only
        if self.corner_only:
            self.keep_selectable()
            self.points = corner_interp(self.points)

    def keep_selectable(self):
        """Drop selected points the current mode does not allow (corner mode: inner ones)."""
        ok = set(self.selectable())
        self.selset = [i for i in self.selset if i in ok] or [0]
        if self._sel not in self.selset:
            self._sel = self.selset[-1]

    def select_step(self, d):
        s = self.selectable()
        self.sel = s[(s.index(self.sel) + d) % len(s)]

    def _set(self, idx, x, y):
        cur = self.points.reshape(-1, 2)[idx]
        self.points = move_point(self.points, idx, x - cur[0], y - cur[1], self.w, self.h)
        if self.corner_only:
            self.points = corner_interp(self.points)

    def nudge(self, dx, dy):
        cur = self.points.reshape(-1, 2)[self.sel]
        self._set(self.sel, cur[0] + dx, cur[1] + dy)

    def set_selected(self, x, y):
        self._set(self.sel, x, y)

    def begin_drag(self, x, y, radius=PICK_RADIUS):
        i = pick(self.points, x, y, radius, allowed=self.selectable())
        if i is None:
            return False
        self.sel = i
        p = self.points.reshape(-1, 2)[i]
        self._drag = (i, (p[0] - x, p[1] - y))
        return True

    def drag(self, x, y):
        if self._drag:
            i, (ox, oy) = self._drag
            self._set(i, x + ox, y + oy)

    def end_drag(self):
        self._drag = None


# ---- save / load ----

def save_points(path, points, w, h):
    rows, cols = points.shape[:2]
    if os.path.exists(path):
        shutil.copy2(path, path + ".bak")
    atomic_write_json(path, {"screen": [w, h], "cols": cols, "rows": rows,
                             "timestamp": datetime.now().isoformat(timespec="seconds"),
                             "points": points.reshape(-1, 2).tolist()})
