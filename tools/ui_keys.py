"""Input layer of the grid_map control panel (docs/ui-design-v2.md section 3): KEYMAP (data shared by the key binder, the F1
overlay and README_grid_map.md), the keyboard actions, the canvas mouse, context menus and the help overlay.
tkinter is imported lazily so KEYMAP can be read without a display.  `python -B tools/ui_keys.py` prints the README key table.

ctx (built by panel_ui.make_panel) provides: root, ps, st, v, view, cv, commit, touch, say, choose, sync, refresh, and the
panel_ui actions named below.  ctx.actions maps KEYMAP handler names to callables(event); the binder looks them up at call
time, so a test can replace one.
"""
import re
import sys
import time
from typing import NamedTuple

import geom
import panels as pn

# Tk event state bits. Alt is 0x20000 on Windows, where Mod1 (0x8) is NumLock; on X11 Mod1 is Alt. Shift 1 and Control 4 are
# the same everywhere; CapsLock (2) and NumLock (X11 0x10) never overlap a mask tested here.
ALT = 0x20000 if sys.platform == "win32" else 0x8
CTRL = 4
HINT = "점을 끌어 벽에 맞추세요 · F1 도움말"
IME_NOTE = "글자 단축키는 영문 입력 상태(한/영 키)에서 동작합니다. 숫자·화살표·Ctrl 조합은 상관없습니다"
QUICK = ("① 투사면 추가", "② 화면 위 '모서리 4점'을 켜고 문/벽에 맞춤", "③ 숫자키로 내용 선택, 7=영상")


class Key(NamedTuple):
    seqs: tuple  # Tk sequences that trigger it
    label: str  # as shown to the user
    desc: str  # Korean description
    handler: str  # name in ctx.actions
    always: bool = False  # also fires while a text field has focus


KEYMAP = [
    Key(("<Control-z>", "<Control-Z>"), "Ctrl+Z", "되돌리기", "undo"),  # <Control-Z> alone = CapsLock on
    Key(("<Control-y>", "<Control-Y>", "<Control-Shift-z>", "<Control-Shift-Z>"), "Ctrl+Y / Ctrl+Shift+Z", "다시 실행", "redo"),
    Key(("<Control-v>", "<Control-V>"), "Ctrl+V", "복사한 영상 링크 받아서 틀기", "paste_url"),
    Key(("<Control-s>", "<Control-S>"), "Ctrl+S", "저장 (이전 파일은 백업)", "save"),
    Key(("<Control-Shift-s>", "<Control-Shift-S>"), "Ctrl+Shift+S", "다른 이름으로 저장", "save_as"),
    Key(("<Control-o>",), "Ctrl+O", "투사면 파일 열기", "open"),
    Key(("<Control-q>",), "Ctrl+Q", "종료 (자동 저장됨)", "quit", always=True),
    Key(("<Control-n>",), "Ctrl+N", "새 투사면", "new_panel"),
    Key(("<Control-d>",), "Ctrl+D", "투사면 복제", "duplicate"),
    Key(("<Delete>",), "Delete", "투사면 삭제 (되돌리기 가능, 마지막 하나는 안 됨)", "delete_panel"),
    Key(("<Control-Tab>", "<Next>"), "Ctrl+Tab / PgDn", "다음 투사면", "next_panel"),
    Key(("<Control-Shift-Tab>", "<Control-ISO_Left_Tab>", "<Prior>"), "Ctrl+Shift+Tab / PgUp", "이전 투사면", "prev_panel"),
    Key(("<bracketleft>",), "[", "투사면을 뒤로 (목록에서 위로)", "panel_down"),
    Key(("<bracketright>",), "]", "투사면을 앞으로 (위에 겹침, 목록에서 아래로)", "panel_up"),
    Key(("<h>",), "H", "투사면 보이기/숨기기", "hide"),
    Key(("<F2>",), "F2", "이름 바꾸기 (목록 줄을 더블클릭해도 됨)", "rename"),
    Key(("<Left>", "<Right>", "<Up>", "<Down>"), "← → ↑ ↓", "선택한 점 이동 (Shift 10px, Ctrl 0.25px, Alt 50px)", "arrow"),
    Key(("<Tab>",), "Tab", "다음 점", "next_point"),
    Key(("<Shift-Tab>", "<ISO_Left_Tab>"), "Shift+Tab", "이전 점", "prev_point"),
    Key(("<Control-a>",), "Ctrl+A", "점 전체 선택 (방향키로 투사면 통째로 이동)", "select_all"),
    Key(("<Escape>",), "Esc", "창/메뉴 닫기, 없으면 여러 점 선택 해제 (종료하지 않음)", "escape"),
    Key(("<c>",), "C", "모서리 4점 / 모든 점 바꾸기", "corner"),
    Key(tuple(f"<Key-{n}>" for n in range(1, 8)) + tuple(f"<KP_{n}>" for n in range(1, 8)), "1 - 7", "내용: 1 격자, 2 흰색, 3 컬러바, 4 물결, 5 무너짐, 6 체커, 7 영상", "set_mode"),
    Key(("<space>",), "Space", "영상 재생/일시정지", "play"),
    Key(("<Home>",), "Home", "영상 처음부터", "restart"),
    Key(("<p>",), "P", "전체 재생/일시정지", "pause_all"),
    Key(("<b>",), "B", "블랙아웃 (프로젝터 전체를 검게)", "blackout"),
    Key(("<g>",), "G", "프로젝터의 점/선 표시", "overlay"),
    Key(("<l>",), "L", "정렬 모드 (모든 외곽선)", "outline"),
    Key(("<i>",), "I", "선택한 투사면 깜빡여 위치 확인", "flash"),
    Key(("<Control-Key-0>",), "Ctrl+0", "화면 맞춤 (확대 해제)", "fit"),
    Key(("<F1>", "<question>"), "F1 / ?", "도움말", "help"),
]
_PLAIN = re.compile(r"<(Key-)?[A-Za-z0-9]>|<KP_[0-9]>|<(space|bracketleft|bracketright|question)>")  # Ctrl/Alt combos must not trigger these


def keymap_markdown():
    """The README key table, generated from KEYMAP (a test keeps README_grid_map.md equal to it)."""
    rows = ["| 키 | 동작 |", "|---|---|"] + [f"| `{k.label}` | {k.desc} |" for k in KEYMAP]
    return "\n".join(rows)


# ---- keyboard ----

DRAG_KEYS = {"quit", "save", "blackout", "overlay", "outline", "flash", "pause_all", "play", "restart"}


def typing(e):
    import tkinter as tk
    from tkinter import ttk
    return isinstance(e.widget, (tk.Entry, ttk.Entry, tk.Spinbox, tk.Text, tk.Listbox, ttk.Treeview, ttk.Scale))


def text_input(e):
    import tkinter as tk
    from tkinter import ttk
    return isinstance(e.widget, (tk.Entry, ttk.Entry, tk.Spinbox, tk.Text)) and str(e.widget.cget("state")) != "readonly"


def dispatch(ctx, k, seq, e):
    import tkinter as tk
    # Ctrl+V means paste only where text can go; the list and sliders have no use for it
    busy = text_input(e) if k.handler == "paste_url" else typing(e)
    if str(e.widget).endswith(".rename_inline") and k.handler in ("undo", "redo", "open"):
        ctx.cancel_rename()  # these change the model under the box: drop the edit, then act
    elif isinstance(e.widget, tk.Menu) or (busy and not k.always):
        return None
    if _PLAIN.fullmatch(seq) and e.state & (CTRL | ALT):
        return None
    if ctx.dragging() and k.handler not in DRAG_KEYS:
        return "break"  # nothing else may edit the model or the selection under a drag
    ctx.actions[k.handler](e)
    return "break"


def bind_keys(ctx):
    import tkinter as tk
    for k in KEYMAP:
        # CapsLock: Tk then reports the upper-case keysym, so bind <h> and <Control-n> in both cases (Shift variants win by specificity)
        for seq in dict.fromkeys(k.seqs + tuple(s[:-2] + s[-2].upper() + ">" for s in k.seqs if re.fullmatch(r"<(Control-)?[a-z]>", s))):
            try:
                ctx.root.bind(seq, lambda e, k=k, s=seq: dispatch(ctx, k, s, e))
            except tk.TclError:  # e.g. ISO_Left_Tab does not exist on Windows
                pass


def make_actions(ctx):
    ps, st, v = ctx.ps, ctx.st, ctx.v
    grid = lambda: ps.selected.grid  # noqa: E731

    def arrow(e):
        d = e.keysym.lower()
        step = 50 if e.state & ALT else 10 if e.state & 1 else 0.25 if e.state & CTRL else float(v["step"].get())
        dx, dy = geom.nudge_delta(d, step)
        g = grid()
        ctx.edit("점 이동", lambda: g.move_selected(dx, dy) if len(g.selset) > 1 else g.nudge(dx, dy), key=f"nudge:{d}")
        st["cross_until"] = time.monotonic() + 1.5

    def step_point(d):
        grid().select_step(d)
        ctx.refresh()

    def select_all(e):
        grid().select_all()
        ctx.refresh()

    def escape(e):
        if ctx.overlay is not None:
            ctx.close_help()
        else:
            g = grid()
            g.sel = g.sel  # keeps the primary point only
            ctx.refresh()

    def set_mode(e):
        n, p = int(e.keysym[-1]), ps.selected  # "3" or "KP_3"
        if n == 7 and p.clip is None:
            ctx.choose_file()
        else:  # also the current one: picking it ends a waiting wallpaper (no undo step if unchanged)
            v["mode"].set(n)
            ctx.pick_mode()

    def toggle(var, fn):
        v[var].set(not v[var].get())
        fn()

    def corner(e):
        v["corner"].set(not grid().corner_only)
        ctx.toggle_corner()

    def quit_(e):
        st["quit"] = True

    a = {"undo": lambda e: st["undo"](), "redo": lambda e: st["redo"](), "save": lambda e: ctx.save(), "save_as": lambda e: ctx.save_as(),
         "open": lambda e: ctx.open_file(), "quit": quit_, "new_panel": lambda e: ctx.add_panel(), "duplicate": lambda e: ctx.dup_panel(),
         "delete_panel": lambda e: ctx.del_panel(), "next_panel": lambda e: ctx.choose((ps.sel + 1) % len(ps.panels)),
         "prev_panel": lambda e: ctx.choose((ps.sel - 1) % len(ps.panels)), "panel_down": lambda e: ctx.move_panel(-1),
         "panel_up": lambda e: ctx.move_panel(1), "hide": lambda e: ctx.set_visible(None, not ps.selected.visible),
         "rename": lambda e: ctx.rename_inline(), "arrow": arrow, "next_point": lambda e: step_point(1),
         "prev_point": lambda e: step_point(-1), "select_all": select_all, "escape": escape,
         "corner": corner, "paste_url": lambda e: ctx.paste_url(),
         "set_mode": set_mode, "play": lambda e: ctx.toggle_play(), "restart": lambda e: ctx.restart(),
         "pause_all": lambda e: ctx.set_paused(not st["paused_all"]), "blackout": lambda e: ctx.toggle_blackout(),
         "overlay": lambda e: toggle("overlay", ctx.flags), "outline": lambda e: ctx.toggle_outline(), "flash": lambda e: ctx.flash(),
         "fit": lambda e: ctx.fit_view(), "help": lambda e: st["help"]()}
    return a


# ---- canvas mouse ----

def disable_ime(cv):
    """Windows: with the IME in 한 mode letters reach Tk as IME input, so shortcuts like H or B never fire. Detaching the
    canvas from its IME context fixes that (entry fields keep theirs). Best effort: never raises, does nothing elsewhere."""
    if sys.platform != "win32":
        return

    def go():
        try:
            import ctypes
            ctypes.windll.imm32.ImmAssociateContext(cv.winfo_id(), None)
        except Exception:  # noqa: BLE001 - no IME, no windll, a destroyed window: the shortcuts just need English input then
            pass
    cv.after_idle(go)


def bind_mouse(ctx):
    import tkinter as tk
    ps, st, view, cv, v = ctx.ps, ctx.st, ctx.view, ctx.cv, ctx.v
    m = {}  # the gesture in progress

    def pick_point(g, sx, sy):
        return geom.pick(g.points, sx, sy, geom.PANEL_PICK / view.scale, allowed=g.selectable())

    def finish():
        """The gesture's one undo step, pushed only if the model really differs from where it started: a click, a drag
        against the screen edge or one that returns leaves the history (and redo) alone."""
        snap = m.pop("snap", None)
        if snap is not None and ps.snapshot() != snap:
            ctx.commit("점 이동" if m["kind"] == "drag" else "투사면 이동", snap=snap)

    def press(e):
        cv.focus_set()
        finish()  # a release that never arrived
        m.clear()
        sx, sy = view.to_screen(e.x, e.y)
        g = ps.selected.grid
        st["dirty"] = True
        if e.state & ALT:  # Alt+drag: the whole panel under the cursor
            j = ps.hit(sx, sy)
            if j is None:
                return
            if j != ps.sel:
                ctx.choose(j)
            g = ps.selected.grid
            m.update(kind="panel", g=g, start=(sx, sy), pts=g.points.copy(), snap=ps.snapshot())
            return
        i = pick_point(g, sx, sy)
        if i is not None and e.state & 1:  # Shift+click: add to / remove from the selection
            g.toggle(i)
            m.update(kind="toggle", g=g)
        elif i is not None:
            member = i in g.selset and len(g.selset) > 1  # dragging a member moves the whole group
            if not member:
                g.select_only(i)
            m.update(kind="drag", g=g, snap=ps.snapshot(), pts=g.points.copy(), last=(e.x, e.y), virt=[0.0, 0.0], moved=False, pick=i, member=member)
        else:
            j = ps.hit(sx, sy)
            m.update(kind="box", g=g, c0=(e.x, e.y), shift=bool(e.state & 1), active=False, other=j if j not in (None, ps.sel) else None)

    def cancel():
        """Undo/redo or a panel switch during a gesture: drop it, it holds points of a model that is gone."""
        m.clear()
        ctx.box = None
        st["dirty"] = True
    ctx.cancel_gesture, ctx.dragging = cancel, lambda: "snap" in m
    ctx.gesturing = lambda: bool(m)

    def motion(e):
        k, g = m.get("kind"), ps.selected.grid
        if k and m["g"] is not g:
            return cancel()
        if k == "drag":
            f = 0.25 if e.state & CTRL else 1.0  # Ctrl = quarter speed
            m["virt"][0] += (e.x - m["last"][0]) / view.scale * f
            m["virt"][1] += (e.y - m["last"][1]) / view.scale * f
            m["last"], m["moved"] = (e.x, e.y), True
            g.points = m["pts"]
            g.move_selected(*(round(d, 6) for d in m["virt"]))  # there and back is exactly zero
        elif k == "panel":
            sx, sy = view.to_screen(e.x, e.y)
            g.points = geom.move_points(m["pts"], range(g.rows * g.cols), sx - m["start"][0], sy - m["start"][1], g.w, g.h)
        elif k == "box":
            if not m["active"] and max(abs(e.x - m["c0"][0]), abs(e.y - m["c0"][1])) > 4:
                m["active"] = True
            if m["active"]:
                ctx.box = (*m["c0"], e.x, e.y)
                st["dirty"] = True
            return
        else:
            return
        ctx.hint = False
        st["cross_until"] = time.monotonic() + 1.5
        ctx.touch()

    def release(e):
        k, g = m.get("kind"), ps.selected.grid
        if k and m["g"] is not g:
            return cancel()
        finish()
        if k == "drag" and not m["moved"] and m["member"]:
            g.select_only(m["pick"])  # a plain click on a group member selects just that point
        elif k == "box" and m["active"]:
            (ax, ay), (bx, by) = view.to_screen(*m["c0"]), view.to_screen(e.x, e.y)
            g.add_rect((ax, ay, bx, by), replace=not m["shift"])
        elif k == "box" and m["other"] is not None:
            ctx.choose(m["other"])  # click inside another panel: select it (and flash it)
        ctx.box = None
        m.clear()
        st["dirty"] = True

    def double(e):
        press(e)
        if m.get("kind") == "box" and ps.hit(*view.to_screen(e.x, e.y)) is None:
            ctx.fit_view()

    def wheel(e):
        if e.type == tk.EventType.MouseWheel and e.delta:  # Windows/macOS: 120 per notch, smaller steps on smooth wheels/touchpads
            n = min(max(e.delta / 120, -3), 3)
        else:  # Linux Button-4/5: one notch each
            n = 1 if e.num == 4 else -1
        view.zoom_at(e.x, e.y, 1.25 ** n)
        st["dirty"] = True

    pan = {}

    def pan_start(e):
        pan["last"] = (e.x, e.y)

    def pan_move(e):
        if "last" in pan:
            view.pan(e.x - pan["last"][0], e.y - pan["last"][1])
            pan["last"] = (e.x, e.y)
            st["dirty"] = True

    def context(e):
        cv.focus_set()
        sx, sy = view.to_screen(e.x, e.y)
        i = pick_point(ps.selected.grid, sx, sy)
        j = ps.hit(sx, sy)
        popup(point_menu(ctx, i) if i is not None else panel_menu(ctx, j, canvas=True) if j is not None else canvas_menu(ctx, sx, sy), e)

    disable_ime(cv)
    for seq, fn in (("<ButtonPress-1>", press), ("<B1-Motion>", motion), ("<ButtonRelease-1>", release), ("<Double-Button-1>", double),
                    ("<MouseWheel>", wheel), ("<Button-4>", wheel), ("<Button-5>", wheel), ("<ButtonPress-2>", pan_start),
                    ("<B2-Motion>", pan_move), ("<ButtonPress-3>", context)):
        cv.bind(seq, fn)


# ---- context menus ----

def popup(menu, e):
    menu.bind("<Unmap>", lambda ev: menu.after(300, menu.destroy))  # one menu per right-click: do not pile them up
    try:
        menu.tk_popup(e.x_root, e.y_root)
    finally:
        menu.grab_release()


def _menu(ctx, items):
    """items: (label, command[, enabled]) or None for a separator."""
    import tkinter as tk
    m = tk.Menu(ctx.root, tearoff=0)
    for it in items:
        if it is None:
            m.add_separator()
        else:
            m.add_command(label=it[0], command=it[1], state="normal" if len(it) < 3 or it[2] else "disabled")
    return m


def panel_menu(ctx, i, gid=None, canvas=False):
    """Menu for panel i (a list row or a panel on the canvas): every entry selects the panel first.
    gid: opened on that group's header row, so to-front/to-back move the whole group."""
    ps = ctx.ps

    def on(fn):
        def run():
            if ps.sel != i:
                ctx.choose(i)
            fn()
        return run

    def to_end(top):
        d = 1 if top else -1
        step = (lambda: ps.move(d)) if gid is None else (lambda: ps.move_group(gid, d))
        snap, start = ps.snapshot(), ps.sel if gid is None else ps.panels.index(ps.members(gid)[0])
        at = start
        while (new := step()) != at:  # stops at the end of the list, or of its group
            at = new
        if gid is not None:
            ctx.head = gid  # the header stays selected, so the list's up/down keep moving the group
            ctx.refresh()  # also when nothing moved: the highlight must show it
        if at != start:
            ctx.commit("순서 변경", snap=snap)

    def copy_look():
        ctx.look_clip = ps.selected.look.to_dict()
        ctx.say("보정 값을 복사함")

    def paste_look():
        def change():
            ps.selected.look = pn.Look.from_dict(ctx.look_clip)
            ps.share(ps.selected)
        ctx.edit("보정 붙여넣기", change)
        ctx.sync()

    items = [("이름 바꾸기", on(ctx.rename_inline)), ("복제", on(ctx.dup_panel)), ("삭제", on(ctx.del_panel)),
             ("보이기/숨기기", on(lambda: ctx.set_visible(None, not ps.selected.visible))), ("깜빡여 찾기", on(ctx.flash)), None,
             ("맨 앞으로", on(lambda: to_end(True))), ("맨 뒤로", on(lambda: to_end(False))), None,
             ("미디어 파일…", on(ctx.choose_file)), ("보정 복사", on(copy_look)),
             ("보정 붙여넣기", on(paste_look), ctx.look_clip is not None), ("격자 초기화", on(ctx.reset)), None,
             ("묶기", ctx.group_panels),  # not on(): that would drop the list's multi-selection
             ("묶음 풀기", on(ctx.ungroup), ps.panels[i].group is not None)]
    if canvas and ctx.rows_selected() < 2:  # the canvas shows no selection to group
        items = [it for it in items if not it or it[0] != "묶기"]
    return _menu(ctx, items)


def point_menu(ctx, i):
    ps = ctx.ps
    g = lambda: ps.selected.grid  # noqa: E731
    r, c = divmod(i, g().cols)

    def pick(fn):
        def run():
            fn()
            ctx.refresh()
        return run

    def edit_xy():
        g().select_only(i)
        ctx.show_xy()
        ctx.tabs.select(0)  # 맞추기
        ctx.sections["pos"].set_open(True)
        ctx.refresh()
        e = ctx.byname["x"]
        e.focus_set()
        e.select_range(0, "end")

    return _menu(ctx, [("이 점만 선택", pick(lambda: g().select_only(i))), ("행 전체 선택", pick(lambda: g().select_row(r))),
                       ("열 전체 선택", pick(lambda: g().select_col(c))), ("좌표 입력…", edit_xy)])


def canvas_menu(ctx, sx, sy):
    ps = ctx.ps

    def add_here():
        n = len(ps.panels)
        ctx.add_panel()
        if len(ps.panels) > n:  # centre the new grid on the click (clamped, rigid)
            g = ps.selected.grid
            (x0, y0), (x1, y1) = g.points.reshape(-1, 2).min(axis=0), g.points.reshape(-1, 2).max(axis=0)
            g.points = geom.move_points(g.points, range(g.rows * g.cols), sx - (x0 + x1) / 2, sy - (y0 + y1) / 2, g.w, g.h)
            ctx.touch()

    return _menu(ctx, [("여기에 투사면 추가", add_here), ("화면 맞춤", ctx.fit_view), ("정렬 모드 토글", ctx.toggle_outline)])


# ---- help overlay ----

def show_help(ctx):
    """Dark frame over the whole window: quick start + two-column KEYMAP table. Any key or click closes it."""
    import tkinter as tk
    from ui_theme import F, PAL
    if ctx.overlay is not None:
        return
    fr = tk.Frame(ctx.root, bg=PAL["bg"], takefocus=1, name="help_overlay")
    fr.place(x=0, y=0, relwidth=1, relheight=1)
    tk.Label(fr, text="도움말  (아무 키나 클릭하면 닫힘)", bg=PAL["bg"], fg=PAL["accent"], font=F["title"]).pack(pady=(24, 8))
    for s in QUICK:
        tk.Label(fr, text=s, bg=PAL["bg"], fg=PAL["text"], font=F["title"]).pack(anchor="w", padx=80)
    tk.Label(fr, text=IME_NOTE, bg=PAL["bg"], fg=PAL["warn"], font=F["small"]).pack(anchor="w", padx=80, pady=(8, 0))
    tab = tk.Frame(fr, bg=PAL["bg"])
    tab.pack(pady=16, padx=40)
    half = (len(KEYMAP) + 1) // 2
    for n, k in enumerate(KEYMAP):
        col, row = divmod(n, half)
        tk.Label(tab, text=k.label, bg=PAL["bg"], fg=PAL["sel_pt"], font=F["mono"], anchor="e").grid(row=row, column=col * 2, sticky="e", padx=(16, 6))
        tk.Label(tab, text=k.desc, bg=PAL["bg"], fg=PAL["text"], font=F["small"], anchor="w").grid(row=row, column=col * 2 + 1, sticky="w")
    ctx.overlay = fr

    def bind(w):
        w.bind("<Key>", lambda e: ctx.close_help() or "break")
        w.bind("<Button>", lambda e: ctx.close_help() or "break")
        for c in w.winfo_children():
            bind(c)
    bind(fr)
    fr.focus_force()


def close_help(ctx):
    if ctx.overlay is not None:
        ctx.overlay.destroy()
        ctx.overlay = None
        ctx.cv.focus_set()


if __name__ == "__main__":
    print(keymap_markdown())
