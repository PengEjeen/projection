import numpy as np
import pytest
from scipy.ndimage import gaussian_filter

from procam.change import ChangeDetector
from sim.procam_sim import Box, Pinhole, Plane, Scene, ground_truth, simulate_capture

H, W, FPS, LOOP = 60, 80, 10, 6.0
DT = 1 / FPS


def texture(seed=0):
    return np.random.default_rng(seed).uniform(60, 200, (H, W))


def noisy(img, rng, sigma=3.0):
    return np.clip(img + rng.normal(0, sigma, img.shape), 0, 255)


def det(**kw):
    return ChangeDetector(np.ones((H, W), bool), **kw)


def run(d, frames, t0=0.0):
    """frames: iterable of (frame, phase). Returns all events."""
    ev = []
    for i, (f, ph) in enumerate(frames):
        ev += d.update(f, t0 + i * DT, ph)
    return ev


def record(d, content, bucket, rng, sigma):
    """Two reference frames per bucket: the detector estimates the camera noise from their difference."""
    for _ in range(2):
        d.record_reference(noisy(content, rng, sigma), bucket)


def kinds(ev):
    return [e["kind"] for e in ev]


def block(img, r, c, h=12, w=12, delta=70.0):
    out = img.copy()
    out[r:r + h, c:c + w] += delta
    return out


def test_static_room_false_triggers_per_hour(capsys):
    rng, base, d = np.random.default_rng(1), texture(), det(n_buckets=1)
    d.record_reference(noisy(base, rng), 0)
    n = 3600 * FPS
    ev = run(d, ((noisy(base, rng), 0.0) for _ in range(n)))
    with capsys.disabled():
        print(f"\n[static room] {n} frames (1 simulated hour, sigma=3 DN): {len(ev)} events")
    assert len(ev) <= 1


def test_person_walking_through_no_rescan():
    rng, base, d = np.random.default_rng(3), texture(3), det(n_buckets=1)
    d.record_reference(noisy(base, rng), 0)
    frames = [(noisy(base, rng), 0.0)] * 5
    frames += [(noisy(block(base, 20, x, 14, 10, 80), rng), 0.0) for x in range(-10, W, 2)]
    frames += [(noisy(base, rng), 0.0) for _ in range(60)]
    ev = run(d, frames)
    assert kinds(ev) == ["suspected", "ignored_transient"]


def test_person_who_stays_gets_rescan_only_after_stillness():
    rng, base, d = np.random.default_rng(4), texture(4), det(n_buckets=1)
    d.record_reference(noisy(base, rng), 0)
    walk = [(noisy(block(base, 20, x, 14, 10, 80), rng), 0.0) for x in range(0, 40, 2)]  # 2 s
    stand = [(noisy(block(base, 20, 40, 14, 10, 80), rng), 0.0) for _ in range(120)]
    ev = run(d, walk + stand)
    assert kinds(ev) == ["suspected", "rescan_requested"]
    t_still_start = len(walk) * DT
    assert ev[1]["t"] >= t_still_start + 2.0 - DT


def test_global_shift_triggers():
    rng, base, d = np.random.default_rng(5), texture(5), det(n_buckets=1)
    d.record_reference(noisy(base, rng), 0)
    shifted = np.roll(base, 3, axis=1)
    ev = run(d, [(noisy(shifted, rng), 0.0) for _ in range(100)])
    assert kinds(ev) == ["suspected", "rescan_requested"]
    assert ev[0]["reason"] == "global_shift"


def test_phase_changing_content_needs_per_bucket_refs():
    rng, base = np.random.default_rng(6), texture(6)
    n = 30
    content = [base + 60 * np.random.default_rng(100 + k).uniform(-1, 1, (H, W)) for k in range(n)]
    seq = [(noisy(content[int((i * DT % LOOP) / LOOP * n)], rng), (i * DT % LOOP) / LOOP)
           for i in range(int(2 * LOOP * FPS))]
    d = det(n_buckets=n)
    for k in range(n):
        d.record_reference(noisy(content[k], rng), k)
    assert run(d, seq) == []
    d1 = det(n_buckets=1)  # control: a single reference does trigger
    d1.record_reference(noisy(content[0], rng), 0)
    assert "suspected" in kinds(run(d1, [(f, 0.0) for f, _ in seq]))


def test_request_rescan_and_auto_flag():
    rng, base = np.random.default_rng(7), texture(7)
    d = det(auto=False, n_buckets=1)
    record(d, base, 0, rng, 3.0)
    e = d.request_rescan(1.0)
    assert (e["kind"], e["reason"], e["metrics"]["auto"]) == ("rescan_requested", "manual", False)
    changed = block(base, 10, 10, 16, 14, 80)  # would raise suspected if the detector were still watching
    assert run(d, [(noisy(changed, rng), 0.0) for _ in range(40)], t0=2.0) == []


def test_reset_clears_references():
    d = det(n_buckets=1)
    record(d, texture(), 0, np.random.default_rng(0), 3.0)
    d.reset()
    assert d.refs == {} and d.update(texture(), 1.0) == []


@pytest.mark.parametrize("phase,bucket", [(0.0, 0), (0.999, 29), (1.0, 0), (-0.01, 29), (-1.0, 0), (-0.5 / 30, 29), (1.01, 0)])
def test_bucket_wraps_negative_phase(phase, bucket):
    assert det(n_buckets=30).bucket(phase) == bucket


def test_empty_lit_mask_raises():
    with pytest.raises(ValueError, match="empty lit mask"):
        ChangeDetector(np.zeros((H, W), bool))


@pytest.mark.parametrize("sigma", [5.0, 8.0])
def test_noisy_camera_still_detects_and_rescans(sigma):
    rng, base, d = np.random.default_rng(10), texture(10), det(n_buckets=1)
    record(d, base, 0, rng, sigma)
    moved = block(base, 20, 30, 16, 14, 80)  # 4.7 % of the pixels
    ev = run(d, [(noisy(base, rng, sigma), 0.0)] * 5 + [(noisy(moved, rng, sigma), 0.0) for _ in range(120)])
    assert kinds(ev) == ["suspected", "rescan_requested"]


@pytest.mark.parametrize("sigma", [5.0, 8.0])
def test_static_room_noisy_camera_no_events_for_an_hour(sigma, capsys):
    rng, base, d = np.random.default_rng(11), texture(11), det(n_buckets=1)
    record(d, base, 0, rng, sigma)
    n = 3600 * FPS
    ev = run(d, ((noisy(base, rng, sigma), 0.0) for _ in range(n)))
    with capsys.disabled():
        print(f"\n[static room] sigma={sigma}: {len(ev)} events in {n} frames (1 simulated hour)")
    assert ev == []


def test_moved_object_with_phase_dependent_light_reaches_rescan():
    rng, base, n = np.random.default_rng(12), texture(12), 6
    content = [base + 40 * np.sin(2 * np.pi * k / n) for k in range(n)]
    delta = rng.uniform(50, 90, n) * rng.choice([-1, 1], n)  # the object's brightness change differs per phase
    d = det(n_buckets=n)
    for k in range(n):
        record(d, content[k], k, rng, 3.0)

    def frame(i):
        k = int((i * DT % LOOP) / LOOP * n)
        img = content[k] if i < 60 else block(content[k], 20, 30, 16, 14, delta[k])
        return noisy(img, rng), (i * DT % LOOP) / LOOP
    ev = run(d, [frame(i) for i in range(60 + 40 * FPS)])
    assert kinds(ev) == ["suspected", "rescan_requested"]
    assert ev[1]["t"] >= ev[0]["t"] + LOOP  # stillness is judged against the same bucket one loop earlier


def test_fraction_hovering_at_threshold_does_not_storm():
    rng, base, d = np.random.default_rng(13), texture(13), det(n_buckets=1)
    record(d, base, 0, rng, 3.0)
    big, small = block(base, 20, 30, 10, 12, 80), block(base, 20, 30, 6, 12, 80)  # 2.5 % / 1.5 % of 4800 px
    frames = []
    for _ in range(20):
        frames += [(noisy(big, rng), 0.0)] * 20 + [(noisy(small, rng), 0.0)]
    assert kinds(run(d, frames)) == ["suspected"]


def _cuts(lat, nf, rng, cs, obj_from=None, delta=80.0, off=0.02, fps=FPS):
    """Hard cut at every bucket; the camera shows the content from `lat` seconds earlier (fixed latency)."""
    n = len(cs)
    for i in range(nf):
        t = i / fps + off
        img = cs[int(((t - lat) % LOOP) / LOOP * n)]
        if obj_from is not None and i >= obj_from:
            img = block(img, 20, 30, 16, 14, delta)
        yield t, noisy(img, rng, 3.0), (t % LOOP) / LOOP


def _cut_detector(rng, cs, lat=0.0):
    d = det(n_buckets=len(cs), lag=lat / LOOP * len(cs))  # lag in buckets
    for k, c in enumerate(cs):
        record(d, c, k, rng, 3.0)
    return d


@pytest.mark.parametrize("lat", [0.0, 0.06, 0.1])
def test_simulated_hour_hard_cut_content_with_latency(lat, capsys):
    rng, cs = np.random.default_rng(14), [texture(100 + k) for k in range(30)]
    d, nf, ev = _cut_detector(rng, cs, lat), 3600 * FPS, []
    for t, f, ph in _cuts(lat, nf, rng, cs):
        ev += d.update(f, t, ph)
    with capsys.disabled():
        print(f"\n[hour, hard cuts, latency {lat * 1000:.0f} ms] {len(ev)} false events in {nf} frames")
    assert ev == []


@pytest.mark.parametrize("fps,lat", [(10, 0.0), (10, 0.06), (10, 0.1), (15, 0.1), (30, 0.1)])
@pytest.mark.parametrize("off", [0.02, 0.05, 0.08, 0.15])
def test_moved_object_under_latency_reaches_rescan(fps, lat, off):
    rng, cs = np.random.default_rng(15), [texture(100 + k) for k in range(30)]
    d, ev = _cut_detector(rng, cs, lat), []
    for t, f, ph in _cuts(lat, 60 * fps, rng, cs, obj_from=10 * fps, off=off, fps=fps):
        ev += d.update(f, t, ph)
    assert kinds(ev) == ["suspected", "rescan_requested"]


@pytest.mark.parametrize("fps", [10, 15, 30])
@pytest.mark.parametrize("lat", [0.0, 0.06, 0.1])
def test_guard_matrix_offsets_and_lag_errors(fps, lat):
    """Offsets x lag estimate errors (+-20 ms): a static show gives no events, a moved object reaches rescan,
    and some frames always survive the guard."""
    cs = [texture(100 + k) for k in range(30)]
    for off in (0.0, 0.05, 0.08, 0.15):
        for err in (-0.02, 0.0, 0.02):
            rng = np.random.default_rng(19)
            for obj in (None, 10 * fps):
                d = _cut_detector(rng, cs, max(lat + err, 0.0))
                ev = []
                for t, f, ph in _cuts(lat, 40 * fps, rng, cs, obj_from=obj, off=off, fps=fps):
                    ev += d.update(f, t, ph)
                where = (fps, lat, off, err, obj)
                assert kinds(ev) == ([] if obj is None else ["suspected", "rescan_requested"]), where
                assert d.dropped < 0.6 * 40 * fps, where


def test_guard_band_drops_frames_near_a_boundary():
    rng, base, d = np.random.default_rng(16), texture(16), det(n_buckets=30)
    for k in range(30):
        record(d, base, k, rng, 3.0)
    edge = block(base, 0, 0, 60, 80, 90.0)  # would count as 100 % changed in any bucket
    assert d.update(edge, 0.0, 5 / 30) == [] and d._over is None and d._last is None  # on the boundary: not processed
    d.update(edge, 0.1, 5.5 / 30)
    assert d._over is not None  # mid-bucket: processed


def test_frame_rate_too_low_for_the_guard_raises():
    d = det(n_buckets=30)
    d.update(texture(), 0.0, 0.0)
    with pytest.raises(ValueError, match="frame rate"):  # 1.2 buckets per frame
        d.update(texture(), 1.0, 1.2 / 30)


def test_paused_show_gets_rescan():
    rng, base, n = np.random.default_rng(17), texture(17), 30
    d = det(n_buckets=n)
    for k in range(n):
        record(d, base, k, rng, 3.0)
    fr = [(noisy(base, rng), (i * DT % LOOP) / LOOP) for i in range(60)]  # normal loop for 6 s
    fr += [(noisy(block(base, 20, 30, 16, 14, 80), rng), 5.5 / n) for _ in range(300)]  # then frozen in bucket 5
    assert kinds(run(d, fr)) == ["suspected", "rescan_requested"]


def test_show_paused_on_a_bucket_boundary_gets_rescan():
    rng, base, n = np.random.default_rng(20), texture(20), 30
    d = det(n_buckets=n)
    for k in range(n):
        record(d, base, k, rng, 3.0)
    fr = [(noisy(base, rng), (i * DT % LOOP) / LOOP) for i in range(60)]
    fr += [(noisy(base, rng), 0.0)] * 5 + [(noisy(block(base, 20, 30, 16, 14, 80), rng), 0.0) for _ in range(300)]
    assert kinds(run(d, fr)) == ["suspected", "rescan_requested"]


@pytest.mark.parametrize("sigma", [11.0, 12.0])
def test_static_room_high_noise_camera_no_events(sigma):
    rng, base, d = np.random.default_rng(21), texture(21), det(n_buckets=1)
    record(d, base, 0, rng, sigma)
    assert run(d, ((noisy(base, rng, sigma), 0.0) for _ in range(600 * FPS))) == []


def test_sigma_estimate_from_mismatched_reference_frames_is_rejected():
    rng, d = np.random.default_rng(18), det(n_buckets=1)
    d.record_reference(noisy(texture(1), rng), 0)
    d.record_reference(noisy(texture(2), rng), 0)  # different content: difference is ~58 DN, not noise
    assert d._sig == {} and d._thresholds() == (d.diff_dn, d.still_dn)


def _sim_trial(seed, dist):
    cam = Pinhole(900, 900, 640, 360, 1280, 720)
    th = np.radians(25)
    R = np.array([[1, 0, 0], [0, np.cos(th), -np.sin(th)], [0, np.sin(th), np.cos(th)]])
    proj = Pinhole(1100, 1100, 640, 360, 1280, 720, R=R, t=-R @ np.array([0.4, -0.4, 0.0]))
    rng = np.random.default_rng(seed)
    pat = gaussian_filter(rng.uniform(0, 1, (720, 1280)), 6)  # textured projected content
    pat = (30 + 225 * (pat - pat.min()) / np.ptp(pat)).astype(np.uint8)
    floor = Plane(np.array([0.0, 1.0, 0.0]), 0.5)
    c0 = np.array([rng.uniform(-0.4, 0.4), 0.5 - 0.075, rng.uniform(1.7, 2.1)])  # 30x20x15 cm box on the floor
    a = rng.uniform(0, 2 * np.pi)
    c1, yaw = c0 + dist * np.array([np.cos(a), 0, np.sin(a)]), rng.uniform(0, 90)  # moved `dist` metres
    shots = []
    for c in (c0, c1):
        sc = Scene([floor, Box(c, np.array([0.15, 0.075, 0.10]), yaw_deg=yaw)])
        gt = ground_truth(sc, cam, proj)
        shots.append((simulate_capture(sc, cam, proj, pat, gt=gt).astype(float), gt["valid"]))
    return shots[0][0], shots[1][0], shots[0][1], rng


def _sim_rate(dist):
    trials, hits, resc, fr = 12, 0, 0, []
    for seed in range(trials):
        ref, moved, mask, rng = _sim_trial(seed, dist)
        d = ChangeDetector(mask, n_buckets=1)
        record(d, ref, 0, rng, 3.0)
        fr.append(float(np.mean(np.abs(moved - ref)[mask] > 25)))
        ev = run(d, [(noisy(moved, rng), 0.0) for _ in range(80)])
        hits += "suspected" in kinds(ev)
        resc += "rescan_requested" in kinds(ev)
    return trials, hits, resc, fr, d.frac


def test_sim_box_moved_10cm_measurement(capsys):
    trials, hits, resc, fr, _ = _sim_rate(0.10)
    with capsys.disabled():
        print(f"\n[sim box 10 cm] suspected {hits}/{trials}, rescan {resc}/{trials}; changed fraction (%): "
              f"{[round(100 * f, 2) for f in fr]}")  # measurement only, no pass criterion


@pytest.mark.parametrize("dist", [
    0.15, pytest.param(0.05, marks=pytest.mark.xfail(strict=True, reason="5 cm changes 0.7-1.3% < frac 2%"))])
def test_sim_box_moved_detection_rate(dist, capsys):
    trials, hits, resc, fr, frac = _sim_rate(dist)
    with capsys.disabled():
        print(f"\n[sim box {dist * 100:.0f} cm] suspected {hits}/{trials}, rescan {resc}/{trials}; changed fraction "
              f"(%): {[round(100 * f, 2) for f in fr]}")
    assert hits >= sum(f > 1.1 * frac for f in fr)
    assert hits >= (7 if dist >= 0.15 else 6)
    assert hits == resc
