import numpy as np, pytest
from procam.render.effects import apply_effect, default_params, EFFECTS

rng = np.random.default_rng(0)
N = 200
XYZ = rng.uniform(-.5, .5, (N, 3)) + [0, 0, 2]
NRM = np.tile([0, 0, -1.], (N, 1))
MASK = rng.uniform(0, 1, N)


@pytest.mark.parametrize("e", EFFECTS)
def test_identity_at_zero_amplitude(e):
    pos, inten = apply_effect(e, XYZ, NRM, MASK, t=1.3, amp=0)
    assert np.array_equal(pos, XYZ) and np.array_equal(inten, MASK)


@pytest.mark.parametrize("e", EFFECTS)
def test_nonzero_amplitude_displaces_and_masks(e):
    pos, _ = apply_effect(e, XYZ, NRM, MASK, t=.4, amp=1)
    assert np.abs(pos - XYZ).max() > 1e-3
    z = MASK.copy(); z[:50] = 0
    pos, _ = apply_effect(e, XYZ, NRM, z, t=.4, amp=1)
    assert np.array_equal(pos[:50], XYZ[:50])  # outside mask never moves


def test_inflate_moves_along_normal_and_falls_off():
    pos, _ = apply_effect("inflate", XYZ, NRM, MASK, amp=1)
    d = pos - XYZ
    assert np.allclose(d[:, :2], 0)
    order = np.argsort(MASK)
    assert np.all(np.diff(np.abs(d[order, 2])) >= -1e-12)  # monotone in mask


def test_collapse_sags_down_more_with_amp():
    d1 = apply_effect("collapse", XYZ, NRM, MASK, amp=.5)[0] - XYZ
    d2 = apply_effect("collapse", XYZ, NRM, MASK, amp=1)[0] - XYZ
    assert d1[:, 1].sum() > 0 and d2[:, 1].sum() > d1[:, 1].sum()  # +y is down in the projector frame


def test_ripple_periodic_in_time_and_travels():
    T = 1.5
    a = apply_effect("ripple", XYZ, NRM, MASK, t=.2, amp=1, period=T)
    b = apply_effect("ripple", XYZ, NRM, MASK, t=.2 + 3 * T, amp=1, period=T)
    assert np.allclose(a[0], b[0], atol=1e-9) and np.allclose(a[1], b[1], atol=1e-9)
    c = apply_effect("ripple", XYZ, NRM, MASK, t=.2 + T / 4, amp=1, period=T)
    assert not np.allclose(a[0], c[0])


def test_intensity_in_unit_range():
    for e in EFFECTS:
        _, i = apply_effect(e, XYZ, NRM, MASK, t=.3, amp=1)
        assert i.min() >= 0 and i.max() <= 1
