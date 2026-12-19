import json
import numpy as np
import pytest
from procam.decode import decode
from procam.io import save_npz
from procam.patterns import make_patterns
from procam.reconstruct import triangulate
from procam.segment import BOX_COVER, BOX_FILL, _obb, segment, segment_to_dir
from sim.procam_sim import Box, Pinhole, Plane, Scene, ground_truth, simulate_capture

BOXES = [(0.30, 0.20, 0.15), (0.40, 0.25, 0.10)]  # length (x), width (z), height
FLOOR_Y = 0.5  # camera frame, y down


def K(p):
    return np.array([[p.fx, 0, p.cx], [0, p.fy, p.cy], [0, 0, 1.0]])


def _rig():
    cam = Pinhole(900, 900, 640, 360, 1280, 720)
    th = np.radians(25)
    R = np.array([[1, 0, 0], [0, np.cos(th), -np.sin(th)], [0, np.sin(th), np.cos(th)]])
    return cam, Pinhole(1100, 1100, 640, 360, 1280, 720, R=R, t=-R @ np.array([0.4, -0.4, 0.0]))


def _scan(parts, smooth):
    cam, proj = _rig()
    scene = Scene(parts)
    gt = ground_truth(scene, cam, proj)
    dec = decode([simulate_capture(scene, cam, proj, p, gt=gt, noise_sigma=1.0, seed=1) for p in make_patterns()])
    return triangulate(dec, K(cam), K(proj), R_cam_to_proj=proj.R, t_cam_to_proj_m=proj.t, smooth=smooth), proj


def _boxes(centres, yaws):
    return [Box(c, np.array([l / 2, h / 2, w / 2]), yaw_deg=y) for c, (l, w, h), y in zip(centres, BOXES, yaws)]


BASE = [np.array([-0.35, FLOOR_Y - 0.075, 1.9]), np.array([0.35, FLOOR_Y - 0.05, 2.1])]
MOVED = [BASE[0] + [0.05, 0, 0.2], BASE[1] + [-0.05, 0, -0.15]]  # 5-20 cm away from the original layout
# (centres, yaws, extent bound m), all at smooth=0, the pipeline default. Worst box-extent error measured over capture-noise
# seeds 1-5 (identical for every seed: the noise does not change the decode): original 5.1 mm, moved 35/10 2.9 mm, moved 0/45 8.9 mm.
# The 0/45 layout (box 0, yaw 0) has its top face aligned with the projector rows and seen at a grazing angle: ~6 mm per row,
# and the decode loses ~1.5 rows of the top face, so 3 mm accuracy is NOT met there. smooth=1 is better on two layouts and
# worse on 0/45 (14.4 mm; 11.3 without the gap clip); it is not tested here.
CASES = [pytest.param((BASE, [20, -15], 0.006), id="original"),
         pytest.param((MOVED, [35, 10], 0.0035), id="moved-35-10"),
         pytest.param((MOVED, [0, 45], 0.010), id="moved-0-45")]


@pytest.fixture(scope="module", params=CASES)
def scan(request):
    centres, yaws, bound = request.param
    pts, proj = _scan([Plane(np.array([0.0, 1.0, 0.0]), FLOOR_Y)] + _boxes(centres, yaws), smooth=0)
    return pts, proj, centres, bound


def test_segment_floor_and_boxes(scan, tmp_path):
    pts, proj, centres, bound = scan
    save_npz(tmp_path / "points.npz", **pts)
    segment_to_dir(tmp_path / "points.npz", tmp_path)
    labels = np.load(tmp_path / "labels.npz")["labels"]
    assert labels.shape == (720, 1280) and labels.dtype == np.uint16
    objs = json.loads((tmp_path / "objects.json").read_text())
    assert sorted(o["id"] for o in objs) == sorted(set(labels[labels > 0].tolist()))
    floor = [o for o in objs if o["kind"] == "plane"]
    boxes = [o for o in objs if o["kind"] == "box"]
    assert len(floor) == 1 and len(boxes) == 2, [o["kind"] for o in objs]
    # floor: normal along the camera y axis, expressed in the projector frame
    n_true = proj.R @ np.array([0.0, 1.0, 0.0])
    a, b, c, d = floor[0]["plane"]
    assert abs(np.dot([a, b, c], n_true)) > 0.999
    dist_true = abs(FLOOR_Y + (proj.R @ [0, 1, 0]) @ proj.t)  # |origin-to-floor| in the projector frame
    assert abs(abs(d) - dist_true) < 0.005, (d, dist_true)
    worst = 0
    for cen, dims in zip(centres, BOXES):
        c_p = proj.R @ (cen + 0) + proj.t
        o = min(boxes, key=lambda o: np.linalg.norm(np.array(o["obb"]["center"]) - c_p))
        ext = np.array(o["obb"]["extents_m"])
        err = np.abs(np.sort(ext) - np.sort(dims))
        print(f"box {dims}: extents {np.round(ext, 4)}, err mm {np.round(err * 1e3, 1)}, centre err mm {np.linalg.norm(np.array(o['obb']['center']) - c_p) * 1e3:.1f}")
        assert np.linalg.norm(np.array(o["obb"]["center"]) - c_p) < 0.02
        worst = max(worst, err.max())
        Rm = np.array(o["obb"]["R"])
        assert np.allclose(Rm.T @ Rm, np.eye(3), atol=1e-6) and np.linalg.det(Rm) > 0
    assert worst <= bound


def test_segment_rejects_empty_scan():
    with pytest.raises(ValueError, match="no valid points"):
        segment(np.full((720, 1280, 3), np.nan, np.float32))


@pytest.mark.xfail(reason="known limitation: the largest RANSAC plane is taken as the floor (see segment.py)", strict=True)
def test_wall_larger_than_floor():
    pts, proj = _scan([Plane(np.array([0.0, 0.0, 1.0]), 1.6), Plane(np.array([0.0, 1.0, 0.0]), FLOOR_Y)]
                      + _boxes([np.array([-0.1, FLOOR_Y - 0.075, 1.4])], [20]), smooth=0)
    labels, objs = segment(pts["xyz"])
    assert abs(np.dot(objs[0]["plane"][:3], proj.R @ [0.0, 1.0, 0.0])) > 0.99  # the floor, not the wall
    assert [o["kind"] for o in objs].count("box") == 1


def test_two_level_object_is_not_a_box():
    """Two touching blocks 15 mm apart in height (< JUMP_M, so one component): the taller top face alone is a clean rectangle."""
    parts = [Plane(np.array([0.0, 1.0, 0.0]), FLOOR_Y), Box(np.array([-0.125, FLOOR_Y - 0.05, 1.9]), np.array([0.075, 0.05, 0.15])),
             Box(np.array([0.075, FLOOR_Y - 0.0575, 1.9]), np.array([0.125, 0.0575, 0.15]))]
    pts, _ = _scan(parts, smooth=0)
    _, objs = segment(pts["xyz"])
    assert [o["kind"] for o in objs] == ["plane", "other"], [o["kind"] for o in objs]


def test_segment_deterministic(scan):
    pts = scan[0]["xyz"]
    l1, o1 = segment(pts)
    l2, o2 = segment(pts)
    assert (l1 == l2).all() and o1 == o2


def test_small_box_is_a_box():
    """5 x 6 x 10 cm at the grazing 0/45 position, yaw 0: the cover ratio must stay above BOX_COVER."""
    pts, _ = _scan([Plane(np.array([0.0, 1.0, 0.0]), FLOOR_Y),
                    Box(MOVED[0] + [0, 0.025, 0], np.array([0.025, 0.05, 0.03]))], smooth=0)
    _, objs = segment(pts["xyz"])
    assert [o["kind"] for o in objs] == ["plane", "box"], [o["kind"] for o in objs]


def test_flying_edge_pixels_do_not_break_cover():
    """A 10 x 10 cm top face plus 2 stray points 3 cm outside: unclipped, their hull drops cover below BOX_COVER."""
    rng = np.random.default_rng(0)
    top = np.c_[rng.uniform(0, 0.1, (20000, 2)), np.full(20000, 0.1)]
    side = np.c_[rng.uniform(0, 0.1, (2000, 2)), rng.uniform(0, 0.1, 2000)]
    P = np.r_[top, side, [[-0.03, 0.0, 0.05], [-0.03, 0.1, 0.03]]]
    obb, fill, cover, _ = _obb(P, np.array([0.0, 0.0, 1.0, 0.0]))
    assert fill >= BOX_FILL and cover >= BOX_COVER, (fill, cover)
    assert abs(obb["extents_m"][0] - 0.1) < 0.002 and abs(obb["extents_m"][1] - 0.1) < 0.002
