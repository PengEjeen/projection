"""One-time generator of tests/data/golden_render.npz: default-look renders made with the PRE-WP4 shader/draw code
(opaque draw_panel + draw_overlay). tests/test_render_gl.py re-renders the same scenes with the new code and requires
np.array_equal. Re-running this file with new code only re-baselines the golden; do that on purpose, never to make a test pass.
Run: python tests/data/make_golden.py  (headless EGL)."""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import panels as pn  # noqa: E402
import render_gl as rg  # noqa: E402

W, H = 96, 54
SCENES = ["m1", "m2", "m3", "m4", "m5", "m6", "overlap", "video", "overlay"]


def build_scene(ctx, name):
    ps = pn.PanelSet(W, H)
    p = ps.add()
    if name.startswith("m") and name[1:].isdigit():
        p.mode = int(name[1:])
    elif name == "overlap":
        p.mode = 3
        q = ps.add()
        q.mode = 6
        q.grid.points = q.grid.points * 0.6 + (30, 12)
    elif name == "video":
        frame = np.zeros((6, 8, 3), np.uint8)
        frame[:3, :4], frame[:3, 4:], frame[3:, :4], frame[3:, 4:] = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)
        p.mode, p.tex = 7, rg.new_video_texture(ctx, 8, 6)
        rg.upload_frame(p.tex, frame)
    elif name == "overlay":
        p.mode = 3
    return ps


def read(fbo):
    return np.frombuffer(fbo.read(components=3), np.uint8).reshape(H, W, 3)[::-1].copy()


def render_old(ctx, name, t=1.7):
    prog = ctx.program(vertex_shader=rg.VERT, fragment_shader=rg.FRAG)
    ovl = ctx.program(vertex_shader=rg.OVL_VERT, fragment_shader=rg.OVL_FRAG)
    ctx.enable(ctx.PROGRAM_POINT_SIZE)
    ps = build_scene(ctx, name)
    fbo = ctx.simple_framebuffer((W, H))
    fbo.use()
    fbo.clear(0.0, 0.0, 0.0)
    for p in ps.panels:
        rg.ensure_gl(ctx, prog, ovl, p, W, H)
        rg.draw_panel(ctx, prog, p, t, W / H)
    if name == "overlay":
        rg.draw_overlay(ctx, ovl, ps.selected, True, True)
    return read(fbo)


if __name__ == "__main__":
    import moderngl
    ctx = moderngl.create_standalone_context(backend="egl")
    out = {n: render_old(ctx, n) for n in SCENES}
    np.savez_compressed(os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden_render.npz"), **out)
    for n, a in out.items():
        print(n, a.shape, int(a.sum()))
    sys.stdout.flush()
    os._exit(0)  # a live EGL context segfaults at interpreter exit
