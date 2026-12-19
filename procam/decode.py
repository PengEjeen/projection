"""Decode captured Gray-code frames (same order as patterns.make_patterns) to decode.npz."""
import numpy as np
from .io import save_npz
from .localfit import invert_local
from .patterns import NCOL, NROW, W, H, offsets, gray_inverse

STALE_DN, STALE_FRAC = 30, 0.01   # white vs black must differ by >30 DN in >=1% of pixels
MIN_CONTRAST = 20                 # white-black below this = shadow / unlit
MIN_PAIR_DIFF = 8                 # |frame - inverse| below this = bit unreliable -> pixel invalid


def decode(frames, *, min_contrast=MIN_CONTRAST, min_pair_diff=MIN_PAIR_DIFF, pw=W, ph=H):
    """A swapped captured pair is not detectable here; the geometric check belongs to the planar stage."""
    n = 2 + 2 * (NCOL + NROW)
    if len(frames) != n:
        raise ValueError(f"expected {n} frames, got {len(frames)}")
    f = [np.asarray(x, np.int16) for x in frames]
    white, black = f[0], f[1]
    contrast = white - black
    if (contrast > STALE_DN).mean() < STALE_FRAC:
        raise ValueError("white/black frames barely differ: stale or duplicate frame, or projector not visible")
    valid = contrast > min_contrast

    def axis(start, nbits):
        nonlocal valid
        g = np.zeros(white.shape, np.int32)
        for i in range(nbits):
            d = f[start + 2 * i] - f[start + 2 * i + 1]
            valid = valid & (np.abs(d) >= min_pair_diff)
            g = (g << 1) | (d > 0)
        return gray_inverse(g, nbits)

    cx, cy = axis(2, NCOL), axis(2 + 2 * NCOL, NROW)
    ox, oy = offsets(pw, ph)
    x, y = cx - ox, cy - oy
    valid &= (x >= 0) & (x < pw) & (y >= 0) & (y < ph)
    if valid.sum() < 0.5 * (contrast > min_contrast).sum():
        raise ValueError("under half of the lit pixels decoded: repeated or lagging frame")
    proj_xy = np.where(valid[..., None], np.stack([x, y], -1), np.nan).astype(np.float32)

    # inverse map: mean camera position per projector pixel (subpixel), and hit count
    idx = (y[valid] * pw + x[valid]).astype(np.int64)
    vv, uu = np.nonzero(valid)
    count = np.bincount(idx, minlength=pw * ph)
    cam_xy = np.full((pw * ph, 2), np.nan, np.float32)
    nz = count > 0
    cam_xy[nz, 0] = np.bincount(idx, uu, pw * ph)[nz] / count[nz]
    cam_xy[nz, 1] = np.bincount(idx, vv, pw * ph)[nz] / count[nz]
    centroid = cam_xy.reshape(ph, pw, 2)
    # a webcam has < 1 sample per projector pixel, so the centroid leaves holes: invert local fits instead.
    # Rejected windows (depth edges) fall back to the centroid where one exists, flagged by cam_xy_filled=False.
    local, filled = invert_local(uu, vv, x[valid], y[valid], pw, ph)
    return dict(proj_xy=proj_xy, valid=valid, contrast=contrast.astype(np.float32),
                bits_used=np.array([NCOL, NROW], np.int32),
                cam_xy_of_proj=np.where(filled[..., None], local, centroid),
                cam_xy_of_proj_centroid=centroid, cam_xy_filled=filled,
                count_of_proj=np.minimum(count, 65535).astype(np.uint16).reshape(ph, pw))


def decode_to_file(frames, path, **kw):
    save_npz(path, **decode(frames, **kw))
