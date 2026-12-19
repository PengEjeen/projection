import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import play_video as pv  # noqa: E402


def test_args_defaults():
    a = pv.parse_args(["v.mp4"])
    assert (a.video, a.monitor, a.force, a.fit, a.loop) == ("v.mp4", None, False, None, True)  # None = contain (stretch when warping)
    assert (a.seconds, a.fps, a.start_delay) == (600.0, None, 2.0)


def test_args_custom():
    a = pv.parse_args(["v.mp4", "--monitor", "1", "--force", "--fit", "cover", "--no-loop",
                       "--seconds", "5", "--fps", "12.5", "--start-delay", "0"])
    assert (a.monitor, a.force, a.fit, a.loop, a.seconds, a.fps, a.start_delay) == (
        1, True, "cover", False, 5.0, 12.5, 0.0)


def test_args_bad_fit_and_missing_video():
    with pytest.raises(SystemExit):
        pv.parse_args(["v.mp4", "--fit", "zoom"])
    with pytest.raises(SystemExit):
        pv.parse_args([])


def test_fit_contain_letterbox():
    assert pv.fit_rect(640, 360, 1280, 720, "contain") == (0, 0, 1280, 720)
    assert pv.fit_rect(640, 480, 1280, 720, "contain") == (160, 0, 960, 720)   # pillarbox
    assert pv.fit_rect(1280, 360, 1280, 720, "contain") == (0, 180, 1280, 360)  # letterbox


def test_fit_cover_overflows():
    assert pv.fit_rect(640, 480, 1280, 720, "cover") == (0, -120, 1280, 960)
    assert pv.fit_rect(1280, 360, 1280, 720, "cover") == (-640, 0, 2560, 720)


def test_fit_stretch():
    assert pv.fit_rect(640, 480, 1280, 720, "stretch") == (0, 0, 1280, 720)


def test_frame_index_loop():
    assert pv.frame_index(0.0, 10, 5, True) == 0
    assert pv.frame_index(0.25, 10, 5, True) == 2
    assert pv.frame_index(0.5, 10, 5, True) == 0      # wraps
    assert pv.frame_index(1.37, 10, 5, True) == 3
    assert pv.frame_index(-1.0, 10, 5, True) == 0     # before start clamps


def test_frame_index_no_loop_ends():
    assert pv.frame_index(0.45, 10, 5, False) == 4
    assert pv.frame_index(0.5, 10, 5, False) is None


def test_predecode_limit():
    assert pv.should_predecode(100, 640, 360, limit=300e6)       # ~69 MB
    assert not pv.should_predecode(2000, 1280, 720, limit=300e6)  # ~5.5 GB


def test_monitor_safety_reused():
    assert pv.select_monitor(3, 0) == 2
    with pytest.raises(ValueError):
        pv.select_monitor(2, 0, requested=0)
    with pytest.raises(ValueError):
        pv.select_monitor(1, 0)
    assert pv.select_monitor(2, 0, requested=0, force=True) == 0


# ---- warp: --grid / --corners ----

import json  # noqa: E402

import numpy as np  # noqa: E402

QUAD = [(100.0, 80.0), (700.0, 120.0), (650.0, 500.0), (120.0, 450.0)]   # TL TR BR BL, y down


def test_parse_corners_valid():
    assert pv.parse_corners("100,80;700,120;650,500;120,450") == QUAD
    assert pv.parse_corners(" 1.5, 2 ; 10,2;10,9 ;1.5,9 ")[0] == (1.5, 2.0)


@pytest.mark.parametrize("bad", ["", "1,2;3,4;5,6", "0,0;9,0;9,9;0,9;5,5", "a,b;1,1;2,2;3,3",
                                 "0,0;9,0;9,9;0", "0,0;9,0;9,nan;0,9", "0,0,1;9,0;9,9;0,9"])
def test_parse_corners_rejects_bad_text(bad):
    with pytest.raises(ValueError):
        pv.parse_corners(bad)


def test_parse_corners_rejects_wrong_order_and_degenerate():
    with pytest.raises(ValueError, match="top-left, top-right, bottom-right, bottom-left"):
        pv.parse_corners("0,0;0,9;9,9;9,0")            # counter-clockwise
    with pytest.raises(ValueError):
        pv.parse_corners("0,0;9,9;9,0;0,9")            # bow-tie
    with pytest.raises(ValueError, match="collinear|degenerate"):
        pv.parse_corners("0,0;4,0;9,0;0,9")            # three on a line
    with pytest.raises(ValueError):
        pv.parse_corners("0,0;5,0;5,0;0,5")            # repeated point


def test_homography_maps_unit_square_corners():
    H = pv.solve_homography(QUAD)
    for (u, v), want in zip([(0, 0), (1, 0), (1, 1), (0, 1)], QUAD):
        assert pv.apply_homography(H, u, v) == pytest.approx(want, abs=1e-6)


def test_homography_round_trip_and_perspective():
    H = pv.solve_homography(QUAD)
    x, y = pv.apply_homography(H, 0.5, 0.5)
    bil = np.mean(QUAD, axis=0)
    assert (x, y) != pytest.approx(tuple(bil), abs=1e-3)       # not the bilinear centre
    u, v = pv.apply_homography(np.linalg.inv(H), x, y)
    assert (u, v) == pytest.approx((0.5, 0.5), abs=1e-9)


def test_homography_identity_for_axis_aligned_rect():
    H = pv.solve_homography([(0, 0), (200, 0), (200, 100), (0, 100)])
    assert pv.apply_homography(H, 0.25, 0.5) == pytest.approx((50, 50))


def test_args_warp_defaults_and_exclusion(capsys):
    a = pv.parse_args(["v.mp4"])
    assert (a.grid, a.corners, a.fit) == (None, None, None)
    a = pv.parse_args(["v.mp4", "--corners", "100,80;700,120;650,500;120,450"])
    assert a.corners == QUAD
    assert pv.parse_args(["v.mp4", "--grid", "g.json"]).grid == "g.json"
    with pytest.raises(SystemExit):
        pv.parse_args(["v.mp4", "--grid", "g.json", "--corners", "0,0;9,0;9,9;0,9"])
    with pytest.raises(SystemExit):
        pv.parse_args(["v.mp4", "--corners", "0,0;0,9;9,9;9,0"])


def _grid_file(tmp_path, w=1280, h=720, cols=3, rows=2, pts=None):
    from grid_map import grid_layout, save_points
    p = tmp_path / "g.json"
    save_points(str(p), grid_layout(w, h, cols, rows) if pts is None else pts, w, h)
    return str(p)


def test_load_grid_ok(tmp_path):
    pts = pv.load_grid(_grid_file(tmp_path), 1280, 720)
    assert pts.shape == (2, 3, 2)


def _panels_file(tmp_path, w=1280, h=720):
    import panels
    ps = panels.PanelSet(w, h)
    for _ in range(3):
        ps.add()
    ps.panels[0].visible = False
    ps.panels[2].grid.points = ps.panels[2].grid.points + 7
    f = str(tmp_path / "panels.json")
    ps.save(f)
    return f, ps


def test_load_grid_schema2_first_visible_or_named(tmp_path):
    f, ps = _panels_file(tmp_path)
    assert np.allclose(pv.load_grid(f, 1280, 720), ps.panels[1].grid.points)  # first VISIBLE panel
    assert np.allclose(pv.load_grid(f, 1280, 720, "Panel 3"), ps.panels[2].grid.points)
    assert np.allclose(pv.load_grid(f, 1280, 720, "Panel 1"), ps.panels[0].grid.points)  # hidden is allowed by name
    with pytest.raises(ValueError, match="Panel 1.*Panel 2.*Panel 3"):
        pv.load_grid(f, 1280, 720, "nope")
    with pytest.raises(ValueError, match="screen size mismatch"):
        pv.load_grid(f, 1920, 1080)
    for p in ps.panels:
        p.visible = False
    ps.save(f)
    with pytest.raises(ValueError, match="visible"):
        pv.load_grid(f, 1280, 720)


def test_load_grid_schema3_and_v1(tmp_path):
    f, ps = _panels_file(tmp_path)  # saved by PanelSet.save, so schema 4
    assert json.load(open(f))["schema"] == 4
    assert np.allclose(pv.load_grid(f, 1280, 720), ps.panels[1].grid.points)
    assert np.allclose(pv.load_grid(f, 1280, 720, "Panel 3"), ps.panels[2].grid.points)
    d = json.load(open(f))
    d["schema"] = 5
    (tmp_path / "new.json").write_text(json.dumps(d))
    with pytest.raises(ValueError, match="newer version"):
        pv.load_grid(str(tmp_path / "new.json"), 1280, 720)
    d["schema"] = 2  # schema 2 = no look/global keys; extra keys are ignored
    (tmp_path / "v2.json").write_text(json.dumps(d))
    assert np.allclose(pv.load_grid(str(tmp_path / "v2.json"), 1280, 720), ps.panels[1].grid.points)
    assert pv.load_grid(_grid_file(tmp_path), 1280, 720).shape[-1] == 2  # v1 single grid


def test_panel_option():
    assert pv.parse_args(["v.mp4", "--grid", "g.json"]).panel is None
    assert pv.parse_args(["v.mp4", "--grid", "g.json", "--panel", "Door"]).panel == "Door"


def test_load_grid_refusals(tmp_path):
    f = _grid_file(tmp_path)
    with pytest.raises(ValueError, match="screen size mismatch"):
        pv.load_grid(f, 1920, 1080)
    with pytest.raises(ValueError, match="file not found"):
        pv.load_grid(str(tmp_path / "nope.json"), 1280, 720)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(ValueError, match="cannot read"):
        pv.load_grid(str(bad), 1280, 720)
    d = json.loads(open(f).read())
    d["points"] = d["points"][:-1]
    bad.write_text(json.dumps(d))
    with pytest.raises(ValueError, match="bad points"):
        pv.load_grid(str(bad), 1280, 720)


def test_grid_mesh_covers_uv_and_counts(tmp_path):
    from grid_map import SUBDIV
    pts = pv.load_grid(_grid_file(tmp_path), 1280, 720)
    clip, uv, idx = pv.grid_mesh(pts, 1280, 720)
    nv = ((2 - 1) * SUBDIV + 1) * ((3 - 1) * SUBDIV + 1)
    assert clip.shape == (nv, 4) and uv.shape == (nv, 2)
    assert idx.size == (SUBDIV * 2 * SUBDIV) * 6 and idx.max() < nv
    assert (uv.min(0) == 0).all() and (uv.max(0) == 1).all()
    assert (clip[:, 3] == 1).all()
    assert clip[:, 0].min() > -1 and clip[:, 0].max() < 1    # inset grid, ndc


def test_corners_mesh_counts():
    clip, uv, idx = pv.corners_mesh(QUAD, 800, 600)
    assert clip.shape == (4, 4) and uv.shape == (4, 2) and idx.size == 6
    assert uv.tolist() == [[0, 0], [1, 0], [0, 1], [1, 1]]
    # perspective-correct: w differs per vertex for a tilted quad, and clip/w is the target ndc
    assert len(set(np.round(clip[:, 3], 6))) > 1
    x, y = QUAD[0]
    assert clip[0, :2] / clip[0, 3] == pytest.approx((x / 800 * 2 - 1, 1 - y / 600 * 2))


def test_fit_uv_rect():
    assert pv.fit_uv(640, 360, 16 / 9, "stretch") == (0, 0, 1, 1)
    assert pv.fit_uv(640, 360, 16 / 9, "contain") == pytest.approx((0, 0, 1, 1), abs=1e-3)
    ox, oy, rw, rh = pv.fit_uv(640, 480, 16 / 9, "contain")    # pillarbox
    assert (oy, rh) == (0, 1) and rw == pytest.approx(0.75, abs=1e-3) and ox == pytest.approx(0.125, abs=1e-3)


# ---- headless GL render ----

def _gl():
    mgl = pytest.importorskip("moderngl")
    try:
        return mgl, mgl.create_standalone_context(backend="egl")
    except Exception as e:  # no EGL / driver
        pytest.skip(f"no headless GL: {e}")


def _render(ctx, mgl, clip, uv, idx, W, H, fit_rect=(0, 0, 1, 1)):
    sw, sh = 256, 128
    img = np.zeros((sh, sw, 3), "u1")
    img[..., 0] = np.linspace(0, 255, sw)[None, :]      # R = u
    img[..., 1] = np.linspace(0, 255, sh)[:, None]      # G = v (row 0 = top)
    img[..., 2] = 40
    tex = ctx.texture((sw, sh), 3, img.tobytes())
    tex.filter = (mgl.LINEAR, mgl.LINEAR)
    tex.repeat_x = tex.repeat_y = False
    tex.use(0)
    prog = ctx.program(vertex_shader=pv.WARP_VERT, fragment_shader=pv.WARP_FRAG)
    prog["u_tex"].value = 0
    prog["u_fit"].value = fit_rect
    vao = ctx.vertex_array(prog, [(ctx.buffer(clip.astype("f4").tobytes()), "4f", "in_pos"),
                                  (ctx.buffer(uv.astype("f4").tobytes()), "2f", "in_uv")],
                           ctx.buffer(idx.astype("u4").tobytes()))
    fbo = ctx.simple_framebuffer((W, H))
    fbo.use()
    ctx.clear(0, 0, 0)
    vao.render(mgl.TRIANGLES)
    out = np.frombuffer(fbo.read(components=3), "u1").reshape(H, W, 3)[::-1]
    return out


def test_gl_corners_render():
    mgl, ctx = _gl()
    try:
        W, H = 800, 600
        quad = [(100, 80), (700, 120), (650, 500), (120, 450)]
        out = _render(ctx, mgl, *pv.corners_mesh(quad, W, H), W, H)
    finally:
        ctx.release()
    assert out[10, 10].tolist() == [0, 0, 0] and out[590, 790].tolist() == [0, 0, 0]
    assert out[300, 5].tolist() == [0, 0, 0] and out[300, 790].tolist() == [0, 0, 0]
    # centre pixel = image of (0.5,0.5): perspective-correct, so uv(0.5,0.5) -> R~G~127
    H3 = pv.solve_homography(quad)
    cx, cy = pv.apply_homography(H3, 0.5, 0.5)
    r, g, b = (int(c) for c in out[int(cy), int(cx)])
    assert abs(r - 127) <= 4 and abs(g - 127) <= 4 and b == 40
    # near each target corner the colour is the matching texture corner
    for (x, y), (er, eg) in zip(quad, [(0, 0), (255, 0), (255, 255), (0, 255)]):
        # step 2 px inside toward the centre
        px = int(round(x + (2 if x < W / 2 else -2)))
        py = int(round(y + (2 if y < H / 2 else -2)))
        r, g, _ = (int(c) for c in out[py, px])
        assert abs(r - er) <= 8 and abs(g - eg) <= 8, (x, y, r, g)
    # corner pixel sits at its target within 2 px: lit at 2px inside, black 3px outside
    assert out[82, 102].any() and not out[76, 96].any()


def test_gl_grid_render_black_outside_and_fit_pillarbox(tmp_path):
    mgl, ctx = _gl()
    try:
        W, H = 640, 360
        pts = pv.load_grid(_grid_file(tmp_path, W, H, 3, 3), W, H)
        clip, uv, idx = pv.grid_mesh(pts, W, H)
        full = _render(ctx, mgl, clip, uv, idx, W, H)
        pill = _render(ctx, mgl, clip, uv, idx, W, H, fit_rect=pv.fit_uv(640, 480, W / H, "contain"))
    finally:
        ctx.release()
    assert full[5, 5].tolist() == [0, 0, 0]                       # outside the inset grid
    assert full[180, 320].any()
    assert pill[180, 320].any()
    assert pill[180, 60].tolist() == [0, 0, 0] and full[180, 60].any()   # pillar bars inside the grid are black
