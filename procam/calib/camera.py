"""Camera (or projector) intrinsics from corner sets; rig/*.json carries schema 1."""
import datetime
import json
import cv2
import numpy as np

SCHEMA = 1


def calibrate(obj_pts, img_pts, size, flags=0, K0=None):
    """obj_pts: list of (N,3) board points (m); img_pts: list of (N,2) pixels; size (w,h).
    Returns dict(K, dist, size, rms_px). Needs >= 3 views with varied tilt (planar board)."""
    if len(obj_pts) < 3 or len(obj_pts) != len(img_pts):
        raise ValueError(f"need >= 3 matching views, got {len(obj_pts)} object and {len(img_pts)} image sets")
    o = [np.asarray(x, np.float32).reshape(-1, 3) for x in obj_pts]
    i = [np.asarray(x, np.float32).reshape(-1, 2) for x in img_pts]
    if K0 is not None:
        flags |= cv2.CALIB_USE_INTRINSIC_GUESS
    rms, K, dist, _, _ = cv2.calibrateCamera(o, i, tuple(size), None if K0 is None else np.array(K0, np.float64), None, flags=flags)
    return dict(K=K, dist=dist.ravel(), size=list(size), rms_px=float(rms))


def save(path, res, note=""):
    with open(path, "w") as fh:
        json.dump(dict(schema=SCHEMA, K=np.asarray(res["K"]).tolist(), dist=np.asarray(res["dist"]).tolist(),
                       size=list(res["size"]), rms_px=res["rms_px"], date=datetime.date.today().isoformat(), note=note), fh, indent=1)


def load(path):
    with open(path) as fh:
        d = json.load(fh)
    if d.get("schema") != SCHEMA:
        raise ValueError(f"{path}: unsupported schema {d.get('schema')!r} (want {SCHEMA})")
    d["K"], d["dist"] = np.array(d["K"]), np.array(d["dist"])
    return d
