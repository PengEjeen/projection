import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import settings as st  # noqa: E402


def test_app_home(monkeypatch, tmp_path):
    monkeypatch.setenv("GRID_MAP_HOME", str(tmp_path))
    assert st.app_home() == str(tmp_path)
    monkeypatch.delenv("GRID_MAP_HOME")
    monkeypatch.setattr(st, "_is_nt", lambda: True)
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\x\AppData\Local")
    assert st.app_home().endswith("grid_map") and "AppData" in st.app_home()
    monkeypatch.setattr(st, "_is_nt", lambda: False)
    assert st.app_home().replace(os.sep, "/").endswith(".local/share/grid_map")


def test_atomic_write_ok_and_no_tmp(tmp_path):
    p = tmp_path / "sub" / "a.json"
    st.atomic_write_json(str(p), {"k": "한글"})
    assert json.loads(p.read_text(encoding="utf-8")) == {"k": "한글"}
    assert os.listdir(p.parent) == ["a.json"]


def test_atomic_write_dump_fails_keeps_old(tmp_path, monkeypatch):
    p = tmp_path / "a.json"
    st.atomic_write_json(str(p), {"v": 1})

    def boom(*a, **k):
        raise RuntimeError("disk")

    monkeypatch.setattr(st.json, "dump", boom)
    with pytest.raises(RuntimeError):
        st.atomic_write_json(str(p), {"v": 2})
    assert json.loads(p.read_text()) == {"v": 1} and os.listdir(tmp_path) == ["a.json"]


def test_atomic_write_retries_permission_error(tmp_path, monkeypatch):
    p = tmp_path / "a.json"
    real, calls, sleeps = os.replace, [], []
    monkeypatch.setattr(st.time, "sleep", sleeps.append)

    def flaky(a, b):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("av")
        real(a, b)

    monkeypatch.setattr(st.os, "replace", flaky)
    st.atomic_write_json(str(p), {"v": 1})
    assert len(calls) == 3 and sleeps == [0.1, 0.1] and json.loads(p.read_text()) == {"v": 1}

    calls.clear()
    monkeypatch.setattr(st.os, "replace", lambda a, b: (calls.append(1), (_ for _ in ()).throw(PermissionError("x")))[1])
    with pytest.raises(PermissionError):
        st.atomic_write_json(str(p), {"v": 9})
    assert len(calls) == 3 and json.loads(p.read_text()) == {"v": 1} and os.listdir(tmp_path) == ["a.json"]


def test_autosaver_timing():
    a = st.Autosaver(delay=2.0)
    assert not a.due(100.0)
    a.mark_dirty(10.0)
    assert not a.due(11.9) and a.due(12.0)
    a.mark_dirty(11.0)  # last mark counts
    assert not a.due(12.5) and not a.due(12.9) and a.due(13.0)
    a.mark_saved()
    assert not a.due(99.0)


def _names(d):
    return sorted(os.listdir(d))


def test_rotate_backups_keeps_newest_20_and_ignores_others(tmp_path):
    for i in range(25):
        (tmp_path / f"autosave_20260101_0000{i:02d}.json").write_text("{}")
    others = ["notes.txt", "autosave_bad.json", "other_20260101_000000.json", "autosave_20260101_000000.json.rejected"]
    for o in others:
        (tmp_path / o).write_text("x")
    st.rotate_backups(str(tmp_path), "autosave", keep=20)
    left = [n for n in _names(tmp_path) if n not in others]
    assert len(left) == 20 and left[0] == "autosave_20260101_000005.json" and left[-1] == "autosave_20260101_000024.json"
    assert all((tmp_path / o).exists() for o in others)
    st.rotate_backups(str(tmp_path / "missing"), "autosave")  # no raise


def test_write_autosave_and_backup_rotation(tmp_path):
    for i in range(22):
        st.write_autosave({"i": i}, 1280, 720, home=str(tmp_path), now=1_700_000_000 + i)
    assert json.loads((tmp_path / "autosave_1280x720.json").read_text()) == {"i": 21}
    b = os.listdir(tmp_path / "backups")
    assert len(b) == 20 and all(n.startswith("autosave_1280x720_") for n in b)
    assert not [n for n in os.listdir(tmp_path) if n.endswith(".tmp")]


def test_load_best_autosave_corrupt_to_rejected_and_backup(tmp_path):
    ok = lambda d: "panels" in d  # noqa: E731
    assert st.load_best_autosave(str(tmp_path), 1280, 720, ok) is None
    st.write_autosave({"panels": [1]}, 1280, 720, home=str(tmp_path), now=1_700_000_000)
    st.write_autosave({"panels": [2]}, 1280, 720, home=str(tmp_path), now=1_700_000_100)
    d, src = st.load_best_autosave(str(tmp_path), 1280, 720, ok)
    assert d == {"panels": [2]} and src.endswith("autosave_1280x720.json")
    (tmp_path / "autosave_1280x720.json").write_text("{broken")
    d, src = st.load_best_autosave(str(tmp_path), 1280, 720, ok)
    assert d == {"panels": [2]} and os.sep + "backups" + os.sep in src  # newest valid backup
    assert not (tmp_path / "autosave_1280x720.json").exists() and (tmp_path / "autosave_1280x720.json.rejected").read_text() == "{broken"


def test_load_best_autosave_invalid_and_raising_validator(tmp_path):
    st.write_autosave({"bad": 1}, 1280, 720, home=str(tmp_path), now=1_700_000_000)

    def v(d):
        if "bad" in d:
            raise ValueError("no")
        return True

    assert st.load_best_autosave(str(tmp_path), 1280, 720, v) is None
    assert (tmp_path / "autosave_1280x720.json.rejected").exists()
    assert len(os.listdir(tmp_path / "backups")) == 1  # invalid backups are not deleted


@pytest.mark.parametrize("load,auto,exists,want", [
    (True, True, True, "file"), (True, False, False, "file"), (True, True, False, "file"),
    (False, True, True, "autosave"), (False, True, False, "autosave"),
    (False, False, True, "file"), (False, False, False, "default"),
])
def test_choose_startup_source(load, auto, exists, want):
    assert st.choose_startup_source(load, auto, exists) == want


def test_recent():
    r = []
    for i in range(12):
        r = st.push_recent(r, f"/p/{i}.mp4")
    assert len(r) == 10 and r[0] == "/p/11.mp4"
    r = st.push_recent(r, "/p/5.mp4")
    assert r[0] == "/p/5.mp4" and len(r) == 10 and r.count("/p/5.mp4") == 1


def test_filter_existing(tmp_path):
    a = tmp_path / "a.mp4"
    a.write_text("x")
    assert st.filter_existing([str(a), str(tmp_path / "gone.mp4")]) == [str(a)]


def test_settings_defaults_roundtrip_and_unknown_keys(tmp_path):
    h = str(tmp_path)
    d = st.load_settings(h)
    assert d["geometry"] is None and d["recent"] == [] and d["first_run_done"] is False
    assert d["last_dirs"] == {"media": "", "panels": ""} and d["sections"] == {} and d["tab"] == "tab_fit"
    d.update(geometry="1280x800+10+20", sections={"look": False}, recent=["a"], first_run_done=True, future_key=[1])
    d["last_dirs"]["media"] = "C:/m"
    st.save_settings(h, d)
    e = st.load_settings(h)
    assert e == d and e["future_key"] == [1]


def test_settings_validation(tmp_path):
    h = str(tmp_path)
    (tmp_path / "settings.json").write_text(json.dumps({
        "geometry": "garbage", "sections": "no", "recent": [1, "a", "a"], "last_dirs": {"media": 3},
        "first_run_done": "yes", "extra": 1}))
    d = st.load_settings(h)
    assert d["geometry"] is None and d["sections"] == {} and d["recent"] == ["a"]
    assert d["last_dirs"]["media"] == "" and d["first_run_done"] is False and d["extra"] == 1


@pytest.mark.parametrize("g,want", [
    ("1280x800+10+20", "1280x800+10+20"), ("1280x800-5+0", "1280x800-5+0"),
    ("10x10+0+0", "200x150+0+0"), ("99999x99999+0+0", "8000x5000+0+0"),
    ("1280x800+99999+0", "1280x800+20000+0"), ("1280x800", None), ("", None), (5, None),
])
def test_geometry_clamp(g, want):
    assert st.clean_geometry(g) == want


def test_settings_tab_is_kept_only_when_known(tmp_path):
    h = str(tmp_path)
    for saved, want in (("tab_look", "tab_look"), ("tab_media", "tab_media"), ("nope", "tab_fit"), (3, "tab_fit"), (["tab_look"], "tab_fit")):
        (tmp_path / "settings.json").write_text(json.dumps({"tab": saved}))
        assert st.load_settings(h)["tab"] == want, saved


def test_settings_corrupt_file_renamed_defaults(tmp_path):
    (tmp_path / "settings.json").write_text("{nope")
    d = st.load_settings(str(tmp_path))
    assert d["recent"] == [] and (tmp_path / "settings.json.rejected").exists()
    (tmp_path / "settings.json").write_text("[1]")  # valid json, wrong type
    assert st.load_settings(str(tmp_path))["recent"] == []


def test_save_settings_never_raises(tmp_path):
    f = tmp_path / "file"
    f.write_text("x")
    assert st.save_settings(str(f / "sub"), {"recent": []}) is False
    assert st.load_settings(str(f / "sub"))["recent"] == []


def test_atomic_write_json_refuses_nan_and_keeps_old_file(tmp_path):
    f = tmp_path / "a.json"
    st.atomic_write_json(str(f), {"k": 1})
    for bad in (float("nan"), float("inf")):
        with pytest.raises(ValueError):
            st.atomic_write_json(str(f), {"k": bad})
    assert json.loads(f.read_text(encoding="utf-8")) == {"k": 1} and os.listdir(tmp_path) == ["a.json"]


def test_autosave_files_are_per_screen_size(tmp_path):
    ok = lambda d: True  # noqa: E731
    st.write_autosave({"screen": [1920, 1080], "a": 1}, 1920, 1080, str(tmp_path), now=1_700_000_000)
    st.write_autosave({"screen": [1280, 720], "a": 2}, 1280, 720, str(tmp_path), now=1_700_000_000)
    assert st.load_best_autosave(str(tmp_path), 1920, 1080, ok)[0]["a"] == 1
    assert st.load_best_autosave(str(tmp_path), 1280, 720, ok)[0]["a"] == 2
    assert st.load_best_autosave(str(tmp_path), 800, 600, ok) is None
    assert st.other_resolutions(str(tmp_path), 800, 600) == ["1280x720", "1920x1080"]
    assert st.other_resolutions(str(tmp_path), 1280, 720) == ["1920x1080"]
