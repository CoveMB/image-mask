"""Exact presentation padding; all source coordinates remain native."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .library import StorageConfig
    from .result_finish import ResultFinish

import numpy as np

from .assets import pillow_mask_decode_bytes, saved_asset
from .cloud import CloudOperands, CloudProjector, cloud_visible
from .mist import ROWS_PER_CHUNK, MistOperands, blend_mist_into_result, sample_mist_density
from .pixel_math import result_rgb8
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
from .stars import (
    STARS_ALGORITHM,
    STARS_MAX_VISITS,
    STARS_TILE_SIZE,
    Bounds,
    StarsOperands,
    StarsSettings,
    StarViewport,
    blend_stars_into_result,
    estimate_stars_resources,
    particles_active,
    relief_active,
    star_lock_footprints,
    stars_active,
)


@dataclass(frozen=True)
class Margins:
    left_px: int
    right_px: int
    top_px: int
    bottom_px: int

    def to_dict(self) -> dict[str, int]:
        return {
            "left_px": self.left_px,
            "right_px": self.right_px,
            "top_px": self.top_px,
            "bottom_px": self.bottom_px,
        }


def validate_presentation_size(size: tuple[int, int]) -> tuple[int, int]:
    """Bound presentation geometry before allocating a delivery canvas."""
    if (
        type(size) is not tuple
        or len(size) != 2
        or any(type(item) is not int or item <= 0 for item in size)
    ):
        raise ValueError("Presentation dimensions must be positive integer width and height")
    width, height = size
    if width > 32768 or height > 32768 or width * height > 100_000_000:
        raise ValueError("Framed output exceeds 32768 pixels per axis or 100000000 pixels")
    return size


def validate_margins(value: object, source_size: tuple[int, int]) -> Margins:
    """Validate strict JSON integers and bound the canvas before allocating it."""
    names = {"left_px", "right_px", "top_px", "bottom_px"}
    if (
        not isinstance(value, dict)
        or set(value) != names
        or any(type(item) is not int or item < 0 for item in value.values())
    ):
        raise ValueError("Margins require exactly four nonnegative integer pixel counts")
    if (
        type(source_size) is not tuple
        or len(source_size) != 2
        or any(type(item) is not int or item <= 0 for item in source_size)
    ):
        raise ValueError("Source dimensions must be positive integer width and height")
    width = source_size[0] + value["left_px"] + value["right_px"]
    height = source_size[1] + value["top_px"] + value["bottom_px"]
    validate_presentation_size((width, height))
    return Margins(**value)


def framed_geometry(
    source_size: tuple[int, int], margins: Margins
) -> tuple[int, int, tuple[int, int, int, int]]:
    if not isinstance(margins, Margins):
        raise TypeError("Expected validated Margins")
    settings = validate_margins(margins.to_dict(), source_size)
    width, height = source_size
    return (
        settings.left_px + width + settings.right_px,
        settings.top_px + height + settings.bottom_px,
        (settings.left_px, settings.top_px, settings.left_px + width, settings.top_px + height),
    )


def frame_result(
    native_rgb16: np.ndarray,
    background_rgb16: np.ndarray | None,
    margins: Margins,
    *,
    mist: MistOperands | None = None,
    cloud: CloudOperands | None = None,
    stars: StarsOperands | None = None,
    finish: ResultFinish | None = None,
) -> np.ndarray:
    """Copy the completed native render; extend only the saved backdrop outwards."""
    if (
        not isinstance(native_rgb16, np.ndarray)
        or native_rgb16.dtype != np.uint16
        or native_rgb16.ndim != 3
        or native_rgb16.shape[2] != 3
    ):
        raise ValueError("Framing requires a native RGB16 raster")
    size = native_rgb16.shape[1], native_rgb16.shape[0]
    width, height, rectangle = framed_geometry(size, margins)
    x0, y0, x1, y1 = rectangle
    if background_rgb16 is not None and (
        not isinstance(background_rgb16, np.ndarray)
        or background_rgb16.dtype != np.uint16
        or background_rgb16.shape != native_rgb16.shape
    ):
        raise ValueError("Framing requires an aligned saved RGB16 backdrop")
    margin_stars = None
    if stars is not None and (settings := _margin_star_settings(stars.settings)) is not None:
        if stars.size_wh != size or stars.native_size_wh != size:
            raise ProjectError("Framed Stars needs the full native Result")
        preflight_framed_stars(size, margins, stars.settings, algorithm=stars.algorithm)
        margin_stars = replace(stars, settings=settings)
    result = np.empty((height, width, 3), dtype=np.uint16)
    if background_rgb16 is None:
        result.fill(0)
    else:
        # Broadcasting edge strips avoids a second expanded backdrop allocation.
        result[:y0, x0:x1] = background_rgb16[0]
        result[y1:, x0:x1] = background_rgb16[-1]
        result[y0:y1, :x0] = background_rgb16[:, :1]
        result[y0:y1, x1:] = background_rgb16[:, -1:]
        result[:y0, :x0] = background_rgb16[0, 0]
        result[:y0, x1:] = background_rgb16[0, -1]
        result[y1:, :x0] = background_rgb16[-1, 0]
        result[y1:, x1:] = background_rgb16[-1, -1]
    result[y0:y1, x0:x1] = native_rgb16
    if mist is not None and (not mist.settings["enabled"] or not mist.settings["density"]):
        mist = None
    if mist is not None and (
        mist.density16.shape != native_rgb16.shape[:2]
        or mist.clear16.shape != native_rgb16.shape[:2]
    ):
        raise ProjectError("Mist maps must align with the native Result")
    projector = (
        CloudProjector(cloud) if cloud is not None and cloud_visible(cloud.settings) else None
    )
    from .export import result_finish_enabled

    finish_active = result_finish_enabled(finish)
    if projector is not None or mist is not None or margin_stars is not None or finish_active:
        for left, top, right, bottom in _margin_regions(width, height, rectangle):
            native_x = (
                np.arange(left - x0, right - x0)
                if projector is not None or mist is not None
                else None
            )
            if projector is not None:
                assert native_x is not None
                projector.blend(
                    result[top:bottom, left:right],
                    native_x + 0.5,
                    np.arange(top - y0, bottom - y0) + 0.5,
                )
            if mist is not None:
                assert native_x is not None
                for start in range(top, bottom, ROWS_PER_CHUNK):
                    stop = min(start + ROWS_PER_CHUNK, bottom)
                    native_y = np.arange(start - y0, stop - y0)
                    _blend_margin_mist(result[start:stop, left:right], mist, native_x, native_y)
            if margin_stars is not None:
                viewport = StarViewport((right - left, bottom - top), (left - x0, top - y0), (1, 1))
                blend_stars_into_result(result[top:bottom, left:right], margin_stars, viewport)
            if finish_active and finish is not None:
                from .result_finish import apply_result_finish, native_finish_geometry

                surface, grain, protection = finish
                assert protection is not None
                geometry = native_finish_geometry(
                    (native_rgb16.shape[1], native_rgb16.shape[0]),
                    (left - x0, top - y0, right - x0, bottom - y0),
                )
                region = result[top:bottom, left:right]
                coverage = np.broadcast_to(np.uint16(0), region.shape[:2])
                result[top:bottom, left:right] = apply_result_finish(
                    region, coverage, geometry, protection=protection, surface=surface, grain=grain
                )
    return result


def _margin_regions(width: int, height: int, rectangle: Bounds) -> tuple[Bounds, ...]:
    x0, y0, x1, y1 = rectangle
    return tuple(
        box
        for box in ((0, 0, width, y0), (0, y1, width, height), (0, y0, x0, y1), (x1, y0, width, y1))
        if box[0] < box[2] and box[1] < box[3]
    )


def _margin_star_settings(settings: StarsSettings) -> StarsSettings | None:
    if not settings.get("authored") or not particles_active(settings):
        return None
    return dict(settings, star_count=0, relief=dict(settings["relief"], enabled=False))


def preflight_framed_stars(
    size: tuple[int, int], margins: Margins, settings: StarsSettings, *, algorithm: str
) -> int:
    """Admit Stars on the four exterior strips while the framed RGB allocation is live."""
    particles = _margin_star_settings(settings)
    if particles is None:
        return 0
    width, height, rectangle = framed_geometry(size, margins)
    x0, y0 = rectangle[:2]
    work = 0
    for left, top, right, bottom in _margin_regions(width, height, rectangle):
        viewport = StarViewport((right - left, bottom - top), (left - x0, top - y0), (1, 1))
        work += estimate_stars_resources(
            particles,
            size,
            viewport,
            algorithm=algorithm,
            additional_native_bytes=6 * width * height + math.prod(size),
        ).total_visits
    if work > STARS_MAX_VISITS:
        raise ProjectError("Framed Stars margins exceed 100 million work visits")
    return work


def _blend_margin_mist(
    rgb16: np.ndarray,
    mist: MistOperands,
    native_x: np.ndarray,
    native_y: np.ndarray,
) -> None:
    height, width = mist.clear16.shape
    density = sample_mist_density(
        mist.settings,
        (width, height),
        native_x[None, :] + 0.5,
        native_y[:, None] + 0.5,
    )
    clear = mist.clear16[np.ix_(np.clip(native_y, 0, height - 1), np.clip(native_x, 0, width - 1))]
    blend_mist_into_result(rgb16, density, clear, mist.settings)


def frame_transparent(native_rgba8: np.ndarray, margins: Margins) -> np.ndarray:
    """Preserve the canonical straight RGBA8 view and put zero RGBA outside it."""
    if (
        not isinstance(native_rgba8, np.ndarray)
        or native_rgba8.dtype != np.uint8
        or native_rgba8.ndim != 3
        or native_rgba8.shape[2] != 4
    ):
        raise ValueError("Transparent framing requires a native RGBA8 raster")
    width, height, (x0, y0, x1, y1) = framed_geometry(
        (native_rgba8.shape[1], native_rgba8.shape[0]), margins
    )
    result = np.zeros((height, width, 4), dtype=np.uint8)
    result[y0:y1, x0:x1] = native_rgba8
    return result


def _margin_viewport(native_size: tuple[int, int], margins: Margins, max_edge: int) -> StarViewport:
    width, height, rectangle = framed_geometry(native_size, margins)
    if type(max_edge) is not int or not 1 <= max_edge <= 1600:
        raise ValueError("Preview maximum edge must be an integer from 1 to 1600")
    longest = max(width, height)
    display = tuple(max(1, side * min(max_edge, longest) // longest) for side in (width, height))
    return StarViewport(
        (display[0], display[1]),
        (-rectangle[0], -rectangle[1]),
        (width / display[0], height / display[1]),
    )


def preflight_margin_stars(
    native_wh: tuple[int, int],
    margins: Margins,
    settings: StarsSettings,
    *,
    algorithm: str = STARS_ALGORITHM,
    max_edge: int = 1600,
    retained_bytes: int = 0,
    additional_native_bytes: int = 0,
    decode_protection: bool = True,
) -> tuple[StarViewport, int]:
    """Return the admitted display viewport and combined native/projected work."""
    from .export import preflight_native_stars

    viewport = _margin_viewport(native_wh, margins, max_edge)
    if not stars_active(settings):
        return viewport, 0
    native_pixels = native_wh[0] * native_wh[1]
    retained = retained_bytes + 6 * native_pixels  # ordinary pre-particle native base
    extra = additional_native_bytes
    if decode_protection:
        estimate_stars_resources(
            dict(settings, enabled=False),
            native_wh,
            viewport,
            retained_bytes=retained_bytes,
            additional_native_bytes=extra + pillow_mask_decode_bytes(native_wh, "L") + 2**20,
        )
        extra += native_pixels
    native_work = 0
    if relief_active(settings):
        # Includes both the new relieved base and temporary relieved foreground.
        native_work = preflight_native_stars(
            dict(settings, star_count=0, **({"authored": []} if "authored" in settings else {})),
            native_wh,
            StarViewport(native_wh, (0, 0), (1, 1)),
            algorithm=algorithm,
            retained_bytes=retained,
            additional_native_bytes=extra,
        )
        extra += 6 * native_pixels  # second base remains for point sampling
    if particles_active(settings):
        extra += 6 * math.prod(viewport.output_size_wh)
    estimate = estimate_stars_resources(
        settings,
        native_wh,
        viewport,
        algorithm=algorithm,
        retained_bytes=retained,
        additional_native_bytes=extra,
        relief_sampling="native-sample",
    )
    total_visits = native_work + estimate.total_visits
    if total_visits > STARS_MAX_VISITS:
        raise ProjectError("Stars margin preview exceeds 100 million work visits")
    return viewport, total_visits


def framing_preview(
    native_rgb16: np.ndarray,
    background_rgb16: np.ndarray | None,
    margins: Margins,
    *,
    max_edge: int = 1600,
    mist: MistOperands | None = None,
    cloud: CloudOperands | None = None,
    dither_alpha16: np.ndarray | None = None,
    stars: StarsOperands | None = None,
    relieved_native_rgb16: np.ndarray | None = None,
    finish: ResultFinish | None = None,
    finish_alpha16: np.ndarray | None = None,
) -> tuple[np.ndarray, dict[str, object]]:
    """Point-sample the layout; integrate active particles on the bounded display before RGB8."""
    if (
        not isinstance(native_rgb16, np.ndarray)
        or native_rgb16.dtype != np.uint16
        or native_rgb16.ndim != 3
        or native_rgb16.shape[2] != 3
    ):
        raise ValueError("Framing preview requires native RGB16")
    source_height, source_width = native_rgb16.shape[:2]
    width, height, rectangle = framed_geometry((source_width, source_height), margins)
    if background_rgb16 is not None and (
        not isinstance(background_rgb16, np.ndarray)
        or background_rgb16.dtype != np.uint16
        or background_rgb16.shape != native_rgb16.shape
    ):
        raise ValueError("Framing preview requires an aligned saved RGB16 backdrop")
    if dither_alpha16 is not None and (
        (background_rgb16 is None and cloud is None)
        or dither_alpha16.dtype != np.uint16
        or dither_alpha16.shape != native_rgb16.shape[:2]
    ):
        raise ValueError("Framing preview dither requires aligned native alpha16 and backdrop")
    from .export import result_finish_enabled

    finish_active = result_finish_enabled(finish)
    if finish_active and (
        finish_alpha16 is None
        or finish_alpha16.dtype != np.uint16
        or finish_alpha16.shape != native_rgb16.shape[:2]
    ):
        raise ValueError("Margin finishing requires aligned native alpha16")
    footprints = None
    display_rgb16 = None
    has_particles = False
    if stars is not None and stars_active(stars.settings):
        if (
            stars.native_size_wh != (source_width, source_height)
            or stars.size_wh != stars.native_size_wh
        ):
            raise ProjectError("Margin Stars requires aligned full native operands")
        viewport, _ = preflight_margin_stars(
            stars.native_size_wh,
            margins,
            stars.settings,
            algorithm=stars.algorithm,
            max_edge=max_edge,
            decode_protection=False,
            additional_native_bytes=stars.protection.nbytes,
            retained_bytes=stars.alpha16.nbytes,
        )
        if relief_active(stars.settings):
            if (
                relieved_native_rgb16 is None
                or relieved_native_rgb16.dtype != np.uint16
                or relieved_native_rgb16.shape != native_rgb16.shape
            ):
                raise ProjectError(
                    "Margin Stars relief requires both aligned pre-particle RGB16 composites"
                )
            footprints = star_lock_footprints(stars.native_size_wh, viewport)
        has_particles = particles_active(stars.settings)
    else:
        viewport = _margin_viewport((source_width, source_height), margins, max_edge)
    display_width, display_height = viewport.output_size_wh
    if has_particles or finish_active:
        display_rgb16 = np.empty((display_height, display_width, 3), np.uint16)
    x0, y0, _, _ = rectangle
    source_x = (2 * np.arange(display_width) + 1) * width // (2 * display_width) - x0
    inside_x = (source_x >= 0) & (source_x < source_width)
    clipped_x = np.clip(source_x, 0, source_width - 1)
    pixels = np.empty((display_height, display_width, 3), dtype=np.uint8)
    if mist is not None and (
        mist.density16.shape != native_rgb16.shape[:2]
        or mist.clear16.shape != native_rgb16.shape[:2]
    ):
        raise ProjectError("Mist maps must align with the native Result")
    projector = (
        CloudProjector(cloud) if cloud is not None and cloud_visible(cloud.settings) else None
    )

    def encode_row(row_index: int, row: np.ndarray) -> None:
        backdrop = None
        if dither_alpha16 is not None:
            source_y = (2 * row_index + 1) * height // (2 * display_height) - y0
            backdrop = np.ones((1, display_width), dtype=bool)
            if 0 <= source_y < source_height:
                backdrop[0, inside_x] = dither_alpha16[source_y, source_x[inside_x]] == 0
        pixels[row_index] = result_rgb8(
            row[None], backdrop_only=backdrop, origin_xy=(0, row_index)
        )[0]

    for row_index in range(display_height):
        source_y = (2 * row_index + 1) * height // (2 * display_height) - y0
        row = (
            np.zeros((display_width, 3), dtype=np.uint16)
            if background_rgb16 is None
            else background_rgb16[min(max(source_y, 0), source_height - 1), clipped_x].copy()
        )
        inside_y = 0 <= source_y < source_height
        if inside_y:
            row[inside_x] = native_rgb16[source_y, source_x[inside_x]]
            if footprints is not None and stars is not None and relieved_native_rgb16 is not None:
                # A sampled pixel can be unlocked while another native cell in
                # its display footprint is locked. Query only changed samples.
                for left in range(0, display_width, STARS_TILE_SIZE):
                    right = min(left + STARS_TILE_SIZE, display_width)
                    span = slice(left, right)
                    relieved = relieved_native_rgb16[source_y, clipped_x[span]]
                    changing = inside_x[span] & np.any(relieved != row[span], axis=1)
                    if changing.any():
                        blocked = footprints.blocked(
                            stars.protection,
                            (left, row_index, right, row_index + 1),
                            candidates=changing[None],
                        )
                        changing &= ~blocked[0]
                        row[span][changing] = relieved[changing]
        if (
            projector is not None
            or mist is not None
            and mist.settings["enabled"]
            and mist.settings["density"]
        ):
            exterior = ~(inside_x & inside_y)
            if exterior.any():
                margin_row = row[exterior][None, ...]
                if projector is not None:
                    projector.blend(
                        margin_row, source_x[exterior] + 0.5, np.array([source_y + 0.5])
                    )
                if mist is not None and mist.settings["enabled"] and mist.settings["density"]:
                    _blend_margin_mist(margin_row, mist, source_x[exterior], np.array([source_y]))
                row[exterior] = margin_row[0]
        if display_rgb16 is None:
            encode_row(row_index, row)
        else:
            display_rgb16[row_index] = row
    if display_rgb16 is not None and stars is not None and has_particles:
        del footprints  # The particle pass builds its own optical axes.
        # The native bases already include relief. Its output lock checks finished
        # above, so the remaining pass admits and evaluates particles alone.
        particle_settings = dict(
            stars.settings, relief=dict(stars.settings["relief"], enabled=False)
        )
        blend_stars_into_result(display_rgb16, replace(stars, settings=particle_settings), viewport)
    if finish_active and finish is not None and finish_alpha16 is not None:
        from .result_finish import FinishGeometry, apply_result_finish

        assert display_rgb16 is not None
        source_rows = (2 * np.arange(display_height) + 1) * height // (2 * display_height) - y0
        inside_rows = (source_rows >= 0) & (source_rows < source_height)
        coverage = np.zeros((display_height, display_width), dtype=np.uint16)
        coverage[np.ix_(inside_rows, inside_x)] = finish_alpha16[
            np.ix_(source_rows[inside_rows], source_x[inside_x])
        ]
        geometry = FinishGeometry(
            (source_width, source_height),
            source_x + 0.5,
            source_rows + 0.5,
            (width / display_width, height / display_height),
            (
                _layout_support(display_width, width, x0, source_width),
                _layout_support(display_height, height, y0, source_height),
            ),
        )
        surface, grain, protection = finish
        assert protection is not None
        display_rgb16 = apply_result_finish(
            display_rgb16, coverage, geometry, protection=protection, surface=surface, grain=grain
        )
    if display_rgb16 is not None:
        for row_index, row in enumerate(display_rgb16):
            encode_row(row_index, row)
    return pixels, {
        "source_dimensions_wh": [source_width, source_height],
        "output_dimensions_wh": [width, height],
        "display_dimensions_wh": [display_width, display_height],
        "source_rect_xyxy": list(rectangle),
    }


def _layout_support(
    samples: int, length: int, offset: int, extent: int
) -> tuple[np.ndarray, np.ndarray]:
    edges = np.arange(samples + 1, dtype=np.int64) * length - samples * offset
    low = edges[:-1] // samples
    high = -(-edges[1:] // samples)
    return np.clip(low, 0, extent), np.clip(high, 0, extent)


def read_framing_preset(
    project: Path, developed_id: str, source_size: tuple[int, int]
) -> tuple[Margins, str | None]:
    """Read optional source-bound presentation metadata without changing native state."""
    path = saved_asset(_root(project), "framing.json")
    try:
        with path.open("rb") as stream:
            raw = stream.read(16385)
    except FileNotFoundError:
        return validate_margins(Margins(0, 0, 0, 0).to_dict(), source_size), None
    try:
        if len(raw) > 16384:
            raise ValueError("Preset exceeds 16 KiB metadata bound")
        value = json.loads(raw)
        if (
            not isinstance(value, dict)
            or set(value) != {"schema_version", "developed_id", "source_dimensions_wh", "margins"}
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 2
            or value["developed_id"] != developed_id
            or not isinstance(value["source_dimensions_wh"], list)
            or any(type(item) is not int for item in value["source_dimensions_wh"])
            or value["source_dimensions_wh"] != list(source_size)
        ):
            raise ValueError("Wrong framing schema, source identity or dimensions")
        return validate_margins(value["margins"], source_size), digest(raw)
    except (ValueError, TypeError, KeyError) as error:
        raise ProjectError(
            f"Invalid framing.json; preserve file for explicit recovery: {error}"
        ) from error


class FramingSaveUncertain(ProjectError):
    """A failed publication whose visible preset must be reloaded before another save."""

    def __init__(self, visible: dict[str, object]):
        self.visible = {**visible, "framing_reload_required": True}
        super().__init__(
            "Framing save durability unconfirmed; visible framing.json may have changed. "
            "Keep your edits and Reload saved margins before saving again."
        )


def save_framing_preset(
    project: Path,
    value: dict[str, object],
    *,
    expected_digest: str | None,
    expected_developed_id: str,
    storage_config: StorageConfig | None = None,
) -> dict[str, object]:
    """Source-bound raw-byte CAS using the shared project writer and publication helpers."""
    if expected_digest is not None and (
        not isinstance(expected_digest, str)
        or re.fullmatch("[a-f0-9]{64}", expected_digest) is None
    ):
        raise ProjectError("Expected framing digest must be SHA-256 or null for an absent preset")
    from .collection_context import validate_edit_target

    project = _root(project)
    validate_edit_target(project, storage_config)
    with project_lock(project):
        source_bytes = saved_asset(project, "source.json").read_bytes()
        state = read_project(project, validate_drafts=False)
        if state["developed_id"] != expected_developed_id:
            raise ProjectError("Stale framing source identity; reload current project")
        source, _ = _validate_assets(project, state, validate_drafts=False)
        source_size = (source.shape[1], source.shape[0])
        del source
        settings = validate_margins(value, source_size)
        previous, previous_digest = read_framing_preset(project, expected_developed_id, source_size)
        if previous_digest != expected_digest:
            raise ProjectError("Stale framing preset; Reload saved margins before saving")
        if previous_digest is not None and previous == settings:
            return {"framing": settings.to_dict(), "framing_digest": previous_digest}
        envelope = {
            "schema_version": 2,
            "developed_id": expected_developed_id,
            "source_dimensions_wh": list(source_size),
            "margins": settings.to_dict(),
        }

        def unchanged() -> None:
            if saved_asset(project, "source.json").read_bytes() != source_bytes:
                raise ProjectError("Stale framing source before publication")
            if (
                read_framing_preset(project, expected_developed_id, source_size)[1]
                != previous_digest
            ):
                raise ProjectError("Stale framing preset before publication")

        check_space(project, 1024**2)
        try:
            _atomic_json(
                saved_asset(project, "framing.json"), envelope, validate_before_replace=unchanged
            )
        except (OSError, ValueError) as error:
            try:
                visible, visible_digest = read_framing_preset(
                    project, expected_developed_id, source_size
                )
            except (ProjectError, OSError):
                observed: dict[str, object] = {"framing": None, "framing_digest": None}
            else:
                if visible_digest == previous_digest:
                    raise ProjectError(
                        f"Framing save failed; saved preset unchanged: {error}"
                    ) from error
                observed = {"framing": visible.to_dict(), "framing_digest": visible_digest}
            raise FramingSaveUncertain(observed) from error
        return {"framing": settings.to_dict(), "framing_digest": digest(_json_bytes(envelope))}
