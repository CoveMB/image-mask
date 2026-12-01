"""Read the native editable companion and replay its bound finishing operands."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import tifffile

from .assets import open_mask_pixels, pillow_mask_decode_bytes
from .background_light import combine_background_light
from .background_pattern import PatternOperands, display_background
from .cloud import CloudOperands
from .export import (
    RESULT_FINISH_EXPORT_VERSION,
    _check_flat_delivery,
    _file_digest,
    _finish_replay_retained_bytes,
    _finish_sampling_record,
    _member_signature,
    _pixel_digest,
    compose_native_result,
    read_rgb16,
)
from .framing import frame_result, framed_geometry, validate_margins, validate_presentation_size
from .mist import MistOperands, make_mist_clear, validate_mist_area
from .previews import _read_regular
from .project import ProjectError, _json_bytes, digest
from .result_finish import (
    FinishEffectOperands,
    ResultFinish,
    SurfaceOperands,
    _dimensions,
    finish_resource_bytes,
)
from .result_finish_store import _material_bytes
from .series_framing import (
    compute_series_layout,
    render_series,
    series_sampling_plan,
    validate_series_settings,
)
from .spatial_fade import SpatialFadeOperands
from .stars import (
    MAX_STARS_JSON_BYTES,
    STARS_APPEARANCE_PROFILE,
    StarsOperands,
    make_star_catalog,
    stars_active,
    validate_stars_settings,
)
from .stars_store import parse_stars_json, stars_record_schema
from .surface_material import (
    MATERIAL_CANONICAL_LIMIT,
    read_surface_material,
    validate_surface_material_descriptor,
)

_RENDER_LIMIT = 2**31


def _receipt(directory: Path) -> tuple[dict[str, Any], str]:
    raw = _read_regular(directory, "manifest.json", 2**20)
    record = json.loads(raw)
    if (
        not isinstance(record, dict)
        or _json_bytes(record) != raw
        or record.get("export_version") != RESULT_FINISH_EXPORT_VERSION
    ):
        raise ProjectError("Invalid Result finishing delivery manifest")
    if not isinstance(record.get("encoding"), dict):
        raise ProjectError("Result finishing delivery encoding must be an object")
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
    mode = record["mode"]
    if mode not in {"native", "add-margins", "match-series", "saved-placement"}:
        raise ProjectError("Unknown Result finishing presentation")
    if mode == "native":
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
    native_size = _dimensions(tuple(native["source_dimensions_wh"]))
    native_rectangle = (0, 0, *native_size)
    if (
        _json_bytes(binding["sampling"])
        != _json_bytes(_finish_sampling_record(native_size, "native", native_rectangle))
        or json.dumps(native["source_rect_xyxy"]) != json.dumps(list(native_rectangle))
        or _dimensions(tuple(native["output_dimensions_wh"])) != native_size
        or _dimensions(tuple(record["source_dimensions_wh"])) != native_size
    ):
        raise ProjectError(
            "Result finishing native companion geometry differs from the frozen request"
        )
    output_size = (
        native_size
        if mode == "native"
        else validate_presentation_size(tuple(record["output_dimensions_wh"]))
    )
    retained = _finish_replay_retained_bytes(native_size, output_size)
    if max(retained, pillow_mask_decode_bytes(native_size, "I;16")) > _RENDER_LIMIT:
        raise ProjectError("Detached Result finishing exceeds the 2 GiB render estimate")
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
        with open_mask_pixels(native_directory / name, expected_sha256=hashes[name]) as image:
            if image.size != native_size:
                raise ProjectError(f"Invalid replay operand dimensions: {name}")
            if categorical:
                values = np.asarray(image)
                if image.mode != "L" or np.any((values != 0) & (values != 255)):
                    raise ProjectError(f"Invalid categorical replay operand: {name}")
                return values != 0
            if image.mode not in {"I;16", "I;16B", "I;16L"}:
                raise ProjectError(f"Replay operand must be grayscale16: {name}")
            return np.array(image, dtype=np.uint16)

    def settings(name: str) -> Any:
        if name not in signatures:
            raise ProjectError(f"Missing frozen Result finishing operand: {name}")
        raw = _read_regular(native_directory, name, 2_000_000)
        if digest(raw) != hashes[name]:
            raise ProjectError(f"Result finishing operand differs from the frozen request: {name}")
        return json.loads(raw)

    stars_record = native.get("stars")
    values_stars = None
    name = "stars_settings.json"
    if stars_record is not None or name in hashes:
        if stars_record is None or name not in hashes:
            raise ProjectError("Missing Stars settings operand in Result finishing")
        raw = _read_regular(native_directory, name, MAX_STARS_JSON_BYTES)
        values_stars = validate_stars_settings(parse_stars_json(raw), native_size)
        schema = stars_record_schema(values_stars)
        appearance = STARS_APPEARANCE_PROFILE if schema == 3 else None
        if (
            raw != _json_bytes(values_stars)
            or raw != _json_bytes(stars_record["settings"])
            or digest(raw) != stars_record["settings_sha256"]
            or stars_record["settings_sha256"] != hashes[name]
            or stars_record["alpha_sha256"] != hashes.get("alpha16.png")
            or stars_record["protection_sha256"] != hashes.get("stars_hard_protection.png")
            or stars_record["schema_version"] != schema
            or stars_record.get("appearance_profile") != appearance
            or any(
                _json_bytes({"stars": receipt.get("stars")}) != _json_bytes({"stars": stars_record})
                or receipt["encoding"].get("stars_appearance") != appearance
                or receipt["effects"]["stars"]["record_sha256"] != digest(_json_bytes(stars_record))
                for receipt in (native, record)
            )
        ):
            raise ProjectError("Stars settings differ from the frozen Result finishing operand")

    alpha = plane("alpha16.png")
    sampling = None
    margins = None
    rectangle = native_rectangle
    if mode == "add-margins":
        margins = validate_margins(record["margins"], native_size)
        width, height, rectangle = framed_geometry(native_size, margins)
        if (width, height) != output_size or json.dumps(record["source_rect_xyxy"]) != json.dumps(
            list(rectangle)
        ):
            raise ProjectError("Result finishing margin geometry differs from the frozen request")
    elif mode in {"match-series", "saved-placement"}:
        if mode == "match-series":
            layout = compute_series_layout(alpha, validate_series_settings(record["settings"]))
        else:
            from .presentations import Placement

            settings_record = record["settings"]
            placement = Placement(
                output_size,
                tuple(settings_record["translation_xy"]),
                settings_record["rgb8_encoding"],
            )
            if _json_bytes(placement.record()) != _json_bytes(settings_record):
                raise ProjectError("Result finishing placement differs from the frozen request")
            layout = placement.layout(alpha)
        sampling = series_sampling_plan(layout)
        if layout.output_dimensions_wh != output_size or _json_bytes(
            sampling.to_dict()
        ) != _json_bytes(record["sampling"]):
            raise ProjectError("Result finishing replay sampling differs from the frozen request")
        if _json_bytes(layout.to_dict()) != _json_bytes(record["layout"]):
            raise ProjectError("Result finishing replay layout differs from the frozen request")
    if _json_bytes(record["result_finish"]["sampling"]) != _json_bytes(
        _finish_sampling_record(native_size, mode, rectangle, sampling)
    ):
        raise ProjectError("Result finishing presentation geometry differs from the frozen request")

    areas = {
        kind: validate_mist_area(
            settings(f"{kind}_area.json"), native["developed_id"], *native_size
        )
        for kind in binding["effects"]
    }
    material_descriptor = (
        validate_surface_material_descriptor(settings("surface_material.json"))
        if "surface_texture" in binding["effects"]
        else None
    )
    material_size = (
        (material_descriptor["width"], material_descriptor["height"])
        if material_descriptor is not None
        else None
    )
    if binding.get("material_dimensions_wh") != (list(material_size) if material_size else None):
        raise ProjectError("Result finishing material dimensions differ from the bound descriptor")
    projected = sampling is not None and not sampling.identity
    has_authored_clear = any(area["regions"] for area in areas.values())
    material_bytes, pyramid_bytes = _material_bytes(material_descriptor)
    extra = finish_resource_bytes(
        native_size,
        output_size,
        retained_material_bytes=material_bytes,
        pyramid_bytes=pyramid_bytes,
        rebuild_clear=projected and has_authored_clear,
        projected=projected,
    )
    if retained + extra > _RENDER_LIMIT:
        raise ProjectError("Detached Result finishing exceeds the 2 GiB render estimate")
    # Check the authored maps before retaining the foreground and other scene rasters.
    if (
        has_authored_clear
        and alpha.nbytes
        + finish_resource_bytes(
            native_size,
            native_size,
            retained_material_bytes=0,
            pyramid_bytes=0,
            rebuild_clear=True,
            projected=False,
        )
        > _RENDER_LIMIT
    ):
        raise ProjectError("Detached Result finishing Clear validation exceeds the 2 GiB estimate")

    protection = plane("result_finish_protection.png", categorical=True)
    finish: ResultFinish
    surface = None
    grain = None
    for kind, effect in binding["effects"].items():
        clear = plane(f"{kind}_clear16.png")
        if not np.array_equal(
            clear, make_mist_clear(areas[kind], native["developed_id"], protection)
        ):
            raise ProjectError(
                "Replayed Result finishing Clear map differs from authored area and protection"
            )
        values = (effect["settings"], clear, areas[kind], native["developed_id"])
        if kind == "surface_texture":
            assert material_descriptor is not None
            material = read_surface_material(
                _read_regular(native_directory, "surface_material16.png", MATERIAL_CANONICAL_LIMIT),
                material_descriptor,
            )
            surface = SurfaceOperands(*values, material)
        elif kind == "film_grain":
            grain = FinishEffectOperands(*values)
        else:
            raise ProjectError("Unknown Result finishing effect")
    finish = surface, grain, protection
    foreground_path = native_directory / "foreground_rgb16.tif"
    signatures[foreground_path.name] = _member_signature(foreground_path)
    foreground = rgb(foreground_path.name)
    if _pixel_digest(foreground) != binding["foreground_pixel_sha256"]:
        raise ProjectError("Pre-finish foreground differs from the frozen request")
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
    if stars_record is not None and values_stars is not None and stars_active(values_stars):
        stars = StarsOperands(
            values_stars,
            make_star_catalog(
                values_stars["seed"], native_size, algorithm=stars_record["algorithm"]
            ),
            native_size,
            alpha,
            protection,
            algorithm=stars_record["algorithm"],
        )
    if sampling is not None:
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
        if margins is not None:
            result = frame_result(
                result,
                shown if shown is not None else background,
                margins,
                mist=mist,
                cloud=cloud,
                stars=stars,
                finish=finish,
            )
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
