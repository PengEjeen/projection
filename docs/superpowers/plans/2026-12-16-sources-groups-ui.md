# Sources, groups and panel UI Implementation Plan

> **For agentic workers:** superpowers:subagent-driven-development. No commits (user rule). Each task = one QA unit.

**Goal:** Tabbed control panel, panel groups (span/clone), link download, window capture with Wallpaper Engine list.
**Architecture:** Model changes in `panels.py`, drawing in `render_gl.py`, new pure modules `online.py`, `capture.py`, `we_browser.py` with injectable OS dependencies; UI in `panel_ui.py`/`ui_inspector.py`.
**Tech Stack:** Python 3.10, tkinter, moderngl, opencv, yt-dlp.exe (subprocess), windows-capture (Windows only).
**Spec:** docs/superpowers/specs/2026-12-16-sources-groups-ui-design.md

## Global Constraints
- UI text Korean. Existing shortcuts keep working; `README_grid_map.md` key table is generated from `ui_keys.KEYMAP`.
- Save files of schema 1-3 still load. New schema is 4.
- Nothing blocks the render loop; no tkinter call from a worker thread.
- Every new dependency is optional: missing -> Korean install hint, rest of the app works.
- Tests run in WSL: `xvfb-run -a .venv/bin/python -B -m pytest -p no:cacheprovider <files>`; OS features are faked.

## Review Focus
1. Undo/redo or load across group/ungroup: no released clip or texture is drawn, no second decoder leaks. (Task 2)
2. Deleting/duplicating a grouped panel: remaining members keep playing; a group with <2 members dissolves. (Task 2)
3. Pasted text that is not an http(s) URL, or starts with `-`: refused, never reaches yt-dlp as an option. (Task 4)
4. App quit or a second download while one is running: no orphan process, no panel gets the wrong file. (Task 4)
5. Captured window closed/minimised/resized: last frame stays, new size gets a new texture, render loop never raises. (Task 5)

### Task 1: Tabs and point-mode toggle
**Files:** Modify `tools/ui_inspector.py`, `tools/panel_ui.py`, `tools/settings.py`; Test `tests/test_panel_ui.py`, `tests/test_settings.py`.
**Produces:** `ctx.tabs` (ttk.Notebook named `tabs`, pages `tab_fit`, `tab_media`, `tab_look`); `ui_inspector.build(ctx, parent)` still returns `{key: Section}`; settings key `"tab"`.
- [ ] Tests: tabs titles are `맞추기`,`영상`,`보정`; `file` button lives under `tab_media`; above the canvas there are radiobuttons `pts_corner` ("모서리 4점") and `pts_all` ("모든 점") that call the existing corner toggle once and follow `C`/undo; old checkbutton `corner` is gone; turning corner mode on says "Ctrl+Z" in the status line; selected tab is saved and restored; `outline`/`flash`/`show_nums` controls still work.
- [ ] Run (fail), implement, run (pass). Keep the narrow (960x600) layout tests passing; each tab scrolls when too tall.

### Task 2: Group model and rendering
**Files:** Modify `tools/panels.py`, `tools/render_gl.py`, `tools/panel_ui.py` (attach/release paths only); Test `tests/test_panels.py`, `tests/test_render_gl.py`.
**Produces:**
- `Panel.group: int|None`; `PanelSet.groups: dict[int, {"name": str, "mode": "span"|"clone"}]`, in `to_dict`/`snapshot`/`restore`; `SCHEMA = 4`.
- `PanelSet.make_group(indices: list[int], mode="span") -> int` (>=2 panels, else ValueError Korean; members become contiguous at the lowest index; they adopt the first selected panel's mode/video/loop/speed/start).
- `PanelSet.ungroup(gid)`, `set_group_mode(gid, mode)`, `members(gid) -> list[Panel]`, `share(p)` copies the shared fields (span also rotate/flip_h/flip_v/fit) from p to its group, `span_box(gid) -> (x0,y0,x1,y1)` over all members' evaluated mesh.
- `remove` dissolves a group left with one member; `duplicate` of a member joins the same group; `move(d)` keeps groups contiguous; `move_group(gid, d)`.
- Runtime: members share one clip/vsrc/tex, released only with the last user; one decode+upload per group per frame.
- `render_frame`: in span mode source uv = position inside `span_box` (new `in_src` attribute); feather/inset still use panel uv; fit uses the box aspect. Moving any member rewrites all members' uv.
- [ ] Tests: the model operations above; schema 3 file loads with no groups; bad group references are refused; GL pixel test: two side-by-side panels in span over a left-red/right-blue picture show red on one and blue on the other, clone shows both halves on each; releasing one member leaves the other drawing; undo of make_group restores separate media.
- [ ] Run (fail), implement, run (pass).

### Task 3: Group UI
**Files:** Modify `tools/panel_ui.py`, `tools/ui_inspector.py`, `tools/ui_keys.py` (menu); Test `tests/test_panel_ui.py`.
**Consumes:** Task 2 API.
- [ ] Tests: list `selectmode=extended`; button `group` makes a span group from the list selection (Korean message if <2); header row `묶음 A (이어지기)` with members indented below; selecting a header selects its first member and up/down moves the group; media tab shows `이어지기`/`복제` radiobuttons `gm_span`/`gm_clone` and `ungroup` only for a grouped panel; loading media / mode / speed / loop / start / play on a member applies to all; each action is one undo step.
- [ ] Run (fail), implement, run (pass).

### Task 4: Link download
**Files:** Create `tools/online.py`, `tests/test_online.py`; yt-dlp install goes in `tools/setup_windows.cmd`; Modify `tools/panel_ui.py`, `tools/ui_inspector.py`, `tools/ui_keys.py`, `tools/README_grid_map.md`.
**Produces:** `online.check_url(text) -> str` (ValueError); `online.find_ytdlp() -> str|None`; `online.build_cmd(exe, url, out_dir) -> list[str]` (`--ignore-config --no-playlist --newline --progress --restrict-filenames --encoding utf-8 -f "bv*[vcodec^=avc1][height<=720]/bv*[height<=720]/b[height<=720]/b" -o <out_dir>/%(extractor)s-%(id).80s.%(ext)s --print after_move:filepath -- URL`); `online.Download(url, out_dir, popen=subprocess.Popen)` with `.poll() -> (state 'running'|'done'|'failed', percent|None, path|None, message)`, `.cancel()`.
- [ ] Tests with a fake popen: command shape; non-http and leading `-` refused; progress parsed; done returns the printed path; non-zero exit gives last ERROR line; cancel kills; UI: entry `url` at the top of the media tab, button `fetch`, `cancel_fetch`, Ctrl+V outside text fields; result goes to the panel (by uid) or group that started it, dropped with a message if it was deleted; shutdown cancels; missing yt-dlp message names `setup_windows.cmd`. No console window on Windows (`CREATE_NO_WINDOW`).
- [ ] Also one real test if `yt-dlp` can be pip-installed into `.venv`: download a file from a local `http.server` (no internet video sites).

### Task 5: Window capture and Wallpaper Engine
**Files:** Create `tools/capture.py`, `tools/we_browser.py`, `tests/test_capture.py`, `tests/test_we_browser.py`; Modify `tools/media.py`, `tools/render_gl.py`, `tools/panel_ui.py`, `tools/ui_inspector.py`, `tools/setup_windows.cmd`, `tools/README_grid_map.md`.
**Consumes:** `docs/research-capture-inputs.md` (windows-capture API, WE CLI).
**Produces:** `capture.list_windows() -> list[str]` (ctypes, injectable; excludes our windows); `capture.WindowClip(title, factory=None)` with Clip's attributes plus `live=True`, `seq`, `get(i)`, `close()`; `load_media("window:<title>")` returns it; `we_browser.find_items(roots=None) -> list[dict(id,title,type,path)]`; `we_browser.open_command(exe, item, window_name) -> list[str]`.
- [ ] Tests: fake capture backend delivers frames (BGRA -> RGB); latest frame wins; size change makes a new texture; closed window keeps the last frame and reports once; missing package -> Korean hint; `project.json` with BOM / missing file / unknown type handled; video item gives the file path, scene/web gives the launch command; UI buttons `window_pick`, `we_pick` in the media tab; saved `window:` value survives save/load and only warns when the window is absent.
- [ ] Run (fail), implement, run (pass).

## Design review amendments (binding; override the tasks above)
Task 2:
- One refcounted media holder per group (`p.media`) owns clip, vsrc, tex, vnew, shown. `attach` and `release_panel` only drop a reference; the last reference closes. Sync each holder once per frame if ANY member is visible, with the group's speed/start/loop.
- `attach_pending` and `dup_panel` attach once per group and share the holder. `video_budget` and the memory readout count each clip once.
- `from_dict` accepts schema None, 2, 3, 4. `restore`/`replace` carry `group`, `groups` and the gid counter; a changed `group` sets `needs_attach`.
- `move` returns the unchanged index when refused: `ui_keys.to_end` must stop then, and `move_panel` commits only on a real change.
- Always bind `vbo_src` (= panel uv when not spanning). Rewrite it whenever `span_box` differs from the one cached in `p.gl`, not only when `p.dirty`.
- `look_uniforms(..., fit_aspect=None)`: box aspect for fit only; `u_aspect` stays the panel's.
Task 4:
- `Popen(stdout=PIPE, stderr=STDOUT, encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))`; a daemon reader thread feeds a `queue.Queue`; `poll()` never blocks.
- Use `--print after_move:FILE:%(filepath)s`; the `-f` value has no literal quotes.
- Cancel on Windows kills the whole tree (`taskkill /T /F /PID`), waits, then removes that download's `*.part`.
Task 5:
- `sync_video`: recreate the texture when the frame size changes; live clips use `clip.seq` as the upload key.
- Capture callback copies the frame (BGRA -> RGB) and swaps it under a lock.
- Handle the `window:` prefix before `os.path.abspath` and before extension dispatch.
