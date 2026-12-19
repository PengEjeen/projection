"""Launcher + diagnostics: python launcher.py <tool> [args...]

Every run tees stdout/stderr into out/logs/<tool>_YYYYmmdd_HHMMSS.log (flushed on every write)
so a crash that closes the console still leaves evidence. tool: grid_map play_video wall_test scan diagnose
"""
import faulthandler
import importlib
import os
import platform
import re
import sys
import tempfile
import threading
import time
import traceback

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS_DIR)
TOOLS = ("grid_map", "play_video", "wall_test", "scan", "diagnose")
KEEP = 30
LOG_RE = re.compile(r"^[a-z_]+_(\d{8}_\d{6})\.log$")
USAGE = "usage: python launcher.py <tool> [tool args...]   tool in: " + " ".join(TOOLS)


class Tee:
    """Write to console and log file; flush both every time; never raise (console may be missing/closed)."""

    def __init__(self, stream, fh):
        self.stream, self.fh = stream, fh

    def write(self, s):
        if self.stream is not None:
            try:
                self.stream.write(s)
                self.stream.flush()
            except Exception:
                try:  # e.g. cp949 console cannot encode a character
                    enc = getattr(self.stream, "encoding", None) or "ascii"
                    self.stream.write(s.encode(enc, "replace").decode(enc))
                    self.stream.flush()
                except Exception:
                    pass
        try:
            self.fh.write(s)
            self.fh.flush()
        except Exception:
            pass
        return len(s)

    def flush(self):
        pass  # already flushed on every write

    def __getattr__(self, name):
        return getattr(self.stream if self.stream is not None else self.fh, name)


def rotate(logdir, keep=KEEP):
    """Delete all but the newest `keep` files whose name matches LOG_RE (nothing else is touched)."""
    try:
        found = sorted((m.group(1), n) for n in os.listdir(logdir) if (m := LOG_RE.match(n)))
        for _, n in found[:-keep] if keep else found:
            try:
                os.remove(os.path.join(logdir, n))
            except OSError:
                pass
    except OSError:
        pass


def open_log(tool, root=ROOT):
    """Open a timestamped log under <root>/out/logs, else under %TEMP%. Returns (file, path)."""
    name = f"{tool}_{time.strftime('%Y%m%d_%H%M%S')}.log"
    for d in (os.path.join(root, "out", "logs"), os.path.join(tempfile.gettempdir(), "projection_logs")):
        try:
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, name)
            fh = open(path, "w", encoding="utf-8", errors="replace", buffering=1)
        except OSError as e:
            print(f"cannot use log dir {d}: {e}", file=sys.stderr)
            continue
        if root not in d:
            print(f"log dir fallback: {d}")
        rotate(d)
        return fh, path
    return None, "(no log file: neither out/logs nor TEMP is writable)"


def _ver(name):
    try:
        m = importlib.import_module(name)
        return str(getattr(m, "__version__", getattr(m, "version", "?")))
    except Exception as e:  # ImportError, or a DLL load failure
        return f"MISSING ({type(e).__name__}: {e})"


def write_header(out, tool, args):
    p = lambda s="": print(s, file=out)  # noqa: E731
    p(f"=== {tool} log {time.strftime('%Y-%m-%d %H:%M:%S')} ===")
    p(f"python: {sys.version.replace(chr(10), ' ')}")
    p(f"executable: {sys.executable}")
    p(f"platform: {platform.platform()} {platform.machine()}")
    p(f"argv: {args}")
    p(f"cwd: {os.getcwd()}")
    for pk in ("glfw", "moderngl", "numpy", "cv2", "scipy"):
        p(f"{pk}: {_ver(pk)}")
    try:
        import tkinter
        p(f"tkinter TkVersion: {tkinter.TkVersion}")
    except Exception as e:
        p(f"tkinter TkVersion: MISSING ({type(e).__name__}: {e})")
    for k in ("DISPLAY", "SESSIONNAME", "PROCESSOR_ARCHITECTURE", "TEMP"):
        p(f"env {k}: {os.environ.get(k)}")
    p("=" * 40)


def _notify(tool, msg, path):
    """Pop up the error for grid_map users who have no console open. Callers guard this."""
    if tool != "grid_map":
        return
    import tkinter
    from tkinter import messagebox
    r = tkinter.Tk()
    r.withdraw()
    messagebox.showerror("grid_map error", f"{msg}\n\nlog: {path}")
    r.destroy()


def make_excepthook(out, tool, path):
    def hook(etype, value, tb):
        try:
            text = "".join(traceback.format_exception(etype, value, tb))
            out.write(f"UNCAUGHT EXCEPTION:\n{text}")
        except Exception:
            pass
        try:
            _notify(tool, f"{getattr(etype, '__name__', etype)}: {value}", path)
        except Exception:
            pass
    return hook


def _check(results, out, name, fn):
    try:
        detail = fn()
        results.append((name, True))
        print(f"PASS {name}" + (f": {detail}" if detail else ""), file=out)
    except BaseException as e:  # a check must never stop the others
        results.append((name, False))
        print(f"FAIL {name}: {type(e).__name__}: {e}", file=out)


def diagnose(out, root=ROOT):
    """Invisible-only checks; returns True when every check passed."""
    res, st = [], {}
    c = lambda name, fn: _check(res, out, name, fn)  # noqa: E731

    def pkgs():
        bad = [p for p in ("glfw", "moderngl", "numpy", "cv2") if _ver(p).startswith("MISSING")]
        for p in ("glfw", "moderngl", "numpy", "cv2", "scipy"):
            print(f"  {p}: {_ver(p)}", file=out)
        if bad:
            raise RuntimeError("missing: " + ", ".join(bad))

    def glfw_init():
        import glfw
        st["glfw"] = glfw
        if not glfw.init():
            raise RuntimeError("glfw.init() returned false")
        st["init"] = True

    def monitors():
        g = st["glfw"]
        from ctypes import c_void_p, cast
        addr = lambda m: cast(m, c_void_p).value if not isinstance(m, str) else m  # noqa: E731
        prim = addr(g.get_primary_monitor())
        ms = g.get_monitors()
        for i, m in enumerate(ms):
            vm, n = g.get_video_mode(m), g.get_monitor_name(m)
            n = n.decode(errors="replace") if isinstance(n, bytes) else n
            print(f"  [{i}] {n} {vm.size.width}x{vm.size.height}@{vm.refresh_rate}Hz "
                  f"pos={tuple(g.get_monitor_pos(m))}{' (primary)' if addr(m) == prim else ''}", file=out)
        if not ms:
            raise RuntimeError("no monitors")
        return f"{len(ms)} monitor(s)"

    def window():
        g = st["glfw"]
        g.window_hint(g.VISIBLE, g.FALSE)
        g.window_hint(g.FOCUSED, g.FALSE)
        g.window_hint(g.CONTEXT_VERSION_MAJOR, 3)
        g.window_hint(g.CONTEXT_VERSION_MINOR, 3)
        g.window_hint(g.OPENGL_PROFILE, g.OPENGL_CORE_PROFILE)
        g.window_hint(g.OPENGL_FORWARD_COMPAT, g.TRUE)
        w = g.create_window(64, 64, "diag", None, None)
        if not w:
            raise RuntimeError("create_window failed (no OpenGL 3.3 core context)")
        st["win"] = w
        g.make_context_current(w)
        import moderngl
        st["ctx"] = ctx = moderngl.create_context()
        i = ctx.info
        for k in ("GL_VENDOR", "GL_RENDERER", "GL_VERSION"):
            print(f"  {k}: {i.get(k)}", file=out)

    def shaders():
        import grid_map as gm
        ctx = st["ctx"]
        errs = []
        for nm, v, f in (("main", gm.VERT, gm.FRAG), ("overlay", gm.OVL_VERT, gm.OVL_FRAG)):
            try:
                ctx.program(vertex_shader=v, fragment_shader=f)
                print(f"  shader {nm}: OK", file=out)
            except Exception as e:
                print(f"  shader {nm}: COMPILE ERROR\n{e}", file=out)
                errs.append(nm)
        if errs:
            raise RuntimeError("shader compile failed: " + ", ".join(errs))

    def offscreen():
        ctx = st["ctx"]
        fbo = ctx.simple_framebuffer((64, 64))
        fbo.use()
        fbo.clear(0.2, 0.4, 0.6, 1.0)
        n = len(fbo.read())
        ctx.finish()
        if str(ctx.error) != "GL_NO_ERROR":
            raise RuntimeError(f"ctx.error = {ctx.error}")
        return f"64x64 clear+read {n} bytes"

    def tk():
        import tkinter
        r = tkinter.Tk()
        r.withdraw()
        r.update()
        v = r.tk.call("info", "patchlevel")
        r.destroy()
        return f"Tk {v}"

    def video():
        p = os.path.join(root, "out", "videos", "window_rain.mp4")
        if not os.path.exists(p):
            return "sample video not present (skipped)"
        import cv2
        cap = cv2.VideoCapture(p)
        try:
            ok, fr = cap.read()
        finally:
            cap.release()
        if not ok:
            raise RuntimeError(f"cannot read a frame from {p}")
        return f"frame shape {fr.shape}"

    def writable():
        for d in (os.path.join(root, "out"), os.path.join(root, "out", "logs")):
            os.makedirs(d, exist_ok=True)
            t = os.path.join(d, ".write_test")
            with open(t, "w", encoding="utf-8") as f:
                f.write("x")
            os.remove(t)

    c("package imports", pkgs)
    c("glfw init", glfw_init)
    c("monitors", monitors)
    c("invisible GL 3.3 window + moderngl context", window)
    c("grid_map shaders compile", shaders)
    c("offscreen render", offscreen)
    c("tkinter withdrawn root", tk)
    c("cv2 video open/read", video)
    c("write access out/ and out/logs", writable)
    for fn in (lambda: st["win"] and st["glfw"].destroy_window(st["win"]),
               lambda: st.get("init") and st["glfw"].terminate()):
        try:
            fn()
        except Exception:
            pass
    bad = [n for n, ok in res if not ok]
    print(f"SUMMARY: {len(res) - len(bad)}/{len(res)} passed" + (f"; FAILED: {', '.join(bad)}" if bad else " - ALL OK"),
          file=out)
    return not bad


def _run(tool, args, root, path):
    """Run the tool; returns the exit code. All outcomes are written to the (teed) streams."""
    try:
        if tool == "diagnose":
            return 0 if diagnose(sys.stdout, root) else 1
        sys.path.insert(0, TOOLS_DIR)
        mod = importlib.import_module(tool)  # import, never runpy: avoids a second __main__ copy
        sys.argv = [tool, *args]
        mod.main()
        print("exit: normal")
        return 0
    except SystemExit as e:
        code = e.code
        print(f"exit: SystemExit({code!r})")
        if isinstance(code, str):
            print(code, file=sys.stderr)  # what Python would have printed; it must land in the log
            try:
                _notify(tool, code, path)
            except Exception:
                pass
            return 1
        return code or 0
    except KeyboardInterrupt:
        print("exit: KeyboardInterrupt")
        return 130
    except BaseException:
        print("exit: exception", file=sys.stderr)
        sys.excepthook(*sys.exc_info())
        return 1


def main(argv=None, root=ROOT):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in TOOLS:
        print(USAGE, file=sys.stderr)
        return 2
    tool, args = argv[0], argv[1:]
    fh, path = open_log(tool, root)
    old = sys.stdout, sys.stderr, sys.excepthook, threading.excepthook
    was_fh = faulthandler.is_enabled()
    if fh:
        sys.stdout, sys.stderr = Tee(old[0], fh), Tee(old[1], fh)
        faulthandler.enable(file=fh)  # native crash (GL driver) leaves a Python stack in the log
    hook = make_excepthook(sys.stderr, tool, path)
    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)
    try:
        write_header(sys.stdout, tool, argv)
        rc = _run(tool, args, root, path)
    finally:
        sys.stdout, sys.stderr, sys.excepthook, threading.excepthook = old
        faulthandler.disable()
        if was_fh:
            try:
                faulthandler.enable()  # restore the host's handler (e.g. pytest)
            except Exception:
                pass
        if fh:
            fh.close()
    print(f"log: {path}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
