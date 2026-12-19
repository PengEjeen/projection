"""grid_map persistence: app home dir, atomic JSON writes, autosave + rolling backups, settings.json.
Pure (stdlib only); the UI decides when to call it. Nothing here raises on a bad settings file.
"""
import json
import os
import re
import tempfile
import time

KEEP_BACKUPS = 20
MAX_RECENT = 10
TABS = ("tab_fit", "tab_media", "tab_look")  # control panel pages, first = default
_STAMP = "%Y%m%d_%H%M%S"


def _is_nt():
    return os.name == "nt"


def app_home():
    """%LOCALAPPDATA%\\grid_map on Windows, ~/.local/share/grid_map elsewhere; env GRID_MAP_HOME overrides (tests)."""
    env = os.environ.get("GRID_MAP_HOME")
    if env:
        return env
    if _is_nt():
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "grid_map")
    return os.path.join(os.path.expanduser("~"), ".local", "share", "grid_map")


def atomic_write_json(path, obj):
    """Write to a temp file in the same dir, then os.replace (3 tries, 100 ms apart, for antivirus locks).
    On any failure no .tmp is left and the old file is untouched."""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)  # NaN/inf: fail, never write
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(3):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(0.1)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


class Autosaver:
    """due(now) is true `delay` seconds after the LAST mark_dirty, and only while dirty."""

    def __init__(self, delay=2.0):
        self.delay, self._dirty_at = delay, None

    def mark_dirty(self, now):
        self._dirty_at = now

    def due(self, now):
        return self._dirty_at is not None and now - self._dirty_at >= self.delay

    def mark_saved(self):
        self._dirty_at = None


def _backups(directory, prefix):
    """Backup file names (prefix_YYYYmmdd_HHMMSS[.json]) newest first; other files are ignored."""
    rx = re.compile(re.escape(prefix) + r"_\d{8}_\d{6}(\.json)?$")
    try:
        return sorted((n for n in os.listdir(directory) if rx.match(n)), reverse=True)
    except OSError:
        return []


def rotate_backups(directory, prefix, keep=KEEP_BACKUPS):
    for n in _backups(directory, prefix)[keep:]:
        try:
            os.remove(os.path.join(directory, n))
        except OSError:
            pass


def _tag(w, h):
    return f"autosave_{w}x{h}"  # one file family per projector size: sizes never touch each other


def write_autosave(snapshot, w, h, home=None, now=None):
    """autosave_<w>x<h>.json (atomic) plus a timestamped copy in <home>/backups, rotated to the newest 20."""
    home = home or app_home()
    now = time.time() if now is None else now
    atomic_write_json(os.path.join(home, _tag(w, h) + ".json"), snapshot)
    bdir = os.path.join(home, "backups")
    atomic_write_json(os.path.join(bdir, f"{_tag(w, h)}_{time.strftime(_STAMP, time.localtime(now))}.json"), snapshot)
    rotate_backups(bdir, _tag(w, h))


def other_resolutions(home, w, h):
    """['1920x1080', ...]: sizes that have an autosave here besides w x h (never used, only reported)."""
    try:
        found = {m[1] for m in map(re.compile(r"autosave_(\d+x\d+)\.json$").match, os.listdir(home)) if m}
    except OSError:
        return []
    return sorted(found - {f"{w}x{h}"})


def _read_valid(path, validate):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and validate(d) else None
    except Exception:  # corrupt json, bad encoding, validator raising: all mean "not usable"
        return None


def _reject(path):
    try:
        os.replace(path, path + ".rejected")  # never delete the user's data
    except OSError:
        pass


def load_best_autosave(home, w, h, validate):
    """-> (dict, source_path) or None, for screen size w x h. A corrupt/invalid autosave file is renamed to
    .rejected, then the newest valid backup is tried. validate(dict) returns truthy or raises.
    The old unsized autosave.json is used (never renamed) only when no sized file exists and it was saved at w x h."""
    main = os.path.join(home, _tag(w, h) + ".json")
    bdir = os.path.join(home, "backups")
    fresh = not os.path.exists(main) and not _backups(bdir, _tag(w, h))
    if os.path.isfile(main):
        d = _read_valid(main, validate)
        if d is not None:
            return d, main
        _reject(main)
    for n in _backups(bdir, _tag(w, h)):
        d = _read_valid(os.path.join(bdir, n), validate)
        if d is not None:
            return d, os.path.join(bdir, n)
    old = os.path.join(home, "autosave.json")
    if fresh and os.path.isfile(old):
        d = _read_valid(old, lambda x: x.get("screen") == [w, h] and validate(x))
        if d is not None:
            return d, old
    return None


def choose_startup_source(load_flag, autosave_ok, file_exists):
    """Priority: explicit --load > valid autosave > existing saved file > default.
    (load_flag, autosave_ok, file_exists) -> 'file' | 'autosave' | 'file' | 'default'."""
    if load_flag:
        return "file"
    if autosave_ok:
        return "autosave"
    return "file" if file_exists else "default"


def push_recent(recent, path, limit=MAX_RECENT):
    return ([path] + [p for p in recent if p != path])[:limit]


def filter_existing(paths):
    return [p for p in paths if os.path.exists(p)]


_GEOM = re.compile(r"(\d+)x(\d+)([+-]\d+)([+-]\d+)$")


def clean_geometry(g):
    """'WxH+X+Y' clamped to sane values, else None."""
    m = _GEOM.match(g) if isinstance(g, str) else None
    if not m:
        return None
    w, h = min(max(int(m[1]), 200), 8000), min(max(int(m[2]), 150), 5000)
    x, y = (min(max(int(m[i]), -20000), 20000) for i in (3, 4))
    return f"{w}x{h}{x:+d}{y:+d}"


def _defaults():
    return {"geometry": None, "sections": {}, "last_dirs": {"media": "", "panels": ""},
            "recent": [], "first_run_done": False, "tab": TABS[0]}


def load_settings(home=None):
    """settings.json -> dict with every known key valid; unknown keys kept; corrupt file -> .rejected + defaults."""
    path = os.path.join(home or app_home(), "settings.json")
    out, raw = _defaults(), {}
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                raise ValueError("not an object")
        except Exception:
            raw = {}
            _reject(path)
    out.update({k: v for k, v in raw.items() if k not in out})
    out["geometry"] = clean_geometry(raw.get("geometry"))
    if isinstance(raw.get("sections"), dict):
        out["sections"] = {str(k): v for k, v in raw["sections"].items() if isinstance(v, bool)}
    if isinstance(raw.get("last_dirs"), dict):
        for k in out["last_dirs"]:
            if isinstance(raw["last_dirs"].get(k), str):
                out["last_dirs"][k] = raw["last_dirs"][k]
    if isinstance(raw.get("recent"), list):
        r = []
        for p in raw["recent"]:
            if isinstance(p, str) and p not in r:
                r.append(p)
        out["recent"] = r[:MAX_RECENT]
    out["first_run_done"] = raw.get("first_run_done") is True
    if raw.get("tab") in TABS:
        out["tab"] = raw["tab"]
    return out


def save_settings(home, d):
    """-> True when written; never raises (settings are a convenience, not data)."""
    try:
        atomic_write_json(os.path.join(home or app_home(), "settings.json"), d)
        return True
    except Exception:
        return False
