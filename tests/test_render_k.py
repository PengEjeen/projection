import numpy as np, pytest
from procam.render.camera import gl_projection, project_pixels, unproject_pixels, project_gl_pixels
from procam.render.renderer import rasterize_np, render_np, render_gl, gl_context

W, H = 1280, 720
K = np.array([[1500., 0, 640], [0, 1480., 500], [0, 0, 1]])
# asymmetric / off-image principal points (projector lens shift is large on real units)
KS = [pytest.param(K, id="base"),
      pytest.param(np.array([[1500., 0, 700], [0, 1480., 600], [0, 0, 1]]), id="cx700_cy600"),
      pytest.param(np.array([[1500., 0, 700], [0, 1480., -100], [0, 0, 1]]), id="cy-100_offimage"),
      pytest.param(np.array([[1500., 0, -50], [0, 1480., 700], [0, 0, 1]]), id="cx-50_cy700")]


def tilted_grid(n=21):
    # plane tilted about both axes so perspective-correct interpolation matters
    a, b = np.meshgrid(np.linspace(-.4, .4, n), np.linspace(-.25, .25, n))
    pts = np.stack([a, b, 2 + .3 * a - .2 * b], -1).reshape(-1, 3)
    idx = np.arange(n * n).reshape(n, n)
    q = np.stack([idx[:-1, :-1], idx[:-1, 1:], idx[1:, 1:], idx[1:, :-1]], -1).reshape(-1, 4)
    return pts, np.concatenate([q[:, [0, 1, 2]], q[:, [0, 2, 3]]])


def test_project_unproject_roundtrip():
    pts, _ = tilted_grid()
    uv, z = project_pixels(K, pts)
    assert np.abs(unproject_pixels(K, uv, z) - pts).max() < 1e-9


@pytest.mark.parametrize("K", KS)
def test_gl_matrix_matches_K_pixels(K):
    pts, _ = tilted_grid()
    P = gl_projection(K, W, H, 0.1, 10)
    assert np.abs(project_gl_pixels(P, pts, W, H) - project_pixels(K, pts)[0]).max() < 1e-6


@pytest.mark.parametrize("K", KS)
def test_numpy_raster_uv_readback_within_tenth_pixel(K):
    pts, faces = tilted_grid()
    uv, _ = project_pixels(K, pts)
    img, cov = rasterize_np(gl_projection(K, W, H, 0.1, 10), pts, faces, uv, W, H)
    ys, xs = np.nonzero(cov)
    assert len(ys) > 1000
    err = np.abs(img[ys, xs] - np.stack([xs, ys], -1)).max()
    assert err <= 0.1, err


def mesh():
    pts, faces = tilted_grid()
    n = np.tile([0, 0, -1.], (len(pts), 1))
    mask = np.clip(1 - np.linalg.norm(pts[:, :2], axis=1) / .45, 0, 1)
    return pts, n, mask, faces


def test_amplitude_zero_equals_mask_render():
    pts, n, mask, faces = mesh()
    base = render_np(K, W, H, pts, n, mask, faces)
    assert base.dtype == np.uint8 and base.shape == (H, W) and base.max() > 100
    for e in ("inflate", "collapse", "ripple"):
        assert np.array_equal(render_np(K, W, H, pts, n, mask, faces, e, t=.37, amp=0), base)


def test_effect_changes_image_when_amp_nonzero():
    pts, n, mask, faces = mesh()
    base = render_np(K, W, H, pts, n, mask, faces)
    assert not np.array_equal(render_np(K, W, H, pts, n, mask, faces, "inflate", amp=1), base)


def test_ripple_period_identical_frames():
    pts, n, mask, faces = mesh()
    T = 2.0
    a = render_np(K, W, H, pts, n, mask, faces, "ripple", t=.3, amp=1, period=T)
    b = render_np(K, W, H, pts, n, mask, faces, "ripple", t=.3 + T, amp=1, period=T)
    assert np.abs(a.astype(int) - b).max() <= 1  # float phase rounding


@pytest.fixture(scope="module")
def ctx():
    c, err = gl_context(return_error=True)
    if c is None:
        pytest.skip(f"no standalone GL context: {err!r}")
    yield c
    c.release()  # D3D12 segfaulted at interpreter exit with a live context


@pytest.mark.gl
@pytest.mark.parametrize("effect,amp", [(None, 0), ("inflate", 1), ("collapse", 1), ("ripple", 1)])
def test_gl_matches_numpy(ctx, effect, amp):
    pts, n, mask, faces = mesh()
    kw = dict(effect=effect, t=.3, amp=amp)
    a = render_gl(ctx, K, W, H, pts, n, mask, faces, **kw).astype(int)
    b = render_np(K, W, H, pts, n, mask, faces, **kw).astype(int)
    # edge pixels may differ by coverage rule; interior must agree
    assert (np.abs(a - b) > 3).mean() < 0.01


@pytest.mark.parametrize("effect", ["inflate", "collapse", "ripple"])
def test_light_never_leaves_base_outline(effect):
    pts, n, mask, faces = mesh()
    base = render_np(K, W, H, pts, n, mask, faces)
    img = render_np(K, W, H, pts, n, mask, faces, effect, t=.3, amp=1)
    assert img.max() > 0 and ((img > 0) & (base == 0)).sum() == 0


@pytest.mark.gl
@pytest.mark.parametrize("effect", ["inflate", "collapse", "ripple"])
def test_gl_light_never_leaves_base_outline(ctx, effect):
    pts, n, mask, faces = mesh()
    base = render_gl(ctx, K, W, H, pts, n, mask, faces)
    img = render_gl(ctx, K, W, H, pts, n, mask, faces, effect, t=.3, amp=1)
    assert img.max() > 0 and ((img > 0) & (base == 0)).sum() == 0


class Spy:
    """Context proxy remembering every GL object created, to check each was released."""
    def __init__(self, ctx, fail_on=None):
        object.__setattr__(self, "_c", ctx); object.__setattr__(self, "made", []); object.__setattr__(self, "fail_on", fail_on)

    def __getattr__(self, k):
        v = getattr(self._c, k)
        if not callable(v):
            return v
        def make(*a, **kw):
            if k == self.fail_on:
                raise RuntimeError(f"injected failure in {k}")
            o = v(*a, **kw)
            if hasattr(o, "mglo"):
                self.made.append(o)
            return o
        return make

    def __setattr__(self, k, v):
        setattr(self._c, k, v)

    def unreleased(self):
        return [type(o).__name__ for o in self.made if type(o.mglo).__name__ != "InvalidObject"]


@pytest.mark.gl
def test_gl_render_releases_every_object(ctx):
    # driver name recycling is unreliable (D3D12 never reuses names), so check release() was called on each object
    pts, n, mask, faces = mesh()
    spy = Spy(ctx)
    render_gl(spy, K, W, H, pts, n, mask, faces, "ripple", amp=1)
    assert len(spy.made) >= 6 and spy.unreleased() == []


@pytest.mark.gl
def test_gl_releases_on_exception(ctx):
    pts, n, mask, faces = mesh()
    spy = Spy(ctx)
    with pytest.raises(Exception):
        render_gl(spy, K, W, H, pts, n[:-1], mask, faces, "ripple", amp=1)  # row mismatch raises after program creation
    assert spy.made and spy.unreleased() == []


@pytest.mark.gl
def test_gl_releases_everything_on_late_failure(ctx):
    pts, n, mask, faces = mesh()
    spy = Spy(ctx, fail_on="framebuffer")
    with pytest.raises(RuntimeError, match="injected"):
        render_gl(spy, K, W, H, pts, n, mask, faces, "ripple", amp=1)
    # program, vbo, ibo, vao, colour and depth renderbuffers were made before the failure
    assert [type(o).__name__ for o in spy.made] == ["Program", "Buffer", "Buffer", "VertexArray", "Renderbuffer", "Renderbuffer"]
    assert spy.unreleased() == []


@pytest.mark.gl
def test_gl_ripple_large_t_matches_numpy(ctx):
    pts, n, mask, faces = mesh()
    kw = dict(effect="ripple", t=259200.0156, amp=1, period=.2)
    a = render_gl(ctx, K, W, H, pts, n, mask, faces, **kw).astype(int)
    b = render_np(K, W, H, pts, n, mask, faces, **kw).astype(int)
    assert (np.abs(a - b) > 3).mean() < 0.01


@pytest.mark.parametrize("bad", [dict(period=0.), dict(wavelength=-1.), dict(period=float("nan"))])
def test_bad_params_raise(bad):
    pts, n, mask, faces = mesh()
    with pytest.raises(ValueError):
        render_np(K, W, H, pts, n, mask, faces, "ripple", amp=1, **bad)


def test_nan_vertices_raise():
    pts, n, mask, faces = mesh()
    pts[3, 0] = np.nan
    with pytest.raises(ValueError):
        render_np(K, W, H, pts, n, mask, faces, "inflate", amp=1)


@pytest.mark.parametrize("which", ["nrm", "mask"])
@pytest.mark.parametrize("path", ["np", "gl"])
def test_nan_normal_or_mask_raises_clearly(request, which, path):
    pts, n, mask, faces = mesh()
    {"nrm": n, "mask": mask}[which][3] = np.nan
    args = (K, W, H, pts, n, mask, faces, "inflate")
    if path == "np":
        call = lambda: render_np(*args, amp=0)
    else:
        ctx = request.getfixturevalue("ctx")
        call = lambda: render_gl(ctx, *args, amp=0)
    with pytest.raises(ValueError, match="non-finite"):
        call()


def test_unknown_effect_param_raises():
    pts, n, mask, faces = mesh()
    with pytest.raises(ValueError, match="perod"):
        render_np(K, W, H, pts, n, mask, faces, "ripple", amp=1, perod=1.)


def marker_mesh(K, uvs, half=.4, z=2.):
    """One quad of pixel size 2*half centred at each (u,v), at depth z, built with K itself."""
    pts, faces = [], []
    for i, (u, v) in enumerate(uvs):
        c = np.array([[u - half, v - half], [u + half, v - half], [u + half, v + half], [u - half, v + half]])
        pts.append(unproject_pixels(K, c, np.full(4, z)))
        faces += [[4 * i, 4 * i + 1, 4 * i + 2], [4 * i, 4 * i + 2, 4 * i + 3]]
    pts = np.concatenate(pts)
    return pts, np.tile([0, 0, -1.], (len(pts), 1)), np.ones(len(pts)), np.array(faces)


@pytest.mark.gl
@pytest.mark.parametrize("K", KS)
def test_gl_marker_pixels_match_K_projection(ctx, K):
    # A 0.8 px quad lights pixel n iff |n - centre| < 0.4 (pixel centres at integers). Offsets 0, +-.35 sit
    # 0.05 px inside that edge, so a 0.1 px shift (and any missing half-pixel) changes the lit set.
    cx, cy = int(K[0, 2]), int(K[1, 2])
    base = [(cx % 1000 + 100, cy % 500 + 100), (200, 150), (900, 500), (1100, 650), (60, 40)]
    offs = [(0, 0), (.35, 0), (-.35, 0), (0, .35), (0, -.35), (.35, -.35)]
    # spread markers >= 3 px apart so quads never touch
    uvs = [(u + 10 * j + du, v + 7 * j + dv) for (u, v) in base for j, (du, dv) in enumerate(offs)]
    uvs = [(u, v) for u, v in uvs if 3 < u < W - 3 and 3 < v < H - 3]
    pts, n, mask, faces = marker_mesh(K, uvs)
    # the K-projected marker centres are the targets; GL must light exactly the nearest pixel
    proj, _ = project_pixels(K, pts.reshape(-1, 4, 3).mean(1))
    assert np.abs(proj - np.array(uvs)).max() < 1e-9
    lit = render_gl(ctx, K, W, H, pts, n, mask, faces) > 128
    want = np.zeros((H, W), bool)
    for u, v in uvs:
        want[int(np.rint(v)), int(np.rint(u))] = True
    assert lit.sum() == want.sum() == len(uvs)
    assert (lit == want).all(), np.argwhere(lit ^ want)[:5]
