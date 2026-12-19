import json
import os
import sys
import ctypes
import time

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import scan  # noqa: E402
from procam.patterns import make_patterns  # noqa: E402

HOMOGRAPHY_TOL_PX = 0.05  # measured max error 0.005 px (run with -s to print)


def truth_proj(cam, proj, gt, uv):
    """Exact (float) projector pixel of camera pixel uv from the sim geometry."""
    out = []
    for u, v in uv:
        P = proj.R @ gt["xyz_cam"][v, u].astype(np.float64) + proj.t
        out.append((proj.fx * P[0] / P[2] + proj.cx, proj.fy * P[1] / P[2] + proj.cy))
    return np.array(out)


def apply_h(Hm, uv):
    p = np.c_[np.array(uv, float), np.ones(len(uv))] @ Hm.T
    return p[:, :2] / p[:, 2:]


@pytest.fixture(scope="module")
def dry(tmp_path_factory):
    out = tmp_path_factory.mktemp("scan") / "run"
    code = scan.main(["--dry-run", "--out", str(out)])
    return code, out


def test_dry_run_end_to_end_outputs(dry):
    code, out = dry
    assert code == 0
    for f in ("capture.npz", "capture.json", "homography.json", "decoded_x.png", "warp_preview.png"):
        assert (out / f).exists(), f
    meta = json.loads((out / "capture.json").read_text())
    assert meta["proj_size"] == [1280, 720] and meta["n_patterns"] == 44
    assert {"camera_backend", "camera_size", "exposure_readback", "settle_s", "t_start", "t_end"} <= set(meta)


def test_dry_run_homography_matches_truth(dry):
    _, out = dry
    cam, proj, scene = scan.sim_rig()
    gt = scan.sim_ground_truth(cam, proj, scene)
    Hm = np.array(json.loads((out / "homography.json").read_text())["H"])
    vv, uu = np.nonzero(gt["valid"])  # probes spread over the lit region (projector covers only part of the camera view)
    pick = np.linspace(0, len(uu) - 1, 7).astype(int)
    probes = [(int(uu[i]), int(vv[i])) for i in pick] + [(int(uu.mean()), int(vv.mean()))]
    err = np.linalg.norm(apply_h(Hm, probes) - truth_proj(cam, proj, gt, probes), axis=1)
    print(f"homography error px: max {err.max():.3f}")
    assert err.max() < HOMOGRAPHY_TOL_PX


def test_patterns_shown_in_order_at_display_size():
    disp = scan.SimDisplay()
    cam = scan.SimCamera(disp)
    scan.capture(disp, cam, make_patterns(*disp.size), settle=0, flush=1, average=1)
    pats = make_patterns(1280, 720)
    assert disp.count == 46 and len(disp.log) == 46  # warm-up white + 44 patterns + final white for the drift check
    assert all(np.array_equal(a, b) for a, b in zip(disp.log, pats[:1] + pats + pats[:1]))


def test_stale_frame_after_each_change_still_decodes():
    disp = scan.SimDisplay()
    cam = scan.SimCamera(disp, stale=True)
    frames, _ = scan.capture(disp, cam, make_patterns(*disp.size), settle=0, flush=2, average=2)
    ok, lines, _ = scan.analyse(frames, disp.size, None)
    assert ok, lines


def test_stale_frames_without_flush_are_not_accepted():
    disp = scan.SimDisplay()
    cam = scan.SimCamera(disp, stale=True)
    frames, _ = scan.capture(disp, cam, make_patterns(*disp.size), settle=0, flush=0, average=1)
    ok, lines, _ = scan.analyse(frames, disp.size, None)
    assert not ok and lines[0].startswith("FAIL")


def test_from_dir_round_trip(dry, tmp_path):
    _, out = dry
    again = tmp_path / "again"
    assert scan.main(["--from-dir", str(out), "--out", str(again)]) == 0
    a = json.loads((out / "homography.json").read_text())["H"]
    b = json.loads((again / "homography.json").read_text())["H"]
    assert np.allclose(a, b)


def test_from_dir_missing_is_a_clear_error(tmp_path, capsys):
    assert scan.main(["--from-dir", str(tmp_path)]) == 2
    assert "capture.npz" in capsys.readouterr().out


class DarkCam(scan.SimCamera):
    def grab(self):
        return (super().grab() * 0.1).astype(np.uint8)


class FlatCam(scan.SimCamera):
    def grab(self):
        return (100 + super().grab() // 20).astype(np.uint8)


@pytest.mark.parametrize("cls,word", [(DarkCam, "too dark"), (FlatCam, "contrast too low")])
def test_bad_exposure_gives_message_not_traceback(cls, word):
    disp = scan.SimDisplay()
    frames, _ = scan.capture(disp, cls(disp), make_patterns(*disp.size), settle=0, flush=1, average=1)
    ok, lines, _ = scan.analyse(frames, disp.size, None)
    assert not ok and word in lines[0]


def test_one_monitor_is_refused_before_camera_or_window(monkeypatch):
    class Mon(ctypes.Structure):
        _fields_ = [("x", ctypes.c_int)]

    buf = Mon()

    class FakeGlfw:
        def init(self): return True
        def terminate(self): pass
        def get_monitors(self): return [ctypes.pointer(buf)]
        def get_primary_monitor(self): return ctypes.pointer(buf)
        def get_video_mode(self, m): return type("V", (), {"size": type("S", (), {"width": 1280, "height": 720})})()
        def get_monitor_name(self, m): return b"only"
        def create_window(self, *a): raise AssertionError("window must not open")

    def no_camera(*a, **k): raise AssertionError("camera must not open")

    monkeypatch.setitem(sys.modules, "glfw", FakeGlfw())
    monkeypatch.setattr(scan, "OpenCVCamera", no_camera)
    with pytest.raises(SystemExit, match="refusing"):
        scan.main(["--camera", "0", "--monitor", "0"])


# ---- review round 2 ----

def dry_args(*extra):
    return scan.parse_args(["--dry-run", *extra])


class RaisingCam(scan.SimCamera):
    def __init__(self, display, exc):
        super().__init__(display)
        self.exc, self.closed = exc, False

    def grab(self):
        raise self.exc

    def close(self):
        self.closed = True


class ClosingDisplay(scan.SimDisplay):
    closed = False

    def close(self):
        self.closed = True


def test_camera_runtime_error_is_exit_2(tmp_path, capsys):
    disp = scan.SimDisplay()
    assert scan.run_scan(disp, RaisingCam(disp, RuntimeError("camera read failed")), str(tmp_path), dry_args()) == 2
    assert "camera read failed" in capsys.readouterr().out


def test_ctrl_c_closes_window_and_camera(tmp_path, monkeypatch):
    class Mon(ctypes.Structure):
        _fields_ = [("x", ctypes.c_int)]

    m0, m1 = Mon(), Mon()

    class FakeGlfw:
        terminated = False
        def init(self): return True
        def terminate(self): self.terminated = True
        def get_monitors(self): return [ctypes.pointer(m0), ctypes.pointer(m1)]
        def get_primary_monitor(self): return ctypes.pointer(m0)
        def get_video_mode(self, m): return type("V", (), {"size": type("S", (), {"width": 1280, "height": 720})})()
        def get_monitor_name(self, m): return b"fake"

    g, disp = FakeGlfw(), ClosingDisplay()
    cam = RaisingCam(disp, KeyboardInterrupt())
    monkeypatch.setitem(sys.modules, "glfw", g)
    monkeypatch.setattr(scan, "OpenCVCamera", lambda *a, **k: cam)
    monkeypatch.setattr(scan, "GlfwDisplay", lambda *a, **k: disp)
    with pytest.raises(KeyboardInterrupt):
        scan.main(["--monitor", "1", "--out", str(tmp_path), "--settle", "0", "--warmup", "0"])
    assert disp.closed and cam.closed and g.terminated


def test_warmup_shows_first_pattern_and_waits_once():
    disp, naps = scan.SimDisplay(), []
    pats = make_patterns(*disp.size)
    scan.capture(disp, scan.SimCamera(disp), pats, settle=0.1, flush=0, average=1, warmup=2.0, sleep=naps.append)
    assert naps[0] == 2.0 and naps.count(2.0) == 1 and np.array_equal(disp.log[0], pats[0]) and np.array_equal(disp.log[1], pats[0])


def test_dry_run_skips_warmup():
    assert dry_args().warmup == 0 and scan.parse_args([]).warmup == 2.0 and scan.parse_args(["--settle", "3"]).warmup == 3.0


def test_window_is_closed_before_decode(tmp_path, monkeypatch):
    disp = ClosingDisplay()
    seen = []
    monkeypatch.setattr(scan, "analyse", lambda *a, **k: (seen.append(disp.closed), (True, ["x"], None))[1])
    scan.run_scan(disp, scan.SimCamera(disp), str(tmp_path), dry_args())
    assert seen == [True]


def test_oversize_display_says_set_projector_to_1280x720(tmp_path, capsys):
    disp = scan.SimDisplay((1920, 1080))
    assert scan.run_scan(disp, scan.SimCamera(disp), str(tmp_path), dry_args()) == 2
    assert "1280x720" in capsys.readouterr().out


class StepCam:
    """Fake cv2 capture: frames of one size, then another."""
    def __init__(self): self.n = 0
    def read(self):
        self.n += 1
        return True, np.zeros((720, 1280) if self.n <= 3 else (360, 640), np.uint8)
    def release(self): pass


def test_camera_frame_size_change_is_exit_2(tmp_path, capsys):
    cam = object.__new__(scan.OpenCVCamera)
    cam.cap, cam.info = StepCam(), {}
    disp = scan.SimDisplay()
    assert scan.run_scan(disp, cam, str(tmp_path), dry_args("--flush", "1", "--average", "1")) == 2
    assert "camera frame size changed" in capsys.readouterr().out


class GainDriftCam(scan.SimCamera):
    """Phone auto-exposure: the gain sags steadily with every pattern change (the pair check and the final-white check both fire)."""
    def grab(self):
        return (super().grab() * (1 - 0.004 * self.display.count)).astype(np.uint8)


class FinalWhiteCam(scan.SimCamera):
    def grab(self):
        g = super().grab()
        return np.clip(g * 1.1, 0, 255).astype(np.uint8) if self.display.count == 46 else g


class StalledCam(scan.SimCamera):
    def grab(self):
        if not hasattr(self, "frozen"):
            self.frozen = super().grab()
        return self.frozen


def run_lines(cam_cls, tmp_path, capsys):
    disp = scan.SimDisplay()
    scan.run_scan(disp, cam_cls(disp), str(tmp_path), dry_args("--flush", "1", "--average", "1"))
    return capsys.readouterr().out


def test_gain_drift_across_patterns_warns(tmp_path, capsys):
    assert "frame+inverse" in run_lines(GainDriftCam, tmp_path, capsys)


def test_no_pair_drift_warning_on_a_steady_camera(tmp_path, capsys):
    assert "frame+inverse" not in run_lines(scan.SimCamera, tmp_path, capsys)


def test_final_white_drift_warns(tmp_path, capsys):
    assert "WARNING: white frame changed +" in run_lines(FinalWhiteCam, tmp_path, capsys)


def test_stalled_camera_warns(tmp_path, capsys):
    out = run_lines(StalledCam, tmp_path, capsys)
    assert "nearly identical" in out


def test_steady_camera_has_no_stall_warning(tmp_path, capsys):
    assert "nearly identical" not in run_lines(scan.SimCamera, tmp_path, capsys)


class LatencyDisplay(scan.SimDisplay):
    def show(self, pattern):
        super().show(pattern)
        self.t = time.monotonic()


class LatencyCam(scan.SimCamera):
    """Returns the previous pattern's image until `latency` seconds after the pattern changed."""
    latency = 0.2

    def grab(self):
        young = time.monotonic() - self.display.t < self.latency  # before the slow simulate_capture, so machine speed cannot eat the margin
        super().grab()
        return self._noisy(self.prev if young and self.prev is not None else self.cur)


def test_settle_beats_time_based_latency():
    ok = {}
    for settle in (0.0, 0.3):
        disp = LatencyDisplay()
        frames, _ = scan.capture(disp, LatencyCam(disp), make_patterns(*disp.size), settle=settle, flush=0, average=1)
        ok[settle] = scan.analyse(frames, disp.size, None)[0]
    assert ok == {0.0: False, 0.3: True}


@pytest.fixture
def blurred(monkeypatch):
    import functools
    import sim.procam_sim as ps
    def run(sigma):
        monkeypatch.setattr(ps, "simulate_capture", functools.partial(ps.simulate_capture, blur_sigma=sigma))
        disp = scan.SimDisplay()
        cam = scan.SimCamera(disp)
        frames, _ = scan.capture(disp, cam, make_patterns(*disp.size), settle=0, flush=0, average=1)
        return cam, scan.analyse(frames, disp.size, None)
    return run


def test_soft_image_with_good_homography_gets_resolution_hint(blurred):
    # observed at sigma 2.0: NOT OK, consistency FAIL (52% inliers), median residual 1.3 px, yet H error < 1 px
    cam, (ok, lines, hom) = blurred(2.0)
    assert not ok and any("stripes are unresolved" in l and "if the wall is flat" in l for l in lines)
    vv, uu = np.nonzero(cam.gt["valid"])
    probes = [(int(uu[i]), int(vv[i])) for i in np.linspace(0, len(uu) - 1, 7).astype(int)]
    assert np.linalg.norm(apply_h(np.array(hom["H"]), probes) - truth_proj(cam.cam, cam.proj, cam.gt, probes), axis=1).max() < 2.0


def test_very_soft_image_decode_failure_names_the_resolution(blurred):
    _, (ok, lines, _) = blurred(3.0)
    assert not ok and "finest stripes too fine for the camera" in lines[0]


def test_list_cameras_is_read_only_probe(monkeypatch, capsys):
    class Cap:
        def __init__(self, i, backend=None): self.i = i
        def isOpened(self): return self.i in (0, 1)
        def read(self): return True, np.zeros((720, 1280, 3), np.uint8)
        def release(self): pass
    monkeypatch.setattr(scan.cv2, "VideoCapture", Cap)
    assert scan.main(["--list-cameras"]) == 0
    out = capsys.readouterr().out
    assert "camera 0: 1280x720" in out and "camera 1: 1280x720" in out and "camera 2" not in out


def test_rejected_or_ignored_exposure_setting_is_loud():
    before, after = {"exposure": -5.0, "ae": 0.25}, {"exposure": -5.0, "ae": 0.25}
    want = {"exposure": -3.0, "ae": 0.0}
    msgs = scan.setting_problems({"exposure": False, "ae": True}, before, after, want)
    assert any("exposure" in m and "REJECTED" in m for m in msgs) and any("did not change" in m for m in msgs)
    assert scan.setting_problems({"exposure": True, "ae": True}, before, {"exposure": -3.0, "ae": 0.0}, want) == []


# ---- review round 3 ----

class GammaCam(scan.SimCamera):
    def grab(self):
        return np.rint(255 * (super().grab() / 255.0) ** (1 / 2.2)).astype(np.uint8)


class ClipCam(scan.SimCamera):
    def grab(self):
        return np.clip(super().grab() * 1.2, 0, 255).astype(np.uint8)


def pair_lines(cam_cls, blurred, sigma=1.0):
    blurred(sigma)  # only patches simulate_capture
    disp = scan.SimDisplay()
    frames, _ = scan.capture(disp, cam_cls(disp), make_patterns(*disp.size), settle=0, flush=0, average=1)
    return scan.frame_warnings(frames)


@pytest.mark.parametrize("cls", [GammaCam, ClipCam])
def test_gamma_or_clipped_camera_has_no_false_pair_warning(blurred, cls):
    assert not any("frame+inverse" in w for w in pair_lines(cls, blurred))


def test_real_gain_drift_still_warns_with_blur(blurred):
    assert any("frame+inverse" in w for w in pair_lines(GainDriftCam, blurred))


class BoxCam(scan.SimCamera):
    """Not one flat wall: a box in front of the wall."""
    def __init__(self, display):
        from sim.procam_sim import Box, Scene
        super().__init__(display)
        self.scene = Scene([self.scene, Box(np.array([0.0, 0.0, 1.5]), np.array([0.25, 0.25, 0.25]), yaw_deg=30)])
        self.gt = scan.sim_ground_truth(self.cam, self.proj, self.scene)


def test_non_flat_scene_hint_names_both_causes():
    disp = scan.SimDisplay()
    frames, _ = scan.capture(disp, BoxCam(disp), make_patterns(*disp.size), settle=0, flush=0, average=1)
    ok, lines, _ = scan.analyse(frames, disp.size, None)
    assert not ok
    assert not any("stripes are unresolved" in l and "if the wall is flat" not in l for l in lines)


def test_from_dir_shows_pair_and_stall_warnings(tmp_path, capsys):
    run_lines(GainDriftCam, tmp_path, capsys)
    assert scan.main(["--from-dir", str(tmp_path)]) in (0, 1)
    assert "frame+inverse" in capsys.readouterr().out


def test_cli_ctrl_c_prints_aborted_and_exits_130(monkeypatch, capsys):
    def boom(argv=None): raise KeyboardInterrupt
    monkeypatch.setattr(scan, "main", boom)
    assert scan.cli([]) == 130 and "aborted" in capsys.readouterr().out


def test_settings_warnings_repeat_at_the_end(tmp_path, capsys):
    class WarnCam(scan.SimCamera):
        info = dict(scan.SimCamera.info, warnings=["WARNING: exposure setting rejected"])
    out = run_lines(WarnCam, tmp_path, capsys).splitlines()
    assert "exposure setting rejected" in out[-2] and out[-1].startswith("RESULT")
