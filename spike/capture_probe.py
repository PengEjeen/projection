"""Probe a camera: find which backend + AUTO_EXPOSURE value really locks exposure.
Usage: python capture_probe.py [camera_index]
       python capture_probe.py [camera_index] --lock-check [seconds] [--backend DSHOW|MSMF] [--ae 0.25] [--exposure -5]
Opens no windows. Outputs go to out/<timestamp>/ next to this script."""
import argparse
import time
from pathlib import Path
import cv2

AE_VALUES = (0.25, 0.0, 1.0)  # DSHOW: 1=auto, 0.25/0=manual. MSMF: any nonzero=auto, only 0=manual
EXPOSURES = (-3, -5, -7, -9)
BACKENDS = {"DSHOW": cv2.CAP_DSHOW, "MSMF": cv2.CAP_MSMF}


def verdict(set_ok, means):
    """PASS only if exposure follows the setting: strictly falling and last < first*0.6."""
    if not set_ok:
        return "FAIL (set returned False)"
    if len(means) < len(EXPOSURES):
        return "FAIL (read failed)"
    if all(a > b for a, b in zip(means, means[1:])) and means[-1] < means[0] * 0.6:
        return "PASS"
    return "FAIL (flat/non-monotonic: auto still on?)"


def open_cam(idx, backend):
    cap = cv2.VideoCapture(idx, backend)
    if not cap.isOpened():
        return None
    cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
    cap.set(cv2.CAP_PROP_AUTOFOCUS, 0)
    return cap


def actual_format(cap):
    cc = int(cap.get(cv2.CAP_PROP_FOURCC))
    fourcc = "".join(chr((cc >> 8 * i) & 0xFF) for i in range(4)) if cc else "?"
    return (f"{cap.get(cv2.CAP_PROP_FRAME_WIDTH):.0f}x{cap.get(cv2.CAP_PROP_FRAME_HEIGHT):.0f} "
            f"fourcc {fourcc!r} fps {cap.get(cv2.CAP_PROP_FPS)}")


def sweep(idx, out, lines):
    rows = []
    for bname, backend in BACKENDS.items():
        for ae in AE_VALUES:  # fresh open per value, no early break: set() True does not mean manual
            cap = open_cam(idx, backend)
            if cap is None:
                lines.append(f"[{bname}] cannot open camera {idx} (close other camera apps)")
                break
            ok = cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, ae)
            if ae == AE_VALUES[0]:
                lines.append(f"[{bname}] actual format: {actual_format(cap)}")
            means, exp_ok = [], True
            for e in EXPOSURES:
                exp_ok &= bool(cap.set(cv2.CAP_PROP_EXPOSURE, e))
                for _ in range(15):  # discard so the new exposure takes effect
                    got, frame = cap.read()
                if not got:
                    break
                means.append(round(float(frame.mean()), 1))
            if means:
                cv2.imwrite(str(out / f"probe_{bname}_ae{ae}.png"), frame)
            rows.append((bname, ae, ok and exp_ok, means, verdict(ok and exp_ok, means)))
            cap.release()
    lines.append(f"{'backend':8} {'AE':>5} {'set':>5}  means at " + "/".join(map(str, EXPOSURES)) + "  verdict")
    for b, ae, ok, means, v in rows:
        lines.append(f"{b:8} {ae:>5} {str(ok):>5}  {means}  {v}")
    return rows


def lock_check(idx, seconds, backend, ae, exposure, lines):
    cap = open_cam(idx, BACKENDS[backend])
    if cap is None:
        lines.append(f"[{backend}] cannot open camera {idx} (close other camera apps)")
        return
    lines.append(f"[{backend}] AE set {cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, ae)} (ae={ae}), "
                 f"exposure set {cap.set(cv2.CAP_PROP_EXPOSURE, exposure)} ({exposure}); {actual_format(cap)}")
    for _ in range(15):
        cap.read()
    lines.append("Play black/white/black now.")
    means, t0 = [], time.time()
    while time.time() - t0 < seconds:
        t = time.time()
        got, frame = cap.read()
        if got:
            means.append(float(frame.mean()))
            lines.append(f"t={t - t0:5.1f}s mean {means[-1]:6.1f}")
        time.sleep(max(0.0, 0.1 - (time.time() - t)))  # ~10 fps
    cap.release()
    if means:
        lines.append(f"min {min(means):.1f} max {max(means):.1f} drift (last-first) {means[-1] - means[0]:+.1f}")
    else:
        lines.append("no frames read")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("index", nargs="?", type=int, default=0)
    ap.add_argument("--lock-check", nargs="?", type=float, const=20.0, metavar="SECONDS")
    ap.add_argument("--backend", choices=BACKENDS, default="DSHOW")
    ap.add_argument("--ae", type=float, default=0.25)
    ap.add_argument("--exposure", type=float, default=-5)
    a = ap.parse_args()
    out = Path(__file__).resolve().parent / "out" / time.strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True)
    lines = []
    if a.lock_check is not None:
        lock_check(a.index, a.lock_check, a.backend, a.ae, a.exposure, lines)
    else:
        sweep(a.index, out, lines)
    (out / "probe_report.txt").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"saved to {out}")


if __name__ == "__main__":
    main()
