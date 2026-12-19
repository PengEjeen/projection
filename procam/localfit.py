"""Subpixel inverse of an integer decode map by local affine fits (vectorised, no per-pixel loop)."""
import numpy as np
from scipy.ndimage import uniform_filter


def invert_local(u, v, px, py, pw, ph, *, win=7, max_resid=0.7, min_pts=6, min_det=0.01, max_off=1.0):
    """Camera samples (u, v) that decoded to integer projector pixels (px, py) -> camera position of every
    projector pixel. Per pixel: least-squares affine p = M c + b over the samples whose projector pixel lies in
    a win x win window (regressing the quantised p on the exact c keeps it unbiased), then solve for c at the
    pixel's integer position. Returns (cam_xy f32[ph,pw,2] NaN where rejected, ok bool[ph,pw]).
    Rejected: < min_pts samples, collinear samples, window centroid off-centre by > max_off px (the pixel is then extrapolated, outside the hull),
    or RMS residual > max_resid projector px (depth edge).
    shortcut: affine, not a homography; the error is second order in the window size, upgrade for strong perspective."""
    u, v, px, py = (np.asarray(a, np.float64) for a in (u, v, px, py))
    idx = (py * pw + px).astype(np.int64)

    def S(*w):  # window sum of the product of the given sample weights
        a = np.ones_like(u)
        for x in w:
            a = a * x
        g = np.bincount(idx, a, pw * ph).reshape(ph, pw)
        return uniform_filter(g, win, mode="constant") * win * win

    n = S()
    with np.errstate(all="ignore"):
        mu, mv, mx, my = S(u) / n, S(v) / n, S(px) / n, S(py) / n
        cuu, cuv, cvv = S(u, u) - n * mu * mu, S(u, v) - n * mu * mv, S(v, v) - n * mv * mv
        cxu, cxv = S(px, u) - n * mx * mu, S(px, v) - n * mx * mv
        cyu, cyv = S(py, u) - n * my * mu, S(py, v) - n * my * mv
        det = cuu * cvv - cuv * cuv
        # M = Cpc @ inv(C)
        mxu, mxv = (cxu * cvv - cxv * cuv) / det, (cxv * cuu - cxu * cuv) / det
        myu, myv = (cyu * cvv - cyv * cuv) / det, (cyv * cuu - cyu * cuv) / det
        sse = (S(px, px) - n * mx * mx - mxu * cxu - mxv * cxv) + (S(py, py) - n * my * my - myu * cyu - myv * cyv)
        rms = np.sqrt(np.maximum(sse, 0) / (2 * (n - 3)))
        gy, gx = np.mgrid[0:ph, 0:pw]
        dx, dy = gx - mx, gy - my  # p0 - mean(p)
        dm = mxu * myv - mxv * myu
        cu = mu + (myv * dx - mxv * dy) / dm
        cv = mv + (-myu * dx + mxu * dy) / dm
    ok = ((n >= min_pts) & (det > min_det * n * n) & (np.abs(dm) > 1e-9) & (rms <= max_resid)
          & (np.abs(dx) <= max_off) & (np.abs(dy) <= max_off) & np.isfinite(cu) & np.isfinite(cv))
    return np.where(ok[..., None], np.stack([cu, cv], -1), np.nan).astype(np.float32), ok
