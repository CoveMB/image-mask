"""Developed-space geometry and shared weighting for opaque Result finishing."""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from .exposure import linear_to_srgb, srgb_to_linear
from .guidance import rasterize_regions
from .mist import validate_mist_area
from .project import ProjectError
from .tonal_blending import (
    finish_number,
    finish_target,
    normalized_finish_operand,
    tonal_weight,
    validate_finish_operand,
)

if TYPE_CHECKING:
    from .surface_material import SurfaceMaterial

AxisBounds = tuple[np.ndarray, np.ndarray]
FINISH_BLOCK_PIXELS = 262_144


def _dimensions(size_wh: tuple[int, int]) -> tuple[int, int]:
    if (
        not isinstance(size_wh, tuple)
        or len(size_wh) != 2
        or any(type(value) is not int or value <= 0 for value in size_wh)
    ):
        raise ProjectError("Finish geometry requires positive width and height")
    return size_wh


@dataclass(frozen=True)
class FinishGeometry:
    """Field pixel centres and actual clipped half-open hard-lock supports.

    Absolute centres may be outside the capture. The lock bounds are native
    sample indices, and are independent of any snapping of the field centres.
    """

    native_size_wh: tuple[int, int]
    x_centres: np.ndarray
    y_centres: np.ndarray
    footprint_xy: tuple[float, float]
    hard_bounds_xy: tuple[AxisBounds, AxisBounds]

    def __post_init__(self) -> None:
        _dimensions(self.native_size_wh)
        if (
            not isinstance(self.footprint_xy, tuple)
            or len(self.footprint_xy) != 2
            or any(
                type(value) not in (int, float) or not 0 < value or not math.isfinite(value)
                for value in self.footprint_xy
            )
        ):
            raise ProjectError("Finish footprints must be finite positive values")
        if not isinstance(self.hard_bounds_xy, tuple) or len(self.hard_bounds_xy) != 2:
            raise ProjectError("Finish geometry requires hard bounds on both axes")
        bounds = []
        for field, limit, support in zip(
            ("x_centres", "y_centres"), self.native_size_wh, self.hard_bounds_xy, strict=True
        ):
            values = getattr(self, field)
            if (
                not isinstance(values, np.ndarray)
                or values.ndim != 1
                or not values.size
                or values.dtype.kind not in "iuf"
            ):
                raise ProjectError("Finish field centres must be nonempty one-dimensional arrays")
            centres = values.astype(np.float64)
            if not np.isfinite(centres).all():
                raise ProjectError("Finish field centres must be finite")
            if not isinstance(support, tuple) or len(support) != 2:
                raise ProjectError("Finish requires a low and high support bound per axis")
            low, high = support
            if (
                any(
                    not isinstance(bound, np.ndarray)
                    or bound.shape != centres.shape
                    or bound.dtype.kind not in "iu"
                    or np.any(bound[1:] < bound[:-1])
                    for bound in support
                )
                or np.any(low < 0)
                or np.any(high > limit)
                or np.any(high < low)
            ):
                raise ProjectError("Finish hard bounds must be monotone clipped index intervals")
            lower = low.astype(np.intp)
            upper = high.astype(np.intp)
            centres.setflags(write=False)
            lower.setflags(write=False)
            upper.setflags(write=False)
            object.__setattr__(self, field, centres)
            bounds.append((lower, upper))
        object.__setattr__(self, "hard_bounds_xy", (bounds[0], bounds[1]))

    @property
    def shape_hw(self) -> tuple[int, int]:
        return len(self.y_centres), len(self.x_centres)


def native_finish_geometry(
    native_size_wh: tuple[int, int], box_xyxy: tuple[int, int, int, int] | None = None
) -> FinishGeometry:
    """One native sample per pixel, with absolute crop or margin coordinates."""
    width, height = _dimensions(native_size_wh)
    if box_xyxy is None:
        box_xyxy = (0, 0, width, height)
    if (
        len(box_xyxy) != 4
        or any(type(value) is not int for value in box_xyxy)
        or box_xyxy[0] >= box_xyxy[2]
        or box_xyxy[1] >= box_xyxy[3]
    ):
        raise ProjectError("Finish crop must be a nonempty integer box")
    left, top, right, bottom = box_xyxy
    x = np.arange(left, right, dtype=np.intp)
    y = np.arange(top, bottom, dtype=np.intp)
    return FinishGeometry(
        native_size_wh,
        x.astype(np.float64) + 0.5,
        y.astype(np.float64) + 0.5,
        (1.0, 1.0),
        ((x.clip(0, width), (x + 1).clip(0, width)), (y.clip(0, height), (y + 1).clip(0, height))),
    )


def finish_weight(
    coverage: np.ndarray, clear: np.ndarray, tonal: np.ndarray, *, target: str, amount: float
) -> np.ndarray:
    """Weight a delta to composed RGB with straight coverage and clear fractions."""
    amount = finish_number(amount, 0, 1, name="Finish amount")
    target = finish_target(target)
    coverage = normalized_finish_operand(coverage, name="Finish coverage")
    clear = normalized_finish_operand(clear, name="Finish clearance")
    tonal = normalized_finish_operand(tonal, name="Finish tonal weight")
    if coverage.shape != clear.shape or coverage.shape != tonal.shape:
        raise ProjectError("Finish coverage, clearance and tonal weight must be aligned")
    target_weight = (
        coverage if target == "subject" else 1 - coverage if target == "background" else 1
    )
    return amount * target_weight * tonal * (1 - clear)


def _brightness(result16: np.ndarray) -> np.ndarray:
    linear = srgb_to_linear(result16.astype(np.float64) / 65535)
    luminance = 0.2126 * linear[..., 0] + 0.7152 * linear[..., 1] + 0.0722 * linear[..., 2]
    value = linear_to_srgb(luminance)
    value[np.all(result16 == 0, axis=2)] = 0
    value[np.all(result16 == 65535, axis=2)] = 1
    return value


def validate_finish_blend_inputs(rgb16: np.ndarray, weight: np.ndarray, field: np.ndarray) -> None:
    if (
        not isinstance(rgb16, np.ndarray)
        or rgb16.ndim != 3
        or rgb16.shape[2] != 3
        or rgb16.dtype != np.uint16
    ):
        raise ProjectError("Finishing blend requires RGB16")
    validate_finish_operand(weight, name="Finish blend weight")
    validate_finish_operand(field, name="Finish blend field", minimum=-1)
    if weight.shape != rgb16.shape[:2] or field.shape != weight.shape:
        raise ProjectError("Finish blend weight and field must be aligned with RGB16")


@dataclass(frozen=True)
class FinishEffectOperands:
    settings: dict[str, Any]
    clear16: np.ndarray
    area: dict[str, Any]
    developed_id: str


@dataclass(frozen=True)
class SurfaceOperands(FinishEffectOperands):
    material: SurfaceMaterial


ResultFinish = tuple[SurfaceOperands | None, FinishEffectOperands | None, np.ndarray | None]


def _authored_clear(
    area: dict[str, Any], developed_id: str, native_size_wh: tuple[int, int]
) -> np.ndarray:
    width, height = native_size_wh
    if not area["regions"]:
        return np.zeros((height, width), dtype=np.uint16)
    return rasterize_regions(
        {
            "schema_version": 2,
            "developed_id": developed_id,
            "width": width,
            "height": height,
            "regions": area["regions"],
        }
    ).support16


def prepare_finish_authored_clear(
    area: dict[str, Any], developed_id: str, native_size_wh: tuple[int, int]
) -> np.ndarray:
    """Rasterize native Clear shapes separately from saved RGB protection."""
    width, height = _dimensions(native_size_wh)
    validate_mist_area(area, developed_id, width, height)
    return _authored_clear(area, developed_id, native_size_wh)


def _project_hard_clear(protection: np.ndarray, geometry: FinishGeometry) -> np.ndarray:
    (x_low, x_high), (y_low, y_high) = geometry.hard_bounds_xy
    if np.all(x_high - x_low <= 1) and np.all(y_high - y_low <= 1):
        native_width, native_height = geometry.native_size_wh
        values = protection[
            np.ix_(np.minimum(y_low, native_height - 1), np.minimum(x_low, native_width - 1))
        ]
        return values & (y_high > y_low)[:, None] & (x_high > x_low)[None, :]

    # Sweep the monotone Y supports so each in-range native row enters and
    # leaves the column counts at most once per block. Prefix counts then test
    # each half-open X support without a native image-sized integral buffer.
    blocked = np.empty(geometry.shape_hw, dtype=np.bool_)
    left, right = int(x_low[0]), int(x_high[-1])
    counts = np.zeros(right - left, dtype=np.intp)
    prefix = np.zeros(right - left + 1, dtype=np.intp)
    local_low, local_high = x_low - left, x_high - left
    previous_low = previous_high = int(y_low[0])
    for row, (lower, upper) in enumerate(zip(y_low, y_high, strict=True)):
        if row and lower == previous_low and upper == previous_high:
            blocked[row] = blocked[row - 1]
            continue
        removed = protection[previous_low : min(lower, previous_high), left:right]
        added = protection[max(previous_high, lower) : upper, left:right]
        counts -= removed.sum(axis=0, dtype=np.intp)
        counts += added.sum(axis=0, dtype=np.intp)
        np.cumsum(counts, out=prefix[1:])
        blocked[row] = prefix[local_high] > prefix[local_low]
        previous_low, previous_high = lower, upper
    return blocked


def _clear_axis(
    centres: np.ndarray, limit: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    coordinate = (centres - 0.5).clip(-1, limit)
    floor = np.floor(coordinate).astype(np.intp)
    fraction = coordinate - floor
    return (
        floor.clip(0, limit - 1),
        (floor + 1).clip(0, limit - 1),
        (1 - fraction) * ((floor >= 0) & (floor < limit)),
        fraction * ((floor + 1) < limit),
    )


def _project_authored_clear(authored_clear16: np.ndarray, geometry: FinishGeometry) -> np.ndarray:
    """Bilinear sample coverage with each out-of-capture tap set to zero."""
    width, height = geometry.native_size_wh
    left, right, left_weight, right_weight = _clear_axis(geometry.x_centres, width)
    top, bottom, top_weight, bottom_weight = _clear_axis(geometry.y_centres, height)
    upper = (
        authored_clear16[np.ix_(top, left)] * left_weight
        + authored_clear16[np.ix_(top, right)] * right_weight
    )
    lower = (
        authored_clear16[np.ix_(bottom, left)] * left_weight
        + authored_clear16[np.ix_(bottom, right)] * right_weight
    )
    return np.clip(upper * top_weight[:, None] + lower * bottom_weight[:, None], 0, 65535) / 65535


def _native_clear_plane(value: np.ndarray, geometry: FinishGeometry, dtype: type) -> None:
    width, height = geometry.native_size_wh
    if not isinstance(value, np.ndarray) or value.shape != (height, width) or value.dtype != dtype:
        raise ProjectError("Finish requires native scalar16 Clear and boolean protection planes")


def project_finish_clear(
    authored_clear16: np.ndarray, protection: np.ndarray, geometry: FinishGeometry
) -> np.ndarray:
    """Project one output block's continuous Clear plus categorical hard protection."""
    _native_clear_plane(authored_clear16, geometry, np.uint16)
    _native_clear_plane(protection, geometry, np.bool_)
    if math.prod(geometry.shape_hw) > FINISH_BLOCK_PIXELS:
        raise ProjectError("Finish clearance projection requires a bounded block")
    clear = _project_authored_clear(authored_clear16, geometry)
    clear[_project_hard_clear(protection, geometry)] = 1
    return clear


def _render_inputs(
    result16: np.ndarray, coverage: np.ndarray, geometry: FinishGeometry, protection: np.ndarray
) -> None:
    if (
        not isinstance(result16, np.ndarray)
        or result16.dtype != np.uint16
        or result16.shape != (*geometry.shape_hw, 3)
        or not isinstance(coverage, np.ndarray)
        or coverage.shape != geometry.shape_hw
    ):
        raise ProjectError("Finish needs aligned Result RGB16, coverage and output geometry")
    if coverage.dtype != np.uint16:
        validate_finish_operand(coverage, name="Finish coverage")
    _native_clear_plane(protection, geometry, np.bool_)


def _effect_inputs(effect: FinishEffectOperands, geometry: FinishGeometry) -> dict[str, Any]:
    from .film_grain import validate_film_grain
    from .surface_material import SurfaceMaterial
    from .surface_texture import validate_surface_texture

    if not isinstance(effect, FinishEffectOperands):
        raise ProjectError("Invalid Result finishing operands")
    _native_clear_plane(effect.clear16, geometry, np.uint16)
    validate_mist_area(effect.area, effect.developed_id, *geometry.native_size_wh)
    if isinstance(effect, SurfaceOperands):
        if not isinstance(effect.material, SurfaceMaterial):
            raise ProjectError("Surface texture requires a validated material")
        return validate_surface_texture(effect.settings, geometry.native_size_wh)
    return validate_film_grain(effect.settings)


def _native_samples(geometry: FinishGeometry) -> bool:
    if geometry.footprint_xy != (1.0, 1.0):
        return False
    return all(
        np.all(centres == np.floor(centres) + 0.5)
        and np.array_equal(low, (centres - 0.5).clip(0, limit))
        and np.array_equal(high, (centres + 0.5).clip(0, limit))
        for centres, limit, (low, high) in zip(
            (geometry.x_centres, geometry.y_centres),
            geometry.native_size_wh,
            geometry.hard_bounds_xy,
            strict=True,
        )
    )


def _blocks(geometry: FinishGeometry) -> Iterator[tuple[slice, slice, FinishGeometry]]:
    height, width = geometry.shape_hw
    block_width = min(width, FINISH_BLOCK_PIXELS)
    block_height = FINISH_BLOCK_PIXELS // block_width
    (x_low, x_high), (y_low, y_high) = geometry.hard_bounds_xy
    for top in range(0, height, block_height):
        rows = slice(top, top + block_height)
        for left in range(0, width, block_width):
            columns = slice(left, left + block_width)
            yield (
                rows,
                columns,
                FinishGeometry(
                    geometry.native_size_wh,
                    geometry.x_centres[columns],
                    geometry.y_centres[rows],
                    geometry.footprint_xy,
                    ((x_low[columns], x_high[columns]), (y_low[rows], y_high[rows])),
                ),
            )


def _authored_projection(
    effect: FinishEffectOperands, geometry: FinishGeometry, native_samples: bool
) -> np.ndarray | None:
    if native_samples or not effect.area["regions"]:
        return None
    return _authored_clear(effect.area, effect.developed_id, geometry.native_size_wh)


def _block_weights(
    coverage: np.ndarray,
    brightness: np.ndarray,
    geometry: FinishGeometry,
    effect: FinishEffectOperands,
    settings: dict[str, Any],
    authored: np.ndarray | None,
    hard: np.ndarray | None,
    *,
    native_samples: bool,
    amount: float,
) -> np.ndarray:
    if native_samples:
        (x_low, x_high), (y_low, y_high) = geometry.hard_bounds_xy
        width, height = geometry.native_size_wh
        native_clear = effect.clear16[
            np.ix_(np.minimum(y_low, height - 1), np.minimum(x_low, width - 1))
        ]
        clear = native_clear.astype(np.float64) / 65535
        clear[y_low == y_high] = 0
        clear[:, x_low == x_high] = 0
    elif authored is None:
        clear = np.zeros(geometry.shape_hw, dtype=np.float64)
    else:
        clear = _project_authored_clear(authored, geometry)
    if hard is not None:
        clear[hard] = 1
    return finish_weight(
        coverage,
        clear,
        tonal_weight(brightness, settings["tonal_blending"]),
        target=settings["target"],
        amount=amount,
    )


def _block_coverage(coverage: np.ndarray) -> np.ndarray:
    if coverage.dtype == np.uint16:
        return coverage.astype(np.float64) / 65535
    return coverage.astype(np.float64, copy=False)


def finish_affected_area(
    result16: np.ndarray,
    coverage: np.ndarray,
    geometry: FinishGeometry,
    *,
    protection: np.ndarray,
    effect: FinishEffectOperands,
) -> np.ndarray:
    """Show target × tonal gate × clearance regardless of Amount or Enabled."""
    _render_inputs(result16, coverage, geometry, protection)
    settings = _effect_inputs(effect, geometry)
    native_samples = _native_samples(geometry)
    authored = _authored_projection(effect, geometry, native_samples)
    has_protection = protection.any()
    affected = np.empty(geometry.shape_hw, dtype=np.float64)
    for rows, columns, block in _blocks(geometry):
        hard = _project_hard_clear(protection, block) if has_protection else None
        affected[rows, columns] = _block_weights(
            _block_coverage(coverage[rows, columns]),
            _brightness(result16[rows, columns]),
            block,
            effect,
            settings,
            authored,
            hard,
            native_samples=native_samples,
            amount=1,
        )
    return affected


def apply_result_finish(
    result16: np.ndarray,
    coverage: np.ndarray,
    geometry: FinishGeometry,
    *,
    protection: np.ndarray,
    surface: SurfaceOperands | None = None,
    grain: FinishEffectOperands | None = None,
    surface_off: bool = False,
    grain_off: bool = False,
) -> np.ndarray:
    """Apply Surface then Grain. Both tonal gates read the unchanged incoming Result."""
    from .film_grain import apply_film_grain, sample_film_grain
    from .surface_material import sample_surface_material
    from .surface_texture import apply_surface_texture

    _render_inputs(result16, coverage, geometry, protection)
    if (
        surface is not None
        and not isinstance(surface, SurfaceOperands)
        or isinstance(grain, SurfaceOperands)
    ):
        raise ProjectError("Result finishing operands are registered to the wrong effect")
    if surface is not None and grain is not None and surface.developed_id != grain.developed_id:
        raise ProjectError("Result finishing effects refer to different developed images")

    def active_settings(effect: FinishEffectOperands | None, off: bool) -> dict[str, Any] | None:
        if effect is None:
            return None
        settings = _effect_inputs(effect, geometry)
        return settings if not off and settings["enabled"] and settings["amount"] else None

    surface_settings, grain_settings = (
        active_settings(surface, surface_off),
        active_settings(grain, grain_off),
    )
    if surface_settings is None and grain_settings is None:
        return result16

    native_samples = _native_samples(geometry)
    surface_clear = (
        _authored_projection(surface, geometry, native_samples)
        if surface is not None and surface_settings is not None
        else None
    )
    grain_clear = (
        _authored_projection(grain, geometry, native_samples)
        if grain is not None and grain_settings is not None
        else None
    )
    has_protection = protection.any()
    finished = result16
    for rows, columns, block in _blocks(geometry):
        incoming = result16[rows, columns]
        brightness = _brightness(incoming)
        alpha = _block_coverage(coverage[rows, columns])
        hard = _project_hard_clear(protection, block) if has_protection else None
        adjusted = incoming
        if surface is not None and surface_settings is not None:
            weight = _block_weights(
                alpha,
                brightness,
                block,
                surface,
                surface_settings,
                surface_clear,
                hard,
                native_samples=native_samples,
                amount=surface_settings["amount"],
            )
            if weight.any():
                field = sample_surface_material(
                    surface.material, block.shape_hw, block, surface_settings
                )
                adjusted = apply_surface_texture(
                    adjusted, weight, field, blend_mode=surface_settings["blend_mode"]
                )
        if grain is not None and grain_settings is not None:
            weight = _block_weights(
                alpha,
                brightness,
                block,
                grain,
                grain_settings,
                grain_clear,
                hard,
                native_samples=native_samples,
                amount=grain_settings["amount"],
            )
            if weight.any():
                field = sample_film_grain(block.shape_hw, block, grain_settings)
                adjusted = apply_film_grain(adjusted, weight, field)
        if adjusted is not incoming and not np.array_equal(adjusted, incoming):
            if finished is result16:
                finished = result16.copy()
            finished[rows, columns] = adjusted
    return finished


def finish_resource_bytes(
    native_size_wh: tuple[int, int],
    output_size_wh: tuple[int, int],
    *,
    retained_material_bytes: int,
    pyramid_bytes: int,
    rebuild_clear: bool,
    projected: bool,
) -> int:
    """Bound additional working memory for a render or a Clear rebuild."""
    native_width, native_height = _dimensions(native_size_wh)
    output_width, output_height = _dimensions(output_size_wh)
    if any(
        type(value) is not int or value < 0 for value in (retained_material_bytes, pyramid_bytes)
    ):
        raise ProjectError("Finish material memory estimates must be nonnegative integer bytes")
    native_pixels, output_pixels = native_width * native_height, output_width * output_height
    # Worst case retains two scalar16 maps and one boolean native protection plane.
    native_operands = 5 * native_pixels
    # Output may need one owned RGB16 copy plus a projected float32 alpha plane.
    output = (6 + (4 if projected else 0)) * output_pixels
    # Active authored maps can overlap across the two effects. Rasterize one
    # at a time; the padded EDT/brush scratch is separate from the saved maps.
    authored_maps = 4 * native_pixels if projected else 0
    raster_scratch = 64 * (native_width + 2) * (native_height + 2) if rebuild_clear else 0
    axis_scratch = 64 * (native_width + output_width + output_height)
    strip_scratch = 256 * min(output_pixels, FINISH_BLOCK_PIXELS)
    return (
        native_operands
        + output
        + authored_maps
        + raster_scratch
        + axis_scratch
        + strip_scratch
        + retained_material_bytes
        + pyramid_bytes
    )
