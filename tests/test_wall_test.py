import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import wall_test as wt  # noqa: E402


def test_args_defaults():
    a = wt.parse_args([])
    assert (a.monitor, a.mode, a.seconds, a.force) == (None, 1, 120.0, False)


def test_args_custom():
    a = wt.parse_args(["--monitor", "2", "--mode", "5", "--seconds", "10", "--force"])
    assert (a.monitor, a.mode, a.seconds, a.force) == (2, 5, 10.0, True)


def test_args_bad_mode():
    with pytest.raises(SystemExit):
        wt.parse_args(["--mode", "8"])


def test_default_is_last_non_primary():
    assert wt.select_monitor(3, 0) == 2
    assert wt.select_monitor(3, 2) == 1
    assert wt.select_monitor(2, 1) == 0


def test_explicit_primary_refused_unless_force():
    with pytest.raises(ValueError):
        wt.select_monitor(2, 0, requested=0)
    assert wt.select_monitor(2, 0, requested=0, force=True) == 0
    assert wt.select_monitor(2, 0, requested=1) == 1


def test_single_monitor_refuses():
    with pytest.raises(ValueError):
        wt.select_monitor(1, 0)
    assert wt.select_monitor(1, 0, force=True) == 0


def test_out_of_range():
    with pytest.raises(ValueError):
        wt.select_monitor(2, 0, requested=5)


def test_glsl_and_uniforms():
    assert wt.VERT.strip() and wt.FRAG.strip()
    for u in wt.UNIFORMS:
        assert u in wt.FRAG
    assert "in_pos" in wt.VERT


def test_mode_table_complete():
    assert sorted(wt.MODES) == [1, 2, 3, 4, 5, 6, 7]
    for mid, desc in wt.MODES.values():
        assert desc and f"u_mode == {mid}" in wt.FRAG


def test_primary_index_found_when_glfw_returns_distinct_pointer_objects():
    """glfw returns a NEW ctypes pointer object per call; == compares identity, not address.
    Regression for: ValueError: <glfw.LP__GLFWmonitor ...> is not in list."""
    import ctypes

    class Mon(ctypes.Structure):
        _fields_ = [("x", ctypes.c_int)]

    bufs = [Mon(), Mon(), Mon()]
    mons = [ctypes.pointer(b) for b in bufs]          # what get_monitors() returns
    primary = ctypes.pointer(bufs[1])                 # what get_primary_monitor() returns: same monitor, new object
    assert primary not in mons                        # the trap: plain list.index would raise
    assert wt.primary_index(mons, primary) == 1


def test_primary_index_missing_raises_clear_error():
    import ctypes

    class Mon(ctypes.Structure):
        _fields_ = [("x", ctypes.c_int)]

    a, b = Mon(), Mon()
    with pytest.raises(ValueError, match="primary monitor"):
        wt.primary_index([ctypes.pointer(a)], ctypes.pointer(b))


def test_args_mode_7():
    assert wt.parse_args(["--mode", "7"]).mode == 7
    assert "rain" in wt.MODES[7][1]


def _render(ctx, prog, vao, t, w=256, h=144):
    import numpy as np

    fbo = ctx.simple_framebuffer((w, h), dtype="f4")
    fbo.use()
    prog["u_res"].value = (float(w), float(h))
    prog["u_time"].value = t
    prog["u_mode"].value = 7
    vao.render(5)  # TRIANGLE_STRIP
    return np.frombuffer(fbo.read(components=3, dtype="f4"), dtype="f4").reshape(h, w, 3)


def test_rain_shader_renders():
    import numpy as np

    mgl = pytest.importorskip("moderngl")
    try:
        ctx = mgl.create_standalone_context(backend="egl")
    except Exception as e:  # no EGL / GPU in this environment
        pytest.skip(f"no headless GL context: {e}")
    prog = ctx.program(vertex_shader=wt.VERT, fragment_shader=wt.FRAG)  # (a) compiles
    vbo = ctx.buffer(np.array([-1, -1, 1, -1, -1, 1, 1, 1], dtype="f4").tobytes())
    vao = ctx.vertex_array(prog, [(vbo, "2f", "in_pos")])
    a, b = _render(ctx, prog, vao, 5.0), _render(ctx, prog, vao, 20.0)
    assert np.isfinite(a).all() and np.isfinite(b).all()           # (e)
    lum = a.mean(axis=2)
    assert lum.std() > 0.005                                         # (b) not uniform
    assert lum.mean() < 0.25 and lum.max() > 0.5                     # (c) dark, bright highlights
    assert np.abs(a - b).max() > 0.1                                 # (d) animated
