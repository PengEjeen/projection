import numpy as np, pytest
from procam.patterns import make_patterns, offsets, gray_inverse, NCOL, NROW


def test_count_and_dtype(pats):
    assert len(pats) == 44
    assert all(p.shape == (720, 1280) and p.dtype == np.uint8 for p in pats)
    assert (pats[0] == 255).all() and (pats[1] == 0).all()


def test_inverse_pairs_are_exact_complements(pats):
    for i in range(2, 44, 2):
        assert (pats[i].astype(int) + pats[i + 1] == 255).all()


def _decode(pats, start, nbits, line):
    g = np.zeros(line, np.int64)
    for i in range(nbits):
        g = (g << 1) | (pats[start + 2 * i] > 127)
    return gray_inverse(g, nbits)


def test_every_column_and_row_decodes_to_itself(pats):
    ox, oy = offsets()
    assert (ox, oy) == (384, 152)  # centred: (2048-1280)/2, (1024-720)/2
    cols = _decode([p[0] for p in pats], 2, NCOL, 1280) - ox
    rows = _decode([p[:, 0] for p in pats], 2 + 2 * NCOL, NROW, 720) - oy
    assert (cols == np.arange(1280)).all() and (rows == np.arange(720)).all()


def test_adjacent_codes_differ_by_one_bit(pats):
    x = np.stack([pats[2 + 2 * i][0] > 127 for i in range(NCOL)])
    assert (np.diff(x.astype(int), axis=1) != 0).sum(0).max() == 1


def test_oversize_resolution_rejected():
    with pytest.raises(ValueError, match="exceeds"):
        make_patterns(1920, 1080)
