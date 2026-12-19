"""WP4: pure render helpers + headless-EGL shader tests (look, outline, blackout, output transform, master, pause)."""
import importlib.util
import os
import sys
from types import SimpleNamespace

import numpy as np
import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import media  # noqa: E402
import panels as pn  # noqa: E402
import render_gl as rg  # noqa: E402

_spec = importlib.util.spec_from_file_location("make_golden", os.path.join(HERE, "data", "make_golden.py"))
mg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mg)

W, H = 128, 64  # 2:1 so a full-screen panel has aspect 2


# ---------------- pure helpers ----------------

def test_approach_monotonic_and_reaches_target_in_dur():
    cur, seq = 1.0, []
    for _ in range(30):  # 30 frames of 1/60 s = 0.5 s
        cur = rg.approach(cur, 0.0, 1 / 60, 0.5)
        seq.append(cur)
    assert all(a >= b for a, b in zip(seq, seq[1:])) and seq[-1] == pytest.approx(0.0, abs=1e-9)
    assert seq[-2] > 0.0
    assert rg.approach(0.0, 1.0, 10.0, 0.5) == 1.0 and rg.approach(0.3, 0.3, 0.1, 0.5) == 0.3  # no overshoot
    assert rg.approach(1.0, 0.0, 0.1, 0.0) == 0.0  # dur 0 jumps
    up = [rg.approach(x, 1.0, 0.1, 0.5) for x in (0.0, 0.5)]
    assert up == [pytest.approx(0.2), pytest.approx(0.7)]


def test_panel_aspect():
    assert rg.panel_aspect(np.array([[0, 0], [200, 0], [200, 100], [0, 100]])) == pytest.approx(2.0)
    g = np.stack(np.meshgrid(np.linspace(10, 110, 5), np.linspace(0, 25, 4)), -1)  # rows, cols, 2
    assert rg.panel_aspect(g) == pytest.approx(4.0)
    trap = np.array([[10, 0], [90, 0], [100, 40], [0, 40]])  # top 80 wide, bottom 100, tall 40
    assert rg.panel_aspect(trap) == pytest.approx(90 / np.hypot(10, 40))  # mean top/bottom width over mean side length


def test_fit_uv():
    assert rg.fit_uv(2.0, 1.0, "stretch") == (0.0, 0.0, 1.0, 1.0)  # (panel aspect, media aspect, fit)
    assert rg.fit_uv(2.0, 2.0, "contain") == pytest.approx((0.0, 0.0, 1.0, 1.0))
    assert rg.fit_uv(2.0, 2.0, "cover") == pytest.approx((0.0, 0.0, 1.0, 1.0))
    assert rg.fit_uv(2.0, 1.0, "contain") == pytest.approx((0.25, 0.0, 0.5, 1.0))  # 1:1 on a 2:1 panel: side bars
    assert rg.fit_uv(2.0, 1.0, "cover") == pytest.approx((0.0, -0.5, 1.0, 2.0))  # fills, crops top/bottom
    assert rg.fit_uv(0.5, 1.0, "contain") == pytest.approx((0.0, 0.25, 1.0, 0.5))


def test_look_uniforms_defaults_and_values():
    p = pn.Panel("a", None)
    u = rg.look_uniforms(p, 2.0, 1.0)
    assert u["u_bright"] == 1.0 and u["u_contrast"] == 1.0 and u["u_gamma"] == 1.0 and u["u_opacity"] == 1.0
    assert u["u_tint"] == (1.0, 1.0, 1.0) and u["u_flip"] == (0.0, 0.0) and u["u_rot"] == 0
    assert u["u_fit"] == (0.0, 0.0, 1.0, 1.0) and u["u_feather"] == 0.0 and u["u_inset"] == (0.0, 0.0, 0.0, 0.0)
    assert u["u_aspect"] == 2.0
    p.look = pn.Look(brightness=0.5, contrast=1.5, gamma=2.0, opacity=0.25, tint="#ff8000", flip_h=True,
                     rotate=90, fit="contain", feather=0.1, inset=[0.1, 0.2, 0.3, 0.4])
    u = rg.look_uniforms(p, 2.0, 2.0)  # media 2:1 rotated 90 -> 1:2 in the panel
    assert u["u_bright"] == 0.5 and u["u_tint"] == pytest.approx((1.0, 128 / 255, 0.0)) and u["u_flip"] == (1.0, 0.0)
    assert u["u_rot"] == 1 and u["u_inset"] == pytest.approx((0.1, 0.2, 0.3, 0.4))
    assert u["u_fit"] == pytest.approx(rg.fit_uv(2.0, 0.5, "contain"))  # aspect swapped by the rotation
    p.look.rotate = 180
    assert rg.look_uniforms(p, 2.0, 2.0)["u_fit"] == pytest.approx(rg.fit_uv(2.0, 2.0, "contain"))


def _dist_to_seg(p, a, b):
    ab = b - a
    t = np.clip(np.dot(p - a, ab) / np.dot(ab, ab), 0, 1)
    return np.linalg.norm(p - (a + t * ab))


def test_thick_polyline_counts_and_extent():
    pts = np.array([[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]])
    v = rg.thick_polyline(pts, 6)
    assert v.shape == (3 * 6, 2)  # 3 segments x 2 triangles x 3 vertices
    assert rg.thick_polyline(pts, 6, closed=True).shape == (4 * 6, 2)
    for k in range(3):
        a, b = pts[k], pts[k + 1]
        assert all(_dist_to_seg(q, a, b) <= 3 + 1e-9 for q in v[6 * k:6 * k + 6])
    diag = rg.thick_polyline(np.array([[0.0, 0.0], [30.0, 40.0]]), 5)
    assert all(abs(q[0] * 0.8 - q[1] * 0.6) <= 2.5 + 1e-9 for q in diag)  # within width/2 of the infinite line
    assert rg.thick_polyline(np.array([[1.0, 1.0], [1.0, 1.0]]), 4).shape == (0, 2)  # zero-length segment skipped
    assert rg.thick_polyline(pts[:1], 4).shape == (0, 2)


def test_corner_cross_geometry():
    v = rg.corner_cross((100.0, 50.0), 40, 2)
    assert v.shape == (12, 2)
    assert np.allclose(v.min(0), (80, 30)) and np.allclose(v.max(0), (120, 70))  # 40 px across each way (x, y)


def test_apply_playback_no_jump():
    s = media.VideoSource(100, 10.0)
    s.play(0.0)
    p = pn.Panel("a", None, speed=2.0, start=3.0)
    before = s.index(1.0)
    rg.apply_playback(p, s, 1.0)
    assert s.speed == 2.0 and s.start == 3.0 and before == 10
    assert s.index(1.0) == 40  # speed change itself does not jump (1 s of picture); start adds the 3 s offset
    rg.apply_playback(p, s, 2.0)  # idempotent
    assert s.index(2.0) == 60
    p.loop = False  # undo/redo of the loop flag reaches the running source
    rg.apply_playback(p, s, 2.0)
    assert s.loop is False


# ---------------- GL ----------------

@pytest.fixture(scope="module")
def glctx():
    mgl = pytest.importorskip("moderngl")
    try:
        c = mgl.create_standalone_context(backend="egl")
    except Exception as e:
        pytest.skip(f"no standalone GL context: {e!r}")
    c.enable(c.PROGRAM_POINT_SIZE)
    yield c
    c.release()


@pytest.fixture
def gl(glctx):
    """(ctx, prog, ovl, make_fbo) compiled fresh per test; the compile itself is a test of the shaders."""
    prog = glctx.program(vertex_shader=rg.VERT, fragment_shader=rg.FRAG)
    ovl = glctx.program(vertex_shader=rg.OVL_VERT, fragment_shader=rg.OVL_FRAG)
    return glctx, prog, ovl


def new_set(w=W, h=H, full=True, n=1):
    ps = pn.PanelSet(w, h)
    for _ in range(n):
        p = ps.add()
        if full:
            set_rect(p, 0, 0, w, h)
    return ps


def set_rect(p, x0, y0, x1, y1):
    g = p.grid
    g.points = np.stack(np.meshgrid(np.linspace(x0, x1, g.cols), np.linspace(y0, y1, g.rows)), -1).astype(float)
    p.dirty = True


def flat_tex(ctx, rgb, size=(4, 4)):
    tex = rg.new_video_texture(ctx, *size)
    rg.upload_frame(tex, np.tile(np.array(rgb, np.uint8), (size[1], size[0], 1)))
    return tex


def quad_tex(ctx):
    f = np.zeros((6, 8, 3), np.uint8)  # row 0 = top
    f[:3, :4], f[:3, 4:], f[3:, :4], f[3:, 4:] = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)
    tex = rg.new_video_texture(ctx, 8, 6)
    rg.upload_frame(tex, f)
    return tex


class Shot:
    def __init__(self, gl, w=W, h=H):
        self.ctx, self.prog, self.ovl = gl
        self.w, self.h = w, h
        self.fbo = self.ctx.simple_framebuffer((w, h), components=4)
        self.st = {"dirty": False, "say": lambda m: None, "overlay": False, "black": True}

    def __call__(self, ps, now=100.0, clear=(0.0, 0.0, 0.0, 0.0), **st):
        self.st.update(st)
        self.fbo.use()
        self.ctx.viewport = (0, 0, self.w, self.h)
        self.fbo.clear(*clear)
        rg.render_frame(self.ctx, self.prog, self.ovl, ps, self.st, now, self.w, self.h)
        return np.frombuffer(self.fbo.read(components=4), np.uint8).reshape(self.h, self.w, 4)[::-1].astype(int)


@pytest.mark.gl
@pytest.mark.parametrize("name", mg.SCENES)
def test_default_look_matches_pre_wp4_golden_bit_exact(gl, name):
    golden = np.load(os.path.join(HERE, "data", "golden_render.npz"))[name]
    ctx, prog, ovl = gl
    ps = mg.build_scene(ctx, name)
    fbo = ctx.simple_framebuffer((mg.W, mg.H))
    fbo.use()
    ctx.viewport = (0, 0, mg.W, mg.H)
    fbo.clear(0.0, 0.0, 0.0)
    st = {"dirty": False, "say": lambda m: None, "overlay": name == "overlay", "black": name != "overlay",
          "clock": [1.7, 50.0]}
    rg.render_frame(ctx, prog, ovl, ps, st, 50.0, mg.W, mg.H)
    assert np.array_equal(mg.read(fbo), golden)


@pytest.mark.gl
def test_opacity_blends(gl):
    shot = Shot(gl)
    ps = new_set()
    ps.panels[0].mode = 2
    ps.panels[0].look.opacity = 0.5
    img = shot(ps)
    assert abs(img[32, 64, 0] - 127.5) <= 1.5 and abs(img[32, 64, 3] - 127.5) <= 1.5  # white * 0.5 premultiplied
    ps = new_set(n=2)  # white panel, then a black one at 50 % on top
    ps.panels[0].mode = 2
    ps.panels[1].mode, ps.panels[1].look = 2, pn.Look(brightness=0.0, opacity=0.5)
    img = shot(ps)
    assert abs(img[32, 64, 0] - 127.5) <= 1.5 and img[32, 64, 3] == 255


@pytest.mark.gl
def test_flip_h_mirrors_colour_bars(gl):
    shot = Shot(gl)
    ps = new_set()
    ps.panels[0].mode = 3
    a = shot(ps)
    ps.panels[0].look.flip_h = True
    b = shot(ps)
    row = 10  # bars area (uv.y > 0.33)
    for bar in range(8):
        x = bar * 16 + 8
        assert tuple(a[row, x, :3]) == tuple(b[row, W - 1 - x, :3]), bar
    assert tuple(a[row, 8, :3]) == (255, 255, 255) and tuple(b[row, 8, :3]) == (0, 0, 0)
    ps.panels[0].look.flip_h, ps.panels[0].look.flip_v = False, True
    c = shot(ps)
    assert tuple(c[H - 1 - 10, 8, :3]) == tuple(a[10, 8, :3])  # bars now at the bottom


@pytest.mark.gl
def test_fit_contain_and_cover(gl):
    shot = Shot(gl)
    ps = new_set()
    p = ps.panels[0]
    p.mode, p.tex = 7, flat_tex(gl[0], (255, 255, 255), (8, 8))  # 1:1 picture on a 2:1 panel
    p.look.fit = "contain"
    img = shot(ps)
    assert (img[:, :30] == 0).all()  # bars: black and alpha 0
    assert (img[:, 98:] == 0).all()
    assert (img[:, 34:94] == 255).all()
    p.look.fit = "cover"
    assert (shot(ps) == 255).all()
    p.look.fit = "stretch"
    assert (shot(ps) == 255).all()


@pytest.mark.gl
def test_feather_ramp_is_isotropic_and_inset_hits_one_side(gl):
    shot = Shot(gl)
    ps = new_set()
    p = ps.panels[0]
    p.mode, p.look.feather = 2, 0.25  # 25 % of the short side (64 px) = 16 px
    img = shot(ps)
    row = img[32, :64, 3]
    col = img[:32, 64, 3]
    assert all(a <= b for a, b in zip(row, row[1:])) and all(a <= b for a, b in zip(col, col[1:]))
    assert row[0] < 40 and col[0] < 40 and row[63] == 255 and col[31] == 255
    xw = int(np.argmax(row >= 254))
    yw = int(np.argmax(col >= 254))
    assert abs(xw - yw) <= 1 and 14 <= xw <= 18
    p.look.feather, p.look.inset = 0.0, [0.25, 0.0, 0.0, 0.0]
    img = shot(ps)
    assert (img[:, :32, 3] == 0).all() and (img[:, 32:, 3] == 255).all()  # exactly the left quarter is gone
    p.look.inset = [0.0, 0.0, 0.0, 0.25]
    img = shot(ps)  # bottom (wall bottom = image bottom rows)
    assert (img[48:, :, 3] == 0).all() and (img[:48, :, 3] == 255).all()
    p.look.inset = [0.0, 0.25, 0.0, 0.0]
    img = shot(ps)
    assert (img[:16, :, 3] == 0).all() and (img[16:, :, 3] == 255).all()


@pytest.mark.gl
def test_brightness_contrast_gamma_tint_numeric(gl):
    shot = Shot(gl)
    ps = new_set()
    p = ps.panels[0]
    p.mode, p.tex = 7, flat_tex(gl[0], (191, 191, 191))  # 0.749
    c = 191 / 255

    def px(**look):
        p.look = pn.Look(**look)
        return shot(ps)[32, 64, :3]
    for got, want in [(px(brightness=0.5), c * 0.5), (px(contrast=0.5), (c - 0.5) * 0.5 + 0.5),
                      (px(contrast=2.0), 1.0), (px(gamma=2.0), c ** 0.5), (px(brightness=0.0), 0.0)]:
        assert np.allclose(got, round(want * 255), atol=2), (got, want)
    assert np.allclose(px(tint="#ff8000"), (191, 96, 0), atol=2)
    assert np.allclose(px(contrast=1.5, brightness=1.2, gamma=1.5), 255 * min(1, ((c - 0.5) * 1.5 + 0.5) * 1.2) ** (1 / 1.5), atol=2)


@pytest.mark.gl
def test_rotate_90_is_clockwise(gl):
    shot = Shot(gl)
    ps = new_set()
    p = ps.panels[0]
    p.mode, p.tex = 7, quad_tex(gl[0])
    p.look.rotate = 90
    img = shot(ps)[:, :, :3]
    q = lambda x, y: tuple(img[y, x])  # noqa: E731
    # red was top-left -> top-right; green top-right -> bottom-right; yellow bottom-right -> bottom-left; blue -> top-left
    assert q(100, 10) == (255, 0, 0) and q(100, 54) == (0, 255, 0) and q(28, 54) == (255, 255, 0) and q(28, 10) == (0, 0, 255)
    p.look.rotate = 180
    img = shot(ps)[:, :, :3]
    assert tuple(img[10, 28]) == (255, 255, 0) and tuple(img[54, 100]) == (255, 0, 0)


@pytest.mark.gl
def test_outline_mode(gl):
    shot = Shot(gl, 256, 128)
    ps = pn.PanelSet(256, 128)
    for _ in range(2):
        ps.add()
    a, b = ps.panels
    for p, (x0, y0, x1, y1) in ((a, (20, 20, 120, 100)), (b, (140, 20, 240, 100))):
        p.mode = 2
        set_rect(p, x0, y0, x1, y1)
    ps.select(1)
    img = shot(ps, outline=True)[:, :, :3]
    assert tuple(img[60, 70]) == (0, 0, 0) and tuple(img[60, 190]) == (0, 0, 0)  # interiors black
    assert tuple(img[20, 70]) == (255, 255, 255)  # on the unselected panel's edge
    assert tuple(img[20, 190]) == (255, 230, 0) or tuple(img[20, 190]) == (255, 229, 0)  # selected: yellow
    assert tuple(img[5, 5]) == (0, 0, 0)
    img = shot(ps, outline=False)[:, :, :3]
    assert tuple(img[60, 70]) == (255, 255, 255)  # white fill again
    img = shot(ps, outline=True)[:, :, :3]
    assert tuple(img[20, 8]) == (255, 255, 255)  # corner cross arm reaches outside the panel


@pytest.mark.gl
def test_blackout_fade_and_master(gl):
    shot = Shot(gl)
    ps = new_set()
    ps.panels[0].mode = 2
    assert (shot(ps)[32, 64, :3] == 255).all()
    img = shot(ps, now=101.0, blackout=True, fade=0.0)
    assert (img[:, :, :3] == 0).all()
    ps.glob["master"] = 0.5
    img = shot(ps, now=102.0, blackout=False, fade=1.0)
    assert abs(img[32, 64, 0] - 127.5) <= 1.5
    ps.glob["master"] = 1.0
    seq = []
    shot.st["fade"] = 1.0
    shot(ps, now=200.0, blackout=False)  # sets the clock; no time has passed
    for k in range(1, 6):  # 0.1 s steps: 0.5 s to black
        shot(ps, now=200.0 + 0.1 * k, blackout=True)
        seq.append(shot.st["fade"])
    assert all(a > b for a, b in zip(seq, seq[1:])) and seq[-1] == pytest.approx(0.0, abs=1e-6)
    shot(ps, now=200.6, blackout=False)  # fade back up
    assert 0.0 < shot.st["fade"] < 1.0


@pytest.mark.gl
def test_out_xform_only_moves_the_output(gl):
    shot = Shot(gl)
    ps = new_set()
    p = ps.panels[0]
    p.mode = 2
    set_rect(p, 0, 0, 32, 16)  # top-left quad
    pts = p.grid.points.copy()

    def where(xf):
        ps.glob["out_xform"] = xf
        m = shot(ps)[:, :, 0] > 200
        return (int(m[:, :64].any()), int(m[:32].any()))  # (left?, top?) halves; 1 = lit
    assert where("none") == (1, 1)
    assert where("mirror_h") == (0, 1) and where("flip_v") == (1, 0) and where("rot180") == (0, 0)
    ps.glob["out_xform"] = "rot180"
    m = shot(ps)[:, :, 0] > 200
    assert m[48:, 96:].any() and not m[:48].any()  # opposite corner
    assert np.array_equal(p.grid.points, pts)  # model untouched


@pytest.mark.gl
def test_overlay_uses_out_xform_too(gl):
    shot = Shot(gl)
    ps = new_set(full=False)
    p = ps.panels[0]
    p.mode = 2
    set_rect(p, 0, 0, 40, 20)
    ps.glob["out_xform"] = "mirror_h"
    img = shot(ps, overlay=True, black=False, blackout=True, fade=0.0)  # panels black; overlay (never faded) mirrored
    assert img[:, :64, :3].sum() == 0 and img[:, 64:, :3].sum() > 0


@pytest.mark.gl
def test_paused_all_freezes_effects_and_videos(gl):
    shot = Shot(gl)
    ps = new_set()
    p = ps.panels[0]
    p.mode = 4
    shot.st["clock"] = [0.0, 100.0]
    f0 = shot(ps, now=100.0)
    f1 = shot(ps, now=100.5)
    assert not np.array_equal(f0, f1)  # effect time runs
    s = media.VideoSource(100, 10.0)
    s.play(100.0)
    p.vsrc = s
    f2 = shot(ps, now=101.0, paused_all=True)
    f3 = shot(ps, now=140.0, paused_all=True)
    assert np.array_equal(f2, f3)
    assert not s.playing and s.elapsed(101.0) == s.elapsed(140.0) == pytest.approx(1.0)
    shot(ps, now=150.0, paused_all=False)
    assert s.playing and s.elapsed(150.0) == pytest.approx(1.0)  # resumes without a jump
    s.pause(151.0)  # a video the user paused stays paused through pause-all / resume-all
    shot(ps, now=152.0, paused_all=True)
    shot(ps, now=153.0, paused_all=False)
    assert not s.playing


@pytest.mark.gl
def test_flash_and_crosshair_and_thick_lines_and_selset(gl):
    shot = Shot(gl)
    ps = new_set(full=False)
    p = ps.panels[0]
    p.mode = 5  # near-black effect
    base = shot(ps, now=10.0)
    flash = shot(ps, now=10.1, flash_until=10.3)
    assert (flash[32, 64, :3] == 255).all() and base[32, 64, :3].max() < 255
    after = shot(ps, now=10.5, flash_until=10.3)
    assert after[32, 64, :3].max() < 255
    pt = p.grid.points.reshape(-1, 2)[p.grid.sel]
    x, y = int(round(pt[0])), int(round(pt[1]))
    img = shot(ps, now=20.0, cross_until=20.5)
    assert 60 <= img[y, 2, 0] <= 200 and img[y, 2, 0] == img[y, 2, 1] == img[y, 2, 2]  # thin grey, full width
    assert 60 <= img[2, x, 0] <= 200  # full height
    assert shot(ps, now=21.0, cross_until=20.5)[y, 2, :3].sum() == 0
    # thicker overlay lines light more pixels
    none = shot(ps, now=30.0, overlay=False)[:, :, 1].sum()
    one = shot(ps, now=30.0, overlay=True, black=True, line_px=1)[:, :, 1].sum() - none
    four = shot(ps, now=30.0, overlay=True, black=True, line_px=4)[:, :, 1].sum() - none
    assert four > one + 20000  # same points; the lines are 4x wider
    # multi-select: secondary yellow and smaller, primary yellow and larger, others cyan
    g = p.grid
    g.selset, g._sel = [1, 2, 7], 7
    p.dirty = True
    img = shot(ps, now=40.0, overlay=True, black=True, line_px=1)
    q = lambda i: tuple(img[int(round(g.points.reshape(-1, 2)[i][1])), int(round(g.points.reshape(-1, 2)[i][0])), :3])  # noqa: E731
    assert q(1)[0] == 255 and q(1)[2] == 0 and q(7)[0] == 255 and q(7)[2] == 0 and q(12) == (0, 204, 255)
    y7 = int(round(g.points.reshape(-1, 2)[7][1]))
    x7 = int(round(g.points.reshape(-1, 2)[7][0]))
    x1 = int(round(g.points.reshape(-1, 2)[1][0]))
    y1 = int(round(g.points.reshape(-1, 2)[1][1]))
    assert img[y7, x7 + 8, 0] == 255 and img[y7, x7 + 8, 2] == 0  # primary radius 9
    assert not (img[y1, x1 + 8, 0] == 255 and img[y1, x1 + 8, 2] == 0)  # secondary smaller


def side_by_side(mode):
    """Two half-width panels in one group over a picture that is red on the left, blue on the right."""
    ps = pn.PanelSet(W, H)
    for x0 in (0, W // 2):
        set_rect(ps.add(), x0, 0, x0 + W // 2, H)
    gid = ps.make_group([0, 1], mode)
    a = ps.panels[0]
    frame = np.zeros((4, 8, 3), np.uint8)
    frame[:, :4], frame[:, 4:] = (255, 0, 0), (0, 0, 255)
    a.mode, a.clip = 7, media.Clip("s.mp4", 1, 1.0, 8, 4, frames=[frame])
    a.vsrc, a.vnew = media.VideoSource(1, 1.0), True
    ps.share(a)
    return ps, gid


RED, BLUE = [255, 0, 0], [0, 0, 255]


def row(img):
    return [list(img[32, x, :3]) for x in (10, 54, 74, 118)]  # left panel's two halves, right panel's two halves


@pytest.mark.gl
def test_span_splits_the_picture_and_clone_repeats_it(gl):
    shot = Shot(gl)
    ps, gid = side_by_side("span")
    assert row(shot(ps)) == [RED, RED, BLUE, BLUE]
    a, b = ps.panels
    assert a.tex is b.tex is not None
    ps.set_group_mode(gid, "clone")
    assert row(shot(ps)) == [RED, BLUE, RED, BLUE]
    ps.set_group_mode(gid, "span")
    set_rect(b, 0, 0, W // 2, H)  # only b moves (on top of a): a's part of the box changes too
    b.visible = False
    assert row(shot(ps))[:2] == [RED, BLUE]
    b.visible = True
    set_rect(b, W // 2, 0, W, H)
    assert row(shot(ps)) == [RED, RED, BLUE, BLUE]


@pytest.mark.gl
def test_span_hidden_first_member_and_release_keep_the_rest_drawing(gl):
    shot = Shot(gl)
    ps, _ = side_by_side("span")
    a, b = ps.panels
    a.visible = False
    assert row(shot(ps))[2:] == [BLUE, BLUE]
    a.visible = True
    shot(ps)
    rg.release_panel(ps.remove(0))
    assert row(shot(ps))[2:] == [RED, BLUE]  # alone: the whole picture, still decoded
    rg.release_panel(b)


@pytest.mark.gl
def test_group_video_is_synced_once_a_frame_with_the_first_members_playback(gl, monkeypatch):
    shot = Shot(gl)
    ps, _ = side_by_side("span")
    a, b = ps.panels
    b.speed, b.start, b.loop = 3.0, 5.0, False  # no share(): the first member still decides
    real, speeds = rg.apply_playback, []
    monkeypatch.setattr(rg, "apply_playback", lambda p, source, now: (real(p, source, now), speeds.append(source.speed)))
    assert row(shot(ps)) == [RED, RED, BLUE, BLUE]
    assert speeds == [1.0] and (a.vsrc.start, a.vsrc.loop) == (0.0, True)
    a.visible = False  # a hidden first member still decides
    shot(ps, now=101.0)
    assert speeds == [1.0, 1.0] and (a.vsrc.start, a.vsrc.loop) == (0.0, True)


@pytest.mark.gl
@pytest.mark.parametrize("before,after", [((2, 2), (5, 4)), ((5, 4), (2, 2))])
def test_restore_to_another_grid_size_rebuilds_the_buffers(gl, before, after):
    shot = Shot(gl)
    ps, want = pn.PanelSet(W, H), pn.PanelSet(W, H)
    for s, (cols, rows), x1 in ((ps, before, W // 2), (want, after, W)):
        p = s.add(cols=cols, rows=rows)
        set_rect(p, 0, 0, x1, H)
        p.mode = 2
    shot(ps)
    ps.restore(want.snapshot())
    img = shot(ps)
    assert not shot.st.get("errors") and (img[:, :, :3] == 255).all()
    assert ps.panels[0].gl["vbo_pts"].size == after[0] * after[1] * 24
    rg.release_panel(ps.panels[0])


@pytest.mark.gl
def test_group_read_error_is_tried_once_and_drops_every_member_together(gl):
    class Broken(media.Clip):
        reads = 0

        def get(self, i):
            Broken.reads += 1
            raise media.VideoError("읽기 실패")

    shot = Shot(gl)
    ps, _ = side_by_side("span")
    a, b = ps.panels
    a.clip = Broken("s.mp4", 1, 1.0, 8, 4, frames=[])
    shot(ps)
    assert Broken.reads == 1 and (a.mode, b.mode) == (1, 1)
    for p in ps.panels:
        rg.release_panel(p)


@pytest.mark.gl
@pytest.mark.parametrize("bad", [0, 1])
def test_group_gl_error_on_one_member_drops_every_member(gl, monkeypatch, bad):
    shot = Shot(gl)
    ps, _ = side_by_side("span")
    real = rg.ensure_gl

    def ensure(ctx, prog, ovl, p, *a):
        if p is ps.panels[bad]:
            raise RuntimeError("no gl")
        real(ctx, prog, ovl, p, *a)
    monkeypatch.setattr(rg, "ensure_gl", ensure)
    shot(ps)
    assert [p.mode for p in ps.panels] == [1, 1]
    for p in ps.panels:
        rg.release_panel(p)


class LiveClip:
    """What capture.WindowClip looks like to the renderer."""
    live, n, fps = True, 1, 30.0

    def __init__(self):
        self.warning = None
        self.put((0, 0, 0), (2, 2), 0)

    def put(self, rgb, size, seq):
        self.w, self.h, self.seq = size[0], size[1], seq
        self.frame = np.tile(np.array(rgb, np.uint8), (size[1], size[0], 1))

    def get(self, i):
        return self.frame

    def take_warning(self):
        w, self.warning = self.warning, None
        return w

    def close(self):
        pass


@pytest.mark.gl
def test_live_clip_uploads_new_frames_resizes_pauses_and_warns(gl):
    shot = Shot(gl)
    said = []
    shot.st["say"] = said.append
    ps = new_set()
    p = ps.panels[0]
    clip = LiveClip()
    p.mode, p.clip, p.vsrc, p.vnew = 7, clip, media.VideoSource(1, 30.0), True
    p.vsrc.play(100.0)
    assert (shot(ps)[32, 64, :3] == 0).all()
    clip.put((255, 0, 0), (6, 4), 1)  # the first real frame has another size than the placeholder
    assert list(shot(ps)[32, 64, :3]) == RED and p.tex.size == (6, 4)
    tex = p.tex
    clip.put((0, 0, 255), (6, 4), 2)
    assert list(shot(ps)[32, 64, :3]) == BLUE and p.tex is tex
    p.vsrc.pause(100.0)
    clip.put((255, 0, 0), (8, 4), 3)
    assert list(shot(ps)[32, 64, :3]) == BLUE  # paused: the picture holds
    p.vsrc.resume(100.0)
    clip.warning = "창이 닫혔습니다"
    assert list(shot(ps)[32, 64, :3]) == RED and p.tex.size == (8, 4)
    shot(ps)
    assert said == [f"{p.name}: 창이 닫혔습니다"] and not shot.st.get("errors")
    rg.release_panel(p)


@pytest.mark.gl
def test_warnings_and_errors_without_say_do_not_raise(gl, capsys):
    shot = Shot(gl)
    del shot.st["say"]
    ps = new_set()
    p = ps.panels[0]
    clip = LiveClip()
    clip.warning = "창이 닫혔습니다"
    p.mode, p.clip, p.vsrc, p.vnew = 7, clip, media.VideoSource(1, 30.0), True
    shot(ps)
    assert "창이 닫혔습니다" in capsys.readouterr().out
    rg.report_error(shot.st, p, RuntimeError("boom"))
    rg.release_panel(p)


@pytest.mark.gl
def test_raising_say_does_not_escape_the_render_loop(gl, capsys):
    shot = Shot(gl)

    def say(msg):
        raise RuntimeError("panel destroyed")

    shot.st["say"] = say
    ps = new_set()
    p = ps.panels[0]
    clip = LiveClip()
    clip.warning = "창이 닫혔습니다"
    p.mode, p.clip, p.vsrc, p.vnew = 7, clip, media.VideoSource(1, 30.0), True
    shot(ps)
    assert p.mode == 7 and "창이 닫혔습니다" in capsys.readouterr().out  # a failing status line is not a media error
    rg.report_error(shot.st, p, RuntimeError("boom"))
    rg.release_panel(p)
