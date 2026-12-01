"""Bounded native and projected Lift/Shade for the Stars Result."""

import math
from collections.abc import Iterator
from itertools import pairwise
from typing import Any

import numpy as np

from .exposure import linear_to_rgb16, linear_to_srgb, srgb_to_linear
from .project import ProjectError
from .stars import (
    STARS_TILE_SIZE,
    Bounds,
    StarsOperands,
    StarsSettings,
    StarViewport,
    canonical_relief_oval,
    estimate_stars_resources,
    oval_native_bounds,
    relief_active,
    star_lock_footprints,
    stars_without_particles,
)

type ReliefWeights = tuple[np.ndarray, np.ndarray]
type _Oval = dict[str, Any]
type _OvalRegion = tuple[Bounds, _Oval, float]


def _oval_weights(oval: _Oval, columns: np.ndarray, rows: np.ndarray) -> np.ndarray:
    """Sample the Background light oval convention at native integer centres."""
    angle = math.radians(oval["rotation_degrees"])
    cosine, sine = math.cos(angle), math.sin(angle)
    dx = columns[None, :] - oval["center_xy"][0]
    dy = rows[:, None] - oval["center_xy"][1]
    u = cosine * dx + sine * dy
    v = -sine * dx + cosine * dy
    radius = np.hypot(u / oval["radii_xy"][0], v / oval["radii_xy"][1])
    position = np.clip((1 - radius) / oval["softness"], 0, 1)
    return position * position * (3 - 2 * position)


def _relieved_linear(encoded: np.ndarray, signed_ev: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    linear = srgb_to_linear(encoded)
    gain = np.exp2(signed_ev)
    lift = signed_ev > 0
    gain[lift] = 1 + (gain[lift] - 1) * (1 - linear[lift].max(axis=1))
    linear *= gain[:, None]
    return linear, gain != 1


def _native_tiles(regions: list[_OvalRegion]) -> Iterator[tuple[Bounds, list[tuple[_Oval, float]]]]:
    # Partition the union at oval rectangle edges. Disjoint ovals never charge a
    # tile between them, and overlapping rectangles share one signed EV tile.
    x_edges = sorted({edge for box, _, _ in regions for edge in (box[0], box[2])})
    y_edges = sorted({edge for box, _, _ in regions for edge in (box[1], box[3])})
    for top, bottom in pairwise(y_edges):
        for left, right in pairwise(x_edges):
            covered = [
                (oval, strength)
                for (x0, y0, x1, y1), oval, strength in regions
                if x0 <= left < x1 and y0 <= top < y1
            ]
            if not covered:
                continue
            for y0 in range(top, bottom, STARS_TILE_SIZE):
                for x0 in range(left, right, STARS_TILE_SIZE):
                    yield (
                        (
                            x0,
                            y0,
                            min(x0 + STARS_TILE_SIZE, right),
                            min(y0 + STARS_TILE_SIZE, bottom),
                        ),
                        covered,
                    )


def apply_native_relief(foreground16: np.ndarray, operands: StarsOperands) -> np.ndarray:
    """Adjust straight RGB16 in the native view, admitting this stage and its owned copy.

    Callers preflight the combined pipeline and every other live allocation.
    """
    width, height = operands.size_wh
    if (
        not isinstance(foreground16, np.ndarray)
        or foreground16.dtype != np.uint16
        or foreground16.shape != (height, width, 3)
    ):
        raise ProjectError("Native Stars relief requires RGB16 aligned to the native view")
    if not relief_active(operands.settings):
        return foreground16
    relief = operands.settings["relief"]
    origin_x, origin_y = operands.origin_xy
    regions: list[_OvalRegion] = []
    for name, sign in (("lift", 1), ("shade", -1)):
        oval, strength = relief[f"{name}_oval"], relief[f"{name}_ev"]
        if oval is None or strength == 0:
            continue
        x0, y0, x1, y1 = oval_native_bounds(oval, operands.native_size_wh)
        x0, y0 = max(x0, origin_x), max(y0, origin_y)
        x1, y1 = min(x1, origin_x + width), min(y1, origin_y + height)
        if x0 < x1 and y0 < y1:
            regions.append(((x0, y0, x1, y1), canonical_relief_oval(oval), sign * strength))
    if not regions:
        return foreground16

    viewport = operands.native_viewport()
    estimate_stars_resources(
        stars_without_particles(operands.settings),
        operands.native_size_wh,
        viewport,
        algorithm=operands.algorithm,
        additional_native_bytes=foreground16.nbytes,
    )
    footprints = star_lock_footprints(operands.native_size_wh, viewport)
    result = foreground16
    for (x0, y0, x1, y1), covered in _native_tiles(regions):
        columns, rows = np.arange(x0, x1), np.arange(y0, y1)
        signed_ev = np.zeros((len(rows), len(columns)), dtype=np.float64)
        for oval, strength in covered:
            signed_ev += strength * _oval_weights(oval, columns, rows)
        candidates = (signed_ev != 0) & (operands.alpha16[y0:y1, x0:x1] > 0)
        if not candidates.any():
            continue
        view_box = x0 - origin_x, y0 - origin_y, x1 - origin_x, y1 - origin_y
        candidates &= ~footprints.blocked(operands.protection, view_box, candidates=candidates)
        if not candidates.any():
            continue
        vx0, vy0, vx1, vy1 = view_box
        source = foreground16[vy0:vy1, vx0:vx1][candidates]
        linear, changed = _relieved_linear(source / 65535, signed_ev[candidates])
        if changed.any():
            if result is foreground16:
                result = foreground16.copy()
            source[changed] = linear_to_rgb16(linear[changed])
            result[vy0:vy1, vx0:vx1][candidates] = source
    return result


class _AxisIntersections:
    """Clipped viewport/native cell intersections with tile-sized prefix indices."""

    def __init__(
        self, start: int, stop: int, origin: float, step: float, low: int, high: int
    ) -> None:
        edges = np.arange(start, stop + 1, dtype=np.float64)
        edges *= step
        edges += origin
        edges.clip(low, high, out=edges)
        self.edges = edges
        self.step = step
        first_cell = np.floor(edges[:-1]).astype(np.int64)
        counts = np.ceil(edges[1:]).astype(np.int64) - first_cell
        counts[edges[1:] <= edges[:-1]] = 0
        self.output_cells = np.flatnonzero(counts)
        self.first_cell = first_cell[self.output_cells]
        self.prefix = np.empty(len(self.output_cells) + 1, dtype=np.int64)
        self.prefix[0] = 0
        np.cumsum(counts[self.output_cells], out=self.prefix[1:])

    def blocks(self) -> Iterator[tuple[np.ndarray, np.ndarray, np.ndarray]]:
        count = int(self.prefix[-1])
        for start in range(0, count, STARS_TILE_SIZE):
            pair = np.arange(start, min(start + STARS_TILE_SIZE, count), dtype=np.int64)
            output = np.searchsorted(self.prefix[1:], pair, side="right")
            native = self.first_cell[output] + (pair - self.prefix[output])
            cells = self.output_cells[output]
            # Divide by the original footprint dimension, including any exterior area.
            fraction = (
                np.minimum(self.edges[cells + 1], native + 1)
                - np.maximum(self.edges[cells], native)
            ) / self.step
            yield output, native, fraction


def project_relief_weights(
    operands: StarsOperands, viewport: StarViewport, tile_bounds: Bounds
) -> ReliefWeights:
    """Average native weights over each full output footprint of an admitted tile."""
    if len(tile_bounds) != 4 or any(type(edge) is not int for edge in tile_bounds):
        raise ProjectError("Projected Stars relief requires integer tile bounds")
    x0, y0, x1, y1 = tile_bounds
    width, height = viewport.output_size_wh
    if (
        not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height)
        or max(x1 - x0, y1 - y0) > STARS_TILE_SIZE
    ):
        raise ProjectError("Projected Stars relief requires a bounded output tile")
    lift = np.zeros((y1 - y0, x1 - x0), dtype=np.float64)
    shade = np.zeros_like(lift)
    if not relief_active(operands.settings):
        return lift, shade

    relief = operands.settings["relief"]
    origin_x, origin_y = viewport.native_origin_xy
    step_x, step_y = viewport.native_step_xy
    for name, weights in (("lift", lift), ("shade", shade)):
        oval = relief[f"{name}_oval"]
        if oval is None or relief[f"{name}_ev"] == 0:
            continue
        low_x, low_y, high_x, high_y = oval_native_bounds(oval, operands.native_size_wh)
        if low_x >= high_x or low_y >= high_y:
            continue
        oval = canonical_relief_oval(oval)
        columns = _AxisIntersections(x0, x1, origin_x, step_x, low_x, high_x)
        rows = _AxisIntersections(y0, y1, origin_y, step_y, low_y, high_y)
        if not columns.output_cells.size or not rows.output_cells.size:
            continue
        # The integer-centre sample (i,j) owns the particle-coordinate cell
        # [i,i+1] × [j,j+1]. Accumulate each output in native-column order
        # within a row, then in native-row order. An oval's clipped extent or
        # the output tile can shift block boundaries without changing either order.
        for output_y, native_y, fraction_y in rows.blocks():
            row_integrals = np.zeros((len(native_y), len(columns.output_cells)), dtype=np.float64)
            row_indices = np.arange(len(native_y))[:, None]
            for output_x, native_x, fraction_x in columns.blocks():
                samples = _oval_weights(oval, native_x, native_y)
                samples *= fraction_x[None, :]
                np.add.at(row_integrals, (row_indices, output_x[None, :]), samples)
            row_integrals *= fraction_y[:, None]
            np.add.at(
                weights,
                (rows.output_cells[output_y, None], columns.output_cells[None, :]),
                row_integrals,
            )
        np.clip(weights, 0, 1, out=weights)
    return lift, shade


def apply_projected_relief(
    straight_srgb_float: np.ndarray,
    weight_tiles: ReliefWeights,
    alpha: np.ndarray,
    blocked: np.ndarray,
    settings: StarsSettings,
) -> np.ndarray:
    """Apply the common gain to normalized straight sRGB without RGB16 rounding."""
    if not all(isinstance(array, np.ndarray) for array in (straight_srgb_float, alpha, blocked)):
        raise ProjectError("Projected Stars relief requires NumPy RGB, alpha and lock arrays")
    shape = straight_srgb_float.shape[:2]
    if (
        straight_srgb_float.ndim != 3
        or straight_srgb_float.shape[2] != 3
        or straight_srgb_float.dtype.kind != "f"
        or any(not 1 <= side <= STARS_TILE_SIZE for side in shape)
        or alpha.shape != shape
        or alpha.dtype.kind not in "fui"
        or blocked.shape != shape
        or blocked.dtype != np.bool_
        or len(weight_tiles) != 2
        or any(
            not isinstance(tile, np.ndarray) or tile.shape != shape or tile.dtype != np.float64
            for tile in weight_tiles
        )
    ):
        raise ProjectError(
            "Projected Stars relief requires aligned straight RGB, weights and masks"
        )
    if not relief_active(settings):
        return straight_srgb_float
    if not np.isfinite(alpha).all() or (alpha < 0).any():
        raise ProjectError("Projected Stars relief requires finite nonnegative alpha")
    if any(
        not np.isfinite(tile).all() or (tile < 0).any() or (tile > 1).any() for tile in weight_tiles
    ):
        raise ProjectError("Projected Stars relief weights must be finite and in [0,1]")
    lift, shade = weight_tiles
    relief = settings["relief"]
    signed_ev = relief["lift_ev"] * lift - relief["shade_ev"] * shade
    candidates = (signed_ev != 0) & (alpha > 0) & ~blocked
    if not candidates.any():
        return straight_srgb_float
    encoded = straight_srgb_float[candidates]
    if not np.isfinite(encoded).all() or (encoded < 0).any() or (encoded > 1).any():
        raise ProjectError("Projected Stars relief requires normalized finite straight RGB")
    linear, changed = _relieved_linear(encoded, signed_ev[candidates])
    if not changed.any():
        return straight_srgb_float
    result = straight_srgb_float.copy()
    encoded[changed] = linear_to_srgb(linear[changed])
    result[candidates] = encoded
    return result
