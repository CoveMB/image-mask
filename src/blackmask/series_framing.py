"""Presentation-only, source-supported fixed-size series composition."""

from __future__ import annotations

import json
import math
import os
import stat
import sys
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from .library import StorageConfig
    from .result_finish import FinishGeometry, ResultFinish

import numpy as np
from PIL import Image

from .assets import pillow_mask_decode_bytes, saved_asset
from .cloud import (
    CloudOperands,
    CloudProjector,
    cloud_projection_bounds,
    cloud_projection_bytes,
    cloud_resource_bytes,
    cloud_visible,
)
from .framing import validate_presentation_size
from .mist import ROWS_PER_CHUNK, MistOperands, blend_mist_into_result, sample_mist_density
from .project import (
    ProjectError,
    _atomic_json,
    _json_bytes,
    _root,
    _validate_assets,
    check_space,
    digest,
    project_lock,
    read_project,
)
from .spatial_fade import (
    SpatialFadeOperands,
    _blend_background_channel,
    blend_background_float,
    spatial_fade_amount,
    uses_lit_fade_target,
)
from .stars import (
    STARS_ALGORITHM,
    STARS_TILE_SIZE,
    StarLockFootprints,
    StarsOperands,
    StarsResourceEstimate,
    StarsSettings,
    StarViewport,
    SubjectFilterBounds,
    blend_stars_into_result,
    estimate_stars_resources,
    particles_active,
    relief_active,
    star_lock_footprints,
    stars_active,
)
from .stars_relief import apply_native_relief, apply_projected_relief, project_relief_weights

METADATA_LIMIT = 16384


@dataclass(frozen=True)
class SeriesSettings:
    name: str = "Portrait series"
    output_width_px: int = 4000
    output_height_px: int = 5000
    side_margin_tenths_percent: int = 150
    minimum_vertical_margin_tenths_percent: int = 50

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def validate_series_settings(value: object) -> SeriesSettings:
    names = set(SeriesSettings().to_dict())
    if not isinstance(value, dict) or set(value) != names:
        raise ValueError(
            "Series settings require exactly name, output dimensions and margin fields"
        )
    name = value["name"]
    if not isinstance(name, str) or not 1 <= len(name) <= 80 or not name.strip():
        raise ValueError("Series name must contain 1–80 Unicode characters and not be blank")
    try:
        name.encode("utf-8")
    except UnicodeError as error:
        raise ValueError("Series name must be valid Unicode text") from error
    width, height = value["output_width_px"], value["output_height_px"]
    validate_presentation_size((width, height))
    side, vertical = (
        value["side_margin_tenths_percent"],
        value["minimum_vertical_margin_tenths_percent"],
    )
    if any(type(item) is not int or not 0 <= item <= 450 for item in (side, vertical)):
        raise ValueError("Series margins must be integer tenths of a percent from 0 to 450")
    return SeriesSettings(name, width, height, side, vertical)


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate series JSON key")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise ValueError("Nonfinite series JSON value")


def _parse_metadata(raw: bytes) -> object:
    if not isinstance(raw, bytes) or len(raw) > METADATA_LIMIT:
        raise ValueError("Series metadata exceeds 16384 bytes")
    try:
        return json.loads(
            raw.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_constant
        )
    except (UnicodeError, RecursionError) as error:
        raise ValueError("Series metadata must be bounded UTF-8 JSON") from error


def parse_series_preset(raw: bytes) -> SeriesSettings:
    value = _parse_metadata(raw)
    if not isinstance(value, dict) or set(value) != {
        "schema_version",
        "kind",
        *SeriesSettings().to_dict(),
    }:
        raise ValueError("Invalid portable series preset fields")
    if (
        type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or value["kind"] != "series-framing-preset"
    ):
        raise ValueError("Unsupported portable series preset schema/kind")
    return validate_series_settings(
        {key: item for key, item in value.items() if key not in {"schema_version", "kind"}}
    )


def portable_series_preset(settings: SeriesSettings) -> bytes:
    settings = validate_series_settings(settings.to_dict())
    return _json_bytes({"schema_version": 1, "kind": "series-framing-preset", **settings.to_dict()})


def _bounded_file(path: Path) -> bytes:
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise ValueError("Series preset symlink aliases are not allowed")
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Series preset must be a regular file")
        raw = stream.read(METADATA_LIMIT + 1)
    if len(raw) > METADATA_LIMIT:
        raise ValueError("Series metadata exceeds 16384 bytes")
    return raw


def read_series_preset_file(path: Path) -> SeriesSettings:
    return parse_series_preset(_bounded_file(path))


@dataclass(frozen=True)
class SeriesLayout:
    subject_bounds_xyxy: tuple[int, int, int, int]
    output_dimensions_wh: tuple[int, int]
    scale: float
    translation_xy: tuple[float, float]
    transformed_subject_bounds_xyxy: tuple[float, float, float, float]
    geometric_margins_lrtb_px: tuple[float, float, float, float]
    fit_reason: Literal["side-margins-matched", "height-limited", "saved-placement"]
    source_edge_contact: bool

    def to_dict(self) -> dict[str, object]:
        return json.loads(json.dumps(asdict(self), allow_nan=False))


def nonzero_alpha_bounds(alpha16: np.ndarray) -> tuple[int, int, int, int] | None:
    """Return complete half-open bounds, retaining even alpha1 samples."""
    if (
        not isinstance(alpha16, np.ndarray)
        or alpha16.dtype != np.uint16
        or alpha16.ndim != 2
        or min(alpha16.shape) < 1
    ):
        raise ValueError("Series layout requires a nonempty scalar uint16 mask")
    height, width = alpha16.shape
    x0, y0, x1, y1 = width, height, 0, 0
    for start in range(0, height, 64):
        positive = alpha16[start : start + 64] != 0
        columns = np.flatnonzero(positive.any(axis=0))
        rows = np.flatnonzero(positive.any(axis=1))
        if len(columns):
            x0, x1 = min(x0, int(columns[0])), max(x1, int(columns[-1]) + 1)
            y0, y1 = min(y0, start + int(rows[0])), max(y1, start + int(rows[-1]) + 1)
    return None if x1 == 0 else (x0, y0, x1, y1)


def compute_series_layout(alpha16: np.ndarray, settings: SeriesSettings) -> SeriesLayout:
    settings = validate_series_settings(settings.to_dict())
    bounds = nonzero_alpha_bounds(alpha16)
    if bounds is None:
        raise ValueError(
            "Series framing needs positive alpha; review the native mask before framing"
        )
    x0, y0, x1, y1 = bounds
    height, width = alpha16.shape
    output_width, output_height = settings.output_width_px, settings.output_height_px
    width_scale = (
        output_width * (1000 - 2 * settings.side_margin_tenths_percent) / (1000 * (x1 - x0))
    )
    height_scale = (
        output_height
        * (1000 - 2 * settings.minimum_vertical_margin_tenths_percent)
        / (1000 * (y1 - y0))
    )
    scale = min(width_scale, height_scale)
    left, top = (output_width - scale * (x1 - x0)) / 2, (output_height - scale * (y1 - y0)) / 2
    tx, ty = left - scale * x0, top - scale * y0
    if not all(math.isfinite(value) for value in (scale, tx, ty)) or scale <= 0:
        raise ValueError("Invalid series layout transform")
    return SeriesLayout(
        (x0, y0, x1, y1),
        (output_width, output_height),
        scale,
        (tx, ty),
        (left, top, output_width - left, output_height - top),
        (left, left, top, top),
        "height-limited" if height_scale < width_scale else "side-margins-matched",
        x0 == 0 or y0 == 0 or x1 == width or y1 == height,
    )


@dataclass(frozen=True)
class SamplingAxis:
    core_length: int
    output_start: int
    output_length: int
    ideal_start: float
    spacing: float
    padding_origin: int
    padded_extent: int
    box: tuple[float, float]
    maximum_output_phase_error: float
    coefficient_bytes: int


@dataclass(frozen=True)
class SeriesSamplingPlan:
    layout: SeriesLayout
    display_dimensions_wh: tuple[int, int]
    x: SamplingAxis
    y: SamplingAxis
    horizontal_first: bool
    identity: bool

    def to_dict(self) -> dict[str, object]:
        return json.loads(json.dumps(asdict(self), allow_nan=False))


def _sampling_axis(
    start: int, stop: int, scale: float, translation: float, extent: int, full_scale: float
) -> SamplingAxis:
    if (
        not all(math.isfinite(value) for value in (scale, translation, full_scale))
        or scale <= 0
        or start < 0
        or stop <= start
    ):
        raise ValueError("Invalid series sampling geometry")
    radius = 3 * max(1, scale)
    output_start = max(0, math.floor(scale * start + translation - radius))
    output_stop = min(extent, math.ceil(scale * stop + translation + radius))
    length = output_stop - output_start
    if length < 1:
        raise ValueError("Series sampling support does not intersect the output")
    ideal_start = (output_start - translation) / scale - start
    ideal_stop = (output_stop - translation) / scale - start
    support = 3 * max(1, 1 / scale)
    origin = math.floor(min(0, ideal_start - support)) - 1
    end = math.ceil(max(stop - start, ideal_stop + support)) + 1
    padded = end - origin
    if padded >= 2**31:
        raise ValueError("Series sampling exceeds Pillow integer bounds")
    box = (ideal_start - origin, ideal_stop - origin)
    first, last = (float(np.float32(value)) for value in box)
    spacing = float(np.float32(last - first)) / length
    if not math.isfinite(spacing) or spacing <= 0:
        raise ValueError("Series sampling source box lost its extent")
    effective_support = 3 * max(1, spacing)
    if (
        first + 0.5 * spacing - effective_support < 0
        or first + (length - 0.5) * spacing + effective_support > padded
    ):
        # The extra whole transparent sample protects float-box rounding too.
        raise ValueError("Series sampling lacks complete transparent filter support")
    kernel = 2 * math.ceil(effective_support) + 1
    coefficients = 8 * length * (kernel + 1)
    if kernel > (2**31 - 1) // 8 or 8 * length * kernel > 2**31 - 1:
        raise ValueError("Series coefficient allocation exceeds Pillow integer bounds")
    error = (
        max(
            abs(first + (i + 0.5) * spacing + origin - (ideal_start + (i + 0.5) / scale))
            for i in (0, length - 1)
        )
        * full_scale
    )
    if error > 1 / 64:
        raise ValueError("Series sampling exceeds 1/64 output-pixel phase error")
    return SamplingAxis(
        stop - start,
        output_start,
        length,
        ideal_start,
        1 / scale,
        origin,
        padded,
        box,
        error,
        coefficients,
    )


def series_sampling_plan(
    layout: SeriesLayout, *, display_dimensions_wh: tuple[int, int] | None = None
) -> SeriesSamplingPlan:
    width, height = validate_presentation_size(layout.output_dimensions_wh)
    display = (
        layout.output_dimensions_wh
        if display_dimensions_wh is None
        else validate_presentation_size(display_dimensions_wh)
    )
    if display_dimensions_wh is not None and max(display) > 1600:
        raise ValueError("Series preview long edge must not exceed 1600")
    x0, y0, x1, y1 = layout.subject_bounds_xyxy
    tx, ty = layout.translation_xy
    x = _sampling_axis(
        x0, x1, layout.scale * display[0] / width, tx * display[0] / width, display[0], layout.scale
    )
    y = _sampling_axis(
        y0,
        y1,
        layout.scale * display[1] / height,
        ty * display[1] / height,
        display[1],
        layout.scale,
    )
    horizontal_first = x.output_length * y.core_length <= y.output_length * x.core_length
    intermediate = (
        x.output_length * y.core_length if horizontal_first else y.output_length * x.core_length
    )
    if intermediate > sys.maxsize // 4:
        raise ValueError("Series sampling intermediate exceeds allocation bounds")
    identity = (
        display == layout.output_dimensions_wh
        and layout.scale == 1
        and tx.is_integer()
        and ty.is_integer()
    )
    return SeriesSamplingPlan(layout, display, x, y, horizontal_first, identity)


def estimate_series_resources(
    sampling: SeriesSamplingPlan,
    *,
    retained_native_bytes: int,
    transparent: bool,
    spatial_fade_pixels: int = 0,
    native_export_peak_bytes: int = 0,
    black_background: bool = False,
    background_light: bool = False,
    background_pattern: bool = False,
    mist_native_shape: tuple[int, int] | None = None,
    cloud_native_shape: tuple[int, int] | None = None,
    backdrop_selection: bool = False,
    stars_grouped_relief: bool = False,
    result_finish_bytes: int = 0,
) -> dict[str, int]:
    if (
        type(retained_native_bytes) is not int
        or retained_native_bytes < 0
        or type(transparent) is not bool
        or type(black_background) is not bool
        or type(background_light) is not bool
        or type(background_pattern) is not bool
        or type(backdrop_selection) is not bool
        or type(stars_grouped_relief) is not bool
        or type(spatial_fade_pixels) is not int
        or spatial_fade_pixels < 0
        or type(native_export_peak_bytes) is not int
        or native_export_peak_bytes < 0
        or type(result_finish_bytes) is not int
        or result_finish_bytes < 0
    ):
        raise ValueError("Invalid series resource inputs")
    x, y = sampling.x, sampling.y
    first, second = (x, y) if sampling.horizontal_first else (y, x)
    strip = min(64, max(first.output_length, second.core_length))
    intermediate = first.output_length * second.core_length
    scratch = max(
        12 * (first.padded_extent + first.output_length) * min(64, second.core_length)
        + 64 * first.core_length * min(64, second.core_length),
        12 * (second.padded_extent + second.output_length) * min(64, first.output_length),
    )
    coefficients = max(first.coefficient_bytes, second.coefficient_bytes) + 64 * strip
    width, height = sampling.display_dimensions_wh
    values = {
        "retained_native_bytes": retained_native_bytes,
        "output_rgb16_bytes": 6 * width * height,
        "output_rgba8_bytes": 4 * width * height if transparent else 0,
        "filtered_alpha_bytes": 4 * x.output_length * y.output_length,
        "scalar_intermediate_bytes": 4 * intermediate,
        "strip_transfer_and_native_scratch_bytes": scratch,
        "coefficient_bytes": coefficients,
        "row_and_allocator_headroom_bytes": 2 * 1024**2 + 64 * 256 * max(width, height),
    }
    if backdrop_selection:
        values["output_backdrop_selection_bytes"] = width * height
    if spatial_fade_pixels:
        values.update(
            native_spatial_amount_bytes=8 * spatial_fade_pixels,
            filtered_spatial_amount_bytes=4 * x.output_length * y.output_length,
            spatial_blend_tile_bytes=64 * max(width, height) * 128,
            spatial_transparent_rgba_bytes=4 * width * height if transparent else 0,
            spatial_target_rgb16_bytes=6 * width * height
            if black_background and not transparent
            else 0,
        )
    if background_light:
        values.update(
            background_light_base_rgb16_bytes=6 * width * height,
            background_light_strip_bytes=min(64, height) * width * 198,
        )
    if background_pattern:
        values.update(
            background_pattern_display_rgb16_bytes=6 * width * height,
            background_pattern_strip_bytes=min(64, height) * width * 192,
        )
    if mist_native_shape is not None:
        native_height, native_width = mist_native_shape
        values.update(
            native_mist_map_bytes=4 * native_height * native_width,
            mist_projection_bytes=min(ROWS_PER_CHUNK, height) * width * 288
            + (min(ROWS_PER_CHUNK, native_height) + 40) * native_width
            + 32 * (width + height),
        )
    if cloud_native_shape is not None:
        native_height, native_width = cloud_native_shape
        values.update(
            cloud_native_and_coverage_bytes=cloud_resource_bytes(
                native_width, native_height, rebuild_coverage=True
            ),
            cloud_projection_bytes=cloud_projection_bytes(width, height),
        )
    if stars_grouped_relief and not sampling.identity:
        values.update(_grouped_relief_resources(sampling))
    if result_finish_bytes:
        values["result_finish_bytes"] = result_finish_bytes
    series_peak = sum(value for key, value in values.items() if key != "output_rgba8_bytes")
    if native_export_peak_bytes:
        values["native_export_peak_bytes"] = native_export_peak_bytes
    values["estimated_peak_bytes"] = max(series_peak, native_export_peak_bytes)
    if values["estimated_peak_bytes"] > sys.maxsize:
        raise ValueError("Series sampling resource estimate exceeds allocation bounds")
    if result_finish_bytes and series_peak > 2 * 1024**3:
        raise ProjectError("Series with Result finishing exceeds the 2 GiB render estimate")
    return values


def _grouped_relief_resources(sampling: SeriesSamplingPlan) -> dict[str, int]:
    first, second = (
        (sampling.x, sampling.y) if sampling.horizontal_first else (sampling.y, sampling.x)
    )
    strip_width = min(64, first.output_length)
    strip_pixels = strip_width * second.output_length
    color_pixels = strip_width * min(STARS_TILE_SIZE, second.output_length)
    # The scalar baseline already owns one first pass and active resize transfer.
    # All three yielded strips, plus their predecessors during advancement, may
    # coexist. Clipping, indexing and transfer into RGB are additional to the
    # kernel's own normalized-colour/gain/weight scratch.
    return {
        "stars_extra_first_pass_bytes": 2 * 4 * first.output_length * second.core_length,
        "stars_yielded_strip_bytes": 6 * 4 * strip_pixels,
        "stars_color_transfer_bytes": 128 * color_pixels + 32 * 1024,
    }


@dataclass(frozen=True)
class SeriesStarsProjection:
    viewport: StarViewport
    subject_filter_bounds: SubjectFilterBounds | None
    estimate: StarsResourceEstimate


def _series_subject_bounds(sampling: SeriesSamplingPlan) -> SubjectFilterBounds | None:
    if sampling.identity:
        return None
    x0, y0, x1, y1 = sampling.layout.subject_bounds_xyxy
    width, height = sampling.display_dimensions_wh

    def axis_bounds(
        axis: SamplingAxis, start: int, stop: int, length: int
    ) -> tuple[np.ndarray, np.ndarray]:
        low, high = _subject_support_bounds(axis, start, stop)
        support_low = np.zeros(length, dtype=np.intp)
        support_high = np.zeros_like(support_low)
        output = slice(axis.output_start, axis.output_start + axis.output_length)
        np.clip(low, start, stop, out=support_low[output])
        np.clip(high, start, stop, out=support_high[output])
        return support_low, support_high

    x_low, x_high = axis_bounds(sampling.x, x0, x1, width)
    y_low, y_high = axis_bounds(sampling.y, y0, y1, height)
    return x_low, y_low, x_high, y_high


def preflight_series_stars(
    sampling: SeriesSamplingPlan,
    native_wh: tuple[int, int],
    settings: StarsSettings,
    *,
    algorithm: str = STARS_ALGORITHM,
    retained_bytes: int = 0,
    additional_native_bytes: int = 0,
    decode_protection: bool = True,
) -> SeriesStarsProjection:
    """Admit the actual validated layout before Stars decode, render or publication.

    The caller already has the full alpha for layout. Include separately held
    Stars allocations in additional_native_bytes; decode_protection charges
    both transient decode and the resulting native lock during rendering.
    """
    width, height = validate_presentation_size(sampling.display_dimensions_wh)
    full_width, full_height = sampling.layout.output_dimensions_wh
    scale = sampling.layout.scale
    tx, ty = sampling.layout.translation_xy
    x0, y0, x1, y1 = sampling.layout.subject_bounds_xyxy

    def axis(
        full: int, display: int, start: int, stop: int, translation: float
    ) -> tuple[float, float]:
        # The layout scale and full/display are rounded quotients of integer
        # dimensions. Compare those quotients before multiplying back by the
        # display extent (e.g. 1.025 * 1600 is just below 1640).
        if scale == full / display:
            centered = (full - scale * (stop - start)) / 2 - scale * start
            if translation == centered:
                # The planner centers the subject. On a native grid its two
                # edge coordinates give the exact origin, including half cells.
                return (start + stop - display) / 2, 1.0
            return -translation / scale, 1.0
        return -translation / scale, full / (display * scale)

    ox, sx = axis(full_width, width, x0, x1, tx)
    oy, sy = axis(full_height, height, y0, y1, ty)
    viewport = StarViewport((width, height), (ox, oy), (sx, sy))
    # Presentation dimensions are already <=32768/axis, so the shared 128
    # bytes/axis element bound is below 16 MiB before building filter columns.
    support = None
    baseline = estimate_series_resources(
        sampling, retained_native_bytes=retained_bytes, transparent=False
    )
    extra = additional_native_bytes
    if stars_active(settings):
        if decode_protection:
            pixels = native_wh[0] * native_wh[1]
            estimate_stars_resources(
                dict(settings, enabled=False),
                native_wh,
                viewport,
                retained_bytes=retained_bytes,
                additional_native_bytes=extra + pillow_mask_decode_bytes(native_wh, "L") + 2**20,
            )
            extra += pixels
        support = _series_subject_bounds(sampling)
        if relief_active(settings):
            if viewport.aligned:
                # A display-native preview keeps both the straight relieved crop
                # and its exact composed patch during ordinary scalar filtering.
                copies = 1 if sampling.identity else 2
                extra += copies * 6 * sampling.x.core_length * sampling.y.core_length
            else:
                extra += sum(_grouped_relief_resources(sampling).values())
    estimate = estimate_stars_resources(
        settings,
        native_wh,
        viewport,
        algorithm=algorithm,
        subject_filter_bounds=support,
        retained_bytes=baseline["estimated_peak_bytes"],
        additional_native_bytes=extra,
    )
    return SeriesStarsProjection(viewport, support, estimate)


def _resize_rows(core: np.ndarray, axis: SamplingAxis) -> np.ndarray:
    padded = np.zeros((core.shape[0], axis.padded_extent), np.float32)
    offset = -axis.padding_origin
    padded[:, offset : offset + axis.core_length] = core
    image = Image.fromarray(padded)
    del padded
    resized = None
    try:
        resized = image.resize(
            (axis.output_length, core.shape[0]),
            Image.Resampling.LANCZOS,
            box=(axis.box[0], 0, axis.box[1], core.shape[0]),
            reducing_gap=None,
        )
        return np.array(resized, dtype=np.float32)
    finally:
        image.close()
        if resized is not None:
            resized.close()


def _plane_tiles(
    foreground: np.ndarray,
    alpha16: np.ndarray,
    sampling: SeriesSamplingPlan,
    plane: int,
    weight16: np.ndarray | None,
    opacity: float,
    spatial_amount: np.ndarray | None = None,
) -> Iterator[tuple[slice, slice, np.ndarray]]:
    from .export import _foreground_contribution

    x0, y0, x1, y1 = sampling.layout.subject_bounds_xyxy
    foreground_core = foreground[y0:y1, x0:x1]
    alpha_core = alpha16[y0:y1, x0:x1]
    weight_core = None if weight16 is None else weight16[y0:y1, x0:x1]
    amount_core = None if spatial_amount is None else spatial_amount[y0:y1, x0:x1]
    if not sampling.horizontal_first:
        foreground_core = foreground_core.transpose(1, 0, 2)
        alpha_core = alpha_core.T
        weight_core = None if weight_core is None else weight_core.T
        amount_core = None if amount_core is None else amount_core.T
    first, second = (
        (sampling.x, sampling.y) if sampling.horizontal_first else (sampling.y, sampling.x)
    )
    intermediate = np.empty((second.core_length, first.output_length), np.float32)
    try:
        for start in range(0, second.core_length, 64):
            rows = slice(start, min(start + 64, second.core_length))
            if plane == -1:
                source = alpha_core[rows].astype(np.float64) / 65535
            elif plane == -2:
                if amount_core is None:
                    raise ValueError("Series amount sampling requires the combined native q field")
                source = alpha_core[rows].astype(np.float64) / 65535 * amount_core[rows]
            else:
                contribution = _foreground_contribution(
                    foreground_core[rows],
                    alpha_core[rows],
                    None if weight_core is None else weight_core[rows],
                    opacity,
                )
                source = contribution[..., plane]
            intermediate[rows] = _resize_rows(source, first)
            del source
            if plane >= 0:
                del contribution
        for start in range(0, first.output_length, 64):
            columns = slice(start, min(start + 64, first.output_length))
            tile = _resize_rows(intermediate[:, columns].T, second).T
            if sampling.horizontal_first:
                yield slice(0, second.output_length), columns, tile
            else:
                yield columns, slice(0, second.output_length), tile.T
    finally:
        del intermediate


def _rgb_plane_tiles(
    foreground: np.ndarray,
    alpha16: np.ndarray,
    sampling: SeriesSamplingPlan,
    weight16: np.ndarray | None,
    opacity: float,
    filtered_alpha: np.ndarray,
    stars: StarsOperands,
    viewport: StarViewport,
    footprints: StarLockFootprints,
) -> Iterator[tuple[slice, slice, np.ndarray]]:
    planes = [
        _plane_tiles(foreground, alpha16, sampling, channel, weight16, opacity)
        for channel in range(3)
    ]
    for strips in zip(*planes, strict=True):
        rows, cols, _ = strips[0]
        if any((r, c) != (rows, cols) for r, c, _ in strips[1:]):
            raise ProjectError("Series RGB sampling strip bounds disagree")
        for top in range(rows.start, rows.stop, STARS_TILE_SIZE):
            for left in range(cols.start, cols.stop, STARS_TILE_SIZE):
                bottom, right = (
                    min(rows.stop, top + STARS_TILE_SIZE),
                    min(cols.stop, left + STARS_TILE_SIZE),
                )
                r, c = slice(top, bottom), slice(left, right)
                local = (
                    slice(top - rows.start, bottom - rows.start),
                    slice(left - cols.start, right - cols.start),
                )
                alpha = filtered_alpha[r, c].astype(np.float64)
                ceiling = alpha * 65535
                rgb = np.empty((*alpha.shape, 3), dtype=np.float64)
                for channel, (_, _, raw) in enumerate(strips):
                    if not np.isfinite(raw[local]).all():
                        raise ValueError("Nonfinite series colour samples")
                    np.clip(raw[local], 0, ceiling, out=rgb[..., channel])
                bounds = (
                    left + sampling.x.output_start,
                    top + sampling.y.output_start,
                    right + sampling.x.output_start,
                    bottom + sampling.y.output_start,
                )
                weights = project_relief_weights(stars, viewport, bounds)
                relief = stars.settings["relief"]
                changing = (alpha > 0) & (
                    relief["lift_ev"] * weights[0] != relief["shade_ev"] * weights[1]
                )
                if changing.any():
                    blocked = footprints.blocked(stars.protection, bounds, candidates=changing)
                    changing &= ~blocked
                    if changing.any():
                        straight = np.zeros_like(rgb)
                        straight[changing] = rgb[changing] / ceiling[changing, None]
                        adjusted = apply_projected_relief(
                            straight, weights, alpha, blocked, stars.settings
                        )
                        # Re-premultiply only changed samples: a round-trip division
                        # on a bypass could move a floating tie by one output code.
                        changing &= np.any(adjusted != straight, axis=2)
                        rgb[changing] = adjusted[changing] * ceiling[changing, None]
                yield r, c, rgb


def _subject_support_bounds(
    axis: SamplingAxis, origin: int, extent: int, *, full_length: int | None = None
) -> tuple[np.ndarray, np.ndarray]:
    first, last = (float(np.float32(value)) for value in axis.box)
    spacing = float(np.float32(last - first)) / axis.output_length
    indexes = (
        np.arange(axis.output_length)
        if full_length is None
        else np.arange(full_length) - axis.output_start
    )
    centers = first + (indexes + 0.5) * spacing + axis.padding_origin + origin
    radius = 3 * max(1, spacing)
    # Include all pixel centres on either filter boundary as well as inside it.
    low = np.ceil(centers - radius - 0.5).astype(np.intp)
    high = np.floor(centers + radius + 0.5).astype(np.intp)
    return np.clip(low, 0, extent), np.clip(high, 0, extent)


def _series_finish_geometry(
    sampling: SeriesSamplingPlan, native_wh: tuple[int, int]
) -> FinishGeometry:
    from .result_finish import FinishGeometry, native_finish_geometry

    output_width, output_height = sampling.display_dimensions_wh
    tx, ty = sampling.layout.translation_xy
    if sampling.identity:
        x, y = -int(tx), -int(ty)
        return native_finish_geometry(native_wh, (x, y, x + output_width, y + output_height))
    x0, y0, _, _ = sampling.layout.subject_bounds_xyxy
    full_width, full_height = sampling.layout.output_dimensions_wh
    selected_x = (2 * np.arange(output_width) + 1) * full_width // (2 * output_width)
    selected_y = (2 * np.arange(output_height) + 1) * full_height // (2 * output_height)
    scale = sampling.layout.scale
    native_x = (selected_x + 0.5 - tx) / scale
    native_y = (selected_y + 0.5 - ty) / scale
    return FinishGeometry(
        native_wh,
        native_x,
        native_y,
        (sampling.x.spacing, sampling.y.spacing),
        (
            _subject_support_bounds(sampling.x, x0, native_wh[0], full_length=output_width),
            _subject_support_bounds(sampling.y, y0, native_wh[1], full_length=output_height),
        ),
    )


def _bilinear_mist_clear(
    clear16: np.ndarray, native_x: np.ndarray, native_y: np.ndarray
) -> np.ndarray:
    height, width = clear16.shape
    x = np.clip(native_x - 0.5, 0, width - 1)
    y = np.clip(native_y - 0.5, 0, height - 1)
    left = x.astype(np.intp)[None, :]
    top = y.astype(np.intp)[:, None]
    right, bottom = np.minimum(left + 1, width - 1), np.minimum(top + 1, height - 1)
    wx, wy = x[None, :] - left, y[:, None] - top
    upper = clear16[top, left] * (1 - wx) + clear16[top, right] * wx
    lower = clear16[bottom, left] * (1 - wx) + clear16[bottom, right] * wx
    clear = np.rint(upper * (1 - wy) + lower * wy).astype(np.uint16)
    nearest = clear16[top + (wy >= 0.5), left + (wx >= 0.5)]
    clear[nearest == 65535] = 65535
    return clear


def _apply_series_mist(
    result: np.ndarray, sampling: SeriesSamplingPlan, mist: MistOperands | None
) -> np.ndarray:
    if mist is None:
        return result
    height, width = result.shape[:2]
    native_height, native_width = mist.clear16.shape
    full_width, full_height = sampling.layout.output_dimensions_wh
    scale = sampling.layout.scale
    tx, ty = sampling.layout.translation_xy
    unit_translation = scale == 1 and tx.is_integer() and ty.is_integer()
    full_x = (2 * np.arange(width) + 1) * full_width // (2 * width)
    full_y = (2 * np.arange(height) + 1) * full_height // (2 * height)
    native_x = (full_x.astype(np.float64) + 0.5 - tx) / scale
    footprint = max(1.0, full_width / (width * scale), full_height / (height * scale))
    if unit_translation:
        xi = full_x - int(tx)
        in_x = (xi >= 0) & (xi < native_width)
        clip_x = np.clip(xi, 0, native_width - 1)
    if not sampling.identity:
        core_x, core_y, _, _ = sampling.layout.subject_bounds_xyxy
        x_lo, x_hi = _subject_support_bounds(sampling.x, core_x, native_width)
        y_lo, y_hi = _subject_support_bounds(sampling.y, core_y, native_height)
        output_columns = slice(
            sampling.x.output_start, sampling.x.output_start + sampling.x.output_length
        )
        prev_bounds = None
        prefix = np.zeros(native_width + 1, dtype=np.intp)
    for start in range(0, height, ROWS_PER_CHUNK):
        stop = min(start + ROWS_PER_CHUNK, height)
        native_y = (full_y[start:stop].astype(np.float64) + 0.5 - ty) / scale
        if unit_translation:
            yi = full_y[start:stop] - int(ty)
            in_y = (yi >= 0) & (yi < native_height)
            clip_y = np.clip(yi, 0, native_height - 1)
            density = mist.density16[np.ix_(clip_y, clip_x)]
            clear = mist.clear16[np.ix_(clip_y, clip_x)]
            exterior = ~(in_y[:, None] & in_x[None, :])
            if exterior.any():
                x, y = np.broadcast_arrays(native_x[None, :], native_y[:, None])
                density[exterior] = sample_mist_density(
                    mist.settings,
                    (native_width, native_height),
                    x[exterior],
                    y[exterior],
                    footprint,
                )
        else:
            density = sample_mist_density(
                mist.settings,
                (native_width, native_height),
                native_x[None, :],
                native_y[:, None],
                footprint,
            )
            clear = _bilinear_mist_clear(mist.clear16, native_x, native_y)
        if not sampling.identity:
            support_start = sampling.y.output_start
            support_stop = support_start + sampling.y.output_length
            for row in range(max(start, support_start), min(stop, support_stop)):
                low, high = int(y_lo[row - support_start]), int(y_hi[row - support_start])
                if (low, high) != prev_bounds:
                    # A column prefix answers all horizontal rectangle queries for
                    # this row. Scan source rows in strips even for deep minification.
                    covered = np.zeros(native_width, dtype=np.bool_)
                    for bottom in range(low, high, ROWS_PER_CHUNK):
                        covered |= (
                            mist.clear16[bottom : min(high, bottom + ROWS_PER_CHUNK)] == 65535
                        ).any(axis=0)
                    np.cumsum(covered, dtype=np.intp, out=prefix[1:])
                    prev_bounds = (low, high)
                interval = clear[row - start, output_columns]
                interval[prefix[x_hi] > prefix[x_lo]] = 65535
        blend_mist_into_result(result[start:stop], density, clear, mist.settings)
    return result


def _cloud_series_axes(
    sampling: SeriesSamplingPlan,
) -> tuple[np.ndarray, np.ndarray, tuple[float, float]]:
    width, height = sampling.display_dimensions_wh
    full_width, full_height = sampling.layout.output_dimensions_wh
    scale = sampling.layout.scale
    tx, ty = sampling.layout.translation_xy
    source_dx, source_dy = full_width / (width * scale), full_height / (height * scale)
    native_x = (np.arange(width) + 0.5) * source_dx - tx / scale
    native_y = (np.arange(height) + 0.5) * source_dy - ty / scale
    return native_x, native_y, (max(1, source_dx), max(1, source_dy))


def validate_series_cloud_work(
    sampling: SeriesSamplingPlan, native_wh: tuple[int, int], settings: dict[str, Any]
) -> None:
    if cloud_visible(settings):
        cloud_projection_bounds(settings, native_wh, *_cloud_series_axes(sampling))


def _apply_series_atmosphere(
    result: np.ndarray,
    sampling: SeriesSamplingPlan,
    cloud: CloudOperands | None,
    mist: MistOperands | None,
    subject_filter_bounds: SubjectFilterBounds | None = None,
) -> np.ndarray:
    if cloud is not None:
        native_x, native_y, footprint = _cloud_series_axes(sampling)
        support = (
            subject_filter_bounds
            if subject_filter_bounds is not None
            else _series_subject_bounds(sampling)
        )
        CloudProjector(cloud).blend(
            result,
            native_x,
            native_y,
            footprint,
            subject_support_xyxy=support,
        )
    return _apply_series_mist(result, sampling, mist)


def _subject_tiles(shape: tuple[int, ...]) -> Iterator[tuple[slice, slice]]:
    for top in range(0, shape[0], 64):
        for left in range(0, shape[1], STARS_TILE_SIZE):
            yield slice(top, top + 64), slice(left, left + STARS_TILE_SIZE)


def _compose_aligned_subject(
    destination: np.ndarray,
    shown: np.ndarray,
    foreground: np.ndarray,
    alpha16: np.ndarray,
    weight16: np.ndarray | None,
    opacity: float,
    spatial_amount: np.ndarray | None,
    target: np.ndarray | None,
    transparent: bool,
    backdrop_only: np.ndarray | None,
) -> None:
    from .export import _foreground_contribution

    for region in _subject_tiles(alpha16.shape):
        alpha = alpha16[region].astype(np.float64) / 65535
        if backdrop_only is not None:
            backdrop_only[region] = alpha == 0
        if spatial_amount is not None and target is not None:
            contribution = (
                blend_background_float(foreground[region], target[region], spatial_amount[region])
                * alpha[..., None]
            )
        else:
            contribution = _foreground_contribution(
                foreground[region],
                alpha16[region],
                None if weight16 is None else weight16[region],
                opacity,
            )
        output = destination[region]
        if transparent:
            output[..., 3] = np.rint(alpha * 255).astype(np.uint8)
            np.divide(contribution, alpha[..., None], out=contribution, where=alpha[..., None] > 0)
            output[..., :3] = np.rint(contribution / 257).astype(np.uint8)
            output[output[..., 3] == 0, :3] = 0
        else:
            output[:] = np.rint(
                contribution + shown[region].astype(np.float64) * (1 - alpha[..., None])
            ).astype(np.uint16)


def render_series(
    foreground: np.ndarray,
    alpha16: np.ndarray,
    sampling: SeriesSamplingPlan,
    *,
    weight16: np.ndarray | None = None,
    opacity: float = 0,
    background_settings: dict[str, Any] | None = None,
    background_light_settings: dict[str, Any] | None = None,
    background_pattern_settings: dict[str, Any] | None = None,
    transparent: bool = False,
    spatial_fade: SpatialFadeOperands | None = None,
    black_background: bool = False,
    mist: MistOperands | None = None,
    cloud: CloudOperands | None = None,
    backdrop_only: np.ndarray | None = None,
    stars: StarsOperands | None = None,
    finish: ResultFinish | None = None,
) -> np.ndarray:
    """Render the selected native foreground and alpha into the validated series layout.

    Active Result Stars must share the selected alpha16 array or an identical
    native view (same data pointer, shape and strides). Detached copies, even
    equal copies, cannot establish this single authoritative alpha operand.
    """
    from .background import LEGACY_BACKGROUND, make_background, sample_background
    from .background_light import (
        combine_background_light,
        sample_background_light,
        validate_background_light,
    )
    from .background_pattern import (
        combine_background_pattern,
        normalize_background_pattern,
        pattern_visible,
        sample_background_pattern,
    )
    from .export import _foreground_contribution, loaded_finish_bytes, result_finish_enabled

    if (
        type(transparent) is not bool
        or type(black_background) is not bool
        or not isinstance(foreground, np.ndarray)
        or foreground.dtype != np.uint16
        or foreground.ndim != 3
        or foreground.shape[2] != 3
        or alpha16.dtype != np.uint16
        or alpha16.shape != foreground.shape[:2]
    ):
        raise ValueError("Series rendering requires aligned saved RGB16 and alpha16")
    if weight16 is not None and (weight16.dtype != np.uint16 or weight16.shape != alpha16.shape):
        raise ValueError("Series shading requires aligned W16")
    if backdrop_only is not None and (
        transparent
        or black_background
        or backdrop_only.dtype != np.bool_
        or backdrop_only.shape != sampling.display_dimensions_wh[::-1]
        or not backdrop_only.flags.writeable
    ):
        raise ValueError("Series backdrop selection requires an aligned writable Result plane")
    if mist is not None:
        if (
            transparent
            or black_background
            or not mist.settings["enabled"]
            or not mist.settings["density"]
        ):
            mist = None
        elif mist.density16.shape != alpha16.shape or mist.clear16.shape != alpha16.shape:
            raise ValueError("Series Mist requires aligned native scalar16 maps")
    if background_light_settings is not None:
        validate_background_light(
            background_light_settings, foreground.shape[1], foreground.shape[0]
        )
    if cloud is not None:
        if transparent or black_background or not cloud_visible(cloud.settings):
            cloud = None
        elif cloud.clear16.shape != alpha16.shape or cloud.native_size_wh != (
            foreground.shape[1],
            foreground.shape[0],
        ):
            raise ValueError("Series Cloud requires aligned full-native maps")
    light_enabled = bool(
        background_light_settings is not None
        and background_light_settings["enabled"]
        and background_light_settings["brightness"] != 0
        and background_light_settings["color_srgb"].upper() != "#000000"
        and not transparent
        and not black_background
    )
    native_wh = (foreground.shape[1], foreground.shape[0])
    if transparent or black_background or not result_finish_enabled(finish):
        finish = None
    pattern = (
        normalize_background_pattern(background_pattern_settings, *native_wh)
        if background_pattern_settings is not None and not (transparent or black_background)
        else None
    )
    if pattern is not None and not pattern_visible(pattern):
        pattern = None
    if sampling != series_sampling_plan(
        sampling.layout,
        display_dimensions_wh=None
        if sampling.display_dimensions_wh == sampling.layout.output_dimensions_wh
        else sampling.display_dimensions_wh,
    ):
        raise ValueError("Invalid series sampling plan")
    if (
        compute_series_layout(alpha16, SeriesSettings()).subject_bounds_xyxy
        != sampling.layout.subject_bounds_xyxy
    ):
        raise ValueError("Series sampling mask bounds are stale")
    projection = None
    if stars is not None and not (transparent or black_background) and stars_active(stars.settings):
        if stars.size_wh != native_wh or stars.native_size_wh != native_wh:
            raise ProjectError("Series Stars requires full native operands")
        stars.validate_alpha_view(alpha16)
        projection = preflight_series_stars(
            sampling,
            native_wh,
            stars.settings,
            algorithm=stars.algorithm,
            retained_bytes=foreground.nbytes + alpha16.nbytes,
            decode_protection=False,
            additional_native_bytes=stars.protection.nbytes,
        )
    else:
        stars = None
    if cloud is not None:
        validate_series_cloud_work(sampling, native_wh, cloud.settings)
    _foreground_contribution(
        foreground[:1, :1], alpha16[:1, :1], None if weight16 is None else weight16[:1, :1], opacity
    )
    active_spatial = (
        spatial_fade is not None
        and spatial_fade.record["enabled"]
        and not spatial_fade.record["stale"]
    )
    if active_spatial and opacity != 0:
        raise ValueError("Spatial fade and inward shading are mutually exclusive")
    estimate_series_resources(
        sampling,
        retained_native_bytes=foreground.nbytes
        + alpha16.nbytes
        + (0 if weight16 is None else weight16.nbytes)
        + (
            spatial_fade.weight16.nbytes
            + spatial_fade.protection.nbytes
            + (0 if spatial_fade.reduction16 is None else spatial_fade.reduction16.nbytes)
            if active_spatial and spatial_fade is not None
            else 0
        ),
        transparent=transparent,
        black_background=black_background,
        background_light=light_enabled,
        background_pattern=pattern is not None,
        spatial_fade_pixels=alpha16.size if active_spatial else 0,
        mist_native_shape=(alpha16.shape[0], alpha16.shape[1]) if mist is not None else None,
        cloud_native_shape=(alpha16.shape[0], alpha16.shape[1]) if cloud is not None else None,
        backdrop_selection=backdrop_only is not None,
        stars_grouped_relief=stars is not None
        and projection is not None
        and not projection.viewport.aligned
        and relief_active(stars.settings),
        result_finish_bytes=loaded_finish_bytes(
            finish, native_wh, sampling.display_dimensions_wh, projected=not sampling.identity
        ),
    )
    if backdrop_only is not None:
        backdrop_only.fill(True)
    native_amount = (
        spatial_fade_amount(foreground, alpha16, spatial_fade)
        if active_spatial and spatial_fade is not None
        else None
    )
    if native_amount is not None and not native_amount.any():
        native_amount = None
    width, height = sampling.display_dimensions_wh
    settings = LEGACY_BACKGROUND if background_settings is None else background_settings
    if transparent:
        result = np.zeros((height, width, 4), np.uint8)
    elif black_background:
        result = np.zeros((height, width, 3), np.uint16)
    elif sampling.display_dimensions_wh == sampling.layout.output_dimensions_wh:
        result = make_background((height, width), settings)
    else:
        output_width, output_height = sampling.layout.output_dimensions_wh
        result = sample_background((output_height, output_width), settings, (width, height))
    target = None
    if native_amount is not None:
        if not transparent and not black_background:
            target = result
        elif sampling.display_dimensions_wh == sampling.layout.output_dimensions_wh:
            target = make_background((height, width), settings)
        else:
            output_width, output_height = sampling.layout.output_dimensions_wh
            target = sample_background((output_height, output_width), settings, (width, height))
    if light_enabled or pattern is not None:
        output_width, output_height = sampling.layout.output_dimensions_wh
        full_x = (2 * np.arange(width) + 1) * output_width // (2 * width)
        full_y = (2 * np.arange(height) + 1) * output_height // (2 * height)
        scale = sampling.layout.scale
        tx, ty = sampling.layout.translation_xy
        native_x = (full_x.astype(np.float64) + 0.5 - tx) / scale - 0.5
        lit_target = (
            target is not None
            and spatial_fade is not None
            and uses_lit_fade_target(spatial_fade.record)
        )
        if target is result and (pattern is not None or not lit_target):
            result = result.copy()
        for start in range(0, height, 64):
            rows = slice(start, start + 64)
            native_y = (full_y[rows].astype(np.float64) + 0.5 - ty) / scale - 0.5
            grid_x, grid_y = np.broadcast_arrays(native_x[None, :], native_y[:, None])
            if light_enabled and background_light_settings is not None:
                light = sample_background_light(
                    alpha16.shape, background_light_settings, grid_x, grid_y
                )
                result[rows] = combine_background_light(result[rows], light, enabled=True)
                if lit_target and target is not result:
                    assert target is not None
                    target[rows] = result[rows]
            if pattern is not None:
                pattern_weight = sample_background_pattern(pattern, native_wh, grid_x, grid_y)
                result[rows] = combine_background_pattern(result[rows], pattern_weight, pattern)
    x, y = sampling.x, sampling.y
    x0, y0, x1, y1 = sampling.layout.subject_bounds_xyxy

    def finish_result(coverage: np.ndarray | None) -> np.ndarray:
        _apply_series_atmosphere(
            result,
            sampling,
            cloud,
            mist,
            None if projection is None else projection.subject_filter_bounds,
        )
        if stars is not None and projection is not None and particles_active(stars.settings):
            blend_stars_into_result(
                result,
                stars,
                projection.viewport,
                subject_filter_bounds=projection.subject_filter_bounds,
            )
        if finish is not None:
            from .result_finish import apply_result_finish

            surface, grain, protection = finish
            assert coverage is not None and protection is not None
            return apply_result_finish(
                result,
                coverage,
                _series_finish_geometry(sampling, native_wh),
                protection=protection,
                surface=surface,
                grain=grain,
            )
        return result

    aligned_relief = (
        stars is not None
        and projection is not None
        and projection.viewport.aligned
        and relief_active(stars.settings)
    )
    native_patch = None
    native_core = foreground[y0:y1, x0:x1]
    selected_core = native_core
    if sampling.identity or aligned_relief:
        shift_x, shift_y = (int(v) for v in sampling.layout.translation_xy)
        if aligned_relief and stars is not None and projection is not None:
            shift_x, shift_y = (-int(v) for v in projection.viewport.native_origin_xy)
            selected_core = apply_native_relief(native_core, stars.crop(x0, y0, x1, y1))
        if sampling.identity or selected_core is not native_core:
            output_region = slice(y0 + shift_y, y1 + shift_y), slice(x0 + shift_x, x1 + shift_x)
            shown_core = result[output_region]
            # An enlarged series preview may land exactly on the native grid.
            # Keep the ordinary scalar renderer's bypass bytes in that case and
            # substitute only genuinely changed native relief samples before atmosphere.
            if not sampling.identity:
                native_patch = np.empty_like(selected_core)
            _compose_aligned_subject(
                shown_core if native_patch is None else native_patch,
                shown_core,
                selected_core,
                alpha16[y0:y1, x0:x1],
                None if weight16 is None else weight16[y0:y1, x0:x1],
                opacity,
                None if native_amount is None else native_amount[y0:y1, x0:x1],
                None if target is None else target[output_region],
                transparent,
                None
                if backdrop_only is None or not sampling.identity
                else backdrop_only[output_region],
            )
        if sampling.identity:
            coverage = None
            if finish is not None:
                coverage = np.zeros((height, width), dtype=np.uint16)
                coverage[output_region] = alpha16[y0:y1, x0:x1]
            return finish_result(coverage)
    alpha = np.empty((y.output_length, x.output_length), np.float32)
    for rows, columns, tile in _plane_tiles(foreground, alpha16, sampling, -1, weight16, opacity):
        if not np.isfinite(tile).all():
            raise ValueError("Nonfinite series alpha samples")
        alpha[rows, columns] = np.clip(tile, 0, 1)
        if backdrop_only is not None:
            target_rows = slice(rows.start + y.output_start, rows.stop + y.output_start)
            target_columns = slice(columns.start + x.output_start, columns.stop + x.output_start)
            backdrop_only[target_rows, target_columns] = alpha[rows, columns] == 0
    filtered_amount = None
    if native_amount is not None:
        filtered_amount = np.empty_like(alpha)
        for rows, columns, tile in _plane_tiles(
            foreground, alpha16, sampling, -2, weight16, opacity, native_amount
        ):
            if not np.isfinite(tile).all():
                raise ValueError("Nonfinite series spatial amount samples")
            filtered_amount[rows, columns] = np.clip(tile, 0, alpha[rows, columns])
        native_amount = None
    if transparent:
        for start in range(0, y.output_length, 64):
            stop = min(start + 64, y.output_length)
            result[
                y.output_start + start : y.output_start + stop,
                x.output_start : x.output_start + x.output_length,
                3,
            ] = np.rint(alpha[start:stop].astype(np.float64) * 255).astype(np.uint8)

    def contributions() -> Iterator[tuple[int, slice, slice, np.ndarray, np.ndarray]]:
        if (
            stars is not None
            and projection is not None
            and not aligned_relief
            and relief_active(stars.settings)
        ):
            footprints = star_lock_footprints(
                native_wh,
                projection.viewport,
                subject_filter_bounds=projection.subject_filter_bounds,
            )
            for rows, columns, rgb in _rgb_plane_tiles(
                foreground,
                alpha16,
                sampling,
                weight16,
                opacity,
                alpha,
                stars,
                projection.viewport,
                footprints,
            ):
                bounded_alpha = alpha[rows, columns].astype(np.float64)
                for channel in range(3):
                    yield channel, rows, columns, rgb[..., channel], bounded_alpha
        else:
            for channel in range(3):
                for rows, columns, tile in _plane_tiles(
                    foreground, alpha16, sampling, channel, weight16, opacity
                ):
                    if not np.isfinite(tile).all():
                        raise ValueError("Nonfinite series colour samples")
                    bounded_alpha = alpha[rows, columns].astype(np.float64)
                    clipped = np.clip(tile.astype(np.float64), 0, 65535 * bounded_alpha)
                    yield channel, rows, columns, clipped, bounded_alpha

    for channel, rows, columns, contribution, bounded_alpha in contributions():
        target_rows = slice(rows.start + y.output_start, rows.stop + y.output_start)
        target_columns = slice(columns.start + x.output_start, columns.stop + x.output_start)
        if filtered_amount is not None and target is not None:
            ratio = np.divide(
                filtered_amount[rows, columns].astype(np.float64),
                bounded_alpha,
                out=np.zeros_like(bounded_alpha),
                where=bounded_alpha > 0,
            )
            straight = np.divide(
                contribution,
                bounded_alpha,
                out=np.zeros_like(contribution),
                where=bounded_alpha > 0,
            )
            faded = _blend_background_channel(
                straight, target[target_rows, target_columns, channel], ratio
            )
            if transparent:
                result[target_rows, target_columns, channel] = np.rint(faded / 257).astype(np.uint8)
                continue
            else:
                changed = ratio != 0
                contribution[changed] = faded[changed] * bounded_alpha[changed]
        if transparent:
            np.divide(contribution, bounded_alpha, out=contribution, where=bounded_alpha > 0)
            result[target_rows, target_columns, channel] = np.rint(contribution / 257).astype(
                np.uint8
            )
        else:
            backdrop = result[target_rows, target_columns, channel].astype(np.float64)
            result[target_rows, target_columns, channel] = np.rint(
                contribution + backdrop * (1 - bounded_alpha)
            ).astype(np.uint16)
    if transparent:
        for start in range(0, height, 64):
            rgba_rows = result[start : start + 64]
            rgba_rows[rgba_rows[..., 3] == 0, :3] = 0
    if native_patch is not None:
        for region in _subject_tiles(native_core.shape):
            changed = np.any(selected_core[region] != native_core[region], axis=2)
            np.copyto(shown_core[region], native_patch[region], where=changed[..., None])
    coverage = None
    if finish is not None:
        coverage = np.zeros((height, width), dtype=np.float32)
        coverage[
            y.output_start : y.output_start + y.output_length,
            x.output_start : x.output_start + x.output_length,
        ] = alpha
    return finish_result(coverage)


def read_series_settings(
    project: Path, developed_id: str, source_size: tuple[int, int]
) -> tuple[SeriesSettings, str | None]:
    """Read an optional source-bound snapshot without modifying the project."""
    path = saved_asset(_root(project), "series-framing.json")
    try:
        raw = _bounded_file(path)
    except FileNotFoundError:
        return SeriesSettings(), None
    try:
        value = _parse_metadata(raw)
        if (
            not isinstance(value, dict)
            or set(value) != {"schema_version", "developed_id", "source_dimensions_wh", "settings"}
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 2
            or value["developed_id"] != developed_id
            or not isinstance(value["source_dimensions_wh"], list)
            or any(type(item) is not int for item in value["source_dimensions_wh"])
            or value["source_dimensions_wh"] != list(source_size)
        ):
            raise ValueError("Wrong series schema, source identity or dimensions")
        return validate_series_settings(value["settings"]), digest(raw)
    except (ValueError, TypeError, KeyError) as error:
        raise ProjectError(
            f"Invalid series-framing.json; preserve it for explicit recovery: {error}"
        ) from error


class SeriesSaveUncertain(ProjectError):
    """Visible settings must be reloaded after uncertain post-replace durability."""

    def __init__(self, visible: dict[str, object]):
        self.visible = {**visible, "series_reload_required": True}
        super().__init__(
            "Series save durability unconfirmed; visible series-framing.json may have changed. Keep edits and Reload saved series settings before saving again."
        )


def save_series_settings(
    project: Path,
    value: dict[str, object],
    *,
    expected_digest: str | None,
    expected_developed_id: str,
    storage_config: StorageConfig | None = None,
) -> dict[str, object]:
    """Explicit source-bound raw-byte CAS under the canonical project writer lock."""
    if expected_digest is not None and (
        not isinstance(expected_digest, str)
        or len(expected_digest) != 64
        or any(character not in "0123456789abcdef" for character in expected_digest)
    ):
        raise ProjectError("Expected series digest must be SHA-256 or null for an absent preset")
    settings = validate_series_settings(value)
    from .collection_context import validate_edit_target

    project = _root(project)
    validate_edit_target(project, storage_config)
    with project_lock(project):
        source_bytes = saved_asset(project, "source.json").read_bytes()
        state = read_project(project, validate_drafts=False)
        if state["developed_id"] != expected_developed_id:
            raise ProjectError("Stale series source identity; reload the photo")
        source, _ = _validate_assets(project, state, validate_drafts=False)
        source_size = (source.shape[1], source.shape[0])
        del source
        previous, previous_digest = read_series_settings(
            project, expected_developed_id, source_size
        )
        if previous_digest != expected_digest:
            raise ProjectError("Stale series settings; Reload saved series settings before saving")
        if previous_digest is not None and previous == settings:
            return {"series_settings": settings.to_dict(), "series_digest": previous_digest}
        envelope = {
            "schema_version": 2,
            "developed_id": expected_developed_id,
            "source_dimensions_wh": list(source_size),
            "settings": settings.to_dict(),
        }

        def unchanged() -> None:
            if saved_asset(project, "source.json").read_bytes() != source_bytes:
                raise ProjectError("Stale series source before publication")
            if (
                read_project(project, validate_drafts=False)["developed_id"]
                != expected_developed_id
            ):
                raise ProjectError("Stale series master before publication")
            if (
                read_series_settings(project, expected_developed_id, source_size)[1]
                != previous_digest
            ):
                raise ProjectError("Stale series settings before publication")

        check_space(project, 1024**2)
        try:
            _atomic_json(
                saved_asset(project, "series-framing.json"),
                envelope,
                validate_before_replace=unchanged,
            )
        except (OSError, ValueError) as error:
            try:
                visible, visible_digest = read_series_settings(
                    project, expected_developed_id, source_size
                )
            except (ProjectError, OSError):
                observed: dict[str, object] = {"series_settings": None, "series_digest": None}
            else:
                if visible_digest == previous_digest:
                    raise ProjectError(
                        f"Series save failed; saved settings unchanged: {error}"
                    ) from error
                observed = {"series_settings": visible.to_dict(), "series_digest": visible_digest}
            raise SeriesSaveUncertain(observed) from error
        return {
            "series_settings": settings.to_dict(),
            "series_digest": digest(_json_bytes(envelope)),
        }
