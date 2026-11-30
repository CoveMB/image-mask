import json
import math
from copy import deepcopy

import numpy as np
import pytest
from scipy.ndimage import distance_transform_edt, gaussian_filter

from blackmask import guidance, rim_light
from blackmask.export import render_black
from blackmask.project import ProjectError


def stroke(name, *points, radius=7, feather=3):
    return {
        "id": name,
        "role": "support",
        "shape": "stroke",
        "points": [list(point) for point in points],
        "radius_px": radius,
        "feather_px": feather,
    }


def settings(width_px=4, heading=0, amount=0.8, enabled=True):
    return {
        "enabled": enabled,
        "amount": amount,
        "width_px": width_px,
        "light_direction_degrees": heading,
    }


def guide_document(regions, width, height):
    return {
        "schema_version": 2,
        "developed_id": "a" * 64,
        "width": width,
        "height": height,
        "regions": regions,
    }


def reference_weight(alpha, locked, controls, area, *, smooth_mode="nearest"):
    """Full-frame reference with native neighbor indices and no tiling or ROI arithmetic."""
    height, width = alpha.shape
    support = guidance.rasterize_regions(guide_document(area["regions"], width, height)).support16
    mask = alpha >= 32768
    if not mask.any() or mask.all():
        return np.zeros_like(alpha)
    distance = distance_transform_edt(mask) - 0.5
    t = distance / controls["width_px"]
    band = np.where((0 < t) & (t < 1), 16 * (t * (1 - t)) ** 2, 0)
    blur = gaussian_filter(
        alpha.astype(np.float64) / 65535,
        max(0.5, controls["width_px"] / 4),
        mode=smooth_mode,
        truncate=4,
    )

    def central(axis):
        indices = np.arange(blur.shape[axis])
        previous = blur.take(np.maximum(indices - 1, 0), axis=axis)
        following = blur.take(np.minimum(indices + 1, len(indices) - 1), axis=axis)
        return (following - previous) / 2

    gx, gy = central(1), central(0)
    norm = np.hypot(gx, gy)
    heading = math.radians(controls["light_direction_degrees"])
    turn = np.divide(
        -(gx * math.cos(heading) + gy * math.sin(heading)),
        norm,
        out=np.zeros_like(blur),
        where=norm > 1e-5,
    ).clip(0, 1)
    direction = turn**2 * (3 - 2 * turn)
    weight = np.rint(65535 * (support.astype(float) / 65535) * band * direction).astype(np.uint16)
    weight[locked] = 0
    return weight


def test_compact_inward_band_and_reversed_light():
    y, x = np.ogrid[:70, :76]
    radius2 = (x - 35) ** 2 + (y - 32) ** 2
    alpha = np.select(
        [radius2 <= 26.5**2, radius2 <= 27**2, radius2 <= 28**2], [65535, 32768, 32767]
    ).astype(np.uint16)
    area = {"regions": [stroke("left", (8, 9), (8, 55)), stroke("right", (62, 9), (62, 55))]}
    right, left = settings(5), settings(5, 180)
    locked = np.zeros_like(alpha, dtype=bool)
    locked[32, 61] = True

    facing_right = rim_light.make_rim_weight(alpha, locked, right, area)
    facing_left = rim_light.make_rim_weight(alpha, locked, left, area)
    np.testing.assert_array_equal(facing_right, reference_weight(alpha, locked, right, area))
    np.testing.assert_array_equal(facing_left, reference_weight(alpha, locked, left, area))
    assert facing_right[32, 62] > 0 and facing_left[32, 8] > 0
    assert alpha[32, 62] == 32768 and alpha[32, 63] == 32767
    assert not facing_right[32, 63] and not facing_right[32, 61]
    assert reference_weight(alpha, np.zeros_like(locked), right, area)[32, 61] > 0
    assert not facing_right[:, :35].any() and not facing_left[:, 36:].any()

    identical = {"regions": [*area["regions"], {**area["regions"][1], "id": "another"}]}
    np.testing.assert_array_equal(
        facing_right,
        rim_light.make_rim_weight(alpha, locked, settings(5, amount=0, enabled=False), identical),
    )
    foreground = np.broadcast_to(np.array([14900, 25000, 40000], np.uint16), (*alpha.shape, 3))
    edited = rim_light.apply_rim(foreground, alpha, locked, facing_right, right)
    assert (edited[facing_right > 0] > foreground[facing_right > 0]).any()
    for excluded in (alpha == 0, locked, facing_left > 0, (x == 35) & (alpha > 0)):
        assert excluded.any()
        np.testing.assert_array_equal(edited[excluded], foreground[excluded])


def test_cutout_hole_and_single_pixel_antenna_have_an_edge_but_opaque_crease_does_not():
    alpha = np.zeros((37, 51), np.uint16)
    alpha[8:30, 6:36] = 65535
    alpha[13:19, 20:24] = 0
    alpha[25, 36:44] = 65535
    alpha[20:26, 14] = 48000
    area = {
        "regions": [
            stroke("hole", (19, 15)),
            stroke("antenna", (43, 25)),
            stroke("crease", (14, 22), radius=4),
        ]
    }
    locked = np.zeros_like(alpha, dtype=bool)
    controls = settings()
    weight = rim_light.make_rim_weight(alpha, locked, controls, area)
    np.testing.assert_array_equal(weight, reference_weight(alpha, locked, controls, area))
    assert weight[15, 19] > 0 and weight[25, 43] > 0
    assert not weight[22, 14] and not weight[15, 21]


@pytest.mark.parametrize("opacity", [0, 32767, 32768, 65535])
def test_flat_matte_has_no_edge_even_at_the_native_frame(opacity):
    alpha = np.full((9, 15), opacity, np.uint16)
    locked = np.zeros_like(alpha, dtype=bool)
    full_brush = {"regions": [stroke("frame", (0, 0), (14, 8), radius=15)]}
    assert not rim_light.make_rim_weight(alpha, locked, settings(), full_brush).any()


@pytest.mark.parametrize("distant_exterior", [False, True])
def test_alpha_gradient_at_frame_does_not_supply_an_edt_exterior(distant_exterior):
    alpha = np.full((27, 31), 65535, np.uint16)
    alpha[:2, :] = 41000
    if distant_exterior:
        alpha[:, :2] = 0
    area = {"regions": [stroke("edge", (10, 0), (23, 0), radius=4, feather=2)]}
    locked = np.zeros_like(alpha, dtype=bool)
    assert not rim_light.make_rim_weight(alpha, locked, settings(4, 270), area).any()


def test_empty_area_has_no_rim():
    alpha = np.array([[0, 0, 0], [0, 65535, 0]], np.uint16)
    assert not rim_light.make_rim_weight(alpha, alpha == 1, settings(2), {"regions": []}).any()


@pytest.mark.parametrize("vertical", [False, True])
def test_singleton_axis_uses_central_difference_half_step_at_normal_cutoff(vertical):
    alpha = np.full((1, 9), 32768, np.uint16)
    controls = settings(1, 90 if vertical else 0)
    points = ((0, 1), (0, 7)) if vertical else ((1, 0), (7, 0))
    area = {"regions": [stroke("edge", *points, radius=1, feather=1)]}
    view = alpha.T if vertical else alpha
    locked = np.zeros_like(view, dtype=bool)
    alpha[0, 4:] = 32767
    assert not rim_light.make_rim_weight(view, locked, controls, area).any()
    alpha[0, 4:] = 32766
    weight = rim_light.make_rim_weight(view, locked, controls, area).ravel()
    np.testing.assert_array_equal(weight, [0, 0, 0, 65535, 0, 0, 0, 0, 0])


def test_tiled_weight_equals_whole_native_reference():
    y, x = np.ogrid[:360, :775]
    boundary = x * 5 // 12 + 19
    alpha = np.where(y >= boundary, np.where(y == boundary, 44000, 65535), 0).astype(np.uint16)
    diagonal = stroke("diagonal", (24, 28), (747, 337), radius=41, feather=29)
    area = {"regions": [diagonal, stroke("extra", (510, 232), (529, 239), radius=20, feather=8)]}
    locked = np.zeros_like(alpha, dtype=bool)
    locked[126, 257] = True
    controls = settings(4.5, 270)
    weight = rim_light.make_rim_weight(alpha, locked, controls, area)
    assert weight[:256, 256:512].any()  # Neither endpoint of the diagonal lies in this core.
    assert weight[:, 255].any() and weight[:, 256].any()
    np.testing.assert_array_equal(weight, reference_weight(alpha, locked, controls, area))


def test_same_stroke_segment_outside_tile_core_still_changes_inward_feather():
    alpha = np.zeros((160, 330), np.uint16)
    alpha[105:, :] = 65535
    region = stroke("bend", (100, 20), (276, 120), (276, 20), radius=20, feather=20)
    area = {"regions": [region]}
    short_area = {"regions": [{**region, "points": region["points"][:2]}]}
    locked = np.zeros_like(alpha, dtype=bool)
    controls = settings(1, 270)
    full = rim_light.make_rim_weight(alpha, locked, controls, area)
    short = rim_light.make_rim_weight(alpha, locked, controls, short_area)
    # At x=255 only the first segment intersects the core. The bend fills its feather halo.
    assert full[105, 255] == 65535 and short[105, 255] == 57226
    np.testing.assert_array_equal(full, reference_weight(alpha, locked, controls, area))


def test_true_border_uses_zero_padded_guide_feather_and_nearest_extended_normals():
    alpha = np.zeros((270, 42), np.uint16)
    alpha[:, 12:] = 65535
    alpha[0, 12:] = 35000
    alpha[1, 12:] = 55000
    area = {"regions": [stroke("border", (12, 0), (12, 65), radius=26, feather=20)]}
    controls = settings(4, 180)
    locked = np.zeros_like(alpha, dtype=bool)
    support = guidance.rasterize_regions(guide_document(area["regions"], 42, 270)).support16
    assert support[0, 13] == round(65535 / 20)
    weight = rim_light.make_rim_weight(alpha, locked, controls, area)
    expected = reference_weight(alpha, locked, controls, area)
    reflected = reference_weight(alpha, locked, controls, area, smooth_mode="reflect")
    assert weight[0, 13] > 0 and expected[0, 13] != reflected[0, 13]
    np.testing.assert_array_equal(weight, expected)


def test_rim_canonical_area_round_trip_through_validate_guides():
    original = {"regions": [stroke("edge", (0, 0), (50, 30), radius=4, feather=1)]}
    clean, area = rim_light.validate_rim(settings(4, -0.0, -0.0, False), original, (51, 31))
    assert type(clean["enabled"]) is bool
    for key in ("width_px", "light_direction_degrees", "amount"):
        assert type(clean[key]) is float
        assert math.copysign(1, clean[key]) == 1
    reopened = json.loads(json.dumps(area))
    assert reopened == original
    guide = guide_document(reopened["regions"], 51, 31)
    assert guidance.validate_guides(guide, "a" * 64, 51, 31) == guide
    saved = reopened["regions"][0]
    assert type(saved["radius_px"]) is type(saved["feather_px"]) is int
    assert all(type(value) is int for point in saved["points"] for value in point)
    area["regions"][0]["points"][0][0] = 1
    assert original["regions"][0]["points"][0][0] == 0


@pytest.mark.parametrize("slot", ["x", "y", "radius_px", "feather_px"])
@pytest.mark.parametrize("value", [1.0, True])
def test_rim_rejects_noninteger_guide_geometry_even_when_off(slot, value):
    area = {"regions": [stroke("edge", (1, 1))]}
    region = area["regions"][0]
    if slot in ("x", "y"):
        region["points"][0]["xy".index(slot)] = value
    else:
        region[slot] = value
    with pytest.raises(ProjectError):
        rim_light.validate_rim(settings(4, enabled=False), area, (51, 31))


@pytest.mark.parametrize(
    "change",
    [
        {"enabled": 0},
        {"width_px": True},
        {"width_px": 4.5},
        {"amount": float("nan")},
        {"amount": 10**500},
        {"light_direction_degrees": float("inf")},
        {"light_direction_degrees": 360},
        {"extra": 0},
    ],
)
def test_rim_settings_are_closed_and_validated_even_when_off(change):
    with pytest.raises(ProjectError):
        rim_light.validate_rim_settings({**settings(4, enabled=False), **change}, (20, 4))


@pytest.mark.parametrize("size,width", [((2000, 1), 1), ((1280, 1600), 2), ((8000, 8000), 12)])
def test_default_width_uses_native_minimum_and_ties_to_even(size, width):
    assert rim_light.default_rim_settings(size) == settings(width, 315, 0.35, False)


def test_rim_limits_individual_strokes_and_total_points():
    one = stroke("edge", (2, 2), radius=4, feather=2)
    maximum = {"regions": [{**one, "points": [[2, 2]] * 1024}]}
    estimate = rim_light.estimate_rim_work(settings(), maximum, (40, 30))
    assert estimate.total_visits > 1023 * 7 * 7
    invalid = (
        maximum["regions"] + [stroke("extra", (2, 2))],
        [{**one, "id": str(i)} for i in range(9)],
        [one, deepcopy(one)],
        [{**one, "radius_px": 129}],
        [{**one, "feather_px": 0}],
        [{**one, "feather_px": 5}],
        [{**one, "role": "lock"}],
        [{**one, "points": []}],
        [{**one, "shape": "rectangle"}],
        [{**one, "extra": 1}],
    )
    for regions in invalid:
        with pytest.raises(ProjectError):
            rim_light.validate_rim(settings(), {"regions": regions}, (300, 300))


def test_rgb_gain_preserves_chromatic_ratios_and_endpoints():
    midtone = [12100, 31400, 41800]
    foreground = np.array(
        [[midtone, midtone, midtone, midtone, midtone, [0, 0, 0], [10, 65535, 30000]]], np.uint16
    )
    alpha = np.array([[65535, 33000, 33000, 0, 65535, 65535, 65535]], np.uint16)
    weight = np.array([[24000, 24000, 24000, 24000, 0, 65535, 65535]], np.uint16)
    lock = np.array([[False, False, True, False, False, False, False]])
    controls = settings(4)
    result = rim_light.apply_rim(foreground, alpha, lock, weight, controls)

    def decode(sample):
        normalized = int(sample) / 65535
        return (
            normalized / 12.92 if normalized <= 0.04045 else ((normalized + 0.055) / 1.055) ** 2.4
        )

    def encode(value):
        encoded = 12.92 * value if value <= 0.0031308 else 1.055 * value ** (1 / 2.4) - 0.055
        return round(65535 * encoded)

    linear = [decode(v) for v in midtone]
    gain = 1 + 0.8 * (24000 / 65535) * (1 - max(linear))
    expected = [encode(sample * gain) for sample in linear]
    np.testing.assert_array_equal(result[0, 0], expected)
    np.testing.assert_array_equal(result[0, 1], expected)
    np.testing.assert_array_equal(result[0, 2:], foreground[0, 2:])
    np.testing.assert_allclose(
        [decode(v) for v in result[0, 0]] / np.array(linear), gain, atol=5e-5
    )
    np.testing.assert_array_equal(
        render_black(result, alpha)[0, 1], [round(v * 33000 / 65535) for v in expected]
    )
    for inactive in (settings(4, amount=0), settings(4, enabled=False)):
        np.testing.assert_array_equal(
            rim_light.apply_rim(foreground, alpha, lock, weight, inactive), foreground
        )


def test_preflight_precedes_weight_rgb_and_edt_allocations(monkeypatch):
    size = (11000, 10000)
    shape = size[::-1]
    diagonal = {"regions": [stroke("diagonal", (0, 0), (size[0] - 1, size[1] - 1))]}
    alpha = np.broadcast_to(np.uint16(50000), shape)
    lock = np.broadcast_to(False, shape)
    settings_full = settings()

    def unexpected_allocation(*args, **kwargs):
        pytest.fail("Oversized work attempted a feature-sized allocation or EDT")

    class CopyWitness(np.ndarray):
        copy = unexpected_allocation

    foreground = np.broadcast_to(np.uint16(39000), (*shape, 3)).view(CopyWitness)
    with monkeypatch.context() as patch:
        patch.setattr(rim_light.np, "zeros", unexpected_allocation)
        patch.setattr(rim_light, "distance_transform_edt", unexpected_allocation)
        with pytest.raises(ProjectError, match="work visits"):
            rim_light.make_rim_weight(alpha, lock, settings_full, diagonal)
        oversized = (17000, 17000)
        with pytest.raises(ProjectError, match="512 MiB"):
            rim_light.make_rim_weight(
                np.broadcast_to(np.uint16(50000), oversized),
                np.broadcast_to(False, oversized),
                settings_full,
                {"regions": []},
            )
        with pytest.raises(ProjectError, match="512 MiB"):
            rim_light.apply_rim(foreground, alpha, lock, alpha, settings_full)


def test_rim_estimate_accounts_for_halos_feathering_and_retained_memory():
    size = (520, 40)
    area = {"regions": [stroke("seam", (254, 20), (260, 20), radius=12, feather=11)]}
    retained, additional = 700 * 2**20, 314159
    estimate = rim_light.estimate_rim_work(
        settings(), area, size, retained_bytes=retained, additional_native_bytes=additional
    )
    assert estimate.retained_bytes == retained
    assert estimate.weight_bytes == 2 * 520 * 40
    assert estimate.peak_extra_bytes > estimate.weight_bytes + additional
    assert estimate.peak_total_bytes == retained + estimate.peak_extra_bytes
    assert 2 * 256 * 40 < estimate.geometry_visits < 100_000_000
    assert estimate.support_visits > 2 * 256 * 40
    assert estimate.segment_visits >= 25 * 31
    unfeathered = {"regions": [{**area["regions"][0], "feather_px": 1}]}
    assert (
        rim_light.estimate_rim_work(settings(), unfeathered, size).support_visits
        < estimate.support_visits
    )
    with pytest.raises(ProjectError, match="512 MiB"):
        rim_light.estimate_rim_work(settings(), area, size, additional_native_bytes=512 * 2**20)


@pytest.mark.parametrize("cancel_after_tiles", [0, 1, 3])
def test_cancel_checks_before_weight_work_between_tiles_and_before_return(
    monkeypatch, cancel_after_tiles
):
    alpha = np.zeros((128, 540), np.uint16)
    alpha[61:, :] = 65535
    lock = np.zeros_like(alpha, dtype=bool)
    area = {"regions": [stroke("seam", (20, 61), (520, 61))]}
    calls = []

    def native_edt(mask):
        calls.append(mask.shape)
        return distance_transform_edt(mask)

    monkeypatch.setattr(rim_light, "distance_transform_edt", native_edt)
    with pytest.raises(ProjectError, match="cancelled"):
        rim_light.make_rim_weight(
            alpha, lock, settings(4, 270), area, cancel=lambda: len(calls) >= cancel_after_tiles
        )
    assert len(calls) == cancel_after_tiles
    assert all(height == 128 and width <= 276 for height, width in calls)
    if calls:
        assert calls[0][1] > 256
