import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import make_window_video as mw  # noqa: E402

W, H, SECS, FPS = 320, 180, 4, 24


def test_args_defaults():
    a = mw.parse_args([])
    assert (a.width, a.height, a.fps, a.seconds) == (1280, 720, 24, 20)
    assert a.out == "out/videos/window_rain.mp4" and a.preview is None
    assert a.window_frame == "on" and a.panes == (2, 2) and a.preset == "landscape"


def test_args_presets():
    d = mw.parse_args(["--preset", "door"])
    assert (d.width, d.height, d.seconds, d.panes) == (576, 1280, 20, (2, 4))
    assert d.out == "out/videos/window_rain_door.mp4"
    assert abs(d.width / d.height - 0.45) < 1e-9
    o = mw.parse_args(["--preset", "door", "--panes", "1x1", "--out", "x.mp4", "--window-frame", "off"])
    assert o.panes == (1, 1) and o.out == "x.mp4" and o.window_frame == "off"
    assert mw.parse_args(["--preset", "landscape"]).out == "out/videos/window_rain.mp4"


def test_args_custom():
    a = mw.parse_args(["--width", "640", "--height", "360", "--fps", "12", "--seconds", "5",
                       "--out", "x.mp4", "--preview", "3"])
    assert (a.width, a.height, a.fps, a.seconds, a.out, a.preview) == (640, 360, 12, 5, "x.mp4", 3)


def test_args_reject_bad():
    with pytest.raises(SystemExit):
        mw.parse_args(["--seconds", "0"])
    with pytest.raises(SystemExit):
        mw.parse_args(["--fps", "x"])
    for bad in (["--panes", "0x2"], ["--panes", "2"], ["--panes", "axb"], ["--panes", "2x99"],
                ["--window-frame", "maybe"], ["--preset", "wall"]):
        with pytest.raises(SystemExit):
            mw.parse_args(bad)


@pytest.fixture(scope="module")
def rend():
    mgl = pytest.importorskip("moderngl")
    try:
        mgl.create_standalone_context(backend="egl").release()
    except Exception as e:
        pytest.skip(f"no headless EGL context: {e}")
    r = mw.Renderer(W, H, SECS)
    yield r
    r.close()


def lum(f):
    return f.astype("f4").mean(axis=2) / 255.0


def test_render_look(rend):
    f = rend.render(1.3)
    assert f.shape == (H, W, 3) and f.dtype == np.uint8
    l = lum(f)
    assert l.std() > 0.02
    assert 0.03 < l.mean() < 0.35
    assert f.max() / 255.0 > 0.7
    assert np.isfinite(f.astype("f4")).all()
    assert np.abs(f.astype("i2") - rend.render(2.9).astype("i2")).max() > 30


def test_loop_seamless(rend):
    a, b = rend.render(0.0), rend.render(float(SECS))
    assert np.abs(a.astype("i2") - b.astype("i2")).max() <= 2
    # last frame -> first frame step is no bigger than a normal step
    last = rend.render(SECS - 1 / FPS)
    normal = rend.render(1 / FPS)
    d_wrap = np.abs(last.astype("f4") - a).mean()
    d_norm = np.abs(a.astype("f4") - normal).mean()
    assert d_wrap < 2 * d_norm + 1.0


def _regions(l, fw_px):
    h, w = l.shape
    frame = l[h // 3: 2 * h // 3, 1: max(2, int(fw_px * 0.8))]           # left frame strip
    sky = l[int(h * 0.16): int(h * 0.30), int(w * 0.25): int(w * 0.40)]   # dark sky inside a pane
    return frame, sky


def test_frame_visible(rend):
    f = rend.render(1.3)
    frame, sky = _regions(lum(f), 0.06 * H)
    assert frame.mean() > sky.mean() + 0.1
    assert 0.2 < frame.mean() < 0.6
    assert frame.max() < 0.95  # not clipping
    mull = lum(f)[int(H * 0.16): int(H * 0.30), W // 2 - 1: W // 2 + 2]  # vertical mullion
    assert mull.mean() > sky.mean() + 0.1


def test_frame_off_has_no_frame():
    pytest.importorskip("moderngl")
    r = mw.Renderer(W, H, SECS, frame=False)
    try:
        frame, sky = _regions(lum(r.render(1.3)), 0.06 * H)
    finally:
        r.close()
    assert frame.mean() < 0.2


def test_portrait_render_and_loop():
    pytest.importorskip("moderngl")
    pw, ph = 144, 320
    r = mw.Renderer(pw, ph, SECS, frame=True, panes=(2, 4))
    try:
        f = r.render(1.3)
        assert f.shape == (ph, pw, 3) and abs(pw / ph - 0.45) < 0.01
        assert np.isfinite(f.astype("f4")).all()
        l = lum(f)
        assert l.std() > 0.02
        frame, sky = _regions(l, 0.06 * pw)
        assert frame.mean() > sky.mean() + 0.1
        assert np.abs(r.render(0.0).astype("i2") - r.render(float(SECS)).astype("i2")).max() <= 2
    finally:
        r.close()
