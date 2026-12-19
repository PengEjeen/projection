import io
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import launcher as L  # noqa: E402


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "_notify", lambda *a, **k: None)
    return tmp_path


def logs(root):
    d = root / "out" / "logs"
    return sorted(d.iterdir()) if d.exists() else []


def fake_tool(tmp_path, monkeypatch, body, name="faketool"):
    d = tmp_path / "ftools"
    d.mkdir(exist_ok=True)
    (d / f"{name}.py").write_text(body)
    monkeypatch.setattr(L, "TOOLS", L.TOOLS + (name,))
    monkeypatch.setattr(L, "TOOLS_DIR", str(d))
    monkeypatch.delitem(sys.modules, name, raising=False)
    return name


def test_tee_writes_file_and_console_and_flushes(tmp_path):
    console, path = io.StringIO(), tmp_path / "x.log"
    fh = open(path, "w", encoding="utf-8")
    t = L.Tee(console, fh)
    t.write("hello\n")
    assert console.getvalue() == "hello\n"
    assert path.read_text(encoding="utf-8") == "hello\n"  # file still open: flushed
    fh.close()


def test_tee_survives_missing_console(tmp_path):
    fh = open(tmp_path / "x.log", "w")
    L.Tee(None, fh).write("a")
    fh.close()
    assert (tmp_path / "x.log").read_text() == "a"


def test_header_with_missing_packages(monkeypatch):
    monkeypatch.setitem(sys.modules, "glfw", None)  # import raises ImportError
    monkeypatch.setitem(sys.modules, "scipy", None)
    out = io.StringIO()
    L.write_header(out, "grid_map", ["--x"])
    s = out.getvalue()
    assert "grid_map" in s and "--x" in s and sys.executable in s
    assert "glfw: MISSING" in s and "scipy: MISSING" in s
    assert "numpy" in s and "TkVersion" in s


def test_rotation_keeps_30_and_only_matching(tmp_path):
    for i in range(35):
        (tmp_path / f"grid_map_20240101_0000{i:02d}.log").write_text("")
    keep = ["notes.txt", "grid_map_2024.log", "foo_20240101_000000.log.bak"]
    for k in keep:
        (tmp_path / k).write_text("")
    L.rotate(str(tmp_path))
    names = sorted(os.listdir(tmp_path))
    matching = [n for n in names if L.LOG_RE.match(n)]
    assert len(matching) == 30
    assert "grid_map_20240101_000034.log" in matching and "grid_map_20240101_000004.log" not in matching
    assert all(k in names for k in keep)


def test_excepthook_writes_traceback_never_raises(root):
    out = io.StringIO()
    hook = L.make_excepthook(out, "grid_map", "/p/log")
    try:
        raise ValueError("boom")
    except ValueError:
        hook(*sys.exc_info())
    assert "ValueError: boom" in out.getvalue() and "Traceback" in out.getvalue()
    hook(None, None, None)  # garbage must not raise


def test_excepthook_survives_broken_stream_and_notify(monkeypatch):
    class Bad:
        def write(self, s):
            raise OSError("closed")

    def bad_notify(*a):
        raise RuntimeError("tk")

    monkeypatch.setattr(L, "_notify", bad_notify)
    hook = L.make_excepthook(Bad(), "grid_map", "/p/log")
    hook(ValueError, ValueError("x"), None)


def test_fallback_to_temp_when_logs_unwritable(tmp_path, monkeypatch, capsys):
    tmpdir = tmp_path / "tmp"
    tmpdir.mkdir()
    monkeypatch.setenv("TEMP", str(tmpdir))
    monkeypatch.setenv("TMP", str(tmpdir))
    monkeypatch.setattr(L.tempfile, "gettempdir", lambda: str(tmpdir))
    real = os.makedirs

    def fake(p, *a, **k):
        if os.path.join("out", "logs") in str(p) and str(tmpdir) not in str(p):
            raise PermissionError("ro")
        return real(p, *a, **k)

    monkeypatch.setattr(L.os, "makedirs", fake)
    fh, path = L.open_log("grid_map", str(tmp_path / "proj"))
    fh.close()
    assert path.startswith(str(tmpdir))
    assert str(tmpdir) in capsys.readouterr().out


def test_unknown_tool_rejected(root, capsys):
    assert L.main(["nope"], root=str(root)) == 2
    assert "usage" in capsys.readouterr().err.lower()
    assert L.main([], root=str(root)) == 2


def test_tool_main_gets_argv_and_log_is_last_line(root, tmp_path, monkeypatch, capsys):
    name = fake_tool(tmp_path, monkeypatch,
                     "import sys\ndef main(argv=None):\n    print('ARGV', argv, sys.argv)\n")
    rc = L.main([name, "--a", "1"], root=str(root))
    assert rc == 0
    out = capsys.readouterr().out
    assert "ARGV None ['faketool', '--a', '1']" in out
    last = out.strip().splitlines()[-1]
    assert last.startswith("log: ")
    (lf,) = logs(root)
    text = lf.read_text(encoding="utf-8")
    assert "ARGV" in text and "exit: normal" in text and lf.name.startswith("faketool_")


def test_systemexit_message_in_log(root, tmp_path, monkeypatch, capsys):
    name = fake_tool(tmp_path, monkeypatch, "def main(argv=None):\n    raise SystemExit('glfw init failed')\n")
    assert L.main([name], root=str(root)) == 1
    assert "glfw init failed" in logs(root)[0].read_text(encoding="utf-8")
    assert "glfw init failed" in capsys.readouterr().err


def test_systemexit_code(root, tmp_path, monkeypatch):
    name = fake_tool(tmp_path, monkeypatch, "def main(argv=None):\n    raise SystemExit(3)\n")
    assert L.main([name], root=str(root)) == 3
    assert "SystemExit(3)" in logs(root)[0].read_text(encoding="utf-8")


def test_keyboard_interrupt_logged(root, tmp_path, monkeypatch):
    name = fake_tool(tmp_path, monkeypatch, "def main(argv=None):\n    raise KeyboardInterrupt\n")
    assert L.main([name], root=str(root)) == 130
    assert "KeyboardInterrupt" in logs(root)[0].read_text(encoding="utf-8")


def test_exception_logged_with_traceback(root, tmp_path, monkeypatch):
    name = fake_tool(tmp_path, monkeypatch, "def main(argv=None):\n    raise RuntimeError('gl broke')\n")
    assert L.main([name], root=str(root)) == 1
    t = logs(root)[0].read_text(encoding="utf-8")
    assert "RuntimeError: gl broke" in t and "Traceback" in t


def test_streams_restored(root, tmp_path, monkeypatch):
    name = fake_tool(tmp_path, monkeypatch, "def main(argv=None):\n    pass\n")
    so, se = sys.stdout, sys.stderr
    L.main([name], root=str(root))
    assert sys.stdout is so and sys.stderr is se


# ---- diagnose with fake glfw / moderngl ----

class _VM:
    class size:
        width, height = 1920, 1080
    refresh_rate = 60


def fake_glfw(fail_window=False):
    g = types.ModuleType("glfw")
    g.__version__ = "9.9"
    g.VISIBLE = 1; g.FALSE = 0; g.FOCUSED = 2; g.CONTEXT_VERSION_MAJOR = 3
    g.CONTEXT_VERSION_MINOR = 4; g.OPENGL_PROFILE = 5; g.OPENGL_CORE_PROFILE = 6
    g.OPENGL_FORWARD_COMPAT = 7; g.TRUE = 1
    g.init = lambda: True
    g.terminate = lambda: None
    g.window_hint = lambda *a: None
    g.get_monitors = lambda: ["m0", "m1"]
    g.get_primary_monitor = lambda: "m0"
    g.get_monitor_name = lambda m: b"Mon-" + m.encode()
    g.get_video_mode = lambda m: _VM
    g.get_monitor_pos = lambda m: (0, 0)
    def cw(*a):
        if fail_window:
            return None
        return object()
    g.create_window = cw
    g.make_context_current = lambda w: None
    g.destroy_window = lambda w: None
    return g


def fake_moderngl(bad_shader=None):
    m = types.ModuleType("moderngl")
    m.__version__ = "5.x"

    class FBO:
        def use(self): pass
        def clear(self, *a): pass
        def read(self): return bytes(64 * 64 * 3)

    class Ctx:
        info = {"GL_VENDOR": "FakeV", "GL_RENDERER": "FakeR", "GL_VERSION": "3.3 fake"}
        error = "GL_NO_ERROR"
        def program(self, vertex_shader, fragment_shader):
            if bad_shader and bad_shader in vertex_shader:
                raise Exception("0:3: syntax error")
            return object()
        def simple_framebuffer(self, size): return FBO()
        def release(self): pass
        def finish(self): pass

    m.create_context = lambda: Ctx()
    return m


def fake_grid_map():
    g = types.ModuleType("grid_map")
    g.VERT = "#version 330\nVERT"; g.FRAG = "#version 330\nFRAG"
    g.OVL_VERT = "#version 330\nOVLV"; g.OVL_FRAG = "#version 330\nOVLF"
    return g


def run_diag(monkeypatch, tmp_path, **kw):
    monkeypatch.setitem(sys.modules, "glfw", kw.pop("glfw", fake_glfw()))
    monkeypatch.setitem(sys.modules, "moderngl", kw.pop("moderngl", fake_moderngl()))
    monkeypatch.setitem(sys.modules, "grid_map", kw.pop("grid_map", fake_grid_map()))
    out = io.StringIO()
    ok = L.diagnose(out, str(tmp_path))
    return ok, out.getvalue()


def test_diagnose_all_pass(monkeypatch, tmp_path):
    ok, s = run_diag(monkeypatch, tmp_path)
    assert "GL_RENDERER" in s and "FakeR" in s and "Mon-m0" in s and "primary" in s
    assert "PASS glfw init" in s
    assert "SUMMARY" in s


def test_diagnose_shader_error_reported_others_continue(monkeypatch, tmp_path):
    ok, s = run_diag(monkeypatch, tmp_path, moderngl=fake_moderngl(bad_shader="VERT"))
    assert ok is False
    assert "FAIL" in s and "syntax error" in s
    assert "PASS glfw init" in s and "offscreen" in s and "SUMMARY" in s


def test_diagnose_window_failure_isolated(monkeypatch, tmp_path):
    ok, s = run_diag(monkeypatch, tmp_path, glfw=fake_glfw(fail_window=True))
    assert ok is False
    assert "PASS glfw init" in s and "FAIL" in s and "write access" in s and "SUMMARY" in s


def test_diagnose_missing_glfw(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "glfw", None)
    monkeypatch.setitem(sys.modules, "moderngl", None)
    out = io.StringIO()
    assert L.diagnose(out, str(tmp_path)) is False
    s = out.getvalue()
    assert "FAIL glfw init" in s and "PASS write access" in s and "SUMMARY" in s


def test_diagnose_via_main_logs(root, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "glfw", fake_glfw())
    monkeypatch.setitem(sys.modules, "moderngl", fake_moderngl())
    monkeypatch.setitem(sys.modules, "grid_map", fake_grid_map())
    L.main(["diagnose"], root=str(root))
    assert "SUMMARY" in logs(root)[0].read_text(encoding="utf-8")
    assert capsys.readouterr().out.strip().splitlines()[-1].startswith("log: ")
