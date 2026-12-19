"""Estimate projector->camera latency and settle time. Opens a FULLSCREEN window on the projector.
Usage: python pattern_latency.py [camera_index] [monitor_index]   (monitor_index per glfw, 0=primary)
Press Ctrl+C in the console to abort."""
import sys
import time
import cv2
import glfw
import numpy as np

cam_idx = int(sys.argv[1]) if len(sys.argv) > 1 else 0
mon_idx = int(sys.argv[2]) if len(sys.argv) > 2 else 1
FLIPS = 10

glfw.init()
mons = glfw.get_monitors()
for i, m in enumerate(mons):
    print(i, glfw.get_monitor_name(m), glfw.get_video_mode(m))
mon = mons[mon_idx]
vm = glfw.get_video_mode(mon)
win = glfw.create_window(vm.size.width, vm.size.height, "pattern", mon, None)
glfw.make_context_current(win)
glfw.swap_interval(1)
from OpenGL import GL  # noqa: E402  (pip install PyOpenGL if missing)

def show(v):
    GL.glClearColor(v, v, v, 1)
    GL.glClear(GL.GL_COLOR_BUFFER_BIT)
    glfw.swap_buffers(win)
    return time.perf_counter()

cap = cv2.VideoCapture(cam_idx, cv2.CAP_DSHOW)
for _ in range(15):
    cap.read()

def level():
    ok, f = cap.read()
    return time.perf_counter(), float(f.mean()) if ok else None

show(0.0)
time.sleep(1.5)
lo = np.mean([level()[1] for _ in range(10)])
show(1.0)
time.sleep(1.5)
hi = np.mean([level()[1] for _ in range(10)])
print(f"camera black={lo:.1f} white={hi:.1f}")
if hi - lo < 20:
    sys.exit("contrast too low: camera not seeing the projector")

lat, settle = [], []
for k in range(FLIPS):
    target = k % 2 == 0  # True -> go white
    show(0.0 if not target else 1.0)  # flip
    t0 = time.perf_counter()
    t_first = t_done = None
    while time.perf_counter() - t0 < 2.0:
        t, b = level()
        frac = (b - lo) / (hi - lo)
        frac = frac if target else 1 - frac
        if t_first is None and frac > 0.1:
            t_first = t - t0
        if frac > 0.95:
            t_done = t - t0
            break
    if t_first is not None and t_done is not None:
        lat.append(t_first)
        settle.append(t_done)
    time.sleep(0.5)
glfw.terminate()
cap.release()
if lat:
    print(f"latency (first 10% change): median {np.median(lat)*1000:.0f} ms, max {max(lat)*1000:.0f} ms")
    print(f"settle (95%): median {np.median(settle)*1000:.0f} ms, max {max(settle)*1000:.0f} ms")
    print(f"=> wait at least {max(settle)*1000+50:.0f} ms after each pattern change")
else:
    print("no transitions measured")
