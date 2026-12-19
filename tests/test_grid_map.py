import json
import subprocess
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import panels as pn  # noqa: E402
import grid_map as gm  # noqa: E402
import render_gl as rg  # noqa: E402

W, H = 1280, 720


def test_args():
    a = gm.parse_args([])
    assert (a.cols, a.rows, a.seconds, a.force, a.load) == (5, 4, 1800.0, False, False)
    assert a.panel_width == 640
    assert gm.parse_args(["--panel-width", "800"]).panel_width == 800
    for bad in (["--panel-width", "100"], ["--panel-width", "5000"]):
        with pytest.raises(SystemExit):
            gm.parse_args(bad)
    assert a.file == os.path.join(gm.VIDEO_DIR, "panels.json") and os.path.isabs(a.file)
    a = gm.parse_args(["--cols", "9", "--rows", "2", "--load", "--file", "x.json"])
    assert (a.cols, a.rows, a.load, a.file) == (9, 2, True, "x.json")
    for bad in (["--cols", "10"], ["--rows", "1"], ["--cols", "0"]):
        with pytest.raises(SystemExit):
            gm.parse_args(bad)


def test_layout_regular_and_inset():
    p = gm.grid_layout(W, H, 5, 4)
    assert p.shape == (4, 5, 2)
    assert 0 < p[0, 0, 0] < 0.2 * W and 0 < p[0, 0, 1] < 0.2 * H
    assert np.allclose(np.diff(p[0, :, 0]), np.diff(p[0, :, 0])[0])
    assert np.allclose(p[:, 0, 0], p[0, 0, 0]) and np.allclose(p[0, :, 1], p[0, 0, 1])


def test_pick_radius_and_allowed():
    p = gm.grid_layout(W, H, 5, 4)
    x, y = p[1, 2]
    assert gm.pick(p, x + 10, y - 10) == 1 * 5 + 2
    assert gm.pick(p, x + 41, y) is None
    assert gm.pick(p, x, y, allowed=[0, 4]) is None


def test_move_clamps_to_screen():
    p = gm.grid_layout(W, H, 5, 4)
    q = gm.move_point(p, 0, -5000, -5000, W, H)
    assert tuple(q[0, 0]) == (0, 0)
    q = gm.move_point(p, 19, 5000, 5000, W, H)
    assert tuple(q[3, 4]) == (W, H)
    assert tuple(p[3, 4]) != (W, H)  # input untouched


def test_corner_interp_identity_and_follow():
    p = gm.grid_layout(W, H, 5, 4)
    assert np.allclose(gm.corner_interp(p), p)
    q = gm.move_point(p, 19, 30, 40, W, H)
    c = gm.corner_interp(q)
    assert np.allclose(c[3, 4], q[3, 4]) and np.allclose(c[0, 0], q[0, 0])
    assert (c[2, 3] > p[2, 3]).all()  # interior follows the moved corner
    assert np.allclose(c[0, 2], p[0, 2])  # top edge midpoint stays (corner far away)


def test_patch_counts_and_identity():
    p = gm.grid_layout(W, H, 5, 4)
    v, uv, idx = gm.eval_patch(p, 16)
    nu, nv = 4 * 16 + 1, 3 * 16 + 1
    assert v.shape == (nu * nv, 2) and uv.shape == v.shape
    assert idx.shape == (2 * (nu - 1) * (nv - 1) * 3,) and idx.max() == nu * nv - 1
    x0, y0 = p[0, 0]
    x1, y1 = p[-1, -1]
    assert np.allclose(v[:, 0], x0 + uv[:, 0] * (x1 - x0))
    assert np.allclose(v[:, 1], y0 + uv[:, 1] * (y1 - y0))
    assert np.allclose(v[0], p[0, 0]) and np.allclose(v[-1], p[-1, -1])


def test_patch_interpolates_controls_and_moved_corner():
    p = gm.grid_layout(W, H, 5, 4)
    p[3, 4] += (-50, -30)
    v, uv, idx = gm.eval_patch(p, 8)
    nu = 4 * 8 + 1
    assert np.allclose(v[-1], p[3, 4])
    assert np.allclose(v[2 * 8 * nu + 2 * 8], p[2, 2])  # a control point is on the surface
    assert (v[-2] != gm.eval_patch(gm.grid_layout(W, H, 5, 4), 8)[0][-2]).any()


def test_patch_no_folding_for_small_moves():
    p = gm.grid_layout(W, H, 5, 4)
    rng = np.random.default_rng(0)
    p += rng.uniform(-8, 8, p.shape)
    v, _, idx = gm.eval_patch(p, 16)
    t = v[idx.reshape(-1, 3)]
    a = (t[:, 1] - t[:, 0])
    b = (t[:, 2] - t[:, 0])
    area = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    assert (area > 0).all() or (area < 0).all()


def test_boundary_indices():
    b = gm.boundary_indices(3, 4)
    assert b[0] == b[-1] and len(b) == 2 * (3 - 1) + 2 * (4 - 1) + 1
    assert sorted(set(b)) == sorted(i for i in range(12) if i // 4 in (0, 2) or i % 4 in (0, 3))


def test_grid_keyboard_and_mouse():
    g = gm.Grid(W, H, 5, 4)
    g.select_step(1)
    assert g.sel == 1
    g.select_step(-2)
    assert g.sel == 19  # wraps
    g.sel = 6
    before = g.points[1, 1].copy()
    g.nudge(1, 0)
    g.nudge(0, 10)
    assert np.allclose(g.points[1, 1], before + (1, 10))
    g.nudge(0.25, 0)
    assert np.isclose(g.points[1, 1, 0], before[0] + 1.25)
    x, y = g.points[2, 3]
    assert g.begin_drag(x + 5, y + 5) and g.sel == 13
    g.drag(x + 25, y + 15)
    assert np.allclose(g.points[2, 3], (x + 20, y + 10))
    g.end_drag()
    g.drag(0, 0)  # no-op after release
    assert np.allclose(g.points[2, 3], (x + 20, y + 10))
    assert not g.begin_drag(-500, -500)
    g.reset()
    assert np.allclose(g.points, gm.grid_layout(W, H, 5, 4))


def test_grid_corner_mode():
    g = gm.Grid(W, H, 5, 4)
    g.sel = 7
    g.toggle_corner()
    assert g.corner_only and g.sel == 0  # snapped to a corner
    g.select_step(1)
    assert g.sel == 4
    g.select_step(1)
    assert g.sel == 15
    g.sel = 19
    ref = g.points[2, 3].copy()
    g.nudge(40, 40)
    assert (g.points[2, 3] > ref).all()
    x, y = g.points[1, 1]
    assert not g.begin_drag(x, y)  # interior not pickable in corner mode


def test_save_load_roundtrip_bak_and_refusals(tmp_path):
    f = str(tmp_path / "sub" / "g.json")
    p = gm.grid_layout(W, H, 5, 4) + 1.5
    gm.save_points(f, p, W, H)
    d = json.load(open(f))
    assert d["cols"] == 5 and d["rows"] == 4 and d["screen"] == [W, H] and d["timestamp"]
    assert not os.path.exists(f + ".bak")
    assert np.allclose(np.array(d["points"]), p.reshape(-1, 2))
    gm.save_points(f, p + 1, W, H)
    assert np.allclose(json.load(open(f + ".bak"))["points"], p.reshape(-1, 2))
    with pytest.raises(ValueError):  # NaN is refused and the good file stays
        gm.save_points(f, p * np.nan, W, H)
    assert np.allclose(json.load(open(f))["points"], (p + 1).reshape(-1, 2))


def test_glsl_modes():
    assert "in_pos" in gm.VERT and "in_uv" in gm.VERT
    for n in gm.MODES:
        assert f"u_mode == {n}" in gm.FRAG


def test_import_does_not_pull_gui_modules():
    import subprocess
    code = ("import sys; sys.path.insert(0, %r); import grid_map; "
            "print([m for m in ('tkinter', 'glfw', 'moderngl') if m in sys.modules])"
            % os.path.join(os.path.dirname(__file__), "..", "tools"))
    out = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "[]"


def test_pick_in_canvas_px():
    s = 1 / 3
    g = gm.Grid(1920, 1080, 5, 4)
    x, y = g.points[1, 2]
    cx, cy = x * s, y * s
    assert g.begin_drag((cx + 11) / s, cy / s, radius=gm.PANEL_PICK / s)  # 11 canvas px: hit
    g.end_drag()
    assert g.sel == 7
    assert not g.begin_drag((cx + 13) / s, cy / s, radius=gm.PANEL_PICK / s)  # 13 canvas px: miss


def test_parse_coord():
    assert gm.parse_coord("12.5", 1280) == 12.5
    assert gm.parse_coord(" 3000 ", 1280) == 1280
    assert gm.parse_coord("-4", 1280) == 0
    for bad in ("", "abc", "nan", "inf", "1,5"):
        with pytest.raises(ValueError):
            gm.parse_coord(bad, 1280)


def test_set_selected_and_steps():
    g = gm.Grid(W, H, 5, 4)
    g.sel = 6
    g.set_selected(100.5, 9999)
    assert np.allclose(g.points[1, 1], (100.5, H))
    assert gm.STEPS == (0.25, 1, 5, 20)
    assert gm.key_step(shift=False, ctrl=False) == 1
    assert gm.key_step(shift=True, ctrl=False) == 10
    assert gm.key_step(shift=False, ctrl=True) == 0.25
    assert gm.nudge_delta("left", 5) == (-5, 0) and gm.nudge_delta("down", 0.25) == (0, 0.25)
    assert gm.nudge_delta("up", 20) == (0, -20) and gm.nudge_delta("right", 1) == (1, 0)
    before = g.points[1, 1].copy()
    g.nudge(*gm.nudge_delta("right", 5))
    assert np.allclose(g.points[1, 1], before + (5, 0))


# ---- video playback ----

def test_frame_index_from_elapsed():
    f = gm.frame_index_from_elapsed
    assert f(0.0, 10, 5, True) == 0
    assert f(0.29, 100, 50, True) == 29  # float fuzz must not lose a frame
    assert f(0.5, 10, 5, True) == 0 and f(0.7, 10, 5, True) == 2  # loop wraps
    assert f(100.0, 10, 5, False) == 4  # no loop: hold the last frame


def test_video_source_loop_pause_resume_restart():
    v = gm.VideoSource(n=10, fps=10, loop=True)
    assert v.index(5.0) == 0 and not v.playing  # not started: frozen at 0
    v.play(100.0)
    assert v.index(100.35) == 3
    assert v.index(101.25) == 2  # wrapped (12 % 10)
    v.pause(100.35)
    assert not v.playing and v.index(500.0) == 3  # pause freezes
    v.resume(600.0)
    assert v.index(600.2) == 5  # continues from 3, pause time not counted
    v.restart(700.0)
    assert v.index(700.0) == 0 and v.index(700.15) == 1  # still playing after restart
    v.pause(700.15)
    v.restart(800.0)
    assert not v.playing and v.index(900.0) == 0  # restart while paused stays paused at 0
    v.loop = False
    v.resume(900.0)
    assert v.index(999.0) == 9


def test_video_source_toggle():
    v = gm.VideoSource(n=4, fps=2)
    v.toggle(0.0)
    assert v.playing
    v.toggle(1.0)
    assert not v.playing and v.index(50.0) == 2


def test_parse_args_video():
    assert gm.parse_args([]).video is None
    a = gm.parse_args(["--video", "a.mp4", "--panel-width", "700"])
    assert a.video == "a.mp4" and a.panel_width == 700


def test_mode_table_has_video():
    assert gm.MODES[7] == "video" and "u_mode == 7" in gm.FRAG and "u_tex" in gm.FRAG


def test_open_missing_file_message(tmp_path):
    with pytest.raises(gm.VideoError, match="파일을 찾을 수 없음"):
        gm.load_video(str(tmp_path / "nope.mp4"))


def test_open_without_cv2_message(tmp_path, monkeypatch):
    f = tmp_path / "a.mp4"
    f.write_bytes(b"x")
    monkeypatch.setitem(sys.modules, "cv2", None)  # makes `import cv2` raise ImportError
    with pytest.raises(gm.VideoError) as e:
        gm.load_video(str(f))
    assert str(e.value) == gm.CV2_MISSING
    assert "opencv-python 설치 필요" in gm.CV2_MISSING and "setup_windows.cmd" in gm.CV2_MISSING


class FakeCap:
    """n frames of w x h BGR; frame k is filled with value k (blue channel) so order is checkable."""
    def __init__(self, n=6, w=4, h=2, fps=5.0, opened=True, fail_after=None):
        self.n, self.w, self.h, self.fps, self.opened, self.pos = n, w, h, fps, opened, 0
        self.fail_after, self.reads, self.grabs, self.seeks = fail_after, 0, 0, 0
        self.released = False

    def isOpened(self):
        return self.opened

    def get(self, prop):
        return {"n": self.n, "fps": self.fps, "w": self.w, "h": self.h}[prop]

    def set(self, prop, v):
        assert prop == "pos"
        self.pos, self.seeks = int(v), self.seeks + 1

    def grab(self):
        self.grabs += 1
        self.pos += 1
        return self.pos <= self.n

    def read(self):
        if self.pos >= self.n or (self.fail_after is not None and self.pos >= self.fail_after):
            return False, None
        self.reads += 1
        f = np.zeros((self.h, self.w, 3), np.uint8)
        f[..., 0] = self.pos  # BGR: blue = index
        f[0, 0, 2] = 200  # red at top-left
        self.pos += 1
        return True, f

    def release(self):
        self.released = True


def fake_cv2(cap):
    from types import SimpleNamespace
    return SimpleNamespace(VideoCapture=lambda p: cap, CAP_PROP_FRAME_COUNT="n", CAP_PROP_FPS="fps",
                           CAP_PROP_FRAME_WIDTH="w", CAP_PROP_FRAME_HEIGHT="h", CAP_PROP_POS_FRAMES="pos")


@pytest.fixture
def vfile(tmp_path):
    f = tmp_path / "v.mp4"
    f.write_bytes(b"x")
    return str(f)


def test_load_video_predecode_rgb(vfile):
    cap = FakeCap()
    c = gm.load_video(vfile, cv2=fake_cv2(cap))
    assert (c.n, c.w, c.h, c.fps) == (6, 4, 2, 5.0) and cap.released
    f = c.get(3)
    assert f.shape == (2, 4, 3) and f.dtype == np.uint8
    assert f[0, 0, 0] == 200 and f[0, 0, 2] == 3  # BGR -> RGB, row 0 stays the top row
    assert "v.mp4" in c.describe() and "4x2" in c.describe()


def test_load_video_stream_rewind(vfile):
    cap = FakeCap()
    c = gm.load_video(vfile, cv2=fake_cv2(cap), max_bytes=1)  # force streaming
    assert not cap.released
    assert c.get(0)[0, 0, 2] == 0 and c.get(1)[0, 0, 2] == 1  # sequential reads
    assert c.get(1)[0, 0, 2] == 1 and cap.reads == 2  # repeat of same index: no decode
    assert c.get(4)[0, 0, 2] == 4 and cap.grabs == 2  # forward skip uses grab
    assert c.get(0)[0, 0, 2] == 0 and cap.seeks == 1  # wrap/restart rewinds


def test_stream_far_jump_seeks_instead_of_grabbing(vfile):
    cap = FakeCap(n=100, fps=5.0)
    c = gm.load_video(vfile, cv2=fake_cv2(cap), max_bytes=1)
    c.get(0)
    assert c.get(50)[0, 0, 2] == 50 and cap.grabs == 0 and cap.seeks == 1  # hidden for a long time: jump
    assert c.get(53)[0, 0, 2] == 53 and cap.grabs == 2 and cap.seeks == 1  # small gap stays exact
    assert c.get(54)[0, 0, 2] == 54 and cap.grabs == 2


def test_load_video_uses_first_decoded_frame_size(vfile):
    class Lies(FakeCap):
        def get(self, prop):
            return {"n": self.n, "fps": self.fps, "w": 99, "h": 77}[prop]
    c = gm.load_video(vfile, cv2=fake_cv2(Lies()))
    assert (c.w, c.h) == (4, 2)
    c = gm.load_video(vfile, cv2=fake_cv2(Lies()), max_bytes=1)  # streamed
    assert (c.w, c.h) == (4, 2)


def test_load_video_errors(vfile):
    with pytest.raises(gm.VideoError, match="열 수 없음"):
        gm.load_video(vfile, cv2=fake_cv2(FakeCap(opened=False)))
    with pytest.raises(gm.VideoError, match="프레임"):
        gm.load_video(vfile, cv2=fake_cv2(FakeCap(n=0)))
    c = gm.load_video(vfile, cv2=fake_cv2(FakeCap(fail_after=2)), max_bytes=1)
    assert c.get(3) is c._last and c.n == 3  # decode ends early: the clip gets shorter, no error
    with pytest.raises(gm.VideoError, match="디코드"):  # nothing decodes at all
        gm.load_video(vfile, cv2=fake_cv2(FakeCap(fail_after=0)), max_bytes=1)


def test_import_does_not_pull_cv2():
    import subprocess
    code = ("import sys; sys.path.insert(0, %r); import grid_map; print('cv2' in sys.modules)"
            % os.path.join(os.path.dirname(__file__), "..", "tools"))
    assert subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True,
                          check=True).stdout.strip() == "False"


@pytest.fixture(scope="module")
def glctx():
    mgl = pytest.importorskip("moderngl")
    try:
        c = mgl.create_standalone_context(backend="egl")
    except Exception as e:
        pytest.skip(f"no standalone GL context: {e!r}")
    yield c
    c.release()  # a live context segfaulted at interpreter exit elsewhere


@pytest.mark.gl
def test_video_mode_orientation_headless(glctx):
    import moderngl
    w, h = 64, 48
    frame = np.zeros((6, 8, 3), np.uint8)  # row 0 = top of the picture
    frame[:3, :4], frame[:3, 4:], frame[3:, :4], frame[3:, 4:] = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)
    ctx = glctx
    prog = ctx.program(vertex_shader=gm.VERT, fragment_shader=gm.FRAG)  # shaders compile
    verts, uv0, tri = gm.eval_patch(gm.grid_layout(w, h, 5, 4))
    ndc = np.stack([verts[:, 0] / w * 2 - 1, 1 - verts[:, 1] / h * 2], axis=1)
    vao = ctx.vertex_array(prog, [(ctx.buffer(ndc.astype("f4").tobytes()), "2f", "in_pos"),
                                  (ctx.buffer(gm.gl_uv(uv0).tobytes()), "2f", "in_uv"),
                                  (ctx.buffer(gm.gl_uv(uv0).tobytes()), "2f", "in_src")],
                           ctx.buffer(tri.tobytes()))
    tex = gm.new_video_texture(ctx, 8, 6)
    gm.upload_frame(tex, frame)
    tex.use(0)
    prog["u_tex"].value = 0
    prog["u_mode"].value = 7
    prog["u_time"].value = 0.0
    prog["u_aspect"].value = w / h
    fbo = ctx.simple_framebuffer((w, h))
    fbo.use()
    fbo.clear(0.0, 0.0, 0.0)
    vao.render(moderngl.TRIANGLES)
    img = np.frombuffer(fbo.read(components=3), np.uint8).reshape(h, w, 3)[::-1]  # GL reads bottom-up
    px = lambda x, y: tuple(int(v) for v in img[y, x])  # noqa: E731  (y down)
    assert px(2, 2) == (0, 0, 0) and px(61, 45) == (0, 0, 0)  # black outside the mesh
    assert px(16, 14) == (255, 0, 0)    # top-left red
    assert px(48, 14) == (0, 255, 0)    # top-right green
    assert px(16, 34) == (0, 0, 255)    # bottom-left blue
    assert px(48, 34) == (255, 255, 0)  # bottom-right yellow


# ---- multiple panels (grid_map side) ----

def test_args_panels():
    a = gm.parse_args([])
    assert a.max_panels == 6 and a.file == os.path.join(gm.VIDEO_DIR, "panels.json")
    assert os.path.isabs(a.file) and os.path.basename(os.path.dirname(a.file)) == "out"
    assert gm.parse_args(["--max-panels", "12"]).max_panels == 12 and gm.parse_args(["--max-panels", "1"]).max_panels == 1
    for bad in ("0", "13", "x"):
        with pytest.raises(SystemExit):
            gm.parse_args(["--max-panels", bad])


def test_video_budget_shared_cap():
    class C:
        def __init__(self, b):
            self.decoded_bytes = b
    assert gm.TOTAL_MAX_BYTES == 600e6
    assert gm.video_budget([]) == gm.VIDEO_MAX_BYTES
    assert gm.video_budget([C(300e6), None]) == 300e6
    assert gm.video_budget([C(300e6), C(250e6)]) == 50e6
    assert gm.video_budget([C(300e6), C(300e6)]) == 0 and gm.video_budget([C(900e6)]) == 0


def test_clip_decoded_bytes(vfile):
    assert gm.load_video(vfile, cv2=fake_cv2(FakeCap())).decoded_bytes == 6 * 4 * 2 * 3
    assert gm.load_video(vfile, cv2=fake_cv2(FakeCap()), max_bytes=1).decoded_bytes == 0  # streamed: no memory held
    assert gm.load_video(vfile, cv2=fake_cv2(FakeCap()), max_bytes=0).decoded_bytes == 0  # budget used up -> streams


def test_release_panel_frees_clip_and_gl():
    class R:
        released = 0

        def release(self):
            R.released += 1

    p = pn.Panel("a", None)
    p.clip, p.vsrc, p.tex = gm.Clip("a.mp4", 1, 1.0, 1, 1, cap=R(), cv2=None), object(), R()
    p.gl = {"vao": R(), "loop": np.arange(3)}  # non-GL values (the outline index array) are skipped
    gm.release_panel(p)
    assert R.released == 3 and p.clip is None and p.vsrc is None and p.tex is None and p.gl is None
    gm.release_panel(p)  # idempotent


def test_to_ndc():
    n = gm.to_ndc(np.array([[0.0, 0.0], [W, H], [W / 2, H / 2]]), W, H)
    assert np.allclose(n, [[-1, 1], [1, -1], [0, 0]])


def test_gui_not_imported_with_panels():
    code = ("import sys; sys.path.insert(0, %r); import grid_map, panels; "
            "print([m for m in ('tkinter', 'glfw', 'moderngl', 'cv2') if m in sys.modules])"
            % os.path.join(os.path.dirname(__file__), "..", "tools"))
    assert subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True,
                          check=True).stdout.strip() == "[]"


def test_frame_panel_survives_any_exception_and_reports_once(monkeypatch, capsys):
    from types import SimpleNamespace
    p = SimpleNamespace(name="A", uid=3, mode=7, dirty=False, gl={})
    st, said = {"dirty": False}, []
    st["say"] = said.append
    calls = {"draw": 0}

    def bad_sync(*a):
        raise RuntimeError("texture size mismatch")

    def draw(*a):
        calls["draw"] += 1
    monkeypatch.setattr(rg, "ensure_gl", lambda *a: None)
    monkeypatch.setattr(rg, "sync_video", bad_sync)
    monkeypatch.setattr(rg, "draw_panel", draw)
    for _ in range(3):  # many frames: reported once
        gm.frame_panel(None, None, None, p, st, 0.0, 0.0, W, H)
    assert p.mode == 1 and p.dirty and st["dirty"] and calls["draw"] == 3  # fell back to mode 1, still drawn
    assert len(said) == 1 and "A" in said[0] and "texture size mismatch" in said[0]
    assert "RuntimeError" in capsys.readouterr().err  # traceback printed once
    monkeypatch.setattr(rg, "sync_video", lambda *a: None)

    def bad_draw(*a):
        raise ValueError("gl exploded")
    monkeypatch.setattr(rg, "draw_panel", bad_draw)
    for _ in range(3):
        gm.frame_panel(None, None, None, p, st, 0.0, 0.0, W, H)  # must not raise
    assert len(said) == 2 and "gl exploded" in said[1]
    monkeypatch.setattr(rg, "ensure_gl", lambda *a: (_ for _ in ()).throw(RuntimeError("no gl")))
    gm.frame_panel(None, None, None, p, st, 0.0, 0.0, W, H)
    assert len(said) == 3 and "no gl" in said[2]


def test_startup_note(tmp_path):
    f = tmp_path / "p.json"
    a = gm.parse_args(["--file", str(f)])
    assert gm.startup_note(a) == ""
    f.write_text("{}")
    assert "기존 저장 파일" in gm.startup_note(a) and "--load" in gm.startup_note(a)
    assert gm.startup_note(gm.parse_args(["--file", str(f), "--load"])) == ""
