"""Installed Wallpaper Engine items and the command that opens one in a window. Workshop files are untrusted."""
import glob
import hashlib
import json
import os
import re
import subprocess

from media import VIDEO_EXTS, VideoError

APP = os.path.join("steamapps", "common", "wallpaper_engine")
# (folder, id prefix). Local and default folder names can repeat (also across libraries), so their ids carry a
# path hash; a workshop number is the same item everywhere
ITEM_DIRS = ((os.path.join("steamapps", "workshop", "content", "431960"), ""),
             (os.path.join(APP, "projects", "myprojects"), "mine-"),
             (os.path.join(APP, "projects", "defaultprojects"), "default-"))
WE_MISSING = "Wallpaper Engine을 찾을 수 없습니다. Steam에서 설치되어 있는지 확인하세요"


def _steam_path():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            return os.path.normpath(winreg.QueryValueEx(k, "SteamPath")[0])
    except (ImportError, OSError):
        return os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Steam")


def library_roots(steam=None):
    """The Steam folder and every further library listed in its libraryfolders.vdf."""
    steam = steam or _steam_path()
    try:
        with open(os.path.join(steam, "steamapps", "libraryfolders.vdf"), encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        text = ""
    more = [os.path.normpath(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]*)"', text) if p]
    return list({os.path.normcase(p): p for p in [steam] + more}.values())


def _read_item(folder, prefix):
    try:
        with open(os.path.join(folder, "project.json"), encoding="utf-8-sig") as f:
            d = json.load(f)
        kind = d["type"].lower()
        title = d.get("title")
        name = os.path.basename(folder)
        wid = name
        if prefix:
            wid = f"{prefix}{name}-{hashlib.sha1(os.path.normcase(folder).encode('utf-8', 'replace')).hexdigest()[:8]}"
        item = {"id": wid, "title": title if isinstance(title, str) and title else name, "type": kind,
                "path": os.path.join(folder, "project.json")}
        if kind == "video":
            path = os.path.normpath(os.path.join(folder, d["file"]))
            inside = path.startswith(os.path.normpath(folder) + os.sep)
            if not (inside and path.lower().endswith(VIDEO_EXTS) and os.path.isfile(path)):
                return None
            item["path"] = path
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None
    # "application" wallpapers are programs: never started from here
    return item if kind in ("video", "scene", "web") else None


def find_items(roots=None):
    """[{id, title, type: video|scene|web, path}] sorted by title; path is the video file, else project.json."""
    found = {}
    for root in library_roots() if roots is None else roots:
        for sub, prefix in ITEM_DIRS:
            for folder in glob.glob(os.path.join(glob.escape(os.path.join(root, sub)), "*")):
                item = _read_item(folder, prefix)
                if item:
                    found.setdefault(item["id"], item)  # the same item in two libraries: the first wins
    return sorted(found.values(), key=lambda i: (i["title"].casefold(), i["id"]))


def _running(image):
    if os.name != "nt":
        return False
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {image}", "/NH"], capture_output=True, timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return image.encode() in out.lower()


def find_we_exe(roots=None, running=_running):
    """The edition that is running, in any library; else an installed one, 64-bit first."""
    roots = library_roots() if roots is None else roots
    found = [exe for name in ("wallpaper64.exe", "wallpaper32.exe") for root in roots
             if os.path.isfile(exe := os.path.join(root, APP, name))]
    return next((e for e in found if running(os.path.basename(e))), found[0] if found else None)


def open_command(exe, item, window_name):
    return [exe, "-control", "openWallpaper", "-file", item["path"], "-playInWindow", window_name,
            "-width", "1280", "-height", "720", "-borderless"]


def launch(item, roots=None, popen=subprocess.Popen):
    """Ask Wallpaper Engine to show item in its own window. -> that window's title (it appears a moment later)."""
    exe = find_we_exe(roots)
    if not exe:
        raise VideoError(WE_MISSING)
    name = f"wallpaper_{item['id']}"  # one window per item
    try:
        popen(open_command(exe, item, name))
    except OSError as e:
        raise VideoError(f"Wallpaper Engine을 실행하지 못했습니다: {e}")
    return name
