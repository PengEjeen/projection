import numpy as np
import pytest
from procam.decode import decode
from procam.geometry import cam_to_proj
from procam.io import load_npz
from procam.reconstruct import _normals, reconstruct_to_dir, triangulate, write_mesh


def K(p):
    return np.array([[p.fx, 0, p.cx], [0, p.fy, p.cy], [0, 0, 1.0]])


@pytest.fixture(scope="module")
def plane_scan(rig, capture):
    cam, proj, scene, gt = rig
    return decode(capture(noise_sigma=1.0, seed=1)), dict(K_cam=K(cam), K_proj=K(proj), R_cam_to_proj=proj.R, t_cam_to_proj_m=proj.t)


def test_plane_accuracy(rig, plane_scan, tmp_path):
    _, proj, scene, _ = rig
    dec, calib = plane_scan
    reconstruct_to_dir(dec, out_dir=tmp_path, **calib)
    d = load_npz(tmp_path / "points.npz")
    xyz = d["xyz"]
    assert xyz.shape == (720, 1280, 3) and xyz.dtype == np.float32 and d["normal"].dtype == np.float32
    ok = np.isfinite(xyz[..., 2])
    assert ok.sum() > 0.2 * 720 * 1280 and (ok == np.isfinite(d["err_px"])).all()
    # truth plane in the projector frame: n_p . X = d_p
    n_p = proj.R @ scene.n
    d_p = scene.d + n_p @ proj.t
    P = xyz[ok].astype(np.float64)
    z_true = d_p / ((P / P[:, 2:3]) @ n_p)
    med = np.median(np.abs(P[:, 2] - z_true) / z_true)
    c = P.mean(0)
    rms = np.sqrt(np.mean(((P - c) @ np.linalg.svd(P - c, full_matrices=False)[2][-1]) ** 2))
    print(f"plane: median depth err {med:.4%}, plane-fit RMS {rms * 1e3:.2f} mm, median err_px {np.median(d['err_px'][ok]):.3f}")
    assert med <= 0.005
    assert rms <= 0.002
    assert np.median(d["err_px"][ok]) < 0.5
    nm = d["normal"][ok]
    assert np.isfinite(nm[:, 0]).mean() > 0.9  # holes in the decode must not wipe out the normals
    assert abs(np.nanmedian(nm @ n_p)) > 0.99
    assert np.nanmedian((nm * P).sum(1)) < 0  # faces the projector


def test_mesh_drops_depth_jumps(tmp_path):
    xyz = np.zeros((4, 4, 3), np.float32)
    xyz[..., 0], xyz[..., 1] = np.meshgrid(np.arange(4), np.arange(4))
    xyz[..., 2] = 1.0
    xyz[:, 2:, 2] = 1.05  # 5 cm step between columns 1 and 2
    xyz[0, 0] = np.nan
    write_mesh(tmp_path / "m.ply", xyz)
    lines = (tmp_path / "m.ply").read_text().splitlines()
    assert lines[0] == "ply" and "format ascii 1.0" in lines
    nv = int(next(l for l in lines if l.startswith("element vertex")).split()[-1])
    nf = int(next(l for l in lines if l.startswith("element face")).split()[-1])
    assert nv == 15
    # 9 quads = 18 triangles; quad (0,0) has the NaN vertex (1 of its 2 triangles survives); the 3 quads straddling the step go
    assert nf == 18 - 3 * 2 - 1
    body = lines[lines.index("end_header") + 1:]
    assert len(body) == nv + nf
    assert all(int(i) < nv for l in body[nv:] for i in l.split()[1:])


def test_triangulate_matches_sim_truth_per_projector_pixel(rig, plane_scan):
    """Camera-frame truth mapped with geometry.cam_to_proj must equal triangulate's xyz at the projector pixel it lands on."""
    _, proj, _, gt = rig
    xyz = triangulate(plane_scan[0], **plane_scan[1])["xyz"]
    ok = gt["valid"]
    px = np.round(gt["proj_xy"][ok]).astype(int)
    truth = cam_to_proj(gt["xyz_cam"][ok].astype(np.float64), proj.R, proj.t)
    got = xyz[px[:, 1], px[:, 0]].astype(np.float64)
    fin = np.isfinite(got[:, 2])
    err = np.linalg.norm(got[fin] - truth[fin], axis=1)
    print(f"triangulate vs truth: {fin.mean():.1%} compared, median {np.median(err) * 1e3:.2f} mm, p99 {np.percentile(err, 99) * 1e3:.2f} mm")
    assert fin.mean() > 0.9
    assert np.median(err) < 0.001 and np.percentile(err, 99) < 0.003  # a swapped R/t is off by centimetres


def test_normals_tolerate_holes():
    rng = np.random.default_rng(0)
    xyz = np.zeros((60, 80, 3))
    xyz[..., 0], xyz[..., 1] = np.meshgrid(np.arange(80) * 1e-3, np.arange(60) * 1e-3)
    xyz[..., 2] = 1.0
    xyz[rng.random((60, 80)) < 0.6] = np.nan  # 60% holes
    n = _normals(xyz)
    ok = np.isfinite(xyz[..., 2])
    assert np.isfinite(n[ok][:, 0]).mean() > 0.5
    assert np.allclose(np.abs(n[np.isfinite(n[..., 0])][:, 2]), 1, atol=1e-6)


def _plane_stats(P, proj, scene):
    n_p = proj.R @ scene.n
    z_true = (scene.d + n_p @ proj.t) / ((P / P[:, 2:3]) @ n_p)
    c = P.mean(0)
    return np.median(np.abs(P[:, 2] - z_true) / z_true), np.sqrt(np.mean(((P - c) @ np.linalg.svd(P - c, full_matrices=False)[2][-1]) ** 2))


def test_camera_distortion_is_undone():
    from procam.patterns import make_patterns
    from sim.procam_sim import Pinhole, Plane, ground_truth, simulate_capture
    k1 = -0.1  # webcam-like barrel distortion, as in test_distortion.py
    cam = Pinhole(900, 900, 640, 360, 1280, 720, k1=k1)
    c, s = np.cos(np.radians(-8)), np.sin(np.radians(-8))
    proj = Pinhole(1500, 1500, 640, 500, 1280, 720, R=np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]), t=np.array([-0.3, 0.0, 0.0]))
    scene = Plane(np.array([0.0, 0.0, 1.0]), 2.0)
    gt = ground_truth(scene, cam, proj)
    dec = decode([simulate_capture(scene, cam, proj, p, gt=gt, noise_sigma=1.0, seed=1) for p in make_patterns()])
    kw = dict(K_cam=K(cam), K_proj=K(proj), R_cam_to_proj=proj.R, t_cam_to_proj_m=proj.t)
    stats = {}
    for name, dist in [("raw", None), ("undistorted", np.array([k1, 0, 0, 0, 0.0]))]:
        xyz = triangulate(dec, dist_cam=dist, **kw)["xyz"]
        stats[name] = _plane_stats(xyz[np.isfinite(xyz[..., 2])].astype(np.float64), proj, scene)
        print(f"{name}: median depth err {stats[name][0]:.3%}, plane RMS {stats[name][1] * 1e3:.2f} mm")
    assert stats["raw"][0] > 0.01 and stats["raw"][1] > 0.02  # premise: ignoring distortion is badly wrong
    assert stats["undistorted"][0] <= 0.005 and stats["undistorted"][1] <= 0.002


def test_projector_distortion_is_undone():
    """The sim has no projector lens, so build the exact decode: each projector pixel's distorted ray hits the plane, the ideal camera sees it."""
    import cv2
    from sim.procam_sim import Pinhole, Plane
    k1 = np.array([-0.1, 0, 0, 0, 0.0])
    cam = Pinhole(900, 900, 640, 360, 1280, 720)
    c, s = np.cos(np.radians(-8)), np.sin(np.radians(-8))
    proj = Pinhole(1500, 1500, 640, 500, 1280, 720, R=np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]), t=np.array([-0.3, 0.0, 0.0]))
    scene = Plane(np.array([0.0, 0.0, 1.0]), 2.0)
    v, u = np.mgrid[0:proj.h, 0:proj.w].astype(np.float64)
    xn = cv2.undistortPoints(np.stack([u, v], -1).reshape(-1, 1, 2), K(proj), k1).reshape(-1, 2)
    r2 = (xn ** 2).sum(1, keepdims=True)  # textbook re-distortion of the undistorted points must give back the pixels
    assert np.abs((xn * (1 + k1[0] * r2)) * 1500 + [640, 500] - np.stack([u, v], -1).reshape(-1, 2)).max() < 1e-3
    rc = np.c_[xn, np.ones(len(xn))] @ proj.R  # projector rays in the camera frame
    C = -proj.R.T @ proj.t
    X = C + rc * ((scene.d - C @ scene.n) / (rc @ scene.n))[:, None]
    cxy = (X[:, :2] / X[:, 2:3]) * [cam.fx, cam.fy] + [cam.cx, cam.cy]
    cxy[(cxy < 0).any(1) | (cxy[:, 0] > cam.w - 1) | (cxy[:, 1] > cam.h - 1)] = np.nan
    dec = dict(cam_xy_of_proj=cxy.reshape(proj.h, proj.w, 2))
    kw = dict(K_cam=K(cam), K_proj=K(proj), R_cam_to_proj=proj.R, t_cam_to_proj_m=proj.t)
    stats = {}
    for name, kws in [("none", {}), ("dist_proj", dict(dist_proj=k1)), ("swapped: dist_cam", dict(dist_cam=k1))]:
        xyz = triangulate(dec, **kw, **kws)["xyz"]
        stats[name] = _plane_stats(xyz[np.isfinite(xyz[..., 2])].astype(np.float64), proj, scene)
        print(f"{name}: median depth err {stats[name][0]:.3%}, plane RMS {stats[name][1] * 1e3:.2f} mm")
    assert stats["dist_proj"][0] <= 0.001 and stats["dist_proj"][1] <= 0.0005
    assert min(stats["none"][0], stats["swapped: dist_cam"][0]) > 0.005 and min(stats["none"][1], stats["swapped: dist_cam"][1]) > 0.005
