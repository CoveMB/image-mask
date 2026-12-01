import io

import numpy as np
import pytest
from PIL import Image

from blackmask.film_grain import apply_film_grain, default_film_grain_settings, sample_film_grain
from blackmask.result_finish import (
    FinishEffectOperands,
    FinishGeometry,
    SurfaceOperands,
    _brightness,
    apply_result_finish,
    finish_affected_area,
    finish_weight,
    native_finish_geometry,
    prepare_finish_authored_clear,
    project_finish_clear,
)
from blackmask.surface_material import decode_surface_material
from blackmask.surface_texture import apply_surface_texture, default_surface_texture_settings
from blackmask.tonal_blending import tonal_weight


@pytest.mark.parametrize("target", ["subject", "background", "entire"])
def test_finish_weight_respects_exact_partial_coverage_and_clearance(target):
    coverage16 = np.array([0, 16384, 32768, 65535], dtype=np.uint16)
    coverage = coverage16.astype(np.float64) / 65535
    clear = np.array([0.0, 0.25, 1.0, 0.0])
    tonal = np.array([1.0, 0.5, 1.0, 0.0])
    expected_targets = {
        "subject": np.array([0, 16384 / 65535, 32768 / 65535, 1]),
        "background": np.array([1, 1 - 16384 / 65535, 1 - 32768 / 65535, 0]),
        "entire": np.ones(4),
    }
    got = finish_weight(coverage, clear, tonal, target=target, amount=0.5)
    expected = expected_targets[target] * np.array([0.5, 0.1875, 0.0, 0.0])
    np.testing.assert_array_equal(got, expected)
    np.testing.assert_array_equal(finish_weight(coverage, clear, tonal, target=target, amount=0), 0)


def test_finish_weight_preserves_between_uint16_compositor_levels():
    coverage = np.array([0.49 / 65535, 16384.25 / 65535], dtype=np.float32)
    got = finish_weight(coverage, np.zeros(2), np.ones(2), target="subject", amount=1)
    np.testing.assert_array_equal(got, coverage.astype(np.float64))
    assert got[0] > 0
    assert got[1] != 16384 / 65535


@pytest.mark.parametrize(
    ("coverage", "clear", "tonal", "target", "amount"),
    [
        (np.zeros(2, np.uint16), np.zeros(2), np.ones(2), "entire", 0),
        (np.zeros(2), np.zeros((2, 1)), np.ones(2), "entire", 0),
        (np.array([0, np.nan]), np.zeros(2), np.ones(2), "entire", 0),
        (np.zeros(2), np.array([0, -0.1]), np.ones(2), "entire", 0),
        (np.zeros(2), np.zeros(2), np.array([0, 1.1]), "entire", 0),
        (np.zeros(2), np.zeros(2), np.ones(2), "invalid", 0),
        (np.zeros(2), np.zeros(2), np.ones(2), "entire", True),
    ],
)
def test_finish_weight_rejects_invalid_operands_even_at_zero_amount(
    coverage, clear, tonal, target, amount
):
    with pytest.raises(ValueError):
        finish_weight(coverage, clear, tonal, target=target, amount=amount)


def test_brightness_returns_exact_black_and_white_for_hard_tonal_gates():
    rgb = np.array([[[0, 0, 0], [65535, 0, 0], [65535, 65535, 65535]]], dtype=np.uint16)
    brightness = _brightness(rgb)
    red_perceptual_brightness = 1.055 * 0.2126 ** (1 / 2.4) - 0.055
    np.testing.assert_array_equal(brightness[0, [0, 2]], [0, 1])
    assert brightness[0, 1] == pytest.approx(red_perceptual_brightness)
    white_only = {"shadows": [1.0, 1.0], "highlights": [1.0, 1.0]}
    np.testing.assert_array_equal(tonal_weight(brightness, white_only), [[0, 0, 1]])


def test_native_finish_geometry_keeps_absolute_coordinates_and_empty_exterior_bounds():
    geometry = native_finish_geometry((4, 3), (-2, 1, 2, 4))
    np.testing.assert_array_equal(geometry.x_centres, [-1.5, -0.5, 0.5, 1.5])
    np.testing.assert_array_equal(geometry.y_centres, [1.5, 2.5, 3.5])
    assert geometry.footprint_xy == (1.0, 1.0)
    np.testing.assert_array_equal(geometry.hard_bounds_xy[0], [[0, 0, 0, 1], [0, 0, 1, 2]])
    np.testing.assert_array_equal(geometry.hard_bounds_xy[1], [[1, 2, 3], [2, 3, 3]])


def test_finish_geometry_keeps_field_centres_separate_and_immutable():
    field = np.array([-0.125, 1.75])
    bounds = (np.array([0, 0]), np.array([2, 4]))
    geometry = FinishGeometry((4, 4), field, field, (0.25, 0.5), (bounds, bounds))
    field[0] = 70
    bounds[1][0] = 4
    np.testing.assert_array_equal(geometry.x_centres, [-0.125, 1.75])
    np.testing.assert_array_equal(geometry.hard_bounds_xy[0][1], [2, 4])
    assert geometry.footprint_xy == (0.25, 0.5)
    with pytest.raises(ValueError):
        geometry.x_centres[0] = 0
    with pytest.raises(ValueError):
        geometry.hard_bounds_xy[1][0][0] = 1


@pytest.mark.parametrize(
    ("centres", "footprint", "bounds"),
    [
        (np.array([0.5, np.inf]), (1, 1), ([0, 1], [1, 2])),
        (np.array([0.5, 1.5]), (0, 1), ([0, 1], [1, 2])),
        (np.array([0.5, 1.5]), (1, 1), ([0, 1], [1, 5])),
        (np.array([0.5, 1.5]), (1, 1), ([0, 1], [2, 1])),
        (np.array([0.5, 1.5]), (1, 1), ([0, 2], [1, 1])),
    ],
)
def test_finish_geometry_rejects_invalid_fields_or_bounds(centres, footprint, bounds):
    support = tuple(np.array(axis) for axis in bounds)
    with pytest.raises(ValueError):
        FinishGeometry((4, 4), centres, centres, footprint, (support, support))


def test_projected_clear_has_zero_exterior_and_uses_actual_hard_support_bounds():
    clear = np.zeros((3, 9), dtype=np.uint16)
    clear[1, 0], clear[1, 8] = 32768, 65535
    protection = np.zeros(clear.shape, dtype=bool)
    protection[1, 3] = True
    geometry = FinishGeometry(
        (9, 3),
        np.array([-1.5, -0.25, 1.5, 8.75, 9.5]),
        np.array([1.5]),
        (2, 1.5),
        (
            (np.array([0, 0, 0, 6, 9]), np.array([0, 1, 4, 9, 9])),
            (np.array([1]), np.array([2])),
        ),
    )
    result = project_finish_clear(clear, protection, geometry)
    np.testing.assert_array_equal(result, [[0, 0.25 * 32768 / 65535, 1.0, 0.75, 0]])


def test_authored_clear_reuses_native_feather_and_ignores_hard_locks():
    area = {
        "regions": [
            {
                "id": "clear",
                "role": "support",
                "shape": "rectangle",
                "xyxy": [1, 1, 8, 8],
                "feather_px": 3,
            }
        ],
        "protection": [],
    }
    clear = prepare_finish_authored_clear(area, "synthetic", (12, 10))
    assert clear.dtype == np.uint16
    np.testing.assert_array_equal(clear[3, [0, 1, 2, 3, 7, 8]], [0, 21845, 43690, 65535, 21845, 0])
    assert clear[0, 10] == 0


def _grain(clear16, **changes):
    settings = (
        default_film_grain_settings()
        | {"enabled": True, "amount": 1, "size_px": 1, "roughness": 0}
        | changes
    )
    return FinishEffectOperands(settings, clear16, {"regions": [], "protection": []}, "synthetic")


def test_projected_grain_preserves_partial_coverage_under_hard_protection_alone():
    rgb = np.full((1, 2, 3), (35000, 20000, 10000), dtype=np.uint16)
    coverage = np.array([[32768, 16384]], dtype=np.uint16)
    shape = (3, 6)
    grain = _grain(np.zeros(shape, dtype=np.uint16), size_px=4, target="subject")
    geometry = FinishGeometry(
        (6, 3),
        np.array([1.0, 4.0]),
        np.array([1.0]),
        (2.0, 2.0),
        ((np.array([0, 3]), np.array([3, 6])), (np.array([0]), np.array([3]))),
    )
    protection = np.zeros(shape, dtype=bool)
    unlocked = apply_result_finish(rgb, coverage, geometry, protection=protection, grain=grain)
    assert np.all(np.any(unlocked != rgb, axis=2))
    protection[1, 0] = True
    locked = apply_result_finish(rgb, coverage, geometry, protection=protection, grain=grain)
    np.testing.assert_array_equal(locked[0, 0], rgb[0, 0])
    np.testing.assert_array_equal(locked[0, 1], unlocked[0, 1])


def test_finish_does_not_mutate_aliased_black_or_partial_protected_samples():
    rgb = np.full((1, 4, 3), (35000, 20000, 10000), dtype=np.uint16)
    original = rgb.copy()
    coverage = np.array([[0, 16384, 32768, 65535]], dtype=np.uint16)
    clear = np.array([[0, 12345, 65535, 0]], dtype=np.uint16)
    protection = np.array([[False, False, True, False]])
    geometry = native_finish_geometry((4, 1))
    grain = _grain(clear, target="subject")
    got = apply_result_finish(rgb, coverage, geometry, protection=protection, grain=grain)
    np.testing.assert_array_equal(rgb, original)
    np.testing.assert_array_equal(coverage, [[0, 16384, 32768, 65535]])
    np.testing.assert_array_equal(clear, [[0, 12345, 65535, 0]])
    np.testing.assert_array_equal(got[:, [0, 2]], original[:, [0, 2]])
    assert np.all(got[:, [1, 3]] != original[:, [1, 3]])
    assert not np.shares_memory(got, rgb)
    assert (
        apply_result_finish(
            rgb, coverage, geometry, protection=protection, grain=grain, grain_off=True
        )
        is rgb
    )
    assert (
        apply_result_finish(
            rgb, coverage, geometry, protection=protection, grain=_grain(clear, amount=0)
        )
        is rgb
    )
    assert (
        apply_result_finish(
            rgb, coverage, geometry, protection=protection, grain=_grain(clear, enabled=False)
        )
        is rgb
    )


def test_finish_retains_compositor_precision_at_a_quantization_boundary():
    rgb = np.full((1, 1, 3), 10000, dtype=np.uint16)
    source_alpha16 = np.array([[1234]], dtype=np.uint16)
    compositor_alpha = np.array([[(1234 + 0.25) / 65535]], dtype=np.float32)
    native = native_finish_geometry((1, 1))
    protection = np.zeros((1, 1), bool)
    grain = _grain(np.zeros((1, 1), np.uint16), target="subject")
    copied = apply_result_finish(rgb, source_alpha16, native, protection=protection, grain=grain)
    resampled = apply_result_finish(
        rgb, compositor_alpha, native, protection=protection, grain=grain
    )
    np.testing.assert_array_equal(copied, 10003)
    np.testing.assert_array_equal(resampled, 10004)


def test_finish_affected_area_ignores_amount_and_enabled_but_keeps_clearance():
    rgb = np.full((1, 3, 3), 25000, dtype=np.uint16)
    coverage = np.array([[0.49 / 65535, 0.25, 0.5]], dtype=np.float32)
    clear = np.array([[0, 32768, 65535]], dtype=np.uint16)
    protection = np.array([[False, False, True]])
    geometry = native_finish_geometry((3, 1))
    effect = _grain(clear, target="subject", amount=0, enabled=False)
    got = finish_affected_area(rgb, coverage, geometry, protection=protection, effect=effect)
    np.testing.assert_array_equal(got, [[coverage[0, 0], 0.25 * (1 - 32768 / 65535), 0]])


def test_finish_preserves_absolute_phase_across_strip_boundary():
    size = (521, 509)
    rgb = np.full((size[1], size[0], 3), 20000, dtype=np.uint16)
    coverage = np.full(rgb.shape[:2], 65535, dtype=np.uint16)
    grain = _grain(np.zeros_like(coverage))
    protection = np.zeros(coverage.shape, bool)
    full = apply_result_finish(
        rgb, coverage, native_finish_geometry(size), protection=protection, grain=grain
    )
    crop_box = (200, 498, 204, 509)
    rows, columns = slice(498, 509), slice(200, 204)
    crop = apply_result_finish(
        rgb[rows, columns],
        coverage[rows, columns],
        native_finish_geometry(size, crop_box),
        protection=protection,
        grain=grain,
    )
    np.testing.assert_array_equal(crop, full[rows, columns])
    assert np.any(crop != rgb[rows, columns])


def test_finish_validates_disabled_operands_and_compositor_alpha():
    rgb = np.full((1, 2, 3), 25000, dtype=np.uint16)
    native = native_finish_geometry((2, 1))
    protection = np.zeros((1, 2), bool)
    with pytest.raises(ValueError):
        apply_result_finish(
            rgb,
            np.ones((1, 2)),
            native,
            protection=protection,
            grain=_grain(np.zeros((1, 2), np.uint8), enabled=False),
        )
    with pytest.raises(ValueError):
        apply_result_finish(rgb, np.array([[0.5, np.nan]]), native, protection=protection)


def test_finish_shared_reference_order_and_independent_off():
    rgb = np.repeat(np.array([[[1000], [3000], [15000], [25000]]], dtype=np.uint16), 3, axis=2)
    coverage = np.full((1, 4), 65535, np.uint16)
    clear = np.zeros_like(coverage)
    protection = np.zeros(clear.shape, bool)
    native = native_finish_geometry((4, 1))
    grain = _grain(clear, tonal_blending={"shadows": [0.05, 0.05], "highlights": [1, 1]})
    with Image.new("L", (3, 2), 77) as image, io.BytesIO() as png:
        image.save(png, format="PNG")
        material = decode_surface_material(png.getvalue(), display_name="Flat material")
    surface = SurfaceOperands(
        default_surface_texture_settings() | {"enabled": True, "amount": 1, "blend_mode": "screen"},
        clear,
        grain.area,
        grain.developed_id,
        material,
    )
    screened = apply_surface_texture(
        rgb, np.ones(clear.shape), np.zeros(clear.shape), blend_mode="screen"
    )
    assert screened[0, :2].min() > 0.05 * 65535
    grain_weight = np.array([[0, 0, 1, 1]], np.float64)
    grain_field = sample_film_grain(clear.shape, native, grain.settings)
    got = apply_result_finish(
        rgb, coverage, native, protection=protection, surface=surface, grain=grain
    )
    np.testing.assert_array_equal(got, apply_film_grain(screened, grain_weight, grain_field))
    np.testing.assert_array_equal(got[:, :2], screened[:, :2])
    assert np.any(got[:, 2:] != screened[:, 2:])
    compare_surface_off = apply_result_finish(
        rgb, coverage, native, protection=protection, surface=surface, grain=grain, surface_off=True
    )
    np.testing.assert_array_equal(
        compare_surface_off, apply_film_grain(rgb, grain_weight, grain_field)
    )
    compare_grain_off = apply_result_finish(
        rgb, coverage, native, protection=protection, surface=surface, grain=grain, grain_off=True
    )
    np.testing.assert_array_equal(compare_grain_off, screened)
