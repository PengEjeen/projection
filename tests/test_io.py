import numpy as np, pytest
from procam.io import save_npz, load_npz


def test_roundtrip(tmp_path):
    save_npz(tmp_path / "a.npz", x=np.arange(3))
    d = load_npz(tmp_path / "a.npz")
    assert list(d) == ["x"] and d["x"].tolist() == [0, 1, 2]


def test_rejects_unknown_or_missing_schema(tmp_path):
    np.savez(tmp_path / "b.npz", schema=np.int32(2), x=np.zeros(1))
    np.savez(tmp_path / "c.npz", x=np.zeros(1))
    for n in "bc":
        with pytest.raises(ValueError):
            load_npz(tmp_path / f"{n}.npz")


def test_schema_reserved(tmp_path):
    with pytest.raises(ValueError):
        save_npz(tmp_path / "d.npz", schema=1)


def test_load_without_suffix(tmp_path):
    save_npz(str(tmp_path / "x"), x=np.arange(2))  # savez_compressed appends .npz
    assert load_npz(str(tmp_path / "x"))["x"].tolist() == [0, 1]
    assert load_npz(tmp_path / "x")["x"].tolist() == [0, 1]
