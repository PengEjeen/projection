"""Look of the grid_map control panel (docs/ui-design-v2.md section 1): palette, fonts, spacing, glyphs, ttk styles,
Tooltip and the collapsible Section. Imports tkinter, so panel_ui imports this module lazily (grid_map stays GUI-free).
"""
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

PAL = {"bg": "#16181c", "side": "#1e2127", "raised": "#272b33", "hover": "#313743", "pressed": "#3b4250",
       "field": "#121418", "border": "#343a44", "canvas": "#111111", "sel_pt": "#ffd400", "other_pt": "#00ccff",
       "inactive_pt": "#555c66", "text": "#e4e7ec", "dim": "#9aa3af", "faint": "#6b7380", "accent": "#3fa9f5",
       "accent_hover": "#63bbf7", "row_sel": "#24405c", "warn": "#f5b642", "danger": "#ef5350", "danger_bg": "#5a1f22",
       "ok": "#4cc38a"}
GUTTER, PAD, GAP, BTN_PAD = 8, 8, 4, (10, 4)
TOOLBAR_H, STATUS_H = 40, 26  # minimum row heights at 96 dpi; the bars grow with their content
NARROW_W = 1180  # below this window width the toolbar shows glyphs only and the side columns shrink

# Every glyph in one place: a box on the real machine is a one-line change here.
G = {"play": "▶", "pause": "∥", "restart": "⏮", "next": "⏭", "undo": "↶", "redo": "↷", "add": "＋", "duplicate": "⧉",
     "delete": "✕", "up": "▲", "down": "▼", "visible": "●", "hidden": "○", "blackout": "■", "align": "◎",
     "flash": "✦", "warning": "⚠", "saved": "✓", "dirty": "●", "more": "⋯", "arrow": "▾", "help": "?", "open": "▼", "closed": "▶",
     "left": "◀", "right": "▶"}

ASCII = {"play": ">", "pause": "||", "restart": "|<", "next": ">|", "undo": "<-", "redo": "->", "add": "+", "duplicate": "++",
         "delete": "x", "up": "^", "down": "v", "visible": "o", "hidden": "-", "blackout": "#", "align": "(o)", "flash": "*",
         "arrow": "v", "warning": "!", "saved": "ok", "dirty": "*", "more": "...", "left": "<", "right": ">"}
K = [1.0]  # screen scale (dpi / 96), set by apply()


def scale(px):
    """px designed for 96 dpi -> physical px on this screen."""
    return round(px * K[0])


_checked = []  # set after the glyph table was checked against the installed fonts
F = {}  # fonts by role, filled by apply(): body, small, bold, title, mono


def pick_family(families):
    """First installed of Malgun Gothic / Segoe UI, else None (keep the Tk default)."""
    return next((f for f in ("Malgun Gothic", "Segoe UI") if f in families), None)


def _no_focus():
    """Space must never press a focused button: ttk ignores the option database for takefocus, so default it to 0 here."""
    for cls in (ttk.Button, ttk.Radiobutton, ttk.Checkbutton, ttk.Menubutton, ttk.Scale):
        if not getattr(cls.__init__, "_no_focus", False):
            def init(self, *a, __orig=cls.__init__, **kw):
                kw.setdefault("takefocus", 0)
                __orig(self, *a, **kw)
            init._no_focus = True
            cls.__init__ = init


def apply(root):
    """Style the whole app: ttk 'clam' + named styles, named fonts, menu/listbox colours, no focus on buttons."""
    P = PAL
    K[0] = min(max(root.winfo_fpixels("1i") / 96, 0.75), 3.0)
    fams = set(tkfont.families(root))
    fam = pick_family(fams)
    for name in ("TkDefaultFont", "TkTextFont", "TkHeadingFont", "TkMenuFont"):
        tkfont.nametofont(name, root).configure(size=10, **({"family": fam} if fam else {}))
    base = tkfont.nametofont("TkDefaultFont", root).actual()["family"]
    mono = "Consolas" if "Consolas" in fams else tkfont.nametofont("TkFixedFont", root).actual()["family"]
    F.update(body=tkfont.Font(root, family=base, size=10), small=tkfont.Font(root, family=base, size=9),
             bold=tkfont.Font(root, family=base, size=10, weight="bold"),
             title=tkfont.Font(root, family=base, size=12, weight="bold"), mono=tkfont.Font(root, family=mono, size=10))
    if fam is None and not _checked:  # no Windows UI font: replace glyphs no font has (once: measuring them is slow).
        # Tk draws such a glyph as the text \uXXXX, and measures it exactly like one letter.
        m = F["body"].measure("M")
        G.update({k: ASCII[k] for k, g in G.items() if k in ASCII and F["body"].measure(g) == m})
        _checked.append(1)
    root.configure(bg=P["bg"])
    s = ttk.Style(root)
    s.theme_use("clam")
    s.configure(".", background=P["side"], foreground=P["text"], fieldbackground=P["field"], bordercolor=P["border"],
                lightcolor=P["border"], darkcolor=P["border"], troughcolor=P["field"], selectbackground=P["row_sel"],
                selectforeground=P["text"], insertcolor=P["text"], focuscolor=P["side"], font="TkDefaultFont")
    s.map(".", foreground=[("disabled", P["faint"])])
    for st in ("Side.TFrame", "Toolbar.TFrame"):
        s.configure(st, background=P["side"])
    s.configure("Main.TFrame", background=P["bg"])
    s.configure("Dim.TLabel", foreground=P["dim"])
    s.configure("Warn.TLabel", foreground=P["warn"], background=P["bg"], font=F["small"])
    s.configure("Status.TLabel", foreground=P["dim"], background=P["bg"], font=F["small"])
    s.configure("Mono.TLabel", font=F["mono"])
    s.configure("Mono.Status.TLabel", font=F["mono"])
    btn = {"relief": "flat", "borderwidth": 1, "padding": BTN_PAD, "anchor": "center", "width": 0}  # width 0: clam defaults to 11 chars
    s.configure("TButton", background=P["raised"], **btn)
    s.map("TButton", background=[("pressed", P["pressed"]), ("active", P["hover"])])
    s.configure("Tool.TButton", background=P["raised"], **btn)
    s.map("Tool.TButton", background=[("pressed", P["pressed"]), ("active", P["hover"])])
    s.configure("Accent.TButton", background=P["accent"], foreground=P["bg"], **btn)
    s.map("Accent.TButton", background=[("pressed", P["accent_hover"]), ("active", P["accent_hover"])])
    s.configure("Danger.TButton", background=P["danger_bg"], foreground=P["danger"], bordercolor=P["danger"], **btn)
    s.map("Danger.TButton", background=[("active", P["danger_bg"])], foreground=[("active", P["danger"])])
    s.configure("Section.TButton", background=P["raised"], anchor="w", font=F["bold"], padding=(8, 4), relief="flat")
    s.map("Section.TButton", background=[("pressed", P["pressed"]), ("active", P["hover"])])
    s.layout("Seg.TRadiobutton", s.layout("TButton"))  # button look, no indicator
    s.configure("Seg.TRadiobutton", background=P["raised"], padding=(3, 3), anchor="center", **{k: btn[k] for k in ("relief", "borderwidth")})
    s.map("Seg.TRadiobutton", background=[("selected", P["pressed"]), ("pressed", P["pressed"]), ("active", P["hover"])],
          foreground=[("selected", P["accent"])])
    s.configure("TCheckbutton", indicatorbackground=P["field"], indicatorforeground=P["accent"])
    s.map("TCheckbutton", background=[("active", P["side"])], indicatorbackground=[("selected", P["field"])])
    s.configure("TRadiobutton", indicatorbackground=P["field"], indicatorforeground=P["accent"])
    s.configure("TMenubutton", background=P["raised"], relief="flat", padding=BTN_PAD, arrowcolor=P["dim"], width=0)
    s.map("TMenubutton", background=[("active", P["hover"])])
    for w in ("TEntry", "TSpinbox", "TCombobox"):
        s.configure(w, fieldbackground=P["field"], foreground=P["text"], bordercolor=P["border"], arrowcolor=P["dim"],
                    padding=3, insertcolor=P["text"])
        s.map(w, fieldbackground=[("disabled", P["side"]), ("readonly", P["field"])], foreground=[("disabled", P["faint"])])
    s.configure("Treeview", background=P["side"], fieldbackground=P["side"], foreground=P["text"], rowheight=F["body"].metrics("linespace") + 8,
                borderwidth=0)
    s.map("Treeview", background=[("selected", P["row_sel"])], foreground=[("disabled", P["faint"])])  # row colours come from tags
    s.configure("Treeview.Heading", background=P["raised"], foreground=P["dim"], relief="flat")
    s.configure("TScale", background=P["raised"], troughcolor=P["field"], bordercolor=P["border"])
    s.map("TScale", background=[("active", P["hover"])])
    s.configure("Vertical.TScrollbar", background=P["raised"], troughcolor=P["field"], arrowcolor=P["dim"],
                bordercolor=P["border"])
    s.map("Vertical.TScrollbar", background=[("active", P["hover"])])
    s.configure("TSeparator", background=P["border"])
    s.configure("TNotebook", background=P["side"], borderwidth=0, tabmargins=0)
    s.configure("TNotebook.Tab", background=P["raised"], foreground=P["dim"], font=F["bold"], padding=(10, 4))
    s.map("TNotebook.Tab", background=[("selected", P["pressed"]), ("active", P["hover"])], foreground=[("selected", P["accent"])])
    _no_focus()
    for pat, v in (("*Menu.background", P["raised"]), ("*Menu.foreground", P["text"]), ("*Menu.activeBackground", P["hover"]),
                   ("*Menu.activeForeground", P["text"]), ("*Menu.relief", "flat"), ("*Menu.borderWidth", 1),
                   ("*Listbox.background", P["field"]), ("*Listbox.foreground", P["text"]),
                   ("*Listbox.selectBackground", P["row_sel"]), ("*Listbox.selectForeground", P["text"]),
                   ("*TCombobox*Listbox.background", P["field"]), ("*TCombobox*Listbox.foreground", P["text"]),
                   ("*TCombobox*Listbox.selectBackground", P["row_sel"]), ("*TCombobox*Listbox.selectForeground", P["text"])):
        root.option_add(pat, v)
    return s


class Tooltip:
    """Hover text after `delay` ms. Colours from PAL; hide() on leave/click; destroy() unbinds everything."""
    DELAY = 500

    def __init__(self, widget, text, delay=DELAY):
        self.widget, self.text, self.delay, self._id, self._tw = widget, text, delay, None, None
        self._binds = [(seq, widget.bind(seq, fn, add="+")) for seq, fn in
                       (("<Enter>", self._enter), ("<Leave>", self.hide), ("<ButtonPress>", self.hide))]

    def _enter(self, _=None):
        self.hide()
        self._id = self.widget.after(self.delay, self.show)

    def show(self):
        self._id = None
        if self._tw is not None or not self.widget.winfo_exists():
            return
        P = PAL
        self._tw = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.configure(bg=P["border"])  # 1 px border
        tk.Label(tw, text=self.text, bg=P["raised"], fg=P["text"], font=F.get("small"), padx=6, pady=3, justify="left").pack(padx=1, pady=1)
        tw.wm_geometry(f"+{self.widget.winfo_rootx() + 8}+{self.widget.winfo_rooty() + self.widget.winfo_height() + 4}")

    def hide(self, _=None):
        if self._id is not None:
            self.widget.after_cancel(self._id)
            self._id = None
        if self._tw is not None:
            self._tw.destroy()
            self._tw = None

    def destroy(self):
        self.hide()
        for seq, fid in self._binds:
            try:
                self.widget.unbind(seq, fid)
            except tk.TclError:
                pass
        self._binds = []


def tip(widget, text):
    """The widget's Tooltip; calling it again only changes the text (idempotent)."""
    t = getattr(widget, "_tip", None)
    if t is None:
        t = widget._tip = Tooltip(widget, text)
    t.text = text
    return t


class Section(ttk.Frame):
    """Collapsible block: a header button (name sec_<key>) and a body frame (`.body`) that is packed only while open."""

    def __init__(self, parent, title, key, open=True, on_toggle=None):
        super().__init__(parent, style="Side.TFrame")
        self.title, self.key, self.on_toggle, self.is_open = title, key, None, None
        self.head = ttk.Button(self, style="Section.TButton", command=self.toggle, takefocus=0, name=f"sec_{key}")
        self.body = ttk.Frame(self, style="Side.TFrame", padding=PAD)
        self.head.pack(fill="x", pady=(GAP, 0))
        self.set_open(open)
        self.on_toggle = on_toggle  # not fired for the initial state

    def set_open(self, v):
        v = bool(v)
        if v == self.is_open:
            return
        self.is_open = v
        self.head.configure(text=f"{G['open'] if v else G['closed']} {self.title}")
        self.body.pack(fill="x") if v else self.body.pack_forget()
        if self.on_toggle:
            self.on_toggle(self)

    def toggle(self):
        self.set_open(not self.is_open)
