---
agent: jev-researcher
time: 2026-12-15T15:20:08.498Z
agent_id: a4bbe23a3c5f8b90f
---

## Summary

Recommended way to show "any app or scene wallpaper": run the app in its own normal window, capture that window with Windows Graphics Capture (WGC) through the `windows-capture` package, and upload the frames to the texture.

- Wallpaper Engine (WE) can open any wallpaper in a normal pop-out window with `-playInWindow`. That window can be captured, whereas the real desktop wallpaper layer cannot.
- The "today" for this report is 2026-12-16, and every PyPI date below is within the last year unless I say otherwise.
- I could not find any official WE Spout or NDI output.

Five points matter most for the decision:

1. **Python 3.10 blocks the newest Spout and NDI wrappers.**
   - The newest `SpoutGL` (0.1.2) needs Python 3.11 or newer.
   - `cyndilib` 0.1.4 needs 3.11 or newer.
   - The `ndi-python` page says "Python 3.11-3.15" for 6.3.2.6, but I read it only once.
   - `SpoutGL` 0.1.1 (2025-03-22) has cp310 win_amd64 wheels, so pip on 3.10 picks it automatically.
2. **WE has no documented Spout, NDI, record or export feature.** The official CLI page and help pages never mention them.
3. **WE can open a wallpaper in a named window.** The official CLI page documents `-control openWallpaper -file <project.json> -playInWindow "<name>" -width -height -x -y [-borderless] [-monitor N]`.
4. **The feedback loop has a clean fix.** Your own GLFW window can be hidden from every capture with `SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)`.
5. **A scene cannot be rendered outside WE.**
   - RePKG unpacks `.pkg` files and converts `.tex` textures to images, but it is not a renderer.
   - I found no Windows scene renderer. `linux-wallpaperengine` is Linux-only and GPL-3.

## (a) Window and screen capture options

| Option | pip name / version / last release | Py 3.10 Windows install | Window capture | Occluded window | Minimised window | Black-frame / DRM | Licence |
|---|---|---|---|---|---|---|---|
| WGC via `windows-capture` | 2.0.1, 2026-08-08. Earlier: 2.0.0 2026-04-14, 1.5.0 2025-06-30. | Easy. One abi3 wheel `cp39-abi3-win_amd64`, about 229 kB, no compiler. | Yes. Constructor takes `window_name` or `monitor_index`; also `cursor_capture`, `draw_border`, `minimum_update_interval`. | Yes (WGC capability, see below) | Not guaranteed. Frames stop or go stale (inferred). | Black for DRM video. Hardware-accelerated browser content generally works, except DRM. | MIT |
| DXGI Desktop Duplication via `dxcam` | 0.3.0 (2026-03-12); 0.4.0.dev2 pre-release (2026-09-17). Earlier 0.0.5 was 2022-09-04, then revived in March 2026. | Easy. Wheels for CPython 3.10 to 3.14, Windows x64. | No window capture documented, only per-monitor with a region. | Monitor-level only, so other windows on top are captured. | n/a | DRM gives black. Claims fullscreen-exclusive D3D works (author's claim, not verified). | MIT |
| DXGI via `windows-capture` `DxgiDuplicationSession` (2.0.x) | same package | Same | Monitor only | Monitor-level | n/a | Same as above | MIT |
| `mss` | 10.2.0, 2026-04-23 | Easy, pure Python. | No, monitor or region only. | Monitor-level | n/a | Fine, but no fps figures on its page. | MIT |
| `d3dshot` | 0.1.5, 2020-06-12 | Old, unmaintained. | No | | | | not checked |
| `winsdk` (raw WinRT) | 1.0.0b10, 2023-08-11 (beta, community fork of the unmaintained `winrt`) | Wheels only for 3.8 to 3.12. | Possible, but you would write the D3D11 readback yourself. | | | | MIT |
| PrintWindow / BitBlt via pywin32 | not checked | Easy | Yes | | Not checked | Known to return black for GPU or hardware-accelerated windows (general knowledge, not verified in this session). | |
| OBS Virtual Camera read with `cv2.VideoCapture` | No pip package. Needs the user to install OBS. | | Whatever OBS captures. OBS "Window Capture" is itself WGC. | | | Works on OBS 30.0.2 with OpenCV 4.8.1 (Qiita post, Dec 2023). | |

Notes on the table:
- **Official statement on WGC and occlusion.** The Microsoft WGC overview, updated 2026-12-03, says nothing about occlusion or minimisation. The only source I found saying WGC "captures occluded or moved windows accurately" is a third-party FAQ (sageinfinity). OBS forum posts report that minimised windows cannot be captured.
- **Minimised windows.** OBS's own WinRT source checks `IsIconic` before computing the client area. Treat this as "not supported" and test it.
- **Bug warning from the same FAQ.** It says WGC "works correctly only on Windows 11 24H2". On other versions "a long-standing bug stops it from matching the target app's framerate." That was written about Lossless Scaling, so test your own fps on the user's Windows build.
- **Border.** WGC draws a yellow border around the captured item. The border can be turned off only in `IsBorderRequired` (Windows 10 build 20348 / 2104 or later), and only after a user consent prompt. That needs the `graphicsCaptureWithoutBorder` capability in an app package manifest (Microsoft Learn, updated 2026-07-23). A plain Python script has no package manifest, so assume the border may remain. I could not verify what `draw_border=False` does in `windows-capture` for an unpackaged script.
- **fps.** The `dxcam` author's own benchmark gives about 239 fps on a 240 Hz output. The same page gives 30.08 fps for a 30 fps target and 61.71 for a 60 fps target. Those are the author's numbers on their hardware. I have no independent figure for 1280x720 at 24 fps or more. This is well under what any of these libraries is claimed to do, but I have not measured it.
- **GPU to CPU cost.** Every option here ends with a CPU `numpy` copy followed by `tex.write()`. Expect a few milliseconds per 1280x720 BGRA frame, and measure it.

### Feedback loop and capturing the projector monitor
- **Window capture of another app.** WGC captures that window's own surface. Our fullscreen projector window cannot appear in it, even if it overlaps.
- **Monitor or region capture.** Our projector window would be captured. Fix it with `SetWindowDisplayAffinity(glfw.get_win32_window(win), 0x11)`, which is `WDA_EXCLUDEFROMCAPTURE`.
  - Microsoft Learn (updated 2025-07-01): needs Windows 10 version 2004 or later, and the window must belong to the calling process. Our own GLFW window qualifies.
  - On older builds it behaves like `WDA_MONITOR`, and the window shows as black content to capturers.
  - It works only while DWM composition is on.
  - I could not verify that DXGI Desktop Duplication honours it. Test both backends.
- **Capturing a window that sits on the projector monitor.** With WGC window capture this is possible, since it is independent of which monitor the window is on. I found no source that says otherwise. Test it, in particular with a fullscreen-exclusive window.

## (b) Spout and NDI receivers

| Option | pip name | Version / date | Py 3.10 | Licence | Notes |
|---|---|---|---|---|---|
| SpoutGL | `SpoutGL` | 0.1.2 (2026-11-22, needs 3.11+). Earlier 0.1.1 (2025-03-22, `requires_python` >=3.8, cp310 win_amd64 wheel exists). Release list: 0.1.0 2024-08-23, 0.0.6 2023-12-16. | Yes, via 0.1.1: `pip install "SpoutGL<0.1.2"` or let pip pick | BSD-3-Clause | It describes itself as an "unofficial wrapper for Spout using pybind11". `SpoutReceiver.receiveImage(buffer, GL_RGBA, False, 0)` returns pixels into a CPU buffer. The repo's own `receiver.py` example creates no GL window or context. That suggests the SDK makes its own context, but I did not verify this. |
| cyndilib (NDI) | `cyndilib` | 0.1.4, 2026-11-29 | No (3.11+) | MIT, plus the NDI SDK licence terms (`libndi_licenses.txt` is shipped). | Pre-built x64 wheels, 14 to 17 MB each. I could not confirm whether the NDI runtime DLL is bundled. The PyPI page is silent and the repo README gives no Windows detail. The user may need the NDI runtime from the NDI Tools. |
| ndi-python | `ndi-python` | 6.3.2.6, 2026-10-23 (single read) | No (the page lists 3.11 to 3.15) | MIT, "NDI follows NDI's license" | Install notes tell developers to install the NDI SDK separately. I could not confirm runtime bundling. |
| pyspout, spout-python | not looked up | not verified | | | |

- **Wallpaper Engine output.** I could not find any official Spout or NDI output in WE. The official CLI page (`help.wallpaperengine.io`) never mentions Spout, NDI or recording.
  - The search summary claimed "users getting Spout and NDI output working in 2021 to 2022" on a Steam forum thread. The source (Steam app 697860) is a thread about a different program, Cathodemer, not WE. The source wins here, so treat that claim as false for WE.
  - The only WE-specific hint is an old 2017 Steam thread about OBS window capture of the pop-out window needing the CEF flag `--disable-d3d11`. A developer reply said it fixed it. This was a user report, and I did not open the thread itself.
- **Other sources.** TouchDesigner, Resolume and OBS (through its Spout2 plugin) can send Spout. NDI is a network protocol and costs more CPU. I did not read the vendor pages for these in this session.
- **Install effort.**
  - `SpoutGL` is the cheapest to add: a GPU texture route on the same PC, with one pip wheel.
  - NDI needs more setup and has a 3.11+ requirement.
  - Both help only when the sender app can output them, and WE cannot.

## (c) GIF / APNG / WebP and still images

- **Stills.** `cv2.imread` handles png and jpg. Animated formats need more.
- **OpenCV route.** `opencv-python` 4.12.0.88 (released 4 Jul, GitHub Releases page, year not shown) says "Enabled GIF support by default."
  - The OpenCV 4.12 announcement (found through search; the page itself returned 403 for me) lists GIF decode and encode, improved PNG and APNG handling, and animated WebP.
  - The OpenCV animations tutorial says compatibility is OpenCV 4.11 or newer, with an animation API that handles GIF, AVIF, APNG and WebP.
  - In Python this is `cv2.imreadanimation`, I believe. I could not fetch the tutorial, so the exact Python signature and the `frames` / `durations` fields are unverified.
  - The 3.10 point: I did not find whether the opencv-python 4.12 or 5.x wheels still support Python 3.10. The release page only lists 3.13 and 3.14 support. Check `requires-python` before assuming.
- **Pillow route.** Pillow's current release is 13.0.0, which needs Python 3.11 or newer. On 3.10, pip resolves an older compatible Pillow, and I saw 10.0.0 and 10.0.1 cp310 win_amd64 wheels. I could not confirm animated WebP, APNG or `ImageSequence` support in the Pillow documentation in this session.
- **Safest approach.**
  1. Try `cv2.imreadanimation` when it exists.
  2. Otherwise try `cv2.VideoCapture(path)` for gif.
  3. Fall back to `PIL.Image.open` plus `ImageSequence` if Pillow is installed.
  4. Pre-decode all frames into a numpy list at load time, and keep the per-frame delay (from `durations` or Pillow `info['duration']`).
  5. Always cap the frame count and size to protect memory.

## (d) Wallpaper Engine specifics

| Item | Finding | Source / status |
|---|---|---|
| Folder layout `steamapps\workshop\content\431960\<id>\` | Not described in the official help pages I read. The CLI page shows `...\workshop\content\431960\123456789\scene.pkg`. | `help.wallpaperengine.io/en/functionality/cli.html`. Partially verified. |
| `project.json` fields | `title`, `type` (`scene` in the example), `file` (`scene.json` in the example), `preview` (`preview.jpg`), `description`, `tags`, `visibility`, `general.properties`; optional `workshopid`. | `help.wallpaperengine.io/en/functionality/editingwallpapers.html`. Verified for `scene` only. |
| Other type values | The docs say video, scene, web. Your own list has "application". I did not verify the exact strings (`video`, `web`, `application`) or what the `file` field holds for each. | Unverified. |
| What to open for each type | The CLI page says `-file` takes the wallpaper's `project.json` or a direct path such as an `.mp4` or `index.html`. Its shortcut example uses a `scene.pkg` path, so the page is not fully consistent. | CLI page. |
| `.pkg` | Scene wallpapers are packed into `.pkg`. WE cannot open a packed wallpaper in the editor ("Packed wallpapers cannot be opened"). The official page points to an unofficial community unpacker. | `editingwallpapers.html`. |
| RePKG | C#, MIT. Commands: `repkg extract [-o] [-e] [-i] [-t] [-s] [-r] [-c] [--overwrite]`, `repkg info`. Extracts `.pkg` and converts `.tex` to images, with `-c` copying `project.json` and `preview.jpg`. I could not see a release list or last-commit date (82 commits, 16 open issues, Releases empty). | `github.com/notscuffed/repkg`. It is not a renderer, and I could not confirm it is still maintained. |
| Render a scene outside WE | Not possible with an official tool. `linux-wallpaperengine` is Linux-only (X11/Wayland, GPL-3.0, "educational project", 257 open issues). I found no Windows port. | github.com/Almamu/linux-wallpaperengine. |
| Pop-out window | Official: `-playInWindow <name>` with `width`, `height`, `x`, `y`, `activate`, `borderless`. Default window name is "Wallpaper Pop-out". Each concurrent window needs a unique name. | CLI page (verified). |
| Wallpaper to a specific monitor | `-monitor N` (0-based) or `-location` (monitor internal id from `config.json`). | CLI page (verified). |
| Official export, record, Spout or NDI | None found (see (b)). | Not found. |
| Web wallpapers | Run in WE's bundled Chromium. MP4 plays only with AV1 or VP9; H.264 and H.265 do not play. | `docs.wallpaperengine.io/en/web/overview.html`. |

- **Video wallpapers.** `file` is an mp4. Feed it to `cv2.VideoCapture` directly. No capture needed.
- **Scene and web wallpapers.** These need a live renderer, and the only available one is WE's pop-out window, which you capture.
- **Where the desktop wallpaper is drawn.** WE draws the real wallpaper behind the desktop icons, which is not a normal window. I inferred (not from a source) that a window capture of it will not work. This is why the pop-out window is the better target.

## Ranking

| Rank | Option | Why | Main risk |
|---|---|---|---|
| 1, most robust | WGC window capture (`windows-capture`) of a pop-out window opened with `wallpaper64.exe -control openWallpaper -file <project.json> -playInWindow "<name>" -width 1280 -height 720 -borderless`. Also works for any app window. | MIT, one wheel on Python 3.10, maintained (2.0.1, Aug 2026), no external install beyond WE, works for scene, web and video, does not capture our window, and covers "any app". | Yellow border on the capture, minimised windows give no frames, DRM black, unverified fps behaviour on Windows 10 / non-24H2 builds. |
| 2, cheapest fallback | Monitor or region capture with `dxcam` or `mss` (or `windows-capture` DXGI), with `WDA_EXCLUDEFROMCAPTURE` on our own window. | Only a monitor index and region. Works for anything on screen. | Anything on top of the region is captured; the exclude flag is unverified with DXGI; the projector monitor cannot be captured while our window hides itself. |
| 3, optional | `SpoutGL<0.1.2` receiver for TouchDesigner, Resolume, OBS | GPU-side sharing, BSD-3, cp310 wheel. | WE cannot send Spout, so it solves nothing for WE. The 0.1.1 wheel is older, and the receiver's GL context handling is unverified. |
| 4, optional | `cyndilib` NDI receiver | Network, so it can come from another PC. | Needs Python 3.11 or newer, and the NDI runtime bundling is unverified. |
| Avoid | `d3dshot` (abandoned 2020), PrintWindow/BitBlt for GPU windows, OBS virtual camera as the main route (user needs OBS, device index guessing, NV12 colour problems, first frames black, only one camera instance), `winsdk` (beta, 3.12 max), any "render WE scene ourselves" plan. | | |

## Install snippets

```
pip install windows-capture          # 2.0.1, MIT, Windows x64, Python 3.9+
pip install dxcam                    # 0.3.0 fallback, MIT, Python 3.10+
pip install mss                      # 10.2.0, MIT
pip install "SpoutGL<0.1.2"          # optional, 0.1.1 on Python 3.10
pip install pillow                   # optional, for GIF/WebP
```

## Pitfalls on Windows 10 and 11

- A WE pop-out window should be a normal visible window on another monitor. If it is minimised, expect no frames.
- A 2017 Steam report says OBS window capture of the pop-out needed the CEF flag `--disable-d3d11`. Treat that as old and test it.
- A hardware-accelerated browser or an app with DRM video returns black frames in both DXGI and WGC. The FAQ says to turn off hardware acceleration in that browser.
- WGC needs Windows 10 version 1903 or later for window capture (my knowledge, not re-verified here). The FAQ says WGC behaves correctly on Windows 11 24H2 only.
- Keep the capture thread separate from the GL thread. Always copy the frame out inside the callback. The `dxcam` page warns that its ring-buffer views are overwritten by later captures.
- DPI scaling: the capture size is the physical pixel size of the window, so always resize to 1280x720 for the texture.

## Minimal code sketch (frames to numpy)

I could not verify the Python `Frame` attributes for `windows-capture` 2.0.1. The README example only uses `frame.save_as_image()`, and `to_numpy()` is documented only for the DXGI path. Check `frame.frame_buffer` and `start_free_threaded` before relying on them.

```python
import threading
from windows_capture import WindowsCapture, Frame, InternalCaptureControl

latest, lock = [None], threading.Lock()
cap = WindowsCapture(cursor_capture=False, draw_border=False,
                     window_name="Wallpaper #1", minimum_update_interval=16)

@cap.event
def on_frame_arrived(frame: Frame, ctl: InternalCaptureControl):
    arr = frame.frame_buffer            # unverified in 2.0.1: BGRA (h, w, 4) uint8
    with lock:
        latest[0] = arr.copy()          # copy: buffer is reused

@cap.event
def on_closed():
    pass

ctl = cap.start_free_threaded()         # unverified name; returns a stop handle

def get_frame():                        # call from the GL thread
    with lock:
        return latest[0]                # then moderngl: tex.write(f.tobytes()) with BGRA swizzle
```

## Could not verify
- Whether `cv2.imreadanimation` exists in the opencv-python wheels for Python 3.10, and its exact Python signature.
- Pillow's animated WebP/APNG support (no documentation read).
- Whether `WDA_EXCLUDEFROMCAPTURE` removes our window from DXGI Desktop Duplication.
- Whether `draw_border=False` removes the yellow border for an unpackaged Python script.
- The `windows-capture` 2.0.1 frame API and `start_free_threaded`.
- Real fps at 1280x720 on the user's hardware (all fps numbers above are library authors' claims).
- Exact `project.json` `type` strings for web, video and application; the folder contents of a workshop item.
- RePKG's last release date and whether it still works on current WE builds.
- `pyspout` and `spout-python` (not looked up), and whether the NDI runtime is bundled in the `cyndilib` or `ndi-python` wheels.

Sources (accessed 2026-12-16):
- [windows-capture PyPI](https://pypi.org/project/windows-capture/) and [its release JSON](https://pypi.org/pypi/windows-capture/json)
- [windows-capture Python README](https://raw.githubusercontent.com/NiiightmareXD/windows-capture/main/windows-capture-python/README.md)
- [dxcam PyPI](https://pypi.org/project/dxcam/) and [its release JSON](https://pypi.org/pypi/dxcam/json)
- [mss PyPI](https://pypi.org/project/mss/)
- [d3dshot JSON](https://pypi.org/pypi/d3dshot/json)
- [winsdk PyPI](https://pypi.org/project/winsdk/)
- [SpoutGL PyPI](https://pypi.org/project/SpoutGL/), [its 0.1.1 JSON](https://pypi.org/pypi/SpoutGL/0.1.1/json) and the [repo receiver example](https://raw.githubusercontent.com/jlai/Python-SpoutGL/main/examples/image/receiver.py)
- [cyndilib PyPI](https://pypi.org/project/cyndilib/) and [its JSON](https://pypi.org/pypi/cyndilib/json)
- [ndi-python PyPI](https://pypi.org/project/ndi-python/)
- [Pillow JSON](https://pypi.org/pypi/Pillow/json)
- [opencv-python releases](https://github.com/opencv/opencv-python/releases)
- [OpenCV 4.12 announcement (via search only)](https://opencv.org/opencv-4-12-0-is-now-available/)
- [WE CLI help](https://help.wallpaperengine.io/en/functionality/cli.html), [editing wallpapers](https://help.wallpaperengine.io/en/functionality/editingwallpapers.html), [web overview](https://docs.wallpaperengine.io/en/web/overview.html), [scene overview](https://docs.wallpaperengine.io/en/scene/overview.html)
- [RePKG](https://github.com/notscuffed/repkg), [linux-wallpaperengine](https://github.com/Almamu/linux-wallpaperengine)
- [Microsoft screen capture overview](https://learn.microsoft.com/en-us/windows/uwp/audio-video-camera/screen-capture), [IsBorderRequired](https://learn.microsoft.com/en-us/uwp/api/windows.graphics.capture.graphicscapturesession.isborderrequired), [SetWindowDisplayAffinity](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setwindowdisplayaffinity)
- [DXGI vs WGC FAQ](https://sageinfinity.github.io/docs/FAQ/dxgiwgc)
- [Steam thread, Cathodemer (not WE)](https://steamcommunity.com/app/697860/discussions/0/3108017414046425008)
- Search-only (not opened): OBS forum threads on window capture and virtual camera, a Qiita post (Dec 2023) on OBS virtual camera with OpenCV, an OpenCV forum thread on NV12 colours, and Steam threads on WE pop-out capture.

## Handoff
- Decision for the lead: build the texture-panel source as "capture window by title" with `windows-capture`, plus an optional "capture monitor region" fallback; add a "launch wallpaper in window" helper that runs `wallpaper64.exe -control openWallpaper -file <project.json> -playInWindow "<name>" -borderless`. Treat Spout as an optional extra, using `SpoutGL<0.1.2` on Python 3.10.
- Needs: jev-sonnet — a small prototype on a real Windows box that measures fps at 1280x720 and tests the unverified items (minimised window, the border, `WDA_EXCLUDEFROMCAPTURE` with DXGI and WGC, `frame.frame_buffer` and `start_free_threaded`, `cv2.imreadanimation` on a Python 3.10 opencv wheel). I could not run Windows code here (WSL, read-only).
- Unverified: all of the "Could not verify" list above, especially the minimised-window and exclude-from-capture behaviour.
- Open question for the user: is Python 3.10 a hard limit? Moving to 3.11 would allow the latest `SpoutGL`, `cyndilib` and `ndi-python`.
- No files were touched.