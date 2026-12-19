"""Pure panel model for grid_map: several independent warp grids on one projector canvas.

No tkinter / glfw / moderngl / cv2 here; panel_ui.py owns the UI and render_gl.py the GL. Draw order = list order
(later panels are on top). Save file: schema 4 JSON; schema 3, 2 and a v1 single-grid file import with defaults.
"""
import json
import math
import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime

BACKUPS = 3  # rolling numbered backups: p.json.bak1 (newest) .. .bak3

import re

import numpy as np

from geom import MODES, SUBDIV, Grid, boundary_indices, eval_patch, grid_layout
from media import WINDOW_PREFIX, is_window
from settings import atomic_write_json

SCHEMA = 4
GROUP_MODES = ("span", "clone")  # one picture across the members / the whole picture on each
OUT_XFORMS = ("none", "mirror_h", "flip_v", "rot180")
FITS = ("stretch", "contain", "cover")
MAX_START = 86400.0  # start offset cap (one day): a huge value would overflow int(start * fps)
CASCADE = 40.0
NEW_INSET = 0.2
MODE_KO = {1: "정렬 격자", 2: "흰색", 3: "컬러바", 4: "물결", 5: "무너짐", 6: "체커", 7: "영상"}
PALETTE = ("#ff6b6b", "#4dd0e1", "#ffd54f", "#81c784", "#ba68c8", "#ff9e57", "#64b5f6", "#f06292")
_BG = (0x11, 0x11, 0x11)


def panel_color(uid, selected):
    """Stable colour per panel id; unselected panels are the same hue dimmed toward the canvas background."""
    c = PALETTE[uid % len(PALETTE)]
    if selected:
        return c
    rgb = [int(int(c[i:i + 2], 16) * 0.45 + b * 0.55) for i, b in zip((1, 3, 5), _BG)]
    return "#%02x%02x%02x" % tuple(rgb)


def point_in_polygon(x, y, poly):
    """Even-odd ray cast; poly is [n, 2]."""
    xs, ys = poly[:, 0], poly[:, 1]
    xn, yn = np.roll(xs, -1), np.roll(ys, -1)
    straddle = (ys > y) != (yn > y)
    with np.errstate(divide="ignore", invalid="ignore"):
        xc = xs + (y - ys) * (xn - xs) / (yn - ys)
    return bool(np.count_nonzero(straddle & (x < xc)) % 2)


def _num(d, key, lo, hi, what, default):
    """Number in d[key] clamped to [lo, hi]; a missing key gives default, a non-number is refused."""
    if key not in d:
        return default
    v = d[key]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f"{what}: bad {key} {v!r} (must be a finite number)")
    return float(min(max(v, lo), hi))


def _choice(d, key, options, what, default):
    v = d.get(key, default)
    if isinstance(v, bool) or v not in options:
        raise ValueError(f"{what}: bad {key} {v!r} (must be one of {', '.join(map(str, options))})")
    return v


def _bool(d, key, what, default):
    v = d.get(key, default)
    if not isinstance(v, bool):
        raise ValueError(f"{what}: bad {key} {v!r} (must be true or false)")
    return v


@dataclass
class Look:
    """Per-panel picture adjustments (see docs/ui-design-v2.md section 6)."""
    brightness: float = 1.0
    contrast: float = 1.0
    gamma: float = 1.0
    opacity: float = 1.0
    tint: str = "#ffffff"
    flip_h: bool = False
    flip_v: bool = False
    rotate: int = 0
    fit: str = "stretch"
    feather: float = 0.0
    inset: list = field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])  # left, top, right, bottom

    def to_dict(self):
        return {**self.__dict__, "inset": list(self.inset)}

    @classmethod
    def from_dict(cls, d, what="look"):
        if d is None:
            return cls()
        if not isinstance(d, dict):
            raise ValueError(f"{what}: look is not an object")
        tint = d.get("tint", "#ffffff")
        if not isinstance(tint, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", tint):
            raise ValueError(f"{what}: bad tint {tint!r} (must be #rrggbb)")
        rot = d.get("rotate", 0)
        if isinstance(rot, bool) or not isinstance(rot, int) or rot not in (0, 90, 180, 270):
            raise ValueError(f"{what}: bad rotate {rot!r} (must be one of 0, 90, 180, 270)")
        inset = d.get("inset", [0, 0, 0, 0])
        if not isinstance(inset, list) or len(inset) != 4:
            raise ValueError(f"{what}: bad inset {inset!r} (must be a list of 4 numbers)")
        return cls(_num(d, "brightness", 0, 2, what, 1.0), _num(d, "contrast", 0, 2, what, 1.0),
                   _num(d, "gamma", 0.4, 2.5, what, 1.0), _num(d, "opacity", 0, 1, what, 1.0), tint.lower(),
                   _bool(d, "flip_h", what, False), _bool(d, "flip_v", what, False), rot,
                   _choice(d, "fit", FITS, what, "stretch"), _num(d, "feather", 0, 0.25, what, 0.0),
                   [_num({"inset": v}, "inset", 0, 0.45, what, 0.0) for v in inset])


class Media:
    """Decoder and texture, shared by the panels of a group; the last user to drop it closes them."""

    def __init__(self):
        self.clip = self.vsrc = self.tex = None
        self.vnew, self.shown, self.users = False, -1, 1

    def drop(self):
        self.users -= 1
        if self.users > 0:
            return
        if self.clip is not None:
            self.clip.close()
        if self.tex is not None:
            self.tex.release()
        self.clip = self.vsrc = self.tex = None


def _media(name):
    return property(lambda p: getattr(p.media, name), lambda p, v: setattr(p.media, name, v))


class Panel:
    clip, vsrc, tex, vnew, shown = map(_media, ("clip", "vsrc", "tex", "vnew", "shown"))

    def __init__(self, name, grid, mode=1, video=None, loop=True, visible=True, uid=0,
                 look=None, speed=1.0, start=0.0, playlist=None):
        self.name, self.grid, self.mode, self.video, self.loop, self.visible, self.uid = \
            name, grid, mode, video, loop, visible, uid
        self.look, self.speed, self.start, self.playlist = look or Look(), speed, start, list(playlist or [])
        self.needs_attach = False  # set by PanelSet.restore: the UI must (re)load this panel's video
        self.lost = False  # a failed replacement left this panel without its media
        self.group = None  # id in PanelSet.groups
        # runtime state owned by grid_map (not saved): decoded clip/pacing/texture (self.media), GL objects
        self.media, self.gl, self.dirty = Media(), None, True
        self._bounds = None  # (points key, mesh min, mesh max)

    def detach(self):
        """Stop using the current media (closed if nobody else does)."""
        self.media.drop()
        self.media = Media()

    def join(self, media):
        if media is not self.media:
            self.media.drop()
            media.users += 1
            self.media = media

    def copy_shared(self, src, span):
        """The fields all members of a group have in common (span: also how the picture is turned and fitted)."""
        self.mode, self.video, self.loop, self.speed, self.start = src.mode, src.video, src.loop, src.speed, src.start
        if span:
            for k in ("rotate", "flip_h", "flip_v", "fit"):
                setattr(self.look, k, getattr(src.look, k))

    def outline(self):
        g = self.grid
        verts, _, _ = eval_patch(g.points)
        return verts[boundary_indices((g.rows - 1) * SUBDIV + 1, (g.cols - 1) * SUBDIV + 1)]

    def bounds(self):
        """(min xy, max xy) of the warped mesh; re-evaluated only when the points changed (asked every frame)."""
        pts = self.grid.points
        key = (pts.shape, pts.tobytes())
        if self._bounds is None or self._bounds[0] != key:
            v = eval_patch(pts)[0]
            self._bounds = (key, v.min(0), v.max(0))
        return self._bounds[1:]

    def contains(self, x, y):
        return point_in_polygon(x, y, self.outline())

    def label(self):
        if self.mode == 7 and self.video:
            if is_window(self.video):
                return self.video[len(WINDOW_PREFIX):]
            return os.path.basename(self.video.replace("\\", "/"))
        return MODE_KO[self.mode]

    def to_dict(self):
        g = self.grid
        return {"name": self.name, "cols": g.cols, "rows": g.rows, "points": g.points.reshape(-1, 2).tolist(),
                "mode": self.mode, "video": self.video, "loop": self.loop, "visible": self.visible, "corner_only": g.corner_only,
                "look": self.look.to_dict(), "speed": self.speed, "start": self.start, "playlist": list(self.playlist),
                "group": self.group}


def _int(d, key, lo, hi, what):
    v = d.get(key)
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError(f"{what}: bad {key} {v!r} (must be an integer {lo}..{hi})")
    return v


def _points(raw, cols, rows, what):
    try:
        pts = np.array(raw, dtype=float)
    except (ValueError, TypeError):
        raise ValueError(f"{what}: bad points array")
    if pts.shape != (cols * rows, 2):
        raise ValueError(f"{what}: bad points array (need {cols * rows} x,y pairs, got shape {pts.shape})")
    if not np.isfinite(pts).all():
        raise ValueError(f"{what}: points contain NaN/inf (not finite)")
    return pts.reshape(rows, cols, 2)


class PanelSet:
    def __init__(self, w, h, max_panels=6, cols=5, rows=4):
        self.w, self.h, self.max_panels, self.cols, self.rows = w, h, max_panels, cols, rows
        self.panels, self.sel, self._uid, self._baked = [], 0, 0, False
        self.groups, self._gid = {}, 0  # id -> {"name", "mode"}; members are contiguous in self.panels
        self.glob = {"out_xform": "none", "master": 1.0}  # the file's "global" block

    @property
    def selected(self):
        return self.panels[self.sel] if self.panels else None

    def _new_uid(self):
        self._uid += 1
        return self._uid - 1

    def _name(self, base):
        if base is None:
            n = 1
            while f"Panel {n}" in names(self):
                n += 1
            return f"Panel {n}"
        name, n = base, 2
        while name in names(self):
            name, n = f"{base} {n}", n + 1
        return name

    def _room(self):
        if len(self.panels) >= self.max_panels:
            raise ValueError(f"최대 {self.max_panels}개까지 만들 수 있음 (--max-panels)")

    def _insert(self, i, p):
        self.panels.insert(i, p)
        self.sel = i
        return p

    def add(self, cols=None, rows=None):
        self._room()
        g = Grid(self.w, self.h, cols or self.cols, rows or self.rows)
        pts = grid_layout(self.w, self.h, g.cols, g.rows, NEW_INSET)
        off = CASCADE * len(self.panels)
        g.points = pts + (min(off, self.w - pts[..., 0].max()), min(off, self.h - pts[..., 1].max()))
        return self._insert(len(self.panels), Panel(self._name(None), g, uid=self._new_uid()))

    def remove(self, i=None):
        """Remove panel i (default selected) and return it so the caller can release its resources."""
        i = self.sel if i is None else i
        if not 0 <= i < len(self.panels):
            raise IndexError("no such panel")
        p = self.panels.pop(i)
        self.sel = max(min(self.sel - (i < self.sel), len(self.panels) - 1), 0)
        self._dissolve()
        return p

    def duplicate(self, i=None):
        self._room()
        i = self.sel if i is None else i
        src = self.panels[i]
        g = Grid(self.w, self.h, src.grid.cols, src.grid.rows)
        g.corner_only = src.grid.corner_only
        pts = src.grid.points
        g.points = pts + (min(CASCADE, self.w - pts[..., 0].max()), min(CASCADE, self.h - pts[..., 1].max()))
        p = Panel(self._name(f"{src.name} 사본"), g, src.mode, src.video, src.loop, src.visible, self._new_uid(),
                  Look.from_dict(src.look.to_dict(), "duplicate"), src.speed, src.start, src.playlist)
        if src.group is not None:
            p.group = src.group
            p.join(src.media)
        return self._insert(i + 1, p)

    def move(self, d, i=None):
        """Move panel i (default selected) one step d (+1 = later = on top). A grouped panel stays inside its group;
        another panel jumps over a whole group. Returns its new index, unchanged when refused."""
        i = self.sel if i is None else i
        j = i + d
        if not 0 <= j < len(self.panels):
            return i
        p, q = self.panels[i], self.panels[j]
        if p.group is not None:
            if q.group != p.group:
                return i
        elif q.group is not None:
            j = i + d * len(self.members(q.group))
        keep = self.selected
        self.panels.insert(j, self.panels.pop(i))
        self.sel = self.panels.index(keep)
        return j

    def move_group(self, gid, d):
        """Move a whole group past its neighbour (a panel or a group). Returns the index of its first member."""
        block = self.members(gid)
        i = self.panels.index(block[0])
        j = i + len(block) if d > 0 else i - 1
        if not 0 <= j < len(self.panels):
            return i
        g = self.panels[j].group
        step = len(self.members(g)) if g is not None else 1
        keep = self.selected
        del self.panels[i:i + len(block)]
        i += step if d > 0 else -step
        self.panels[i:i] = block
        self.sel = self.panels.index(keep)
        return i

    # ---- groups ----

    def members(self, gid):
        return [p for p in self.panels if gid is not None and p.group == gid]

    def join_groups(self):
        """Members of a group always share one media holder, also when there is nothing to play."""
        for gid in self.groups:
            m = self.members(gid)
            src = next((p for p in m if p.clip is not None), m[0])
            for p in m:
                p.join(src.media)

    def _dissolve(self):
        """A group of one is no group."""
        for gid in list(self.groups):
            m = self.members(gid)
            if len(m) < 2:
                for p in m:
                    p.group = None
                del self.groups[gid]

    def make_group(self, indices, mode="span"):
        """Group panels (the first one's media and settings win) and put them together at the lowest index."""
        idx = list(dict.fromkeys(indices))
        if len(idx) < 2 or not all(0 <= i < len(self.panels) for i in idx):
            raise ValueError("묶으려면 투사면을 2개 이상 고르세요")
        if mode not in GROUP_MODES:
            raise ValueError(f"알 수 없는 묶음 방식: {mode}")
        chosen = [self.panels[i] for i in sorted(idx)]
        first = self.panels[idx[0]]
        rest = [p for p in self.panels if p not in chosen]
        at = min(idx)
        while 0 < at < len(rest) and rest[at - 1].group is not None and rest[at - 1].group == rest[at].group:
            at -= 1  # never split another group
        self.panels = rest[:at] + chosen + rest[at:]
        gid, self._gid = self._gid, self._gid + 1
        used = {g["name"] for g in self.groups.values()}
        name = next(n for n in (f"묶음 {chr(c)}" for c in range(ord("A"), ord("Z") + 1)) if n not in used)
        for p in chosen:
            p.group = gid
        self.groups[gid] = {"name": name, "mode": mode}
        self._dissolve()
        for p in self.panels:
            if p.group != gid and p.media is first.media:  # left behind by a member that moved here
                p.detach()
                p.needs_attach = True
        self.share(first)
        self.join_groups()  # those left behind share one holder too
        self.sel = self.panels.index(first)
        return gid

    def ungroup(self, gid):
        """Dissolve a group. All but the first member get needs_attach: each needs a decoder of its own again."""
        for k, p in enumerate(self.members(gid)):
            p.group = None
            p.needs_attach = p.needs_attach or k > 0
            p.dirty = True
        del self.groups[gid]

    def set_group_mode(self, gid, mode):
        if mode not in GROUP_MODES:
            raise ValueError(f"알 수 없는 묶음 방식: {mode}")
        self.groups[gid]["mode"] = mode
        m = self.members(gid)
        self.share(self.selected if self.selected in m else m[0])

    def share(self, p):
        """Give p's shared settings and media to the rest of its group (call after changing them)."""
        if p.group is None:
            return
        span = self.groups[p.group]["mode"] == "span"
        for q in self.members(p.group):
            if q is not p:
                q.copy_shared(p, span)
                q.join(p.media)
            q.dirty = True

    def span_box(self, gid):
        """(x0, y0, x1, y1) around the warped mesh of every member, hidden ones too."""
        lo, hi = zip(*(p.bounds() for p in self.members(gid)))
        return (*np.min(lo, 0).tolist(), *np.max(hi, 0).tolist())

    def select(self, i):
        if not 0 <= i < len(self.panels):
            raise IndexError("no such panel")
        self.sel = i

    def rename(self, i, name):
        name = name.strip()
        if not name:
            raise ValueError("이름이 비어 있음")
        if any(p.name == name for k, p in enumerate(self.panels) if k != i):
            raise ValueError(f"이미 있는 이름: {name}")
        self.panels[i].name = name

    def set_visible(self, i, visible):
        self.panels[i].visible = bool(visible)

    def hit(self, x, y):
        """Index of the top-most visible panel whose outline contains (x, y), else None."""
        for i in range(len(self.panels) - 1, -1, -1):
            if self.panels[i].visible and self.panels[i].contains(x, y):
                return i
        return None

    def replace(self, other):
        """Take over other's panels (e.g. after a load); returns the old panels to release."""
        old = self.panels
        self.panels, self.sel, self.glob = other.panels, other.sel, dict(other.glob)
        self._uid = max(self._uid, other._uid)  # an id of the old panels is never handed out again
        self.groups, self._gid = other.groups, max(self._gid, other._gid)
        return old

    # ---- save / load (schema 4; schema 3, 2 and a file without 'schema' (old single grid) load with defaults) ----

    def to_dict(self):
        return {"schema": SCHEMA, "screen": [self.w, self.h], "saved": datetime.now().isoformat(timespec="seconds"),
                "global": dict(self.glob), "selected": self.sel, "panels": [p.to_dict() for p in self.panels],
                "groups": [{"id": k, **self.groups[k]} for k in sorted(self.groups)]}

    @classmethod
    def from_dict(cls, d, w, h, max_panels=6):
        if not isinstance(d, dict):
            raise ValueError("not a JSON object")
        schema = d.get("schema")
        if isinstance(schema, int) and not isinstance(schema, bool) and schema > SCHEMA:
            raise ValueError(f"file is schema {schema}, written by a newer version of this program (this one reads up to {SCHEMA})")
        if schema not in (None, 2, 3, SCHEMA):
            raise ValueError(f"unknown schema {schema!r}")
        screen = d.get("screen")
        if screen != [w, h]:
            raise ValueError(f"screen size mismatch: file {screen}, running {w}x{h}")
        raw = d.get("panels") if schema else [{"name": "Panel 1", "cols": d.get("cols"), "rows": d.get("rows"),
                                               "points": d.get("points"), "mode": 1, "loop": True, "visible": True}]
        if not isinstance(raw, list) or not raw:
            raise ValueError("panels: missing or empty list")
        if len(raw) > max_panels:
            raise ValueError(f"file has {len(raw)} panels, max is {max_panels} (--max-panels)")
        ps = cls(w, h, max_panels)
        g = d.get("global", {})
        if not isinstance(g, dict):
            raise ValueError("global: not an object")
        ps.glob = {"out_xform": _choice(g, "out_xform", OUT_XFORMS, "global", "none"),
                   "master": _num(g, "master", 0, 1, "global", 1.0)}
        groups = d.get("groups", [])
        if not isinstance(groups, list):
            raise ValueError("groups: not a list")
        for gr in groups:
            if not isinstance(gr, dict):
                raise ValueError("group: not an object")
            gid, name = gr.get("id"), gr.get("name")
            if type(gid) is not int or gid < 0 or gid in ps.groups:
                raise ValueError(f"group: bad or duplicate id {gid!r}")
            if not isinstance(name, str) or not name.strip():
                raise ValueError(f"group {gid}: bad name {name!r}")
            ps.groups[gid] = {"name": name, "mode": _choice(gr, "mode", GROUP_MODES, f"group {gid}", None)}
        ps._gid = max(ps.groups, default=-1) + 1
        uids = []
        for k, r in enumerate(raw):
            what = f"panel {k + 1}"
            if not isinstance(r, dict):
                raise ValueError(f"{what}: not an object")
            name = r.get("name")
            if not isinstance(name, str) or not name.strip():
                raise ValueError(f"{what}: bad name {name!r}")
            if name in names(ps):
                raise ValueError(f"{what}: duplicate name {name!r}")
            cols, rows = _int(r, "cols", 2, 9, what), _int(r, "rows", 2, 9, what)
            pg = Grid(w, h, cols, rows)
            pg.points = _points(r.get("points"), cols, rows, what)
            mode = _int(r, "mode", 1, max(MODES), what)
            video = r.get("video")
            if video is not None and not isinstance(video, str):
                raise ValueError(f"{what}: bad video {video!r}")
            loop, visible = r.get("loop"), r.get("visible")
            corner = r.get("corner_only", False)  # absent in older schema-2 files
            for key, v in (("loop", loop), ("visible", visible), ("corner_only", corner)):
                if not isinstance(v, bool):
                    raise ValueError(f"{what}: bad {key} {v!r}")
            pg.corner_only = corner  # points are saved as they were; no re-interpolation
            playlist = r.get("playlist", [])
            if not isinstance(playlist, list) or not all(isinstance(x, str) for x in playlist):
                raise ValueError(f"{what}: bad playlist (must be a list of strings)")
            uid = r.get("uid")  # only snapshots carry it
            if uid is not None and (isinstance(uid, bool) or not isinstance(uid, int) or uid < 0 or uid in uids):
                raise ValueError(f"{what}: bad or duplicate uid {uid!r}")
            uids.append(uid)
            ps.panels.append(Panel(name, pg, mode, video, loop, visible, uid, Look.from_dict(r.get("look"), what),
                                   _num(r, "speed", 0.25, 4, what, 1.0), _num(r, "start", 0, MAX_START, what, 0.0), playlist))
            group = r.get("group")
            if group is not None and (type(group) is not int or group not in ps.groups):
                raise ValueError(f"{what}: bad group {group!r}")
            ps.panels[-1].group = group
        for gid, info in ps.groups.items():
            at = [k for k, p in enumerate(ps.panels) if p.group == gid]
            if len(at) < 2 or at[-1] - at[0] != len(at) - 1:
                raise ValueError(f"group {gid}: needs 2 or more members next to each other")
            for k in at[1:]:
                ps.panels[k].copy_shared(ps.panels[at[0]], info["mode"] == "span")
        ps.join_groups()
        used = {u for u in uids if u is not None}
        for p in ps.panels:
            while p.uid is None:
                p.uid = ps._new_uid()
                if p.uid in used:
                    p.uid = None
            used.add(p.uid)
        ps._uid = max(ps._uid, max(used) + 1)
        sel = d.get("selected", 0)
        if isinstance(sel, bool) or not isinstance(sel, int):
            raise ValueError(f"bad selected {sel!r}")
        ps.sel = min(max(sel, 0), len(ps.panels) - 1)
        return ps

    # ---- snapshot / restore (undo and autosave) ----

    def snapshot(self):
        """Plain JSON-able dict: to_dict plus uid per panel; no timestamp, so equal states compare equal."""
        d = self.to_dict()
        del d["saved"]
        for p, pd in zip(self.panels, d["panels"]):
            pd["uid"] = p.uid
        return d

    def restore(self, snap):
        """Make this set equal to snap. Panels (and their Grid objects) are matched by uid and kept; missing ones
        are recreated, others dropped. A changed video or a recreated panel gets needs_attach = True.
        Returns the dropped panels so the caller can release their resources. Raises ValueError (nothing changed)."""
        new = PanelSet.from_dict(snap, self.w, self.h, max(self.max_panels, len(snap.get("panels", ()))))
        have = {p.uid: p for p in self.panels}
        out = []
        for n in new.panels:
            p = have.pop(n.uid, None)
            if p is None:
                n.detach()  # not the holder it shares with panels of `new` that are thrown away
                n.needs_attach = True
                out.append(n)
                continue
            g, ng = p.grid, n.grid
            if (g.cols, g.rows) != (ng.cols, ng.rows):
                g.cols, g.rows, g.sel = ng.cols, ng.rows, 0
            g.points, g.corner_only, g._drag = ng.points, ng.corner_only, None
            g.keep_selectable()
            p.dirty = True
            lost = p.lost and p.clip is None  # try again for the media a failed replacement dropped
            p.needs_attach = p.needs_attach or p.video != n.video or p.group != n.group or lost
            p.group = n.group
            p.name, p.mode, p.video, p.loop, p.visible = n.name, n.mode, n.video, n.loop, n.visible
            p.look, p.speed, p.start, p.playlist = n.look, n.speed, n.start, n.playlist
            out.append(p)
        self.panels, self.sel, self.glob, self.groups = out, new.sel, new.glob, new.groups
        self._uid, self._gid = max(self._uid, new._uid), max(self._gid, new._gid)
        for p in out:  # a group may be drawn before attach_pending runs: one holder per group already now
            if p.needs_attach:
                p.detach()
        self.join_groups()
        return list(have.values())

    def save(self, path):
        """Write the file. Overwritten content is kept: .bak once per session (the file as this session found it),
        plus up to BACKUPS numbered generations, rotated only when the content really changes."""
        new = self.to_dict()
        if os.path.exists(path):
            if not self._baked:
                shutil.copy2(path, path + ".bak")
            if _differs(path, new):
                for k in range(BACKUPS, 1, -1):
                    if os.path.exists(f"{path}.bak{k - 1}"):
                        os.replace(f"{path}.bak{k - 1}", f"{path}.bak{k}")
                shutil.copy2(path, path + ".bak1")
        atomic_write_json(path, new)
        self._baked = True

    @classmethod
    def load(cls, path, w, h, max_panels=6):
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except FileNotFoundError:
            raise ValueError(f"file not found: {path}")
        except (OSError, ValueError) as e:
            raise ValueError(f"cannot read {path}: {e}")
        try:
            return cls.from_dict(d, w, h, max_panels)
        except ValueError as e:
            raise ValueError(f"{path}: {e}")


def _differs(path, new):
    """True unless the saved file holds the same panels as `new` (the 'saved' timestamp is ignored)."""
    try:
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
        return {k: v for k, v in old.items() if k != "saved"} != {k: v for k, v in new.items() if k != "saved"}
    except (OSError, ValueError, AttributeError):
        return True


def names(ps):
    return [p.name for p in ps.panels]
