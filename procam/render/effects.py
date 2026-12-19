"""Numpy reference of the GLSL effects (shaders/*.glsl must stay in step).
amp is dimensionless 0..1; displacement = amp * reach metres in the projector frame
(+y is down). All effects are the identity at amp == 0 and never move mask == 0."""
import numpy as np

EFFECTS = ("inflate", "collapse", "ripple")


def smoothstep(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def default_params(xyz, mask):
    m = mask > 0
    sel = xyz[m] if m.any() else xyz
    return dict(reach=.05, period=2., wavelength=.2, dir=(1., 0., 0.),
                center=tuple(sel.mean(0)), ymin=float(sel[:, 1].min()), yspan=float(np.ptp(sel[:, 1]) + 1e-9))


def validate(xyz, nrm, mask, p, over=()):
    if bad := set(over) - set(default_params(xyz, mask)):
        raise ValueError(f"unknown effect parameter(s): {sorted(bad)}")
    if not (np.isfinite(xyz).all() and np.isfinite(nrm).all() and np.isfinite(mask).all()):
        raise ValueError("non-finite vertex, normal or mask value")
    if not (p["period"] > 0 and p["wavelength"] > 0):  # also rejects NaN
        raise ValueError("period and wavelength must be > 0")


def apply_effect(effect, xyz, nrm, mask, t=0., amp=0., **over):
    """-> (displaced xyz (N,3), intensity (N,) in 0..1). effect None = plain mask."""
    p = {**default_params(xyz, mask), **over}
    validate(xyz, nrm, mask, p, over)
    f = smoothstep(mask)
    if effect is None:
        d, shade = 0, 0
    elif effect == "inflate":
        d, shade = nrm * f[:, None], .3 * f
    elif effect == "collapse":  # top stays, bottom sags and pulls in toward the centre
        h = (xyz[:, 1] - p["ymin"]) / p["yspan"]
        d = np.stack([-.3 * (xyz[:, 0] - p["center"][0]) * h / p["reach"], h, np.zeros(len(xyz))], -1) * f[:, None]
        shade = .5 * f
    elif effect == "ripple":
        s = np.mod(t / p["period"], 1.)  # wrap first: exact periodicity
        ph = 2 * np.pi * (xyz @ np.asarray(p["dir"]) / p["wavelength"] - s)
        sn = np.sin(ph)
        d, shade = nrm * (sn * f)[:, None], .5 * (.5 + .5 * sn) * f
    else:
        raise ValueError(effect)
    return xyz + amp * p["reach"] * d, np.clip(mask * (1 - amp * shade), 0, 1)
