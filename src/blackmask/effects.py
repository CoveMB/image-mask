"""Source-only color cleanup and immutable effects publication; no model execution."""

import json
import platform
import re
import tempfile
import tomllib
from importlib.metadata import PackageNotFoundError, version
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO

import numpy as np
import tifffile
import tomli_w
from PIL import Image
from scipy.ndimage import binary_erosion, distance_transform_edt, gaussian_filter, map_coordinates
from scipy.ndimage import label as label_components
from scipy.spatial import cKDTree

from .assets import (
    collect_stage_assets,
    inherit_revision_files,
    revision_hashes,
    saved_asset,
    stage_asset,
)
from .cloud import CLOUD_ALGORITHM, cloud_resource_bytes
from .cloud_store import (
    parse_cloud_json,
    read_cloud_request_bytes,
    saved_cloud,
    stage_cloud,
    validate_cloud_request,
)
from .exposure import (
    EXPOSURE_FILES,
    rasterize_effect_area,
    rasterize_exposure_area,
    read_exposure,
    selected_exposure,
    validate_exposure,
)
from .guidance import coordinates, rasterize_regions
from .ingest import write_developed
from .mist import (
    VAPOR_ALGORITHM,
    WISPY_VAPOR_ALGORITHM,
    mist_algorithm,
    mist_resource_bytes,
    parse_mist_json,
    read_mist_request_bytes,
    saved_mist,
    separate_result_panel,
    stage_mist,
    validate_mist_request,
)
from .project import (
    ProjectError,
    _atomic_bytes,
    _atomic_json,
    _file_signature,
    _json_bytes,
    _read_json,
    _root,
    _validate_revision_directory,
    check_space,
    digest,
    load_developed,
    read_project,
    read_revision,
    record_generated_result,
    revision_schema_for_effects,
)
from .repair import scalar16, validate_support
from .result_finish_store import (
    FINISH_EFFECTS,
    FINISH_VERSION,
    finish_algorithm,
    finish_label,
    normalized_finish_material,
    parse_finish_json,
    preflight_finish_action,
    read_finish_request_bytes,
    read_result_finish,
    read_staged_result_finish,
    read_surface_import,
    read_surface_material_descriptor,
    recheck_surface_import,
    resolve_finish_material,
    stage_result_finish,
    validate_finish_request,
)
from .rim_light import RIM_ALGORITHM, apply_rim, make_rim_weight
from .rim_light_store import (
    RimRequest,
    parse_rim_request,
    preflight_rim_build,
    read_rim,
    read_rim_area,
    read_rim_request_bytes,
    require_prepared_rim,
    rim_disk_bytes,
    rim_enabled,
    stage_rim,
    validate_rim_operation,
)
from .shadow_fade import (
    read_shadow_fade,
    selected_shadow_fade,
    shadow_fade_files,
    validate_shadow_fade,
)
from .sharpening import (
    SHARPENING_FILES,
    read_local_sharpening,
    selected_local_sharpening,
    validate_local_sharpening,
)
from .spatial_fade import (
    SPATIAL_FADE_ALGORITHM,
    SpatialFadeOperands,
    make_spatial_weight,
    read_spatial_fade,
    spatial_fade_files,
    validate_spatial_fade,
)
from .stars import (
    AUTHORED_STARS_PROFILE,
    STARS_APPEARANCE_PROFILE,
    STARS_MAX_VISITS,
    foreground_star_supported,
)
from .stars_store import (
    ALPHA_ROLE,
    PROTECTION_ROLE,
    current_stars_placement,
    effective_stars_edit,
    extended_stars_edit,
    generated_edit_visits,
    parse_stars_json,
    preflight_stars_edit_history,
    read_stars_request_bytes,
    stage_stars,
    stars_execution_version,
    stars_settings_to_recipe,
    target_stars_algorithm,
    validate_stars_edit_donor,
    validate_stars_operation,
    verify_generated_stars_edit,
)
from .texture import (
    TEXTURE_ALGORITHM,
    TEXTURE_PREFIX,
    TEXTURE_RASTERS,
    apply_local_texture,
    check_texture_scope,
    inherit_local_texture,
    parse_texture_json,
    read_local_texture,
    validate_local_texture,
)
from .tone_curve import (
    TONE_CURVE_ALGORITHM,
    TONE_CURVE_PREFIX,
    TONE_CURVE_RASTERS,
    check_tone_curve_scope,
    inherit_local_tone_curve,
    read_local_tone_curve,
    selected_local_tone_curve,
    validate_local_tone_curve,
)

if TYPE_CHECKING:
    from .surface_material import SurfaceMaterial

# Bump when validation, request equivalence or effect arithmetic changes.
EFFECTS_EXECUTION_VERSION = "validated-effects-v8"
LEGACY_SHADING_ALGORITHM = "inward-smoothstep-thickness-direction-highlight-v1"
SHADING_ALGORITHM = "inward-interior-edge-weight-v2"


def _effects_execution_identity() -> dict[str, Any] | None:
    from .background import ALGORITHM
    from .background_light import ALGORITHM as LIGHT_ALGORITHM

    try:
        packages = {
            name: version(name) for name in ("numpy", "scipy", "Pillow", "tifffile", "tomli-w")
        }
    except PackageNotFoundError:
        return None
    return {
        "version": EFFECTS_EXECUTION_VERSION,
        "python": [platform.python_implementation(), platform.python_version()],
        "packages": packages,
        "algorithms": {
            "color_cleanup": "nearest-confirmed-empty-inverse-mixture-v1",
            "local_exposure": "linear-srgb-local-exposure-v1",
            "local_tone_curve": TONE_CURVE_ALGORITHM,
            "local_sharpening": "linear-srgb-local-sharpening-v1",
            "shadow_fade": "linear-srgb-shadow-fade-v1",
            "background": ALGORITHM,
            "background_light": LIGHT_ALGORITHM,
            "spatial_fade": SPATIAL_FADE_ALGORITHM,
        },
    }


def _effective_shading_settings(
    settings: dict[str, Any], saved: dict[str, Any] | None
) -> dict[str, Any]:
    """An explicit disable without geometry retains the validated saved geometry."""
    if saved and not settings["enabled"] and "width_px" not in settings:
        return dict(saved["settings"], **settings)
    return settings


def preflight_stars_operation(project: Path, operation: dict[str, Any]) -> dict[str, Any]:
    """Admit full-native Stars geometry and work using source metadata alone."""
    from .export import preflight_native_views

    source = _read_json(project, "source.json")
    metadata = source["metadata"]
    size = metadata["width"], metadata["height"]
    change = validate_stars_operation(operation, size)
    if operation["developed_id"] != source["developed_id"]:
        raise ProjectError("Stale Stars developed source")
    if change["action"] in ("apply", "edit"):
        state = _read_json(project, "state.json")
        if state["working_revision"] != operation["base_revision"]:
            raise ProjectError("Stale Stars base revision; reload the selected Result")
        directory = saved_asset(project, f"revisions/{operation['base_revision']}")
        donor_name = f"revisions/{operation['base_revision']}/manifest.json"
        donor_path = saved_asset(project, donor_name)
        try:
            donor_raw = donor_path.read_bytes()
            validate_stars_edit_donor(change, digest(donor_raw))
            donor_manifest = json.loads(donor_raw)
            if not isinstance(donor_manifest, dict):
                raise TypeError("expected object")
        except ProjectError:
            raise
        except (OSError, ValueError, TypeError) as error:
            raise ProjectError(f"Invalid or incomplete {donor_name}: {error}") from error
        donor = donor_manifest.get("stars")
        algorithm = target_stars_algorithm(change, donor)
        assert algorithm is not None
        settings = change["settings"]
        presentation_visits = 0
        edit = placement = None
        if change["action"] == "edit":
            placement = current_stars_placement(project, change["view"])
            edit = effective_stars_edit(change, donor, size, source["developed_id"], placement)
            settings = edit.settings
            if edit.placed_changes:
                presentation_visits = size[0] * size[1]
        visits = preflight_native_views(
            settings,
            size,
            [[0, 0, *size]],
            algorithm=algorithm,
            extra_result_panel="overview",
        )
        if visits + presentation_visits > STARS_MAX_VISITS:
            raise ProjectError("Stars placement and native preview exceed 100 million work visits")
        if edit is not None and extended_stars_edit(change):
            from .export import preflight_stars_review_product

            selection_visits = generated_edit_visits(edit, donor_manifest, size)
            preflight_stars_review_product(
                [[0, 0, *size]],
                None if effects_stale(donor_manifest) else donor,
                presentation_visits=visits + presentation_visits + selection_visits,
            )
            if edit.foreground_centres or edit.placed_changes or edit.generated_targets:
                preflight_stars_edit_history(
                    project, directory, donor_manifest, edit, placement, extended=True
                )
    return change


def preflight_rim_operation(project: Path, operation: dict[str, Any]) -> RimRequest:
    source = _read_json(project, "source.json")
    metadata = source["metadata"]
    size = (metadata["width"], metadata["height"])
    change = validate_rim_operation(operation, size)
    if operation["developed_id"] != source["developed_id"]:
        raise ProjectError("Stale Rim Light developed identity")
    if change["action"] == "apply":
        preflight_rim_build(change, size)
        check_space(project, rim_disk_bytes(size))
    return change


def _effects_request_identity(
    operation: dict[str, Any],
    settings: dict[str, Any],
    input_hashes: dict[str, str],
    saved_shading: dict[str, Any] | None,
    *,
    mist_request: dict[str, Any] | None = None,
    cloud_request: dict[str, Any] | None = None,
    stars_request: dict[str, Any] | None = None,
    rim_request: RimRequest | None = None,
    finish_request: tuple[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    from .background import normalized_background

    normalized = {
        name: value
        for name, value in operation.items()
        if name not in {"base_revision", "inputs_digest"}
    }
    for name, checksum in input_hashes.items():
        normalized[name] = {"sha256": checksum}
    if "color_cleanup" in operation or not set(operation) & {
        "shading",
        "local_sharpening",
        "local_exposure",
        "local_tone_curve",
        "local_texture",
        "shadow_fade",
        "background",
        "background_light",
        "background_pattern",
        "spatial_fade",
        "fade_reduction",
        "mist",
        "cloud",
        "stars",
        "rim_light",
        *FINISH_EFFECTS,
    }:
        normalized["color_cleanup"] = settings
    for name, effect_request in (
        ("mist", mist_request),
        ("cloud", cloud_request),
        ("stars", stars_request),
        ("rim_light", rim_request),
        *((finish_request,) if finish_request is not None else ()),
    ):
        if effect_request is not None:
            # The candidate choice is enforced per submission and does not change pixels.
            normalized.pop("candidate_comparison")
            normalized[name] = effect_request
    if "background" in normalized:
        normalized["background"] = normalized_background(normalized["background"])
    if "background_pattern" in normalized:
        from .background_pattern import normalize_background_pattern

        normalized.pop("candidate_comparison")
        normalized["background_pattern"] = normalize_background_pattern(
            normalized["background_pattern"], *normalized["scope_xyxy"][2:]
        )
    if "fade_reduction" in normalized:
        from .fade_reduction import REDUCTION_ALGORITHM

        reduction = normalized["fade_reduction"]
        normalized["fade_reduction"] = dict(
            reduction,
            algorithm=REDUCTION_ALGORITHM,
            area=dict(
                reduction["area"],
                regions=[
                    dict(region, amount=float(region["amount"]))
                    for region in reduction["area"]["regions"]
                ],
            ),
        )
    if "shading" in normalized:
        normalized["shading"] = _effective_shading_settings(normalized["shading"], saved_shading)

    # Validation has already distinguished switches from numeric shape fields.
    def normalized_shape(shape: dict[str, Any]) -> dict[str, Any]:
        return {
            name: [float(number) for number in value]
            if isinstance(value, list)
            else float(value)
            if type(value) in {int, float}
            else value
            for name, value in shape.items()
        }

    if "background_light" in normalized:
        light = normalized["background_light"]
        normalized["background_light"] = dict(
            light,
            brightness=float(light["brightness"]),
            color_srgb=light["color_srgb"].upper(),
            geometry=normalized_shape(light["geometry"]),
        )
    if "spatial_fade" in normalized:
        spatial = normalized["spatial_fade"]
        normalized["spatial_fade"] = dict(
            spatial,
            preserve_highlights=float(spatial["preserve_highlights"]),
            oval=normalized_shape(spatial["oval"]),
            arcs=[normalized_shape(shape) for shape in spatial["arcs"]],
        )
    for name in (
        "color_cleanup",
        "shading",
        "local_sharpening",
        "local_exposure",
        "local_texture",
        "shadow_fade",
        "background",
    ):
        if name in normalized:
            normalized[name] = {
                key: float(value) if type(value) in {int, float} else value
                for key, value in normalized[name].items()
            }
    return normalized


def _background_light_reuse_binding(
    record: dict[str, Any] | None, hashes: dict[str, str]
) -> dict[str, Any] | None:
    from .background_light import BACKGROUND_LIGHT_FILES

    return (
        {"record": record, "files": {name: hashes[name] for name in BACKGROUND_LIGHT_FILES}}
        if record is not None
        else None
    )


def _fade_reuse_binding(
    target: str, record: dict[str, Any] | None, hashes: dict[str, str]
) -> dict[str, Any] | None:
    """Bind validated saved output, including OFF/inherited operands, not the old base."""
    if record is None:
        return None
    files = {"spatial_fade": spatial_fade_files, "shadow_fade": shadow_fade_files}[target](record)
    prefix = "effects/" + target.replace("_", "-") + "/"
    return {
        "record": record,
        "files": {prefix + name: hashes[prefix + name] for name in files},
    }


def _sharpening_reuse_binding(
    manifest: dict[str, Any], hashes: dict[str, str]
) -> dict[str, Any] | None:
    if "local_sharpening" not in manifest:
        return None
    return {
        "record": manifest["local_sharpening"],
        "cleanup": manifest.get("color_cleanup"),
        "files": {
            name: checksum
            for name, checksum in hashes.items()
            if name.startswith("effects/sharpening/")
            or name.startswith("effects/")
            and name.count("/") == 1
            or name in {"foreground_rgb16.tif", "corrected_rgb16.tif", "base_alpha16.png"}
        },
    }


def _tone_curve_reuse_binding(
    manifest: dict[str, Any], hashes: dict[str, str]
) -> dict[str, Any] | None:
    if "local_tone_curve" not in manifest:
        return None
    return {
        "record": manifest["local_tone_curve"],
        "upstream": {
            name: manifest[name]
            for name in ("color_cleanup", "local_sharpening", "local_exposure")
            if name in manifest
        },
        "files": {
            name: checksum
            for name, checksum in hashes.items()
            if name.startswith((TONE_CURVE_PREFIX, "effects/sharpening/", "effects/exposure/"))
            or (name.startswith("effects/") and name.count("/") == 1)
            or name in {"foreground_rgb16.tif", "corrected_rgb16.tif", "base_alpha16.png"}
        },
    }


def _texture_reuse_binding(manifest: dict[str, Any], hashes: dict[str, str]) -> dict[str, Any]:
    if "local_texture" not in manifest:
        return {}
    return {
        "local_texture": {
            "record": manifest["local_texture"],
            "upstream": {
                name: manifest[name]
                for name in (
                    "color_cleanup",
                    "local_sharpening",
                    "local_exposure",
                    "local_tone_curve",
                )
                if name in manifest
            },
            "files": {
                name: checksum
                for name, checksum in hashes.items()
                if name.startswith(
                    (TEXTURE_PREFIX, TONE_CURVE_PREFIX, "effects/sharpening/", "effects/exposure/")
                )
                or name.startswith("effects/")
                and name.count("/") == 1
                or name in {"foreground_rgb16.tif", "corrected_rgb16.tif", "base_alpha16.png"}
            },
        }
    }


def _reused_effects_result(
    project: Path, state: dict[str, Any], manifest: dict[str, Any], identity: dict[str, Any]
) -> dict[str, Any] | None:
    """Prove only a repeat of this current complete effects request, never search history."""
    if (
        manifest.get("kind") != "effects"
        or manifest.get("revision") != state["working_revision"]
        or not isinstance(manifest.get("effects_reuse"), dict)
        or identity["execution"] is None
        or effects_stale(manifest)
    ):
        return None
    revision = state["working_revision"]
    directory = saved_asset(project, f"revisions/{revision}")
    try:
        # JSON comparison keeps booleans distinct from integer schema/permission fields.
        if _json_bytes(manifest["effects_reuse"]) != _json_bytes(identity):
            return None
        result = json.loads((directory / "result.json").read_bytes())
        request_path = directory / "request.json"
        mist_request = None
        cloud_request = None
        stars_request = None
        rim_request = None
        finish_request = None
        finish_kind = next((name for name in FINISH_EFFECTS if name in identity["request"]), None)
        if finish_kind is not None:
            request = parse_finish_json(read_finish_request_bytes(request_path))
            record = manifest[finish_kind]
            change = validate_finish_request(
                finish_kind,
                request[finish_kind],
                manifest["developed_id"],
                (record["width"], record["height"]),
            )
            if change["action"] == "apply":
                if (
                    _json_bytes(change["settings"]) != _json_bytes(record["settings"])
                    or digest(_json_bytes(change["clear_area"])) != record["area_sha256"]
                ):
                    return None
                if finish_kind == "surface_texture":
                    change["material"] = normalized_finish_material(
                        change["material"],
                        read_surface_material_descriptor(project, directory, manifest),
                    )
            elif record["settings"]["enabled"]:
                return None
            finish_request = (finish_kind, change)
        elif "rim_light" in identity["request"]:
            request = parse_rim_request(read_rim_request_bytes(request_path))
            record = manifest["rim_light"]
            rim_request = validate_rim_operation(request, (record["width"], record["height"]))
        elif "stars" in identity["request"]:
            request = parse_stars_json(read_stars_request_bytes(request_path))
            record = manifest["stars"]
            stars_request = validate_stars_operation(request, (record["width"], record["height"]))
        elif "cloud" in identity["request"]:
            request = parse_cloud_json(read_cloud_request_bytes(request_path))
            cloud = manifest["cloud"]
            cloud_request = validate_cloud_request(
                request["cloud"], manifest["developed_id"], cloud["width"], cloud["height"]
            )
        elif "mist" in identity["request"]:
            request = parse_mist_json(read_mist_request_bytes(request_path), request=True)
            mist = manifest["mist"]
            mist_request = validate_mist_request(
                request["mist"], manifest["developed_id"], mist["width"], mist["height"]
            )
        else:
            request = json.loads(request_path.read_bytes())
        if (
            _json_bytes(result.get("effects_reuse")) != _json_bytes(identity)
            or result.get("kind") != "effects"
            or result.get("revision") != revision
            or result.get("parent") != manifest.get("parent")
            or request["base_revision"] != manifest.get("parent")
            or request["inputs_digest"] != manifest.get("inputs_digest")
            or any(
                _json_bytes({target: result.get(target)})
                != _json_bytes({target: manifest.get(target)})
                for target in (
                    "spatial_fade",
                    "shadow_fade",
                    "background_light",
                    "background_pattern",
                    "local_tone_curve",
                    "local_texture",
                    "mist",
                    "cloud",
                    "stars",
                    "rim_light",
                    *FINISH_EFFECTS,
                )
            )
            or _json_bytes(
                _effects_request_identity(
                    request,
                    identity["request"].get("color_cleanup", {}),
                    identity["inputs"]["request_files"],
                    manifest.get("shading"),
                    mist_request=mist_request,
                    cloud_request=cloud_request,
                    stars_request=stars_request,
                    rim_request=rim_request,
                    finish_request=finish_request,
                )
            )
            != _json_bytes(identity["request"])
        ):
            return None
        for name, algorithm in identity["execution"]["algorithms"].items():
            if name in manifest and manifest[name].get("algorithm") != algorithm:
                return None
        for name in (
            "color_cleanup",
            "shading",
            "local_sharpening",
            "local_exposure",
            "local_tone_curve",
            "local_texture",
            "shadow_fade",
            "background",
            "background_light",
            "background_pattern",
            "spatial_fade",
        ):
            if name not in identity["request"]:
                continue
            settings = identity["request"][name]
            if name == "color_cleanup":
                settings = dict(
                    settings, enabled=bool(settings["enabled"] and settings["strength"])
                )
                actual = {key: manifest[name][key] for key in ("enabled", "strength")}
            else:
                actual = manifest[name]["settings"]
            if settings != actual:
                return None
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    from .operations import draft_digest

    return dict(
        result,
        reused=True,
        status=state["status"],
        inputs_digest=draft_digest(project),
        revision_inputs_digest=manifest["draft_digest"],
        manifest_file=str(directory / "manifest.json"),
        review_manifest_file=str(directory / "review/manifest.json"),
    )


def validate_shading(settings: Any) -> None:
    if (
        not isinstance(settings, dict)
        or set(settings)
        not in ({"enabled", "opacity"}, {"enabled", "opacity", "width_px", "direction_degrees"})
        or type(settings.get("enabled")) is not bool
    ):
        raise ProjectError("Invalid shading settings")
    for name in set(settings) - {"enabled"}:
        if type(settings[name]) not in {int, float} or not np.isfinite(settings[name]):
            raise ProjectError("Shading settings must be finite numbers")
    if not 0 <= settings["opacity"] <= 1:
        raise ProjectError("Shading opacity must be in [0,1]")
    if settings["enabled"] and "width_px" not in settings:
        raise ProjectError("Shading requires explicit per-photo width and direction")
    if "width_px" in settings and (
        not 0 < settings["width_px"] or not 0 <= settings["direction_degrees"] < 360
    ):
        raise ProjectError("Shading requires positive width and direction in [0,360)")


def read_shading_protection(path: Path | BinaryIO) -> np.ndarray:
    """Accept canonical authored categorical8 guides or explicit categorical16 masks."""
    with Image.open(path) as image:
        if image.format == "PNG" and image.mode == "L":
            values = np.array(image)
            if not np.isin(values, [0, 255]).all():
                raise ProjectError("Authored shading protection must contain only 0/255")
            return values.astype(np.uint16) * 257
    return scalar16(path)


def _shadow_geometry(
    source16: np.ndarray, alpha16: np.ndarray, width: float, direction_degrees: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    shape = alpha16.shape
    alpha = alpha16.astype(np.float64) / 65535

    def smooth(value):
        value = np.clip(value, 0, 1)
        return value * value * (3 - 2 * value)

    # Padding makes the image boundary an explicit empty exterior on every side.
    distance = distance_transform_edt(np.pad(alpha >= 0.5, 1))[1:-1, 1:-1]
    edge = 1 - smooth(distance / width)
    # Scale the reference thickness/normal heuristics to the chosen band, not a photo default.
    radius = width * 14 / 48
    core = distance >= radius
    thickness = (
        np.zeros(shape)
        if not core.any()
        else 1 - smooth((distance_transform_edt(~core) - radius) / (width * 8 / 48))
    )
    thickness = gaussian_filter(thickness, width * 2 / 48)
    blurred = gaussian_filter(alpha, width / 4)
    gy = np.gradient(blurred, axis=0) if shape[0] > 1 else np.zeros(shape)
    gx = np.gradient(blurred, axis=1) if shape[1] > 1 else np.zeros(shape)
    magnitude = np.hypot(gx, gy)
    angle = np.deg2rad(direction_degrees)
    normal = np.divide(
        -gx * np.cos(angle) - gy * np.sin(angle),
        magnitude,
        out=np.zeros(shape),
        where=magnitude > 1e-5,
    )
    direction = 0.35 + 0.65 * smooth((normal + 1) / 2)
    luminance = source16.astype(np.float64) @ np.array([0.2126, 0.7152, 0.0722]) / 65535
    highlights = 1 - 0.75 * smooth((gaussian_filter(luminance, width / 8) - 0.68) / 0.25)
    return edge * thickness * direction * highlights, thickness, distance < width


def _shadow_points_by_component(selection: np.ndarray, labels: np.ndarray) -> dict[int, np.ndarray]:
    points = np.argwhere(selection)
    components = labels[selection]
    order = np.argsort(components, kind="stable")
    keys, starts = np.unique(components[order], return_index=True)
    return {
        int(key): group
        for key, group in zip(keys, np.split(points[order], starts[1:]), strict=True)
    }


def _shadow_anchor_fraction(
    alpha16: np.ndarray,
    labels: np.ndarray,
    thickness: np.ndarray,
    points: np.ndarray,
    nearest: np.ndarray,
) -> np.ndarray:
    start = points.T
    offset = nearest.T.astype(np.float64) - start
    local_alpha = alpha16[tuple(start)]
    remaining = alpha16[tuple(nearest.T)] - local_alpha
    midpoint = map_coordinates(
        alpha16, start + offset * 0.5, order=1, prefilter=False, output=np.float64
    )
    # A soft feather grows appreciably on the way to the anchor, even with
    # zero slope at its outer end. A flat or slowly varying bridge need not.
    progress = np.clip(((midpoint - local_alpha) / remaining - 0.125) / 0.1, 0, 1)
    mix = progress * progress * (3 - 2 * progress)

    # Use the existing thickness field on the subject side of the silhouette.
    # A faint outer feather can inherit its edge's thickness. A thin appendage
    # remains thin at half coverage, even when its opaque anchor is far thicker.
    local_thickness = thickness[tuple(start)]
    outside = (local_alpha < 32768) & (mix > 0)
    if outside.any():
        positions = start[:, outside]
        step = offset[:, outside]
        lower = np.zeros(step.shape[1])
        upper = np.ones(step.shape[1])
        for _ in range(8):
            middle = (lower + upper) * 0.5
            sampled_alpha = map_coordinates(
                alpha16, positions + step * middle, order=1, prefilter=False, output=np.float64
            )
            inside = sampled_alpha >= 32767.5
            lower = np.where(inside, lower, middle)
            upper = np.where(inside, middle, upper)
        contour = positions + step * upper
        same_component = (
            map_coordinates(labels, contour, order=0, prefilter=False) == labels[tuple(positions)]
        )
        local_thickness[outside] = (
            map_coordinates(thickness, contour, order=1, prefilter=False) * same_component
        )
    thickness_mix = np.clip(2 * local_thickness, 0, 1)
    return mix * thickness_mix * thickness_mix * (3 - 2 * thickness_mix)


def _extend_shadow_weight(
    weight: np.ndarray, thickness: np.ndarray, alpha16: np.ndarray, soft: np.ndarray
) -> None:
    if not soft.any():
        return

    # Keep isolated translucent objects from taking on a nearby subject's weight.
    connectivity = np.ones((3, 3), dtype=bool)
    labels, count = label_components(alpha16 != 0, structure=connectivity)
    peaks = np.zeros(count + 1, dtype=np.uint16)
    np.maximum.at(peaks, labels.ravel(), alpha16.ravel())
    peak_alpha = peaks[labels]
    weight[soft & (peak_alpha < 32768)] = 0
    targets = soft & (alpha16 < peak_alpha) & (peak_alpha >= 32768)
    if not targets.any():
        return

    needed = np.zeros(count + 1, dtype=bool)
    needed[labels[targets]] = True
    anchors = (alpha16 == peak_alpha) & needed[labels]
    # An interior anchor cannot be closest to a non-anchor. Use boundary points
    # and group sparse coordinates once, even for components with overlapping boxes.
    anchors &= ~binary_erosion(anchors, structure=connectivity)
    anchor_points = _shadow_points_by_component(anchors, labels)
    for component, points in _shadow_points_by_component(targets, labels).items():
        candidates = anchor_points[component]
        tree = cKDTree(candidates)
        for start in range(0, len(points), 65536):
            batch = points[start : start + 65536]
            _, nearest = tree.query(batch)
            nearest_anchors = candidates[nearest]
            selected = tuple(batch.T)
            mix = _shadow_anchor_fraction(alpha16, labels, thickness, batch, nearest_anchors)
            weight[selected] += mix * (weight[tuple(nearest_anchors.T)] - weight[selected])


def make_shadow_weight(
    source16: np.ndarray,
    alpha16: np.ndarray,
    support16: np.ndarray,
    settings: dict[str, Any],
    *,
    protection: np.ndarray,
) -> np.ndarray:
    """Relative inward weight; opacity is deliberately excluded, including at p=0."""
    validate_shading(settings)
    shape = alpha16.shape
    if (
        alpha16.dtype != np.uint16
        or alpha16.ndim != 2
        or source16.dtype != np.uint16
        or source16.shape != (*shape, 3)
        or support16.dtype != np.uint16
        or support16.shape != shape
        or protection.dtype != np.bool_
        or protection.shape != shape
    ):
        raise ProjectError("Shading requires aligned RGB16/A16/support16 and boolean protection")
    if not settings["enabled"]:
        return np.zeros(shape, dtype=np.uint16)
    width = settings["width_px"]
    if width > max(shape):
        raise ProjectError("Shading width exceeds native image extent")
    weight, thickness, inside = _shadow_geometry(
        source16, alpha16, width, settings["direction_degrees"]
    )
    eligible = inside & (support16 != 0) & (alpha16 != 0) & ~protection
    # The compositor already increases the subject contribution with alpha.
    # The edge's relative shadow must not ramp up independently with coverage.
    _extend_shadow_weight(weight, thickness, alpha16, eligible & (alpha16 < 65535))
    weight *= support16.astype(np.float64) / 65535
    weight[~eligible] = 0
    return np.rint(np.clip(weight, 0, 1) * 65535).astype(np.uint16)


def validate_cleanup(settings: Any) -> None:
    if (
        not isinstance(settings, dict)
        or set(settings) != {"enabled", "strength"}
        or type(settings["enabled"]) is not bool
        or type(settings["strength"]) not in {int, float}
        or not np.isfinite(settings["strength"])
        or not 0 <= settings["strength"] <= 1
    ):
        raise ProjectError("Cleanup requires enabled boolean and finite strength in [0,1]")


def make_corrected_rgb(
    source16: np.ndarray,
    alpha16: np.ndarray,
    support16: np.ndarray,
    settings: dict[str, Any],
    *,
    known_empty: np.ndarray,
    protection: np.ndarray,
) -> np.ndarray:
    """Approximate nearest-known-empty inverse mixture; alpha is never modified."""
    validate_cleanup(settings)
    shape = source16.shape[:2]
    if (
        source16.dtype != np.uint16
        or source16.shape != (*shape, 3)
        or alpha16.dtype != np.uint16
        or alpha16.shape != shape
        or support16.dtype != np.uint16
        or support16.shape != shape
        or known_empty.dtype != np.bool_
        or known_empty.shape != shape
        or protection.dtype != np.bool_
        or protection.shape != shape
        or np.any(known_empty & (alpha16 != 0))
    ):
        raise ProjectError(
            "Cleanup requires aligned source RGB16/alpha16/support16 and boolean masks"
        )
    result = source16.copy()
    permitted = (alpha16 > 0) & (alpha16 < 65535) & (support16 > 0) & ~protection
    if not settings["enabled"] or settings["strength"] == 0 or not permitted.any():
        return result
    if not known_empty.any():
        raise ProjectError("Cleanup needs confirmed empty source pixels; revise guides explicitly")
    indices = distance_transform_edt(~known_empty, return_distances=False, return_indices=True)
    background = source16[indices[0][permitted], indices[1][permitted]].astype(np.float64)
    amount = settings["strength"] * (1 - alpha16[permitted].astype(np.float64) / 65535)
    amount *= support16[permitted].astype(np.float64) / 65535
    corrected = (source16[permitted].astype(np.float64) - amount[:, None] * background) / (
        1 - amount[:, None]
    )
    result[permitted] = np.rint(np.clip(corrected, 0, 65535)).astype(np.uint16)
    return result


EFFECT_FILES = (
    "corrected_rgb16.tif",
    "effects/support16.png",
    "effects/alpha16.png",
    "effects/settings.json",
)


SHADING_FILES = (
    "shadow_weight16.png",
    "effects/shading/support16.png",
    "effects/shading/alpha16.png",
    "effects/shading/protection16.png",
    "effects/shading/settings.json",
)


def stale_effect_names(manifest: dict[str, Any]) -> tuple[str, ...]:
    existing = tuple(
        label
        for name, label in (
            ("color_cleanup", "cleanup"),
            ("shading", "shading"),
            ("local_sharpening", "Local sharpening"),
            ("local_exposure", "Local exposure"),
            ("local_tone_curve", "Local tone curve"),
            ("local_texture", "Local texture"),
            ("shadow_fade", "Shadow fade"),
            ("spatial_fade", "Fade into background"),
        )
        if manifest.get(name, {}).get("enabled") and manifest[name].get("stale")
    )
    rim = manifest.get("rim_light")
    return (
        (*existing, "Rim Light")
        if rim is not None and rim_enabled(rim) and rim["stale"]
        else existing
    )


def effects_stale(manifest: dict[str, Any]) -> bool:
    return bool(stale_effect_names(manifest))


def inherit_shading(
    project: Path,
    parent: str,
    stage: Path,
    developed_id: str,
    alpha: np.ndarray | None = None,
    *,
    assets: dict[str, Any],
) -> dict[str, Any] | None:
    manifest = read_revision(project, parent, developed_id)
    record = manifest.get("shading")
    if record is None:
        return None
    record = dict(record)
    inherit_revision_files(project, parent, stage, assets, SHADING_FILES)
    if alpha is not None and record["enabled"]:
        record["stale"] = not np.array_equal(
            scalar16(stage_asset(project, stage, assets, "effects/shading/alpha16.png")), alpha
        )
    return record


def saved_shading(
    project: Path,
    revision: str,
    alpha: np.ndarray,
    manifest: dict[str, Any],
    *,
    effects_off: bool = False,
):
    record = manifest.get("shading")
    if record is None:
        return None, 0.0
    validate_shading(record["settings"])
    weight = scalar16(saved_asset(project, f"revisions/{revision}/shadow_weight16.png"))
    dependency = scalar16(saved_asset(project, f"revisions/{revision}/effects/shading/alpha16.png"))
    support = scalar16(saved_asset(project, f"revisions/{revision}/effects/shading/support16.png"))
    protection = scalar16(
        saved_asset(project, f"revisions/{revision}/effects/shading/protection16.png")
    )
    if (
        any(value.shape != alpha.shape for value in (weight, dependency, support, protection))
        or type(record.get("enabled")) is not bool
        or type(record.get("stale")) is not bool
        or record.get("developed_id") != manifest["developed_id"]
        or record["enabled"] != record["settings"]["enabled"]
        or record["opacity"] != record["settings"]["opacity"]
        or np.any(weight[(protection != 0) | (support == 0)] != 0)
        or record["enabled"]
        and record["stale"] != (not np.array_equal(dependency, alpha))
    ):
        raise ProjectError("Invalid saved shading dependency/protection/status")
    return (
        (None, 0.0)
        if effects_off or effects_stale(manifest) or not record["enabled"]
        else (weight, record["opacity"])
    )


def inherit_exposure(
    project: Path,
    parent: str,
    stage: Path,
    developed_id: str,
    alpha: np.ndarray | None = None,
    rgb_protection: np.ndarray | None = None,
    *,
    assets: dict[str, Any],
) -> dict[str, Any] | None:
    manifest = read_revision(project, parent, developed_id)
    previous = manifest.get("local_exposure")
    if previous is None:
        return None
    record = dict(previous)
    directory = stage / "effects/exposure"
    directory.mkdir(parents=True, exist_ok=True)
    inherit_revision_files(
        project,
        parent,
        stage,
        assets,
        tuple(
            "effects/exposure/" + name
            for name in (*EXPOSURE_FILES, *(("area.json",) if record["area_sha256"] else ()))
        ),
    )
    if alpha is not None:
        record["stale"] = bool(
            record["enabled"]
            and not np.array_equal(
                scalar16(stage_asset(project, stage, assets, "effects/exposure/alpha16.png")), alpha
            )
        )
    if rgb_protection is not None:
        protection = scalar16(
            stage_asset(project, stage, assets, "effects/exposure/protection16.png")
        )
        protection[rgb_protection] = 65535
        Image.fromarray(protection).save(directory / "protection16.png")
        record["protection_sha256"] = digest(
            (stage_asset(project, stage, assets, "effects/exposure/protection16.png")).read_bytes()
        )
    (directory / "settings.json").write_bytes(_json_bytes(record))
    return record


def inherit_shadow_fade(
    project: Path,
    parent: str,
    stage: Path,
    developed_id: str,
    alpha: np.ndarray | None = None,
    rgb_protection: np.ndarray | None = None,
    *,
    assets: dict[str, Any],
) -> dict[str, Any] | None:
    manifest = read_revision(project, parent, developed_id)
    previous = manifest.get("shadow_fade")
    if previous is None:
        return None
    record = dict(previous)
    directory = stage / "effects/shadow-fade"
    directory.mkdir(parents=True, exist_ok=True)
    inherit_revision_files(
        project,
        parent,
        stage,
        assets,
        tuple("effects/shadow-fade/" + name for name in shadow_fade_files(record)),
    )
    if alpha is not None:
        record["stale"] = bool(
            record["enabled"]
            and not np.array_equal(
                scalar16(stage_asset(project, stage, assets, "effects/shadow-fade/alpha16.png")),
                alpha,
            )
        )
    if rgb_protection is not None:
        protection = scalar16(
            stage_asset(project, stage, assets, "effects/shadow-fade/protection16.png")
        )
        protection[rgb_protection] = 65535
        Image.fromarray(protection).save(directory / "protection16.png")
        record["protection_sha256"] = digest(
            (
                stage_asset(project, stage, assets, "effects/shadow-fade/protection16.png")
            ).read_bytes()
        )
    (directory / "settings.json").write_bytes(_json_bytes(record))
    return record


def inherit_local_sharpening(
    project: Path,
    parent: str,
    stage: Path,
    developed_id: str,
    alpha: np.ndarray | None = None,
    rgb_protection: np.ndarray | None = None,
    *,
    assets: dict[str, Any],
) -> dict[str, Any] | None:
    manifest = read_revision(project, parent, developed_id)
    previous = manifest.get("local_sharpening")
    if previous is None:
        return None
    record = dict(previous)
    directory = stage / "effects/sharpening"
    directory.mkdir(parents=True, exist_ok=True)
    inherit_revision_files(
        project,
        parent,
        stage,
        assets,
        tuple(
            "effects/sharpening/" + name
            for name in (*SHARPENING_FILES, *(("area.json",) if record["area_sha256"] else ()))
        ),
    )
    if alpha is not None:
        record["stale"] = bool(
            record["enabled"]
            and not np.array_equal(
                scalar16(stage_asset(project, stage, assets, "effects/sharpening/alpha16.png")),
                alpha,
            )
        )
    if rgb_protection is not None:
        protection = scalar16(
            stage_asset(project, stage, assets, "effects/sharpening/protection16.png")
        )
        protection[rgb_protection] = 65535
        Image.fromarray(protection).save(directory / "protection16.png")
        record["protection_sha256"] = digest(
            (
                stage_asset(project, stage, assets, "effects/sharpening/protection16.png")
            ).read_bytes()
        )
    (directory / "settings.json").write_bytes(_json_bytes(record))
    return record


def inherit_spatial_fade(
    project: Path,
    parent: str,
    stage: Path,
    developed_id: str,
    alpha: np.ndarray | None = None,
    rgb_protection: np.ndarray | None = None,
    *,
    assets: dict[str, Any],
) -> dict[str, Any] | None:
    manifest = read_revision(project, parent, developed_id)
    previous = manifest.get("spatial_fade")
    if previous is None:
        return None
    record = dict(previous)
    directory = stage / "effects/spatial-fade"
    directory.mkdir(parents=True, exist_ok=True)
    inherit_revision_files(
        project,
        parent,
        stage,
        assets,
        tuple("effects/spatial-fade/" + name for name in spatial_fade_files(record)),
    )
    if alpha is not None:
        record["stale"] = bool(
            record["enabled"]
            and not np.array_equal(
                scalar16(stage_asset(project, stage, assets, "effects/spatial-fade/alpha16.png")),
                alpha,
            )
        )
    if rgb_protection is not None:
        protection = scalar16(
            stage_asset(project, stage, assets, "effects/spatial-fade/protection16.png")
        )
        protection[rgb_protection] = 65535
        Image.fromarray(protection).save(directory / "protection16.png")
        record["protection_sha256"] = digest(
            (
                stage_asset(project, stage, assets, "effects/spatial-fade/protection16.png")
            ).read_bytes()
        )
    (directory / "settings.json").write_bytes(_json_bytes(record))
    return record


def saved_spatial_fade(
    project: Path,
    revision: str,
    alpha: np.ndarray,
    manifest: dict[str, Any],
    *,
    effects_off: bool = False,
    spatial_fade_off: bool = False,
) -> SpatialFadeOperands | None:
    saved = read_spatial_fade(
        project, saved_asset(project, f"revisions/{revision}"), manifest, alpha
    )
    if (
        saved is None
        or effects_off
        or spatial_fade_off
        or effects_stale(manifest)
        or not saved.record["enabled"]
    ):
        return None
    return saved


def inherit_cleanup(
    project: Path,
    parent: str,
    stage: Path,
    developed_id: str,
    alpha: np.ndarray | None = None,
    foreground: np.ndarray | None = None,
    rgb_protection: np.ndarray | None = None,
    *,
    assets: dict[str, Any],
) -> dict[str, Any] | None:
    """Carry actual saved assets; refresh dependency status after an alpha operation."""
    manifest = read_revision(project, parent, developed_id)
    record = manifest.get("color_cleanup")
    if record is None:
        return None
    record = dict(record)
    inherit_revision_files(project, parent, stage, assets, EFFECT_FILES)
    if alpha is not None and record["enabled"]:
        dependency = scalar16(stage_asset(project, stage, assets, "effects/alpha16.png"))
        record["stale"] = not np.array_equal(dependency, alpha)
        if foreground is not None and rgb_protection is not None:
            # The alpha operation already validated these explicit saved-value RGB locks
            # against its own write support. Layer selection must not override them.
            corrected = tifffile.imread(stage_asset(project, stage, assets, "corrected_rgb16.tif"))
            if np.any(corrected[rgb_protection] != foreground[rgb_protection]):
                corrected[rgb_protection] = foreground[rgb_protection]
                write_developed(stage / "corrected_rgb16.tif", corrected)
    return record


def read_cleanup(
    project: Path,
    revision: str,
    foreground: np.ndarray,
    alpha: np.ndarray,
    manifest: dict[str, Any],
) -> np.ndarray | None:
    """Validate saved cleanup independently of appearance rendering, including OFF operands."""
    from .export import read_rgb16

    record = manifest.get("color_cleanup")
    if record:
        if (
            not isinstance(record, dict)
            or type(record.get("enabled")) is not bool
            or type(record.get("stale")) is not bool
            or record.get("developed_id") != manifest["developed_id"]
        ):
            raise ProjectError("Invalid saved cleanup identity/status")
        corrected = read_rgb16(saved_asset(project, f"revisions/{revision}/corrected_rgb16.tif"))
        dependency = scalar16(saved_asset(project, f"revisions/{revision}/effects/alpha16.png"))
        support = scalar16(saved_asset(project, f"revisions/{revision}/effects/support16.png"))
        with Image.open(
            saved_asset(project, f"revisions/{revision}/supports/protection.png")
        ) as image:
            protection = np.array(image) != 0
        if protection.shape != alpha.shape:
            raise ProjectError("Invalid saved RGB protection dimensions")
        if corrected.shape != foreground.shape:
            raise ProjectError("Invalid corrected RGB16 dimensions")
        if record["enabled"] and np.any(corrected[protection] != foreground[protection]):
            raise ProjectError("Saved corrected RGB violates explicit RGB locks")
        if (
            corrected.shape != foreground.shape
            or dependency.shape != alpha.shape
            or support.shape != alpha.shape
            or record["enabled"]
            and record["stale"] != (not np.array_equal(dependency, alpha))
        ):
            raise ProjectError("Invalid saved cleanup dependency/status")
    return corrected if record else None


def selected_foreground(
    project: Path,
    revision: str,
    foreground: np.ndarray,
    alpha: np.ndarray,
    manifest: dict[str, Any],
    *,
    effects_off: bool = False,
    sharpening_off: bool = False,
    exposure_off: bool = False,
    tone_curve_off: bool = False,
    texture_off: bool = False,
    rim_off: bool = False,
    shadow_fade_off: bool = False,
    shadow_reduction_off: bool = False,
) -> np.ndarray:
    """Render a published revision after validated_layer_inputs has checked its geometry."""
    directory = saved_asset(project, f"revisions/{revision}")
    record = manifest.get("color_cleanup")
    corrected = read_cleanup(project, revision, foreground, alpha, manifest)
    unexposed = (
        corrected
        if corrected is not None
        and record is not None
        and record["enabled"]
        and not effects_off
        and not record["stale"]
        else foreground
    )
    unexposed = selected_local_sharpening(
        project,
        directory,
        unexposed,
        alpha,
        manifest,
        sharpening_off=sharpening_off or effects_off,
    )
    exposed = selected_exposure(
        project,
        directory,
        unexposed,
        alpha,
        manifest,
        exposure_off=exposure_off or effects_off,
    )[0]
    return select_post_exposure_foreground(
        project,
        directory,
        exposed,
        alpha,
        manifest,
        effects_off=effects_off,
        tone_curve_off=tone_curve_off,
        texture_off=texture_off,
        rim_off=rim_off,
        shadow_fade_off=shadow_fade_off,
        shadow_reduction_off=shadow_reduction_off,
        verify_area_geometry=False,
    )


def select_post_exposure_foreground(
    project: Path,
    directory: Path,
    foreground: np.ndarray,
    alpha: np.ndarray,
    manifest: dict[str, Any],
    *,
    effects_off: bool = False,
    tone_curve_off: bool = False,
    texture_off: bool = False,
    rim_off: bool = False,
    shadow_fade_off: bool = False,
    shadow_reduction_off: bool = False,
    verify_area_geometry: bool = True,
) -> np.ndarray:
    curved = selected_local_tone_curve(
        project,
        directory,
        foreground,
        alpha,
        manifest,
        tone_curve_off=tone_curve_off or effects_off,
        verify_geometry=verify_area_geometry,
    )
    texture = read_local_texture(
        project, directory, manifest, alpha, verify_geometry=verify_area_geometry
    )
    if (
        texture is not None
        and texture.record["enabled"]
        and not texture.record["stale"]
        and not (effects_off or texture_off)
    ):
        curved = apply_local_texture(
            curved, alpha, texture.support, texture.protection, texture.record["settings"]
        )
    rim = manifest.get("rim_light")
    if (
        rim is not None
        and rim_enabled(rim)
        and rim["settings"]["amount"]
        and not (effects_off or rim_off or rim["stale"])
    ):
        operands = read_rim(project, directory, manifest, current_alpha=alpha)
        assert operands is not None
        curved = apply_rim(
            curved, alpha, operands.protection, operands.weight16, operands.record["settings"]
        )
    return selected_shadow_fade(
        project,
        directory,
        curved,
        alpha,
        manifest,
        shadow_fade_off=shadow_fade_off or effects_off,
        shadow_reduction_off=shadow_reduction_off,
    )


def saved_effect_lock_layers(project: Path, revision: str, developed_id: str):
    """Prepared lock snapshots bind the inherited complete appearance, before new guides apply."""
    from .export import saved_layers
    from .repair import prepared_parent_layers

    manifest = read_revision(project, revision, developed_id)
    if manifest["kind"] == "prepare":
        parent = prepared_parent_layers(project, revision, developed_id)
        require_prepared_rim(manifest, parent)
        if manifest.get("color_cleanup") != parent.get("color_cleanup") or revision_hashes(
            manifest
        ).get("corrected_rgb16.tif") != revision_hashes(parent).get("corrected_rgb16.tif"):
            raise ProjectError("Prepared lock must retain its inherited corrected RGB")
        if manifest.get("local_exposure") != parent.get("local_exposure") or any(
            revision_hashes(manifest).get(name) != revision_hashes(parent).get(name)
            for name in revision_hashes(parent)
            if name.startswith("effects/exposure/")
        ):
            raise ProjectError("Prepared lock must retain inherited local exposure")
        if manifest.get("shadow_fade") != parent.get("shadow_fade") or any(
            revision_hashes(manifest).get(name) != revision_hashes(parent).get(name)
            for name in revision_hashes(parent)
            if name.startswith("effects/shadow-fade/") or name == "base_alpha16.png"
        ):
            raise ProjectError("Prepared lock must retain inherited Shadow fade and alpha")
        if manifest.get("local_sharpening") != parent.get("local_sharpening") or any(
            revision_hashes(manifest).get(name) != revision_hashes(parent).get(name)
            for name in revision_hashes(parent)
            if name.startswith("effects/sharpening/") or name == "base_alpha16.png"
        ):
            raise ProjectError("Prepared lock must retain inherited Local sharpening and alpha")
        for effect, prefix, label in (
            ("local_tone_curve", TONE_CURVE_PREFIX, "Local tone curve"),
            ("local_texture", TEXTURE_PREFIX, "Local texture"),
        ):
            if effect not in manifest and effect not in parent:
                continue
            before, prepared = revision_hashes(parent), revision_hashes(manifest)
            dependencies = {
                name for name in before.keys() | prepared.keys() if name.startswith(prefix)
            } | {"base_alpha16.png"}
            if manifest.get(effect) != parent.get(effect) or any(
                before.get(name) != prepared.get(name) for name in dependencies
            ):
                raise ProjectError(f"Prepared lock must retain inherited {label} and alpha")
        if manifest.get("spatial_fade") != parent.get("spatial_fade") or any(
            manifest["files"].get(name) != parent["files"].get(name)
            for name in parent["files"]
            if name.startswith("effects/spatial-fade/")
        ):
            raise ProjectError("Prepared lock must retain inherited spatial fade")
        revision = parent["revision"]
    return saved_layers(project, revision, developed_id)


def saved_overview_effects(
    project: Path,
    directory: Path,
    manifest: dict[str, Any],
    alpha: np.ndarray,
    *,
    has_backdrop: bool,
    effects_off: bool,
    retained_bytes: int,
    protection: np.ndarray | None = None,
    crops: list[list[int]] | None = None,
    complete_ancestor: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Load native Result operands for the current stage or its completed donor."""
    from .export import load_native_stars, loaded_finish_bytes

    mist = saved_mist(project, directory, manifest, effects_off=effects_off)
    cloud = saved_cloud(project, directory, manifest, effects_off=effects_off)
    finish_options = {}
    finish_manifest = complete_ancestor or manifest
    if not effects_off and any(name in finish_manifest for name in FINISH_EFFECTS):
        if "files" in finish_manifest:
            finish_directory = (
                saved_asset(project, f"revisions/{finish_manifest['revision']}")
                if complete_ancestor is not None
                else directory
            )
            finish = read_result_finish(project, finish_directory, finish_manifest)
        else:
            finish = read_staged_result_finish(
                project,
                directory,
                manifest["assets"],
                manifest["developed_id"],
                {name: manifest[name] for name in FINISH_EFFECTS if name in manifest},
            )
        finish_options["finish"] = finish
    if effects_off or "stars" not in (complete_ancestor or manifest):
        return {"cloud": cloud, "mist": mist, "stars": None, **finish_options}
    if "finish" in finish_options:
        size = (alpha.shape[1], alpha.shape[0])
        retained_bytes += loaded_finish_bytes(finish_options["finish"], size, size, projected=False)
    if complete_ancestor is not None:
        # Prepared guide revisions carry no renderable Stars alpha. The repair's
        # before panel depicts the completed donor with its original hard locks.
        manifest = complete_ancestor
        directory = saved_asset(project, f"revisions/{manifest['revision']}")
    stars = load_native_stars(
        project,
        directory,
        manifest,
        alpha16=alpha,
        protection=protection,
        crops=crops,
        effects_off=effects_off,
        retained_bytes=retained_bytes,
        extra_result_panel=None
        if separate_result_panel(has_backdrop or cloud is not None, mist)
        else "overview",
    )
    return {"cloud": cloud, "mist": mist, "stars": stars, **finish_options}


def run_effects(
    project: Path,
    operation: dict[str, Any],
    request_file: Path | None,
    *,
    expected_revision_manifest_sha256: str | None = None,
    expected_authoring_digest: str | None = None,
    classified_stars_bytes: bytes | None = None,
    classified_rim_bytes: bytes | None = None,
    surface_material_input: "SurfaceMaterial | None" = None,
) -> dict[str, Any]:
    """Caller holds the canonical writer lock; preserve all prior complete revisions."""
    from .background_pattern import (
        PATTERN_FILES,
        PatternOperands,
        display_background,
        normalize_background_pattern,
        pattern_algorithm,
        pattern_resource_bytes,
        pattern_visible,
        saved_pattern,
        stage_background_pattern,
    )
    from .export import preflight_stars_review_product, publish_artifacts, read_rgb16, saved_layers
    from .operations import (
        _input_file,
        _reject_pending_guidance,
        _same_effective_recipe,
        draft_digest,
        guidance_draft_digest,
    )
    from .review import write_revision_overview

    required = {
        "schema_version",
        "kind",
        "developed_id",
        "base_revision",
        "inputs_digest",
        "scope_xyxy",
        "candidate_comparison",
    }
    if (
        not required <= set(operation)
        or set(operation)
        - required
        - {
            "background",
            "background_light",
            "background_pattern",
            "mist",
            "cloud",
            "stars",
            "rim_light",
            *FINISH_EFFECTS,
            "support_file",
            "color_cleanup",
            "shading",
            "shading_protection_file",
            "opacity_only",
            "local_sharpening",
            "local_exposure",
            "local_tone_curve",
            "tone_curve_area",
            "tone_curve_protection_file",
            "tone_curve_settings_only",
            "local_texture",
            "texture_area",
            "texture_settings_only",
            "exposure_area",
            "exposure_protection_file",
            "exposure_amount_only",
            "shadow_fade",
            "shadow_fade_area",
            "shadow_fade_protection_file",
            "shadow_fade_amount_only",
            "sharpening_area",
            "sharpening_protection_file",
            "sharpening_amount_only",
            "spatial_fade",
            "spatial_fade_protection_file",
            "fade_reduction",
        }
        or type(operation["schema_version"]) is not int
        or operation["schema_version"] != 2
        or operation["kind"] != "effects"
        or type(operation["candidate_comparison"]) is not bool
    ):
        raise ProjectError("Invalid schema-2 effects request")
    stars_changed = "stars" in operation
    stars_request = None
    stars_placement = None
    stars_layout_visits = 0
    rim_changed = "rim_light" in operation
    rim_request = None
    if rim_changed and set(operation) != required | {"rim_light"}:
        raise ProjectError("Rim Light must be an exclusive effects operation")
    finish_names = set(operation).intersection(FINISH_EFFECTS)
    finish_kind = next(iter(finish_names), None)
    if finish_kind is not None and set(operation) != required | {finish_kind}:
        raise ProjectError("Result finishing must be an exclusive effects operation")
    if surface_material_input is not None and (
        finish_kind != "surface_texture" or request_file is not None
    ):
        raise ProjectError("Frozen Surface texture material requires its trusted Apply request")
    mist_changed = "mist" in operation
    mist_request = None
    cloud_changed = "cloud" in operation
    cloud_request = None
    if mist_changed and set(operation) != required | {"mist"}:
        raise ProjectError("Mist must be an exclusive effects operation")
    if cloud_changed and set(operation) != required | {"cloud"}:
        raise ProjectError("Cloud must be an exclusive effects operation")
    tone_fields = {"tone_curve_area", "tone_curve_protection_file", "tone_curve_settings_only"}
    tone_changed = "local_tone_curve" in operation
    tone_replacement = False
    if tone_changed:
        tone_settings = operation["local_tone_curve"]
        validate_local_tone_curve(tone_settings)
        if set(operation) - required - tone_fields - {"local_tone_curve", "support_file"}:
            raise ProjectError("Local tone curve must be an exclusive effects operation")
        settings_only = operation.get("tone_curve_settings_only", False)
        if type(settings_only) is not bool:
            raise ProjectError("tone_curve_settings_only must be boolean")
        tone_replacement = tone_settings["enabled"] and not settings_only
        area_fields = set(operation) & {
            "support_file",
            "tone_curve_area",
            "tone_curve_protection_file",
        }
        if tone_replacement and area_fields not in (
            {"tone_curve_area"},
            {"support_file", "tone_curve_protection_file"},
        ):
            raise ProjectError("Local tone curve requires exactly one registered area source")
        if not tone_replacement and area_fields:
            raise ProjectError("Tone curve settings-only/disable cannot replace area or protection")
    elif set(operation) & tone_fields:
        raise ProjectError("Tone curve fields require local_tone_curve settings")
    texture_changed = "local_texture" in operation
    texture_fields = {"texture_area", "texture_settings_only"}
    if texture_changed:
        validate_local_texture(operation["local_texture"])
        if set(operation) - required - texture_fields - {"local_texture"}:
            raise ProjectError("Local texture must be an exclusive effects operation")
        settings_only = operation.get("texture_settings_only", False)
        if type(settings_only) is not bool:
            raise ProjectError("texture_settings_only must be boolean")
        if operation["local_texture"]["enabled"]:
            if ("texture_area" in operation) == settings_only:
                raise ProjectError("Local texture requires an authored area or settings-only Apply")
        elif set(operation) & texture_fields:
            raise ProjectError("Disabling Local texture cannot replace area or apply settings")
    elif set(operation) & texture_fields:
        raise ProjectError("Texture area fields require local_texture settings")
    spatial_changed = "spatial_fade" in operation
    reduction_changed = "fade_reduction" in operation
    if reduction_changed:
        reduction_request = operation["fade_reduction"]
        if (
            set(operation) != required | {"fade_reduction"}
            or not isinstance(reduction_request, dict)
            or set(reduction_request) != {"target", "area"}
            or reduction_request["target"] not in ("spatial_fade", "shadow_fade")
        ):
            raise ProjectError("Fade reduction requires one exclusive saved effect target and area")
    if spatial_changed:
        if set(operation) - required - {"spatial_fade", "spatial_fade_protection_file"}:
            raise ProjectError("Spatial fade must be an exclusive effects operation")
    elif "spatial_fade_protection_file" in operation:
        raise ProjectError("Spatial protection requires spatial fade settings")
    background_changed = "background" in operation
    light_changed = "background_light" in operation
    if light_changed and set(operation) != required | {"background_light"}:
        raise ProjectError("Background light must be an exclusive effects operation")
    pattern_changed = "background_pattern" in operation
    if pattern_changed and set(operation) != required | {"background_pattern"}:
        raise ProjectError("Background pattern must be an exclusive effects operation")
    if background_changed:
        from .background import validate_background

        validate_background(operation["background"])
        if set(operation) != required | {"background"}:
            raise ProjectError("Background must be an exclusive effects operation")
    sharpening_changed = "local_sharpening" in operation
    sharpening_fields = {"sharpening_area", "sharpening_protection_file", "sharpening_amount_only"}
    if sharpening_changed:
        validate_local_sharpening(operation["local_sharpening"])
        if set(operation) - required - sharpening_fields - {"local_sharpening", "support_file"}:
            raise ProjectError("Local sharpening must be an exclusive effects operation")
        if type(operation.get("sharpening_amount_only", False)) is not bool:
            raise ProjectError("sharpening_amount_only must be boolean")
        sharpening_reuse = (
            operation.get("sharpening_amount_only", False)
            or not operation["local_sharpening"]["enabled"]
        )
        if sharpening_reuse and set(operation) & {
            "support_file",
            "sharpening_area",
            "sharpening_protection_file",
        }:
            raise ProjectError("Sharpening amount-only/disable cannot replace area or protection")
        if not sharpening_reuse and not (
            "sharpening_area" in operation
            and not set(operation) & {"support_file", "sharpening_protection_file"}
            or "sharpening_area" not in operation
            and {"support_file", "sharpening_protection_file"} <= set(operation)
        ):
            raise ProjectError("Sharpening rebuild requires exactly one registered area source")
    elif set(operation) & sharpening_fields:
        raise ProjectError("Sharpening fields require local_sharpening settings")
    fade_changed = "shadow_fade" in operation
    exposure_changed = "local_exposure" in operation
    exposure_fields = {"exposure_area", "exposure_protection_file", "exposure_amount_only"}
    if exposure_changed:
        validate_exposure(operation["local_exposure"])
        if set(operation) & {
            "color_cleanup",
            "shading",
            "shading_protection_file",
            "opacity_only",
            "shadow_fade",
            "shadow_fade_area",
            "shadow_fade_amount_only",
            "shadow_fade_protection_file",
        }:
            raise ProjectError("Local exposure must be a separate effects operation")
        if type(operation.get("exposure_amount_only", False)) is not bool:
            raise ProjectError("exposure_amount_only must be boolean")
        reuse = (
            operation.get("exposure_amount_only", False)
            or not operation["local_exposure"]["enabled"]
        )
        if reuse and set(operation) & {"support_file", "exposure_area", "exposure_protection_file"}:
            raise ProjectError("Exposure amount-only/disable cannot replace area or protection")
        if not reuse and not (
            (
                "exposure_area" in operation
                and not set(operation) & {"support_file", "exposure_protection_file"}
            )
            or (
                "exposure_area" not in operation
                and {"support_file", "exposure_protection_file"} <= set(operation)
            )
        ):
            raise ProjectError("Exposure rebuild requires exactly one registered area source")
    elif (
        set(operation) & exposure_fields
        or not fade_changed
        and not sharpening_changed
        and not tone_changed
        and not texture_changed
        and not background_changed
        and not light_changed
        and not pattern_changed
        and not spatial_changed
        and not reduction_changed
        and not mist_changed
        and not cloud_changed
        and not stars_changed
        and not rim_changed
        and finish_kind is None
        and "support_file" not in operation
    ):
        raise ProjectError("Invalid effects support/exposure fields")
    fade_fields = {"shadow_fade_area", "shadow_fade_protection_file", "shadow_fade_amount_only"}
    if fade_changed:
        validate_shadow_fade(operation["shadow_fade"])
        if set(operation) & {
            "color_cleanup",
            "shading",
            "shading_protection_file",
            "opacity_only",
            "local_sharpening",
            "local_exposure",
        }:
            raise ProjectError("Shadow fade must be a separate effects operation")
        if type(operation.get("shadow_fade_amount_only", False)) is not bool:
            raise ProjectError("shadow_fade_amount_only must be boolean")
        fade_reuse = (
            operation.get("shadow_fade_amount_only", False)
            or not operation["shadow_fade"]["enabled"]
        )
        if fade_reuse and set(operation) & {
            "support_file",
            "shadow_fade_area",
            "shadow_fade_protection_file",
        }:
            raise ProjectError("Shadow fade amount-only/disable cannot replace area or protection")
        if not fade_reuse and not (
            "shadow_fade_area" in operation
            and not set(operation) & {"support_file", "shadow_fade_protection_file"}
            or "shadow_fade_area" not in operation
            and {"support_file", "shadow_fade_protection_file"} <= set(operation)
        ):
            raise ProjectError("Shadow fade rebuild requires exactly one registered area source")
    elif set(operation) & fade_fields:
        raise ProjectError("Shadow fade fields require shadow_fade settings")
    operation = json.loads(_json_bytes(operation))
    if tone_changed:
        tone_settings = operation["local_tone_curve"]
    if reduction_changed:
        reduction_request = operation["fade_reduction"]

    def read_request(path: Path) -> bytes:
        if finish_kind is not None:
            return read_finish_request_bytes(path)
        if rim_changed:
            return read_rim_request_bytes(path)
        if stars_changed:
            return read_stars_request_bytes(path)
        if cloud_changed:
            return read_cloud_request_bytes(path)
        if mist_changed:
            return read_mist_request_bytes(path)
        return path.read_bytes()

    request_bytes = read_request(request_file) if request_file else _json_bytes(operation)
    if finish_kind is not None:
        request_snapshot = parse_finish_json(request_bytes)
    elif rim_changed:
        request_snapshot = parse_rim_request(request_bytes)
        if classified_rim_bytes is not None and classified_rim_bytes != request_bytes:
            raise ProjectError("Stale Rim Light request changed since classification")
    elif stars_changed:
        request_snapshot = parse_stars_json(request_bytes)
        if classified_stars_bytes is not None and classified_stars_bytes != request_bytes:
            raise ProjectError("Stale Stars request changed since classification")
    elif cloud_changed:
        request_snapshot = parse_cloud_json(request_bytes)
    elif mist_changed:
        request_snapshot = parse_mist_json(request_bytes, request=True)
    else:
        request_snapshot = (
            parse_texture_json(request_bytes) if texture_changed else json.loads(request_bytes)
        )
    if request_snapshot != operation or (
        (
            tone_changed
            or texture_changed
            or mist_changed
            or cloud_changed
            or stars_changed
            or rim_changed
            or finish_kind is not None
        )
        and _json_bytes(request_snapshot) != _json_bytes(operation)
    ):
        raise ProjectError("Stale effects request file")
    project = _root(project)
    if rim_changed:
        rim_request = preflight_rim_operation(project, request_snapshot)
    if stars_changed:
        stars_request = preflight_stars_operation(project, request_snapshot)
    if mist_changed or cloud_changed:
        source_record = _read_json(project, "source.json")
        metadata = source_record["metadata"]
        native_width, native_height = metadata["width"], metadata["height"]
        if cloud_changed:
            cloud_request = validate_cloud_request(
                request_snapshot["cloud"],
                source_record["developed_id"],
                native_width,
                native_height,
            )
        else:
            mist_request = validate_mist_request(
                request_snapshot["mist"], source_record["developed_id"], native_width, native_height
            )
        if coordinates(operation["scope_xyxy"], native_width, native_height, box=True) != [
            0,
            0,
            native_width,
            native_height,
        ]:
            raise ProjectError(
                f"{'Cloud' if cloud_changed else 'Mist'} scope must cover the full native image"
            )
    finish_change = None
    finish_material = None
    finish_estimate = 0
    surface_import = None
    finish_apply = False
    if finish_kind is not None:
        source_record = _read_json(project, "source.json")
        metadata = source_record["metadata"]
        size = metadata["width"], metadata["height"]
        finish_change = validate_finish_request(
            finish_kind, request_snapshot[finish_kind], source_record["developed_id"], size
        )
        if operation["developed_id"] != source_record["developed_id"]:
            raise ProjectError("Stale Result finishing developed identity")
        if coordinates(operation["scope_xyxy"], *size, box=True) != [0, 0, *size]:
            raise ProjectError("Result finishing scope must cover the full native image")
        light_state = _read_json(project, "state.json")
        finish_parent = light_state["working_revision"]
        if (
            not isinstance(finish_parent, str)
            or re.fullmatch(r"rev-[0-9]{3,}", finish_parent) is None
            or operation["base_revision"] != finish_parent
            or operation["inputs_digest"] != draft_digest(project)
        ):
            raise ProjectError("Stale Result finishing base revision or draft identity")
        finish_apply = finish_change["action"] == "apply"
        if (
            finish_apply
            and finish_parent != light_state["accepted_revision"]
            and not operation["candidate_comparison"]
        ):
            raise ProjectError(
                f"{finish_label(finish_kind)} requires accepted base or explicit candidate comparison"
            )
        finish_directory = saved_asset(project, f"revisions/{finish_parent}")
        finish_parent_manifest = _read_json(project, f"revisions/{finish_parent}/manifest.json")
        if finish_kind == "surface_texture" and finish_apply:
            selector = finish_change["material"]
            if selector["kind"] == "provided" and request_file is not None:
                raise ProjectError("CLI cannot supply a provided Surface texture material")
            if selector["kind"] == "png-file" and surface_material_input is None:
                finish_material, material_path, material_signature = read_surface_import(
                    project, selector
                )
                surface_import = (
                    material_path,
                    material_signature,
                    selector["source_encoded_sha256"],
                )
            else:
                finish_material = resolve_finish_material(
                    project,
                    finish_directory,
                    finish_parent_manifest,
                    selector,
                    material_input=surface_material_input,
                )
        elif surface_material_input is not None:
            raise ProjectError("Only Surface texture Apply can consume frozen material")
        if finish_apply or any(name in finish_parent_manifest for name in FINISH_EFFECTS):
            finish_estimate = preflight_finish_action(
                project,
                finish_directory,
                finish_parent_manifest,
                size,
                finish_material,
                rebuild_clear=False,
                authored_clear=finish_apply and bool(finish_change["clear_area"]["regions"]),
                retained_bytes=34 * size[0] * size[1],
            )
    state = read_project(project)

    def recheck_viewer_authoring() -> None:
        if (
            expected_authoring_digest is not None
            and guidance_draft_digest(project) != expected_authoring_digest
        ):
            raise ProjectError("Stale viewer authoring identity; reload current project")

    recheck_viewer_authoring()
    _reject_pending_guidance(project)
    if (
        operation["developed_id"] != state["developed_id"]
        or operation["base_revision"] != state["working_revision"]
        or operation["inputs_digest"] != draft_digest(project)
    ):
        raise ProjectError("Stale effects master, base revision or draft identity")
    parent = state["working_revision"]
    cleanup_changed = "color_cleanup" in operation or not (
        "shading" in operation
        or exposure_changed
        or sharpening_changed
        or tone_changed
        or texture_changed
        or fade_changed
        or background_changed
        or light_changed
        or pattern_changed
        or spatial_changed
        or reduction_changed
        or mist_changed
        or cloud_changed
        or stars_changed
        or rim_changed
        or finish_kind is not None
    )
    settings = operation.get(
        "color_cleanup",
        tomllib.loads(saved_asset(project, "recipe.toml").read_text())["color_cleanup"],
    )
    validate_cleanup(settings)
    enabled = settings["enabled"] and settings["strength"] != 0
    if (
        cleanup_changed
        and enabled
        and parent != state["accepted_revision"]
        and not operation["candidate_comparison"]
    ):
        raise ProjectError("Cleanup requires accepted base or explicit candidate comparison")
    foreground, alpha, manifest = saved_layers(
        project, parent, state["developed_id"], effects_off=True
    )
    source, _ = load_developed(project, state["developed_id"])
    height, width = alpha.shape
    if finish_estimate == 0 and any(name in manifest for name in FINISH_EFFECTS):
        finish_estimate = preflight_finish_action(
            project,
            saved_asset(project, f"revisions/{parent}"),
            manifest,
            (width, height),
            None,
            rebuild_clear=False,
            retained_bytes=source.nbytes + foreground.nbytes,
        )
    scope = coordinates(operation["scope_xyxy"], width, height, box=True)
    mist_apply = mist_request is not None and mist_request["action"] == "apply"
    cloud_apply = cloud_request is not None and cloud_request["action"] == "apply"
    stars_apply = stars_request is not None and stars_request["action"] in ("apply", "edit")
    stars_edit = stars_request is not None and stars_request["action"] == "edit"
    rim_apply = rim_request is not None and rim_request["action"] == "apply"
    if (
        (mist_apply or cloud_apply or stars_apply or rim_apply or finish_apply)
        and parent != state["accepted_revision"]
        and not operation["candidate_comparison"]
    ):
        name = (
            finish_label(finish_kind)
            if finish_apply and finish_kind is not None
            else "Rim Light"
            if rim_apply
            else "Stars"
            if stars_apply
            else "Cloud"
            if cloud_apply
            else "Mist"
        )
        raise ProjectError(f"{name} requires accepted base or explicit candidate comparison")
    if light_changed:
        from .background_light import validate_background_light

        validate_background_light(operation["background_light"], width, height)
        if scope != [0, 0, width, height]:
            raise ProjectError("Background light scope must cover the full native image")
        if parent != state["accepted_revision"] and not operation["candidate_comparison"]:
            raise ProjectError(
                "Background light requires accepted base or explicit candidate comparison"
            )
    pattern_settings = None
    if pattern_changed:
        pattern_settings = normalize_background_pattern(
            operation["background_pattern"], width, height
        )
        if scope != [0, 0, width, height]:
            raise ProjectError("Background pattern scope must cover the full native image")
        if parent != state["accepted_revision"] and not operation["candidate_comparison"]:
            raise ProjectError(
                "Background pattern requires accepted base or explicit candidate comparison"
            )
    reduction16 = None
    reduction_area_bytes = None
    retained_reduction_bytes = alpha.nbytes * sum(
        manifest.get(target, {}).get("schema_version") == version
        for target, version in (("spatial_fade", 2), ("shadow_fade", 3))
    )
    if reduction_changed:
        from .fade_reduction import (
            rasterize_fade_reduction,
            read_fade_reduction,
            validate_fade_reduction,
        )

        reduction_target = reduction_request["target"]
        reduction_prefix = "effects/" + reduction_target.replace("_", "-")
        previous_record = manifest.get(reduction_target)
        if previous_record is None:
            raise ProjectError("Fade reduction requires a saved selected fade effect")
        previous_reduction = read_fade_reduction(
            project, saved_asset(project, f"revisions/{parent}"), manifest, reduction_target, alpha
        )
        if previous_record["stale"] or not np.array_equal(
            scalar16(saved_asset(project, f"revisions/{parent}/{reduction_prefix}/alpha16.png")),
            alpha,
        ):
            raise ProjectError("Fade reduction requires current saved selected effect alpha")
        if parent != state["accepted_revision"] and not operation["candidate_comparison"]:
            raise ProjectError(
                "Fade reduction requires accepted base or explicit candidate comparison"
            )
        validate_fade_reduction(reduction_request["area"], state["developed_id"], width, height)
        check_space(
            project, source.nbytes * 45 + alpha.nbytes * 32 + retained_reduction_bytes + 1024**2
        )
        reduction16 = rasterize_fade_reduction(
            reduction_request["area"], state["developed_id"], width, height
        )
        reduction_area_bytes = _json_bytes(reduction_request["area"])
        outside = reduction16 != 0
        if previous_reduction is not None:
            outside |= previous_reduction != 0
        x0, y0, x1, y1 = scope
        outside[y0:y1, x0:x1] = False
        if outside.any():
            raise ProjectError("Fade reduction scope must contain previous and replacement areas")
    if spatial_changed:
        validate_spatial_fade(operation["spatial_fade"], width, height)
        if scope != [0, 0, width, height]:
            raise ProjectError("Spatial fade scope must cover the full native image")
        if operation["spatial_fade"]["enabled"]:
            if parent != state["accepted_revision"] and not operation["candidate_comparison"]:
                raise ProjectError(
                    "Spatial fade requires accepted base or explicit candidate comparison"
                )
        elif "spatial_fade_protection_file" in operation:
            raise ProjectError("Spatial fade disable cannot replace protection")
    if background_changed and scope != [0, 0, width, height]:
        raise ProjectError("Background scope must cover the full native image")
    if (
        background_changed
        and parent != state["accepted_revision"]
        and not operation["candidate_comparison"]
    ):
        raise ProjectError("Background requires accepted base or explicit candidate comparison")
    support_path = (
        _input_file(project, operation["support_file"]) if "support_file" in operation else None
    )
    support_bytes = support_path.read_bytes() if support_path else b""
    support = (
        scalar16(BytesIO(support_bytes) if tone_changed else support_path)
        if support_path is not None
        else np.zeros(alpha.shape, dtype=np.uint16)
    )
    if cleanup_changed and enabled:
        validate_support(support, alpha.shape, [0, 0, width, height], scope)
    elif support.shape != alpha.shape:
        raise ProjectError("Effects support must align with master even when disabled")
    snapshots = {
        name: saved_asset(project, name).read_bytes()
        for name in ("state.json", "source.json", "recipe.toml", "guides.json")
    }
    if (
        operation["inputs_digest"]
        != digest(snapshots["recipe.toml"] + b"\0" + snapshots["guides.json"])
        or json.loads(snapshots["state.json"]) != state
    ):
        raise ProjectError("Stale effects snapshot before processing")
    parent_bytes = saved_asset(project, f"revisions/{parent}/manifest.json").read_bytes()
    validate_stars_edit_donor(stars_request, digest(parent_bytes))
    if (
        expected_revision_manifest_sha256 is not None
        and digest(parent_bytes) != expected_revision_manifest_sha256
    ):
        raise ProjectError("Stale raw revision manifest; reload the selected result")
    if (
        expected_revision_manifest_sha256 is not None
        or tone_changed
        or texture_changed
        or "local_texture" in manifest
        or mist_changed
        or "mist" in manifest
        or cloud_changed
        or "cloud" in manifest
        or stars_changed
        or "stars" in manifest
        or rim_changed
        or "rim_light" in manifest
        or finish_kind is not None
        or any(name in manifest for name in FINISH_EFFECTS)
    ) and _json_bytes(json.loads(parent_bytes)) != _json_bytes(manifest):
        raise ProjectError("Stale local effect base manifest")
    parent_guides = saved_asset(project, f"revisions/{parent}/guides.json").read_bytes()
    parent_recipe = tomllib.loads(
        saved_asset(project, f"revisions/{parent}/recipe.toml").read_text()
    )
    current_recipe = tomllib.loads(snapshots["recipe.toml"].decode())
    if json.loads(snapshots["guides.json"]) != json.loads(parent_guides) or any(
        current_recipe[name] != parent_recipe.get(name)
        for name in current_recipe
        if name
        not in {
            "color_cleanup",
            "shading",
            "local_sharpening",
            "local_exposure",
            "local_tone_curve",
            "local_texture",
            "shadow_fade",
            "spatial_fade",
            "background",
            "background_light",
            "background_pattern",
            "mist",
            "cloud",
            "stars",
            "rim_light",
            *FINISH_EFFECTS,
            "notes",
        }
    ):
        raise ProjectError(
            "Changed guidance/base recipe requires prepare and complete matte before effects"
        )
    with Image.open(saved_asset(project, f"revisions/{parent}/trimap.png")) as image:
        trimap = np.array(image)
    with Image.open(saved_asset(project, f"revisions/{parent}/supports/protection.png")) as image:
        hard_protection = np.array(image) != 0
    if stars_edit:
        assert stars_request is not None
        stars_placement = current_stars_placement(project, stars_request["view"])
        edit = effective_stars_edit(
            stars_request,
            manifest.get("stars"),
            (width, height),
            state["developed_id"],
            stars_placement,
            alpha16=alpha,
        )
        if edit.placed_changes:
            stars_layout_visits = width * height
        if any(
            not foreground_star_supported(xy, alpha, hard_protection)
            for xy in edit.foreground_centres
        ):
            raise ProjectError("Stars foreground points require unprotected subject support")
        if edit.foreground_centres and not extended_stars_edit(stars_request):
            preflight_stars_edit_history(
                project,
                saved_asset(project, f"revisions/{parent}"),
                manifest,
                edit,
                stars_placement,
                extended=False,
            )
        verify_generated_stars_edit(edit, manifest, alpha, hard_protection, stars_placement)
    guides = json.loads(saved_asset(project, f"revisions/{parent}/guides.json").read_bytes())
    # Explicit saved-value locks use the selected saved RGB, including partial-alpha colors.
    lock_values = foreground.copy()
    lock_dependencies = {}
    locked = np.zeros(alpha.shape, dtype=bool)
    for region in guides["regions"]:
        if region["role"] != "lock":
            continue
        revision = region["revision"]
        rgb, locked_alpha, _lock_manifest = saved_effect_lock_layers(
            project, revision, state["developed_id"]
        )
        lock_dependencies[revision] = saved_asset(
            project, f"revisions/{revision}/manifest.json"
        ).read_bytes()
        mask = rasterize_regions(
            dict(guides, regions=[region]),
            scope_xyxy=[0, 0, width, height],
            saved_alpha={revision: locked_alpha},
        ).protection
        if np.any(mask & locked & np.any(lock_values != rgb, axis=2)):
            raise ProjectError("Conflicting saved cleanup RGB locks")
        lock_values[mask] = rgb[mask]
        locked |= mask
    locked |= hard_protection
    protection = locked
    tone_input_bytes = {}
    tone_area_bytes = None
    if tone_changed:
        parent_directory = saved_asset(project, f"revisions/{parent}")
        saved_tone = read_local_tone_curve(project, parent_directory, manifest, alpha)
        if (
            tone_settings["enabled"]
            and parent != state["accepted_revision"]
            and not operation["candidate_comparison"]
        ):
            raise ProjectError(
                "Local tone curve requires accepted base or explicit candidate comparison"
            )
        if saved_tone is not None:
            check_tone_curve_scope(saved_tone[0], scope)
        if tone_replacement:
            if "tone_curve_area" in operation:
                tone_support, tone_protection = rasterize_effect_area(
                    operation["tone_curve_area"], state["developed_id"], width, height
                )
                tone_area_bytes = _json_bytes(operation["tone_curve_area"])
            else:
                tone_support = support
                path = _input_file(project, operation["tone_curve_protection_file"])
                protection_bytes = path.read_bytes()
                tone_input_bytes["tone_curve_protection_file"] = protection_bytes
                mask = read_shading_protection(BytesIO(protection_bytes))
                if mask.shape != alpha.shape or np.any((mask != 0) & (mask != 65535)):
                    raise ProjectError(
                        "Local tone curve protection must be aligned categorical PNG8/16"
                    )
                tone_protection = mask != 0
            tone_protection |= protection
            check_tone_curve_scope(tone_support, scope)
        else:
            if saved_tone is None:
                raise ProjectError("Tone curve settings-only/disable requires a saved area")
            tone_support, tone_protection, prior_tone = saved_tone
            if tone_settings["enabled"]:
                dependency = scalar16(
                    saved_asset(project, f"revisions/{parent}/{TONE_CURVE_PREFIX}alpha16.png")
                )
                if not np.array_equal(dependency, alpha):
                    raise ProjectError("Stale Local tone curve alpha: rebuild area or disable")
            elif tone_settings["points"] != prior_tone["settings"]["points"]:
                raise ProjectError("Disabling Local tone curve requires its saved points")
        if tone_settings["enabled"] and not np.any(
            (tone_support != 0) & (alpha != 0) & ~tone_protection
        ):
            raise ProjectError("Enabled Local tone curve requires a nonempty eligible selection")
    texture_area = None
    if texture_changed:
        texture_settings = operation["local_texture"]
        saved_texture = read_local_texture(
            project,
            saved_asset(project, f"revisions/{parent}"),
            manifest,
            alpha,
            verify_geometry=False,
        )
        if (
            texture_settings["enabled"]
            and parent != state["accepted_revision"]
            and not operation["candidate_comparison"]
        ):
            raise ProjectError(
                "Local texture requires accepted base or explicit candidate comparison"
            )
        if saved_texture is not None:
            check_texture_scope(saved_texture.support, scope)
        if "texture_area" in operation:
            texture_support, texture_protection = rasterize_effect_area(
                operation["texture_area"], state["developed_id"], width, height
            )
            texture_protection |= protection
            check_texture_scope(texture_support, scope)
            texture_area = texture_support, texture_protection
        else:
            if saved_texture is None:
                raise ProjectError(
                    "Local texture settings-only Apply or Disable requires a saved area"
                )
            texture_support, texture_protection = saved_texture.support, saved_texture.protection
            if texture_settings["enabled"]:
                if not np.array_equal(saved_texture.dependency, alpha):
                    raise ProjectError("Stale Local texture alpha: rebuild area before enabling")
            elif texture_settings != dict(saved_texture.record["settings"], enabled=False):
                raise ProjectError("Disabling Local texture requires its saved settings")
        if texture_settings["enabled"] and not np.any(
            (texture_support != 0) & (alpha != 0) & ~texture_protection
        ):
            raise ProjectError("Enabled Local texture requires a nonempty eligible selection")
    shading_record = manifest.get("shading")
    shading_inputs = {}
    if "shading" in operation:
        shading_settings = operation["shading"]
        validate_shading(shading_settings)
        if (
            shading_settings["enabled"]
            and parent != state["accepted_revision"]
            and not operation["candidate_comparison"]
        ):
            raise ProjectError("Shading requires accepted base or explicit candidate comparison")
        if type(operation.get("opacity_only", False)) is not bool:
            raise ProjectError("opacity_only must be boolean")
        if operation.get("opacity_only"):
            if manifest.get("spatial_fade", {}).get("enabled") and shading_settings["enabled"]:
                raise ProjectError(
                    "Opacity-only cannot select inward shading; explicitly select that mode"
                )
            if shading_record is None:
                raise ProjectError("Opacity-only operation requires saved shading")
            if any(
                shading_settings.get(key) != shading_record["settings"].get(key)
                for key in ("width_px", "direction_degrees")
            ):
                raise ProjectError("Opacity-only operation cannot change geometry")
        elif shading_settings["enabled"]:
            validate_support(support, alpha.shape, [0, 0, width, height], scope)
            if "shading_protection_file" not in operation:
                raise ProjectError("Shading rebuild requires explicit protection file")
            path = _input_file(project, operation["shading_protection_file"])
            shading_inputs[path] = path.read_bytes()
            own_protection = read_shading_protection(path)
            if own_protection.shape != alpha.shape or not np.isin(own_protection, [0, 65535]).all():
                raise ProjectError("Shading protection must be aligned categorical scalar16")
        if shading_record is None and not shading_settings["enabled"]:
            own_protection = np.zeros(alpha.shape, dtype=np.uint16)
        shading_settings = _effective_shading_settings(shading_settings, shading_record)
    exposure_record = manifest.get("local_exposure")
    exposure_inputs = {}
    exposure_area_bytes = None
    if exposure_changed:
        exposure_settings = operation["local_exposure"]
        saved = read_exposure(project, saved_asset(project, f"revisions/{parent}"), manifest, alpha)
        if (
            exposure_settings["enabled"]
            and parent != state["accepted_revision"]
            and not operation["candidate_comparison"]
        ):
            raise ProjectError(
                "Local exposure requires accepted base or explicit candidate comparison"
            )
        if operation.get("exposure_amount_only") and saved is None:
            raise ProjectError("Exposure amount-only requires a saved area")
        if reuse:
            if saved is None:
                exposure_support = np.zeros(alpha.shape, dtype=np.uint16)
                exposure_protection = protection.copy()
                exposure_dependency = alpha.copy()
            else:
                exposure_support, exposure_protection, old_record = saved
                exposure_dependency = scalar16(
                    saved_asset(project, f"revisions/{parent}/effects/exposure/alpha16.png")
                )
                if exposure_settings["enabled"] and not np.array_equal(exposure_dependency, alpha):
                    raise ProjectError("Stale local exposure alpha: rebuild or disable")
                if old_record["area_sha256"]:
                    exposure_area_bytes = saved_asset(
                        project, f"revisions/{parent}/effects/exposure/area.json"
                    ).read_bytes()
        else:
            if "exposure_area" in operation:
                exposure_support, exposure_protection = rasterize_exposure_area(
                    operation["exposure_area"], state["developed_id"], width, height
                )
                exposure_area_bytes = _json_bytes(operation["exposure_area"])
            else:
                assert support_path is not None
                exposure_inputs[support_path] = support_bytes
                exposure_support = support
                path = _input_file(project, operation["exposure_protection_file"])
                exposure_inputs[path] = path.read_bytes()
                explicit = read_shading_protection(path)
                if explicit.shape != alpha.shape or not np.isin(explicit, [0, 65535]).all():
                    raise ProjectError("Exposure protection must be aligned categorical scalar16/8")
                exposure_protection = explicit != 0
            exposure_dependency = alpha.copy()
        exposure_protection |= protection
        # Replacing A with B removes A as well: both areas must be inside the declared scope.
        combined = (exposure_support != 0) | (saved[0] != 0 if saved else False)
        x0, y0, x1, y1 = scope
        outside = combined.copy()
        outside[y0:y1, x0:x1] = False
        if outside.any():
            raise ProjectError("Exposure scope must contain both previous and replacement area")
        if exposure_settings["enabled"] and not np.any(
            (exposure_support != 0) & (alpha != 0) & ~exposure_protection
        ):
            raise ProjectError("Enabled local exposure requires a nonempty eligible selection")
    fade_record = manifest.get("shadow_fade")
    fade_inputs = {}
    fade_area_bytes = None
    if fade_changed:
        fade_settings = operation["shadow_fade"]
        saved = read_shadow_fade(
            project, saved_asset(project, f"revisions/{parent}"), manifest, alpha
        )
        if (
            fade_settings["enabled"]
            and parent != state["accepted_revision"]
            and not operation["candidate_comparison"]
        ):
            raise ProjectError(
                "Shadow fade requires accepted base or explicit candidate comparison"
            )
        if operation.get("shadow_fade_amount_only") and fade_settings["enabled"] and saved is None:
            raise ProjectError("Shadow fade amount-only requires a saved area")
        if fade_reuse:
            if saved is None:
                fade_support = np.zeros(alpha.shape, dtype=np.uint16)
                fade_protection = protection.copy()
                fade_dependency = alpha.copy()
            else:
                fade_support, fade_protection, old_record = saved
                fade_dependency = scalar16(
                    saved_asset(project, f"revisions/{parent}/effects/shadow-fade/alpha16.png")
                )
                if fade_settings["enabled"] and not np.array_equal(fade_dependency, alpha):
                    raise ProjectError("Stale Shadow fade alpha: rebuild or disable")
                if old_record["area_sha256"]:
                    fade_area_bytes = saved_asset(
                        project, f"revisions/{parent}/effects/shadow-fade/area.json"
                    ).read_bytes()
        else:
            if "shadow_fade_area" in operation:
                fade_support, fade_protection = rasterize_effect_area(
                    operation["shadow_fade_area"], state["developed_id"], width, height
                )
                fade_area_bytes = _json_bytes(operation["shadow_fade_area"])
            else:
                assert support_path is not None
                fade_inputs[support_path] = support_bytes
                fade_support = support
                path = _input_file(project, operation["shadow_fade_protection_file"])
                fade_inputs[path] = path.read_bytes()
                explicit = read_shading_protection(path)
                if explicit.shape != alpha.shape or not np.isin(explicit, [0, 65535]).all():
                    raise ProjectError(
                        "Shadow fade protection must be aligned categorical scalar16/8"
                    )
                fade_protection = explicit != 0
            fade_dependency = alpha.copy()
        fade_protection |= protection
        # Replacing A with B removes A as well: both areas must be inside the declared scope.
        combined = (fade_support != 0) | (saved[0] != 0 if saved else False)
        x0, y0, x1, y1 = scope
        outside = combined.copy()
        outside[y0:y1, x0:x1] = False
        if outside.any():
            raise ProjectError("Shadow fade scope must contain both previous and replacement area")
        if fade_settings["enabled"] and not np.any(
            (fade_support != 0) & (alpha != 0) & ~fade_protection
        ):
            raise ProjectError("Enabled Shadow fade requires a nonempty eligible selection")
    sharpening_record = manifest.get("local_sharpening")
    sharpening_inputs = {}
    sharpening_area_bytes = None
    if sharpening_changed:
        sharpening_settings = operation["local_sharpening"]
        saved = read_local_sharpening(
            project, saved_asset(project, f"revisions/{parent}"), manifest, alpha
        )
        if (
            sharpening_settings["enabled"]
            and parent != state["accepted_revision"]
            and not operation["candidate_comparison"]
        ):
            raise ProjectError(
                "Local sharpening requires accepted base or explicit candidate comparison"
            )
        if (
            operation.get("sharpening_amount_only")
            and sharpening_settings["enabled"]
            and saved is None
        ):
            raise ProjectError("Local sharpening amount-only requires a saved area")
        if sharpening_reuse:
            if saved is None:
                sharpening_support = np.zeros(alpha.shape, dtype=np.uint16)
                sharpening_protection = protection.copy()
                sharpening_dependency = alpha.copy()
            else:
                sharpening_support, sharpening_protection, old_record = saved
                sharpening_dependency = scalar16(
                    saved_asset(project, f"revisions/{parent}/effects/sharpening/alpha16.png")
                )
                if sharpening_settings["enabled"] and not np.array_equal(
                    sharpening_dependency, alpha
                ):
                    raise ProjectError("Stale Local sharpening alpha: rebuild or disable")
                if old_record["area_sha256"]:
                    sharpening_area_bytes = saved_asset(
                        project, f"revisions/{parent}/effects/sharpening/area.json"
                    ).read_bytes()
        else:
            if "sharpening_area" in operation:
                sharpening_support, sharpening_protection = rasterize_effect_area(
                    operation["sharpening_area"], state["developed_id"], width, height
                )
                sharpening_area_bytes = _json_bytes(operation["sharpening_area"])
            else:
                assert support_path is not None
                sharpening_inputs[support_path] = support_bytes
                sharpening_support = support
                path = _input_file(project, operation["sharpening_protection_file"])
                sharpening_inputs[path] = path.read_bytes()
                explicit = read_shading_protection(path)
                if explicit.shape != alpha.shape or not np.isin(explicit, [0, 65535]).all():
                    raise ProjectError(
                        "Local sharpening protection must be aligned categorical scalar16/8"
                    )
                sharpening_protection = explicit != 0
            sharpening_dependency = alpha.copy()
        sharpening_protection |= protection
        # Replacing A with B removes A as well: both areas must be inside the declared scope.
        combined = (sharpening_support != 0) | (saved[0] != 0 if saved else False)
        x0, y0, x1, y1 = scope
        outside = combined.copy()
        outside[y0:y1, x0:x1] = False
        if outside.any():
            raise ProjectError(
                "Local sharpening scope must contain both previous and replacement area"
            )
        if sharpening_settings["enabled"] and not np.any(
            (sharpening_support != 0) & (alpha != 0) & ~sharpening_protection
        ):
            raise ProjectError("Enabled Local sharpening requires a nonempty eligible selection")
    if not (
        spatial_changed
        or tone_changed
        or texture_changed
        or stars_changed
        or rim_changed
        or finish_kind is not None
    ) and current_recipe.get("spatial_fade") != parent_recipe.get("spatial_fade"):
        raise ProjectError("Changed spatial fade recipe requires explicit spatial fade operation")
    spatial_inputs = {}
    if spatial_changed:
        spatial_settings = operation["spatial_fade"]
        previous_spatial = read_spatial_fade(
            project, saved_asset(project, f"revisions/{parent}"), manifest, alpha
        )
        spatial_protection = protection.copy()
        if previous_spatial is not None:
            spatial_protection |= previous_spatial.protection
        if shading_record is not None:
            spatial_protection |= (
                scalar16(
                    saved_asset(project, f"revisions/{parent}/effects/shading/protection16.png")
                )
                != 0
            )
        if "spatial_fade_protection_file" in operation:
            path = _input_file(project, operation["spatial_fade_protection_file"])
            spatial_inputs[path] = path.read_bytes()
            explicit = read_shading_protection(path)
            if explicit.shape != alpha.shape or not np.isin(explicit, [0, 65535]).all():
                raise ProjectError("Spatial protection must be aligned categorical scalar16/8")
            spatial_protection |= explicit != 0
        spatial_dependency = (
            scalar16(saved_asset(project, f"revisions/{parent}/effects/spatial-fade/alpha16.png"))
            if previous_spatial is not None and not spatial_settings["enabled"]
            else alpha
        )

    def recheck_snapshots() -> None:
        for name, data in snapshots.items():
            if saved_asset(project, name).read_bytes() != data:
                raise ProjectError(f"Stale effects input: {name}")
        if (
            support_path is not None
            and support_path.read_bytes() != support_bytes
            or saved_asset(project, f"revisions/{parent}/manifest.json").read_bytes()
            != parent_bytes
            or request_file
            and read_request(request_file) != request_bytes
        ):
            raise ProjectError("Stale effects support/request/parent")
        if surface_import is not None:
            recheck_surface_import(*surface_import)

    def recheck():
        recheck_viewer_authoring()
        if stars_placement is not None:
            assert stars_request is not None
            if current_stars_placement(project, stars_request["view"]) != stars_placement:
                raise ProjectError("Stale Stars placement; reload the selected Result")
        for path, data in sharpening_inputs.items():
            if path.read_bytes() != data:
                raise ProjectError("Stale Local sharpening input")
        for path, data in spatial_inputs.items():
            if path.read_bytes() != data:
                raise ProjectError("Stale spatial fade protection input")
        for path, data in fade_inputs.items():
            if path.read_bytes() != data:
                raise ProjectError("Stale Shadow fade input")
        for path, data in exposure_inputs.items():
            if path.read_bytes() != data:
                raise ProjectError("Stale local exposure input")
        for path, data in shading_inputs.items():
            if path.read_bytes() != data:
                raise ProjectError("Stale shading protection input")
        for name, captured in request_inputs.items():
            if _input_file(project, operation[name]).read_bytes() != captured:
                raise ProjectError("Stale effects referenced input")
        recheck_snapshots()
        read_revision(project, parent, state["developed_id"])
        load_developed(project, state["developed_id"])
        for saved_revision, data in lock_dependencies.items():
            read_revision(project, saved_revision, state["developed_id"])
            if (
                saved_asset(project, f"revisions/{saved_revision}/manifest.json").read_bytes()
                != data
            ):
                raise ProjectError("Stale cleanup saved RGB lock")

    # saved_layers above validates all inherited effects, including disabled operands.
    parent_mist = manifest.get("mist")
    parent_cloud = manifest.get("cloud")
    parent_stars = manifest.get("stars")
    parent_rim = manifest.get("rim_light")
    parent_finish = {name: manifest[name] for name in FINISH_EFFECTS if name in manifest}
    request_inputs: dict[str, bytes] = dict(tone_input_bytes)
    for name, changed, applying, previous in (
        ("mist", mist_changed, mist_apply, parent_mist),
        ("cloud", cloud_changed, cloud_apply, parent_cloud),
        ("stars", stars_changed, stars_apply, parent_stars),
        ("rim_light", rim_changed, rim_apply, parent_rim),
        *(
            (name, name == finish_kind, finish_apply, parent_finish.get(name))
            for name in FINISH_EFFECTS
        ),
    ):
        was_enabled = (
            rim_enabled(previous)
            if name == "rim_light"
            else previous is not None and previous["settings"]["enabled"]
        )
        if changed and not applying and not was_enabled:
            recheck()
            return {
                "revision": parent,
                "developed_id": state["developed_id"],
                "kind": "effects",
                "status": "unchanged",
                "reused": True,
                "final_acceptable": True,
                "inputs_digest": operation["inputs_digest"],
                "revision_inputs_digest": manifest["draft_digest"],
                "base_manifest_sha256": digest(parent_bytes),
                "revision_manifest_sha256": digest(parent_bytes),
                **({name: previous} if previous is not None else {}),
                **(
                    {
                        "rim_area": read_rim_area(
                            project, saved_asset(project, f"revisions/{parent}"), manifest
                        )
                        if previous is not None
                        else None
                    }
                    if name == "rim_light"
                    else {}
                ),
            }
    for name in (
        "sharpening_protection_file",
        "support_file",
        "shading_protection_file",
        "exposure_protection_file",
        "shadow_fade_protection_file",
        "spatial_fade_protection_file",
    ):
        if name in operation:
            path = _input_file(project, operation[name])
            captured = (
                support_bytes
                if name == "support_file"
                else shading_inputs.get(
                    path,
                    sharpening_inputs.get(
                        path,
                        exposure_inputs.get(path, fade_inputs.get(path, spatial_inputs.get(path))),
                    ),
                )
            )
            if captured is None:
                captured = path.read_bytes()
            request_inputs[name] = captured
    input_hashes = {name: digest(data) for name, data in request_inputs.items()}
    shading_rebuild = operation.get("shading", {}).get("enabled", False) and not operation.get(
        "opacity_only", False
    )
    shading_algorithm = (
        SHADING_ALGORITHM
        if shading_rebuild
        else (shading_record or {}).get("algorithm", LEGACY_SHADING_ALGORITHM)
    )
    finish_identity_request = None
    if finish_kind is not None and finish_change is not None:
        change = dict(finish_change)
        if finish_material is not None:
            change["material"] = normalized_finish_material(
                change["material"], finish_material.descriptor
            )
        finish_identity_request = (finish_kind, change)
    identity: dict[str, Any] = {
        "schema_version": 1,
        "execution": _effects_execution_identity(),
        "request": _effects_request_identity(
            operation,
            settings,
            input_hashes,
            shading_record,
            mist_request=mist_request,
            cloud_request=cloud_request,
            stars_request=stars_request,
            rim_request=rim_request,
            finish_request=finish_identity_request,
        ),
        "inputs": {
            "source": digest(snapshots["source.json"]),
            "guides": digest(snapshots["guides.json"]),
            "recipe": {
                name: value
                for name, value in current_recipe.items()
                if name
                not in {
                    "color_cleanup",
                    "shading",
                    "local_sharpening",
                    "local_exposure",
                    "local_tone_curve",
                    "local_texture",
                    "shadow_fade",
                    "background",
                    "background_light",
                    "background_pattern",
                    "spatial_fade",
                    "mist",
                    "cloud",
                    "stars",
                    "rim_light",
                    *FINISH_EFFECTS,
                    "notes",
                }
            },
            "native": {
                name: revision_hashes(manifest)[name]
                for name in (
                    "foreground_rgb16.tif",
                    "base_alpha16.png",
                    "trimap.png",
                    "supports/support16.png",
                    "supports/protection.png",
                    "supports/lock_values16.png",
                )
            },
            "locks": {name: digest(data) for name, data in lock_dependencies.items()},
            "request_files": input_hashes,
        },
    }
    if identity["execution"] is not None:
        identity["execution"]["algorithms"]["shading"] = shading_algorithm
    if identity["execution"] is not None and (texture_changed or "local_texture" in manifest):
        identity["execution"]["algorithms"]["local_texture"] = TEXTURE_ALGORITHM
    if identity["execution"] is not None and (pattern_changed or "background_pattern" in manifest):
        identity["execution"]["algorithms"]["background_pattern"] = (
            pattern_algorithm(pattern_settings)
            if pattern_settings is not None
            else manifest["background_pattern"]["algorithm"]
        )
    if identity["execution"] is not None and (mist_changed or parent_mist is not None):
        if mist_apply:
            assert mist_request is not None
            algorithm = mist_algorithm(mist_request["settings"])
        else:
            assert parent_mist is not None
            algorithm = parent_mist["algorithm"]
        identity["execution"]["version"] = {
            VAPOR_ALGORITHM: "validated-effects-v10-vapor",
            WISPY_VAPOR_ALGORITHM: "validated-effects-v11-vapor",
        }.get(algorithm, "validated-effects-v9-mist")
        identity["execution"]["algorithms"]["mist"] = algorithm
    if identity["execution"] is not None and (cloud_changed or parent_cloud is not None):
        identity["execution"]["version"] = "validated-effects-v12-cloud"
        identity["execution"]["algorithms"]["cloud"] = CLOUD_ALGORITHM
    stars_algorithm = target_stars_algorithm(stars_request, parent_stars)
    if stars_apply:
        identity["inputs"]["stars_algorithm"] = stars_algorithm
    if stars_placement is not None:
        identity["inputs"]["stars_placement"] = stars_placement
    if identity["execution"] is not None and (rim_changed or parent_rim is not None):
        identity["execution"]["version"] = "validated-effects-v14-rim-light"
        identity["execution"]["algorithms"]["rim_light"] = RIM_ALGORITHM
    if identity["execution"] is not None and stars_algorithm is not None:
        schema = (
            3
            if extended_stars_edit(stars_request)
            else 2
            if stars_edit
            else (parent_stars or {}).get("schema_version", 1)
        )
        identity["execution"]["version"] = stars_execution_version(
            stars_algorithm, rim_present=rim_changed or parent_rim is not None, record_schema=schema
        )
        identity["execution"]["algorithms"]["stars"] = stars_algorithm
        if schema >= 2:
            identity["execution"]["algorithms"]["authored_stars"] = AUTHORED_STARS_PROFILE
        if schema == 3:
            identity["execution"]["algorithms"]["stars_appearance"] = STARS_APPEARANCE_PROFILE
    if identity["execution"] is not None and (finish_apply or parent_finish):
        # Stars and Rim witness checks still own the upstream execution version.
        identity["execution"]["result_finish"] = {
            "version": FINISH_VERSION,
            "algorithms": {
                name: finish_algorithm(name)
                for name in FINISH_EFFECTS
                if name in parent_finish or name == finish_kind
            },
        }
    for name, changed, applying, previous in (
        ("mist", mist_changed, mist_apply, parent_mist),
        ("cloud", cloud_changed, cloud_apply, parent_cloud),
        ("stars", stars_changed, stars_apply, parent_stars),
        ("rim_light", rim_changed, rim_apply, parent_rim),
    ):
        if previous is not None and not applying:
            identity["inputs"][name] = (
                {
                    **{
                        key: value
                        for key, value in previous.items()
                        if key not in {"settings", "settings_sha256"}
                    },
                    "settings": {
                        key: value
                        for key, value in previous["settings"].items()
                        if key != "enabled"
                    },
                }
                if changed
                else previous
            )
    if mist_changed:
        identity["inputs"]["mist_upstream"] = {
            key: manifest[key]
            for key in (
                "color_cleanup",
                "shading",
                "local_sharpening",
                "local_exposure",
                "local_tone_curve",
                "local_texture",
                "rim_light",
                "shadow_fade",
                "spatial_fade",
                "background",
                "background_light",
            )
            if key in manifest
        }
    if cloud_changed:
        identity["inputs"]["cloud_upstream"] = {
            key: manifest[key]
            for key in (
                "color_cleanup",
                "shading",
                "local_sharpening",
                "local_exposure",
                "local_tone_curve",
                "local_texture",
                "rim_light",
                "shadow_fade",
                "spatial_fade",
                "background",
                "background_light",
                "background_pattern",
                "mist",
            )
            if key in manifest
        }
    upstream_names = (
        "color_cleanup",
        "shading",
        "local_sharpening",
        "local_exposure",
        "local_tone_curve",
        "local_texture",
        "rim_light",
        "shadow_fade",
        "spatial_fade",
        "background",
        "background_light",
        "background_pattern",
        "mist",
        "cloud",
    )
    if stars_changed:
        identity["inputs"]["stars_upstream"] = {
            "records": {name: manifest[name] for name in upstream_names if name in manifest},
            "operands": {
                role: checksum
                for role, checksum in revision_hashes(manifest).items()
                if role == "corrected_rgb16.tif"
                or role.startswith(
                    (
                        "effects/",
                        "background/",
                        "background_light/",
                        "background_pattern/",
                        "mist/",
                        "cloud/",
                    )
                )
            },
        }
    if finish_kind is not None:
        identity["inputs"]["result_finish"] = {
            "version": FINISH_VERSION,
            "sibling": {
                name: record for name, record in parent_finish.items() if name != finish_kind
            },
            "records": {
                name: manifest[name] for name in (*upstream_names, "stars") if name in manifest
            },
            "operands": {
                role: checksum
                for role, checksum in revision_hashes(manifest).items()
                if role in {"corrected_rgb16.tif", "shadow_weight16.png"}
                or role.startswith(
                    (
                        "effects/",
                        "background/",
                        "background_light/",
                        "background_pattern/",
                        "mist/",
                        "cloud/",
                        "stars/",
                    )
                )
            },
        }
    reused_result = _reused_effects_result(
        project,
        state,
        manifest,
        dict(
            identity,
            local_sharpening=_sharpening_reuse_binding(manifest, revision_hashes(manifest)),
            local_tone_curve=_tone_curve_reuse_binding(manifest, revision_hashes(manifest)),
            **_texture_reuse_binding(manifest, revision_hashes(manifest)),
            background_light=_background_light_reuse_binding(
                manifest.get("background_light"), revision_hashes(manifest)
            ),
            spatial_fade=_fade_reuse_binding(
                "spatial_fade", manifest.get("spatial_fade"), revision_hashes(manifest)
            ),
            shadow_fade=_fade_reuse_binding(
                "shadow_fade", manifest.get("shadow_fade"), revision_hashes(manifest)
            ),
            **({"mist": parent_mist} if parent_mist is not None else {}),
            **({"cloud": parent_cloud} if parent_cloud is not None else {}),
            **({"stars": parent_stars} if parent_stars is not None else {}),
            **({"rim_light": parent_rim} if parent_rim is not None else {}),
            **({"result_finish": parent_finish} if parent_finish else {}),
            **(
                {"background_pattern": manifest["background_pattern"]}
                if "background_pattern" in manifest
                else {}
            ),
        ),
    )
    if reused_result is not None:
        recheck()
        if rim_changed:
            reused_result["rim_area"] = read_rim_area(
                project, saved_asset(project, f"revisions/{parent}"), manifest
            )
        if (
            mist_changed
            or cloud_changed
            or stars_changed
            or pattern_changed
            or rim_changed
            or finish_kind is not None
        ):
            return dict(
                reused_result,
                base_manifest_sha256=digest(parent_bytes),
                revision_manifest_sha256=digest(parent_bytes),
            )
        return reused_result
    check_space(
        project,
        source.nbytes * (47 if background_changed or "background" in manifest else 45)
        + (
            source.nbytes * 4 + min(height, 64) * width * 128
            if light_changed or "background_light" in manifest
            else 0
        )
        + (alpha.nbytes * 3 if sharpening_changed else 0)
        + (alpha.nbytes * 3 if tone_replacement else 0)
        + (alpha.nbytes * 3 if texture_area is not None else 0)
        + (
            pattern_resource_bytes(width, height)
            if pattern_changed or "background_pattern" in manifest
            else 0
        )
        + (
            mist_resource_bytes(
                width,
                height,
                rebuild_clear=bool(
                    mist_request and mist_apply and mist_request["clear_area"]["regions"]
                ),
            )
            if mist_changed or parent_mist is not None
            else 0
        )
        + (
            cloud_resource_bytes(
                width,
                height,
                rebuild_clear=bool(
                    cloud_apply
                    and cloud_request
                    and (cloud_request["area"]["clear"] or cloud_request["area"]["focus"])
                ),
                rebuild_coverage=bool(
                    cloud_apply and cloud_request and cloud_request["area"]["coverage"]
                ),
            )
            if cloud_changed or parent_cloud is not None
            else 0
        )
        + retained_reduction_bytes
        + finish_estimate
        + (0 if reduction16 is None else reduction16.nbytes)
        + 1024**2,
    )
    rim_weight = None
    if rim_request is not None and rim_request["action"] == "apply":
        rim_inputs = [saved_asset(project, name) for name in snapshots]
        rim_inputs.append(saved_asset(project, f"revisions/{parent}/manifest.json"))
        if request_file is not None:
            rim_inputs.append(request_file)
        rim_signatures = {path: _file_signature(path) for path in rim_inputs}

        def rim_cancelled() -> bool:
            try:
                return any(
                    _file_signature(path) != signature for path, signature in rim_signatures.items()
                )
            except OSError:
                return True

        # Signatures guard the build only after proving they represent the consumed bytes.
        recheck_viewer_authoring()
        recheck_snapshots()
        rim_weight = make_rim_weight(
            alpha,
            hard_protection,
            rim_request["settings"],
            rim_request["area"],
            cancel=rim_cancelled,
        )
        if rim_request["settings"]["enabled"] and not rim_weight.any():
            raise ProjectError("No eligible rim in the authored strokes and light direction")
    revisions = saved_asset(project, "revisions")
    existing = [
        int(p.name[4:]) for p in revisions.iterdir() if re.fullmatch(r"rev-[0-9]{3,}", p.name)
    ]
    revision = f"rev-{max(existing, default=0) + 1:03d}"
    stage = Path(tempfile.mkdtemp(prefix=".effects-", dir=revisions))
    (stage / "request.json").write_bytes(request_bytes)
    (stage / "inputs").mkdir()
    for name, data in snapshots.items():
        (stage / "inputs" / name).write_bytes(data)
    (stage / "inputs/effects.json").write_bytes(_json_bytes(identity))
    if spatial_changed:
        geometric_keys = ("oval", "arcs_enabled", "arcs")
        spatial_weight = (
            previous_spatial.weight16
            if previous_spatial is not None
            and all(
                spatial_settings[key] == previous_spatial.record["settings"][key]
                for key in geometric_keys
            )
            else make_spatial_weight(alpha.shape, spatial_settings)
        )
    record: dict[str, Any] | None
    if cleanup_changed:
        corrected = make_corrected_rgb(
            source,
            alpha,
            support,
            settings,
            known_empty=(trimap == 0) & (alpha == 0),
            protection=protection,
        )
        # Unaffected pixels start from the actual saved base (including its RGB locks).
        # Correction math above always starts from source, never this saved output.
        writable = (support != 0) & (alpha > 0) & (alpha < 65535) & ~protection
        corrected[~writable] = foreground[~writable]
        previous = manifest.get("color_cleanup")
        dependency = alpha.copy()
        cumulative_support = support.copy()
        if (
            enabled
            and previous is not None
            and previous["enabled"]
            and "corrected_rgb16.tif" in revision_hashes(manifest)
        ):
            prior = tifffile.imread(saved_asset(project, f"revisions/{parent}/corrected_rgb16.tif"))
            corrected[support == 0] = prior[support == 0]
            dependency = scalar16(saved_asset(project, f"revisions/{parent}/effects/alpha16.png"))
            dependency[support != 0] = alpha[support != 0]
            cumulative_support = scalar16(
                saved_asset(project, f"revisions/{parent}/effects/support16.png")
            )
            cumulative_support[support != 0] = support[support != 0]
        corrected[protection & (support != 0)] = lock_values[protection & (support != 0)]
        record = {
            "enabled": bool(enabled),
            "strength": settings["strength"],
            "stale": bool(enabled and not np.array_equal(dependency, alpha)),
            "developed_id": state["developed_id"],
            "algorithm": "nearest-confirmed-empty-inverse-mixture-v1",
            "scope_xyxy": scope,
            "support_sha256": digest(support_bytes),
            "alpha_sha256": revision_hashes(manifest)["base_alpha16.png"],
            "parent_manifest_sha256": digest(parent_bytes),
            "candidate_comparison": operation["candidate_comparison"],
        }
    else:
        record = manifest.get("color_cleanup")
        enabled = bool(record and record["enabled"])
        corrected = (
            tifffile.imread(saved_asset(project, f"revisions/{parent}/corrected_rgb16.tif"))
            if record
            else foreground.copy()
        )
        cumulative_support = support
        dependency = alpha
    assets: dict[str, Any] = {}
    for name in (
        "recipe.toml",
        "guides.json",
        "trimap.png",
        "supports/support16.png",
        "supports/protection.png",
        "supports/lock_values16.png",
        "base_alpha16.png",
        "foreground_rgb16.tif",
        "qa.json",
    ):
        inherit_revision_files(project, parent, stage, assets, (name,))
    if "trimap_approval.json" in revision_hashes(manifest):
        (stage / "trimap_approval.json").write_bytes(
            saved_asset(project, f"revisions/{parent}/trimap_approval.json").read_bytes()
        )
    for name in ("recipe.toml", "guides.json"):
        (stage / name).write_bytes(snapshots[name])
    (stage / "effects").mkdir(exist_ok=True)
    if cleanup_changed:
        assert record is not None
        Image.fromarray(cumulative_support).save(stage / "effects/support16.png")
        Image.fromarray(dependency).save(stage / "effects/alpha16.png")
        (stage / "effects/settings.json").write_bytes(_json_bytes(dict(record, settings=settings)))
        (stage / "effects/write_support16.png").write_bytes(support_bytes)
        write_developed(stage / "corrected_rgb16.tif", corrected)
        if not np.array_equal(
            tifffile.imread(stage_asset(project, stage, assets, "corrected_rgb16.tif")), corrected
        ):
            raise ProjectError("Corrected RGB16 round trip failed")
    else:
        inherit_cleanup(project, parent, stage, state["developed_id"], assets=assets)
    shading_record = inherit_shading(project, parent, stage, state["developed_id"], assets=assets)
    if "shading" in operation:
        old = shading_record
        if old is None:
            weight = np.zeros(alpha.shape, dtype=np.uint16)
            shading_dependency = alpha.copy()
            shading_support = np.zeros(alpha.shape, dtype=np.uint16)
            saved_protection = np.zeros(alpha.shape, dtype=np.uint16)
        else:
            weight = scalar16(stage_asset(project, stage, assets, "shadow_weight16.png"))
            shading_dependency = scalar16(
                stage_asset(project, stage, assets, "effects/shading/alpha16.png")
            )
            shading_support = scalar16(
                stage_asset(project, stage, assets, "effects/shading/support16.png")
            )
            saved_protection = scalar16(
                stage_asset(project, stage, assets, "effects/shading/protection16.png")
            )
        if shading_rebuild:
            explicit = (own_protection != 0) | (saved_protection != 0) | protection
            rebuilt = make_shadow_weight(
                source, alpha, support, shading_settings, protection=explicit
            )
            writable = support != 0
            # Rebuild only its declared support; preserve prior W elsewhere.
            weight[writable] = rebuilt[writable]
            shading_dependency[writable] = alpha[writable]
            shading_support[writable] = support[writable]
            saved_protection[writable] = explicit[writable].astype(np.uint16) * 65535
        shading_record = {
            "enabled": shading_settings["enabled"],
            "opacity": shading_settings["opacity"],
            "settings": shading_settings,
            "developed_id": state["developed_id"],
            "stale": bool(
                shading_settings["enabled"] and not np.array_equal(shading_dependency, alpha)
            ),
            "algorithm": shading_algorithm,
            "scope_xyxy": scope,
            "operation_scope": "global opacity only"
            if operation.get("opacity_only")
            else "scoped rebuild"
            if shading_settings["enabled"]
            else "global explicit disable",
            "candidate_comparison": operation["candidate_comparison"],
        }
        directory = stage / "effects/shading"
        directory.mkdir(parents=True, exist_ok=True)
        if old is None or shading_rebuild:
            for name, value in (
                ("support16", shading_support),
                ("alpha16", shading_dependency),
                ("protection16", saved_protection),
            ):
                Image.fromarray(value).save(directory / (name + ".png"))
            Image.fromarray(weight).save(stage / "shadow_weight16.png")
        (directory / "settings.json").write_bytes(_json_bytes(shading_record))
        if not np.array_equal(
            scalar16(stage_asset(project, stage, assets, "shadow_weight16.png")), weight
        ):
            raise ProjectError("Shadow W16 round trip failed")
    spatial_record = inherit_spatial_fade(
        project, parent, stage, state["developed_id"], assets=assets
    )
    if spatial_changed:
        directory = stage / "effects/spatial-fade"
        directory.mkdir(parents=True, exist_ok=True)
        for name, value in (
            ("weight16", spatial_weight),
            ("protection16", spatial_protection.astype(np.uint16) * 65535),
            ("alpha16", spatial_dependency),
        ):
            Image.fromarray(value).save(directory / (name + ".png"))
        spatial_record = {
            **(spatial_record or {}),
            "schema_version": spatial_record["schema_version"] if spatial_record else 1,
            "enabled": spatial_settings["enabled"],
            "settings": spatial_settings,
            "stale": False,
            "source_id": state["developed_id"],
            "algorithm": SPATIAL_FADE_ALGORITHM,
            "scope_xyxy": [0, 0, width, height],
            "candidate_comparison": operation["candidate_comparison"],
            **{
                key: digest((directory / name).read_bytes())
                for name, key in (
                    ("weight16.png", "weight_sha256"),
                    ("protection16.png", "protection_sha256"),
                    ("alpha16.png", "alpha_sha256"),
                )
            },
        }
        (directory / "settings.json").write_bytes(_json_bytes(spatial_record))
        if spatial_settings["enabled"] and shading_record is not None:
            shading_record = dict(
                shading_record,
                enabled=False,
                stale=False,
                settings=dict(shading_record["settings"], enabled=False),
            )
            (stage / "effects/shading/settings.json").write_bytes(_json_bytes(shading_record))
    if "shading" in operation and spatial_record is not None and shading_settings["enabled"]:
        spatial_record = dict(
            spatial_record,
            enabled=False,
            stale=False,
            settings=dict(spatial_record["settings"], enabled=False),
        )
        (stage / "effects/spatial-fade/settings.json").write_bytes(_json_bytes(spatial_record))
    exposure_record = inherit_exposure(project, parent, stage, state["developed_id"], assets=assets)
    if exposure_changed:
        directory = stage / "effects/exposure"
        directory.mkdir(parents=True, exist_ok=True)
        for name, value in (
            ("support16", exposure_support),
            ("protection16", exposure_protection.astype(np.uint16) * 65535),
            ("alpha16", exposure_dependency),
        ):
            Image.fromarray(value).save(directory / (name + ".png"))
        if exposure_area_bytes is not None:
            (directory / "area.json").write_bytes(exposure_area_bytes)
        elif (directory / "area.json").exists():
            # Stage is new; omit inherited authored geometry when replacing with scalar inputs.
            (directory / "area.json").unlink()
        exposure_record = {
            "schema_version": 2,
            "enabled": exposure_settings["enabled"],
            "settings": exposure_settings,
            "stale": bool(
                exposure_settings["enabled"] and not np.array_equal(exposure_dependency, alpha)
            ),
            "developed_id": state["developed_id"],
            "algorithm": "linear-srgb-local-exposure-v1",
            "scope_xyxy": scope,
            "candidate_comparison": operation["candidate_comparison"],
            "area_sha256": digest(exposure_area_bytes) if exposure_area_bytes is not None else None,
            **{
                key: digest((directory / name).read_bytes())
                for name, key in (
                    ("support16.png", "support_sha256"),
                    ("protection16.png", "protection_sha256"),
                    ("alpha16.png", "alpha_sha256"),
                )
            },
        }
        (directory / "settings.json").write_bytes(_json_bytes(exposure_record))
    fade_record = inherit_shadow_fade(project, parent, stage, state["developed_id"], assets=assets)
    if fade_changed:
        directory = stage / "effects/shadow-fade"
        directory.mkdir(parents=True, exist_ok=True)
        for name, value in (
            ("support16", fade_support),
            ("protection16", fade_protection.astype(np.uint16) * 65535),
            ("alpha16", fade_dependency),
        ):
            Image.fromarray(value).save(directory / (name + ".png"))
        if fade_area_bytes is not None:
            (directory / "area.json").write_bytes(fade_area_bytes)
        elif (directory / "area.json").exists():
            # Stage is new; omit inherited authored geometry when replacing with scalar inputs.
            (directory / "area.json").unlink()
        fade_record = {
            **(fade_record or {}),
            "schema_version": fade_record["schema_version"] if fade_record else 2,
            "enabled": fade_settings["enabled"],
            "settings": fade_settings,
            "stale": bool(fade_settings["enabled"] and not np.array_equal(fade_dependency, alpha)),
            "developed_id": state["developed_id"],
            "algorithm": "linear-srgb-shadow-fade-v1",
            "scope_xyxy": scope,
            "candidate_comparison": operation["candidate_comparison"],
            "area_sha256": digest(fade_area_bytes) if fade_area_bytes is not None else None,
            **{
                key: digest((directory / name).read_bytes())
                for name, key in (
                    ("support16.png", "support_sha256"),
                    ("protection16.png", "protection_sha256"),
                    ("alpha16.png", "alpha_sha256"),
                )
            },
        }
        (directory / "settings.json").write_bytes(_json_bytes(fade_record))
    if reduction_changed:
        from .fade_reduction import REDUCTION_ALGORITHM

        selected_record = spatial_record if reduction_target == "spatial_fade" else fade_record
        assert (
            selected_record is not None
            and reduction16 is not None
            and reduction_area_bytes is not None
        )
        directory = stage / reduction_prefix
        Image.fromarray(reduction16).save(directory / "reduction16.png")
        (directory / "reduction.json").write_bytes(reduction_area_bytes)
        selected_record = dict(
            selected_record,
            schema_version=2 if reduction_target == "spatial_fade" else 3,
            reduction_sha256=digest((directory / "reduction16.png").read_bytes()),
            reduction_area_sha256=digest(reduction_area_bytes),
            reduction_algorithm=REDUCTION_ALGORITHM,
        )
        (directory / "settings.json").write_bytes(_json_bytes(selected_record))
        if reduction_target == "spatial_fade":
            spatial_record = selected_record
        else:
            fade_record = selected_record
    sharpening_record = inherit_local_sharpening(
        project, parent, stage, state["developed_id"], assets=assets
    )
    if sharpening_changed:
        directory = stage / "effects/sharpening"
        directory.mkdir(parents=True, exist_ok=True)
        for name, value in (
            ("support16", sharpening_support),
            ("protection16", sharpening_protection.astype(np.uint16) * 65535),
            ("alpha16", sharpening_dependency),
        ):
            Image.fromarray(value).save(directory / (name + ".png"))
        if sharpening_area_bytes is not None:
            (directory / "area.json").write_bytes(sharpening_area_bytes)
        elif (directory / "area.json").exists():
            # Stage is new; omit inherited authored geometry when replacing with scalar inputs.
            (directory / "area.json").unlink()
        sharpening_record = {
            "schema_version": 2,
            "enabled": sharpening_settings["enabled"],
            "settings": sharpening_settings,
            "stale": bool(
                sharpening_settings["enabled"] and not np.array_equal(sharpening_dependency, alpha)
            ),
            "developed_id": state["developed_id"],
            "algorithm": "linear-srgb-local-sharpening-v1",
            "scope_xyxy": scope,
            "candidate_comparison": operation["candidate_comparison"],
            "area_sha256": digest(sharpening_area_bytes)
            if sharpening_area_bytes is not None
            else None,
            **{
                key: digest((directory / name).read_bytes())
                for name, key in (
                    ("support16.png", "support_sha256"),
                    ("protection16.png", "protection_sha256"),
                    ("alpha16.png", "alpha_sha256"),
                )
            },
        }
        (directory / "settings.json").write_bytes(_json_bytes(sharpening_record))
    from .background import inherit_background, save_background
    from .background_light import (
        apply_background_light,
        combine_background_light,
        inherit_background_light,
    )

    background_record: dict[str, Any] | None
    if background_changed:
        background_record = save_background(
            stage, state["developed_id"], (height, width), operation["background"]
        )
    else:
        background_record = inherit_background(
            project,
            parent,
            stage,
            state["developed_id"],
            (height, width),
            parent_recipe.get("background"),
            assets=assets,
        )
    light_record = (
        apply_background_light(
            project,
            parent,
            stage,
            state["developed_id"],
            (height, width),
            operation["background_light"],
            assets=assets,
        )
        if light_changed
        else inherit_background_light(
            project,
            parent,
            stage,
            state["developed_id"],
            (height, width),
            parent_recipe.get("background_light"),
            assets=assets,
        )
    )
    pattern_record = stage_background_pattern(
        project, parent, stage, state["developed_id"], (width, height), assets, pattern_settings
    )
    tone_record = (
        None
        if tone_replacement
        else inherit_local_tone_curve(project, parent, stage, state["developed_id"], assets=assets)
    )
    if tone_changed:
        directory = stage / TONE_CURVE_PREFIX
        if tone_replacement:
            directory.mkdir(parents=True, exist_ok=True)
            for name, values in (
                ("support16.png", tone_support),
                ("protection16.png", tone_protection.astype(np.uint16) * 65535),
                ("alpha16.png", alpha),
            ):
                Image.fromarray(values).save(directory / name)
            if tone_area_bytes is not None:
                (directory / "area.json").write_bytes(tone_area_bytes)
            tone_record = {
                "schema_version": 2,
                "developed_id": state["developed_id"],
                "algorithm": TONE_CURVE_ALGORITHM,
                "area_sha256": digest(tone_area_bytes) if tone_area_bytes is not None else None,
                **{
                    key: digest((directory / name).read_bytes())
                    for name, key in TONE_CURVE_RASTERS.items()
                },
            }
        assert tone_record is not None
        tone_record.update(
            enabled=tone_settings["enabled"],
            settings=tone_settings,
            stale=False,
            scope_xyxy=scope,
            candidate_comparison=operation["candidate_comparison"],
        )
        (directory / "settings.json").write_bytes(_json_bytes(tone_record))

    texture_record = (
        inherit_local_texture(project, parent, stage, manifest, assets)
        if texture_area is None
        else None
    )
    if texture_changed:
        directory = stage / TEXTURE_PREFIX
        if texture_area is not None:
            directory.mkdir(parents=True, exist_ok=True)
            texture_support, texture_protection = texture_area
            for name, values in (
                ("support16.png", texture_support),
                ("protection16.png", texture_protection.astype(np.uint16) * 65535),
                ("alpha16.png", alpha),
            ):
                Image.fromarray(values).save(directory / name)
            area_bytes = _json_bytes(operation["texture_area"])
            (directory / "area.json").write_bytes(area_bytes)
            texture_record = {
                "schema_version": 2,
                "developed_id": state["developed_id"],
                "algorithm": TEXTURE_ALGORITHM,
                "area_sha256": digest(area_bytes),
                **{
                    key: digest((directory / name).read_bytes())
                    for name, key in TEXTURE_RASTERS.items()
                },
            }
        assert texture_record is not None
        texture_record.update(
            enabled=operation["local_texture"]["enabled"],
            settings=operation["local_texture"],
            stale=False,
            scope_xyxy=scope,
            candidate_comparison=operation["candidate_comparison"],
        )
        (directory / "settings.json").write_bytes(_json_bytes(texture_record))

    mist_record = stage_mist(project, parent, stage, assets, manifest, mist_request)
    cloud_record = stage_cloud(project, parent, stage, assets, manifest, cloud_request)
    stars_record = stage_stars(
        project,
        parent,
        stage,
        assets,
        manifest,
        stars_request,
        target_kind="effects",
        current_alpha_role=ALPHA_ROLE,
        current_lock_role=PROTECTION_ROLE,
        placement=stars_placement,
    )
    rim_record = stage_rim(
        project,
        parent,
        stage,
        assets,
        manifest,
        rim_request,
        alpha_role=ALPHA_ROLE,
        lock_role=PROTECTION_ROLE,
        weight=rim_weight,
    )
    finish_records = stage_result_finish(
        project,
        manifest,
        stage,
        assets,
        state["developed_id"],
        (width, height),
        effect_kind=finish_kind,
        request=finish_change,
        material_input=finish_material,
    )
    del rim_weight
    rim_receipt_area = (
        read_rim_area(project, stage, {"rim_light": rim_record, "assets": assets})
        if rim_changed and rim_record is not None
        else None
    )
    effect_records: dict[str, Any] = dict(finish_records)
    if rim_record is not None:
        effect_records["rim_light"] = rim_record
    if stars_record is not None:
        effect_records["stars"] = stars_record
    if mist_record is not None:
        effect_records["mist"] = mist_record
    if cloud_record is not None:
        effect_records["cloud"] = cloud_record
    if light_record is not None:
        effect_records["background_light"] = light_record
    if pattern_record is not None:
        effect_records["background_pattern"] = pattern_record
    if sharpening_record is not None:
        effect_records["local_sharpening"] = sharpening_record
    if background_record is not None:
        effect_records["background"] = background_record
    if record is not None:
        effect_records["color_cleanup"] = record
    if shading_record is not None:
        effect_records["shading"] = shading_record
    if exposure_record is not None:
        effect_records["local_exposure"] = exposure_record
    if tone_record is not None:
        effect_records["local_tone_curve"] = tone_record
    if texture_record is not None:
        effect_records["local_texture"] = texture_record
    if fade_record is not None:
        effect_records["shadow_fade"] = fade_record
    if spatial_record is not None:
        effect_records["spatial_fade"] = spatial_record
    effective_recipe = dict(parent_recipe)
    applied_sections = set()
    if cleanup_changed:
        assert record is not None
        effective_recipe["color_cleanup"] = {
            "enabled": record["enabled"],
            "strength": record["strength"],
        }
        applied_sections.add("color_cleanup")
    for name, changed in (
        (
            "shading",
            "shading" in operation
            or spatial_changed
            and spatial_settings["enabled"]
            and shading_record is not None,
        ),
        ("local_sharpening", sharpening_changed),
        ("local_exposure", exposure_changed),
        ("local_tone_curve", tone_changed),
        ("local_texture", texture_changed),
        ("shadow_fade", fade_changed),
        (
            "spatial_fade",
            spatial_changed
            or "shading" in operation
            and shading_settings["enabled"]
            and spatial_record is not None,
        ),
        ("background", background_changed),
        ("background_light", light_changed),
        ("background_pattern", pattern_changed),
        ("mist", mist_changed),
        ("cloud", cloud_changed),
    ):
        if changed:
            effective_recipe[name] = dict(effect_records[name]["settings"])
            applied_sections.add(name)
    if stars_changed:
        assert stars_record is not None
        effective_recipe["stars"] = stars_settings_to_recipe(stars_record["settings"])
        applied_sections.add("stars")
    if rim_changed:
        assert rim_record is not None
        effective_recipe["rim_light"] = rim_record["settings"]
        applied_sections.add("rim_light")
    if finish_kind is not None:
        effective_recipe[finish_kind] = finish_records[finish_kind]["settings"]
        applied_sections.add(finish_kind)
    synchronized_recipe = dict(current_recipe)
    for name in applied_sections:
        synchronized_recipe[name] = effective_recipe[name]
    published_recipe = (
        snapshots["recipe.toml"]
        if _same_effective_recipe(synchronized_recipe, current_recipe, (width, height))
        else tomli_w.dumps(synchronized_recipe).encode()
    )
    effective_recipe_bytes = (
        published_recipe
        if _same_effective_recipe(synchronized_recipe, effective_recipe, (width, height))
        else tomli_w.dumps(effective_recipe).encode()
    )
    (stage / "recipe.toml").write_bytes(effective_recipe_bytes)
    stale = effects_stale(effect_records)
    appearance = corrected if enabled and not stale else foreground
    appearance = selected_local_sharpening(
        project,
        stage,
        appearance,
        alpha,
        dict(effect_records, developed_id=state["developed_id"], assets=assets),
        sharpening_off=stale,
    )
    appearance, clipping = selected_exposure(
        project,
        stage,
        appearance,
        alpha,
        dict(effect_records, developed_id=state["developed_id"], assets=assets),
        exposure_off=stale,
    )
    appearance = select_post_exposure_foreground(
        project,
        stage,
        appearance,
        alpha,
        dict(effect_records, developed_id=state["developed_id"], assets=assets),
        effects_off=stale,
    )
    review_weight, opacity = (
        (
            scalar16(stage_asset(project, stage, assets, "shadow_weight16.png")),
            shading_record["opacity"],
        )
        if shading_record and shading_record["enabled"] and not stale
        else (None, 0.0)
    )
    spatial_operands = (
        SpatialFadeOperands(
            scalar16(stage_asset(project, stage, assets, "effects/spatial-fade/weight16.png")),
            scalar16(stage_asset(project, stage, assets, "effects/spatial-fade/protection16.png"))
            != 0,
            spatial_record,
            scalar16(stage_asset(project, stage, assets, "effects/spatial-fade/reduction16.png"))
            if spatial_record["schema_version"] == 2
            else None,
        )
        if spatial_record is not None and spatial_record["enabled"] and not stale
        else None
    )
    review_background = (
        read_rgb16(stage_asset(project, stage, assets, "background/background_rgb16.tif"))
        if background_record is not None and not stale
        else None
    )
    review_base = review_background
    if light_record is not None and light_record["settings"]["enabled"] and not stale:
        light_pixels = read_rgb16(
            stage_asset(project, stage, assets, "background_light/light_rgb16.tif")
        )
        review_background = combine_background_light(
            review_base if review_base is not None else np.zeros_like(light_pixels),
            light_pixels,
            enabled=True,
        )
    from .background import uses_backdrop_dither

    shown = (
        display_background(
            review_background,
            PatternOperands(
                pattern_record["settings"],
                scalar16(stage_asset(project, stage, assets, PATTERN_FILES[0])),
            ),
        )
        if pattern_record is not None and not stale
        else None
    )
    overview_options = {
        "developed_id": state["developed_id"],
        "background16": review_background,
        "display_background16": shown,
        "dither_background": not stale
        and (
            uses_backdrop_dither(
                background_record["settings"] if background_record is not None else None
            )
            or pattern_visible(pattern_record["settings"] if pattern_record is not None else None)
        ),
        "spatial_fade": spatial_operands,
        "fade_background16": review_base
        if review_base is not None
        else np.zeros_like(appearance)
        if spatial_operands is not None
        else None,
        "weight16": review_weight,
        "opacity": opacity,
    }
    compare_parent = (
        mist_changed
        or cloud_changed
        or stars_changed
        or pattern_changed
        or rim_changed
        or finish_kind is not None
    )
    before_stale = stale or (rim_changed and effects_stale(manifest))
    if compare_parent and not stale:
        preflight_stars_review_product(
            [[0, 0, width, height]],
            stars_record,
            None if before_stale else parent_stars,
            presentation_visits=stars_layout_visits,
        )
    review = write_revision_overview(
        stage / "review",
        source,
        appearance,
        alpha,
        revision=revision,
        bounded_diagnostics=finish_kind is not None,
        force_result=finish_kind is not None
        and not before_stale
        and any(
            prior["settings"]["enabled"] and prior["settings"]["amount"]
            for prior in parent_finish.values()
        ),
        **saved_overview_effects(
            project,
            stage,
            {"assets": assets, "developed_id": state["developed_id"], **effect_records},
            alpha,
            protection=hard_protection,
            effects_off=stale,
            has_backdrop=review_background is not None or shown is not None,
            retained_bytes=source.nbytes + appearance.nbytes,
        ),
        **overview_options,
    )
    review.update(effect_records)
    if sharpening_record is not None:
        review["label"] += (
            "; Local sharpening ON"
            if sharpening_record["enabled"] and not stale
            else "; Local sharpening OFF"
        )
    if exposure_record is not None:
        review["local_exposure_clipping"] = clipping
        review["label"] += (
            "; local exposure OFF"
            if stale or not exposure_record["enabled"]
            else f"; local exposure ON {exposure_record['settings']['ev']} EV"
        )
    if fade_record is not None:
        review["label"] += (
            "; Shadow fade ON" if fade_record["enabled"] and not stale else "; Shadow fade OFF"
        )
    if tone_record is not None:
        review["label"] += (
            "; Local tone curve ON"
            if tone_record["enabled"] and not stale
            else "; Local tone curve OFF"
        )
    if texture_record is not None:
        review["label"] += "; Local texture " + (
            "ON" if texture_record["enabled"] and not stale else "OFF"
        )
    if rim_record is not None:
        review["label"] += " · Rim Light " + (
            "ON" if rim_enabled(rim_record) and not stale else "OFF"
        )
    for name, finish_record in finish_records.items():
        review["label"] += f" · {finish_label(name)} " + (
            "ON" if finish_record["settings"]["enabled"] and not stale else "OFF"
        )
    if spatial_record is not None:
        review["label"] += (
            "; Fade into background ON; diagnostic backdrops retain its selected target"
            if spatial_operands is not None
            else "; Fade into background OFF"
        )
    review["label"] += "; cleanup ON" if enabled and not stale else "; cleanup OFF"
    review["label"] += (
        "; shading ON; baked shading preview" if review_weight is not None else "; shading OFF"
    )
    if stale:
        review["label"] += (
            "; BASE comparison: cleanup OFF; shading OFF; stale enabled effects need scoped rebuild or explicit disable"
        )
    (stage / "review/manifest.json").write_bytes(_json_bytes(review))
    if compare_parent:
        before_options = dict(overview_options)
        before_foreground = appearance
        if rim_changed:
            before_foreground, _, _ = saved_layers(
                project, parent, state["developed_id"], effects_off=before_stale
            )
            if before_stale:
                before_options.update(
                    background16=None,
                    display_background16=None,
                    dither_background=False,
                    spatial_fade=None,
                    fade_background16=None,
                    opacity=0.0,
                    weight16=None,
                )
        if pattern_changed:
            old_pattern = saved_pattern(
                project, saved_asset(project, f"revisions/{parent}"), manifest, off=stale
            )
            before_options["display_background16"] = display_background(
                review_background, old_pattern
            )
            before_options["dither_background"] = not stale and (
                uses_backdrop_dither(manifest.get("background", {}).get("settings"))
                or pattern_visible(old_pattern.settings if old_pattern is not None else None)
            )
        write_revision_overview(
            stage / "review-before",
            source,
            before_foreground,
            alpha,
            revision=parent,
            **saved_overview_effects(
                project,
                saved_asset(project, f"revisions/{parent}"),
                manifest,
                alpha,
                protection=hard_protection,
                effects_off=before_stale,
                has_backdrop=before_options["background16"] is not None
                or before_options["display_background16"] is not None,
                retained_bytes=source.nbytes + before_foreground.nbytes,
            ),
            align_result=True,
            bounded_diagnostics=finish_kind is not None,
            **before_options,
        )
    # Input snapshots remain consumed-input evidence. Bind the new output only
    # after its actual record and all four operands exist, so first repeats hit.
    if sharpening_record is not None or tone_record is not None or texture_record is not None:
        upstream_hashes = {
            **{name: reference["sha256"] for name, reference in assets.items()},
            **{
                str(path.relative_to(stage)): digest(path.read_bytes())
                for path in stage.rglob("*")
                if path.is_file()
                and (
                    str(path.relative_to(stage)).startswith("effects/")
                    or path.name
                    in {"foreground_rgb16.tif", "corrected_rgb16.tif", "base_alpha16.png"}
                )
            },
        }
    else:
        upstream_hashes = {}
    identity["local_sharpening"] = _sharpening_reuse_binding(effect_records, upstream_hashes)
    identity["local_tone_curve"] = _tone_curve_reuse_binding(effect_records, upstream_hashes)
    identity.update(_texture_reuse_binding(effect_records, upstream_hashes))
    for target, saved_record, inventory in (
        ("spatial_fade", spatial_record, spatial_fade_files),
        ("shadow_fade", fade_record, shadow_fade_files),
    ):
        prefix = "effects/" + target.replace("_", "-") + "/"
        identity[target] = _fade_reuse_binding(
            target,
            saved_record,
            {
                prefix + name: digest(
                    stage_asset(project, stage, assets, prefix + name).read_bytes()
                )
                for name in inventory(saved_record)
            }
            if saved_record is not None
            else {},
        )
    identity["background_light"] = _background_light_reuse_binding(
        light_record,
        {
            name: digest(stage_asset(project, stage, assets, name).read_bytes())
            for name in ("background_light/light_rgb16.tif", "background_light/settings.json")
        }
        if light_record is not None
        else {},
    )
    if mist_record is not None:
        identity["mist"] = mist_record
    if stars_record is not None:
        identity["stars"] = stars_record
    if rim_record is not None:
        identity["rim_light"] = rim_record
    if finish_records:
        identity["result_finish"] = finish_records
    if cloud_record is not None:
        identity["cloud"] = cloud_record
    if pattern_record is not None:
        identity["background_pattern"] = pattern_record
    result = {
        "revision": revision,
        "parent": parent,
        "developed_id": state["developed_id"],
        "kind": "effects",
        "model": {"inference": "not invoked; saved base layers only"},
        "effects_reuse": identity,
        "reused": False,
        "status": "review_needed",
        "final_acceptable": True,
        "inputs_digest": operation["inputs_digest"],
        **effect_records,
    }
    (stage / "result.json").write_bytes(_json_bytes(result))
    collect_stage_assets(project, stage, assets)
    files = {
        str(p.relative_to(stage)): digest(p.read_bytes()) for p in stage.rglob("*") if p.is_file()
    }
    new_manifest = dict(
        manifest,
        **result,
        complete=True,
        schema_version=revision_schema_for_effects(effect_records),
        files=files,
        assets=assets,
        parent_manifest_sha256=digest(parent_bytes),
        scope_xyxy=scope,
        draft_digest=digest(effective_recipe_bytes + b"\0" + snapshots["guides.json"]),
        foreground_asset="corrected_rgb16.tif" if enabled else "foreground_rgb16.tif",
    )
    (stage / "manifest.json").write_bytes(_json_bytes(new_manifest))

    destination = revisions / revision
    validated_appearance = bool(finish_records) or any(
        record is not None
        for record in (
            spatial_record,
            light_record,
            pattern_record,
            tone_record,
            texture_record,
            mist_record,
            cloud_record,
            stars_record,
            rim_record,
        )
    )
    if validated_appearance:
        _validate_revision_directory(
            project, revision, state["developed_id"], str(stage.relative_to(project))
        )
    recheck()
    try:
        publish_artifacts(stage, destination)
        read_revision(project, revision, state["developed_id"])
        if published_recipe != snapshots["recipe.toml"]:
            _atomic_bytes(
                saved_asset(project, "recipe.toml"),
                published_recipe,
                validate_before_replace=recheck,
            )
            snapshots["recipe.toml"] = published_recipe
        record_generated_result(state, revision, new_manifest)
        _atomic_json(saved_asset(project, "state.json"), state, validate_before_replace=recheck)
    except (OSError, ProjectError) as error:
        if (
            validated_appearance
            and destination.exists()
            and (
                isinstance(error, OSError)
                or mist_changed
                or cloud_changed
                or stars_changed
                or rim_changed
                or finish_kind is not None
            )
        ):
            effect_name = (
                finish_label(finish_kind)
                if finish_kind is not None
                else "Rim Light"
                if rim_changed
                else "Stars"
                if stars_changed
                else "Mist"
                if mist_changed
                else "Cloud"
                if cloud_changed
                else "Background light"
                if light_changed
                else "Background pattern"
                if pattern_changed
                else "Fade into background"
                if spatial_changed
                else "Local tone curve"
                if tone_changed
                else "Local texture"
                if texture_changed
                else "Effects"
            )
            publication_status = (
                "publication interrupted"
                if isinstance(error, ProjectError)
                and (finish_kind is None or not isinstance(error.__cause__, OSError))
                else "publication durability unconfirmed"
            )
            original_diagnosis = (
                f" ({error})"
                if mist_changed
                or cloud_changed
                or stars_changed
                or rim_changed
                or finish_kind is not None
                else ""
            )
            observed = ""
            if finish_kind is not None:
                if isinstance(error.__cause__, OSError):
                    original_diagnosis += f" (system error: {error.__cause__})"
                try:
                    observed_state = _read_json(project, "state.json")
                    observed = (
                        f" Observed working revision {observed_state.get('working_revision')}, "
                        f"latest Result {observed_state.get('latest_result_revision')} and "
                        f"accepted revision {observed_state.get('accepted_revision')}."
                    )
                except ProjectError:
                    observed = " Project state could not be read after the publication error."
            raise ProjectError(
                f"{effect_name} {publication_status}: visible revision {destination}"
                f"{original_diagnosis}.{observed} "
                "Reload project status and inspect or explicitly restore this revision before retrying; "
                "its files and earlier accepted work were retained."
            ) from error
        raise
    return dict(
        result,
        inputs_digest=draft_digest(project),
        revision_inputs_digest=new_manifest["draft_digest"],
        manifest_file=str(destination / "manifest.json"),
        review_manifest_file=str(destination / "review/manifest.json"),
        **(
            {
                "base_manifest_sha256": digest(parent_bytes),
                "revision_manifest_sha256": digest(_json_bytes(new_manifest)),
            }
            if mist_changed
            or cloud_changed
            or stars_changed
            or pattern_changed
            or rim_changed
            or finish_kind is not None
            else {}
        ),
        **({"rim_area": rim_receipt_area} if rim_changed else {}),
    )
