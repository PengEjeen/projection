"""Scale card: a checkerboard of known square size. Inner corners are numbered row-major,
id = r*(cols-1)+c, position (c*sq, r*sq, 0) in metres. check() refuses a card that is not seen well enough."""
import json
from dataclasses import dataclass
import numpy as np

MIN_FRAC = 0.75  # fraction of corners that must be seen by BOTH camera and projector


@dataclass
class Card:
    cols: int
    rows: int
    square_m: float

    def __post_init__(self):
        if self.cols < 3 or self.rows < 3 or not self.square_m > 0:
            raise ValueError(f"bad card {self}: need cols,rows >= 3 and square_m > 0")

    @property
    def obj(self):
        """(N,3) inner-corner positions in the card frame (m)."""
        c, r = np.meshgrid(np.arange(self.cols - 1), np.arange(self.rows - 1))
        return np.c_[c.ravel(), r.ravel(), np.zeros(c.size)] * self.square_m


def load(path):
    with open(path) as fh:
        d = json.load(fh)
    if d.get("schema") != 1:
        raise ValueError(f"{path}: unsupported schema {d.get('schema')!r} (want 1)")
    return Card(d["cols"], d["rows"], d["square_m"])


def check(card, cam_xy, proj_xy, min_frac=MIN_FRAC):
    """cam_xy, proj_xy: (N,2) pixel positions of the card corners in the camera / projector, NaN = not seen.
    -> dict(pass, reason, missing (corner ids), n_seen, n_total, seen (bool mask))."""
    n = len(card.obj)
    cam_xy, proj_xy = np.asarray(cam_xy, float), np.asarray(proj_xy, float)
    if cam_xy.shape != (n, 2) or proj_xy.shape != (n, 2):
        raise ValueError(f"expected ({n},2) corner arrays, got {cam_xy.shape} and {proj_xy.shape}")
    seen = np.isfinite(cam_xy).all(1) & np.isfinite(proj_xy).all(1)
    missing = np.flatnonzero(~seen).tolist()
    rr, cc = np.divmod(np.flatnonzero(seen), card.cols - 1)
    reason = ""
    if seen.sum() < max(4, min_frac * n):  # solvePnP needs 4 points
        reason = (f"only {seen.sum()}/{n} card corners seen by camera and projector (need >= {min_frac:.0%} and >= 4); "
                  f"missing ids {missing} (camera: {np.flatnonzero(~np.isfinite(cam_xy).all(1)).tolist()}, "
                  f"projector: {np.flatnonzero(~np.isfinite(proj_xy).all(1)).tolist()})")
    elif np.linalg.matrix_rank(np.c_[cc, rr] - np.c_[cc, rr].mean(0)) < 2:
        reason = "seen corners are collinear: pose is undetermined"
    return dict(**{"pass": not reason}, reason=reason, missing=missing, n_seen=int(seen.sum()), n_total=n, seen=seen)
