import json
import os
import shutil
import subprocess
import sys

import numpy as np
import pytest

TOOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools")
sys.path.insert(0, TOOLS)
import grid_map as gm  # noqa: E402
import panel_ui  # noqa: E402
import panels as pn  # noqa: E402

W, H = 1280, 720


def make(n=0, **kw):
    ps = pn.PanelSet(W, H, **kw)
    for _ in range(n):
        ps.add()
    return ps


def names(ps):
    return [p.name for p in ps.panels]


# ---- model ----

def test_add_defaults_names_cascade_and_select():
    ps = make()
    a = ps.add()
    assert a.name == "Panel 1" and ps.sel == 0 and ps.selected is a
    assert (a.grid.cols, a.grid.rows, a.mode, a.video, a.loop, a.visible) == (5, 4, 1, None, True, True)
    p = a.grid.points
    assert np.allclose([p[0, 0, 0], p[-1, -1, 0]], [0.2 * W, 0.8 * W])  # ~20% inset, centred
    assert np.allclose([p[0, 0, 1], p[-1, -1, 1]], [0.2 * H, 0.8 * H])
    b = ps.add(cols=3, rows=2)
    assert b.name == "Panel 2" and ps.sel == 1 and (b.grid.cols, b.grid.rows) == (3, 2)
    assert np.allclose(b.grid.points[0, 0], a.grid.points[0, 0] + 40)  # +40 px per existing panel
    c = ps.add()
    assert np.allclose(c.grid.points[0, 0], a.grid.points[0, 0] + 80)


def test_add_cascade_clamped_on_screen_and_max():
    ps = make(12, max_panels=12)
    for p in ps.panels:
        pts = p.grid.points
        assert pts.min() >= 0 and pts[..., 0].max() <= W and pts[..., 1].max() <= H
    assert ps.panels[-1].grid.points[..., 0].max() == pytest.approx(W)  # clamped, not off-screen
    with pytest.raises(ValueError, match="12"):
        ps.add()
    assert len(make(6).panels) == 6
    with pytest.raises(ValueError):
        make(6).add()  # default max is 6


def test_unique_names_reuse_smallest_free():
    ps = make(3)
    ps.remove(1)
    assert names(ps) == ["Panel 1", "Panel 3"]
    assert ps.add().name == "Panel 2"
    assert len(set(names(ps))) == 3


def test_remove_selection_rules_and_zero_allowed():
    ps = make(4)
    ps.select(2)
    gone = ps.remove(0)
    assert gone.name == "Panel 1" and ps.sel == 1 and ps.selected.name == "Panel 3"  # selection follows its panel
    ps.remove(1)  # the selected one: next one takes the slot
    assert ps.selected.name == "Panel 4"
    ps.remove()  # default = selected, last in list -> sel clamps
    assert ps.sel == 0 and ps.selected.name == "Panel 2"
    ps.remove()
    assert ps.panels == [] and ps.selected is None  # the model allows 0; the UI keeps at least one
    with pytest.raises(IndexError):
        ps.remove()


def test_duplicate_deep_copy_unique_name_offset():
    ps = make(2)
    src = ps.panels[0]
    src.mode, src.video, src.loop, src.visible = 7, "x/a.mp4", False, False
    src.grid.corner_only = True
    d = ps.duplicate(0)
    assert ps.panels[1] is d and ps.selected is d and len(ps.panels) == 3
    assert d.name != src.name and d.name not in [src.name, "Panel 2"]
    assert (d.mode, d.video, d.loop, d.visible, d.grid.corner_only) == (7, "x/a.mp4", False, False, True)
    assert d.grid.points is not src.grid.points and (d.grid.cols, d.grid.rows) == (5, 4)
    assert np.allclose(d.grid.points, src.grid.points + 40)
    d.grid.points[0, 0] = 0
    assert src.grid.points[0, 0, 0] > 0  # independent
    assert d.clip is None and d.gl is None and d.vsrc is None  # runtime state is not copied
    assert ps.duplicate(0).name != d.name
    with pytest.raises(ValueError):
        make(6).duplicate(0)
    p = pn.PanelSet(W, H)
    p.add().grid.points[:] = (W, H)  # corner case: already at the screen edge, offset clamps to 0
    assert p.duplicate().grid.points.max() <= max(W, H) and p.panels[1].grid.points[..., 0].max() == W


def test_move_up_down_selection_follows():
    ps = make(3)
    ps.select(1)
    assert ps.move(-1) == 0 and names(ps) == ["Panel 2", "Panel 1", "Panel 3"] and ps.sel == 0
    assert ps.move(-1) == 0 and names(ps)[0] == "Panel 2"  # at the top: no-op
    assert ps.move(1, i=2) == 2 and names(ps)[2] == "Panel 3"  # at the bottom: no-op
    ps.select(2)
    assert ps.move(1, i=0) == 1 and names(ps) == ["Panel 1", "Panel 2", "Panel 3"]
    assert ps.selected.name == "Panel 3"  # moving another panel keeps the selection on its panel


def test_select_rename_visibility():
    ps = make(3)
    ps.select(0)
    assert ps.selected.name == "Panel 1"
    for bad in (-1, 3):
        with pytest.raises(IndexError):
            ps.select(bad)
    ps.rename(1, "  문  ")
    assert ps.panels[1].name == "문"
    ps.rename(1, "문")  # same name on itself is fine
    for bad in ("", "   ", "Panel 1"):
        with pytest.raises(ValueError):
            ps.rename(1, bad)
    ps.set_visible(2, False)
    assert not ps.panels[2].visible
    ps.set_visible(2, True)
    assert ps.panels[2].visible


def test_hit_topmost_first_hidden_skipped():
    ps = pn.PanelSet(W, H)
    for x0 in (100, 300):  # two 400x400 quads overlapping in x 300..500
        p = ps.add(cols=2, rows=2)
        p.grid.points = np.array([[[x0, 100], [x0 + 400, 100]], [[x0, 500], [x0 + 400, 500]]], float)
    assert ps.hit(150, 300) == 0 and ps.hit(650, 300) == 1
    assert ps.hit(400, 300) == 1  # overlap: the later panel is on top
    ps.set_visible(1, False)
    assert ps.hit(400, 300) == 0 and ps.hit(650, 300) is None
    ps.set_visible(1, True)
    ps.move(-1, i=1)  # swap the draw order
    assert ps.hit(400, 300) == 1 and ps.panels[1].name == "Panel 1"  # Panel 1 is now on top
    assert ps.hit(5, 5) is None


def test_hit_follows_curved_outline():
    ps = pn.PanelSet(W, H)
    p = ps.add(cols=3, rows=2)
    p.grid.points = np.array([[[100, 100], [300, 40], [500, 100]], [[100, 400], [300, 400], [500, 400]]], float)
    assert ps.hit(300, 80) == 0  # inside the bulge above the straight top edge
    assert ps.hit(300, 30) is None


def test_point_in_polygon():
    sq = np.array([[0, 0], [10, 0], [10, 10], [0, 10]], float)
    assert pn.point_in_polygon(5, 5, sq) and not pn.point_in_polygon(15, 5, sq) and not pn.point_in_polygon(5, -1, sq)


def test_label_and_colors():
    ps = make(2)
    assert ps.panels[0].label() == "정렬 격자"
    ps.panels[0].mode = 7
    assert ps.panels[0].label() == "영상"
    ps.panels[0].video = os.path.join("a", "rain.mp4")
    assert ps.panels[0].label() == "rain.mp4"
    assert pn.panel_color(0, True) != pn.panel_color(1, True) and pn.panel_color(0, True) != pn.panel_color(0, False)
    assert pn.panel_color(0, True) == pn.panel_color(len(pn.PALETTE), True)
    uids = [p.uid for p in ps.panels]
    assert len(set(uids)) == 2
    ps.remove(0)
    assert ps.add().uid not in uids  # a colour is not handed to a new panel while ids are fresh


# ---- save / load ----

def sample():
    ps = make(3)
    ps.panels[0].mode, ps.panels[0].video, ps.panels[0].loop = 7, "C:\\v\\a.mp4", False
    ps.panels[1].visible, ps.panels[1].mode = False, 4
    ps.panels[2].grid.points += 1.25
    ps.select(1)
    return ps


def test_dict_roundtrip():
    ps = sample()
    d = ps.to_dict()
    assert d["schema"] == 4 and d["screen"] == [W, H] and d["saved"] and len(d["panels"]) == 3
    assert set(d["panels"][0]) == {"name", "cols", "rows", "points", "mode", "video", "loop", "visible", "corner_only",
                                   "look", "speed", "start", "playlist", "group"}
    json.dumps(d)
    back = pn.PanelSet.from_dict(json.loads(json.dumps(d)), W, H)
    assert names(back) == names(ps) and back.sel == 1  # 'selected' is persisted
    for a, b in zip(ps.panels, back.panels):
        assert (a.mode, a.video, a.loop, a.visible) == (b.mode, b.video, b.loop, b.visible)
        assert np.allclose(a.grid.points, b.grid.points)


def test_save_load_bak(tmp_path):
    f = str(tmp_path / "sub" / "p.json")
    ps = sample()
    ps.save(f)
    assert not os.path.exists(f + ".bak") and not os.path.exists(f + ".bak1")
    ps.panels[2].grid.points += 5
    ps.save(f)
    old = json.load(open(f + ".bak1"))  # later saves keep numbered generations, .bak is for the session's first overwrite
    assert np.allclose(np.array(old["panels"][2]["points"]), ps.panels[2].grid.points.reshape(-1, 2) - 5)
    back = pn.PanelSet.load(f, W, H)
    assert np.allclose(back.panels[2].grid.points, ps.panels[2].grid.points)
    assert back.max_panels == 6 and pn.PanelSet.load(f, W, H, max_panels=3).max_panels == 3


def _pts(f, k=0):
    return np.array(json.load(open(f))["panels"][k]["points"])


def test_two_saves_keep_the_original_recoverable(tmp_path):
    f = str(tmp_path / "p.json")
    good_ps = sample()
    good_ps.save(f)
    orig = _pts(f, 2)
    ps = make(3)  # a new session that never loaded the good file
    for i in range(1, 6):
        ps.panels[2].grid.points = ps.panels[2].grid.points + i
        ps.save(f)
    assert np.allclose(_pts(f + ".bak", 2), orig)  # .bak = the file as it was before this session's first save
    assert np.allclose(_pts(f + ".bak1", 2), ps.panels[2].grid.points.reshape(-1, 2) - 5)
    assert os.path.exists(f + ".bak3") and not os.path.exists(f + ".bak4")
    assert not np.allclose(_pts(f + ".bak3", 2), _pts(f + ".bak1", 2))


def test_save_unchanged_content_adds_no_numbered_backup(tmp_path):
    f = str(tmp_path / "p.json")
    ps = sample()
    ps.save(f)
    ps.save(f)  # only the 'saved' timestamp differs
    assert not os.path.exists(f + ".bak1")


def test_corner_only_persists(tmp_path):
    ps = sample()
    g = ps.panels[1].grid
    g.toggle_corner()
    d = ps.to_dict()
    assert [p["corner_only"] for p in d["panels"]] == [False, True, False]
    back = pn.PanelSet.from_dict(json.loads(json.dumps(d)), W, H)
    assert [p.grid.corner_only for p in back.panels] == [False, True, False]
    assert np.allclose(back.panels[1].grid.points, g.points)
    del d["panels"][1]["corner_only"]  # older schema-2 files have no field
    assert not pn.PanelSet.from_dict(d, W, H).panels[1].grid.corner_only


def test_v1_file_imported_as_one_panel(tmp_path):
    f = str(tmp_path / "g.json")
    pts = gm.grid_layout(W, H, 4, 3) + 2
    gm.save_points(f, pts, W, H)
    ps = pn.PanelSet.load(f, W, H)
    assert names(ps) == ["Panel 1"] and (ps.panels[0].grid.cols, ps.panels[0].grid.rows) == (4, 3)
    assert np.allclose(ps.panels[0].grid.points, pts) and ps.panels[0].mode == 1 and ps.panels[0].video is None
    with pytest.raises(ValueError, match="screen"):
        pn.PanelSet.load(f, 1920, 1080)


def good():
    return sample().to_dict()


def _mut(fn):
    d = good()
    fn(d)
    return d


REFUSALS = [
    ("screen", _mut(lambda d: d.update(screen=[1920, 1080]))),
    ("schema", _mut(lambda d: d.update(schema=5))),
    ("panels", _mut(lambda d: d.update(panels=[]))),
    ("panels", _mut(lambda d: d.pop("panels"))),
    ("panels", _mut(lambda d: d.update(panels={}))),
    ("최대|max|7", _mut(lambda d: d.update(panels=d["panels"] * 3))),
    ("cols", _mut(lambda d: d["panels"][0].update(cols=1))),
    ("cols", _mut(lambda d: d["panels"][0].update(cols=10))),
    ("rows", _mut(lambda d: d["panels"][0].update(rows="4"))),
    ("cols", _mut(lambda d: d["panels"][0].update(cols=True))),
    ("points", _mut(lambda d: d["panels"][1].update(points=d["panels"][1]["points"][:-1]))),
    ("points", _mut(lambda d: d["panels"][1].update(points=[[1, 2, 3]] * 20))),
    ("points", _mut(lambda d: d["panels"][1].update(points="x"))),
    ("NaN|finite|points", _mut(lambda d: d["panels"][2]["points"].__setitem__(0, [float("nan"), 1.0]))),
    ("NaN|finite|points", _mut(lambda d: d["panels"][2]["points"].__setitem__(0, [float("inf"), 1.0]))),
    ("mode", _mut(lambda d: d["panels"][0].update(mode=0))),
    ("mode", _mut(lambda d: d["panels"][0].update(mode=8))),
    ("mode", _mut(lambda d: d["panels"][0].update(mode="1"))),
    ("name", _mut(lambda d: d["panels"][0].update(name=""))),
    ("name", _mut(lambda d: d["panels"][1].update(name=d["panels"][0]["name"]))),
    ("video", _mut(lambda d: d["panels"][0].update(video=5))),
    ("loop", _mut(lambda d: d["panels"][0].update(loop="yes"))),
    ("visible", _mut(lambda d: d["panels"][0].pop("visible"))),
    ("corner_only", _mut(lambda d: d["panels"][0].update(corner_only="yes"))),
    ("corner_only", _mut(lambda d: d["panels"][0].update(corner_only=1))),
    ("panel", _mut(lambda d: d["panels"].__setitem__(0, 7))),
]


@pytest.mark.parametrize("pat,d", REFUSALS, ids=[f"{i}-{p}" for i, (p, _) in enumerate(REFUSALS)])
def test_from_dict_refusals(pat, d):
    with pytest.raises(ValueError, match=pat):
        pn.PanelSet.from_dict(d, W, H)


def test_load_refusals_files(tmp_path):
    f = tmp_path / "x.json"
    with pytest.raises(ValueError, match="not found"):
        pn.PanelSet.load(str(f), W, H)
    for text in ("{bad", "[]", "5", ""):
        f.write_text(text)
        with pytest.raises(ValueError):
            pn.PanelSet.load(str(f), W, H)
    f.write_text(json.dumps({"cols": 5, "rows": 4, "screen": [W, H], "points": [[1, 2]]}))  # v1, wrong count
    with pytest.raises(ValueError, match="points"):
        pn.PanelSet.load(str(f), W, H)
    v1 = {"cols": 2, "rows": 2, "screen": [W, H], "points": [[0, 0], [1, 0], [0, 1], [float("nan"), 1]]}
    f.write_text(json.dumps(v1))
    with pytest.raises(ValueError):
        pn.PanelSet.load(str(f), W, H)


def test_missing_video_is_not_a_refusal(tmp_path):
    d = good()
    d["panels"][0]["video"] = str(tmp_path / "gone.mp4")
    ps = pn.PanelSet.from_dict(d, W, H)
    assert ps.panels[0].video == d["panels"][0]["video"] and ps.panels[0].clip is None


def test_replace_returns_old_panels():
    ps = sample()
    old = list(ps.panels)
    new = make(1)
    assert ps.replace(new) == old and names(ps) == ["Panel 1"] and ps.sel == 0


def test_replace_never_hands_out_an_old_uid_again():
    ps = sample()
    top = max(p.uid for p in ps.panels)
    ps.replace(make(1))
    ps.add()
    assert ps.selected.uid > top


def test_import_has_no_gui_modules():
    code = ("import sys; sys.path.insert(0, %r); import panels; "
            "print([m for m in ('tkinter', 'glfw', 'moderngl', 'cv2') if m in sys.modules])" % TOOLS)
    out = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "[]"


# ---- headless GL: two panels, two videos ----

@pytest.fixture(scope="module")
def glctx():
    mgl = pytest.importorskip("moderngl")
    try:
        c = mgl.create_standalone_context(backend="egl")
    except Exception as e:
        pytest.skip(f"no standalone GL context: {e!r}")
    yield c
    c.release()


def solid_clip(rgb):
    return gm.Clip("s.mp4", 1, 1.0, 4, 4, frames=[np.full((4, 4, 3), rgb, np.uint8)])


def gl_panel(ps, quad, rgb):
    x0, y0, x1, y1 = quad
    p = ps.add(cols=2, rows=2)
    p.grid.points = np.array([[[x0, y0], [x1, y0]], [[x0, y1], [x1, y1]]], float)
    p.mode, p.clip = 7, solid_clip(rgb)
    p.vsrc = gm.VideoSource(1, 1.0)
    p.vsrc.play(0.0)
    p.vnew = True
    return p


def render(ctx, ps, w, h):
    prog = ctx.program(vertex_shader=gm.VERT, fragment_shader=gm.FRAG)
    ovl = ctx.program(vertex_shader=gm.OVL_VERT, fragment_shader=gm.OVL_FRAG)
    fbo = ctx.simple_framebuffer((w, h))
    fbo.use()
    fbo.clear(0.0, 0.0, 0.0)
    for p in ps.panels:
        if p.visible:
            gm.ensure_gl(ctx, prog, ovl, p, w, h)
            gm.sync_video(ctx, p, 0.0)
            gm.draw_panel(ctx, prog, p, 0.0, w / h)
    img = np.frombuffer(fbo.read(components=3), np.uint8).reshape(h, w, 3)[::-1]
    for p in list(ps.panels):
        gm.release_panel(p)
    fbo.release()
    prog.release()
    ovl.release()
    return lambda x, y: tuple(int(v) for v in img[y, x])


@pytest.mark.gl
def test_two_panels_each_own_video_and_black_elsewhere(glctx):
    w, h = 128, 96
    ps = pn.PanelSet(w, h)
    gl_panel(ps, (10, 10, 50, 50), (255, 0, 0))
    gl_panel(ps, (78, 46, 118, 86), (0, 0, 255))
    px = render(glctx, ps, w, h)
    assert px(30, 30) == (255, 0, 0) and px(98, 66) == (0, 0, 255)
    for x, y in ((64, 48), (2, 2), (125, 93), (98, 20), (30, 80), (60, 30)):
        assert px(x, y) == (0, 0, 0)


@pytest.mark.gl
def test_overlap_later_panel_wins_and_hidden_skipped(glctx):
    w, h = 128, 96
    ps = pn.PanelSet(w, h)
    gl_panel(ps, (10, 10, 70, 70), (255, 0, 0))
    gl_panel(ps, (40, 30, 100, 90), (0, 0, 255))
    px = render(glctx, ps, w, h)
    assert px(20, 20) == (255, 0, 0) and px(90, 80) == (0, 0, 255)
    assert px(55, 50) == (0, 0, 255)  # overlap: opaque, later panel on top, no blending
    ps = pn.PanelSet(w, h)
    gl_panel(ps, (10, 10, 70, 70), (255, 0, 0))
    gl_panel(ps, (40, 30, 100, 90), (0, 0, 255))
    ps.move(-1)  # red now drawn last
    px = render(glctx, ps, w, h)
    assert px(55, 50) == (255, 0, 0)
    ps = pn.PanelSet(w, h)
    gl_panel(ps, (10, 10, 70, 70), (255, 0, 0))
    gl_panel(ps, (40, 30, 100, 90), (0, 0, 255))
    ps.set_visible(1, False)
    px = render(glctx, ps, w, h)
    assert px(55, 50) == (255, 0, 0) and px(90, 80) == (0, 0, 0)
    assert ps.panels[1].tex is None  # hidden: nothing decoded or uploaded


@pytest.mark.gl
def test_effect_mode_panel_and_video_panel_side_by_side(glctx):
    w, h = 128, 96
    ps = pn.PanelSet(w, h)
    white = ps.add(cols=2, rows=2)
    white.grid.points = np.array([[[10, 10], [50, 10]], [[10, 50], [50, 50]]], float)
    white.mode = 2
    gl_panel(ps, (78, 46, 118, 86), (0, 255, 0))
    px = render(glctx, ps, w, h)
    assert px(30, 30) == (255, 255, 255) and px(98, 66) == (0, 255, 0) and px(64, 48) == (0, 0, 0)


# ---- tkinter control panel under a virtual display ----

def _ui_driver():
    """Runs inside `xvfb-run python tests/test_panels.py --ui`. Prints what it saw; exceptions exit non-zero."""
    import tempfile
    import tkinter as tk
    from tkinter import filedialog, ttk

    import ui_theme

    ps = pn.PanelSet(W, H)
    for _ in range(3):
        ps.add()
    tmp = tempfile.mkdtemp()
    os.environ["GRID_MAP_HOME"] = tmp  # never touch the real autosave/settings
    import settings as cfg
    cfg.save_settings(tmp, {**cfg.load_settings(tmp), "first_run_done": True})  # no first-run help overlay over the canvas
    args = gm.parse_args(["--file", os.path.join(tmp, "p.json"), "--panel-width", "640", "--home", tmp])
    st = {"overlay": True, "black": True, "dirty": True, "quit": False}
    root, redraw = gm.make_panel(ps, st, args, W, H)
    G = ui_theme.G
    ctx_view = lambda: st["ctx"].view
    log = print
    errs = []
    root.report_callback_exception = lambda *a: errs.append(a)  # tkinter would only print a handler crash

    def pump():
        for _ in range(3):
            root.update()
            if st["dirty"]:
                redraw()
                st["dirty"] = False

    def walk(w):
        for c in w.winfo_children():
            yield c
            yield from walk(c)

    def text(w):
        tv = str(w.cget("textvariable")) if "textvariable" in w.keys() else ""
        return root.getvar(tv) if tv else w.cget("text")

    def widget(name):
        return next(w for w in walk(root) if str(w).endswith("." + name))

    def press(name):
        widget(name).invoke()
        pump()

    def status():
        return text(widget("status"))

    def saw(msg):
        log(f"[ui] {msg}")

    def rows():
        return [tree.item(i, "values") for i in tree.get_children()]

    def pick_row(i):
        tree.selection_set(str(i))
        tree.event_generate("<<TreeviewSelect>>")
        pump()

    pump()
    tree, cv = widget("list"), widget("canvas")
    assert len(tree.get_children()) == 3 and len(cv.find_all()) > 0
    saw(f"start: list={rows()} canvas items={len(cv.find_all())}")

    press("add")
    assert len(ps.panels) == 4 and ps.sel == 3 and len(rows()) == 4
    press("duplicate")
    assert len(ps.panels) == 5 and ps.sel == 4
    press("delete")
    assert len(ps.panels) == 4
    n = names(ps)
    press("up")
    assert names(ps)[2] == n[3]
    press("down")
    assert names(ps) == n
    for _ in range(3):
        press("add")  # 4 -> max 6: the 7th add is refused with a message
    press("add")
    assert len(ps.panels) == 6 and "최대" in status()
    saw(f"add x4 + dup/del/up/down ok; at max: status={status()!r}")
    while len(ps.panels) > 3:
        press("delete")
    assert len(rows()) == 3

    pick_row(0)
    assert ps.sel == 0
    ps.panels[0].mode = 3
    pick_row(1)
    assert ps.sel == 1
    saw("list selection changes the selected panel")

    widget("rename").delete(0, "end")
    widget("rename").insert(0, "문")
    press("rename_btn")
    assert ps.panels[1].name == "문" and rows()[1][1] == "문"
    widget("rename").delete(0, "end")
    widget("rename").insert(0, ps.panels[0].name)
    press("rename_btn")
    assert ps.panels[1].name == "문" and status()  # duplicate refused, message shown
    saw(f"rename ok; duplicate rename refused: {status()!r}")

    press("visible")
    assert not ps.panels[1].visible and rows()[1][0] == G["hidden"]
    press("visible")
    assert ps.panels[1].visible and rows()[1][0] == G["visible"]
    for name, m in (("mode3", 3), ("mode4", 4), ("mode2", 2), ("mode1", 1)):
        press(name)
        assert ps.panels[1].mode == m
    assert ps.panels[0].mode == 3 and ps.panels[2].mode == 1  # only the selected panel changes
    press("mode7")
    assert ps.panels[1].mode == 1 and status()
    saw(f"mode buttons act on the selected panel only; 7 without a file refused: {status()!r}")

    g = ps.panels[1].grid
    g.sel = 6
    before = g.points[1, 1].copy()
    other = ps.panels[0].grid.points.copy()
    press("nudge_right")
    press("nudge_down")
    assert np.allclose(g.points[1, 1], before + (1, 1)) and np.allclose(ps.panels[0].grid.points, other)
    press("pts_corner")
    assert g.corner_only
    press("pts_all")
    saw("nudge buttons move only the selected panel's point")

    # canvas: press/motion/release drag the selected panel's point (through the View)
    s = ctx_view().scale
    ox, oy = ctx_view().ox, ctx_view().oy
    px, py = g.points[0, 0] * s + (ox, oy)
    cv.focus_force()
    cv.event_generate("<ButtonPress-1>", x=int(px) + 2, y=int(py) + 2)
    cv.event_generate("<B1-Motion>", x=int(px) + 22, y=int(py) + 12, state=0x100)
    cv.event_generate("<ButtonRelease-1>", x=int(px) + 22, y=int(py) + 12)
    pump()
    saw(f"drag moved corner point to {tuple(round(float(v), 1) for v in g.points[0, 0])}")
    assert abs(g.points[0, 0, 0] - (px - ox) / s) > 10
    # click inside another panel (away from selected points) selects it, top-most first
    tgt = ps.panels[2].grid.points[1, 1] * s + (ox, oy) + (30, 30)
    ps.set_visible(1, False)
    cv.event_generate("<ButtonPress-1>", x=int(tgt[0]), y=int(tgt[1]))
    cv.event_generate("<ButtonRelease-1>", x=int(tgt[0]), y=int(tgt[1]))
    pump()
    assert ps.sel == 2, ps.sel
    saw("click inside another panel's outline selected it")
    ps.set_visible(1, True)
    # keyboard
    sel = ps.selected.grid
    sel.sel = 6
    b = sel.points[1, 1].copy()
    cv.focus_force()
    cv.event_generate("<Right>")
    pump()
    assert np.allclose(sel.points[1, 1], b + (1, 0)), sel.points[1, 1] - b
    cv.event_generate("<Tab>")
    pump()
    assert sel.sel == 7
    saw("keyboard arrows/Tab act on the selected panel")

    # typing widgets: q / Escape must not quit, arrows must not nudge a point
    typing = [widget(n) for n in ("rename", "x", "y", "start", "sp_brightness")] + [tree]
    for w in typing:
        w.focus_force()
        root.update()
        snap = [q.grid.points.copy() for q in ps.panels]
        for key in ("q", "Escape", "Left", "Up"):
            w.event_generate(f"<{key}>")
            root.update()
        assert not st["quit"], w
        assert all(np.allclose(a, q.grid.points) for a, q in zip(snap, ps.panels)), w
    saw("q/Escape in entries and list do not quit; arrows do not nudge")
    cv.focus_force()
    root.update()
    for key in ("q", "Escape"):
        cv.event_generate(f"<{key}>")
        root.update()
    assert not st["quit"]  # v2: Esc and q no longer quit, not even on the canvas
    cv.event_generate("<Control-q>")
    root.update()
    assert st["quit"]  # Ctrl+Q does
    st["quit"] = False

    # leaving the rename entry returns the keyboard to the canvas
    widget("rename").focus_force()
    root.update()
    press("rename_btn")
    assert root.focus_lastfor() is cv
    widget("rename").focus_force()
    root.update()
    widget("rename").event_generate("<Return>")
    root.update()
    assert root.focus_lastfor() is cv
    saw("rename returns focus to the canvas")

    # save / load (the open button asks for a file: patched to return args.file)
    real_ask = filedialog.askopenfilename
    filedialog.askopenfilename = lambda **kw: args.file
    ps.select(0)
    pump()
    press("save")
    assert os.path.exists(args.file)
    ref = ps.panels[0].grid.points.copy()
    ps.panels[0].grid.points += 30
    press("open")
    assert np.allclose(ps.panels[0].grid.points, ref) and "불러옴" in status()
    open(args.file, "w").write("{bad")
    press("open")
    assert "거부" in status() and np.allclose(ps.panels[0].grid.points, ref)
    saw(f"save/load ok; corrupt file refused: {status()!r}")

    # file chooser (monkeypatched) with a synthetic clip and with a missing file
    clip = gm.Clip("fake.mp4", 3, 10.0, 4, 2, frames=[np.zeros((2, 4, 3), np.uint8)] * 3)
    real_load = panel_ui.load_media
    panel_ui.load_media = lambda path, **kw: clip
    filedialog.askopenfilename = lambda **kw: os.path.join(tmp, "fake.mp4")
    press("file")
    p0 = ps.panels[0]
    assert p0.mode == 7 and p0.clip is clip and p0.vsrc.playing and p0.video.endswith("fake.mp4")
    assert ps.panels[1].clip is None and "fake.mp4" in rows()[0][2]
    press("play")
    assert not p0.vsrc.playing
    press("play")
    assert p0.vsrc.playing
    press("restart")
    press("loop")
    assert p0.loop is False and p0.vsrc.loop is False
    press("loop")
    saw(f"file chooser -> panel 0 plays fake.mp4; list shows {rows()[0]!r}")

    calls = []

    def spy(path, **kw):
        calls.append((path, p0.clip))
        if path.endswith("bad.mp4"):
            raise gm.VideoError("bad file")
        return clip
    panel_ui.load_media = spy
    filedialog.askopenfilename = lambda **kw: os.path.join(tmp, "bad.mp4")
    ps.select(0)
    pump()
    press("file")
    assert calls[0][1] is None, "old clip must be released before the new one is decoded"
    assert p0.clip is clip and p0.mode == 7 and p0.video.endswith("fake.mp4") and "bad file" in status()
    saw("attach frees the old clip first and restores it when the new file fails")

    def boom(path, **kw):
        raise gm.VideoError("파일을 찾을 수 없음: " + path)
    panel_ui.load_media = boom
    ps.select(1)
    pump()
    press("file")
    assert ps.panels[1].clip is None and ps.panels[1].mode == 1 and "찾을 수 없음" in status()
    panel_ui.load_media, filedialog.askopenfilename = real_load, lambda **kw: args.file
    ps.panels[0].video = os.path.join(tmp, "gone.mp4")  # a saved path that no longer exists
    ps.save(args.file)
    press("open")
    assert ps.panels[0].video.endswith("gone.mp4") and ps.panels[0].clip is None and "gone.mp4" in status()
    saw(f"missing video on load keeps the path and warns: {status()!r}")
    filedialog.askopenfilename = real_ask

    press("reset")
    # delete down to one panel: the last one is kept
    while len(ps.panels) > 1:
        press("delete")
    press("delete")
    assert len(ps.panels) == 1 and status()
    saw("the last panel cannot be deleted")
    assert not errs, errs
    root.destroy()
    log("[ui] done, no exceptions")


def test_restore_into_corner_mode_drops_inner_points_from_the_selection():
    ps = pn.PanelSet(W, H)
    ps.add()
    g = ps.panels[0].grid
    g.toggle_corner()
    snap = ps.snapshot()
    g.toggle_corner()
    g.sel = 6
    ps.restore(snap)
    assert g.corner_only and g.sel in g.corners() and set(g.selset) <= set(g.corners())
    g.select_step(1)


def test_control_panel_under_xvfb():
    xvfb = shutil.which("xvfb-run")
    if not xvfb:
        pytest.skip("xvfb-run not installed")
    pytest.importorskip("tkinter")
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}  # never the real display
    r = subprocess.run([xvfb, "-a", sys.executable, "-B", os.path.abspath(__file__), "--ui"],
                       capture_output=True, text=True, env=env, timeout=120)
    assert r.returncode == 0 and "done, no exceptions" in r.stdout, r.stdout + r.stderr


def test_grid_map_as_script_shares_one_module(tmp_path):
    """python tools/grid_map.py: there is a single definition of Grid (geom), and the script file runs once."""
    fake = tmp_path / "fake"
    fake.mkdir()
    (fake / "glfw.py").write_text(
        "import sys\n"
        "def init():\n"
        "    m, p, g = sys.modules['__main__'], sys.modules['panels'], sys.modules['geom']\n"
        "    assert 'grid_map' not in sys.modules, 'grid_map imported a second time'\n"
        "    assert p.Grid is g.Grid is m.Grid\n"
        "    print('SHARED-OK')\n"
        "    return False\n")
    (fake / "moderngl.py").write_text("")  # main() imports it before init(); the real one may be absent
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
    env["PYTHONPATH"] = str(fake)
    r = subprocess.run([sys.executable, "-B", os.path.join(TOOLS, "grid_map.py")], capture_output=True, text=True,
                       env=env, timeout=60)
    assert "SHARED-OK" in r.stdout and "glfw init failed" in r.stderr, r.stdout + r.stderr


if __name__ == "__main__":
    if "--ui" in sys.argv:
        _ui_driver()


# ---- schema 3 / Look / snapshot (WP2) ----

def test_default_look_and_fields():
    p = make(1).panels[0]
    assert p.look == pn.Look() and (p.speed, p.start, p.playlist, p.needs_attach) == (1.0, 0.0, [], False)
    assert p.look.to_dict() == {"brightness": 1.0, "contrast": 1.0, "gamma": 1.0, "opacity": 1.0, "tint": "#ffffff",
                                "flip_h": False, "flip_v": False, "rotate": 0, "fit": "stretch", "feather": 0.0,
                                "inset": [0.0, 0.0, 0.0, 0.0]}
    assert make(1).glob == {"out_xform": "none", "master": 1.0}


def test_schema3_roundtrip_of_all_new_fields(tmp_path):
    ps = sample()
    p = ps.panels[1]
    p.look = pn.Look(0.5, 1.5, 2.0, 0.25, "#a1b2c3", True, True, 270, "cover", 0.1, [0.1, 0.2, 0.3, 0.4])
    p.speed, p.start, p.playlist = 2.5, 3.0, ["a.mp4", "b.mp4"]
    ps.glob = {"out_xform": "rot180", "master": 0.5}
    f = str(tmp_path / "p.json")
    ps.save(f)
    assert json.load(open(f))["schema"] == 4
    back = pn.PanelSet.load(f, W, H)
    assert back.snapshot() == {**ps.snapshot(), "panels": [{**a, "uid": b.uid} for a, b in zip(ps.snapshot()["panels"], back.panels)]}
    q = back.panels[1]
    assert q.look == p.look and (q.speed, q.start, q.playlist) == (2.5, 3.0, ["a.mp4", "b.mp4"]) and back.glob == ps.glob


def test_schema2_and_v1_load_with_defaults():
    d = good()
    for k in ("global", "selected"):
        del d[k]
    d["schema"] = 2
    for r in d["panels"]:
        for k in ("look", "speed", "start", "playlist"):
            del r[k]
    ps = pn.PanelSet.from_dict(d, W, H)
    assert ps.sel == 0 and ps.glob == {"out_xform": "none", "master": 1.0}
    assert all(p.look == pn.Look() and p.speed == 1.0 and p.playlist == [] for p in ps.panels)


def test_out_of_range_numbers_are_clamped():
    d = good()
    d["panels"][0]["look"] = {"brightness": 9, "contrast": -1, "gamma": 0.01, "opacity": 3, "feather": 1,
                              "inset": [-1, 0.5, 0.2, 9]}
    d["panels"][0].update(speed=100, start=-4)
    d["global"] = {"out_xform": "flip_v", "master": 7}
    d["selected"] = 99
    ps = pn.PanelSet.from_dict(d, W, H)
    lk = ps.panels[0].look
    assert (lk.brightness, lk.contrast, lk.gamma, lk.opacity, lk.feather) == (2, 0, 0.4, 1, 0.25)
    assert lk.inset == [0, 0.45, 0.2, 0.45] and (ps.panels[0].speed, ps.panels[0].start) == (4, 0)
    assert ps.glob == {"out_xform": "flip_v", "master": 1.0} and ps.sel == 2


def test_unknown_keys_ignored():
    d = good()
    d["future"] = 1
    d["global"]["x"] = 1
    d["panels"][0]["look"]["sparkle"] = 1
    d["panels"][0]["zzz"] = [1]
    assert len(pn.PanelSet.from_dict(d, W, H).panels) == 3


def _look(**kw):
    return _mut(lambda d: d["panels"][0]["look"].update(kw))


@pytest.mark.parametrize("pat,d", [
    ("flip_h", _look(flip_h=1)), ("flip_v", _look(flip_v="no")), ("brightness", _look(brightness="1")),
    ("opacity", _look(opacity=True)), ("gamma", _look(gamma=None)), ("brightness", _look(brightness=float("nan"))),
    ("tint", _look(tint="red")), ("tint", _look(tint="#fff")), ("tint", _look(tint=5)),
    ("fit", _look(fit="zoom")), ("fit", _look(fit=1)), ("rotate", _look(rotate=45)), ("rotate", _look(rotate="90")),
    ("rotate", _look(rotate=True)), ("inset", _look(inset=[0, 0, 0])), ("inset", _look(inset="abc")),
    ("inset", _look(inset=[0, 0, 0, "x"])), ("look", _mut(lambda d: d["panels"][0].update(look=[]))),
    ("speed", _mut(lambda d: d["panels"][0].update(speed="2"))), ("start", _mut(lambda d: d["panels"][0].update(start=None))),
    ("playlist", _mut(lambda d: d["panels"][0].update(playlist="a"))), ("playlist", _mut(lambda d: d["panels"][0].update(playlist=[1]))),
    ("out_xform", _mut(lambda d: d["global"].update(out_xform="spin"))), ("master", _mut(lambda d: d["global"].update(master="1"))),
    ("global", _mut(lambda d: d.update({"global": 3}))), ("selected", _mut(lambda d: d.update(selected="1"))),
    ("newer version", _mut(lambda d: d.update(schema=5))), ("newer version", _mut(lambda d: d.update(schema=99))),
    ("unknown schema", _mut(lambda d: d.update(schema=1))), ("unknown schema", _mut(lambda d: d.update(schema="3"))),
])
def test_schema3_refusals(pat, d):
    with pytest.raises(ValueError, match=pat):
        pn.PanelSet.from_dict(d, W, H)


def _edit(ps):
    ps.panels[0].grid.points = ps.panels[0].grid.points + 9
    ps.panels[1].look.brightness = 0.3
    ps.panels[1].name = "Renamed"


def test_snapshot_is_plain_and_has_uids():
    ps = sample()
    s = ps.snapshot()
    assert json.loads(json.dumps(s)) == s and "saved" not in s and s["selected"] == 1
    assert [p["uid"] for p in s["panels"]] == [p.uid for p in ps.panels]
    assert s == ps.snapshot()  # no timestamp, so equal states compare equal


def test_restore_keeps_object_identity_by_uid():
    ps = sample()
    snap = ps.snapshot()
    objs, grids = list(ps.panels), [p.grid for p in ps.panels]
    _edit(ps)
    ps.glob["master"] = 0.2
    ps.select(2)
    assert ps.restore(snap) == []
    assert ps.snapshot() == snap
    assert all(a is b for a, b in zip(ps.panels, objs)) and all(p.grid is g for p, g in zip(ps.panels, grids))
    assert not any(p.needs_attach for p in ps.panels)


def test_restore_order_and_video_change_sets_needs_attach():
    ps = sample()
    snap = ps.snapshot()
    a, b, c = ps.panels
    ps.move(1, 0)  # reorder
    b.video = "x.mp4"
    c.video = None
    ps.restore(snap)
    assert ps.panels == [a, b, c] and b.video is None and b.needs_attach and not a.needs_attach


def test_undo_of_delete_recreates_panel_with_needs_attach():
    ps = sample()
    ps.panels[1].video = "v.mp4"
    snap = ps.snapshot()
    gone = ps.remove(1)
    assert len(ps.panels) == 2
    assert ps.restore(snap) == []
    q = ps.panels[1]
    assert q is not gone and q.uid == gone.uid and q.needs_attach and q.video == "v.mp4" and ps.snapshot() == snap
    # redo of the delete drops it again and hands it back for release
    snap2 = make(3).snapshot()
    ps2 = sample()
    dropped = ps2.restore({**snap2, "panels": snap2["panels"][:2]})
    assert len(ps2.panels) == 2 and len(dropped) == 1
    n = ps.add() if len(ps.panels) < ps.max_panels else None
    assert n is None or n.uid not in {p.uid for p in ps.panels[:-1]}  # uid counter moved past restored uids


def test_restore_refuses_bad_snapshot_without_changing_anything():
    ps = sample()
    before = ps.snapshot()
    with pytest.raises(ValueError):
        ps.restore({**before, "screen": [1, 1]})
    assert ps.snapshot() == before


def test_duplicate_copies_look_speed_start_playlist():
    ps = make(1)
    src = ps.panels[0]
    src.look.brightness, src.speed, src.start, src.playlist = 1.4, 2.0, 3.5, ["a.mp4", "b.mp4"]
    d = ps.duplicate(0)
    assert (d.look.brightness, d.speed, d.start, d.playlist) == (1.4, 2.0, 3.5, ["a.mp4", "b.mp4"])
    assert d.look is not src.look and d.playlist is not src.playlist


def test_start_is_capped_at_a_day():
    d = make(1).to_dict()
    d["panels"][0]["start"] = 1e300
    assert pn.PanelSet.from_dict(d, 1280, 720).panels[0].start == 86400


def test_korean_names_roundtrip_utf8_and_save_refuses_nan(tmp_path):
    f = str(tmp_path / "p.json")
    ps = make(1)
    ps.rename(0, "Panel 1 사본")
    ps.save(f)
    assert "사본" in open(f, encoding="utf-8").read()  # written as real UTF-8, not \u escapes or cp949
    assert pn.PanelSet.load(f, 1280, 720).panels[0].name == "Panel 1 사본"
    good = open(f, "rb").read()
    ps.panels[0].grid.points[0, 0, 0] = float("nan")
    with pytest.raises(ValueError):
        ps.save(f)
    assert open(f, "rb").read() == good and not [n for n in os.listdir(tmp_path) if n.endswith(".tmp")]


def test_no_text_open_without_encoding_in_tools():
    import ast
    import glob
    bad = []
    for path in glob.glob(os.path.join(TOOLS, "*.py")):
        for n in ast.walk(ast.parse(open(path, encoding="utf-8").read())):
            if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) in ("open", "fdopen") \
                    and not any(k.arg == "encoding" for k in n.keywords):
                mode = n.args[1] if len(n.args) > 1 else next((k.value for k in n.keywords if k.arg == "mode"), None)
                if not (isinstance(mode, ast.Constant) and "b" in mode.value) and not (  # binary needs none
                        isinstance(n.func, ast.Attribute) and n.func.attr == "open" and n.func.value.id != "os"):
                    bad.append(f"{os.path.basename(path)}:{n.lineno}")
    assert not bad, bad


# ---- groups (sources/groups plan, task 2) ----

def grouped(n=3, mode="span"):
    ps = pn.PanelSet(W, H)
    for _ in range(n):
        ps.add()
    gid = ps.make_group([0, 1], mode)
    return ps, gid


def test_make_group_adopts_first_and_becomes_contiguous():
    ps = pn.PanelSet(W, H)
    a, b, c, d = (ps.add() for _ in range(4))
    b.mode, b.video, b.loop, b.speed, b.start = 7, "v.mp4", False, 2.0, 1.5
    b.look = pn.Look(rotate=90, flip_h=True, fit="cover", brightness=0.5)
    gid = ps.make_group([1, 3])
    assert ps.panels == [a, b, d, c] and ps.sel == 1
    assert ps.groups == {gid: {"name": "묶음 A", "mode": "span"}} and ps.members(gid) == [b, d]
    assert (d.mode, d.video, d.loop, d.speed, d.start) == (7, "v.mp4", False, 2.0, 1.5)
    assert (d.look.rotate, d.look.flip_h, d.look.fit, d.look.brightness) == (90, True, "cover", 1.0)
    assert d.media is b.media and a.media is not b.media and a.group is None
    gid2 = ps.make_group([0, 3], "clone")  # a + c
    assert ps.panels == [a, c, b, d] and ps.groups[gid2] == {"name": "묶음 B", "mode": "clone"}


def test_make_group_from_grouped_panels_keeps_every_group_whole():
    ps = pn.PanelSet(W, H)
    a, b, c, d = (ps.add() for _ in range(4))
    g1 = ps.make_group([0, 1, 2])
    g2 = ps.make_group([1, 3])  # b leaves g1; the new block may not split g1 (a, c)
    assert ps.members(g1) == [a, c] and ps.members(g2) == [b, d] and ps.panels == [b, d, a, c]
    g3 = ps.make_group([0, 3])  # b + c: g1 and g2 drop to one member and dissolve
    assert list(ps.groups) == [g3] and a.group is None and d.group is None
    assert a.media is not c.media and d.media is not b.media
    assert d.needs_attach and a.needs_attach  # whoever stayed behind decodes for itself again


@pytest.mark.parametrize("idx,mode", [([0], "span"), ([], "span"), ([1, 1], "span"), ([0, 9], "span"), ([0, 1], "tile")])
def test_make_group_refusals_are_korean_and_change_nothing(idx, mode):
    ps = pn.PanelSet(W, H)
    ps.add(), ps.add()
    snap = ps.snapshot()
    with pytest.raises(ValueError, match="[가-힣]"):
        ps.make_group(idx, mode)
    assert ps.snapshot() == snap


def test_share_mode_change_and_ungroup():
    ps, gid = grouped()
    a, b, c = ps.panels
    b.speed, b.look.rotate = 3.0, 180
    ps.share(b)
    assert a.speed == 3.0 and a.look.rotate == 180 and c.speed == 1.0
    ps.set_group_mode(gid, "clone")
    b.look.rotate, b.speed = 90, 0.5
    ps.share(b)
    assert a.speed == 0.5 and a.look.rotate == 180  # clone: turning is per panel
    ps.set_group_mode(gid, "span")  # b is selected or not: one member's turn wins for both
    assert a.look.rotate == b.look.rotate
    with pytest.raises(ValueError):
        ps.set_group_mode(gid, "x")
    ps.ungroup(gid)
    assert not ps.groups and a.group is None and b.group is None
    assert not a.needs_attach and b.needs_attach  # b must get a decoder of its own


def test_remove_dissolves_and_duplicate_joins():
    ps, gid = grouped()
    a, b, c = ps.panels
    ps.select(0)
    d = ps.duplicate()
    assert d.group == gid and d.media is a.media and ps.panels == [a, d, b, c]
    ps.remove(1)
    assert ps.members(gid) == [a, b]
    ps.remove(0)
    assert b.group is None and not ps.groups


def test_move_keeps_groups_contiguous():
    ps, gid = grouped(4)
    a, b, c, d = ps.panels
    assert ps.move(-1, 0) == 0 and ps.move(1, 1) == 1 and ps.panels == [a, b, c, d]  # refused at the group edge
    assert ps.move(1, 0) == 1 and ps.panels == [b, a, c, d]
    assert ps.move(-1, 2) == 0 and ps.panels == [c, b, a, d]  # a single panel jumps over the whole group
    assert ps.move_group(gid, 1) == 2 and ps.panels == [c, d, b, a]
    assert ps.move_group(gid, 1) == 2 and ps.panels == [c, d, b, a]
    g2 = ps.make_group([0, 1])
    assert ps.move_group(g2, 1) == 2 and ps.panels == [b, a, c, d]  # group past group


def test_span_box_covers_every_member_hidden_too():
    ps, gid = grouped()
    a, b, _ = ps.panels
    a.grid.points = np.array([[[10, 20], [50, 20]], [[10, 60], [50, 60]]], float)
    a.grid.cols = a.grid.rows = b.grid.cols = b.grid.rows = 2
    b.grid.points = a.grid.points + (100, 30)
    b.visible = False
    assert ps.span_box(gid) == pytest.approx((10, 20, 150, 90))


def test_groups_save_load_snapshot_restore_and_replace(tmp_path):
    ps, gid = grouped()
    f = str(tmp_path / "g.json")
    ps.save(f)
    d = json.load(open(f, encoding="utf-8"))
    assert d["schema"] == 4 and d["groups"] == [{"id": gid, "name": "묶음 A", "mode": "span"}]
    assert [p["group"] for p in d["panels"]] == [gid, gid, None]
    got = pn.PanelSet.load(f, W, H)
    assert got.groups == ps.groups and got.members(gid) == got.panels[:2]
    assert got.make_group([0, 2]) != gid  # the id counter goes on
    other = pn.PanelSet(W, H)
    other.replace(pn.PanelSet.load(f, W, H))
    assert other.groups == ps.groups and other.make_group([1, 2]) > gid

    snap = ps.snapshot()
    ps.ungroup(gid)
    plain = ps.snapshot()
    for p in ps.panels:
        p.needs_attach = False
    ps.restore(snap)
    assert ps.snapshot() == snap and [p.needs_attach for p in ps.panels] == [True, True, False]
    for p in ps.panels:
        p.needs_attach = False
    ps.restore(plain)
    assert ps.snapshot() == plain and not ps.groups and [p.needs_attach for p in ps.panels] == [True, True, False]
    assert ps.make_group([0, 1]) > gid  # never reuse an id after undo


def test_schema3_file_loads_without_groups():
    ps = pn.PanelSet(W, H)
    ps.add()
    d = ps.to_dict()
    d["schema"] = 3
    del d["groups"], d["panels"][0]["group"]
    got = pn.PanelSet.from_dict(d, W, H)
    assert got.groups == {} and got.panels[0].group is None


def _grp(fn):
    d = grouped()[0].to_dict()
    fn(d)
    return d


@pytest.mark.parametrize("d", [
    _grp(lambda d: d.update(groups={})), _grp(lambda d: d.update(groups=[])), _grp(lambda d: d["groups"].append(3)),
    _grp(lambda d: d["groups"][0].update(id="0")), _grp(lambda d: d["groups"][0].update(mode="tile")),
    _grp(lambda d: d["groups"][0].update(name="")), _grp(lambda d: d["groups"].append(dict(d["groups"][0]))),
    _grp(lambda d: d["panels"][0].update(group=7)), _grp(lambda d: d["panels"][0].update(group=True)),
    _grp(lambda d: d["panels"][0].update(group=None)),  # one member left
    _grp(lambda d: d["panels"].insert(1, d["panels"].pop(2))),  # members apart
    _grp(lambda d: d["groups"][0].pop("mode")),
])
def test_bad_group_references_are_refused(d):
    with pytest.raises(ValueError, match="group"):
        pn.PanelSet.from_dict(d, W, H)


def test_media_holder_closes_with_the_last_user_only():
    class R:
        def __init__(self):
            self.n = 0

        def release(self):
            self.n += 1

    ps, gid = grouped()
    a, b, _ = ps.panels
    cap, tex = R(), R()
    a.clip, a.tex = gm.Clip("a.mp4", 1, 1.0, 1, 1, cap=cap, cv2=None), tex
    assert b.clip is a.clip and b.tex is tex
    gm.release_panel(ps.remove(0))
    assert cap.n == 0 and tex.n == 0 and b.clip is not None
    gm.release_panel(ps.remove(0))
    assert cap.n == 1 and tex.n == 1


def test_span_box_re_evaluates_only_moved_panels(monkeypatch):
    ps, gid = grouped()
    a, b, _ = ps.panels
    real, calls = pn.eval_patch, []
    monkeypatch.setattr(pn, "eval_patch", lambda pts: (calls.append(1), real(pts))[1])
    box = ps.span_box(gid)
    assert len(calls) == 2 and ps.span_box(gid) == box and len(calls) == 2
    b.grid.points[..., 0] += 100  # edited in place, as a drag does
    assert ps.span_box(gid)[2] == pytest.approx(box[2] + 100) and len(calls) == 3


def test_loaded_group_shares_one_holder_even_without_media():
    ps, gid = grouped()
    a, b = pn.PanelSet.from_dict(ps.to_dict(), W, H).members(gid)
    assert a.media is b.media and a.media.users == 2


def test_group_that_loses_the_first_member_of_a_new_group_keeps_one_holder():
    ps = pn.PanelSet(W, H)
    a, b, c, d = (ps.add() for _ in range(4))
    old = ps.make_group([0, 1, 2])
    ps.make_group([1, 3])  # b brings the old group's holder along
    assert ps.members(old) == [a, c] and a.media is c.media and a.media.users == 2
    assert b.media is d.media and b.media is not a.media and b.media.users == 2


def test_restore_marks_reused_panels_dirty():
    ps = pn.PanelSet(W, H)
    ps.add()
    snap = ps.snapshot()
    p = ps.panels[0]
    p.grid.points = p.grid.points + 5
    p.dirty = False
    ps.restore(snap)
    assert ps.panels[0] is p and p.dirty


def test_restore_never_leaves_a_group_on_two_media_holders():
    ps = pn.PanelSet(W, H)
    a, b, c = (ps.add() for _ in range(3))
    ps.make_group([0, 1])
    together = ps.snapshot()
    ps.ungroup(a.group)
    apart = ps.snapshot()
    for p in (a, b):
        p.detach()
        p.needs_attach, p.clip = False, gm.Clip("m.mp4", 1, 1.0, 1, 1, cap=None, cv2=None)
    ps.restore(together)  # before attach_pending: draws may already happen
    assert a.media is b.media and a.media.users == 2 and c.media is not a.media
    for p in (a, b):
        p.needs_attach = False
    ps.restore(apart)
    assert b.media is not a.media and a.media.users == 1 and b.media.users == 1
