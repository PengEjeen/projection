"""OpenGL side of grid_map: shader sources, per-panel buffers (ensure_gl), video texture upload, panel and
overlay drawing, per-frame error fallback. Needs a moderngl context from the caller; nothing here creates one.
"""
import math
import traceback

import numpy as np

from geom import SUBDIV, boundary_indices, eval_patch

VERT = """#version 330
in vec2 in_pos;   // NDC
in vec2 in_uv;    // panel space, v up
in vec2 in_src;   // source space: in_uv, or the place in the group's bounding box when spanning
uniform vec2 u_out = vec2(1.0);   // output transform: sign flip of x/y, applied here only (points stay in wall space)
out vec2 v_uv;
out vec2 v_src;
void main() { v_uv = in_uv; v_src = in_src; gl_Position = vec4(in_pos * u_out, 0.0, 1.0); }
"""

FRAG = """#version 330
in vec2 v_uv;
in vec2 v_src;
uniform float u_time;
uniform float u_sasp = 1.0;        // screen aspect (the ripple effect keeps its look)
uniform float u_aspect = 1.0;      // panel aspect from its 4 corners (isotropic feather)
uniform int u_mode;
uniform float u_bright = 1.0, u_contrast = 1.0, u_gamma = 1.0, u_opacity = 1.0;
uniform vec3 u_tint = vec3(1.0);
uniform vec2 u_flip = vec2(0.0);   // 1 = mirror, in wall space
uniform int u_rot = 0;             // clockwise quarter turns
uniform vec4 u_fit = vec4(0.0, 0.0, 1.0, 1.0);   // media rectangle x, y, w, h in panel uv (video only)
uniform float u_feather = 0.0;     // in units of the panel's short side
uniform vec4 u_inset = vec4(0.0);  // left, top, right, bottom
uniform float u_master = 1.0, u_fade = 1.0;
uniform int u_outline = 0;
uniform sampler2D u_tex;   // video frame, row 0 = top of the picture
out vec4 f_color;

void main() {
    if (u_outline != 0) { f_color = vec4(0.0, 0.0, 0.0, 1.0); return; }   // alignment mode: black interior
    float mask = 1.0;   // edge mask from the panel uv BEFORE any flip: left means the wall's left
    if (u_feather > 0.0 || u_inset != vec4(0.0)) {
        vec2 s = vec2(max(u_aspect, 1.0), max(1.0 / u_aspect, 1.0));
        vec4 d = vec4((v_uv.x - u_inset.x) * s.x, (1.0 - u_inset.z - v_uv.x) * s.x,
                      (v_uv.y - u_inset.w) * s.y, (1.0 - u_inset.y - v_uv.y) * s.y);
        vec4 m = (u_feather > 0.0) ? smoothstep(0.0, u_feather, d) : step(0.0, d);
        mask = m.x * m.y * m.z * m.w;
    }
    vec2 uv = v_src;
    if (u_flip.x > 0.5) uv.x = 1.0 - uv.x;
    if (u_flip.y > 0.5) uv.y = 1.0 - uv.y;
    float inside = 1.0;
    if (u_mode == 7 && u_fit != vec4(0.0, 0.0, 1.0, 1.0)) {   // contain bars / cover crop
        uv = (uv - u_fit.xy) / u_fit.zw;
        if (uv.x < 0.0 || uv.x > 1.0 || uv.y < 0.0 || uv.y > 1.0) inside = 0.0;
    }
    if (u_rot == 1) uv = vec2(1.0 - uv.y, uv.x);
    else if (u_rot == 2) uv = 1.0 - uv;
    else if (u_rot == 3) uv = vec2(uv.y, 1.0 - uv.x);
    float t = u_time;
    vec3 c = vec3(0.0);
    if (u_mode == 1) {                       // source-space alignment grid
        vec2 w = fwidth(uv);
        vec2 g = abs(fract(uv * 10.0 + 0.5) - 0.5) / (w * 10.0);
        float line = 1.0 - min(min(g.x, g.y), 1.0);
        vec2 d = vec2(abs(uv.x - uv.y), abs(uv.x - (1.0 - uv.y))) / length(w) * 1.4;
        float diag = 1.0 - min(min(d.x, d.y), 1.0);
        vec2 q = abs(uv - 0.5) / w;
        float cross = 1.0 - min(min(q.x, q.y), 1.0);
        vec2 e = min(uv, 1.0 - uv) / w;
        float border = 1.0 - min(min(e.x, e.y), 1.0);
        c = vec3(max(max(line, diag), max(cross, border)));
    } else if (u_mode == 2) {                // white
        c = vec3(1.0);
    } else if (u_mode == 3) {                // colour bars + grey ramp
        if (uv.y > 0.33) {
            int i = int(floor(uv.x * 8.0));
            c = vec3(float(i & 1), float((i >> 1) & 1), float((i >> 2) & 1));
            c = (i == 0) ? vec3(1.0) : (i == 7 ? vec3(0.0) : c);
        } else {
            c = vec3(uv.x);
        }
    } else if (u_mode == 4) {                // ripple
        float r = length((uv - 0.5) * vec2(u_sasp, 1.0));
        c = vec3(0.5 + 0.5 * sin(r * 60.0 - t * 4.0));
    } else if (u_mode == 5) {                // collapse: rows sag and wobble
        float sag = (1.0 - exp(-0.3 * mod(t, 12.0))) * 0.25;
        float y = uv.y + sag * (1.0 - uv.y) * (0.5 + 0.5 * sin(uv.x * 6.0 + t))
                  + 0.01 * sin(uv.x * 20.0 + t * 3.0) * (1.0 - uv.y);
        vec2 q = vec2(uv.x, y) * vec2(20.0, 12.0);
        vec2 f = abs(fract(q) - 0.5);
        c = vec3((min(f.x, f.y) > 0.46) ? 1.0 : 0.0) * (0.4 + 0.6 * uv.y);
    } else if (u_mode == 6) {                // checker
        vec2 k = floor(uv * vec2(16.0, 9.0));
        c = vec3(mod(k.x + k.y, 2.0));
    } else if (u_mode == 7) {                // video: whole picture stretched over the grid (source space)
        c = texture(u_tex, vec2(uv.x, 1.0 - uv.y)).rgb;  // uv.y is up, texture row 0 is the top
    }
    // guards keep the defaults bit-identical to the old output (pow(c, 1.0) and (c - 0.5) + 0.5 are not exact)
    if (u_contrast != 1.0) c = (c - 0.5) * u_contrast + 0.5;
    c *= u_bright;
    if (u_gamma != 1.0) c = pow(max(c, 0.0), vec3(1.0 / u_gamma));
    c = clamp(c * u_tint, 0.0, 1.0);
    float alpha = u_opacity * mask * inside;
    f_color = vec4(c * alpha * u_master * u_fade, alpha);   // premultiplied
}
"""

OVL_VERT = """#version 330
in vec2 in_pos;
in vec3 in_col;
in float in_size;
uniform vec2 u_out = vec2(1.0);
out vec3 v_col;
void main() { v_col = in_col; gl_PointSize = in_size; gl_Position = vec4(in_pos * u_out, 0.0, 1.0); }
"""

OVL_FRAG = """#version 330
in vec3 v_col;
uniform float u_k;
out vec4 f_color;
void main() { f_color = vec4(v_col * u_k, 1.0); }
"""


def gl_uv(uv):
    """Mesh uv (v down) -> shader uv (v up)."""
    return (uv * (1, -1) + (0, 1)).astype("f4")


def new_video_texture(ctx, w, h):
    tex = ctx.texture((w, h), 3, alignment=1)  # RGB rows are not 4-byte aligned in general
    tex.filter = (ctx.LINEAR,) * 2
    tex.repeat_x = tex.repeat_y = False
    return tex


def upload_frame(tex, frame):
    tex.write(np.ascontiguousarray(frame), alignment=1)  # row 0 first = top of the picture = t 0


def to_ndc(p, w, h):
    return np.stack([p[:, 0] / w * 2 - 1, 1 - p[:, 1] / h * 2], axis=1)


def _overlay(grid, ndc, sel):
    """Interleaved [pos2, col3, size1] per control point."""
    n = grid.cols * grid.rows
    col = np.tile((0.0, 0.8, 1.0), (n, 1))
    size = np.full(n, 9.0)
    if grid.corner_only:
        col[:] = (0.35, 0.35, 0.35)
        size[:] = 5.0
        col[grid.corners()] = (0.0, 0.8, 1.0)
    ss = list(getattr(grid, "selset", [sel]))
    col[ss], size[ss] = (1.0, 0.9, 0.0), 12.0  # multi-selection: yellow; the primary one is larger
    col[sel], size[sel] = (1.0, 0.9, 0.0), 18.0
    return np.hstack([ndc, col, size[:, None]]).astype("f4")


def ensure_gl(ctx, prog, ovl, p, w, h, box=None):
    """Create the panel's GL objects once; rewrite its vertex/overlay buffers while p.dirty. box = the group's
    span box (x0, y0, x1, y1) in screen px, or None: the panel shows the whole source."""
    g = p.grid
    if p.gl is not None and p.gl["dims"] != (g.cols, g.rows):  # restore() resizes a grid in place
        _release_gl(p)
    if p.gl is None:
        _, uv0, tri = eval_patch(g.points)
        nv, nu = (g.rows - 1) * SUBDIV + 1, (g.cols - 1) * SUBDIV + 1
        loop = np.array(boundary_indices(nv, nu))
        vbo_pos = ctx.buffer(reserve=len(uv0) * 8)
        vbo_uv = ctx.buffer(gl_uv(uv0).tobytes())
        ibo = ctx.buffer(tri.tobytes())
        vbo_src = ctx.buffer(reserve=len(uv0) * 8)
        vbo_pts = ctx.buffer(reserve=g.cols * g.rows * 24)
        vbo_frame = ctx.buffer(reserve=len(loop) * 24)
        lines = [(r * g.cols + c, r * g.cols + c + 1) for r in range(g.rows) for c in range(g.cols - 1)]
        lines += [(r * g.cols + c, (r + 1) * g.cols + c) for r in range(g.rows - 1) for c in range(g.cols)]
        ibo_lines = ctx.buffer(np.array(lines, dtype="u4").tobytes())
        fmt = [(vbo_pts, "2f 3f 1f", "in_pos", "in_col", "in_size")]
        p.gl = {"dims": (g.cols, g.rows), "loop": loop, "vbo_src": vbo_src, "uv0": uv0, "box": None, "vbo_pos": vbo_pos, "vbo_uv": vbo_uv, "ibo": ibo, "vbo_pts": vbo_pts,
                "vbo_frame": vbo_frame, "ibo_lines": ibo_lines,
                "vao": ctx.vertex_array(prog, [(vbo_pos, "2f", "in_pos"), (vbo_uv, "2f", "in_uv"),
                                               (vbo_src, "2f", "in_src")], ibo),
                "vao_pts": ctx.vertex_array(ovl, fmt),
                "vao_lines": ctx.vertex_array(ovl, fmt, ibo_lines),
                "vao_frame": ctx.vertex_array(ovl, [(vbo_frame, "2f 3f 1f", "in_pos", "in_col", "in_size")])}
        p.dirty = True
    if p.dirty or p.gl["box"] != box:  # the box moves when any member does, not only this panel
        src = p.gl["uv0"]
        if box:
            x0, y0, x1, y1 = box
            src = (eval_patch(g.points)[0] - (x0, y0)) / (max(x1 - x0, 1e-6), max(y1 - y0, 1e-6))
        p.gl["vbo_src"].write(gl_uv(src).tobytes())
        p.gl["box"] = box
    if p.dirty:
        gl, verts = p.gl, eval_patch(g.points)[0]
        gl["vbo_pos"].write(to_ndc(verts, w, h).astype("f4").tobytes())
        gl["vbo_pts"].write(_overlay(g, to_ndc(g.points.reshape(-1, 2), w, h), g.sel).tobytes())
        n = len(gl["loop"])
        gl["vbo_frame"].write(np.hstack([to_ndc(verts[gl["loop"]], w, h), np.tile((0.6, 0.6, 0.6), (n, 1)),
                                         np.ones((n, 1))]).astype("f4").tobytes())
        p.dirty = False


def sync_video(ctx, p, now, lead=None):
    """Decode/upload the frame due now, only for a visible video panel. lead = the panel whose speed/start/loop
    the source follows (a group's first member; default p). Raises VideoError."""
    if not (p.visible and p.mode == 7 and p.vsrc):
        return
    apply_playback(lead or p, p.vsrc, now)
    live = getattr(p.clip, "live", False)  # a captured window: new frames are counted by clip.seq
    if live and p.shown >= 0 and not p.vsrc.playing and not p.vnew:
        return  # paused: the picture holds
    if p.vnew:
        if p.tex is not None:
            p.tex.release()
        p.tex = new_video_texture(ctx, p.clip.w, p.clip.h)
        p.vnew, p.shown = False, -1
    p.vsrc.n = p.clip.n  # a streamed clip may find its real end earlier than the container said
    i = p.clip.seq if live else p.vsrc.index(now)
    if i != p.shown:  # upload only when the frame changes
        frame = p.clip.get(i)
        if p.tex.size != (frame.shape[1], frame.shape[0]):  # the captured window was resized
            p.tex.release()
            p.tex = new_video_texture(ctx, frame.shape[1], frame.shape[0])
        upload_frame(p.tex, frame)
        p.shown = i


def _say(st, msg):
    """Status line from the render loop: a missing or failing 'say' prints instead of raising."""
    try:
        st["say"](msg)
    except Exception:
        print(msg)


def report_error(st, p, e):
    """Show a render error once per (panel, message); every frame would flood the status line and the console."""
    key = (p.uid, type(e).__name__, str(e))
    if key in st.setdefault("errors", set()):
        return
    st["errors"].add(key)
    traceback.print_exception(type(e), e, e.__traceback__)
    _say(st, f"{p.name}: {e}")


def frame_panel(ctx, prog, ovl, p, st, t, now, w, h, box=None, mates=(), synced=None):
    """Draw one visible panel; any failure falls back to mode 1 / is reported once and never ends the render loop.
    mates = the panel's group, first member first: they share one decoder, so they sync and fail as one."""
    def fall_back(e):  # to mode 1, the whole group together
        for q in mates or [p]:
            q.mode, q.dirty = 1, True
        st["dirty"] = True
        report_error(st, p, e)

    try:
        ensure_gl(ctx, prog, ovl, p, w, h, box)
    except Exception as e:  # moderngl errors, ... : this panel (and its group) falls back, the others keep drawing
        fall_back(e)
        if p.gl is None:
            return
    if synced is None or p.media not in synced:  # once per media per frame, also when it fails
        if synced is not None and p.mode == 7:
            synced.add(p.media)
        try:
            sync_video(ctx, p, now, mates[0] if mates else None)
            warn = p.mode == 7 and getattr(p.clip, "live", False) and p.clip.take_warning()
            if warn:
                _say(st, f"{p.name}: {warn}")
        except Exception as e:  # VideoError, ...
            fall_back(e)
    try:
        draw_panel(ctx, prog, p, t, w / h, st, p.uid == st.get("_flash_uid"))
    except Exception as e:
        report_error(st, p, e)


# ---- pure helpers (no GL) ----

OUT_SIGN = {"none": (1.0, 1.0), "mirror_h": (-1.0, 1.0), "flip_v": (1.0, -1.0), "rot180": (-1.0, -1.0)}
NEUTRAL_LOOK = {"u_bright": 1.0, "u_contrast": 1.0, "u_gamma": 1.0, "u_opacity": 1.0, "u_tint": (1.0, 1.0, 1.0),
                "u_flip": (0.0, 0.0), "u_rot": 0, "u_feather": 0.0, "u_inset": (0.0, 0.0, 0.0, 0.0)}


def approach(cur, target, dt, dur):
    """Move cur toward target by at most dt/dur per call (a full 0..1 swing takes dur seconds); never overshoots."""
    step = dt / dur if dur > 0 else math.inf
    return target if abs(target - cur) <= step else cur + math.copysign(step, target - cur)


def panel_aspect(points):
    """Width / height of a panel from its 4 corners: (rows, cols, 2) grid points or TL, TR, BR, BL."""
    a = np.asarray(points, float)
    tl, tr, br, bl = (a[0, 0], a[0, -1], a[-1, -1], a[-1, 0]) if a.ndim == 3 else a
    d = lambda u, v: float(np.linalg.norm(u - v))  # noqa: E731
    return max((d(tl, tr) + d(bl, br)) / 2, 1e-6) / max((d(tl, bl) + d(tr, br)) / 2, 1e-6)


def fit_uv(panel_aspect, media_aspect, fit):
    """Media rectangle (x0, y0, w, h) in panel uv (v up); contain stays inside (bars), cover overflows (cropped)."""
    if fit == "stretch":
        return (0.0, 0.0, 1.0, 1.0)
    wide = media_aspect > panel_aspect  # media relatively wider than the panel
    full_w = wide if fit == "contain" else not wide
    w, h = (1.0, panel_aspect / media_aspect) if full_w else (media_aspect / panel_aspect, 1.0)
    return ((1 - w) / 2, (1 - h) / 2, w, h)


def look_uniforms(p, pa, media_aspect=None, fit_aspect=None):
    """Per-panel shader uniform values from p.look; media_aspect (w/h of the picture) only for video panels.
    fit_aspect: what the picture is fitted into when that is not the panel (a span box); feather stays on pa."""
    lk = p.look
    fit = (0.0, 0.0, 1.0, 1.0)
    if media_aspect:
        fit = fit_uv(fit_aspect or pa, media_aspect if lk.rotate in (0, 180) else 1 / media_aspect, lk.fit)  # 90/270 swap w and h
    return {"u_bright": lk.brightness, "u_contrast": lk.contrast, "u_gamma": lk.gamma, "u_opacity": lk.opacity,
            "u_tint": tuple(int(lk.tint[i:i + 2], 16) / 255 for i in (1, 3, 5)),
            "u_flip": (float(lk.flip_h), float(lk.flip_v)), "u_rot": lk.rotate // 90 % 4, "u_fit": fit,
            "u_feather": lk.feather, "u_inset": tuple(lk.inset), "u_aspect": pa}


def thick_polyline(points, width, closed=False):
    """Triangles (n*6, 2) for a polyline: one quad per segment, `width` across, no joins (shortcut: small notch
    on the outside of sharp corners; the corner crosses hide it)."""
    pts = np.asarray(points, float).reshape(-1, 2)
    a, b = pts, np.roll(pts, -1, 0)
    if not closed:
        a, b = pts[:-1], pts[1:]
    d = b - a
    ln = np.hypot(d[:, 0], d[:, 1])
    a, b, d, ln = (x[ln > 1e-9] for x in (a, b, d, ln))
    n = np.stack([-d[:, 1], d[:, 0]], 1) / ln[:, None] * (width / 2)
    q0, q1, q2, q3 = a + n, a - n, b - n, b + n
    return np.stack([q0, q1, q2, q0, q2, q3], 1).reshape(-1, 2)


def corner_cross(c, size=40, width=3):
    """Triangles of a + whose arms span `size` px in total, centred on c."""
    c, r = np.asarray(c, float), size / 2
    return np.vstack([thick_polyline([c - (r, 0), c + (r, 0)], width), thick_polyline([c - (0, r), c + (0, r)], width)])


def apply_playback(p, source, now):
    """Make a VideoSource follow the panel's speed/start. Called every frame from sync_video; cheap and jump-free."""
    if source.speed != p.speed:
        source.set_speed(p.speed, now)
    source.start = max(float(p.start), 0.0)
    source.loop = p.loop


# ---- drawing ----

def draw_panel(ctx, prog, p, t, aspect, st=None, flash=False):
    """Draw one panel (blending on, premultiplied; defaults reproduce the old opaque output exactly).
    st keys read: master, fade, outline. flash = solid white, bypassing look/master/fade."""
    st = st or {}
    prog["u_time"].value = t
    prog["u_sasp"].value = aspect
    tex_ok = p.mode == 7 and p.tex is not None
    if tex_ok:
        p.tex.use(0)
        prog["u_tex"].value = 0
    prog["u_mode"].value = 2 if flash else p.mode if p.mode != 7 or tex_ok else 0
    box = p.gl.get("box")
    u = look_uniforms(p, panel_aspect(p.grid.points), p.tex.width / p.tex.height if tex_ok else None,
                      (box[2] - box[0]) / max(box[3] - box[1], 1e-6) if box else None)
    if flash:
        u.update(NEUTRAL_LOOK)
    for k, v in u.items():
        prog[k].value = v
    prog["u_master"].value = 1.0 if flash else st.get("master", 1.0)
    prog["u_fade"].value = 1.0 if flash else st.get("fade", 1.0)
    prog["u_outline"].value = int(bool(st.get("outline")) and not flash)
    p.gl["vao"].render(ctx.TRIANGLES)


def draw_tris(ctx, ovl, px, rgb, w, h, k=1.0):
    """Flat-colour triangles given in screen px (a throwaway buffer per call: a handful of draws per frame)."""
    if not len(px):
        return
    n = len(px)
    buf = ctx.buffer(np.hstack([to_ndc(px, w, h), np.tile(rgb, (n, 1)), np.ones((n, 1))]).astype("f4").tobytes())
    vao = ctx.vertex_array(ovl, [(buf, "2f 3f 1f", "in_pos", "in_col", "in_size")])
    ovl["u_k"].value = k
    vao.render(ctx.TRIANGLES)
    vao.release()
    buf.release()


def draw_overlay(ctx, ovl, p, lines, frame, thick=1, wh=None):
    """Selected panel's aids. thick > 1 (needs wh = (w, h) screen px) draws the grid lines as quads, not GL lines."""
    if frame:
        ovl["u_k"].value = 1.0
        p.gl["vao_frame"].render(ctx.LINE_STRIP)
    if lines:
        if thick > 1 and wh:
            g = p.grid
            segs = [g.points[r] for r in range(g.rows)] + [g.points[:, c] for c in range(g.cols)]
            draw_tris(ctx, ovl, np.vstack([thick_polyline(s, thick) for s in segs]), (0.0, 0.8, 1.0), *wh, k=0.5)
        else:
            ovl["u_k"].value = 0.5
            p.gl["vao_lines"].render(ctx.LINES)
        ovl["u_k"].value = 1.0
        p.gl["vao_pts"].render(ctx.POINTS)


YELLOW, WHITE, GREY = (1.0, 0.9, 0.0), (1.0, 1.0, 1.0), (0.5, 0.5, 0.5)


def draw_outlines(ctx, ovl, ps, w, h):
    """Outline mode: 6 px outline per visible panel (the selected one yellow) and 40 px crosses at its 4 corners."""
    for p in ps.panels:
        if p.visible and p.gl is not None:
            g = p.grid.points
            col = YELLOW if p is ps.selected else WHITE
            tris = [thick_polyline(p.outline(), 6, closed=True)]
            tris += [corner_cross(c, 40, 3) for c in (g[0, 0], g[0, -1], g[-1, -1], g[-1, 0])]
            draw_tris(ctx, ovl, np.vstack(tris), col, w, h)


def draw_crosshair(ctx, ovl, pt, w, h):
    """Thin grey full-width / full-height lines through the active point."""
    x, y = pt
    tris = np.vstack([thick_polyline([(0, y), (w, y)], 2), thick_polyline([(x, 0), (x, h)], 2)])
    draw_tris(ctx, ovl, tris, GREY, w, h)


def _hold_videos(ps, st, now, paused):
    """Pause-all: pause every playing source and remember it; resume exactly those (a user-paused one stays paused)."""
    held = st.setdefault("_held", {})
    if paused:
        for p in ps.panels:
            if p.vsrc is not None and p.vsrc.playing:
                p.vsrc.pause(now)
                held[p.uid] = p.vsrc
    else:
        for src in held.values():
            src.resume(now)
        held.clear()


def render_frame(ctx, prog, ovl, ps, st, now, w, h):
    """One output frame onto the bound framebuffer (the caller clears it). now = time.monotonic().
    State dict keys (all optional; the UI just assigns them):
      blackout bool=False    fade toward black over 0.5 s; st['fade'] float=1.0 is the current level (read-only for the UI)
      outline bool=False     alignment mode: black panels, white 6 px outlines, selected yellow, corner crosses
      flash_until float=0.0  monotonic time; the selected panel is solid white until then (UI: now + 0.4)
      cross_until float=0.0  monotonic time; grey crosshair through the selected panel's active point until then
      paused_all bool=False  freezes effect time and pauses all playing videos; resume continues without a jump
      line_px int=1          thickness (1/2/4) of the selected panel's grid lines
      overlay bool=True, black bool=True   existing: control lines/points; True = no grey boundary frame
    Written each frame from ps.glob: st['master'], st['out_xform']. Internal: clock [effect_time, last_now], _held."""
    clk = st.setdefault("clock", [0.0, now])
    dt = max(now - clk[1], 0.0)
    clk[1] = now
    paused = bool(st.get("paused_all"))
    if not paused:
        clk[0] += dt
    st["fade"] = approach(st.get("fade", 1.0), 0.0 if st.get("blackout") else 1.0, dt, 0.5)
    st["master"], st["out_xform"] = ps.glob.get("master", 1.0), ps.glob.get("out_xform", "none")
    _hold_videos(ps, st, now, paused)
    prog["u_out"].value = ovl["u_out"].value = OUT_SIGN.get(st["out_xform"], (1.0, 1.0))
    sel = ps.selected
    st["_flash_uid"] = sel.uid if sel is not None and now < st.get("flash_until", 0.0) else None
    ctx.enable(ctx.BLEND)
    ctx.blend_func = ctx.ONE, ctx.ONE_MINUS_SRC_ALPHA
    boxes = {gid: ps.span_box(gid) for gid, gr in ps.groups.items() if gr["mode"] == "span"}
    mates = {gid: ps.members(gid) for gid in ps.groups}
    synced = set()
    for p in ps.panels:  # list order: later panels on top
        if p.visible:  # a group's shared media is decoded/uploaded by whichever visible member comes first
            frame_panel(ctx, prog, ovl, p, st, clk[0], now, w, h, boxes.get(p.group), mates.get(p.group, ()), synced)
    ctx.disable(ctx.BLEND)  # aids are opaque and never faded
    try:
        if st.get("outline"):
            draw_outlines(ctx, ovl, ps, w, h)
        if sel is not None and sel.visible and sel.gl is not None:
            if now < st.get("cross_until", 0.0):
                draw_crosshair(ctx, ovl, sel.grid.points.reshape(-1, 2)[sel.grid.sel], w, h)
            draw_overlay(ctx, ovl, sel, st.get("overlay", True), not st.get("black", True), st.get("line_px", 1), (w, h))
    except Exception as e:
        report_error(st, sel or ps.panels[0], e)


def release_panel(p):
    """Free a panel's GL objects and drop its media (closing/removing it, or quitting); a clip and texture
    shared with a group close with the last member."""
    p.detach()
    _release_gl(p)


def _release_gl(p):
    for o in (p.gl or {}).values():
        if hasattr(o, "release"):
            o.release()
    p.gl = None
