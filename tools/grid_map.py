"""Manual projection-mapping grid (glfw + moderngl). Run on native Windows Python.

Align a control grid by hand on the projector monitor; animated content is warped onto it.
Several independent panels (door, window, ...) share the projector canvas; each has its own grid and its own
video or effect (model in panels.py). Opens the output only on the projector (never the primary unless --force);
a tkinter control panel on the primary monitor does all the interaction, so the projector never needs focus or a mouse.
See README_grid_map.md.
"""
import argparse
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import panels as pn  # noqa: E402
from wall_test import primary_index, select_monitor  # noqa: E402

# Re-exports: tests, play_video.py and launcher.py (diagnose) import these names from grid_map.
from geom import (DIRS, INSET, MODES, PANEL_PICK, PICK_RADIUS, STEPS, SUBDIV, Grid, _cr_weights, _pad,  # noqa: E402,F401
                  boundary_indices, corner_interp, eval_patch, grid_layout, key_step, move_point, nudge_delta,
                  parse_coord, pick, save_points)
from media import (CV2_MISSING, TOTAL_MAX_BYTES, VIDEO_DIR, VIDEO_MAX_BYTES, Clip, VideoError, VideoSource, _rgb,  # noqa: E402,F401
                   frame_index_from_elapsed, load_video, video_budget)
from render_gl import (FRAG, OVL_FRAG, OVL_VERT, VERT, _overlay, draw_overlay, draw_panel, ensure_gl, frame_panel,  # noqa: E402,F401
                       gl_uv, new_video_texture, release_panel, render_frame, report_error, sync_video, to_ndc,
                       upload_frame)
from panel_ui import make_panel  # noqa: E402,F401
import settings as cfg  # noqa: E402

def _count(lo, hi):
    def f(s):
        v = int(s)
        if not lo <= v <= hi:
            raise argparse.ArgumentTypeError(f"must be {lo}..{hi}")
        return v
    return f


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--monitor", type=int, default=None, help="monitor index (see list)")
    ap.add_argument("--cols", type=_count(2, 9), default=5)
    ap.add_argument("--rows", type=_count(2, 9), default=4)
    ap.add_argument("--seconds", type=float, default=1800.0, help="auto-quit after N seconds")
    ap.add_argument("--file", default=os.path.join(VIDEO_DIR, "panels.json"), help="the panels file (old grid_map.json imports)")
    ap.add_argument("--load", action="store_true", help="load --file at start")
    ap.add_argument("--max-panels", type=_count(1, 12), default=6, help="most panels allowed at once")
    ap.add_argument("--panel-width", type=_count(320, 1600), default=640, help="control-panel canvas width px")
    ap.add_argument("--video", default=None, help="video file to preselect on the first panel and play (mode 7)")
    ap.add_argument("--force", action="store_true", help="allow the primary monitor")
    ap.add_argument("--no-restore", action="store_true", help="ignore the autosave at start")
    ap.add_argument("--home", default=None, help="settings/autosave folder (default: %%LOCALAPPDATA%%\\grid_map; tests/debug)")
    return ap.parse_args(argv)



def startup_note(args):
    """Warn when a saved file is there but will not be loaded (the first save would replace it)."""
    if not args.load and os.path.exists(args.file):
        return "기존 저장 파일이 있습니다: 불러오기 버튼 또는 --load"
    return ""


def start_panels(args, w, h):
    """Pick the start state (settings.choose_startup_source: --load > valid autosave > saved file > default).
    -> (PanelSet, source 'autosave'|'file'|'default', message). A rejected autosave falls back as in settings.py."""
    args.home = args.home or cfg.app_home()
    snap = None
    if not args.no_restore:
        got = cfg.load_best_autosave(args.home, w, h, lambda d: pn.PanelSet.from_dict(
            d, w, h, max(args.max_panels, len(d["panels"]))))
        snap = got[0] if got else None
    source = cfg.choose_startup_source(args.load, snap is not None, os.path.exists(args.file))
    ps = pn.PanelSet(w, h, args.max_panels, args.cols, args.rows)
    other = cfg.other_resolutions(args.home, w, h) if snap is None else []
    msg = f"다른 해상도의 자동저장이 있습니다 (사용 안 함): {', '.join(other)}" if other else ""
    if source == "autosave":
        for p in ps.restore(snap):
            release_panel(p)
        return ps, source, ("자동저장에서 복원함. " + startup_note(args)).strip()
    if source == "file":
        try:
            ps = pn.PanelSet.load(args.file, w, h, args.max_panels)
            ps.cols, ps.rows = args.cols, args.rows
            return ps, source, msg
        except ValueError as e:
            if args.load:
                raise SystemExit(str(e))
            msg = f"저장 파일을 건너뜀: {e}"
    ps.add()
    return ps, "default", msg


# ---- control panel (tkinter, primary monitor; not unit tested) ----

def main(argv=None):
    args = parse_args(argv)
    try:
        import tkinter
    except ImportError:
        raise SystemExit("tkinter missing in this Python (reinstall python.org Python with tcl/tk)")
    import glfw  # lazy: tests run without glfw/moderngl
    import moderngl

    if not glfw.init():
        raise SystemExit("glfw init failed")
    root = ps = st = None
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
        w, h = vm.size.width, vm.size.height
        ps, source, note = start_panels(args, w, h)
        glfw.window_hint(glfw.AUTO_ICONIFY, glfw.FALSE)
        glfw.window_hint(glfw.FOCUSED, glfw.FALSE)  # output only: never steal focus from the panel
        glfw.window_hint(glfw.FOCUS_ON_SHOW, glfw.FALSE)
        glfw.window_hint(glfw.REFRESH_RATE, vm.refresh_rate)
        win = glfw.create_window(w, h, "grid_map", mons[idx], None)
        if not win:
            raise SystemExit("could not create window")
        glfw.set_input_mode(win, glfw.CURSOR, glfw.CURSOR_HIDDEN)
        glfw.make_context_current(win)
        glfw.swap_interval(1)
        ctx = moderngl.create_context()
        ctx.enable(moderngl.PROGRAM_POINT_SIZE)
        prog = ctx.program(vertex_shader=VERT, fragment_shader=FRAG)
        ovl = ctx.program(vertex_shader=OVL_VERT, fragment_shader=OVL_FRAG)

        # Plain-dict render state; the UI sets these keys (documented in render_gl.render_frame).
        st = {"overlay": True, "black": True, "dirty": True, "quit": False, "blackout": False, "fade": 1.0,
              "outline": False, "flash_until": 0.0, "cross_until": 0.0, "paused_all": False, "line_px": 1}
        root, redraw = make_panel(ps, st, args, w, h)
        warn = st["load_videos"]() if source == "file" else st["attach_pending"]() if source == "autosave" else ""
        warn = warn.strip() or note
        if warn:
            st["say"](warn)
        if args.video:
            ps.select(0)
            st["open"](args.video)
        print("Control panel is on the main monitor; the projector window needs no clicks.")

        t0 = time.time()
        try:
            while not glfw.window_should_close(win) and not st["quit"]:
                t = time.time() - t0
                if t > args.seconds:
                    break
                if st["dirty"]:
                    redraw()
                    st["dirty"] = False
                st["tick"](time.monotonic())  # autosave when due, fps
                fw, fh = glfw.get_framebuffer_size(win)
                ctx.viewport = (0, 0, fw, fh)
                ctx.clear(0.0, 0.0, 0.0)
                render_frame(ctx, prog, ovl, ps, st, time.monotonic(), w, h)
                glfw.swap_buffers(win)
                glfw.poll_events()
                try:
                    root.update()
                except tkinter.TclError:  # panel destroyed
                    break
        except KeyboardInterrupt:
            print("interrupted, closing")
        except Exception:
            traceback.print_exc()  # fatal: show why before the window closes
            raise
    finally:
        if st and st.get("shutdown"):  # final autosave + settings, also after Ctrl+C or a crash
            try:
                st["shutdown"]()
            except Exception:
                traceback.print_exc()
        for p in (ps.panels if ps else []):
            release_panel(p)
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
        glfw.terminate()


if __name__ == "__main__":
    main()
