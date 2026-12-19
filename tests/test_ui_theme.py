"""ui_theme (palette, glyphs, fonts, ttk styles, Tooltip, Section). The Tk parts run in one subprocess under xvfb
(never the real display); each scenario is reported as its own pytest test.
"""
import os
import shutil
import subprocess
import sys
import time
import traceback

import pytest

TOOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools")
sys.path.insert(0, TOOLS)
import ui_theme as ut  # noqa: E402

SCENARIOS = {}


def scenario(f):
    SCENARIOS[f.__name__] = f
    return f


# ---- pure ----

def test_palette_values_are_hex_colours():
    import re
    assert all(re.fullmatch(r"#[0-9a-f]{6}", c) for c in ut.PAL.values())


def test_canvas_colour_equals_panels_bg():
    import panels
    assert ut.PAL["canvas"] == "#%02x%02x%02x" % panels._BG


def test_glyph_table_keys_and_unicode():
    need = {"play", "pause", "restart", "undo", "redo", "add", "duplicate", "delete", "up", "down", "visible", "hidden",
            "blackout", "align", "flash", "warning", "saved", "dirty"}
    assert need <= set(ut.G) and all(isinstance(g, str) and g for g in ut.G.values())
    assert set(ut.ASCII) <= set(ut.G)  # every fallback has a glyph


def test_pick_family_order():
    assert ut.pick_family({"Segoe UI", "Arial"}) == "Segoe UI"
    assert ut.pick_family({"Segoe UI", "Malgun Gothic"}) == "Malgun Gothic"
    assert ut.pick_family({"DejaVu Sans"}) is None


def test_tools_import_keeps_grid_map_gui_free():
    code = "import sys; sys.path.insert(0, %r); import grid_map; print('tkinter' in sys.modules)" % TOOLS
    assert subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, check=True).stdout.strip() == "False"


# ---- Tk scenarios (run in the xvfb subprocess) ----

def _root():
    import tkinter as tk
    root = tk.Tk()
    ut.apply(root)
    return root


@scenario
def styles_exist_after_apply():
    from tkinter import ttk
    root = _root()
    s = ttk.Style(root)
    assert s.theme_use() == "clam"
    for name in ("Side.TFrame", "Toolbar.TFrame", "Dim.TLabel", "Status.TLabel", "Mono.TLabel", "Tool.TButton",
                 "Accent.TButton", "Danger.TButton", "Section.TButton", "Seg.TRadiobutton"):
        assert s.layout(name), name
    P = ut.PAL
    assert s.lookup("Tool.TButton", "background") == P["raised"]
    assert s.lookup("Accent.TButton", "background") == P["accent"]
    assert s.lookup("Danger.TButton", "foreground") == P["danger"] and s.lookup("Danger.TButton", "background") == P["danger_bg"]
    assert s.lookup("Side.TFrame", "background") == P["side"] and s.lookup("Dim.TLabel", "foreground") == P["dim"]
    assert int(s.lookup("Treeview", "rowheight")) == ut.F["body"].metrics("linespace") + 8
    assert s.lookup("TScale", "troughcolor") == P["field"] and s.lookup("TSpinbox", "fieldbackground") == P["field"]
    assert s.lookup("TCombobox", "fieldbackground") == P["field"]
    assert s.lookup("Vertical.TScrollbar", "troughcolor") == P["field"]
    assert s.lookup("Seg.TRadiobutton", "background", ["selected"]) == P["pressed"]
    assert root.cget("bg") == P["bg"]
    root.destroy()


@scenario
def buttons_never_take_focus():
    from tkinter import ttk
    root = _root()
    for cls in (ttk.Button, ttk.Radiobutton, ttk.Checkbutton, ttk.Menubutton, ttk.Scale):
        assert str(cls(root).cget("takefocus")) == "0", cls
    root.destroy()


@scenario
def fonts_fall_back_without_error():
    from tkinter import font as tkfont
    root = _root()
    assert set(ut.F) == {"body", "small", "bold", "title", "mono"}
    fams = set(tkfont.families(root))
    if "Malgun Gothic" not in fams and "Segoe UI" not in fams:
        assert tkfont.nametofont("TkDefaultFont", root).actual()["family"]  # Tk default kept
    sizes = {k: f.actual()["size"] for k, f in ut.F.items()}
    assert sizes["small"] < sizes["body"] < sizes["title"] and sizes["bold"] == sizes["body"]
    assert ut.F["bold"].cget("weight") == "bold"
    root.destroy()


@scenario
def tooltip_delay_show_hide_destroy():
    import tkinter as tk
    from tkinter import ttk
    root = _root()
    root.geometry("300x200+0+0")
    b = ttk.Button(root, text="x")
    b.pack()
    root.update()
    t = ut.Tooltip(b, "되돌리기 (Ctrl+Z)")
    assert t.delay == 500 == ut.Tooltip.DELAY
    t.hide()
    t2 = ut.Tooltip(b, "빠른 툴팁", delay=30)
    b.event_generate("<Enter>")
    root.update()
    assert t2._tw is None  # not at once
    time.sleep(0.12)
    root.update()
    assert t2._tw is not None and t2._tw.winfo_exists()
    lab = t2._tw.winfo_children()[0]
    assert lab.cget("bg") == ut.PAL["raised"] and lab.cget("fg") == ut.PAL["text"] and t2._tw.cget("bg") == ut.PAL["border"]
    assert lab.cget("text") == "빠른 툴팁"
    b.event_generate("<Leave>")
    root.update()
    assert t2._tw is None
    b.event_generate("<Enter>")
    t2.destroy()  # cancels the pending show
    time.sleep(0.12)
    root.update()
    assert t2._tw is None and t2._id is None
    b.event_generate("<Enter>")
    root.update()
    assert t2._id is None  # bindings are gone
    t.show()
    assert t._tw is not None
    t.destroy()
    assert t._tw is None and not [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)]
    root.destroy()


@scenario
def section_toggles_and_remembers_state():
    from tkinter import ttk
    root = _root()
    seen = []
    s = ut.Section(root, "위치", "pos", open=False, on_toggle=seen.append)
    s.pack()
    ttk.Label(s.body, text="x").pack()
    root.update()
    assert not s.is_open and not s.body.winfo_manager() and s.head.cget("text").endswith("위치")
    assert str(s.head).endswith(".sec_pos")
    s.head.invoke()
    root.update()
    assert s.is_open and s.body.winfo_manager() == "pack" and s.body.winfo_ismapped() and seen == [s]
    assert s.head.cget("text").startswith(ut.G["open"])
    s.toggle()
    assert not s.is_open and not s.body.winfo_ismapped() and len(seen) == 2
    s2 = ut.Section(root, "재생", "play", open=True)
    assert s2.is_open and s2.body.winfo_manager() == "pack"
    root.destroy()


# ---- runner: one xvfb subprocess for all Tk scenarios ----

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
                       text=True, env=env, timeout=180)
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
