"""Bounded, deterministic placement of foreground glints in native coordinates."""

import math
from typing import TYPE_CHECKING

import numpy as np

from .pixel_math import coordinate_hash32

if TYPE_CHECKING:
    from .stars import StarCatalog, StarDomain, StarsSettings

BASE_STAR_SALT = 0x53544152
NEAR_STAR_SALT = 0x4E454152
_GRID_AXIS = 128
_RINGS = 8
_SPOKES = 32
_BATCH = 32
PLACEMENT_SCRATCH_BYTES = 2**20
MAX_FOREGROUND_STARS = 4
_ANCHOR_TILE = 128
_ANCHOR_GRID = 12
_ANCHOR_SALT = 0x474C4F57


def foreground_star_centres(
    alpha16: np.ndarray, protection: np.ndarray, seed: int
) -> tuple[tuple[float, float], ...]:
    """Rank supported native pixels in bounded tiles, then keep separated centres."""
    height, width = alpha16.shape
    columns, rows = min(width, _ANCHOR_GRID), min(height, _ANCHOR_GRID)
    candidates: list[tuple[int, int, int]] = []
    for row in range(rows):
        y0, y1 = row * height // rows, (row + 1) * height // rows
        for column in range(columns):
            x0, x1 = column * width // columns, (column + 1) * width // columns
            best = None
            for top in range(y0, y1, _ANCHOR_TILE):
                for left in range(x0, x1, _ANCHOR_TILE):
                    box = np.s_[
                        top : min(top + _ANCHOR_TILE, y1), left : min(left + _ANCHOR_TILE, x1)
                    ]
                    y, x = np.nonzero((alpha16[box] >= 32768) & (protection[box] == 0))
                    if not x.size:
                        continue
                    tickets = coordinate_hash32(
                        x.astype(np.uint32) + left, y.astype(np.uint32) + top, seed ^ _ANCHOR_SALT
                    )
                    index = int(tickets.argmax())
                    candidate = (int(tickets[index]), left + int(x[index]), top + int(y[index]))
                    if best is None or candidate > best:
                        best = candidate
            if best is not None:
                candidates.append(best)

    wanted = 2 + seed % (MAX_FOREGROUND_STARS - 1)
    separation = max(2.0, min(width, height) / 25)
    centres: list[tuple[float, float]] = []
    for _, column, row in sorted(candidates, reverse=True):
        centre = (column + 0.5, row + 0.5)
        if all(math.dist(centre, other) >= separation for other in centres):
            centres.append(centre)
            if len(centres) == wanted:
                break
    return tuple(centres)


def _candidate_counts(catalog: "StarCatalog", settings: "StarsSettings") -> tuple[int, int]:
    from .stars import depth_active, particles_active

    if not particles_active(settings) or not settings["star_count"]:
        return 0, 0
    return settings["star_count"], len(catalog.near.x) if depth_active(settings, "near") else 0


def subject_placement_visits(catalog: "StarCatalog", settings: "StarsSettings") -> int:
    width, height = catalog.native_size_wh
    candidates = sum(_candidate_counts(catalog, settings))
    return (
        min(width, _GRID_AXIS) * min(height, _GRID_AXIS) + candidates * (1 + _RINGS * _SPOKES)
        if candidates
        else 0
    )


def _grid(length: int) -> np.ndarray:
    count = min(length, _GRID_AXIS)
    return (2 * np.arange(count, dtype=np.int64) + 1) * length // (2 * count)


def _smoothstep(value: np.ndarray) -> np.ndarray:
    unit = np.clip(value, 0.0, 1.0)
    return unit * unit * (3.0 - 2.0 * unit)


def subject_star_fractions(
    alpha16: np.ndarray, catalog: "StarCatalog", settings: "StarsSettings"
) -> tuple[np.ndarray, np.ndarray]:
    """Return accepted centre coverage in catalogue order for base and Near stars."""
    base_count, near_count = _candidate_counts(catalog, settings)
    base, near = np.zeros(base_count), np.zeros(near_count)
    if not base_count:
        return base, near
    width, height = catalog.native_size_wh
    area = width * height * (float(np.mean(alpha16[np.ix_(_grid(height), _grid(width))])) / 65535)
    if area == 0:
        return base, near

    ring = np.repeat(np.arange(_RINGS), _SPOKES)
    spoke = np.tile(np.arange(_SPOKES), _RINGS)
    angle = 2 * np.pi * (spoke + (ring % 2) / 2) / _SPOKES
    direction_x, direction_y = np.cos(angle), np.sin(angle)
    radii = max(1.0, 0.40 * math.sqrt(area / math.pi)) * np.sqrt((ring + 0.5) / _RINGS)
    offset_x, offset_y = radii * direction_x, radii * direction_y

    def evaluate(domain: "StarDomain", output: np.ndarray, salt: int) -> None:
        for start in range(0, output.size, _BATCH):
            stop = min(output.size, start + _BATCH)
            x, y = domain.x[start:stop], domain.y[start:stop]
            centres = alpha16[y.astype(np.int64), x.astype(np.int64)]
            covered = np.flatnonzero(centres)
            if not covered.size:
                continue
            xs = np.clip(np.floor(x[covered, None] + offset_x), 0, width - 1).astype(np.int64)
            ys = np.clip(np.floor(y[covered, None] + offset_y), 0, height - 1).astype(np.int64)
            samples = alpha16[ys, xs].astype(np.float64) / 65535
            density = samples.mean(axis=1)
            totals = samples.sum(axis=1)
            direction = np.hypot(
                (samples * direction_x).sum(axis=1), (samples * direction_y).sum(axis=1)
            )
            bias = np.divide(direction, totals, out=np.zeros_like(direction), where=totals > 0)
            probability = 0.01 + 0.69 * _smoothstep((0.85 - density) / 0.50) * _smoothstep(
                (bias - 0.20) / 0.59
            )
            indices = (start + covered).astype(np.uint32)
            ticket = (
                coordinate_hash32(indices, np.asarray(4, np.uint32), catalog.seed ^ salt) + 0.5
            ) / 2**32
            accepted = covered[ticket < probability]
            output[start + accepted] = centres[accepted] / 65535

    evaluate(catalog.base, base, BASE_STAR_SALT)
    evaluate(catalog.near, near, NEAR_STAR_SALT)
    return base, near
