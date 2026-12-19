"""Live window capture (Windows Graphics Capture through the optional windows-capture package) as a Clip.
No tkinter or GL; the window list and the capture backend are injectable.
"""
import os
import threading
import time

import numpy as np

from media import VideoError

CAPTURE_MISSING = "창 가져오기 패키지가 없습니다. tools\\setup_windows.cmd 를 다시 실행하세요"
NO_FRAME_AFTER = 5.0  # seconds


def _enum_windows():
    """(hwnd, title, process id) of every visible top-level window."""
    if os.name != "nt":
        raise VideoError("창 가져오기는 Windows에서만 됩니다")
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    dwm = ctypes.WinDLL("dwmapi")
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [proc, wintypes.LPARAM]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    out = []

    def visit(hwnd, _):
        cloaked, pid = wintypes.DWORD(), wintypes.DWORD()
        dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)  # hidden store apps count as "visible"
        if user32.IsWindowVisible(hwnd) and not cloaked.value:
            buf = ctypes.create_unicode_buffer(user32.GetWindowTextLengthW(hwnd) + 1)
            user32.GetWindowTextW(hwnd, buf, len(buf))
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            out.append((hwnd, buf.value, pid.value))
        return True

    user32.EnumWindows(proc(visit), 0)
    return out


def _others(enum):
    """(hwnd, title) of titled windows outside this process (our projector and control windows are inside it)."""
    return [(h, t) for h, t, pid in (enum or _enum_windows)() if t and pid != os.getpid()]


def list_windows(enum=None):
    """Titles of the windows that can be captured."""
    return list(dict.fromkeys(t for _, t in _others(enum)))


def find_window(title, enum=None):
    """Handle of the window with exactly this title (never one of ours), or None. Several windows with one title:
    the lowest handle, so the choice does not change with the z-order while they stay open."""
    return min((h for h, t in _others(enum) if t == title), default=None)


def _windows_capture(**kw):
    try:
        from windows_capture import WindowsCapture
    except ImportError:
        raise VideoError(CAPTURE_MISSING)
    return WindowsCapture(**kw)


def _ignore_frame(frame, control):
    pass


def _ignore_closed():
    pass


def _detach(cap):
    """Let go of our callbacks. No-ops, not None: the library raises on a late callback without a handler."""
    if cap is not None:
        cap.frame_handler, cap.closed_handler = _ignore_frame, _ignore_closed


class WindowClip:
    """Latest frame of a window, with Clip's attributes. live: get() ignores the index, seq counts new frames.
    Until the first frame arrives it is a tiny black picture, so opening never waits."""
    live, is_still, n, fps, decoded_bytes = True, False, 1, 30.0, 0

    def __init__(self, title, factory=None, enum=None):
        hwnd = find_window(title, enum)
        if hwnd is None:
            raise VideoError(f"창을 찾을 수 없음: {title}")
        self.name, self.w, self.h, self.seq = title, 2, 2, 0
        self.opened = time.monotonic()
        self._frame, self._lock = np.zeros((2, 2, 3), np.uint8), threading.Lock()
        self._closed = self._stopped = self._warned_closed = self._warned_empty = False
        cap = None
        try:
            # by handle: the library's window_name is a substring match and could pick our own window.
            # draw_border and the update interval stay unset: older Windows refuses to start with them.
            cap = (factory or _windows_capture)(window_hwnd=hwnd, cursor_capture=False)

            @cap.event
            def on_frame_arrived(frame, control):
                rgb = np.ascontiguousarray(frame.frame_buffer[:, :, 2::-1])  # a copy: the buffer is reused
                if rgb.size:
                    with self._lock:
                        if not self._stopped:
                            self._frame, self.seq = rgb, self.seq + 1
                            self.h, self.w = rgb.shape[:2]

            @cap.event
            def on_closed():
                self._closed = True

            self._cap, self._control = cap, cap.start_free_threaded()
        except VideoError:
            raise
        except Exception as e:
            _detach(cap)
            raise VideoError(f"창 화면을 가져오지 못했습니다: {e}")

    def describe(self):
        return f"창: {self.name}  {self.w}x{self.h}" if self.seq else f"창: {self.name}"

    def get(self, i):
        with self._lock:
            return self._frame

    def take_warning(self, now=None):
        """A Korean warning for the status line, each kind once, or None. The last picture stays either way."""
        if self._stopped:
            return None
        if self._closed and not self._warned_closed:
            self._warned_closed = True
            return f"창이 닫혔습니다: {self.name} (마지막 화면 유지)"
        now = time.monotonic() if now is None else now
        # only before the first frame: a window that does not change sends no more frames
        if not (self.seq or self._closed or self._warned_empty) and now - self.opened > NO_FRAME_AFTER:
            self._warned_empty = True
            return f"창 화면이 들어오지 않습니다: {self.name} (최소화되어 있는지 확인하세요)"
        return None

    def close(self):
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            self._frame = np.zeros((2, 2, 3), np.uint8)
        try:  # not under the lock: stop() waits for the callback thread, which takes it
            self._control.stop()
        except Exception as e:  # already finished, window gone, ...
            print(f"창 가져오기 종료 실패: {e}")
        _detach(self._cap)
        self._cap = self._control = None
