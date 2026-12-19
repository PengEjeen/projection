import json
import numpy as np
import pytest
from procam.calib import card as cardmod, extrinsics
from procam.calib.projector import corner_proj_coords
from sim.board_sim import K_of, camera_corners, card_scene, default_rig

CARD = cardmod.Card(7, 5, 0.035)


def test_card_geometry_and_load(tmp_path):
    assert CARD.obj.shape == (24, 3)
    assert np.allclose(CARD.obj[1] - CARD.obj[0], [0.035, 0, 0]) and np.allclose(CARD.obj[6] - CARD.obj[0], [0, 0.035, 0])
    p = tmp_path / "card.json"
    p.write_text(json.dumps(dict(schema=1, cols=7, rows=5, square_m=0.035)))
    assert cardmod.load(p) == CARD
    with pytest.raises(ValueError):
        cardmod.Card(7, 5, 0.0)


def test_check_reports_missing_corners():
    xy = np.random.default_rng(0).uniform(0, 100, (24, 2))
    assert cardmod.check(CARD, xy, xy)["pass"]
    bad = xy.copy(); bad[[3, 4]] = np.nan
    r = cardmod.check(CARD, xy, bad)
    assert r["pass"] and r["missing"] == [3, 4]  # 22/24 is enough
    bad[:12] = np.nan
    r = cardmod.check(CARD, xy, bad)
    assert not r["pass"] and "12/24" in r["reason"] and r["missing"] == list(range(12))
    with pytest.raises(ValueError):
        cardmod.check(CARD, xy[:10], xy[:10])


def test_check_rejects_collinear():
    xy = np.full((24, 2), np.nan)
    xy[:5] = np.arange(10).reshape(5, 2)  # one row only
    r = cardmod.check(CARD, xy, xy, min_frac=0.1)
    assert not r["pass"] and "collinear" in r["reason"]


def test_check_rejects_diagonal_collinear_set():
    xy = np.full((24, 2), np.nan)
    xy[[0, 7, 14, 21]] = np.arange(8).reshape(4, 2)  # ids on the grid diagonal: distinct rows and columns, still collinear
    r = cardmod.check(CARD, xy, xy, min_frac=0.1)
    assert not r["pass"] and "collinear" in r["reason"]


def test_3x3_card_with_a_missing_corner_fails_instead_of_crashing():
    c = cardmod.Card(3, 3, 0.05)  # 4 inner corners: 3 seen is 75%, but PnP needs 4
    xy = np.random.default_rng(0).uniform(0, 100, (4, 2))
    xy[2] = np.nan
    r = cardmod.check(c, xy, xy)
    assert not r["pass"] and r["n_seen"] == 3 and ">= 4" in r["reason"]
    sq = np.array([[0, 0], [1, 0], [0, 1], [1, 1.0]])
    assert cardmod.check(c, sq, sq)["pass"]  # all 4 seen is fine


def test_half_card_outside_projector_frustum_fails_with_reason():
    cam, proj = default_rig()
    R = np.eye(3)
    # card centre on the projector's left image edge -> its left half is not lit
    Xp = np.array([(0.0 - proj.cx) / proj.fx * 1.2, 0.0, 1.2])
    t = proj.R.T @ (Xp - proj.t) - CARD.obj.mean(0)  # R = I: card centre, not its origin corner, on the edge
    scene, obj_c = card_scene(CARD, R, t)
    cc = camera_corners(K_of(cam), None, CARD.obj, [(R, t)])[0]
    from sim.procam_sim import ground_truth
    from sim.board_sim import decode_dict
    dec = decode_dict(ground_truth(scene, cam, proj))
    pc = corner_proj_coords(dec, cc)
    n_out = int(np.isnan(pc).any(1).sum())
    assert 8 <= n_out <= 16, n_out  # about half outside
    res = extrinsics.estimate(CARD, dict(K=K_of(cam), dist=np.zeros(5)), dict(K=K_of(proj), dist=np.zeros(5)), cc, dec)
    print("reason:", res["reason"])
    assert res["pass"] is False and res["reason"] and "R" not in res and "t_m" not in res
    assert len(res["missing"]) == n_out
