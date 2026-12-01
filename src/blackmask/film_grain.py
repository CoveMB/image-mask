"""Versioned, coordinate-stable monochrome Film grain for the opaque Result."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from .exposure import linear_to_rgb16, srgb_to_linear
from .pixel_math import HASH32_MAX, coordinate_hash32
from .project import ProjectError
from .result_finish import FINISH_BLOCK_PIXELS, validate_finish_blend_inputs
from .tonal_blending import finish_number, finish_target, smoothstep, validate_tonal_blending

if TYPE_CHECKING:
    from .result_finish import FinishGeometry

GRAIN_ALGORITHM = "linear-srgb-film-grain-v1"
_FINE_SALT = 0x6D2B79F5
_COARSE_SALT = 0xA511E9B3
_CLUSTER_SALT = 0x63D83595


def default_film_grain_settings() -> dict[str, Any]:
    return {
        "enabled": False,
        "amount": 0.15,
        "size_px": 1.5,
        "roughness": 0.4,
        "seed": 1,
        "target": "entire",
        "tonal_blending": {"shadows": [0.0, 0.08], "highlights": [0.90, 1.0]},
    }


def validate_film_grain(value: object) -> dict[str, Any]:
    """Require complete Film grain controls, including while disabled."""
    if (
        not isinstance(value, dict)
        or set(value)
        != {"enabled", "amount", "size_px", "roughness", "seed", "target", "tonal_blending"}
        or type(value["enabled"]) is not bool
    ):
        raise ProjectError("Film grain requires all controls and an enabled boolean")
    seed = value["seed"]
    if type(seed) is not int or not 0 <= seed <= HASH32_MAX:
        raise ProjectError("Film grain seed must be an unsigned 32-bit integer")
    return {
        "enabled": value["enabled"],
        "amount": finish_number(value["amount"], 0, 1, name="Film grain Amount"),
        "size_px": finish_number(value["size_px"], 1, 8, name="Film grain Size"),
        "roughness": finish_number(value["roughness"], 0, 1, name="Film grain Roughness"),
        "seed": seed,
        "target": finish_target(value["target"]),
        "tonal_blending": validate_tonal_blending(value["tonal_blending"]),
    }


def _value_noise(geometry: FinishGeometry, spacing: float, salt: int) -> np.ndarray:
    x = (geometry.x_centres[None, :] - 0.5) / spacing
    y = (geometry.y_centres[:, None] - 0.5) / spacing
    x_floor, y_floor = np.floor(x), np.floor(y)
    x_fraction, y_fraction = x - x_floor, y - y_floor
    # Convert the signed lattice to its explicit unsigned modulo-2**32 phase.
    mask_width = HASH32_MAX + 1
    x0 = np.remainder(x_floor, mask_width).astype(np.uint32)
    y0 = np.remainder(y_floor, mask_width).astype(np.uint32)
    x1, y1 = x0 + np.uint32(1), y0 + np.uint32(1)

    def noise(x_index: np.ndarray, y_index: np.ndarray) -> np.ndarray:
        return 2.0 * coordinate_hash32(x_index, y_index, salt) / HASH32_MAX - 1.0

    top = noise(x0, y0) * (1 - x_fraction) + noise(x1, y0) * x_fraction
    bottom = noise(x0, y1) * (1 - x_fraction) + noise(x1, y1) * x_fraction
    return top * (1 - y_fraction) + bottom * y_fraction


def sample_film_grain(
    shape_hw: tuple[int, int], geometry: FinishGeometry, settings: dict[str, Any]
) -> np.ndarray:
    """Sample the V1 field at absolute developed centres on a bounded block."""
    if shape_hw != geometry.shape_hw or shape_hw[0] * shape_hw[1] > FINISH_BLOCK_PIXELS:
        raise ProjectError("Film grain needs an aligned bounded output block")
    settings = validate_film_grain(settings)
    seed, spacing = settings["seed"], settings["size_px"]
    roughness = 0.35 * settings["roughness"]
    footprint = max(geometry.footprint_xy)

    def component(wavelength: float, salt: int) -> np.ndarray:
        if footprint >= 2 * wavelength:
            return np.zeros(shape_hw, dtype=np.float64)
        field = _value_noise(geometry, wavelength, seed ^ salt)
        if footprint > 1:
            field *= smoothstep(np.asarray(min(1, 2 * wavelength / footprint - 1)))
        return field

    fine = component(spacing, _FINE_SALT)
    if roughness == 0:
        return fine
    coarse = component(2 * spacing, _COARSE_SALT)
    cluster = component(8 * spacing, _CLUSTER_SALT)
    field = ((1 - roughness) * fine + roughness * coarse) * (1 - roughness + roughness * cluster)
    return np.clip(field, -1, 1, out=field)


def apply_film_grain(rgb16: np.ndarray, weight: np.ndarray, field: np.ndarray) -> np.ndarray:
    """Apply bounded common linear gain, keeping untouched RGB16 codes exact."""
    validate_finish_blend_inputs(rgb16, weight, field)
    result = rgb16.copy()
    active = (weight != 0) & (field != 0) & np.any(rgb16 != 0, axis=2)
    if not active.any():
        return result
    linear = srgb_to_linear(rgb16[active].astype(np.float64) / 65535)
    gain = 1 + 0.5 * weight[active].astype(np.float64) * field[active]
    # Very bright samples can keep their channel ratios without clipping one channel.
    gain = np.minimum(gain, 1 / linear.max(axis=1))
    changing = gain != 1
    selected = rgb16[active]
    selected[changing] = linear_to_rgb16(linear[changing] * gain[changing, None])
    result[active] = selected
    return result
