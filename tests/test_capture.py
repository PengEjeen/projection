import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import capture  # noqa: E402
import media  # noqa: E402
from media import VideoError  # noqa: E402

ME = os.getpid()


def windows(*titles):
    return lambda: [(100 + i, t, ME + 1) for i, t in enumerate(titles)]


class Backend:
    """Fake windows_capture.WindowsCapture + its free-threaded control."""

    def __init__(self, **kw):
        self.kw, self.stopped, self.handlers = kw, 0, {}

    def event(self, f):  # like the library: kept as frame_handler / closed_handler
        setattr(self, {"on_frame_arrived": "frame_handler", "on_closed": "closed_handler"}[f.__name__], f)
        self.handlers[f.__name__] = f
        return f

    def start_free_threaded(self):
        return self

    def stop(self):
        self.stopped += 1

    def frame(self, bgra):
        self.frame_handler(type("F", (), {"frame_buffer": bgra})(), None)

    def closed(self):
        self.closed_handler()


def bgra(w, h, b=1, g=2, r=3):
    a = np.zeros((h, w, 4), np.uint8)
    a[:] = (b, g, r, 255)
    return a


def clip_for(title="Chrome"):
    made = []

    def factory(**kw):
        made.append(Backend(**kw))
        return made[-1]

    return capture.WindowClip(title, factory, windows("Chrome", "Chrome - other")), made[0]


def test_list_windows_excludes_our_process_only():
    rows = [(1, "Chrome", ME + 1), (2, "grid_map", ME), (3, "scan", ME + 1), (4, "my own dialog", ME),
            (5, "", ME + 1), (9, "Chrome", ME + 2), (7, "grid_map - GitHub", ME + 1)]
    assert capture.list_windows(lambda: rows) == ["Chrome", "scan", "grid_map - GitHub"]
    assert capture.find_window("scan", lambda: rows) == 3
    assert capture.find_window("grid_map", lambda: rows) is None
    assert capture.find_window("Chrom", lambda: rows) is None  # exact titles only
    # same title twice: the lowest handle, whatever the z-order is at the moment
    assert capture.find_window("Chrome", lambda: rows) == 1
    assert capture.find_window("Chrome", lambda: rows[::-1]) == 1


@pytest.mark.skipif(os.name == "nt", reason="non-Windows message")
def test_list_windows_without_windows_is_a_korean_error():
    with pytest.raises(VideoError, match="Windows"):
        capture.list_windows()


def test_captures_by_handle_and_converts_bgra_to_rgb():
    clip, b = clip_for()
    assert b.kw["window_hwnd"] == 100 and "window_name" not in b.kw  # window_name is a substring match
    assert clip.live and clip.n == 1 and not clip.is_still and clip.decoded_bytes == 0 and clip.seq == 0
    assert clip.name == "Chrome" and clip.get(0).shape == (clip.h, clip.w, 3) and not clip.get(0).any()
    src = bgra(6, 4)
    clip_frame = (b.frame(src), clip.get(0))[1]
    src[:] = 0  # the library reuses its buffer: the clip must hold a copy
    assert clip_frame.shape == (4, 6, 3) and tuple(clip_frame[0, 0]) == (3, 2, 1) and (clip.w, clip.h) == (6, 4)
    assert clip_frame.flags.c_contiguous and "6x4" in clip.describe()


def test_latest_frame_wins_and_seq_moves():
    clip, b = clip_for()
    b.frame(bgra(4, 2, r=10))
    b.frame(bgra(8, 2, r=20))
    assert clip.seq == 2 and clip.get(0)[0, 0, 0] == 20 and (clip.w, clip.h) == (8, 2)


def test_closed_window_keeps_last_frame_and_warns_once():
    clip, b = clip_for()
    b.frame(bgra(4, 2, r=10))
    assert clip.take_warning() is None
    b.closed()
    assert clip.get(0)[0, 0, 0] == 10
    assert "닫" in clip.take_warning() and clip.take_warning() is None


def test_no_frame_warns_once_after_a_while():
    clip, b = clip_for()
    t = clip.opened
    assert clip.take_warning(t + 1) is None
    assert "최소화" in clip.take_warning(t + capture.NO_FRAME_AFTER + 1)
    assert clip.take_warning(t + 100) is None


def test_close_stops_once_never_raises_and_ignores_late_frames():
    clip, b = clip_for()
    b.frame(bgra(4, 2, r=10))
    clip.close()
    clip.close()
    assert b.stopped == 1
    b.frame(bgra(4, 2, r=99))
    b.closed()
    assert clip.take_warning() is None
    assert clip.get(0).shape == (2, 2, 3) and clip.seq == 1  # the full frame is let go
    # the backend no longer holds the clip
    assert b.frame_handler.__closure__ is None and b.closed_handler.__closure__ is None
    clip, b = clip_for()
    b.stop = lambda: (_ for _ in ()).throw(RuntimeError("already stopped"))
    clip.close()


def test_absent_window_and_start_failure_are_video_errors():
    with pytest.raises(VideoError, match="창을 찾을 수 없음: nope"):
        capture.WindowClip("nope", Backend, windows("Chrome"))

    def boom(**kw):
        raise OSError("denied")

    with pytest.raises(VideoError, match="가져오지 못"):
        capture.WindowClip("Chrome", boom, windows("Chrome"))


def test_start_failure_lets_go_of_the_backend():
    made = []

    class NoStart(Backend):
        def start_free_threaded(self):
            raise OSError("denied")

    with pytest.raises(VideoError):
        capture.WindowClip("Chrome", lambda **kw: made.append(NoStart(**kw)) or made[-1], windows("Chrome"))
    assert made[0].frame_handler.__closure__ is None and made[0].closed_handler.__closure__ is None


def test_missing_package_korean_hint(monkeypatch):
    monkeypatch.setitem(sys.modules, "windows_capture", None)  # import raises ImportError
    with pytest.raises(VideoError, match="setup_windows.cmd"):
        capture.WindowClip("Chrome", enum=windows("Chrome"))


def test_load_media_window_value(monkeypatch):
    made = []
    monkeypatch.setattr(capture, "_windows_capture", lambda **kw: made.append(Backend(**kw)) or made[-1])
    monkeypatch.setattr(capture, "_enum_windows", windows(r"a/b.mp4 - C:\x"))
    clip = media.load_media("window:" + r"a/b.mp4 - C:\x", max_bytes=0)
    assert clip.live and clip.name == r"a/b.mp4 - C:\x" and made[0].kw["window_hwnd"] == 100
    assert media.is_window("window:x") and not media.is_window("C:/window.mp4")
    assert media.video_budget([clip]) == media.VIDEO_MAX_BYTES
    with pytest.raises(VideoError, match="창을 찾을 수 없음"):
        media.load_media("window:gone")
