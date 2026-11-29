import math

import numpy as np
import pytest

from blackmask import stars_relief
from blackmask.project import ProjectError
from blackmask.stars import (
    StarsOperands,
    StarViewport,
    default_stars_settings,
    estimate_stars_resources,
    make_star_catalog,
    star_lock_footprints,
    validate_stars_settings,
)
from blackmask.stars_relief import (
    apply_native_relief,
    apply_projected_relief,
    project_relief_weights,
)


def _oval(center, radii=(2.0, 2.0), *, rotation=0.0, softness=1.0):
    return {
        "type": "oval",
        "center_xy": list(center),
        "radii_xy": list(radii),
        "rotation_degrees": rotation,
        "softness": softness,
    }


def _operands(
    size_wh,
    *,
    lift=None,
    shade=None,
    alpha=None,
    protection=None,
    count=0,
    amount=0.0,
    enabled=True,
):
    settings = default_stars_settings()
    settings.update(enabled=enabled, star_count=count, amount=amount)
    settings["relief"].update(
        enabled=True, lift_ev=0.5, shade_ev=0.5, lift_oval=lift, shade_oval=shade
    )
    settings = validate_stars_settings(settings, size_wh)
    if alpha is None:
        alpha = np.full(size_wh[::-1], 65535, np.uint16)
    if protection is None:
        protection = np.zeros(size_wh[::-1], np.bool_)
    return StarsOperands(
        settings, make_star_catalog(settings["seed"], size_wh), size_wh, alpha, protection
    )


def _linear(encoded):
    if encoded <= 0.04045:
        return encoded / 12.92
    return ((encoded + 0.055) / 1.055) ** 2.4


def _srgb(linear):
    if linear <= 0.0031308:
        return linear * 12.92
    return 1.055 * linear ** (1 / 2.4) - 0.055


def _expected_rgb16(rgb16, ev):
    linear = [_linear(channel / 65535) for channel in rgb16]
    multiplier = 2.0**ev
    if ev > 0:
        multiplier = 1 + (multiplier - 1) * (1 - max(linear))
    return [round(_srgb(channel * multiplier) * 65535) for channel in linear]


def test_oval_coordinate_registration_and_softness():
    operands = _operands((7, 7), lift=_oval((3, 3), (2, 1), rotation=90))
    lift, shade = project_relief_weights(operands, operands.native_viewport(), (0, 0, 7, 7))
    assert lift.dtype == shade.dtype == np.float64
    assert lift[3, 3] == 1.0
    assert lift[4, 3] == 0.5  # r=0.5, z=0.5.
    assert lift[3, 4] == lift[5, 3] == 0.0
    assert np.count_nonzero(lift) == 3
    assert not shade.any()


def test_lift_shade_cancel_before_conversion():
    oval = _oval((2, 2), (2.5, 2.5))
    operands = _operands((5, 5), lift=oval, shade=oval)
    foreground = np.full((5, 5, 3), [2, 2821, 48901], np.uint16)
    assert apply_native_relief(foreground, operands) is foreground

    operands = _operands((5, 5), lift=oval, shade=_oval((2, 2), (2, 2)))
    adjusted = apply_native_relief(foreground, operands)
    # At (2,3) the Lift z is 0.6 and the Shade z is 0.5, with equal EV.
    net = (0.648 - 0.5) / 2
    np.testing.assert_array_equal(adjusted[3, 2], _expected_rgb16(foreground[3, 2], net))
    np.testing.assert_array_equal(adjusted[2, 2], foreground[2, 2])


@pytest.mark.parametrize(
    "lift_radii,lift_angle,shade_radii,shade_angle",
    [
        ((2, 2), 0.0, (2, 2), 40.0),
        ((3, 2), 0.0, (3, 2), 180.0),
        ((3, 2), 40.0, (2, 3), 130.0),
    ],
)
def test_equivalent_ovals_cancel_at_native_and_identity(
    lift_radii, lift_angle, shade_radii, shade_angle
):
    shape = (9, 9)
    lift_oval = _oval((4, 4), lift_radii, rotation=lift_angle, softness=0.8)
    shade_oval = _oval((4, 4), shade_radii, rotation=shade_angle, softness=0.8)
    operands = _operands((9, 9), lift=lift_oval, shade=shade_oval)
    foreground = np.full((*shape, 3), [2, 2821, 48901], np.uint16)
    adjusted = apply_native_relief(foreground, operands)
    weights = project_relief_weights(operands, operands.native_viewport(), (0, 0, 9, 9))
    straight = np.full((*shape, 3), 0.42000000000000004)
    relieved = apply_projected_relief(
        straight, weights, operands.alpha16, operands.protection, operands.settings
    )
    np.testing.assert_array_equal(weights[0], weights[1])
    assert adjusted is foreground
    assert relieved is straight
    assert operands.settings["relief"]["lift_oval"] == lift_oval
    assert operands.settings["relief"]["shade_oval"] == shade_oval


@pytest.mark.parametrize("role,ev", [("lift", 0.5), ("shade", -0.5)])
def test_gain_retains_chromaticity_and_headroom(role, ev):
    foreground = np.array([[[1000, 21000, 58000], [0, 0, 0], [65535, 2000, 42001]]], np.uint16)
    alpha = np.array([[17001, 65535, 65535]], np.uint16)
    operands = _operands((3, 1), alpha=alpha, **{role: _oval((1, 0), (3, 1), softness=0.05)})
    native = apply_native_relief(foreground, operands)
    assert not np.shares_memory(native, foreground)
    for column in range(3):
        np.testing.assert_array_equal(native[0, column], _expected_rgb16(foreground[0, column], ev))
    assert not np.array_equal(native[0, 0], foreground[0, 0])

    normalized = foreground.astype(np.float64) / 65535
    weights = tuple(np.full((1, 3), value, np.float64) for value in (ev > 0, ev < 0))
    blocked = np.zeros((1, 3), np.bool_)
    floating = apply_projected_relief(normalized, weights, alpha, blocked, operands.settings)
    full_alpha = apply_projected_relief(
        normalized, weights, np.full_like(alpha, 65535), blocked, operands.settings
    )
    np.testing.assert_array_equal(floating, full_alpha)
    ratios = np.array([_linear(channel) for channel in floating[0, 0]]) / np.array(
        [_linear(channel) for channel in normalized[0, 0]]
    )
    np.testing.assert_allclose(ratios, ratios[0], rtol=0, atol=2e-15)
    assert 0.0 <= floating.min() <= floating.max() <= 1.0


def test_relief_only_ignores_particle_count():
    oval = _oval((2, 2))
    foreground = np.full((5, 5, 3), [10000, 23000, 30000], np.uint16)
    relief_only = apply_native_relief(foreground, _operands((5, 5), lift=oval))
    assert not np.array_equal(relief_only, foreground)
    for count, amount in ((0, 0.7), (7, 0.0), (7, 0.7)):
        both = _operands((5, 5), lift=oval, count=count, amount=amount)
        np.testing.assert_array_equal(apply_native_relief(foreground, both), relief_only)


def test_relief_bypasses_zero_alpha_locks_and_empty_ovals():
    foreground = np.full((4, 4, 3), [1, 20011, 40008], np.uint16)
    alpha = np.full((4, 4), 12001, np.uint16)
    alpha[1, 1] = 0
    locks = np.zeros((4, 4), np.uint8)
    locks[1, 2] = 1
    oval = _oval((2, 2), (3, 3), softness=0.05)
    operands = _operands((4, 4), lift=oval, alpha=alpha, protection=locks)
    adjusted = apply_native_relief(foreground, operands)
    np.testing.assert_array_equal(adjusted[1, 1:3], foreground[1, 1:3])
    np.testing.assert_array_equal(adjusted[2, 2], _expected_rgb16(foreground[2, 2], 0.5))
    off = _operands((4, 4), lift=oval, enabled=False)
    assert apply_native_relief(foreground, off) is foreground
    # The lower-right edge is an allowed centre, outside all native sample centres.
    exterior = _operands((4, 4), lift=_oval((4, 4), (0.5, 0.5)))
    assert apply_native_relief(foreground, exterior) is foreground


def test_projected_relief_averages_native_weights():
    operands = _operands((3, 3), lift=_oval((0, 0)), shade=_oval((2, 1), (0.5, 0.5)))
    viewport = StarViewport((3, 2), (-0.5, -0.5), (2.0, 1.0))
    lift, shade = project_relief_weights(operands, viewport, (0, 0, 3, 2))
    diagonal_z = 1 - math.sqrt(2) / 2
    diagonal_weight = diagonal_z**2 * (3 - 2 * diagonal_z)
    np.testing.assert_allclose(
        lift,
        [[0.3125, 0.0625, 0.0], [0.4375 + diagonal_weight / 8, (0.5 + diagonal_weight) / 8, 0.0]],
        rtol=0,
        atol=1e-15,
    )
    np.testing.assert_array_equal(shade, [[0.0, 0.0, 0.0], [0.0, 0.25, 0.0]])

    # Both magnified footprints lie in the same native sample cell.
    zoom = StarViewport((2, 1), (0.125, 0.25), (0.25, 0.5))
    lift, _ = project_relief_weights(operands, zoom, (0, 0, 2, 1))
    np.testing.assert_array_equal(lift, [[1.0, 1.0]])


def test_projected_relief_cancels_equal_weights_across_different_oval_bounds():
    operands = _operands(
        (2000, 20),
        lift=_oval((900, 6), (1020, 40), softness=0.05),
        shade=_oval((900, 6), (805, 40), softness=0.05),
    )
    viewport = StarViewport((4, 1), (0.345, 0.134), (402.3, 1.41))
    weights = project_relief_weights(operands, viewport, (0, 0, 4, 1))
    straight = np.full((1, 4, 3), 0.42000000000000004)
    relieved = apply_projected_relief(
        straight, weights, np.ones((1, 4)), np.zeros((1, 4), np.bool_), operands.settings
    )
    assert weights[0][0, 1] == pytest.approx(1)
    np.testing.assert_array_equal(relieved[0, 1].view(np.uint64), straight[0, 1].view(np.uint64))
    assert weights[0][0, 1] == weights[1][0, 1]
    assert relieved[0, 0, 0] > straight[0, 0, 0]

    # The same footprint must average identically in a tile starting at that pixel.
    single = project_relief_weights(operands, viewport, (1, 0, 2, 1))
    for whole, local in zip(weights, single, strict=True):
        np.testing.assert_array_equal(whole[:, 1:2], local)

    unequal_strengths = dict(
        operands.settings, relief=dict(operands.settings["relief"], shade_ev=0.5 - 1e-14)
    )
    subtly_lifted = apply_projected_relief(
        straight, weights, np.ones((1, 4)), np.zeros((1, 4), np.bool_), unequal_strengths
    )
    assert subtly_lifted[0, 1, 0] > straight[0, 1, 0]


def test_projected_relief_preserves_bypass_float_values():
    operands = _operands((12, 1), lift=_oval((4, 0)), shade=_oval((0, 0)))
    viewport = StarViewport((6, 1), (0.0, 0.0), (2.0, 1.0))
    locks = np.zeros((1, 12), np.bool_)
    locks[0, [4, 10]] = True
    filters = (
        np.array([0, 2, 4, 10, 8, 10]),
        np.array([0]),
        np.array([2, 4, 6, 11, 10, 12]),
        np.array([1]),
    )
    blocked = star_lock_footprints((12, 1), viewport, subject_filter_bounds=filters).blocked(
        locks, (0, 0, 6, 1)
    )
    np.testing.assert_array_equal(blocked, [[False, False, True, True, False, True]])
    straight = np.tile([np.nextafter(0.125, 1), -0.0, np.nextafter(0.75, 0)], (1, 6, 1))
    alpha = np.array([[0.3, 0.0, 0.6, 0.5, 0.9, 0.9]])
    weights = (np.ones((1, 6)), np.array([[1.0, 0.0, 0.0, 0.0, 0.0, 0.0]]))
    relieved = apply_projected_relief(straight, weights, alpha, blocked, operands.settings)
    bypass = [0, 1, 2, 3, 5]
    np.testing.assert_array_equal(
        relieved.view(np.uint64)[:, bypass], straight.view(np.uint64)[:, bypass]
    )
    assert relieved[0, 4, 0] > straight[0, 4, 0]
    assert relieved[0, 4, 0] * 65535 != round(relieved[0, 4, 0] * 65535)
    assert (
        apply_projected_relief(
            straight, (weights[0], weights[0]), alpha, blocked, operands.settings
        )
        is straight
    )


def test_relief_tiles_and_crops_match_native():
    size = (13, 9)
    lift = _oval((2.0, 5.0), (5.0, 3.5), rotation=37.0, softness=0.7)
    shade = _oval((8.0, 3.0), (5.2, 2.3), rotation=325.0, softness=0.55)
    alpha = np.full(size[::-1], 27001, np.uint16)
    alpha[4, 4] = 0
    locks = np.zeros(size[::-1], np.bool_)
    locks[5, 5] = True
    operands = _operands(size, lift=lift, shade=shade, alpha=alpha, protection=locks)
    foreground = np.full((*size[::-1], 3), [9500, 45000, 59777], np.uint16)

    def reference_weight(oval, x, y):
        cx, cy = oval["center_xy"]
        radius_x, radius_y = oval["radii_xy"]
        angle = math.radians(oval["rotation_degrees"])
        u = (x - cx) * math.cos(angle) + (y - cy) * math.sin(angle)
        v = (y - cy) * math.cos(angle) - (x - cx) * math.sin(angle)
        z = min(
            1.0,
            max(0.0, (1 - math.sqrt((u / radius_x) ** 2 + (v / radius_y) ** 2)) / oval["softness"]),
        )
        return z**2 * (3 - 2 * z)

    expected = foreground.copy()
    for y, x in np.ndindex(size[::-1]):
        ev = (reference_weight(lift, x, y) - reference_weight(shade, x, y)) / 2
        if ev and alpha[y, x] and not locks[y, x]:
            expected[y, x] = _expected_rgb16(foreground[y, x], ev)
    np.testing.assert_array_equal(apply_native_relief(foreground, operands), expected)

    crop = operands.crop(3, 2, 10, 8)
    native_crop = foreground[2:8, 3:10]
    np.testing.assert_array_equal(apply_native_relief(native_crop, crop), expected[2:8, 3:10])
    for box in ((0, 0, 3, 4), (3, 2, 7, 6)):
        x0, y0, x1, y1 = box
        tiles = project_relief_weights(crop, crop.native_viewport(), box)
        for actual, oval in zip(tiles, (lift, shade), strict=True):
            expected_tile = [
                [reference_weight(oval, x + 3, y + 2) for x in range(x0, x1)] for y in range(y0, y1)
            ]
            np.testing.assert_allclose(actual, expected_tile, rtol=0, atol=1e-15)


def test_relief_work_preflight_includes_all_intersections(monkeypatch):
    operands = _operands(
        (521, 38), lift=_oval((259, 19), (420, 75)), shade=_oval((271, 17), (260, 20))
    )
    viewport = StarViewport((4, 3), (-3.75, -1.25), (133.6, 13.5))
    estimate = estimate_stars_resources(
        operands.settings, operands.native_size_wh, viewport, additional_native_bytes=1234
    )
    recorded = []
    real_weights = stars_relief._oval_weights

    def observe(oval, columns, rows):
        weights = real_weights(oval, columns, rows)
        recorded.append(weights.shape)
        return weights

    monkeypatch.setattr(stars_relief, "_oval_weights", observe)
    lift, shade = stars_relief.project_relief_weights(operands, viewport, (0, 0, 4, 3))
    assert np.any(lift) and np.any(shade)
    assert len(recorded) >= 3  # One axis crosses the kernel's 512-entry block boundary.
    visits = sum(height * width for height, width in recorded)
    assert visits > 2 * math.prod(viewport.output_size_wh)
    assert visits <= estimate.relief_cell_visits
    assert max(max(shape) for shape in recorded) <= 512
    assert estimate.peak_extra_bytes >= 1234 + max(math.prod(shape) for shape in recorded) * 8
    assert estimate.projection_scratch_bytes <= 16 * 1024**2

    too_large = StarViewport((513, 1), (0.0, 0.0), (1.0, 1.0))
    with pytest.raises(ProjectError):
        stars_relief.project_relief_weights(operands, too_large, (0, 0, 513, 1))


def test_projected_relief_rejects_malformed_tile_bounds():
    operands = _operands((3, 3), lift=_oval((1, 1)))
    with pytest.raises(ProjectError):
        project_relief_weights(operands, operands.native_viewport(), (0, 0, 3))
