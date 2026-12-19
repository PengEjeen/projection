"""tkinter control panel for grid_map (primary monitor), v2 shell: toolbar, panel list, miniature canvas, inspector
(ui_inspector.py), status bar, autosave/undo wiring. make_panel builds it for a PanelSet and returns (root, redraw).
Theme and glyphs live in ui_theme.py (imported lazily: this module stays tkinter-free until make_panel runs).

API for the next package (also stored in the render state dict `st`):
  commit(label, key=None, snap=None)  call right BEFORE changing the model (or pass the pre-edit `snap`): pushes one undo
                                      step (same `key` within 0.8 s = one step), marks autosave + redraw dirty.
  touch(p=None)                       mark dirty after an edit that already has its undo step (e.g. each drag motion).
  st['undo'] / st['redo']             one step back/forward; st['restore'](snap) applies any snapshot.
  st['tick'](now)                     once per frame: autosave when due, fps/status fields.
  st['shutdown']()                    final autosave + settings (geometry, sections, recent, last dirs).
  st['attach_pending']()              attach media of panels with needs_attach (after restore); returns a warning text.
  st['help']                          callable behind the ? button / F1: opens the help overlay (ui_keys.py).
Keyboard map, canvas mouse, context menus and the help overlay live in ui_keys.py (KEYMAP is the single key table).
"""
import os
import threading
import time
from datetime import datetime
from types import SimpleNamespace

import capture
import online
import panels as pn
import settings as cfg
import ui_keys
import we_browser
from geom import SUBDIV, View, boundary_indices, eval_patch, nudge_delta, parse_coord, parse_num
from media import FILETYPES, VIDEO_DIR, WINDOW_PREFIX, VideoError, VideoSource, is_window, load_media, video_budget
from render_gl import release_panel
from undo import UndoStack

DEFAULT_STATE = {"overlay": True, "black": True, "dirty": True, "quit": False, "blackout": False, "fade": 1.0,
                 "outline": False, "flash_until": 0.0, "cross_until": 0.0, "paused_all": False, "line_px": 1}
OUT_LABELS = dict(zip(pn.OUT_XFORMS, ("기본", "좌우반전", "상하반전", "180°")))
TIPS = {  # widget name -> "설명 (단축키)"
    **{f"scroll_{k}": "스크롤 (마우스 휠)" for k in ("fit", "media", "look")}, "undo": "되돌리기 (Ctrl+Z)", "redo": "다시 실행 (Ctrl+Y)", "scene": "장면 전환 (나중에 지원)",
    "open": "투사면 파일 열기 (Ctrl+O)", "save": "저장 (Ctrl+S)", "recent": "최근 미디어 파일",
    "play_all": "모든 영상과 효과 재생 (P)", "pause_all": "모든 영상과 효과 일시정지 (P)",
    "outline": "정렬 모드: 모든 투사면을 흰 외곽선으로 표시 (L)",
    "flash": "선택한 투사면을 프로젝터에서 깜빡여 위치 확인 (I)", "master": "프로젝터 전체 밝기",
    "out_xform": "출력 좌우/상하 반전 (천장·후면 설치용)", "more": "밝기와 출력 변환",
    "blackout": "프로젝터 전체를 서서히 검게 (B)", "help": "도움말 (F1)",
    "list": "투사면 목록: 목록 아래쪽 투사면이 벽에서 위에 겹칩니다. 더블클릭=이름 바꾸기, 오른쪽 클릭=메뉴", "list_head": "목록 아래쪽 투사면이 벽에서 위에 겹칩니다",
    "fit_view": "화면에 맞춤 (Ctrl+0)", "show_nums": "점 번호를 캔버스에 표시", "all_outlines": "모든 투사면의 외곽 표시 (끄면 선택한 것만)", "add": "투사면 추가 (Ctrl+N)", "duplicate": "선택한 투사면 복제 (Ctrl+D)",
    "delete": "선택한 투사면 삭제, 되돌리기 가능 (Delete)", "up": "뒤로 (목록에서 위로) ([)", "down": "앞으로 (위에 겹침, 목록에서 아래로) (])",
    "url": "유튜브 링크를 붙여넣고 Enter (캔버스에서 Ctrl+V도 됨)", "fetch": "링크의 영상을 받아 선택한 투사면(묶음)에 틀기",
    "cancel_fetch": "받는 중인 영상 취소",
    "group": "고른 투사면들이 영상 하나를 함께 씁니다", "gm_span": "한 영상을 묶인 면 전체에 걸쳐 나눠 보여줌",
    "gm_clone": "묶인 면마다 같은 영상 전체를 보여줌", "ungroup": "묶음을 풀어 따로따로 쓰기",
    "rename": "투사면 이름 (F2)", "rename_btn": "이름 변경 (Enter)", "visible": "프로젝터에 보이기/숨기기 (H)",
    "sec_pos": "위치 섹션 접기/펼치기", "sec_content": "내용 섹션 접기/펼치기", "sec_look": "보정 섹션 접기/펼치기",
    "sec_edge": "가장자리 섹션 접기/펼치기", "sec_play": "재생 섹션 접기/펼치기",
    "x": "선택한 점의 X 좌표, Enter로 적용", "y": "선택한 점의 Y 좌표, Enter로 적용",
    "pts_corner": "네 모서리 점만 조절, 안쪽 점은 자동 계산 (C)", "pts_all": "모든 점을 따로 조절 (C)", "reset": "격자를 처음 위치로 되돌림", "overlay": "프로젝터에 점과 선 표시 (G)",
    "black": "격자 바깥 회색 테두리 없이 검은 배경", "file": "영상/그림 파일 선택 (7)", "recent_media": "최근에 쓴 미디어 파일",
    "window_pick": "열려 있는 창의 화면을 실시간으로 틀기", "we_pick": "설치된 Wallpaper Engine 월페이퍼 틀기",
    "tint": "색조 선택", "tint_sw": "현재 색조, 더블클릭하면 흰색", "flip_h": "좌우 뒤집기", "flip_v": "상하 뒤집기",
    "play": "재생/일시정지 (Space)", "restart": "처음부터 (Home)", "loop": "끝나면 반복", "start": "시작 위치(초), Enter로 적용",
    **{f"nudge_{d}": f"선택한 점을 한 단위 이동 ({k})" for d, k in (("up", "↑"), ("down", "↓"), ("left", "←"), ("right", "→"))},
    **{f"step{i}": f"이동 단위 {s}px" for i, s in enumerate(("0.25", "1", "5", "20"))},
    **{f"line{i}": f"선 굵기 {s}px" for i, s in enumerate((1, 2, 4))},
    **{f"mode{i + 1}": f"내용: {n} ({i + 1})" for i, n in enumerate(("정렬 격자", "흰색", "컬러바", "물결", "무너짐", "체커", "미디어"))},
    **{f"rot{i}": f"{a}도 회전" for i, a in enumerate((0, 90, 180, 270))},
    **{f"fit{i}": n for i, n in enumerate(("미디어를 패널에 꽉 채움(늘림)", "미디어 전체가 보이게 맞춤", "빈틈 없이 채우고 넘치는 부분은 자름"))},
}
for _k, _n in (("brightness", "밝기"), ("contrast", "대비"), ("gamma", "감마"), ("opacity", "불투명도"), ("feather", "가장자리 부드럽게"),
               ("inset_l", "왼쪽 안쪽 여백"), ("inset_t", "위쪽 안쪽 여백"), ("inset_r", "오른쪽 안쪽 여백"),
               ("inset_b", "아래쪽 안쪽 여백"), ("speed", "재생 속도")):
    TIPS.update({f"s_{_k}": _n, f"sp_{_k}": f"{_n} 값 입력", f"l_{_k}": f"{_n}: 더블클릭하면 기본값"})


GROUP_MODE_KO = dict(zip(pn.GROUP_MODES, ("이어지기", "복제")))
GROUP_HOW = "여러 개 고르기: 목록에서 Ctrl+클릭(하나씩) 또는 Shift+클릭(연속)"
WE_KIND_KO = {"video": "영상", "scene": "장면", "web": "웹"}
WE_POLL_MS, WE_TIMEOUT = 200, 10.0  # a launched wallpaper's window: how often to look for it, and how long (s)
CORNER_HINT = "Ctrl+Z 되돌리기: 안쪽 점 다시 계산"  # Ctrl+Z first: the line wraps in a narrow window


def flow(frame, items, gap):
    """Place (widget, text) left to right, wrapping to new rows; a widget wider than the frame also wraps its own text."""
    def lay(e):
        x = y = row = 0
        for w, text in items:
            w.configure(text=text)
            if w.winfo_reqwidth() > e.width:
                w.configure(text=text.replace(" ", "\n"))
            if x and x + w.winfo_reqwidth() > e.width:
                x, y, row = 0, y + row + gap, 0
            w.place(x=x, y=y)
            x, row = x + w.winfo_reqwidth() + gap, max(row, w.winfo_reqheight())
        frame.configure(height=y + row)
    frame.bind("<Configure>", lay)


def clip_text(c):
    """Clip info line: name WxH fps frames, or 'image' for a still; a captured window describes itself."""
    if getattr(c, "live", False):
        return c.describe()
    return f"{c.name}  {c.w}x{c.h}  " + ("그림" if c.is_still else f"{c.fps:.0f}fps  {c.n}프레임")


def make_panel(ps, st, args, w, h):
    """Build the control window for PanelSet ps. Returns (root, redraw); call redraw() when st['dirty']."""
    import tkinter as tk
    from tkinter import colorchooser, filedialog, ttk

    import ui_inspector
    import ui_theme
    from ui_theme import G, GAP, GUTTER, NARROW_W, PAL, STATUS_H, TOOLBAR_H, scale

    for k, d in DEFAULT_STATE.items():
        st.setdefault(k, d)
    home = getattr(args, "home", None) or cfg.app_home()
    settings = cfg.load_settings(home)
    root = tk.Tk()
    ui_theme.apply(root)
    geom0 = settings["geometry"] or "1280x800+40+40"
    root.geometry(geom0)
    root.minsize(960, 600)  # physical px: at high scaling the narrow layout must still fit
    root.protocol("WM_DELETE_WINDOW", lambda: st.update(quit=True))
    stack, autosaver = UndoStack(), cfg.Autosaver()
    v = {n: tk.StringVar(root) for n in ("pt_info", "x", "y", "step", "line", "clip", "rotate", "fit", "play", "start", "status",
                                     "name", "auto", "fps", "mem", "sel", "warn", "master_txt", "zoom")}
    v.update(mode=tk.IntVar(root, 1), corner=tk.BooleanVar(root), visible=tk.BooleanVar(root, True), loop=tk.BooleanVar(root, True),
             flip_h=tk.BooleanVar(root), flip_v=tk.BooleanVar(root), gmode=tk.StringVar(root), gname=tk.StringVar(root), url=tk.StringVar(root), overlay=tk.BooleanVar(root, st["overlay"]),
             black=tk.BooleanVar(root, st["black"]), out=tk.StringVar(root), nums=tk.BooleanVar(root), all_outlines=tk.BooleanVar(root, True))
    v["step"].set("1")
    v["line"].set(str(st["line_px"]))
    v["auto"].set("자동저장 대기")
    ctx = SimpleNamespace(root=root, ps=ps, st=st, args=args, w=w, h=h, settings=settings, v=v, syncing=0, refreshers=[],
                          narrow0=int(geom0.split("x")[0]) / ui_theme.K[0] < NARROW_W, narrow=None, short=None, unsaved=False,
                          geom=geom0, rows=None, warns=set(), recents=[], frames=0, t_fps=time.monotonic(), tips={},
                          message="", said_at=0.0, head=None, tree_uid=None, row_uids=[], picks=[], download=None, target=None, canceller=None, waiting=None, launcher=None, cancel_rename=lambda: None, progress="", overlay=None, hint=not settings["first_run_done"], box=None, look_clip=None, renaming=None, byname={}, cancel_gesture=lambda: None, bar_key=None)

    def focus():
        try:
            return root.focus_get()
        except (KeyError, tk.TclError):  # a combobox popdown is focused
            return None
    ctx.focus = focus

    def quiet(fn, *a):
        return ui_inspector.quiet(ctx, fn, *a)

    # ---- model edit plumbing ----
    def touch(p=None):
        (p or ps.selected).dirty = True
        st["dirty"] = True
        autosaver.mark_dirty(time.monotonic())
        if not ctx.unsaved:
            ctx.unsaved = True
            set_title()

    def commit(label, key=None, snap=None):
        stack.push(ps.snapshot() if snap is None else snap, label, key)
        touch()

    def edit(label, change, key=None):
        """Run change(); push an undo step only if the model is really different afterwards."""
        snap = ps.snapshot()
        change()
        if ps.snapshot() != snap:
            commit(label, key=key, snap=snap)

    def refresh():
        """Selection or view changed (no edit): redraw, and rebuild every overlay (multi-select colours live there)."""
        for q in ps.panels:
            q.dirty = True
        st["dirty"] = True

    def set_title():
        root.title(f"grid_map — {os.path.basename(args.file)}{' ' + G['dirty'] if ctx.unsaved else ''}")

    def say(msg):
        """Show msg, cut in the middle to 4 lines: a long path must not squeeze out the canvas."""
        ctx.message, ctx.said_at = msg, time.monotonic()
        v["status"].set(msg)
        cap, keep = 4 * ui_theme.F["small"].metrics("linespace") + 6, len(msg) // 2
        while keep > 4 and status.winfo_reqheight() > cap:
            keep = keep * 4 // 5
            v["status"].set(f"{msg[:keep]}…{msg[-keep:]}")

    def warn(msg):
        if msg not in ctx.warns:
            ctx.warns.add(msg)
            say(msg)

    ctx.commit, ctx.edit, ctx.touch, ctx.say = commit, edit, touch, say

    def sync(with_name=True):
        """Show the selected panel's state in every widget."""
        p = ps.selected
        ctx.syncing += 1
        try:
            v["mode"].set(p.mode)  # the render loop may fall back after a decode error
            v["corner"].set(p.grid.corner_only)
            v["visible"].set(p.visible)
            missing = f"창: {p.video[len(WINDOW_PREFIX):]}" if p.video and is_window(p.video) else p.video
            v["clip"].set(clip_text(p.clip) if p.clip else f"(미디어 없음: {missing})" if p.video else "(미디어 없음)")
            v["overlay"].set(st["overlay"])
            v["black"].set(st["black"])
            v["line"].set(str(st["line_px"]))
            v["out"].set(OUT_LABELS[ps.glob["out_xform"]])
            master.set(ps.glob["master"])
            if with_name:
                v["name"].set(p.name)
            for fn in ctx.refreshers:
                fn()
        finally:
            ctx.syncing -= 1

    def choose(i):
        ctx.head = None  # a group header is selected only by clicking it
        changed = i != ps.sel
        ps.select(i)
        if changed and not st.get("no_flash"):
            flash()  # show which panel it is on the projector
        sync()
        refresh()

    # ---- media ----
    def attach(p, path):
        """Decode path for panel p (its whole group shares the result); raises VideoError and leaves the old media."""
        mates = ps.members(p.group) or [p]
        old = p.video if p.clip is not None else None
        for q in mates:  # free the old frames first: both must not be in memory at once
            q.detach()
        for q in mates:  # one holder again at once, so a failed load leaves them sharing
            q.join(p.media)
        try:
            clip = load_media(path, max_bytes=video_budget([q.clip for q in ps.panels]))
        except VideoError:
            if old:  # restore (playback restarts from the beginning)
                try:
                    attach(p, old)
                except VideoError:
                    for q in mates:
                        q.mode, q.lost = 1, True  # nothing to play any more; undo tries again
            raise
        p.clip, p.vsrc, p.vnew, p.shown = clip, VideoSource(clip.n, clip.fps, p.loop, speed=p.speed, start=p.start), True, -1
        p.vsrc.play(time.monotonic())
        for q in mates:
            q.lost = False

    def attach_pending():
        """Attach media of panels flagged needs_attach (restore/undo), clear the flag. Returns a warning text."""
        todo = [p for p in ps.panels if p.needs_attach]
        for p in todo:
            p.needs_attach = False
            p.detach()
        ps.join_groups()  # a detached member takes its group's media back, if a mate still has it
        bad, failed = [], set()
        for p in todo:
            if p.clip is not None or not p.video or p.group in failed:
                continue  # a group-mate already brought it (or could not)
            try:
                attach(p, p.video)
            except VideoError as e:
                bad.append(f"{p.name}: {e}")
                if p.group is not None:
                    failed.add(p.group)
        sync()
        return "  경고: " + " | ".join(bad) if bad else ""

    def load_videos():
        """(Re)open every panel's saved media; a missing file only warns. Returns the warning text."""
        for p in ps.panels:
            p.needs_attach = True
        return attach_pending()

    def remember_media(path):
        settings["last_dirs"]["media"] = os.path.dirname(path)
        settings["recent"] = cfg.push_recent(settings["recent"], path)
        for f in ctx.recents:
            f()

    def open_path(path, p=None):
        """Load path into panel p (default: the selected one) as one undo step. -> True when it plays.
        Without p it is the user's own choice for the selected panel, which ends a wallpaper still waiting for it."""
        if p is None:
            p = ps.selected
            cancel_wait(p)
        say("미디어 불러오는 중…")
        root.update_idletasks()
        snap, had = ps.snapshot(), p.clip is not None
        try:
            attach(p, path)  # on failure keep the previous mode and media
        except VideoError as e:
            if ps.snapshot() != snap or had and p.clip is None:  # the old media could not come back either
                commit("미디어 선택", snap=snap)
                sync()
            say(str(e))
            return
        p.video, p.mode = path if is_window(path) else os.path.abspath(path), 7
        ps.share(p)
        if not is_window(path):  # a window is not a file: no folder to remember, nothing for the recent list
            remember_media(p.video)
        if ps.snapshot() != snap:
            commit("미디어 선택", snap=snap)
        say("")
        sync()
        refresh()  # the media was reloaded
        return True

    # ---- link download ----
    def set_fetching(on):
        ctx.byname["fetch"].state(["disabled" if on else "!disabled"])
        ctx.byname["cancel_fetch"].state(["!disabled" if on else "disabled"])

    def fetch(_=None):
        if ctx.download is not None:
            say("이미 받는 중입니다. 취소하거나 끝날 때까지 기다리세요")
            return
        try:
            ctx.download = online.Download(v["url"].get(), os.path.join(home, "online"))
        except ValueError as e:
            say(str(e))
            return
        cancel_wait(ps.selected)
        ctx.target, ctx.canceller, ctx.progress = asker(), None, "링크 영상 받는 중…"
        set_fetching(True)
        say(ctx.progress)
        cv.focus_set()

    def paste_url():
        if ctx.download is None:
            try:
                v["url"].set(root.clipboard_get().strip())
            except tk.TclError:  # empty, or not text
                say("클립보드에 링크가 없습니다. 유튜브 링크를 복사한 뒤 Ctrl+V")
                return
        fetch()

    def cancel_fetch():
        if ctx.download is not None and ctx.canceller is None:
            say("취소하는 중…")
            ctx.canceller = threading.Thread(target=ctx.download.cancel, name="cancel_download")  # may take seconds
            ctx.canceller.start()

    def asker():
        return ps.selected.uid, ps.selected.group

    def target_panel(target):
        """The panel that gets a late result: the group it was asked for, else the asking panel if it is still
        alone. None rather than a group it joined later. (Group ids are never reused.)"""
        uid, gid = target
        p = next((q for q in ps.panels if q.uid == uid), None)
        if gid in ps.groups:
            return p if p is not None and p.group == gid else ps.members(gid)[0]
        return p if p is not None and p.group is None else None

    def poll_download(now):
        if ctx.canceller is not None and ctx.canceller.is_alive():
            return
        state, percent, path, msg = ctx.download.poll()
        if state == "running":
            text = "링크 영상 받는 중…" if percent is None else f"링크 영상 받는 중 {percent:.0f}%"
            # our own line updates at once; another message keeps the status for 3 s, then the progress returns
            if ctx.canceller is None and ctx.message != text and (ctx.message == ctx.progress or now - ctx.said_at >= 3):
                ctx.progress = text
                say(text)
            return
        if ctx.gesturing():  # the new video would land inside the drag's undo step: deliver after the release
            return
        cancelled = ctx.canceller is not None
        ctx.download = ctx.canceller = None
        set_fetching(False)
        if state != "done":
            say(msg)
            return
        if cancelled:  # it finished before the cancel reached it: 취소 still means do not play it
            say(f"다운로드를 취소했습니다. 이미 받은 파일: {path}")
            return
        if ctx.target is None:
            say(f"파일을 새로 불러와서 받은 영상은 넣지 않았습니다. 받은 파일: {path}")
            return
        p = target_panel(ctx.target)
        if p is None:
            say(f"받기를 시작한 투사면(묶음)이 삭제되었거나 다른 묶음이 되어 넣지 않았습니다. 받은 파일: {path}")
        elif open_path(path, p):
            say(f"{p.name}에 받은 영상을 넣었습니다")

    # ---- window capture and Wallpaper Engine ----
    def pick(title, rows, chosen):
        """A list dialog that leaves the render loop running (no grab, no wait_window); chosen(index) on 선택."""
        old = root.children.get("picker")
        if old is not None:
            old.destroy()
        top = tk.Toplevel(root, name="picker", bg=PAL["side"])
        top.title(title)
        top.transient(root)
        top.geometry(f"{scale(360)}x{scale(320)}+{root.winfo_rootx() + scale(80)}+{root.winfo_rooty() + scale(80)}")
        btns = ttk.Frame(top, style="Side.TFrame", name="btns", padding=GAP)
        btns.pack(side="bottom", fill="x")
        sb = ttk.Scrollbar(top, orient="vertical", style="Vertical.TScrollbar")
        sb.pack(side="right", fill="y")
        box = tk.Listbox(top, name="picker_list", font=ui_theme.F["title"], activestyle="none", highlightthickness=0, yscrollcommand=sb.set)
        box.pack(fill="both", expand=True)
        sb.configure(command=box.yview)
        box.insert("end", *rows)
        box.selection_set(0)
        box.activate(0)

        def ok(_=None):
            sel = box.curselection()
            if sel:
                top.destroy()
                chosen(sel[0])
        ttk.Button(btns, text="취소", style="Tool.TButton", command=top.destroy, name="picker_cancel").pack(side="right")
        ttk.Button(btns, text="선택", style="Tool.TButton", command=ok, name="picker_ok").pack(side="right", padx=GAP)
        box.bind("<Double-Button-1>", ok)
        top.bind("<Return>", ok)
        top.bind("<Escape>", lambda e: top.destroy())
        box.focus_set()

    def stop_waiting():
        if ctx.waiting is not None:
            root.after_cancel(ctx.waiting["after"])
            ctx.waiting = None

    def cancel_wait(p):
        """p (or its group) got another choice: a wallpaper still waiting for that same target must not replace it."""
        if ctx.waiting is not None:
            q = asked_panel(ctx.waiting["target"])  # where it would land now
            if q is not None and (q is p or p.group is not None and q.group == p.group):
                stop_waiting()

    def asked_panel(target):
        """target_panel for a window or wallpaper: what was asked for a group never lands on a lone panel."""
        gid = target[1]
        return None if gid is not None and gid not in ps.groups else target_panel(target)

    def gone(what):
        say(f"{what}를 고른 투사면(묶음)이 삭제되었거나 다른 묶음이 되어 넣지 않았습니다")

    def open_picked(target, path, what):
        p = asked_panel(target)
        if p is None:
            gone(what)
            return
        cancel_wait(p)
        open_path(path, p)

    def window_pick():
        try:
            titles = capture.list_windows()
        except VideoError as e:
            say(str(e))
            return
        if not titles:
            say("가져올 수 있는 창이 없습니다")
            return
        target = asker()  # the dialog is not modal: the selection may move while it is open
        pick("창 고르기", titles, lambda i: open_picked(target, WINDOW_PREFIX + titles[i], "창"))

    def we_pick():
        items = we_browser.find_items()
        if not items:
            say("월페이퍼를 찾지 못했습니다. Steam에 Wallpaper Engine이 설치되어 있는지 확인하세요")
            return
        target = asker()
        pick("월페이퍼 고르기", [f"{i['title']}  ({WE_KIND_KO[i['type']]})" for i in items],
             lambda n: start_wallpaper(target, items[n]))

    def start_wallpaper(target, item):
        if item["type"] == "video":
            open_picked(target, item["path"], "월페이퍼")
            return
        p = asked_panel(target)
        if p is None:
            gone("월페이퍼")
            return
        if ctx.launcher is not None and ctx.launcher.is_alive():
            cancel_wait(p)  # the older choice for this target is not what the user wants any more
            say("앞서 고른 월페이퍼를 아직 실행하는 중입니다. 잠시 뒤 다시 고르세요")
            return
        cancel_wait(p)
        other = ctx.waiting and asked_panel(ctx.waiting["target"])  # still there: it was for another target
        stop_waiting()  # one at a time: the newer wallpaper wins
        job = {}

        def work():  # launch() asks tasklist, which can take seconds; no tkinter in this thread
            try:
                name = we_browser.launch(item)
                job["until"] = time.monotonic() + WE_TIMEOUT  # from the end of the launch; set before name
                job["name"] = name
            except VideoError as e:
                job["error"] = str(e)
            except Exception as e:  # or the wait would never end
                job["error"] = f"Wallpaper Engine을 실행하지 못했습니다: {e}"
        ctx.launcher = threading.Thread(target=work, name="we_launch", daemon=True)
        ctx.launcher.start()
        ctx.waiting = {"job": job, "title": item["title"], "target": target,
                       "after": root.after(WE_POLL_MS, poll_wallpaper)}
        dropped = f"{other.name}의 월페이퍼는 취소했습니다. " if other else ""
        say(f"{dropped}월페이퍼 창을 기다리는 중: {item['title']}")

    def poll_wallpaper():
        wait = ctx.waiting
        job, failed, found = wait["job"], wait["job"].get("error"), False
        if not failed and "name" in job:
            # checked before looking: nothing is delivered after the deadline, also when a drag held it back
            if time.monotonic() >= job["until"]:
                failed = f"월페이퍼 창이 뜨지 않았습니다: {wait['title']}. Wallpaper Engine을 먼저 켠 뒤 다시 시도하세요"
            else:
                try:
                    found = capture.find_window(job["name"]) is not None
                except VideoError as e:
                    failed = str(e)
        if failed:
            ctx.waiting = None
            say(failed)
        elif found and not ctx.gesturing():  # as for downloads: not inside a drag's undo step
            ctx.waiting = None
            p = asked_panel(wait["target"])
            if p is None:
                gone("월페이퍼")
            elif open_path(WINDOW_PREFIX + job["name"], p):
                say(f"{p.name}에 월페이퍼를 넣었습니다")
        else:
            wait["after"] = root.after(WE_POLL_MS, poll_wallpaper)

    def drop_targets():
        """A file load: the same numeric ids may now mean other panels, so nothing late may land on them."""
        ctx.target = None
        stop_waiting()
        picker = root.children.get("picker")
        if picker is not None:
            picker.destroy()

    def choose_file():
        path = filedialog.askopenfilename(title="미디어 파일 선택", filetypes=FILETYPES,
                                          initialdir=settings["last_dirs"]["media"] or VIDEO_DIR)
        if path:
            open_path(path)

    def recent_menu(owner):
        m = tk.Menu(owner, tearoff=0)

        def fill():
            m.delete(0, "end")
            items = cfg.filter_existing(settings["recent"])
            for pth in items:
                m.add_command(label=os.path.basename(pth), command=lambda pth=pth: open_path(pth))
            if not items:
                m.add_command(label="(없음)", state="disabled")
        m.configure(postcommand=fill)
        ctx.recents.append(fill)
        fill()
        return m

    # ---- panel list actions ----
    def add_panel():
        snap = ps.snapshot()
        try:
            ps.add(args.cols, args.rows)
        except ValueError as e:
            say(str(e))
            return
        commit("투사면 추가", snap=snap)
        say("")
        sync()

    def del_panel():
        if len(ps.panels) <= 1:
            say("마지막 투사면은 삭제할 수 없음")
            return
        commit("투사면 삭제")
        release_panel(ps.remove())
        say("")
        sync()

    def dup_panel():
        snap = ps.snapshot()
        try:
            p = ps.duplicate()
        except ValueError as e:
            say(str(e))
            return
        commit("투사면 복제", snap=snap)
        if p.video and p.group is None:  # a grouped copy already shares its group's media
            try:
                attach(p, p.video)
            except VideoError as e:
                say(f"복제한 투사면의 미디어: {e}")
        sync()

    def move_panel(d):
        snap = ps.snapshot()
        if ctx.head is not None and ps.selected.group == ctx.head:  # header selected: the group moves as one
            start = ps.panels.index(ps.members(ctx.head)[0])
            moved = ps.move_group(ctx.head, d) != start
        else:
            start = ps.sel
            moved = ps.move(d) != start
        if moved:
            commit("순서 변경", snap=snap)

    def selected_rows():
        """Panel indices highlighted in the list (a header row is not a panel)."""
        now = {p.uid: i for i, p in enumerate(ps.panels)}  # the rows may be older than the model (not redrawn yet)
        uids = [ctx.row_uids[int(r)] for r in tree.selection() if r.isdigit()]
        return [now[u] for u in uids if u in now]

    def pick_order():
        """selected_rows() in the order they were picked; deselected ones drop out."""
        now = {ps.panels[i].uid: i for i in selected_rows()}
        ctx.picks = [u for u in ctx.picks if u in now] + [u for u in now if u not in ctx.picks]
        return [now[u] for u in ctx.picks]

    def group_panels():
        """Group the list selection; the panel picked first supplies the video and settings."""
        idx = pick_order()
        if len(idx) < 2:
            say(f"묶으려면 투사면을 2개 이상 고르세요. {GROUP_HOW}. 투사면이 하나뿐이면 ＋로 먼저 추가하세요")
            return
        gid = ps.panels[idx[0]].group
        if gid is not None and {ps.panels[i] for i in idx} == set(ps.members(gid)):
            say(f"이미 {ps.groups[gid]['name']}으로 묶여 있습니다. 방식 바꾸기와 풀기는 오른쪽 '영상' 탭에 있습니다")
            return
        snap, name = ps.snapshot(), ps.panels[idx[0]].name
        try:
            gid = ps.make_group(idx)
        except ValueError as e:
            say(str(e))
            return
        commit("묶기", snap=snap)
        ctx.head = None
        warning = attach_pending()
        ctx.tabs.select(ui_inspector.TABS.index("tab_media"))  # where 이어지기/복제 and 풀기 are
        say(f"{ps.groups[gid]['name']}: {name}의 영상과 설정을 함께 씁니다. 오른쪽 '영상' 탭에서 이어지기/복제, 묶음 풀기{warning}")

    def ungroup():
        gid = ps.selected.group
        if gid is None:
            return
        snap, name = ps.snapshot(), ps.groups[gid]["name"]
        ps.ungroup(gid)
        commit("묶음 풀기", snap=snap)
        ctx.head = None
        say(f"{name}을 풀었습니다{attach_pending()}")

    def pick_group_mode():
        gid = ps.selected.group
        if gid is None or v["gmode"].get() == ps.groups[gid]["mode"]:
            return
        commit("묶음 방식")
        ps.set_group_mode(gid, v["gmode"].get())
        sync()

    def rename(_=None):
        if v["name"].get().strip() == ps.selected.name:  # nothing to change: no empty undo step
            say("")
            cv.focus_set()
            return
        snap = ps.snapshot()
        try:
            ps.rename(ps.sel, v["name"].get())
            say("")
            commit("이름 변경", snap=snap)
        except ValueError as e:
            say(f"이름 변경 거부: {e}")
            v["name"].set(ps.selected.name)
        cv.focus_set()  # arrows and Tab work again

    def set_visible(i=None, value=None):
        i = ps.sel if i is None else i
        commit("보이기")
        ps.set_visible(i, v["visible"].get() if value is None else value)
        sync()

    # ---- inspector actions ----
    def toggle_corner():
        g = ps.selected.grid
        if v["corner"].get() != g.corner_only:
            commit("코너 모드")
            g.toggle_corner()
            say(CORNER_HINT if g.corner_only else "")
        v["corner"].set(g.corner_only)

    def pick_points():
        apply_xy(done=False)  # a pending X/Y edit goes in first: the toggle moves the selection
        toggle_corner()
        cv.focus_set()  # C, Ctrl+Z and the arrows work right after the click

    def reset():
        edit("격자 초기화", ps.selected.grid.reset)
        refresh()  # reset also moves the point selection

    def show_xy():
        """Write the selected point into X/Y and remember which point that text belongs to."""
        p = ps.selected
        x, y = p.grid.points.reshape(-1, 2)[p.grid.sel]
        v["x"].set(f"{x:.2f}")
        v["y"].set(f"{y:.2f}")
        ctx.xy = (p, p.grid.sel, v["x"].get(), v["y"].get())

    def apply_xy(_=None, done=True):
        p, i, *shown = ctx.xy  # the selection may have moved on since the text was shown
        text = [v["x"].get(), v["y"].get()]
        if text != shown and any(q is p for q in ps.panels):  # unedited text is discarded
            try:
                x, y = parse_coord(text[0], w), parse_coord(text[1], h)
            except ValueError as e:
                v["x"].set(shown[0])  # discard now: the FocusOut that follows must not report it again
                v["y"].set(shown[1])
                say(f"좌표 오류: {e}")
                refresh()
            else:
                cx, cy = p.grid.points.reshape(-1, 2)[i]
                if abs(x - cx) > 0.005 or abs(y - cy) > 0.005:  # the fields show 2 decimals
                    edit("좌표 입력", lambda: p.grid._set(i, x, y), key="xy")
                    touch(p)
                ctx.xy = (p, i, *text)
                say("")
        if done:
            cv.focus_set()

    def nudge(d):
        edit("점 이동", lambda: ps.selected.grid.nudge(*nudge_delta(d, float(v["step"].get()))), key="nudge")
        st["cross_until"] = time.monotonic() + 1.5

    def pick_mode():
        p = ps.selected
        if v["mode"].get() == 7 and p.clip is None:
            say("미디어 파일을 먼저 선택하세요")
            v["mode"].set(p.mode)
            return
        cancel_wait(p)
        def change():
            p.mode = v["mode"].get()
            ps.share(p)
        edit("내용 모드", change)

    def flags():
        st["overlay"], st["black"] = v["overlay"].get(), v["black"].get()
        refresh()

    def set_line():
        st["line_px"] = int(v["line"].get())
        refresh()

    def set_tint(hx):
        p = ps.selected
        if hx.lower() != p.look.tint:
            commit("색조")
            p.look.tint = hx.lower()
            sync()

    def pick_tint():
        rgb, hx = colorchooser.askcolor(color=ps.selected.look.tint, parent=root, title="색조")
        if hx:
            set_tint(hx)

    def set_look(attr, value):
        if getattr(ps.selected.look, attr) == value:  # clicking the segment that is already on
            return
        commit("보정")
        setattr(ps.selected.look, attr, value)
        ps.share(ps.selected)

    def toggle_play():
        p = ps.selected
        if p.vsrc:
            p.vsrc.toggle(time.monotonic())
            sync(False)

    def restart():
        if ps.selected.vsrc:
            ps.selected.vsrc.restart(time.monotonic())

    def set_loop():
        p = ps.selected
        commit("반복")
        p.loop = v["loop"].get()
        if p.vsrc:
            p.vsrc.loop = p.loop
        ps.share(p)

    def put_speed(p, x):
        p.speed = x
        if p.vsrc:
            p.vsrc.set_speed(x, time.monotonic())
        ps.share(p)

    def apply_start(_=None, done=True):
        p = ps.selected
        try:
            x = min(max(parse_num(v["start"].get().replace(",", ".")), 0.0), pn.MAX_START)
        except ValueError:
            say("시작 위치는 초 단위 숫자")
            sync()
            return
        if x != p.start:
            commit("시작 위치", key="start")
            p.start = x
            if p.vsrc:
                p.vsrc.start = x
            ps.share(p)
        if done:
            cv.focus_set()

    for name, fn in (("apply_xy", apply_xy), ("nudge", nudge), ("toggle_corner", toggle_corner), ("reset", reset),
                     ("set_line", set_line), ("flags", flags), ("pick_mode", pick_mode), ("choose_file", choose_file),
                     ("recent_menu", recent_menu), ("pick_tint", pick_tint), ("set_tint", set_tint),
                     ("toggle_play", toggle_play), ("restart", restart), ("set_loop", set_loop), ("put_speed", put_speed),
                     ("apply_start", apply_start), ("group_panels", group_panels), ("ungroup", ungroup),
                     ("pick_group_mode", pick_group_mode), ("fetch", fetch), ("paste_url", paste_url),
                     ("cancel_fetch", cancel_fetch), ("window_pick", window_pick), ("we_pick", we_pick)):
        setattr(ctx, name, fn)
    ctx.set_look = set_look

    # ---- files, undo, autosave ----
    def save():
        try:
            ps.save(args.file)
            ctx.unsaved = False
            set_title()
            say(f"저장됨 {datetime.now():%H:%M:%S}  {args.file}")
        except (OSError, ValueError) as e:  # ValueError: a NaN/inf value refused by the writer; the old file stays
            say(f"저장 실패: {e}")

    def save_as():
        path = filedialog.asksaveasfilename(title="다른 이름으로 저장", defaultextension=".json", filetypes=[("투사면 JSON", "*.json")],
                                            initialdir=settings["last_dirs"]["panels"] or os.path.dirname(os.path.abspath(args.file)))
        if path:
            args.file = path
            settings["last_dirs"]["panels"] = os.path.dirname(os.path.abspath(path))
            save()

    def drop_rows():
        """The model was swapped: no old row (or its selection, or rename box) may act on it before the redraw."""
        ctx.cancel_rename()
        tree.delete(*tree.get_children())
        ctx.rows, ctx.row_uids = None, []

    def load(path=None):
        """-> True when loaded. `path` defaults to the save target."""
        path = path or args.file
        try:
            new = pn.PanelSet.load(path, w, h, args.max_panels)
        except ValueError as e:
            say(f"불러오기 거부: {e}")
            return False
        snap = ps.snapshot()
        for p in ps.replace(new):
            release_panel(p)
        drop_targets()
        if ps.snapshot() != snap:
            commit("불러오기", snap=snap)
        ctx.head = None
        drop_rows()
        ctx.unsaved = False
        set_title()
        say(f"불러옴 {datetime.now():%H:%M:%S}  {path}{load_videos()}")
        refresh()
        return True

    def open_file():
        path = filedialog.askopenfilename(title="투사면 파일 열기", filetypes=[("투사면 JSON", "*.json"), ("모든 파일", "*.*")],
                                          initialdir=settings["last_dirs"]["panels"] or os.path.dirname(os.path.abspath(args.file)))
        if path:
            settings["last_dirs"]["panels"] = os.path.dirname(os.path.abspath(path))
            d = os.path.normcase(os.path.dirname(os.path.abspath(path)))
            ours = d == os.path.normcase(os.path.abspath(os.path.join(home, "backups"))) or (
                d == os.path.normcase(os.path.abspath(home)) and os.path.basename(path).startswith("autosave"))
            # a refused file, a backup or an autosave must not become the Save target (rotation deletes them)
            if load(path) and not ours:
                args.file = path

    def restore(snap):
        """Make the model equal to snap (undo/redo/autosave restore): release dropped panels, re-attach media."""
        ctx.cancel_gesture()
        was = {p.uid for p in ps.panels if p.grid.corner_only}
        try:
            dropped = ps.restore(snap)
        except ValueError as e:
            say(f"복원 실패: {e}")
            return False
        for p in dropped:
            release_panel(p)
        drop_rows()
        warning = attach_pending().strip()
        turned_on = any(p.grid.corner_only and p.uid not in was for p in ps.panels)
        say(warning or (CORNER_HINT if turned_on else ""))  # a media warning wins
        touch()
        refresh()
        return True

    def forget_target_across_load(label):
        if label == "불러오기":  # the other side of a load: the same numeric ids mean other panels
            drop_targets()

    def undo():
        forget_target_across_load(stack.undo_label)
        snap = stack.undo(ps.snapshot())
        if snap is not None:
            restore(snap)

    def redo():
        forget_target_across_load(stack.redo_label)
        snap = stack.redo(ps.snapshot())
        if snap is not None:
            restore(snap)

    def autosave():
        try:
            cfg.write_autosave(ps.snapshot(), w, h, home)
        except Exception as e:  # never raise into the render loop
            autosaver.mark_dirty(time.monotonic())
            v["auto"].set(f"{G['warning']} 자동저장 실패")
            warn(f"자동저장 실패: {e}")
            return False
        autosaver.mark_saved()
        v["auto"].set(f"{G['saved']} 자동저장 {datetime.now():%H:%M:%S}")
        return True

    def shutdown():
        """Normal exit: final autosave, then settings (geometry, sections, last dirs and recent files)."""
        try:
            autosave()
            try:
                ctx.geom = root.winfo_geometry()
            except tk.TclError:
                pass
            settings["geometry"] = cfg.clean_geometry(ctx.geom.replace("+-", "-"))
            settings["sections"] = {k: s.is_open for k, s in ctx.sections.items()}
            cfg.save_settings(home, settings)
        finally:  # no yt-dlp may outlive the app, also when saving fails
            stop_waiting()
            if ctx.canceller is not None:
                ctx.canceller.join()
            elif ctx.download is not None:
                ctx.download.cancel()

    def tick(now):
        """Once per frame from the render loop: autosave when due (a few ms), fps and memory fields twice a second."""
        ctx.frames += 1
        if ctx.download is not None:
            poll_download(now)
        if autosaver.due(now):
            autosave()
        if now - ctx.t_fps >= 0.5:
            v["fps"].set(f"{ctx.frames / (now - ctx.t_fps):.0f}fps")
            ctx.frames, ctx.t_fps = 0, now
            clips = {q.clip for q in ps.panels if q.clip is not None}  # once per group
            v["mem"].set(f"디코드 {sum(c.decoded_bytes for c in clips) / 1e6:.0f}MB·스트림 {sum(1 for c in clips if not c.decoded_bytes)}")
            v["warn"].set(f"{G['warning']} {len(st.get('errors', ())) + len(ctx.warns)}")

    # ---- toolbar ----
    # Pack order is priority when the bar is too narrow: help and blackout first (right-anchored), then the left groups in order.
    bar = ttk.Frame(root, style="Toolbar.TFrame")  # grows to fit its content; the row minimum is set below
    tb = []  # (button, glyph, label): text drops to the glyph in a narrow window

    def group():
        return ttk.Frame(bar, style="Toolbar.TFrame")

    def tbtn(parent, name, glyph, label, cmd, side="left", style="Tool.TButton"):
        b = ttk.Button(parent, text=f"{glyph} {label}".strip(), style=style, command=cmd, name=name)
        b.pack(side=side, padx=1, pady=GAP)
        tb.append((b, glyph, label))
        return b

    hb = tbtn(bar, "help", G["help"], "", lambda: st["help"](), side="right")

    def toggle_blackout():
        st["blackout"] = not st["blackout"]
        refresh_tb()
    black_b = tbtn(bar, "blackout", G["blackout"], "블랙아웃", toggle_blackout, side="right")
    st["help"] = lambda: ui_keys.show_help(ctx)
    g1 = group()
    undo_b, redo_b = tbtn(g1, "undo", G["undo"], "", undo), tbtn(g1, "redo", G["redo"], "", redo)
    g2 = group()
    ttk.Label(g2, text="장면").pack(side="left", padx=(0, GAP))
    scene = ttk.Combobox(g2, values=["기본"], state="disabled", width=6, name="scene")
    scene.current(0)
    scene.pack(side="left")
    g3 = group()
    tbtn(g3, "open", "", "열기", open_file)
    tbtn(g3, "save", "", "저장", save)
    mb = ttk.Menubutton(g3, text=f"최근 {G['arrow']}", name="recent")
    mb.pack(side="left", padx=1)
    mb.configure(menu=recent_menu(mb))
    g4 = group()

    def set_paused(on):
        st["paused_all"] = on
        refresh_tb()
    tbtn(g4, "play_all", G["play"], "전체", lambda: set_paused(False))
    pause_b = tbtn(g4, "pause_all", G["pause"], "전체", lambda: set_paused(True))

    def toggle_outline():
        st["outline"] = not st["outline"]
        refresh_tb()
        refresh()

    def flash():
        st["flash_until"] = time.monotonic() + 0.4
    adv = ttk.Frame(bar, style="Toolbar.TFrame")
    mlab = ttk.Label(adv, text="밝기")
    mlab.pack(side="left", padx=(0, GAP))
    master = ttk.Scale(adv, from_=0, to=1, length=scale(110), name="master")
    master.pack(side="left")

    def set_glob(label, name, value, key=None):
        edit(label, lambda: ps.glob.update({name: value}), key=key)

    def set_master(val):
        if not ctx.syncing:
            set_glob("밝기", "master", round(min(max(float(val), 0.0), 1.0), 3), key="master")
    master.configure(command=set_master)
    mlab.bind("<Double-Button-1>", lambda e: (set_glob("밝기", "master", 1.0), sync()))
    outc = ttk.Combobox(adv, values=list(OUT_LABELS.values()), state="readonly", width=8, textvariable=v["out"], name="out_xform")
    outc.pack(side="left", padx=(8, 0))

    def set_out(_=None):
        key = pn.OUT_XFORMS[list(OUT_LABELS.values()).index(v["out"].get())]
        if key != ps.glob["out_xform"]:
            commit("출력 변환")
            ps.glob["out_xform"] = key
        cv.focus_set()
    outc.bind("<<ComboboxSelected>>", set_out)
    more = ttk.Menubutton(bar, text=G["more"], name="more")
    mm = tk.Menu(more, tearoff=0)
    for pct in (100, 75, 50, 25):
        mm.add_command(label=f"밝기 {pct}%", command=lambda pct=pct: (set_glob("밝기", "master", pct / 100), sync()))
    mm.add_separator()
    for key, label in OUT_LABELS.items():
        mm.add_command(label=f"출력 {label}", command=lambda key=key: (set_glob("출력 변환", "out_xform", key), sync()))
    more.configure(menu=mm)
    OVERFLOW = (adv, g2)  # moved into the ⋯ menu (or dropped, for the scene placeholder) in this order when the bar is too narrow

    def set_level(n):
        """Level n: the first n OVERFLOW items are gone from the bar; the ⋯ menu appears as soon as one is."""
        for f in (g1, g2, g3, g4, adv, more):
            f.pack_forget()
        for f in (g1, g2, g3, g4, adv):
            if f not in OVERFLOW[:n]:
                f.pack(side="left", padx=GAP)
        if n:
            more.pack(side="left", padx=GAP)
    set_level(0)

    def refresh_tb():
        black_b.configure(style="Danger.TButton" if st["blackout"] else "Tool.TButton")
        outline_b.configure(style="Accent.TButton" if st["outline"] else "Tool.TButton")
        pause_b.configure(style="Accent.TButton" if st["paused_all"] else "Tool.TButton")
        undo_b.state(["!disabled" if stack.can_undo else "disabled"])
        redo_b.state(["!disabled" if stack.can_redo else "disabled"])

    # ---- left: panel list ----
    left = ttk.Frame(root, style="Side.TFrame", width=scale(220), padding=GAP)
    left.pack_propagate(False)
    ttk.Label(left, text="투사면 (아래쪽이 앞)", font=ui_theme.F["bold"], name="list_head").pack(anchor="w")
    ttk.Button(left, text="묶기", style="Tool.TButton", command=group_panels, name="group").pack(fill="x", pady=(GAP, 0))
    how = ttk.Label(left, text=GROUP_HOW, style="Dim.TLabel", font=ui_theme.F["small"], justify="left", name="group_hint")
    how.pack(fill="x")
    how.bind("<Configure>", lambda e: how.configure(wraplength=e.width - 4))
    tree = ttk.Treeview(left, columns=("vis", "name", "content"), show="", selectmode="extended", height=8, name="list")
    tree.column("vis", width=scale(26), stretch=False, anchor="center")
    tree.column("name", width=scale(90))
    tree.column("content", width=scale(70), stretch=False)
    tree.pack(fill="x", pady=GAP)
    row = ttk.Frame(left, style="Side.TFrame")
    row.pack(anchor="w")
    for name, glyph, cmd in (("add", "add", add_panel), ("duplicate", "duplicate", dup_panel), ("delete", "delete", del_panel),
                             ("up", "up", lambda: move_panel(-1)), ("down", "down", lambda: move_panel(1))):
        ttk.Button(row, text=G[glyph], width=2, padding=(2, 4), style="Tool.TButton", command=cmd, name=name).pack(side="left", padx=1)
    row = ttk.Frame(left, style="Side.TFrame")
    row.pack(fill="x", pady=(8, 0))
    ren = ttk.Entry(row, textvariable=v["name"], width=8, name="rename")
    ren.pack(side="left", fill="x", expand=True)
    ren.bind("<Return>", rename)
    ttk.Button(row, text="이름 변경", padding=(4, 2), style="Tool.TButton", command=rename, name="rename_btn").pack(side="left", padx=(GAP, 0))
    ttk.Checkbutton(left, text="보이기", variable=v["visible"], command=set_visible, name="visible").pack(anchor="w", pady=GAP)

    def refresh_list():
        rows, uids, head = [], [], None  # (row id, values, colour tag, colour); group header rows are "g<gid>"
        for i, p in enumerate(ps.panels):
            col = pn.panel_color(p.uid, p.visible)
            if p.group is not None and p.group != head:
                g = ps.groups[p.group]
                rows.append((f"g{p.group}", ("", f"{g['name']} ({GROUP_MODE_KO[g['mode']]})", ""), "head", PAL["text"]))
            head = p.group
            name = p.name if p.group is None else f"└ {p.name}"
            rows.append((str(i), (G["visible"] if p.visible else G["hidden"], name, p.label()), f"p{p.uid}", col))
            uids.append(p.uid)
        want = f"g{ctx.head}" if ctx.head is not None and ps.selected.group == ctx.head else str(ps.sel)
        keep = None
        if rows != ctx.rows:  # rebuilt: a multi-selection survives if the current panel is part of it
            keep = [ctx.row_uids[int(r)] for r in tree.selection() if r.isdigit()]
            ctx.rows, ctx.row_uids = rows, uids
            tree.delete(*tree.get_children())
            for iid, values, tag, col in rows:
                tree.tag_configure(tag, foreground=col)
                tree.insert("", "end", iid=iid, values=values, tags=(tag,))
        shown = tree.selection()
        if keep is None and ps.selected.uid == ctx.tree_uid and want in shown and (want.isdigit() or len(shown) == 1):
            return
        ctx.tree_uid = ps.selected.uid
        many = [str(uids.index(u)) for u in keep or () if u in uids]
        quiet(tree.selection_set, many if want in many else want)
        tree.focus(want)  # the anchor of a Shift+click
        tree.see(want)

    def on_tree(_=None):
        s = tree.selection()
        if ctx.syncing:
            return
        head = int(s[0][1:]) if len(s) == 1 and not s[0].isdigit() else None
        picked = pick_order()
        ctx.head = head
        if head in ps.groups:
            i = row_index(s[0])
        elif picked:
            i = ps.sel if ps.sel in picked else picked[0]
        else:  # nothing movable is highlighted: redraw, which highlights the current panel again
            st["dirty"] = True
            return
        if i != ps.sel:
            choose(i)
        ctx.head, ctx.tree_uid = head, ps.selected.uid

    def row_index(row):
        """Current panel index of a list row (a group header stands for its first member); None if that is gone.
        The rows may be older than the model (not redrawn yet), so a row means its panel's uid, not its number."""
        if row.isdigit():
            return next((i for i, p in enumerate(ps.panels) if p.uid == ctx.row_uids[int(row)]), None)
        return next((i for i, p in enumerate(ps.panels) if p.group == int(row[1:])), None)

    def on_tree_click(e):
        if e.state & 5:  # Shift/Control: selecting several rows, not a visibility toggle
            return
        if tree.identify_region(e.x, e.y) == "cell" and tree.identify_column(e.x) == "#1" and tree.identify_row(e.y).isdigit():
            i = row_index(tree.identify_row(e.y))
            if i is not None:
                set_visible(i, not ps.panels[i].visible)
    tree.bind("<<TreeviewSelect>>", on_tree)
    tree.bind("<Button-1>", on_tree_click, add="+")
    tree.bind("<ButtonRelease-1>", lambda e: ctx.renaming or cv.focus_set())  # a mouse pick returns the keyboard to the canvas

    def rename_inline(i=None):
        """F2 / double-click: an Entry over the list row; Enter confirms, Esc or leaving cancels."""
        if ctx.renaming is not None:
            return
        if i is not None and i != ps.sel:
            choose(i)
        uid = ps.selected.uid
        bb = tree.bbox(str(ctx.row_uids.index(uid)), "name") if uid in ctx.row_uids else None
        if not bb:  # row not visible: use the name field instead
            ren.focus_set()
            ren.select_range(0, "end")
            return
        e = ttk.Entry(tree, name="rename_inline")
        e.insert(0, ps.selected.name)
        e.place(x=bb[0], y=bb[1], width=bb[2], height=bb[3])
        ctx.renaming = e
        ctx.cancel_rename = lambda: end(False)

        def end(ok):
            if ctx.renaming is not e:
                return
            ctx.renaming, text = None, e.get()
            e.destroy()
            if ok:
                v["name"].set(text)
                rename()
            else:
                cv.focus_set()
        e.bind("<Return>", lambda ev: end(True) or "break")
        e.bind("<Escape>", lambda ev: end(False) or "break")
        e.bind("<FocusOut>", lambda ev: end(False))
        e.focus_force()
        e.select_range(0, "end")

    def on_tree_dbl(e):
        if e.state & 5:  # two quick Shift/Control clicks are selecting, not renaming
            return
        if tree.identify_column(e.x) == "#1":  # a quick second click on the ●/○ glyph is a click, not a rename
            on_tree_click(e)
        elif tree.identify_row(e.y).isdigit():
            i = row_index(tree.identify_row(e.y))
            if i is not None:
                rename_inline(i)
    tree.bind("<Double-Button-1>", on_tree_dbl)
    def on_tree_menu(e):
        row = tree.identify_row(e.y)
        i = row_index(row) if row else None
        if i is not None:
            gid = None if row.isdigit() else int(row[1:])
            ui_keys.popup(ui_keys.panel_menu(ctx, i, gid=gid), e)
    tree.bind("<ButtonPress-3>", on_tree_menu)

    # ---- centre: miniature canvas + message line ----
    mid = ttk.Frame(root, style="Main.TFrame")
    top = ttk.Frame(mid, style="Main.TFrame")
    top.pack(fill="x", pady=(0, GAP))
    pts = [(ttk.Radiobutton(top, value=value, variable=v["corner"], command=pick_points, style="Seg.TRadiobutton",
                            padding=(8, 3), name=nm), text)
           for text, value, nm in (("모서리 4점", True, "pts_corner"), ("모든 점", False, "pts_all"))]
    nums = ttk.Checkbutton(top, variable=v["nums"], command=lambda: st.update(dirty=True), name="show_nums")
    outline_b = ttk.Button(top, style="Tool.TButton", padding=(3, 2), command=toggle_outline, name="outline")
    flash_b = ttk.Button(top, style="Tool.TButton", padding=(3, 2), command=flash, name="flash")
    flow(top, pts + [(nums, "번호"), (outline_b, f"{G['align']} 정렬"), (flash_b, f"{G['flash']} 깜빡")], GAP)
    cv = tk.Canvas(mid, bg=PAL["bg"], highlightthickness=0, width=scale(200), height=scale(112), name="canvas")
    vbar = ttk.Frame(mid, style="Main.TFrame")
    ttk.Label(vbar, textvariable=v["zoom"], style="Status.TLabel", width=5, name="zoom_label").pack(side="left")

    def fit_view():
        view.reset()
        st["dirty"] = True
    ttk.Button(vbar, text="맞춤", style="Tool.TButton", padding=(6, 1), command=fit_view, name="fit_view").pack(side="left", padx=GAP)
    ttk.Checkbutton(vbar, text="모든 외곽", variable=v["all_outlines"], command=lambda: st.update(dirty=True),
                    name="all_outlines").pack(side="left", padx=GAP)
    status = ttk.Label(mid, textvariable=v["status"], style="Warn.TLabel", name="status", anchor="w", justify="left")
    def fit_status(e):
        status.configure(wraplength=e.width - 4)  # 4: the label's own border
        say(ctx.message)
    status.bind("<Configure>", fit_status)
    status.pack(side="bottom", fill="x")  # bottom rows first: the canvas, not the message, gives up height
    vbar.pack(side="bottom", fill="x")
    cv.pack(fill="both", expand=True)
    view = View(w, h, 640, 360)
    ctx.view, ctx.cv = view, cv

    def on_canvas_size(e):
        view.resize(max(e.width, 2), max(e.height, 2))
        st["dirty"] = True
    cv.bind("<Configure>", on_canvas_size)

    # ---- right: inspector ----
    right = ttk.Frame(root, style="Side.TFrame", width=scale(300))
    right.pack_propagate(False)
    ctx.sections = ui_inspector.build(ctx, right)

    # ---- status bar ----
    sbar = ttk.Frame(root, style="Main.TFrame")  # grows with its labels
    lbls = {}
    for key, mono in (("fps", True), ("mem", True), ("sel", True), ("auto", False), ("warn", False)):
        lbls[key] = ttk.Label(sbar, textvariable=v[key], style="Mono.Status.TLabel" if mono else "Status.TLabel", name=f"st_{key}")
        lbls[key].pack(side="left", padx=(GUTTER, 0))

    bar.grid(row=0, column=0, columnspan=3, sticky="nsew")
    left.grid(row=1, column=0, sticky="ns", padx=(GUTTER, 0), pady=GUTTER)
    mid.grid(row=1, column=1, sticky="nsew", padx=GUTTER, pady=GUTTER)
    right.grid(row=1, column=2, sticky="ns", padx=(0, GUTTER), pady=GUTTER)
    sbar.grid(row=2, column=0, columnspan=3, sticky="nsew")
    root.rowconfigure(0, minsize=TOOLBAR_H)  # not scaled: the content (scaled fonts) sets the height; this is only a floor
    root.rowconfigure(2, minsize=STATUS_H)
    root.rowconfigure(1, weight=1)
    root.columnconfigure(1, weight=1)

    def fit_bar(width, narrow):
        """Overflow the least important toolbar items into the ⋯ menu until the bar fits; help and blackout are packed first."""
        n = 1 if narrow else 0
        set_level(n)
        root.update_idletasks()
        while bar.winfo_reqwidth() > width and n < len(OVERFLOW):
            n += 1
            set_level(n)
            root.update_idletasks()

    def relayout(width, height):
        narrow, short = width / ui_theme.K[0] < NARROW_W, height / ui_theme.K[0] < 700
        if narrow != ctx.narrow:
            ctx.narrow = narrow
            for b, glyph, label in tb:
                b.configure(text=(glyph or label) if narrow else f"{glyph} {label}".strip())
            left.configure(width=scale(160 if narrow else 220))
            right.configure(width=scale(250 if narrow else 300))
            tree.configure(displaycolumns=("vis", "name") if narrow else ("vis", "name", "content"))
        if (width, narrow) != ctx.bar_key:
            ctx.bar_key = (width, narrow)
            fit_bar(width, narrow)
        if short != ctx.short:
            ctx.short = short
            if short:
                lbls["mem"].pack_forget()
            else:
                lbls["mem"].pack(side="left", padx=(GUTTER, 0), after=lbls["fps"])

    def on_root_size(e):
        if e.widget is root:
            ctx.geom = root.winfo_geometry()
            relayout(e.width, e.height)
    root.bind("<Configure>", on_root_size)

    # ---- canvas drawing and mouse/keyboard ----
    def redraw():
        p = ps.selected
        sync(False)
        refresh_list()
        refresh_tb()
        cv.delete("all")
        (x0, y0), (x1, y1) = view.to_canvas(0, 0), view.to_canvas(w, h)
        cv.create_rectangle(x0, y0, x1, y1, fill=PAL["canvas"], outline=PAL["border"])
        sc, off = view.scale, (view.ox, view.oy)
        v["zoom"].set(f"{view.zoom * 100:.0f}%")
        for q in ps.panels:
            sel_q, g = q is p, q.grid
            if not (sel_q or v["all_outlines"].get()):
                continue
            col = pn.panel_color(q.uid, sel_q if q.visible else False)
            verts, _, _ = eval_patch(g.points)
            nv, nu = (g.rows - 1) * SUBDIV + 1, (g.cols - 1) * SUBDIV + 1
            vv = (verts * sc + off).reshape(nv, nu, 2)
            dash = None if q.visible else (3, 3)  # hidden: dashed (and the ○ glyph in the list)
            if q.visible or sel_q:
                for r in range(g.rows):
                    cv.create_line(*vv[r * SUBDIV].ravel().tolist(), fill=col, dash=dash)
                for c in range(g.cols):
                    cv.create_line(*vv[:, c * SUBDIV].ravel().tolist(), fill=col, dash=dash)
            cv.create_line(*(verts[boundary_indices(nv, nu)] * sc + off).ravel().tolist(), fill=col, dash=dash, width=2 if sel_q else 1)
            cv.create_text(vv[0, 0, 0] + 4, vv[0, 0, 1] + 2, text=q.name, fill=col, anchor="nw")
        g = p.grid
        corners, chosen = set(g.selectable()), set(g.selset) | {g.sel}
        for i, (x, y) in enumerate(g.points.reshape(-1, 2)):
            cx, cy = view.to_canvas(x, y)
            rad = 9 if i == g.sel else 7 if i in chosen else 5
            col = PAL["sel_pt"] if i in chosen else PAL["other_pt"] if i in corners else PAL["inactive_pt"]
            cv.create_oval(cx - rad, cy - rad, cx + rad, cy + rad, outline=col, width=2)
            if v["nums"].get():
                cv.create_text(cx + rad, cy - rad, text=str(i + 1), fill=col, anchor="sw", font=ui_theme.F["small"])
        if ctx.box:
            cv.create_rectangle(*ctx.box, outline=PAL["accent"], dash=(4, 3))
        if ctx.hint:
            cv.create_rectangle(0, view.ch - 28, view.cw, view.ch, fill=PAL["raised"], outline="")
            cv.create_text(view.cw / 2, view.ch - 14, text=ui_keys.HINT, fill=PAL["warn"], font=ui_theme.F["body"])
        x, y = g.points.reshape(-1, 2)[g.sel]
        r_, c_ = divmod(g.sel, g.cols)
        v["pt_info"].set(f"점 P{g.sel + 1} (행{r_ + 1},열{c_ + 1})" + (f" 외 {len(chosen) - 1}개" if len(chosen) > 1 else ""))
        v["sel"].set(f"{p.name} P{g.sel + 1} x{x:.2f} y{y:.2f}")
        if not isinstance(ctx.focus(), ttk.Entry):  # do not overwrite what the user is typing
            show_xy()

    ctx.show_xy = show_xy
    ctx.rows_selected = lambda: len(selected_rows())
    show_xy()
    for name, fn in (("add_panel", add_panel), ("del_panel", del_panel), ("dup_panel", dup_panel), ("move_panel", move_panel),
                     ("set_visible", set_visible), ("choose", choose), ("sync", sync), ("refresh", refresh), ("save", save),
                     ("save_as", save_as), ("open_file", open_file), ("toggle_outline", toggle_outline), ("flash", flash),
                     ("toggle_blackout", toggle_blackout), ("set_paused", set_paused), ("rename_inline", rename_inline),
                     ("fit_view", fit_view)):
        setattr(ctx, name, fn)
    ctx.close_help = lambda: ui_keys.close_help(ctx)
    ctx.actions = ui_keys.make_actions(ctx)
    ui_keys.bind_keys(ctx)
    ui_keys.bind_mouse(ctx)

    st.update(open=open_path, say=say, load_videos=load_videos, attach_pending=attach_pending, commit=commit, touch=touch,
              undo=undo, redo=redo, restore=restore, tick=tick, shutdown=shutdown, autosave=autosave, load=load,
              undo_stack=stack, autosaver=autosaver, ctx=ctx)

    byname = {}

    def walk(wd):
        for c in wd.winfo_children():
            byname[str(c).rsplit(".", 1)[-1]] = c
            walk(c)
    walk(root)
    ctx.byname = byname
    set_fetching(False)
    ctx.tips = {n: ui_theme.tip(byname[n], t) for n, t in TIPS.items() if n in byname}

    def on_destroy(e):
        if e.widget is root:
            for t in ctx.tips.values():
                try:
                    t.destroy()
                except tk.TclError:
                    pass
    root.bind("<Destroy>", on_destroy, add="+")
    if ctx.hint:  # first run: show the help once, remember it
        def first_run():
            st["help"]()
            settings["first_run_done"] = True
            cfg.save_settings(home, settings)
        root.after_idle(first_run)
    set_title()
    say(f"파일: {args.file}")
    sync()
    cv.focus_set()
    return root, redraw
