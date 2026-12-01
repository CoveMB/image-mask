import io
import math

import numpy as np
import pytest
from PIL import Image

from blackmask.pixel_math import result_rgb8
from blackmask.result_finish import FinishGeometry, native_finish_geometry
from blackmask.surface_material import decode_surface_material, sample_surface_material
from blackmask.surface_texture import (
    apply_surface_texture,
    default_surface_texture_settings,
    validate_surface_texture,
)


@pytest.mark.parametrize(
    "change",
    [
        {"enabled": 1},
        {"blend_mode": "overlay"},
        {"scale": 0.249},
        {"scale": 4.001},
        {"rotation_degrees": 360},
        {"offset_xy_px": [11, 0]},
        {"offset_xy_px": [0, True]},
        {"offset_xy_px": [0]},
        {"target": "any"},
        {"material": "fake"},
    ],
)
def test_disabled_surface_still_rejects_invalid_settings(change):
    with pytest.raises(ValueError):
        validate_surface_texture(default_surface_texture_settings() | change, (5, 4))


def _scalar_soft_light(base, blend):
    if blend <= 0.5:
        return base - (1 - 2 * blend) * base * (1 - base)
    d = ((16 * base - 12) * base + 4) * base if base <= 0.25 else math.sqrt(base)
    return base + (2 * blend - 1) * (d - base)


def test_surface_soft_light_matches_w3c_branches_in_encoded_srgb():
    rgb = np.array([[[0, 5555, 65535], [14500, 16384, 43210], [501, 11111, 44555]]], np.uint16)
    field = np.array([[-0.62, 0.31, 0.0]])
    weight = np.array([[0.4, 0.8, 1.0]])
    incoming = rgb.copy()
    got = apply_surface_texture(rgb, weight, field, blend_mode="soft_light")
    expected = [
        [
            [
                round(code + w * (65535 * _scalar_soft_light(code / 65535, 0.5 + 0.5 * t) - code))
                for code in base
            ]
            for base, w, t in zip(rgb[0], weight[0], field[0], strict=True)
        ]
    ]
    np.testing.assert_array_equal(got, expected)
    np.testing.assert_array_equal(got[0, 0, [0, 2]], [0, 65535])
    np.testing.assert_array_equal(got[0, 2], rgb[0, 2])
    np.testing.assert_array_equal(rgb, incoming)
    assert not np.shares_memory(got, rgb)


def test_surface_screen_lift_is_explicit_and_zero_weight_is_bit_exact():
    rgb = np.array([[[0, 0, 0], [0, 0, 0], [0, 0, 0], [19283, 34975, 45012]]], np.uint16)
    weight = np.array([[1, 0.15, 0.5, 0.0]])
    got = apply_surface_texture(rgb, weight, np.zeros(weight.shape), blend_mode="screen")
    np.testing.assert_array_equal(got[0, :3, 0], [3277, 492, 1638])
    np.testing.assert_array_equal(result_rgb8(got)[0, :3, 0], [13, 2, 6])
    np.testing.assert_array_equal(got[0, 3], rgb[0, 3])
    with pytest.raises(ValueError):
        apply_surface_texture(
            rgb, np.zeros(weight.shape), np.full(weight.shape, np.nan), blend_mode="screen"
        )


def _material(pixels):
    with Image.fromarray(np.array(pixels, np.uint16)) as image, io.BytesIO() as png:
        image.save(png, format="PNG")
        return decode_surface_material(png.getvalue(), display_name="Synthetic material")


def _area_oracle(tile, source_x, source_y, level):
    source_h, source_w = tile.shape
    px, py = 2 * (source_w - 1), 2 * (source_h - 1)
    width, height = math.ceil(px / 2**level), math.ceil(py / 2**level)
    pitch_x, pitch_y = px / width, py / height

    def cell_average(column, row):
        left, top = (-0.5 + (column % width) * pitch_x, -0.5 + (row % height) * pitch_y)
        total = 0.0
        for sy in range(py):
            overlap_y = max(0, min(top + pitch_y, sy + 0.5) - max(top, sy - 0.5))
            for sx in range(px):
                overlap_x = max(0, min(left + pitch_x, sx + 0.5) - max(left, sx - 0.5))
                total += tile[min(sy, py - sy), min(sx, px - sx)] * overlap_x * overlap_y
        return total / (pitch_x * pitch_y)

    x, y = (source_x + 0.5) / pitch_x - 0.5, (source_y + 0.5) / pitch_y - 0.5
    ix, iy = math.floor(x), math.floor(y)
    return sum(
        cell_average(cx, cy) * (1 - abs(cx - x)) * (1 - abs(cy - y))
        for cy in (iy, iy + 1)
        for cx in (ix, ix + 1)
    )


@pytest.mark.parametrize(
    ("columns", "scale", "footprint", "rotation", "offset"),
    [
        (5, 4, (0.25, 0.5), 0, [0, 0]),
        (6, 1, (1, 1), 90, [1, -1]),
        (5, 0.25, (1, 1), 90, [-2, 1]),
        (6, 0.25, (0.4, 1.5), 0, [0, 0]),
        (6, 1, (2.5, 2), 0, [1, -1]),
        (6, 1, (16, 18), 0, [0, 0]),
    ],
)
def test_material_preserves_original_mirror_period_for_scale_rotation_and_fractional_mips(
    columns, scale, footprint, rotation, offset
):
    pixels = np.arange(2 * columns, dtype=np.uint16).reshape(2, columns) ** 2 * 301
    material = _material(pixels)
    normalized = pixels.astype(np.float64) / 65535
    signed = np.clip((normalized - normalized.mean()) / (4 * normalized.std()), -1, 1)
    native = native_finish_geometry((8, 6), (-4, -2, 6, 6))
    geometry = FinishGeometry(
        native.native_size_wh, native.x_centres, native.y_centres, footprint, native.hard_bounds_xy
    )
    settings = default_surface_texture_settings() | {
        "scale": scale,
        "rotation_degrees": rotation,
        "offset_xy_px": offset,
    }
    got = sample_surface_material(material, geometry.shape_hw, geometry, settings)
    lod = min(math.ceil(math.log2(2 * (columns - 1))), max(0, math.log2(max(footprint) / scale)))
    lower, upper = math.floor(lod), math.ceil(lod)
    expected = []
    for y in geometry.y_centres:
        row = []
        for x in geometry.x_centres:
            dx, dy = x - 4 - offset[0], y - 3 - offset[1]
            local_x, local_y = (dy, -dx) if rotation == 90 else (dx, dy)
            u = local_x / scale + (columns - 1) / 2
            v = local_y / scale + 0.5
            row.append(
                (1 - (lod - lower)) * _area_oracle(signed, u, v, lower)
                + (lod - lower) * _area_oracle(signed, u, v, upper)
            )
        expected.append(row)
    np.testing.assert_allclose(got, expected, rtol=0, atol=2e-15)


def test_material_flat_tile_is_neutral_and_crop_phase_is_exact():
    geometry = native_finish_geometry((8, 6), (-4, -3, 9, 7))
    settings = default_surface_texture_settings() | {"rotation_degrees": 31, "scale": 0.37}
    flat = _material(np.full((2, 7), 12345))
    assert flat.descriptor["standard_deviation"] == 0
    np.testing.assert_array_equal(
        sample_surface_material(flat, geometry.shape_hw, geometry, settings), 0
    )

    material = _material([[0, 123, 777, 50000, 1111], [65535, 314, 420, 917, 23333]])
    complete = sample_surface_material(material, geometry.shape_hw, geometry, settings)
    assert np.any(complete != 0)
    detail = native_finish_geometry((8, 6), (-2, -1, 4, 4))
    repeat = sample_surface_material(material, detail.shape_hw, detail, settings)
    np.testing.assert_array_equal(repeat, complete[2:7, 2:8])
