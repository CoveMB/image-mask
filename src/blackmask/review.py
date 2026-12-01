"""Same-native-crop review assets with explicit lower-precision labels and transforms."""

from __future__ import annotations

import io
import json
import os
import re
import stat
import tempfile
import tomllib
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from PIL import Image, ImageDraw

from .assets import revision_asset, saved_asset
from .background import uses_backdrop_dither
from .background_pattern import (
    display_background,
    pattern_resource_bytes,
    pattern_visible,
    saved_pattern,
)
from .cloud import CloudOperands, cloud_resource_bytes, cloud_visible
from .cloud_store import saved_cloud
from .effects import validate_cleanup
from .export import (
    _foreground_contribution,
    compose_native_result,
    load_native_stars,
    load_result_finish,
    preflight_native_views,
    preflight_stars_review_product,
    publish_artifacts,
    render_black,
    result_finish_enabled,
    saved_layers,
    shading_factor,
)
from .guidance import coordinates
from .library import StorageConfig, validate_library_project
from .mist import MistOperands, saved_mist, separate_result_panel
from .pixel_math import BACKDROP_JPEG_QUALITY, dither_resized_backdrop, result_rgb8
from .previews import _read_regular
from .project import (
    ProjectError,
    _atomic_bytes,
    _atomic_json,
    _directory,
    _json_bytes,
    _read_json,
    _root,
    _sync_directory,
    capture_sha256,
    check_space,
    digest,
    load_developed,
    project_lock,
    read_project,
    read_revision,
)
from .series_framing import SeriesSamplingPlan, SeriesSettings
from .spatial_fade import SpatialFadeOperands
from .stars import STARS_ALGORITHM, StarsOperands, StarsSettings, stars_active

if TYPE_CHECKING:
    from .result_finish import ResultFinish


def review_panels(
    source: np.ndarray,
    foreground: np.ndarray,
    alpha16: np.ndarray,
    weight16: np.ndarray | None = None,
    opacity: float = 0,
    *,
    background16: np.ndarray | None = None,
    display_background16: np.ndarray | None = None,
    spatial_fade: SpatialFadeOperands | None = None,
    fade_background16: np.ndarray | None = None,
    mist: MistOperands | None = None,
    cloud: CloudOperands | None = None,
    stars: StarsOperands | None = None,
    stars_compare: str = "none",
    dither_background: bool = False,
    origin_xy: tuple[int, int] = (0, 0),
    result_size_wh: tuple[int, int] | None = None,
    finish: ResultFinish | None = None,
    surface_texture_off: bool = False,
    film_grain_off: bool = False,
    finish_area: str | None = None,
    result_only: bool = False,
    bounded_diagnostics: bool = False,
) -> dict[str, np.ndarray]:
    """Shared labelled RGB8 approximations; authoritative layers remain RGB16/alpha16."""
    bounded_diagnostics = bounded_diagnostics or finish is not None
    black = (
        None
        if result_only or bounded_diagnostics
        else render_black(
            foreground,
            alpha16,
            weight16,
            opacity,
            spatial_fade=spatial_fade,
            fade_background16=fade_background16,
        )
    )
    result = compose_native_result(
        foreground,
        alpha16,
        weight16,
        opacity,
        background16=background16,
        display_background16=display_background16,
        spatial_fade=spatial_fade,
        fade_background16=fade_background16,
        mist=mist,
        cloud=cloud,
        stars=stars,
        stars_compare=stars_compare,
        black16=black,
        finish=finish if finish_area is None else None,
        finish_origin_xy=origin_xy,
        surface_texture_off=surface_texture_off,
        film_grain_off=film_grain_off,
        bounded_composition=bounded_diagnostics,
    )
    dither = (
        cloud is not None
        and cloud_visible(cloud.settings)
        or (dither_background and (background16 is not None or display_background16 is not None))
    )
    if dither and result_size_wh is not None:
        with (
            Image.fromarray(result_rgb8(result)) as image,
            image.resize(result_size_wh, Image.Resampling.LANCZOS) as reduced,
        ):
            result_view = dither_resized_backdrop(
                result, alpha16, np.asarray(reduced), origin_xy=origin_xy
            )
    else:
        result_view = result_rgb8(
            result, backdrop_only=alpha16 == 0 if dither else None, origin_xy=origin_xy
        )
    if finish_area is not None and finish is not None:
        from .result_finish import finish_affected_area, native_finish_geometry

        surface, grain, protection = finish
        effect = surface if finish_area == "surface_texture" else grain
        if effect is None or protection is None:
            raise ProjectError("Affected area requires a complete Result finishing draft")
        x, y = origin_xy
        height, width = alpha16.shape
        geometry = native_finish_geometry(protection.shape[::-1], (x, y, x + width, y + height))
        area = finish_affected_area(result, alpha16, geometry, protection=protection, effect=effect)
        if (area.shape[1], area.shape[0]) != (result_view.shape[1], result_view.shape[0]):
            with (
                Image.fromarray(np.rint(area * 255).astype(np.uint8)) as plane,
                plane.resize(
                    (result_view.shape[1], result_view.shape[0]), Image.Resampling.LANCZOS
                ) as reduced_area,
            ):
                area = np.asarray(reduced_area, dtype=np.float64) / 255
        weight = 0.65 * area[..., None]
        result_view = np.rint(
            result_view * (1 - weight) + np.array([62, 210, 255]) * weight
        ).astype(np.uint8)
    if result_only:
        return {"result": result_view}
    del result
    if not bounded_diagnostics:
        return {
            "result": result_view,
            **_diagnostic_views(
                source,
                foreground,
                alpha16,
                weight16,
                opacity,
                spatial_fade,
                fade_background16,
                black,
            ),
        }
    from .result_finish import FINISH_BLOCK_PIXELS

    panels = {
        name: np.empty(source.shape, dtype=np.uint8)
        for name in ("source", "black", "gray", "white", "alpha")
    }
    rows_per_strip = max(1, FINISH_BLOCK_PIXELS // source.shape[1])
    for start in range(0, source.shape[0], rows_per_strip):
        rows = slice(start, start + rows_per_strip)
        spatial = (
            None
            if spatial_fade is None
            else SpatialFadeOperands(
                spatial_fade.weight16[rows],
                spatial_fade.protection[rows],
                spatial_fade.record,
                None if spatial_fade.reduction16 is None else spatial_fade.reduction16[rows],
            )
        )
        strip = _diagnostic_views(
            source[rows],
            foreground[rows],
            alpha16[rows],
            None if weight16 is None else weight16[rows],
            opacity,
            spatial,
            None if fade_background16 is None else fade_background16[rows],
            None,
        )
        for name, pixels in strip.items():
            panels[name][rows] = pixels
    return {"result": result_view, **panels}


def _diagnostic_views(
    source: np.ndarray,
    foreground: np.ndarray,
    alpha16: np.ndarray,
    weight16: np.ndarray | None,
    opacity: float,
    spatial_fade: SpatialFadeOperands | None,
    fade_background16: np.ndarray | None,
    black: np.ndarray | None,
) -> dict[str, np.ndarray]:
    if black is None:
        black = render_black(
            foreground,
            alpha16,
            weight16,
            opacity,
            spatial_fade=spatial_fade,
            fade_background16=fade_background16,
        )
    factor = alpha16.astype(np.float64)[..., None] / 65535
    contribution = (
        _foreground_contribution(
            foreground,
            alpha16,
            weight16,
            opacity,
            spatial_fade=spatial_fade,
            fade_background16=fade_background16,
        )
        if spatial_fade is not None
        and spatial_fade.record["enabled"]
        and not spatial_fade.record["stale"]
        else foreground.astype(np.float64)
        * shading_factor(alpha16.shape, weight16, opacity)[..., None]
        * factor
    )
    return {
        "source": np.rint(source.astype(np.float64) / 257).astype(np.uint8),
        "black": np.rint(black.astype(np.float64) / 257).astype(np.uint8),
        "gray": np.rint((contribution + 32768 * (1 - factor)) / 257).astype(np.uint8),
        "white": np.rint((contribution + 65535 * (1 - factor)) / 257).astype(np.uint8),
        "alpha": np.repeat(
            np.rint(alpha16.astype(np.float64) / 257).astype(np.uint8)[..., None], 3, axis=2
        ),
    }


def write_review(
    directory: Path,
    source: np.ndarray,
    foreground: np.ndarray,
    alpha16: np.ndarray,
    *,
    developed_id: str,
    revision: str,
    crops: list[list[int]] | None = None,
    weight16: np.ndarray | None = None,
    opacity: float = 0,
    background16: np.ndarray | None = None,
    display_background16: np.ndarray | None = None,
    spatial_fade: SpatialFadeOperands | None = None,
    fade_background16: np.ndarray | None = None,
    mist: MistOperands | None = None,
    cloud: CloudOperands | None = None,
    stars: StarsOperands | None = None,
    dither_background: bool = False,
    finish: ResultFinish | None = None,
) -> dict[str, Any]:
    height, width = alpha16.shape
    if crops is None:
        crops = [[0, 0, width, height]]
    if not isinstance(crops, list) or not crops:
        raise ValueError("Review crops must be a nonempty list of native half-open boxes")
    validated = [coordinates(c, width, height, box=True) for c in crops]
    has_result = separate_result_panel(
        background16 is not None or display_background16 is not None or cloud is not None, mist
    )
    active_stars = stars is not None and stars_active(stars.settings)
    has_result = has_result or result_finish_enabled(finish)
    show_result = has_result or active_stars
    if stars is not None:
        preflight_native_views(
            stars.settings,
            stars.native_size_wh,
            validated,
            algorithm=stars.algorithm,
            retained_bytes=source.nbytes
            + foreground.nbytes
            + stars.alpha16.nbytes
            + stars.protection.nbytes,
            extra_result_panel=None if has_result else "contact",
        )
    directory.mkdir()
    records = []
    rows = []
    for index, (x0, y0, x1, y1) in enumerate(validated):
        source_crop = source[y0:y1, x0:x1]
        rgb = foreground[y0:y1, x0:x1]
        alpha = alpha16[y0:y1, x0:x1]
        native_panels = review_panels(
            source_crop,
            rgb,
            alpha,
            None if weight16 is None else weight16[y0:y1, x0:x1],
            opacity,
            background16=None if background16 is None else background16[y0:y1, x0:x1],
            display_background16=None
            if display_background16 is None
            else display_background16[y0:y1, x0:x1],
            spatial_fade=None
            if spatial_fade is None
            else SpatialFadeOperands(
                spatial_fade.weight16[y0:y1, x0:x1],
                spatial_fade.protection[y0:y1, x0:x1],
                spatial_fade.record,
                None
                if spatial_fade.reduction16 is None
                else spatial_fade.reduction16[y0:y1, x0:x1],
            ),
            fade_background16=None
            if fade_background16 is None
            else fade_background16[y0:y1, x0:x1],
            mist=mist.crop(x0, y0, x1, y1) if mist is not None else None,
            finish=finish,
            cloud=cloud.crop(x0, y0, x1, y1) if cloud is not None else None,
            stars=stars.crop(x0, y0, x1, y1) if stars is not None else None,
            dither_background=dither_background,
            origin_xy=(x0, y0),
        )
        names = {
            "source": "source_RGB8_VIEW",
            "black": "black_RGB8_VIEW",
            "gray": "gray_RGB8_VIEW",
            "white": "white_RGB8_VIEW",
            "alpha": "alpha8_VIEW",
        }
        if show_result:
            names["result"] = "result_RGB8_VIEW"
        panels = {label: native_panels[name] for name, label in names.items()}
        files = {}
        for label, pixels in panels.items():
            name = f"crop-{index:03d}-{label}.png"
            Image.fromarray(pixels).save(directory / name)
            files[label] = name
        rows.append(np.concatenate(list(panels.values()), axis=1))
        records.append(
            {
                "crop_xyxy": [x0, y0, x1, y1],
                "displayed_dimensions_wh": [x1 - x0, y1 - y0],
                "scale_xy": [1, 1],
                "native_origin_xy": [x0, y0],
                "files": files,
            }
        )
    contact = np.zeros(
        (sum(row.shape[0] for row in rows), max(row.shape[1] for row in rows), 3), dtype=np.uint8
    )
    offset = 0
    for row in rows:
        contact[offset : offset + row.shape[0], : row.shape[1]] = row
        offset += row.shape[0]
    Image.fromarray(contact).save(directory / "contact_RGB8_VIEW.png")
    record = {
        "schema_version": 2,
        "developed_id": developed_id,
        "revision": revision,
        "label": "RGB8/alpha8 viewing approximations; native pixels, no resize; inspect saved RGB16/alpha16 separately",
        "panel_order": ["source", "black", "gray", "white", "alpha"]
        + (["result"] if show_result else []),
        "crops": records,
        "visual_review": "human photographic review pending",
    }
    (directory / "manifest.json").write_bytes(_json_bytes(record))
    return record


def _review_panel_size(
    width: int, height: int, panel_count: int, height_limit: int
) -> tuple[int, int]:
    factor = min(1.0, 1600 / (width * panel_count), height_limit / height)
    return max(1, int(width * factor)), max(1, int(height * factor))


def write_revision_overview(
    directory: Path,
    source: np.ndarray,
    foreground: np.ndarray,
    alpha16: np.ndarray,
    *,
    developed_id: str,
    revision: str,
    crops: list[list[int]] | None = None,
    weight16: np.ndarray | None = None,
    opacity: float = 0,
    background16: np.ndarray | None = None,
    display_background16: np.ndarray | None = None,
    spatial_fade: SpatialFadeOperands | None = None,
    fade_background16: np.ndarray | None = None,
    label_rows: bool = False,
    height_limit: int = 1600,
    row_label: str = "Comparison",
    mist: MistOperands | None = None,
    cloud: CloudOperands | None = None,
    stars: StarsOperands | None = None,
    align_result: bool = False,
    force_result: bool = False,
    dither_background: bool = False,
    finish: ResultFinish | None = None,
    bounded_diagnostics: bool = False,
) -> dict[str, Any]:
    """One reduced JPEG per revision; native inspection stays in explicit reviews/."""
    from .ingest import srgb_profile

    height, width = alpha16.shape
    boxes = [coordinates(c, width, height, box=True) for c in (crops or [[0, 0, width, height]])]
    preview = directory.parent / "preview.jpg"
    previous = directory.parent / "review/manifest.json"
    old_record = (
        json.loads(previous.read_bytes())
        if directory.name == "review-before" and previous.exists()
        else None
    )
    selected = ["source", "black", "gray", "white", "alpha"]
    has_result = separate_result_panel(
        background16 is not None or display_background16 is not None or cloud is not None, mist
    ) or result_finish_enabled(finish)
    if stars is not None:
        preflight_native_views(
            stars.settings,
            stars.native_size_wh,
            boxes,
            algorithm=stars.algorithm,
            retained_bytes=source.nbytes
            + foreground.nbytes
            + stars.alpha16.nbytes
            + stars.protection.nbytes,
            extra_result_panel=None if has_result else "overview",
        )
    if (
        has_result
        or force_result
        or (stars is not None and stars_active(stars.settings))
        or (align_result and old_record is not None and "result" in old_record["panel_order"])
    ):
        selected.append("result")
    total_rows = len(boxes) + (len(old_record["crops"]) if old_record is not None else 0)
    label_height = 24 if label_rows else 0
    if total_rows * (label_height + 1) > height_limit:
        raise ValueError("Too many overview rows for nonempty panels within 1600 pixels")
    row_height_limit = height_limit // total_rows - label_height
    rows: list[Image.Image] = []
    records = []

    def append_row(panels: dict[str, Image.Image | np.ndarray], crop: dict[str, Any]) -> None:
        # Budget for the final combined layout before resizing any panel. Scaling
        # the whole sheet afterwards can erase a valid one-pixel-wide panel.
        source_panel = panels["source"]
        panel_width, panel_height = (
            source_panel.size
            if isinstance(source_panel, Image.Image)
            else source_panel.shape[:2][::-1]
        )
        size = _review_panel_size(panel_width, panel_height, len(panels), row_height_limit)
        row = Image.new(
            "RGB", (max(640 if label_rows else 1, size[0] * len(panels)), size[1] + label_height)
        )
        top = sum(r.height for r in rows)
        if label_rows:
            ImageDraw.Draw(row).text(
                (4, 4),
                f"{row_label} {revision} {crop['crop_xyxy']} | {' / '.join(panels)} | RGB8 VIEW",
                fill="white",
            )
        try:
            for index, panel in enumerate(panels.values()):
                with (
                    panel if isinstance(panel, Image.Image) else Image.fromarray(panel) as image,
                    image.resize(size, Image.Resampling.LANCZOS) as reduced,
                ):
                    row.paste(reduced, (index * size[0], label_height))
        finally:
            for panel in panels.values():
                if isinstance(panel, Image.Image):
                    panel.close()
        rows.append(row)
        x0, y0, x1, y1 = crop["crop_xyxy"]
        crop.update(
            displayed_dimensions_wh=list(size),
            scale_xy=[(x1 - x0) / size[0], (y1 - y0) / size[1]],
            native_origin_xy=[x0, y0],
            files={"overview": "../preview.jpg"},
            display_reference_panel="source",
            panel_boxes_xyxy={
                name: [
                    index * size[0],
                    top + label_height,
                    (index + 1) * size[0],
                    top + label_height + size[1],
                ]
                for index, name in enumerate(panels)
            },
        )

    for x0, y0, x1, y1 in boxes:
        pixels = review_panels(
            source[y0:y1, x0:x1],
            foreground[y0:y1, x0:x1],
            alpha16[y0:y1, x0:x1],
            None if weight16 is None else weight16[y0:y1, x0:x1],
            opacity,
            background16=None if background16 is None else background16[y0:y1, x0:x1],
            display_background16=None
            if display_background16 is None
            else display_background16[y0:y1, x0:x1],
            spatial_fade=None
            if spatial_fade is None
            else SpatialFadeOperands(
                spatial_fade.weight16[y0:y1, x0:x1],
                spatial_fade.protection[y0:y1, x0:x1],
                spatial_fade.record,
                None
                if spatial_fade.reduction16 is None
                else spatial_fade.reduction16[y0:y1, x0:x1],
            ),
            fade_background16=None
            if fade_background16 is None
            else fade_background16[y0:y1, x0:x1],
            mist=mist.crop(x0, y0, x1, y1) if mist is not None else None,
            finish=finish,
            bounded_diagnostics=bounded_diagnostics,
            cloud=cloud.crop(x0, y0, x1, y1) if cloud is not None else None,
            stars=stars.crop(x0, y0, x1, y1) if stars is not None else None,
            dither_background=dither_background,
            origin_xy=(x0, y0),
            result_size_wh=_review_panel_size(x1 - x0, y1 - y0, len(selected), row_height_limit)
            if dither_background or cloud is not None
            else None,
        )
        crop: dict[str, Any] = {"crop_xyxy": [x0, y0, x1, y1]}
        append_row({name: pixels[name] for name in selected}, crop)
        del pixels
        records.append(crop)
    if old_record is not None:
        old_panels = old_record["panel_order"]
        if align_result and "result" in selected and "result" not in old_panels:
            old_record["panel_order"] = [*old_panels, "result"]
        with Image.open(preview) as image:
            for crop in old_record["crops"]:
                append_row(
                    {
                        name: image.crop(
                            crop["panel_boxes_xyxy"][name if name in old_panels else "black"]
                        )
                        for name in old_record["panel_order"]
                    },
                    crop,
                )
    sheet = Image.new("RGB", (max(row.width for row in rows), sum(row.height for row in rows)))
    offset = 0
    for row in rows:
        sheet.paste(row, (0, offset))
        offset += row.height
        row.close()
    record = {
        "schema_version": 2,
        "developed_id": developed_id,
        "revision": revision,
        "label": "Reduced RGB8 JPEG overview; use explicit native review crops for inspection",
        "overview": True,
        "panel_order": selected,
        "crops": records,
        "visual_review": "human photographic review pending",
    }
    for item in [record] + ([old_record] if old_record is not None else []):
        item["overview_dimensions_wh"] = list(sheet.size)
    directory.mkdir()
    try:
        sheet.save(
            preview,
            format="JPEG",
            quality=BACKDROP_JPEG_QUALITY if dither_background or cloud is not None else 85,
            optimize=True,
            icc_profile=srgb_profile(),
        )
    finally:
        sheet.close()
    if old_record is not None:
        previous.write_bytes(_json_bytes(old_record))
    (directory / "manifest.json").write_bytes(_json_bytes(record))
    return record


def write_preparation_overview(
    directory: Path, source: np.ndarray, *, developed_id: str, revision: str
) -> None:
    from .ingest import srgb_profile

    with Image.fromarray((source // 257).astype(np.uint8)) as image:
        image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
        image.save(
            directory / "preview.jpg",
            format="JPEG",
            quality=85,
            optimize=True,
            icc_profile=srgb_profile(),
        )
        displayed = list(image.size)
    review = directory / "review"
    review.mkdir()
    (review / "manifest.json").write_bytes(
        _json_bytes(
            {
                "schema_version": 2,
                "developed_id": developed_id,
                "revision": revision,
                "overview": True,
                "label": "Reduced preparation source overview; no matte generated",
                "overview_dimensions_wh": displayed,
                "files": {"overview": "../preview.jpg"},
            }
        )
    )


def review_project(
    project: Path,
    *,
    revision: str | None = None,
    crops: list[list[int]] | None = None,
    comparison: bool = False,
    retain_native: bool = False,
    storage_config: StorageConfig | None = None,
    presentation: dict[str, Any] | None = None,
    expected_identity: dict[str, Any] | None = None,
) -> dict[str, Any]:
    project = _root(project)
    if type(comparison) is not bool or type(retain_native) is not bool:
        raise ProjectError("Comparison and native retention must be boolean")
    if not comparison and (retain_native or presentation is not None):
        raise ProjectError("Native retention/presentation options require explicit comparison")
    if not comparison:
        validate_library_project(project, storage_config)
    with project_lock(project):
        if comparison:
            return _comparison_project_locked(
                project,
                revision=revision,
                crops=crops,
                retain_native=retain_native,
                storage_config=storage_config,
                presentation=presentation,
                expected_identity=expected_identity,
            )
        return _review_project_locked(project, revision=revision, crops=crops)


def _native_review_parent(project: Path, manifest: dict[str, Any]) -> dict[str, Any] | None:
    if manifest["kind"] != "repair":
        if (
            manifest["kind"] != "effects"
            or not {
                "mist",
                "background_pattern",
                "stars",
                "rim_light",
                "surface_texture",
                "film_grain",
            }
            & manifest.keys()
        ):
            return None
        from .stars_store import retained_effect_request_keys

        path = revision_asset(
            project, Path("revisions") / manifest["revision"], manifest, "request.json"
        )
        if not retained_effect_request_keys(path, manifest["files"]["request.json"]):
            return None
    parent = read_revision(project, manifest["parent"], manifest["developed_id"])
    if parent["kind"] == "prepare":
        from .repair import prepared_parent_layers

        return prepared_parent_layers(project, parent["revision"], manifest["developed_id"])
    return parent


def _review_project_locked(
    project: Path,
    *,
    revision: str | None = None,
    crops: list[list[int]] | None = None,
    include_before: bool = True,
    base_comparison: bool = False,
) -> dict[str, Any]:
    """Generate explicit native evidence; caller owns the project writer lock."""
    state = read_project(project)
    revision = revision or state["working_revision"]
    if revision is None:
        raise ProjectError("No complete matte revision to review")
    foreground, alpha, revision_manifest = saved_layers(
        project, revision, state["developed_id"], effects_off=base_comparison
    )
    from .effects import effects_stale, saved_shading, saved_spatial_fade

    weight, opacity = saved_shading(
        project, revision, alpha, revision_manifest, effects_off=base_comparison
    )
    source, _ = load_developed(project, state["developed_id"])
    prefix = f"revisions/{revision}"
    settings = tomllib.loads(saved_asset(project, f"{prefix}/recipe.toml").read_text())
    cleanup = revision_manifest.get("color_cleanup")
    if cleanup is not None:
        applied_cleanup = {
            "enabled": cleanup.get("enabled"),
            "strength": cleanup.get("strength"),
        }
        validate_cleanup(applied_cleanup)
        settings["color_cleanup"] = applied_cleanup
    height, width = alpha.shape
    if crops is None:
        saved_review = _read_json(project, f"revisions/{revision}/review/manifest.json")
        saved_crops = saved_review.get("crops")
        if (
            saved_review.get("developed_id") != state["developed_id"]
            or saved_review.get("revision") != revision
            or not isinstance(saved_crops, list)
            or any(not isinstance(crop, dict) for crop in saved_crops)
        ):
            raise ProjectError("Invalid saved review crop identity")
        selected = [crop.get("crop_xyxy") for crop in saved_crops]
    else:
        selected = crops
    if not isinstance(selected, list) or not selected:
        raise ProjectError("Review crops must be a nonempty list")
    selected = [coordinates(c, width, height, box=True) for c in selected]
    bypass = base_comparison or effects_stale(revision_manifest)
    before_parent = _native_review_parent(project, revision_manifest) if include_before else None
    if before_parent is not None and not bypass:
        preflight_stars_review_product(
            selected,
            revision_manifest.get("stars"),
            None if effects_stale(before_parent) else before_parent.get("stars"),
        )
    before = saved_asset(project, "state.json").read_bytes()
    manifest_bytes = saved_asset(project, f"revisions/{revision}/manifest.json").read_bytes()
    check_space(
        project,
        source.nbytes * 30
        + sum((c[2] - c[0]) * (c[3] - c[1]) for c in selected) * 32
        + (
            pattern_resource_bytes(width, height)
            if "background_pattern" in revision_manifest
            else 0
        )
        + (cloud_resource_bytes(width, height) if "cloud" in revision_manifest else 0)
        + 1024**2,
    )
    root = saved_asset(project, f"reviews/{revision}")
    root.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".review-", dir=root))
    directory = stage / "assets"
    directory_identities = {path: path.lstat() for path in (root, stage)}
    from .background_light import saved_backgrounds

    base_background, background = (
        (None, None)
        if base_comparison or effects_stale(revision_manifest)
        else saved_backgrounds(
            project, saved_asset(project, f"revisions/{revision}"), revision_manifest
        )
    )
    spatial = saved_spatial_fade(
        project, revision, alpha, revision_manifest, effects_off=base_comparison
    )
    pattern = saved_pattern(
        project,
        saved_asset(project, f"revisions/{revision}"),
        revision_manifest,
        off=base_comparison or effects_stale(revision_manifest),
    )
    target = (
        base_background
        if base_background is not None
        else np.zeros_like(foreground)
        if spatial is not None
        else None
    )
    revision_directory = saved_asset(project, prefix)
    mist = saved_mist(project, revision_directory, revision_manifest, effects_off=bypass)
    finish = load_result_finish(project, revision_directory, revision_manifest, effects_off=bypass)
    cloud = saved_cloud(project, revision_directory, revision_manifest, effects_off=bypass)
    shown = display_background(background, pattern)
    has_result = separate_result_panel(
        background is not None or shown is not None or cloud is not None, mist
    ) or result_finish_enabled(finish)
    record = write_review(
        directory,
        source,
        foreground,
        alpha,
        developed_id=state["developed_id"],
        revision=revision,
        crops=selected,
        background16=background,
        display_background16=shown,
        dither_background=uses_backdrop_dither(
            revision_manifest.get("background", {}).get("settings")
        )
        or pattern_visible(pattern.settings if pattern is not None else None),
        spatial_fade=spatial,
        fade_background16=target,
        weight16=weight,
        opacity=opacity,
        mist=mist,
        finish=finish,
        cloud=cloud,
        stars=load_native_stars(
            project,
            revision_directory,
            revision_manifest,
            alpha16=alpha,
            crops=selected,
            effects_off=bypass,
            retained_bytes=source.nbytes + foreground.nbytes,
            extra_result_panel=None if has_result else "contact",
        ),
    )
    directory_identities[directory] = directory.lstat()
    filenames = {name for crop in record["crops"] for name in crop["files"].values()}
    filenames.add("contact_RGB8_VIEW.png")
    staged_files = {}
    for name in sorted(filenames):
        original = (directory / name).lstat()
        if not stat.S_ISREG(original.st_mode) or original.st_nlink != 1:
            raise ProjectError(f"Unexpected native review stage member; preserved at {stage}")
        staged_files[name] = (
            original,
            digest(_read_regular(directory, name, original.st_size)),
        )
    from .operations import draft_digest, pending_guidance

    current_digest = draft_digest(project)
    stale = []
    if revision != state["working_revision"]:
        stale.append("not_current_working_revision")
    if current_digest != revision_manifest["draft_digest"]:
        stale.append("draft_changed")
    pending = pending_guidance(project)
    if pending and pending["current"] and pending["actions"]:
        stale.append("pending_guidance")
    if (
        revision_manifest.get("color_cleanup", {}).get("stale")
        and revision_manifest["color_cleanup"]["enabled"]
    ):
        stale.append("cleanup_stale")
        record["label"] += (
            "; BASE comparison: cleanup OFF; stale enabled cleanup needs scoped rebuild or explicit disable"
        )
    if revision_manifest.get("shading", {}).get("enabled") and revision_manifest["shading"].get(
        "stale"
    ):
        stale.append("shading_stale")
    if revision_manifest.get("local_exposure", {}).get("enabled") and revision_manifest[
        "local_exposure"
    ].get("stale"):
        stale.append("local_exposure_stale")
    if revision_manifest.get("shadow_fade", {}).get("enabled") and revision_manifest[
        "shadow_fade"
    ].get("stale"):
        stale.append("shadow_fade_stale")
    if revision_manifest.get("local_sharpening", {}).get("enabled") and revision_manifest[
        "local_sharpening"
    ].get("stale"):
        stale.append("local_sharpening_stale")
    tone_curve = revision_manifest.get("local_tone_curve")
    if tone_curve is not None:
        if tone_curve["stale"]:
            stale.append("local_tone_curve_stale")
        tone_on = tone_curve["enabled"] and not (
            base_comparison or effects_stale(revision_manifest)
        )
        record["label"] += f"; Local tone curve {'ON' if tone_on else 'OFF'}"
    texture = revision_manifest.get("local_texture")
    if texture is not None:
        if texture["stale"]:
            stale.append("local_texture_stale")
        texture_on = texture["enabled"] and not (
            base_comparison or effects_stale(revision_manifest)
        )
        record["label"] += f"; Local texture {'ON' if texture_on else 'OFF'}"
    from .rim_light_store import RIM_SETTINGS_ROLE, rim_enabled

    rim = revision_manifest.get("rim_light")
    if rim is not None:
        if rim_enabled(rim) and rim["stale"]:
            stale.append("rim_light_stale")
        rim_on = rim_enabled(rim) and not (base_comparison or effects_stale(revision_manifest))
        record["label"] += " · Rim Light " + ("ON" if rim_on else "OFF")
    from .exposure import selected_exposure

    unexposed = saved_layers(
        project,
        revision,
        state["developed_id"],
        exposure_off=True,
        tone_curve_off=True,
        texture_off=True,
        rim_off=True,
        shadow_fade_off=True,
        effects_off=base_comparison,
    )[0]
    _, clipping = selected_exposure(
        project,
        saved_asset(project, f"revisions/{revision}"),
        unexposed,
        alpha,
        revision_manifest,
        exposure_off=base_comparison or effects_stale(revision_manifest),
    )
    if "local_exposure" in revision_manifest:
        record["label"] += (
            "; local exposure OFF"
            if base_comparison
            or effects_stale(revision_manifest)
            or not revision_manifest["local_exposure"]["enabled"]
            else f"; local exposure ON {revision_manifest['local_exposure']['settings']['ev']} EV"
        )
    if "shadow_fade" in revision_manifest:
        record["label"] += (
            "; Shadow fade OFF"
            if effects_stale(revision_manifest) or not revision_manifest["shadow_fade"]["enabled"]
            else "; Shadow fade ON"
        )
    if "local_sharpening" in revision_manifest:
        record["label"] += (
            "; Local sharpening OFF"
            if effects_stale(revision_manifest)
            or not revision_manifest["local_sharpening"]["enabled"]
            else "; Local sharpening ON"
        )
    if "spatial_fade" in revision_manifest:
        record["spatial_fade"] = revision_manifest["spatial_fade"]
        record["label"] += (
            "; Fade into background ON; diagnostics retain the selected background target"
            if spatial is not None
            else "; Fade into background OFF"
        )
        if (
            revision_manifest["spatial_fade"]["enabled"]
            and revision_manifest["spatial_fade"]["stale"]
        ):
            stale.append("spatial_fade_stale")
    if effects_stale(revision_manifest):
        record["label"] += (
            "; BASE comparison: cleanup OFF; shading OFF; stale enabled effects need independent rebuild or disable"
        )
    elif weight is not None:
        record["label"] += (
            f"; encoded-sRGB; baked shading p={opacity}; width={revision_manifest['shading']['settings']['width_px']} native px; cleanup={revision_manifest.get('color_cleanup', {}).get('enabled', False)}"
        )
    before_manifest = None
    before_manifest_bytes = None
    if before_parent is not None:
        before_review = _review_project_locked(
            project,
            revision=before_parent["revision"],
            crops=selected,
            include_before=False,
            base_comparison=base_comparison or effects_stale(revision_manifest),
        )
        before_manifest = str(Path(before_review["manifest_file"]).relative_to(project))
        before_path = Path(before_review["manifest_file"])
        before_manifest_bytes = _read_regular(before_path.parent, before_path.name, 16 * 1024**2)
    if base_comparison:
        record["label"] += "; BASE comparison: optional effects OFF on both sides"
    record.update(
        comparison="base" if base_comparison or effects_stale(revision_manifest) else "selected",
        inputs_digest=current_digest,
        revision_inputs_digest=revision_manifest["draft_digest"],
        working_revision=state["working_revision"],
        accepted_revision=state["accepted_revision"],
        stale_labels=stale,
        assets={
            "source_rgb16": f"assets/developed/{state['developed_id']}.tif",
            "foreground_rgb16": str(
                saved_asset(project, f"{prefix}/corrected_rgb16.tif").relative_to(project)
            )
            if revision_manifest.get("color_cleanup", {}).get("enabled")
            and not base_comparison
            and not effects_stale(revision_manifest)
            else str(saved_asset(project, f"{prefix}/foreground_rgb16.tif").relative_to(project)),
            "local_sharpening": f"{prefix}/effects/sharpening/settings.json"
            if "local_sharpening" in revision_manifest
            else None,
            "local_exposure": f"{prefix}/effects/exposure/settings.json"
            if "local_exposure" in revision_manifest
            else None,
            "local_tone_curve": f"{prefix}/effects/tone-curve/settings.json"
            if tone_curve is not None
            else None,
            **(
                {"local_texture": f"{prefix}/effects/texture/settings.json"}
                if texture is not None
                else {}
            ),
            **({"rim_light": f"{prefix}/{RIM_SETTINGS_ROLE}"} if rim is not None else {}),
            "shadow_fade": f"{prefix}/effects/shadow-fade/settings.json"
            if "shadow_fade" in revision_manifest
            else None,
            **(
                {"spatial_fade": f"{prefix}/effects/spatial-fade/settings.json"}
                if "spatial_fade" in revision_manifest
                else {}
            ),
            "foreground_selection": "base, optional cleanup, Local sharpening, Local exposure, Local tone curve, "
            + ("Local texture, " if texture is not None else "")
            + ("Rim Light, " if rim is not None else "")
            + "Shadow fade; shading or spatial fade at render",
            "base_foreground_rgb16": str(
                saved_asset(project, f"{prefix}/foreground_rgb16.tif").relative_to(project)
            ),
            "alpha16": str(saved_asset(project, f"{prefix}/base_alpha16.png").relative_to(project)),
            "before_manifest": before_manifest,
        },
        settings=settings,
        model=revision_manifest.get("model"),
        qa=_read_json(project, f"{prefix}/qa.json"),
        effects={
            "available": True,
            **({"stars": revision_manifest["stars"]} if "stars" in revision_manifest else {}),
            "local_sharpening": revision_manifest.get(
                "local_sharpening", {"enabled": False, "stale": False}
            ),
            "local_tone_curve": tone_curve
            if tone_curve is not None
            else {"enabled": False, "stale": False},
            **({"local_texture": texture} if texture is not None else {}),
            **({"rim_light": rim} if rim is not None else {}),
            "shadow_fade": revision_manifest.get("shadow_fade", {"enabled": False, "stale": False}),
            **(
                {"spatial_fade": revision_manifest["spatial_fade"]}
                if "spatial_fade" in revision_manifest
                else {}
            ),
            "color_cleanup": revision_manifest.get(
                "color_cleanup", {"enabled": False, "stale": False}
            ),
            "shading": revision_manifest.get("shading", {"enabled": False, "stale": False}),
            "local_exposure": dict(
                revision_manifest.get("local_exposure", {"enabled": False, "stale": False}),
                clipping=clipping,
            ),
        },
        status="review_needed",
        view_files={name: checksum for name, (_original, checksum) in staged_files.items()},
    )
    review_bytes = _json_bytes(record)
    (directory / "manifest.json").write_bytes(review_bytes)
    staged_files["manifest.json"] = ((directory / "manifest.json").lstat(), digest(review_bytes))
    if {path.name for path in directory.iterdir()} != set(staged_files):
        raise ProjectError(f"Unexpected native review stage contents; preserved at {stage}")

    def recheck() -> None:
        if (
            current_digest != draft_digest(project)
            or before != saved_asset(project, "state.json").read_bytes()
            or manifest_bytes
            != saved_asset(project, f"revisions/{revision}/manifest.json").read_bytes()
        ):
            raise ProjectError("Stale review inputs")
        saved_layers(project, revision, state["developed_id"])

    recheck()
    key = digest(_json_bytes({"review": record, "manifest": digest(manifest_bytes)}))
    destination = root / key
    expected_manifests = {str((destination / "manifest.json").relative_to(project)): review_bytes}
    if before_manifest is not None and before_manifest_bytes is not None:
        expected_manifests[before_manifest] = before_manifest_bytes

    def validate_published() -> None:
        for name, expected in expected_manifests.items():
            _native_review_record(project, name)
            path = saved_asset(project, name)
            if _read_regular(path.parent, path.name, len(expected)) != expected:
                raise ProjectError(f"Published native review manifest changed: {path}")

    duplicate = destination.exists() or destination.is_symlink()
    try:
        publish_artifacts(directory, destination)
        if not duplicate and not os.path.samestat(
            destination.lstat(), directory_identities[directory]
        ):
            raise ProjectError("Native review destination appeared during generation")
        validate_published()
        for name in expected_manifests:
            _sync_directory((project / name).parent.parent)
        recheck()
        # Sync and saved-layer validation can expose changed canonical dependencies.
        # Revalidate them before allowing a good duplicate to become disposable.
        validate_published()
    except (OSError, ValueError, KeyError, TypeError, ProjectError) as error:
        raise ProjectError(
            f"Native review completion unconfirmed at {destination}; "
            f"dependencies {list(expected_manifests)}; staging preserved at {stage}: {error}"
        ) from error
    try:
        _dispose_native_review_stage(stage, directory_identities, staged_files, duplicate=duplicate)
    except (OSError, ProjectError) as error:
        raise ProjectError(
            f"Native review is durably published at {destination}, but stage cleanup failed "
            f"at {stage}; inspect remaining stage files: {error}"
        ) from error
    return {"revision": revision, "manifest_file": str(destination / "manifest.json")}


def _dispose_native_review_stage(
    stage: Path,
    directory_identities: dict[Path, os.stat_result],
    files: dict[str, tuple[os.stat_result, str]],
    *,
    duplicate: bool,
) -> None:
    """Dispose only this completed invocation's exact unchanged generated members."""
    directory = stage / "assets"
    with _directory(stage.parent) as root_descriptor, _directory(stage) as stage_descriptor:
        for path, descriptor in ((stage.parent, root_descriptor), (stage, stage_descriptor)):
            original = directory_identities[path]
            if (
                not os.path.samestat(os.fstat(descriptor), original)
                or not os.path.samestat(path.lstat(), original)
                or path.lstat().st_mode != original.st_mode
            ):
                raise ProjectError("Native review stage directory changed; preserved")
        if set(os.listdir(stage_descriptor)) != ({"assets"} if duplicate else set()):
            raise ProjectError("Unexpected native review stage contents; preserved")
        if duplicate:
            with _directory(directory) as descriptor:
                original_directory = directory_identities[directory]
                if (
                    not os.path.samestat(os.fstat(descriptor), original_directory)
                    or not os.path.samestat(directory.lstat(), original_directory)
                    or directory.lstat().st_mode != original_directory.st_mode
                    or set(os.listdir(descriptor)) != set(files)
                ):
                    raise ProjectError("Native review assets directory changed; preserved")
                for name, (original, checksum) in files.items():
                    current = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                    if (
                        not stat.S_ISREG(current.st_mode)
                        or not os.path.samestat(current, original)
                        or current.st_mode != original.st_mode
                        or current.st_size != original.st_size
                        or current.st_nlink != 1
                        or current.st_mtime_ns != original.st_mtime_ns
                        or current.st_ctime_ns != original.st_ctime_ns
                        or digest(_read_regular(directory, name, original.st_size)) != checksum
                    ):
                        raise ProjectError("Native review stage member changed; preserved")
                if set(os.listdir(descriptor)) != set(files):
                    raise ProjectError("Native review assets changed before disposal; preserved")
                for name in files:
                    os.unlink(name, dir_fd=descriptor)
            os.rmdir("assets", dir_fd=stage_descriptor)
        os.rmdir(stage.name, dir_fd=root_descriptor)


def _series_preview_sampling(alpha16: np.ndarray, settings: SeriesSettings) -> SeriesSamplingPlan:
    from .series_framing import compute_series_layout, series_sampling_plan

    layout = compute_series_layout(alpha16, settings)
    width, height = layout.output_dimensions_wh
    longest = max(width, height)
    display = (
        max(1, width * min(1600, longest) // longest),
        max(1, height * min(1600, longest) // longest),
    )
    return series_sampling_plan(layout, display_dimensions_wh=display)


def preflight_presentation_stars_visits(
    alpha16: np.ndarray,
    stars_settings: StarsSettings,
    presentation: dict[str, Any],
    *,
    algorithm: str = STARS_ALGORITHM,
) -> int:
    """Charge an entire comparison presentation before rendering any of its other views."""
    from .framing import preflight_margin_stars, validate_margins
    from .series_framing import preflight_series_stars, validate_series_settings

    if not stars_active(stars_settings):
        return 0
    size = (alpha16.shape[1], alpha16.shape[0])
    if presentation["mode"] == "add-margins":
        margins = validate_margins(presentation["margins"], size)
        _, visits = preflight_margin_stars(
            size, margins, stars_settings, algorithm=algorithm, retained_bytes=alpha16.nbytes
        )
        return visits
    if presentation["mode"] == "match-series":
        plan = _series_preview_sampling(alpha16, validate_series_settings(presentation["settings"]))
        return preflight_series_stars(
            plan, size, stars_settings, algorithm=algorithm, retained_bytes=alpha16.nbytes
        ).estimate.total_visits
    raise ProjectError("Unknown presentation preview mode")


def render_presentation_preview(
    project: Path,
    revision: str,
    developed_id: str,
    manifest: dict[str, Any],
    presentation: dict[str, Any],
) -> tuple[np.ndarray, dict[str, Any]]:
    """Shared bounded layout preview; callers own identity capture, locks and rechecks."""
    from .background_light import saved_backgrounds
    from .background_pattern import display_background, saved_pattern
    from .effects import effects_stale, saved_shading, saved_spatial_fade
    from .framing import _margin_viewport, framing_preview, preflight_margin_stars, validate_margins
    from .series_framing import (
        preflight_series_stars,
        render_series,
        validate_series_settings,
    )
    from .stars import relief_active
    from .stars_store import saved_stars

    if effects_stale(manifest):
        raise ProjectError("Stale enabled appearance; rebuild or disable before preview")
    directory = saved_asset(project, f"revisions/{revision}")
    finish_record = manifest.get("surface_texture") or manifest.get("film_grain")
    if finish_record is not None:
        from .result_finish_store import preflight_result_finish

        size = (finish_record["width"], finish_record["height"])
        if presentation["mode"] == "match-series":
            output = validate_series_settings(presentation["settings"])
            width, height = output.output_width_px, output.output_height_px
            edge = max(width, height)
            display_size = (
                max(1, width * min(edge, 1600) // edge),
                max(1, height * min(edge, 1600) // edge),
            )
        else:
            display_size = _margin_viewport(
                size, validate_margins(presentation["margins"], size), 1600
            ).output_size_wh
        preflight_result_finish(
            project,
            directory,
            manifest,
            size,
            display_size,
            projected=True,
            retained_bytes=32 * size[0] * size[1] + 6 * display_size[0] * display_size[1],
        )
    foreground, alpha, loaded_manifest = saved_layers(project, revision, developed_id)
    if _json_bytes(loaded_manifest) != _json_bytes(manifest):
        raise ProjectError("Stale framing preview saved layers")
    weight, opacity = saved_shading(project, revision, alpha, loaded_manifest)
    spatial = saved_spatial_fade(project, revision, alpha, loaded_manifest)
    finish = load_result_finish(project, directory, loaded_manifest)
    stars_record = loaded_manifest.get("stars")
    native_wh = (foreground.shape[1], foreground.shape[0])
    retained = foreground.nbytes + alpha.nbytes + (0 if weight is None else weight.nbytes)
    stars = None
    series_mode = presentation["mode"] == "match-series"
    background_settings = loaded_manifest.get("background", {}).get("settings")
    pattern_settings = loaded_manifest.get("background_pattern", {}).get("settings")
    if "cloud" in loaded_manifest:
        check_space(
            project,
            cloud_resource_bytes(foreground.shape[1], foreground.shape[0], rebuild_coverage=True),
        )
    cloud = saved_cloud(project, directory, loaded_manifest)
    dither_background = (
        uses_backdrop_dither(background_settings)
        or pattern_visible(pattern_settings)
        or cloud is not None
    )
    if series_mode:
        settings = validate_series_settings(presentation["settings"])
        sampling = _series_preview_sampling(alpha, settings)
        layout = sampling.layout
        width, height = layout.output_dimensions_wh
        display = sampling.display_dimensions_wh
        if stars_record is not None and stars_active(stars_record["settings"]):
            preflight_series_stars(
                sampling,
                native_wh,
                stars_record["settings"],
                algorithm=stars_record["algorithm"],
                retained_bytes=retained,
            )
            stars = saved_stars(project, directory, loaded_manifest, alpha16=alpha)
        backdrop_only = None
        if dither_background:
            from .series_framing import estimate_series_resources

            estimate_series_resources(
                sampling,
                retained_native_bytes=foreground.nbytes + alpha.nbytes,
                transparent=False,
                backdrop_selection=True,
                background_pattern=pattern_settings is not None,
                cloud_native_shape=alpha.shape if cloud is not None else None,
            )
            backdrop_only = np.empty(display[::-1], dtype=bool)
        rgb16 = render_series(
            foreground,
            alpha,
            sampling,
            weight16=weight,
            opacity=opacity,
            background_settings=background_settings,
            background_light_settings=loaded_manifest.get("background_light", {}).get("settings"),
            background_pattern_settings=pattern_settings,
            spatial_fade=spatial,
            mist=saved_mist(project, directory, loaded_manifest),
            cloud=cloud,
            backdrop_only=backdrop_only,
            stars=stars,
            finish=finish,
        )
        pixels = result_rgb8(rgb16, backdrop_only=backdrop_only)
        geometry: dict[str, Any] = {
            "layout": layout.to_dict(),
            "output_dimensions_wh": [width, height],
            "display_dimensions_wh": list(display),
            "source_dimensions_wh": [foreground.shape[1], foreground.shape[0]],
        }
        settings_record = settings.to_dict()
    elif presentation["mode"] == "add-margins":
        margins = validate_margins(
            presentation["margins"], (foreground.shape[1], foreground.shape[0])
        )
        if stars_record is not None and stars_active(stars_record["settings"]):
            preflight_margin_stars(
                native_wh,
                margins,
                stars_record["settings"],
                algorithm=stars_record["algorithm"],
                retained_bytes=retained,
            )
            stars = saved_stars(project, directory, loaded_manifest, alpha16=alpha)
        base_background, background = saved_backgrounds(project, directory, loaded_manifest)
        shown = display_background(background, saved_pattern(project, directory, loaded_manifest))
        fade_target = (
            np.zeros_like(foreground)
            if base_background is None and spatial is not None
            else base_background
        )
        mist = saved_mist(project, directory, loaded_manifest)

        def compose_base(selected_stars: StarsOperands | None) -> np.ndarray:
            return compose_native_result(
                foreground,
                alpha,
                weight,
                opacity,
                background16=background,
                display_background16=shown,
                spatial_fade=spatial,
                fade_background16=fade_target,
                cloud=cloud,
                mist=mist,
                stars=selected_stars,
                include_particles=False,
                bounded_composition=finish is not None,
            )

        native = compose_base(None)
        relieved = (
            compose_base(stars) if stars is not None and relief_active(stars.settings) else None
        )
        pixels, geometry = framing_preview(
            native,
            shown if shown is not None else background,
            margins,
            mist=mist,
            dither_alpha16=alpha if dither_background else None,
            stars=stars,
            relieved_native_rgb16=relieved,
            cloud=cloud,
            finish=finish,
            finish_alpha16=alpha if finish is not None else None,
        )
        settings_record = dict(margins.to_dict())
    else:
        raise ProjectError("Unknown presentation preview mode")
    return pixels, {
        "mode": presentation["mode"],
        "settings" if series_mode else "margins": settings_record,
        **geometry,
        "algorithm": "series-lanczos-premultiplied-v1"
        if series_mode
        else "saved-backdrop-edge-padding-v1",
        "label": "RGB8 approximate resized series preview; reduced detail, inspect exported TIFF"
        if series_mode
        else "RGB8 sampled layout preview; reduced detail, not a native editing view",
    }


def _comparison_settings(project: Path, revision: str, manifest: dict[str, Any]) -> dict[str, Any]:
    settings = tomllib.loads(saved_asset(project, f"revisions/{revision}/recipe.toml").read_text())
    if manifest.get("color_cleanup") is not None:
        settings["color_cleanup"] = {
            name: manifest["color_cleanup"][name] for name in ("enabled", "strength")
        }
    return settings


def _comparison_native_binding(project: Path, manifest_file: str) -> dict[str, str]:
    path = saved_asset(project, manifest_file)
    _native_review_record(project, manifest_file)
    return {"manifest_file": manifest_file, "sha256": digest(path.read_bytes())}


def _validate_comparison_native(
    project: Path, destination: Path, record: dict[str, Any], request: dict[str, Any]
) -> None:
    evidence = record.get("native_evidence")
    if not request["retain_native"]:
        if evidence is not None:
            raise ProjectError("Unexpected native evidence in sheet-only comparison")
        return
    if not isinstance(evidence, dict) or set(evidence) != {"after", "before"}:
        raise ProjectError(f"Incomplete native evidence binding in comparison {destination}")
    after_record = None
    for role, revision in (("after", request["revision"]), ("before", request["before_revision"])):
        binding = evidence[role]
        if revision is None:
            if binding is not None:
                raise ProjectError("Unexpected before evidence")
            continue
        location = project / "reviews"
        try:
            if not isinstance(binding, dict) or set(binding) != {"manifest_file", "sha256"}:
                raise ProjectError("Invalid native evidence binding")
            location = saved_asset(project, binding["manifest_file"]).parent
            raw = _read_regular(location, "manifest.json", 16 * 1024**2)
            if digest(raw) != binding["sha256"]:
                raise ProjectError("Bound native manifest changed")
            native = _native_review_record(project, binding["manifest_file"])
            if (
                native["revision"] != revision
                or native["developed_id"] != request["developed_id"]
                or [crop["crop_xyxy"] for crop in native["crops"]] != request["crops"]
                or native["inputs_digest"] != request["inputs_digest"]
                or native["settings"] != request["settings_by_revision"][revision]
                or native["comparison"] != request["comparison_by_revision"][revision]
            ):
                raise ProjectError("Native source/revision/crop/settings binding differs")
            if role == "after":
                after_record = native
            if saved_asset(project, binding["manifest_file"]).read_bytes() != raw:
                raise ProjectError("Native evidence changed during validation")
        except (OSError, ValueError, KeyError, TypeError, ProjectError) as error:
            raise ProjectError(
                f"Incomplete comparison pair: native evidence invalid or missing at {location}; "
                f"existing comparison preserved at {destination}. Restore the intact bound native "
                f"evidence before retrying: {error}"
            ) from error
    expected_before = evidence["before"]["manifest_file"] if evidence["before"] else None
    if after_record is None or after_record["assets"]["before_manifest"] != expected_before:
        raise ProjectError(f"Native before binding changed; comparison preserved at {destination}")


COMPARISON_LABEL = "RGB8 JPEG comparison approximation; native evidence is separate; photographic acceptance pending"


def _validate_comparison_bundle(
    project: Path, destination: Path, request: dict[str, Any]
) -> dict[str, Any]:
    raw = _read_regular(destination, "manifest.json", 16 * 1024**2)
    record = json.loads(raw)
    if (
        not isinstance(record, dict)
        or set(record)
        != {
            "schema_version",
            "kind",
            "native_authoring_allowed",
            "identity_sha256",
            "request",
            "dimensions_wh",
            "label",
            "crops",
            "panel_order",
            "presentation",
            "native_evidence",
            "files",
        }
        or record.get("label") != COMPARISON_LABEL
        or record.get("kind") != "comparison"
        or record.get("schema_version") != 2
        or record.get("native_authoring_allowed") is not False
        or record.get("request") != request
        or record.get("identity_sha256") != digest(_json_bytes(request))
        or {p.name for p in destination.iterdir()} != {"manifest.json", "comparison_RGB8_VIEW.jpg"}
        or not isinstance(record.get("files"), dict)
        or set(record["files"]) != {"comparison_RGB8_VIEW.jpg"}
    ):
        raise ProjectError(
            f"Comparison output collision; existing files preserved at {destination}"
        )
    pixels = _read_regular(destination, "comparison_RGB8_VIEW.jpg", 16 * 1024**2, jpeg=True)
    if digest(pixels) != record["files"]["comparison_RGB8_VIEW.jpg"]:
        raise ProjectError("Comparison sheet hash mismatch")
    with Image.open(io.BytesIO(pixels), formats=("JPEG",)) as image:
        if (
            image.mode != "RGB"
            or max(image.size) > 1600
            or list(image.size) != record.get("dimensions_wh")
        ):
            raise ProjectError("Invalid comparison sheet dimensions or mode")
        image.load()
    _validate_comparison_geometry(project, record, request)
    _validate_comparison_native(project, destination, record, request)
    if _read_regular(destination, "manifest.json", 16 * 1024**2) != raw:
        raise ProjectError("Comparison changed during validation")
    return record


def _validate_comparison_geometry(
    project: Path, record: dict[str, Any], request: dict[str, Any]
) -> None:
    presentation_metadata = None
    presentation_dimensions = None
    if request["presentation"] is not None:
        manifest = read_revision(project, request["revision"], request["developed_id"])
        pixels, presentation_metadata = render_presentation_preview(
            project, request["revision"], request["developed_id"], manifest, request["presentation"]
        )
        with Image.fromarray(pixels) as image:
            image.thumbnail((1600, 776), Image.Resampling.LANCZOS)
            presentation_dimensions = image.size
    _validate_comparison_layout(record, request, presentation_metadata, presentation_dimensions)


def _validate_comparison_layout(
    record: dict[str, Any],
    request: dict[str, Any],
    presentation_metadata: dict[str, Any] | None,
    presentation_dimensions: tuple[int, int] | None,
) -> None:
    """Check generated and reused layout metadata without rendering additional pixels."""
    order = request["panel_order"]
    crops = record.get("crops")
    limit = (800 if request["presentation"] else 1600) // len(request["crops"]) - 24
    if (
        limit < 1
        or record.get("panel_order") != order
        or not isinstance(crops, list)
        or len(crops) != len(request["crops"])
    ):
        raise ProjectError("Comparison crop/layout binding changed")
    top, sheet_width = 0, 640
    for crop, box in zip(crops, request["crops"], strict=True):
        x0, y0, x1, y1 = box
        width, height = _review_panel_size(x1 - x0, y1 - y0, len(order), limit)
        expected = {
            "crop_xyxy": box,
            "displayed_dimensions_wh": [width, height],
            "scale_xy": [(x1 - x0) / width, (y1 - y0) / height],
            "native_origin_xy": [x0, y0],
            "files": {"overview": "comparison_RGB8_VIEW.jpg"},
            "display_reference_panel": "source",
            "panel_boxes_xyxy": {
                name: [index * width, top + 24, (index + 1) * width, top + 24 + height]
                for index, name in enumerate(order)
            },
        }
        if crop != expected:
            raise ProjectError("Comparison crop/transform binding changed")
        top += height + 24
        sheet_width = max(sheet_width, width * len(order))
    expected_presentation = None
    if request["presentation"] is not None:
        if presentation_metadata is None or presentation_dimensions is None:
            raise ProjectError("Comparison presentation geometry is missing")
        width, height = presentation_dimensions
        expected_presentation = dict(
            presentation_metadata,
            panel_box_xyxy=[0, top + 24, width, top + 24 + height],
            displayed_dimensions_wh=[width, height],
            output_to_display_scale_xy=[
                presentation_metadata["output_dimensions_wh"][0] / width,
                presentation_metadata["output_dimensions_wh"][1] / height,
            ],
            native_authoring_allowed=False,
        )
        top += 24 + height
        sheet_width = max(sheet_width, width)
    if record.get("presentation") != expected_presentation or record["dimensions_wh"] != [
        sheet_width,
        top,
    ]:
        raise ProjectError("Comparison presentation/display transform changed")


def _comparison_project_locked(
    project: Path,
    *,
    revision: str | None,
    crops: list[list[int]] | None,
    retain_native: bool,
    storage_config: StorageConfig | None,
    presentation: dict[str, Any] | None,
    expected_identity: dict[str, Any] | None,
) -> dict[str, Any]:
    from .background_light import read_active_background_light, saved_backgrounds
    from .effects import effects_stale, saved_shading, saved_spatial_fade
    from .operations import draft_digest, guidance_draft_digest

    bundle = validate_library_project(project, storage_config)
    state = read_project(project)
    revision = revision or state["working_revision"]
    if revision is None:
        raise ProjectError("No complete matte revision to compare")
    foreground, alpha, manifest = saved_layers(project, revision, state["developed_id"])
    source, _ = load_developed(project, state["developed_id"])
    width, height = source.shape[1], source.shape[0]
    if crops is None:
        crops = [
            c["crop_xyxy"]
            for c in _read_json(project, f"revisions/{revision}/review/manifest.json")["crops"]
        ]
    if not isinstance(crops, list) or not crops:
        raise ProjectError("Comparison crops must be nonempty native half-open boxes")
    crops = [coordinates(c, width, height, box=True) for c in crops]
    captured = {
        name: saved_asset(project, name).read_bytes()
        for name in (
            "state.json",
            "source.json",
            f"revisions/{revision}/manifest.json",
        )
    }
    inputs_digest = draft_digest(project)
    authoring_digest = guidance_draft_digest(project)
    raw_digest = digest(captured[f"revisions/{revision}/manifest.json"])
    if expected_identity is not None and any(
        (
            expected_identity.get("developed_id") != state["developed_id"],
            expected_identity.get("revision_manifest_sha256") != raw_digest,
            expected_identity.get("base_revision") != state["working_revision"],
            expected_identity.get("inputs_digest") != inputs_digest,
            expected_identity.get("authoring_digest") != authoring_digest,
        )
    ):
        raise ProjectError("Stale comparison viewer identity; reload current project")
    if presentation is not None:
        mode = presentation.get("mode") if isinstance(presentation, dict) else None
        settings_name = "margins" if mode == "add-margins" else "settings"
        if mode not in ("add-margins", "match-series") or set(presentation) != {
            "mode",
            "developed_id",
            "revision",
            "revision_manifest_sha256",
            settings_name,
        }:
            raise ProjectError("Invalid comparison presentation request")
        if (
            presentation["developed_id"],
            presentation["revision"],
            presentation["revision_manifest_sha256"],
        ) != (state["developed_id"], revision, raw_digest):
            raise ProjectError("Stale comparison presentation identity")
        # Canonical preview validation also normalizes settings before identity lookup.
        from .framing import validate_margins
        from .series_framing import validate_series_settings

        normalized = (
            validate_margins(presentation["margins"], (width, height)).to_dict()
            if mode == "add-margins"
            else validate_series_settings(presentation["settings"]).to_dict()
        )
        presentation = {**presentation, settings_name: normalized}
        if effects_stale(manifest):
            raise ProjectError("Stale enabled appearance cannot produce a presentation comparison")
    before_revision = None
    manifests = {revision: manifest}
    parent = _native_review_parent(project, manifest) if retain_native else None
    if parent is not None:
        before_revision = parent["revision"]
        manifests[before_revision] = parent
        captured[f"revisions/{before_revision}/manifest.json"] = saved_asset(
            project, f"revisions/{before_revision}/manifest.json"
        ).read_bytes()
    selected_directory = saved_asset(project, f"revisions/{revision}")
    selected_mist = saved_mist(
        project, selected_directory, manifest, effects_off=effects_stale(manifest)
    )
    selected_finish = load_result_finish(
        project, selected_directory, manifest, effects_off=effects_stale(manifest)
    )
    selected_cloud = saved_cloud(
        project, selected_directory, manifest, effects_off=effects_stale(manifest)
    )
    has_background = not effects_stale(manifest) and (
        "background" in manifest
        or read_active_background_light(project, selected_directory, manifest) is not None
        or pattern_visible(manifest.get("background_pattern", {}).get("settings"))
    )
    overview_dither = selected_cloud is not None or (
        has_background
        and (
            uses_backdrop_dither(manifest.get("background", {}).get("settings"))
            or pattern_visible(manifest.get("background_pattern", {}).get("settings"))
        )
    )
    native_dither = (
        retain_native
        and not effects_stale(manifest)
        and any(
            not effects_stale(item)
            and (
                uses_backdrop_dither(item.get("background", {}).get("settings"))
                or pattern_visible(item.get("background_pattern", {}).get("settings"))
                or cloud_visible(item.get("cloud", {}).get("settings"))
            )
            for item in manifests.values()
        )
    )
    request = {
        "encoding": "focused-comparison-jpeg-backdrop-dither-v3"
        if overview_dither
        else "focused-comparison-jpeg-v1",
        "native_evidence_encoding": "native-review-png-backdrop-dither-v2"
        if native_dither
        else "native-review-png-v1",
        "developed_id": state["developed_id"],
        "revision": revision,
        "before_revision": before_revision,
        "source_sha256": capture_sha256(json.loads(captured["source.json"])),
        "library": {
            key: json.loads(captured["source.json"])["library"][key]
            for key in ("photo_id", "folder_basename")
        }
        if bundle is not None
        else None,
        "appearance_stale_by_revision": {
            name: effects_stale(item) for name, item in manifests.items()
        },
        "input_sha256": {name: digest(raw) for name, raw in captured.items()},
        "inputs_digest": inputs_digest,
        "authoring_digest": authoring_digest,
        "source_dimensions_wh": [width, height],
        "crops": crops,
        "retain_native": retain_native,
        "panel_order": ["source", "black", "gray", "white", "alpha"]
        + (
            ["result"]
            if separate_result_panel(
                has_background or selected_cloud is not None,
                selected_mist,
                has_stars=not effects_stale(manifest)
                and "stars" in manifest
                and stars_active(manifest["stars"]["settings"]),
            )
            or result_finish_enabled(selected_finish)
            else []
        ),
        "presentation": presentation,
        "settings_by_revision": {
            name: _comparison_settings(project, name, item) for name, item in manifests.items()
        },
        "comparison_by_revision": {
            name: "base" if effects_stale(manifest) or effects_stale(item) else "selected"
            for name, item in manifests.items()
        },
    }
    if bundle is not None:
        assert storage_config is not None
        from .members import member_location

        photo_id = json.loads(captured["source.json"])["library"]["photo_id"]
        root = storage_config.destination / "Comparisons" / photo_id
        member = member_location(project, storage_config)
        if member is not None:
            _, kind, name = member
            root = root / kind / name
            request["member"] = {"kind": kind, "name": name}
    else:
        root = saved_asset(project, "reviews/comparisons")
    identity = digest(_json_bytes(request))
    with _directory(root, create=True):
        pass
    destination = root / f"{revision}-{identity}"

    def recheck() -> None:
        if validate_library_project(project, storage_config) != bundle:
            raise ProjectError("Comparison project ownership changed")
        if (
            any(
                saved_asset(project, name).read_bytes() != value for name, value in captured.items()
            )
            or inputs_digest != draft_digest(project)
            or authoring_digest != guidance_draft_digest(project)
        ):
            raise ProjectError("Stale comparison inputs changed during generation")
        saved_layers(project, revision, state["developed_id"])

    def response(record: dict[str, Any], *, reused: bool) -> dict[str, Any]:
        result = {
            "revision": revision,
            "comparison_manifest_file": str(destination / "manifest.json"),
            "reused": reused,
        }
        if record["native_evidence"] is not None:
            result["native_manifest_file"] = str(
                project / record["native_evidence"]["after"]["manifest_file"]
            )
        return result

    def confirm_durability(record: dict[str, Any]) -> None:
        _validate_comparison_native(project, destination, record, request)
        native_directories = [
            saved_asset(project, binding["manifest_file"]).parent
            for binding in (record["native_evidence"] or {}).values()
            if binding is not None
        ]
        # Identical native reuse does not resync a previous rename's parent.
        # Confirm every bound dependency before confirming the comparison parent.
        try:
            for directory in native_directories:
                _sync_directory(directory.parent)
            _sync_directory(destination.parent)
        except OSError as error:
            retained = "; ".join(map(str, native_directories)) or "none requested"
            raise ProjectError(
                f"Comparison completion unconfirmed at {destination}; "
                f"native evidence retained at {retained}; publication durability unconfirmed. "
                f"Preserve these paths and retry the identical comparison: {error}"
            ) from error
        _validate_comparison_native(project, destination, record, request)

    if destination.exists() or destination.is_symlink():
        record = _validate_comparison_bundle(project, destination, request)
        recheck()
        confirm_durability(record)
        recheck()
        return response(record, reused=True)
    if not effects_stale(manifest) and (retain_native or presentation is not None):
        selected_stars = manifest.get("stars")
        evidence_rows = (
            [None if effects_stale(item) else item.get("stars") for item in manifests.values()]
            if retain_native
            else []
        )
        presentation_visits = (
            preflight_presentation_stars_visits(
                alpha,
                selected_stars["settings"],
                presentation,
                algorithm=selected_stars["algorithm"],
            )
            if presentation is not None and selected_stars is not None
            else 0
        )
        preflight_stars_review_product(
            crops, selected_stars, *evidence_rows, presentation_visits=presentation_visits
        )
    check_space(
        project,
        source.nbytes * 30
        + sum((c[2] - c[0]) * (c[3] - c[1]) for c in crops) * 32
        + (
            pattern_resource_bytes(source.shape[1], source.shape[0])
            if "background_pattern" in manifest
            else 0
        )
        + (
            cloud_resource_bytes(source.shape[1], source.shape[0])
            if selected_cloud is not None
            else 0
        )
        + 16 * 1024**2,
    )
    stage = Path(tempfile.mkdtemp(prefix=".comparison-", dir=root))
    output = stage / "bundle"
    output.mkdir()
    weight, opacity = saved_shading(project, revision, alpha, manifest)
    spatial = saved_spatial_fade(project, revision, alpha, manifest)
    base_background, background = (
        (None, None)
        if effects_stale(manifest)
        else saved_backgrounds(project, saved_asset(project, f"revisions/{revision}"), manifest)
    )
    pattern = saved_pattern(project, selected_directory, manifest, off=effects_stale(manifest))
    target = (
        base_background
        if base_background is not None
        else np.zeros_like(foreground)
        if spatial is not None
        else None
    )
    overview = write_revision_overview(
        stage / "review",
        source,
        foreground,
        alpha,
        developed_id=state["developed_id"],
        revision=revision,
        crops=crops,
        weight16=weight,
        opacity=opacity,
        background16=background,
        display_background16=display_background(background, pattern),
        spatial_fade=spatial,
        fade_background16=target,
        label_rows=True,
        height_limit=800 if presentation else 1600,
        row_label="BASE comparison - stale appearance OFF"
        if effects_stale(manifest)
        else "Comparison",
        mist=selected_mist,
        finish=selected_finish,
        cloud=selected_cloud,
        stars=load_native_stars(
            project,
            selected_directory,
            manifest,
            alpha16=alpha,
            crops=crops,
            extra_result_panel=None
            if separate_result_panel(has_background or selected_cloud is not None, selected_mist)
            or result_finish_enabled(selected_finish)
            else "overview",
            effects_off=effects_stale(manifest),
            retained_bytes=source.nbytes + foreground.nbytes,
        ),
        dither_background=overview_dither,
    )
    intermediate_directories = {path: path.lstat() for path in (stage, stage / "review")}
    intermediate_files = {
        path: (path.lstat(), digest(_read_regular(path.parent, path.name, 16 * 1024**2)))
        for path in (stage / "preview.jpg", stage / "review/manifest.json")
    }
    presentation_record = None
    presentation_metadata = None
    presentation_dimensions = None
    with Image.open(stage / "preview.jpg") as native_sheet:
        sheet = native_sheet.copy()
    if presentation is not None:
        pixels, presentation_metadata = render_presentation_preview(
            project, revision, state["developed_id"], manifest, presentation
        )
        panel = Image.fromarray(pixels)
        panel.thumbnail((1600, 776), Image.Resampling.LANCZOS)
        presentation_dimensions = panel.size
        combined = Image.new(
            "RGB", (max(sheet.width, panel.width), sheet.height + panel.height + 24)
        )
        combined.paste(sheet, (0, 0))
        ImageDraw.Draw(combined).text(
            (4, sheet.height + 4),
            "Presentation RGB8 approximation - not native inspection evidence",
            fill="white",
        )
        top = sheet.height + 24
        combined.paste(panel, (0, top))
        presentation_record = dict(
            presentation_metadata,
            panel_box_xyxy=[0, top, panel.width, top + panel.height],
            displayed_dimensions_wh=list(panel.size),
            output_to_display_scale_xy=[
                presentation_metadata["output_dimensions_wh"][0] / panel.width,
                presentation_metadata["output_dimensions_wh"][1] / panel.height,
            ],
            native_authoring_allowed=False,
        )
        sheet.close()
        panel.close()
        sheet = combined
    from .ingest import srgb_profile

    try:
        sheet.save(
            output / "comparison_RGB8_VIEW.jpg",
            quality=BACKDROP_JPEG_QUALITY if overview_dither else 85,
            optimize=True,
            icc_profile=srgb_profile(),
        )
        dimensions = list(sheet.size)
    finally:
        sheet.close()
    for crop in overview["crops"]:
        crop["files"] = {"overview": "comparison_RGB8_VIEW.jpg"}
    evidence = None
    try:
        if retain_native:
            recheck()
            native = _review_project_locked(project, revision=revision, crops=crops)
            after_name = str(Path(native["manifest_file"]).relative_to(project))
            after = _native_review_record(project, after_name)
            before_name = after["assets"]["before_manifest"]
            evidence = {
                "after": _comparison_native_binding(project, after_name),
                "before": _comparison_native_binding(project, before_name) if before_name else None,
            }
        record = {
            "schema_version": 2,
            "kind": "comparison",
            "native_authoring_allowed": False,
            "identity_sha256": identity,
            "request": request,
            "dimensions_wh": dimensions,
            "label": COMPARISON_LABEL,
            "crops": overview["crops"],
            "panel_order": overview["panel_order"],
            "presentation": presentation_record,
            "native_evidence": evidence,
            "files": {
                "comparison_RGB8_VIEW.jpg": digest(
                    (output / "comparison_RGB8_VIEW.jpg").read_bytes()
                )
            },
        }
        (output / "manifest.json").write_bytes(_json_bytes(record))
        recheck()
        _validate_comparison_layout(record, request, presentation_metadata, presentation_dimensions)
        _validate_comparison_native(project, destination, record, request)
        if destination.exists() or destination.is_symlink():
            raise ProjectError(
                f"Comparison appeared during generation; preserved at {destination}; native evidence and staging retained at {stage}"
            )
        publish_artifacts(output, destination)
        confirm_durability(record)
        recheck()
    except (OSError, ValueError, KeyError, TypeError, ProjectError) as error:
        retained = (
            "; ".join(
                str(project / binding["manifest_file"]) for binding in evidence.values() if binding
            )
            if evidence is not None
            else str(project / "reviews" / revision)
            + (f"; {project / 'reviews' / before_revision}" if before_revision else "")
            if retain_native
            else "none requested"
        )
        raise ProjectError(
            f"Comparison completion unconfirmed at {destination}; native evidence retained at {retained}; "
            f"staging preserved at {stage}: {error}"
        ) from error
    # Publication and its final input check succeeded. Only this call's unchanged
    # reduced intermediates are expendable; never collect another attempt's stage.
    try:
        with (
            _directory(root) as root_descriptor,
            _directory(stage) as stage_descriptor,
            _directory(stage / "review") as review_descriptor,
        ):
            if set(os.listdir(stage_descriptor)) != {"preview.jpg", "review"} or set(
                os.listdir(review_descriptor)
            ) != {"manifest.json"}:
                raise ProjectError("Unexpected comparison stage contents; preserved for inspection")
            for path, original in intermediate_directories.items():
                if not os.path.samestat(path.lstat(), original):
                    raise ProjectError("Comparison stage directory was replaced; preserved")
            for path, (original, checksum) in intermediate_files.items():
                current = path.lstat()
                if (
                    not os.path.samestat(current, original)
                    or current.st_mode != original.st_mode
                    or digest(_read_regular(path.parent, path.name, 16 * 1024**2)) != checksum
                ):
                    raise ProjectError("Comparison intermediate changed; preserved for inspection")
            os.unlink("manifest.json", dir_fd=review_descriptor)
            os.rmdir("review", dir_fd=stage_descriptor)
            os.unlink("preview.jpg", dir_fd=stage_descriptor)
            os.rmdir(stage.name, dir_fd=root_descriptor)
    except (OSError, ProjectError) as error:
        raise ProjectError(
            f"Comparison is durably published at {destination}, but intermediate stage cleanup "
            f"failed at {stage}; inspect remaining stage files: {error}"
        ) from error
    return response(record, reused=False)


def _native_review_record(project: Path, manifest_name: str) -> dict[str, Any]:
    """Validate real native pixels, not merely a self-consistent record hash."""
    from .operations import _input_file

    path = _input_file(project, manifest_name)
    raw = _read_regular(path.parent, path.name, 16 * 1024**2)
    record = json.loads(raw)
    if (
        not isinstance(record, dict)
        or record.get("schema_version") != 2
        or record.get("overview", False) is not False
        or record.get("kind") not in (None, "native-evidence")
        or record.get("native_authoring_allowed", True) is not True
        or not isinstance(record.get("crops"), list)
        or not record["crops"]
        or not isinstance(record.get("view_files"), dict)
    ):
        raise ProjectError(
            "Native inspection evidence required; reduced/presentation records cannot authorize edits"
        )
    revision = record.get("revision")
    if not isinstance(revision, str) or re.fullmatch(r"rev-\d+", revision) is None:
        raise ProjectError("Invalid native evidence revision")
    revision_raw = saved_asset(project, f"revisions/{revision}/manifest.json").read_bytes()
    key = digest(_json_bytes({"review": record, "manifest": digest(revision_raw)}))
    if path != saved_asset(project, f"reviews/{revision}/{key}/manifest.json"):
        raise ProjectError("Invalid or changed immutable native review manifest path")
    source, _ = load_developed(project, record["developed_id"])
    height, width = source.shape[:2]
    del source
    names = {
        "source_RGB8_VIEW",
        "black_RGB8_VIEW",
        "gray_RGB8_VIEW",
        "white_RGB8_VIEW",
        "alpha8_VIEW",
    }
    order = record.get("panel_order")
    standard_order = ["source", "black", "gray", "white", "alpha"]
    if order not in (standard_order, standard_order + ["result"]):
        raise ProjectError("Invalid native panel order")
    if "result" in order:
        names.add("result_RGB8_VIEW")
    referenced = set()
    for crop in record["crops"]:
        if not isinstance(crop, dict):
            raise ProjectError("Invalid native crop record")
        x0, y0, x1, y1 = coordinates(crop.get("crop_xyxy"), width, height, box=True)
        if (
            crop.get("native_origin_xy") != [x0, y0]
            or crop.get("displayed_dimensions_wh") != [x1 - x0, y1 - y0]
            or crop.get("scale_xy") != [1, 1]
            or not isinstance(crop.get("files"), dict)
            or set(crop["files"]) != names
        ):
            raise ProjectError(
                "Native inspection requires matching original crop dimensions, views and scale"
            )
        crop_filenames: set[str] = set()
        for name in crop["files"].values():
            if (
                not isinstance(name, str)
                or Path(name).name != name
                or name not in record["view_files"]
            ):
                raise ProjectError("Invalid native crop file binding")
            if name in crop_filenames:
                raise ProjectError("Native crop views must use distinct files")
            crop_filenames.add(name)
            pixels = _read_regular(path.parent, name, (x1 - x0) * (y1 - y0) * 4 + 1024**2)
            if digest(pixels) != record["view_files"][name]:
                raise ProjectError("Stale inspected crop asset")
            with Image.open(io.BytesIO(pixels), formats=("PNG",)) as image:
                if image.mode != "RGB" or image.size != (x1 - x0, y1 - y0):
                    raise ProjectError("Native PNG mode/dimensions do not match inspected crop")
                image.load()
            referenced.add(name)
    expected = set(record["view_files"]) | {"manifest.json"}
    if not referenced or {p.name for p in path.parent.iterdir()} != expected:
        raise ProjectError("Incomplete native evidence members")
    for name, checksum in record["view_files"].items():
        if not isinstance(name, str) or Path(name).name != name:
            raise ProjectError("Invalid native evidence member")
        # The contact sheet is a viewing artifact; crop PNGs above own native geometry.
        member = saved_asset(project, str((path.parent / name).relative_to(project)))
        if not member.is_file() or member.is_symlink() or digest(member.read_bytes()) != checksum:
            raise ProjectError("Stale inspected crop asset")
    if path.read_bytes() != raw:
        raise ProjectError("Native evidence changed while validating")
    return record


# Immutable review events are advisory history, never project revision/acceptance pointers.
def _cycle_events(project: Path, cycle_id: Any) -> tuple[dict[str, Any], str]:
    if not isinstance(cycle_id, str) or re.fullmatch(r"review-[a-f0-9]{32}", cycle_id) is None:
        raise ProjectError("Invalid assisted review cycle identity")
    directory = saved_asset(project, f"requests/{cycle_id}")
    files = sorted(directory.glob("*.json"))
    if not files or len(files) > 7:
        raise ProjectError("Missing or invalid assisted review history")
    previous = None
    prior = None
    reservations = set()
    for index, path in enumerate(files):
        data = saved_asset(project, f"requests/{cycle_id}/{path.name}").read_bytes()
        if path.name != f"{index:03d}-{digest(data)}.json":
            raise ProjectError("Assisted review history event integrity mismatch")
        record = json.loads(data)
        if (
            not isinstance(record, dict)
            or record.get("cycle_id") != cycle_id
            or record.get("event_index") != index
            or record.get("previous_sha256") != previous
            or record.get("schema_version") != 2
            or record.get("status") != "review_needed"
            or type(record.get("attempts")) is not int
        ):
            raise ProjectError("Invalid assisted review event")
        event = record.get("event")
        request = record.get("request")
        if not isinstance(request, dict):
            raise ProjectError("Invalid assisted review event request")
        if prior is None:
            valid = (
                event == "start"
                and request.get("action") == "start"
                and record.get("attempts") == 0
                and record.get("phase") == "ready"
                and record.get("stop_reason") is None
                and record.get("best_revision")
                == record.get("last_revision")
                == request.get("base_revision")
                and record.get("developed_id") == request.get("developed_id")
                and record.get("user_request") == request.get("user_request")
            )
        else:
            valid = prior["phase"] != "stopped" and all(
                record.get(k) == prior.get(k)
                for k in ("developed_id", "user_request", "schema_version", "cycle_id", "status")
            )
            if event == "reserve":
                checksum = digest(_json_bytes(request))
                valid = (
                    valid
                    and prior["phase"] == "ready"
                    and prior["attempts"] < 2
                    and record.get("phase") == "awaiting_assessment"
                    and record["attempts"] == prior["attempts"] + 1
                    and record.get("operation_sha256") == checksum
                    and request.get("kind") == "repair"
                    and request.get("assisted_review", {}).get("cycle_id") == cycle_id
                    and record.get("stop_reason") is None
                    and all(
                        record.get(k) == prior.get(k) for k in ("best_revision", "last_revision")
                    )
                )
                reservations.add(checksum)
            elif event == "assess":
                outcome = record.get("outcome")
                expected_outcome = (
                    "no_progress"
                    if record.get("unchanged_alpha") is True
                    and request.get("outcome") == "improved"
                    else request.get("outcome")
                )
                stop = (
                    outcome
                    if outcome != "improved"
                    else "attempt_budget_exhausted"
                    if prior["attempts"] == 2
                    else None
                )
                result = record.get("result", {})
                valid = (
                    valid
                    and prior["phase"] == "awaiting_assessment"
                    and request.get("action") == "assess"
                    and outcome == expected_outcome
                    and outcome
                    in {
                        "improved",
                        "no_progress",
                        "regression",
                        "ambiguous",
                        "missing_source_evidence",
                        "user_decision",
                    }
                    and record.get("phase") == ("stopped" if stop else "ready")
                    and record.get("stop_reason") == stop
                    and record["attempts"] == prior["attempts"]
                    and record.get("operation_sha256") == prior.get("operation_sha256")
                    and record.get("last_revision")
                    == result.get("revision")
                    == request.get("base_revision")
                    and record.get("best_revision")
                    == (result.get("revision") if outcome == "improved" else prior["best_revision"])
                )
            elif event == "stop":
                valid = (
                    valid
                    and record.get("phase") == "stopped"
                    and bool(record.get("stop_reason"))
                    and record["attempts"] == prior["attempts"]
                    and all(
                        record.get(k) == prior.get(k)
                        for k in ("best_revision", "last_revision", "operation_sha256")
                    )
                )
            else:
                valid = False
        if not valid:
            raise ProjectError("Invalid assisted review history transition")
        previous = digest(data)
        prior = record
    from .operations import retained_assisted_requests

    if not retained_assisted_requests(project, cycle_id) <= reservations:
        raise ProjectError("Truncated assisted review history: retained repair reservation missing")
    if previous is None:
        raise ProjectError("Missing assisted review history events")
    return record, previous


def _cycle_record(project: Path, cycle_id: Any) -> dict[str, Any]:
    record, terminal = _cycle_events(project, cycle_id)
    anchor = saved_asset(project, f"requests/{cycle_id}/head.sha256")
    if not anchor.is_file() or anchor.read_bytes() != (terminal + "\n").encode():
        raise ProjectError("Assisted review history anchor mismatch; preserve and inspect history")
    return record


def _save_cycle(
    project: Path, record: dict[str, Any], event: str, **changes: Any
) -> dict[str, Any]:
    from .operations import draft_digest

    state_bytes = saved_asset(project, "state.json").read_bytes()
    inputs = draft_digest(project)
    old = _json_bytes(record)
    anchor = saved_asset(project, f"requests/{record['cycle_id']}/head.sha256")
    anchor_before = anchor.read_bytes()
    index = record["event_index"] + 1
    updated = dict(record, **changes)
    updated.update(event=event, event_index=index, previous_sha256=digest(old))
    path = saved_asset(
        project, f"requests/{record['cycle_id']}/{index:03d}-{digest(_json_bytes(updated))}.json"
    )

    def recheck():
        if (
            state_bytes != saved_asset(project, "state.json").read_bytes()
            or inputs != draft_digest(project)
            or _cycle_record(project, record["cycle_id"]) != record
        ):
            raise ProjectError("Stale assisted review history")

    check_space(project, len(_json_bytes(updated)) + 1024**2)
    _atomic_json(path, updated, replace_existing=False, validate_before_replace=recheck)

    def recheck_anchor():
        current, terminal = _cycle_events(project, record["cycle_id"])
        if (
            state_bytes != saved_asset(project, "state.json").read_bytes()
            or inputs != draft_digest(project)
            or anchor.read_bytes() != anchor_before
            or current != updated
            or terminal != digest(_json_bytes(updated))
        ):
            raise ProjectError("Stale assisted review history anchor publication")

    # Event first, then its integrity anchor. Either partial state fails closed on reopen.
    _atomic_bytes(
        anchor,
        (digest(_json_bytes(updated)) + "\n").encode(),
        validate_before_replace=recheck_anchor,
    )
    return updated


def _identity(project: Path, request: dict[str, Any]) -> dict[str, Any]:
    from .operations import _reject_pending_guidance, draft_digest

    state = read_project(project)
    _reject_pending_guidance(project)
    if (
        request.get("developed_id") != state["developed_id"]
        or request.get("base_revision") != state["working_revision"]
        or request.get("inputs_digest") != draft_digest(project)
    ):
        raise ProjectError("Stale assisted review identity or draft")
    return state


def review_cycle(
    project: Path, request: dict[str, Any], *, storage_config: StorageConfig | None = None
) -> dict[str, Any]:
    """Record explicit cycle/visual dispositions under the canonical project writer lock."""
    from .collection_context import validate_edit_target

    project = _root(project)
    validate_edit_target(project, storage_config)
    try:
        with project_lock(project):
            if (
                not isinstance(request, dict)
                or type(request.get("schema_version")) is not int
                or request["schema_version"] != 2
            ):
                raise ProjectError("Invalid schema-2 review cycle request")
            request = json.loads(_json_bytes(request))
            action = request.get("action")
            if not isinstance(action, str):
                raise ProjectError("Invalid review cycle action")
            common = {"schema_version", "action", "developed_id", "base_revision", "inputs_digest"}
            fields = {
                "start": {"user_request"},
                "assess": {"cycle_id", "outcome", "comparison"},
                "stop": {"cycle_id", "reason"},
                "status": {"cycle_id"},
            }
            expected = (
                {"schema_version", "action"} if action == "status" else common
            ) | fields.get(action, set())
            if action not in fields or set(request) != expected:
                raise ProjectError("Unknown or invalid review cycle action")
            if action == "status":
                return _cycle_record(project, request["cycle_id"])
            state = _identity(project, request)
            if action == "start":
                _text(request["user_request"], "explicit user request")
                saved_layers(project, state["working_revision"], state["developed_id"])
                check_space(project, 1024**2)
                cycle_id = f"review-{uuid.uuid4().hex}"
                directory = saved_asset(project, f"requests/{cycle_id}")
                directory.mkdir(parents=True)
                record = {
                    "schema_version": 2,
                    "cycle_id": cycle_id,
                    "developed_id": state["developed_id"],
                    "user_request": request["user_request"],
                    "event_index": 0,
                    "previous_sha256": None,
                    "event": "start",
                    "attempts": 0,
                    "phase": "ready",
                    "stop_reason": None,
                    "best_revision": state["working_revision"],
                    "last_revision": state["working_revision"],
                    "status": "review_needed",
                    "request": request,
                }

                def recheck_start():
                    _identity(project, request)

                _atomic_json(
                    directory / f"000-{digest(_json_bytes(record))}.json",
                    record,
                    replace_existing=False,
                    validate_before_replace=recheck_start,
                )

                def recheck_initial_anchor():
                    _identity(project, request)
                    current, terminal = _cycle_events(project, cycle_id)
                    if current != record or terminal != digest(_json_bytes(record)):
                        raise ProjectError("Stale initial assisted review history")

                _atomic_bytes(
                    directory / "head.sha256",
                    (digest(_json_bytes(record)) + "\n").encode(),
                    replace_existing=False,
                    validate_before_replace=recheck_initial_anchor,
                )
                return record
            record = _cycle_record(project, request["cycle_id"])
            if record["developed_id"] != state["developed_id"] or record["phase"] == "stopped":
                raise ProjectError("Assisted review cycle stopped or belongs to another master")
            if action == "stop":
                _text(request["reason"], "stop reason")
                return _save_cycle(
                    project,
                    record,
                    "stop",
                    phase="stopped",
                    stop_reason=request["reason"],
                    request=request,
                )
            if record["phase"] != "awaiting_assessment":
                raise ProjectError("No pending assisted repair assessment")
            outcomes = {
                "improved",
                "no_progress",
                "regression",
                "ambiguous",
                "missing_source_evidence",
                "user_decision",
            }
            if request["outcome"] not in outcomes:
                raise ProjectError("Unknown source comparison disposition")
            _text(request["comparison"], "source comparison")
            revision = state["working_revision"]
            _foreground, alpha, manifest = saved_layers(project, revision, state["developed_id"])
            prefix = f"revisions/{revision}"
            operation = _read_json(project, f"{prefix}/request.json")
            if (
                manifest["kind"] != "repair"
                or digest(_json_bytes(operation)) != record["operation_sha256"]
            ):
                raise ProjectError(
                    "Pending assisted request has no matching complete current repair"
                )
            parent = operation["base_revision"]
            from .repair import scalar16

            parent_alpha = scalar16(saved_asset(project, f"revisions/{parent}/base_alpha16.png"))
            overview = _read_json(project, f"{prefix}/review/manifest.json")
            native = _review_project_locked(
                project, revision=revision, crops=[c["crop_xyxy"] for c in overview["crops"]]
            )
            after_name = str(Path(native["manifest_file"]).relative_to(project))
            after = _read_json(project, after_name)
            before_name = after["assets"]["before_manifest"]
            before = _read_json(project, before_name)
            from .repair import prepared_parent_layers

            before_parent = read_revision(project, parent, state["developed_id"])
            if before_parent["kind"] == "prepare":
                before_parent = prepared_parent_layers(project, parent, state["developed_id"])
            if (
                [c["crop_xyxy"] for c in before["crops"]]
                != [c["crop_xyxy"] for c in after["crops"]]
                or before["developed_id"] != after["developed_id"]
                or before["revision"] != before_parent["revision"]
                or after["revision"] != revision
            ):
                raise ProjectError("Mismatched native before/after review")
            outcome = request["outcome"]
            unchanged = np.array_equal(alpha, parent_alpha)
            if unchanged and outcome == "improved":
                outcome = "no_progress"
            stop = (
                outcome
                if outcome != "improved"
                else "attempt_budget_exhausted"
                if record["attempts"] == 2
                else None
            )
            # This is recorded source-based judgement, not a calibrated numerical quality score.
            return _save_cycle(
                project,
                record,
                "assess",
                phase="stopped" if stop else "ready",
                stop_reason=stop,
                best_revision=revision if outcome == "improved" else record["best_revision"],
                last_revision=revision,
                outcome=outcome,
                unchanged_alpha=unchanged,
                comparison=request["comparison"],
                result=_read_json(project, f"{prefix}/result.json"),
                before_manifest=before_name,
                after_manifest=after_name,
                request=request,
            )
    except (ValueError, KeyError, TypeError) as error:
        if isinstance(error, ProjectError):
            raise
        raise ProjectError(f"Invalid assisted review: {error}") from error


def _text(value: Any, label: str) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > 8000:
        raise ProjectError(f"Missing or invalid {label}")


def validate_assisted(
    project: Path, operation: dict[str, Any], *, resuming: bool = False
) -> dict[str, Any]:
    """Validate advisory evidence and chain; callers already hold the project lock."""
    envelope = operation["assisted_review"]
    if (
        operation["kind"] not in {"prepare", "repair"}
        or not isinstance(envelope, dict)
        or set(envelope) != {"cycle_id", "review_manifest_file", "defect"}
    ):
        raise ProjectError("Invalid assisted proposal; only prepare/alpha repair available")
    record = _cycle_record(project, envelope["cycle_id"])
    if record["phase"] == "stopped":
        raise ProjectError("Assisted cycle stopped; two-attempt budget exhausted")
    if resuming:
        if record["phase"] != "awaiting_assessment" or record.get("operation_sha256") != digest(
            _json_bytes(operation)
        ):
            raise ProjectError("Resume must reuse the pending assisted repair attempt")
        return record
    if record["phase"] != "ready":
        raise ProjectError("Pending assisted assessment required before another operation")
    if record["attempts"] >= 2:
        raise ProjectError("Assisted two-attempt budget exhausted")
    state = _identity(project, operation)
    if state["developed_id"] != record["developed_id"]:
        raise ProjectError("Assisted cycle master differs")
    # Preparation may add guides, but a manual/new completed result cannot silently join this cycle.
    ancestor = state["working_revision"]
    while ancestor != record["last_revision"]:
        manifest = read_revision(project, ancestor, state["developed_id"])
        if manifest["kind"] != "prepare":
            raise ProjectError("Stale assisted cycle candidate; explicitly start a new review")
        ancestor = manifest["parent"]
    defect = envelope["defect"]
    keys = {
        "id",
        "classification",
        "location_xyxy",
        "source_evidence",
        "likely_cause",
        "uncertainty",
        "source_resolved",
    }
    if not isinstance(defect, dict) or set(defect) != keys:
        raise ProjectError("Invalid concrete source-visible defect")
    if (
        defect["classification"] in {"color", "shading", "user_decision"}
        or defect["source_resolved"] is False
        or isinstance(defect["source_evidence"], str)
        and not defect["source_evidence"].strip()
    ):
        _save_cycle(
            project,
            record,
            "stop",
            phase="stopped",
            stop_reason="unresolved_source_or_user_decision",
            request=operation,
        )
        raise ProjectError("Unresolved source or user decision; automatic cycle stopped")
    for name in ("id", "source_evidence", "likely_cause", "uncertainty"):
        _text(defect[name], name)
    if defect["classification"] != "alpha" or defect["source_resolved"] is not True:
        raise ProjectError("Unresolved/user-decision defect; color/shading effects unavailable")
    source, _ = load_developed(project, state["developed_id"])
    height, width = source.shape[:2]
    location = coordinates(defect["location_xyxy"], width, height, box=True)
    reviewed = _native_review_record(project, envelope["review_manifest_file"])
    expected_revision = read_revision(project, record["last_revision"], state["developed_id"])
    if (
        reviewed.get("developed_id") != state["developed_id"]
        or reviewed.get("revision") != record["last_revision"]
        or reviewed.get("revision_inputs_digest") != expected_revision["draft_digest"]
        or reviewed.get("inputs_digest") != expected_revision["draft_digest"]
        or reviewed.get("stale_labels") != []
    ):
        raise ProjectError("Stale assisted source review manifest")
    x0, y0, x1, y1 = location
    if not any(
        c["crop_xyxy"][0] <= x0
        and c["crop_xyxy"][1] <= y0
        and c["crop_xyxy"][2] >= x1
        and c["crop_xyxy"][3] >= y1
        for c in reviewed["crops"]
    ):
        raise ProjectError("Defect outside inspected native crop")
    if operation["kind"] == "repair":
        sx0, sy0, sx1, sy1 = coordinates(operation["scope_xyxy"], width, height, box=True)
        if not (sx0 <= x0 < x1 <= sx1 and sy0 <= y0 < y1 <= sy1):
            raise ProjectError("Defect outside repair scope")
    return record


def reserve_assisted(project: Path, operation: dict[str, Any], *, resuming: bool) -> None:
    if "assisted_review" not in operation:
        return
    record = validate_assisted(project, operation, resuming=resuming)
    if not resuming:
        _save_cycle(
            project,
            record,
            "reserve",
            attempts=record["attempts"] + 1,
            phase="awaiting_assessment",
            operation_sha256=digest(_json_bytes(operation)),
            request=operation,
        )
