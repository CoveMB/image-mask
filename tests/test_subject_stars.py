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
