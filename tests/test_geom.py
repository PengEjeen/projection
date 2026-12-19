import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import geom  # noqa: E402

W, H = 1280, 720


def grid(cols=5, rows=4):
    return geom.Grid(W, H, cols, rows)


def test_points_in_rect_any_corner_order_inclusive():
    g = grid(3, 3)
    x = g.points.reshape(-1, 2)
    r = (x[1, 0], x[1, 1], x[4, 0], x[4, 1])
    assert geom.points_in_rect(g.points, r) == [1, 4]
    assert geom.points_in_rect(g.points, (0, 0, W, H)) == list(range(9))
    assert geom.points_in_rect(g.points, (W, H, 0, 0)) == list(range(9))
    assert geom.points_in_rect(g.points, (-5, -5, -1, -1)) == []


def test_move_points_clamps_group_as_one_and_keeps_shape():
    g = grid()
    idx = [0, 1, 5, 6]
    before = g.points.reshape(-1, 2)[idx]
    q = geom.move_points(g.points, idx, -10_000, 30, W, H)
    after = q.reshape(-1, 2)[idx]
    assert after[:, 0].min() == 0 and np.allclose(after - after[0], before - before[0])
    assert np.allclose(after[:, 1] - before[:, 1], 30)  # y not affected by x clamp
    assert np.allclose(g.points.reshape(-1, 2)[idx], before)  # input untouched
    q = geom.move_points(g.points, idx, 5, 10_000, W, H)
    assert q.reshape(-1, 2)[idx][:, 1].max() == H
    assert np.array_equal(geom.move_points(g.points, [], 5, 5, W, H), g.points)


def test_selection_ops():
    g = grid()
    assert g.selset == [0] and g.sel == 0
    g.select_only(7)
    assert g.selset == [7] and g.sel == 7
    g.toggle(8)
    g.toggle(2)
    assert g.selset == [7, 8, 2] and g.sel == 2
    g.toggle(2)
    assert g.selset == [7, 8] and g.sel == 8
    g.sel = 3  # the old single-select assignment
    assert g.selset == [3]
    g.select_all()
    assert len(g.selset) == 20
    g.clear_selection()
    assert g.selset == []
    g.select_row(1)
    assert g.selset == [5, 6, 7, 8, 9]
    g.select_col(0, add=True)
    assert g.selset == [5, 6, 7, 8, 9, 0, 10, 15]
    g.clear_selection()
    p = g.points.reshape(-1, 2)
    g.add_rect((p[6, 0] - 1, p[6, 1] - 1, p[12, 0] + 1, p[12, 1] + 1))
    assert g.selset == [6, 7, 11, 12]
    g.add_rect((0, 0, W * 0.1, H * 0.1), replace=True)
    assert g.selset == [0]


def test_corner_mode_limits_selection_to_four():
    g = grid()
    g.select_all()
    g.toggle_corner()
    assert sorted(g.selset) == sorted(g.corners()) and len(g.selset) == 4
    g.select_all()
    assert len(g.selset) == 4
    g.select_only(7)
    g.toggle(7)
    g.add_rect((0, 0, W, H), replace=True)
    assert len(g.selset) == 4 and all(i in g.corners() for i in g.selset)
    g.select_row(1)
    assert g.selset == []
    g.select_col(0)
    assert g.selset == [0, 15]


def test_corner_mode_with_interior_selection_falls_back():
    g = grid()
    g.select_only(7)
    g.toggle_corner()
    assert g.selset == [0] and g.sel == 0


def test_move_selected_group_and_corner_mode():
    g = grid()
    g.select_all()
    g.move_selected(-5000, 0)
    assert g.points[..., 0].min() == 0 and np.isclose(g.points[0, 1, 0] - g.points[0, 0, 0], W * 0.84 / 4)
    g = grid()
    g.toggle_corner()
    g.select_all()
    g.move_selected(10, 20)
    assert np.allclose(g.points, geom.corner_interp(g.points))


def test_view_fit_letterbox():
    v = geom.View(1920, 1080, 800, 800)
    assert v.scale == pytest.approx(800 / 1920) and v.ox == 0 and v.oy == pytest.approx((800 - 450) / 2)
    assert v.to_canvas(0, 0) == pytest.approx((0, 175)) and v.to_canvas(1920, 1080) == pytest.approx((800, 625))
    v.resize(1600, 450)
    assert v.scale == pytest.approx(450 / 1080) and v.ox == pytest.approx((1600 - 800) / 2) and v.oy == 0
    sx, sy = v.to_screen(*v.to_canvas(333, 222))
    assert (sx, sy) == pytest.approx((333, 222))


def test_view_zoom_keeps_point_under_cursor():
    v = geom.View(1920, 1080, 960, 540)
    for cx, cy, f in ((480, 270, 2), (100, 400, 1.5), (900, 30, 3)):
        p = v.to_screen(cx, cy)
        v.zoom_at(cx, cy, f)
        assert v.to_screen(cx, cy) == pytest.approx(p)
    assert v.zoom == 8
    v.zoom_at(480, 270, 100)
    assert v.zoom == 8
    v.zoom_at(480, 270, 1e-6)
    assert v.zoom == 1 and v.ox == 0 and v.oy == 0


def test_view_zoom_in_letterboxed_canvas_and_pan_clamp():
    v = geom.View(1920, 1080, 800, 800)
    cx, cy = 400, 400
    p = v.to_screen(cx, cy)
    v.zoom_at(cx, cy, 4)
    assert v.to_screen(cx, cy) == pytest.approx(p)
    v.pan(1e6, 1e6)
    assert v.ox == 0 and v.oy == 0
    v.pan(-1e6, -1e6)
    assert v.ox == pytest.approx(800 - 1920 * v.scale) and v.oy == pytest.approx(800 - 1080 * v.scale)
    v.reset()
    assert v.zoom == 1 and v.to_canvas(0, 0) == pytest.approx((0, 175))


def test_eval_patch_matches_a_plain_matmul_reference():
    rng = np.random.default_rng(3)
    pts = rng.uniform(0, 1000, (4, 5, 2))
    wv, wu = geom._cr_weights(4, geom.SUBDIV), geom._cr_weights(5, geom.SUBDIV)
    pp = geom._pad(geom._pad(pts, 0), 1)
    ref = np.stack([wv @ pp[..., d] @ wu.T for d in range(2)], axis=-1).reshape(-1, 2)  # [v,u,d] = Wv . P_d . Wu^T
    assert np.allclose(geom.eval_patch(pts)[0], ref, atol=1e-9, rtol=0)
