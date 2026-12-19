"""Loop a video fullscreen on the projector monitor only (glfw + moderngl + cv2). Native Windows Python.

--grid FILE warps it onto a grid_map alignment; --corners "x,y;..." onto a flat quad (perspective-correct).

Output only, no keyboard needed: quit with --seconds or Ctrl+C in the console (Esc/q only with focus).
Never opens on the primary monitor unless --force. See README_play_video.md.
"""
import argparse
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np  # noqa: E402
from grid_map import eval_patch  # noqa: E402
from panels import PanelSet  # noqa: E402
from wall_test import primary_index, select_monitor  # noqa: E402,F401  (monitor-safety helpers)

VERT = """#version 330
in vec2 in_pos;
out vec2 v_uv;
void main() {
    v_uv = vec2(in_pos.x * 0.5 + 0.5, 0.5 - in_pos.y * 0.5);   // row 0 of the frame is the top
    gl_Position = vec4(in_pos, 0.0, 1.0);
}
"""

FRAG = """#version 330
uniform sampler2D u_tex;
in vec2 v_uv;
out vec4 f_color;
void main() { f_color = vec4(texture(u_tex, v_uv).rgb, 1.0); }
"""

# Warp path: clip-space position (w != 1 gives perspective-correct interpolation for --corners) + source uv.
WARP_VERT = """#version 330
in vec4 in_pos;
in vec2 in_uv;   // v down: row 0 of the frame is v = 0
out vec2 v_uv;
void main() { v_uv = in_uv; gl_Position = in_pos; }
"""

WARP_FRAG = """#version 330
uniform sampler2D u_tex;
uniform vec4 u_fit;   // video rectangle inside source space: x0, y0, w, h
in vec2 v_uv;
out vec4 f_color;
void main() {
    vec2 t = (v_uv - u_fit.xy) / u_fit.zw;
    if (t.x < 0.0 || t.x > 1.0 || t.y < 0.0 || t.y > 1.0) discard;   // bars stay black
    f_color = vec4(texture(u_tex, t).rgb, 1.0);
}
"""

PREDECODE_LIMIT = 300e6  # bytes


CORNER_ORDER = "top-left, top-right, bottom-right, bottom-left"


def check_quad(quad):
    """Raise ValueError unless quad (TL, TR, BR, BL; y down) is a convex, non-degenerate, clockwise-on-screen quad."""
    q = np.asarray(quad, dtype=float)
    if q.shape != (4, 2) or not np.isfinite(q).all():
        raise ValueError("need 4 finite x,y corners")
    e = np.roll(q, -1, axis=0) - q
    n = np.roll(e, -1, axis=0)
    cross = e[:, 0] * n[:, 1] - e[:, 1] * n[:, 0]
    scale = np.linalg.norm(e, axis=1) * np.linalg.norm(n, axis=1)
    if (scale == 0).any() or (np.abs(cross) <= 1e-6 * scale).any():
        raise ValueError("degenerate corners: repeated or collinear points")
    if (cross < 0).all():
        raise ValueError(f"corners go counter-clockwise; order must be {CORNER_ORDER}")
    if (cross < 0).any():
        raise ValueError(f"corners are not a convex quad; order must be {CORNER_ORDER}")


def parse_corners(text):
    """'x1,y1;x2,y2;x3,y3;x4,y4' -> [(x, y)] x4 (TL, TR, BR, BL, projector px); ValueError if bad."""
    parts = text.split(";")
    if len(parts) != 4:
        raise ValueError(f"need 4 corners x,y separated by ';', got {len(parts)}")
    quad = []
    for p in parts:
        xy = p.split(",")
        if len(xy) != 2:
            raise ValueError(f"corner must be x,y: {p.strip()!r}")
        try:
            quad.append((float(xy[0]), float(xy[1])))
        except ValueError:
            raise ValueError(f"corner is not a number: {p.strip()!r}")
    check_quad(quad)
    return quad


def _corners_arg(text):
    try:
        return parse_corners(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e))


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("video")
    ap.add_argument("--monitor", type=int, default=None, help="monitor index (see list)")
    ap.add_argument("--force", action="store_true", help="allow the primary monitor")
    ap.add_argument("--fit", choices=("contain", "cover", "stretch"), default=None,
                    help="default contain; stretch with --grid/--corners (video fills the aligned area)")
    ap.add_argument("--grid", default=None, help="panels.json from grid_map: warp the video onto one of its panels")
    ap.add_argument("--panel", default=None, metavar="NAME", help="with --grid: the panel to use (default: first visible)")
    ap.add_argument("--corners", type=_corners_arg, default=None, metavar="x1,y1;x2,y2;x3,y3;x4,y4",
                    help=f"warp onto a flat quad, projector px, order {CORNER_ORDER}")
    ap.add_argument("--loop", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--seconds", type=float, default=600.0, help="auto-quit after N seconds")
    ap.add_argument("--fps", type=float, default=None, help="override the file fps")
    ap.add_argument("--start-delay", type=float, default=2.0, help="seconds of black before playing")
    args = ap.parse_args(argv)
    if args.grid and args.corners:
        ap.error("--grid and --corners are mutually exclusive")
    if args.panel and not args.grid:
        ap.error("--panel needs --grid")
    return args


def fit_rect(sw, sh, dw, dh, fit):
    """Viewport (x, y, w, h) in a dw x dh window; cover overflows (negative origin) and is clipped."""
    if fit == "stretch":
        return (0, 0, dw, dh)
    s = min(dw / sw, dh / sh) if fit == "contain" else max(dw / sw, dh / sh)
    w, h = round(sw * s), round(sh * s)
    return ((dw - w) // 2, (dh - h) // 2, w, h)


def frame_index(elapsed, fps, n, loop):
    """Frame to show at `elapsed` seconds; None once a non-looping video has ended."""
    i = max(0, math.floor(elapsed * fps))
    if loop:
        return i % n
    return i if i < n else None


def solve_homography(quad):
    """3x3 H (h33 = 1) mapping the unit square (0,0),(1,0),(1,1),(0,1) to quad (TL, TR, BR, BL)."""
    check_quad(quad)
    A, b = [], []
    for (u, v), (x, y) in zip([(0, 0), (1, 0), (1, 1), (0, 1)], quad):
        A.append([u, v, 1, 0, 0, 0, -u * x, -v * x])
        A.append([0, 0, 0, u, v, 1, -u * y, -v * y])
        b += [x, y]
    try:
        h = np.linalg.solve(np.array(A, float), np.array(b, float))
    except np.linalg.LinAlgError:
        raise ValueError("degenerate corners: no homography")
    return np.append(h, 1.0).reshape(3, 3)


def apply_homography(H, u, v):
    x, y, w = H @ (u, v, 1.0)
    return float(x / w), float(y / w)


def load_grid(path, w, h, panel=None):
    """Control points from a grid_map file (schema 2 or the old single grid) for a w x h projector.
    Takes the panel named `panel`, else the first visible one. ValueError on refusal or mismatch."""
    ps = PanelSet.load(path, w, h, max_panels=12)
    if panel is not None:
        for p in ps.panels:
            if p.name == panel:
                return p.grid.points
        raise ValueError(f"no panel named {panel!r} in {path}; available: {', '.join(p.name for p in ps.panels)}")
    for p in ps.panels:
        if p.visible:
            return p.grid.points
    raise ValueError(f"no visible panel in {path}; pick one with --panel (available: {', '.join(p.name for p in ps.panels)})")


def _ndc(p, w, h):
    return np.stack([p[:, 0] / w * 2 - 1, 1 - p[:, 1] / h * 2], axis=1)


def grid_mesh(points, w, h):
    """(clip [N,4], uv [N,2] v down, tri idx) for the Catmull-Rom patch through points; uv covers 0..1."""
    verts, uv, idx = eval_patch(points)
    return np.hstack([_ndc(verts, w, h), np.zeros((len(verts), 1)), np.ones((len(verts), 1))]), uv, idx


def corners_mesh(quad, w, h):
    """Two triangles on the quad. clip w = homogeneous w, so GL interpolates perspective-correct (a door, not a bilinear patch)."""
    H = solve_homography(quad)
    uv = np.array([[0, 0], [1, 0], [0, 1], [1, 1]], float)
    hom = (H @ np.column_stack([uv, np.ones(4)]).T).T          # x*, y*, w
    ndc = _ndc(hom[:, :2] / hom[:, 2:], w, h)
    clip = np.column_stack([ndc * hom[:, 2:], np.zeros(4), hom[:, 2]])
    return clip, uv, np.array([0, 1, 2, 1, 3, 2], dtype=np.uint32)


def quad_aspect(quad):
    q = np.asarray(quad, float)
    d = lambda a, b: np.linalg.norm(q[a] - q[b])  # noqa: E731
    return (d(0, 1) + d(3, 2)) / (d(0, 3) + d(1, 2))


def fit_uv(sw, sh, aspect, fit):
    """Video rectangle (x0, y0, w, h) inside unit source space whose aspect is `aspect`; stretch = whole space."""
    if fit == "stretch":
        return (0.0, 0.0, 1.0, 1.0)
    x, y, w, h = fit_rect(sw, sh, round(aspect * 10000), 10000, fit)
    return (x / (aspect * 10000), y / 10000, w / (aspect * 10000), h / 10000)


def should_predecode(n, w, h, limit=PREDECODE_LIMIT):
    return n * w * h * 3 <= limit


def main(argv=None):
    args = parse_args(argv)
    try:
        import cv2
    except ImportError:
        raise SystemExit("opencv missing: run tools\\setup_windows.cmd again")
    import glfw
    import moderngl

    cap = cv2.VideoCapture(args.video)
    if not cap.isOpened():
        raise SystemExit(f"cannot open video: {args.video}")
    sw, sh = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = args.fps or cap.get(cv2.CAP_PROP_FPS)
    if not fps or fps <= 0 or n <= 0 or sw <= 0:
        raise SystemExit("video has no usable fps/frame count/size; pass --fps")

    def rgb(bgr):
        return np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))

    frames = None
    if should_predecode(n, sw, sh):
        frames = []
        while True:
            ok, f = cap.read()
            if not ok:
                break
            frames.append(rgb(f))
        if not frames:
            raise SystemExit("no frames decoded")
        n = len(frames)
        cap.release()
        print(f"pre-decoded {n} frames {sw}x{sh} @ {fps:g} fps")
    else:
        print(f"streaming {n} frames {sw}x{sh} @ {fps:g} fps")
    pos = -1  # streaming: index of the last frame read

    def get_frame(i):
        nonlocal pos, n
        if frames is not None:
            return frames[i]
        if i < pos:                       # looped: rewind
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            pos = -1
        f = None
        while pos < i:                    # skip (drop) up to the target frame
            ok, g = cap.read()
            if not ok:                    # frame count was optimistic: end here
                n = pos + 1
                cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                pos = -1
                return None
            pos += 1
            f = g
        return None if f is None else rgb(f)   # None: already showing frame i

    if not glfw.init():
        raise SystemExit("glfw init failed")
    try:
        mons = glfw.get_monitors()
        primary = primary_index(mons, glfw.get_primary_monitor())
        for i, m in enumerate(mons):
            vm = glfw.get_video_mode(m)
            name = glfw.get_monitor_name(m)
            name = name.decode(errors="replace") if isinstance(name, bytes) else name
            print(f"[{i}] {name} {vm.size.width}x{vm.size.height}{' (primary)' if i == primary else ''}")
        try:
            idx = select_monitor(len(mons), primary, args.monitor, args.force)
        except ValueError as e:
            raise SystemExit(str(e))
        print(f"using monitor {idx}")
        vm = glfw.get_video_mode(mons[idx])
        dw, dh = vm.size.width, vm.size.height
        mesh = None   # (clip, uv, idx) when warping
        if args.grid:
            try:
                pts = load_grid(args.grid, dw, dh, args.panel)
            except ValueError as e:
                raise SystemExit(f"--grid refused: {e}")
            mesh, aspect = grid_mesh(pts, dw, dh), dw / dh
        elif args.corners:
            mesh, aspect = corners_mesh(args.corners, dw, dh), quad_aspect(args.corners)
        glfw.window_hint(glfw.FOCUSED, glfw.FALSE)
        glfw.window_hint(glfw.FOCUS_ON_SHOW, glfw.FALSE)
        glfw.window_hint(glfw.AUTO_ICONIFY, glfw.FALSE)
        glfw.window_hint(glfw.REFRESH_RATE, vm.refresh_rate)
        win = glfw.create_window(dw, dh, "play_video", mons[idx], None)
        if not win:
            raise SystemExit("could not create window")
        glfw.make_context_current(win)
        glfw.swap_interval(1)
        glfw.set_input_mode(win, glfw.CURSOR, glfw.CURSOR_HIDDEN)
        ctx = moderngl.create_context()
        if mesh:
            prog = ctx.program(vertex_shader=WARP_VERT, fragment_shader=WARP_FRAG)
            prog["u_fit"].value = fit_uv(sw, sh, aspect, args.fit or "stretch")
            clip, uv, idx = mesh
            vao = ctx.vertex_array(prog, [(ctx.buffer(clip.astype("f4").tobytes()), "4f", "in_pos"),
                                          (ctx.buffer(uv.astype("f4").tobytes()), "2f", "in_uv")],
                                   ctx.buffer(idx.astype("u4").tobytes()))
            mode = moderngl.TRIANGLES
        else:
            prog = ctx.program(vertex_shader=VERT, fragment_shader=FRAG)
            vbo = ctx.buffer(np.array([-1, -1, 1, -1, -1, 1, 1, 1], dtype="f4").tobytes())
            vao = ctx.vertex_array(prog, [(vbo, "2f", "in_pos")])
            mode = moderngl.TRIANGLE_STRIP
        tex = ctx.texture((sw, sh), 3)
        tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        tex.repeat_x = tex.repeat_y = False
        tex.use(0)
        prog["u_tex"].value = 0
        black = True
        shown = None
        t_start = time.time()
        t_play = t_start + max(0.0, args.start_delay)
        try:
            while not glfw.window_should_close(win):
                now = time.time()
                if now - t_start > args.seconds or glfw.get_key(win, glfw.KEY_ESCAPE) or glfw.get_key(win, glfw.KEY_Q):
                    break
                fw, fh = glfw.get_framebuffer_size(win)
                ctx.viewport = (0, 0, fw, fh)
                ctx.clear(0.0, 0.0, 0.0)
                if now >= t_play:
                    i = frame_index(now - t_play, fps, n, args.loop)
                    if i is None:
                        break
                    if i != shown:
                        f = get_frame(i)
                        if f is not None:
                            tex.write(f.tobytes(), alignment=1)
                            black = False
                        shown = i
                    if not black:
                        if not mesh:
                            ctx.viewport = fit_rect(sw, sh, fw, fh, args.fit or "contain")
                        vao.render(mode)
                glfw.swap_buffers(win)
                glfw.poll_events()
        except KeyboardInterrupt:
            print("interrupted")
    finally:
        glfw.terminate()


if __name__ == "__main__":
    main()
