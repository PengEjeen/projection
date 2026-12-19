import json
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import we_browser as we  # noqa: E402
from media import VideoError  # noqa: E402


def item(root, wid, data, files=(), sub="steamapps/workshop/content/431960", bom=False):
    d = root / sub / wid
    d.mkdir(parents=True)
    for f in files:
        (d / f).write_bytes(b"x")
    if data is not None:
        text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
        (d / "project.json").write_bytes(("\ufeff" if bom else "").encode("utf-8") + text.encode("utf-8"))
    return d


def test_find_items_types_bom_and_bad_entries(tmp_path):
    v = item(tmp_path, "1", {"type": "Video", "file": "a b.mp4", "title": "영상 하나"}, ["a b.mp4"], bom=True)
    s = item(tmp_path, "2", {"type": "scene", "file": "scene.json", "title": "Scene"}, ["scene.pkg"])
    w = item(tmp_path, "3", {"type": "web", "file": "index.html"}, ["index.html"])
    item(tmp_path, "4", {"type": "application", "file": "x.exe", "title": "no"}, ["x.exe"])
    item(tmp_path, "5", {"title": "no type"})
    item(tmp_path, "6", None)  # no project.json
    item(tmp_path, "7", "{broken")
    item(tmp_path, "8", "[1]")
    item(tmp_path, "9", {"type": "video", "file": "gone.mp4"})
    item(tmp_path, "10", {"type": "video", "file": "../1/a b.mp4"})  # outside its own folder
    item(tmp_path, "11", {"type": "video", "file": "a.exe"}, ["a.exe"])
    item(tmp_path, "12", {"type": 5, "file": None, "title": 3})
    m = item(tmp_path, "mine", {"type": "scene", "title": "Mine"},
             sub="steamapps/common/wallpaper_engine/projects/myprojects")
    got = we.find_items([str(tmp_path), str(tmp_path / "nope")])
    assert got[1]["id"].startswith("mine-mine-")
    assert [(i["id"], i["title"], i["type"], i["path"]) for i in got] == [
        ("3", "3", "web", str(w / "project.json")),  # no title: the folder name
        (got[1]["id"], "Mine", "scene", str(m / "project.json")),
        ("2", "Scene", "scene", str(s / "project.json")),
        ("1", "영상 하나", "video", str(v / "a b.mp4"))]


def test_ids_are_unique_across_folders(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for root in (a, b):
        item(root, "7", {"type": "scene", "title": "W"})
    for sub in ("myprojects", "defaultprojects"):
        item(a, "7", {"type": "scene", "title": "W"}, sub="steamapps/common/wallpaper_engine/projects/" + sub)
    got = we.find_items([str(a), str(b)])
    assert sorted(i["id"].rsplit("-", 1)[0] for i in got) == ["7", "default-7", "mine-7"]
    assert next(i for i in got if i["id"] == "7")["path"].startswith(str(a))  # the first library wins


def test_same_named_local_projects_in_two_libraries(tmp_path):
    for lib in ("a", "b"):
        item(tmp_path / lib, "wp", {"type": "scene", "title": "W"},
             sub="steamapps/common/wallpaper_engine/projects/myprojects")
    roots = [str(tmp_path / "a"), str(tmp_path / "b")]
    ids = [i["id"] for i in we.find_items(roots)]
    assert len(set(ids)) == 2 and all(i.startswith("mine-wp-") for i in ids)
    assert sorted(ids) == sorted(i["id"] for i in we.find_items(roots[::-1]))  # stable: not by library order


def test_running_edition_wins_across_libraries(tmp_path):
    for lib, exe in (("a", "wallpaper64.exe"), ("b", "wallpaper32.exe")):
        d = tmp_path / lib / "steamapps" / "common" / "wallpaper_engine"
        d.mkdir(parents=True)
        (d / exe).write_bytes(b"")
    roots = [str(tmp_path / "b"), str(tmp_path / "a")]
    for running, want in (("wallpaper32.exe", "wallpaper32.exe"), ("wallpaper64.exe", "wallpaper64.exe"),
                          (None, "wallpaper64.exe")):
        assert we.find_we_exe(roots, lambda name: name == running).endswith(want)


def test_exe_follows_the_running_edition(tmp_path):
    d = tmp_path / "steamapps" / "common" / "wallpaper_engine"
    d.mkdir(parents=True)
    (d / "wallpaper32.exe").write_bytes(b"")
    idle, busy = (lambda name: False), (lambda name: name == "wallpaper32.exe")
    assert we.find_we_exe([str(tmp_path)], idle) == str(d / "wallpaper32.exe")  # the only one installed
    (d / "wallpaper64.exe").write_bytes(b"")
    assert we.find_we_exe([str(tmp_path)], idle) == str(d / "wallpaper64.exe")
    assert we.find_we_exe([str(tmp_path)], busy) == str(d / "wallpaper32.exe")


def test_running_check_reads_tasklist(monkeypatch):
    out = SimpleNamespace(stdout=b"Wallpaper32.exe   123 Console")
    monkeypatch.setattr(we, "os", SimpleNamespace(name="nt"))  # not the real os.name: pytest itself uses it
    monkeypatch.setattr(we.subprocess, "run", lambda *a, **kw: out)
    assert we._running("wallpaper32.exe") and not we._running("wallpaper64.exe")

    def boom(*a, **kw):
        raise OSError("no tasklist")

    monkeypatch.setattr(we.subprocess, "run", boom)
    assert not we._running("wallpaper32.exe")


def test_roots_follow_libraryfolders(tmp_path):
    other = tmp_path / "lib2"
    other.mkdir()
    main = tmp_path / "Steam"
    (main / "steamapps").mkdir(parents=True)
    escaped = str(other).replace("\\", "\\\\")
    (main / "steamapps" / "libraryfolders.vdf").write_text(
        '"libraryfolders"\n{\n "0"\n {\n  "path"  "%s"\n }\n "1"\n {\n  "path"  "%s"\n }\n}\n'
        % (str(main).replace("\\", "\\\\"), escaped), encoding="utf-8")
    assert we.library_roots(str(main)) == [str(main), str(other)]
    assert we.library_roots(str(tmp_path / "none")) == [str(tmp_path / "none")]


def test_open_command_and_exe(tmp_path):
    it = {"id": "2", "title": "x", "type": "scene", "path": r"C:\a b\project.json"}
    assert we.open_command("we.exe", it, "wp") == [
        "we.exe", "-control", "openWallpaper", "-file", r"C:\a b\project.json", "-playInWindow", "wp",
        "-width", "1280", "-height", "720", "-borderless"]
    assert we.find_we_exe([str(tmp_path)]) is None
    exe = tmp_path / "steamapps" / "common" / "wallpaper_engine" / "wallpaper64.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert we.find_we_exe([str(tmp_path / "x"), str(tmp_path)]) == str(exe)


def test_launch(tmp_path):
    exe = tmp_path / "steamapps" / "common" / "wallpaper_engine" / "wallpaper64.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    calls = []
    it = {"id": "2", "title": "x", "type": "scene", "path": "p.json"}
    name = we.launch(it, [str(tmp_path)], popen=lambda cmd, **kw: calls.append((cmd, kw)))
    assert not name.startswith("grid_map") and "2" in name
    assert calls[0][0] == we.open_command(str(exe), it, name) and not calls[0][1].get("shell")
    with pytest.raises(VideoError, match="Wallpaper Engine을 찾을 수 없"):
        we.launch(it, [str(tmp_path / "none")], popen=None)

    def boom(cmd, **kw):
        raise OSError("blocked")

    with pytest.raises(VideoError, match="실행하지 못"):
        we.launch(it, [str(tmp_path)], popen=boom)
