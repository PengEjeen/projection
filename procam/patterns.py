"""Gray-code structured-light patterns (own numpy implementation).

Order: white, black, then 11 column bits (MSB first), each followed by its inverse,
then 10 row bits likewise: 2 + 22 + 20 = 44 images.

2^11 = 2048 > 1280 (and 2^10 = 1024 > 720), so codes are centred: pixel x is
encoded as gray(x + OFF_X) with OFF_X = (2048-1280)//2 = 384, rows OFF_Y = (1024-720)//2 = 152.
Decoding: x = gray_inverse(code) - OFF_X.
"""
import numpy as np

W, H = 1280, 720
NCOL, NROW = 11, 10


def offsets(w=W, h=H):
    if w > 1 << NCOL or h > 1 << NROW:
        raise ValueError(f"{w}x{h} exceeds the {1 << NCOL}x{1 << NROW} the Gray code bits can address")
    return ((1 << NCOL) - w) // 2, ((1 << NROW) - h) // 2


def gray(n):
    return n ^ (n >> 1)


def gray_inverse(g, nbits):
    n = g.copy()
    for s in range(1, nbits):  # cumulative xor of higher bits
        n ^= g >> s
    return n


def make_patterns(w=W, h=H):
    ox, oy = offsets(w, h)
    cx = gray(np.arange(w) + ox)
    cy = gray(np.arange(h) + oy)
    out = [np.full((h, w), 255, np.uint8), np.zeros((h, w), np.uint8)]
    for codes, nbits, shape in ((cx, NCOL, (h, 1)), (cy, NROW, (1, w))):
        for b in range(nbits - 1, -1, -1):
            bit = ((codes >> b) & 1).astype(np.uint8) * 255
            bit = bit[None, :] if shape == (h, 1) else bit[:, None]
            img = np.broadcast_to(bit, (h, w))
            out += [img.copy(), 255 - img]
    return out
