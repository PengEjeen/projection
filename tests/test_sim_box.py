import numpy as np
from procam.decode import decode
from sim.procam_sim import Box, Pinhole, Plane, Scene, ground_truth, simulate_capture, _rays


def test_box_scene_shadow_and_decode(rig, pats):
    cam = rig[0]
    th = np.radians(25)  # projector 0.4 m right and 0.4 m above the camera, pitched down at the floor
    R = np.array([[1, 0, 0], [0, np.cos(th), -np.sin(th)], [0, np.sin(th), np.cos(th)]])
    proj = Pinhole(1100, 1100, 640, 360, 1280, 720, R=R, t=-R @ np.array([0.4, -0.4, 0.0]))
    scene = Scene([Plane(np.array([0.0, 1.0, 0.0]), 0.5),  # floor 0.5 m below the camera (y down)
                   Box(np.array([0.0, 0.3, 2.0]), np.array([0.2, 0.2, 0.2]), yaw_deg=25)])  # stands on it
    gt = ground_truth(scene, cam, proj)

    # independent of occlusion: which visible points fall inside the projector image at all
    rays = _rays(cam)
    s = scene.hit(rays)
    with np.errstate(all="ignore"):
        P = rays * s[..., None] @ R.T + proj.t
        u, v = 1100 * P[..., 0] / P[..., 2] + 640, 1100 * P[..., 1] / P[..., 2] + 360
    in_fov = np.isfinite(s) & (P[..., 2] > 0) & (u > -0.5) & (u < 1279.5) & (v > -0.5) & (v < 719.5)
    shadow = in_fov & ~gt["valid"]
    assert shadow.sum() > 1000, "box must hide surface from the projector"
    assert (gt["valid"] & ~in_fov).sum() == 0
    assert np.isnan(gt["proj_xy"][shadow]).all() and np.isnan(gt["xyz_cam"][shadow]).all()

    frames = [simulate_capture(scene, cam, proj, p, gt=gt, noise_sigma=1.0, seed=1) for p in pats]
    dec = decode(frames)
    v_ = gt["valid"]
    ok = dec["valid"] & v_ & (np.abs(dec["proj_xy"] - gt["proj_xy"]).max(-1) <= 1)
    frac = ok.sum() / v_.sum()
    print(f"box: {frac:.4f} of GT-valid pixels decoded within +-1px; shadow px {shadow.sum()}; decode-valid in shadow {(dec['valid'] & shadow).sum()}")
    assert frac >= 0.95
    # shadowed points get only ambient light, so decode must not call them valid
    assert (dec["valid"] & shadow).sum() <= 0.01 * shadow.sum()


def test_ground_truth_occlusion_hand_placed():
    cam = Pinhole(900, 900, 640, 360, 1280, 720)
    proj = Pinhole(1100, 1100, 640, 360, 1280, 720, t=np.array([-0.4, 0.0, 0.0]))  # projector centre (0.4, 0, 0)
    scene = Scene([Plane(np.array([0.0, 1.0, 0.0]), 0.5), Box(np.array([0.0, 0.3, 2.0]), np.array([0.2, 0.2, 0.2]))])
    gt = ground_truth(scene, cam, proj)

    def pixel(X):
        u, v = int(round(900 * X[0] / X[2] + 640)), int(round(900 * X[1] / X[2] + 360))
        assert np.allclose(_rays(cam)[v, u] * scene.hit(_rays(cam)[v, u]), X, atol=0.02)  # pixel sees that floor point
        return v, u

    # just left of the box, in its shadow: the projector ray first meets the box at ~0.89 of the way (inside a loose margin)
    assert not gt["valid"][pixel(np.array([-0.233, 0.5, 2.018]))]
    assert gt["valid"][pixel(np.array([1.0, 0.5, 2.0]))]  # floor well away from the box
