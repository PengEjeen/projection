import numpy as np, pytest
from procam.decode import decode
from procam.io import load_npz
from procam.decode import decode_to_file
from sim.procam_sim import Pinhole, Plane, ground_truth


def _acc(out, gt):
    v = gt["valid"]
    err = np.abs(out["proj_xy"] - gt["proj_xy"])  # NaN where decode invalid
    ok = np.nan_to_num(err, nan=1e9)
    exact = (ok == 0).all(-1)[v].mean()
    within1 = (ok <= 1).all(-1)[v].mean()
    false_valid = (out["valid"] & ~v).sum() / max((~v).sum(), 1)
    return exact, within1, false_valid


def test_noiseless_exact(rig, capture):
    exact, w1, fv = _acc(decode(capture()), rig[3])
    print(f"noiseless: exact={exact:.4f} within1={w1:.4f} false_valid={fv:.5f}")
    assert exact >= 0.995 and fv <= 0.005


def test_noisy_blurred(rig, capture):
    exact, w1, fv = _acc(decode(capture(noise_sigma=3, blur_sigma=0.8, seed=1)), rig[3])
    print(f"noise3/blur0.8: exact={exact:.4f} within1={w1:.4f} false_valid={fv:.5f}")
    assert w1 >= 0.97 and fv <= 0.005


def test_stale_white_frame_fails(capture):
    fr = capture()
    fr[1] = fr[0]  # black replaced by a duplicate white
    with pytest.raises(ValueError, match="stale"):
        decode(fr)


def test_outputs_and_inverse_map(rig, capture, tmp_path):
    p = tmp_path / "decode.npz"
    decode_to_file(capture(), p)
    d = load_npz(p)
    assert d["proj_xy"].shape == (720, 1280, 2) and d["proj_xy"].dtype == np.float32
    assert d["cam_xy_of_proj"].shape == (720, 1280, 2) and d["count_of_proj"].dtype == np.uint16
    assert d["bits_used"].tolist() == [11, 10]
    assert d["count_of_proj"].sum() == d["valid"].sum()
    assert np.isnan(d["proj_xy"][~d["valid"]]).all()


def test_cam_xy_of_proj_round_trip(capture):
    out = decode(capture())
    assert out["cam_xy_of_proj"].dtype == np.float32 and out["valid"].dtype == bool
    v, u = np.nonzero(out["valid"])
    x, y = out["proj_xy"][v, u].astype(int).T
    back = out["cam_xy_of_proj"][y, x]
    assert np.abs(back - np.stack([u, v], -1)).max() < 2


def test_small_lit_area_is_not_stale(capture):
    fr = capture()
    lit = np.nonzero((fr[0] - fr[1].astype(int) > 30).any(0))[0][:64]  # ~5% of the camera columns
    keep = np.isin(np.arange(1280), lit)
    for f in fr:
        f[:, ~keep] = fr[1][:, ~keep]
    assert ((fr[0] - fr[1].astype(int) > 30).mean()) < 0.06
    decode(fr)


def test_repeated_frame_fails(capture):
    fr = capture()
    fr[5] = fr[4]
    with pytest.raises(ValueError, match="repeated or lagging frame"):
        decode(fr)


@pytest.mark.parametrize("c, want", [(0.5, 1), (2.5, 3)])
def test_pixel_rule_rounds_half_up(c, want):
    gt = ground_truth(Plane(np.array([0.0, 0.0, 1.0]), 1.0), Pinhole(1, 1, 0, 0, 1, 1), Pinhole(1, 1, c, c, 10, 10))
    assert gt["proj_xy"][0, 0].tolist() == [want, want]
