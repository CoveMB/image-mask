"""Read the native editable companion and replay its bound finishing operands."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import tifffile

from .assets import open_mask_pixels
from .background_light import combine_background_light
from .background_pattern import PatternOperands, display_background
from .cloud import CloudOperands
from .export import (
    RESULT_FINISH_EXPORT_VERSION,
    _check_flat_delivery,
    _file_digest,
    _member_signature,
    _pixel_digest,
    compose_native_result,
    read_rgb16,
)
from .framing import frame_result, validate_margins, validate_presentation_size
from .mist import MistOperands, validate_mist_area
from .previews import _read_regular
from .project import ProjectError, _json_bytes, digest
from .result_finish import (
    FinishEffectOperands,
    ResultFinish,
    SurfaceOperands,
    finish_resource_bytes,
)
from .series_framing import (
    compute_series_layout,
    render_series,
    series_sampling_plan,
    validate_series_settings,
)
from .spatial_fade import SpatialFadeOperands
from .stars import StarsOperands, make_star_catalog, stars_active
from .surface_material import material_pyramid_bytes, read_surface_material


def _receipt(directory: Path) -> tuple[dict[str, Any], str]:
    raw = _read_regular(directory, "manifest.json", 2**20)
    record = json.loads(raw)
    if (
        not isinstance(record, dict)
        or _json_bytes(record) != raw
        or record.get("export_version") != RESULT_FINISH_EXPORT_VERSION
    ):
        raise ProjectError("Invalid Result finishing delivery manifest")
    identity = {
        key: value
        for key, value in record.items()
        if key not in {"files", "editable_companion", "identity_sha256"}
    }
    if record["identity_sha256"] != digest(_json_bytes(identity)):
        raise ProjectError("Result finishing delivery identity differs from its request")
    _check_flat_delivery(directory, {*record["files"], "manifest.json"})
    return record, digest(raw)


def replay_result_finish(directory: Path, native_directory: Path | None) -> np.ndarray:
    try:
        return _replay_result_finish(directory, native_directory)
    except (KeyError, OSError, TypeError, ValueError) as error:
        raise ProjectError(f"Invalid Result finishing delivery: {error}") from error


def _replay_result_finish(directory: Path, native_directory: Path | None) -> np.ndarray:
    record, primary_checksum = _receipt(directory)
    if "editable" not in record["requested_variants"]:
        raise ProjectError("Result finishing replay requires an editable delivery")
    if record["mode"] == "native":
        if native_directory is not None and native_directory != directory:
            raise ProjectError("Native Result finishing delivery is its own editable companion")
        native_directory = directory
        native = record
        native_checksum = primary_checksum
    else:
        if native_directory is None:
            raise ProjectError("Supply the original native editable companion directory")
        native, native_checksum = _receipt(native_directory)
        attachment = record["editable_companion"]
        if (
            native["mode"] != "native"
            or attachment["manifest_sha256"] != native_checksum
            or record["editable_companion_request"]["identity_sha256"] != native["identity_sha256"]
            or attachment["files_sha256"]
            != {name: entry["sha256"] for name, entry in native["files"].items()}
        ):
            raise ProjectError("Result finishing native companion binding mismatch")
    binding = native["result_finish"]
    if {k: v for k, v in binding.items() if k != "sampling"} != {
        k: v for k, v in record["result_finish"].items() if k != "sampling"
    }:
        raise ProjectError("Result finishing operands differ between companion and presentation")
    native_size = validate_presentation_size(tuple(binding["sampling"]["native_dimensions_wh"]))
    output_size = validate_presentation_size(tuple(record["output_dimensions_wh"]))
    hashes = binding["native_operands_sha256"]
    signatures = {}
    for name, checksum in hashes.items():
        if name not in native["files"] or native["files"][name]["sha256"] != checksum:
            raise ProjectError(f"Missing bound Result finishing operand: {name}")
        path = native_directory / name
        signatures[name] = _member_signature(path)
        if _file_digest(path) != checksum:
            raise ProjectError(f"Result finishing operand differs from the frozen request: {name}")

    def rgb(name: str) -> np.ndarray:
        if name not in signatures:
            raise ProjectError(f"Missing frozen Result finishing operand: {name}")
        path = native_directory / name
        with tifffile.TiffFile(path) as image:
            if image.pages[0].shape != (*native_size[::-1], 3):
                raise ProjectError(f"Invalid replay operand dimensions: {name}")
        return read_rgb16(path)

    def plane(name: str, *, categorical: bool = False) -> np.ndarray:
        if name not in signatures:
            raise ProjectError(f"Missing frozen Result finishing operand: {name}")
        with open_mask_pixels(native_directory / name) as image:
            if image.size != native_size:
                raise ProjectError(f"Invalid replay operand dimensions: {name}")
            return (
                np.asarray(image.convert("L")) != 0
                if categorical
                else np.array(image, dtype=np.uint16)
            )

    def settings(name: str) -> Any:
        if name not in signatures:
            raise ProjectError(f"Missing frozen Result finishing operand: {name}")
        return json.loads(_read_regular(native_directory, name, 2_000_000))

    areas = {
        kind: validate_mist_area(
            settings(f"{kind}_area.json"), native["developed_id"], *native_size
        )
        for kind in binding["effects"]
    }
    material_size = binding.get("material_dimensions_wh")
    projected = record["mode"] in {"match-series", "saved-placement"}
    extra = finish_resource_bytes(
        native_size,
        output_size,
        retained_material_bytes=0
        if material_size is None
        else 9 * 2**20 + 2 * material_size[0] * material_size[1],
        pyramid_bytes=0 if material_size is None else material_pyramid_bytes(tuple(material_size)),
        rebuild_clear=projected and any(area["regions"] for area in areas.values()),
        projected=projected,
    )
    if (
        28 * (native_size[0] * native_size[1]) + 6 * (output_size[0] * output_size[1]) + extra
        > 2**31
    ):
        raise ProjectError("Detached Result finishing exceeds the 2 GiB render estimate")
    foreground_path = native_directory / "foreground_rgb16.tif"
    signatures[foreground_path.name] = _member_signature(foreground_path)
    foreground = rgb(foreground_path.name)
    if _pixel_digest(foreground) != binding["foreground_pixel_sha256"]:
        raise ProjectError("Pre-finish foreground differs from the frozen request")

    protection = plane("result_finish_protection.png", categorical=True)
    alpha = plane("alpha16.png")
    finish: ResultFinish
    surface = None
    grain = None
    for kind, effect in binding["effects"].items():
        clear = plane(f"{kind}_clear16.png")
        values = (effect["settings"], clear, areas[kind], native["developed_id"])
        if kind == "surface_texture":
            material = read_surface_material(
                _read_regular(native_directory, "surface_material16.png", 9 * 2**20),
                settings("surface_material.json"),
            )
            surface = SurfaceOperands(*values, material)
        elif kind == "film_grain":
            grain = FinishEffectOperands(*values)
        else:
            raise ProjectError("Unknown Result finishing effect")
    finish = surface, grain, protection
    shading = native.get("shading", {})
    weight = plane("shadow_weight16.png") if shading else None
    opacity = shading["opacity"] if shading.get("enabled") else 0
    spatial = None
    if "spatial_fade" in native:
        spatial = SpatialFadeOperands(
            plane("spatial_fade_weight16.png"),
            plane("spatial_fade_protection16.png") != 0,
            native["spatial_fade"],
            plane("spatial_fade_reduction16.png")
            if "spatial_fade_reduction16.png" in hashes
            else None,
        )
    mist = None
    if "mist" in native:
        mist = MistOperands(
            plane("mist_density16.png"), plane("mist_clear16.png"), native["mist"]["settings"]
        )
    cloud = None
    if "cloud" in native:
        cloud = CloudOperands(
            plane("cloud_density16.png"),
            plane("cloud_light16.png"),
            plane("cloud_clear16.png"),
            native["cloud"]["settings"],
            settings("cloud_area.json"),
            native_size,
        )
    stars = None
    if "stars" in native and stars_active(native["stars"]["settings"]):
        stars_record = native["stars"]
        values_stars = stars_record["settings"]
        stars = StarsOperands(
            values_stars,
            make_star_catalog(values_stars["seed"], native_size),
            native_size,
            alpha,
            protection,
            algorithm=stars_record["algorithm"],
        )
    if record["mode"] in {"match-series", "saved-placement"}:
        if record["mode"] == "match-series":
            layout = compute_series_layout(alpha, validate_series_settings(record["settings"]))
        else:
            from .presentations import Placement

            placement = record["settings"]
            layout = Placement(
                output_size, tuple(placement["translation_xy"]), placement["rgb8_encoding"]
            ).layout(alpha)
        sampling = series_sampling_plan(layout)
        if sampling.to_dict() != record["sampling"]:
            raise ProjectError("Result finishing replay sampling differs from the frozen request")
        result = render_series(
            foreground,
            alpha,
            sampling,
            weight16=weight,
            opacity=opacity,
            spatial_fade=spatial,
            background_settings=native.get("background", {}).get("settings"),
            background_light_settings=native.get("background_light", {}).get("settings"),
            background_pattern_settings=native.get("background_pattern", {}).get("settings"),
            mist=mist,
            cloud=cloud,
            stars=stars,
            finish=finish,
        )
    else:
        base = rgb("background_rgb16.tif") if "background" in native else None
        background = base
        if "background_light" in native:
            background = combine_background_light(
                np.zeros_like(foreground) if base is None else base,
                rgb("background_light_rgb16.tif"),
                enabled=native["background_light"]["settings"]["enabled"],
            )
        pattern = None
        if "background_pattern" in native:
            pattern = PatternOperands(
                native["background_pattern"]["settings"], plane("background_pattern_weight16.png")
            )
        shown = display_background(background, pattern)
        result = compose_native_result(
            foreground,
            alpha,
            weight,
            opacity,
            background16=background,
            display_background16=shown,
            spatial_fade=spatial,
            fade_background16=np.zeros_like(foreground)
            if base is None and spatial is not None
            else base,
            mist=mist,
            cloud=cloud,
            stars=stars,
            finish=finish,
        )
        if record["mode"] == "add-margins":
            result = frame_result(
                result,
                shown if shown is not None else background,
                validate_margins(record["margins"], native_size),
                mist=mist,
                cloud=cloud,
                finish=finish,
            )
        elif record["mode"] != "native":
            raise ProjectError("Unknown Result finishing presentation")
    if (
        result.shape != (*output_size[::-1], 3)
        or any(
            signature != _member_signature(native_directory / name)
            for name, signature in signatures.items()
        )
        or digest(_read_regular(directory, "manifest.json", 2**20)) != primary_checksum
        or digest(_read_regular(native_directory, "manifest.json", 2**20)) != native_checksum
    ):
        raise ProjectError("Result finishing operands changed during replay")
    return result
