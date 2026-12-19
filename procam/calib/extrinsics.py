"""Per-scan camera->projector pose (R, t_m): card PnP in both views gives the start R and direction;
dense camera<->projector correspondences then refine R and the direction of t; |t| is set from the card size.
The epipolar cost cannot tell +-t apart, and on a plane it has a second exact solution (homography
decomposition), so the result is checked for cheirality, branch ambiguity and card shape."""
import json
import cv2
import numpy as np
from scipy.optimize import least_squares
from . import card as cardmod
from .projector import corner_proj_coords
from ..geometry import cam_to_proj, invert, compose, rot_angle_deg, triangulate_rays

SCHEMA = 1
MIN_DENSE = 500  # fewer decoded pixels than this: no pose
# Narrow decoded area: min(x extent, y extent) / camera fx, i.e. viewing angle, so it holds at any resolution. Sweep (fx 900 px,
# 3 tilts x {1, 2.5} m x window sizes): from span 179 px (0.20) up, 2.5 m t error stays at the 0.65-1.05% level set by corner
# noise, R < 0.3 deg; below ~159 px (0.18) it jumps to 2-10%. 200/900 = that + ~12% margin (full scans are 440+ px).
MIN_SPAN = 200 / 900
PLANAR_FRAC = 0.90  # fraction of dense pixels one homography must explain (1 px) to call the scene planar
FRONT_FRAC = 0.98  # fraction of triangulated points that must lie in front of camera and projector
NORMAL_BEST_DEG, NORMAL_GAP_DEG = 10.0, 15.0  # planar: best branch's normal vs card normal; gap to the next branch
MERGE_R_DEG, MERGE_U_DEG = 0.5, 2.0  # branches closer than this are one (t parallel to the normal)
SHAPE_REL = 0.02  # rms(scale*triangulated - printed) / rms(printed) over card corner pairs


def _skew(v):
    return np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])


def _sampson_px(R, t, xc, xp, f):
    """First-order reprojection error (px, scaled by focal f) of correspondences xc <-> xp (normalised)."""
    E = _skew(t) @ R
    a = np.c_[xc, np.ones(len(xc))]
    b = np.c_[xp, np.ones(len(xp))]
    Ea, Etb = a @ E.T, b @ E
    num = (b * Ea).sum(1)
    return f * num / np.sqrt(Ea[:, 0] ** 2 + Ea[:, 1] ** 2 + Etb[:, 0] ** 2 + Etb[:, 1] ** 2)


def _pnp(K, dist, obj, xy):
    ok, rv, tv = cv2.solvePnP(obj, xy, K, dist, flags=cv2.SOLVEPNP_ITERATIVE)
    if not ok:
        raise ValueError("solvePnP failed")
    return cv2.Rodrigues(rv)[0], tv.ravel()


def _refine(R, u, xc, xp, f):
    unpack = lambda x: (cv2.Rodrigues(x[:3])[0], x[3:] / np.linalg.norm(x[3:]))
    sol = least_squares(lambda x: _sampson_px(*unpack(x), xc, xp, f), np.r_[cv2.Rodrigues(R)[0].ravel(), u],
                        method="trf", loss="soft_l1", f_scale=1.0)
    return unpack(sol.x)


def _orient(R, u, xc, xp):
    """The cost is the same for u and -u: keep the sign that puts more points in front of both devices.
    -> (u, fraction in front)."""
    def front(v):
        X = triangulate_rays(R, v, xc, xp)
        return float(np.mean((X[:, 2] > 0) & (cam_to_proj(X, R, v)[:, 2] > 0)))
    a, b = front(u), front(-u)
    return (u, a) if a >= b else (-u, b)


def _public(c):
    return dict(R=c["R"], t_dir=c["u"], normal_angle_deg=c["normal_angle_deg"], rms_px=c["rms_px"], in_front_fraction=c["in_front_fraction"])


def _select(cands):
    """Planar scene: cands (dicts R, u, normal_angle_deg, rms_px, in_front_fraction), already cheirality-filtered
    and merged. Accept only a branch whose normal agrees with the card normal and that the next branch clearly does not match.
    -> dict(pass, best, branch_gap_deg) or dict(pass=False, reason, candidates) when ambiguous."""
    cs = sorted(cands, key=lambda c: c["normal_angle_deg"])
    gap = cs[1]["normal_angle_deg"] - cs[0]["normal_angle_deg"] if len(cs) > 1 else None
    if not cs or cs[0]["normal_angle_deg"] > NORMAL_BEST_DEG or (gap is not None and gap < NORMAL_GAP_DEG):
        return {"pass": False, "reason": "planar scene: relative pose ambiguous", "candidates": [_public(c) for c in cs]}
    return {"pass": True, "best": cs[0], "branch_gap_deg": gap}


def estimate(card, cam, proj, cam_corners, dec, max_dense=6000, min_frac=cardmod.MIN_FRAC, _seed=None):
    """cam, proj: dicts with K, dist (camera.load); cam_corners (N,2) card corners in the camera image (NaN unseen);
    dec: procam.decode output. Returns a dict with 'pass'; on failure 'reason' says why and there is no pose.
    A planar scene assumes the card lies in the scene plane. _seed=(R, u) replaces the card-chain start (tests only)."""
    cam_corners = np.asarray(cam_corners, float)
    pc = corner_proj_coords(dec, cam_corners)
    rep = cardmod.check(card, cam_corners, pc, min_frac)
    fail = lambda reason, **kw: dict(**{"pass": False}, reason=reason, missing=rep["missing"], **kw)
    if not rep["pass"]:
        return {k: rep[k] for k in ("pass", "reason", "missing")}
    s, obj = rep["seen"], card.obj[rep["seen"]]
    Rc, tc = _pnp(cam["K"], cam["dist"], obj, cam_corners[s])
    Rp, tp = _pnp(proj["K"], proj["dist"], obj, pc[s])
    R0, t0 = compose(*invert(Rc, tc), Rp, tp)  # camera -> card -> projector
    u0 = t0 / np.linalg.norm(t0)
    if _seed is not None:
        R0, u0 = _seed

    ys, xs = np.nonzero(dec["valid"])
    if len(ys) < MIN_DENSE:
        return fail(f"too few decoded pixels ({len(ys)} < {MIN_DENSE})")
    span_px = int(min(np.ptp(xs), np.ptp(ys)))
    if span_px / cam["K"][0, 0] < MIN_SPAN:
        return fail(f"decoded area too small ({span_px} px < {MIN_SPAN * cam['K'][0, 0]:.0f} px for this camera)")
    sel = np.random.default_rng(0).permutation(len(ys))[:max_dense]
    und = lambda K, d, xy: cv2.undistortPoints(np.asarray(xy, np.float64).reshape(-1, 1, 2), K, d).reshape(-1, 2)
    xc = und(cam["K"], cam["dist"], np.c_[xs[sel], ys[sel]])
    xp = und(proj["K"], proj["dist"], dec["proj_xy"][ys[sel], xs[sel]])
    f = float(proj["K"][0, 0])

    H, inl = cv2.findHomography(xc, xp, cv2.RANSAC, 1.0 / f)
    pif = float(inl.mean()) if H is not None else 0.0
    planar = pif >= PLANAR_FRAC
    gap = normal = None
    if not planar:
        R, u = _refine(R0, u0, xc, xp, f)
        u, front = _orient(R, u, xc, xp)
        if front < FRONT_FRAC:
            return fail(f"pose behind camera/projector (only {front:.0%} of points in front)", plane_inlier_frac=pif)
    else:
        n_card = Rc[:, 2]
        cands = []
        for Ri, ti in zip(*[cv2.decomposeHomographyMat(H, np.eye(3))[k] for k in (1, 2)]):  # normalises H itself
            if not np.linalg.norm(ti) > 1e-9:  # camera pixels == projector pixels: no translation direction
                continue
            R, u = _refine(Ri, ti.ravel() / np.linalg.norm(ti), xc, xp, f)
            u, front = _orient(R, u, xc, xp)
            if front < FRONT_FRAC:
                continue
            Xp = triangulate_rays(R, u, xc[inl.ravel() > 0], xp[inl.ravel() > 0], require_front=True)  # normal of the REFINED branch, so label and pose match
            Xp = Xp[np.isfinite(Xp).all(1)]
            if len(Xp) < 3:
                continue
            n = np.linalg.svd(Xp - Xp.mean(0))[2][-1]
            cands.append(dict(R=R, u=u, in_front_fraction=front, rms_px=float(np.sqrt(np.mean(_sampson_px(R, u, xc, xp, f) ** 2))),
                              normal_angle_deg=float(np.degrees(np.arccos(min(1.0, abs(float(n @ n_card))))))))
        if not cands:
            return fail("pose behind camera/projector (no flat-scene solution has the points in front)", plane_inlier_frac=pif)
        merged = []
        for c in sorted(cands, key=lambda c: c["rms_px"]):
            if not any(rot_angle_deg(c["R"], m["R"]) < MERGE_R_DEG and np.degrees(np.arccos(np.clip(c["u"] @ m["u"], -1, 1))) < MERGE_U_DEG for m in merged):
                merged.append(c)
        sel_ = _select(merged)
        if not sel_["pass"]:
            return fail(sel_["reason"], candidates=sel_["candidates"], plane_inlier_frac=pif,
                        normal_angle_deg=min((c["normal_angle_deg"] for c in sel_["candidates"]), default=None))
        R, u, gap, normal = sel_["best"]["R"], sel_["best"]["u"], sel_["branch_gap_deg"], sel_["best"]["normal_angle_deg"]
    seed_dev = rot_angle_deg(R, R0)

    # Metric scale: triangulate the card corners with a unit baseline and match their pairwise distances to the
    # printed card. This is more accurate than |tp - R tc| (which subtracts two ~1 m depths, each carrying card-size error).
    X = triangulate_rays(R, u, und(cam["K"], cam["dist"], cam_corners[s]), und(proj["K"], proj["dist"], pc[s]))
    i, j = np.triu_indices(len(X), 1)
    dt, do = np.linalg.norm(X[i] - X[j], axis=1), np.linalg.norm(obj[i] - obj[j], axis=1)
    scale = float(dt @ do / (dt @ dt))
    if not np.isfinite(scale) or scale <= 0:
        return fail("card corners do not triangulate to a consistent size", plane_inlier_frac=pif, normal_angle_deg=normal)
    shape = float(np.sqrt(np.mean((scale * dt - do) ** 2)) / np.sqrt(np.mean(do ** 2)))
    if shape > SHAPE_REL:
        return fail(f"triangulated card does not match the printed card shape (rel. residual {shape:.1%}): wrong pose branch?", plane_inlier_frac=pif, normal_angle_deg=normal)
    t = scale * u
    rms = float(np.sqrt(np.mean(_sampson_px(R, t, xc, xp, f) ** 2)))  # dense set, projector px
    return dict(**{"pass": True}, reason="", missing=rep["missing"], R=R, t_m=t, scale_source="card", rms_px=rms,
                planar=planar, plane_inlier_frac=pif, normal_angle_deg=normal, branch_gap_deg=gap, seed_dev_deg=seed_dev, card_shape_rel=shape)


def save(path, res):
    if not res["pass"]:
        raise ValueError(f"refusing to save a failed extrinsics result: {res['reason']}")
    if res["scale_source"] not in ("card", "rig", "depth"):
        raise ValueError(f"bad scale_source {res['scale_source']!r}")
    with open(path, "w") as fh:
        json.dump(dict(schema=SCHEMA, R_cam_to_proj=np.asarray(res["R"]).tolist(), t_cam_to_proj_m=np.asarray(res["t_m"]).tolist(),  # X_proj = R X_cam + t
                       scale_source=res["scale_source"], rms_px=res["rms_px"]), fh, indent=1)
