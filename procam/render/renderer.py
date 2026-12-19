"""Offline renderer. Numpy path (always available) and moderngl path (standalone, no window)."""
from pathlib import Path
import numpy as np
from .camera import gl_projection, clip_to_pixels
from .effects import apply_effect, default_params, validate

try:
    import moderngl
except ImportError:  # numpy path still works
    moderngl = None

SH = Path(__file__).parent / "shaders"
STUB = "vec3 effect(vec3 p, vec3 n, float mask, out float shade) { shade = 0.0; return p; }\n"


def rasterize_np(P, pts, faces, attr, w, h):
    """Perspective-correct triangle fill with z-buffer. attr (N,k) -> ((h,w,k) image, (h,w) coverage)."""
    pix, z, cw = clip_to_pixels(P, pts, w, h)
    attr = np.asarray(attr, float).reshape(len(pts), -1)
    img = np.zeros((h, w, attr.shape[1]))
    zb = np.full((h, w), np.inf)
    for f in faces:
        if (cw[f] <= 0).any():
            continue
        a, b, c = pix[f]
        den = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(den) < 1e-12:
            continue
        x0, x1 = max(int(np.floor(min(a[0], b[0], c[0]))), 0), min(int(np.ceil(max(a[0], b[0], c[0]))), w - 1)
        y0, y1 = max(int(np.floor(min(a[1], b[1], c[1]))), 0), min(int(np.ceil(max(a[1], b[1], c[1]))), h - 1)
        if x0 > x1 or y0 > y1:
            continue
        X, Y = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1))
        l0 = ((b[1] - c[1]) * (X - c[0]) + (c[0] - b[0]) * (Y - c[1])) / den
        l1 = ((c[1] - a[1]) * (X - c[0]) + (a[0] - c[0]) * (Y - c[1])) / den
        l2 = 1 - l0 - l1
        ins = (l0 >= -1e-9) & (l1 >= -1e-9) & (l2 >= -1e-9)
        L = np.stack([l0, l1, l2], -1)
        zz = L @ z[f]
        ins &= zz < zb[y0:y1 + 1, x0:x1 + 1]
        pw = L / cw[f]  # perspective-correct weights
        pw /= pw.sum(-1, keepdims=True)
        sub = img[y0:y1 + 1, x0:x1 + 1]
        sub[ins] = (pw @ attr[f])[ins]
        zb[y0:y1 + 1, x0:x1 + 1][ins] = zz[ins]
    return img, np.isfinite(zb)


def render_np(K, w, h, pts, nrm, mask, faces, effect=None, t=0., amp=0., near=.1, far=10., **params):
    img = _render_np(K, w, h, pts, nrm, mask, faces, effect, t, amp, near, far, **params)
    if effect and amp:  # light never leaves the object: clip to the plain (amp=0) outline
        img[_render_np(K, w, h, pts, nrm, mask, faces, None, 0., 0., near, far) == 0] = 0
    return img


def _render_np(K, w, h, pts, nrm, mask, faces, effect, t, amp, near, far, **params):
    p, inten = apply_effect(effect, pts, nrm, mask, t, amp, **params)
    img, cov = rasterize_np(gl_projection(K, w, h, near, far), p, faces, inten, w, h)
    return np.where(cov, np.rint(img[..., 0] * 255), 0).astype(np.uint8)


def gl_context(return_error=False):
    """Standalone (windowless) context or None. WSL: works with the default D3D12 driver or LIBGL_ALWAYS_SOFTWARE=1.
    return_error=True -> (ctx, exception or None) so callers can say why GL is unavailable."""
    err = None
    try:
        if moderngl is None:
            raise ImportError("moderngl not installed")
        ctx = moderngl.create_standalone_context()
    except Exception as e:
        ctx, err = None, e
    return (ctx, err) if return_error else ctx


def render_gl(ctx, K, w, h, pts, nrm, mask, faces, effect=None, t=0., amp=0., near=.1, far=10., **params):
    img = _render_gl(ctx, K, w, h, pts, nrm, mask, faces, effect, t, amp, near, far, **params)
    if effect and amp:  # same clip as render_np
        img[_render_gl(ctx, K, w, h, pts, nrm, mask, faces, None, 0., 0., near, far) == 0] = 0
    return img


def _render_gl(ctx, K, w, h, pts, nrm, mask, faces, effect, t, amp, near, far, **params):
    src = (SH / f"{effect}.glsl").read_text() if effect else STUB
    header = (SH / "header.glsl").read_text()
    p = {**default_params(pts, mask), **params}
    validate(pts, nrm, mask, p, params)
    # u_time stays small: float32 loses the fractional phase at large t
    u = dict(u_amp=amp, u_time=t % p["period"], u_reach=p["reach"], u_period=p["period"], u_wavelength=p["wavelength"],
             u_dir=p["dir"], u_center=p["center"], u_ymin=p["ymin"], u_yspan=p["yspan"])
    assert all(f" {k};" in header for k in u), "unknown uniform name"
    prog = ctx.program(
        vertex_shader="#version 330\n" + header + src + (SH / "base.vert").read_text(),
        fragment_shader=(SH / "base.frag").read_text())
    objs = [prog]
    prev = ctx.fbo  # restore the caller's bound framebuffer
    try:
        for k, v in u.items():
            if k in prog:  # unused uniforms are optimised away
                prog[k].value = v
        prog["u_P"].write(np.ascontiguousarray(gl_projection(K, w, h, near, far).T, dtype="f4").tobytes())
        vbo = ctx.buffer(np.c_[pts, nrm, mask].astype("f4").tobytes()); objs.append(vbo)
        ibo = ctx.buffer(np.asarray(faces, "u4").tobytes()); objs.append(ibo)
        vao = ctx.vertex_array(prog, [(vbo, "3f " + ("3f" if "in_nrm" in prog else "3x4") + " 1f",
                                     *(["in_pos"] + (["in_nrm"] if "in_nrm" in prog else []) + ["in_mask"]))], ibo)
        objs.append(vao)
        # Framebuffer.release() does not free its attachments (moderngl 5.13): release them explicitly
        color = ctx.renderbuffer((w, h), 1, dtype="f1"); objs.append(color)
        depth = ctx.depth_renderbuffer((w, h)); objs.append(depth)
        fbo = ctx.framebuffer([color], depth); objs.append(fbo)
        fbo.use()
        ctx.viewport = (0, 0, w, h)
        ctx.enable(moderngl.DEPTH_TEST)
        ctx.disable(moderngl.CULL_FACE)
        fbo.clear(0, 0, 0, 1)
        vao.render()
        return np.frombuffer(fbo.read(components=1), np.uint8).reshape(h, w)[::-1].copy()
    finally:
        ctx.fbo = prev
        for o in reversed(objs):
            o.release()
