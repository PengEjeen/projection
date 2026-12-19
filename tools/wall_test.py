"""Projector-only wall test pattern (glfw + moderngl). Run on native Windows Python.

Never opens on the primary monitor unless --force. See README_wall_test.md.
"""
import argparse
import time

VERT = """#version 330
in vec2 in_pos;
void main() { gl_Position = vec4(in_pos, 0.0, 1.0); }
"""

FRAG = """#version 330
uniform vec2 u_res;
uniform float u_time;
uniform int u_mode;
out vec4 f_color;

float px_line(float d) { return d < 1.0 ? 1.0 : 0.0; }   // 1 px wide

float grid(vec2 p, vec2 res) {
    vec2 cell = res / 10.0;
    vec2 m = mod(p, cell);
    return max(px_line(m.x), px_line(m.y));
}

float h11(float n) { return fract(sin(n * 127.1) * 43758.5453); }
vec2 h21(vec2 n) { return fract(sin(vec2(dot(n, vec2(127.1, 311.7)), dot(n, vec2(269.5, 183.3)))) * 43758.5453); }

// one water drop: d = offset from centre, r = radius -> light added (rim + highlight, dark core)
vec3 drop(vec2 d, float r) {
    float k = length(d) / r;
    float inside = 1.0 - smoothstep(0.92, 1.0, k);
    float rim = smoothstep(0.6, 0.95, k) * inside;
    float spec = (1.0 - smoothstep(0.0, 0.3, length(d / r - vec2(-0.35, 0.4)))) * inside;
    return vec3(0.55, 0.75, 1.0) * (0.3 * rim + 1.0 * spec) + vec3(0.05, 0.09, 0.16) * inside * (0.5 + 0.5 * k);
}

// rain on a window at night; loops every 60 s
vec3 rain(vec2 uv, vec2 res, float t) {
    float asp = res.x / res.y;
    vec2 p = vec2(uv.x * asp, uv.y);
    vec3 c = mix(vec3(0.004, 0.006, 0.014), vec3(0.012, 0.02, 0.04), uv.y);
    // static droplets: one random drop per cell
    vec2 g = p / 0.07, id = floor(g);
    for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++) {
        vec2 cid = id + vec2(i, j), h = h21(cid);
        float present = step(0.45, h11(dot(cid, vec2(7.0, 13.0))));
        float r = (0.006 + 0.012 * h.x * h.y) * present;
        vec2 ctr = (cid + 0.25 + 0.5 * h21(cid + 9.0)) * 0.07;
        if (r > 0.0) c += drop(p - ctr, r);
    }
    // sliding drops: one per column, k runs per 60 s, drop stops at s and fades out
    float ncol = 10.0, colw = asp / ncol;
    float ci = floor(p.x / colw);
    for (int o = -1; o <= 1; o++) {
        float col = ci + float(o);
        if (col < 0.0 || col >= ncol) continue;
        float h = h11(col + 1.0), h2 = h11(col * 3.7 + 5.0);
        float k = 3.0 + floor(h * 4.0);
        float ph = fract(mod(t, 60.0) / 60.0 * k + h2);
        float s = 0.45 + 0.5 * h11(col * 1.9 + floor(mod(t, 60.0) / 60.0 * k + h2));   // where it stops
        float tt = min(ph / s, 1.0);
        float y0 = 1.1, y1 = 1.1 - (0.5 + 0.6 * h2) * s * 1.6;
        float ease = tt + 0.04 * sin(tt * 18.85 + h * 6.0);                             // irregular speed
        float dy = y0 + (y1 - y0) * ease;
        float cx = (col + 0.3 + 0.4 * h2) * colw;
        float wob = 0.004 * sin(p.y * 35.0 + h * 6.28) + 0.003 * sin(t * 2.0 + h * 9.0);
        float r = 0.016 + 0.01 * h;
        float life = ph < s ? 1.0 : 1.0 - smoothstep(0.0, 1.0 - s, ph - s);            // stopped drop fades
        float dx = p.x - cx - wob;
        float behind = p.y - dy;                                                         // > 0 above the drop
        float len = (0.3 + 0.3 * h2) * min(tt * 3.0, 1.0);
        float trail = step(0.0, behind) * exp(-behind / len * 2.0) * step(p.y, y0) * (1.0 - smoothstep(0.0, 0.005, abs(dx)));
        c += vec3(0.3, 0.5, 0.75) * 0.9 * trail * min(ph / 0.02, 1.0) * life;
        c += drop(vec2(dx, p.y - dy), r) * life;
    }
    return c;
}

void main() {
    vec2 res = u_res;
    vec2 p = gl_FragCoord.xy - vec2(0.5);
    vec2 uv = gl_FragCoord.xy / res;
    float t = u_time;
    vec3 c = vec3(0.0);
    float border = max(
        px_line(min(p.x, p.y)),
        px_line(min(res.x - 1.0 - p.x, res.y - 1.0 - p.y)));

    if (u_mode == 1) {                       // alignment grid
        float diag = min(abs(p.x * res.y - p.y * res.x),
                         abs((res.x - 1.0 - p.x) * res.y - p.y * res.x)) / length(res);
        float cross = (abs(p.x - res.x * 0.5) < 1.5 || abs(p.y - res.y * 0.5) < 1.5) ? 1.0 : 0.0;
        c = vec3(max(max(border, grid(p, res)), max(px_line(diag), cross)));
    } else if (u_mode == 2) {                // solid white
        c = vec3(1.0);
    } else if (u_mode == 3) {                // black + 1 px white border
        c = vec3(border);
    } else if (u_mode == 4) {                // colour bars (top 2/3) + grey ramp
        if (uv.y > 0.33) {
            int i = int(floor(uv.x * 8.0));
            c = vec3(float(i & 1), float((i >> 1) & 1), float((i >> 2) & 1));
            c = (i == 0) ? vec3(1.0) : (i == 7 ? vec3(0.0) : c);
        } else {
            c = vec3(uv.x);
        }
    } else if (u_mode == 5) {                // ripple
        float r = length((uv - 0.5) * vec2(res.x / res.y, 1.0));
        c = vec3(0.5 + 0.5 * sin(r * 60.0 - t * 4.0));
    } else if (u_mode == 6) {                // collapse: rows sag and wobble
        float sag = (1.0 - exp(-0.3 * mod(t, 12.0))) * 0.25;
        float y = uv.y + sag * (1.0 - uv.y) * (0.5 + 0.5 * sin(uv.x * 6.0 + t))
                  + 0.01 * sin(uv.x * 20.0 + t * 3.0) * (1.0 - uv.y);
        vec2 q = vec2(uv.x, y) * vec2(20.0, 12.0);
        vec2 f = abs(fract(q) - 0.5);
        float line = (min(f.x, f.y) > 0.46) ? 1.0 : 0.0;
        c = vec3(line) * (0.4 + 0.6 * uv.y);
    } else if (u_mode == 7) {                // rain on a window
        c = rain(uv, res, t);
    }
    f_color = vec4(c, 1.0);
}
"""

UNIFORMS = ("u_res", "u_time", "u_mode")

# key -> (mode id used by the shader, description)
MODES = {
    1: (1, "alignment grid"),
    2: (2, "solid white"),
    3: (3, "black + 1px white border"),
    4: (4, "colour bars + grey ramp"),
    5: (5, "ripple"),
    6: (6, "collapse"),
    7: (7, "rain on a window"),
}


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--monitor", type=int, default=None, help="monitor index (see list)")
    ap.add_argument("--mode", type=int, default=1, choices=sorted(MODES))
    ap.add_argument("--seconds", type=float, default=120.0, help="auto-quit after N seconds")
    ap.add_argument("--force", action="store_true", help="allow the primary monitor")
    return ap.parse_args(argv)


def select_monitor(count, primary, requested=None, force=False):
    """Pick a monitor index. Raises SystemExit-style ValueError if it must refuse."""
    if requested is None:
        others = [i for i in range(count) if i != primary]
        if others:
            return others[-1]
        if not force:
            raise ValueError("only the primary monitor exists; refusing (use --force)")
        return primary
    if not 0 <= requested < count:
        raise ValueError(f"no monitor {requested} (have 0..{count - 1})")
    if requested == primary and not force:
        raise ValueError(f"monitor {requested} is the primary; refusing (use --force)")
    return requested


def primary_index(monitors, primary_monitor):
    """Index of the primary monitor in glfw's list.

    glfw hands back a NEW ctypes pointer object on every call, and ctypes pointers compare
    by identity, so list.index() fails. Compare the addresses they point to instead.
    """
    import ctypes

    def addr(p):
        return ctypes.cast(p, ctypes.c_void_p).value

    target = addr(primary_monitor)
    for i, m in enumerate(monitors):
        if addr(m) == target:
            return i
    raise ValueError("primary monitor not found in glfw monitor list")


def main(argv=None):
    args = parse_args(argv)
    import glfw  # lazy: tests run without glfw/moderngl
    import moderngl
    import numpy as np

    if not glfw.init():
        raise SystemExit("glfw init failed")
    try:
        mons = glfw.get_monitors()
        primary_m = glfw.get_primary_monitor()
        primary = primary_index(mons, primary_m)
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
        w, h = vm.size.width, vm.size.height
        glfw.window_hint(glfw.FOCUSED, glfw.FALSE)
        glfw.window_hint(glfw.FOCUS_ON_SHOW, glfw.FALSE)
        glfw.window_hint(glfw.AUTO_ICONIFY, glfw.FALSE)
        glfw.window_hint(glfw.REFRESH_RATE, vm.refresh_rate)
        win = glfw.create_window(w, h, "wall_test", mons[idx], None)
        if not win:
            raise SystemExit("could not create window")
        glfw.make_context_current(win)
        glfw.swap_interval(1)
        glfw.set_input_mode(win, glfw.CURSOR, glfw.CURSOR_HIDDEN)
        ctx = moderngl.create_context()
        prog = ctx.program(vertex_shader=VERT, fragment_shader=FRAG)
        vbo = ctx.buffer(np.array([-1, -1, 1, -1, -1, 1, 1, 1], dtype="f4").tobytes())
        vao = ctx.vertex_array(prog, [(vbo, "2f", "in_pos")])
        mode = MODES[args.mode][0]
        keys = {getattr(glfw, f"KEY_{k}"): k for k in MODES}
        t0 = time.time()
        while not glfw.window_should_close(win):
            t = time.time() - t0
            if t > args.seconds or glfw.get_key(win, glfw.KEY_ESCAPE) or glfw.get_key(win, glfw.KEY_Q):
                break
            for k, n in keys.items():
                if glfw.get_key(win, k):
                    mode = MODES[n][0]
            fw, fh = glfw.get_framebuffer_size(win)
            ctx.viewport = (0, 0, fw, fh)
            prog["u_res"].value = (float(fw), float(fh))
            prog["u_time"].value = t
            prog["u_mode"].value = mode
            vao.render(moderngl.TRIANGLE_STRIP)
            glfw.swap_buffers(win)
            glfw.poll_events()
    finally:
        glfw.terminate()


if __name__ == "__main__":
    main()
