---
agent: jev-opus
time: 2026-12-15T15:21:02.196Z
agent_id: a9dc07099e94ee06b
---

I read the four tools files, the README and both test files (test function names), plus the previous jev-reviewer report (`/home/pengejeen/.claude/jev-router/handoffs/b7106b5e-db68-49f3-a924-9f82a830b941/a2efec8146c447273.md`). The reviewer's still-open findings 1-5 are part of the work below. I changed no files.

# Design spec: grid_map control panel v2

## 1. Principles and visual theme

**Principles**
1. **The wall is the screen.** Every change shows on the projector at once and is easy to spot there: a selection flash, a crosshair while dragging, the outline mode. The control window is a remote control, not where the user looks.
2. **Nothing is ever lost.** Autosave, restore on start, undo for every edit and rolling backups. Because of this, Delete never asks for confirmation.
3. **Keys stay safe.** A key never quits the program by accident: Esc only clears or closes, and quit is Ctrl+Q or closing the window. Single-letter keys are ignored while the user types in a field.
4. **Defaults reproduce today's output exactly.** All new options start neutral, so old files look the same.
5. **Help sits in the window, not in a manual.** Every control has a tooltip with its shortcut, F1 opens a help overlay, and the first run shows a hint.

**Palette (exact hex, constants in `ui_theme.PAL`)**
| Role | Hex | Role | Hex |
|---|---|---|---|
| window bg | `#16181c` | text | `#e4e7ec` |
| side panels | `#1e2127` | text dim (labels) | `#9aa3af` |
| raised (buttons, section headers) | `#272b33` | text faint (disabled only) | `#6b7380` |
| hover | `#313743` | accent | `#3fa9f5` (hover `#63bbf7`) |
| pressed / selected segment | `#3b4250` | selected list row | `#24405c` |
| field / entry bg | `#121418` | warn | `#f5b642` |
| border | `#343a44` | danger / blackout on | `#ef5350` on `#5a1f22` |
| canvas | `#111111` (= `panels._BG`) | ok / saved | `#4cc38a` |
| selected point | `#ffd400` | other points | `#00ccff`; inactive `#555c66` |

- Panel colours stay as `panels.PALETTE`.
- Contrast: body text and dim text are at least 7:1 on the window bg, accent is about 7:1. Faint text is used only for disabled controls. Never put meaning in colour alone: hidden panels also get the ○ glyph and a dashed outline.

**Fonts**
- `Malgun Gothic` (check `tkinter.font.families()`; fall back to `Segoe UI`, then the Tk default), sized in points so Tk does the DPI scaling.
- Sizes: body 10, small and status 9, section headers 10 bold, window title and help titles 12 bold, help overlay body 11.
- Numbers (coordinates, fps, MB) use `Consolas` 10.
- Apply by reconfiguring the named fonts `TkDefaultFont`, `TkTextFont` and `TkHeadingFont`.

**Spacing scale:** 4 / 8 / 12 / 16 / 24 px.
- Gutter between regions 8. Padding inside a section 8. Gap between controls 4. Button padding (10, 4).
- Toolbar 40 px tall, status bar 26 px, Treeview rows 26 px.

**ttk styling** (`ui_theme.apply(root)`)
- `style.theme_use("clam")`. Configure `"."` with bg, fg, fieldbackground, bordercolor, lightcolor and darkcolor set to the border colour, troughcolor = field, selectbackground = selected row, and the font. Add `style.map` entries for the active and pressed states.
- Named styles:
  - `Side.TFrame`, `Toolbar.TFrame`
  - `Dim.TLabel`, `Status.TLabel`, `Mono.TLabel`
  - `Tool.TButton` (flat, glyph plus text), `Accent.TButton`, `Danger.TButton` (blackout when active)
  - `Section.TButton` (flat, left-aligned, used as a collapsible header)
  - `Seg.TRadiobutton`: use the TButton layout without the indicator and map `selected` to the pressed colour. Used for the mode buttons, fit, rotate and step size.
  - `Treeview` and `Treeview.Heading`, `TScale`, `TSpinbox`, `TCombobox`, `Vertical.TScrollbar`
- Combobox popdowns and `tk.Menu` are coloured with `root.option_add("*Menu.background", …)` and `*TCombobox*Listbox.*`.
- All buttons, check buttons and radio buttons use `takefocus=0`. Otherwise Space presses the focused button instead of play/pause.

**Glyphs (unicode only, all in one table `ui_theme.G`)**
- ▶ play, ∥ pause, ⏮ restart, ⏭ next
- ↶ undo, ↷ redo
- ＋ add, ⧉ duplicate, ✕ delete, ▲ ▼ reorder
- ● visible, ○ hidden
- ■ blackout, ◎ alignment mode, ✦ flash
- ⚠ warning, ✓ saved, ● as a dirty marker in the title
- Prefer KS X 1001 symbols. Tk on Windows substitutes a fallback font for missing glyphs. Because the table is in one place, any glyph that shows as a box on the real machine is a one-line change.

## 2. Layout

**1280x800 (default; remember the last geometry)**
```
┌ grid_map — panels.json ● ──────────────────────────────────────────────────────────┐
│ ↶ ↷ │ 장면[기본 ▾] │ 열기 저장 최근▾ │ ▶전체 ∥전체 │ ◎정렬 ✦깜빡 │ 밝기━━●━ │ 출력[기본▾] │ ■ 블랙아웃 │ ? │ 40
├─────────────────┬───────────────────────────────────────────┬──────────────────────┤
│ 투사면        ＋ │                                           │ ▼ 위치               │
│ ● 문      영상   │                                           │  점 P7 (행1,열2)      │
│ ● 창문    물결   │        miniature canvas, 16:9,            │  X[412.25] Y[233.00] │
│ ○ 바닥    체커   │        fills the centre, letterboxed      │  단위 [.25|1|5|20]    │
│  (Treeview;      │        in #16181c                         │  ◀▲▼▶  □코너 [초기화] │
│   row colour =   │                                           │  선 굵기 [1|2|4]      │
│   panel colour)  │                                           │ ▼ 내용               │
│                  │                                           │  [1격자][2흰][3바][4물결]│
│ ＋ ⧉ ✕  ▲ ▼     │                                           │  [5무너짐][6체커][7미디어]│
│                  │                                           │  [파일…][WE…][최근▾]   │
│ 첫 실행 힌트 /   │ 100% [맞춤] □번호 □모든 외곽              │  name 1280x720 30fps │
│ (empty)          │                                           │ ▶ 보정  ▶ 가장자리     │
│  220 px          │            ~740 px                        │ ▼ 재생    300 px       │
├─────────────────┴───────────────────────────────────────────┴──────────────────────┤
│ 60fps │ 디코드 410MB·스트림 2 │ 문 P7 x412.25 y233.00 │ ✓ 자동저장 12:03:41 │ ⚠ 2 │ 26
└────────────────────────────────────────────────────────────────────────────────────┘
```
- The canvas resizes on `<Configure>` (keep 16:9 and letterbox).
- The inspector is a scrollable canvas-plus-frame and responds to the mouse wheel.
- Inspector section contents:
  - 위치: selected point, X/Y, step size, nudge pad, corner mode, reset, line thickness.
  - 내용: mode buttons, media file, Workshop browser, recent files, clip info.
  - 보정: brightness, contrast, gamma, opacity, tint, flip H and V, rotate, fit.
  - 가장자리: feather, inset per side (left, top, right, bottom).
  - 재생: play/pause, restart, loop, speed, start offset, and later the playlist.
- Section open/closed state is saved in settings.
- Each slider is a `TScale` with a `TSpinbox`. Double-click the label to reset to the default.

**1024x640 (minimum `root.minsize(960, 600)`)**
```
┌──────────────────────────────────────────────────────────────────────┐
│ ↶ ↷ │[기본▾]│ 📂 💾 ▾│ ▶ ∥ │ ◎ ✦ │ ⋯ │ ■ 블랙아웃 │ ?                   │  glyph-only below width 1180
├──────────┬─────────────────────────────────────────┬─────────────────┤
│ ● 문     │                                         │ ▼ 위치  (scroll) │
│ ● 창문   │        canvas (min 400x225)             │ ▼ 내용           │
│ ○ 바닥   │                                         │ ▶ 보정           │
│ ＋⧉✕▲▼  │                                         │ ▶ 가장자리        │
│ 160 px   │                                         │ ▶ 재생   250 px   │
├──────────┴─────────────────────────────────────────┴─────────────────┤
│ 60fps │ 410MB │ P7 412.25,233.00 │ ✓ 12:03 │ ⚠2                      │
└──────────────────────────────────────────────────────────────────────┘
```
- What collapses below 1180 px wide:
  - Toolbar buttons lose their text and keep the glyph and tooltip. (The 📂 and 💾 in the sketch stand for those glyph-only buttons; pick the actual glyphs from the table above, since emoji may not render.)
  - The brightness slider and output menu move into the "⋯" overflow menu.
  - The list's content column is hidden.
  - The inspector shrinks to 250 px, and 보정, 가장자리 and 재생 start collapsed.
- Below 700 px tall, the status bar drops the decode field.

## 3. Interaction

**Mouse on the canvas**
| Action | Result |
|---|---|
| Click a point of the selected panel | Select only that point (primary) |
| Shift+click a point | Add it to or remove it from the selection |
| Drag a point | Moves it; if it is in a multi-selection, the whole group moves rigidly. Ctrl during the drag = 1/4 speed |
| Drag from empty space (more than 4 px) | Box select of the selected panel's points (dashed accent rectangle); Shift adds to the selection |
| Click (no drag) inside another panel | Select that panel, with a flash on the projector |
| Alt+drag inside a panel | Move the whole panel |
| Wheel / middle-drag / double-click empty / Ctrl+0 | Zoom 1-8x around the cursor / pan / fit |
| Right-click | Context menu |

- While dragging or nudging, the projector shows thin grey full-width lines through the active point (a crosshair), kept for 1.5 s after the last move.
- Multi-selected points are yellow on the projector as well.
- In corner mode only the 4 corners can be selected. After a group move, `corner_interp` runs.

**Keyboard** (bound with `bind_all`, ignored while an Entry, Spinbox, Combobox or Text has focus, or during an inline rename)
| Key | Action |
|---|---|
| Ctrl+Z / Ctrl+Y, Ctrl+Shift+Z | Undo / redo (whole session) |
| Ctrl+S / Ctrl+Shift+S / Ctrl+O | Save (with backup) / save as / open |
| Ctrl+N / Ctrl+D / Delete | New panel / duplicate / delete panel (undoable; the last panel is refused) |
| Arrows | Move the selected points by the current step (default 1 px) |
| Shift / Ctrl / Alt + arrows | 10 px / 0.25 px / 50 px |
| Tab / Shift+Tab | Next / previous point (single selection) |
| Ctrl+Tab, PgDn / Ctrl+Shift+Tab, PgUp | Next / previous panel |
| Ctrl+A | Select all points of the panel (arrows then move the whole panel) |
| Esc | Close the overlay or menu, otherwise clear the multi-selection. **Never quits** |
| 1–7 | Content mode (7 미디어 needs a file; otherwise the file dialog opens) |
| Space / Home | Play/pause / restart the selected panel |
| P | Play/pause all (also freezes effect time) |
| B | Blackout with a 0.5 s fade, toggle |
| [ / ] | Move the panel down / up in the stack |
| H / C / G / L / I | Hide/show / corner mode / projector points and lines / outline mode / flash |
| F2, double-click a list row | Rename inline (Entry over the row; Enter confirms, Esc cancels) |
| F1 or ? | Help overlay |
| Ctrl+Q, closing the window | Quit (autosaves first) |

The old `q` and `Esc` quit keys are removed. Update the existing xvfb test that relies on them.

**Context menus**
- List row or panel on the canvas: 이름 바꾸기, 복제, 삭제, 보이기/숨기기, 깜빡여 찾기, 맨 위로/맨 아래로, 미디어 파일…, 보정 복사/붙여넣기, 격자 초기화.
- Point: 이 점만 선택, 행 전체 선택, 열 전체 선택, 좌표 입력… (focuses X).
- Empty canvas: 여기에 투사면 추가, 화면 맞춤, 정렬 모드.

**Tooltips:** a `Tooltip` class in `ui_theme` with a 500 ms delay and the style `#272b33` background, text colour, 1 px border.
- Format: `"설명 (단축키)"`, for example `"프로젝터 전체를 서서히 검게 (B)"` or `"선택한 투사면을 프로젝터에서 깜빡여 위치 확인 (I)"`.
- All texts live in the dict `panel_ui.TIPS`, keyed by widget name.

**Help overlay (F1):** a dark frame `place`d over the whole window.
- Top: a 3-step quick start: ① 투사면 추가 → ② ◎정렬 모드에서 모서리 4개를 문/벽에 맞춤 → ③ 숫자키로 내용 선택, 7=영상.
- Below: a two-column shortcut table generated from `panel_ui.KEYMAP` (data, so it can be tested).
- Any key or click closes it.

**First-run hint:** shown when `settings.first_run_done` is false.
- Open the overlay automatically once.
- Show a strip on the canvas, "점을 끌어 벽에 맞추세요 · F1 도움말", which disappears after the first drag.

## 4. Convenience features (prioritised)

**MUST (tonight)**
| # | Feature | Why | Effort | Risk |
|---|---|---|---|---|
| M1 | Render-loop guard: catch `Exception` per panel and fall back to mode 1 (reviewer #1); emergency autosave in `finally` | One odd video must not destroy alignment work | S | low |
| M2 | Autosave + auto-restore + rolling backups + atomic write | "Never lose work"; also fixes the `.bak` trap (reviewer #2) | M | med |
| M3 | Undo/redo for the session | Fearless dragging | M | med |
| M4 | Theme, new layout, resizable canvas, saved window geometry | "Feels finished" | M | low |
| M5 | Keymap with typing guard, F1 overlay, first-run hint, Korean tooltips | No manual | M | low |
| M6 | Multi-select (box, Shift, Ctrl+A), group move, Alt-drag panel | Moving a whole door outline | M | med |
| M7 | Blackout with fade (B), play/pause all (P), master brightness | Show control | S | low |
| M8 | Alignment aids: outline mode L (all panels black-filled, 6 px white outline, 40 px corner crosses, selected panel yellow), flash I (auto 0.4 s on selection), drag crosshair, point numbers on canvas, line thickness 1/2/4 | The user looks at the wall | M | med |
| M9 | Per-panel look: brightness, contrast, gamma, opacity, flip H/V, rotate 90°, fit stretch/contain/cover, feather, inset | Fit the content to a real door | M | med |
| M10 | Playback speed 0.25–4 and start offset | Cheap and asked for | S | low |
| M11 | Output transform (기본 / 좌우반전 / 상하반전 / 180°) | Rear or ceiling mounting | S | low |
| M12 | Recent files (10), last folders, remembered sections | Fewer dialogs | S | low |
| M13 | Images png/jpg (as a 1-frame clip, via `cv2.imdecode(np.fromfile(path))`); GIF via `VideoCapture` | Stills on walls | S | med |
| M14 | Streamed `Clip.get` seeks with `CAP_PROP_POS_FRAMES` when more than `fps` frames behind (reviewer #3); default `--file` under `VIDEO_DIR` (reviewer #5); `play_video.load_grid` reads schema 2/3 (reviewer #4) | Freezes and wrong save paths | S | low |

**Acceptance criteria (all headless: pytest, EGL offscreen, xvfb)**
- **M1:** a fake panel whose `sync_video` raises `RuntimeError` gets mode 1, the status message is set and the loop continues. A call to `main_loop_step` with that panel does not raise.
- **M2:**
  - `atomic_write_json` leaves no `.tmp` file. If the write is interrupted before `os.replace` (simulated by monkeypatching `json.dump` to raise), the old file is intact.
  - `Autosaver.due()` is false for 2 s after the last `mark_dirty` and true after that.
  - `rotate_backups` keeps exactly 20 files, the newest ones.
  - `choose_startup_source(load_flag, autosave_ok, file_exists)` returns the order below.
  - A corrupt autosave is renamed `.rejected`, and the newest valid backup is used instead.
- **M3:**
  - Push, undo, redo round-trips equal states.
  - Two nudges with the same key within 0.8 s are coalesced into one step.
  - A new push clears redo.
  - The limit of 200 drops the oldest state.
  - `PanelSet.restore(snap)` keeps the same Panel objects, compared by uid.
  - Undoing a delete recreates the panel with `needs_attach` set.
- **M4 (xvfb):**
  - After `root.geometry("1024x640")` and `update`, the canvas is at least 400x225 and the list's content column is hidden.
  - At 1280x800, the canvas is at least 700 px wide.
  - Geometry is written to settings when the window closes.
- **M5 (xvfb):**
  - `event_generate("<Key-3>")` with the canvas focused sets mode 3.
  - The same event in the rename Entry leaves the mode unchanged.
  - `<Escape>` never sets `quit`.
  - Every entry in `KEYMAP` has a handler.
  - Every widget in `TIPS` exists, and every command widget has a tip.
- **M6:**
  - `points_in_rect` returns the expected indices.
  - `move_points` with a delta that would cross the edge clamps the whole group by the same delta, so the shape is preserved.
  - Corner mode limits the selection to 4 points.
- **M7:** `approach(cur, target, dt, dur)` reaches 0 in 0.5 s and is monotonic. In GL, with `u_fade=0` the read-back pixels are all black.
- **M8:**
  - `thick_polyline(pts, width)` returns the expected number of triangles and lies within width/2 of the line.
  - In GL outline mode, the panel interior is black and a pixel on the edge is white.
- **M9:**
  - In GL, the default look matches today's output pixel for pixel (regression).
  - opacity 0.5 over white gives about 50 %.
  - flip_h mirrors the colour bars.
  - fit contain on a 2:1 panel with a 1:1 image gives transparent side bars.
  - feather gives an alpha ramp at the edge.
- **M10:** `VideoSource(speed=2)` gives index 2·fps after 1 s. `restart` goes to `start·fps`.
- **M11:** in GL, mirror_h moves a left-only white quad to the right.
- **M12:** `push_recent` dedupes, keeps 10 entries and puts the newest first. Paths that no longer exist are filtered out when the menu is built.
- **M13:**
  - A png at a non-ASCII temp path loads into a `Clip` with n=1 and the correct RGB.
  - A GIF that `VideoCapture` cannot read raises a `VideoError` with a Korean message.
- **M14:** a fake cap records `set()` instead of 1800 `grab()` calls. The default file is under `VIDEO_DIR`. `load_grid` reads the first panel of a schema 2 file.

**SHOULD**
| Feature | Why | Effort | Risk |
|---|---|---|---|
| Scenes: named full layouts in `out/scenes/*.json`, toolbar combobox, Ctrl+PgUp/PgDn | Door show vs. window show | M | low |
| Wallpaper Engine browser `we_browser.py` | The user already owns that content | M | med |
| Per-panel playlist with next/prev (hard cut) and auto-advance at the end | Variety without clicking | M | low |
| Diagnose dialog (versions, GL renderer, monitors, fps, per-panel decode ms, paths, "복사") and log viewer | Remote debugging | S | low |
| Snap to other panels' points within 6 canvas px (S key toggle) | Panels that share an edge | S | low |
| Tint (`tkinter.colorchooser`) and copy/paste of look settings | Matching surfaces | S | low |
| Warnings list behind the ⚠ count | Errors are not lost | S | low |

The Workshop browser:
- Finds Steam with `winreg` (`HKCU\Software\Valve\Steam\SteamPath`) and reads library paths from `steamapps\libraryfolders.vdf` (regex on `"path"`).
- Scans `workshop\content\431960\*\project.json` and keeps entries where `type` is `video` (case-insensitive).
- Shows a thumbnail grid of `title` plus `preview.jpg`/`gif`. Images are decoded with cv2, resized to 160 px and turned into `PhotoImage` via PNG base64. Thumbnails load lazily in batches of 8 with `after`. There is a search box.

**LATER**
| Feature | Why later |
|---|---|
| Crossfade between playlist items | Needs two textures and pacing per panel |
| Polygon mask | Needs a mask editor |
| Point numbers on the projector | GL has no text; needs a font atlas |
| Phone web remote | Opens an unauthenticated LAN port, triggers a Windows firewall prompt, needs threading against the Tk loop. A security and scope risk the user has not asked for |
| MIDI or hotkeys while the window is unfocused | Not asked for |

File drag-and-drop is **not available**: tkinter has no native file DnD without tkdnd, which is an extra library. Recent files and the Workshop browser replace it.

## 5. Module split and work packages

| Module | Content | Pure (testable without Tk/GL) |
|---|---|---|
| `geom.py` | Geometry functions, `Grid` (+ `selset`), `move_points`, `points_in_rect`, `View` (fit, zoom_at, to_canvas, to_screen with offset) | all |
| `media.py` | `VideoSource` (speed, offset), `Clip`, `load_video`, `load_image`, `video_budget` | all (cv2 injected) |
| `render_gl.py` | Shaders, `ensure_gl`, draw, overlays, `thick_polyline`, `look_uniforms(panel, panel_aspect, media_aspect)`, `approach`, output transform | the math helpers |
| `panels.py` | Model, schema 3, `Look`, snapshot/restore | all |
| `undo.py` | `UndoStack` | all |
| `settings.py` | App home dir, `atomic_write_json`, `Autosaver`, `rotate_backups`, `push_recent`, `choose_startup_source`, settings load/save | all |
| `ui_theme.py` | Palette, fonts, `apply`, `Tooltip`, `Section`, glyphs | Tk |
| `panel_ui.py` | `make_panel`, `KEYMAP`, `TIPS`, context menus, help overlay | `KEYMAP`/`TIPS` are data |
| `we_browser.py` | Scan and parse functions; Tk dialog | the scanning |
| `grid_map.py` | argparse, `main`, the loop. **Re-exports** old names (`from geom import *`, etc.) so existing tests pass unchanged | — |

`panels.py` imports from `geom` directly. That removes the `sys.modules` alias hack.

**Order** (strictly sequential; each package runs the full test suite before handing over)
1. **WP1 Refactor, no behaviour change.** Move code into `geom.py`, `media.py`, `render_gl.py` and `panel_ui.py`. Do M1 and the M14 default-path fix. **Owns all structural edits to `grid_map.py`**; afterwards grid_map.py is the CLI, `main` and the loop.
2. **WP2 Model.** `panels.py` (schema 3, Look, snapshot/restore), `geom.py` (multi-select ops, View), `undo.py`, plus `play_video.load_grid`. Tests: test_panels, new test_undo and test_geom. Does not touch grid_map.py.
3. **WP3 Media and settings.** `media.py` (speed, offset, images, seek fix) and `settings.py`. New tests. Does not touch grid_map.py. Its files do not overlap with WP2, so it could run in parallel.
4. **WP4 GL.** `render_gl.py` (uniforms, blending, outline mode, crosshair, flash, fade, output transform). **Owns the render-loop section of `grid_map.main`**: the state keys `blackout`, `fade`, `master`, `out_xform`, `outline`, `flash_until`, `cross_until`, `paused_all`.
5. **WP5 UI shell.** `ui_theme.py` and `panel_ui.py` (layout, inspector, status bar, tooltips, geometry and recent files wiring). **Owns the startup section of `grid_map.main`**: restore order, the `make_panel` signature and the autosave tick in the loop.
6. **WP6 UI interaction.** `panel_ui.py` only: keymap, undo wiring, box select, context menus, help overlay, first run. Then the README rewrite. The SHOULD items (`we_browser.py`, scenes, playlist, diagnose) come after this.

## 6. Data model and shader

**Schema 3 additions per panel** (defaults in brackets; when a key is missing the default is used)
- `corner_only` [false]
- `look`:
  - `brightness` [1.0, range 0–2], `contrast` [1.0, 0–2], `gamma` [1.0, 0.4–2.5], `opacity` [1.0, 0–1]
  - `tint` ["#ffffff"]
  - `flip_h`, `flip_v` [false]
  - `rotate` [0; one of 0, 90, 180, 270]
  - `fit` ["stretch"; stretch, contain or cover]
  - `feather` [0.0, 0–0.25 of the panel's short side]
  - `inset` [[0, 0, 0, 0] as left, top, right, bottom; each 0–0.45]
- `speed` [1.0, 0.25–4], `start` [0.0, at least 0]
- `playlist` [[], SHOULD]

**Top level:** `"schema": 3`, `"global": {"out_xform": "none"|"mirror_h"|"flip_v"|"rot180", "master": 1.0}`, `"selected": int`.

**Validation and compatibility**
- Wrong types are refused, as today.
- Numbers out of range are **clamped**, so an autosave never blocks a restore.
- Unknown keys are ignored.
- A schema above 3 is refused with "newer version".
- v1 files (no schema) and schema 2 files load with the defaults.
- Files are always saved as schema 3.
- The snapshot is `to_dict` plus `uid` per panel. `restore` matches panels by uid: runtime objects are kept, and a changed `video` sets `needs_attach`.

**Points are stored in wall space.** `out_xform` is applied only in the vertex shaders, so changing it never moves anything on the wall. The canvas shows the wall view.

**Shader (plain language)**
- New uniforms: `u_out` (vec2 sign flip for `gl_Position.xy`, also in the overlay program), `u_bright`, `u_contrast`, `u_gamma`, `u_opacity`, `u_tint` (vec3), `u_flip` (vec2 0/1), `u_rot` (int quarter turns), `u_fit` (vec4 media rectangle in uv), `u_feather`, `u_inset` (vec4), `u_aspect` (now the panel aspect from its 4 corners), `u_master`, `u_fade`, `u_outline` (int).
- Steps:
  1. Compute the edge mask from the panel uv, before any flip, so "left" means the wall's left. Take the distance to each inset edge, scaled by the aspect so feather is isotropic. The mask is smoothstep(0, feather, distance) on each axis, multiplied together, or a hard step when feather is 0.
  2. Build the content uv: flip, then rotate in quarter turns around 0.5. For media only, map into the `u_fit` rectangle; outside it, alpha is 0 (contain bars are transparent).
  3. Colour: c = (c − 0.5)·contrast + 0.5, then c ·= brightness, then c = pow(max(c, 0), 1/gamma), then c ·= tint, then clamp.
  4. alpha = opacity · mask. Output is premultiplied: `vec4(c·alpha·u_master·u_fade, alpha)`.
- Enable blending with `ONE, ONE_MINUS_SRC_ALPHA`, drawing in list order. With the defaults this is exactly today's output.
- Outline mode skips content; panels draw black, then thick white quads and the corner crosses.
- `fit_uv` is copied from `play_video.py` into `render_gl.py` (pure). The media aspect swaps width and height when rotate is 90 or 270.

## 7. Risks and what only Windows can verify

- **Autosave and settings location: `%LOCALAPPDATA%\grid_map\`**, not `\\wsl$`. `os.replace` over 9P is slow or flaky. Retry `os.replace` 3 times at 100 ms for Windows antivirus `PermissionError`. Tests override the location with `GRID_MAP_HOME`.
- **DPI:** `glfw.init()` makes the process DPI-aware before Tk starts. Tk point sizes should then scale, but the real size on the user's display is unverified.
- **Glyph fallback** (∥, ⧉, ⏮, ↶) in Tk with Malgun Gothic is unverified; they may render as boxes.
- **Alt+key:** without a menubar, Alt+arrow should not trigger menu focus. Handlers return `"break"`. Unverified.
- **Non-ASCII paths:** `cv2.VideoCapture` often fails on non-ASCII paths on Windows. Images use `imdecode`. For video, show a Korean message suggesting the user rename the path. Whether GIFs open is unverified.
- **Not measurable headlessly:** focus behaviour with a real window manager, the visual quality of feather and the thick lines on a real projector, and real fps with 3–4 videos plus blending.
- **Edge case:** undo after a panel's video failed to re-attach. It shows the existing missing-file warning.

Handoff:
- Files read: `/home/pengejeen/projection/tools/grid_map.py`, `/home/pengejeen/projection/tools/panels.py`, `/home/pengejeen/projection/tools/play_video.py` (`fit_rect`/`fit_uv`/`load_grid` at 124-205), `/home/pengejeen/projection/tools/README_grid_map.md`, `/home/pengejeen/projection/tests/test_grid_map.py`, `/home/pengejeen/projection/tests/test_panels.py`.
- Decisions: schema 3 with clamping; points stored in wall space with the output transform only in the vertex shaders; autosave in `%LOCALAPPDATA%\grid_map`; Esc and q no longer quit (update the xvfb test); images are 1-frame clips in mode 7 (renamed 미디어); the phone remote is LATER.
- Order: WP1 → (WP2 and WP3 can run in parallel; their files do not overlap) → WP4 → WP5 → WP6. Owners of `grid_map.py` edits: WP1 structure, WP4 render loop, WP5 startup.
- Unverified: glyph coverage, DPI size, Alt-key behaviour, opening non-ASCII paths and GIFs with cv2 on Windows, real fps.
- Needs: jev-sonnet — implement WP1 first (refactor with re-exports, tests unchanged) before any feature work, so later packages have the module boundaries.