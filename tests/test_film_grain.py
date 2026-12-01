import math

import numpy as np
import pytest

from blackmask.film_grain import (
    apply_film_grain,
    default_film_grain_settings,
    sample_film_grain,
    validate_film_grain,
)
from blackmask.result_finish import FinishGeometry, native_finish_geometry


@pytest.mark.parametrize(
    "change",
    [
        {"enabled": 1},
        {"amount": -0.01},
        {"size_px": 0.9},
        {"size_px": 8.1},
        {"roughness": float("inf")},
        {"seed": 2**32},
        {"seed": 1.0},
        {"seed": True},
        {"target": "all"},
        {"extra": 0},
    ],
)
def test_disabled_grain_still_rejects_invalid_settings(change):
    with pytest.raises(ValueError):
        validate_film_grain(default_film_grain_settings() | change)


def _encode(linear):
    return round(
        65535 * (12.92 * linear if linear <= 0.0031308 else 1.055 * linear ** (1 / 2.4) - 0.055)
    )


def _decode(code):
    srgb = code / 65535
    return srgb / 12.92 if srgb <= 0.04045 else ((srgb + 0.055) / 1.055) ** 2.4


def test_grain_monochrome_gain_and_headroom():
    neutral = [_encode(0.2)] * 3
    coloured = [_encode(value) for value in (0.2, 0.1, 0.05)]
    saturated = [65535, _encode(0.4), _encode(0.02)]
    bright = [_encode(value) for value in (0.9, 0.4, 0.02)]
    rgb = np.array([[coloured, coloured, neutral, saturated, bright, [65535] * 3]], dtype=np.uint16)
    got = apply_film_grain(
        rgb, np.array([[0.2, 0.2, 1, 1, 1, 1]]), np.array([[1.0, -1, -1, 1, 1, 1]])
    )
    expected = [
        [_encode(1.1 * _decode(code)) for code in coloured],
        [_encode(0.9 * _decode(code)) for code in coloured],
        [_encode(0.5 * _decode(code)) for code in neutral],
        saturated,
        [_encode(_decode(code) / _decode(bright[0])) for code in bright],
        [65535] * 3,
    ]
    np.testing.assert_array_equal(got, [expected])


def test_grain_identity_and_protection_preserve_exact_codes_and_input():
    source = np.array([[[0, 0, 0], [1023, 33017, 55535], [12, 32999, 61443]]], dtype=np.uint16)
    original = source.copy()
    got = apply_film_grain(source, np.array([[1, 0, 1.0]]), np.array([[1, -1, 0.0]]))
    np.testing.assert_array_equal(got, original)
    np.testing.assert_array_equal(source, original)
    assert not np.shares_memory(got, source)
    with pytest.raises(ValueError):
        apply_film_grain(source, np.zeros((1, 3)), np.full((1, 3), 1.01))


def _lattice(x, y, seed, salt):
    mask = 2**32 - 1
    bits = ((x & mask) * 0x9E3779B1 ^ (y & mask) * 0x85EBCA77 ^ salt ^ seed) & mask
    bits = ((bits ^ (bits >> 16)) * 0x7FEB352D) & mask
    bits = ((bits ^ (bits >> 15)) * 0x846CA68B) & mask
    return 2 * (bits ^ (bits >> 16)) / mask - 1


def _interpolated(x, y, spacing, seed, salt):
    u, v = (x - 0.5) / spacing, (y - 0.5) / spacing
    ix, iy = math.floor(u), math.floor(v)
    return sum(
        (1 - abs(u - sx)) * (1 - abs(v - sy)) * _lattice(sx, sy, seed, salt)
        for sx in (ix, ix + 1)
        for sy in (iy, iy + 1)
    )


@pytest.mark.parametrize(
    ("spacing", "roughness", "seed"), [(1, 0, 0), (8, 1, 2**32 - 1), (1.5, 0.4, 1)]
)
def test_grain_crop_chunk_seed_stability(spacing, roughness, seed):
    settings = default_film_grain_settings() | {
        "size_px": spacing,
        "roughness": roughness,
        "seed": seed,
    }
    whole = native_finish_geometry((7, 6), (-3, -2, 8, 7))
    crop = native_finish_geometry((7, 6), (-2, -1, 2, 3))
    field = sample_film_grain(whole.shape_hw, whole, settings)
    got = sample_film_grain(crop.shape_hw, crop, settings)
    np.testing.assert_array_equal(got, field[1:5, 1:5])
    expected = []
    for y in crop.y_centres:
        row = []
        for x in crop.x_centres:
            fine = _interpolated(x, y, spacing, seed, 0x6D2B79F5)
            coarse = _interpolated(x, y, 2 * spacing, seed, 0xA511E9B3)
            cluster = _interpolated(x, y, 8 * spacing, seed, 0x63D83595)
            rough = 0.35 * roughness
            row.append(((1 - rough) * fine + rough * coarse) * (1 - rough + rough * cluster))
        expected.append(row)
    np.testing.assert_allclose(got, expected, atol=1e-15, rtol=0)


def test_grain_true_minification_instead_of_display_zoom():
    settings = default_film_grain_settings() | {"size_px": 1, "roughness": 0}
    base = native_finish_geometry((5, 6))

    def sample_with_footprint(footprint):
        geometry = FinishGeometry(
            base.native_size_wh, base.x_centres, base.y_centres, footprint, base.hard_bounds_xy
        )
        return sample_film_grain(geometry.shape_hw, geometry, settings)

    native = sample_with_footprint((1, 1))
    assert np.any(native != 0)
    np.testing.assert_array_equal(sample_with_footprint((0.3, 0.5)), native)
    np.testing.assert_allclose(sample_with_footprint((1.5, 1)), native * (7 / 27), atol=1e-15)
    np.testing.assert_array_equal(sample_with_footprint((1, 2)), 0)
