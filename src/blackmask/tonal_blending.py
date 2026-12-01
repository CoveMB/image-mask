"""Perceptual brightness gates shared by the two Result finishing effects."""

import numpy as np

from .project import ProjectError


def finish_number(value: object, minimum: float, maximum: float, *, name: str) -> float:
    if (
        not isinstance(value, (int, float))
        or type(value) not in (int, float)
        or not minimum <= value <= maximum
    ):
        raise ProjectError(f"{name} must be a finite number in [{minimum},{maximum}]")
    return float(value)


def finish_target(value: object) -> str:
    if not isinstance(value, str) or value not in ("entire", "subject", "background"):
        raise ProjectError("Finish target must be entire, subject or background")
    return value


def validate_tonal_blending(value: object) -> dict[str, list[float]]:
    """Return the closed, ordered shadow and highlight ranges as floats."""
    if not isinstance(value, dict) or set(value) != {"shadows", "highlights"}:
        raise ProjectError("Tonal blending requires shadows and highlights pairs")
    result = {}
    for key in ("shadows", "highlights"):
        pair = value[key]
        if not isinstance(pair, list) or len(pair) != 2:
            raise ProjectError(f"Tonal blending {key} requires a pair")
        result[key] = [finish_number(number, 0, 1, name=f"Tonal blending {key}") for number in pair]
    a, b = result["shadows"]
    c, d = result["highlights"]
    if not a <= b <= c <= d:
        raise ProjectError("Tonal blending requires ordered shadow and highlight endpoints")
    return result


def validate_finish_operand(value: np.ndarray, *, name: str, minimum: float = 0) -> None:
    if (
        not isinstance(value, np.ndarray)
        or value.dtype not in (np.float32, np.float64)
        or not minimum <= value.min(initial=1) <= value.max(initial=0) <= 1
    ):
        raise ProjectError(f"{name} must have finite float32 or float64 samples in [{minimum},1]")


def normalized_finish_operand(value: np.ndarray, *, name: str) -> np.ndarray:
    validate_finish_operand(value, name=name)
    return value.astype(np.float64, copy=False)


def smoothstep(position: np.ndarray) -> np.ndarray:
    return position * position * (3 - 2 * position)


def tonal_weight(brightness: np.ndarray, settings: dict[str, list[float]]) -> np.ndarray:
    """Select normalized perceptual brightness with inclusive collapsed endpoints."""
    settings = validate_tonal_blending(settings)
    brightness = normalized_finish_operand(brightness, name="Perceptual brightness")
    a, b = settings["shadows"]
    c, d = settings["highlights"]
    weight = np.ones_like(brightness)
    if a != b:
        weight *= smoothstep((np.clip(brightness, a, b) - a) / (b - a))
    elif a != 0:
        weight *= brightness >= a
    if c != d:
        weight *= 1 - smoothstep((np.clip(brightness, c, d) - c) / (d - c))
    elif d != 1:
        weight *= brightness <= d
    return weight
