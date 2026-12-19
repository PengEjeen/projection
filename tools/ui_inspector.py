"""Right-hand inspector of the grid_map control panel: tabs 맞추기 / 영상 / 보정, each a scrollable column of collapsible
Sections (위치 | 내용, 재생, 시험 무늬 buttons | 보정, 가장자리). Every control writes the model of the selected panel through ctx.commit(...)
(call BEFORE the change) and is refreshed from the model by the functions in ctx.refreshers. Built by panel_ui.make_panel.
"""
import tkinter as tk
from tkinter import ttk

from geom import STEPS, parse_num
from settings import TABS
from ui_theme import F, G, PAD, PAL, Section, scale

MODE_BTNS = ("1 격자", "2 흰색", "3 컬러바", "4 물결", "5 무너짐", "6 체커", "7 미디어")
ROTATE = (0, 90, 180, 270)
LINES = (1, 2, 4)


def quiet(ctx, fn, *a):
    """Run fn while widget callbacks are ignored (programmatic Scale.set fires its command)."""
    ctx.syncing += 1
    try:
        return fn(*a)
    finally:
        ctx.syncing -= 1


def segment(parent, name, var, items, command, first=0, per_row=8):
    """Row(s) of Seg.TRadiobutton named <name><first+i>; items = [(value, text)]."""
    f = ttk.Frame(parent, style="Side.TFrame")
    for i, (val, text) in enumerate(items):
        ttk.Radiobutton(f, text=text, value=val, variable=var, command=command, style="Seg.TRadiobutton",
                        name=f"{name}{first + i}").grid(row=i // per_row, column=i % per_row, padx=(0, 2), pady=1, sticky="ew")
    return f


def slider(ctx, parent, row, key, label, lo, hi, default, get, put, digits=2):
    """label | TScale | TSpinbox on grid row `row` (names l_/s_/sp_<key>). Double-click the label: back to default."""
    sv = tk.StringVar(ctx.root)
    lab = ttk.Label(parent, text=label, style="Dim.TLabel", name=f"l_{key}", width=7)
    sc = ttk.Scale(parent, from_=lo, to=hi, name=f"s_{key}", command=lambda v: apply(float(v)))
    sp = ttk.Spinbox(parent, from_=lo, to=hi, increment=10 ** -digits, textvariable=sv, width=6, name=f"sp_{key}",
                     format=f"%.{digits}f", command=lambda: spin(False))
    lab.grid(row=row, column=0, sticky="w")
    sc.grid(row=row, column=1, sticky="ew", padx=4)
    sp.grid(row=row, column=2)
    parent.columnconfigure(1, weight=1)

    def apply(v):
        if ctx.syncing:
            return
        v = round(min(max(v, lo), hi), 3)
        ctx.edit(label, lambda: put(ctx.ps.selected, v), key=f"s:{key}")
        refresh()

    def spin(done=True):
        try:
            v = parse_num(sv.get().replace(",", "."))
        except ValueError:
            refresh()
            return
        if abs(v - get(ctx.ps.selected)) > 1e-9:
            apply(v)
        if done:
            ctx.cv.focus_set()

    def refresh():
        v = get(ctx.ps.selected)
        quiet(ctx, sc.set, v)
        if ctx.focus() is not sp:
            sv.set(f"{v:.{digits}f}")

    sp.bind("<Return>", lambda e: spin())
    sp.bind("<FocusOut>", lambda e: spin(False), add="+")
    sc.bind("<ButtonRelease-1>", lambda e: ctx.cv.focus_set(), add="+")  # arrows nudge points again
    lab.bind("<Double-Button-1>", lambda e: apply(default))
    ctx.refreshers.append(refresh)
    return sc


def scroll_page(tabs, key, title):
    """Add a tab page tab_<key> that scrolls when too tall. -> (page, canvas, inner frame to fill)."""
    page = ttk.Frame(tabs, style="Side.TFrame", name=f"tab_{key}")
    sb = ttk.Scrollbar(page, orient="vertical", style="Vertical.TScrollbar", name=f"scroll_{key}")
    cnv = tk.Canvas(page, bg=PAL["side"], highlightthickness=0, yscrollcommand=sb.set, name=f"inspector_{key}")
    sb.configure(command=cnv.yview)
    sb.pack(side="right", fill="y")
    cnv.pack(side="left", fill="both", expand=True)
    inner = ttk.Frame(cnv, style="Side.TFrame")
    win = cnv.create_window(0, 0, window=inner, anchor="nw")
    inner.bind("<Configure>", lambda e: cnv.configure(scrollregion=cnv.bbox("all")))
    cnv.bind("<Configure>", lambda e: cnv.itemconfigure(win, width=e.width))
    tabs.add(page, text=title)
    return page, cnv, inner


def build(ctx, parent):
    """Fill `parent` (a fixed-width frame) with the tabbed inspector. Sets ctx.tabs, returns {key: Section}."""
    ps, root = ctx.ps, ctx.root
    ctx.tabs = tabs = ttk.Notebook(parent, name="tabs", takefocus=0)
    tabs.pack(fill="both", expand=True)
    pages = {str(page): (cnv, inner) for page, cnv, inner in
             (scroll_page(tabs, key, title) for key, title in (("fit", "맞추기"), ("media", "영상"), ("look", "보정")))}
    fit, media, look = (inner for _, inner in pages.values())
    assert [p.rsplit(".", 1)[-1] for p in pages] == list(TABS)
    tabs.select(TABS.index(ctx.settings["tab"]))
    tabs.bind("<<NotebookTabChanged>>", lambda e: ctx.settings.update(tab=tabs.select().rsplit(".", 1)[-1]))
    # a tab click moves ttk's focus into the page (an entry would swallow the shortcuts): give it back to the canvas
    tabs.bind("<ButtonRelease-1>", lambda e: ctx.cv.focus_set())

    def wheel(e):
        w = root.winfo_containing(e.x_root, e.y_root)
        cnv, inner = pages[tabs.select()]
        if w is not None and str(w).startswith(str(parent)) and inner.winfo_height() > cnv.winfo_height():
            cnv.yview_scroll(-1 if e.num == 4 or getattr(e, "delta", 0) > 0 else 1, "units")
    for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        root.bind_all(seq, wheel, add="+")

    saved = ctx.settings["sections"]
    secs = {}
    for page, key, title, default in ((fit, "pos", "위치", True), (media, "content", "내용", True), (look, "look", "보정", False),
                                      (look, "edge", "가장자리", False), (media, "play", "재생", not ctx.narrow0)):
        secs[key] = s = Section(page, title, key, saved.get(key, default))
        s.pack(fill="x")
    sel = lambda: ps.selected  # noqa: E731
    v = ctx.v

    def L(parent, text, **kw):
        return ttk.Label(parent, text=text, style="Dim.TLabel", **kw)

    # ---- 링크 (very top of the 영상 tab) ----
    link = ttk.Frame(media, style="Side.TFrame", padding=PAD)
    link.pack(fill="x", before=secs["content"])
    L(link, "유튜브 링크 붙여넣기", name="url_hint").pack(anchor="w")
    url = ttk.Entry(link, textvariable=v["url"], width=8, name="url")
    url.pack(fill="x", pady=2)
    url.bind("<Return>", ctx.fetch)
    row = ttk.Frame(link, style="Side.TFrame")
    row.pack(anchor="w")
    ttk.Button(row, text="받아서 틀기", style="Tool.TButton", command=ctx.fetch, name="fetch").pack(side="left")
    ttk.Button(row, text="취소", style="Tool.TButton", command=ctx.cancel_fetch, name="cancel_fetch").pack(side="left", padx=4)

    # ---- 묶음 (below the link, only for a grouped panel) ----
    box = ttk.Frame(media, style="Side.TFrame", padding=PAD, name="group_box")
    ttk.Label(box, textvariable=v["gname"], font=F["bold"], name="group_title").pack(anchor="w")
    row = ttk.Frame(box, style="Side.TFrame")
    row.pack(anchor="w", pady=2)
    for val, text in (("span", "이어지기"), ("clone", "복제")):
        ttk.Radiobutton(row, text=text, value=val, variable=v["gmode"], command=ctx.pick_group_mode, style="Seg.TRadiobutton",
                        padding=(8, 3), name=f"gm_{val}").pack(side="left", padx=(0, 2))
    ttk.Button(row, text="묶음 풀기", style="Tool.TButton", command=ctx.ungroup, name="ungroup").pack(side="left", padx=(8, 0))
    L(box, "이어지기: 영상 하나를 면들에 나눔\n복제: 면마다 같은 영상 전체", justify="left").pack(anchor="w")

    def refresh_group():
        gid = sel().group
        if gid is None:
            box.pack_forget()
            return
        v["gname"].set(f"{ps.groups[gid]['name']} · 면 {len(ps.members(gid))}개, 영상 1개")
        v["gmode"].set(ps.groups[gid]["mode"])
        if not box.winfo_manager():
            box.pack(fill="x", before=secs["content"])
    ctx.refreshers.append(refresh_group)

    # ---- 위치 ----
    b = secs["pos"].body
    ttk.Label(b, textvariable=v["pt_info"], style="Mono.TLabel", name="pt_info").pack(anchor="w")
    row = ttk.Frame(b, style="Side.TFrame")
    row.pack(anchor="w", pady=2)
    for lab, var, nm in (("X", v["x"], "x"), ("Y", v["y"], "y")):
        L(row, lab).pack(side="left")
        e = ttk.Entry(row, textvariable=var, width=8, name=nm, font=F["mono"])
        e.pack(side="left", padx=(2, 8))
        e.bind("<Return>", ctx.apply_xy)
        e.bind("<FocusOut>", lambda ev: ctx.apply_xy(ev, False), add="+")
    L(b, "이동 단위(px)").pack(anchor="w")
    segment(b, "step", v["step"], [(str(s), f"{s:g}") for s in STEPS], None).pack(anchor="w")
    row = ttk.Frame(b, style="Side.TFrame")
    row.pack(anchor="w", pady=4)
    pad = ttk.Frame(row, style="Side.TFrame")
    pad.pack(side="left")
    for g, d, r, c in (("up", "up", 0, 1), ("left", "left", 1, 0), ("right", "right", 1, 2), ("down", "down", 2, 1)):
        ttk.Button(pad, text=G[g], width=2, padding=(2, 2), style="Tool.TButton", name=f"nudge_{d}",
                   command=lambda d=d: ctx.nudge(d)).grid(row=r, column=c, padx=1, pady=1)
    ttk.Button(row, text="격자 초기화", style="Tool.TButton", command=ctx.reset, name="reset").pack(side="left", padx=12)
    L(b, "선 굵기(px)").pack(anchor="w")
    segment(b, "line", v["line"], [(str(n), str(n)) for n in LINES], ctx.set_line).pack(anchor="w")
    for text, nm in (("프로젝터에 점/선 표시", "overlay"), ("검정 배경", "black")):
        ttk.Checkbutton(b, text=text, variable=v[nm], command=ctx.flags, name=nm).pack(anchor="w")

    # ---- 내용 ----
    b = secs["content"].body
    row = ttk.Frame(b, style="Side.TFrame")
    row.pack(anchor="w", pady=4)
    ttk.Button(row, text="파일…", style="Tool.TButton", command=ctx.choose_file, name="file").pack(side="left")
    mb = ttk.Menubutton(row, text=f"최근 {G['arrow']}", name="recent_media")
    mb.pack(side="left", padx=4)
    mb.configure(menu=ctx.recent_menu(mb))
    row = ttk.Frame(b, style="Side.TFrame")  # own row: four buttons do not fit the narrow inspector
    row.pack(anchor="w", pady=(0, 4))
    ttk.Button(row, text="창…", style="Tool.TButton", command=ctx.window_pick, name="window_pick").pack(side="left")
    ttk.Button(row, text="월페이퍼…", style="Tool.TButton", command=ctx.we_pick, name="we_pick").pack(side="left", padx=4)
    ttk.Label(b, textvariable=v["clip"], style="Dim.TLabel", wraplength=scale(250), justify="left", name="clip_info").pack(anchor="w")

    # ---- 보정 ----
    b = secs["look"].body
    r = 0
    for key, label, lo, hi, d in (("brightness", "밝기", 0, 2, 1.0), ("contrast", "대비", 0, 2, 1.0),
                                  ("gamma", "감마", 0.4, 2.5, 1.0), ("opacity", "불투명", 0, 1, 1.0)):
        slider(ctx, b, r, key, label, lo, hi, d, lambda p, k=key: getattr(p.look, k), lambda p, x, k=key: setattr(p.look, k, x))
        r += 1
    row = ttk.Frame(b, style="Side.TFrame")
    row.grid(row=r, column=0, columnspan=3, sticky="w", pady=4)
    lab = L(row, "색조")
    lab.pack(side="left")
    sw = tk.Label(row, width=3, relief="flat", bd=1, name="tint_sw")
    sw.pack(side="left", padx=4)
    ttk.Button(row, text="색상…", style="Tool.TButton", command=ctx.pick_tint, name="tint").pack(side="left")
    for k, text in (("flip_h", "좌우"), ("flip_v", "상하")):
        ttk.Checkbutton(row, text=text, variable=v[k], command=lambda k=k: ctx.set_look(k, v[k].get()), name=k).pack(side="left", padx=(8, 0))
    lab.bind("<Double-Button-1>", lambda e: ctx.set_tint("#ffffff"))
    sw.bind("<Double-Button-1>", lambda e: ctx.set_tint("#ffffff"))
    row = ttk.Frame(b, style="Side.TFrame")
    row.grid(row=r + 1, column=0, columnspan=3, sticky="w")
    L(row, "회전").pack(side="left", padx=(0, 4))
    segment(row, "rot", v["rotate"], [(str(a), f"{a}°") for a in ROTATE],
            lambda: ctx.set_look("rotate", int(v["rotate"].get()))).pack(side="left")
    row = ttk.Frame(b, style="Side.TFrame")
    row.grid(row=r + 2, column=0, columnspan=3, sticky="w", pady=(4, 0))
    L(row, "맞춤").pack(side="left", padx=(0, 4))
    segment(row, "fit", v["fit"], [("stretch", "늘림"), ("contain", "안에"), ("cover", "채움")], lambda: ctx.set_look("fit", v["fit"].get())).pack(side="left")

    def refresh_look():
        p = sel()
        sw.configure(bg=p.look.tint)
        for k in ("flip_h", "flip_v"):
            v[k].set(getattr(p.look, k))
        v["rotate"].set(str(p.look.rotate))
        v["fit"].set(p.look.fit)
    ctx.refreshers.append(refresh_look)

    # ---- 가장자리 ----
    b = secs["edge"].body
    slider(ctx, b, 0, "feather", "페더", 0, 0.25, 0.0, lambda p: p.look.feather, lambda p, x: setattr(p.look, "feather", x), 3)
    for i, (k, t) in enumerate((("l", "왼쪽"), ("t", "위"), ("r", "오른쪽"), ("b", "아래"))):
        slider(ctx, b, i + 1, f"inset_{k}", t, 0, 0.45, 0.0, lambda p, i=i: p.look.inset[i],
               lambda p, x, i=i: p.look.inset.__setitem__(i, x), 3)

    # ---- 시험 무늬 (below 재생) ----
    b = ttk.Frame(media, style="Side.TFrame", padding=PAD)
    b.pack(fill="x")
    L(b, "시험 무늬 / 내용").pack(anchor="w")
    segment(b, "mode", v["mode"], [(i + 1, t) for i, t in enumerate(MODE_BTNS)], ctx.pick_mode, first=1, per_row=3).pack(anchor="w")

    # ---- 재생 ----
    b = secs["play"].body
    row = ttk.Frame(b, style="Side.TFrame")
    row.grid(row=0, column=0, columnspan=3, sticky="w")
    ttk.Button(row, textvariable=v["play"], style="Tool.TButton", command=ctx.toggle_play, name="play").pack(side="left")
    ttk.Button(row, text=f"{G['restart']} 처음부터", style="Tool.TButton", command=ctx.restart, name="restart").pack(side="left", padx=4)
    ttk.Checkbutton(row, text="반복", variable=v["loop"], command=ctx.set_loop, name="loop").pack(side="left")
    slider(ctx, b, 1, "speed", "속도", 0.25, 4.0, 1.0, lambda p: p.speed, ctx.put_speed)
    row = ttk.Frame(b, style="Side.TFrame")
    row.grid(row=2, column=0, columnspan=3, sticky="w", pady=4)
    lab = L(row, "시작(초)")
    lab.pack(side="left")
    e = ttk.Entry(row, textvariable=v["start"], width=8, name="start", font=F["mono"])
    e.pack(side="left", padx=4)
    e.bind("<Return>", ctx.apply_start)
    e.bind("<FocusOut>", lambda ev: ctx.apply_start(ev, False), add="+")
    lab.bind("<Double-Button-1>", lambda ev: (v["start"].set("0"), ctx.apply_start()))

    def refresh_play():
        p = sel()
        v["loop"].set(p.loop)
        v["play"].set(f"{G['pause']} 일시정지" if p.vsrc and p.vsrc.playing else f"{G['play']} 재생")
        if ctx.focus() is not e:
            v["start"].set(f"{p.start:g}")
    ctx.refreshers.append(refresh_play)
    return secs
