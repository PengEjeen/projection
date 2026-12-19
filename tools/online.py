"""Link download with a yt-dlp subprocess. No tkinter: the UI calls Download.poll() from its own loop."""
import hashlib
import os
import queue
import re
import shutil
import subprocess
import threading
from urllib.parse import urlsplit

WINDOWS = os.name == "nt"
YTDLP_MISSING = "yt-dlp가 없습니다. tools\\setup_windows.cmd 를 다시 실행한 뒤 시도하세요"
# video only (no sound needed), so no ffmpeg merge; H.264 first because opencv decodes it everywhere.
# Plain `bv` also takes unknown or above-720 heights; streams with sound come last.
FORMAT = "bv[vcodec^=avc1][height<=720]/bv[vcodec^=h264][height<=720]/bv[height<=720]/bv/bv*/b"
SORT = "res:720,vcodec:h264"  # the largest up to 720p, else the smallest above
LINES_PER_POLL = 200  # keeps one UI tick short however fast yt-dlp prints
PERCENT = re.compile(r"\[download\]\s+(\d+(?:\.\d+)?)%")


def check_url(text):
    url = (text or "").strip()
    try:
        u = urlsplit(url)
        ok = u.scheme in ("http", "https") and bool(u.netloc) and not any(c <= " " for c in url)
    except ValueError:
        ok = False
    if not ok:
        raise ValueError("http:// 또는 https:// 로 시작하는 링크를 붙여넣으세요")
    return url


def find_ytdlp():
    # ask for the .exe on Windows: a .bat/.cmd would run through cmd.exe, which reads & in a URL as a command
    exe = shutil.which("yt-dlp.exe" if WINDOWS else "yt-dlp")
    if exe:
        return None if exe.lower().endswith((".bat", ".cmd")) else exe
    # a running app keeps its old PATH after winget install: per-user, then machine-wide links (as setup checks)
    for var, sub in (("LOCALAPPDATA", "Microsoft"), ("ProgramW6432", ""), ("ProgramFiles", "")):
        link = os.path.join(os.environ.get(var, ""), sub, "WinGet", "Links", "yt-dlp.exe")
        if os.path.isabs(link) and os.path.isfile(link):
            return link
    return None


def build_cmd(exe, url, out_dir):
    tag = hashlib.sha1(url.encode("utf-8", "replace")).hexdigest()[:8]  # two sites' video.mp4 must not share a file
    return [exe, "--ignore-config", "--no-playlist", "--playlist-items", "1", "--newline", "--progress",
            "--restrict-filenames", "--encoding", "utf-8", "-f", FORMAT, "-S", SORT,
            "-o", os.path.join(out_dir.replace("%", "%%"), "%(extractor)s-%(id).80s-" + tag + ".%(ext)s"),
            "--print", "before_dl:PART:%(filename)s", "--print", "after_move:FILE:%(filepath)s", "--", url]


class Download:
    """One running yt-dlp. ValueError (Korean) if it cannot start."""

    _running = {}  # (url, folder) -> process: two of them would write, and cancel-delete, the same files
    _lock = threading.Lock()
    # shortcut: two spellings of one video's URL are not matched; track the PART name if that ever happens

    def __init__(self, url, out_dir, popen=subprocess.Popen):
        url = check_url(url)
        exe = find_ytdlp()
        if not exe:
            raise ValueError(YTDLP_MISSING)
        self.out_dir = os.path.abspath(out_dir)
        self._key = url, os.path.normcase(os.path.realpath(self.out_dir))
        with self._lock:
            other = self._running.get(self._key)
            if other and other.poll() is None:
                raise ValueError("이미 받고 있는 링크입니다")
            try:
                os.makedirs(self.out_dir, exist_ok=True)
                self.proc = popen(build_cmd(exe, url, self.out_dir), stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError as e:
                raise ValueError("다운로드를 시작하지 못했습니다: %s" % e)
            self._running[self._key] = self.proc
        self.percent = self.path = self._part = self._result = None
        self._error, self._eof = "", False
        self._lines = queue.Queue()
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self):
        try:
            for line in self.proc.stdout:
                self._lines.put(line)
        finally:
            self._lines.put(None)
            self.proc.stdout.close()  # here: closing from another thread would block on a pending read

    def _drain(self, limit):
        while limit > 0 and not self._lines.empty():
            limit -= 1
            line = self._lines.get_nowait()
            if line is None:
                self._eof = True
                continue
            line = line.rstrip("\r\n")
            m = PERCENT.match(line)
            if m:
                self.percent = float(m.group(1))
            elif line.startswith("PART:"):
                self._part = line[5:]
            elif line.startswith("FILE:"):
                self.path = line[5:]
            elif line.startswith("ERROR:"):
                self._error = line

    def poll(self):
        """(state 'running'|'done'|'failed', percent|None, path|None, message); never blocks."""
        if self._result:
            return self._result
        self._drain(LINES_PER_POLL)
        code = self.proc.poll() if self._eof else None
        if code is None:
            return "running", self.percent, None, "받는 중"
        return self._finish(code)

    def _finish(self, code):
        if code == 0 and self.path:
            result = "done", 100.0, self.path, "다운로드 완료"
        elif code == 0:
            result = "failed", self.percent, None, "받은 영상이 없습니다 (링크에 영상이 없거나 지원되지 않음)"
        else:
            why = self._error or "yt-dlp 종료 코드 %s" % code
            result = "failed", self.percent, None, "다운로드 실패: " + why
        return self._close(result)

    def _close(self, result):
        self._result = result
        with self._lock:  # a process that survived cancel() stays registered
            if self.proc.poll() is not None and self._running.get(self._key) is self.proc:
                del self._running[self._key]
        return result

    def cancel(self):
        """Stop yt-dlp and delete its partial files; never raises. A process that has exited keeps its result."""
        if self._result:
            return
        code = self.proc.poll()
        if code is not None:
            self._reader.join(timeout=2)
            self._drain(self._lines.qsize())
            self._finish(code)
            return
        stopped = self._kill()
        self._reader.join(timeout=2)
        self._drain(self._lines.qsize())
        if self.path and self.proc.poll() == 0:  # it finished just as we tried to stop it
            self._finish(0)
            return
        self._remove_partials()
        self._close(("failed", self.percent, None, "다운로드를 취소했습니다" if stopped else
                     "다운로드를 중단했지만 yt-dlp/ffmpeg 가 아직 실행 중일 수 있습니다. 작업 관리자를 확인하세요"))

    def _kill(self):
        """True only if the process (on Windows, its whole tree) is confirmed gone."""
        ok = True
        if WINDOWS:  # kill() would leave yt-dlp's child processes running
            try:
                ok = subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)], capture_output=True,
                                    timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                                    ).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                ok = False
        try:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        return ok

    def _remove_partials(self):
        if not self._part:
            return
        name = os.path.basename(self._part)
        stem, ext = os.path.splitext(name)
        partial = re.compile(re.escape(name) + r"(\.ytdl|\.part(-Frag\d+(\.part)?)?)|" + re.escape(stem + ".temp" + ext))
        try:
            names = os.listdir(self.out_dir)
        except OSError:
            return
        for f in names:
            if partial.fullmatch(f):
                try:  # one locked file must not keep the others
                    os.remove(os.path.join(self.out_dir, f))
                except OSError:
                    pass
