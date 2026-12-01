"""Single encoded-sRGB base renderer and honest lower-precision views."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import platform
import shutil
import stat
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import numpy as np
import tifffile
from PIL import Image

from .assets import pillow_mask_decode_bytes, revision_asset, revision_hashes, saved_asset
from .background import uses_backdrop_dither
from .background_pattern import PATTERN_FILES, pattern_resource_bytes, pattern_visible
from .cloud import (
    CloudOperands,
    blend_cloud_into_result,
    cloud_projection_bytes,
    cloud_resource_bytes,
    cloud_visible,
)
from .cloud_store import CLOUD_MEMBERS, saved_cloud
from .ingest import srgb_profile, write_developed
from .mist import MistOperands, blend_mist_into_result
from .pixel_math import BACKDROP_DITHER_PNG_SUFFIX, result_rgb8
from .project import (
    ProjectError,
    _json_bytes,
    _publish_new_directory,
    _root,
    _sync_directory,
    check_space,
    digest,
    load_developed,
    project_lock,
    read_project,
    read_revision,
)
from .rim_light_store import (
    RIM_ALPHA_ROLE,
    RIM_AREA_ROLE,
    RIM_PROTECTION_ROLE,
    RIM_SETTINGS_ROLE,
    RIM_WEIGHT_ROLE,
    rim_enabled,
    rim_selection_bytes,
)
from .shadow_fade import shadow_fade_files
from .spatial_fade import (
    SpatialFadeOperands,
    blend_background_float,
    spatial_fade_amount,
    spatial_fade_files,
    uses_lit_fade_target,
)
from .stars import (
    AUTHORED_STARS_PROFILE,
    STARS_ALGORITHM,
    STARS_APPEARANCE_PROFILE,
    STARS_MAX_VISITS,
    STARS_TILE_SIZE,
    SUBJECT_STARS_ALGORITHM,
    VARIED_STARS_ALGORITHM,
    StarsOperands,
    StarsResourceEstimate,
    StarsSettings,
    StarViewport,
    blend_stars_into_result,
    estimate_stars_resources,
    particles_active,
    relief_active,
    stars_active,
    stars_without_particles,
    validate_stars_algorithm,
)
from .stars_relief import apply_native_relief
from .texture import TEXTURE_PREFIX, TEXTURE_RASTERS, TEXTURE_TEXT
from .tone_curve import TONE_CURVE_PREFIX, TONE_CURVE_RASTERS

if TYPE_CHECKING:
    from .framing import Margins
    from .library import StorageConfig
    from .result_finish import ResultFinish
    from .series_framing import SeriesSamplingPlan


def shading_factor(
    shape: tuple[int, ...], weight16: np.ndarray | None, opacity: float
) -> np.ndarray:
    if type(opacity) not in {int, float} or not np.isfinite(opacity) or not 0 <= opacity <= 1:
        raise ValueError("Shading opacity must be finite in [0,1]")
    if weight16 is None:
        if opacity != 0:
            raise ValueError("Nonzero shading opacity requires saved W16")
        return np.ones(shape, dtype=np.float64)
    if weight16.dtype != np.uint16 or weight16.shape != shape:
        raise ValueError("Shading requires aligned scalar W16")
    return 1 - opacity * (weight16.astype(np.float64) / 65535)


def _validate_render_inputs(foreground: np.ndarray, alpha16: np.ndarray) -> None:
    if (
        foreground.dtype != np.uint16
        or foreground.ndim != 3
        or foreground.shape[2] != 3
        or alpha16.dtype != np.uint16
        or alpha16.shape != foreground.shape[:2]
    ):
        raise ValueError("Renderer requires aligned saved RGB16 and scalar alpha16")


def _spatial_appearance(
    foreground: np.ndarray,
    alpha16: np.ndarray,
    spatial_fade: SpatialFadeOperands,
    fade_background16: np.ndarray | None,
    fade_source16: np.ndarray | None = None,
) -> np.ndarray:
    if fade_background16 is None:
        raise ValueError("Active spatial fade requires its aligned selected background target")
    if fade_background16.dtype != np.uint16 or fade_background16.shape != foreground.shape:
        raise ValueError("Spatial fade target must be aligned RGB16")
    result = np.empty(foreground.shape, np.float64)
    for start in range(0, alpha16.shape[0], 64):
        rows = slice(start, start + 64)
        operands = SpatialFadeOperands(
            spatial_fade.weight16[rows],
            spatial_fade.protection[rows],
            spatial_fade.record,
            None if spatial_fade.reduction16 is None else spatial_fade.reduction16[rows],
        )
        # Highlight preservation belongs to the selected pre-relief foreground.
        source = foreground if fade_source16 is None else fade_source16
        amount = spatial_fade_amount(source[rows], alpha16[rows], operands)
        result[rows] = blend_background_float(foreground[rows], fade_background16[rows], amount)
    return result


def _foreground_contribution(
    foreground: np.ndarray,
    alpha16: np.ndarray,
    weight16: np.ndarray | None = None,
    opacity: float = 0,
    *,
    spatial_fade: SpatialFadeOperands | None = None,
    fade_background16: np.ndarray | None = None,
    fade_source16: np.ndarray | None = None,
) -> np.ndarray:
    _validate_render_inputs(foreground, alpha16)
    factor = shading_factor(alpha16.shape, weight16, opacity)
    if (
        spatial_fade is not None
        and spatial_fade.record["enabled"]
        and not spatial_fade.record["stale"]
    ):
        if opacity != 0:
            raise ValueError("Spatial fade and inward shading are mutually exclusive")
        appearance = _spatial_appearance(
            foreground, alpha16, spatial_fade, fade_background16, fade_source16
        )
        appearance *= (alpha16.astype(np.float64) / 65535)[..., None]
        return appearance
    return (
        foreground.astype(np.float64)
        * (alpha16.astype(np.float64) / 65535)[..., None]
        * factor[..., None]
    )


def render_black(
    foreground: np.ndarray,
    alpha16: np.ndarray,
    weight16: np.ndarray | None = None,
    opacity: float = 0,
    *,
    spatial_fade: SpatialFadeOperands | None = None,
    fade_background16: np.ndarray | None = None,
    fade_source16: np.ndarray | None = None,
) -> np.ndarray:
    return np.rint(
        _foreground_contribution(
            foreground,
            alpha16,
            weight16,
            opacity,
            spatial_fade=spatial_fade,
            fade_background16=fade_background16,
            fade_source16=fade_source16,
        )
    ).astype(np.uint16)


def render_background(
    foreground: np.ndarray,
    alpha16: np.ndarray,
    background16: np.ndarray | None,
    weight16: np.ndarray | None = None,
    opacity: float = 0,
    *,
    spatial_fade: SpatialFadeOperands | None = None,
    fade_background16: np.ndarray | None = None,
    fade_source16: np.ndarray | None = None,
    display_background16: np.ndarray | None = None,
) -> np.ndarray:
    """Render Result with the chosen fade target and the displayed backdrop."""
    if spatial_fade is not None and uses_lit_fade_target(spatial_fade.record):
        fade_background16 = background16 if background16 is not None else np.zeros_like(foreground)
    contribution = _foreground_contribution(
        foreground,
        alpha16,
        weight16,
        opacity,
        spatial_fade=spatial_fade,
        fade_background16=fade_background16,
        fade_source16=fade_source16,
    )
    shown = background16 if display_background16 is None else display_background16
    if shown is None or shown.dtype != np.uint16 or shown.shape != foreground.shape:
        raise ValueError("Background requires aligned saved RGB16")
    return np.rint(
        contribution
        + shown.astype(np.float64) * (1 - alpha16.astype(np.float64) / 65535)[..., None]
    ).astype(np.uint16)


def view_rgba(
    foreground: np.ndarray,
    alpha16: np.ndarray,
    weight16: np.ndarray | None = None,
    opacity: float = 0,
    *,
    spatial_fade: SpatialFadeOperands | None = None,
    fade_background16: np.ndarray | None = None,
) -> np.ndarray:
    _validate_render_inputs(foreground, alpha16)
    factor = shading_factor(alpha16.shape, weight16, opacity)
    if (
        spatial_fade is not None
        and spatial_fade.record["enabled"]
        and not spatial_fade.record["stale"]
    ):
        if opacity != 0:
            raise ValueError("Spatial fade and inward shading are mutually exclusive")
        appearance = _spatial_appearance(foreground, alpha16, spatial_fade, fade_background16)
    else:
        appearance = foreground.astype(np.float64) * factor[..., None]
    return np.dstack(
        (
            np.rint(appearance / 257).astype(np.uint8),
            np.rint(alpha16.astype(np.float64) / 257).astype(np.uint8),
        )
    )


def read_rgb16(path: Path) -> np.ndarray:
    """One saved foreground/corrected RGB16 precision and profile contract."""
    with tifffile.TiffFile(path) as image:
        page = image.pages[0]
        if not isinstance(page, tifffile.TiffPage):
            raise ProjectError("Invalid foreground RGB16 TIFF page")
        if (
            len(image.pages) != 1
            or int(page.compression) != 1
            or page.dtype != np.dtype("uint16")
            or page.tags.get(34675) is None
            or page.tags[34675].value != srgb_profile()
        ):
            raise ProjectError("Invalid foreground RGB16 profile/compression")
        return page.asarray()


def validated_layer_inputs(
    project: Path, revision: str, developed_id: str
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Validate permanent native operands without applying or composing appearance."""
    manifest = read_revision(project, revision, developed_id)
    if (
        manifest.get("kind") not in {"matte", "repair", "effects"}
        or manifest.get("final_acceptable") is not True
    ):
        raise ProjectError("Export/review requires a complete matte, not prepared-only state")
    finish_record = manifest.get("surface_texture") or manifest.get("film_grain")
    if finish_record is not None:
        from .result_finish_store import preflight_result_finish

        size = (finish_record["width"], finish_record["height"])
        preflight_result_finish(
            project,
            saved_asset(project, f"revisions/{revision}"),
            manifest,
            size,
            size,
            retained_bytes=14 * size[0] * size[1],
        )
    foreground = read_rgb16(saved_asset(project, f"revisions/{revision}/foreground_rgb16.tif"))
    with Image.open(saved_asset(project, f"revisions/{revision}/base_alpha16.png")) as image:
        if image.format != "PNG" or image.mode not in {"I;16", "I;16B", "I;16L"}:
            raise ProjectError("Invalid saved scalar alpha16")
        alpha = np.array(image)
    master, _ = load_developed(project, developed_id)
    if foreground.shape != master.shape:
        raise ProjectError("Saved foreground dimensions differ from master")
    _validate_render_inputs(foreground, alpha)
    with Image.open(saved_asset(project, f"revisions/{revision}/trimap.png")) as image:
        trimap = np.array(image)
    with Image.open(saved_asset(project, f"revisions/{revision}/supports/protection.png")) as image:
        protection = np.array(image)
    with Image.open(
        saved_asset(project, f"revisions/{revision}/supports/lock_values16.png")
    ) as image:
        locked = np.array(image)
    if (
        trimap.shape != alpha.shape
        or not np.isin(trimap, [0, 128, 255]).all()
        or protection.shape != alpha.shape
        or locked.shape != alpha.shape
        or np.any(alpha[trimap == 0] != 0)
        or np.any(alpha[trimap == 255] != 65535)
        or not np.array_equal(alpha[protection != 0], locked[protection != 0])
    ):
        raise ProjectError("Saved matte core/lock validation failed")
    if manifest.get("kind") == "repair":
        from .repair import replay_repair

        replay_repair(project, revision)
    from .background import read_background
    from .background_light import read_background_light
    from .effects import read_cleanup, saved_shading, saved_spatial_fade
    from .exposure import read_exposure
    from .shadow_fade import read_shadow_fade
    from .sharpening import read_local_sharpening

    read_cleanup(project, revision, foreground, alpha, manifest)
    saved_shading(project, revision, alpha, manifest)
    directory = saved_asset(project, f"revisions/{revision}")
    read_exposure(project, directory, manifest, alpha)
    read_shadow_fade(project, directory, manifest, alpha)
    read_local_sharpening(project, directory, manifest, alpha)
    read_background(project, directory, manifest)
    read_background_light(project, directory, manifest)
    saved_spatial_fade(project, revision, alpha, manifest)
    return foreground, alpha, manifest


def saved_layers(
    project: Path,
    revision: str,
    developed_id: str,
    *,
    effects_off: bool = False,
    sharpening_off: bool = False,
    exposure_off: bool = False,
    tone_curve_off: bool = False,
    texture_off: bool = False,
    rim_off: bool = False,
    shadow_fade_off: bool = False,
    shadow_reduction_off: bool = False,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    foreground, alpha, manifest = validated_layer_inputs(project, revision, developed_id)
    from .effects import effects_stale, selected_foreground

    foreground = selected_foreground(
        project,
        revision,
        foreground,
        alpha,
        manifest,
        effects_off=effects_off or effects_stale(manifest),
        sharpening_off=sharpening_off,
        exposure_off=exposure_off,
        tone_curve_off=tone_curve_off,
        texture_off=texture_off,
        rim_off=rim_off,
        shadow_fade_off=shadow_fade_off,
        shadow_reduction_off=shadow_reduction_off,
    )
    return foreground, alpha, manifest


def _comparison_settings(
    settings: StarsSettings, stars_compare: str, include_particles: bool
) -> StarsSettings:
    """Return the transient enabled stages, keeping authored settings untouched."""
    if stars_compare not in ("none", "all", "relief", "depth"):
        raise ProjectError("Unknown Stars comparison")
    if stars_compare == "all":
        return dict(settings, enabled=False)
    if stars_compare == "relief":
        settings = dict(settings, relief=dict(settings["relief"], enabled=False))
    elif stars_compare == "depth":
        settings = dict(settings, depth=dict(settings["depth"], amount=0))
    if include_particles:
        return settings
    return stars_without_particles(settings)


def _native_stars_render_estimate(
    settings: StarsSettings,
    size: tuple[int, int],
    viewport: StarViewport,
    *,
    algorithm: str = STARS_ALGORITHM,
    retained_bytes: int = 0,
    additional_native_bytes: int = 0,
) -> StarsResourceEstimate:
    width, height = viewport.output_size_wh
    # An owned Result and, with relief, a temporary straight RGB16 copy.
    rgb_bytes = width * height * 6
    return estimate_stars_resources(
        settings,
        size,
        viewport,
        algorithm=algorithm,
        retained_bytes=retained_bytes,
        additional_native_bytes=additional_native_bytes
        + rgb_bytes * (1 + int(relief_active(settings))),
    )


def _native_stars_lock_decode_bytes(size: tuple[int, int]) -> int:
    return pillow_mask_decode_bytes(size, "L") + 2**20


def native_stars_preview_bytes(
    settings: StarsSettings,
    size: tuple[int, int],
    viewport: StarViewport,
    *,
    algorithm: str = STARS_ALGORITHM,
) -> int:
    """Extra peak for a native preview with selected alpha and a newly decoded full lock."""
    if not stars_active(settings):
        return 0
    estimate = _native_stars_render_estimate(
        settings, size, viewport, algorithm=algorithm, additional_native_bytes=size[0] * size[1]
    )
    return max(_native_stars_lock_decode_bytes(size), estimate.peak_extra_bytes)


def preflight_native_stars(
    settings: StarsSettings,
    size: tuple[int, int],
    viewport: StarViewport,
    *,
    algorithm: str = STARS_ALGORITHM,
    retained_bytes: int = 0,
    additional_native_bytes: int = 0,
) -> int:
    """Admit the native Result, relieved foreground and sparse passes before allocation."""
    if not stars_active(settings):
        return 0
    estimate = _native_stars_render_estimate(
        settings,
        size,
        viewport,
        algorithm=algorithm,
        retained_bytes=retained_bytes,
        additional_native_bytes=additional_native_bytes,
    )
    return estimate.total_visits


type ReviewResultPanel = Literal["contact", "overview"]


def preflight_native_views(
    settings: StarsSettings,
    size: tuple[int, int],
    crops: list[list[int]],
    *,
    algorithm: str = STARS_ALGORITHM,
    retained_bytes: int = 0,
    additional_native_bytes: int = 0,
    extra_result_panel: ReviewResultPanel | None = None,
) -> int:
    """Check peak memory per crop and return the total admitted native work."""
    if not stars_active(settings):
        return 0
    if not crops:
        raise ProjectError("Native Stars requires a nonempty crop list")
    row_bytes = total_height = max_width = max_area = total_visits = 0
    for x0, y0, x1, y1 in crops:
        if not (0 <= x0 < x1 <= size[0] and 0 <= y0 < y1 <= size[1]):
            raise ProjectError("Native Stars render crop is outside the saved dimensions")
        width, height = x1 - x0, y1 - y0
        viewport = StarViewport((width, height), (x0, y0), (1, 1))
        total_visits += preflight_native_stars(
            settings,
            size,
            viewport,
            algorithm=algorithm,
            retained_bytes=retained_bytes,
            additional_native_bytes=additional_native_bytes + row_bytes,
        )
        if total_visits > STARS_MAX_VISITS:
            raise ProjectError("Native Stars review exceeds 100 million work visits")
        if extra_result_panel == "contact":
            row_bytes += 3 * width * height
        elif extra_result_panel == "overview":
            # Pillow stores RGB in four-byte pixels. Overview rows are reduced.
            row_bytes = min(4 * 1600 * 1600, row_bytes + 4 * width * height)
        total_height += height
        max_width = max(max_width, width)
        max_area = max(max_area, width * height)
    if extra_result_panel is not None:
        # Render scratch is released before writing the montage. The packed RGB
        # rows, final padded ndarray and PIL encoding copy can coexist.
        montage_bytes = (
            7 * max_width * total_height
            if extra_result_panel == "contact"
            else 4 * max_area + 8 * min(max_width, 1600) * min(total_height, 1600)
        )
        estimate_stars_resources(
            dict(settings, enabled=False),
            size,
            viewport,
            retained_bytes=retained_bytes,
            additional_native_bytes=additional_native_bytes + 2**20 + row_bytes + montage_bytes,
        )
    return total_visits


def preflight_stars_review_product(
    crops: list[list[int]], *records: dict[str, Any] | None, presentation_visits: int = 0
) -> int:
    """Sum work across selected rows and presentation while rendering each buffer separately."""
    total = presentation_visits
    for record in records:
        if record is not None and record["alpha_sha256"] is not None:
            total += preflight_native_views(
                record["settings"],
                (record["width"], record["height"]),
                crops,
                algorithm=record["algorithm"],
            )
            if total > STARS_MAX_VISITS:
                raise ProjectError("Combined Stars review exceeds 100 million work visits")
    return total


def load_native_stars(
    project: Path,
    directory: Path,
    manifest: dict[str, Any],
    *,
    alpha16: np.ndarray,
    protection: np.ndarray | None = None,
    crops: list[list[int]] | None = None,
    effects_off: bool = False,
    stars_compare: str = "none",
    include_particles: bool = True,
    retained_bytes: int = 0,
    additional_native_bytes: int = 0,
    extra_result_panel: ReviewResultPanel | None = None,
) -> StarsOperands | None:
    """Admit the actual native views before loading additional Stars operands."""
    from .stars_store import saved_stars

    record = manifest.get("stars")
    if effects_off or record is None or record["alpha_sha256"] is None:
        return None
    settings = _comparison_settings(record["settings"], stars_compare, include_particles)
    if not stars_active(settings):
        return None
    width, height = record["width"], record["height"]
    size = (width, height)
    retained = retained_bytes + alpha16.nbytes + (0 if protection is None else protection.nbytes)
    # Pillow's image, exported bytes and owned ndarray briefly coexist.
    if protection is None:
        estimate_stars_resources(
            dict(settings, enabled=False),
            size,
            StarViewport((1, 1), (0, 0), (1, 1)),
            retained_bytes=retained,
            additional_native_bytes=additional_native_bytes + _native_stars_lock_decode_bytes(size),
        )
    preflight_native_views(
        settings,
        size,
        [[0, 0, width, height]] if crops is None else crops,
        algorithm=record["algorithm"],
        retained_bytes=retained,
        additional_native_bytes=additional_native_bytes
        + (width * height if protection is None else 0),
        extra_result_panel=extra_result_panel,
    )
    return saved_stars(project, directory, manifest, alpha16=alpha16, protection=protection)


def load_result_finish(
    project: Path, directory: Path, manifest: dict[str, Any], *, effects_off: bool = False
) -> ResultFinish | None:
    from .result_finish_store import read_result_finish

    if effects_off or not ({"surface_texture", "film_grain"} & manifest.keys()):
        return None
    return read_result_finish(project, directory, manifest)


def result_finish_enabled(finish: ResultFinish | None) -> bool:
    return finish is not None and any(
        effect is not None and effect.settings["enabled"] and effect.settings["amount"] > 0
        for effect in (finish[0], finish[1])
    )


def loaded_finish_bytes(
    finish: ResultFinish | None,
    native_size_wh: tuple[int, int],
    output_size_wh: tuple[int, int],
    *,
    projected: bool,
) -> int:
    from .result_finish import finish_resource_bytes
    from .surface_material import material_pyramid_bytes

    if finish is None:
        return 0
    surface = finish[0]
    material = surface.material if surface is not None else None
    return finish_resource_bytes(
        native_size_wh,
        output_size_wh,
        retained_material_bytes=0
        if material is None
        else len(material.canonical_png) + material.pixels16.nbytes,
        pyramid_bytes=0
        if material is None
        else material_pyramid_bytes((material.pixels16.shape[1], material.pixels16.shape[0])),
        rebuild_clear=projected
        and any(effect is not None and effect.area["regions"] for effect in finish[:2]),
        projected=projected,
    )


def compose_native_result(
    foreground: np.ndarray,
    alpha16: np.ndarray,
    weight16: np.ndarray | None = None,
    opacity: float = 0,
    *,
    background16: np.ndarray | None = None,
    display_background16: np.ndarray | None = None,
    spatial_fade: SpatialFadeOperands | None = None,
    fade_background16: np.ndarray | None = None,
    cloud: CloudOperands | None = None,
    mist: MistOperands | None = None,
    stars: StarsOperands | None = None,
    stars_compare: str = "none",
    include_particles: bool = True,
    black16: np.ndarray | None = None,
    finish: ResultFinish | None = None,
    finish_origin_xy: tuple[int, int] = (0, 0),
    surface_texture_off: bool = False,
    film_grain_off: bool = False,
    bounded_composition: bool = False,
) -> np.ndarray:
    """Compose the selected native Result. Black and all other diagnostics remain independent."""
    selected = foreground
    if stars is not None:
        settings = _comparison_settings(stars.settings, stars_compare, include_particles)
        if not stars_active(settings):
            stars = None
        else:
            if foreground.shape != (*stars.size_wh[::-1], 3):
                raise ProjectError("Native Stars operands must match the selected view")
            stars.validate_alpha_view(alpha16)
            preflight_native_stars(
                settings,
                stars.native_size_wh,
                stars.native_viewport(),
                algorithm=stars.algorithm,
                retained_bytes=foreground.nbytes + stars.alpha16.nbytes + stars.protection.nbytes,
            )
            if settings is not stars.settings:
                x, y = stars.origin_xy
                w, h = stars.size_wh
                stars = StarsOperands(
                    settings,
                    stars.catalog,
                    stars.native_size_wh,
                    stars.alpha16,
                    stars.protection,
                    algorithm=stars.algorithm,
                ).crop(x, y, x + w, y + h)
            selected = apply_native_relief(foreground, stars)

    def backdrop(region: tuple[slice, slice]) -> np.ndarray:
        def view(array: np.ndarray | None) -> np.ndarray | None:
            return None if array is None else array[region]

        spatial = (
            None
            if spatial_fade is None
            else SpatialFadeOperands(
                spatial_fade.weight16[region],
                spatial_fade.protection[region],
                spatial_fade.record,
                view(spatial_fade.reduction16),
            )
        )
        fade_source = None if selected is foreground else foreground[region]
        if background16 is None and display_background16 is None:
            return render_black(
                selected[region],
                alpha16[region],
                view(weight16),
                opacity,
                spatial_fade=spatial,
                fade_background16=view(fade_background16),
                fade_source16=fade_source,
            )
        return render_background(
            selected[region],
            alpha16[region],
            view(background16),
            view(weight16),
            opacity,
            spatial_fade=spatial,
            fade_background16=view(fade_background16),
            fade_source16=fade_source,
            display_background16=view(display_background16),
        )

    if (
        selected is foreground
        and black16 is not None
        and background16 is None
        and display_background16 is None
    ):
        # Atmosphere and particles blend in place. Never give them the diagnostic.
        result = (
            black16.copy()
            if stars is not None or cloud is not None or mist is not None
            else black16
        )
    elif stars is None and finish is None and not bounded_composition:
        result = backdrop((slice(None), slice(None)))
    else:
        result = np.empty_like(foreground)
        for y in range(0, alpha16.shape[0], STARS_TILE_SIZE):
            for x in range(0, alpha16.shape[1], STARS_TILE_SIZE):
                region = (slice(y, y + STARS_TILE_SIZE), slice(x, x + STARS_TILE_SIZE))
                result[region] = backdrop(region)
    if cloud is not None:
        blend_cloud_into_result(result, cloud)
    if mist is not None:
        blend_mist_into_result(result, mist.density16, mist.clear16, mist.settings)
    if stars is not None and particles_active(stars.settings):
        blend_stars_into_result(result, stars, stars.native_viewport())
    if finish is not None:
        from .result_finish import apply_result_finish, native_finish_geometry

        surface, grain, protection = finish
        if protection is not None:
            x, y = finish_origin_xy
            height, width = alpha16.shape
            geometry = native_finish_geometry(
                (protection.shape[1], protection.shape[0]), (x, y, x + width, y + height)
            )
            result = apply_result_finish(
                result,
                alpha16,
                geometry,
                protection=protection,
                grain=grain,
                grain_off=film_grain_off,
                surface=surface,
                surface_off=surface_texture_off,
            )
    return result


def render_saved_result(project: Path, revision: str, developed_id: str) -> np.ndarray:
    """Compose one explicitly selected saved Result without publishing a preview."""
    return render_saved_result_with_alpha(project, revision, developed_id)[0]


def render_saved_result_with_alpha(
    project: Path,
    revision: str,
    developed_id: str,
    *,
    stars_compare: str = "none",
    include_particles: bool = True,
    surface_texture_off: bool = False,
    film_grain_off: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    """Return the composed native Result and the exact alpha used for it."""
    from .background_light import saved_backgrounds
    from .background_pattern import display_background, pattern_resource_bytes, saved_pattern
    from .effects import effects_stale, saved_shading, saved_spatial_fade
    from .mist import mist_resource_bytes, saved_mist

    foreground, alpha, manifest = saved_layers(project, revision, developed_id)
    weight, opacity = saved_shading(project, revision, alpha, manifest)
    spatial = saved_spatial_fade(project, revision, alpha, manifest)
    directory = saved_asset(project, f"revisions/{revision}")
    base, background = saved_backgrounds(project, directory, manifest)
    height, width = alpha.shape
    check_space(
        project,
        foreground.nbytes * 8
        + 16 * 1024**2
        + (mist_resource_bytes(width, height) if "mist" in manifest else 0)
        + (pattern_resource_bytes(width, height) if "background_pattern" in manifest else 0)
        + (cloud_resource_bytes(width, height) if "cloud" in manifest else 0),
    )
    shown = display_background(
        background, saved_pattern(project, directory, manifest, off=effects_stale(manifest))
    )
    target = (
        base if base is not None else np.zeros_like(foreground) if spatial is not None else None
    )
    stale = effects_stale(manifest)
    result = compose_native_result(
        foreground,
        alpha,
        weight,
        opacity,
        background16=background,
        display_background16=shown,
        spatial_fade=spatial,
        fade_background16=target,
        cloud=saved_cloud(project, directory, manifest, effects_off=stale),
        mist=saved_mist(project, directory, manifest, effects_off=stale),
        finish=load_result_finish(project, directory, manifest, effects_off=stale),
        surface_texture_off=surface_texture_off,
        film_grain_off=film_grain_off,
        stars_compare=stars_compare,
        include_particles=include_particles,
        stars=load_native_stars(
            project,
            directory,
            manifest,
            alpha16=alpha,
            effects_off=stale,
            stars_compare=stars_compare,
            include_particles=include_particles,
            retained_bytes=foreground.nbytes,
        ),
    )
    return result, alpha


def publish_artifacts(stage: Path, destination: Path) -> None:
    """Validate identical reuse; differing or incomplete existing deliveries are preserved."""
    for path in stage.rglob("*"):
        if path.is_file():
            with path.open("rb") as stream:
                os.fsync(stream.fileno())
    for path in sorted((p for p in stage.rglob("*") if p.is_dir()), reverse=True):
        _sync_directory(path)
    _sync_directory(stage)
    if destination.exists() or destination.is_symlink():
        if destination.is_symlink() or not destination.is_dir():
            raise ProjectError("Output collision; existing delivery preserved")
        expected = {
            str(p.relative_to(stage)): digest(p.read_bytes())
            for p in stage.rglob("*")
            if p.is_file()
        }
        actual = {
            str(p.relative_to(destination)): digest(p.read_bytes())
            for p in destination.rglob("*")
            if p.is_file() and not p.is_symlink()
        }
        if expected != actual or any(p.is_symlink() for p in destination.rglob("*")):
            raise ProjectError("Output collision: differing existing files preserved")
    else:
        _publish_new_directory(stage, destination)
        _sync_directory(destination.parent)


def _pixel_digest(pixels: np.ndarray) -> str:
    value = hashlib.sha256()
    for row in pixels:
        value.update(row.tobytes())
    return value.hexdigest()


_TIFF_HASH_BLOCK = 65536
_REVERSED_BITS = bytes(int(f"{n:08b}"[::-1], 2) for n in range(256))


def _tiff_sample_blocks(
    tiff: tifffile.TiffFile,
    offset: int,
    count: int,
    samples: int,
    *,
    predictor: int = 1,
    fillorder: int = 1,
) -> Iterator[np.ndarray]:
    """Read a run of complete pixels in native sample byte order."""
    dtype = np.dtype(tiff.byteorder + "u2")
    tiff.filehandle.seek(offset)
    per_block = _TIFF_HASH_BLOCK // (2 * samples)
    carry = None
    while count:
        pixels = min(count, per_block)
        length = 2 * samples * pixels
        block = tiff.filehandle.read(length)
        if len(block) != length:
            raise ProjectError("Truncated selected RGB16 samples")
        if fillorder == 2:
            block = block.translate(_REVERSED_BITS)
        values = np.frombuffer(block, dtype=dtype).astype(np.uint16, copy=False)
        if predictor == 2:
            # Horizontal differences restart at each encoded strip/tile row.
            values = np.cumsum(values.reshape(pixels, samples), dtype=np.uint16, axis=0)
            if carry is not None:
                values += carry
            carry = values[-1].copy()
        yield values
        count -= pixels


def _tiff_raster_blocks(page: tifffile.TiffPage) -> Iterator[np.ndarray]:
    """Traverse decoded C-order sample runs across strips/tiles, excluding physical padding."""
    file_bytes = page.parent.filehandle.size
    planes, depth, height, width, samples = page.shaped
    tile_w = page.tilewidth if page.is_tiled else width
    tile_h = page.tilelength if page.is_tiled else page.rowsperstrip
    tile_d = page.tiledepth if page.is_tiled else 1
    across = (width + tile_w - 1) // tile_w
    down = (height + tile_h - 1) // tile_h
    deep = (depth + tile_d - 1) // tile_d
    if len(page.dataoffsets) != planes * deep * down * across:
        raise ProjectError("Invalid selected RGB16 segment table")
    if page.bitspersample != 16 or page.predictor not in (1, 2):
        raise ProjectError("Invalid selected RGB16 sample encoding")
    for line in range(planes * depth * height):
        plane_z, y = divmod(line, height)
        plane, z = divmod(plane_z, depth)
        segment = ((plane * deep + z // tile_d) * down + y // tile_h) * across
        for column in range(across):
            i = segment + column
            n = min(tile_w, width - column * tile_w)
            offset, extent = page.dataoffsets[i], page.databytecounts[i]
            if not offset or not extent:
                # TIFF sparse strips/tiles have no stored sample data.
                remaining = n * samples
                while remaining:
                    length = min(remaining, _TIFF_HASH_BLOCK // 2)
                    yield np.full(length, page.nodata, dtype=np.uint16)
                    remaining -= length
                continue
            stored_w, stored_h = tile_w, tile_h
            if page.is_tiled:
                # tifffile unpacks whole uint16 samples and trims excess after
                # a full tile. A short tile must fit one of its two edge shapes.
                available = min(extent, max(0, file_bytes - offset)) // 2
                if available < tile_d * tile_h * tile_w * samples:
                    stored_h = min(tile_h, height - (y // tile_h) * tile_h)
                    stored_d = min(tile_d, depth - (z // tile_d) * tile_d)
                    edge = stored_d * stored_h * samples
                    if available == edge * n:
                        stored_w = n
                    elif available != edge * tile_w:
                        raise ProjectError("Invalid selected RGB16 tile extent")
            row = (z % tile_d) * stored_h + y % tile_h
            start = row * stored_w * samples * 2
            if start + n * samples * 2 > extent:
                raise ProjectError("Invalid selected RGB16 segment extent")
            yield from _tiff_sample_blocks(
                page.parent,
                offset + start,
                n,
                samples,
                predictor=page.predictor,
                fillorder=page.fillorder,
            )


def _tiff_pixel_digest(path: Path, size: tuple[int, int]) -> str:
    """Hash the same decoded RGB16 sample order as read_rgb16, with bounded scratch."""
    checksum = hashlib.sha256()
    with tifffile.TiffFile(path) as tiff:
        page = tiff.pages[0]
        if (
            not isinstance(page, tifffile.TiffPage)
            or len(tiff.pages) != 1
            or int(page.compression) != 1
            or page.dtype != np.dtype("uint16")
            or page.shape != (*size[::-1], 3)
            or page.tags.get(34675) is None
            or page.tags[34675].value != srgb_profile()
        ):
            raise ProjectError("Invalid uncompressed selected RGB16 TIFF")
        if not page.dataoffsets or len(page.dataoffsets) != len(page.databytecounts):
            raise ProjectError("Invalid selected RGB16 segment table")
        pixels = size[0] * size[1]
        if page.is_final and page.dataoffsets[0] and sum(page.databytecounts) >= 6 * pixels:
            blocks = _tiff_sample_blocks(tiff, page.dataoffsets[0], pixels, 3)
        else:
            blocks = _tiff_raster_blocks(page)
        for block in blocks:
            checksum.update(block)
    return checksum.hexdigest()


def _file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _write_framed_rgb8(
    path: Path, pixels: np.ndarray, *, backdrop_only: np.ndarray | None = None
) -> str:
    """Keep conversion scratch to one row."""
    expected = hashlib.sha256()
    with Image.new("RGB", (pixels.shape[1], pixels.shape[0])) as image:
        for y, row in enumerate(pixels):
            converted = result_rgb8(
                row[None],
                backdrop_only=None if backdrop_only is None else backdrop_only[y : y + 1],
                origin_xy=(0, y),
            )[0]
            expected.update(converted.tobytes())
            with Image.fromarray(converted[None]) as strip:
                image.paste(strip, (0, y))
        image.save(path, icc_profile=srgb_profile())
    return expected.hexdigest()


def _verify_framed_png(path: Path, mode: str, size: tuple[int, int], expected: str) -> None:
    with Image.open(path, formats=["PNG"]) as image:
        if (
            image.mode != mode
            or image.size != size
            or image.info.get("icc_profile") != srgb_profile()
        ):
            raise ProjectError("Framed viewing PNG round trip/profile failed")
        actual = hashlib.sha256()
        for y in range(size[1]):
            with image.crop((0, y, size[0], y + 1)) as row:
                actual.update(row.tobytes())
        if actual.hexdigest() != expected:
            raise ProjectError("Framed viewing PNG round trip/profile failed")


def _check_flat_delivery(directory: Path, names: set[str]) -> None:
    """Compact presentations have exactly these regular files, including on reuse."""
    if directory.is_symlink() or not directory.is_dir():
        raise ProjectError("Output collision; existing delivery preserved")
    members = list(directory.iterdir())
    if {path.name for path in members} != names or any(
        not stat.S_ISREG(path.lstat().st_mode) for path in members
    ):
        raise ProjectError("Output collision: unexpected delivery members preserved")


EXPORT_VERSION = "requested-result-v5"
MIST_EXPORT_VERSION = "requested-result-v6"
LIT_FADE_EXPORT_VERSION = "requested-result-v7"
VAPOR_EXPORT_VERSION = "requested-result-v8"
WISPY_VAPOR_EXPORT_VERSION = "requested-result-v9"
CLOUD_EXPORT_VERSION = "requested-result-v10"
STARS_EXPORT_VERSION = "requested-result-v11"
RIM_EXPORT_VERSION = "requested-result-v12"
SUBJECT_STARS_EXPORT_VERSION = "requested-result-v13"
AUTHORED_STARS_EXPORT_VERSION = "requested-result-v14"
STARS_APPEARANCE_EXPORT_VERSION = "requested-result-v15"
RESULT_FINISH_EXPORT_VERSION = "result-finish-v1"
_FINISH_PROTECTION = "result_finish_protection.png"
_FINISH_KINDS = ("surface_texture", "film_grain")


def _finish_delivery_roles(manifest: dict[str, Any]) -> dict[str, str]:
    roles = {}
    for kind in _FINISH_KINDS:
        if kind not in manifest:
            continue
        prefix = kind.replace("_", "-")
        roles.update(
            {
                f"{kind}_{name}": f"{prefix}/{name}"
                for name in ("settings.json", "area.json", "clear16.png")
            }
        )
        roles[_FINISH_PROTECTION] = "supports/protection.png"
    if "surface_texture" in manifest:
        roles["surface_material16.png"] = "surface-texture/material16.png"
        roles["surface_material.json"] = "surface-texture/material.json"
    return roles


def _finish_delivery_binding(
    project: Path, manifest: dict[str, Any], *, selected_digest: str | None
) -> dict[str, Any] | None:
    roles = _finish_delivery_roles(manifest)
    if not roles:
        return None
    from .mist import MIST_MEMBERS

    if selected_digest is None:
        raise ProjectError("Missing verified pre-finish foreground selection")
    saved = revision_hashes(manifest)
    roles["alpha16.png"] = "base_alpha16.png"
    upstream = {
        "shadow_weight16.png": "shadow_weight16.png",
        "background_rgb16.tif": "background/background_rgb16.tif",
        "background_light_rgb16.tif": "background_light/light_rgb16.tif",
        **{name: role for name, (role, _) in _CLOUD_DELIVERY_ROLES.items()},
        **{name: role for name, (role, _) in _STARS_DELIVERY_ROLES.items()},
        **{f"mist_{name}": f"mist/{name}" for name in MIST_MEMBERS},
        **{name.replace("/", "_"): name for name in PATTERN_FILES},
    }
    if "spatial_fade" in manifest:
        upstream.update(
            {
                f"spatial_fade_{name}": f"effects/spatial-fade/{name}"
                for name in spatial_fade_files(manifest["spatial_fade"])
            }
        )
    roles.update(
        {
            name: role
            for name, role in upstream.items()
            if role in saved
            and (name != "cloud_hard_protection.png" or "cloud" in manifest)
            and (name != "stars_hard_protection.png" or "stars" in manifest)
        }
    )
    binding: dict[str, Any] = {
        "version": RESULT_FINISH_EXPORT_VERSION,
        "upstream_export_version": _upstream_delivery_version(manifest),
        "effects": {name: manifest[name] for name in _FINISH_KINDS if name in manifest},
        "native_operands_sha256": {name: saved[role] for name, role in roles.items()},
        "foreground_pixel_sha256": selected_digest,
    }
    if "surface_texture" in manifest:
        from .surface_material import validate_surface_material_descriptor

        directory = saved_asset(project, f"revisions/{manifest['revision']}")
        descriptor = validate_surface_material_descriptor(
            json.loads(
                revision_asset(
                    project, directory, manifest, "surface-texture/material.json"
                ).read_bytes()
            )
        )
        binding["material_dimensions_wh"] = [descriptor["width"], descriptor["height"]]
    if "shading" in manifest:
        binding["native_operands_sha256"]["shading_settings.json"] = digest(
            _json_bytes(_delivery_effect_record(manifest["shading"]))
        )
    return binding


def _finish_sampling_record(
    native_size: tuple[int, int],
    mode: str,
    rectangle: tuple[int, int, int, int],
    sampling: SeriesSamplingPlan | None = None,
) -> dict[str, Any]:
    return {
        "version": "developed-centres-categorical-support-v1",
        "native_dimensions_wh": list(native_size),
        "mode": mode,
        **(
            {"plan": sampling.to_dict()}
            if sampling is not None
            else {"source_rect_xyxy": list(rectangle)}
        ),
    }


def _finish_replay_retained_bytes(
    native_size: tuple[int, int], output_size: tuple[int, int]
) -> int:
    return 28 * (native_size[0] * native_size[1]) + 6 * (output_size[0] * output_size[1])


_RIM_DELIVERY_ROLES = {
    "rim_settings.json": (RIM_SETTINGS_ROLE, "settings_sha256"),
    "rim_area.json": (RIM_AREA_ROLE, "area_sha256"),
    "rim_weight16.png": (RIM_WEIGHT_ROLE, "weight_sha256"),
    "rim_alpha16.png": (RIM_ALPHA_ROLE, "alpha_sha256"),
    "rim_hard_protection.png": (RIM_PROTECTION_ROLE, "protection_sha256"),
}
_STARS_DELIVERY_ROLES = {
    "stars_settings.json": ("stars/settings.json", "settings_sha256"),
    "stars_hard_protection.png": ("supports/protection.png", "protection_sha256"),
    "alpha16.png": ("base_alpha16.png", "alpha_sha256"),
}
_STARS_CHAIN = (
    "selected-foreground",
    "freeze-spatial-fade",
    "stars-relief",
    "shading-or-spatial-fade",
    "alpha-and-displayed-backdrop",
    "cloud",
    "mist-or-vapor",
    "stars-base-near-far",
)
_CLOUD_DELIVERY_ROLES = {
    **{f"cloud_{name}": (f"cloud/{name}", kind) for name, kind in CLOUD_MEMBERS.items()},
    "cloud_hard_protection.png": ("supports/protection.png", "protection_sha256"),
}


def _delivery_effect_record(record: dict[str, Any]) -> dict[str, Any]:
    """Export finite recovery settings, rather than arbitrary private revision annotations."""
    keys = {
        "schema_version",
        "enabled",
        "stale",
        "settings",
        "opacity",
        "algorithm",
        "developed_id",
        "alpha_sha256",
        "support_sha256",
        "protection_sha256",
        "area_sha256",
        "candidate_comparison",
        "scope_xyxy",
        "weight_sha256",
        "corrected_sha256",
        "reduction_sha256",
        "reduction_area_sha256",
        "reduction_algorithm",
    }
    return {key: value for key, value in record.items() if key in keys}


def _export_execution_identity() -> dict[str, Any]:
    try:
        packages = {
            name: importlib.metadata.version(name) for name in ("numpy", "Pillow", "tifffile")
        }
    except importlib.metadata.PackageNotFoundError as error:
        raise ProjectError(
            "Cannot identify export encoding runtime; delivery not generated"
        ) from error
    return {
        "version": EXPORT_VERSION,
        "python": {"implementation": platform.python_implementation(), "version": sys.version},
        "packages": packages,
        "tiff": "uncompressed-rgb16-srgb-v1",
        "png": "uint8-straight-srgb-zlib6-v1",
        "rounding": "NumPy float64 ties-to-even",
        "icc_profile_sha256": digest(srgb_profile()),
    }


_STARS_RENDER_NOTES = """Use the saved numerical runtime.
Freeze the spatial-fade amount q from selected pre-relief foreground_rgb16.tif. For Result only,
use integer native (x,y) for each oval. Rotate its offset into principal axes and divide by the
two radii. For elliptical radius r, z=clip((1-r)/softness,0,1), weight=z*z*(3-2*z).
A missing oval has weight zero. t=lift_ev*lift_weight-shade_ev*shade_weight. Decode straight F
to linear sRGB. Gain is 2**t for shade or 1+(2**t-1)*(1-max(F)) for lift. Apply the common gain
and encode to RGB16 with ties to even. Preserve F exactly at zero alpha, lock, zero t or relief OFF.
Compose this relieved F with the frozen q or inward shading, then alpha and the displayed backdrop.
Blend Cloud, then Mist/Vapor, then particles. Source, Alpha, Black, Gray, White and straight
transparent bypass both Stars stages. Master OFF preserves both incoming operands. Count or
Amount zero bypasses particles only. Depth zero bypasses only accents.

The particle field uses native pixel edges, so oval sample (i,j) occupies [i,i+1] x [j,j+1].
For point index i and channel c=0..3 hash uint32 coordinates by coordinate_hash32(i,c,seed XOR
domain), u=(hash+0.5)/2**32. Domains are base 0x53544152, near 0x4E454152 and far 0x46415221.
Centres are (W*u0,H*u1). Count selects the base prefix before occlusion and locks. Base sigma
and intrinsic intensity are (.40+.50*u2,.40+.60*u3) for i<192 and (.15+.20*u2,.08+.17*u3)
thereafter. Near contributes four accents (2+3*u2,.04+.06*u3) and far twelve
(.75+1.25*u2,.08+.12*u3) when selected. Scale every sigma by min(W,H)/1024.
g(d,s)=max(exp(-d*d/(2*s*s))-exp(-4.5),0)/(1-exp(-4.5)) on |d|<3*s, zero outside.
Use the separable product and integrate each axis between the clipped pixel/support edges
with erf, dividing by the full footprint area. Base indices 0,64,128 use 0.8 core plus 0.1 each
at sigmas (3s,0.16s) and (0.16s,3s). """

_STARS_LEGACY_VISIBILITY_NOTES = """Far integrates each native cell multiplied by
(1-alpha16/65535); near and base ignore alpha. """

_STARS_SUBJECT_VISIBILITY_NOTES = """Far retains its native-cell alpha occlusion.
Base stars and Near accents also use the full native alpha. Estimate area from the mean
alpha/65535 at up to 128 midpoint samples per axis, multiplied by W*H. With no estimated
area, skip foreground glints. Otherwise take R=max(1,0.4*sqrt(area/pi)) native pixels.
For centres with positive alpha, sample eight equal-area rings at R*sqrt((j+0.5)/8) with
32 directions per ring, using angle 2*pi*(k+(j%2)/2)/32. Floor the offset point to select a
native alpha cell and clamp it to the source. Let c be mean coverage and b be the length of
the sum of coverage-weighted unit directions divided by total coverage (zero if empty).
With S(t)=z*z*(3-2*z) and z=clip(t,0,1), retain a foreground fraction g=centre alpha/65535
when hash channel 4 is strictly below 0.01+0.69*S((0.85-c)/0.50)*S((b-0.20)/0.59).
Otherwise g=0. Integrate (1-g)*(1-alpha16/65535) times the original profile over each native
cell. Add g times a compact core and halo with sigmas s and 3s. Their peak weights are
0.8*H and (0.2/9)*H, with H=sum(original weight*sx*sy/s**2). This preserves the integrated
energy before clipping. Count still selects the same prefix. Apply the same hard locks to both.
"""

_STARS_COMPOSITION_NOTES = """Multiply each point mean by intrinsic intensity,
Amount and, for near/far, Depth. In ascending base, near, far order compute e=1-product(1-e_i).
Screen once in linear sRGB: F+(1-F)*e. Encode and round once to RGB16. Zero emission and locks
preserve incoming RGB16 exactly. RGB8 retains the underlying backdrop-dither policy.

Final Add margins copies the decorated native rectangle without resampling; its exterior has no
Stars. Match series preserves its output-coordinate backdrop. At actual resize, sample and clip
premultiplied RGB with sampled alpha, recover straight colour for relief, use area-averaged
native oval weights, then re-premultiply without intermediate RGB16 rounding. Keep the original
sampled spatial-fade weight and existing inward shading. This approximates native relief followed
by resizing. Integrate particles over actual inverse-transformed output pixel edges, including
sub-native footprints. A categorical lock anywhere in the optical or contributing subject-filter
support blocks both changes. Integer native placement uses the exact aligned lock.
"""

_STARS_NATIVE_REPLAY_START = """To replay an editable native folder with the matching Blackmask/runtime, run this Python
from that folder. The result variable receives a new RGB16 array using only native operands.

BEGIN PYTHON REPLAY
import json
from pathlib import Path
import numpy as np
from PIL import Image
from blackmask.background_light import combine_background_light
from blackmask.background_pattern import PatternOperands, display_background
from blackmask.cloud import CloudOperands
from blackmask.export import compose_native_result, read_rgb16
from blackmask.mist import MistOperands
from blackmask.spatial_fade import SpatialFadeOperands
from blackmask.stars import StarsOperands, make_star_catalog, stars_active

def settings(name):
    return json.loads(Path(name).read_bytes())

def plane(name):
    with Image.open(name) as image:
        return np.array(image)

record = settings("manifest.json")
foreground = read_rgb16(Path("foreground_rgb16.tif"))
alpha = plane("alpha16.png")
size = (alpha.shape[1], alpha.shape[0])
base = read_rgb16(Path("background_rgb16.tif")) if "background" in record else np.zeros_like(foreground)
lit = base
if "background_light" in record:
    lit = combine_background_light(base, read_rgb16(Path("background_light_rgb16.tif")),
                                   enabled=record["background_light"]["settings"]["enabled"])
shown = None
if "background_pattern" in record:
    shown = display_background(lit, PatternOperands(settings("background_pattern_settings.json"),
                                                    plane("background_pattern_weight16.png")))
spatial = None
if "spatial_fade" in record:
    reduction = Path("spatial_fade_reduction16.png")
    spatial = SpatialFadeOperands(plane("spatial_fade_weight16.png"),
                                  plane("spatial_fade_protection16.png") != 0,
                                  settings("spatial_fade_settings.json"),
                                  plane(reduction) if reduction.exists() else None)
shading = record.get("shading", {})
weight = plane("shadow_weight16.png") if shading else None
opacity = shading["opacity"] if shading.get("enabled") else 0
cloud = None
if "cloud" in record:
    cloud = CloudOperands(plane("cloud_density16.png"), plane("cloud_light16.png"),
                          plane("cloud_clear16.png"), settings("cloud_settings.json"),
                          settings("cloud_area.json"), size)
mist = None
if "mist" in record:
    mist = MistOperands(plane("mist_density16.png"), plane("mist_clear16.png"),
                        settings("mist_settings.json"))
value = settings("stars_settings.json")
stars = None
if stars_active(value):
    stars = StarsOperands(value, make_star_catalog(value["seed"], size), size, alpha,
                          plane("stars_hard_protection.png")"""

_STARS_NATIVE_REPLAY_END = """)
result = compose_native_result(foreground, alpha, weight, opacity, background16=lit,
                               display_background16=shown, spatial_fade=spatial,
                               fade_background16=base, cloud=cloud, mist=mist, stars=stars)
END PYTHON REPLAY
"""


def _delivery_notes(
    record: dict[str, Any], *, legacy_finish_notes: Literal["formula", "stars-replay"] | None = None
) -> bytes:
    mode = record["mode"]
    has_pattern = "background_pattern" in record
    lit_fade_target = uses_lit_fade_target(record.get("spatial_fade"))
    has_curve = "local_tone_curve" in record["effects"]
    has_texture = "local_texture" in record["effects"]
    has_rim = "rim_light" in record
    foreground_effects = (
        "Local sharpening, local exposure, Local tone curve and Shadow fade"
        if has_curve
        else "Local sharpening, local exposure and Shadow fade"
    )
    if has_texture:
        foreground_effects = foreground_effects.replace(
            " and Shadow fade", ", Local texture and Shadow fade"
        )
    if has_rim:
        foreground_effects = foreground_effects.replace(
            " and Shadow fade", ", Rim Light and Shadow fade"
        )
    text = record["label"] + "\nProcessed sRGB RGB16 TIFF; PNGs are reduced-precision views. "
    text += f"Selected foreground already includes {foreground_effects}; apply none again. "
    text += "Result/black use encoded-sRGB alpha and shading once. The optional straight RGBA8 view contains baked shading at effective opacity (saved opacity only when enabled); use opacity 0 when shading is disabled or absent. Its RGB is not alpha-multiplied.\n"
    if "background_light" in record:
        light_effect = (
            "With Lit backdrop, enabled Fade uses B1 for the Result. Alpha stays saved. Background light"
            if lit_fade_target
            else "Light never changes the foreground contribution or alpha; it"
        )
        text += f"Background light is separate from the unlit base B0. Native editable deliveries retain background_rgb16.tif as B0 (missing means zero), background_light_rgb16.tif as L16, and background_light_settings.json, including OFF. When enabled, B1=encode_srgb(clamp(decode_srgb(B0)+decode_srgb(L16),0,1)); encode to RGB16 with float64 ties-to-even and copy zero-light pixels exactly. OFF uses B1=B0. Native replay reads saved L16 without generating it. {light_effect} can clip a bright backdrop, so lower brightness to retain variation. Black/transparent diagnostics never display light.\n"
    elif lit_fade_target:
        text += "Fade target is Lit backdrop. B1 equals B0 when Background light is absent.\n"
    if has_pattern:
        text += (
            "Background pattern changes only the displayed backdrop B2. Use B1 (the base B0 "
            "when light is absent) as the starting backdrop. Decode the native signed weights "
            "as (code - 32768) / 32767. Reverse optionally changes the sign. Mix B1 toward "
            "Tone 1 for negative weights or Tone 2 for positive weights in linear sRGB, with "
            "strength times absolute weight. Encode B2 as RGB16. OFF and zero weights use B1 "
            "exactly. Composite the existing subject contribution with B2 times one minus "
            "alpha, then apply saved Mist when present. The subject fade target is still "
            "B0 or B1. Black and transparent views omit the pattern. Native editable delivery "
            "retains background_pattern_weight16.png and background_pattern_settings.json.\n"
        )
        if mode in {"match-series", "saved-placement"}:
            text += (
                "Sample the saved shape settings at native=(output+0.5-translation)/scale-0.5, "
                "including outside the transformed source frame. Layout records the transform.\n"
            )
    if mode == "add-margins":
        text += "The native image is copied without resampling; margins extend saved backdrop edge pixels. Optional straight RGBA has zero RGBA margins.\n"
    elif mode == "saved-placement":
        text += "The saved placement uses the original pixel scale and integer translation. Native controls and coordinates remain in the editable member.\n"
    elif mode == "match-series":
        if "background_light" in record:
            series_target = "targets B1 for Result" if lit_fade_target else "still targets B0"
            text += f"This is a resized presentation using existing photographed detail. Regenerate B0 at full output dimensions; evaluate the delivered light settings at native coordinates (X+0.5-tx)/scale-0.5 and (Y+0.5-ty)/scale-0.5, including outside the transformed native rectangle. Combine once into B1; spatial fade {series_target}. The manifest freezes scale/translation and native companion identity. Enlargement adds no captured detail; reduction can hide fine features.\n"
        else:
            text += "This is a resized presentation using existing photographed detail. The saved backdrop recipe is regenerated at final output dimensions. Enlargement adds no captured detail; reduction can hide fine features.\n"
    if mode != "native":
        text += (
            "Composition acceptance is recorded.\n"
            if record.get("presentation_accepted")
            else "No composition acceptance is recorded.\n"
        )
        companion = record.get("editable_companion_request")
        if companion is not None:
            text += f"Keep this presentation and native editable folder {companion['directory_name']} together for portable editing. The manifest freezes presentation settings and exact companion hashes.\n"
        else:
            text += "Editable layers were not requested.\n"
    if "editable" in record["requested_variants"] and mode == "native":
        formula_result = (
            "pre-finish RGB16 composition"
            if "result_finish" in record and legacy_finish_notes is None
            else "Result"
        )
        if has_pattern:
            text += (
                f"Reconstruct native {formula_result} from the saved compositing formula below. "
                "F is the saved foreground before shading and spatial fade. A and W divide "
                "scalar16 by 65535. Use opacity 0 when shading is disabled or absent, otherwise "
                "use saved shading.opacity. Missing W or B0 means zero. Scalar16 masks have no "
                "ICC/gamma.\n"
            )
        elif "background_light" in record:
            text += f"Native editable F/A/W/opacity/B0/L16 reconstruct {formula_result}: round(F*A*(1-opacity*W)+B1*(1-A)), float64 ties-to-even after the separate B0/L16 combination above. A and W divide scalar16 by 65535; use opacity 0 when shading is disabled or absent, otherwise saved shading.opacity. Missing W or B0 means zero. Foreground is pre-shading, already sharpened/exposed/faded; unexposed/unfaded/source and independent settings retain recovery. Scalar16 masks have no ICC/gamma.\n"
        else:
            text += f"Native editable F/A/W/opacity/B reconstruct {formula_result}: round(F*A*(1-opacity*W)+B*(1-A)), float64 ties-to-even; A and W divide scalar16 by 65535; use opacity 0 when shading is disabled or absent, otherwise use saved shading.opacity. Missing W or B means zero. Foreground is pre-shading, already sharpened/exposed/faded; unexposed/unfaded/source and independent settings retain recovery. Scalar16 masks have no ICC/gamma.\n"
        if record.get("shadow_fade", {}).get("schema_version") == 3:
            text += "Retain shadow_fade_reduction16.png and shadow_fade_reduction.json, including when Shadow fade is OFF. To edit/replay Shadow fade, start from unfaded_foreground_rgb16.tif: multiply its support/highlight exponent weight by (1-reduction16/65535) exactly once before gain=2**(-6*amount*weight). Alpha gates eligibility; explicit protection copies unfaded RGB exactly. Disabled Shadow fade copies unfaded RGB. Selected foreground_rgb16.tif already includes this result: never fade it again. Then recompute downstream spatial highlights from that selected RGB, retaining spatial reduction independently.\n"
        if "spatial_fade" in record:
            if has_pattern:
                target = "B1" if lit_fade_target else "B0"
                text += (
                    "With enabled Fade into background, derive q from saved geometry, alpha "
                    "eligibility, protection, highlights and any local reduction. For Result, "
                    f"blend F toward {target} in linear sRGB, encode without intermediate "
                    "rounding and composite once over B2 with unchanged A. Disabled Fade "
                    "uses q=0. Black and transparent retain B0 as the fade target. For Match "
                    "series, sample premultiplied P=R(A*F), a=R(A) and Q=R(A*q). Clamp Q "
                    f"to [0,a], blend P/a toward output-coordinate {target} using Q/a where a "
                    "is positive, then composite once over output-coordinate B2. Use B0 for "
                    "transparent and zero its RGB wherever alpha8 rounds to zero.\n"
                )
            elif lit_fade_target:
                text += "With enabled Fade into background, F is pre-spatial and q comes from saved geometry, alpha eligibility, protection, highlights and any local reduction. For Result, blend F toward B1 in linear sRGB. Encode without intermediate rounding and composite once over B1 with unchanged A. Disabled Fade uses q=0. Black and transparent retain B0 as the fade target. For Match series, sample premultiplied P=R(A*F), a=R(A), Q=R(A*q). Clamp Q to [0,a], blend P/a toward output-coordinate B1 using Q/a where a is positive, then composite once over B1. Use B0 for transparent and zero its RGB wherever alpha8 rounds to zero.\n"
            elif "background_light" in record:
                text += "With enabled spatial Fade into background, F is pre-spatial: derive q from saved weight/protection/highlight settings, blend decode_srgb(F) toward decode_srgb(B0) in linear light, encode without intermediate rounding, then composite once against B1 with unchanged A. Disabled spatial settings mean q=0; retain all operands. Black/transparent diagnostics keep B0 as Fade target. For series, sample P=R(A*F), a=R(A), Q=R(A*q), clamp Q to [0,a], blend P/a toward final-coordinate B0 using Q/a, then composite once against B1; zero transparent RGB where output alpha8 rounds to zero. Opaque pixels and protected underlying RGB remain unchanged by light; partial-alpha flattened colour changes naturally.\n"
            else:
                text += "With enabled spatial Fade into background, F is pre-spatial: derive combined q from saved weight/protection/highlight settings, blend decode_srgb(F) toward decode_srgb(B) in linear light, encode once, then composite once with unchanged A. Disabled spatial settings mean q=0; retain all four operands for editing. Black/transparent diagnostics keep selected B as Fade target. For series, sample P=R(A*F), a=R(A), Q=R(A*q), clamp Q to [0,a], blend P/a toward final-coordinate B using Q/a, then composite once; zero transparent RGB where output alpha8 rounds to zero.\n"
            if record["spatial_fade"]["schema_version"] == 2:
                text += "Also retain spatial_fade_reduction16.png and spatial_fade_reduction.json. Multiply q by (1-reduction16/65535) exactly once after protection/highlights and before blending or series sampling of A*q. Alpha is eligibility only; zero reduction preserves the original fade, full reduction removes only this effect. The raster is the rounded maximum of amount times each authored support16 field; overlaps never accumulate.\n"
    if "local_sharpening" in record and "editable" in record["requested_variants"]:
        post_exposure = "Local tone curve, Shadow fade" if has_curve else "Shadow fade"
        unfaded_effects = (
            "sharpening, exposure and the curve" if has_curve else "sharpening and exposure"
        )
        selected_effects = "all four" if has_curve else "all three"
        if has_texture:
            post_exposure = post_exposure.replace("Shadow fade", "Local texture, Shadow fade")
            unfaded_effects = "sharpening, exposure, the curve if saved, and texture"
            selected_effects = foreground_effects
        if has_rim:
            post_exposure = post_exposure.replace("Shadow fade", "Rim Light, Shadow fade")
            unfaded_effects += ", then Rim Light"
            selected_effects = foreground_effects
        text += (
            "Replay Local sharpening from unsharpened_foreground_rgb16.tif (cleanup-selected RGB), "
            "sharpening_support16.png/protection16.png/alpha16.png and sharpening_settings.json. "
            f"Apply linear-srgb-local-sharpening-v1 once, then exposure, {post_exposure}, shading or "
            "spatial fade, then alpha/background composition. Unexposed RGB already includes "
            f"sharpening; unfaded RGB includes {unfaded_effects}; foreground includes "
            f"{selected_effects}. These are alternative starting points: never sharpen them twice. "
            "Optional sharpening_area.json retains authored geometry. Older applications cannot "
            "reliably read new sharpening records; keep pre-feature projects/exports for them.\n"
        )
    if "local_tone_curve" in record:
        next_stage = "Local texture, then Shadow fade" if has_texture else "Shadow fade"
        if has_rim:
            next_stage = next_stage.replace("Shadow fade", "Rim Light, then Shadow fade")
        text += (
            "For Local tone curve replay, start with uncurved_foreground_rgb16.tif after Exposure. "
            "Apply linear-srgb-local-tone-curve-v1 with tone_curve_support16.png, "
            "tone_curve_protection16.png, tone_curve_alpha16.png and tone_curve_settings.json. "
            "Retain tone_curve_area.json when present. OFF copies uncurved RGB exactly. "
            f"Apply {next_stage} next when enabled. Unfaded RGB already includes the curve. "
            "Starting from foreground_rgb16.tif, proceed directly to shading or spatial fade and "
            "alpha/background composition. Curve-bearing revisions require the updated reader.\n"
        )
    if "local_texture" in record:
        after_texture = "Rim Light, then Shadow fade" if has_rim else "Shadow fade next"
        starting_layers = (
            "Rim Light and Texture. Use selected foreground to start after Shadow fade. "
            if has_rim
            else "Texture. Starting from selected foreground skips both Texture and Shadow fade. "
        )
        text += (
            "For Local texture replay, start with untextured_foreground_rgb16.tif after the tone curve. "
            "Apply linear-srgb-local-texture-v1 with texture_support16.png, texture_protection16.png, "
            "texture_alpha16.png and texture_settings.json. Retain texture_area.json for editing. "
            f"OFF copies untextured RGB exactly. Apply saved {after_texture}, then shading or spatial "
            f"fade and composition using the delivered alpha16.png. Starting from unfaded RGB skips {starting_layers}"
            "Use the recorded numerical runtime for exact Texture replay.\n"
        )
    if "result_compositing" in record:
        text += "Saved compositing: " + record["result_compositing"] + "\n"
    if "cloud" in record:
        text += "Apply linear-srgb-cloud-v1 after subject and displayed backdrop composition and before Mist or Vapor. Black and transparent variants bypass Cloud.\n"
        if mode == "native" and "editable" in record["requested_variants"]:
            text += "Use the three saved cloud scalar16 PNGs and cloud_settings.json. The recorded coverage and clearance geometry is in cloud_area.json. The separately bound cloud_hard_protection.png is the categorical native lock bitmap.\n"
        elif mode == "add-margins":
            text += "Copy the native Result exactly. Apply Cloud once on the extended pre-Cloud backdrop, using analytic exterior density and light and edge-clamped authored coverage and clearance.\n"
        elif mode in {"match-series", "saved-placement"}:
            text += "Use saved Cloud samples in bounds and analytic exterior fields with edge-clamped coverage and clearance. The positive box filter averages opacity and opacity-weighted linear light and enforces exact full-clear bypass on the combined optical and subject support.\n"
    if "mist" in record:
        text += "Mist applies once to Result after foreground and backdrop composition. Black and transparent views bypass Mist.\n"
        if record["export_version"] == VAPOR_EXPORT_VERSION:
            text += "Vapor replay requires support for linear-srgb-vapor-v1.\n"
        if record["export_version"] == WISPY_VAPOR_EXPORT_VERSION:
            text += "Vapor replay requires support for linear-srgb-vapor-v2.\n"
        if mode == "native" and "editable" in record["requested_variants"]:
            text += (
                "Keep mist_density16.png, mist_clear16.png, mist_settings.json and mist_area.json, including with Mist OFF. "
                "Rebuild the pre-Mist Result from the native operands. Blend its decoded linear sRGB toward the decoded tint with "
                "opacity (density16/65535)*(1-clear16/65535), then encode and round to RGB16. "
                "OFF and zero opacity keep the pre-Mist pixels exact. The native replay uses the saved maps.\n"
            )
        elif mode == "add-margins":
            text += "Copy the native Result exactly. Sample the versioned Mist field on margin pixels at translated native sample centres over the extended backdrop, with clearance clamped to the native boundary.\n"
        elif mode in {"match-series", "saved-placement"}:
            text += "Use the frozen series layout and companion Mist maps and settings. Project native clearance through the saved sampling geometry, including fully clear samples within the Lanczos support. Sample and taper the versioned Mist field at output pixel centres.\n"
    if "stars" in record:
        algorithm = validate_stars_algorithm(record["stars"]["algorithm"])
        subject_aware = algorithm == SUBJECT_STARS_ALGORITHM
        authored = record["stars"]["schema_version"] >= 2
        appearance = record["stars"]["schema_version"] == 3
        render_notes = _STARS_RENDER_NOTES
        visibility = (
            _STARS_SUBJECT_VISIBILITY_NOTES if subject_aware else _STARS_LEGACY_VISIBILITY_NOTES
        )
        composition = _STARS_COMPOSITION_NOTES
        if algorithm == VARIED_STARS_ALGORITHM:
            render_notes = render_notes.split("\n\nThe particle field", 1)[0] + "\n\n"
            visibility = (
                "Rebuild the varied catalogue with its saved algorithm and seed. Count selects "
                "the base prefix, including the first eligible subject glows. The native matte "
                "attenuates base background, Near background and Far particles.\n"
            )
        if authored:
            render_notes = render_notes.replace(
                "Count or\nAmount zero bypasses particles only. Depth zero bypasses only accents.",
                "Count zero keeps authored points. Amount zero mutes particles. "
                "Depth zero keeps base and authored particles.",
            )
            composition = composition.replace(
                "In ascending base, near, far order", "In base, Near, Far, then authored list order"
            ).replace(
                "its exterior has no\nStars.", "its exterior integrates authored emission once."
            )
        text += f"Stars uses {algorithm}. " + render_notes + visibility
        if authored:
            text += (
                f" Authored points use {AUTHORED_STARS_PROFILE}. Their centres and role profiles "
                "stay fixed when the seed changes. In front requires unprotected native alpha "
                "at the centre. Integrate Background through the native matte and across padding "
                "with zero exterior alpha. Saved point placement preserves off-capture registration.\n"
            )
        if appearance:
            composition = composition.replace(
                "compute e=1-product(1-e_i)",
                "compute e=1-product(1-e_i) for each channel",
            )
            text += (
                f" Per-star appearance uses {STARS_APPEARANCE_PROFILE}. Size scales all optical "
                "widths at the saved centre. Warmth weights the integrated emission in linear "
                "RGB with (1, 1 - 0.18t, 1 - 0.78t) for warmth fraction t. "
                "Multiply per-channel transmissions in catalogue order. Use a reader that "
                "supports Stars record schema 3 and this profile.\n"
            )
        text += composition
        if (
            mode == "native"
            and "editable" in record["requested_variants"]
            and ("result_finish" not in record or legacy_finish_notes == "stars-replay")
        ):
            replay = _STARS_NATIVE_REPLAY_START
            if authored:
                replay = replay.replace(
                    'make_star_catalog(value["seed"], size)',
                    'make_star_catalog(value["seed"], size, algorithm=record["stars"]["algorithm"])',
                )
            text += replay
            if subject_aware or authored:
                text += ', algorithm=record["stars"]["algorithm"]'
            text += _STARS_NATIVE_REPLAY_END
    if has_rim:
        text += (
            "\nRim Light uses linear-srgb-selective-rim-v1. The selected native foreground "
            "already includes saved Rim Light followed by Shadow fade.\n"
        )
        if "editable" in record["requested_variants"]:
            text += (
                "Run this from the native editable directory using the recorded runtime. "
                "Start from rim_rgb16, apply saved Shadow fade if enabled, then continue "
                "with the selected render chain. rim_area.json retains the authored "
                "strokes. The rim alpha and protection are frozen build-time dependencies. "
                "Use alpha16.png as current alpha for composition. OFF can retain older geometry.\n"
                "\n"
                "    import json\n"
                "    from pathlib import Path\n"
                "    import numpy as np\n"
                "    from PIL import Image\n"
                "    from blackmask.export import read_rgb16\n"
                "    from blackmask.repair import scalar16\n"
                "    from blackmask.rim_light import apply_rim\n"
                "    with Image.open('rim_hard_protection.png') as image:\n"
                "        protection = np.asarray(image) != 0\n"
                "    rim_rgb16 = apply_rim(\n"
                "        read_rgb16(Path('pre_rim_foreground_rgb16.tif')),\n"
                "        scalar16(Path('rim_alpha16.png')), protection,\n"
                "        scalar16(Path('rim_weight16.png')),\n"
                "        json.loads(Path('rim_settings.json').read_bytes()),\n"
                "    )\n"
            )
    if "result_finish" in record:
        text += (
            "\nResult finishing\n"
            "The RGB16 Result includes Surface texture followed by Film grain after existing scene effects. "
            "Both tonal gates use the same pre-finish Result. Black and transparent variants are delivered "
            "without Surface texture and Film grain.\n"
        )
        if "editable" in record["requested_variants"]:
            text += (
                "Retain the native finishing settings, authored Clear areas, clear maps, shared hard protection, "
                "and Surface material and descriptor if present, including when disabled. "
                "Use blackmask.export.replay_result_finish_delivery(directory, native_directory=...) "
                "to reconstruct RGB16 with the saved operands and sampling. For a native delivery, omit "
                "native_directory. For a framed delivery, supply its native editable companion directory.\n"
            )
    return text.encode()


def _stored_categorical_precision(path: Path) -> int:
    with path.open("rb") as stream:
        header = stream.read(26)
    if len(header) != 26 or header[24] not in (2, 4, 8) or header[25] != 0:
        raise ProjectError("Invalid stored categorical protection precision")
    return header[24]


def _delivery_members(
    request_record: dict[str, Any],
    manifest: dict[str, Any],
    *,
    project: Path | None = None,
) -> dict[str, dict[str, Any]]:
    variants = request_record["requested_variants"]
    width, height = request_record["output_dimensions_wh"]
    rgb = {
        "dimensions_wh": [width, height],
        "precision_bits": 16,
        "mode": "RGB",
        "icc_profile_sha256": digest(srgb_profile()),
    }
    view = {**rgb, "precision_bits": 8}
    members = {
        "result_rgb16.tif": dict(rgb),
        "result_RGB8_VIEW.png": dict(view),
        "recipe.toml": {},
        "README.txt": {},
    }
    if "black" in variants:
        members.update({"black_rgb16.tif": dict(rgb), "black_RGB8_VIEW.png": dict(view)})
    if "transparent" in variants:
        members["transparent_RGBA8_VIEW.png"] = {**view, "mode": "RGBA"}
    if "editable" in variants and request_record["mode"] == "native":
        names = {"foreground_rgb16.tif", "alpha16.png", "source_rgb16.tif"}
        saved = revision_hashes(manifest)
        names.update(
            name for name in ("shadow_weight16.png", "corrected_rgb16.tif") if name in saved
        )
        for effect in ("color_cleanup", "shading"):
            if effect in manifest:
                names.add(effect + "_settings.json")
        if "background" in manifest:
            names.update({"background_rgb16.tif", "background_settings.json"})
        if "background_light" in manifest:
            names.update({"background_light_rgb16.tif", "background_light_settings.json"})
        if "background_pattern" in manifest:
            names.update(name.replace("/", "_") for name in PATTERN_FILES)
        if "mist" in manifest:
            from .mist import MIST_MEMBERS

            names.update(f"mist_{name}" for name in MIST_MEMBERS)
        for section, directory, prefix in (
            ("local_sharpening", "sharpening", "sharpening"),
            ("local_exposure", "exposure", "exposure"),
            ("shadow_fade", "shadow-fade", "shadow_fade"),
        ):
            if section not in manifest:
                continue
            names.update({"unexposed_foreground_rgb16.tif", "base_foreground_rgb16.tif"})
            if section == "local_sharpening":
                names.add("unsharpened_foreground_rgb16.tif")
            if section == "shadow_fade":
                names.add("unfaded_foreground_rgb16.tif")
            files = (
                shadow_fade_files(manifest[section])
                if section == "shadow_fade"
                else (
                    "support16.png",
                    "protection16.png",
                    "alpha16.png",
                    "settings.json",
                    "area.json",
                )
            )
            for name in files:
                if f"effects/{directory}/{name}" in saved:
                    names.add(prefix + "_" + name)
        if "local_tone_curve" in manifest:
            names.add("uncurved_foreground_rgb16.tif")
            names.update(
                "tone_curve_" + name
                for name in (*TONE_CURVE_RASTERS, "settings.json", "area.json")
                if TONE_CURVE_PREFIX + name in saved
            )
        if "local_texture" in manifest:
            names.add("untextured_foreground_rgb16.tif")
            names.update("texture_" + name for name in (*TEXTURE_RASTERS, *TEXTURE_TEXT))
        if "spatial_fade" in manifest:
            names.update(
                "spatial_fade_" + name for name in spatial_fade_files(manifest["spatial_fade"])
            )
        if "cloud" in manifest:
            names.update(_CLOUD_DELIVERY_ROLES.keys() - {"cloud_hard_protection.png"})
            members["cloud_hard_protection.png"] = {
                "dimensions_wh": [width, height],
                "precision_bits": 8,
                "mode": "L",
                "icc_profile_sha256": None,
            }
        if "rim_light" in manifest:
            if project is None:
                raise ProjectError("Rim Light editable inventory requires the saved project")
            names.add("pre_rim_foreground_rgb16.tif")
            names.update(_RIM_DELIVERY_ROLES.keys() - {"rim_hard_protection.png"})
            lock = saved_asset(project, f"revisions/{manifest['revision']}/{RIM_PROTECTION_ROLE}")
            members["rim_hard_protection.png"] = {
                "dimensions_wh": [width, height],
                "precision_bits": _stored_categorical_precision(lock),
                "mode": "L",
                "icc_profile_sha256": None,
            }
        if "stars" in manifest:
            if project is None:
                raise ProjectError("Stars editable inventory requires the saved project")
            # The categorical role was validated in decoded L (0/255). Preserve
            # its physical grayscale precision when copying the exact PNG.
            lock = saved_asset(project, f"revisions/{manifest['revision']}/supports/protection.png")
            precision = _stored_categorical_precision(lock)
            if "cloud_hard_protection.png" in members:
                members["cloud_hard_protection.png"]["precision_bits"] = precision
            names.add("stars_settings.json")
            members["stars_hard_protection.png"] = {
                "dimensions_wh": [width, height],
                "precision_bits": precision,
                "mode": "L",
                "icc_profile_sha256": None,
            }
        for name in names:
            members[name] = (
                dict(rgb)
                if name.endswith(".tif")
                else (
                    {
                        "dimensions_wh": [width, height],
                        "precision_bits": 16,
                        "mode": "I;16",
                        "icc_profile_sha256": None,
                    }
                    if name.endswith(".png")
                    else {}
                )
            )
        if "stars" in manifest:
            # These pre-particle inputs are copied verbatim. Bind them even
            # when spatial fade targets the unlit backdrop or shading is OFF.
            upstream = {
                "shadow_weight16.png": "shadow_weight16.png",
                "background_rgb16.tif": "background/background_rgb16.tif",
                "background_settings.json": "background/settings.json",
                "background_light_rgb16.tif": "background_light/light_rgb16.tif",
                "background_light_settings.json": "background_light/settings.json",
            }
            if "spatial_fade" in manifest:
                upstream.update(
                    {
                        "spatial_fade_" + name: "effects/spatial-fade/" + name
                        for name in spatial_fade_files(manifest["spatial_fade"])
                    }
                )
            for name, role in upstream.items():
                if name in members:
                    members[name]["sha256"] = saved[role]
        finish_binding = request_record.get("result_finish")
        if finish_binding is not None:
            if project is None:
                raise ProjectError("Result finish editable inventory requires the saved project")
            lock = saved_asset(project, f"revisions/{manifest['revision']}/supports/protection.png")
            members[_FINISH_PROTECTION] = {
                "dimensions_wh": [width, height],
                "precision_bits": _stored_categorical_precision(lock),
                "mode": "L",
                "icc_profile_sha256": None,
            }
            for name in _finish_delivery_roles(manifest).keys() - {_FINISH_PROTECTION}:
                if name.endswith(".png"):
                    members[name] = {
                        "dimensions_wh": finish_binding["material_dimensions_wh"]
                        if name == "surface_material16.png"
                        else [width, height],
                        "precision_bits": 16,
                        "mode": "I;16",
                        "icc_profile_sha256": None,
                    }
                else:
                    members[name] = {}
    return members


def _validate_bound_native_png(path: Path, size: list[int]) -> None:
    """The authoritative hash already verifies pixels (including categorical locks).
    Check dimensions and scalar metadata without opening unbounded PNG text chunks.
    """
    with path.open("rb") as stream:
        header = stream.read(33)
        if (
            len(header) != 33
            or [int.from_bytes(header[16:20], "big"), int.from_bytes(header[20:24], "big")] != size
        ):
            raise ValueError("Invalid bound native operand dimensions")
        while True:
            chunk = stream.read(8)
            if len(chunk) != 8:
                raise ValueError("Invalid bound native scalar PNG chunk header")
            length, kind = int.from_bytes(chunk[:4], "big"), chunk[4:]
            if kind in (b"iCCP", b"gAMA"):
                raise ValueError("Scalar PNG must not carry ICC/gamma")
            if kind == b"IEND":
                return
            stream.seek(length + 4, os.SEEK_CUR)


def _member_signature(path: Path) -> tuple[int, ...]:
    value = path.lstat()
    if not stat.S_ISREG(value.st_mode):
        raise ProjectError("Output collision: nonregular delivery member preserved")
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns


def _lit_fade_operand_hashes(record: dict[str, Any]) -> dict[str, str]:
    spatial = record.get("spatial_fade")
    if not uses_lit_fade_target(spatial):
        return {}
    assert spatial is not None
    hashes = {
        "spatial_fade_settings.json": digest(_json_bytes(spatial)),
        "spatial_fade_weight16.png": spatial["weight_sha256"],
        "spatial_fade_protection16.png": spatial["protection_sha256"],
        "spatial_fade_alpha16.png": spatial["alpha_sha256"],
    }
    if spatial["schema_version"] == 2:
        hashes["spatial_fade_reduction16.png"] = spatial["reduction_sha256"]
        hashes["spatial_fade_reduction.json"] = spatial["reduction_area_sha256"]
    if "background" in record:
        base = record["background"]
        hashes["background_rgb16.tif"] = base["background_sha256"]
        hashes["background_settings.json"] = base["settings_sha256"]
    if "background_light" in record:
        light = record["background_light"]
        hashes["background_light_rgb16.tif"] = light["light_sha256"]
        hashes["background_light_settings.json"] = light["settings_sha256"]
    return hashes


def _validate_delivery(
    directory: Path,
    request_record: dict[str, Any],
    members: dict[str, dict[str, Any]],
    *,
    companion_binding: dict[str, Any] | None = None,
) -> None:
    from .mist import MIST_MEMBERS

    _check_flat_delivery(directory, {*members, "manifest.json"})
    signatures = {name: _member_signature(directory / name) for name in (*members, "manifest.json")}
    # Bound the file table before reading it.
    if signatures["manifest.json"][2] > len(_json_bytes(request_record)) + len(
        members
    ) * 1024 + 1024 + (
        len(_json_bytes(companion_binding)) + 1024 if companion_binding is not None else 0
    ):
        raise ProjectError("Output collision: oversized delivery manifest preserved")
    try:
        raw = (directory / "manifest.json").read_bytes()
        record = json.loads(raw)
        if not isinstance(record, dict) or _json_bytes(record) != raw:
            raise ValueError("Noncanonical manifest")
        if "editable_companion_request" in request_record:
            expected = request_record["editable_companion_request"]
            if (
                companion_binding is None
                or set(companion_binding) != {"directory_name", "manifest_sha256", "files_sha256"}
                or companion_binding["directory_name"] != expected["directory_name"]
                or record.pop("editable_companion", None) != companion_binding
            ):
                raise ValueError("Editable companion binding mismatch")
        elif "editable_companion" in record or companion_binding is not None:
            raise ValueError("Unexpected editable companion binding")
        files = record.pop("files")
        if (
            _json_bytes(record) != _json_bytes(request_record)
            or not isinstance(files, dict)
            or set(files) != set(members)
        ):
            raise ValueError("Delivery request/member mismatch")
        mist_record = request_record.get("mist")
        mist_hashes = (
            {f"mist_{name}": mist_record[role] for name, role in MIST_MEMBERS.items()}
            if mist_record is not None
            else {}
        )
        if companion_binding is not None and any(
            companion_binding["files_sha256"].get(name) != checksum
            for name, checksum in mist_hashes.items()
        ):
            raise ValueError("Mist operand binding differs from native editable companion")
        cloud_record = request_record.get("cloud")
        cloud_hashes = (
            {name: cloud_record[key] for name, (_, key) in _CLOUD_DELIVERY_ROLES.items()}
            if cloud_record is not None
            else {}
        )
        if companion_binding is not None and any(
            companion_binding["files_sha256"].get(name) != checksum
            for name, checksum in cloud_hashes.items()
        ):
            raise ValueError("Cloud operand binding differs from native editable companion")
        stars_record = request_record.get("stars")
        stars_hashes = (
            {name: stars_record[key] for name, (_, key) in _STARS_DELIVERY_ROLES.items()}
            if stars_record is not None
            else {}
        )
        if companion_binding is not None and any(
            companion_binding["files_sha256"].get(name) != checksum
            for name, checksum in stars_hashes.items()
        ):
            raise ValueError("Stars operand binding differs from native editable companion")
        rim_record = request_record.get("rim_light")
        rim_hashes = (
            {
                **{name: rim_record[key] for name, (_, key) in _RIM_DELIVERY_ROLES.items()},
                "alpha16.png": request_record["current_alpha_sha256"],
            }
            if rim_record is not None
            else {}
        )
        if companion_binding is not None and any(
            companion_binding["files_sha256"].get(name) != checksum
            for name, checksum in rim_hashes.items()
        ):
            raise ValueError("Rim Light operand binding differs from native editable companion")
        lit_fade_hashes = _lit_fade_operand_hashes(request_record)
        if companion_binding is not None and any(
            companion_binding["files_sha256"].get(name) != checksum
            for name, checksum in lit_fade_hashes.items()
        ):
            raise ValueError("Lit backdrop operand binding differs from native editable companion")
        pattern = request_record.get("background_pattern")
        pattern_hashes = (
            {
                name.replace("/", "_"): pattern[role]
                for name, role in zip(
                    PATTERN_FILES, ("weight_sha256", "settings_sha256"), strict=True
                )
            }
            if pattern is not None
            else {}
        )
        if companion_binding is not None and any(
            companion_binding["files_sha256"].get(name) != checksum
            for name, checksum in pattern_hashes.items()
        ):
            raise ValueError("Background pattern binding differs from native editable companion")
        finish_record = request_record.get("result_finish")
        finish_hashes = finish_record["native_operands_sha256"] if finish_record is not None else {}
        if companion_binding is not None and any(
            companion_binding["files_sha256"].get(name) != checksum
            for name, checksum in finish_hashes.items()
        ):
            raise ValueError(
                "Result finishing operand binding differs from native editable companion"
            )
        curve_record = request_record.get("local_tone_curve")
        curve_hashes = (
            {
                "tone_curve_" + name: curve_record[key]
                for name, key in {**TONE_CURVE_RASTERS, "area.json": "area_sha256"}.items()
            }
            if curve_record is not None
            else {}
        )
        texture_record = request_record.get("local_texture")
        texture_hashes = (
            {
                "texture_" + name: texture_record[key]
                for name, key in {**TEXTURE_RASTERS, "area.json": "area_sha256"}.items()
            }
            if texture_record is not None
            else {}
        )
        for name, expected in members.items():
            path = directory / name
            metadata = files[name]
            if (
                not isinstance(metadata, dict)
                or set(metadata) != {"sha256", "bytes", *expected}
                or any(metadata[key] != value for key, value in expected.items())
            ):
                raise ValueError("Invalid delivery member metadata")
            if (
                type(metadata["bytes"]) is not int
                or metadata["bytes"] != signatures[name][2]
                or metadata["sha256"] != _file_digest(path)
            ):
                raise ValueError("Differing existing files")
            if name == "recipe.toml" and metadata["sha256"] != request_record["recipe_sha256"]:
                raise ValueError("Recipe binding mismatch")
            if name == "README.txt":
                notes = path.read_bytes()
                if notes != _delivery_notes(request_record) and not (
                    "result_finish" in request_record
                    and (
                        notes == _delivery_notes(request_record, legacy_finish_notes="formula")
                        or (
                            "stars" in request_record
                            and notes
                            == _delivery_notes(request_record, legacy_finish_notes="stars-replay")
                        )
                    )
                ):
                    raise ValueError("Notes binding mismatch")
            if name in stars_hashes and metadata["sha256"] != stars_hashes[name]:
                raise ValueError("Stars operand binding mismatch")
            if name in rim_hashes and metadata["sha256"] != rim_hashes[name]:
                raise ValueError("Rim Light operand binding mismatch")
            if name in curve_hashes and metadata["sha256"] != curve_hashes[name]:
                raise ValueError("Local tone curve operand binding mismatch")
            if name in texture_hashes and metadata["sha256"] != texture_hashes[name]:
                raise ValueError("Local texture operand binding mismatch")
            if name in mist_hashes and metadata["sha256"] != mist_hashes[name]:
                raise ValueError("Mist operand binding mismatch")
            if name in cloud_hashes and metadata["sha256"] != cloud_hashes[name]:
                raise ValueError("Cloud operand binding mismatch")
            if name in lit_fade_hashes and metadata["sha256"] != lit_fade_hashes[name]:
                raise ValueError("Lit backdrop operand binding mismatch")
            if name in pattern_hashes and metadata["sha256"] != pattern_hashes[name]:
                raise ValueError("Background pattern operand binding mismatch")
            if name in finish_hashes and metadata["sha256"] != finish_hashes[name]:
                raise ValueError("Result finishing operand binding mismatch")
            if name == "mist_settings.json" and (
                mist_record is None or path.read_bytes() != _json_bytes(mist_record["settings"])
            ):
                raise ValueError("Mist settings binding mismatch")
            if name == "texture_settings.json" and (
                texture_record is None or path.read_bytes() != _json_bytes(texture_record)
            ):
                raise ValueError("Local texture settings binding mismatch")
            if name == "tone_curve_settings.json" and (
                curve_record is None
                or _json_bytes(json.loads(path.read_bytes())) != _json_bytes(curve_record)
            ):
                raise ValueError("Local tone curve settings binding mismatch")
            if name.endswith(".tif"):
                with tifffile.TiffFile(path) as image:
                    page = image.pages[0]
                    if (
                        not isinstance(page, tifffile.TiffPage)
                        or len(image.pages) != 1
                        or page.dtype != np.dtype("uint16")
                        or int(page.compression) != 1
                        or page.photometric != 2
                        or page.planarconfig != 1
                        or page.samplesperpixel != 3
                        or page.extrasamples
                        or page.shape
                        != (expected["dimensions_wh"][1], expected["dimensions_wh"][0], 3)
                        or page.tags.get(34675) is None
                        or page.tags[34675].value != srgb_profile()
                    ):
                        raise ValueError("Invalid delivery TIFF header/profile")
                    if (
                        name == "foreground_rgb16.tif"
                        and stars_record is not None
                        and (
                            _tiff_pixel_digest(path, tuple(expected["dimensions_wh"]))
                            != request_record["pre_relief_pixel_sha256"]
                        )
                    ):
                        raise ValueError("Stars pre-relief pixels differ from the saved revision")
                    if (
                        name == "foreground_rgb16.tif"
                        and finish_record is not None
                        and stars_record is None
                        and rim_record is None
                        and _tiff_pixel_digest(path, tuple(expected["dimensions_wh"]))
                        != finish_record["foreground_pixel_sha256"]
                    ):
                        raise ValueError(
                            "Pre-finish foreground pixels differ from the saved revision"
                        )
                    if name == "pre_rim_foreground_rgb16.tif" and (
                        _tiff_pixel_digest(path, tuple(expected["dimensions_wh"]))
                        != request_record["pre_rim_pixel_sha256"]
                    ):
                        raise ValueError("Rim Light pre-Rim pixels differ from the saved revision")
                    if (
                        name == "foreground_rgb16.tif"
                        and rim_record is not None
                        and stars_record is None
                        and _tiff_pixel_digest(path, tuple(expected["dimensions_wh"]))
                        != request_record["selected_foreground_pixel_sha256"]
                    ):
                        raise ValueError(
                            "Rim Light selected foreground differs from the saved revision"
                        )
                    if name == "untextured_foreground_rgb16.tif" and (
                        _tiff_pixel_digest(path, tuple(expected["dimensions_wh"]))
                        != request_record["untextured_pixel_sha256"]
                    ):
                        raise ValueError(
                            "Local texture input pixels differ from the saved revision"
                        )
            elif name.endswith(".png"):
                with path.open("rb") as stream:
                    header = stream.read(26)
                # Pillow exposes multichannel PNG16 as RGB/RGBA too; inspect IHDR precision.
                if (
                    len(header) != 26
                    or header[:8] != b"\x89PNG\r\n\x1a\n"
                    or header[12:16] != b"IHDR"
                    or header[24] != expected["precision_bits"]
                    or header[25] != {"RGB": 2, "RGBA": 6, "I;16": 0, "L": 0}[expected["mode"]]
                ):
                    raise ValueError("Invalid delivery PNG file precision/channel header")
                if (
                    name in rim_hashes
                    or name in finish_hashes
                    or stars_record is not None
                    and name
                    in {
                        "alpha16.png",
                        "stars_hard_protection.png",
                        "cloud_hard_protection.png",
                    }
                ):
                    _validate_bound_native_png(path, expected["dimensions_wh"])
                    continue
                with Image.open(path, formats=["PNG"]) as image:
                    if list(image.size) != expected["dimensions_wh"] or (
                        image.mode != expected["mode"]
                        if expected["mode"] != "I;16"
                        else image.mode not in {"I;16", "I;16L", "I;16B"}
                    ):
                        raise ValueError("Invalid delivery PNG precision/dimensions")
                    if name in {"cloud_hard_protection.png", "stars_hard_protection.png"} and any(
                        image.histogram()[1:255]
                    ):
                        raise ValueError("Hard protection must be categorical")
                    if expected["icc_profile_sha256"] is None:
                        if "icc_profile" in image.info or "gamma" in image.info:
                            raise ValueError("Scalar PNG must not carry ICC/gamma")
                    elif image.info.get("icc_profile") != srgb_profile():
                        raise ValueError("Invalid delivery PNG profile")
        if any(
            _member_signature(directory / name) != signature
            for name, signature in signatures.items()
        ):
            raise ValueError("Delivery changed during validation")
        _check_flat_delivery(directory, {*members, "manifest.json"})
    except (OSError, ValueError, TypeError, KeyError, tifffile.TiffFileError) as error:
        raise ProjectError(
            f"Output collision: differing existing files or invalid delivery preserved: {error}"
        ) from error


def _recheck_export_inputs(
    project: Path,
    captured: dict[str, bytes],
    state: dict[str, Any],
    revision: str,
    manifest: dict[str, Any],
) -> None:
    if any(saved_asset(project, name).read_bytes() != value for name, value in captured.items()):
        raise ProjectError("Stale export state or saved inputs")
    final_state = read_project(project)
    _, _, final_manifest = validated_layer_inputs(project, revision, state["developed_id"])
    if (
        final_state != state
        or final_manifest != manifest
        or any(saved_asset(project, name).read_bytes() != value for name, value in captured.items())
    ):
        raise ProjectError("Stale export state or saved inputs")


def _write_rgb_pair(
    stage: Path, stem: str, pixels: np.ndarray, *, backdrop_only: np.ndarray | None = None
) -> tuple[str, str]:
    checksum = _pixel_digest(pixels)
    write_developed(stage / (stem + "_rgb16.tif"), pixels)
    view = _write_framed_rgb8(
        stage / (stem + "_RGB8_VIEW.png"), pixels, backdrop_only=backdrop_only
    )
    return checksum, view


def _verify_rgb_pair(
    stage: Path, stem: str, size: tuple[int, int], checksums: tuple[str, str]
) -> None:
    restored = read_rgb16(stage / (stem + "_rgb16.tif"))
    if restored.shape != (size[1], size[0], 3) or _pixel_digest(restored) != checksums[0]:
        raise ProjectError("RGB16 export round trip failed")
    del restored
    _verify_framed_png(stage / (stem + "_RGB8_VIEW.png"), "RGB", size, checksums[1])


def export_project(
    project: Path,
    *,
    revision: str | None = None,
    draft: bool = False,
    framing: dict[str, int] | None = None,
    framed_transparent: bool = False,
    series: dict[str, object] | None = None,
    expected_developed_id: str | None = None,
    expected_revision_manifest_sha256: str | None = None,
    variants: tuple[str, ...] = (),
    storage_config: StorageConfig | None = None,
    presentation_name: str | None = None,
    accept_presentation: bool = False,
) -> dict[str, Any]:
    from .library import validate_library_project
    from .members import member_location, member_name

    if type(accept_presentation) is not bool or (accept_presentation and draft):
        raise ValueError("Presentation acceptance requires a final export")
    if presentation_name is not None:
        presentation_name = member_name(presentation_name)
    if type(draft) is not bool or type(framed_transparent) is not bool:
        raise ValueError("Export draft and transparent flags must be booleans")
    if (
        not isinstance(variants, (tuple, list))
        or any(
            type(value) is not str or value not in {"black", "transparent", "editable"}
            for value in variants
        )
        or len(set(variants)) != len(variants)
    ):
        raise ValueError("Export variants must be distinct black, transparent or editable tokens")
    if framing is not None and series is not None:
        raise ValueError("Series settings and pixel margins are mutually exclusive")
    if framed_transparent and framing is None and series is None:
        raise ValueError("Transparent framing requires explicit margins or series settings")
    if (expected_developed_id is None) != (expected_revision_manifest_sha256 is None):
        raise ValueError("Export requires paired expected source and revision identities")
    for value in (expected_developed_id, expected_revision_manifest_sha256):
        if value is not None and (
            not isinstance(value, str)
            or len(value) != 64
            or any(c not in "0123456789abcdef" for c in value)
        ):
            raise ValueError("Expected export identities must be SHA-256 hex strings")
    selected = set(variants) | ({"transparent"} if framed_transparent else set())
    normalized = tuple(name for name in ("black", "transparent", "editable") if name in selected)
    project = _root(project)
    bundle = validate_library_project(project, storage_config)
    location = member_location(project, storage_config) if bundle is not None else None
    if (accept_presentation or presentation_name is not None) and (
        location is None or location[1] != "projects"
    ):
        raise ProjectError("Named or accepted presentations require a registered project member")
    with project_lock(project):
        result = _export_delivery(
            project,
            revision,
            draft,
            framing,
            series,
            normalized,
            expected_developed_id,
            expected_revision_manifest_sha256,
            presentation_name,
            accept_presentation,
        )
        if (
            location is not None
            and location[1] == "projects"
            and not draft
            and (result["mode"] == "native" or accept_presentation)
        ):
            from .presentations import register_delivery_preview

            assert storage_config is not None
            result["final_preview"] = register_delivery_preview(
                project, storage_config, Path(result["directory"]), presentation_name
            )
        return result


def _delivery_version(manifest: dict[str, Any]) -> str:
    if any(name in manifest for name in _FINISH_KINDS):
        return RESULT_FINISH_EXPORT_VERSION
    return _upstream_delivery_version(manifest)


def _upstream_delivery_version(manifest: dict[str, Any]) -> str:
    stars = manifest.get("stars")
    if stars is not None and stars["schema_version"] == 3:
        return STARS_APPEARANCE_EXPORT_VERSION
    if stars is not None and stars["schema_version"] == 2:
        return AUTHORED_STARS_EXPORT_VERSION
    if (
        stars is not None
        and validate_stars_algorithm(stars["algorithm"]) == SUBJECT_STARS_ALGORITHM
    ):
        return SUBJECT_STARS_EXPORT_VERSION
    if "rim_light" in manifest:
        return RIM_EXPORT_VERSION
    from .mist import VAPOR_ALGORITHM, WISPY_VAPOR_ALGORITHM

    if stars is not None:
        return STARS_EXPORT_VERSION
    if "cloud" in manifest:
        return CLOUD_EXPORT_VERSION
    algorithm = manifest.get("mist", {}).get("algorithm")
    if algorithm == WISPY_VAPOR_ALGORITHM:
        return WISPY_VAPOR_EXPORT_VERSION
    if algorithm == VAPOR_ALGORITHM:
        return VAPOR_EXPORT_VERSION
    if uses_lit_fade_target(manifest.get("spatial_fade")):
        return LIT_FADE_EXPORT_VERSION
    return MIST_EXPORT_VERSION if "mist" in manifest else EXPORT_VERSION


def _delivery_request_record(
    state: dict[str, Any],
    source: dict[str, Any],
    manifest: dict[str, Any],
    captured: dict[str, bytes],
    recipe: bytes,
    *,
    draft: bool,
    variants: tuple[str, ...],
    native_dimensions_wh: tuple[int, int],
    sampling: SeriesSamplingPlan | None = None,
    margins_settings: Margins | None = None,
    settings: dict[str, Any] | None = None,
    companion_request: dict[str, Any] | None = None,
    untextured_digest: str | None = None,
    selected_digest: str | None = None,
    pre_rim_digest: str | None = None,
    presentation_name: str | None = None,
    accept_presentation: bool = False,
    finish_binding: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build lookup identity entirely from validated request facts, never delivery bytes."""
    from .framing import framed_geometry

    revision = manifest["revision"]
    manifest_name = f"revisions/{revision}/manifest.json"
    size = native_dimensions_wh
    width, height = size
    rectangle = (0, 0, *size)
    mode = "native"
    settings = {} if settings is None else settings
    if sampling is not None:
        mode = (
            "saved-placement" if sampling.layout.fit_reason == "saved-placement" else "match-series"
        )
        width, height = sampling.layout.output_dimensions_wh
    elif margins_settings is not None:
        mode = "add-margins"
        width, height, rectangle = framed_geometry(size, margins_settings)
        settings = margins_settings.to_dict()
    record: dict[str, Any] = {
        "schema_version": 2,
        "kind": {
            "native": "native-result",
            "add-margins": "framed-presentation",
            "match-series": "series-framed-presentation",
            "saved-placement": "placed-result",
        }[mode],
        "mode": mode,
        "export_version": EXPORT_VERSION,
        "revision": revision,
        "developed_id": state["developed_id"],
        "revision_manifest_sha256": digest(captured[manifest_name]),
        "source_record_sha256": digest(captured["source.json"]),
        "recipe_sha256": digest(recipe),
        "draft": draft,
        "requested_variants": list(variants),
        "label": (
            "DRAFT - explicit resized series presentation"
            if draft
            else "Resized series presentation of accepted revision; composition has not been separately accepted"
        )
        if sampling is not None
        else (
            (
                "DRAFT - explicit framed presentation"
                if draft
                else "Framed presentation of accepted revision; framing has not been separately accepted"
            )
            if margins_settings is not None
            else (
                "DRAFT - unaccepted explicit export" if draft else "Human-accepted saved revision"
            )
        ),
        "source_dimensions_wh": list(size),
        "output_dimensions_wh": [width, height],
        "algorithm": "series-lanczos-premultiplied-v1"
        if sampling is not None
        else (
            "saved-backdrop-edge-padding-v1"
            if margins_settings is not None
            else "saved-native-result-v1"
        ),
        "encoding": _export_execution_identity(),
        "compositing": manifest["compositing"],
        "native_assets": {
            f"assets/developed/{state['developed_id']}.tif": source["developed_file_sha256"],
            **{reference["path"]: reference["sha256"] for reference in manifest["assets"].values()},
        },
        "effects": {
            name: {
                "enabled": manifest.get(name, {}).get("enabled", False),
                "record_sha256": digest(_json_bytes(manifest[name])) if name in manifest else None,
            }
            for name in (
                "color_cleanup",
                "shading",
                "local_sharpening",
                "local_exposure",
                "shadow_fade",
                "spatial_fade",
            )
        },
        "views": "RGB8/RGBA8 reduced color/alpha precision; straight RGB is not alpha-multiplied; selected saved foreground already includes Local sharpening, local exposure and Shadow fade; apply none again; baked shading at effective p (saved p when enabled, 0 when disabled or absent); editable W16 plus p retained separately only when requested",
        **{
            name: (
                _delivery_effect_record(manifest[name]) if name != "background" else manifest[name]
            )
            for name in (
                "color_cleanup",
                "shading",
                "local_sharpening",
                "local_exposure",
                "shadow_fade",
                "background",
            )
            if name in manifest
        },
    }
    lit_fade_target = uses_lit_fade_target(manifest.get("spatial_fade"))
    if "spatial_fade" in manifest and (mode == "native" or lit_fade_target):
        record["spatial_fade"] = manifest["spatial_fade"]
    if "background_light" in manifest:
        record["background_light"] = manifest["background_light"]
        if sampling is not None:
            record["background_light_transform"] = {
                "scale": sampling.layout.scale,
                "translation_xy": list(sampling.layout.translation_xy),
                "native_dimensions_wh": list(native_dimensions_wh),
                "output_dimensions_wh": list(sampling.layout.output_dimensions_wh),
                "sample_coordinates": "native=(output_integer+0.5-translation)/scale-0.5",
            }
    if "background_pattern" in manifest:
        record["background_pattern"] = manifest["background_pattern"]
    if sampling is not None:
        record.update(
            {
                "settings": settings,
                "layout": sampling.layout.to_dict(),
                "sampling": sampling.to_dict(),
                "backend": {
                    "name": "Pillow",
                    "version": record["encoding"]["packages"]["Pillow"],
                    "mode": "F",
                    "filter": "Lanczos",
                    "source_box": "float32",
                    "reducing_gap": None,
                    "quantization": "NumPy ties-to-even",
                },
            }
        )
    else:
        record["source_rect_xyxy"] = list(rectangle)
        if margins_settings is not None:
            record["margins"] = settings
    if mode != "native":
        for name in (
            "color_cleanup",
            "shading",
            "local_sharpening",
            "local_exposure",
            "shadow_fade",
        ):
            record.pop(name, None)
        if "background" in manifest:
            record["background"] = {
                "record_sha256": digest(_json_bytes(manifest["background"])),
                "background_sha256": manifest["background"]["background_sha256"],
                **(
                    {"settings_sha256": manifest["background"]["settings_sha256"]}
                    if lit_fade_target
                    else {}
                ),
                **(
                    {
                        "algorithm": manifest["background"]["algorithm"],
                        "settings": manifest["background"]["settings"],
                        "placement": "recipe-regenerated-at-final-output-size",
                    }
                    if sampling is not None
                    else {}
                ),
            }
    if mode == "native":
        record["result_compositing"] = (
            "round(blend_linear_srgb(F,B,q)*A+B*(1-A)); q from delivered combined W16, explicit protection and independent highlight preservation; exact q=0/q=1 endpoints"
            if manifest.get("spatial_fade", {}).get("enabled")
            else "encoded-sRGB float64 round ties-to-even(F*A*H+B*(1-A)); H=1-p*W16/65535, A=alpha16/65535; p is saved opacity only when shading is enabled, otherwise zero; B is saved background RGB16 or zero"
        ) + "; F already includes Local sharpening, local exposure and Shadow fade"
        has_light = "background_light" in manifest
        has_pattern = "background_pattern" in manifest
        if has_light or has_pattern:
            target = "B1" if lit_fade_target else "B0"
            backdrop = "B2" if has_pattern else "B1"
            light = (
                "enabled B1=RGB16(encode_srgb(clamp(decode_srgb(B0)+decode_srgb(L16),0,1))), OFF B1=B0"
                if has_light
                else "B1=B0 when Background light is absent"
            )
            record["result_compositing"] = (
                (
                    f"round(blend_linear_srgb(F,{target},q)*A+{backdrop}*(1-A)); spatial q retains all saved protection/highlight/reduction operands"
                    if manifest.get("spatial_fade", {}).get("enabled")
                    else f"encoded-sRGB float64 round ties-to-even(F*A*H+{backdrop}*(1-A)); H=1-p*W16/65535; p is saved opacity only when shading is enabled, otherwise zero"
                )
                + f"; B0 is saved unlit background or zero; {light}; A=alpha16/65535; F already includes Local sharpening, local exposure and Shadow fade"
            )
            if has_pattern:
                record["result_compositing"] += (
                    ". B2 is the RGB16 backdrop after applying the saved Background pattern. "
                    "B2 equals B1 when the pattern is OFF or the mix amount is zero."
                )
        elif lit_fade_target:
            record["result_compositing"] += (
                ". Lit backdrop equals the base backdrop when Background light is absent."
            )
        if manifest.get("spatial_fade", {}).get("schema_version") == 2:
            record["result_compositing"] += (
                "; when spatial fade is enabled, multiply q once by (1-reduction16/65535) after protection/highlights"
            )
    if companion_request is not None:
        record["editable_companion_request"] = companion_request
    if "local_tone_curve" in manifest:
        curve = manifest["local_tone_curve"]
        record["effects"]["local_tone_curve"] = {
            "enabled": curve["enabled"],
            "record_sha256": digest(_json_bytes(curve)),
        }
        if mode == "native" and "editable" in variants:
            record["local_tone_curve"] = _delivery_effect_record(curve)
        for field in ("views", "result_compositing"):
            if field in record:
                record[field] = record[field].replace(
                    "local exposure and Shadow fade",
                    "local exposure, Local tone curve and Shadow fade",
                )
    if "local_texture" in manifest:
        texture = manifest["local_texture"]
        record["encoding"]["packages"]["scipy"] = importlib.metadata.version("scipy")
        record["effects"]["local_texture"] = {
            "enabled": texture["enabled"],
            "record_sha256": digest(_json_bytes(texture)),
        }
        if mode == "native" and "editable" in variants:
            if untextured_digest is None:
                raise ProjectError("Missing verified Local texture export input")
            record["local_texture"] = _delivery_effect_record(texture)
            record["untextured_pixel_sha256"] = untextured_digest
        for field in ("views", "result_compositing"):
            if field in record:
                record[field] = record[field].replace(
                    " and Shadow fade", ", Local texture and Shadow fade"
                )
    if "mist" in manifest:
        mist = manifest["mist"]
        record["mist"] = mist
        record["effects"]["mist"] = {
            "enabled": mist["settings"]["enabled"],
            "record_sha256": digest(_json_bytes(mist)),
        }
        if mode == "native":
            record["result_compositing"] += (
                ". Apply the saved linear-sRGB Mist layer to this pre-Mist Result."
            )
    cloud = manifest.get("cloud")
    if cloud is not None:
        record["cloud"] = cloud
        record["effects"]["cloud"] = {
            "enabled": cloud["settings"]["enabled"],
            "record_sha256": digest(_json_bytes(cloud)),
        }
        if mode == "native":
            record["result_compositing"] += (
                " Apply the saved linear-sRGB Cloud to the composed Result before any Mist or Vapor."
            )
    record["export_version"] = record["encoding"]["version"] = _delivery_version(manifest)
    if "rim_light" in manifest:
        if pre_rim_digest is None or selected_digest is None:
            raise ProjectError("Missing verified pre-Rim foreground selection")
        rim = manifest["rim_light"]
        record["rim_light"] = rim
        record["effects"]["rim_light"] = {
            "enabled": rim_enabled(rim),
            "record_sha256": digest(_json_bytes(rim)),
        }
        record["pre_rim_pixel_sha256"] = pre_rim_digest
        record["selected_foreground_pixel_sha256"] = selected_digest
        record["current_alpha_sha256"] = revision_hashes(manifest)["base_alpha16.png"]
        record["encoding"]["rim_light"] = rim["algorithm"]
        record["encoding"]["packages"]["scipy"] = importlib.metadata.version("scipy")
        for field in ("views", "result_compositing"):
            if field in record:
                record[field] = record[field].replace(
                    " and Shadow fade", ", Rim Light and Shadow fade"
                )
    if "stars" in manifest:
        if selected_digest is None:
            raise ProjectError("Missing verified Stars foreground selection")
        stars = manifest["stars"]
        record["stars"] = stars
        record["effects"]["stars"] = {
            "enabled": stars["settings"]["enabled"],
            "record_sha256": digest(_json_bytes(stars)),
        }
        record["pre_relief_pixel_sha256"] = selected_digest
        subject_aware = stars["algorithm"] == SUBJECT_STARS_ALGORITHM
        particle_stage = "stars-subject-aware-base-near-far" if subject_aware else _STARS_CHAIN[-1]
        record["stars_compositing_chain"] = [*_STARS_CHAIN[:-1], particle_stage]
        authored = stars["schema_version"] >= 2
        if stars["algorithm"] == VARIED_STARS_ALGORITHM:
            record["stars_compositing_chain"][-1] = "stars-varied-base-near-far"
        if authored:
            record["stars_compositing_chain"].append(AUTHORED_STARS_PROFILE)
            record["encoding"]["authored_stars"] = AUTHORED_STARS_PROFILE
        if stars["schema_version"] == 3:
            record["stars_compositing_chain"].append(STARS_APPEARANCE_PROFILE)
            record["encoding"]["stars_appearance"] = STARS_APPEARANCE_PROFILE
        record["encoding"]["packages"]["scipy"] = importlib.metadata.version("scipy")
        if mode == "native":
            record["result_compositing"] += (
                " Freeze spatial q from selected pre-relief F, then substitute Stars-relieved "
                "subject RGB for F in composition."
            )
            record["result_compositing"] += (
                " Apply automatic and authored Stars after Cloud and Mist."
                if authored
                else " Apply subject-aware Stars after Cloud and Mist."
                if subject_aware
                else " Apply base/near/far Stars after Cloud and Mist."
            )
    if mode == "saved-placement":
        record["label"] = "Draft placed Result" if draft else "Placed Result of accepted revision"
        record["algorithm"] = "source-aligned-series-v1"
    dither = (
        uses_backdrop_dither(manifest.get("background", {}).get("settings"))
        or pattern_visible(manifest.get("background_pattern", {}).get("settings"))
        or cloud_visible(cloud["settings"] if cloud is not None else None)
    )
    if mode == "saved-placement":
        dither = settings["rgb8_encoding"] == "backdrop-coordinate-dither-v1"
    if dither:
        record["encoding"]["png"] += BACKDROP_DITHER_PNG_SUFFIX
    if presentation_name is not None:
        record["presentation_name"] = presentation_name
    if accept_presentation:
        record["presentation_accepted"] = True
        record["label"] = "Human-accepted revision and presentation"
    if finish_binding is not None:
        record["result_finish"] = {
            **finish_binding,
            "sampling": _finish_sampling_record(size, mode, rectangle, sampling),
        }
        for name, effect in finish_binding["effects"].items():
            record["effects"][name] = {
                "enabled": effect["settings"]["enabled"],
                "record_sha256": digest(_json_bytes(effect)),
            }
        if mode == "native":
            record["result_compositing"] += (
                ". Apply Surface texture then Film grain to the complete RGB16 Result; both tonal weights use the same pre-finish Result."
            )
        record["views"] += (
            "; Black and transparent variants are delivered without Surface texture and Film grain"
        )
        record["encoding"]["packages"]["scipy"] = importlib.metadata.version("scipy")
    record["identity_sha256"] = digest(_json_bytes(record))
    return record


def _delivery_selection(
    project: Path,
    manifest: dict[str, Any],
    base: np.ndarray,
    alpha: np.ndarray,
    variants: tuple[str, ...],
) -> tuple[np.ndarray | None, str | None, str | None]:
    from .effects import selected_foreground

    revision = manifest["revision"]
    untextured = (
        _pixel_digest(
            selected_foreground(
                project,
                revision,
                base,
                alpha,
                manifest,
                texture_off=True,
                rim_off=True,
                shadow_fade_off=True,
            )
        )
        if "local_texture" in manifest and "editable" in variants
        else None
    )
    pre_rim = (
        _pixel_digest(
            selected_foreground(
                project, revision, base, alpha, manifest, rim_off=True, shadow_fade_off=True
            )
        )
        if "rim_light" in manifest
        else None
    )
    foreground = (
        selected_foreground(project, revision, base, alpha, manifest)
        if "stars" in manifest
        or "rim_light" in manifest
        or any(name in manifest for name in _FINISH_KINDS)
        else None
    )
    return foreground, untextured, pre_rim


def _delivery_requests(
    project: Path,
    state: dict[str, Any],
    source: dict[str, Any],
    manifest: dict[str, Any],
    captured: dict[str, bytes],
    recipe: bytes,
    *,
    draft: bool,
    variants: tuple[str, ...],
    size: tuple[int, int],
    sampling: SeriesSamplingPlan | None,
    margins: Margins | None,
    settings: dict[str, Any],
    selected_digest: str | None,
    pre_rim: str | None,
    untextured_digest: str | None,
    presentation_name: str | None = None,
    accept_presentation: bool = False,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    native = None
    companion = None
    finish = _finish_delivery_binding(project, manifest, selected_digest=selected_digest)
    if (sampling is not None or margins is not None) and "editable" in variants:
        native = _delivery_request_record(
            state,
            source,
            manifest,
            captured,
            recipe,
            draft=draft,
            variants=("editable",),
            native_dimensions_wh=size,
            untextured_digest=untextured_digest,
            selected_digest=selected_digest,
            pre_rim_digest=pre_rim,
            finish_binding=finish,
        )
        companion = {
            "directory_name": _delivery_destination(project, native).name,
            "identity_sha256": native["identity_sha256"],
        }
    primary = _delivery_request_record(
        state,
        source,
        manifest,
        captured,
        recipe,
        draft=draft,
        variants=variants,
        native_dimensions_wh=size,
        sampling=sampling,
        margins_settings=margins,
        settings=settings,
        companion_request=companion,
        presentation_name=presentation_name,
        accept_presentation=accept_presentation,
        untextured_digest=untextured_digest,
        selected_digest=selected_digest,
        pre_rim_digest=pre_rim,
        finish_binding=finish,
    )
    return primary, native


def _delivery_destination(project: Path, record: dict[str, Any]) -> Path:
    label = record["revision"] + ("-DRAFT" if record["draft"] else "")
    suffix = {
        "native": "native",
        "add-margins": "framed",
        "match-series": "series-framed",
        "saved-placement": "placed",
    }[record["mode"]]
    return saved_asset(project, f"exports/{label}-{suffix}-{record['identity_sha256']}")


def _preflight_delivery_stars(
    settings: StarsSettings,
    size: tuple[int, int],
    sampling: SeriesSamplingPlan | None,
    *,
    algorithm: str = STARS_ALGORITHM,
    retained_bytes: int,
    needs_native_companion: bool,
    margins: Margins | None = None,
) -> None:
    """Admit missing renders together, with a separate peak-memory bound per phase."""
    if not stars_active(settings):
        return
    projected_visits = 0
    native_visits = 0
    if needs_native_companion or margins is not None:
        native_visits = preflight_native_stars(
            settings,
            size,
            StarViewport(size, (0, 0), (1, 1)),
            algorithm=algorithm,
            retained_bytes=retained_bytes,
            additional_native_bytes=size[0] * size[1],
        )
    if sampling is not None:
        from .series_framing import preflight_series_stars

        projected_visits = preflight_series_stars(
            sampling, size, settings, algorithm=algorithm, retained_bytes=retained_bytes
        ).estimate.total_visits
    elif margins is not None:
        from .framing import preflight_framed_stars

        projected_visits = native_visits + preflight_framed_stars(
            size, margins, settings, algorithm=algorithm
        )
    elif needs_native_companion:
        projected_visits = native_visits
    if projected_visits + (native_visits if needs_native_companion else 0) > STARS_MAX_VISITS:
        raise ProjectError("Combined Stars delivery exceeds 100 million work visits")


def _export_delivery(
    project: Path,
    revision: str | None,
    draft: bool,
    framing: dict[str, int] | None,
    series: dict[str, object] | None,
    variants: tuple[str, ...],
    expected_developed_id: str | None,
    expected_revision_manifest_sha256: str | None,
    presentation_name: str | None = None,
    accept_presentation: bool = False,
) -> dict[str, Any]:
    from .effects import selected_foreground, stale_effect_names
    from .framing import framed_geometry, validate_margins
    from .mist import ROWS_PER_CHUNK, mist_resource_bytes

    captured = {
        name: saved_asset(project, name).read_bytes() for name in ("state.json", "source.json")
    }
    state = read_project(project)
    if _json_bytes(json.loads(captured["state.json"])) != _json_bytes(state):
        raise ProjectError("Stale export state")
    if expected_developed_id is not None and state["developed_id"] != expected_developed_id:
        raise ProjectError("Stale export source identity; reload the selected photo")
    if revision is None:
        if draft:
            raise ProjectError("Draft export requires explicit revision")
        revision = state["accepted_revision"]
    if revision is None:
        raise ProjectError("No accepted result to export")
    if revision != state["accepted_revision"] and not draft:
        raise ProjectError("Unaccepted revision requires explicit --draft")
    manifest_name = f"revisions/{revision}/manifest.json"
    captured[manifest_name] = saved_asset(project, manifest_name).read_bytes()
    if (
        expected_revision_manifest_sha256 is not None
        and digest(captured[manifest_name]) != expected_revision_manifest_sha256
    ):
        raise ProjectError("Stale export revision manifest; reload the selected result")
    source = json.loads(captured["source.json"])
    captured_manifest = json.loads(captured[manifest_name])
    native_size = (source["metadata"]["width"], source["metadata"]["height"])

    def estimate_finish(
        output_size: tuple[int, int], *, projected: bool = False, editable_replay: bool = False
    ) -> int:
        from .result_finish_store import preflight_result_finish

        retained_bytes = (
            _finish_replay_retained_bytes(native_size, output_size)
            if editable_replay
            else 20 * native_size[0] * native_size[1] + 6 * output_size[0] * output_size[1]
        )
        return preflight_result_finish(
            project,
            saved_asset(project, f"revisions/{revision}"),
            captured_manifest,
            native_size,
            output_size,
            projected=projected,
            retained_bytes=retained_bytes,
        )

    finish_bytes = 0
    if any(name in captured_manifest for name in _FINISH_KINDS):
        output_size = native_size
        if series is not None:
            from .series_framing import validate_series_settings

            requested_series = validate_series_settings(series)
            output_size = (requested_series.output_width_px, requested_series.output_height_px)
        elif framing is not None:
            framed_width, framed_height, _ = framed_geometry(
                native_size, validate_margins(framing, native_size)
            )
            output_size = (framed_width, framed_height)
        elif accept_presentation and source.get("schema_version") == 4:
            from .presentations import read_member_placement

            saved_placement = read_member_placement(project)
            if saved_placement is not None:
                output_size = saved_placement.output_dimensions_wh
        # Admit known allocations before decoding. Charge projection once the layout is known.
        finish_bytes = estimate_finish(output_size)
    base, alpha, manifest = validated_layer_inputs(project, revision, state["developed_id"])
    if _json_bytes(captured_manifest) != _json_bytes(manifest):
        raise ProjectError("Stale export revision manifest")
    stale = stale_effect_names(manifest)
    if stale:
        raise ProjectError(
            f"Stale enabled appearance for {', '.join(stale)}. "
            "Rebuild or explicitly disable these effects before export."
        )
    size = (base.shape[1], base.shape[0])
    sampling = None
    margins_settings = None
    settings: dict[str, Any] = {}
    rectangle = (0, 0, *size)
    mode = "native"
    width, height = size
    if series is not None:
        from .series_framing import (
            compute_series_layout,
            series_sampling_plan,
            validate_series_settings,
        )

        series_settings = validate_series_settings(series)
        sampling = series_sampling_plan(compute_series_layout(alpha, series_settings))
        width, height = sampling.layout.output_dimensions_wh
        settings = series_settings.to_dict()
        mode = "match-series"
    elif framing is not None:
        margins_settings = validate_margins(framing, size)
        width, height, rectangle = framed_geometry(size, margins_settings)
        settings = margins_settings.to_dict()
        mode = "add-margins"
    elif accept_presentation and source.get("schema_version") == 4:
        from .presentations import read_member_placement
        from .series_framing import series_sampling_plan

        placement = read_member_placement(project)
        if placement is not None:
            captured["member-placement.json"] = saved_asset(
                project, "member-placement.json"
            ).read_bytes()
            sampling = series_sampling_plan(placement.layout(alpha))
            width, height = placement.output_dimensions_wh
            settings, mode = placement.record(), "saved-placement"
    if finish_bytes and sampling is not None and not sampling.identity:
        finish_bytes = estimate_finish((width, height), projected=True)
    recipe = saved_asset(project, f"revisions/{revision}/recipe.toml").read_bytes()
    foreground, untextured_digest, pre_rim_digest = _delivery_selection(
        project, manifest, base, alpha, variants
    )
    if foreground is not None:
        # After deriving the authoritative selection, reuse its RGB storage
        # as the retained native layer for the remaining validation/writer.
        base = foreground
    record, native_record = _delivery_requests(
        project,
        state,
        source,
        manifest,
        captured,
        recipe,
        draft=draft,
        variants=variants,
        size=size,
        sampling=sampling,
        margins=margins_settings,
        settings=settings,
        selected_digest=_pixel_digest(foreground) if foreground is not None else None,
        pre_rim=pre_rim_digest,
        untextured_digest=untextured_digest,
        presentation_name=presentation_name,
        accept_presentation=accept_presentation,
    )
    native_directory = (
        _delivery_destination(project, native_record) if native_record is not None else None
    )
    destination = _delivery_destination(project, record)
    members = _delivery_members(record, manifest, project=project)
    _recheck_export_inputs(project, captured, state, revision, manifest)
    present = destination.exists() or destination.is_symlink()
    binding = None
    if native_directory is not None and native_record is not None:
        child_present = native_directory.exists() or native_directory.is_symlink()
        if present and not child_present:
            raise ProjectError(
                f"Incomplete delivery pair: native editable companion is missing at {native_directory}; "
                f"existing primary preserved at {destination}. Restore the intact native folder before retrying."
            )
        if child_present:
            binding = _editable_companion_binding(native_directory, native_record, manifest)
    response: dict[str, Any] = {
        "revision": revision,
        "draft": draft,
        "directory": str(destination),
        "manifest_file": str(destination / "manifest.json"),
        "mode": mode,
        "variants": list(variants),
        "output_dimensions_wh": [width, height],
    }
    if sampling is not None:
        response.update({"settings": settings, "layout": sampling.layout.to_dict()})
    elif margins_settings is not None:
        response.update({"framing": settings, "source_rect_xyxy": list(rectangle)})

    def recheck_pair() -> None:
        _recheck_export_inputs(project, captured, state, revision, manifest)
        if native_directory is not None and native_record is not None:
            actual = _editable_companion_binding(native_directory, native_record, manifest)
            if actual != binding:
                raise ProjectError("Output collision: native editable companion binding changed")

    if present:
        _validate_delivery(destination, record, members, companion_binding=binding)
        recheck_pair()
        try:
            if native_directory is not None:
                _sync_directory(native_directory.parent)
            _sync_directory(destination.parent)
        except OSError as error:
            raise ProjectError(
                f"Delivery is visible at {destination}, but publication durability is unconfirmed; preserve it and retry identical export: {error}"
            ) from error
        _validate_delivery(destination, record, members, companion_binding=binding)
        recheck_pair()
        if binding is not None and native_directory is not None:
            response["editable_companion"] = {
                "directory": str(native_directory),
                "manifest_file": str(native_directory / "manifest.json"),
                "manifest_sha256": binding["manifest_sha256"],
            }
        return {**response, "reused": True}
    if finish_bytes and "editable" in variants:
        estimate_finish(
            (width, height),
            projected=sampling is not None and not sampling.identity,
            editable_replay=True,
        )
        if native_record is not None and binding is None:
            estimate_finish(size, editable_replay=True)
    if "stars" in manifest:
        _preflight_delivery_stars(
            manifest["stars"]["settings"],
            size,
            sampling,
            algorithm=manifest["stars"]["algorithm"],
            retained_bytes=base.nbytes + alpha.nbytes,
            needs_native_companion=native_record is not None and binding is None,
            margins=margins_settings,
        )
    # Conservative bound covers retained native operands, both pending deliveries and scratch.
    pending = base.nbytes * (22 if "background" in manifest else 18)
    reduction_bytes = alpha.nbytes * sum(
        manifest.get(target, {}).get("schema_version") == version
        for target, version in (("spatial_fade", 2), ("shadow_fade", 3))
    )
    pending += reduction_bytes
    if "background_light" in manifest:
        pending += base.nbytes * 4 + min(64, base.shape[0]) * base.shape[1] * 198
    pattern_record = manifest.get("background_pattern")
    if pattern_record is not None:
        pending += pattern_resource_bytes(*size)
        if sampling is not None:
            pending += 6 * width * height + min(64, height) * width * 192
    if "mist" in manifest:
        pending += mist_resource_bytes(*size)
        if mode != "native":
            pending += min(ROWS_PER_CHUNK, height) * width * 288 + 32 * (width + height)
        if "editable" in variants and (mode == "native" or binding is None):
            pending += 2 * alpha.nbytes + 2 * 1024**2
    if "cloud" in manifest:
        pending += cloud_resource_bytes(*size, rebuild_coverage=mode != "native")
        if mode != "native":
            pending += cloud_projection_bytes(width, height)
        if "editable" in variants and (mode == "native" or binding is None):
            pending += 7 * alpha.size + 2 * 1024**2
    pending += (16 + (10 if "black" in variants else 0)) * width * height + 2 * 1024**2
    if finish_bytes and "editable" in variants and (mode == "native" or binding is None):
        pending += sum(
            saved_asset(project, f"revisions/{revision}/{role}").stat().st_size
            for role in _finish_delivery_roles(manifest).values()
        )
    if native_record is not None and binding is None:
        pending += base.nbytes * 22 + 2 * 1024**2
    tone_editable_bytes = (
        base.nbytes + 3 * alpha.nbytes + 1024**2
        if "local_tone_curve" in manifest and "editable" in variants
        else 0
    )
    if mode == "native" or (native_record is not None and binding is None):
        pending += tone_editable_bytes
        if untextured_digest is not None:
            pending += base.nbytes + 3 * alpha.nbytes + 1024**2
    if "stars" in manifest and "editable" in variants and (mode == "native" or binding is None):
        pending += sum(
            saved_asset(project, f"revisions/{revision}/{role}").stat().st_size
            for role, _ in _STARS_DELIVERY_ROLES.values()
        )
    rim_editable_bytes = 0
    if "rim_light" in manifest and "editable" in variants and (mode == "native" or binding is None):
        rim_editable_bytes = (
            base.nbytes
            + 2**20
            + sum(
                saved_asset(project, f"revisions/{revision}/{role}").stat().st_size
                for role, _ in _RIM_DELIVERY_ROLES.values()
            )
        )
        pending += rim_editable_bytes
    check_space(project, pending)
    if sampling is not None:
        from .series_framing import estimate_series_resources, validate_series_cloud_work

        if "cloud" in manifest:
            validate_series_cloud_work(sampling, size, manifest["cloud"]["settings"])

        estimate_series_resources(
            sampling,
            retained_native_bytes=base.nbytes + alpha.nbytes + reduction_bytes,
            transparent="transparent" in variants,
            backdrop_selection=record["encoding"]["png"].endswith(BACKDROP_DITHER_PNG_SUFFIX),
            spatial_fade_pixels=alpha.size
            if manifest.get("spatial_fade", {}).get("enabled")
            else 0,
            black_background="black" in variants,
            native_export_peak_bytes=base.nbytes * 22 + tone_editable_bytes + rim_editable_bytes
            if native_record is not None
            else 0,
            background_light=bool(
                manifest.get("background_light", {}).get("settings", {}).get("enabled")
            ),
            background_pattern=pattern_record is not None,
            mist_native_shape=(alpha.shape[0], alpha.shape[1]) if "mist" in manifest else None,
            cloud_native_shape=(alpha.shape[0], alpha.shape[1]) if "cloud" in manifest else None,
            stars_grouped_relief="stars" in manifest
            and relief_active(manifest["stars"]["settings"]),
            result_finish_bytes=finish_bytes,
        )
    if foreground is None:
        foreground = selected_foreground(project, revision, base, alpha, manifest)
    del base
    if native_record is not None and native_directory is not None and binding is None:
        if destination.exists() or destination.is_symlink():
            raise ProjectError(
                f"Incomplete delivery pair: primary appeared at {destination} before native companion "
                f"publication at {native_directory}; existing output preserved"
            )
        _export_native_locked(
            project,
            state=state,
            foreground=foreground,
            alpha=alpha,
            manifest=manifest,
            record=native_record,
            recipe=recipe,
            captured=captured,
            paired_primary=destination,
        )
        binding = _editable_companion_binding(native_directory, native_record, manifest)
    if binding is not None and native_directory is not None:
        response["editable_companion"] = {
            "directory": str(native_directory),
            "manifest_file": str(native_directory / "manifest.json"),
            "manifest_sha256": binding["manifest_sha256"],
        }
    try:
        reused = _write_delivery(
            project,
            state=state,
            foreground=foreground,
            alpha=alpha,
            manifest=manifest,
            record=record,
            recipe=recipe,
            captured=captured,
            sampling=sampling,
            margins_settings=margins_settings,
            companion_binding=binding,
            companion_record=native_record,
        )
    except (OSError, ValueError, MemoryError) as error:
        if binding is not None and native_directory is not None:
            raise ProjectError(
                f"Incomplete delivery pair. Native folder is visible at {native_directory}; inspect or retry identical export. {error}"
            ) from error
        raise
    return {**response, "reused": reused}


def _editable_companion_binding(
    directory: Path, native_request: dict[str, Any], manifest: dict[str, Any]
) -> dict[str, Any]:
    """Verify the exact requested native inventory before binding its observed bytes."""
    if directory.name != _delivery_destination(directory.parent.parent, native_request).name:
        raise ProjectError("Invalid native editable companion directory identity")
    members = _delivery_members(native_request, manifest, project=directory.parent.parent)
    _validate_delivery(directory, native_request, members)
    raw = (directory / "manifest.json").read_bytes()
    return {
        "directory_name": directory.name,
        "manifest_sha256": digest(raw),
        "files_sha256": {name: _file_digest(directory / name) for name in members},
    }


_CACHE_STARS_REPLAY_BUDGET = 512 * 2**20


def _cache_foreground_selection(
    project: Path, manifest: dict[str, Any], variants: tuple[str, ...], *, series: bool
) -> tuple[str, str | None, str | None, np.ndarray | None]:
    """The cache has no retained render inputs. Stream stored selections and admit analytic replay."""
    from PIL.PngImagePlugin import MAX_TEXT_MEMORY

    from .assets import open_mask_pixels

    revision = manifest["revision"]
    rim = manifest.get("rim_light")
    record = (
        rim or manifest.get("stars") or manifest.get("surface_texture") or manifest["film_grain"]
    )
    size = (record["width"], record["height"])
    rim_active = rim is not None and rim_enabled(rim) and bool(rim["settings"]["amount"])
    active = any(
        manifest.get(effect, {}).get("enabled") and not manifest[effect]["stale"]
        for effect in (
            "local_sharpening",
            "local_exposure",
            "local_tone_curve",
            "local_texture",
            "shadow_fade",
        )
    )
    alpha = None
    if active or rim_active or series:
        pixels = size[0] * size[1]
        peak = pillow_mask_decode_bytes(size, "I;16") + 2 * pixels
        if active:
            # Legacy selection can retain six RGB16 operands and scalar masks,
            # evaluate full-frame float64 RGB (exposure/fade), and revalidate
            # feathered geometry. Reserve their worst simultaneous scratch,
            # including EDT's padded border, compressed reads and Pillow text.
            largest_operand = max(
                (
                    saved_asset(project, f"revisions/{revision}/{role}").stat().st_size
                    for role in revision_hashes(manifest)
                    if role.startswith("effects/")
                    or role in {"corrected_rgb16.tif", "supports/protection.png"}
                ),
                default=0,
            )
            colour_temporaries = 8 * 3 * 8 * pixels
            native_operands = (6 * 6 + 16) * pixels
            geometry_temporaries = 16 * 8 * (size[0] + 2) * (size[1] + 2)
            peak += (
                colour_temporaries
                + native_operands
                + geometry_temporaries
                + 2 * largest_operand
                + MAX_TEXT_MEMORY
            )
        if rim_active:
            peak += 6 * pixels + rim_selection_bytes(size)
        if peak > _CACHE_STARS_REPLAY_BUDGET:
            feature = (
                "Rim Light"
                if rim is not None
                else "Stars"
                if "stars" in manifest
                else "Result finishing"
            )
            raise ProjectError(
                f"{feature} cache selection replay exceeds its 512 MiB memory budget"
            )
        with open_mask_pixels(
            saved_asset(project, f"revisions/{revision}/base_alpha16.png")
        ) as image:
            alpha = np.array(image, dtype=np.uint16)
        if alpha.shape != size[::-1]:
            raise ProjectError("Invalid Stars cache selection dimensions")

    if active or rim_active:
        assert alpha is not None
        base = read_rgb16(saved_asset(project, f"revisions/{revision}/foreground_rgb16.tif"))
        foreground, untextured, pre_rim = _delivery_selection(
            project, manifest, base, alpha, variants
        )
        assert foreground is not None
        return _pixel_digest(foreground), untextured, pre_rim, alpha if series else None
    cleanup = manifest.get("color_cleanup", {})
    role = (
        "corrected_rgb16.tif"
        if cleanup.get("enabled") and not cleanup.get("stale")
        else "foreground_rgb16.tif"
    )
    selected = _tiff_pixel_digest(saved_asset(project, f"revisions/{revision}/{role}"), size)
    untextured = selected if "local_texture" in manifest and "editable" in variants else None
    return selected, untextured, selected if rim is not None else None, alpha


def validate_permanent_delivery(
    project: Path,
    directory: Path,
    state: dict[str, Any],
    manifest: dict[str, Any],
    claimed: dict[str, Any],
) -> None:
    """Check permanent delivery dependencies under the cache inspection/writer policy."""
    if claimed.get("kind") == "frozen-placed-presentation":
        from .presentations import validate_frozen_delivery

        validate_frozen_delivery(project, directory, claimed)
        return
    version = _delivery_version(manifest)
    if (
        claimed.get("export_version") != version
        or not isinstance(claimed.get("encoding"), dict)
        or claimed["encoding"].get("version") != version
    ):
        raise ProjectError("Permanent delivery version differs from the saved revision")
    if (
        "stars" not in manifest
        and "rim_light" not in manifest
        and not any(name in manifest for name in _FINISH_KINDS)
    ):
        if "result_finish" in claimed or any(name in claimed["effects"] for name in _FINISH_KINDS):
            raise ProjectError("Unexpected Result finishing in permanent delivery")
        if {
            "stars",
            "stars_compositing_chain",
            "pre_relief_pixel_sha256",
        } & claimed.keys() or "stars" in claimed["effects"]:
            raise ProjectError("Unexpected Stars in permanent delivery")
        if (
            {
                "rim_light",
                "pre_rim_pixel_sha256",
                "selected_foreground_pixel_sha256",
                "current_alpha_sha256",
            }
            & claimed.keys()
            or "rim_light" in claimed["effects"]
            or "rim_light" in claimed["encoding"]
        ):
            raise ProjectError("Unexpected Rim Light in permanent delivery")
        legacy = {k: v for k, v in claimed.items() if k not in {"files", "editable_companion"}}
        _validate_delivery(
            directory,
            legacy,
            _delivery_members(legacy, manifest, project=project),
            companion_binding=claimed.get("editable_companion"),
        )
        return

    # The presentation and variant selection are the request. Derive all operand,
    # geometry and child identities from the saved revision, including for OFF.
    from .framing import validate_margins
    from .series_framing import (
        compute_series_layout,
        series_sampling_plan,
        validate_series_settings,
    )

    revision = manifest["revision"]
    draft, variants = claimed["draft"], claimed["requested_variants"]
    if (
        type(draft) is not bool
        or not isinstance(variants, list)
        or variants != [name for name in ("black", "transparent", "editable") if name in variants]
    ):
        raise ProjectError("Invalid permanent delivery selection")
    feature = (
        manifest.get("rim_light")
        or manifest.get("stars")
        or manifest.get("surface_texture")
        or manifest["film_grain"]
    )
    size = (feature["width"], feature["height"])
    selected_digest, untextured, pre_rim, alpha = _cache_foreground_selection(
        project,
        manifest,
        tuple(variants),
        series=claimed["mode"] in {"match-series", "saved-placement"},
    )
    sampling = None
    margins = None
    settings = {}
    if claimed["mode"] == "match-series":
        assert alpha is not None
        series = validate_series_settings(claimed["settings"])
        sampling = series_sampling_plan(compute_series_layout(alpha, series))
        settings = series.to_dict()
    elif claimed["mode"] == "saved-placement":
        from .presentations import Placement

        assert alpha is not None
        placed = claimed["settings"]
        placement = Placement(
            tuple(placed["output_dimensions_wh"]),
            tuple(placed["translation_xy"]),
            placed["rgb8_encoding"],
        )
        settings = placement.record()
        sampling = series_sampling_plan(placement.layout(alpha))
    elif claimed["mode"] == "add-margins":
        margins = validate_margins(claimed["margins"], size)
    elif claimed["mode"] != "native":
        raise ProjectError("Invalid permanent delivery mode")
    captured = {
        name: saved_asset(project, name).read_bytes()
        for name in ("source.json", f"revisions/{revision}/manifest.json")
    }
    current_source = json.loads(captured["source.json"])
    bound_source_hash = claimed["source_record_sha256"]
    if (
        current_source.get("schema_version") == 4
        and digest(captured["source.json"]) != bound_source_hash
    ):
        from .adoption import LEGACY_SOURCE
        from .previews import _read_regular

        if (
            not isinstance(bound_source_hash, str)
            or len(bound_source_hash) != 64
            or any(c not in "0123456789abcdef" for c in bound_source_hash)
        ):
            raise ProjectError("Invalid historical export source identity")
        # Relocating a member can change its original locator. Replay the previously
        # exported request only against the retained, digest-bound source record.
        for parent, name in (
            (project / "provenance/source-records", bound_source_hash + ".json"),
            (project, LEGACY_SOURCE),
        ):
            try:
                historical = _read_regular(parent, name, 16 * 1024**2)
            except FileNotFoundError:
                continue
            if digest(historical) == bound_source_hash:
                prior = json.loads(historical)
                if any(
                    prior.get(k) != current_source.get(k)
                    for k in ("source_sha256", "developed_id", "developed_file_sha256")
                ):
                    raise ProjectError(
                        "Historical export source differs from current working capture or development"
                    )
                captured["source.json"] = historical
                break
    recipe = saved_asset(project, f"revisions/{revision}/recipe.toml").read_bytes()
    del alpha
    expected, native = _delivery_requests(
        project,
        state,
        json.loads(captured["source.json"]),
        manifest,
        captured,
        recipe,
        draft=draft,
        variants=tuple(variants),
        size=size,
        sampling=sampling,
        margins=margins,
        settings=settings,
        selected_digest=selected_digest,
        pre_rim=pre_rim,
        untextured_digest=untextured,
        presentation_name=claimed.get("presentation_name"),
        accept_presentation=claimed.get("presentation_accepted", False),
    )
    if directory != _delivery_destination(project, expected):
        raise ProjectError("Permanent delivery destination differs from the validated request")
    binding = None
    if native is not None:
        binding = _editable_companion_binding(
            _delivery_destination(project, native), native, manifest
        )
    _validate_delivery(
        directory,
        expected,
        _delivery_members(expected, manifest, project=project),
        companion_binding=binding,
    )


def _export_native_locked(
    project: Path,
    *,
    state: dict[str, Any],
    foreground: np.ndarray,
    alpha: np.ndarray,
    manifest: dict[str, Any],
    record: dict[str, Any],
    recipe: bytes,
    captured: dict[str, bytes],
    paired_primary: Path,
) -> bool:
    """Use the one requested writer with native geometry and caller-owned arrays/lock."""
    return _write_delivery(
        project,
        state=state,
        foreground=foreground,
        alpha=alpha,
        manifest=manifest,
        record=record,
        recipe=recipe,
        captured=captured,
        paired_primary=paired_primary,
    )


def _write_delivery(
    project: Path,
    *,
    state: dict[str, Any],
    foreground: np.ndarray,
    alpha: np.ndarray,
    manifest: dict[str, Any],
    record: dict[str, Any],
    recipe: bytes,
    captured: dict[str, bytes],
    sampling: SeriesSamplingPlan | None = None,
    margins_settings: Margins | None = None,
    companion_binding: dict[str, Any] | None = None,
    companion_record: dict[str, Any] | None = None,
    paired_primary: Path | None = None,
) -> bool:
    from .background_light import saved_backgrounds
    from .background_pattern import display_background, saved_pattern
    from .effects import saved_shading, saved_spatial_fade
    from .framing import frame_result, frame_transparent
    from .mist import saved_mist

    revision = record["revision"]
    variants = record["requested_variants"]
    width, height = record["output_dimensions_wh"]
    destination = _delivery_destination(project, record)
    members = _delivery_members(record, manifest, project=project)

    def recheck() -> None:
        _recheck_export_inputs(project, captured, state, revision, manifest)
        if paired_primary is not None and (paired_primary.exists() or paired_primary.is_symlink()):
            raise ProjectError(
                f"Incomplete delivery pair: primary appeared at {paired_primary} before native companion "
                f"publication at {destination}; existing output preserved"
            )
        if companion_record is not None:
            native = _delivery_destination(project, companion_record)
            if _editable_companion_binding(native, companion_record, manifest) != companion_binding:
                raise ProjectError("Output collision: native editable companion binding changed")

    recheck()
    weight, opacity = saved_shading(project, revision, alpha, manifest)
    spatial = saved_spatial_fade(project, revision, alpha, manifest)
    directory = saved_asset(project, f"revisions/{revision}")
    mist = saved_mist(project, directory, manifest)
    finish = load_result_finish(project, directory, manifest)
    cloud = saved_cloud(project, directory, manifest)
    base, background = (
        (None, None) if sampling is not None else saved_backgrounds(project, directory, manifest)
    )
    shown = (
        display_background(background, saved_pattern(project, directory, manifest))
        if sampling is None
        else None
    )
    target = (
        base
        if base is not None
        else np.zeros_like(foreground)
        if spatial is not None and sampling is None
        else None
    )
    stars = None
    if "stars" in manifest and stars_active(manifest["stars"]["settings"]):
        if sampling is None:
            stars = load_native_stars(
                project, directory, manifest, alpha16=alpha, retained_bytes=foreground.nbytes
            )
        else:
            from .stars_store import saved_stars

            stars = saved_stars(project, directory, manifest, alpha16=alpha)
    exports = saved_asset(project, "exports")
    exports.mkdir(exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".export-", dir=exports))
    for stem in ("result", *(["black"] if "black" in variants else [])):
        dither_background = stem == "result" and record["encoding"]["png"].endswith(
            BACKDROP_DITHER_PNG_SUFFIX
        )
        backdrop_only = None
        if sampling is not None:
            from .series_framing import render_series

            if dither_background:
                backdrop_only = np.empty((height, width), dtype=bool)
            pixels = render_series(
                foreground,
                alpha,
                sampling,
                weight16=weight,
                opacity=opacity,
                background_settings=manifest.get("background", {}).get("settings"),
                background_light_settings=manifest.get("background_light", {}).get("settings"),
                background_pattern_settings=manifest.get("background_pattern", {}).get("settings"),
                spatial_fade=spatial,
                black_background=stem == "black",
                mist=mist if stem == "result" else None,
                cloud=cloud if stem == "result" else None,
                stars=stars if stem == "result" else None,
                finish=finish if stem == "result" else None,
                backdrop_only=backdrop_only,
            )
        else:
            result_cloud = cloud if stem == "result" else None
            result_mist = mist if stem == "result" else None
            native = (
                compose_native_result(
                    foreground,
                    alpha,
                    weight,
                    opacity,
                    background16=background,
                    display_background16=shown,
                    spatial_fade=spatial,
                    fade_background16=target,
                    cloud=result_cloud,
                    mist=result_mist,
                    stars=stars,
                    finish=finish,
                )
                if stem == "result"
                else render_black(
                    foreground,
                    alpha,
                    weight,
                    opacity,
                    spatial_fade=spatial,
                    fade_background16=target,
                )
            )
            pixels = (
                frame_result(
                    native,
                    (shown if shown is not None else background) if stem == "result" else None,
                    margins_settings,
                    mist=result_mist,
                    cloud=result_cloud,
                    stars=stars if stem == "result" else None,
                    finish=finish if stem == "result" else None,
                )
                if margins_settings is not None
                else native
            )
            del native
            if dither_background:
                if margins_settings is None:
                    backdrop_only = alpha == 0
                else:
                    x0, y0, x1, y1 = record["source_rect_xyxy"]
                    backdrop_only = np.ones((height, width), dtype=bool)
                    np.equal(alpha, 0, out=backdrop_only[y0:y1, x0:x1])
        checksums = _write_rgb_pair(stage, stem, pixels, backdrop_only=backdrop_only)
        del pixels, backdrop_only
        _verify_rgb_pair(stage, stem, (width, height), checksums)
    if "transparent" in variants:
        rgba = (
            render_series(
                foreground,
                alpha,
                sampling,
                weight16=weight,
                opacity=opacity,
                transparent=True,
                spatial_fade=spatial,
                background_settings=manifest.get("background", {}).get("settings"),
                background_light_settings=manifest.get("background_light", {}).get("settings"),
            )
            if sampling is not None
            else (
                frame_transparent(
                    view_rgba(
                        foreground,
                        alpha,
                        weight,
                        opacity,
                        spatial_fade=spatial,
                        fade_background16=target,
                    ),
                    margins_settings,
                )
                if margins_settings is not None
                else view_rgba(
                    foreground,
                    alpha,
                    weight,
                    opacity,
                    spatial_fade=spatial,
                    fade_background16=target,
                )
            )
        )
        checksum = _pixel_digest(rgba)
        image = Image.fromarray(rgba)
        try:
            image.save(stage / "transparent_RGBA8_VIEW.png", icc_profile=srgb_profile())
        finally:
            image.close()
            del rgba
        _verify_framed_png(stage / "transparent_RGBA8_VIEW.png", "RGBA", (width, height), checksum)
    if "editable" in variants and record["mode"] == "native":
        _write_editable(project, stage, revision, state, foreground, alpha, manifest)
    (stage / "recipe.toml").write_bytes(recipe)
    (stage / "README.txt").write_bytes(_delivery_notes(record))
    files = {
        name: {
            **metadata,
            "sha256": _file_digest(stage / name),
            "bytes": (stage / name).stat().st_size,
        }
        for name, metadata in members.items()
    }
    (stage / "manifest.json").write_bytes(
        _json_bytes(
            {
                **record,
                **(
                    {"editable_companion": companion_binding}
                    if companion_binding is not None
                    else {}
                ),
                "files": files,
            }
        )
    )
    _validate_delivery(stage, record, members, companion_binding=companion_binding)
    recheck()
    for path in stage.iterdir():
        with path.open("rb") as stream:
            os.fsync(stream.fileno())
    _sync_directory(stage)
    recheck()
    late_reuse = destination.exists() or destination.is_symlink()
    try:
        if late_reuse:
            _validate_delivery(destination, record, members, companion_binding=companion_binding)
            if any(
                _file_digest(destination / name) != _file_digest(stage / name)
                for name in (*members, "manifest.json")
            ):
                raise ProjectError("Output collision: differing existing files preserved")
            recheck()
        else:
            _publish_new_directory(stage, destination)
        _sync_directory(destination.parent)
    except OSError as error:
        if not stage.exists() or late_reuse:
            raise ProjectError(
                f"Delivery is visible at {destination}, but publication durability is unconfirmed; preserve it and retry identical export: {error}"
            ) from error
        raise
    if late_reuse:
        _validate_delivery(destination, record, members, companion_binding=companion_binding)
        recheck()
        _validate_delivery(stage, record, members, companion_binding=companion_binding)
        try:
            shutil.rmtree(stage)
        except OSError as error:
            raise ProjectError(
                f"Delivery is durably published at {destination}, but duplicate stage cleanup failed at {stage}; inspect remaining stage files: {error}"
            ) from error
    _validate_delivery(destination, record, members, companion_binding=companion_binding)
    recheck()
    return late_reuse


def _write_editable(
    project: Path,
    stage: Path,
    revision: str,
    state: dict[str, Any],
    foreground: np.ndarray,
    alpha: np.ndarray,
    manifest: dict[str, Any],
) -> None:
    """Native independent layers retain the existing precision and replay contracts."""
    from .mist import MIST_MEMBERS

    if "stars" in manifest:
        for name, (role, _) in _STARS_DELIVERY_ROLES.items():
            shutil.copyfile(saved_asset(project, f"revisions/{revision}/{role}"), stage / name)
    elif "rim_light" in manifest or any(name in manifest for name in _FINISH_KINDS):
        shutil.copyfile(
            saved_asset(project, f"revisions/{revision}/base_alpha16.png"), stage / "alpha16.png"
        )
    else:
        Image.fromarray(alpha).save(stage / "alpha16.png")
    for name, role in _finish_delivery_roles(manifest).items():
        shutil.copyfile(saved_asset(project, f"revisions/{revision}/{role}"), stage / name)
    if "background" in manifest:
        for saved, delivered in (
            ("background/background_rgb16.tif", "background_rgb16.tif"),
            ("background/settings.json", "background_settings.json"),
        ):
            (stage / delivered).write_bytes(
                saved_asset(project, f"revisions/{revision}/{saved}").read_bytes()
            )
    if "background_light" in manifest:
        for saved, delivered in (
            ("background_light/light_rgb16.tif", "background_light_rgb16.tif"),
            ("background_light/settings.json", "background_light_settings.json"),
        ):
            (stage / delivered).write_bytes(
                saved_asset(project, f"revisions/{revision}/{saved}").read_bytes()
            )
    if "background_pattern" in manifest:
        for name in PATTERN_FILES:
            shutil.copyfile(
                saved_asset(project, f"revisions/{revision}/{name}"),
                stage / name.replace("/", "_"),
            )
    if "mist" in manifest:
        for name in MIST_MEMBERS:
            shutil.copyfile(
                saved_asset(project, f"revisions/{revision}/mist/{name}"), stage / f"mist_{name}"
            )
    if "cloud" in manifest:
        for name, (role, _) in _CLOUD_DELIVERY_ROLES.items():
            shutil.copyfile(saved_asset(project, f"revisions/{revision}/{role}"), stage / name)
    if "rim_light" in manifest:
        for name, (role, _) in _RIM_DELIVERY_ROLES.items():
            shutil.copyfile(saved_asset(project, f"revisions/{revision}/{role}"), stage / name)
        pre_rim, _, _ = saved_layers(
            project, revision, state["developed_id"], rim_off=True, shadow_fade_off=True
        )
        write_developed(stage / "pre_rim_foreground_rgb16.tif", pre_rim)
        del pre_rim
    write_developed(stage / "foreground_rgb16.tif", foreground)
    master = state["developed_id"]
    if any(name in manifest for name in ("local_sharpening", "local_exposure", "shadow_fade")):
        unexposed, _, _ = saved_layers(
            project,
            revision,
            master,
            exposure_off=True,
            tone_curve_off=True,
            texture_off=True,
            rim_off=True,
            shadow_fade_off=True,
        )
        write_developed(stage / "unexposed_foreground_rgb16.tif", unexposed)
        (stage / "base_foreground_rgb16.tif").write_bytes(
            saved_asset(project, f"revisions/{revision}/foreground_rgb16.tif").read_bytes()
        )
    if "local_sharpening" in manifest:
        unsharpened, _, _ = saved_layers(
            project,
            revision,
            state["developed_id"],
            sharpening_off=True,
            exposure_off=True,
            tone_curve_off=True,
            texture_off=True,
            rim_off=True,
            shadow_fade_off=True,
        )
        write_developed(stage / "unsharpened_foreground_rgb16.tif", unsharpened)
        for name in (
            "support16.png",
            "protection16.png",
            "alpha16.png",
            "settings.json",
            "area.json",
        ):
            asset = f"effects/sharpening/{name}"
            if asset in revision_hashes(manifest):
                (stage / ("sharpening_" + name)).write_bytes(
                    saved_asset(project, f"revisions/{revision}/{asset}").read_bytes()
                )
    if "local_exposure" in manifest:
        for name in (
            "support16.png",
            "protection16.png",
            "alpha16.png",
            "settings.json",
            "area.json",
        ):
            asset = f"effects/exposure/{name}"
            if asset in revision_hashes(manifest):
                (stage / ("exposure_" + name)).write_bytes(
                    saved_asset(project, f"revisions/{revision}/{asset}").read_bytes()
                )
    if "local_tone_curve" in manifest:
        uncurved, _, _ = saved_layers(
            project,
            revision,
            master,
            tone_curve_off=True,
            texture_off=True,
            rim_off=True,
            shadow_fade_off=True,
        )
        write_developed(stage / "uncurved_foreground_rgb16.tif", uncurved)
        hashes = revision_hashes(manifest)
        for name in (*TONE_CURVE_RASTERS, "settings.json", "area.json"):
            asset = TONE_CURVE_PREFIX + name
            if asset in hashes:
                (stage / ("tone_curve_" + name)).write_bytes(
                    saved_asset(project, f"revisions/{revision}/{asset}").read_bytes()
                )
    if "local_texture" in manifest:
        untextured, _, _ = saved_layers(
            project, revision, master, texture_off=True, rim_off=True, shadow_fade_off=True
        )
        write_developed(stage / "untextured_foreground_rgb16.tif", untextured)
        for name in (*TEXTURE_RASTERS, *TEXTURE_TEXT):
            (stage / ("texture_" + name)).write_bytes(
                saved_asset(project, f"revisions/{revision}/{TEXTURE_PREFIX}{name}").read_bytes()
            )
    if "shadow_fade" in manifest:
        unfaded, _, _ = saved_layers(project, revision, state["developed_id"], shadow_fade_off=True)
        write_developed(stage / "unfaded_foreground_rgb16.tif", unfaded)
        for name in shadow_fade_files(manifest["shadow_fade"]):
            asset = f"effects/shadow-fade/{name}"
            if asset in revision_hashes(manifest):
                (stage / ("shadow_fade_" + name)).write_bytes(
                    saved_asset(project, f"revisions/{revision}/{asset}").read_bytes()
                )
    write_developed(stage / "source_rgb16.tif", load_developed(project, state["developed_id"])[0])
    if "spatial_fade" in manifest:
        for name in spatial_fade_files(manifest["spatial_fade"]):
            (stage / ("spatial_fade_" + name)).write_bytes(
                saved_asset(
                    project, f"revisions/{revision}/effects/spatial-fade/{name}"
                ).read_bytes()
            )
    for name in ("shadow_weight16.png", "corrected_rgb16.tif", "recipe.toml"):
        if name in revision_hashes(manifest):
            (stage / name).write_bytes(
                saved_asset(project, f"revisions/{revision}/{name}").read_bytes()
            )
    for effect, name in (
        ("color_cleanup", "effects/settings.json"),
        ("shading", "effects/shading/settings.json"),
    ):
        if effect in manifest:
            (stage / (effect + "_settings.json")).write_bytes(
                _json_bytes(_delivery_effect_record(manifest[effect]))
            )


def replay_result_finish_delivery(
    directory: Path, *, native_directory: Path | None = None
) -> np.ndarray:
    """Reconstruct RGB16 from a native editable delivery or its framed pair."""
    from .result_finish_replay import replay_result_finish

    return replay_result_finish(directory, native_directory)
