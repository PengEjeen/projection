# Spike: camera + projector probe (run by the USER in Windows)

Windows Python 3.10 and 3.12 are already installed. Run in PowerShell (not WSL).
`pattern_latency.py` opens a FULLSCREEN window on the projector, so only run it when you are ready.

```powershell
py -3.12 -m venv C:\projection_venv
C:\projection_venv\Scripts\pip install -r \\wsl$\Ubuntu\home\pengejeen\projection\spike\requirements.txt
cd \\wsl$\Ubuntu\home\pengejeen\projection\spike    # or copy the folder to C:\projection_spike and cd there
C:\projection_venv\Scripts\python capture_probe.py 0        # camera index 0 (try 1, 2 if wrong)
C:\projection_venv\Scripts\python pattern_latency.py 0 1    # camera 0, glfw monitor 1 (the projector)
```

Prerequisites: a webcam plugged in, the projector connected and set to Extend.
If running from a `\\wsl$` UNC path fails in cmd, copy the folder to a C: path first.

## capture_probe.py
Run it on native Windows Python (the venv above), not WSL. It opens no display windows.
Close other camera apps first (Camera, Teams, Logi software): DSHOW fails with E_FAIL / in-use errors when another app holds the camera.

- Default run: requests MJPG 1920x1080, autofocus off, prints the format the driver actually gave back, then sweeps
  exposure (-3,-5,-7,-9) for each backend (DSHOW, MSMF) and each AUTO_EXPOSURE value (0.25, 0.0, 1.0), tested independently.
  PASS = frame mean falls steadily (last < 60% of first) = that backend + AE value really locks exposure.
  FAIL = flat (auto-exposure still on) or `set()` returned False. Note MSMF treats any nonzero AE value as auto; only 0 is manual.
- `capture_probe.py 0 --lock-check 20 --backend DSHOW --ae 0.25 --exposure -5`: reads ~10 fps for 20 s and prints the mean per frame
  plus min/max/drift. Start it, then play a black / white / black slide in front of the camera.
  A real lock follows the slide and holds steady; auto-exposure shows a slow creep.

Outputs go to `out/<timestamp>/` next to the script: `probe_report.txt`, `probe_<backend>_ae<value>.png`. `pattern_latency.py` prints latency numbers on the console.
`pattern_latency.py` prints the monitor list first; check monitor 1 is the projector.
