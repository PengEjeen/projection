import cv2
import numpy as np
from procam.decode import decode
from procam.patterns import make_patterns
from procam.planar import fit_wall
from sim.procam_sim import Pinhole, Plane, ground_truth, simulate_capture

K1 = -0.1  # webcam-like barrel distortion


def _rig(k1):
    cam = Pinhole(900, 900, 640, 360, 1280, 720, k1=k1)
    c, s = np.cos(np.radians(-8)), np.sin(np.radians(-8))
    proj = Pinhole(1500, 1500, 640, 500, 1280, 720, R=np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]), t=np.array([-0.3, 0.0, 0.0]))
    scene = Plane(np.array([0.0, 0.0, 1.0]), 2.0)
    gt = ground_truth(scene, cam, proj)
    return decode([simulate_capture(scene, cam, proj, p, gt=gt, noise_sigma=2.0, seed=3) for p in make_patterns()])


def test_k1_zero_is_ideal_pinhole():
    cam = Pinhole(900, 900, 640, 360, 1280, 720)
    assert cam.k1 == 0.0


def test_undistortion_recovers_wall_fit():
    dec = _rig(K1)
    K = np.array([[900, 0, 640], [0, 900, 360], [0, 0, 1.0]])
    dist = np.array([K1, 0, 0, 0, 0.0])
    raw, und = fit_wall(dec)["report"], fit_wall(dec, K=K, dist=dist)["report"]
    print("raw", raw, "\nundistorted", und)
    assert und["inlier_fraction"] > 0.95 and und["median_px"] < 0.7  # thresholds of the existing wall test
    assert raw["inlier_fraction"] < und["inlier_fraction"] - 0.10 or raw["p95_px"] > 2 * und["p95_px"]
