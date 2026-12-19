import functools
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import online  # noqa: E402

REAL_YTDLP = shutil.which("yt-dlp", path=os.path.dirname(sys.executable)) or online.find_ytdlp()

URL = "https://example.com/watch?v=abc&t=1"


class Proc:
    """Fake Popen: feeds `lines`, then (if `hang`) keeps stdout open until killed."""

    def __init__(self, lines=(), code=0, hang=False):
        self.lines, self.code, self.pid, self.killed = list(lines), code, 4321, False
        self.ended = threading.Event()
        if not hang:
            self.ended.set()
        self.stdout = self._read()

    def __call__(self, cmd, **kw):
        self.cmd, self.kw = cmd, kw
        return self

    def _read(self):
        yield from self.lines
        self.ended.wait(5)

    def poll(self):
        return self.code if self.ended.is_set() else None

    def kill(self):
        self.killed, self.code = True, -9
        self.ended.set()

    def wait(self, timeout=None):
        assert self.ended.wait(timeout)
        return self.code


@pytest.fixture(autouse=True)
def _exe(monkeypatch):
    monkeypatch.setattr(online, "find_ytdlp", lambda: "yt-dlp")
    monkeypatch.setattr(online, "WINDOWS", False)  # no test may reach the real taskkill; those that need it fake run()


def until(dl, cond):
    end = time.time() + 5
    while True:
        r = dl.poll()
        if cond(r):
            return r
        assert time.time() < end, r
        time.sleep(0.01)


def finished(dl):
    return until(dl, lambda r: r[0] != "running")


def test_no_tkinter():
    code = "import sys; sys.path.insert(0, sys.argv[1]); import online; sys.exit('tkinter' in sys.modules)"
    subprocess.run([sys.executable, "-B", "-c", code, os.path.dirname(online.__file__)], check=True)


def test_check_url_accepts_http_and_strips():
    assert online.check_url("  " + URL + "\n") == URL
    assert online.check_url("HTTP://127.0.0.1:8000/a.mp4") == "HTTP://127.0.0.1:8000/a.mp4"


@pytest.mark.parametrize("bad", ["", "   ", "abc", "-U", "--exec=calc http://x", " -https://x", "ftp://x/a",
                                 "file:///etc/passwd", "https://", "https://a b", "https://x\n--exec=y", "http://[",
                                 None])
def test_check_url_refuses(bad):
    with pytest.raises(ValueError):
        online.check_url(bad)


def test_find_ytdlp(monkeypatch, tmp_path):
    monkeypatch.undo()
    monkeypatch.setattr(online, "WINDOWS", False)
    monkeypatch.setattr(online.shutil, "which", lambda name: "/bin/" + name)
    assert online.find_ytdlp() == "/bin/yt-dlp"
    monkeypatch.setattr(online.shutil, "which", lambda name: None)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert online.find_ytdlp() is None
    exe = tmp_path / "Microsoft" / "WinGet" / "Links" / "yt-dlp.exe"  # PATH is stale right after winget install
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert online.find_ytdlp() == str(exe)


def test_find_ytdlp_on_windows_never_returns_a_script(monkeypatch, tmp_path):
    monkeypatch.undo()
    monkeypatch.setattr(online, "WINDOWS", True)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    asked = []
    monkeypatch.setattr(online.shutil, "which", asked.append)
    assert online.find_ytdlp() is None and asked == ["yt-dlp.exe"]


@pytest.mark.parametrize("var", ["ProgramW6432", "ProgramFiles"])
def test_find_ytdlp_machine_wide_link(monkeypatch, tmp_path, var):
    monkeypatch.undo()
    monkeypatch.setattr(online.shutil, "which", lambda name: None)  # stale PATH after a machine-wide winget install
    for v in ("LOCALAPPDATA", "ProgramW6432", "ProgramFiles"):
        monkeypatch.setenv(v, str(tmp_path / v))
    exe = tmp_path / var / "WinGet" / "Links" / "yt-dlp.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert online.find_ytdlp() == str(exe)


@pytest.mark.parametrize("found", ["C:\\x\\yt-dlp.bat", "C:\\x\\yt-dlp.CMD"])
def test_find_ytdlp_rejects_scripts(monkeypatch, tmp_path, found):
    monkeypatch.undo()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(online.shutil, "which", lambda name: found)
    assert online.find_ytdlp() is None


def test_build_cmd():
    cmd = online.build_cmd("yt", URL, "/d/100%")
    assert cmd[0] == "yt" and cmd[-2:] == ["--", URL]
    for flag in ("--ignore-config", "--no-playlist", "--newline", "--progress", "--restrict-filenames"):
        assert flag in cmd
    assert cmd[cmd.index("--playlist-items") + 1] == "1"  # --no-playlist does not cover a pure playlist URL
    assert cmd[cmd.index("--encoding") + 1] == "utf-8"
    assert cmd[cmd.index("-S") + 1] == "res:720,vcodec:h264"
    tmpl = cmd[cmd.index("-o") + 1]
    assert re.fullmatch(re.escape(os.path.join("/d/100%%", "%(extractor)s-%(id).80s-")) + r"[0-9a-f]{8}\.%\(ext\)s", tmpl)
    prints = [cmd[i + 1] for i, a in enumerate(cmd) if a == "--print"]
    assert prints == ["before_dl:PART:%(filename)s", "after_move:FILE:%(filepath)s"]


def test_start_popen_args(tmp_path):
    p = Proc()
    online.Download(" " + URL, str(tmp_path / "new"), popen=p)
    assert (tmp_path / "new").is_dir() and p.cmd[-1] == URL
    assert p.kw["stdout"] == subprocess.PIPE and p.kw["stderr"] == subprocess.STDOUT
    assert p.kw["encoding"] == "utf-8" and p.kw["errors"] == "replace"
    assert p.kw["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)


def test_refusals_never_start(tmp_path, monkeypatch):
    def popen(*a, **kw):
        raise AssertionError("started")
    with pytest.raises(ValueError):
        online.Download("-U", str(tmp_path), popen=popen)
    monkeypatch.setattr(online, "find_ytdlp", lambda: None)
    with pytest.raises(ValueError, match="setup_windows.cmd"):
        online.Download(URL, str(tmp_path), popen=popen)


def test_start_failure_is_value_error(tmp_path):
    def popen(*a, **kw):
        raise OSError("blocked")
    with pytest.raises(ValueError, match="blocked"):
        online.Download(URL, str(tmp_path), popen=popen)


def test_progress_then_done(tmp_path):
    p = Proc(["[download]   0.0% of 1.00MiB\n", "[download]  45.2% of 1.00MiB at 2MiB/s ETA 00:01\n"], hang=True)
    dl = online.Download(URL, str(tmp_path), popen=p)
    assert until(dl, lambda r: r[1] == 45.2)[0] == "running"
    p.ended.set()

    p = Proc(["[download] 100% of 1.00MiB\n", "FILE:/d/generic-a b.mp4\n"])
    state, pct, path, msg = finished(online.Download(URL, str(tmp_path), popen=p))
    assert (state, pct, path) == ("done", 100.0, "/d/generic-a b.mp4") and msg


def test_poll_does_not_block(tmp_path):
    dl = online.Download(URL, str(tmp_path), popen=Proc(hang=True))
    t = time.time()
    assert dl.poll()[:3] == ("running", None, None)
    assert time.time() - t < 0.5
    dl.cancel()


def test_failure_gives_last_error(tmp_path):
    p = Proc(["ERROR: first\n", "WARNING: w\n", "ERROR: Unsupported URL\n"], code=1)
    dl = online.Download(URL, str(tmp_path), popen=p)
    r = finished(dl)
    assert r[0] == "failed" and r[2] is None and "ERROR: Unsupported URL" in r[3] and "first" not in r[3]
    assert dl.poll() == r


@pytest.mark.parametrize("lines,code", [([], 2), ([], 0)])
def test_failure_without_error_line_or_path(tmp_path, lines, code):
    r = finished(online.Download(URL, str(tmp_path), popen=Proc(lines, code=code)))
    assert r[0] == "failed" and r[3]
    if code == 0:
        assert r[3] == "받은 영상이 없습니다 (링크에 영상이 없거나 지원되지 않음)"


def test_cancel_kills_and_removes_only_its_part_files(tmp_path):
    mine = [tmp_path / n for n in ("g-[1].mp4.part", "g-[1].mp4.part-Frag3", "g-[1].mp4.ytdl")]
    keep = [tmp_path / n for n in ("other.mp4.part", "g-1.mp4.part", "g-[1].mp4")]
    for f in mine + keep:
        f.write_bytes(b"x")
    p = Proc(["PART:%s\n" % (tmp_path / "g-[1].mp4")], hang=True)
    dl = online.Download(URL, str(tmp_path), popen=p)
    dl.cancel()
    assert p.killed
    assert sorted(os.listdir(tmp_path)) == sorted(f.name for f in keep)
    assert dl.poll()[0] == "failed" and dl.poll()[2] is None
    dl.cancel()


def test_cancel_after_done_keeps_result(tmp_path):
    p = Proc(["FILE:/d/a.mp4\n"])
    dl = online.Download(URL, str(tmp_path), popen=p)
    r = finished(dl)
    dl.cancel()
    assert not p.killed and dl.poll() == r


def test_cancel_on_windows_kills_tree(tmp_path, monkeypatch):
    p, calls = Proc(hang=True), []

    def run(cmd, **kw):
        calls.append(cmd)
        p.ended.set()
        return subprocess.CompletedProcess(cmd, 0)

    dl = online.Download(URL, str(tmp_path), popen=p)
    monkeypatch.setattr(online, "WINDOWS", True)
    monkeypatch.setattr(online.subprocess, "run", run)
    dl.cancel()
    assert calls == [["taskkill", "/T", "/F", "/PID", "4321"]]
    assert dl.poll()[3] == "다운로드를 취소했습니다"


def test_failed_taskkill_is_reported_and_parent_killed(tmp_path, monkeypatch):
    p = Proc(hang=True)
    dl = online.Download(URL, str(tmp_path), popen=p)
    monkeypatch.setattr(online, "WINDOWS", True)
    monkeypatch.setattr(online.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1))
    dl.cancel()
    assert p.killed and "실행 중일 수" in dl.poll()[3]


@pytest.mark.parametrize("broken", ["taskkill missing", "taskkill hangs", "kill fails", "never exits"])
def test_cancel_never_raises(tmp_path, monkeypatch, broken):
    p = Proc(hang=True)
    dl = online.Download(URL, str(tmp_path), popen=p)

    def run(cmd, **kw):
        assert kw["timeout"] > 0
        if broken == "taskkill missing":
            raise OSError("no taskkill")
        if broken == "taskkill hangs":
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        return subprocess.CompletedProcess(cmd, 0)

    def fail(*a, **kw):
        raise OSError("access denied") if broken == "kill fails" else subprocess.TimeoutExpired("yt-dlp", 5)

    if broken == "kill fails":
        p.kill = fail
    if broken in ("kill fails", "never exits"):
        p.wait = fail
    monkeypatch.setattr(online, "WINDOWS", True)
    monkeypatch.setattr(online.subprocess, "run", run)
    monkeypatch.setattr(dl._reader, "join", lambda timeout=None: None)
    dl.cancel()
    assert dl.poll()[0] == "failed" and "실행 중일 수" in dl.poll()[3]
    p.ended.set()


def test_download_that_finishes_while_being_cancelled_is_done(tmp_path, monkeypatch):
    p = Proc(["FILE:/d/a.mp4\n"], hang=True)
    dl = online.Download(URL, str(tmp_path), popen=p)

    def run(cmd, **kw):  # it exited on its own just before taskkill looked for it
        p.ended.set()
        return subprocess.CompletedProcess(cmd, 128)

    monkeypatch.setattr(online, "WINDOWS", True)
    monkeypatch.setattr(online.subprocess, "run", run)
    dl.cancel()
    assert dl.poll()[:3] == ("done", 100.0, "/d/a.mp4")


@pytest.mark.parametrize("held_open", [False, True])
def test_cancel_after_exit_reports_the_real_result(tmp_path, held_open):
    p = Proc(["ERROR: gone\n"], code=1, hang=held_open)
    dl = online.Download(URL, str(tmp_path), popen=p)
    if held_open:  # exited, but something still holds stdout open
        p.poll = lambda: 1
        end = time.time() + 5
        while dl._lines.empty():
            assert time.time() < end
            time.sleep(0.01)
        dl._reader.join = lambda timeout=None: None
    dl.cancel()
    assert not p.killed and "ERROR: gone" in dl.poll()[3]
    p.ended.set()


def test_finished_download_is_forgotten_and_closed(tmp_path):
    p = Proc(["FILE:/d/a.mp4\n"])
    before = len(online.Download._running)
    dl = online.Download(URL, str(tmp_path), popen=p)
    finished(dl)
    dl._reader.join(5)
    assert len(online.Download._running) == before
    assert p.stdout.gi_frame is None


def test_same_folder_by_another_name_is_refused(tmp_path):
    (tmp_path / "real").mkdir()
    os.symlink(tmp_path / "real", tmp_path / "link")
    dl = online.Download(URL, str(tmp_path / "real"), popen=Proc(hang=True))
    with pytest.raises(ValueError, match="이미"):
        online.Download(URL, str(tmp_path / "link"), popen=Proc())
    dl.cancel()


def test_two_threads_cannot_start_the_same_download(tmp_path):
    results = []

    def slow_popen(cmd, **kw):
        time.sleep(0.2)
        return Proc(hang=True)(cmd, **kw)

    def start():
        try:
            results.append(online.Download(URL, str(tmp_path), popen=slow_popen))
        except ValueError:
            results.append(None)

    threads = [threading.Thread(target=start) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert results.count(None) == 1
    for dl in results:
        if dl:
            dl.cancel()


def test_same_download_is_refused_while_running(tmp_path):
    p = Proc(hang=True)
    dl = online.Download(URL, str(tmp_path), popen=p)
    with pytest.raises(ValueError, match="이미"):
        online.Download(URL, str(tmp_path), popen=Proc())
    online.Download(URL, str(tmp_path / "other"), popen=Proc())
    dl.cancel()
    online.Download(URL, str(tmp_path), popen=Proc())


def test_cancel_removes_exact_partial_names_only(tmp_path):
    gone = ["v.mp4.part", "v.mp4.ytdl", "v.mp4.part-Frag3", "v.mp4.part-Frag4.part", "v.temp.mp4"]
    keep = ["v.mp4", "v.mp4.partial", "v.mp4.part.bak", "v.temp.mp4.bak", "v.temp.mp4x", "w.temp.mp4"]
    for n in gone + keep:
        (tmp_path / n).write_bytes(b"x")
    dl = online.Download(URL, str(tmp_path), popen=Proc(["PART:%s\n" % (tmp_path / "v.mp4")], hang=True))
    dl.cancel()
    assert sorted(os.listdir(tmp_path)) == sorted(keep)


def test_poll_handles_a_bounded_number_of_lines(tmp_path):
    lines = ["[download]  %d.0%% of 1MiB\n" % (i // 10) for i in range(1000)] + ["FILE:/d/a.mp4\n"]
    dl = online.Download(URL, str(tmp_path), popen=Proc(lines))
    dl._reader.join(5)
    state, pct = dl.poll()[:2]
    assert state == "running" and pct < 99
    assert finished(dl)[:3] == ("done", 100.0, "/d/a.mp4")


def test_cancel_sees_the_whole_backlog(tmp_path):
    lines = ["noise\n"] * 1000 + ["FILE:/d/a.mp4\n"]
    dl = online.Download(URL, str(tmp_path), popen=Proc(lines))
    dl._reader.join(5)
    dl.cancel()  # already finished: the result must not turn into "cancelled"
    assert dl.poll()[:3] == ("done", 100.0, "/d/a.mp4")


def test_setup_cmd_installs_ytdlp_and_is_ascii_crlf():
    data = open(os.path.join(os.path.dirname(online.__file__), "setup_windows.cmd"), "rb").read()
    data.decode("ascii")
    assert data.count(b"\r\n") == data.count(b"\n") > 0
    lines = data.decode().splitlines()
    # `||` catches winget's negative exit codes, which `if errorlevel 1` misses
    assert any(l.strip().startswith("winget install --exact --id yt-dlp.yt-dlp || echo WARNING: yt-dlp")
               for l in lines)
    assert lines[-1] == "exit /b 0"  # a failed optional install must not fail setup
    assert r'"%ProgramFiles%\WinGet\Links\yt-dlp.exe"' in data.decode()  # machine-wide install
    assert r'"%ProgramW6432%\WinGet\Links\yt-dlp.exe"' in data.decode()  # 32-bit cmd on 64-bit Windows
    probe = next(i for i, l in enumerate(lines) if "import sys,glfw" in l)
    assert lines[probe + 1] == "if errorlevel 1 (" and "exit /b 1" in [l.strip() for l in lines[probe + 2:probe + 5]]


def test_install_instructions_point_to_setup():
    root = os.path.join(os.path.dirname(online.__file__), "..")
    for f in ["tools/README_scan.md", "tools/README_wall_test.md", "tools/README_play_video.md",
              "tools/README_grid_map.md", "tools/media.py", "tools/play_video.py"]:
        text = open(os.path.join(root, f), encoding="utf-8").read()
        assert "pip install" not in text, f
    for f in ["docs/superpowers/specs/2026-12-16-sources-groups-ui-design.md",
              "docs/superpowers/plans/2026-12-16-sources-groups-ui.md"]:
        assert "install_ytdlp" not in open(os.path.join(root, f), encoding="utf-8").read(), f


class Handler(http.server.SimpleHTTPRequestHandler):
    def copyfile(self, src, dst):  # slow* is throttled so it can be cancelled mid-download
        try:
            while chunk := src.read(16384):
                dst.write(chunk)
                if "slow" in self.path:
                    time.sleep(0.2)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *a):
        pass


def fmt(fid, height, vcodec, acodec="none"):
    d = {"format_id": fid, "url": "http://127.0.0.1:9/" + fid, "ext": "mp4", "protocol": "http",
         "vcodec": vcodec, "acodec": acodec}
    return dict(d, height=height) if height else d


H264, VP9, SOUND = "avc1.4d401f", "vp9", "mp4a.40.2"


@pytest.mark.skipif(not REAL_YTDLP, reason="yt-dlp not installed")
@pytest.mark.parametrize("formats,chosen", [
    ([fmt("h720", 720, H264), fmt("v720", 720, VP9), fmt("h1080", 1080, H264), fmt("c720", 720, H264, SOUND)],
     "h720"),
    ([fmt("h480", 480, H264), fmt("v720", 720, VP9)], "h480"),
    ([fmt("v480", 480, VP9), fmt("c720", 720, H264, SOUND), fmt("h1080", 1080, H264)], "v480"),
    ([fmt("noheight", None, H264), fmt("c720", 720, H264, SOUND)], "noheight"),
    ([fmt("v1440", 1440, VP9), fmt("v1080", 1080, VP9), fmt("c720", 720, H264, SOUND)], "v1080"),
    ([fmt("c480", 480, H264, SOUND), fmt("c1080", 1080, H264, SOUND)], "c480"),
    ([fmt("c2160", 2160, H264, SOUND), fmt("c1080", 1080, H264, SOUND)], "c1080"),
])
def test_real_format_choice(tmp_path, formats, chosen):
    info = tmp_path / "info.json"
    info.write_text(json.dumps({"id": "x", "title": "x", "extractor": "generic", "extractor_key": "Generic",
                                "webpage_url": "http://127.0.0.1:9/x", "formats": formats}))
    cmd = online.build_cmd(REAL_YTDLP, URL, str(tmp_path))
    cmd = cmd[:cmd.index("--print")] + ["--simulate", "--print", "format_id", "--load-info-json", str(info)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert r.stdout.split()[-1:] == [chosen], r.stdout + r.stderr


@pytest.mark.skipif(not REAL_YTDLP, reason="yt-dlp not installed")
def test_real_filename_is_per_url(tmp_path):
    out = str(tmp_path / "a 100%")
    info = tmp_path / "info.json"
    info.write_text(json.dumps({"id": "video", "title": "x", "extractor": "generic", "extractor_key": "Generic",
                                "webpage_url": "http://127.0.0.1:9/x", "formats": [fmt("a", 480, H264)]}))
    names = []
    for url in ("https://a.example/video.mp4", "https://b.example/video.mp4"):
        cmd = online.build_cmd(REAL_YTDLP, url, out)
        cmd = cmd[:cmd.index("--print")] + ["--simulate", "--print", "filename", "--load-info-json", str(info)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        path = r.stdout.strip()
        assert os.path.dirname(path) == out, r.stdout + r.stderr
        names.append(os.path.basename(path))
    assert names[0] != names[1] and all(n.startswith("generic-video-") for n in names)


@pytest.mark.skipif(not REAL_YTDLP, reason="yt-dlp not installed")
def test_real_download_and_cancel(monkeypatch, tmp_path):
    monkeypatch.setattr(online, "find_ytdlp", lambda: REAL_YTDLP)
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    site, out = tmp_path / "site", tmp_path / "out"
    site.mkdir()
    for name in ("a.mp4", "b.mp4", "slow.mp4"):
        (site / name).write_bytes(os.urandom(400_000))
    (site / "list.html").write_text('<video src="a.mp4"></video><video src="b.mp4"></video>')
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(site)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d/" % srv.server_address[1]
    try:
        dl = online.Download(base + "a.mp4", str(out))
        r = finished_real(dl)
        assert r[0] == "done" and os.path.getsize(r[2]) == 400_000, r

        r = finished_real(online.Download(base + "list.html", str(out / "list")))
        assert r[0] == "done" and len(os.listdir(out / "list")) == 1, r  # a playlist page gives one video

        dl = online.Download(base + "slow.mp4", str(out / "cancel"))
        end = time.time() + 30
        while not (dl.poll()[1] or 0) > 0:
            assert dl.poll()[0] == "running" and time.time() < end, dl.poll()
            time.sleep(0.02)
        assert any(".part" in f for f in os.listdir(out / "cancel"))
        dl.cancel()
        assert dl.proc.poll() is not None and os.listdir(out / "cancel") == []
    finally:
        srv.shutdown()
        srv.server_close()


def finished_real(dl):
    end = time.time() + 30
    while dl.poll()[0] == "running":
        assert time.time() < end, dl.poll()
        time.sleep(0.02)
    return dl.poll()
