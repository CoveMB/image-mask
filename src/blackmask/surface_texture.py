"""Encoded-sRGB Surface texture blend and strict saved controls."""

from typing import Any

import numpy as np

from .project import ProjectError
from .result_finish import validate_finish_blend_inputs
from .tonal_blending import finish_number, finish_target, validate_tonal_blending

SURFACE_ALGORITHM = "encoded-srgb-surface-texture-v1"


def default_surface_texture_settings() -> dict[str, Any]:
    return {
        "enabled": False,
        "amount": 0.15,
        "blend_mode": "soft_light",
        "scale": 1.0,
        "rotation_degrees": 0.0,
        "offset_xy_px": [0.0, 0.0],
        "target": "entire",
        "tonal_blending": {"shadows": [0.0, 0.0], "highlights": [1.0, 1.0]},
    }


def validate_surface_texture(value: object, native_size_wh: tuple[int, int]) -> dict[str, Any]:
    """Require complete Surface settings in normalized and native-pixel units."""
    if (
        not isinstance(value, dict)
        or set(value) != default_surface_texture_settings().keys()
        or type(value["enabled"]) is not bool
    ):
        raise ProjectError("Surface texture requires all controls and an enabled boolean")
    blend = value["blend_mode"]
    if blend not in ("soft_light", "screen"):
        raise ProjectError("Surface texture Blend must be Soft light or Screen")
    rotation = finish_number(value["rotation_degrees"], 0, 360, name="Surface texture Rotation")
    if rotation == 360:
        raise ProjectError("Surface texture Rotation must be less than 360 degrees")
    offset = value["offset_xy_px"]
    if not isinstance(offset, list) or len(offset) != 2:
        raise ProjectError("Surface texture Position requires X and Y offsets")
    extent = 2 * max(native_size_wh)
    return {
        "enabled": value["enabled"],
        "amount": finish_number(value["amount"], 0, 1, name="Surface texture Amount"),
        "blend_mode": blend,
        "scale": finish_number(value["scale"], 0.25, 4, name="Surface texture Scale"),
        "rotation_degrees": rotation,
        "offset_xy_px": [
            finish_number(v, -extent, extent, name="Surface texture Position") for v in offset
        ],
        "target": finish_target(value["target"]),
        "tonal_blending": validate_tonal_blending(value["tonal_blending"]),
    }


def apply_surface_texture(
    rgb16: np.ndarray, weight: np.ndarray, field: np.ndarray, *, blend_mode: str
) -> np.ndarray:
    """Blend W3C Soft light or Screen in encoded sRGB and quantize once."""
    validate_finish_blend_inputs(rgb16, weight, field)
    if blend_mode not in ("soft_light", "screen"):
        raise ProjectError("Surface texture Blend must be Soft light or Screen")
    result = rgb16.copy()
    active = (weight != 0) & (field != (0 if blend_mode == "soft_light" else -1))
    if not active.any():
        return result
    starting = rgb16[active]
    base = starting.astype(np.float64) / 65535
    signed = field[active, None].astype(np.float64)
    if blend_mode == "soft_light":
        lift = np.where(base <= 0.25, ((16 * base - 12) * base + 4) * base, np.sqrt(base))
        delta = signed * np.where(signed <= 0, base * (1 - base), lift - base)
    else:
        delta = 0.05 * (1 + signed) * (1 - base)
    selected = delta != 0
    blended = starting + weight[active, None].astype(np.float64) * (65535 * delta)
    starting[selected] = np.rint(np.clip(blended[selected], 0, 65535)).astype(np.uint16)
    result[active] = starting
    return result
