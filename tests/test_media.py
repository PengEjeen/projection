import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import media  # noqa: E402
from media import VideoError, VideoSource  # noqa: E402

cv2 = pytest.importorskip("cv2")


def test_speed_start_restart_loop_pause():
    v = VideoSource(n=100, fps=10)
    assert v.speed == 1.0 and v.start == 0.0
    v = VideoSource(n=100, fps=10, speed=2)
    v.play(0.0)
    assert v.index(1.0) == 20  # 2 * fps after 1 s
    v = VideoSource(n=100, fps=10, start=3.0)
    assert v.index(0.0) == 30  # paused: shows the start frame
    v.play(10.0)
    assert v.index(10.5) == 35
    v.restart(20.0)
    assert v.playing and v.index(20.0) == 30
    v = VideoSource(n=10, fps=10, speed=2, start=0.5)
    v.play(0.0)
    assert v.index(0.25) == 0  # (0.5 + 0.5) * 10 = 10 -> wraps to 0
    assert v.index(0.3) == 1
    v.pause(0.3)
    assert v.index(99.0) == 1
    v.resume(100.0)
    assert v.index(100.05) == 2  # 0.3 + 0.05 = 0.35 -> (0.7 + 0.5) * 10 = 12 % 10
    v.loop = False
    assert v.index(500.0) == 9


def test_speed_clamped_and_set_speed_keeps_position():
    assert VideoSource(10, 10, speed=100).speed == 4.0
    assert VideoSource(10, 10, speed=0.0).speed == 0.25
    v = VideoSource(n=1000, fps=10, speed=1.0)
    v.play(0.0)
    assert v.index(2.0) == 20
    v.set_speed(2.0, 2.0)
    assert v.index(2.0) == 20 and v.index(3.0) == 40


def test_still_always_frame_zero():
    v = VideoSource(n=1, fps=1.0, speed=3, start=5.0)
    v.play(0.0)
    assert v.index(123.4) == 0


def _png(path, color=(10, 20, 200)):  # BGR on disk
    img = np.zeros((6, 8, 3), np.uint8)
    img[:] = color
    ok, buf = cv2.imencode(path.suffix or ".png", img)
    assert ok
    buf.tofile(str(path))


def test_load_image_non_ascii_path(tmp_path):
    d = tmp_path / "한글 폴더"
    d.mkdir()
    p = d / "그림.png"
    _png(p)
    clip = media.load_image(str(p))
    assert clip.n == 1 and clip.is_still and (clip.w, clip.h) == (8, 6)
    f = clip.get(0)
    assert f.shape == (6, 8, 3) and f.dtype == np.uint8
    assert tuple(f[0, 0]) == (200, 20, 10)  # RGB
    assert clip.decoded_bytes == 8 * 6 * 3


@pytest.mark.parametrize("ext", [".png", ".jpg", ".jpeg", ".bmp", ".webp"])
def test_load_image_formats(tmp_path, ext):
    p = tmp_path / ("x" + ext)
    _png(p, (0, 0, 255))
    f = media.load_media(str(p)).get(0)
    assert f[3, 3, 0] > 200 and f[3, 3, 2] < 60


def test_load_image_errors(tmp_path):
    with pytest.raises(VideoError, match="찾을 수 없음"):
        media.load_image(str(tmp_path / "nope.png"))
    e = tmp_path / "empty.png"
    e.write_bytes(b"")
    with pytest.raises(VideoError, match="비어"):
        media.load_image(str(e))
    b = tmp_path / "bad.png"
    b.write_bytes(b"not an image at all")
    with pytest.raises(VideoError, match="디코드|열 수 없음"):
        media.load_image(str(b))


def test_ext_constants():
    assert media.is_image_path("A/b.PNG") and media.is_image_path("x.jpeg") and not media.is_image_path("x.mp4")
    assert ".gif" in media.MEDIA_EXTS and ".mp4" in media.VIDEO_EXTS and ".png" in media.IMAGE_EXTS
    assert set(media.IMAGE_EXTS) | set(media.VIDEO_EXTS) <= set(media.MEDIA_EXTS)
    assert media.FILETYPES[-1] == ("모든 파일", "*.*")
    assert any("영상" in n for n, _ in media.FILETYPES) and any("그림" in n for n, _ in media.FILETYPES)


def test_load_media_accepts_pathlib(tmp_path):
    p = tmp_path / "x.png"
    _png(p)
    assert media.load_media(p).n == 1 and not media.is_window(p)


def test_load_media_video_real(tmp_path):
    p = tmp_path / "v.mp4"
    w = cv2.VideoWriter(str(p), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (32, 16))
    if not w.isOpened():
        pytest.skip("no mp4 writer")
    for _ in range(5):
        w.write(np.full((16, 32, 3), 128, np.uint8))
    w.release()
    clip = media.load_media(str(p))
    assert clip.n == 5 and not clip.is_still


class FakeCap:
    def __init__(self, opened=True, frames=3, w=4, h=2, fps=10.0):
        self.opened, self.frames, self.w, self.h, self.fps, self.i = opened, frames, w, h, fps, 0

    def isOpened(self):
        return self.opened

    def get(self, prop):
        return {1: self.frames, 2: self.fps, 3: self.w, 4: self.h}[prop]

    def read(self):
        if self.i >= self.frames:
            return False, None
        self.i += 1
        return True, np.zeros((self.h, self.w, 3), np.uint8)

    def release(self):
        pass


class FakeCv2:
    CAP_PROP_FRAME_COUNT, CAP_PROP_FPS, CAP_PROP_FRAME_WIDTH, CAP_PROP_FRAME_HEIGHT = 1, 2, 3, 4
    CAP_PROP_POS_FRAMES = 5

    def __init__(self, cap, anim=None):
        self.cap = cap
        if anim is not None:
            self.imreadanimation = anim

    def VideoCapture(self, path):
        return self.cap


def test_unreadable_gif_korean_error(tmp_path):
    p = tmp_path / "a.gif"
    p.write_bytes(b"GIF89a")
    with pytest.raises(VideoError, match="열 수 없음"):
        media.load_media(str(p), cv2=FakeCv2(FakeCap(opened=False)))


def test_gif_falls_back_to_videocapture_when_animation_fails(tmp_path):
    p = tmp_path / "a.gif"
    p.write_bytes(b"GIF89a")

    def boom(path):
        raise RuntimeError("no")

    clip = media.load_media(str(p), cv2=FakeCv2(FakeCap(frames=3), anim=boom))
    assert clip.n == 3


def test_gif_via_imreadanimation(tmp_path):
    p = tmp_path / "a.gif"
    p.write_bytes(b"GIF89a")
    frames = [np.full((2, 4, 3), i * 10, np.uint8) for i in range(3)]

    class Anim:
        frames, durations = None, [100, 100, 200]

    Anim.frames = frames

    def ok(path):
        return True, Anim

    clip = media.load_media(str(p), cv2=FakeCv2(FakeCap(opened=False), anim=ok))
    assert clip.n == 3 and clip.fps == pytest.approx(3 / 0.4)
    assert clip.get(1)[0, 0, 0] == 10


def test_gif_animation_over_budget_streams(tmp_path):
    p = tmp_path / "a.gif"
    p.write_bytes(b"GIF89a")

    class Anim:
        frames = [np.zeros((100, 100, 3), np.uint8)] * 3
        durations = [100] * 3

    fake = FakeCv2(FakeCap(frames=7), anim=lambda q: (True, Anim))
    clip = media.load_media(str(p), cv2=fake, max_bytes=50)  # animation too big -> streamed VideoCapture
    assert clip.n == 7 and clip.decoded_bytes == 0


def test_video_non_ascii_path_hint(tmp_path, monkeypatch):
    p = tmp_path / "영상.mp4"
    p.write_bytes(b"x")
    monkeypatch.setattr(media, "_on_windows", lambda: True)
    with pytest.raises(VideoError) as ei:
        media.load_video(str(p), cv2=FakeCv2(FakeCap(opened=False)))
    assert "열 수 없음" in str(ei.value) and "영문 경로" in str(ei.value)
    monkeypatch.setattr(media, "_on_windows", lambda: False)
    with pytest.raises(VideoError) as ei:
        media.load_video(str(p), cv2=FakeCv2(FakeCap(opened=False)))
    assert "영문 경로" not in str(ei.value)


class SeekCap:
    """Streaming capture that claims n+1 frames but holds n (frame k is filled with k)."""
    def __init__(self, real=100):
        self.real, self.pos = real, 0

    def get(self, prop):
        return self.real + 1

    def set(self, prop, i):
        self.pos = int(i)

    def grab(self):
        self.pos += 1

    def read(self):
        if self.pos >= self.real:
            return False, None
        self.pos += 1
        return True, np.full((2, 4, 3), self.pos - 1, np.uint8)

    def release(self):
        pass


@pytest.mark.parametrize("loop", [True, False])
def test_streamed_clip_overreported_frame_count(loop):
    clip = media.Clip("v.mp4", 101, 10.0, 4, 2, cap=SeekCap(), cv2=FakeCv2(None))
    src = media.VideoSource(101, 10.0, loop=loop)
    for i in range(101):
        assert clip.get(i)[0, 0, 0] == min(i, 99)  # the missing last frame keeps showing frame 99
    assert clip.n == 100
    src.n = clip.n
    src.play(0.0)
    assert src.index(10.0) == (0 if loop else 99)  # wraps / holds at the real end
    assert clip.get(src.index(10.0))[0, 0, 0] == (0 if loop else 99)


def test_streamed_clip_frame_zero_failure_is_fatal():
    with pytest.raises(VideoError):
        media.Clip("v.mp4", 5, 10.0, 4, 2, cap=SeekCap(0), cv2=FakeCv2(None)).get(0)


def test_video_budget_counts_a_shared_clip_once():
    clip = media.Clip("a.mp4", 100, 1.0, 1000, 1000, frames=[])  # 300 MB
    assert media.video_budget([clip, clip, None, clip]) == media.video_budget([clip]) > 0
