"""Native selective Rim light geometry and straight RGB16 gain."""

import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Literal, TypedDict

import numpy as np
from numpy.typing import NDArray
from scipy.ndimage import distance_transform_edt, gaussian_filter

from .exposure import linear_to_rgb16, srgb_to_linear
from .guidance import (
    NativeBox,
    RegionPart,
    _region_parts,
    feathered_support16,
    rasterize_region_parts,
    validate_guides,
)
from .project import ProjectError

RIM_ALGORITHM = "linear-srgb-selective-rim-v1"
RIM_TILE_SIZE = 256
RIM_MAX_VISITS = 100_000_000
RIM_MAX_EXTRA_BYTES = 512 * 2**20
_MAX_WIDTH = 64
_MAX_STROKES = 8
_MAX_POINTS = 1024
_MAX_RADIUS = 128
# Covers simultaneously live float, integer and boolean windows, including
# SciPy transform indices, brush projection grids and NumPy conversion buffers.
_SCRATCH_BYTES_PER_PIXEL = 192

type NativeSize = tuple[int, int]
type _TileStrokes = dict[int, list[RegionPart]]


class RimSettings(TypedDict):
    enabled: bool
    amount: float
    width_px: float
    light_direction_degrees: float


class RimStroke(TypedDict):
    id: str
    role: Literal["support"]
    shape: Literal["stroke"]
    points: list[list[int]]
    radius_px: int
    feather_px: int


class RimArea(TypedDict):
    regions: list[RimStroke]


def _native_size(size_wh: NativeSize) -> NativeSize:
    if (
        not isinstance(size_wh, (tuple, list))
        or len(size_wh) != 2
        or any(type(dimension) is not int or dimension < 1 for dimension in size_wh)
    ):
        raise ProjectError("Rim light needs two positive native dimensions")
    return size_wh[0], size_wh[1]


def default_rim_settings(size_wh: NativeSize) -> RimSettings:
    """Return the native-width draft defaults with the effect disabled."""
    short_side = min(_native_size(size_wh))
    scaled_width = max(2, round(min(short_side, 12 * 512) / 512))
    return {
        "enabled": False,
        "amount": 0.35,
        "width_px": float(min(short_side, _MAX_WIDTH, scaled_width)),
        "light_direction_degrees": 315.0,
    }


def _number(value: object, lower: float, upper: float, setting: str) -> float:
    if (type(value) is not int and type(value) is not float) or not lower <= value <= upper:
        raise ProjectError(f"Invalid Rim light {setting}")
    return float(value) + 0.0


def _validate_settings(settings: object, width_limit: int) -> RimSettings:
    if (
        not isinstance(settings, dict)
        or settings.keys() != {"enabled", "amount", "width_px", "light_direction_degrees"}
        or type(settings["enabled"]) is not bool
    ):
        raise ProjectError("Invalid Rim light settings fields or enabled flag")
    direction = _number(settings["light_direction_degrees"], 0, 360, "direction")
    if direction == 360:
        raise ProjectError("Rim light direction must be below 360 degrees")
    return {
        "enabled": settings["enabled"],
        "amount": _number(settings["amount"], 0, 1, "amount"),
        "width_px": _number(settings["width_px"], 1, width_limit, "width"),
        "light_direction_degrees": direction,
    }


def validate_rim_settings(settings: object, size_wh: NativeSize) -> RimSettings:
    """Validate saved or draft settings and canonicalize their three continuous values."""
    return _validate_settings(settings, min(_MAX_WIDTH, *_native_size(size_wh)))


def validate_rim(
    settings: object, area: object, size_wh: NativeSize
) -> tuple[RimSettings, RimArea]:
    """Validate the closed settings and guide-style area, including disabled effects."""
    width, height = _native_size(size_wh)
    clean_settings = validate_rim_settings(settings, (width, height))
    if not isinstance(area, dict) or area.keys() != {"regions"}:
        raise ProjectError("Rim light area must contain exactly regions")
    regions = area["regions"]
    if not isinstance(regions, list) or len(regions) > _MAX_STROKES:
        raise ProjectError("Rim light area supports at most eight strokes")
    point_count = 0
    for region in regions:
        if (
            not isinstance(region, dict)
            or region.get("role") != "support"
            or region.get("shape") != "stroke"
            or not isinstance(region.get("points"), list)
        ):
            raise ProjectError("Rim light area requires native support strokes")
        point_count += len(region["points"])
        if point_count > _MAX_POINTS:
            raise ProjectError("Rim light area supports at most 1024 total points")
    try:
        validate_guides(
            {
                "schema_version": 2,
                "developed_id": "rim-light",
                "width": width,
                "height": height,
                "regions": regions,
            },
            "rim-light",
            width,
            height,
        )
    except (TypeError, ValueError) as error:
        raise ProjectError(f"Invalid Rim light stroke: {error}") from error

    strokes: list[RimStroke] = []
    for region in regions:
        radius, feather = region["radius_px"], region["feather_px"]
        if radius > _MAX_RADIUS or not 1 <= feather <= radius:
            raise ProjectError(
                "Rim light stroke needs radius at most 128 and feather in [1,radius]"
            )
        strokes.append(
            {
                "id": region["id"],
                "role": "support",
                "shape": "stroke",
                "points": [point.copy() for point in region["points"]],
                "radius_px": radius,
                "feather_px": feather,
            }
        )
    return clean_settings, {"regions": strokes}


@dataclass(frozen=True, slots=True)
class RimEstimate:
    retained_bytes: int
    peak_extra_bytes: int
    weight_bytes: int
    geometry_visits: int
    support_visits: int
    segment_visits: int

    @property
    def peak_total_bytes(self) -> int:
        return self.retained_bytes + self.peak_extra_bytes

    @property
    def total_visits(self) -> int:
        return self.geometry_visits + self.support_visits + self.segment_visits


def _check_memory(extra_bytes: int) -> None:
    if extra_bytes > RIM_MAX_EXTRA_BYTES:
        raise ProjectError("Rim light incremental memory exceeds 512 MiB")


def _check_visits(visits: int) -> None:
    if visits > RIM_MAX_VISITS:
        raise ProjectError("Rim light geometry exceeds 100 million work visits")


def _expand(box: NativeBox, halo: int, size_wh: NativeSize) -> NativeBox:
    left, top, right, bottom = box
    width, height = size_wh
    return (
        max(0, left - halo),
        max(0, top - halo),
        min(width, right + halo),
        min(height, bottom + halo),
    )


def _pixels(box: NativeBox, padding: int = 0) -> int:
    left, top, right, bottom = box
    return (right - left + 2 * padding) * (bottom - top + 2 * padding)


def _tiles_touching(box: NativeBox, size_wh: NativeSize) -> Iterator[NativeBox]:
    left, top, right, bottom = box
    width, height = size_wh
    for y in range(top // RIM_TILE_SIZE * RIM_TILE_SIZE, bottom, RIM_TILE_SIZE):
        for x in range(left // RIM_TILE_SIZE * RIM_TILE_SIZE, right, RIM_TILE_SIZE):
            yield x, y, min(x + RIM_TILE_SIZE, width), min(y + RIM_TILE_SIZE, height)


def _geometry_sampling(width_px: float) -> tuple[float, int]:
    sigma = max(0.5, width_px / 4)
    return sigma, math.ceil(width_px + 1) + math.ceil(4 * sigma) + 1


def _plan_work(
    settings: RimSettings,
    area: RimArea,
    size_wh: NativeSize,
    retained_bytes: int,
    additional_native_bytes: int,
) -> tuple[RimEstimate, dict[NativeBox, _TileStrokes]]:
    width, height = size_wh
    weight_bytes = width * height * np.dtype(np.uint16).itemsize
    owned_native_bytes = weight_bytes + additional_native_bytes
    _check_memory(owned_native_bytes)
    regions = area["regions"]
    parts = [
        (index, part)
        for index, stroke in enumerate(regions)
        for part in _region_parts(stroke, width, height)
    ]
    # Reject large diagonals before enumerating their bounding boxes' tiles.
    segment_lower_bound = sum(_pixels(box) for _, (box, _) in parts)
    _check_visits(segment_lower_bound)
    _, geometry_halo = _geometry_sampling(settings["width_px"])
    geometry_visits = support_visits = segment_visits = 0
    scratch_bytes = 0
    plan_bytes = 64 * 1024 + len(parts) * 512
    tiles: dict[NativeBox, _TileStrokes] = {}
    for index, (box, _) in parts:
        feather = regions[index]["feather_px"]
        for core in _tiles_touching(box, size_wh):
            tile = tiles.get(core)
            if tile is not None and index in tile:
                continue
            geometry_pixels = _pixels(_expand(core, geometry_halo, size_wh), padding=1)
            if tile is None:
                # Threshold, EDT, both Gaussian axes, gradients and band/direction.
                geometry_visits += 6 * geometry_pixels
                plan_bytes += 512
                tile = tiles[core] = {}
            support_window = _expand(core, feather, size_wh)
            support_pixels = _pixels(support_window, padding=1)
            # The binary stroke mask, the feather EDT and the encoded support plane.
            support_visits += 2 * _pixels(support_window) + support_pixels
            plan_bytes += 512
            scratch_bytes = max(
                scratch_bytes, (geometry_pixels + support_pixels) * _SCRATCH_BYTES_PER_PIXEL
            )
            _check_visits(geometry_visits + support_visits + segment_lower_bound)
            _check_memory(owned_native_bytes + scratch_bytes + plan_bytes)
            tile[index] = []

    for index, part in parts:
        box, _ = part
        feather = regions[index]["feather_px"]
        # A segment just outside the core can still change this stroke's inward feather.
        for core in _tiles_touching(_expand(box, feather, size_wh), size_wh):
            tile = tiles.get(core)
            if tile is None or index not in tile:
                continue
            left, top, right, bottom = _expand(core, feather, size_wh)
            clipped = max(left, box[0]), max(top, box[1]), min(right, box[2]), min(bottom, box[3])
            segment_visits += _pixels(clipped)
            plan_bytes += 32
            _check_visits(geometry_visits + support_visits + segment_visits)
            _check_memory(owned_native_bytes + scratch_bytes + plan_bytes)
            tile[index].append(part)
    extra = owned_native_bytes + scratch_bytes + plan_bytes
    _check_memory(extra)
    return RimEstimate(
        retained_bytes, extra, weight_bytes, geometry_visits, support_visits, segment_visits
    ), tiles


def estimate_rim_work(
    settings: object,
    area: object,
    size_wh: NativeSize,
    *,
    retained_bytes: int = 0,
    additional_native_bytes: int = 0,
) -> RimEstimate:
    """Preflight W16 and tile work. Supply any caller-owned RGB and codec allocations separately."""
    if any(
        type(count) is not int or count < 0 for count in (retained_bytes, additional_native_bytes)
    ):
        raise ProjectError("Rim light resource inputs must be nonnegative byte counts")
    controls, support = validate_rim(settings, area, size_wh)
    estimate, _ = _plan_work(
        controls, support, _native_size(size_wh), retained_bytes, additional_native_bytes
    )
    return estimate


def _slices(box: NativeBox, origin: tuple[int, int] = (0, 0)) -> tuple[slice, slice]:
    x, y = origin
    left, top, right, bottom = box
    return slice(top - y, bottom - y), slice(left - x, right - x)


def _native_band(
    alpha: NDArray[np.uint16],
    core: tuple[slice, slice],
    width_px: float,
    sigma: float,
    light_xy: tuple[float, float],
) -> tuple[np.ndarray, np.ndarray] | None:
    matte = alpha >= 32768
    # EDT has no valid distance without a real in-frame sample outside the matte.
    if not matte.any() or matte.all():
        return None
    distance = distance_transform_edt(matte)[core] - 0.5
    t = np.clip(distance / width_px, 0, 1)
    band = 16 * (t * (1 - t)) ** 2
    if not band.any():
        return None
    blurred = gaussian_filter(alpha.astype(np.float64) / 65535, sigma, mode="nearest", truncate=4)
    field = np.pad(blurred, 1, mode="edge")
    gx = (field[1:-1, 2:][core] - field[1:-1, :-2][core]) / 2
    gy = (field[2:, 1:-1][core] - field[:-2, 1:-1][core]) / 2
    magnitude = np.hypot(gx, gy)
    dot = np.divide(
        -(gx * light_xy[0] + gy * light_xy[1]),
        magnitude,
        out=np.zeros_like(magnitude),
        where=magnitude > 1e-5,
    ).clip(0, 1)
    return band, dot**2 * (3 - 2 * dot)


def _check_native_inputs(alpha16: NDArray[np.uint16], hard_lock: NDArray[np.bool_]) -> NativeSize:
    if (
        not isinstance(alpha16, np.ndarray)
        or alpha16.ndim != 2
        or alpha16.dtype != np.uint16
        or not isinstance(hard_lock, np.ndarray)
        or hard_lock.shape != alpha16.shape
        or hard_lock.dtype != np.bool_
    ):
        raise ProjectError("Rim light requires aligned native alpha16 and boolean hard locks")
    height, width = alpha16.shape
    return _native_size((width, height))


def _check_cancel(cancel: Callable[[], bool] | None) -> None:
    if cancel is not None and cancel():
        raise ProjectError("Rim light geometry cancelled")


def make_rim_weight(
    alpha16: NDArray[np.uint16],
    hard_lock: NDArray[np.bool_],
    settings: object,
    area: object,
    *,
    cancel: Callable[[], bool] | None = None,
) -> NDArray[np.uint16]:
    """Build frozen native W16 from matte, locks, width, direction and registered traces."""
    size = _check_native_inputs(alpha16, hard_lock)
    controls, placement = validate_rim(settings, area, size)
    _check_cancel(cancel)
    _, tiles = _plan_work(controls, placement, size, alpha16.nbytes + hard_lock.nbytes, 0)
    _check_cancel(cancel)
    output = np.zeros(alpha16.shape, dtype=np.uint16)
    width_px = controls["width_px"]
    sigma, geometry_halo = _geometry_sampling(width_px)
    angle = math.radians(controls["light_direction_degrees"])
    light_xy = math.cos(angle), math.sin(angle)
    for core, strokes in tiles.items():
        _check_cancel(cancel)
        geometry_box = _expand(core, geometry_halo, size)
        native = _slices(core)
        geometry = _native_band(
            alpha16[_slices(geometry_box)],
            _slices(core, geometry_box[:2]),
            width_px,
            sigma,
            light_xy,
        )
        if geometry is None or not geometry[1].any():
            continue
        support16 = np.zeros(alpha16[native].shape, dtype=np.uint16)
        for index, parts in strokes.items():
            feather = placement["regions"][index]["feather_px"]
            window = _expand(core, feather, size)
            mask = rasterize_region_parts(parts, window)
            # At an internal window boundary the zero padding is beyond the saturated feather.
            support = feathered_support16(mask, feather)[_slices(core, window[:2])]
            np.maximum(support16, support, out=support16)
        band, direction = geometry
        weight = np.rint(65535 * (support16.astype(np.float64) / 65535) * band * direction)
        weight[hard_lock[native]] = 0
        output[native] = weight.astype(np.uint16)
    _check_cancel(cancel)
    return output


def rim_rgb_bytes(size_wh: tuple[int, int]) -> int:
    """Bound the optional owned RGB16 output and one tile of conversion scratch."""
    width, height = size_wh
    tile_pixels = min(RIM_TILE_SIZE, width) * min(RIM_TILE_SIZE, height)
    return 6 * width * height + tile_pixels * _SCRATCH_BYTES_PER_PIXEL


def apply_rim(
    foreground16: NDArray[np.uint16],
    alpha16: NDArray[np.uint16],
    hard_lock: NDArray[np.bool_],
    weight16: NDArray[np.uint16],
    settings: object,
) -> NDArray[np.uint16]:
    """Apply straight-RGB gain from aligned frozen weights, including registered crops."""
    width, height = _check_native_inputs(alpha16, hard_lock)
    controls = _validate_settings(settings, _MAX_WIDTH)
    if (
        not isinstance(foreground16, np.ndarray)
        or foreground16.shape != (height, width, 3)
        or foreground16.dtype != np.uint16
        or not isinstance(weight16, np.ndarray)
        or weight16.shape != alpha16.shape
        or weight16.dtype != np.uint16
    ):
        raise ProjectError("Rim light requires aligned straight RGB16 and frozen W16")
    if not controls["enabled"] or not controls["amount"]:
        return foreground16

    _check_memory(rim_rgb_bytes((width, height)))
    result = foreground16
    for box in _tiles_touching((0, 0, width, height), (width, height)):
        tile = _slices(box)
        incoming = foreground16[tile]
        weights = weight16[tile]
        eligible = (weights > 0) & (alpha16[tile] > 0) & ~hard_lock[tile]
        if not eligible.any():
            continue
        peak = incoming.max(axis=-1)
        eligible &= (peak > 0) & (peak < 65535)
        if not eligible.any():
            continue
        if result is foreground16:
            result = foreground16.copy()
        linear = srgb_to_linear(incoming[eligible].astype(np.float64) / 65535)
        amount = controls["amount"] * (weights[eligible].astype(np.float64) / 65535)
        linear *= (1 + amount * (1 - linear.max(axis=-1)))[:, None]
        result[tile][eligible] = linear_to_rgb16(linear)
    return result
