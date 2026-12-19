import os
import numpy as np, pytest
from procam.patterns import make_patterns
from sim.procam_sim import Pinhole, Plane, ground_truth, simulate_capture


@pytest.fixture(scope="session")
def rig():
    cam = Pinhole(900, 900, 640, 360, 1280, 720)
    c, s = np.cos(np.radians(-8)), np.sin(np.radians(-8))
    R = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    proj = Pinhole(1500, 1500, 640, 500, 1280, 720, R=R, t=np.array([-0.3, 0.0, 0.0]))
    n = np.array([0.0, 0.0, 1.0])
    scene = Plane(n, 2.0)
    return cam, proj, scene, ground_truth(scene, cam, proj)


@pytest.fixture(scope="session")
def pats():
    return make_patterns()


@pytest.fixture(scope="session")
def capture(rig, pats):
    cam, proj, scene, gt = rig
    def run(**kw):
        return [simulate_capture(scene, cam, proj, p, gt=gt, **kw) for p in pats]
    return run


@pytest.fixture(scope="session", autouse=True)
def _egl_only_gl():
    # Root cause of the one-process segfault: procam.render.gl_context() asks for the default backend (GLX under X);
    # creating a GLX context after any EGL context in the same process crashes (Xlib error, SIGSEGV). Force EGL everywhere.
    mgl = pytest.importorskip("moderngl")
    real = mgl.create_standalone_context
    mp = pytest.MonkeyPatch()
    mp.setattr(mgl, "create_standalone_context", lambda *a, **kw: real(*a, **({"backend": "egl"} | kw)))
    yield
    mp.undo()


_status = [None]


def pytest_sessionfinish(session, exitstatus):
    _status[0] = int(exitstatus)


def pytest_unconfigure(config):
    # A live EGL context (D3D12 driver, WSL2) segfaults at interpreter exit -> exit 139 even when all tests pass.
    # Everything is reported by now, so leave with pytest's real status, skipping the crashing teardown.
    if _status[0] is not None and not hasattr(config, "workerinput"):
        import sys
        sys.stdout.flush(); sys.stderr.flush()
        os._exit(_status[0])
