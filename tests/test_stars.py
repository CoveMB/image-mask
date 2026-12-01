"""Independent compact-kernel and registration fixtures for the continuous Stars field."""

import math
import tracemalloc

import numpy as np
import pytest

from blackmask import stars
from blackmask.project import ProjectError


def settings(**changes):
    return {
        "enabled": True,
        "star_count": 192,
        "amount": 0.35,
        "seed": 1,
        "depth": {"amount": 0.0, "placement": "both"},
        "relief": {
            "enabled": False,
            "lift_ev": 0.2,
            "shade_ev": 0.2,
            "lift_oval": None,
            "shade_oval": None,
        },
        **changes,
    }


OVAL = {
    "type": "oval",
    "center_xy": [2, 3],
    "radii_xy": [1, 2],
    "rotation_degrees": 30,
    "softness": 1,
}


@pytest.mark.parametrize(
    "path,bad",
    [
        ("enabled", 1),
        ("seed", True),
        ("seed", 2**32),
        ("star_count", 8193),
        ("star_count", 3.0),
        ("amount", False),
        ("amount", float("nan")),
        ("amount", 10**1000),
        ("unknown", 0),
        ("depth.placement", []),
        ("depth.placement", "middle"),
        ("depth.amount", float("inf")),
        ("depth.extra", 0),
        ("relief.enabled", 1),
        ("relief.lift_ev", 0.51),
        ("relief.extra", 0),
        ("relief.shade_ev", float("-inf")),
        ("relief.lift_oval.type", "spot"),
        ("relief.lift_oval.center_xy", [True, 2]),
        ("relief.lift_oval.center_xy", [31, 2]),
        ("relief.lift_oval.radii_xy", [0.49, 1]),
        ("relief.lift_oval.rotation_degrees", 360),
        ("relief.lift_oval.softness", 0.049),
        ("relief.lift_oval.brightness", 0.5),
    ],
)
def test_closed_nested_settings(path, bad):
    value = settings(enabled=False)
    value["relief"]["lift_oval"] = OVAL.copy()
    node = value
    *parents, key = path.split(".")
    for field in parents:
        node = node[field]
    node[key] = bad
    with pytest.raises(ProjectError):
        stars.validate_stars_settings(value, (30, 20))


def test_settings_bypasses_are_independent():
    assert stars.default_stars_settings() == settings(enabled=False)
    value = settings(star_count=0)
    value["relief"]["enabled"] = True
    with pytest.raises(ProjectError):
        stars.validate_stars_settings(value, (30, 20))
    value["relief"]["shade_oval"] = OVAL.copy()
    normalized = stars.validate_stars_settings(value, (30, 20))
    assert stars.stars_active(normalized) and stars.relief_active(normalized)
    assert not stars.particles_active(normalized)
    assert type(normalized["relief"]["shade_oval"]["center_xy"][0]) is float
    del value["relief"]["lift_oval"]
    with pytest.raises(ProjectError):
        stars.validate_stars_settings(value, (30, 20))


def test_catalog_prefix_and_salts():
    catalog = stars.make_star_catalog(1, (2048, 1024))
    for domain, hashes, sigma, intensity in [
        (catalog.base, [2419084540, 3125538887, 184105722, 3836354105], (0.40, 0.50), (0.40, 0.60)),
        (catalog.near, [2174994335, 1170616737, 2136690518, 1471565152], (2, 3), (0.04, 0.06)),
        (catalog.far, [3454709604, 731823006, 741181200, 302636391], (0.75, 1.25), (0.08, 0.12)),
    ]:
        u = [(h + 0.5) / 2**32 for h in hashes]
        np.testing.assert_array_equal(
            [domain.x[0], domain.y[0], domain.sigma[0], domain.intrinsic[0]],
            [
                2048 * u[0],
                1024 * u[1],
                sigma[0] + sigma[1] * u[2],
                intensity[0] + intensity[1] * u[3],
            ],
        )
        assert not domain.x.flags.writeable
    assert [len(catalog.base.x), len(catalog.near.x), len(catalog.far.x)] == [8192, 4, 12]
    assert (
        sum(
            a.nbytes
            for d in (catalog.base, catalog.near, catalog.far)
            for a in (d.x, d.y, d.sigma, d.intrinsic, d.ray)
        )
        < 2**20
    )


@pytest.mark.parametrize("count,rays", [(0, 0), (191, 3), (192, 3), (193, 3), (4096, 3), (8192, 3)])
def test_count_transition_and_three_rays(count, rays):
    c = stars.make_star_catalog(1, (1024, 1024))
    pts = list(stars._active_points(settings(star_count=count), c))
    assert len(pts) == count and sum(p.ray for p in pts) == rays
    assert [i for i, p in enumerate(pts) if p.ray] == [i for i in [0, 64, 128] if i < count]
    if count >= 193:
        assert pts[192].sigma == 0.15 + 0.20 * (649768962 + 0.5) / 2**32
        assert pts[192].intrinsic == 0.08 + 0.17 * (1211192198 + 0.5) / 2**32


def test_varied_catalog_is_seeded_and_adds_finer_dust_without_changing_the_prefix():
    size = (1536, 1024)
    catalog = stars.make_star_catalog(17, size, algorithm=stars.VARIED_STARS_ALGORITHM)
    other = stars.make_star_catalog(18, size, algorithm=stars.VARIED_STARS_ALGORITHM)
    small, medium, full = (
        list(stars._active_points(settings(seed=17, star_count=count), catalog))
        for count in (128, 192, 8192)
    )
    assert small == medium[:128] == full[:128] and medium == full[:192]
    assert not np.array_equal(catalog.base.sigma, other.base.sigma)
    assert (np.histogram(catalog.base.sigma[:192], bins=[0.2, 0.35, 0.55, 0.75, 1.05])[0] > 8).all()
    assert np.median(catalog.base.sigma[-1000:]) < np.median(catalog.base.sigma[:192])
    first_rays = np.flatnonzero(catalog.base.ray[:192])
    assert 0 < len(first_rays) < 12
    assert not np.array_equal(first_rays, np.flatnonzero(other.base.ray[:192]))
    assert not np.array_equal(first_rays, [0, 64, 128])


def integral(a, b, centre, sigma, limit):
    """Scalar reference integral, independent of the tiled ndarray implementation."""
    a, b = max(a, centre - 3 * sigma, 0), min(b, centre + 3 * sigma, limit)
    if b <= a:
        return 0.0
    erf_gain = math.sqrt(math.pi / 2) * sigma
    z = math.sqrt(2) * sigma
    return (
        erf_gain * (math.erf((b - centre) / z) - math.erf((a - centre) / z))
        - math.exp(-4.5) * (b - a)
    ) / (1 - math.exp(-4.5))


def test_profile_area_integral():
    point = stars._Point(0.15, 0.5, 0.25, 1.0, True, False)
    view = stars.StarViewport((4, 2), (-0.5, 0.25), (0.5, 0.25))
    actual = stars._point_mean(point, view, (0, 0, 4, 2), (3, 2), None)
    expected = np.zeros((2, 4))
    for j, i in np.ndindex(expected.shape):
        x, y = -0.5 + 0.5 * i, 0.25 + 0.25 * j
        for w, sx, sy in [(0.8, 0.25, 0.25), (0.1, 0.75, 0.04), (0.1, 0.04, 0.75)]:
            expected[j, i] += (
                w * integral(x, x + 0.5, 0.15, sx, 3) * integral(y, y + 0.25, 0.5, sy, 2) / 0.125
            )
    np.testing.assert_allclose(actual, expected, atol=2e-12, rtol=0)


@pytest.mark.parametrize("alpha", [[65535, 0], [32768, 65535], [65535, 65535]])
def test_far_uses_integral_of_profile_times_alpha_visibility(alpha):
    view = stars.StarViewport((1, 1), (-0.5, 0), (3, 1))
    p = stars._Point(0.8, 0.5, 0.5, 1.0, False, True)
    actual = stars._point_mean(p, view, (0, 0, 1, 1), (2, 1), np.array([alpha], np.uint16))[0, 0]
    expected = sum(integral(i, i + 1, 0.8, 0.5, 2) * (1 - a / 65535) for i, a in enumerate(alpha))
    expected *= integral(0, 1, 0.5, 0.5, 1) / 3
    assert actual == pytest.approx(expected, abs=2e-12)
    if alpha[0] == alpha[1]:
        assert actual == 0


def operands(value, size=(48, 40), *, alpha=None, protection=None, algorithm=stars.STARS_ALGORITHM):
    shape = size[::-1]
    return stars.StarsOperands(
        value,
        stars.make_star_catalog(value["seed"], size),
        size,
        np.zeros(shape, np.uint16) if alpha is None else alpha,
        np.zeros(shape, bool) if protection is None else protection,
        algorithm=algorithm,
    )


def render(op, view=None, bounds=None, rgb=813):
    view = op.native_viewport() if view is None else view
    arr = np.full((*view.output_size_wh[::-1], 3), rgb, np.uint16)
    assert stars.blend_stars_into_result(arr, op, view, subject_filter_bounds=bounds) is arr
    return arr


def test_quantization_of_two_separated_particles():
    size = (24, 22)
    val = settings(star_count=2, amount=1.0)
    op = operands(val, size)
    view = stars.StarViewport((1, 1), (0.0, 0.0), size)
    # Two separated stars sharing one downsampled output footprint.
    trans = 1.0
    for i in range(2):
        c = op.catalog.base
        x, y, s = c.x[i], c.y[i], c.sigma[i]
        parts = (
            [(0.8, s, s), (0.1, 3 * s, 0.16 * s), (0.1, 0.16 * s, 3 * s)] if i == 0 else [(1, s, s)]
        )
        mean = (
            sum(w * integral(0, 24, x, sx, 24) * integral(0, 22, y, sy, 22) for w, sx, sy in parts)
            / 528
        )
        trans *= 1 - c.intrinsic[i] * mean
    expected = round(65535 * 12.92 * (1 - trans))
    assert render(op, view, rgb=0)[0, 0, 0] == expected


def test_seed_and_crop_registration():
    val = settings(star_count=4096, depth={"amount": 1.0, "placement": "both"})
    op = operands(val)
    crop = op.crop(5, 6, 38, 32).crop(2, 3, 24, 20)
    assert crop.alpha16 is op.alpha16 and crop.protection is op.protection
    assert crop.origin_xy == (7, 9) and crop.size_wh == (22, 17)
    full = render(op)
    assert np.any(full[9:26, 7:29] != 813)
    np.testing.assert_array_equal(render(crop), full[9:26, 7:29])
    assert np.any(render(operands({**val, "seed": 2})) != full)


def test_continuous_base_ignores_subject_alpha():
    val = settings(star_count=193)
    op = operands(val)
    baseline = render(op)
    assert np.any(baseline != 813)
    np.testing.assert_array_equal(
        render(operands(val, alpha=np.full((40, 48), 65535, np.uint16))), baseline
    )


def test_depth_off_is_original_field():
    op = operands(settings(star_count=193))
    base = render(op)
    for placement in ("near", "far", "both"):
        val = settings(star_count=193, depth={"placement": placement, "amount": 0})
        np.testing.assert_array_equal(render(operands(val)), base)
    val = settings(star_count=193, depth={"placement": "far", "amount": 1})
    np.testing.assert_array_equal(
        render(operands(val, alpha=np.full((40, 48), 65535, np.uint16))), base
    )
    assert np.any(render(operands(val)) != base)


def test_native_and_projected_locks():
    val = settings(star_count=1, amount=1)
    op = operands(val)
    point = op.catalog.base
    x, y = math.floor(point.x[0]), math.floor(point.y[0])
    op.protection[y, x] = True
    v = stars.StarViewport((2, 1), (point.x[0] - 0.02, point.y[0] - 0.01), (0.02, 0.02))
    assert np.all(render(op, v) == 813)
    op.protection[y, x] = False
    unlocked = render(op, v)
    assert np.all(unlocked > 813)
    op.protection[y + 1, x + 1] = True
    filt = tuple(np.array(a) for a in ([x + 1, 0], [y + 1], [x + 2, 0], [y + 2]))
    projected = render(op, v, filt)
    assert np.all(projected[0, 0] == 813)
    np.testing.assert_array_equal(projected[0, 1], unlocked[0, 1])
    # Identity translation must ignore the adjacent filter halo.
    native = stars.StarViewport((1, 1), (x, y), (1.0, 1.0))
    filt = tuple(np.array(a) for a in ([x + 1], [y + 1], [x + 2], [y + 2]))
    assert render(op, native, filt)[0, 0, 0] > 813


def test_zero_support_exact_bypass():
    op = operands(settings())
    v = stars.StarViewport((3, 2), (-3.0, -4.0), (0.5, 0.5))
    assert np.all(render(op, v, rgb=27301) == 27301)
    for val in (settings(enabled=False), settings(amount=0), settings(star_count=0)):
        assert np.all(render(operands(val), rgb=27301) == 27301)


def test_preflight_bounds_all_particle_work():
    v = stars.StarViewport((3, 2), (-0.5, -0.25), (1.5, 1.25))
    val = settings(star_count=0)
    val["relief"].update(enabled=True, lift_oval={**OVAL, "center_xy": [1, 1], "radii_xy": [9, 9]})
    e = stars.estimate_stars_resources(
        val, (5, 4), v, retained_bytes=123, additional_native_bytes=456
    )
    # Native axis intersections: x=(1,2,2), y=(1,2). Rectangle visits=15, optical lock=6+15.
    assert e.relief_cell_visits == 15 and e.lock_pixel_visits == 21
    assert e.peak_total_bytes - e.peak_extra_bytes == 123 and e.peak_extra_bytes >= 456
    assert 0 < e.projection_scratch_bytes <= 16 * 2**20
    val["star_count"] = 8192
    val["depth"] = {"placement": "both", "amount": 1.0}
    p = stars.estimate_stars_resources(val, (5, 4), v)
    assert p.profile_visits > 0 and p.alpha_intersections > 0 and p.lock_pixel_visits > 21
    for view, size, extra in [
        (stars.StarViewport((2**25, 1), (0, 0), (1, 1)), (5, 4), 0),
        (v, (5, 4), 512 * 2**20),
        (stars.StarViewport((1, 1), (0, 0), (20000, 20000)), (20000, 20000), 0),
    ]:
        if size == (20000, 20000):
            val["relief"]["lift_oval"]["radii_xy"] = [30000, 30000]
        with pytest.raises(ProjectError):
            stars.estimate_stars_resources(val, size, view, additional_native_bytes=extra)


def test_grouped_relief_projection_batch_budget():
    value = settings(star_count=0)
    value["relief"].update(enabled=True, lift_oval={**OVAL, "radii_xy": [200, 200]})
    v = stars.StarViewport((16, 16), (0, 0), (10, 10))
    estimate = stars.estimate_stars_resources(value, (200, 200), v)
    # One projected weight tile evaluates the cross-product of both axes' native sample pairs.
    assert estimate.peak_extra_bytes > 160 * 160 * 8 * 6
    assert estimate.projection_scratch_bytes >= 128 * 1024


def test_average_each_point_before_product():
    value = settings(amount=0.83)
    op = operands(value, (2, 2))
    v = stars.StarViewport((1, 1), (0, 0), (2, 1))
    b = (0, 0, 1, 1)
    points = [
        stars._Point(0.73, 0.6, 0.54, 0.91, False, False),
        stars._Point(0.86, 0.55, 0.61, 0.79, False, False),
    ]
    incoming = np.array([[[12000, 21000, 53000]]], np.uint16)
    before = incoming[0, 0].copy()
    trans = 1.0
    for p in points:
        mass = integral(0, 2, p.x, p.sigma, 2) * integral(0, 1, p.y, p.sigma, 2)
        trans *= 1 - value["amount"] * p.intrinsic * mass / 2

    def screen(code):
        lin = ((code / 65535 + 0.055) / 1.055) ** 2.4
        result = lin + (1 - lin) * (1 - trans)
        return round(65535 * (1.055 * result ** (1 / 2.4) - 0.055))

    stars._particle_tile(
        incoming, op, v, stars.star_lock_footprints((2, 2), v), b, [(point, b) for point in points]
    )
    np.testing.assert_array_equal(incoming[0, 0], [screen(code) for code in before])


@pytest.mark.parametrize("algorithm", [stars.STARS_ALGORITHM, stars.SUBJECT_STARS_ALGORITHM])
def test_instrumented_profile_alpha_locks_and_allocations(monkeypatch, algorithm):
    class CountReads(np.ndarray):
        reads = 0

        def __getitem__(self, key):
            result = super().__getitem__(key)
            self.reads += np.size(result)
            return np.asarray(result)

    size = (32, 24)
    value = settings(star_count=193, amount=1, depth={"amount": 1, "placement": "both"})
    alpha = np.full(size[::-1], 32768, np.uint16).view(CountReads)
    lock = np.zeros(size[::-1], bool).view(CountReads)
    op = operands(value, size, alpha=alpha, protection=lock, algorithm=algorithm)
    v = stars.StarViewport((8, 6), (-0.25, -0.25), (4.2, 4.2))
    estimate = stars.estimate_stars_resources(value, size, v, algorithm=algorithm)
    visits = 0
    original = stars._component_mean

    def counted(*args):
        nonlocal visits
        result = original(*args)
        visits += result.size
        return result

    monkeypatch.setattr(stars, "_component_mean", counted)
    tracemalloc.start()
    try:
        result = render(op, v)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert np.any(result != 813)
    assert 0 < visits <= estimate.profile_visits
    assert 0 < alpha.reads <= estimate.alpha_intersections + estimate.placement_visits
    assert 0 < lock.reads <= estimate.lock_pixel_visits
    assert peak < estimate.peak_extra_bytes


@pytest.mark.parametrize(
    "size,origin,step",
    [
        ((0, 2), (0, 0), (1, 1)),
        ((2, 2), (False, 0), (1, 1)),
        ((2, 2), (0, 0), (1, 0)),
        ((2, 2), (0, 0), (float("nan"), 1)),
        ((2, 2), (1e308, 0), (1, 1)),
        (None, (0, 0), (1, 1)),
    ],
)
def test_invalid_viewports(size, origin, step):
    with pytest.raises(ProjectError):
        stars.StarViewport(size, origin, step)


def test_off_crop_centre_and_half_native_boundary():
    op = operands(settings(star_count=1, amount=1), (256, 256))
    x = math.floor(op.catalog.base.x[0]) + 1
    y = math.floor(op.catalog.base.y[0])
    assert op.catalog.base.x[0] < x
    assert render(op.crop(x, y, x + 1, y + 1), rgb=0)[0, 0, 0] > 0
    p = stars._Point(0.1, 0.5, 0.4, 1.0, False, False)
    v = stars.StarViewport((1, 1), (-0.25, 0), (0.5, 1))
    expected = integral(0, 0.25, 0.1, 0.4, 2) * integral(0, 1, 0.5, 0.4, 2) / 0.5
    assert stars._point_mean(p, v, (0, 0, 1, 1), (2, 2), None)[0, 0] == pytest.approx(
        expected, abs=2e-12
    )


def test_preflight_refuses_invalid_or_oversized_before_mutation():
    with pytest.raises(ProjectError):
        stars.StarViewport((2, 2), (2**53, 0), (1, 1))
    op = operands(settings())
    v = stars.StarViewport((1, 1), (1, 1), (2, 2))
    result = np.full((1, 1, 3), 1157, np.uint16)
    filt = (np.array([-1]), np.array([0]), np.array([2]), np.array([1]))
    with pytest.raises(ProjectError):
        stars.blend_stars_into_result(result, op, v, subject_filter_bounds=filt)
    assert np.all(result == 1157)


def test_relief_only_preflight_charges_needed_catalog():
    size = (4, 4)
    value = settings(star_count=0)
    value["relief"].update(enabled=True, lift_oval=OVAL.copy())
    e = stars.estimate_stars_resources(value, size, stars.StarViewport(size, (0, 0), (1, 1)))
    actual = stars.make_star_catalog(1, size)
    assert e.peak_extra_bytes >= e.projection_scratch_bytes + sum(
        arr.nbytes
        for domain in (actual.base, actual.near, actual.far)
        for arr in (domain.x, domain.y, domain.sigma, domain.intrinsic, domain.ray)
    )


def test_review_tiny_representable_profile_and_rgb():
    size = (1024, 1024)
    op = operands(
        settings(star_count=2, amount=1),
        size,
        alpha=np.broadcast_to(np.uint16(0), size),
        protection=np.broadcast_to(np.bool_(False), size),
    )
    base = op.catalog.base
    point = stars._Point(base.x[1], base.y[1], base.sigma[1], base.intrinsic[1], False, False)
    origin = (point.x - point.sigma, point.y - point.sigma)
    step = 2.0**-43
    assert all(edge + step - edge == step for edge in origin)
    viewport = stars.StarViewport((1, 1), origin, (step, step))
    mean = stars._point_mean(point, viewport, (0, 0, 1, 1), size, None)[0, 0]
    # The analytic profile varies by less than 1e-12 over this footprint.
    limit = ((math.exp(-0.5) - math.exp(-4.5)) / (1 - math.exp(-4.5))) ** 2
    assert mean == pytest.approx(limit, abs=1e-12, rel=0)
    np.testing.assert_array_equal(render(op, viewport, rgb=0), np.full((1, 1, 3), 30319, np.uint16))


def test_review_interior_duplicate_edge_rejected():
    origin = 511.5
    step = 0.75 * math.ulp(origin)
    assert np.diff(origin + np.arange(5) * step).tolist() == [
        math.ulp(origin),
        math.ulp(origin),
        0.0,
        math.ulp(origin),
    ]
    with pytest.raises(ProjectError):
        stars.StarViewport((4, 1), (origin, 0), (step, 1))


def test_review_malformed_identity_filter_preserves_result():
    op = operands(settings(star_count=1, amount=1))
    result = np.zeros((40, 48, 3), np.uint16)
    assert np.any(render(op, rgb=0))
    bounds = (np.array([-1]), np.array([-1]), np.array([-1]), np.array([-1]))
    with pytest.raises(ProjectError):
        stars.blend_stars_into_result(
            result, op, op.native_viewport(), subject_filter_bounds=bounds
        )
    assert np.all(result == 0)


@pytest.mark.parametrize("size,origin", [([48, 40], [0, 0])])
def test_review_operands_copy_geometry(size, origin):
    base = operands(settings())
    op = stars.StarsOperands(
        base.settings, base.catalog, size, base.alpha16, base.protection, origin
    )
    size[0] = 47
    origin[0] = 9
    assert op.native_size_wh == (48, 40)
    assert op.origin_xy == (0, 0)
    assert op.native_viewport() == base.native_viewport()


def test_canonical_relief_oval_for_metadata_and_native_evaluation():
    original = {**OVAL, "rotation_degrees": 133.0, "radii_xy": [2.0, 7.0]}
    expected = {**OVAL, "rotation_degrees": 43.0, "radii_xy": [7.0, 2.0]}
    canonical = stars.canonical_relief_oval(original)
    assert canonical == expected
    assert stars.oval_native_bounds(original, (30, 20)) == stars.oval_native_bounds(
        expected, (30, 20)
    )
    canonical["center_xy"][0] = 18
    assert original["rotation_degrees"] == 133.0 and original["center_xy"] == [2, 3]
    assert (
        stars.canonical_relief_oval({**original, "radii_xy": [3.0, 3.0]})["rotation_degrees"] == 0.0
    )


def zero_filter_bounds(width: int) -> stars.SubjectFilterBounds:
    x = np.broadcast_to(np.int64(0), (width,))
    y = np.broadcast_to(np.int64(0), (1,))
    return x, y, x, y


def test_off_filter_validation_scratch_fits_near_cap():
    size = (100_000, 1)
    view = stars.StarViewport(size, (0, 0), (1, 1))
    value = stars.default_stars_settings()
    bounds = zero_filter_bounds(size[0])
    cap = 512 * 2**20
    with pytest.raises(ProjectError):
        stars.estimate_stars_resources(
            value, size, view, subject_filter_bounds=bounds, additional_native_bytes=cap
        )
    tracemalloc.start()
    try:
        estimate = stars.estimate_stars_resources(
            value, size, view, subject_filter_bounds=bounds, additional_native_bytes=cap - 64 * 1024
        )
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak <= estimate.projection_scratch_bytes <= 64 * 1024
    assert estimate.peak_extra_bytes == cap - 64 * 1024 + estimate.projection_scratch_bytes


def test_off_wide_filter_validation_bypasses_projection_and_checks_last_interval():
    size = (140_000, 1)
    value = stars.default_stars_settings()
    op = operands(
        value,
        size,
        alpha=np.broadcast_to(np.uint16(0), size[::-1]),
        protection=np.broadcast_to(np.bool_(False), size[::-1]),
    )
    view = op.native_viewport()
    bounds = zero_filter_bounds(size[0])
    estimate = stars.estimate_stars_resources(value, size, view, subject_filter_bounds=bounds)
    assert estimate.profile_visits == estimate.lock_pixel_visits == 0
    result = np.full((1, size[0], 3), 725, np.uint16)
    assert stars.blend_stars_into_result(result, op, view, subject_filter_bounds=bounds) is result
    assert np.all(result == 725)
    invalid = bounds[2].copy()
    invalid[-1] = size[0] + 1
    with pytest.raises(ProjectError):
        stars.blend_stars_into_result(
            result, op, view, subject_filter_bounds=(bounds[0], bounds[1], invalid, bounds[3])
        )
    assert np.all(result == 725)
