"""Video for grid_map: wall-clock pacing (VideoSource), decoded Clip, load_video and the RAM budget.
Pure except that cv2 is imported lazily (and is injectable for tests); no tkinter or GL.
"""
import os

import numpy as np

VIDEO_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "out")
VIDEO_MAX_BYTES = 300e6  # decoded size below which a video is fully pre-decoded
TOTAL_MAX_BYTES = 600e6  # all pre-decoded videos together; further videos stream
SPEED_MIN, SPEED_MAX = 0.25, 4.0
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp")
VIDEO_EXTS = (".mp4", ".avi", ".mov", ".mkv", ".webm", ".m4v", ".wmv", ".gif")
MEDIA_EXTS = IMAGE_EXTS + VIDEO_EXTS
FILETYPES = [("영상", " ".join("*" + e for e in VIDEO_EXTS)), ("그림", " ".join("*" + e for e in IMAGE_EXTS)),
             ("영상/그림", " ".join("*" + e for e in MEDIA_EXTS)), ("모든 파일", "*.*")]
WINDOW_PREFIX = "window:"  # a saved panel source that is a captured window, not a file
CV2_MISSING = "opencv-python 설치 필요: tools\\setup_windows.cmd 를 다시 실행하세요"


# ---- video (pure pacing + thin cv2 glue; cv2 is imported only when a file is picked) ----

class VideoError(Exception):
    """User-facing message (Korean) for the panel status line."""


def frame_index_from_elapsed(elapsed, fps, n, loop):
    i = int(max(elapsed, 0.0) * fps + 1e-9)  # epsilon: 0.29*100 must be frame 29
    return i % n if loop else min(i, n - 1)


def clamp_speed(v):
    return min(max(float(v), SPEED_MIN), SPEED_MAX)


class VideoSource:
    """Wall-clock pacing: callers pass `now` (seconds). Starts paused at frame 0."""

    def __init__(self, n, fps, loop=True, *, speed=1.0, start=0.0):
        self.n, self.fps, self.loop = n, fps, loop
        self.speed, self.start = clamp_speed(speed), max(float(start), 0.0)
        self._acc, self._t0 = 0.0, None  # play time before the current run; start of the current run

    @property
    def playing(self):
        return self._t0 is not None

    def elapsed(self, now):
        return self._acc + (now - self._t0 if self._t0 is not None else 0.0)

    def index(self, now):
        if self.n <= 1:
            return 0  # still image: nothing to pace
        return frame_index_from_elapsed(self.elapsed(now) * self.speed + self.start, self.fps, self.n, self.loop)

    def set_speed(self, speed, now):
        """Change speed without the picture jumping (the accumulated play time is rescaled)."""
        speed = clamp_speed(speed)
        run = now - self._t0 if self._t0 is not None else 0.0
        self._acc = self.elapsed(now) * self.speed / speed - run
        self.speed = speed

    def resume(self, now):
        if self._t0 is None:
            self._t0 = now

    play = resume

    def pause(self, now):
        self._acc, self._t0 = self.elapsed(now), None

    def toggle(self, now):
        self.pause(now) if self.playing else self.resume(now)

    def restart(self, now):
        self._acc = 0.0
        if self.playing:
            self._t0 = now


class Clip:
    """Decoded frames as RGB uint8 [h, w, 3], row 0 = top. Pre-decoded list, or streamed with rewind."""

    def __init__(self, path, n, fps, w, h, frames=None, cap=None, cv2=None):
        self.name, self.n, self.fps, self.w, self.h = os.path.basename(path), n, fps, w, h
        self._frames, self._cap, self._cv2, self._pos, self._last = frames, cap, cv2, -1, None

    @property
    def is_still(self):
        return self.n == 1

    @property
    def decoded_bytes(self):
        """RAM held by pre-decoded frames (0 when streaming)."""
        return self.n * self.w * self.h * 3 if self._frames is not None else 0

    def describe(self):
        return f"{self.name}  {self.w}x{self.h}  {self.fps:.2f}fps  {self.n / self.fps:.1f}초"

    def get(self, i):
        if self._frames is not None:
            return self._frames[i]
        i = min(i, self.n - 1)  # n shrinks when the container over-reported it
        if i == self._pos:
            return self._last
        if i < self._pos:  # loop wrap / restart
            self._cap.set(self._cv2.CAP_PROP_POS_FRAMES, 0)
            self._pos = -1
        if i - self._pos - 1 > self.fps:  # long catch-up (panel was hidden): seek, grabbing would freeze the app
            self._cap.set(self._cv2.CAP_PROP_POS_FRAMES, i)
            self._pos = i - 1
        while self._pos < i - 1:
            self._cap.grab()
            self._pos += 1
        try:
            self._last = _rgb(self._cap)
        except VideoError:
            if i == 0 or self._last is None:
                raise
            self.n = i  # the container over-reported the frame count: i is past the real end, keep the last good frame
            return self._last
        self._pos = i
        return self._last

    def close(self):
        if self._cap is not None:
            self._cap.release()


def _rgb(cap):
    ok, f = cap.read()
    if not ok:
        raise VideoError("영상 디코드 실패 (프레임을 읽을 수 없음)")
    return np.ascontiguousarray(f[:, :, ::-1])


def video_budget(clips):
    """max_bytes for the next load_video: the per-video cap, shrunk so all pre-decoded clips stay under the total."""
    used = sum(c.decoded_bytes for c in set(clips) if c is not None)  # a group shares one clip
    return min(VIDEO_MAX_BYTES, max(TOTAL_MAX_BYTES - used, 0))


def _on_windows():
    return os.name == "nt"


def _cv2(cv2):
    if cv2 is not None:
        return cv2
    try:
        import cv2
    except ImportError:
        raise VideoError(CV2_MISSING)
    return cv2


def is_image_path(path):
    return os.path.splitext(path)[1].lower() in IMAGE_EXTS


def is_window(path):
    return os.fspath(path).startswith(WINDOW_PREFIX)


def load_image(path, cv2=None):
    """Still picture -> 1-frame Clip. imdecode(np.fromfile) so non-ASCII Windows paths work."""
    if not os.path.isfile(path):
        raise VideoError(f"파일을 찾을 수 없음: {path}")
    cv2 = _cv2(cv2)
    try:
        data = np.fromfile(path, np.uint8)
    except OSError as e:
        raise VideoError(f"그림 파일을 읽을 수 없음: {e}")
    if data.size == 0:
        raise VideoError(f"그림 파일이 비어 있음: {path}")
    try:
        img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    except Exception as e:
        raise VideoError(f"그림 디코드 실패: {e}")
    if img is None:
        raise VideoError(f"그림을 열 수 없음 (손상되었거나 지원하지 않는 형식): {path}")
    rgb = np.ascontiguousarray(img[:, :, ::-1])
    return Clip(path, 1, 1.0, rgb.shape[1], rgb.shape[0], frames=[rgb])


def _load_animation(path, cv2, max_bytes):
    """Animated gif/webp/png via cv2.imreadanimation (OpenCV >= 4.11); None when unavailable, failing or too big."""
    if not hasattr(cv2, "imreadanimation"):
        return None
    try:
        ok, anim = cv2.imreadanimation(path)
        fr = [f for f in anim.frames] if ok else []
        if not fr or any(f.dtype != np.uint8 or f.ndim != 3 or f.shape[2] not in (3, 4) for f in fr):
            return None
        h, w = fr[0].shape[:2]
        if any(f.shape[:2] != (h, w) for f in fr) or len(fr) * w * h * 3 >= max_bytes:
            return None  # shortcut: decoding already happened; over budget falls back to streaming VideoCapture
        secs = sum(anim.durations) / 1000.0
        fps = len(fr) / secs if secs > 0 and 1.0 <= len(fr) / secs <= 240.0 else 10.0
        return Clip(path, len(fr), fps, w, h, frames=[np.ascontiguousarray(f[:, :, 2::-1]) for f in fr])
    except Exception:
        return None


def load_media(path, cv2=None, max_bytes=VIDEO_MAX_BYTES):
    """"window:<title>" -> live capture.WindowClip; else dispatch by extension: still image, animation
    (gif/webp/png) or video -> Clip, or VideoError."""
    path = os.fspath(path)
    if is_window(path):
        from capture import WindowClip  # here: capture imports this module
        return WindowClip(path[len(WINDOW_PREFIX):])
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXTS or ext == ".gif":
        if not os.path.isfile(path):
            raise VideoError(f"파일을 찾을 수 없음: {path}")
        c = _cv2(cv2)
        if ext in (".gif", ".png", ".webp"):
            clip = _load_animation(path, c, max_bytes)
            if clip is not None:
                return clip
        if ext in IMAGE_EXTS:
            return load_image(path, c)
        return load_video(path, c, max_bytes)
    return load_video(path, cv2, max_bytes)


def load_video(path, cv2=None, max_bytes=VIDEO_MAX_BYTES):
    """Open a video -> Clip, or raise VideoError. cv2 is injectable for tests."""
    if not os.path.isfile(path):
        raise VideoError(f"파일을 찾을 수 없음: {path}")
    cv2 = _cv2(cv2)
    try:
        cap = cv2.VideoCapture(path)
        if not cap.isOpened():
            hint = "\n경로에 한글/특수문자가 있으면 열리지 않을 수 있음: 영문 경로로 옮겨 보세요" \
                if _on_windows() and not path.isascii() else ""
            raise VideoError(f"영상을 열 수 없음: {path}{hint}")
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = float(cap.get(cv2.CAP_PROP_FPS))
        w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        if n <= 0 or w <= 0 or h <= 0:
            raise VideoError(f"영상 프레임 정보를 읽을 수 없음: {path}")
        if not 1.0 <= fps <= 240.0:
            fps = 30.0  # shortcut: container reported no usable fps, assume 30
        if n * w * h * 3 < max_bytes:
            frames = []
            for _ in range(n):
                try:
                    frames.append(_rgb(cap))
                except VideoError:
                    break  # container over-reported the frame count
            cap.release()
            if not frames:
                raise VideoError(f"영상 디코드 실패: {path}")
            h, w = frames[0].shape[:2]  # the texture must match what was decoded, not what the file reports
            return Clip(path, len(frames), fps, w, h, frames=frames)
        clip = Clip(path, n, fps, w, h, cap=cap, cv2=cv2)
        clip.h, clip.w = clip.get(0).shape[:2]  # fail now, not mid-playback, if the first frame cannot be decoded
        return clip
    except VideoError:
        raise
    except Exception as e:  # cv2.error and friends must never crash the loop
        raise VideoError(f"영상 열기 실패: {e}")
