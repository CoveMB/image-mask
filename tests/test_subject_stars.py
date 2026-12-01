"""Native catalogue placement, compact glow and partial-visibility integration."""

import math

import numpy as np
import pytest
from test_stars import integral, render, settings
from test_stars_relief import _linear, _srgb

from blackmask import stars
from blackmask.export import compose_native_result
from blackmask.project import ProjectError

SIZE = (257, 257)
V2 = "linear-srgb-subject-aware-stars-v2"


def tip():
    row, column = np.ogrid[: SIZE[1], : SIZE[0]]
    return np.where(column - 109 <= -abs(row - 121), 65535, 0).astype(np.uint16)


def operand(alpha, *, algorithm=V2, protection=None, **changes):
    size = alpha.shape[::-1]
    value = settings(seed=157, star_count=1, amount=1.0) | changes
    return stars.StarsOperands(
        value,
        stars.make_star_catalog(value["seed"], size),
        size,
        alpha,
        np.zeros_like(alpha, dtype=bool) if protection is None else protection,
        algorithm=algorithm,
    )


def test_algorithm_dispatch_preserved_by_crop_and_comparison(monkeypatch):
    alpha = tip()
    legacy = stars.StarsOperands(
        settings(), stars.make_star_catalog(1, SIZE), SIZE, alpha, np.zeros_like(alpha, bool)
    )
    assert legacy.algorithm == stars.STARS_ALGORITHM
    cropped = operand(alpha).crop(10, 11, 28, 30)
    assert cropped.algorithm == V2 and cropped.origin_xy == (10, 11)
    with pytest.raises(ProjectError, match="Stars algorithm"):
        operand(alpha, algorithm="future")
    observed = []

    def record(rgb, value):
        observed.append((value.algorithm, value.origin_xy, value.size_wh))
        return rgb

    monkeypatch.setattr("blackmask.export.apply_native_relief", record)
    compose_native_result(
        np.zeros((19, 18, 3), np.uint16),
        alpha[11:30, 10:28],
        stars=cropped,
        stars_compare="relief",
    )
    assert observed == [(V2, (10, 11), (18, 19))]


def test_subject_star_fractions_shape_and_partial():
    from blackmask.stars_subject import subject_star_fractions

    value = settings(seed=157, star_count=1)
    catalog = stars.make_star_catalog(157, SIZE)
    row, column = np.ogrid[:257, :257]
    x, y = column - 109, row - 121
    assert (math.floor(catalog.base.x[0]), math.floor(catalog.base.y[0])) == (109, 121)
    for mask, fraction in (
        (tip(), 1),
        (np.where(x <= abs(y), 65535, 0).astype(np.uint16), 0),
        (np.broadcast_to(np.where(abs(x) <= 6, 65535, 0), (257, 257)).astype(np.uint16), 0),
        (np.full((257, 257), 65535, np.uint16), 0),
        (np.zeros((257, 257), np.uint16), 0),
    ):
        base, near = subject_star_fractions(mask, catalog, value)
        assert base.dtype == near.dtype == np.float64
        np.testing.assert_array_equal(base, [fraction])
        assert not near.size
    alpha = tip()
    for a in (32767, 32768):
        alpha[121, 109] = a
        base, _ = subject_star_fractions(alpha, catalog, value)
        assert base[0] == a / 65535
    depth = {"amount": 0.8, "placement": "near"}
    a, near = subject_star_fractions(alpha, catalog, dict(value, depth=depth))
    bigger, bigger_near = subject_star_fractions(
        alpha, catalog, dict(value, star_count=193, depth=depth)
    )
    np.testing.assert_array_equal(bigger[:1], a)
    np.testing.assert_array_equal(bigger_near, near)
    assert near.shape == (4,)


def test_subject_star_mixed_ray_footprint():
    alpha = np.array([[32767, 65535, 0], [0, 9000, 20000]], np.uint16)
    point = stars._Point(0.71, 0.73, 0.39, 0.8, True, False, 32767 / 65535)
    view = stars.StarViewport((1, 1), (-0.3, 0.2), (2.4, 1.1))

    def mass(x, y, sx, sy):
        return integral(max(x, -0.3), min(x + 1, 2.1), point.x, sx, 3) * integral(
            max(y, 0.2), min(y + 1, 1.3), point.y, sy, 2
        )

    s = point.sigma
    rear = sum(
        w * (1 - alpha[y, x] / 65535) * mass(x, y, sx, sy)
        for w, sx, sy in ((0.8, s, s), (0.1, 3 * s, 0.16 * s), (0.1, 0.16 * s, 3 * s))
        for y, x in np.ndindex(alpha.shape)
    )
    front = (0.8 + 0.2 * 3 * 0.16) * sum(
        0.8 * mass(x, y, s, s) + (0.2 / 9) * mass(x, y, 3 * s, 3 * s)
        for y, x in np.ndindex(alpha.shape)
    )
    g = 32767 / 65535
    expected = ((1 - g) * rear + g * front) / (2.4 * 1.1)
    actual = stars._point_mean(point, view, (0, 0, 1, 1), (3, 2), alpha, subject_aware=True)
    assert actual[0, 0] == pytest.approx(expected, abs=2e-12)


def test_subject_glow_preserves_unclipped_ray_energy():
    point = stars._Point(10, 10, 1, 0.8, True, False, 1.0)
    view = stars.StarViewport((1, 1), (0, 0), (20, 20))
    old = stars._point_mean(point, view, (0, 0, 1, 1), (20, 20), None)[0, 0]
    new = stars._point_mean(point, view, (0, 0, 1, 1), (20, 20), None, subject_aware=True)[0, 0]
    assert new == pytest.approx(old, abs=2e-12)


def test_subject_halo_crop_matches_native_and_respects_a_halo_only_lock():
    alpha = tip()
    alpha[122, 111] = 32768
    whole = operand(alpha)
    old = render(operand(alpha, algorithm=stars.STARS_ALGORITHM))
    native = render(whole)
    # The point sits two columns outside the crop. Its halo reaches the crop.
    crop = whole.crop(111, 117, 119, 125)
    np.testing.assert_array_equal(render(crop), native[117:125, 111:119])
    assert old[122, 111, 0] == 813 < native[122, 111, 0]
    assert native[121, 113, 0] == 813
    lock = np.zeros_like(alpha, bool)
    lock[122, 111] = True
    locked = render(operand(alpha, protection=lock))
    assert locked[122, 111, 0] == 813
    np.testing.assert_array_equal(locked[~lock], native[~lock])


def flower_alpha(size):
    width, height = size
    row, col = np.ogrid[:height, :width]
    x, y = (col + 0.5 - width / 2) / height, (row + 0.5 - height / 2) / height
    angle = np.arctan2(y, x)
    edge = 0.27 + 0.095 * np.cos(5 * angle) - np.hypot(x, y)
    return np.rint(np.clip(edge * height + 0.5, 0, 1) * 65535).astype(np.uint16)


def test_varied_points_keep_native_slot_and_anchor_identity():
    size = (768, 512)
    value = settings(seed=157, star_count=8, depth={"amount": 0.5, "placement": "both"})
    algorithm = stars.VARIED_STARS_ALGORITHM
    catalog = stars.make_star_catalog(157, size, algorithm=algorithm)
    alpha = flower_alpha(size)
    lock = np.zeros_like(alpha, bool)
    operand = stars.StarsOperands(value, catalog, size, alpha, lock, algorithm=algorithm)
    points = list(stars.star_points(operand))
    assert [point.target.domain for point in points] == (
        ["foreground"] * 3 + ["base"] * 5 + ["near"] * 4 + ["far"] * 12
    )
    for slot, point in enumerate(points[:3]):
        assert point.target == stars.StarTarget("foreground", slot, (int(point.x), int(point.y)))
        assert point.x % 1 == point.y % 1 == 0.5
        colour = np.array([18000, 23000, 35000], np.uint16)
        result = np.broadcast_to(colour, (1, 1, 3)).copy()
        view = stars.StarViewport((1, 1), (int(point.x), int(point.y)), (1, 1))
        stars.blend_stars_into_result(result, operand, view)
        assert (result[0, 0] > colour).all()
    assert list(stars.star_points(operand.crop(10, 20, 30, 40))) == points

    shorter = stars.StarsOperands(
        dict(value, star_count=5, depth={"amount": 0.5, "placement": "far"}),
        catalog,
        size,
        alpha,
        lock,
        algorithm=algorithm,
    )
    assert [(p.target, p.x, p.y) for p in stars.star_points(shorter)] == [
        (p.target, p.x, p.y) for p in points[:5] + points[-12:]
    ]
    first = points[0]
    lock[int(first.y), int(first.x)] = True
    assert first.target not in {point.target for point in stars.star_points(operand)}
    clear = stars.StarsOperands(
        value, catalog, size, np.zeros_like(alpha), lock, algorithm=algorithm
    )
    assert next(stars.star_points(clear)).target == stars.StarTarget("base", 0)
    lock[int(first.y), int(first.x)] = False
    assert next(stars.star_points(operand)).target == first.target


def test_authored_target_survives_move_into_registered_padding():
    size = (48, 50)
    catalog = stars.make_star_catalog(1, size)
    alpha = np.zeros(size[::-1], np.uint16)
    native = {"id": "my-star", "center_xy": [1.0, 8.0], "role": "background", "profile_version": 1}
    padding = dict(
        native,
        center_xy=[-2.5, 7.5],
        placement={
            "sha256": "0" * 64,
            "output_dimensions_wh": [64, 64],
            "translation_xy": [10, 2],
        },
    )
    for record in (native, padding):
        operand = stars.StarsOperands(
            settings(star_count=0, authored=[record]), catalog, size, alpha, alpha.astype(bool)
        )
        (point,) = stars.star_points(operand)
        assert point.target == stars.StarTarget("authored", "my-star")
        assert [point.x, point.y] == record["center_xy"]


def test_halving_one_foreground_glow_narrows_its_optics_and_preserves_siblings():
    size = (1024, 1024)
    value = settings(seed=157, star_count=24, amount=0.75)
    algorithm = stars.VARIED_STARS_ALGORITHM
    catalog = stars.make_star_catalog(157, size, algorithm=algorithm)
    alpha = flower_alpha(size)
    lock = np.zeros_like(alpha, bool)
    original = stars.StarsOperands(value, catalog, size, alpha, lock, algorithm=algorithm)
    first, second, third, *_ = stars.star_points(original)
    assert first.glow and second.glow and third.glow
    x, y = int(first.x), int(first.y)
    lock[y + 2, x + 1] = True
    assert next(stars.star_points(original)).target == first.target
    override = {"target": first.target.record(), "size_percent": 50, "warmth_percent": 0}
    adjusted = dict(value, authored=[], appearance={"profile_version": 1, "overrides": [override]})
    narrower = stars.StarsOperands(adjusted, catalog, size, alpha, lock, algorithm=algorithm)
    source = np.broadcast_to(np.array([18500, 31000, 42000], np.uint16), (*size[::-1], 3)).copy()
    native = original.native_viewport()
    before = stars.blend_stars_into_result(source.copy(), original, native)
    after = stars.blend_stars_into_result(source.copy(), narrower, native)
    assert np.any(after != before)
    outside = np.ones_like(alpha, bool)
    outside[y - 34 : y + 35, x - 34 : x + 35] = False
    np.testing.assert_array_equal(after[outside], before[outside])
    np.testing.assert_array_equal(after[lock], source[lock])
    for p in (second, third):
        sx, sy = int(p.x), int(p.y)
        np.testing.assert_array_equal(
            after[sy - 3 : sy + 4, sx - 3 : sx + 4], before[sy - 3 : sy + 4, sx - 3 : sx + 4]
        )
    crop = narrower.crop(x - 10, y - 10, x + 11, y + 11)
    np.testing.assert_array_equal(
        stars.blend_stars_into_result(
            source[y - 10 : y + 11, x - 10 : x + 11].copy(), crop, crop.native_viewport()
        ),
        after[y - 10 : y + 11, x - 10 : x + 11],
    )
    reset = stars.StarsOperands(
        dict(
            adjusted,
            appearance={"profile_version": 1, "overrides": [dict(override, size_percent=100)]},
        ),
        catalog,
        size,
        alpha,
        lock,
        algorithm=algorithm,
    )
    np.testing.assert_array_equal(
        stars.blend_stars_into_result(source.copy(), reset, native), before
    )

    step = 0.05
    fine = stars.StarViewport((1401, 1), (first.x - 700.5 * step, first.y - step / 2), (step, step))
    half_widths = []
    for operand in (original, narrower):
        row = stars.blend_stars_into_result(np.zeros((1, 1401, 3), np.uint16), operand, fine)[
            0, :, 0
        ]
        emission = np.array([_linear(float(sample) / 65535) for sample in row])
        assert emission.argmax() == 700
        half_widths.append(np.count_nonzero(emission >= emission.max() / 2) * step)
    assert half_widths[1] == pytest.approx(half_widths[0] / 2, abs=2 * step)
    assert np.any(before[y, x + 20] > after[y, x + 20])
    np.testing.assert_array_equal(after[y, x + 20], source[y, x + 20])


@pytest.mark.parametrize("warmth", [0, 50, 100])
@pytest.mark.parametrize("incoming", [(23000, 23000, 23000), (18500, 31000, 42000)])
def test_each_star_screens_its_own_linear_emission_with_partial_alpha(warmth, incoming):
    size = (128, 128)
    xy = (64.5, 64.5)
    alpha = np.full(size[::-1], 32768, np.uint16)
    lock = np.zeros_like(alpha, bool)
    lock[64, 65] = True
    points = [
        {"id": "glow", "center_xy": list(xy), "role": "foreground", "profile_version": 1},
        {"id": "rear", "center_xy": list(xy), "role": "background", "profile_version": 1},
    ]
    value = settings(
        star_count=0,
        amount=1,
        authored=points,
        appearance={
            "profile_version": 1,
            "overrides": [
                {
                    "target": {"domain": "authored", "id": "glow"},
                    "size_percent": 100,
                    "warmth_percent": warmth,
                },
                {
                    "target": {"domain": "authored", "id": "rear"},
                    "size_percent": 100,
                    "warmth_percent": 20,
                },
            ],
        },
    )
    operand = stars.StarsOperands(value, stars.make_star_catalog(1, size), size, alpha, lock)
    native = np.full((3, 4, 3), incoming, np.uint16)
    view = stars.StarViewport((4, 3), (63, 63), (1, 1))
    actual = stars.blend_stars_into_result(native.copy(), operand, view)

    def mass(x, y, sigma):
        return integral(x, x + 1, xy[0], sigma, 128) * integral(y, y + 1, xy[1], sigma, 128)

    for row, col in np.ndindex(native.shape[:2]):
        x, y = col + 63, row + 63
        if lock[y, x]:
            np.testing.assert_array_equal(actual[row, col], incoming)
            continue

        front = 0.92 * (0.56 * mass(x, y, 0.35) + 0.44 * mass(x, y, 1.4))
        rear = 0.84 * mass(x, y, 0.11875) * (1 - 32768 / 65535)
        t = warmth / 100
        expected = []
        for sample, f, r in zip(
            incoming, (1, 1 - 0.18 * t, 1 - 0.78 * t), (1, 0.964, 0.844), strict=True
        ):
            base = _linear(sample / 65535)
            emission = 1 - (1 - front * f) * (1 - rear * r)
            expected.append(round(65535 * _srgb(base + (1 - base) * emission)))
        np.testing.assert_array_equal(actual[row, col], expected)


@pytest.mark.parametrize("size_percent", [25, 200])
def test_foreground_admission_covers_the_edited_and_relocated_default_glow(
    monkeypatch, size_percent
):
    size = (1024, 1024)
    value = settings(seed=157, star_count=1, amount=0.85, authored=[])
    algorithm = stars.VARIED_STARS_ALGORITHM
    catalog = stars.make_star_catalog(value["seed"], size, algorithm=algorithm)
    lock = np.zeros(size[::-1], bool)
    alpha, relocated = np.zeros(size[::-1], np.uint16), np.zeros(size[::-1], np.uint16)
    alpha[450, 400] = relocated[450, 420] = 65535
    target = {"domain": "foreground", "index": 0, "anchor_xy": [400, 450]}
    edited = dict(
        value,
        appearance={
            "profile_version": 1,
            "overrides": [
                {"target": target, "size_percent": size_percent, "warmth_percent": 85},
            ],
        },
    )
    view = stars.StarViewport((180, 180), (330, 375), (1, 1))
    estimate = stars.estimate_stars_resources(edited, size, view, algorithm=algorithm)
    profile_visits = 0
    component = stars._component_mean

    def observed(point, x_edges, y_edges, *args):
        nonlocal profile_visits
        profile_visits += (len(x_edges) - 1) * (len(y_edges) - 1)
        return component(point, x_edges, y_edges, *args)

    monkeypatch.setattr(stars, "_component_mean", observed)
    output = np.zeros((180, 180, 3), np.uint16)
    for mask in (alpha, relocated):
        profile_visits = 0
        operand = stars.StarsOperands(edited, catalog, size, mask, lock, algorithm=algorithm)
        rendered = stars.blend_stars_into_result(output.copy(), operand, view)
        assert 0 < profile_visits <= estimate.profile_visits
        assert np.any(rendered)
        if mask is relocated:
            original = stars.StarsOperands(value, catalog, size, mask, lock, algorithm=algorithm)
            np.testing.assert_array_equal(
                stars.blend_stars_into_result(output.copy(), original, view), rendered
            )


def test_dense_field_reserves_rgb_scratch_for_a_single_warm_particle():
    size = (800, 600)
    algorithm = stars.VARIED_STARS_ALGORITHM
    value = settings(star_count=8192, authored=[])
    view = stars.StarViewport(size, (0, 0), (1, 1))
    neutral = stars.estimate_stars_resources(value, size, view, algorithm=algorithm)
    warm = dict(
        value,
        appearance={
            "profile_version": 1,
            "overrides": [
                {
                    "target": {"domain": "base", "index": 22},
                    "size_percent": 100,
                    "warmth_percent": 70,
                },
            ],
        },
    )
    tinted = stars.estimate_stars_resources(warm, size, view, algorithm=algorithm)
    assert neutral.total_visits == tinted.total_visits < stars.STARS_MAX_VISITS
    assert neutral.peak_extra_bytes < tinted.peak_extra_bytes < 512 * 2**20
    remaining = 512 * 2**20 - neutral.peak_extra_bytes
    stars.estimate_stars_resources(
        value, size, view, algorithm=algorithm, additional_native_bytes=remaining
    )
    with pytest.raises(ProjectError, match="512 MiB"):
        stars.estimate_stars_resources(
            warm, size, view, algorithm=algorithm, additional_native_bytes=remaining
        )


def test_enlarged_legacy_ray_projects_its_optical_width():
    size = (512, 512)
    catalog = stars.make_star_catalog(1, size)
    alpha = np.zeros(size[::-1], np.uint16)
    before = settings(star_count=1, amount=1)
    after = dict(
        before,
        authored=[],
        appearance={
            "profile_version": 1,
            "overrides": [
                {
                    "target": {"domain": "base", "index": 0},
                    "size_percent": 200,
                    "warmth_percent": 0,
                },
            ],
        },
    )
    operand = stars.StarsOperands(before, catalog, size, alpha, alpha.astype(bool))
    x, y, s = (float(field[0]) for field in (catalog.base.x, catalog.base.y, catalog.base.sigma))
    origin, step = (x + 11 * s, y - 0.05 * s), 0.1 * s
    viewport = stars.StarViewport((1, 1), origin, (step, step))
    assert not stars.blend_stars_into_result(
        np.zeros((1, 1, 3), np.uint16), operand, viewport
    ).any()
    edited = stars.StarsOperands(after, catalog, size, alpha, operand.protection)
    actual = stars.blend_stars_into_result(np.zeros((1, 1, 3), np.uint16), edited, viewport)
    mass = integral(origin[0], origin[0] + step, x, 6 * s, size[0]) * integral(
        origin[1], origin[1] + step, y, 0.32 * s, size[1]
    )
    expected = round(_srgb(0.1 * catalog.base.intrinsic[0] * mass / step**2) * 65535)
    assert expected > 0
    np.testing.assert_array_equal(actual[0, 0], [expected] * 3)


@pytest.mark.parametrize("seed", [17, 157, 492])
def test_default_depth_glows_have_separated_supported_centres(seed):
    from blackmask.stars_subject import foreground_star_centres

    size = (768, 512)
    alpha = flower_alpha(size)
    lock = np.zeros_like(alpha, dtype=bool)
    lock[:, :380] = True
    centres = foreground_star_centres(alpha, lock, seed)
    assert 2 <= len(centres) <= 4
    assert centres == foreground_star_centres(alpha, lock, seed)
    separation = max(2.0, min(size) / 25)
    for index, (x, y) in enumerate(centres):
        assert alpha[int(y), int(x)] >= 32768 and not lock[int(y), int(x)]
        assert all(math.dist((x, y), other) >= separation for other in centres[:index])
    assert not foreground_star_centres(alpha, np.ones_like(lock), seed)
    assert not foreground_star_centres(np.zeros_like(alpha), lock, seed)
    # A single thin row between legacy placement grid samples still has support.
    narrow = np.zeros_like(alpha)
    narrow[40, 400:534] = 42000
    lock[40, 400:501] = True
    tiny = foreground_star_centres(narrow, lock, seed)
    assert 1 <= len(tiny) <= 2
    assert all(int(y) == 40 and 501 <= int(x) < 534 for x, y in tiny)


def test_varied_depth_zero_glows_are_larger_and_visible_in_reduced_footprints():
    from blackmask.stars_subject import foreground_star_centres

    algorithm = stars.VARIED_STARS_ALGORITHM
    size = (1024, 1024)
    alpha = flower_alpha(size)
    lock = np.zeros_like(alpha, bool)
    value = settings(seed=157, star_count=128)
    catalog = stars.make_star_catalog(157, size, algorithm=algorithm)
    centres = foreground_star_centres(alpha, lock, 157)
    points = list(stars._active_points(value, catalog, front_centres=centres))
    assert [(point.x, point.y) for point in points[: len(centres)]] == list(centres)
    assert (
        points
        == list(stars._active_points(dict(value, star_count=192), catalog, front_centres=centres))[
            :128
        ]
    )
    with_depth = dict(value, star_count=8192, depth={"amount": 1.0, "placement": "both"})
    background = list(stars._active_points(with_depth, catalog))
    # Check the full set of possible profile shapes at their widest sigma.
    broadest = [
        max((point for point in background if point.ray == ray), key=lambda p: p.sigma)
        for ray in (False, True)
    ]
    clear = np.zeros_like(alpha)
    fine = stars.StarViewport((800, 1), (492, 511.975), (0.05, 0.05))

    def diameter(point):
        centred = point._replace(x=512, y=512)
        samples = stars._point_mean(centred, fine, (0, 0, 800, 1), size, clear)[0]
        return np.count_nonzero(samples >= 0.10 * samples.max()) * 0.05

    assert min(map(diameter, points[: len(centres)])) >= 1.5 * max(map(diameter, broadest))
    # At normal preview scale a bright textured subject still shows a wide core and halo.
    x, y = centres[0]
    view = stars.StarViewport((19, 19), (x - 19, y - 19), (2, 2))
    operand = stars.StarsOperands(value, catalog, size, alpha, lock, algorithm=algorithm)
    rgb = np.full((19, 19, 3), 47000, np.uint16)
    stars.blend_stars_into_result(rgb, operand, view)
    assert rgb[9, 9, 0] > 50000 and rgb[9, 13, 0] > 48000
    locked_x, locked_y = int(x) + 2, int(y)
    lock[locked_y, locked_x] = True
    locked = stars.blend_stars_into_result(np.full_like(rgb, 47000), operand, view)
    assert locked[9, 10, 0] == 47000 < rgb[9, 10, 0]
    for changed in (dict(value, star_count=0), dict(value, amount=0)):
        muted = stars.StarsOperands(changed, catalog, size, alpha, lock, algorithm=algorithm)
        assert np.all(stars.blend_stars_into_result(np.full_like(rgb, 47000), muted, view) == 47000)


@pytest.mark.parametrize(
    "view",
    [
        None,
        stars.StarViewport((43, 25), (-0.45, 0.2), (6.15, 9.98)),
    ],
)
def test_subject_stars_preserve_clear_background_with_rays_dust_and_depth(view):
    alpha = np.zeros(SIZE[::-1], np.uint16)
    style = {"star_count": 208, "depth": {"amount": 1.0, "placement": "both"}}
    np.testing.assert_array_equal(
        render(operand(alpha, **style), view),
        render(operand(alpha, algorithm=stars.STARS_ALGORITHM, **style), view),
    )
    alpha[:] = 65535
    assert (render(operand(alpha), view) == 813).all()
    # A lone opaque centre missed by the area grid still occludes the rear ray.
    alpha[:] = 0
    alpha[76, 195] = 65535
    tiny = operand(alpha, seed=150)
    assert (math.floor(tiny.catalog.base.x[0]), math.floor(tiny.catalog.base.y[0])) == (195, 76)
    assert render(tiny)[76, 195, 0] == 813


def test_subject_preflight_includes_grid_centres_and_rings(monkeypatch):
    value = operand(tip())
    viewport = value.native_viewport()
    estimate = stars.estimate_stars_resources(value.settings, SIZE, viewport, algorithm=V2)
    assert estimate.placement_visits == 128 * 128 + 1 + 8 * 32
    assert estimate.alpha_intersections > 0 and estimate.lock_pixel_visits > 0
    assert (
        stars.estimate_stars_resources(
            dict(value.settings, star_count=0), SIZE, viewport, algorithm=V2
        ).placement_visits
        == 0
    )
    monkeypatch.setattr(stars, "STARS_MAX_VISITS", estimate.placement_visits - 1)
    with pytest.raises(ProjectError, match="100 million"):
        render(value)


def test_subject_stars_mixed_review_rows_charge_each_record_version(monkeypatch):
    from blackmask import export

    alpha = tip()
    value = operand(alpha)
    record = {
        "settings": value.settings,
        "width": SIZE[0],
        "height": SIZE[1],
        "alpha_sha256": "bound",
    }
    legacy = {**record, "algorithm": stars.STARS_ALGORITHM}
    new = {**record, "algorithm": V2}
    crops = [[0, 0, *SIZE]]
    old_visits = export.preflight_stars_review_product(crops, legacy)
    new_visits = export.preflight_stars_review_product(crops, new)
    assert new_visits > old_visits + 128 * 128
    monkeypatch.setattr(export, "STARS_MAX_VISITS", new_visits)
    assert export.preflight_stars_review_product(crops, new, None) == new_visits
    with pytest.raises(ProjectError, match="Combined Stars review"):
        export.preflight_stars_review_product(crops, new, legacy)


def test_subject_stars_placement_companion_is_admitted_with_primary(monkeypatch):
    from blackmask import export
    from blackmask.presentations import Placement
    from blackmask.series_framing import preflight_series_stars, series_sampling_plan

    alpha = tip()
    value = operand(alpha)
    placement = Placement((260, 260), (2, 1), "ordinary")
    sampling = series_sampling_plan(placement.layout(alpha))
    projected = preflight_series_stars(sampling, SIZE, value.settings, algorithm=V2).estimate
    assert projected.placement_visits == 128 * 128 + 257
    native = export.preflight_native_stars(
        value.settings, SIZE, value.native_viewport(), algorithm=V2
    )
    monkeypatch.setattr(export, "STARS_MAX_VISITS", max(native, projected.total_visits))
    with pytest.raises(ProjectError, match="Combined Stars delivery"):
        export._preflight_delivery_stars(
            value.settings,
            SIZE,
            sampling,
            retained_bytes=0,
            needs_native_companion=True,
            algorithm=V2,
        )


@pytest.mark.parametrize("dimensions", [(97, 141), (332, 492)])
def test_match_series_integrates_glint_over_the_native_footprint(dimensions):
    from blackmask.series_framing import (
        SeriesSettings,
        compute_series_layout,
        render_series,
        series_sampling_plan,
    )

    alpha = tip()
    value = operand(alpha)
    rgb = np.full((*alpha.shape, 3), [17000, 31000, 54000], np.uint16)
    layout = compute_series_layout(alpha, SeriesSettings("Glints", *dimensions, 0, 0))
    sampling = series_sampling_plan(layout)
    plain = render_series(rgb, alpha, sampling)
    result = render_series(rgb, alpha, sampling, stars=value)
    domain = value.catalog.base
    cx, cy, s = domain.x[0], domain.y[0], domain.sigma[0]
    scale = layout.scale
    tx, ty = layout.translation_xy
    col, row = math.floor(cx * scale + tx), math.floor(cy * scale + ty)
    left, right = (col - tx) / scale, (col + 1 - tx) / scale
    top, bottom = (row - ty) / scale, (row + 1 - ty) / scale
    # The isolated opaque tip is retained with g=1. Integrate its halo and core
    # over the actual inverse transform, then independently screen one sample.
    emitted = (
        (0.8 + 0.2 * 3 * 0.16)
        * domain.intrinsic[0]
        * scale**2
        * sum(
            weight
            * integral(left, right, cx, sigma, SIZE[0])
            * integral(top, bottom, cy, sigma, SIZE[1])
            for weight, sigma in [(0.8, s), (0.2 / 9, 3 * s)]
        )
    )
    expected = [
        round(65535 * _srgb(incoming + (1 - incoming) * emitted))
        for incoming in map(_linear, plain[row, col] / 65535)
    ]
    assert np.any(result[row, col] != plain[row, col])
    np.testing.assert_array_equal(result[row, col], expected)
