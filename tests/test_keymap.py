"""WP6 keyboard layer: KEYMAP is data shared by the binder, the F1 overlay and the README; every entry must have a handler
and fire from the canvas but not from a text field. Tk scenarios run in ONE subprocess under xvfb (never the real display).
"""
import os
import re
import shutil
import subprocess
import sys
import time
import traceback

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
sys.path.insert(0, HERE)
import ui_keys  # noqa: E402
from test_panel_ui import UI, fake_media  # noqa: E402

README = os.path.join(HERE, "..", "tools", "README_grid_map.md")
SCENARIOS = {}


def scenario(f):
    SCENARIOS[f.__name__] = f
    return f


# ---- pure ----

def test_keymap_entries_are_wellformed_and_unique():
    seen = set()
    for k in ui_keys.KEYMAP:
        assert k.seqs and k.label and k.desc and k.handler, k
        assert re.search(r"[가-힣]", k.desc), k  # Korean text
        for s in k.seqs:
            assert re.fullmatch(r"<[A-Za-z0-9_-]+>", s) and s not in seen, s
            seen.add(s)
    assert {"undo", "redo", "save", "save_as", "open", "new_panel", "duplicate", "delete_panel", "arrow", "next_point",
            "prev_point", "next_panel", "prev_panel", "select_all", "escape", "set_mode", "play", "restart", "pause_all",
            "blackout", "panel_down", "panel_up", "hide", "corner", "overlay", "outline", "flash", "rename", "help",
            "quit", "fit"} <= {k.handler for k in ui_keys.KEYMAP}


def test_keymap_markdown_lists_every_entry_and_the_readme_embeds_it_verbatim():
    md = ui_keys.keymap_markdown()
    for k in ui_keys.KEYMAP:
        assert k.label in md and k.desc in md
    text = open(README, encoding="utf-8").read()
    assert md in text, "README key table is stale: run  python -B tools/ui_keys.py  and paste it between the KEYMAP markers"


def test_alt_mask_follows_the_platform(monkeypatch):
    import importlib
    try:  # Windows: Mod1 (0x8) is NumLock, Alt is 0x20000; X11: 0x8 is Alt
        monkeypatch.setattr(sys, "platform", "win32")
        importlib.reload(ui_keys)
        assert ui_keys.ALT == 0x20000
        monkeypatch.setattr(sys, "platform", "linux")
        importlib.reload(ui_keys)
        assert ui_keys.ALT == 0x8
    finally:
        monkeypatch.undo()
        importlib.reload(ui_keys)


def test_stack_words_are_used_consistently():
    import panel_ui
    keys = {k.handler: k.desc for k in ui_keys.KEYMAP}
    assert "뒤로" in keys["panel_down"] and "앞으로" in keys["panel_up"]
    assert "뒤로" in panel_ui.TIPS["up"] and "앞으로" in panel_ui.TIPS["down"]
    assert "위에 겹칩니다" in panel_ui.TIPS["list"] and "위에 겹칩니다" in panel_ui.TIPS["list_head"]
    texts = list(keys.values()) + list(panel_ui.TIPS.values()) + [open(README, encoding="utf-8").read()]
    for t in texts:
        for old in ("맨 위로", "맨 아래로", "뒤로 보내기", "앞으로 보내기"):
            assert old not in t, old


def test_ime_note_is_in_the_readme():
    assert ui_keys.IME_NOTE in open(README, encoding="utf-8").read()


def test_disable_ime_is_a_noop_off_windows_and_never_raises(monkeypatch):
    import ctypes
    from types import SimpleNamespace as NS
    calls = []
    cv = NS(after_idle=lambda f: f(), winfo_id=lambda: 77)
    monkeypatch.setattr(ctypes, "windll", NS(imm32=NS(ImmAssociateContext=lambda *a: calls.append(a))), raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    ui_keys.disable_ime(cv)
    assert calls == []  # not on Linux
    monkeypatch.setattr(sys, "platform", "win32")
    ui_keys.disable_ime(cv)
    assert calls == [(77, None)]
    monkeypatch.delattr(ctypes, "windll")
    ui_keys.disable_ime(cv)  # no windll: swallowed
    cv.winfo_id = lambda: 1 / 0
    ui_keys.disable_ime(cv)


def test_readme_covers_the_required_sections():
    text = open(README, encoding="utf-8").read()
    for word in ("run_grid_map.cmd", "LOCALAPPDATA", "panels.json", "diagnose.cmd", "out\\logs", "자동저장", "한계", "5분"):
        assert word in text, word


# ---- Tk scenarios ----

@scenario
def every_keymap_entry_fires_from_canvas_and_not_from_a_text_field():
    ui = UI()
    ctx, calls = ui.ctx, []
    real = dict(ctx.actions)
    assert {k.handler for k in ui_keys.KEYMAP} <= set(real)  # every entry has a handler
    for k in ui_keys.KEYMAP:
        ctx.actions[k.handler] = lambda e, h=k.handler: calls.append(h)
    for k in ui_keys.KEYMAP:
        for seq in k.seqs:
            calls.clear()
            if seq.startswith("<KP_"):  # event_generate("<KP_1>") yields KP_End: send the NumLock-on keypad key
                ctx.cv.focus_force()
                ui.root.update()
                ctx.cv.event_generate(f"<Key-{seq[1:-1]}>", state=0x10)
            elif re.fullmatch(r"<Control-[A-Z]>", seq):  # event_generate would add Shift: send what CapsLock sends
                ctx.cv.focus_force()
                ui.root.update()
                ctx.cv.event_generate(f"<Key-{seq[-2]}>", state=0x6)
            else:
                ui.key(ctx.cv, seq)
            assert calls == [k.handler], (seq, calls)
            calls.clear()
            ui.key(ui.w("x"), seq)  # an Entry has focus
            assert calls == ([k.handler] if k.always else []), (seq, calls)
    calls.clear()
    ui.key(ui.w("sp_gamma"), "<Key-1>")  # spinbox
    ui.key(ui.w("scene"), "<Key-p>")  # combobox
    ctx.actions.update(real)
    ui.key(ctx.cv, "<Key-h>")  # still works after restoring the real handlers (late lookup)
    assert not ui.p.visible
    ui.key(ui.w("rename"), "<Key-h>")
    assert not ui.p.visible and not calls  # typing in a field never toggles
    ui.close()


@scenario
def letter_keys_ignore_ctrl_combinations_and_uppercase_works():
    ui = UI()
    ui.key(ui.ctx.cv, "<Control-h>")
    assert ui.p.visible
    ui.key(ui.ctx.cv, "<H>")  # caps lock
    assert not ui.p.visible
    ui.close()


@scenario
def esc_never_quits_and_clears_multi_selection_ctrl_q_quits():
    ui = UI()
    g = ui.p.grid
    g.select_all()
    assert len(g.selset) == 20
    ui.key(ui.ctx.cv, "<Escape>")
    assert not ui.st["quit"] and g.selset == [g.sel]
    ui.key(ui.root, "<Escape>")
    assert not ui.st["quit"]
    ui.key(ui.ctx.cv, "<Control-q>")
    assert ui.st["quit"]
    ui.close()


@scenario
def digits_set_the_mode_and_7_opens_the_file_dialog_without_media():
    import tkinter.filedialog as fd
    ui = UI()
    for n in range(1, 7):
        ui.key(ui.ctx.cv, f"<Key-{n}>")
        assert ui.p.mode == n
    asked = []
    real = fd.askopenfilename
    fd.askopenfilename = lambda **kw: asked.append(kw) or ""  # cancelled
    try:
        ui.key(ui.ctx.cv, "<Key-7>")
        assert len(asked) == 1 and ui.p.mode == 6
        path = os.path.join(ui.tmp, "m.mp4")
        fd.askopenfilename = lambda **kw: path
        with fake_media():
            ui.key(ui.ctx.cv, "<Key-7>")
            assert ui.p.mode == 7 and ui.p.clip is not None
            ui.key(ui.ctx.cv, "<Key-3>")
            ui.key(ui.ctx.cv, "<Key-7>")  # media present: no dialog, just the mode
            assert ui.p.mode == 7
    finally:
        fd.askopenfilename = real
    ui.close()


@scenario
def numpad_digits_switch_the_mode_like_the_digit_row():
    ui = UI()
    cv = ui.ctx.cv
    cv.focus_force()
    ui.root.update()
    for n in range(1, 7):
        cv.event_generate(f"<Key-KP_{n}>", state=0x10)  # NumLock on
        ui.pump()
        assert ui.p.mode == n
    cv.event_generate("<Key-KP_2>", state=0x10 | 4)  # Ctrl combinations are not mode keys
    ui.pump()
    assert ui.p.mode == 6
    ui.close()


@scenario
def arrow_key_edit_undo_redo_is_exact_and_presses_coalesce():
    ui = UI()
    g = ui.p.grid
    g.sel = 6
    before = g.points.copy()
    ui.key(ui.ctx.cv, "<Right>")
    ui.key(ui.ctx.cv, "<Right>")
    assert np.allclose(g.points[1, 1], before[1, 1] + (2, 0))
    after = g.points.copy()
    assert ui.stack.can_undo
    ui.st["undo"]()
    assert np.array_equal(g.points, before) and not ui.stack.can_undo  # two presses = one step, exact
    ui.key(ui.ctx.cv, "<Control-y>")
    assert np.array_equal(g.points, after)
    ui.key(ui.ctx.cv, "<Control-z>")
    assert np.array_equal(g.points, before)
    ui.key(ui.ctx.cv, "<Control-Shift-Z>")  # Ctrl+Shift+Z = redo
    assert np.array_equal(g.points, after)
    ui.close()


@scenario
def arrow_steps_follow_the_step_setting_and_modifiers():
    ui = UI()
    g = ui.p.grid
    g.sel = 6
    for state, dx in ((0, 1.0), (1, 10.0), (4, 0.25), (ui_keys.ALT, 50.0)):
        b = g.points[1, 1].copy()
        ui.ctx.cv.focus_force()
        ui.ctx.cv.event_generate("<Down>", state=state)
        ui.pump()
        assert np.allclose(g.points[1, 1], b + (0, dx)), (state, g.points[1, 1] - b)
        ui.stack.clear()
    ui.ctx.v["step"].set("5")
    b = g.points[1, 1].copy()
    ui.key(ui.ctx.cv, "<Left>")
    assert np.allclose(g.points[1, 1], b - (5, 0))
    ui.close()


@scenario
def select_all_then_arrows_move_the_group_rigidly_and_clamp_as_one():
    ui = UI()
    g = ui.p.grid
    ui.key(ui.ctx.cv, "<Control-a>")
    assert len(g.selset) == 20
    rel = g.points - g.points.min(axis=(0, 1))
    for _ in range(40):
        ui.ctx.cv.event_generate("<Left>", state=ui_keys.ALT)
    ui.pump()
    assert np.isclose(g.points[..., 0].min(), 0.0) and np.allclose(g.points - g.points.min(axis=(0, 1)), rel)
    ui.stack.clear()
    ui.ctx.cv.event_generate("<Up>")
    ui.pump()
    assert np.allclose(g.points - g.points.min(axis=(0, 1)), rel)
    ui.close()


def _cpt(ui, x, y):
    v = ui.ctx.view
    return int(x * v.scale + v.ox), int(y * v.scale + v.oy)


@scenario
def windows_numlock_state_is_not_alt():
    """Windows reports NumLock as 0x8 and Alt as 0x20000: emulate that here (the X11 constant would see Alt on every click)."""
    real = ui_keys.ALT
    ui_keys.ALT = 0x20000
    try:
        ui = UI()
        cv, g = ui.ctx.cv, ui.p.grid
        before = g.points.copy()
        x, y = _cpt(ui, *g.points[0, 0])
        cv.event_generate("<ButtonPress-1>", x=x, y=y, state=8)
        cv.event_generate("<B1-Motion>", x=x + 20, y=y + 12, state=0x108)
        cv.event_generate("<ButtonRelease-1>", x=x + 20, y=y + 12, state=8)
        ui.pump()
        moved = np.abs(g.points - before).sum(axis=-1) > 1e-9
        assert moved.sum() == 1 and moved[0, 0], moved  # that point alone, not the panel
        cv.focus_force()
        ui.root.update()
        cv.event_generate("<Key-h>", state=8)
        ui.pump()
        assert not ui.p.visible
        g.sel = 6
        b = g.points[1, 1].copy()
        cv.event_generate("<Down>", state=8)
        ui.pump()
        assert np.allclose(g.points[1, 1], b + (0, 1.0))  # a 1 px step, not Alt's 50
        ui.close()
    finally:
        ui_keys.ALT = real


@scenario
def capslock_ctrl_shortcuts_behave_like_lower_case():
    import tkinter.filedialog as fd
    ui = UI()
    cv, g = ui.ctx.cv, ui.p.grid

    def send(keysym, state):
        cv.focus_force()
        ui.root.update()
        cv.event_generate(f"<Key-{keysym}>", state=state)
        ui.pump()
    caps_ctrl, caps_ctrl_shift = 0x2 | 4, 0x2 | 4 | 1
    g.sel = 6
    before = g.points.copy()
    ui.key(cv, "<Right>")
    after = g.points.copy()
    send("Z", caps_ctrl)  # Tk reports Control-Z while CapsLock is on
    assert np.array_equal(g.points, before)
    send("Y", caps_ctrl)
    assert np.array_equal(g.points, after)
    send("Z", caps_ctrl)
    send("Z", 4 | 1)  # real Ctrl+Shift+Z: redo
    assert np.array_equal(g.points, after)
    send("z", caps_ctrl_shift)  # CapsLock + Shift gives a lower-case keysym
    assert np.array_equal(g.points, after) and ui.stack.can_undo
    real, asked = fd.asksaveasfilename, []
    fd.asksaveasfilename = lambda **kw: asked.append(kw) or ""
    try:
        send("S", caps_ctrl)
        assert os.path.exists(ui.args.file) and not asked  # save, not save-as
        send("S", 4 | 1)
        assert len(asked) == 1
        send("s", caps_ctrl_shift)
        assert len(asked) == 2
    finally:
        fd.asksaveasfilename = real
    n = len(ui.ps.panels)
    send("N", caps_ctrl)  # every Ctrl+letter is bound in both cases
    assert len(ui.ps.panels) == n + 1
    ui.close()


def _drag_start(ui, i=6):
    """Press on point i of the selected panel and move once (the undo step is pushed by that first motion)."""
    cv, g = ui.ctx.cv, ui.p.grid
    x, y = _cpt(ui, *g.points.reshape(-1, 2)[i])
    cv.event_generate("<ButtonPress-1>", x=x, y=y)
    cv.event_generate("<B1-Motion>", x=x + 6, y=y + 6, state=0x100)
    ui.pump()
    return cv, x, y


@scenario
def undo_in_the_middle_of_a_drag_is_ignored():
    ui = UI()
    ui.ps.select(0)
    ui.pump()
    g = ui.p.grid
    g.sel = 3
    ui.key(ui.ctx.cv, "<Right>")  # an earlier edit that must stay undoable
    before = g.points.copy()
    cv, x, y = _drag_start(ui)
    moved = g.points.copy()
    assert not np.array_equal(moved, before)
    ui.key(cv, "<Control-z>")
    assert np.array_equal(g.points, moved) and not ui.stack.can_redo
    cv.event_generate("<ButtonRelease-1>", x=x + 30, y=y + 30)
    ui.pump()
    ui.st["undo"]()
    assert np.array_equal(g.points, before)  # the drag is one step
    ui.st["undo"]()
    assert not np.array_equal(g.points, before)  # that was the arrow step
    ui.close()


@scenario
def panel_switch_or_delete_in_the_middle_of_a_drag_never_moves_another_panel():
    for key in ("<Next>", "<Delete>"):
        ui = UI()
        ui.ps.select(0)
        ui.pump()
        others = [q.grid.points.copy() for q in ui.ps.panels[1:]]
        cv, x, y = _drag_start(ui)
        ui.key(cv, key)  # ignored until the release
        cv.event_generate("<B1-Motion>", x=x + 40, y=y + 40, state=0x100)
        cv.event_generate("<ButtonRelease-1>", x=x + 40, y=y + 40)
        ui.pump()
        assert len(ui.ps.panels) == 3 and ui.ps.sel == 0, key
        assert all(np.array_equal(a, q.grid.points) for a, q in zip(others, ui.ps.panels[1:])), key
        assert not ui.errs
        ui.close()


@scenario
def wheel_zoom_follows_the_event_delta():
    ui = UI()
    cv, v = ui.ctx.cv, ui.ctx.view

    def zoom_after(**ev):  # the ratio from a zoom of 2 (1 is the floor)
        v.reset()
        v.zoom_at(100, 100, 2.0)
        cv.event_generate("<MouseWheel>", x=100, y=100, **ev) if "delta" in ev else cv.event_generate(ev["seq"], x=100, y=100)
        ui.pump()
        return v.zoom / 2
    assert np.isclose(zoom_after(delta=120), 1.25) and np.isclose(zoom_after(delta=-120), 0.8)
    assert np.isclose(zoom_after(delta=240), 1.25 ** 2)
    assert np.isclose(zoom_after(delta=-240), 0.8 ** 2)
    assert np.isclose(zoom_after(delta=8), 1.25 ** (8 / 120))
    v.reset()
    v.zoom_at(100, 100, 2.0)
    for _ in range(5):  # a free-spinning wheel: 5 small events stay below one notch
        cv.event_generate("<MouseWheel>", x=100, y=100, delta=8)
    ui.pump()
    assert 2 < v.zoom < 2 * 1.25
    assert np.isclose(zoom_after(delta=120 * 9), 1.25 ** 3)  # clamped per event
    assert np.isclose(zoom_after(seq="<Button-4>"), 1.25) and np.isclose(zoom_after(seq="<Button-5>"), 0.8)
    ui.close()


@scenario
def tab_and_panel_navigation_keys():
    ui = UI()
    ui.ps.select(0)
    g = ui.p.grid
    g.sel = 3
    ui.key(ui.ctx.cv, "<Tab>")
    assert g.sel == 4
    ui.key(ui.ctx.cv, "<Shift-Tab>")
    assert g.sel == 3
    ui.key(ui.ctx.cv, "<Control-Tab>")
    assert ui.ps.sel == 1
    ui.key(ui.ctx.cv, "<Next>")
    assert ui.ps.sel == 2
    ui.key(ui.ctx.cv, "<Next>")
    assert ui.ps.sel == 0  # wraps
    ui.key(ui.ctx.cv, "<Prior>")
    assert ui.ps.sel == 2
    ui.key(ui.ctx.cv, "<Control-Shift-Tab>")
    assert ui.ps.sel == 1
    assert ui.st["flash_until"] > time.monotonic()  # a selection change flashes the panel on the projector
    ui.close()


@scenario
def file_and_panel_keys_new_duplicate_delete_save():
    ui = UI(n=1)
    ui.key(ui.ctx.cv, "<Control-n>")
    assert len(ui.ps.panels) == 2
    ui.key(ui.ctx.cv, "<Control-d>")
    assert len(ui.ps.panels) == 3
    ui.key(ui.ctx.cv, "<Delete>")
    assert len(ui.ps.panels) == 2
    ui.st["undo"]()
    assert len(ui.ps.panels) == 3
    ui.st["redo"]()
    ui.key(ui.ctx.cv, "<Delete>")
    assert len(ui.ps.panels) == 1
    ui.key(ui.ctx.cv, "<Delete>")  # the last one is refused
    assert len(ui.ps.panels) == 1 and "마지막" in ui.ctx.v["status"].get()
    ui.key(ui.ctx.cv, "<Control-s>")
    assert os.path.exists(ui.args.file)
    import tkinter.filedialog as fd
    real = fd.asksaveasfilename
    other = os.path.join(ui.tmp, "other.json")
    fd.asksaveasfilename = lambda **kw: other
    try:
        ui.key(ui.ctx.cv, "<Control-Shift-S>")
    finally:
        fd.asksaveasfilename = real
    assert os.path.exists(other) and ui.args.file == other
    ui.close()


@scenario
def toggle_keys_play_blackout_outline_flash_hide_corner_overlay_order():
    ui = UI()
    st, cv = ui.st, ui.ctx.cv
    ui.key(cv, "<p>")
    assert st["paused_all"] is True
    ui.key(cv, "<p>")
    assert st["paused_all"] is False
    ui.key(cv, "<b>")
    assert st["blackout"] is True
    ui.key(cv, "<b>")
    assert st["blackout"] is False
    ui.key(cv, "<l>")
    assert st["outline"] is True
    ui.key(cv, "<i>")
    assert st["flash_until"] > time.monotonic()
    ui.key(cv, "<g>")
    assert st["overlay"] is False
    ui.key(cv, "<c>")
    assert ui.p.grid.corner_only
    ui.key(cv, "<c>")
    assert not ui.p.grid.corner_only
    ui.key(cv, "<h>")
    assert not ui.p.visible
    ui.key(cv, "<h>")
    assert ui.p.visible
    ui.ps.select(0)
    names = [p.name for p in ui.ps.panels]
    ui.key(cv, "<bracketright>")
    assert [p.name for p in ui.ps.panels][1] == names[0] and ui.ps.sel == 1
    ui.key(cv, "<bracketleft>")
    assert [p.name for p in ui.ps.panels] == names and ui.ps.sel == 0
    with fake_media():
        ui.ctx.st["open"](os.path.join(ui.tmp, "m.mp4"))
        playing = ui.p.vsrc.playing
        ui.key(cv, "<space>")
        assert ui.p.vsrc.playing != playing
        ui.key(cv, "<Home>")
    ui.close()


@scenario
def help_overlay_opens_on_f1_lists_every_keymap_entry_and_closes_on_any_key_or_click():
    ui = UI()
    ui.key(ui.ctx.cv, "<F1>")
    ov = ui.ctx.overlay
    assert ov is not None and ov.winfo_ismapped()
    ui.root.update()
    assert ov.winfo_width() == ui.root.winfo_width() and ov.winfo_height() == ui.root.winfo_height()
    texts = []

    def walk(w):
        for c in w.winfo_children():
            if "text" in c.keys():
                texts.append(str(c.cget("text")))
            walk(c)
    walk(ov)
    blob = "\n".join(texts)
    for k in ui_keys.KEYMAP:
        assert k.desc in texts and k.label in texts, k
    assert ui_keys.IME_NOTE in texts
    for s in ("① 투사면 추가", "② 화면 위 '모서리 4점'을 켜고 문/벽에 맞춤", "③ 숫자키로 내용 선택, 7=영상"):
        assert s in blob, s
    ui.root.focus_get().event_generate("<Key-x>")  # any key (nothing else fires)
    ui.pump()
    assert ui.ctx.overlay is None and not ov.winfo_exists() and ui.root.focus_get() is ui.ctx.cv
    ui.st["help"]()
    ui.pump()
    assert ui.ctx.overlay is not None
    ui.ctx.overlay.event_generate("<Button-1>", x=5, y=5)
    ui.pump()
    assert ui.ctx.overlay is None
    ui.press("help")  # the toolbar button
    assert ui.ctx.overlay is not None
    ui.key(ui.ctx.overlay, "<Escape>")
    assert ui.ctx.overlay is None and not ui.st["quit"]
    ui.key(ui.ctx.cv, "<question>")
    assert ui.ctx.overlay is not None
    ui.key(ui.ctx.overlay, "<Key-h>")  # the closing key is swallowed
    assert ui.ctx.overlay is None and ui.p.visible
    ui.close()


@scenario
def first_run_opens_help_once_sets_the_flag_and_shows_the_hint_until_the_first_drag():
    import settings as cfg
    ui = UI(first_run=True)
    assert ui.ctx.overlay is not None, "help opens by itself on the first run"
    assert cfg.load_settings(ui.tmp)["first_run_done"] is True  # saved immediately
    assert ui.ctx.hint
    ui.key(ui.ctx.overlay, "<Key-x>")
    ui.st["dirty"] = True
    ui.pump()
    cv = ui.ctx.cv
    assert any("점을 끌어 벽에 맞추세요 · F1 도움말" in str(cv.itemcget(i, "text")) for i in cv.find_all() if cv.type(i) == "text")
    g, v = ui.p.grid, ui.ctx.view
    px, py = g.points[0, 0] * v.scale + (v.ox, v.oy)
    cv.event_generate("<ButtonPress-1>", x=int(px), y=int(py))
    cv.event_generate("<B1-Motion>", x=int(px) + 9, y=int(py) + 9, state=0x100)
    cv.event_generate("<ButtonRelease-1>", x=int(px) + 9, y=int(py) + 9)
    ui.st["dirty"] = True
    ui.pump()
    assert not ui.ctx.hint
    assert not any("F1 도움말" in str(cv.itemcget(i, "text")) for i in cv.find_all() if cv.type(i) == "text")
    ui.st["shutdown"]()
    ui.root.destroy()
    ui2 = UI(home=ui.tmp)  # next start: no overlay, no hint
    assert ui2.ctx.overlay is None and not ui2.ctx.hint
    ui2.close()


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
        finally:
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
