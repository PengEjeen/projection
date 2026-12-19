"""Change detection after a scan: phase-bucketed reference frames, pure numpy.

Events (events.jsonl schema 1): {t, kind, reason, metrics}; kind is
'suspected' | 'rescan_requested' | 'ignored_transient'.
All thresholds are engineering defaults, not tuned on hardware.
"""
import time

import numpy as np


class ChangeDetector:
    """Record each bucket's reference TWICE (two frames of the same content): their difference gives the
    camera noise sigma, and diff_dn / still_dn rise to k*sigma when the noise is high (webcam: 4-8 DN).
    With one frame per bucket the fixed defaults are used. Events carry the injected-clock time t only;
    the caller adds wall time. Frames within `g` buckets of a bucket boundary are dropped (jitter files them under
    the wrong bucket); update() then returns [] and leaves all timers alone (`dropped` counts them).
    g = min(guard, 0.45*(1 - step)), step = median phase advance per frame in buckets (last 5 frames), so at least
    one frame per bucket survives; step >= 1 (frame rate too low) raises ValueError. A paused show (phase equal to
    the last frame's) skips the guard. `lag` (buckets = camera_latency_s / loop_s * n_buckets, measured by the caller,
    e.g. spike/pattern_latency.py) is subtracted from phase*n: the camera shows the content of t - latency."""

    def __init__(self, lit_mask, n_buckets=30, auto=False, clock=time.monotonic,
                 diff_dn=25, frac=0.02, sustain_s=1.5, still_s=2.0,
                 still_dn=15, still_frac=0.005, global_frac=0.30, clear_s=0.5, k_sigma=4.0,
                 guard=0.15, sigma_max=20.0, lag=0.0):
        self.mask = np.asarray(lit_mask, bool)
        if not self.mask.any():
            raise ValueError("empty lit mask")
        self.n, self.auto, self.clock = n_buckets, auto, clock
        self.diff_dn, self.frac, self.sustain_s, self.still_s = diff_dn, frac, sustain_s, still_s
        self.still_dn, self.still_frac, self.global_frac = still_dn, still_frac, global_frac
        self.clear_s, self.k_sigma = clear_s, k_sigma
        self.guard, self.sigma_max, self.lag = guard, sigma_max, lag  # guard: bucket fraction around a boundary to drop
        self.reset()

    def reset(self):
        """Back to watching; references are dropped too (record new ones after the rescan)."""
        self.refs, self._pend, self._sig, self._prev, self._cur, self._last = {}, {}, {}, {}, {}, None
        self._since, self._ph, self._steps, self.dropped = 0.0, None, [], 0
        self._over = self._still = self._under = None
        self.suspected = self.requested = False
        self._reason = ""

    def bucket(self, phase):
        return int(np.floor(phase * self.n)) % self.n

    def record_reference(self, frame, bucket):
        """Both frames of a bucket must be taken at the SAME phase on two consecutive loops (a different
        sub-phase inflates sigma with content change). A sigma above sigma_max is discarded (defaults are used).
        A third call starts a new pair: the bucket's sigma is dropped until its second frame arrives."""
        f = np.asarray(frame, np.float32)[self.mask]
        p = self._pend.pop(bucket, None)
        if p is None:  # first frame of the pair
            self._pend[bucket], self.refs[bucket] = f, f
            self._sig.pop(bucket, None)
        else:  # MAD of the difference of two noisy frames: sigma*sqrt(2)
            d = f - p
            sig = 1.4826 * float(np.median(np.abs(d - np.median(d)))) / np.sqrt(2)
            if sig <= self.sigma_max:
                self._sig[bucket] = sig
            self.refs[bucket] = (f + p) / 2

    def _thresholds(self):
        s = float(np.median(list(self._sig.values()))) if self._sig else 0.0
        # reference is a 2-frame mean: residual sigma = s*sqrt(1.5); residual-vs-residual difference: s*sqrt(2)
        return max(self.diff_dn, self.k_sigma * s * 1.23), max(self.still_dn, self.k_sigma * s * 1.42)

    def _ev(self, t, kind, reason, **metrics):
        return {"t": t, "kind": kind, "reason": reason, "metrics": metrics}

    def request_rescan(self, t=None):
        """Manual rescan API; returns the event."""
        self.requested = True
        t = self.clock() if t is None else t
        return self._ev(t, "rescan_requested", "manual", auto=self.auto)

    def update(self, frame, t=None, phase=0.0):
        t = self.clock() if t is None else t
        x = phase * self.n - self.lag
        prev, self._ph = self._ph, phase
        paused = phase == prev
        if self.n > 1 and not paused:
            if prev is not None:
                self._steps = (self._steps + [(phase - prev) % 1 * self.n])[-5:]
            step = float(np.median(self._steps)) if self._steps else 0.0
            if step >= 1:
                raise ValueError(f"frame rate too low: phase advances {step:.2f} buckets per frame")
            if abs(x - round(x)) < min(self.guard, 0.45 * (1 - step)):
                self.dropped += 1
                return []
        b = int(np.floor(x)) % self.n
        if self.requested or b not in self.refs:
            return []
        diff_dn, still_dn = self._thresholds()
        res = np.asarray(frame, np.float32)[self.mask] - self.refs[b]
        f = float(np.mean(np.abs(res) > diff_dn))
        # residual vs the SAME bucket one loop earlier: valid under animated content and phase-dependent light
        if self._last != b:
            self._since = t
        # leaving a bucket (or dwelling in it for still_s, e.g. a paused show): its last frame becomes the snapshot
        if self._last is not None and (self._last != b or self.n == 1 or t - self._since >= self.still_s):
            self._prev[self._last] = self._cur[self._last]
        prev, self._cur[b], self._last = self._prev.get(b), res, b
        sf = 1.0 if prev is None else float(np.mean(np.abs(res - prev) > still_dn))
        m = dict(frac=f, still_frac=sf, bucket=b)
        if f < self.frac and self._over is not None:  # hysteresis: leave below frac/2, or after clear_s below frac
            if self._under is None:
                self._under = t
            if f < self.frac / 2 or t - self._under >= self.clear_s:
                self._over = self._still = self._under = None
                if self.suspected:
                    self.suspected = False
                    return [self._ev(t, "ignored_transient", "returned_to_reference", **m)]
                return []
        elif f < self.frac:
            return []
        else:
            self._under = None
        if self._over is None:
            self._over = t
        if not self.suspected:
            if t - self._over < self.sustain_s:
                return []
            self.suspected = True
            self._reason = "global_shift" if f >= self.global_frac else "local_change"
            return [self._ev(t, "suspected", self._reason, **m)]
        if sf >= self.still_frac:
            self._still = None
            return []
        if self._still is None:
            self._still = t
        if t - self._still < self.still_s:
            return []
        self.requested = True
        return [self._ev(t, "rescan_requested", self._reason, auto=self.auto, **m)]
