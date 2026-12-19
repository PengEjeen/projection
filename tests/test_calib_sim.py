import json
import numpy as np
from procam.calib import camera, projector
from sim.board_sim import board_obj, board_decode, camera_corners, default_rig, random_poses

OBJ = board_obj(10, 7, 0.06)  # 54 inner corners, 0.54 x 0.36 m
DIST = np.array([-0.05, 0.02, 0.001, -0.001, 0.0])


def test_camera_intrinsics(tmp_path):
    cam, _ = default_rig()
    K = np.array([[cam.fx, 0, cam.cx], [0, cam.fy, cam.cy], [0, 0, 1]])
    poses = random_poses(15, 1)
    img = camera_corners(K, DIST, OBJ, poses, noise=0.15, seed=2)
    assert all((i[:, 0] > 0).all() and (i[:, 0] < 1280).all() and (i[:, 1] > 0).all() and (i[:, 1] < 720).all() for i in img)
    res = camera.calibrate([OBJ] * 15, img, (1280, 720))
    e = [abs(res["K"][0, 0] / cam.fx - 1), abs(res["K"][1, 1] / cam.fy - 1), abs(res["K"][0, 2] - cam.cx), abs(res["K"][1, 2] - cam.cy)]
    print(f"camera: fx {e[0]:.4%} fy {e[1]:.4%} cx {e[2]:.2f}px cy {e[3]:.2f}px rms {res['rms_px']:.3f}")
    assert e[0] < 0.01 and e[1] < 0.01 and e[2] < 2 and e[3] < 2
    assert res["rms_px"] <= 0.5
    camera.save(tmp_path / "camera.json", res, note="sim")
    d = json.load(open(tmp_path / "camera.json"))
    assert d["schema"] == 1 and set(d) == {"schema", "K", "dist", "size", "rms_px", "date", "note"}
    assert np.allclose(camera.load(tmp_path / "camera.json")["K"], res["K"])


def test_camera_rejects_bad_input_and_schema(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        camera.calibrate([OBJ], [OBJ[:, :2]], (1280, 720))
    (tmp_path / "x.json").write_text('{"schema": 2}')
    with pytest.raises(ValueError):
        camera.load(tmp_path / "x.json")


def test_projector_intrinsics(tmp_path):
    cam, proj = default_rig()
    K = np.array([[cam.fx, 0, cam.cx], [0, cam.fy, cam.cy], [0, 0, 1]])
    poses = random_poses(8, 3, z=(1.0, 1.4), tilt=(15, 35))
    img = camera_corners(K, None, OBJ, poses, noise=0.15, seed=4)
    decs = [board_decode(cam, proj, R, t) for R, t in poses]
    res = projector.calibrate([OBJ] * 8, img, decs, (1280, 720))
    assert len(res["used"]) == 8
    e = [abs(res["K"][0, 0] / proj.fx - 1), abs(res["K"][1, 1] / proj.fy - 1), abs(res["K"][0, 2] - proj.cx), abs(res["K"][1, 2] - proj.cy)]
    print(f"projector: fx {e[0]:.4%} fy {e[1]:.4%} cx {e[2]:.2f}px cy {e[3]:.2f}px rms {res['rms_px']:.3f}")
    assert res["rms_px"] <= 1.0
    assert e[0] < 0.02 and e[1] < 0.02 and e[2] < 3 and e[3] < 3  # my own bound (the design sets none for the projector): measured cx 1.05 / cy 1.93 px on the toed-in rig
    camera.save(tmp_path / "projector.json", res)
    assert camera.load(tmp_path / "projector.json")["size"] == [1280, 720]


def test_projector_needs_three_decodable_poses():
    import pytest
    cam, proj = default_rig()
    K = np.array([[cam.fx, 0, cam.cx], [0, cam.fy, cam.cy], [0, 0, 1]])
    poses = random_poses(2, 3)
    img = camera_corners(K, None, OBJ, poses)
    with pytest.raises(ValueError, match="need >= 3"):
        projector.calibrate([OBJ] * 2, img, [board_decode(cam, proj, R, t) for R, t in poses], (1280, 720))
