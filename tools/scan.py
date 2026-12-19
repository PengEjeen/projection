"""Wall scan: show the 44 Gray-code patterns on the projector, capture, decode, fit the wall homography.

Real run (native Windows Python, camera + 2nd monitor):  python tools/scan.py --camera 0 --monitor 1
No hardware:  --dry-run (simulated tilted wall)  or  --from-dir <saved scan dir>.  See README_scan.md.
Outputs in --out: capture.npz/json, homography.json (camera px -> projector px), decoded_x.png, warp_preview.png.
"""
import argparse
import json
import os
import sys
import time

import cv2
import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path[:0] = [ROOT, os.path.dirname(os.path.abspath(__file__))]
from procam.decode import MIN_CONTRAST, decode  # noqa: E402
from procam.io import load_npz, save_npz  # noqa: E402
from procam.patterns import make_patterns  # noqa: E402
from procam.planar import check_consistency, fit_wall, warp_content  # noqa: E402
from wall_test import primary_index, select_monitor  # noqa: E402

DEFAULT_SETTLE = 0.35      # s; spike/pattern_latency.py prints the measured value (use its max+50 ms)
MIN_WHITE_P99 = 60         # white frame brighter than this at its 99th percentile, else "too dark"
MIN_CONTRAST_P99 = 40      # (white - black) at its 99th percentile, else "contrast too low"
PLANAR_INLIER_FRAC = 0.9   # fraction of decoded pixels explained by one homography
DRIFT_WARN = 0.05          # white frame mean changing >5% between first and last = exposure not locked
PAIR_DRIFT_WARN = 0.10     # median (frame+inverse)/(white+black) over clean pixels off by >10% = auto-exposure moving
STALL_MAD = 1.0            # mean abs diff (DN) between consecutive frames below this = camera not updating
PAIR_MIN_PX = 100          # pixels a pattern pair needs (clearly on/off, not clipped) to be checked


# ---- interfaces: Camera.grab() -> uint8[h,w] gray, .info dict, .close(); Display.size, .show(uint8[h,w]), .close() ----

class OpenCVCamera:
    shape = None  # size of the first frame; a later different size aborts the scan

    def __init__(self, index, backend=None, exposure=-5, ae=None):
        self.cap = None
        for name in ([backend] if backend else ["DSHOW", "MSMF"]):
            cap = cv2.VideoCapture(index, getattr(cv2, "CAP_" + name))
            if cap.isOpened() and cap.read()[0]:
                self.cap, self.backend = cap, name
                break
            cap.release()
        if self.cap is None:
            raise SystemExit(f"cannot open camera {index} with DSHOW/MSMF (close other camera apps, try --camera 1)")
        c = self.cap
        ae = ae if ae is not None else (0.25 if self.backend == "DSHOW" else 0.0)  # capture_probe: MSMF manual = 0 only
        want = {"fourcc_MJPG": (cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG")),
                "width": (cv2.CAP_PROP_FRAME_WIDTH, 1920), "height": (cv2.CAP_PROP_FRAME_HEIGHT, 1080),
                "autofocus_off": (cv2.CAP_PROP_AUTOFOCUS, 0), "auto_wb_off": (cv2.CAP_PROP_AUTO_WB, 0),
                "buffersize_1": (cv2.CAP_PROP_BUFFERSIZE, 1),
                f"auto_exposure={ae}": (cv2.CAP_PROP_AUTO_EXPOSURE, ae), f"exposure={exposure}": (cv2.CAP_PROP_EXPOSURE, exposure)}
        before = dict(exposure=c.get(cv2.CAP_PROP_EXPOSURE), ae=c.get(cv2.CAP_PROP_AUTO_EXPOSURE))
        accepted = {k: bool(c.set(p, v)) for k, (p, v) in want.items()}
        cc = int(c.get(cv2.CAP_PROP_FOURCC))
        self.info = dict(camera_backend=self.backend, settings_accepted=accepted,
                         camera_size=[int(c.get(cv2.CAP_PROP_FRAME_WIDTH)), int(c.get(cv2.CAP_PROP_FRAME_HEIGHT))],
                         fourcc="".join(chr((cc >> 8 * i) & 0xFF) for i in range(4)) if cc else "?",
                         exposure_readback=c.get(cv2.CAP_PROP_EXPOSURE), auto_exposure_readback=c.get(cv2.CAP_PROP_AUTO_EXPOSURE),
                         fps=c.get(cv2.CAP_PROP_FPS))
        print("camera:", json.dumps(self.info))
        after = dict(exposure=self.info["exposure_readback"], ae=self.info["auto_exposure_readback"])
        ok = dict(exposure=accepted[f"exposure={exposure}"], ae=accepted[f"auto_exposure={ae}"])
        self.info["warnings"] = ["WARNING: " + m for m in setting_problems(ok, before, after, dict(exposure=exposure, ae=ae))]
        print("\n".join(self.info["warnings"]))

    def grab(self):
        ok, f = self.cap.read()
        if not ok:
            raise RuntimeError("camera read failed")
        if self.shape is None:
            self.shape = f.shape
        elif f.shape != self.shape:
            raise RuntimeError("camera frame size changed")
        return cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) if f.ndim == 3 else f

    def close(self):
        self.cap.release()


def setting_problems(accepted, before, after, want):
    """Exposure/auto-exposure settings the camera backend rejected, or accepted without the read-back changing."""
    out = []
    for k in ("ae", "exposure"):
        if not accepted[k]:
            out.append(f"{k} setting {want[k]} was REJECTED by the camera backend: exposure is NOT locked, results may drift")
        elif after[k] == before[k] and want[k] != before[k]:
            out.append(f"{k} setting {want[k]} was accepted but the read-back did not change ({after[k]}): exposure may NOT be locked")
    return out


def list_cameras(n=5):
    """Read-only probe of camera indices 0..n-1."""
    for i in range(n):
        cap = cv2.VideoCapture(i, cv2.CAP_DSHOW)
        ok, f = cap.read() if cap.isOpened() else (False, None)
        cap.release()
        if ok:
            print(f"camera {i}: {f.shape[1]}x{f.shape[0]}")


VERT = "#version 330\nin vec2 in_pos; out vec2 uv;\nvoid main() { uv = in_pos * 0.5 + 0.5; gl_Position = vec4(in_pos, 0.0, 1.0); }\n"
FRAG = "#version 330\nuniform sampler2D tex; in vec2 uv; out vec4 c;\nvoid main() { float v = texture(tex, uv).r; c = vec4(v, v, v, 1.0); }\n"


def pick_monitor(glfw, requested, force):
    mons = glfw.get_monitors()
    primary = primary_index(mons, glfw.get_primary_monitor())
    for i, m in enumerate(mons):
        vm, name = glfw.get_video_mode(m), glfw.get_monitor_name(m)
        name = name.decode(errors="replace") if isinstance(name, bytes) else name
        print(f"[{i}] {name} {vm.size.width}x{vm.size.height}{' (primary)' if i == primary else ''}")
    try:
        idx = select_monitor(len(mons), primary, requested, force)
    except ValueError as e:
        raise SystemExit(str(e))
    print(f"using monitor {idx}")
    return mons[idx]


class GlfwDisplay:
    def __init__(self, glfw, mon):
        import moderngl  # lazy
        self.glfw, self.moderngl = glfw, moderngl
        vm = glfw.get_video_mode(mon)
        glfw.window_hint(glfw.FOCUSED, glfw.FALSE)
        glfw.window_hint(glfw.FOCUS_ON_SHOW, glfw.FALSE)
        glfw.window_hint(glfw.AUTO_ICONIFY, glfw.FALSE)
        glfw.window_hint(glfw.REFRESH_RATE, vm.refresh_rate)
        self.win = glfw.create_window(vm.size.width, vm.size.height, "scan", mon, None)
        if not self.win:
            raise SystemExit("could not create window")
        glfw.make_context_current(self.win)
        glfw.swap_interval(1)
        glfw.set_input_mode(self.win, glfw.CURSOR, glfw.CURSOR_HIDDEN)
        self.size = tuple(glfw.get_framebuffer_size(self.win))
        self.ctx = moderngl.create_context()
        prog = self.ctx.program(vertex_shader=VERT, fragment_shader=FRAG)
        vbo = self.ctx.buffer(np.array([-1, -1, 1, -1, -1, 1, 1, 1], dtype="f4").tobytes())
        self.vao = self.ctx.vertex_array(prog, [(vbo, "2f", "in_pos")])
        self.tex = self.ctx.texture(self.size, 1)
        self.tex.filter = (moderngl.NEAREST, moderngl.NEAREST)  # 1 pattern px = 1 projector px

    def show(self, pattern):
        g = self.glfw
        self.tex.write(np.ascontiguousarray(pattern[::-1]).tobytes())  # GL origin is bottom-left
        self.ctx.viewport = (0, 0) + self.size
        self.tex.use(0)
        self.vao.render(self.moderngl.TRIANGLE_STRIP)
        g.swap_buffers(self.win)
        g.poll_events()
        if g.window_should_close(self.win) or g.get_key(self.win, g.KEY_ESCAPE):
            raise SystemExit("aborted by user")

    def close(self):
        if self.win:  # run_scan closes early, main's finally closes again
            self.glfw.destroy_window(self.win)
            self.win = None


# ---- simulated rig (dry-run and tests) ----

def sim_rig(tilt_deg=25.0):
    from sim.procam_sim import Pinhole, Plane
    cam = Pinhole(900, 900, 640, 360, 1280, 720)
    c, s = np.cos(np.radians(-8)), np.sin(np.radians(-8))
    proj = Pinhole(1500, 1500, 640, 500, 1280, 720, R=np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]), t=np.array([-0.3, 0.0, 0.0]))
    a = np.radians(tilt_deg)
    return cam, proj, Plane(np.array([np.sin(a), 0.0, np.cos(a)]), 2.0)


def sim_ground_truth(cam, proj, scene):
    from sim.procam_sim import ground_truth
    return ground_truth(scene, cam, proj)


class SimDisplay:
    def __init__(self, size=(1280, 720)):
        self.size, self.count, self.log = size, 0, []

    def show(self, pattern):
        self.pattern, self.count = pattern, self.count + 1
        self.log.append(pattern)

    def close(self):
        pass


class SimCamera:
    """Camera looking at a simulated tilted wall lit by what SimDisplay shows. stale=True: the first grab after every
    pattern change returns the previous pattern's image (a lagging driver buffer)."""
    info = dict(camera_backend="sim", camera_size=[1280, 720], exposure_readback=None)

    def __init__(self, display, stale=False, noise=1.0, tilt_deg=25.0):
        self.display, self.stale, self.noise = display, stale, noise
        self.cam, self.proj, self.scene = sim_rig(tilt_deg)
        self.gt = sim_ground_truth(self.cam, self.proj, self.scene)
        self.rng, self.n, self.prev, self.cur = np.random.default_rng(1), 0, None, None

    def grab(self):
        from sim.procam_sim import simulate_capture
        if self.display.count != self.n:
            self.n = self.display.count
            self.prev = self.cur
            self.cur = simulate_capture(self.scene, self.cam, self.proj, self.display.pattern, gt=self.gt).astype(np.float32)
            if self.stale and self.prev is not None:
                return self._noisy(self.prev)
        return self._noisy(self.cur)

    def _noisy(self, img):
        return np.clip(np.rint(img + self.rng.normal(0, self.noise, img.shape)), 0, 255).astype(np.uint8)

    def close(self):
        pass


# ---- pipeline ----

def capture(display, camera, patterns, *, settle, flush, average, warmup=0.0, sleep=time.sleep):
    """-> (uint8[n,h,w], white_drift). Each pattern: show, settle, flush stale frames, average captures.
    The first pattern is shown again at the end: its brightness change shows whether exposure really stayed locked."""
    def take():
        for _ in range(flush):
            camera.grab()
        return np.rint(sum(camera.grab().astype(np.float32) for _ in range(average)) / average).astype(np.uint8)

    display.show(patterns[0])  # window creation / projector resync / phone auto-exposure start before the first real frame
    sleep(warmup)
    frames = []
    for p in patterns:
        display.show(p)
        sleep(settle)
        frames.append(take())
    display.show(patterns[0])
    sleep(settle)
    m0 = float(frames[0].mean())
    return np.stack(frames), (float(take().mean()) / m0 - 1 if m0 else float("nan"))


def frame_warnings(frames):
    """Warnings from the kept frames: auto-exposure moving between pairs, camera not updating."""
    out = []
    f = frames.astype(np.float32)
    white, black = f[0], f[1]
    lit = (white - black) > MIN_CONTRAST_P99
    if lit.any():
        ratio = {}
        for k in range(2, len(f) - 1, 2):
            # gamma and blur bend frame+inverse at stripe edges and clipping hides it: judge only clean on/off, unclipped pixels
            m = lit & (white < 250) & (np.abs(f[k] - f[k + 1]) > 0.8 * (white - black))
            if m.sum() >= PAIR_MIN_PX:
                ratio[k // 2] = float(np.median((f[k] + f[k + 1])[m] / (white + black)[m]))
        worst = max(ratio, key=lambda k: abs(ratio[k] - 1), default=None)
        if worst is not None and abs(ratio[worst] - 1) > PAIR_DRIFT_WARN:
            out.append(f"WARNING: frame+inverse of pair {worst} is {ratio[worst] - 1:+.1%} off white+black: "
                       "camera exposure is drifting (phone auto-exposure?)")
    still = [k for k in range(1, len(f)) if np.abs(f[k] - f[k - 1]).mean() < STALL_MAD]
    if still:
        out.append(f"WARNING: frame {still[0]} is nearly identical to the previous one although the pattern changed "
                   f"({len(still)} such frames): camera not updating (stalled virtual camera?)")
    return out


def preflight(frames):
    white, black = frames[0].astype(np.int16), frames[1].astype(np.int16)
    if np.percentile(white, 99) < MIN_WHITE_P99:
        return "image too dark (white frame p99 < %d): raise exposure or --exposure, check the projector is on" % MIN_WHITE_P99
    if np.percentile(white - black, 99) < MIN_CONTRAST_P99:
        return ("contrast too low (white minus black p99 < %d): projector not visible to the camera, wrong monitor, "
                "exposure saturated/too low, or ambient light too strong" % MIN_CONTRAST_P99)


def analyse(frames, proj_size, out, allow_mirror=False):
    """-> (ok, report lines, homography dict or None). Writes homography.json and previews when `out` is a directory."""
    msg = preflight(frames)
    if msg:
        return False, ["FAIL: " + msg], None
    pw, ph = proj_size
    try:
        dec = decode(frames, pw=pw, ph=ph)
        fit = fit_wall(dec, proj_size=proj_size)
        cons_ok, why = check_consistency(dec, allow_mirror=allow_mirror)
    except ValueError as e:
        return False, [f"FAIL: {str(e).replace('lagging frame', 'lagging frame, or finest stripes too fine for the camera')}"], None
    r, valid = fit["report"], dec["valid"]
    lit = float((dec["contrast"] > MIN_CONTRAST).mean())
    planar = cons_ok and r["inlier_fraction"] >= PLANAR_INLIER_FRAC
    lines = [f"decoded {valid.mean():.1%} of camera pixels ({valid.sum() / max(1, (dec['contrast'] > MIN_CONTRAST).sum()):.1%} of the lit {lit:.1%})",
             f"homography: inlier fraction {r['inlier_fraction']:.1%}, median residual {r['median_px']:.2f} px, p95 {r['p95_px']:.2f} px",
             f"consistency: {'OK' if cons_ok else 'FAIL'} ({why})",
             "scene looks planar: " + ("yes" if planar else "NO (not one flat wall, or decode errors)")]
    if not cons_ok and "deviate" in why:  # shortcut: a non-flat scene looks the same here, so the hint names both causes
        lines.append("hint: if the wall is flat, fine stripes are unresolved: move the camera closer or raise the camera resolution")
    hom = dict(schema=1, H=fit["H"].tolist(), camera_size=[valid.shape[1], valid.shape[0]], proj_size=[pw, ph],
               report=r, consistency=[bool(cons_ok), why], planar=bool(planar),
               usage="projector_image = cv2.warpPerspective(content_in_camera_pixels, np.array(H), tuple(proj_size))")
    if out is not None:
        x = np.nan_to_num(dec["proj_xy"][..., 0])
        col = cv2.applyColorMap((x / pw * 255).astype(np.uint8), cv2.COLORMAP_JET)
        col[~valid] = 0
        cv2.imwrite(os.path.join(out, "decoded_x.png"), col)
        h, w = valid.shape
        content = np.full((h, w, 3), 255, np.uint8)
        for k in range(0, max(w, h), 100):
            cv2.line(content, (k, 0), (k, h), (0, 0, 0), 2)
            cv2.line(content, (0, k), (w, k), (0, 0, 0), 2)
        cv2.rectangle(content, (0, 0), (w - 1, h - 1), (0, 0, 255), 8)
        cv2.imwrite(os.path.join(out, "warp_preview.png"), warp_content(content, fit["H"], fit["mask"], proj_size))
        with open(os.path.join(out, "homography.json"), "w", encoding="utf-8") as f:
            json.dump(hom, f, indent=1)
    return planar and cons_ok, lines, hom


def report(ok, lines):
    print("\n".join(lines))
    print("RESULT:", "OK" if ok else "NOT OK")
    return 0 if ok else 1


def run_scan(display, camera, out, args):
    try:
        patterns = make_patterns(*display.size)
    except ValueError as e:
        print(f"FAIL: {e}: set the projector to 1280x720")
        return 2
    os.makedirs(out, exist_ok=True)
    t0 = time.time()
    print(f"showing {len(patterns)} patterns at {display.size[0]}x{display.size[1]}, settle {args.settle}s")
    try:
        frames, drift = capture(display, camera, patterns, settle=args.settle, flush=args.flush, average=args.average,
                                warmup=args.warmup)
    except RuntimeError as e:
        print(f"FAIL: {e}")
        return 2
    finally:
        display.close()  # a window nobody polls goes "Not Responding" during decode
    save_npz(os.path.join(out, "capture.npz"), frames=frames)
    meta = dict(camera.info, proj_size=list(display.size), n_patterns=len(patterns), settle_s=args.settle, flush=args.flush,
                average=args.average, white_drift=drift, t_start=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t0)),
                t_end=time.strftime("%Y-%m-%dT%H:%M:%S"), duration_s=time.time() - t0)
    meta["camera_size"] = list(frames.shape[:0:-1])
    with open(os.path.join(out, "capture.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    ok, lines, _ = analyse(frames, display.size, out, args.allow_mirror)
    lines += frame_warnings(frames)
    if abs(drift) > DRIFT_WARN:
        lines.append(f"WARNING: white frame changed {drift:+.1%} between first and last: exposure/white balance not locked")
    return report(ok, lines + camera.info.get("warnings", []))


def run_from_dir(d, out, args):
    try:
        frames = load_npz(os.path.join(d, "capture.npz"))["frames"]
        with open(os.path.join(d, "capture.json"), encoding="utf-8") as f:
            proj_size = tuple(json.load(f)["proj_size"])
    except (OSError, KeyError, ValueError) as e:
        print(f"FAIL: cannot read capture.npz/capture.json in {d}: {e}")
        return 2
    os.makedirs(out, exist_ok=True)
    ok, lines, _ = analyse(frames, proj_size, out, args.allow_mirror)
    return report(ok, lines + frame_warnings(frames))


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--camera", type=int, default=0)
    ap.add_argument("--monitor", type=int, default=None, help="glfw monitor index of the projector")
    ap.add_argument("--force", action="store_true", help="allow the primary monitor")
    ap.add_argument("--out", default=None, help="default out/scan_<timestamp> (or the --from-dir dir)")
    ap.add_argument("--settle", type=float, default=None, help=f"s to wait after each pattern (default {DEFAULT_SETTLE}, dry-run 0)")
    ap.add_argument("--warmup", type=float, default=None, help="s to show the first (white) pattern before capturing (default max(settle, 2), dry-run 0)")
    ap.add_argument("--list-cameras", action="store_true", help="print camera indices 0..4 with resolution and exit")
    ap.add_argument("--flush", type=int, default=3, help="stale frames discarded before capturing")
    ap.add_argument("--average", type=int, default=2, help="captures averaged per pattern")
    ap.add_argument("--backend", choices=["DSHOW", "MSMF"], default=None)
    ap.add_argument("--exposure", type=float, default=-5)
    ap.add_argument("--ae", type=float, default=None, help="AUTO_EXPOSURE value meaning manual (default DSHOW 0.25, MSMF 0)")
    ap.add_argument("--allow-mirror", action="store_true", help="accept a mirrored homography (rear projection)")
    ap.add_argument("--from-dir", default=None, help="re-run decode+fit on a saved scan, no hardware")
    ap.add_argument("--dry-run", action="store_true", help="simulated camera and display, no hardware")
    a = ap.parse_args(argv)
    if a.settle is None:
        a.settle = 0.0 if a.dry_run else DEFAULT_SETTLE
    if a.warmup is None:
        a.warmup = 0.0 if a.dry_run else max(a.settle, 2.0)
    return a


def main(argv=None):
    a = parse_args(argv)
    if a.list_cameras:
        list_cameras()
        return 0
    out = a.out or a.from_dir or os.path.join("out", time.strftime("scan_%Y%m%d_%H%M%S"))
    if a.from_dir:
        return run_from_dir(a.from_dir, out, a)
    if a.dry_run:
        disp = SimDisplay()
        return run_scan(disp, SimCamera(disp), out, a)
    import glfw  # lazy: tests run without glfw/moderngl
    if not glfw.init():
        raise SystemExit("glfw init failed")
    try:
        mon = pick_monitor(glfw, a.monitor, a.force)  # refuse before touching camera or opening a window
        cam = OpenCVCamera(a.camera, a.backend, a.exposure, a.ae)
        try:
            disp = GlfwDisplay(glfw, mon)
            try:
                return run_scan(disp, cam, out, a)
            finally:
                disp.close()
        finally:
            cam.close()
    finally:
        glfw.terminate()


def cli(argv=None):
    try:
        return main(argv)
    except KeyboardInterrupt:  # main's finally blocks have already closed window, camera and glfw
        print("aborted")
        return 130


if __name__ == "__main__":
    sys.exit(cli())
