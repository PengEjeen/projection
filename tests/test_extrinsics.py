import cv2
import numpy as np
import pytest
from procam.calib import card as cardmod, extrinsics
from procam.geometry import rot_angle_deg, triangulate_rays
from sim.board_sim import K_of, camera_corners, card_scene, decode_dict, default_rig
from sim.procam_sim import ground_truth

CARD = cardmod.Card(7, 5, 0.035)


def _run(seed, noise=0.15, box=True, depth=1.0, card=CARD, tilt=(15, 25, 5), **kw):
    cam, proj = default_rig()
    # card tilted (15/25/5 deg by default), `depth` m in front of the projector's optical axis (so the camera sees it off-centre)
    R = cv2.Rodrigues(np.radians(tilt))[0]
    t = proj.R.T @ (np.array([0.0, 0.0, depth]) - proj.t)
    scene, _ = card_scene(card, R, t, box, depth)
    gt = ground_truth(scene, cam, proj)
    dec = decode_dict(gt)
    cc = camera_corners(K_of(cam), None, card.obj, [(R, t)], noise=noise, seed=seed)[0]
    c, p = dict(K=K_of(cam), dist=np.zeros(5)), dict(K=K_of(proj), dist=np.zeros(5))
    return cam, proj, gt, dec, cc, c, p, extrinsics.estimate(card, c, p, cc, dec, **kw)


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_extrinsics_recovers_pose(seed):
    cam, proj, gt, dec, cc, c, p, res = _run(seed)
    assert res["pass"] and res["scale_source"] == "card"
    terr = np.linalg.norm(res["t_m"] - proj.t) / np.linalg.norm(proj.t)
    rerr = rot_angle_deg(res["R"], proj.R)
    print(f"seed {seed}: t err {terr:.3%}  R err {rerr:.4f} deg  rms {res['rms_px']:.3f} px")
    assert terr < 0.01 and rerr < 0.2 and res["rms_px"] < 1.0


def test_refinement_improves_rotation_and_metric_triangulation():
    cam, proj, gt, dec, cc, c, p, res = _run(0)
    v = gt["valid"]
    ys, xs = np.nonzero(v)
    sel = np.random.default_rng(0).permutation(len(ys))[:3000]
    xc = (np.c_[xs[sel], ys[sel]] - [cam.cx, cam.cy]) / cam.fx
    xp = (dec["proj_xy"][ys[sel], xs[sel]] - [proj.cx, proj.cy]) / proj.fx
    X = triangulate_rays(res["R"], res["t_m"], xc, xp)
    err = np.linalg.norm(X - gt["xyz_cam"][ys[sel], xs[sel]], axis=1)
    rel = np.median(err / np.linalg.norm(gt["xyz_cam"][ys[sel], xs[sel]], axis=1))
    print(f"median relative triangulation error {rel:.3%}")
    assert rel < 0.01


BIG = cardmod.Card(7, 5, 0.05)  # 0.30 x 0.20 m: big enough at 2.5 m


@pytest.mark.parametrize("tilt", [(0, 0, 0), (15, 25, 5), (0, 40, 0)])
@pytest.mark.parametrize("depth", [1.0, 2.5])
@pytest.mark.parametrize("seed", [0, 1])
def test_planar_scene_pose(tilt, depth, seed):
    # wall + card in one plane: the dense data alone has two exact solutions; the pose must be the right one, not just |t|
    far = depth > 2
    cam, proj, gt, dec, cc, c, p, res = _run(seed, noise=0.3 if far else 0.15, box=False, depth=depth, card=BIG if far else CARD, tilt=tilt)
    assert res["pass"], res["reason"]
    terr = np.linalg.norm(res["t_m"] - proj.t) / np.linalg.norm(proj.t)
    rerr = rot_angle_deg(res["R"], proj.R)
    print(f"planar tilt {tilt} depth {depth} seed {seed}: planar={res['planar']} t err {terr:.3%} R err {rerr:.3f} deg "
          f"gap {res['branch_gap_deg']} seed_dev {res['seed_dev_deg']:.2f} shape {res['card_shape_rel']:.4f}")
    print(f"   plane_inlier_frac {res['plane_inlier_frac']:.3f} normal_angle_deg {res['normal_angle_deg']:.2f}")
    assert res["planar"] and terr < 0.01 and rerr < 0.3
    assert res["plane_inlier_frac"] >= 0.95 and 0 <= res["normal_angle_deg"] < extrinsics.NORMAL_BEST_DEG


def _mirrored_seed(proj, tilt, depth):
    """Seed = the homography-decomposition branch of the ground truth that is farthest from the true rotation."""
    R = cv2.Rodrigues(np.radians(tilt))[0]
    t = proj.R.T @ (np.array([0.0, 0.0, depth]) - proj.t)
    n = R[:, 2]
    H = proj.R + np.outer(proj.t, n) / float(n @ t)
    _, Rs, ts, _ = cv2.decomposeHomographyMat(H, np.eye(3))
    k = int(np.argmax([rot_angle_deg(Ri, proj.R) for Ri in Rs]))
    return Rs[k], ts[k].ravel() / np.linalg.norm(ts[k])


@pytest.mark.parametrize("box", [False, True])
@pytest.mark.parametrize("which", ["mirrored", "minus_u"])
def test_wrong_seed_never_gives_a_confident_wrong_pose(box, which):
    proj = default_rig()[1]
    seed = _mirrored_seed(proj, (15, 25, 5), 1.0) if which == "mirrored" else (proj.R, -proj.t / np.linalg.norm(proj.t))
    res = _run(0, box=box, _seed=seed)[-1]
    rerr = rot_angle_deg(res["R"], proj.R) if res["pass"] else None
    terr = np.linalg.norm(res["t_m"] - proj.t) / np.linalg.norm(proj.t) if res["pass"] else None
    print(f"{which} seed, box={box}: pass={res['pass']} R err {rerr} t err {terr} reason {res['reason']!r}")
    # refusing is fine: "ambiguous" (planar branches) or the card-shape guard (non-planar scene stuck in the wrong basin)
    assert (res["pass"] and rerr < 0.3 and terr < 0.01) or (not res["pass"] and ("ambiguous" in res["reason"] or "card shape" in res["reason"]))


def test_branch_selection_refuses_two_similar_normals():
    mk = lambda ang: dict(R=np.eye(3), u=np.array([1.0, 0, 0]), normal_angle_deg=ang, rms_px=0.2, in_front_fraction=1.0)
    r = extrinsics._select([mk(5.0), mk(9.0)])
    assert r["pass"] is False and "ambiguous" in r["reason"] and len(r["candidates"]) == 2
    assert set(r["candidates"][0]) == {"R", "t_dir", "normal_angle_deg", "rms_px", "in_front_fraction"}
    ok = extrinsics._select([mk(80.0), mk(3.0)])  # one branch agrees with the card normal, the other is far
    assert ok["pass"] and ok["best"]["normal_angle_deg"] == 3.0 and ok["branch_gap_deg"] == 77.0
    assert extrinsics._select([mk(25.0)])["pass"] is False  # lone candidate disagrees with the card


def test_box_scene_is_not_flat_and_reports_margin():
    res = _run(0)[-1]
    print(f"box plane_inlier_frac {res['plane_inlier_frac']:.3f}")
    assert res["card_shape_rel"] < 0.02 and res["planar"] is False and res["branch_gap_deg"] is None and res["normal_angle_deg"] is None
    assert res["plane_inlier_frac"] <= 0.85  # margin below PLANAR_FRAC (0.90)


def test_orient_reports_points_on_both_sides_of_the_camera():
    rng = np.random.default_rng(0)
    X = np.c_[rng.uniform(-1, 1, 200), rng.uniform(-1, 1, 200), np.where(np.arange(200) % 2, 2.0, -2.0)]
    u = np.array([1.0, 0, 0])
    _, front = extrinsics._orient(np.eye(3), u, X[:, :2] / X[:, 2:], (X + u)[:, :2] / X[:, 2:])
    assert front < extrinsics.FRONT_FRAC  # estimate() turns this into "pose behind camera/projector"


@pytest.mark.parametrize("tilt,depth,hw", [((0, 40, 0), 1.0, 130), ((15, 25, 5), 1.0, 130)])
def test_planar_two_branches_survive_in_front_check(monkeypatch, tilt, depth, hw):
    # keep decoded pixels only in a (2*hw)^2 window round the card: narrow field of view, so both homography solutions stay in front
    far = depth > 2
    card = BIG if far else CARD
    cam, proj, gt, dec, cc, c, p, _ = _run(0, box=False, depth=depth, card=card, tilt=tilt)
    ctr = np.nanmean(cc, 0).astype(int)
    win = np.zeros_like(dec["valid"])
    win[max(0, ctr[1] - hw):ctr[1] + hw, max(0, ctr[0] - hw):ctr[0] + hw] = True
    seen = []
    orig = extrinsics._select
    monkeypatch.setattr(extrinsics, "_select", lambda cs: (seen.append(len(cs)), orig(cs))[1])
    res = extrinsics.estimate(card, c, p, cc, dict(dec, valid=dec["valid"] & win))
    print(f"window {hw} tilt {tilt} depth {depth}: candidates {seen} pass {res['pass']} gap {res.get('branch_gap_deg')} "
          f"normal {res.get('normal_angle_deg')} reason {res['reason']!r}")
    assert seen == [2]  # both solutions reached the selection
    if res["pass"]:
        assert rot_angle_deg(res["R"], proj.R) < 0.3 and np.linalg.norm(res["t_m"] - proj.t) / np.linalg.norm(proj.t) < 0.01
        assert res["branch_gap_deg"] is not None and res["branch_gap_deg"] >= extrinsics.NORMAL_GAP_DEG
    else:
        assert "ambiguous" in res["reason"] and len(res["candidates"]) == 2


def _windowed(hw, tilt, depth=2.5, scale=1.0):
    card = BIG if depth > 2 else CARD
    cam, proj, gt, dec, cc, c, p, _ = _run(0, box=False, depth=depth, card=card, tilt=tilt)
    if scale != 1.0:  # same scene seen by a camera with `scale` x the pixels (and focal length)
        up = lambda a: cv2.resize(a, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
        dec = dict(dec, valid=up(dec["valid"].astype(np.uint8)).astype(bool), proj_xy=up(dec["proj_xy"]))
        c = dict(c, K=c["K"] * np.array([[scale, 1, scale], [1, scale, scale], [1, 1, 1]]))
        cc = (cc + 0.5) * scale - 0.5
    ctr = np.nanmean(cc, 0).astype(int)
    win = np.zeros_like(dec["valid"])
    win[max(0, ctr[1] - hw):ctr[1] + hw, max(0, ctr[0] - hw):ctr[0] + hw] = True
    return proj, extrinsics.estimate(card, c, p, cc, dict(dec, valid=dec["valid"] & win))


def test_small_decoded_area_is_refused_but_just_above_limit_is_accurate():
    # measured: 2.5 m, decoded span 159 px (fx 900) -> t err 2.0%, 99 px -> 2.6-4.6%, 79 px -> up to 10%; span >= 179 px -> ~1%
    _, res = _windowed(80, (15, 25, 5))
    assert res["pass"] is False and "too small" in res["reason"]
    proj, res = _windowed(115, (0, 0, 0))  # span ~229 px, just above MIN_SPAN_PX
    assert res["pass"], res["reason"]
    assert rot_angle_deg(res["R"], proj.R) < 0.3 and np.linalg.norm(res["t_m"] - proj.t) / np.linalg.norm(proj.t) < 0.01


def test_span_limit_is_in_viewing_angle_not_camera_pixels():
    # same scene, camera with 1.5x the pixels: a 239 px window covers the angle of 159 px at 1x -> refused; ~1.5x the old limit passes
    _, res = _windowed(120, (15, 25, 5), scale=1.5)
    assert res["pass"] is False and "too small" in res["reason"]
    proj, res = _windowed(172, (0, 0, 0), scale=1.5)  # span ~343 px = 229 px at 1x
    assert res["pass"], res["reason"]


def test_zero_translation_homography_is_a_refusal_not_an_exception():
    cam, proj, gt, dec, cc, c, p, _ = _run(0, box=False)
    h, w = dec["valid"].shape
    dec = dict(dec, proj_xy=np.dstack(np.meshgrid(np.arange(w), np.arange(h))).astype(float))  # projector pixel == camera pixel
    res = extrinsics.estimate(CARD, c, p, cc, dec)
    assert res["pass"] is False and res["reason"]


def test_degenerate_triangulation_is_a_refusal_not_an_exception(monkeypatch):
    # plane-fit points behind a device / from parallel rays come back NaN with require_front=True: refuse, do not feed svd
    orig = extrinsics.triangulate_rays
    monkeypatch.setattr(extrinsics, "triangulate_rays",
                        lambda R, u, xc, xp, require_front=False: np.full((len(xc), 3), np.nan) if require_front else orig(R, u, xc, xp))
    res = _run(0, box=False)[-1]
    assert res["pass"] is False and "behind" in res["reason"]


def test_flat_scene_with_no_solution_in_front_says_behind(monkeypatch):
    monkeypatch.setattr(extrinsics, "FRONT_FRAC", 1.01)  # nothing can pass
    res = _run(0, box=False)[-1]
    assert res["pass"] is False and "behind" in res["reason"] and "ambiguous" not in res["reason"]


def test_pose_chain_with_calibrated_intrinsics():
    # camera.calibrate + projector.calibrate from sim boards, then estimate with THOSE K (not the simulator's true K)
    from procam.calib import camera, projector
    from sim.board_sim import board_decode, board_obj, random_poses
    cam, proj = default_rig()
    obj = board_obj(10, 7, 0.06)
    cp = random_poses(15, 1)
    cres = camera.calibrate([obj] * 15, camera_corners(K_of(cam), None, obj, cp, noise=0.15, seed=2), (1280, 720))
    pp = random_poses(8, 3, z=(1.0, 1.4), tilt=(15, 35))
    pres = projector.calibrate([obj] * 8, camera_corners(K_of(cam), None, obj, pp, noise=0.15, seed=4),
                               [board_decode(cam, proj, R, t) for R, t in pp], (1280, 720))
    out = []
    for seed in range(3):
        _, _, _, dec, cc, _, _, _ = _run(seed)
        res = extrinsics.estimate(CARD, cres, pres, cc, dec)
        assert res["pass"], res["reason"]
        out.append((np.linalg.norm(res["t_m"] - proj.t) / np.linalg.norm(proj.t), rot_angle_deg(res["R"], proj.R)))
    print("calibrated-K chain (t err, R err deg):", [(f"{a:.3%}", f"{b:.3f}") for a, b in out])
    assert all(a < 0.01 and b < 0.2 for a, b in out)


def test_too_few_decoded_pixels_fails_clearly(monkeypatch):
    monkeypatch.setattr(extrinsics, "MIN_DENSE", 10 ** 9)
    res = _run(0)[-1]
    assert res["pass"] is False and "too few decoded pixels" in res["reason"]


def test_nothing_decoded_fails_clearly():
    cam, proj, gt, dec, cc, c, p, _ = _run(0)
    dec = dict(dec, valid=np.zeros_like(dec["valid"]), proj_xy=np.full_like(dec["proj_xy"], np.nan))
    res = extrinsics.estimate(CARD, c, p, cc, dec)
    assert res["pass"] is False  # no decode at all -> card corners unseen by projector -> clear failure
    assert "card corners" in res["reason"]


def test_save_roundtrip_and_refuses_failed(tmp_path):
    *_, res = _run(0)
    extrinsics.save(tmp_path / "e.json", res)
    import json
    d = json.load(open(tmp_path / "e.json"))
    assert d["schema"] == 1 and d["scale_source"] == "card" and np.allclose(d["t_cam_to_proj_m"], res["t_m"]) and np.allclose(d["R_cam_to_proj"], res["R"])
    with pytest.raises(ValueError, match="refusing"):
        extrinsics.save(tmp_path / "f.json", dict(**{"pass": False}, reason="x"))


def test_small_far_card_scale_within_1pct():
    # 0.25 x 0.15 m card span at 2.5 m is ~12% of the projector width; corner noise 0.3 px
    big = cardmod.Card(7, 5, 0.05)
    errs = []
    for seed in range(3):
        cam, proj, gt, dec, cc, c, p, res = _run(seed, noise=0.3, depth=2.5, card=big)
        assert res["pass"], res["reason"]
        errs.append((np.linalg.norm(res["t_m"] - proj.t) / np.linalg.norm(proj.t), rot_angle_deg(res["R"], proj.R)))
    print("far small card (t err, R err deg):", [(f"{a:.3%}", f"{b:.3f}") for a, b in errs])
    assert all(a < 0.01 and b < 0.2 for a, b in errs)


def test_cam_to_proj_matches_simulator_ground_truth():
    from procam.geometry import cam_to_proj, project
    cam, proj, gt, *_ = _run(0)
    v = gt["valid"]
    X = gt["xyz_cam"][v].astype(float)[::50]
    uv = project(K_of(proj), cam_to_proj(X, proj.R, proj.t))
    err = np.abs(uv - gt["proj_xy"][v][::50]).max()
    print(f"cam_to_proj vs GT proj_xy max err {err:.3f} px")
    assert err <= 0.5 + 1e-3  # GT proj_xy is the rounded pixel, so 0.5 is the quantisation limit
