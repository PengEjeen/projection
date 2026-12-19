"""WP5 UI shell: layout, wiring of every control to the model/render state, undo + autosave plumbing, startup/restore,
shutdown. Tk scenarios run in ONE subprocess under xvfb (never the real display); each is its own pytest test.
"""
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback

import numpy as np
import pytest

TOOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools")
sys.path.insert(0, TOOLS)
import grid_map as gm  # noqa: E402
import panel_ui  # noqa: E402
import panels as pn  # noqa: E402
import ui_keys  # noqa: E402
import settings as cfg  # noqa: E402

W, H = 1280, 720
SCENARIOS = {}


def scenario(f):
    SCENARIOS[f.__name__] = f
    return f


# ---- pure ----

def test_tips_are_nonempty_texts():
    assert len(panel_ui.TIPS) > 60 and all(isinstance(t, str) and t.strip() for t in panel_ui.TIPS.values())


def test_tip_format_has_shortcut_where_the_spec_defines_one():
    t = panel_ui.TIPS
    assert t["blackout"] == "프로젝터 전체를 서서히 검게 (B)"
    assert t["flash"] == "선택한 투사면을 프로젝터에서 깜빡여 위치 확인 (I)"
    assert t["undo"].endswith("(Ctrl+Z)") and t["redo"].endswith("(Ctrl+Y)") and t["save"].endswith("(Ctrl+S)")


def test_readme_does_not_claim_that_play_and_pause_can_be_undone():
    text = open(os.path.join(TOOLS, "README_grid_map.md"), encoding="utf-8").read()
    assert "재생/일시정지는 되돌리기 대상이 아닙니다" in text and "모두 `Ctrl+Z`로 되돌릴 수 있습니다" not in text


def test_clip_text():
    from types import SimpleNamespace as NS
    assert panel_ui.clip_text(NS(name="a.png", w=8, h=4, is_still=True, fps=1.0, n=1)) == "a.png  8x4  그림"
    assert panel_ui.clip_text(NS(name="a.mp4", w=1280, h=720, is_still=False, fps=29.97, n=90)) == "a.mp4  1280x720  30fps  90프레임"
    assert panel_ui.clip_text(NS(live=True, describe=lambda: "창: 게임  640x360")) == "창: 게임  640x360"


def test_label_of_a_window_source_is_its_title():
    ps = pn.PanelSet(W, H)
    ps.add()
    ps.panels[0].mode, ps.panels[0].video = 7, "window:https://a/b - 브라우저"
    assert ps.panels[0].label() == "https://a/b - 브라우저"


def test_readme_covers_window_and_wallpaper_sources():
    text = open(os.path.join(TOOLS, "README_grid_map.md"), encoding="utf-8").read()
    assert "`창…`" in text and "`월페이퍼…`" in text and "Wallpaper Engine이 설치" in text and "다시 실행하지 않습니다" in text


def test_new_cli_flags():
    a = gm.parse_args([])
    assert a.no_restore is False and a.home is None
    a = gm.parse_args(["--no-restore", "--home", "/x"])
    assert a.no_restore is True and a.home == "/x"


def _snap_ps(w=W, h=H):
    ps = pn.PanelSet(w, h)
    for n in ("문", "창문"):
        ps.add()
        ps.rename(ps.sel, n)
    ps.panels[0].look.brightness = 1.4
    ps.panels[1].video = "/some/where/clip.mp4"
    ps.panels[1].mode = 7
    ps.glob = {"out_xform": "mirror_h", "master": 0.6}
    ps.select(1)
    return ps


def test_start_panels_restores_autosave_and_attach_flags(tmp_path):
    ps = _snap_ps()
    cfg.write_autosave(ps.snapshot(), W, H, str(tmp_path))
    a = gm.parse_args(["--file", str(tmp_path / "p.json"), "--home", str(tmp_path)])
    ps2, source, note = gm.start_panels(a, W, H)
    assert source == "autosave" and ps2.snapshot() == ps.snapshot() and "자동저장" in note
    assert all(p.needs_attach for p in ps2.panels)  # the UI must attach media and clear this


def test_start_panels_priority(tmp_path):
    ps = _snap_ps()
    cfg.write_autosave(ps.snapshot(), W, H, str(tmp_path))
    f = tmp_path / "p.json"
    other = pn.PanelSet(W, H)
    other.add()
    other.save(str(f))
    base = ["--file", str(f), "--home", str(tmp_path)]
    assert gm.start_panels(gm.parse_args(base), W, H)[1] == "autosave"
    ps2, src, _ = gm.start_panels(gm.parse_args(base + ["--load"]), W, H)
    assert src == "file" and len(ps2.panels) == 1  # explicit --load beats a valid autosave
    ps2, src, _ = gm.start_panels(gm.parse_args(base + ["--no-restore"]), W, H)
    assert src == "file" and len(ps2.panels) == 1  # no autosave: the existing saved file
    f.unlink()
    ps2, src, _ = gm.start_panels(gm.parse_args(base + ["--no-restore"]), W, H)
    assert src == "default" and len(ps2.panels) == 1 and ps2.panels[0].name == "Panel 1"


def test_start_panels_corrupt_autosave_falls_back_to_backup_then_default(tmp_path):
    ps = _snap_ps()
    cfg.write_autosave(ps.snapshot(), W, H, str(tmp_path), now=1000.0)
    (tmp_path / "autosave_1280x720.json").write_text("{not json")
    a = gm.parse_args(["--file", str(tmp_path / "p.json"), "--home", str(tmp_path)])
    ps2, src, _ = gm.start_panels(a, W, H)
    assert src == "autosave" and ps2.snapshot() == ps.snapshot()  # newest valid backup
    assert (tmp_path / "autosave_1280x720.json.rejected").exists()
    for f in (tmp_path / "backups").iterdir():
        f.write_text("also bad")
    (tmp_path / "autosave_1280x720.json").write_text("[]")
    ps3, src, _ = gm.start_panels(a, W, H)
    assert src == "default" and len(ps3.panels) == 1


def test_start_panels_other_screen_size_is_not_used_and_not_rejected(tmp_path):
    cfg.write_autosave(_snap_ps(1920, 1080).snapshot(), 1920, 1080, str(tmp_path))
    a = gm.parse_args(["--file", str(tmp_path / "p.json"), "--home", str(tmp_path)])
    _, src, _ = gm.start_panels(a, W, H)
    assert src == "default" and (tmp_path / "autosave_1920x1080.json").exists() and not list(tmp_path.glob("*.rejected"))


def test_other_resolution_session_does_not_destroy_the_good_autosave(tmp_path):
    ps = pn.PanelSet(1920, 1080)
    ps.add()
    ps.rename(0, "DOOR")
    cfg.write_autosave(ps.snapshot(), 1920, 1080, str(tmp_path))
    a = gm.parse_args(["--file", str(tmp_path / "p.json"), "--home", str(tmp_path)])
    ps2, src, msg = gm.start_panels(a, 1280, 720)  # other projector: starts fresh, says why
    assert src == "default" and "1920x1080" in msg
    cfg.write_autosave(ps2.snapshot(), 1280, 720, str(tmp_path))  # its shutdown() autosave
    ps3, src, _ = gm.start_panels(a, 1920, 1080)
    assert src == "autosave" and ps3.panels[0].name == "DOOR"


def test_start_panels_old_unsized_autosave_is_a_fallback(tmp_path):
    ps = _snap_ps()
    (tmp_path / "autosave.json").write_text(json.dumps(ps.snapshot()), encoding="utf-8")
    a = gm.parse_args(["--file", str(tmp_path / "p.json"), "--home", str(tmp_path)])
    assert gm.start_panels(a, 1920, 1080)[1] == "default" and (tmp_path / "autosave.json").exists()
    ps2, src, _ = gm.start_panels(a, W, H)
    assert src == "autosave" and ps2.snapshot() == ps.snapshot()


def test_start_panels_bad_saved_file_without_load_falls_back_with_message(tmp_path):
    f = tmp_path / "p.json"
    f.write_text("{bad")
    a = gm.parse_args(["--file", str(f), "--home", str(tmp_path)])
    ps, src, msg = gm.start_panels(a, W, H)
    assert src == "default" and msg and len(ps.panels) == 1
    with pytest.raises(SystemExit):
        gm.start_panels(gm.parse_args(["--file", str(f), "--home", str(tmp_path), "--load"]), W, H)


# ---- Tk helpers (driver side) ----

class UI:
    """One control panel on the virtual display with 3 panels, its own temp home. Never touches the real autosave."""

    def __init__(self, n=3, argv=(), home=None, ps=None, geometry=None, w=W, h=H, start_geometry=None, open_all=True, first_run=False):
        self.tmp = home or tempfile.mkdtemp()
        os.environ["GRID_MAP_HOME"] = self.tmp
        if not first_run:  # the first-run help overlay would swallow the first key of every scenario
            cfg.save_settings(self.tmp, {**cfg.load_settings(self.tmp), "first_run_done": True})
        if start_geometry:  # as if the last session ended with this window size
            cfg.save_settings(self.tmp, {**cfg.load_settings(self.tmp), "geometry": start_geometry})
        self.ps = ps or pn.PanelSet(w, h)
        while len(self.ps.panels) < n:
            self.ps.add()
        self.args = gm.parse_args(["--file", os.path.join(self.tmp, "p.json"), "--home", self.tmp, *argv])
        self.st = {"overlay": True, "black": True, "dirty": True, "quit": False}
        self.root, self.redraw = gm.make_panel(self.ps, self.st, self.args, w, h)
        self.errs = []
        self.root.report_callback_exception = lambda *a: self.errs.append(a)
        self.ctx, self.stack, self.auto = self.st["ctx"], self.st["undo_stack"], self.st["autosaver"]
        self.by = {}
        self._walk(self.root)
        assert len(self.by) == len(set(map(str, self.by.values()))), "widget names must be unique"
        if geometry:
            self.root.geometry(geometry)
        if open_all:  # controls inside a collapsed section are not mapped and get no mouse events
            for sec in self.ctx.sections.values():
                sec.set_open(True)
        self.pump()

    def _walk(self, w):
        for c in w.winfo_children():
            self.by[str(c).rsplit(".", 1)[-1]] = c
            self._walk(c)

    def pump(self):
        for _ in range(3):
            self.root.update()
            if self.st["dirty"]:
                self.redraw()
                self.st["dirty"] = False

    def w(self, name):
        return self.by[name]

    def press(self, name):
        self.w(name).invoke()
        self.pump()

    def show(self, widget):
        for page in self.ctx.tabs.tabs():
            if str(widget).startswith(page + "."):
                self.ctx.tabs.select(page)
                self.root.update()

    def key(self, widget, seq):
        widget.focus_force()
        self.root.update()
        widget.event_generate(seq)
        self.pump()

    def type_into(self, name, text, ret=True):
        e = self.w(name)
        self.show(e)
        e.focus_force()
        e.delete(0, "end")
        e.insert(0, text)
        if ret:
            e.event_generate("<Return>")
        self.pump()

    def dbl(self, widget):
        """A double click (event_generate refuses the Double modifier; two quick clicks are detected by Tk)."""
        self.show(widget)
        for _ in range(2):
            widget.event_generate("<ButtonPress-1>", x=3, y=3)
            widget.event_generate("<ButtonRelease-1>", x=3, y=3)
        self.pump()

    @property
    def p(self):
        return self.ps.selected

    def undo_steps(self):
        n = 0
        while self.stack.can_undo:
            self.st["undo"]()
            n += 1
        return n

    def close(self):
        assert not self.errs, self.errs
        self.root.destroy()


@contextlib.contextmanager
def fake_media(clip=None):
    clip = clip or gm.Clip("fake.mp4", 30, 10.0, 4, 2, frames=[np.zeros((2, 4, 3), np.uint8)] * 30)
    real = panel_ui.load_media
    panel_ui.load_media = lambda path, **kw: clip
    try:
        yield clip
    finally:
        panel_ui.load_media = real


# ---- layout ----

@scenario
def layout_1280_canvas_is_wide():
    ui = UI(geometry="1280x800+0+0")
    cv = ui.ctx.cv
    assert cv.winfo_width() >= 700, cv.winfo_width()
    assert ui.root.minsize() == (960, 600)
    assert tuple(ui.w("list").cget("displaycolumns")) == ("vis", "name", "content")
    assert (ui.w("master").winfo_ismapped() and ui.w("out_xform").winfo_ismapped() and not ui.w("more").winfo_ismapped())
    assert ui.w("blackout").cget("text").endswith("블랙아웃")  # wide: glyph + text
    assert ui.w("st_mem").winfo_ismapped()
    ui.close()


@scenario
def layout_1024_collapses_and_keeps_canvas_usable():
    ui = UI(geometry="1024x640+0+0")
    cv = ui.ctx.cv
    assert cv.winfo_width() >= 400 and cv.winfo_height() >= 225, (cv.winfo_width(), cv.winfo_height())
    assert tuple(ui.w("list").cget("displaycolumns")) == ("vis", "name")  # content column hidden
    assert not ui.w("master").winfo_ismapped() and not ui.w("out_xform").winfo_ismapped() and ui.w("more").winfo_ismapped()
    assert "블랙아웃" not in ui.w("blackout").cget("text") and ui.w("play_all").cget("text") == ui.w("play_all").cget("text").strip()
    assert ui.w("open").cget("text") == "열기"  # buttons without a glyph keep their text
    ui.root.geometry("1280x800+0+0")
    ui.pump()
    assert tuple(ui.w("list").cget("displaycolumns")) == ("vis", "name", "content")
    assert ui.w("master").winfo_ismapped() and ui.w("blackout").cget("text").endswith("블랙아웃")
    ui.root.geometry("1280x640+0+0")  # below 700 px tall the status bar drops the decode field
    ui.pump()
    assert not ui.w("st_mem").winfo_ismapped()
    ui.close()


@contextlib.contextmanager
def _scaled_ui(pct, geometry):
    """A UI on a screen whose Tk scaling is pct percent (96 dpi = 100). Tk keeps the scaling per display: it is put back."""
    import tkinter as tk
    orig, before = tk.Tk.__init__, []

    def init(self, *a, **k):
        orig(self, *a, **k)
        before.append(self.tk.call("tk", "scaling"))
        self.tk.call("tk", "scaling", 96 * pct / 100 / 72)
    tk.Tk.__init__ = init
    try:
        ui = UI(geometry=geometry)
    finally:
        tk.Tk.__init__ = orig
    try:
        yield ui
    finally:
        ui.root.tk.call("tk", "scaling", before[0])
        ui.close()


@scenario
def toolbar_holds_blackout_and_help_and_bars_fit_at_100_150_200_percent():
    import ui_theme
    out = []
    for pct in (100, 150, 200):
        for geo in ("1280x800+0+0", "1024x640+0+0", "960x600+0+0"):
            with _scaled_ui(pct, geo) as ui:
                for _ in range(3):
                    ui.pump()
                assert abs(ui_theme.K[0] - pct / 100) < 0.02, (pct, ui_theme.K[0])
                for n in ("blackout", "help"):
                    b = ui.w(n)
                    assert b.winfo_ismapped() and b.winfo_width() >= b.winfo_reqwidth(), (pct, geo, n, b.winfo_width(), b.winfo_reqwidth())
                bar, sbar = ui.w("blackout").master, ui.w("st_fps").master
                for f in (bar, sbar):  # the bars grow to fit their content instead of clipping it
                    assert f.winfo_height() >= f.winfo_reqheight() >= max(c.winfo_reqheight() for c in f.winfo_children()), (pct, geo, f)
                assert bar.winfo_height() >= ui_theme.TOOLBAR_H and sbar.winfo_height() >= ui_theme.STATUS_H
                assert bar.winfo_reqwidth() <= ui.root.winfo_width() or not ui.w("scene").winfo_ismapped(), (pct, geo)  # else everything optional is already in the menu
                assert ui.ctx.cv.winfo_width() >= 100, (pct, geo, ui.ctx.cv.winfo_width())
                assert int(ui.root.tk.call("ttk::style", "lookup", "Treeview", "-rowheight")) >= ui_theme.F["body"].metrics("linespace") + 8
                out.append((pct, geo, ui.w("blackout").winfo_width(), ui.w("help").winfo_width(), bar.winfo_reqwidth(), ui.ctx.cv.winfo_width()))
    print("DPI", out)


@scenario
def canvas_resizes_and_stays_16_9_letterboxed():
    ui = UI(geometry="1100x900+0+0")
    cv, v = ui.ctx.cv, ui.ctx.view
    assert (v.cw, v.ch) == (cv.winfo_width(), cv.winfo_height())
    rect = [i for i in cv.find_all() if cv.type(i) == "rectangle"][0]
    x0, y0, x1, y1 = cv.coords(rect)
    assert abs((x1 - x0) / (y1 - y0) - 16 / 9) < 0.01 and x1 - x0 <= cv.winfo_width() + 1 and y1 - y0 <= cv.winfo_height() + 1
    old = x1 - x0
    ui.root.geometry("1400x900+0+0")
    ui.pump()
    x0, y0, x1, y1 = cv.coords([i for i in cv.find_all() if cv.type(i) == "rectangle"][0])
    assert x1 - x0 > old and abs((x1 - x0) / (y1 - y0) - 16 / 9) < 0.01  # redrawn bigger after <Configure>
    ui.close()


@scenario
def canvas_draws_selection_colours_and_dashes_hidden_panels():
    ui = UI()
    ps = ui.ps
    ps.select(0)
    ps.panels[0].grid.add_indices([1, 2])
    ps.set_visible(2, False)
    ui.st["dirty"] = True
    ui.pump()
    cv = ui.ctx.cv
    ovals = [cv.itemcget(i, "outline") for i in cv.find_all() if cv.type(i) == "oval"]
    from ui_theme import PAL
    assert ovals.count(PAL["sel_pt"]) == 3 and PAL["other_pt"] in ovals  # primary + 2 other selected, rest cyan
    ps.panels[0].grid.toggle_corner()
    ui.st["dirty"] = True
    ui.pump()
    assert PAL["inactive_pt"] in [cv.itemcget(i, "outline") for i in cv.find_all() if cv.type(i) == "oval"]
    assert any(cv.itemcget(i, "dash") for i in cv.find_all() if cv.type(i) == "line")  # hidden panel 3 is dashed
    ui.close()


# ---- tips and focus ----

@scenario
def tips_and_widgets_match():
    from tkinter import ttk
    ui = UI()
    names = set(ui.by)
    missing = [n for n in panel_ui.TIPS if n not in names]
    assert not missing, missing
    cmd = []
    for n, w in ui.by.items():
        try:
            has = "command" in w.keys() and bool(str(w.cget("command")))
        except Exception:
            has = False
        if has:
            cmd.append(n)
    untipped = [n for n in cmd if n not in panel_ui.TIPS]
    assert not untipped, untipped
    assert len(cmd) > 40  # sanity: the walk really saw the inspector too
    assert set(ui.ctx.tips) == set(panel_ui.TIPS)
    for n in ("blackout", "undo", "mode3", "s_brightness"):
        assert ui.ctx.tips[n].delay == 500
    ui.close()


@scenario
def buttons_do_not_take_focus_so_space_stays_free():
    from tkinter import ttk
    ui = UI()
    bad = [n for n, w in ui.by.items() if isinstance(w, (ttk.Button, ttk.Radiobutton, ttk.Checkbutton, ttk.Menubutton))
           and str(w.cget("takefocus")) != "0"]
    assert not bad, bad
    ui.close()


# ---- toolbar ----

@scenario
def toolbar_blackout_outline_flash_master_xform():
    ui = UI()
    st = ui.st
    ui.press("blackout")
    assert st["blackout"] is True and str(ui.w("blackout").cget("style")) == "Danger.TButton"
    ui.press("blackout")
    assert st["blackout"] is False and str(ui.w("blackout").cget("style")) == "Tool.TButton"
    ui.press("outline")
    assert st["outline"] is True and str(ui.w("outline").cget("style")) == "Accent.TButton"
    ui.press("outline")
    assert st["outline"] is False
    t0 = time.monotonic()
    ui.press("flash")
    assert t0 + 0.3 < st["flash_until"] <= time.monotonic() + 0.41
    ui.w("master").set(0.4)
    assert ui.ps.glob["master"] == pytest.approx(0.4)
    box = ui.w("out_xform")
    for label, key in (("좌우반전", "mirror_h"), ("상하반전", "flip_v"), ("180°", "rot180"), ("기본", "none")):
        box.set(label)
        box.event_generate("<<ComboboxSelected>>")
        ui.pump()
        assert ui.ps.glob["out_xform"] == key, (label, ui.ps.glob)
    ui.press("pause_all")
    assert st["paused_all"] is True
    ui.press("play_all")
    assert st["paused_all"] is False
    ui.press("line2")
    assert st["line_px"] == 4
    ui.press("line0")
    assert st["line_px"] == 1
    ui.press("overlay")
    assert st["overlay"] is False
    ui.press("black")
    assert st["black"] is False
    ui.press("overlay")
    ui.press("black")
    assert st["overlay"] and st["black"]
    ui.close()


@scenario
def overflow_menu_sets_master_and_xform_when_narrow():
    ui = UI(geometry="1024x640+0+0")
    menu = ui.root.nametowidget(ui.w("more").cget("menu"))
    menu.invoke(1)  # 밝기 75%
    assert ui.ps.glob["master"] == pytest.approx(0.75)
    menu.invoke(menu.index("출력 좌우반전"))
    assert ui.ps.glob["out_xform"] in pn.OUT_XFORMS and ui.ps.glob["out_xform"] != "none"
    ui.close()


@scenario
def undo_redo_buttons_walk_the_model():
    ui = UI()
    assert str(ui.w("undo").cget("state")) == "disabled" or "disabled" in ui.w("undo").state()
    ui.press("add")
    assert len(ui.ps.panels) == 4 and "disabled" not in ui.w("undo").state()
    ui.press("undo")
    assert len(ui.ps.panels) == 3 and "disabled" not in ui.w("redo").state()
    ui.press("redo")
    assert len(ui.ps.panels) == 4
    ui.close()


# ---- panel list ----

@scenario
def list_glyph_click_toggles_visibility_and_duplicate_copies_look():
    from ui_theme import G
    ui = UI()
    tree = ui.w("list")
    bx = tree.bbox("1", "#1")
    ui.root.update()
    tree.event_generate("<Button-1>", x=bx[0] + 4, y=bx[1] + 4)
    ui.pump()
    assert not ui.ps.panels[1].visible and tree.item("1", "values")[0] == G["hidden"]
    tree.event_generate("<Button-1>", x=bx[0] + 4, y=bx[1] + 4)
    ui.pump()
    assert ui.ps.panels[1].visible
    ui.ps.select(0)
    ui.pump()
    ui.p.look.brightness, ui.p.speed = 1.7, 2.0
    ui.press("duplicate")
    assert ui.p.look.brightness == 1.7 and ui.p.speed == 2.0 and ui.p.look is not ui.ps.panels[0].look
    ui.close()


@scenario
def list_rows_show_panel_colour_and_content():
    ui = UI()
    tree = ui.w("list")
    ui.ps.panels[0].mode = 4
    ui.st["dirty"] = True
    ui.pump()
    assert tree.item("0", "values")[2] == pn.MODE_KO[4]
    for i, p in enumerate(ui.ps.panels):
        tag = tree.item(str(i), "tags")[0]
        assert str(tree.tag_configure(tag, "foreground")) == pn.panel_color(p.uid, True)
    ui.close()


# ---- inspector: position ----

@scenario
def position_xy_step_nudge_corner_reset():
    ui = UI()
    g = ui.p.grid
    g.sel = 6
    ui.st["dirty"] = True  # as after any real selection change: X/Y show the point
    ui.pump()
    ui.type_into("x", "100")
    ui.type_into("y", "50")
    assert np.allclose(g.points.reshape(-1, 2)[6], (100, 50))
    ui.type_into("x", "abc")
    assert "좌표 오류" in ui.root.getvar(str(ui.w("status").cget("textvariable")))
    g.sel = 6
    g.set_selected(300, 300)
    ui.press("step2")  # 5 px
    ui.press("nudge_right")
    ui.press("nudge_down")
    assert np.allclose(g.points.reshape(-1, 2)[6], (305, 305))
    ui.press("step0")  # 0.25 px
    ui.press("nudge_left")
    assert np.allclose(g.points.reshape(-1, 2)[6], (304.75, 305))
    ui.press("nudge_up")
    assert np.allclose(g.points.reshape(-1, 2)[6], (304.75, 304.75))
    ui.press("pts_corner")
    assert g.corner_only
    ui.press("pts_all")
    assert not g.corner_only
    ui.w("rename").focus_force()
    ui.press("reset")
    assert np.allclose(g.points, pn.Grid(W, H, g.cols, g.rows).points)
    ui.close()


@scenario
def xy_entry_shows_selected_point_and_does_not_clobber_typing():
    ui = UI()
    g = ui.p.grid
    g.sel = 3
    ui.st["dirty"] = True
    ui.pump()
    x, y = g.points.reshape(-1, 2)[3]
    assert float(ui.ctx.v["x"].get()) == pytest.approx(x, abs=0.01) and "P4" in ui.ctx.v["pt_info"].get()
    ui.w("x").focus_force()
    ui.w("x").delete(0, "end")
    ui.w("x").insert(0, "12")
    ui.st["dirty"] = True
    ui.pump()
    assert ui.w("x").get() == "12"
    ui.close()


# ---- inspector: content, look, edge, playback ----

@scenario
def content_modes_media_file_recent_and_clip_info():
    from tkinter import filedialog
    ui = UI()
    for i in range(1, 7):
        ui.press(f"mode{i}")
        assert ui.p.mode == i
    ui.press("mode7")
    assert ui.p.mode == 6 and "미디어" in ui.root.getvar(str(ui.w("status").cget("textvariable")))
    f = os.path.join(ui.tmp, "a.mp4")
    open(f, "w").close()
    real = filedialog.askopenfilename
    seen = {}
    filedialog.askopenfilename = lambda **kw: seen.update(kw) or f
    try:
        with fake_media() as clip:
            ui.press("file")
            assert seen["initialdir"] and ("영상", "*.mp4 *.avi *.mov *.mkv *.webm *.m4v *.wmv *.gif") in list(seen["filetypes"])
            assert ui.p.mode == 7 and ui.p.clip is clip and ui.p.video == os.path.abspath(f)
            assert ui.ctx.v["clip"].get() == "fake.mp4  4x2  10fps  30프레임"
            assert ui.ctx.settings["last_dirs"]["media"] == ui.tmp and ui.ctx.settings["recent"] == [os.path.abspath(f)]
            ui.press("mode3")
            ui.press("mode7")
            assert ui.p.mode == 7
            menu = ui.root.nametowidget(ui.w("recent_media").cget("menu"))
            assert menu.entrycget(0, "label") == "a.mp4"
            ui.press("mode1")
            menu.invoke(0)  # reopen from the recent list
            ui.pump()
            assert ui.p.mode == 7
            tb_menu = ui.root.nametowidget(ui.w("recent").cget("menu"))
            assert tb_menu.entrycget(0, "label") == "a.mp4"
            for i in range(12):  # the recent list keeps 10, newest first
                g = os.path.join(ui.tmp, f"r{i}.mp4")
                open(g, "w").close()
                ui.ctx.st["open"](g)
            assert len(ui.ctx.settings["recent"]) == 10 and ui.ctx.settings["recent"][0].endswith("r11.mp4")
            for fill in ui.ctx.recents:
                fill()
            assert menu.index("end") == 9 and menu.entrycget(0, "label") == "r11.mp4"
            for x in os.listdir(ui.tmp):
                if x.endswith(".mp4"):
                    os.remove(os.path.join(ui.tmp, x))
            for fill in ui.ctx.recents:
                fill()
            assert menu.entrycget(0, "label") == "(없음)"  # missing paths are filtered when the menu is built
    finally:
        filedialog.askopenfilename = real
    ui.close()


@scenario
def look_sliders_spinboxes_and_label_reset():
    ui = UI()
    p = ui.p
    cases = {"brightness": (lambda: p.look.brightness, 1.5, 1.0), "contrast": (lambda: p.look.contrast, 0.5, 1.0),
             "gamma": (lambda: p.look.gamma, 2.0, 1.0), "opacity": (lambda: p.look.opacity, 0.4, 1.0),
             "feather": (lambda: p.look.feather, 0.1, 0.0), "inset_l": (lambda: p.look.inset[0], 0.2, 0.0),
             "inset_t": (lambda: p.look.inset[1], 0.15, 0.0), "inset_r": (lambda: p.look.inset[2], 0.3, 0.0),
             "inset_b": (lambda: p.look.inset[3], 0.05, 0.0)}
    for key, (get, val, default) in cases.items():
        ui.w(f"s_{key}").set(val)
        ui.pump()
        assert get() == pytest.approx(val), key
        assert float(ui.w(f"sp_{key}").get()) == pytest.approx(val, abs=0.0006)  # spinbox follows the slider
        ui.type_into(f"sp_{key}", f"{default}")
        assert get() == pytest.approx(default), key
        assert float(ui.w(f"s_{key}").get()) == pytest.approx(default, abs=0.01)
        ui.w(f"s_{key}").set(val)
        ui.dbl(ui.w(f"l_{key}"))  # double-click the label: default
        assert get() == pytest.approx(default), key
    ui.type_into("sp_brightness", "9")  # clamped to the model range
    assert p.look.brightness == 2.0
    ui.type_into("sp_brightness", "x")  # garbage: refused, model unchanged
    assert p.look.brightness == 2.0
    # other panels untouched
    assert all(q.look == pn.Look() for q in ui.ps.panels if q is not p)
    ui.close()


@scenario
def re_applying_the_same_value_leaves_no_empty_undo_step():
    ui = UI()
    ui.stack.clear()
    ui.type_into("rename", ui.p.name)  # same name
    ui.press("rename_btn")
    ui.press("rot0")  # already 0
    ui.press("fit0")  # already stretch
    assert not ui.stack.can_undo
    ui.press("rot1")
    ui.press("rot1")
    assert ui.undo_steps() == 1
    ui.close()


@scenario
def typed_x_y_apply_when_the_field_loses_focus():
    ui = UI()
    g = ui.p.grid
    g.sel = 6
    ui.stack.clear()
    ui.st["dirty"] = True
    ui.pump()
    e = ui.w("x")
    e.focus_force()
    ui.root.update()
    e.delete(0, "end")
    e.insert(0, "123.5")
    ui.ctx.cv.focus_force()  # no Enter
    ui.pump()
    assert np.isclose(g.points[1, 1][0], 123.5)
    e.focus_force()  # just visiting a field changes nothing
    ui.root.update()
    ui.ctx.cv.focus_force()
    ui.pump()
    assert ui.undo_steps() == 1
    ui.close()


@scenario
def look_tint_flip_rotate_fit():
    from tkinter import colorchooser
    ui = UI()
    p = ui.p
    real = colorchooser.askcolor
    colorchooser.askcolor = lambda **kw: ((170, 187, 204), "#AABBCC")
    try:
        ui.press("tint")
    finally:
        colorchooser.askcolor = real
    assert p.look.tint == "#aabbcc" and ui.w("tint_sw").cget("bg") == "#aabbcc"
    ui.dbl(ui.w("tint_sw"))
    assert p.look.tint == "#ffffff"
    ui.press("flip_h")
    assert p.look.flip_h and not p.look.flip_v
    ui.press("flip_v")
    assert p.look.flip_v
    ui.press("flip_h")
    ui.press("flip_v")
    assert not p.look.flip_h and not p.look.flip_v
    for i, a in enumerate((0, 90, 180, 270)):
        ui.press(f"rot{i}")
        assert p.look.rotate == a
    for i, f in enumerate(("stretch", "contain", "cover")):
        ui.press(f"fit{i}")
        assert p.look.fit == f
    # sync shows the model after the selection changes
    ui.ps.select(1)
    ui.st["dirty"] = True
    ui.pump()
    assert ui.ctx.v["rotate"].get() == "0" and ui.ctx.v["fit"].get() == "stretch"
    ui.close()


@scenario
def playback_speed_start_loop_play_restart():
    ui = UI()
    p = ui.p
    with fake_media() as clip:
        ui.ctx.st["open"](os.path.join(ui.tmp, "m.mp4"))
        assert p.vsrc is not None and p.vsrc.playing
        ui.w("s_speed").set(2.0)
        assert p.speed == 2.0 and p.vsrc.speed == 2.0
        ui.type_into("sp_speed", "0.5")
        assert p.speed == 0.5 and p.vsrc.speed == 0.5
        ui.dbl(ui.w("l_speed"))
        assert p.speed == 1.0 and p.vsrc.speed == 1.0
        ui.type_into("start", "1.5")
        assert p.start == 1.5 and p.vsrc.start == 1.5
        ui.type_into("start", "-3")
        assert p.start == 0.0 and p.vsrc.start == 0.0
        ui.type_into("start", "abc")
        assert p.start == 0.0 and "시작" in ui.root.getvar(str(ui.w("status").cget("textvariable")))
        ui.press("loop")
        assert p.loop is False and p.vsrc.loop is False
        ui.press("loop")
        assert p.loop and p.vsrc.loop
        ui.press("play")
        assert not p.vsrc.playing and ui.ctx.v["play"].get().endswith("재생")
        ui.press("play")
        assert p.vsrc.playing and ui.ctx.v["play"].get().endswith("일시정지")
        time.sleep(0.05)
        ui.press("restart")
        assert p.vsrc.elapsed(time.monotonic()) < 0.05
    ui.close()


@scenario
def media_vsrc_follows_panel_speed_and_start_on_attach():
    ui = UI()
    ui.p.speed, ui.p.start = 2.0, 1.5
    with fake_media():
        ui.ctx.st["open"](os.path.join(ui.tmp, "m.mp4"))
    assert ui.p.vsrc.speed == 2.0 and ui.p.vsrc.start == 1.5
    ui.close()


# ---- undo and autosave plumbing ----

@scenario
def slider_burst_is_one_undo_step_and_marks_autosave_dirty():
    ui = UI()
    ui.auto.mark_saved()
    assert not ui.auto.due(time.monotonic() + 100)
    for v in (1.1, 1.2, 1.3, 1.4, 1.5):
        ui.w("s_brightness").set(v)
    assert ui.p.look.brightness == pytest.approx(1.5)
    assert ui.auto.due(time.monotonic() + 3) and not ui.auto.due(time.monotonic())  # dirty, due only after the delay
    assert ui.st["undo_stack"].can_undo
    assert ui.undo_steps() == 1
    assert ui.p.look.brightness == 1.0
    ui.close()


@scenario
def different_sliders_are_separate_steps_and_redo_restores():
    ui = UI()
    ui.w("s_brightness").set(1.5)
    ui.w("s_contrast").set(0.5)
    ui.st["undo"]()
    assert ui.p.look.contrast == 1.0 and ui.p.look.brightness == pytest.approx(1.5)
    ui.st["undo"]()
    assert ui.p.look.brightness == 1.0
    ui.st["redo"]()
    ui.st["redo"]()
    assert ui.p.look.brightness == pytest.approx(1.5) and ui.p.look.contrast == pytest.approx(0.5)
    ui.close()


@scenario
def drag_and_nudge_bursts_each_push_one_step():
    ui = UI()
    g = ui.p.grid
    v = ui.ctx.view
    start = g.points.copy()
    px, py = g.points[0, 0] * v.scale + (v.ox, v.oy)
    cv = ui.ctx.cv
    cv.focus_force()
    cv.event_generate("<ButtonPress-1>", x=int(px), y=int(py))
    for dx in (5, 10, 15, 20):
        cv.event_generate("<B1-Motion>", x=int(px) + dx, y=int(py) + dx, state=0x100)
    cv.event_generate("<ButtonRelease-1>", x=int(px) + 20, y=int(py) + 20)
    ui.pump()
    assert not np.allclose(g.points, start)
    assert ui.st["cross_until"] > time.monotonic()
    assert ui.undo_steps() == 1 and np.allclose(g.points, start)
    for _ in range(4):
        cv.event_generate("<Right>")
    ui.pump()
    assert not np.allclose(g.points, start)
    assert ui.undo_steps() == 1 and np.allclose(g.points, start)
    ui.close()


@scenario
def xy_entry_edits_coalesce():
    ui = UI()
    ui.p.grid.sel = 6
    ui.type_into("x", "100")
    ui.type_into("y", "50")
    ui.type_into("x", "110")
    assert ui.undo_steps() == 1
    ui.close()


@scenario
def edits_through_every_command_mark_dirty_and_push():
    ui = UI()
    for act in (lambda: ui.press("add"), lambda: ui.press("duplicate"), lambda: ui.press("delete"), lambda: ui.press("up"),
                lambda: ui.press("mode3"), lambda: ui.press("pts_corner"), lambda: ui.press("reset"),
                lambda: ui.press("flip_h"), lambda: ui.press("rot1"), lambda: ui.press("fit2"), lambda: ui.press("loop"),
                lambda: ui.press("visible"), lambda: ui.w("master").set(0.3), lambda: ui.w("s_speed").set(2.0)):
        ui.auto.mark_saved()
        before = ui.ps.snapshot()
        n = len(ui.stack._undo)
        act()
        assert ui.ps.snapshot() != before
        assert len(ui.stack._undo) == n + 1, act
        assert ui.auto.due(time.monotonic() + 3)
    ui.close()


@scenario
def refused_edits_push_nothing():
    ui = UI(n=6)
    n = len(ui.stack._undo)
    ui.press("add")  # 7th panel refused
    ui.ps.panels[:] = ui.ps.panels[:1]
    ui.ps.sel = 0
    ui.press("delete")  # last panel refused
    ui.w("rename").delete(0, "end")
    ui.w("rename").insert(0, "")
    ui.press("rename_btn")
    ui.press("mode7")  # no media yet
    ui.type_into("x", "abc")
    assert len(ui.stack._undo) == n
    ui.close()


def counting_media(made):
    @contextlib.contextmanager
    def cm():
        real = panel_ui.load_media

        def load(path, **kw):
            made.append(gm.Clip(os.path.basename(path), 30, 10.0, 4, 2, frames=[np.zeros((2, 4, 3), np.uint8)] * 30))
            return made[-1]
        panel_ui.load_media = load
        try:
            yield
        finally:
            panel_ui.load_media = real
    return cm()


@scenario
def group_shares_one_decoder_through_open_undo_redo_load_and_duplicate():
    ui, made = UI(), []
    a, b = ui.ps.panels[:2]
    with counting_media(made):
        ui.ctx.choose(1)
        ui.ctx.st["open"](os.path.join(ui.tmp, "b.mp4"))
        ui.ctx.choose(0)
        ui.ctx.st["open"](os.path.join(ui.tmp, "a.mp4"))
        ui.ctx.commit("묶기")
        ui.ps.make_group([0, 1])
        assert a.clip is b.clip and a.vsrc is b.vsrc and b.video == a.video
        ui.st["undo"]()  # make_group undone: separate media again
        assert a.clip is not b.clip and b.clip is not None
        assert a.clip.name == "a.mp4" and b.clip.name == "b.mp4"
        del made[:]
        ui.st["redo"]()
        assert a.clip is b.clip and b.video == a.video and len(made) <= 1
        ui.ctx.choose(1)  # new media on a member goes to the whole group, one decode
        del made[:]
        ui.ctx.st["open"](os.path.join(ui.tmp, "c.mp4"))
        assert len(made) == 1 and a.clip is b.clip is made[0] and a.video.endswith("c.mp4") and a.media.users == 2
        del made[:]
        ui.press("duplicate")
        d = ui.p
        assert d.group == a.group and d.clip is a.clip and not made and a.media.users == 3
        ui.press("delete")
        assert a.media.users == 2 and a.clip is not None
        ui.ps.save(os.path.join(ui.tmp, "g.json"))
        assert ui.st["load"](os.path.join(ui.tmp, "g.json"))
        x, y = ui.ps.panels[:2]
        assert len(made) == 1 and x.clip is y.clip is made[0] and x.media.users == 2 and a.clip is None
        ui.st["tick"](time.monotonic() + 10)
        assert ui.ctx.v["mem"].get().startswith("디코드 0MB")  # 720 bytes, counted once
    ui.close()


@scenario
def group_without_loadable_media_still_shares_one_holder():
    ui = UI()
    a, b = ui.ps.panels[:2]

    def shared():
        x, y = ui.ps.panels[:2]
        assert x.group is not None and x.media is y.media and x.media.users == 2, x.media.users
    ui.ps.make_group([0, 1])
    ui.ps.save(os.path.join(ui.tmp, "empty.json"))
    assert ui.st["load"](os.path.join(ui.tmp, "empty.json"))
    shared()
    ui.st["undo"]()
    ui.st["redo"]()
    shared()
    ui.ctx.choose(1)
    ui.ctx.st["open"](os.path.join(ui.tmp, "gone.mp4"))  # fails: nothing was playing before
    shared()
    for p in ui.ps.panels[:2]:
        p.video, p.needs_attach = os.path.join(ui.tmp, "gone.mp4"), True
    assert ui.st["attach_pending"]().count("gone.mp4") == 1
    shared()
    ui.close()


@scenario
def group_capture_is_closed_exactly_when_nothing_uses_it():
    ui, caps, real = UI(), [], panel_ui.load_media

    class Cap:
        closed = 0

        def release(self):
            self.closed += 1

    def load(path, **kw):
        caps.append(Cap())
        return gm.Clip(os.path.basename(path), 30, 10.0, 4, 2, cap=caps[-1], cv2=None)

    def check(step):
        live = {id(p.clip._cap): p.clip._cap for p in ui.ps.panels if p.clip is not None}
        assert [c.closed for c in caps] == [0 if id(c) in live else 1 for c in caps], (step, [c.closed for c in caps])

    panel_ui.load_media = load
    try:
        ui.ctx.st["open"](os.path.join(ui.tmp, "a.mp4"))
        ui.ctx.choose(1)
        ui.ctx.st["open"](os.path.join(ui.tmp, "b.mp4"))
        snap = ui.ps.snapshot()
        ui.ps.make_group([0, 1])
        ui.st["commit"]("묶기", snap=snap)
        ui.st["attach_pending"]()
        check("group")
        for step in ("undo", "redo", "undo", "redo"):
            ui.st[step]()
            check(step)
        ui.ps.save(os.path.join(ui.tmp, "g.json"))
        assert ui.st["load"](os.path.join(ui.tmp, "g.json"))
        check("load")
        ui.press("duplicate")
        ui.press("delete")
        check("duplicate, delete")
        ui.press("delete")  # the group dissolves
        check("dissolve")
        for _ in range(ui.undo_steps()):
            check("undo all")
        check("undone")
        for p in ui.ps.panels:
            gm.release_panel(p)
        assert caps and all(c.closed == 1 for c in caps)
    finally:
        panel_ui.load_media = real
    ui.close()


@scenario
def moving_a_grouped_panel_past_its_group_is_no_undo_step():
    ui = UI()
    ui.ps.make_group([0, 1])
    ui.ctx.choose(0)
    n = len(ui.stack._undo)
    ui.ctx.move_panel(-1)
    assert len(ui.stack._undo) == n
    menu = ui_keys.panel_menu(ui.ctx, 0)
    menu.invoke("맨 뒤로")  # already there
    assert len(ui.stack._undo) == n
    a, b = ui.ps.panels[:2]
    menu.invoke("맨 앞으로")  # stops at the group's edge instead of looping for ever
    assert ui.ps.panels[:2] == [b, a] and len(ui.stack._undo) == n + 1
    ui.close()


@scenario
def undo_of_delete_reattaches_media_and_release_drops_added_panel():
    ui = UI()
    with fake_media() as clip:
        ui.ctx.st["open"](os.path.join(ui.tmp, "m.mp4"))
        uid = ui.p.uid
        ui.press("delete")
        assert len(ui.ps.panels) == 2
        ui.press("undo")
        back = [q for q in ui.ps.panels if q.uid == uid][0]
        assert back.clip is clip and back.needs_attach is False and back.video.endswith("m.mp4")
        ui.press("undo")  # undo the media selection: panel keeps its object, loses the clip
        assert back.video is None and back.clip is None
        ui.press("redo")
        assert back.clip is clip and not back.needs_attach
        ui.ps.select(len(ui.ps.panels) - 1)
        ui.press("add")
        added = ui.p
        ui.press("undo")
        assert added not in ui.ps.panels and added.clip is None and added.gl is None
    ui.close()


@scenario
def tick_autosaves_only_when_due_and_survives_write_errors():
    ui = UI()
    af = os.path.join(ui.tmp, f"autosave_{W}x{H}.json")
    ui.auto.mark_saved()
    now = time.monotonic()
    ui.st["tick"](now + 100)
    assert not os.path.exists(af)  # clean: nothing written
    ui.w("s_brightness").set(1.5)
    ui.st["tick"](time.monotonic())
    assert not os.path.exists(af)  # not yet due (2 s after the last edit)
    t = time.monotonic()
    ui.st["tick"](t + 3)
    d = json.load(open(af))
    assert d["panels"][ui.ps.sel]["look"]["brightness"] == pytest.approx(1.5) and not ui.auto.due(t + 100)
    assert "자동저장" in ui.ctx.v["auto"].get() and ui.ctx.v["auto"].get().count(":") == 2
    started = time.perf_counter()
    ui.w("s_brightness").set(1.6)
    ui.st["tick"](time.monotonic() + 3)
    assert time.perf_counter() - started < 0.5  # a write must never stall the render loop noticeably
    # a failing write only warns, never raises, and is retried
    real = cfg.write_autosave

    def boom(*a, **k):
        raise OSError("disk full")
    cfg.write_autosave = boom
    try:
        ui.w("s_brightness").set(1.7)
        ui.st["tick"](time.monotonic() + 3)
        assert "자동저장 실패" in ui.ctx.v["auto"].get() and "disk full" in ui.ctx.v["status"].get()
        assert ui.auto.due(time.monotonic() + 3)  # still dirty: retried
        ui.st["tick"](time.monotonic() + 3)  # repeated failures do not repeat the message
        assert len(ui.ctx.warns) == 1
    finally:
        cfg.write_autosave = real
    ui.st["tick"](time.monotonic() + 3)
    assert not ui.auto.due(time.monotonic() + 100)
    ui.close()


@scenario
def status_bar_fields_and_title_marker():
    from ui_theme import G
    ui = UI()
    ui.st["tick"](ui.ctx.t_fps + 1.0)
    assert ui.ctx.v["fps"].get().endswith("fps") and "디코드" in ui.ctx.v["mem"].get() and "0" in ui.ctx.v["warn"].get()
    with fake_media():
        ui.ctx.st["open"](os.path.join(ui.tmp, "m.mp4"))
    ui.st["tick"](ui.ctx.t_fps + 1.0)
    assert "MB" in ui.ctx.v["mem"].get()
    ui.st["errors"] = {(1, "RuntimeError", "x")}  # the render loop's dedup set is the warning count
    ui.st["tick"](ui.ctx.t_fps + 1.0)
    assert ui.ctx.v["warn"].get().endswith("1")
    ui.st["dirty"] = True
    ui.pump()
    assert "P" in ui.ctx.v["sel"].get() and ui.p.name in ui.ctx.v["sel"].get()
    assert ui.root.title().startswith("grid_map") and G["dirty"] in ui.root.title()  # edited since the last save
    ui.press("save")
    assert G["dirty"] not in ui.root.title()
    ui.w("s_gamma").set(1.5)
    assert G["dirty"] in ui.root.title()
    ui.close()


# ---- startup, shutdown, quit keys ----

@scenario
def esc_and_q_never_quit_ctrl_q_and_window_close_do():
    ui = UI()
    for w in (ui.ctx.cv, ui.root):
        for seq in ("<Escape>", "<q>", "<Q>"):
            ui.key(w, seq)
            assert not ui.st["quit"], seq
    ui.key(ui.ctx.cv, "<Control-q>")
    assert ui.st["quit"]
    ui.st["quit"] = False
    ui.key(ui.w("x"), "<Control-q>")  # also while typing in a field
    assert ui.st["quit"]
    ui.st["quit"] = False
    ui.root.tk.call(ui.root.protocol("WM_DELETE_WINDOW"))
    assert ui.st["quit"]
    ui.close()


@scenario
def shutdown_writes_autosave_geometry_sections_and_recent():
    ui = UI(geometry="1100x700+30+40")
    ui.root.update()
    ui.press("sec_look")  # collapsed by default at this size? toggle and remember what it became
    look_open = ui.ctx.sections["look"].is_open
    ui.press("sec_pos")
    pos_open = ui.ctx.sections["pos"].is_open
    ui.w("s_brightness").set(1.2)
    ui.ctx.settings["recent"] = ["/x/a.mp4"]
    ui.st["shutdown"]()
    s = cfg.load_settings(ui.tmp)
    assert s["geometry"] == "1100x700+30+40", s["geometry"]
    assert s["sections"]["look"] is look_open and s["sections"]["pos"] is pos_open and s["recent"] == ["/x/a.mp4"]
    assert json.load(open(os.path.join(ui.tmp, f"autosave_{W}x{H}.json")))["panels"][ui.ps.sel]["look"]["brightness"] == pytest.approx(1.2)
    assert os.listdir(os.path.join(ui.tmp, "backups"))
    ui.root.destroy()
    # the next start restores the window and the sections
    ui2 = UI(home=ui.tmp, open_all=False)
    assert ui2.root.winfo_geometry().startswith("1100x700")
    assert ui2.ctx.sections["look"].is_open is look_open and ui2.ctx.sections["pos"].is_open is pos_open
    ui2.close()


@scenario
def shutdown_after_window_destroyed_still_writes():
    ui = UI(geometry="1000x650+10+20")
    ui.root.update()
    ui.root.destroy()  # e.g. the TclError path of the main loop
    ui.st["shutdown"]()
    assert cfg.load_settings(ui.tmp)["geometry"] == "1000x650+10+20"
    assert os.path.exists(os.path.join(ui.tmp, f"autosave_{W}x{H}.json"))


@scenario
def autosave_round_trip_through_close_and_restart():
    with fake_media() as clip:
        ui = UI(n=2)
        ui.press("mode3")
        ui.ps.panels[0].video = os.path.join(ui.tmp, "v.mp4")
        ui.ps.select(1)
        ui.ctx.st["open"](os.path.join(ui.tmp, "m.mp4"))
        ui.ps.rename(1, "창문")
        ui.w("s_opacity").set(0.5)
        ui.ps.glob.update(master=0.7, out_xform="flip_v")
        want = ui.ps.snapshot()
        tmp = ui.tmp
        ui.st["shutdown"]()
        ui.root.destroy()
        # start again exactly as main() does
        args = gm.parse_args(["--file", os.path.join(tmp, "p.json"), "--home", tmp])
        ps2, source, note = gm.start_panels(args, W, H)
        assert source == "autosave" and ps2.snapshot() == want and all(p.needs_attach for p in ps2.panels)
        ui2 = UI(ps=ps2, home=tmp, n=0)
        warn = ui2.st["attach_pending"]()
        assert not any(p.needs_attach for p in ps2.panels)
        assert ps2.panels[1].clip is clip and ps2.panels[1].vsrc is not None  # attached, playing
        assert ps2.panels[0].clip is clip  # its (fake) file loads too
        assert ps2.glob == {"out_xform": "flip_v", "master": 0.7} and ps2.sel == 1
        assert ui2.ctx.v["out"].get() == "상하반전" and abs(float(ui2.w("master").get()) - 0.7) < 0.01
        ui2.close()
        # --no-restore ignores it
        ps3, source, _ = gm.start_panels(gm.parse_args(["--file", os.path.join(tmp, "p.json"), "--home", tmp, "--no-restore"]), W, H)
        assert source == "default" and len(ps3.panels) == 1
        # a corrupt autosave falls back to the rotated backup
        open(os.path.join(tmp, f"autosave_{W}x{H}.json"), "w").write("{broken")
        ps4, source, _ = gm.start_panels(args, W, H)
        assert source == "autosave" and ps4.snapshot() == want


@scenario
def restore_missing_media_warns_and_keeps_the_path():
    ui = UI(n=2)
    ui.ps.panels[0].video = os.path.join(ui.tmp, "gone.mp4")
    ui.ps.panels[0].needs_attach = True
    warn = ui.st["attach_pending"]()
    assert "gone.mp4" in warn and ui.ps.panels[0].video.endswith("gone.mp4") and ui.ps.panels[0].clip is None
    assert not ui.ps.panels[0].needs_attach
    ui.close()


@scenario
def scene_combobox_is_disabled_placeholder():
    ui = UI()
    assert str(ui.w("scene").cget("state")) == "disabled"
    ui.close()


@scenario
def help_button_calls_replaceable_help():
    ui = UI()
    seen = []
    ui.st["help"] = lambda: seen.append(1)
    ui.press("help")
    assert seen == [1]
    ui.close()


@scenario
def sections_start_collapsed_when_narrow_and_open_when_wide():
    ui = UI(start_geometry="1024x640+0+0", open_all=False)
    assert [ui.ctx.sections[k].is_open for k in ("pos", "content", "look", "edge", "play")] == [True, True, False, False, False]
    assert ui.root.winfo_geometry().startswith("1024x640")
    ui.close()
    ui = UI(open_all=False)
    assert [ui.ctx.sections[k].is_open for k in ("pos", "content", "look", "edge", "play")] == [True, True, False, False, True]
    ui.close()


@scenario
def inspector_scrolls_with_the_wheel_and_sections_collapse():
    ui = UI()
    ui.press("sec_pos")
    assert not ui.ctx.sections["pos"].body.winfo_ismapped()  # tab_fit is the default tab
    ui.press("sec_pos")
    assert ui.ctx.sections["pos"].body.winfo_ismapped()
    ui.close()


# ---- WP6: canvas mouse, context menus, inline rename, tooltips ----

def _cpt(ui, x, y):
    cx, cy = ui.ctx.view.to_canvas(x, y)
    return int(round(cx)), int(round(cy))


def _click(ui, x, y, state=0, release=True):
    cv = ui.ctx.cv
    cv.focus_force()
    cv.event_generate("<ButtonPress-1>", x=x, y=y, state=state)
    if release:
        cv.event_generate("<ButtonRelease-1>", x=x, y=y, state=state)
    ui.pump()


def _drag(ui, p0, p1, state=0, steps=4):
    """Press at canvas point p0, move to p1 in steps, release."""
    cv = ui.ctx.cv
    cv.focus_force()
    cv.event_generate("<ButtonPress-1>", x=p0[0], y=p0[1], state=state)
    for k in range(1, steps + 1):
        cv.event_generate("<B1-Motion>", x=p0[0] + (p1[0] - p0[0]) * k // steps, y=p0[1] + (p1[1] - p0[1]) * k // steps,
                          state=state | 0x100)
    cv.event_generate("<ButtonRelease-1>", x=p1[0], y=p1[1], state=state)
    ui.pump()


def _menu_run(menu, label):
    for i in range(menu.index("end") + 1):
        if menu.type(i) == "command" and menu.entrycget(i, "label") == label:
            menu.invoke(i)
            return
    raise AssertionError(f"no menu entry {label!r}")


def _labels(menu):
    return [menu.entrycget(i, "label") for i in range(menu.index("end") + 1) if menu.type(i) == "command"]


@scenario
def mouse_click_selects_shift_click_toggles_and_corner_mode_limits_picks():
    ui = UI()
    g = ui.p.grid
    P = g.points.reshape(-1, 2)
    _click(ui, *_cpt(ui, *P[6]))
    assert g.selset == [6] and g.sel == 6
    _click(ui, *_cpt(ui, *P[7]), state=1)
    assert g.selset == [6, 7] and g.sel == 7
    _click(ui, *_cpt(ui, *P[6]), state=1)
    assert g.selset == [7]
    ui.key(ui.ctx.cv, "<c>")  # corner mode: only the 4 corners can be picked
    g.sel = 0
    _click(ui, *_cpt(ui, *P[6]), state=1)
    assert 6 not in g.selset
    _click(ui, *_cpt(ui, *g.points.reshape(-1, 2)[4]))
    assert g.selset == [4]
    ui.close()


@scenario
def box_select_selects_exactly_the_points_inside_and_shift_adds():
    ui = UI()
    g = ui.p.grid
    P = g.points
    mid = lambda a, b: (a + b) / 2  # noqa: E731  (grid-cell centres are far from every point)
    a = _cpt(ui, *mid(P[0, 0], P[1, 1]))
    b = _cpt(ui, *mid(P[2, 2], P[3, 3]))
    ui.ctx.cv.focus_force()
    ui.ctx.cv.event_generate("<ButtonPress-1>", x=a[0], y=a[1])
    ui.ctx.cv.event_generate("<B1-Motion>", x=a[0] + 3, y=a[1] + 3, state=0x100)
    assert ui.ctx.box is None  # under 4 px: not a box yet
    ui.ctx.cv.event_generate("<B1-Motion>", x=b[0], y=b[1], state=0x100)
    ui.pump()
    assert ui.ctx.box is not None
    cv = ui.ctx.cv
    from ui_theme import PAL
    assert any(cv.type(i) == "rectangle" and cv.itemcget(i, "outline") == PAL["accent"] and cv.itemcget(i, "dash") for i in cv.find_all())
    ui.ctx.cv.event_generate("<ButtonRelease-1>", x=b[0], y=b[1])
    ui.pump()
    assert ui.ctx.box is None and sorted(g.selset) == [6, 7, 11, 12], g.selset
    c0 = _cpt(ui, *mid(P[2, 2], P[3, 3]))
    c1 = _cpt(ui, *(P[3, 4] + (60, 60)))
    _drag(ui, c0, c1, state=1)  # Shift: add the point inside the second box
    assert sorted(g.selset) == [6, 7, 11, 12, 18, 19], g.selset
    _drag(ui, _cpt(ui, *mid(P[0, 0], P[1, 1])), _cpt(ui, *mid(P[1, 1], P[2, 2])))  # replaces
    assert g.selset == [6]
    assert not ui.stack.can_undo  # selecting is not an edit
    ui.close()


@scenario
def dragging_a_group_moves_it_rigidly_clamps_as_one_and_is_one_undo_step():
    ui = UI()
    g = ui.p.grid
    P = lambda: g.points.reshape(-1, 2)  # noqa: E731
    _click(ui, *_cpt(ui, *P()[6]))
    _click(ui, *_cpt(ui, *P()[7]), state=1)
    start = g.points.copy()
    sc = ui.ctx.view.scale
    p6 = _cpt(ui, *P()[6])
    _drag(ui, p6, (p6[0] + 40, p6[1] + 20))
    d = g.points - start
    assert np.allclose(d[1, 1], d[1, 2]) and np.allclose(d[1, 1], (40 / sc, 20 / sc), atol=1.0) and np.allclose(d[0, 0], 0)
    assert g.selset == [6, 7] and ui.st["cross_until"] > time.monotonic()
    assert ui.undo_steps() == 1 and np.allclose(g.points, start)
    gap = (g.points[1, 2] - g.points[1, 1]).copy()
    _drag(ui, p6, (p6[0] - 4000, p6[1] - 4000), steps=2)  # far outside: clamped as one group
    assert np.allclose(g.points[1, 2] - g.points[1, 1], gap) and np.isclose(min(g.points[1, 1, 0], g.points[1, 2, 0]), 0.0)
    ui.st["undo"]()
    _click(ui, *p6)  # a plain click on a member selects just that point
    assert g.selset == [6]
    ui.close()


@scenario
def ctrl_drag_is_quarter_speed_and_a_single_point_follows_the_pointer():
    ui = UI()
    g = ui.p.grid
    sc = ui.ctx.view.scale
    b = g.points[1, 1].copy()
    p = _cpt(ui, *b)
    _drag(ui, p, (p[0] + 40, p[1]), state=4, steps=1)
    assert np.allclose(g.points[1, 1] - b, (0.25 * 40 / sc, 0), atol=1e-6)
    _drag(ui, p, (p[0] + 40, p[1]), steps=1)
    assert np.allclose(g.points[1, 1] - b, (0.25 * 40 / sc + 40 / sc, 0), atol=1e-6)
    ui.close()


@scenario
def click_in_another_panel_selects_and_flashes_alt_drag_moves_the_panel():
    ui = UI(n=2)
    ps = ui.ps
    assert ps.sel == 1
    ui.st["flash_until"] = 0.0
    tgt = _cpt(ui, *(ps.panels[0].grid.points[0, 0] + (8, 8)))
    _click(ui, *tgt)
    assert ps.sel == 0 and ui.st["flash_until"] > time.monotonic()
    ui.stack.clear()
    other = ps.panels[1].grid.points.copy()
    before = ps.panels[0].grid.points.copy()
    c = ps.panels[0].grid.points[1, 1] + (5, 5)  # inside panel 0, away from panel 1's cascaded points
    sc = ui.ctx.view.scale
    p0 = _cpt(ui, *c)
    ui.ctx.cv.focus_force()
    ui.ctx.cv.event_generate("<ButtonPress-1>", x=p0[0], y=p0[1], state=ui_keys.ALT)
    assert ui.ctx.cv.winfo_exists()
    for k in (1, 2):
        ui.ctx.cv.event_generate("<B1-Motion>", x=p0[0] - 15 * k, y=p0[1] - 10 * k, state=0x108)
    ui.ctx.cv.event_generate("<ButtonRelease-1>", x=p0[0] - 30, y=p0[1] - 20)
    ui.pump()
    moved = ps.sel
    d = ps.panels[moved].grid.points - (before if moved == 0 else other)
    assert np.allclose(d, d[0, 0]) and np.allclose(d[0, 0], (-30 / sc, -20 / sc), atol=1.0), d[0, 0]
    assert ui.undo_steps() == 1
    ui.close()


@scenario
def wheel_zooms_around_the_cursor_middle_drag_pans_and_fit_resets():
    ui = UI()
    cv, v = ui.ctx.cv, ui.ctx.view
    x, y = v.cw // 2 + 37, v.ch // 2 + 11
    sx0, sy0 = v.to_screen(x, y)
    cv.event_generate("<Button-4>", x=x, y=y)  # Linux wheel up
    ui.pump()
    assert v.zoom == pytest.approx(1.25) and ui.ctx.v["zoom"].get() == "125%"
    for _ in range(3):
        cv.event_generate("<Button-4>", x=x, y=y)
    sx0, sy0 = v.to_screen(x, y)  # zoomed past the canvas on both axes: no letterbox centring any more
    cv.event_generate("<MouseWheel>", x=x, y=y, delta=120)  # Windows wheel up
    assert v.zoom > 2.5 and np.allclose(v.to_screen(x, y), (sx0, sy0))  # the point under the cursor did not move
    cv.event_generate("<Button-5>", x=x, y=y)
    cv.event_generate("<Button-5>", x=x, y=y)
    cv.event_generate("<Button-5>", x=x, y=y)
    cv.event_generate("<Button-5>", x=x, y=y)
    cv.event_generate("<MouseWheel>", x=x, y=y, delta=-120)
    ui.pump()
    assert v.zoom == pytest.approx(1.0)
    for _ in range(40):
        cv.event_generate("<Button-4>", x=x, y=y)
    assert v.zoom == pytest.approx(8.0)  # clamped
    ox = v.ox
    cv.event_generate("<ButtonPress-2>", x=100, y=100)
    cv.event_generate("<B2-Motion>", x=130, y=110)
    assert v.ox == pytest.approx(ox + 30)
    ui.key(cv, "<Control-Key-0>")
    assert v.zoom == 1.0 and ui.ctx.v["zoom"].get() == "100%"
    cv.event_generate("<Button-4>", x=x, y=y)
    ui.pump()
    ui.press("fit_view")
    assert v.zoom == 1.0
    cv.event_generate("<Button-4>", x=x, y=y)
    ui.pump()
    ui.dbl(cv)  # double-click on empty canvas (3, 3)
    assert v.zoom == 1.0
    ui.close()


@scenario
def numbers_and_all_outlines_checkboxes_change_the_drawing():
    ui = UI()
    cv = ui.ctx.cv
    texts = lambda: [cv.itemcget(i, "text") for i in cv.find_all() if cv.type(i) == "text"]  # noqa: E731
    lines = lambda: sum(cv.type(i) == "line" for i in cv.find_all())  # noqa: E731
    assert "20" not in texts()
    n_lines = lines()
    ui.press("show_nums")
    assert {str(i) for i in range(1, 21)} <= set(texts())
    ui.press("all_outlines")
    assert lines() < n_lines and not [t for t in texts() if t.startswith("Panel") and t != ui.p.name]
    ui.close()


@scenario
def right_click_builds_the_right_menu_for_point_panel_empty_and_list_row():
    import ui_keys
    from ui_theme import PAL
    ui = UI()
    got = []
    real = ui_keys.popup
    ui_keys.popup = lambda m, e: got.append(m)
    try:
        cv, g = ui.ctx.cv, ui.p.grid
        P = g.points
        a = _cpt(ui, *P[1, 1])
        cv.event_generate("<ButtonPress-3>", x=a[0], y=a[1])
        assert _labels(got[-1]) == ["이 점만 선택", "행 전체 선택", "열 전체 선택", "좌표 입력…"]
        inside = _cpt(ui, *((P[1, 1] + P[2, 2]) / 2))
        cv.event_generate("<ButtonPress-3>", x=inside[0], y=inside[1])
        assert "이름 바꾸기" in _labels(got[-1]) and "복제" in _labels(got[-1])
        cv.event_generate("<ButtonPress-3>", x=2, y=2)
        assert _labels(got[-1]) == ["여기에 투사면 추가", "화면 맞춤", "정렬 모드 토글"]
        tree = ui.w("list")
        bb = tree.bbox("0", "name")
        tree.event_generate("<ButtonPress-3>", x=bb[0] + 3, y=bb[1] + 3)
        assert "삭제" in _labels(got[-1]) and len(got) == 4
        assert str(got[-1].cget("background")) == PAL["raised"] and str(got[-1].cget("foreground")) == PAL["text"]  # styled
    finally:
        ui_keys.popup = real
    ui.close()


@scenario
def panel_menu_entries_run_and_every_edit_is_undoable():
    import tkinter.filedialog as fd
    import ui_keys
    ui = UI()
    ps, ctx = ui.ps, ui.ctx
    m = ui_keys.panel_menu(ctx, 0)
    assert _labels(m) == ["이름 바꾸기", "복제", "삭제", "보이기/숨기기", "깜빡여 찾기", "맨 앞으로", "맨 뒤로", "미디어 파일…",
                          "보정 복사", "보정 붙여넣기", "격자 초기화",
                          "묶기", "묶음 풀기"]
    assert str(m.entrycget(_labels(m).index("보정 붙여넣기") + 2, "state")) == "disabled"  # nothing copied yet (+2 separators)
    names = [p.name for p in ps.panels]
    _menu_run(m, "이름 바꾸기")
    assert ps.sel == 0 and ctx.renaming is not None
    ui.key(ctx.renaming, "<Escape>")
    assert ctx.renaming is None
    n = len(ps.panels)
    _menu_run(m, "복제")
    assert len(ps.panels) == n + 1 and ui.undo_steps() == 1 and len(ps.panels) == n
    _menu_run(ui_keys.panel_menu(ctx, 1), "삭제")
    assert len(ps.panels) == n - 1 and ui.undo_steps() == 1 and [p.name for p in ps.panels] == names
    _menu_run(ui_keys.panel_menu(ctx, 1), "보이기/숨기기")
    assert not ps.panels[1].visible and ui.undo_steps() == 1 and ps.panels[1].visible
    ui.st["flash_until"] = 0.0
    _menu_run(m, "깜빡여 찾기")
    assert ui.st["flash_until"] > time.monotonic()
    _menu_run(ui_keys.panel_menu(ctx, 0), "맨 앞으로")
    assert [p.name for p in ps.panels] == [names[1], names[2], names[0]] and ps.selected.name == names[0]
    _menu_run(ui_keys.panel_menu(ctx, 2), "맨 뒤로")
    assert [p.name for p in ps.panels] == names and ps.selected.name == names[0]
    ui.undo_steps()
    ps.select(0)
    ps.panels[0].look.brightness = 1.6
    _menu_run(ui_keys.panel_menu(ctx, 0), "보정 복사")
    m2 = ui_keys.panel_menu(ctx, 2)
    assert str(m2.entrycget(_labels(m2).index("보정 붙여넣기") + 2, "state")) == "normal"
    _menu_run(m2, "보정 붙여넣기")
    assert ps.sel == 2 and ps.panels[2].look.brightness == 1.6 and ps.panels[2].look is not ps.panels[0].look
    ui.st["undo"]()
    assert ps.panels[2].look.brightness == 1.0
    ps.selected.grid.points = ps.selected.grid.points + 10
    moved = ps.selected.grid.points.copy()
    _menu_run(m2, "격자 초기화")
    assert not np.allclose(ps.selected.grid.points, moved)
    ui.st["undo"]()
    assert np.allclose(ps.selected.grid.points, moved)
    path = os.path.join(ui.tmp, "m.mp4")
    real = fd.askopenfilename
    fd.askopenfilename = lambda **kw: path
    try:
        with fake_media():
            _menu_run(m2, "미디어 파일…")
    finally:
        fd.askopenfilename = real
    assert ps.selected.mode == 7 and ps.selected.clip is not None
    ui.close()


@scenario
def point_and_canvas_menu_entries_run():
    import ui_keys
    ui = UI()
    ctx, g = ui.ctx, ui.p.grid
    m = ui_keys.point_menu(ctx, 7)
    _menu_run(m, "행 전체 선택")
    assert sorted(g.selset) == [5, 6, 7, 8, 9]
    _menu_run(m, "열 전체 선택")
    assert sorted(g.selset) == [2, 7, 12, 17]
    _menu_run(m, "이 점만 선택")
    assert g.selset == [7]
    ui.root.update()
    _menu_run(m, "좌표 입력…")
    assert ui.root.focus_lastfor() is ui.w("x") and ctx.v["x"].get() == f"{g.points.reshape(-1, 2)[7][0]:.2f}"
    ui.w("sp_gamma").focus_force()
    ui.root.update()
    cm = ui_keys.canvas_menu(ctx, 700.0, 360.0)
    n = len(ui.ps.panels)
    _menu_run(cm, "여기에 투사면 추가")
    P = ui.p.grid.points.reshape(-1, 2)
    assert len(ui.ps.panels) == n + 1 and abs((P.min(axis=0)[0] + P.max(axis=0)[0]) / 2 - 700) < 1
    assert ui.undo_steps() == 1 and len(ui.ps.panels) == n
    ctx.view.zoom_at(10, 10, 2)
    _menu_run(cm, "화면 맞춤")
    assert ctx.view.zoom == 1.0
    _menu_run(cm, "정렬 모드 토글")
    assert ui.st["outline"] is True
    ui.close()


@scenario
def inline_rename_f2_enter_confirms_esc_cancels_and_double_click_starts_it():
    ui = UI()
    ps, ctx = ui.ps, ui.ctx
    old = ps.selected.name
    ui.key(ctx.cv, "<F2>")
    e = ctx.renaming
    assert e is not None and e.get() == old and e.winfo_ismapped() and ui.root.focus_get() is e
    ui.key(e, "<Key-h>")  # typing in the entry never triggers shortcuts
    assert ps.selected.visible
    e.delete(0, "end")
    e.insert(0, "문")
    ui.key(e, "<Escape>")
    assert ctx.renaming is None and ps.selected.name == old and not ui.stack.can_undo
    ui.key(ctx.cv, "<F2>")
    e = ctx.renaming
    e.delete(0, "end")
    e.insert(0, "문")
    ui.key(e, "<Return>")
    assert ctx.renaming is None and ps.selected.name == "문" and ui.root.focus_lastfor() is ctx.cv
    ui.st["undo"]()
    ui.pump()  # the rows are rebuilt on the next frame
    assert ps.selected.name == old
    tree = ui.w("list")
    bb = tree.bbox("0", "name")
    tree.focus_force()
    ui.root.update()
    for _ in range(2):
        tree.event_generate("<Button-1>", x=bb[0] + 5, y=bb[1] + 5)
        tree.event_generate("<ButtonRelease-1>", x=bb[0] + 5, y=bb[1] + 5)
    ui.pump()
    assert ctx.renaming is not None and ps.sel == 0 and ctx.renaming.get() == ps.panels[0].name
    ctx.renaming.delete(0, "end")
    ctx.renaming.insert(0, ps.panels[1].name)  # a duplicate name is refused with a message
    ui.key(ctx.renaming, "<Return>")
    assert ps.panels[0].name != ps.panels[1].name and "거부" in ctx.v["status"].get()
    ui.close()


@scenario
def tooltips_are_idempotent_one_per_widget_and_destroyed_with_the_window():
    import ui_theme
    ui = UI()
    t = ui.ctx.tips["undo"]
    assert ui_theme.tip(ui.w("undo"), "new text") is t and t.text == "new text"
    assert len(ui.ctx.tips) == len(panel_ui.TIPS) and all(isinstance(x, ui_theme.Tooltip) for x in ui.ctx.tips.values())
    for n in ("fit_view", "show_nums", "all_outlines"):
        assert n in ui.ctx.tips
    ui.root.destroy()
    assert all(x._binds == [] for x in ui.ctx.tips.values())
    ui.root = None
    ui.errs.clear()


@scenario
def numeric_entries_reject_non_finite_and_cap_start():
    ui = UI()
    p = ui.p
    ui.type_into("start", "1.5")
    ui.type_into("sp_speed", "2")
    ui.type_into("sp_brightness", "1.2")
    for bad in ("nan", "inf", "-inf"):
        ui.type_into("start", bad)
        ui.type_into("sp_speed", bad)
        ui.type_into("sp_brightness", bad)
        assert (p.start, p.speed, p.look.brightness) == (1.5, 2.0, 1.2), bad
    assert "시작" in ui.root.getvar(str(ui.w("status").cget("textvariable")))
    ui.type_into("start", "1e300")
    assert p.start == 86400
    assert not ui.errs
    ui.close()


@scenario
def dup_panel_copies_everything_and_open_file_target():
    from tkinter import filedialog
    ui = UI(n=1)
    src = ui.p
    src.speed, src.start, src.playlist = 2.0, 3.0, ["a.mp4"]
    src.look.brightness = 1.4
    ui.press("duplicate")
    d = ui.p
    assert d is not src and (d.speed, d.start, d.playlist) == (2.0, 3.0, ["a.mp4"]) and d.look.brightness == 1.4
    assert d.look is not src.look and d.playlist is not src.playlist
    real = filedialog.askopenfilename
    try:
        good = os.path.join(ui.tmp, "other.json")
        one = pn.PanelSet(W, H)
        one.add()
        one.save(good)
        bad = os.path.join(ui.tmp, "bad.json")
        open(bad, "w").write("{broken")
        orig = ui.args.file
        filedialog.askopenfilename = lambda **kw: bad
        ui.ctx.open_file()
        assert ui.args.file == orig  # refused file never becomes the save target
        filedialog.askopenfilename = lambda **kw: good
        ui.ctx.open_file()
        assert ui.args.file == good
        os.makedirs(os.path.join(ui.tmp, "backups"))
        bk = os.path.join(ui.tmp, "backups", "autosave_1280x720_20240101_000000.json")
        one.save(bk)
        filedialog.askopenfilename = lambda **kw: bk
        ui.ctx.open_file()
        assert ui.args.file == good  # a backup is opened but Save does not write into backups/
    finally:
        filedialog.askopenfilename = real
    ui.close()


# ---- tabs and point-mode toggle ----

@scenario
def tabs_titles_and_controls_live_on_their_tab():
    ui = UI()
    tabs = ui.ctx.tabs
    assert tabs is ui.w("tabs")
    assert [tabs.tab(i, "text") for i in range(tabs.index("end"))] == ["맞추기", "영상", "보정"]
    for page, names in (("tab_fit", ("x", "step0", "reset", "line0", "overlay", "black")),
                        ("tab_media", ("file", "recent_media", "clip_info", "play", "loop", "s_speed", "start", "mode1", "mode7")),
                        ("tab_look", ("s_brightness", "tint", "rot0", "fit0", "s_feather", "s_inset_b"))):
        for n in names:
            assert str(ui.w(n)).startswith(str(ui.w(page)) + "."), (page, n)
    assert "corner" not in ui.by  # the old checkbox is gone
    ui.close()


@scenario
def point_mode_toggle_sits_above_the_canvas_and_follows_c_and_undo():
    ui = UI()
    g = lambda: ui.p.grid  # noqa: E731
    on = lambda n: ui.w(n).instate(["selected"])  # noqa: E731
    assert ui.w("pts_corner").cget("text") == "모서리 4점" and ui.w("pts_all").cget("text") == "모든 점"
    assert on("pts_all") and not on("pts_corner")
    ui.stack.clear()
    ui.press("pts_corner")
    assert g().corner_only and on("pts_corner") and len(ui.stack._undo) == 1
    assert "Ctrl+Z" in ui.ctx.v["status"].get()
    ui.press("pts_corner")  # already on: no second toggle
    assert g().corner_only and len(ui.stack._undo) == 1
    ui.press("undo")
    assert not g().corner_only and on("pts_all") and not on("pts_corner")
    ui.key(ui.ctx.cv, "<c>")
    assert g().corner_only and on("pts_corner") and "Ctrl+Z" in ui.ctx.v["status"].get()
    ui.key(ui.ctx.cv, "<c>")
    assert not g().corner_only and on("pts_all") and "Ctrl+Z" not in ui.ctx.v["status"].get()
    ui.close()
    for geo in ("1280x800+0+0", "1024x640+0+0", "960x600+0+0"):
        ui = UI(geometry=geo)
        cv = ui.ctx.cv
        for n in ("pts_corner", "pts_all", "show_nums", "outline", "flash"):
            b = ui.w(n)
            assert b.winfo_ismapped() and b.winfo_width() >= b.winfo_reqwidth(), (geo, n)
            assert b.winfo_rooty() + b.winfo_height() <= cv.winfo_rooty(), (geo, n)
            assert b.winfo_rootx() + b.winfo_width() <= cv.winfo_rootx() + cv.winfo_width(), (geo, n)
        ui.close()


@scenario
def selected_tab_is_saved_restored_and_a_tab_click_keeps_keys_on_the_canvas():
    ui = UI(open_all=False)
    tabs = ui.ctx.tabs
    assert tabs.select() == str(ui.w("tab_fit"))
    x = next(x for x in range(0, tabs.winfo_width(), 4) if tabs.tk.call(tabs, "identify", "tab", x, 8) == 1)
    ui.ctx.cv.focus_force()
    tabs.event_generate("<ButtonPress-1>", x=x, y=8)
    tabs.event_generate("<ButtonRelease-1>", x=x, y=8)
    ui.pump()
    assert tabs.select() == str(ui.w("tab_media")) and ui.root.focus_get() is ui.ctx.cv
    ui.st["shutdown"]()
    assert cfg.load_settings(ui.tmp)["tab"] == "tab_media"
    tmp = ui.tmp
    ui.close()
    ui = UI(home=tmp)
    assert ui.ctx.tabs.select() == str(ui.w("tab_media"))
    ui.close()


@scenario
def coordinate_menu_entry_brings_the_fit_tab_forward():
    ui = UI()
    ui.ctx.tabs.select(ui.w("tab_look"))
    ui.pump()
    _menu_run(ui_keys.point_menu(ui.ctx, 7), "좌표 입력…")
    ui.pump()
    assert ui.ctx.tabs.select() == str(ui.w("tab_fit")) and ui.root.focus_lastfor() is ui.w("x")
    ui.close()


@scenario
def every_tab_scrolls_when_too_tall():
    with _scaled_ui(200, "960x600+0+0") as ui:
        for key in ("fit", "media", "look"):
            ui.ctx.tabs.select(ui.w(f"tab_{key}"))
            ui.pump()
            cnv = ui.w(f"inspector_{key}")
            tall = cnv.bbox("all")[3] > cnv.winfo_height()
            assert tall or key == "fit", (key, cnv.bbox("all"), cnv.winfo_height())  # the short fit tab may fit
            assert cnv.yview()[0] == 0.0
            at = {"x": 20, "y": 20, "rootx": cnv.winfo_rootx() + 20, "rooty": cnv.winfo_rooty() + 20}
            ui.root.event_generate("<Button-5>", **at)  # wheel over the inspector
            ui.pump()
            assert (cnv.yview()[0] > 0.0) is tall, (key, cnv.yview())
            ui.root.event_generate("<Button-4>", **at)
            ui.pump()
            assert cnv.yview()[0] == 0.0, key


def _real_click(ui, widget):
    """Pointer click through Tk's own bindings: no invoke(), no forced focus."""
    x, y = widget.winfo_width() // 2, widget.winfo_height() // 2
    for ev in ("<Enter>", "<ButtonPress-1>", "<ButtonRelease-1>"):
        widget.event_generate(ev, x=x, y=y)
    ui.pump()


def _real_key(ui, seq):
    ui.root.focus_get().event_generate(seq)  # whatever really has the keyboard
    ui.pump()


def _in_x_entry(ui, i, text=None):
    """Point i selected and shown, keyboard in the X field, optionally with typed (not yet applied) text."""
    ui.p.grid.sel = i
    ui.st["dirty"] = True
    ui.pump()
    e = ui.w("x")
    e.focus_force()
    ui.pump()
    if text is not None:
        e.delete(0, "end")
        e.insert(0, text)
    ui.stack.clear()
    return ui.p.grid.points.copy()


@scenario
def controls_above_canvas_and_ctrl_z_hint_fit_at_200_percent():
    with _scaled_ui(200, "960x600+0+0") as ui:
        ui.pump()
        mid = ui.ctx.cv.master

        def inside(n):
            b = ui.w(n)
            assert b.winfo_ismapped() and b.winfo_width() >= b.winfo_reqwidth() and b.winfo_height() >= b.winfo_reqheight(), \
                (n, b.winfo_width(), b.winfo_reqwidth(), b.winfo_height(), b.winfo_reqheight())
            for axis, size in (("x", "width"), ("y", "height")):
                at = getattr(b, f"winfo_root{axis}")()
                lo = getattr(mid, f"winfo_root{axis}")()
                assert lo <= at and at + getattr(b, f"winfo_{size}")() <= lo + getattr(mid, f"winfo_{size}")(), (n, axis)

        for n in ("pts_corner", "pts_all", "show_nums", "outline", "flash"):
            inside(n)
        _real_click(ui, ui.w("pts_corner"))
        assert ui.p.grid.corner_only and ui.ctx.v["status"].get().startswith("Ctrl+Z")
        inside("status")
        assert ui.ctx.cv.winfo_height() > 1


@scenario
def redo_of_corner_mode_shows_the_ctrl_z_hint_again():
    ui = UI()
    ui.press("pts_corner")
    ui.press("undo")
    ui.press("redo")
    assert ui.p.grid.corner_only and ui.ctx.v["status"].get().startswith("Ctrl+Z")
    ui.press("undo")
    assert "Ctrl+Z" not in ui.ctx.v["status"].get()
    ui.close()


@scenario
def point_mode_click_from_the_xy_entry_returns_the_keys_to_the_canvas():
    ui = UI()
    _in_x_entry(ui, 6)
    _real_click(ui, ui.w("pts_corner"))
    assert ui.p.grid.corner_only and ui.root.focus_get() is ui.ctx.cv
    _real_key(ui, "<c>")
    assert not ui.p.grid.corner_only
    ui.w("x").focus_force()
    ui.pump()
    _real_click(ui, ui.w("pts_all"))  # already on: still hands the keyboard back
    _real_key(ui, "<Control-z>")
    assert ui.p.grid.corner_only
    ui.close()


@scenario
def point_mode_click_never_applies_the_entry_to_another_point():
    from geom import corner_interp
    ui = UI()
    before = _in_x_entry(ui, 6)  # unedited: discarded
    _real_click(ui, ui.w("pts_corner"))
    assert np.allclose(ui.p.grid.points, corner_interp(before)) and len(ui.stack._undo) == 1
    ui.press("undo")
    for i in (6, 4):  # edited: goes to the point it was typed for (an inner one is then recomputed, a corner stays)
        before = _in_x_entry(ui, i, "1000")
        _real_click(ui, ui.w("pts_corner"))
        want = before.copy()
        want.reshape(-1, 2)[i, 0] = 1000
        assert np.allclose(ui.p.grid.points, corner_interp(want)) and len(ui.stack._undo) == 2, i
        ui.undo_steps()
    ui.close()


@scenario
def selection_change_while_in_the_xy_entry_does_not_move_the_new_point():
    ui = UI()
    before = _in_x_entry(ui, 6)
    _click(ui, *_cpt(ui, *before.reshape(-1, 2)[7]), release=True)  # canvas takes focus and selects another point
    assert ui.p.grid.sel == 7 and np.allclose(ui.p.grid.points, before) and not ui.stack.can_undo
    before = _in_x_entry(ui, 6, "500")
    _click(ui, *_cpt(ui, *before.reshape(-1, 2)[8]), release=True)
    want = before.copy()
    want.reshape(-1, 2)[6, 0] = 500
    assert np.allclose(ui.p.grid.points, want)
    ui.close()


@scenario
def a_long_status_message_is_cut_and_leaves_the_canvas():
    with _scaled_ui(200, "960x600+0+0") as ui:
        ui.ctx.say("x")
        ui.pump()
        cv, lab = ui.ctx.cv, ui.w("status")
        h = cv.winfo_height()
        ui.args.file = os.path.join(ui.tmp, *["very_long_folder_name"] * 8, "my_panels.json")
        ui.press("save")
        msg = ui.ctx.v["status"].get()
        assert msg.startswith("저장됨") and "…" in msg and msg.endswith(".json"), msg
        assert lab.winfo_height() >= lab.winfo_reqheight() and cv.winfo_height() > max(1, h // 3), (cv.winfo_height(), h)
        ui.root.geometry("1280x800+0+0")  # room again: cut from the full message, not from the cut one
        ui.pump()
        assert len(ui.ctx.v["status"].get()) > len(msg)


@scenario
def invalid_xy_text_does_not_replace_the_ctrl_z_hint():
    ui = UI()
    before = _in_x_entry(ui, 6, "abc")
    _real_click(ui, ui.w("pts_corner"))
    assert ui.p.grid.corner_only and ui.ctx.v["status"].get().startswith("Ctrl+Z"), ui.ctx.v["status"].get()
    assert ui.w("x").get() != "abc" and len(ui.stack._undo) == 1
    ui.close()


@scenario
def undo_that_turns_corner_mode_on_shows_the_hint_and_tab_still_works():
    ui = UI()
    ui.press("pts_corner")
    ui.press("pts_all")
    ui.p.grid.sel = 6  # an inner point
    ui.press("undo")
    g = ui.p.grid
    assert g.corner_only and ui.ctx.v["status"].get().startswith("Ctrl+Z")
    assert g.sel in g.corners() and set(g.selset) <= set(g.corners())
    ui.key(ui.ctx.cv, "<Tab>")
    assert g.sel in g.corners()
    ui.press("undo")
    ui.p.grid.sel = 6
    ui.press("redo")  # redo of the same step
    assert g.corner_only and g.sel in g.corners()
    ui.close()


# ---- groups (sources/groups plan, task 3) ----

def _rows(ui):
    tree = ui.w("list")
    return [(r, tree.set(r, "name")) for r in tree.get_children()]


def _row_click(ui, row, mod=""):
    """Real click on the name cell of a list row, optionally with Control/Shift held."""
    tree = ui.w("list")
    x, y, w, h = tree.bbox(row, "name")
    at = {"x": x + w // 2, "y": y + h // 2}
    tree.event_generate(f"<{mod}ButtonPress-1>", **at)
    tree.event_generate("<ButtonRelease-1>", **at)
    ui.pump()


def _status(ui):
    return ui.ctx.v["status"].get()


def _group01(ui):
    _row_click(ui, "0")
    _row_click(ui, "1", "Control-")
    ui.press("group")


@scenario
def group_button_is_by_the_list_and_says_how_to_select_several():
    for geo in ("1280x800+0+0", "960x600+0+0"):
        ui = UI(geometry=geo)
        b, hint, tree = ui.w("group"), ui.w("group_hint"), ui.w("list")
        assert str(tree.cget("selectmode")) == "extended" and b.cget("text") == "묶기"
        for wd in (b, hint):
            assert wd.winfo_ismapped() and wd.winfo_height() >= wd.winfo_reqheight(), (geo, wd)
            assert wd.winfo_rooty() + wd.winfo_height() <= tree.winfo_rooty(), geo
        assert "Ctrl" in hint.cget("text") and "Shift" in hint.cget("text")
        ui.stack.clear()
        ui.press("group")  # one panel selected
        assert "Ctrl" in _status(ui) and "2개" in _status(ui) and not ui.ps.groups and not ui.stack.can_undo
        ui.close()


@scenario
def ctrl_and_shift_click_group_under_a_header_in_one_undo_step():
    ui = UI()
    ps = ui.ps
    a, b, c = ps.panels
    _row_click(ui, "1")
    _row_click(ui, "0", "Control-")
    assert set(ui.w("list").selection()) == {"0", "1"} and ps.selected is b  # the first one picked stays current
    b.mode = 3
    ui.stack.clear()
    ui.press("group")
    gid = a.group
    assert gid is not None and ps.members(gid) == [a, b] and a.mode == 3 and ps.groups[gid]["mode"] == "span"
    assert _rows(ui) == [(f"g{gid}", "묶음 A (이어지기)"), ("0", "└ Panel 1"), ("1", "└ Panel 2"), ("2", "Panel 3")]
    assert ui.ctx.tabs.select() == str(ui.w("tab_media")) and ui.w("gm_span").winfo_ismapped()
    assert len(ui.stack._undo) == 1
    ui.press("undo")
    assert not ps.groups and a.group is None and [r for r, _ in _rows(ui)] == ["0", "1", "2"]
    assert not ui.w("gm_span").winfo_ismapped() and not ui.w("ungroup").winfo_ismapped()
    ui.press("redo")
    assert ps.members(a.group) == [a, b]
    ui.press("undo")
    _row_click(ui, "0")
    _row_click(ui, "2", "Shift-")  # a range
    ui.press("group")
    assert len(ps.members(ps.panels[0].group)) == 3
    ui.close()


@scenario
def header_selects_first_member_and_up_down_move_the_whole_group():
    ui = UI()
    ps = ui.ps
    a, b, c = ps.panels
    _group01(ui)
    gid = a.group
    _row_click(ui, "2")
    _row_click(ui, f"g{gid}")
    assert ps.selected is a
    ui.stack.clear()
    ui.press("down")
    assert ps.panels == [c, a, b] and ui.w("list").selection() == (f"g{gid}",) and len(ui.stack._undo) == 1
    ui.press("down")  # already at the end: no step
    assert ps.panels == [c, a, b] and len(ui.stack._undo) == 1
    ui.key(ui.ctx.cv, "<bracketleft>")
    assert ps.panels == [a, b, c] and ui.w("list").selection() == (f"g{gid}",)
    _row_click(ui, "0")  # a member row moves inside the group only
    ui.press("down")
    assert ps.panels == [b, a, c]
    ui.press("down")
    assert ps.panels == [b, a, c]
    ui.close()


@scenario
def span_clone_radios_and_ungroup_are_one_step_each():
    ui = UI()
    ps = ui.ps
    a, b, c = ps.panels
    _row_click(ui, "0")
    assert not ui.w("gm_span").winfo_ismapped() and not ui.w("ungroup").winfo_ismapped()
    _group01(ui)
    gid = a.group
    for n in ("gm_span", "gm_clone", "ungroup"):
        assert ui.w(n).winfo_ismapped() and str(ui.w(n)).startswith(str(ui.w("tab_media")) + "."), n
    assert ui.w("gm_span").cget("text") == "이어지기" and ui.w("gm_clone").cget("text") == "복제"
    assert ui.w("gm_span").instate(["selected"])
    ui.stack.clear()
    ui.press("gm_clone")
    ui.press("gm_clone")
    assert ps.groups[gid]["mode"] == "clone" and len(ui.stack._undo) == 1
    assert _rows(ui)[0][1] == "묶음 A (복제)"
    ui.press("undo")
    assert ps.groups[gid]["mode"] == "span" and ui.w("gm_span").instate(["selected"])
    ui.stack.clear()
    ui.press("ungroup")
    assert not ps.groups and not ui.w("ungroup").winfo_ismapped() and len(ui.stack._undo) == 1
    assert not any(p.needs_attach for p in ps.panels)
    ui.press("undo")
    assert ps.members(gid) == [a, b]
    ui.close()


@scenario
def grouping_an_existing_group_again_changes_nothing():
    ui = UI()
    _group01(ui)
    ui.press("gm_clone")
    before = ui.ps.snapshot()
    ui.stack.clear()
    ui.press("group")
    assert ui.ps.snapshot() == before and not ui.stack.can_undo and "이미" in _status(ui)
    ui.close()


@scenario
def group_title_fits_the_narrow_window():
    ui = UI(geometry="960x600+0+0")
    _group01(ui)
    lab = ui.w("group_title")
    assert lab.winfo_ismapped() and lab.winfo_width() >= lab.winfo_reqwidth(), (lab.winfo_width(), lab.winfo_reqwidth())
    ui.close()


@scenario
def media_and_playback_edits_on_a_member_apply_to_the_group():
    ui = UI()
    ps = ui.ps
    a, b, c = ps.panels
    _group01(ui)
    _row_click(ui, "1")
    assert ps.selected is b
    path = os.path.join(ui.tmp, "m.mp4")
    ui.stack.clear()
    with fake_media():
        ui.st["open"](path)
        assert a.video == b.video and a.mode == 7 and a.media is b.media and a.clip is not None and c.clip is None
        ui.pump()
        assert len(ui.stack._undo) == 1
        for act, attr, want in ((lambda: ui.key(ui.ctx.cv, "<Key-3>"), "mode", 3), (lambda: ui.press("mode4"), "mode", 4),
                                (lambda: ui.type_into("sp_speed", "2"), "speed", 2.0), (lambda: ui.press("loop"), "loop", False),
                                (lambda: ui.type_into("start", "1.5"), "start", 1.5)):
            n = len(ui.stack._undo)
            act()
            assert getattr(a, attr) == getattr(b, attr) == want and len(ui.stack._undo) == n + 1, attr
        assert c.speed == 1.0 and c.loop
        was = a.vsrc.playing
        ui.press("play")
        assert a.vsrc is b.vsrc and a.vsrc.playing is not was
        ui.press("rot1")  # span: turning and fit belong to the group, brightness does not
        ui.press("flip_h")
        ui.press("fit2")
        ui.type_into("sp_brightness", "1.5")
        assert (a.look.rotate, a.look.flip_h, a.look.fit, a.look.brightness) == (90, True, "cover", 1.0)
        ui.ctx.look_clip = pn.Look(rotate=180).to_dict()
        _menu_run(ui_keys.panel_menu(ui.ctx, 1), "보정 붙여넣기")
        assert a.look.rotate == 180
        _row_click(ui, "2")
        assert not ui.w("ungroup").winfo_ismapped()  # an ungrouped panel has no ungroup button
    ui.close()


@scenario
def right_click_menu_groups_and_ungroups():
    ui = UI()
    ps = ui.ps
    a, b, c = ps.panels
    _row_click(ui, "0")
    _row_click(ui, "1", "Control-")
    m = ui_keys.panel_menu(ui.ctx, 1)
    assert str(m.entrycget(m.index("묶음 풀기"), "state")) == "disabled"
    _menu_run(m, "묶기")
    ui.pump()
    assert ps.members(a.group) == [a, b]
    _menu_run(ui_keys.panel_menu(ui.ctx, 1), "묶음 풀기")
    assert not ps.groups
    ui.close()


def _popup_from(ui, widget, x, y):
    """Right-click widget at (x, y); returns the menu that would have popped up."""
    got, real = [], ui_keys.popup
    ui_keys.popup = lambda menu, e: got.append(menu)
    try:
        widget.event_generate("<ButtonPress-3>", x=int(x), y=int(y))
        ui.pump()
    finally:
        ui_keys.popup = real
    return got[0]


@scenario
def to_front_and_back_from_a_group_header_move_the_whole_group():
    ui = UI()
    ps, tree = ui.ps, ui.w("list")
    a, b, c = ps.panels
    _group01(ui)
    gid = a.group
    for label, want in (("맨 앞으로", [c, a, b]), ("맨 뒤로", [a, b, c])):
        x, y, w, h = tree.bbox(f"g{gid}", "name")
        m = _popup_from(ui, tree, x + w // 2, y + h // 2)
        ui.stack.clear()
        _menu_run(m, label)
        ui.pump()
        assert ps.panels == want and len(ui.stack._undo) == 1 and tree.selection() == (f"g{gid}",), label
    ui.close()


@scenario
def multi_selection_survives_a_list_rebuild_and_still_groups():
    ui = UI()
    ps, tree = ui.ps, ui.w("list")
    a, b, c = ps.panels
    _row_click(ui, "0")
    _row_click(ui, "1", "Control-")
    ui.press("visible")  # hides the current panel: the rows are rebuilt
    assert not a.visible and set(tree.selection()) == {"0", "1"}
    ui.type_into("rename", "문")
    assert a.name == "문" and set(tree.selection()) == {"0", "1"}
    ui.press("group")
    assert ps.members(a.group) == [a, b] and c.group is None
    ui.close()


@scenario
def loading_a_file_forgets_the_selected_group_header():
    ui = UI()
    _group01(ui)
    gid = ui.p.group
    ui.press("save")
    _row_click(ui, f"g{gid}")
    assert ui.st["load"]()
    ui.pump()
    assert ui.ctx.head is None and ui.w("list").selection() == (str(ui.ps.sel),)
    ui.close()


@scenario
def canvas_menu_offers_group_only_with_two_rows_selected():
    ui = UI()
    pts = ui.p.grid.points.reshape(-1, 2)
    at = _cpt(ui, pts[0][0] + 10, (pts[0][1] + pts[5][1]) / 2)  # left edge of panel 1: no point, no other panel there
    _row_click(ui, "0")
    m = _popup_from(ui, ui.ctx.cv, *at)
    assert "이름 바꾸기" in _labels(m) and "묶기" not in _labels(m)
    _row_click(ui, "1", "Control-")
    m = _popup_from(ui, ui.ctx.cv, *at)
    assert "묶기" in _labels(m)
    _menu_run(m, "묶기")
    assert len(ui.ps.groups) == 1
    ui.close()


@scenario
def modifier_click_on_the_visibility_cell_only_selects():
    ui = UI()
    ps, tree = ui.ps, ui.w("list")
    _row_click(ui, "0")
    for mod, want in (("Control-", {"0", "1"}), ("Shift-", {"0", "1", "2"})):
        row = "1" if mod == "Control-" else "2"
        x, y, w, h = tree.bbox(row, "vis")
        at = {"x": x + w // 2, "y": y + h // 2}
        tree.event_generate(f"<{mod}ButtonPress-1>", **at)
        tree.event_generate("<ButtonRelease-1>", **at)
        ui.pump()
        assert all(p.visible for p in ps.panels) and not ui.stack.can_undo and set(tree.selection()) == want, mod
    ui.close()


@scenario
def group_counts_only_the_highlighted_panel_rows():
    ui = UI(n=4)
    ps, tree = ui.ps, ui.w("list")
    a, b, c, d = ps.panels
    _group01(ui)
    gid = a.group
    before = ps.snapshot()
    ui.stack.clear()
    _row_click(ui, f"g{gid}")
    ui.press("group")
    assert "2개 이상" in _status(ui) and "이미" not in _status(ui)
    _row_click(ui, "2", "Control-")
    assert set(tree.selection()) == {f"g{gid}", "2"}
    at = _cpt(ui, a.grid.points[0, 0, 0] + 10, a.grid.points[:2, 0, 1].mean())
    assert "묶기" not in _labels(_popup_from(ui, ui.ctx.cv, *at))
    ui.press("group")
    assert "2개 이상" in _status(ui) and ps.snapshot()["panels"] == before["panels"] and not ui.stack.can_undo
    _row_click(ui, "3", "Control-")
    ui.press("group")
    assert ps.members(gid) == [a, b] and c.group == d.group != gid and c.group is not None
    ui.close()


@scenario
def highlighted_row_and_move_target_stay_together():
    ui = UI()
    ps, tree = ui.ps, ui.w("list")
    a, b, c = ps.panels
    _group01(ui)
    gid = a.group
    _row_click(ui, "0")
    x, y, w, h = tree.bbox(f"g{gid}", "name")
    _menu_run(_popup_from(ui, tree, x + w // 2, y + h // 2), "맨 뒤로")  # already there: nothing moves
    ui.pump()
    assert ps.panels == [a, b, c] and tree.selection() == (f"g{gid}",) and ui.ctx.head == gid
    _row_click(ui, f"g{gid}", "Control-")  # the highlight is cleared
    assert ui.ctx.head is None and tree.selection() == (str(ps.sel),)
    ui.press("down")
    assert ps.panels == [b, a, c]  # the highlighted member moved, not the group
    ui.close()


@scenario
def loading_a_file_does_not_restore_an_old_multi_selection():
    ui = UI()
    _row_click(ui, "0")
    ui.press("save")  # panel 1 is the file's current panel
    _row_click(ui, "1", "Control-")
    ui.press("visible")  # so the loaded rows differ and the list is rebuilt
    assert set(ui.w("list").selection()) == {"0", "1"}
    assert ui.st["load"]()
    ui.pump()
    assert ui.w("list").selection() == (str(ui.ps.sel),)
    ui.close()


@scenario
def choosing_the_current_value_again_pushes_no_undo_step():
    ui = UI()
    ps, ctx = ui.ps, ui.ctx
    ui.press("reset")  # a new panel is offset from the reset layout: this one is a real change
    ui.stack.clear()
    ui.press("mode1")  # already the content
    ui.dbl(ui.w("l_speed"))  # reset to the value it has
    ui.dbl(ui.w("l_brightness"))
    ui.press("reset")
    ctx.look_clip = ps.selected.look.to_dict()
    _menu_run(ui_keys.panel_menu(ctx, ps.sel), "보정 붙여넣기")
    ui.w("master").set(1.0)
    ui.pump()
    ui.dbl(ui.w("master").master.winfo_children()[0])  # the 밝기 label: back to 100%
    for label in ("밝기 100%", "출력 기본"):
        _menu_run(ui.root.nametowidget(ui.w("more").cget("menu")), label)
    assert not ui.stack.can_undo, ui.stack.undo_label
    path = os.path.join(ui.tmp, "m.mp4")
    with fake_media():
        ui.st["open"](path)
        ui.st["open"](path)  # the same file again
    assert len(ui.stack._undo) == 1
    ui.press("save")
    ui.stack.clear()
    assert ui.st["load"]() and not ui.stack.can_undo
    ui.close()


@scenario
def pushing_against_the_screen_edge_pushes_no_undo_step():
    ui = UI(n=1)
    g = ui.p.grid
    g.points = g.points - g.points.reshape(-1, 2).min(axis=0)  # point 1 sits in the corner
    g.sel = 0
    ui.st["dirty"] = True
    ui.pump()
    ui.stack.clear()
    ui.key(ui.ctx.cv, "<Left>")
    ui.press("nudge_up")
    ui.type_into("x", "-50")
    x, y = _cpt(ui, 0, 0)
    cv = ui.ctx.cv
    cv.event_generate("<ButtonPress-1>", x=x, y=y)
    cv.event_generate("<B1-Motion>", x=x - 30, y=y - 30, state=0x100)
    cv.event_generate("<ButtonRelease-1>", x=x - 30, y=y - 30)
    ui.pump()
    assert not ui.stack.can_undo, ui.stack.undo_label
    ui.key(cv, "<Right>")
    assert len(ui.stack._undo) == 1
    ui.close()


@scenario
def modifier_double_click_does_not_rename():
    ui = UI()
    tree = ui.w("list")
    x, y, w, h = tree.bbox("1", "name")
    for mod in ("Control-", "Shift-"):
        for _ in range(2):
            tree.event_generate(f"<{mod}ButtonPress-1>", x=x + w // 2, y=y + h // 2)
            tree.event_generate("<ButtonRelease-1>", x=x + w // 2, y=y + h // 2)
        ui.pump()
        assert ui.ctx.renaming is None, mod
    ui.close()


@scenario
def a_failed_replacement_that_drops_the_media_can_be_undone():
    ui = UI()
    ps = ui.ps
    a, b, c = ps.panels
    _group01(ui)
    good, bad = os.path.join(ui.tmp, "good.mp4"), os.path.join(ui.tmp, "bad.mp4")
    real = panel_ui.load_media
    with fake_media() as clip:
        ui.st["open"](good)
    broken = [good, bad]

    def load(path, **kw):
        if os.path.basename(path) in [os.path.basename(x) for x in broken]:
            raise panel_ui.VideoError("열 수 없음")
        return clip
    panel_ui.load_media = load
    try:
        ui.stack.clear()
        ui.st["open"](bad)
        assert a.mode == b.mode == 1 and len(ui.stack._undo) == 1
        broken.remove(good)
        ui.press("undo")
        assert a.mode == b.mode == 7 and a.clip is not None and a.media is b.media
        ui.stack.clear()
        ui.st["open"](bad)  # the old one can be restored: nothing changed, no step
        assert a.mode == 7 and not ui.stack.can_undo
    finally:
        panel_ui.load_media = real
    ui.close()


@scenario
def the_first_picked_panel_still_selected_supplies_the_media():
    ui = UI()
    ps, tree = ui.ps, ui.w("list")
    a, b, c = ps.panels
    a.mode, b.mode, c.mode = 2, 3, 4
    _row_click(ui, "0")
    _row_click(ui, "2", "Control-")
    _row_click(ui, "1", "Control-")
    _row_click(ui, "0", "Control-")  # deselected again
    assert set(tree.selection()) == {"1", "2"} and ps.selected is c
    ui.press("group")
    assert b.mode == c.mode == 4 and a.mode == 2
    ui.close()


# ---- link download ----

class FakeDownload:
    """Stands in for online.Download; the test sets .state."""
    made = []

    def __init__(self, url, out_dir):
        self.url, self.out_dir = panel_ui.online.check_url(url), out_dir
        self.state, self.cancelled = ("running", None, None, "받는 중"), False
        FakeDownload.made.append(self)

    def poll(self):
        return self.state

    def cancel(self):
        self.cancelled = True
        self.state = ("failed", None, None, "다운로드를 취소했습니다")

    def finish(self):
        self.state = ("done", 100.0, os.path.join(self.out_dir, "v.mp4"), "다운로드 완료")


@contextlib.contextmanager
def fake_downloads():
    real = panel_ui.online.Download
    panel_ui.online.Download, FakeDownload.made = FakeDownload, []
    try:
        with fake_media():
            yield FakeDownload.made
    finally:
        panel_ui.online.Download = real


def _tick(ui):
    for t in list(threading.enumerate()):
        if t.name == "cancel_download":
            t.join(5)
    ui.st["tick"](time.monotonic())
    ui.pump()


URL = "https://youtu.be/abc"


@scenario
def link_box_is_on_top_of_the_media_tab():
    ui = UI()
    _group01(ui)
    ui.ctx.tabs.select(1)
    ui.pump()
    url = ui.w("url")
    assert str(url).startswith(str(ui.w("tab_media")) + ".") and url.winfo_ismapped()
    assert url.winfo_rooty() < ui.w("gm_span").winfo_rooty() < ui.w("file").winfo_rooty()
    assert "유튜브" in ui.w("url_hint").cget("text") and ui.w("fetch").cget("text") == "받아서 틀기"
    assert ui.w("cancel_fetch").instate(["disabled"])
    ui.close()


@scenario
def fetch_puts_the_file_on_the_panel_that_started_it_in_one_undo_step():
    ui = UI()
    ps = ui.ps
    a, b, c = ps.panels
    ui.ctx.choose(0)
    with fake_downloads() as made:
        ui.ctx.tabs.select(1)
        ui.type_into("url", URL)  # Enter fetches
        (d,) = made
        assert d.url == URL and d.out_dir == os.path.join(ui.tmp, "online")
        assert ui.w("fetch").instate(["disabled"]) and ui.w("cancel_fetch").instate(["!disabled"])
        ui.ctx.fetch()  # one at a time
        assert len(made) == 1 and "이미" in _status(ui)
        d.state = ("running", 42.4, None, "받는 중")
        _tick(ui)
        assert "이미" in _status(ui)  # another message stays readable
        ui.st["tick"](time.monotonic() + 4)
        assert "42%" in _status(ui)
        ui.st["say"]("저장됨")
        ui.st["tick"](time.monotonic() + 4)  # same percent: the progress line still comes back
        assert "42%" in _status(ui)
        ui.ctx.choose(2)
        ui.stack.clear()
        d.finish()
        _tick(ui)
        assert a.mode == 7 and a.video == os.path.join(ui.tmp, "online", "v.mp4") and c.video is None
        assert len(ui.stack._undo) == 1 and ui.w("fetch").instate(["!disabled"])
        assert a.name in _status(ui)
        ui.press("undo")
        assert a.video is None and a.mode != 7
    ui.close()


@scenario
def fetched_file_follows_the_group_or_is_reported_when_the_panel_is_gone():
    ui = UI()
    ps = ui.ps
    a, b, c = ps.panels
    _group01(ui)
    ui.ctx.choose(0)
    with fake_downloads() as made:
        ui.ctx.v["url"].set(URL)
        ui.press("fetch")
        ui.press("delete")  # a is gone, b is alone
        made[-1].finish()
        _tick(ui)
        assert b.video is None and c.video is None and "삭제" in _status(ui)
        ui.press("undo")
        a, b = ps.panels[:2]  # undo brought the deleted panel back as a new object
        assert ps.members(a.group) == [a, b]
        ps.add()
        d_panel = ps.selected
        ui.ctx.choose(0)
        ui.press("fetch")
        made[-1].finish()
        _tick(ui)
        a, b = ps.panels[:2]
        assert a.video and b.video == a.video and d_panel.video is None
        a.video = b.video = None
        ps.make_group([0, 1, 2])
        ui.ctx.choose(0)
        ui.press("fetch")
        ui.press("delete")  # the panel is gone but its group lives on
        made[-1].finish()
        _tick(ui)
        assert all(p.video for p in ps.members(ps.panels[0].group))
    ui.close()


@scenario
def loading_a_file_drops_the_download_target():
    ui = UI()
    with fake_downloads() as made:
        ui.press("save")
        ui.ctx.v["url"].set(URL)
        ui.press("fetch")
        assert ui.st["load"]()  # other panels may now carry the same ids
        made[-1].finish()
        _tick(ui)
        assert all(p.video is None for p in ui.ps.panels) and "불러" in _status(ui) and "삭제" not in _status(ui)
    ui.close()


@scenario
def cancel_failure_bad_links_and_missing_ytdlp():
    ui = UI()
    with fake_downloads() as made:
        ui.ctx.v["url"].set(URL)
        ui.press("fetch")
        ui.press("cancel_fetch")
        _tick(ui)
        assert made[-1].cancelled and "취소" in _status(ui) and ui.w("fetch").instate(["!disabled"])
        ui.press("fetch")
        made[-1].state = ("failed", None, None, "다운로드 실패: ERROR: nope")
        _tick(ui)
        assert "nope" in _status(ui) and ui.p.video is None and not ui.stack.can_undo
        ui.ctx.v["url"].set("-x")
        ui.press("fetch")
        assert "http" in _status(ui) and len(made) == 2
    real = panel_ui.online.find_ytdlp
    panel_ui.online.find_ytdlp = lambda: None
    try:
        ui.ctx.v["url"].set(URL)
        ui.press("fetch")
        assert "setup_windows.cmd" in _status(ui) and ui.w("fetch").instate(["!disabled"])
    finally:
        panel_ui.online.find_ytdlp = real
    ui.close()


@scenario
def ctrl_v_outside_text_fields_fetches_the_clipboard_link():
    ui = UI()
    with fake_downloads() as made:
        ui.root.clipboard_clear()
        ui.key(ui.ctx.cv, "<Control-v>")
        assert not made and "링크" in _status(ui)
        ui.root.clipboard_append(f"  {URL}\n")
        ui.ctx.tabs.select(1)
        ui.key(ui.w("url"), "<Control-v>")  # inside the entry it is a normal paste
        assert not made
        ui.ctx.v["url"].set("")
        ui.key(ui.ctx.cv, "<Control-v>")
        assert made[-1].url == URL and ui.ctx.v["url"].get() == URL
        made[-1].finish()
    ui.close()


@scenario
def shutdown_cancels_a_running_download():
    ui = UI()
    with fake_downloads() as made:
        ui.ctx.v["url"].set(URL)
        ui.press("fetch")
        ui.st["shutdown"]()
        assert made[-1].cancelled
    ui.close()


# ---- leftovers ----

@scenario
def undo_after_a_failed_replacement_from_a_test_pattern_reattaches_the_old_media():
    ui = UI()
    a = ui.p
    good = os.path.join(ui.tmp, "good.mp4")
    real = panel_ui.load_media
    for mode in (3, 1):
        with fake_media() as clip:
            ui.st["open"](good)
        a.mode = mode
        broken = [True]

        def load(path, **kw):
            if broken:
                raise panel_ui.VideoError("열 수 없음")
            return clip
        panel_ui.load_media = load
        try:
            ui.stack.clear()
            ui.st["open"](os.path.join(ui.tmp, "bad.mp4"))
            assert a.clip is None and len(ui.stack._undo) == 1, mode
            broken.clear()
            ui.st["undo"]()
            ui.pump()
            assert a.clip is not None and a.mode == mode, mode
        finally:
            panel_ui.load_media = real
    ui.close()


@scenario
def group_right_after_delete_or_reorder_uses_the_highlighted_panels():
    ui = UI(n=4)
    ps = ui.ps
    a, b, c, d = ps.panels
    _row_click(ui, "1")
    _row_click(ui, "2", "Control-")
    ps.move(1, 0)  # b a c d, not redrawn yet
    ui.w("group").invoke()
    ui.pump()
    assert set(ps.members(b.group)) == {b, c} and a.group is None
    ui.press("undo")
    _row_click(ui, str(ps.panels.index(c)))
    _row_click(ui, str(ps.panels.index(d)), "Control-")
    ps.remove(0)  # not redrawn yet
    ui.w("group").invoke()
    ui.pump()
    assert set(ps.members(c.group)) == {c, d}
    ui.close()


@scenario
def a_drag_that_ends_where_it_started_leaves_no_undo_step():
    ui = UI(n=1)
    g, cv = ui.p.grid, ui.ctx.cv
    ui.key(cv, "<Right>")
    ui.st["undo"]()
    start = g.points.copy()
    x, y = _cpt(ui, *start.reshape(-1, 2)[6])
    for state in (0, 0x20000 if sys.platform == "win32" else 0x8):  # one point, then Alt+drag of the panel
        cv.focus_force()
        cv.event_generate("<ButtonPress-1>", x=x, y=y, state=state)
        for dx, dy in ((7, 3), (13, 11), (0, 0)):
            cv.event_generate("<B1-Motion>", x=x + dx, y=y + dy, state=state | 0x100)
        cv.event_generate("<ButtonRelease-1>", x=x, y=y, state=state)
        ui.pump()
        g = ui.p.grid
        assert np.array_equal(g.points, start) and not ui.stack.can_undo and ui.stack.can_redo, state
    ui.close()


@scenario
def a_download_that_finishes_during_a_drag_waits_for_the_release():
    ui = UI(n=1)
    a, cv = ui.p, ui.ctx.cv
    start = a.grid.points.copy()
    x, y = _cpt(ui, *start.reshape(-1, 2)[6])
    with fake_downloads() as made:
        ui.ctx.v["url"].set(URL)
        ui.press("fetch")
        ui.stack.clear()
        cv.focus_force()
        cv.event_generate("<ButtonPress-1>", x=x, y=y)
        cv.event_generate("<B1-Motion>", x=x + 20, y=y, state=0x100)
        made[-1].finish()
        _tick(ui)
        assert a.video is None
        cv.event_generate("<B1-Motion>", x=x + 40, y=y, state=0x100)
        cv.event_generate("<ButtonRelease-1>", x=x + 40, y=y)
        ui.pump()
        _tick(ui)
        assert a.video and len(ui.stack._undo) == 2
        ui.st["undo"]()
        assert a.video is None and not np.array_equal(a.grid.points, start)  # the drag is its own step
    ui.close()


@scenario
def shutdown_cancels_the_download_even_when_saving_fails():
    ui = UI()
    real = cfg.save_settings
    with fake_downloads() as made:
        ui.ctx.v["url"].set(URL)
        ui.press("fetch")

        def boom(*a):
            raise RuntimeError("disk")
        cfg.save_settings = boom
        try:
            with contextlib.suppress(RuntimeError):
                ui.st["shutdown"]()
        finally:
            cfg.save_settings = real
        assert made[-1].cancelled
    ui.close()


@scenario
def shutdown_waits_for_a_cancel_that_is_already_running():
    ui = UI()
    with fake_downloads() as made:
        ui.ctx.v["url"].set(URL)
        ui.press("fetch")
        d, calls, gate = made[-1], [], threading.Event()

        def slow():
            calls.append("in")
            gate.wait(5)
            calls.append("out")
        d.cancel = slow
        ui.press("cancel_fetch")
        ui.st["tick"](time.monotonic())  # still cancelling: nothing is delivered or polled away
        assert ui.w("fetch").instate(["disabled"])
        threading.Timer(0.2, gate.set).start()
        ui.st["shutdown"]()
        assert calls == ["in", "out"]
    ui.close()


@scenario
def a_successful_attach_forgets_that_the_media_was_lost():
    ui = UI()
    _group01(ui)
    a, b, c = ui.ps.panels
    a.lost = b.lost = True
    with fake_media():
        ui.st["open"](os.path.join(ui.tmp, "m.mp4"))
    assert not a.lost and not b.lost
    ui.close()


@scenario
def list_rows_act_on_their_panel_before_the_redraw():
    ui = UI()
    ps, tree = ui.ps, ui.w("list")
    a, b, c = ps.panels

    def at(row, col):
        x, y, w, h = tree.bbox(row, col)
        return {"x": x + w // 2, "y": y + h // 2}
    vis, name = at("1", "vis"), at("1", "name")
    ps.move(1, 0)  # b a c, the rows still show a b c
    tree.event_generate("<ButtonPress-1>", **vis)
    assert not b.visible and a.visible
    got, real = [], ui_keys.panel_menu
    ui_keys.panel_menu = lambda ctx, i, **kw: got.append(i) or real(ctx, i, **kw)
    popup, ui_keys.popup = ui_keys.popup, lambda m, e: None
    try:
        ps.move(-1, 1)  # a b c again, redraw
        ui.st["dirty"] = True
        ui.pump()
        name = at("1", "name")
        ps.move(1, 0)
        tree.event_generate("<ButtonPress-3>", **name)
        assert got == [ps.panels.index(b)]
    finally:
        ui_keys.panel_menu, ui_keys.popup = real, popup
    ps.move(-1, 1)
    ui.st["dirty"] = True
    ui.pump()
    name = at("1", "name")
    ps.move(1, 0)
    for _ in range(2):
        tree.event_generate("<ButtonPress-1>", **name)
        tree.event_generate("<ButtonRelease-1>", **name)
    assert ps.selected is b and ui.ctx.renaming is not None
    ui.close()


@scenario
def ctrl_v_fetches_with_the_list_or_a_slider_focused():
    ui = UI()
    with fake_downloads() as made:
        ui.root.clipboard_clear()
        ui.root.clipboard_append(URL)
        for name in ("list", "master"):
            ui.key(ui.w(name), "<Control-v>")
            assert made and made[-1].url == URL, name
            made[-1].state = ("failed", None, None, "x")
            _tick(ui)
            made.clear()
        for name in ("rename", "sp_speed"):
            ui.show(ui.w(name))
            ui.key(ui.w(name), "<Control-v>")
            assert not made, name
    ui.close()


@scenario
def the_download_never_moves_to_a_group_the_starting_panel_joined_later():
    ui = UI(n=4)
    ps = ui.ps
    a, b, c, d = ps.panels
    with fake_downloads() as made:
        def fetch_on(p):
            ui.ctx.choose(ps.panels.index(p))
            ui.ctx.v["url"].set(URL)
            ui.press("fetch")

        def finish():
            made[-1].finish()
            _tick(ui)
        fetch_on(a)  # alone, grouped afterwards
        ps.make_group([ps.panels.index(c), ps.panels.index(a)])
        finish()
        assert all(p.video is None for p in ps.panels) and "넣지 않" in _status(ui)
        fetch_on(a)  # started on group (c, a); a then moves to a new group
        ps.make_group([ps.panels.index(c), ps.panels.index(d)])  # (c, a) keeps only a: dissolved
        ps.make_group([ps.panels.index(a), ps.panels.index(b)])
        finish()
        assert all(p.video is None for p in ps.panels) and "넣지 않" in _status(ui)
        fetch_on(a)  # group (a, b) is dissolved: the starting panel alone gets it
        ps.ungroup(a.group)
        finish()
        assert a.video and b.video is None
        a.video = None
        gid = ps.make_group([ps.panels.index(p) for p in (a, b, c)])
        fetch_on(a)  # a leaves; the group it started on still exists
        ps.make_group([ps.panels.index(a), ps.panels.index(d)])
        finish()
        assert a.video is None and d.video is None and b.video and c.video and b.group == gid
    ui.close()


@scenario
def a_cancelled_download_is_never_applied():
    ui = UI()
    with fake_downloads() as made:
        ui.ctx.v["url"].set(URL)
        ui.press("fetch")
        d = made[-1]
        d.cancel = d.finish  # it finished before the cancel reached it
        ui.press("cancel_fetch")
        _tick(ui)
        assert ui.p.video is None and "취소" in _status(ui) and "v.mp4" in _status(ui) and not ui.stack.can_undo
    ui.close()


@scenario
def rows_of_the_previous_file_cannot_act_on_the_loaded_one():
    ui = UI()
    ui.press("save")
    tree = ui.w("list")
    assert ui.st["load"]()
    assert not tree.get_children() and ui.ctx.row_uids == []  # until the redraw
    ui.pump()
    assert len(tree.get_children()) == 3
    ui.close()


@scenario
def dragging_back_keeps_a_full_history_and_editing_keys_wait_for_the_drag_to_end():
    ui = UI(n=1)
    g, cv, stack = ui.p.grid, ui.ctx.cv, ui.stack
    for i in range(stack.limit):
        stack.push({"n": i})
    oldest = stack._undo[0]
    start = g.points.copy()
    x, y = _cpt(ui, *start.reshape(-1, 2)[6])
    cv.focus_force()
    cv.event_generate("<ButtonPress-1>", x=x, y=y)
    cv.event_generate("<B1-Motion>", x=x + 20, y=y, state=0x100)
    cv.event_generate("<B1-Motion>", x=x, y=y, state=0x100)
    cv.event_generate("<ButtonRelease-1>", x=x, y=y)
    ui.pump()
    assert stack._undo[0] is oldest and len(stack._undo) == stack.limit
    stack.clear()
    cv.focus_force()
    cv.event_generate("<ButtonPress-1>", x=x, y=y)
    cv.event_generate("<B1-Motion>", x=x + 20, y=y, state=0x100)
    moved = g.points.copy()
    for seq in ("<Control-z>", "<Right>", "<Delete>", "<Control-a>", "<Control-n>"):
        ui.key(cv, seq)
    assert np.array_equal(g.points, moved) and len(ui.ps.panels) == 1 and not stack.can_undo and g.selset == [6]
    ui.key(cv, "<b>")  # nothing in the model: still works
    assert ui.st["blackout"]
    ui.key(cv, "<Control-q>")
    assert ui.st["quit"]
    cv.event_generate("<B1-Motion>", x=x, y=y, state=0x100)
    cv.event_generate("<ButtonRelease-1>", x=x, y=y)
    ui.pump()
    assert np.array_equal(g.points, start) and not stack.can_undo
    ui.key(cv, "<Right>")  # released: keys edit again
    assert len(stack._undo) == 1
    ui.close()


@scenario
def undo_or_redo_across_a_file_load_drops_the_download_target():
    ui = UI()
    ps = ui.ps
    with fake_downloads() as made:
        ui.press("save")
        ui.press("delete")
        assert ui.st["load"]()
        ui.pump()
        for step in ("undo", "redo"):
            ui.ctx.v["url"].set(URL)
            ui.press("fetch")
            ui.st[step]()
            ui.pump()
            made[-1].finish()
            _tick(ui)
            assert all(p.video is None for p in ps.panels) and "불러" in _status(ui), step
        ui.press("reset")
        ui.ctx.v["url"].set(URL)
        ui.press("fetch")
        ui.press("undo")  # an ordinary step keeps the target
        made[-1].finish()
        _tick(ui)
        assert ui.p.video
    ui.close()


@scenario
def progress_keeps_updating_during_a_drag():
    ui = UI(n=1)
    cv = ui.ctx.cv
    x, y = _cpt(ui, *ui.p.grid.points.reshape(-1, 2)[6])
    with fake_downloads() as made:
        ui.ctx.v["url"].set(URL)
        ui.press("fetch")
        cv.focus_force()
        cv.event_generate("<ButtonPress-1>", x=x, y=y)
        made[-1].state = ("running", 55.0, None, "받는 중")
        _tick(ui)
        assert "55%" in _status(ui)
        cv.event_generate("<ButtonRelease-1>", x=x, y=y)
    ui.close()


@scenario
def rows_older_than_an_undo_cannot_act():
    ui = UI()
    ui.press("delete")
    ui.st["undo"]()
    assert not ui.w("list").get_children() and ui.ctx.row_uids == []  # until the redraw
    ui.pump()
    assert len(ui.w("list").get_children()) == 3
    ui.close()


# ---- window capture and Wallpaper Engine ----

WE_ITEMS = [{"id": "1", "title": "바다", "type": "video", "path": os.path.abspath("sea.mp4")},
            {"id": "2", "title": "숲", "type": "scene", "path": "p/project.json"},
            {"id": "3", "title": "시계", "type": "web", "path": "q/project.json"}]


@contextlib.contextmanager
def fake_sources(windows=("메모장", "게임")):
    """Fake window list and Wallpaper Engine; `open_` holds the windows that exist, `launched` the launched items."""
    f = type("F", (), {})()
    f.windows, f.open_, f.launched = list(windows), set(), []

    def launch(item):
        f.launched.append(item)
        return f"wallpaper_{item['id']}"
    saved = [(panel_ui.capture, "list_windows", lambda: f.windows),
             (panel_ui.capture, "find_window", lambda t: 1 if t in f.open_ else None),
             (panel_ui.we_browser, "find_items", lambda: WE_ITEMS), (panel_ui.we_browser, "launch", launch)]
    real = [(m, n, getattr(m, n)) for m, n, _ in saved]
    for m, n, fn in saved:
        setattr(m, n, fn)
    try:
        with fake_media():
            yield f
    finally:
        for m, n, fn in real:
            setattr(m, n, fn)


def _picker(ui):
    ui.root.update()
    return ui.root.nametowidget(".picker.picker_list") if ui.root.children.get("picker") else None


def _choose(ui, button, index):
    ui.press(button)
    box = _picker(ui)
    box.selection_clear(0, "end")
    box.selection_set(index)
    ui.root.nametowidget(".picker.btns.picker_ok").invoke()
    ui.pump()


def _wait(ui, cond, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not cond():
        ui.root.update()
        time.sleep(0.02)
    ui.pump()


@scenario
def window_and_wallpaper_buttons_sit_under_the_file_button_uncut():
    for geometry in ("1280x800+0+0", "960x600+0+0"):
        ui = UI(geometry=geometry)
        ui.ctx.tabs.select(1)
        ui.pump()
        f = ui.w("file")
        for name, text in (("window_pick", "창…"), ("we_pick", "월페이퍼…")):
            b = ui.w(name)
            assert b.cget("text") == text and b.winfo_ismapped(), name
            assert str(b).startswith(str(f.master.master) + ".") and f.winfo_rooty() < b.winfo_rooty() < ui.w("clip_info").winfo_rooty()
            assert b.winfo_width() >= b.winfo_reqwidth(), (geometry, name)
        ui.close()


@scenario
def a_picked_window_plays_without_becoming_a_file_path():
    ui = UI()
    p = ui.p
    with fake_sources() as f:
        dirs, recent = dict(ui.ctx.settings["last_dirs"]), list(ui.ctx.settings["recent"])
        ui.stack.clear()
        ui.press("window_pick")
        box = _picker(ui)
        assert list(box.get(0, "end")) == ["메모장", "게임"] and ui.root.grab_current() is None
        assert p.video is None  # nothing happens until a row is chosen
        ui.press("window_pick")  # a second press replaces the dialog
        assert len([n for n in ui.root.children if n.startswith("picker")]) == 1
        box = _picker(ui)
        box.selection_clear(0, "end")
        box.selection_set(1)
        box.focus_force()
        ui.root.update()
        box.event_generate("<Return>")
        ui.pump()
        assert _picker(ui) is None and p.video == "window:게임" and p.mode == 7
        assert ui.ctx.settings["last_dirs"] == dirs and ui.ctx.settings["recent"] == recent
        assert p.label() == "게임" and len(ui.stack._undo) == 1
        ui.press("window_pick")
        ui.root.nametowidget(".picker.btns.picker_cancel").invoke()
        assert _picker(ui) is None and p.video == "window:게임"
        f.windows.clear()
        ui.press("window_pick")
        assert _picker(ui) is None and "창이 없습니다" in _status(ui)

        def boom():
            raise panel_ui.VideoError("창 가져오기는 Windows에서만 됩니다")
        panel_ui.capture.list_windows = boom
        ui.press("window_pick")
        assert _picker(ui) is None and "Windows" in _status(ui)
    ui.close()


@scenario
def a_video_wallpaper_opens_its_file_and_the_list_says_the_kind():
    ui = UI()
    with fake_sources() as f:
        ui.press("we_pick")
        assert list(_picker(ui).get(0, "end")) == ["바다  (영상)", "숲  (장면)", "시계  (웹)"]
        ui.root.nametowidget(".picker").destroy()
        _choose(ui, "we_pick", 0)
        assert ui.p.video == WE_ITEMS[0]["path"] and not f.launched
        panel_ui.we_browser.find_items = lambda: []
        ui.press("we_pick")
        assert _picker(ui) is None and "Wallpaper Engine" in _status(ui)
    ui.close()


@scenario
def a_scene_wallpaper_loads_when_its_window_appears_on_the_panel_that_asked():
    ui = UI()
    a, b, c = ui.ps.panels
    with fake_sources() as f:
        for index, name in ((1, "wallpaper_2"), (2, "wallpaper_3")):
            ui.ctx.choose(0)
            _choose(ui, "we_pick", index)
            _wait(ui, lambda: f.launched[-1:] == [WE_ITEMS[index]])
            assert f.launched[-1] == WE_ITEMS[index] and a.video != f"window:{name}"
            ui.ctx.choose(2)
            _wait(ui, lambda: False, 0.5)
            assert a.video != f"window:{name}" and "기다" in _status(ui)
            f.open_.add(name)
            _wait(ui, lambda: a.video == f"window:{name}")
            assert a.video == f"window:{name}" and c.video is None and ui.p is c
        ui.ps.make_group([0, 1])
        ui.ctx.choose(0)
        _choose(ui, "we_pick", 1)
        ui.press("delete")  # the pair dissolves and b is alone: it must not get a's wallpaper
        _wait(ui, lambda: "삭제" in _status(ui))
        assert b.video != "window:wallpaper_2" and "삭제" in _status(ui)
    ui.close()


@scenario
def a_wallpaper_that_never_shows_or_cannot_start_only_says_so():
    ui = UI()
    real = panel_ui.WE_TIMEOUT
    panel_ui.WE_TIMEOUT = 0.5
    try:
        with fake_sources() as f:
            _choose(ui, "we_pick", 1)
            _wait(ui, lambda: "뜨지" in _status(ui))
            assert "Wallpaper Engine을 먼저 켠 뒤 다시 시도" in _status(ui) and ui.p.video is None and not ui.stack.can_undo
            f.open_.add("wallpaper_2")  # too late
            _wait(ui, lambda: False, 0.5)
            assert ui.p.video is None

            def boom(item):
                raise panel_ui.VideoError("Wallpaper Engine을 찾을 수 없습니다")
            panel_ui.we_browser.launch = boom
            _choose(ui, "we_pick", 1)
            _wait(ui, lambda: "찾을 수 없" in _status(ui))
            assert "찾을 수 없" in _status(ui) and ui.p.video is None
    finally:
        panel_ui.WE_TIMEOUT = real
    ui.close()


@scenario
def a_newer_pick_or_a_file_load_stops_a_waiting_wallpaper():
    ui = UI()
    with fake_sources() as f:
        _choose(ui, "we_pick", 1)
        _choose(ui, "we_pick", 2)  # the newer one wins
        f.open_ |= {"wallpaper_2", "wallpaper_3"}
        _wait(ui, lambda: ui.p.video)
        _wait(ui, lambda: False, 0.5)
        assert ui.p.video == "window:wallpaper_3"
    ui.close()


@scenario
def a_file_load_stops_a_waiting_wallpaper_without_a_stale_message():
    ui = UI()
    real = panel_ui.WE_TIMEOUT
    panel_ui.WE_TIMEOUT = 0.5
    try:
        with fake_sources() as f:
            ui.press("save")
            _choose(ui, "we_pick", 1)
            assert ui.st["load"]()
            said = _status(ui)
            f.open_.add("wallpaper_2")
            _wait(ui, lambda: False, 1.0)
            assert ui.p.video is None and _status(ui) == said and ui.ctx.waiting is None
    finally:
        panel_ui.WE_TIMEOUT = real
    ui.close()


@scenario
def the_picker_applies_to_the_panel_selected_when_it_was_opened():
    ui = UI()
    a, b, c = ui.ps.panels
    with fake_sources() as f:
        for button, index, want in (("window_pick", 0, "window:메모장"), ("we_pick", 0, WE_ITEMS[0]["path"])):
            ui.ctx.choose(0)
            ui.press(button)
            ui.ctx.choose(2)
            box = _picker(ui)
            box.selection_clear(0, "end")
            box.selection_set(index)
            ui.root.nametowidget(".picker.btns.picker_ok").invoke()
            ui.pump()
            assert a.video == want and c.video is None, button
        ui.ctx.choose(0)
        ui.press("we_pick")
        ui.ctx.choose(2)
        box = _picker(ui)
        box.selection_clear(0, "end")
        box.selection_set(1)
        ui.root.nametowidget(".picker.btns.picker_ok").invoke()
        f.open_.add("wallpaper_2")
        _wait(ui, lambda: a.video == "window:wallpaper_2")
        assert a.video == "window:wallpaper_2" and c.video is None
        ui.press("window_pick")  # the asker is deleted while the dialog is open
        ui.press("delete")
        ui.root.nametowidget(".picker.btns.picker_ok").invoke()
        assert all(p.video != "window:메모장" for p in ui.ps.panels) and "삭제" in _status(ui)
        ui.press("save")
        ui.press("window_pick")
        assert ui.st["load"]()  # the ids of the loaded panels may mean something else: the dialog goes
        assert _picker(ui) is None
    ui.close()


@scenario
def another_media_choice_on_the_same_target_cancels_the_waiting_wallpaper():
    ui = UI()
    a, b, c = ui.ps.panels
    good = os.path.join(ui.tmp, "m.mp4")
    with fake_sources() as f, fake_downloads():
        def fetch():
            ui.ctx.v["url"].set(URL)
            ui.press("fetch")
        for label, choice in (("file", lambda: ui.st["open"](good)), ("window", lambda: _choose(ui, "window_pick", 0)),
                              ("video", lambda: _choose(ui, "we_pick", 0)), ("link", fetch)):
            ui.ctx.choose(0)
            _choose(ui, "we_pick", 1)
            choice()
            assert ui.ctx.waiting is None, label
        ui.ctx.choose(0)
        _choose(ui, "we_pick", 1)
        ui.ctx.choose(2)
        ui.st["open"](good)  # another panel: a's wallpaper still comes
        f.open_.add("wallpaper_2")
        _wait(ui, lambda: a.video == "window:wallpaper_2")
        assert a.video == "window:wallpaper_2" and c.video == good
        f.open_.clear()
        ui.ps.make_group([0, 1])
        ui.ctx.choose(0)
        _choose(ui, "we_pick", 2)
        ui.ctx.choose(1)
        ui.st["open"](good)  # the same group through its other member
        assert ui.ctx.waiting is None
    ui.close()


@scenario
def a_group_wallpaper_does_not_land_on_a_panel_after_ungroup():
    ui = UI()
    _group01(ui)
    a, b, c = ui.ps.panels
    with fake_sources() as f:
        ui.ctx.choose(0)
        _choose(ui, "we_pick", 1)
        ui.ps.ungroup(a.group)
        f.open_.add("wallpaper_2")
        _wait(ui, lambda: ui.ctx.waiting is None)
        assert a.video is None and b.video is None and "넣지 않" in _status(ui)
    ui.close()


@scenario
def a_window_seen_after_the_deadline_is_not_accepted():
    ui = UI()
    real = panel_ui.WE_TIMEOUT
    panel_ui.WE_TIMEOUT = 0.3
    try:
        with fake_sources() as f:
            _choose(ui, "we_pick", 1)
            _wait(ui, lambda: f.launched)
            ui.root.update()
            time.sleep(0.6)  # the app was busy past the deadline
            f.open_.add("wallpaper_2")
            _wait(ui, lambda: ui.ctx.waiting is None)
            assert ui.p.video is None and "뜨지" in _status(ui)
    finally:
        panel_ui.WE_TIMEOUT = real
    ui.close()


@scenario
def a_slow_wallpaper_launch_does_not_block_the_ui():
    ui = UI()
    gate, threads = threading.Event(), []
    with fake_sources() as f:
        def slow(item):
            threads.append(threading.current_thread())
            gate.wait(3)
            return "wallpaper_2"
        panel_ui.we_browser.launch = slow
        f.open_.add("wallpaper_2")
        began = time.monotonic()
        _choose(ui, "we_pick", 1)
        assert time.monotonic() - began < 2 and ui.p.video is None and "기다리는" in _status(ui)
        _wait(ui, lambda: False, 0.5)
        assert ui.p.video is None
        gate.set()
        _wait(ui, lambda: ui.p.video == "window:wallpaper_2")
        assert ui.p.video == "window:wallpaper_2" and threads[0] is not threading.main_thread()
    ui.close()


@scenario
def undo_redo_and_open_keys_work_from_the_inline_rename_box():
    ui = UI()
    opened = []
    real, ui.ctx.open_file = ui.ctx.open_file, lambda: opened.append(1)
    ui.press("add")
    for seq, count in (("<Control-z>", 3), ("<Control-y>", 4), ("<Control-o>", 4)):
        ui.ctx.rename_inline()
        e = ui.ctx.renaming
        e.delete(0, "end")
        e.insert(0, "엉뚱한 이름")
        ui.key(e, seq)
        assert ui.ctx.renaming is None and not e.winfo_exists() and len(ui.ps.panels) == count, seq
        assert all(p.name != "엉뚱한 이름" for p in ui.ps.panels), seq
    assert opened == [1]
    ui.ctx.open_file = real
    ui.close()


@scenario
def shutdown_drops_a_waiting_wallpaper():
    ui = UI()
    with fake_sources() as f:
        _choose(ui, "we_pick", 1)
        ui.st["shutdown"]()
        f.open_.add("wallpaper_2")
        _wait(ui, lambda: False, 0.5)
        assert ui.p.video is None
    ui.close()


@scenario
def a_saved_window_survives_save_and_load_and_only_warns_when_absent():
    ui = UI()
    with fake_sources():
        _choose(ui, "window_pick", 0)
        ui.press("save")
    real = panel_ui.load_media

    def absent(path, **kw):
        raise panel_ui.VideoError(f"창을 찾을 수 없음: {path[7:]}")
    panel_ui.load_media = absent
    try:
        assert ui.st["load"]()
        ui.pump()
        assert ui.p.video == "window:메모장" and ui.p.clip is None and "창을 찾을 수 없음: 메모장" in _status(ui)
        assert "window:" not in ui.ctx.v["clip"].get() and "메모장" in ui.ctx.v["clip"].get()
    finally:
        panel_ui.load_media = real
    ui.close()


@scenario
def undo_redo_and_load_cancel_the_inline_rename():
    ui = UI()
    ui.press("save")
    for step in ("undo", "redo", "load"):
        ui.press("reset")
        ui.p.grid.points = ui.p.grid.points + 1
        ui.ctx.commit("x")
        ui.p.grid.points = ui.p.grid.points + 1
        if step == "redo":
            ui.st["undo"]()
        ui.pump()
        ui.ctx.rename_inline()
        e = ui.ctx.renaming
        assert e is not None, step
        e.delete(0, "end")
        e.insert(0, "엉뚱한 이름")
        ui.st[step]()
        ui.pump()
        assert ui.ctx.renaming is None and not e.winfo_exists(), step
        assert all(p.name != "엉뚱한 이름" for p in ui.ps.panels), step
    ui.close()


@scenario
def loading_an_identical_file_never_reuses_a_panel_id():
    ui = UI()
    with fake_downloads() as made:
        ui.press("save")
        ui.press("add")
        gone = ui.p.uid
        ui.press("delete")  # the content equals the file again
        ui.ctx.v["url"].set(URL)
        ui.press("fetch")
        steps = len(ui.stack._undo)
        assert ui.st["load"]()
        ui.pump()
        assert len(ui.stack._undo) == steps  # no empty undo step
        made[-1].finish()
        _tick(ui)
        assert all(p.video is None for p in ui.ps.panels) and "불러" in _status(ui)  # the load is a boundary
        ui.press("add")
        assert ui.p.uid > gone
    ui.close()


@scenario
def a_second_wallpaper_waits_for_the_running_launch():
    ui = UI()
    gate, started = threading.Event(), []
    with fake_sources():
        def slow(item):
            started.append(item["id"])
            gate.wait(5)
            return f"wallpaper_{item['id']}"
        panel_ui.we_browser.launch = slow
        _choose(ui, "we_pick", 1)
        asker = ui.p
        ui.ctx.choose(0)
        _choose(ui, "we_pick", 2)  # refused for another panel: the pending one stays
        assert "잠시" in _status(ui) and ui.ctx.waiting["title"] == WE_ITEMS[1]["title"]
        ui.ctx.choose(ui.ps.panels.index(asker))
        _choose(ui, "we_pick", 2)  # refused for the same panel: the older one must not show up any more
        assert "잠시" in _status(ui) and ui.ctx.waiting is None
        _choose(ui, "we_pick", 2)
        assert "잠시" in _status(ui) and ui.ctx.waiting is None and started == ["2"]
        gate.set()
        _wait(ui, lambda: not any(t.name == "we_launch" for t in threading.enumerate()))
        _choose(ui, "we_pick", 2)
        _wait(ui, lambda: len(started) == 2)
        assert started == ["2", "3"]
    ui.close()


@scenario
def a_choice_after_regrouping_keeps_the_other_targets_wallpaper():
    ui = UI(n=4)
    ps = ui.ps
    a, b, c, d = ps.panels
    good = os.path.join(ui.tmp, "m.mp4")
    with fake_sources() as f:
        ps.make_group([0, 1, 2])
        ui.ctx.choose(0)
        _choose(ui, "we_pick", 1)
        ps.make_group([ps.panels.index(a), ps.panels.index(d)])  # a leaves; (b, c) still wait
        ui.ctx.choose(ps.panels.index(a))
        ui.st["open"](good)
        assert ui.ctx.waiting is not None
        f.open_.add("wallpaper_2")
        _wait(ui, lambda: ui.ctx.waiting is None)
        assert b.video == c.video == "window:wallpaper_2" and a.video == d.video == good
    ui.close()


@scenario
def a_test_pattern_choice_cancels_the_waiting_wallpaper():
    ui = UI()
    with fake_sources():
        for label, choice in (("button", lambda: ui.press("mode2")), ("same button", lambda: ui.press("mode2")),
                              ("key", lambda: ui.key(ui.ctx.cv, "<Key-3>")), ("same key", lambda: ui.key(ui.ctx.cv, "<Key-3>"))):
            _choose(ui, "we_pick", 1)
            _wait(ui, lambda: not any(t.name == "we_launch" for t in threading.enumerate()))
            choice()
            assert ui.ctx.waiting is None, label
        ui.ctx.choose(0)
        _choose(ui, "we_pick", 1)
        ui.ctx.choose(2)
        ui.press("mode4")
        assert ui.ctx.waiting is not None  # another panel
    ui.close()


@scenario
def a_drag_held_past_the_deadline_drops_the_wallpaper():
    ui = UI(n=1)
    cv = ui.ctx.cv
    x, y = _cpt(ui, *ui.p.grid.points.reshape(-1, 2)[6])
    real = panel_ui.WE_TIMEOUT
    panel_ui.WE_TIMEOUT = 0.6
    try:
        with fake_sources() as f:
            f.open_.add("wallpaper_2")  # there at once, but a drag holds the delivery back
            cv.focus_force()
            _choose(ui, "we_pick", 1)
            cv.event_generate("<ButtonPress-1>", x=x, y=y)
            _wait(ui, lambda: False, 1.0)
            cv.event_generate("<ButtonRelease-1>", x=x, y=y)
            _wait(ui, lambda: ui.ctx.waiting is None)
            assert ui.p.video is None and "뜨지" in _status(ui)
    finally:
        panel_ui.WE_TIMEOUT = real
    ui.close()


@scenario
def a_wallpaper_for_another_panel_says_which_one_it_cancelled():
    ui = UI()
    a, b, c = ui.ps.panels
    with fake_sources() as f:
        def pick(i, item):
            ui.ctx.choose(i)
            _choose(ui, "we_pick", item)
            _wait(ui, lambda: not any(t.name == "we_launch" for t in threading.enumerate()))
        pick(0, 1)
        pick(0, 2)  # same panel: an ordinary change of mind
        assert "취소" not in _status(ui)
        pick(1, 1)
        assert f"{a.name}의 월페이퍼는 취소" in _status(ui) and "기다리는" in _status(ui)
        f.open_ |= {"wallpaper_2", "wallpaper_3"}
        _wait(ui, lambda: ui.ctx.waiting is None)
        assert b.video == "window:wallpaper_2" and a.video is None
    ui.close()


# ---- runner ----

def _driver():
    for name, f in SCENARIOS.items():
        try:
            f()
            print(f"RESULT {name} ok")
        except BaseException:
            tb = traceback.format_exc().strip().splitlines()
            print(f"RESULT {name} FAIL {tb[-1]}")
            traceback.print_exc(file=sys.stdout)
        finally:  # a failed scenario must not leave its Tk root behind as tkinter's default root
            import tkinter
            while tkinter._default_root is not None:
                tkinter._default_root.destroy()


@pytest.fixture(scope="module")
def tk_results():
    xvfb = shutil.which("xvfb-run")
    if not xvfb:
        pytest.skip("xvfb-run not installed")
    pytest.importorskip("tkinter")
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}  # never the real display
    r = subprocess.run([xvfb, "-a", sys.executable, "-B", os.path.abspath(__file__), "--ui"], capture_output=True,
                       text=True, env=env, timeout=300)
    res = {}
    for line in r.stdout.splitlines():
        if line.startswith("RESULT "):
            _, name, rest = line.split(" ", 2)
            res[name] = rest
    return res, r.stdout + r.stderr


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_tk_scenario(name, tk_results):
    res, log = tk_results
    assert res.get(name) == "ok", f"{res.get(name)}\n{log}"


if __name__ == "__main__":
    if "--ui" in sys.argv:
        _driver()
