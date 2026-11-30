"""Immutable native Rim Light operands, validation, and operation ingress."""

import json
import math
import re
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, TypedDict

import numpy as np
from PIL import Image

from .assets import (
    AssetReference,
    _checksum,
    inherit_revision_files,
    logical_revision_path,
    open_mask_pixels,
    pillow_mask_decode_bytes,
    resolve_asset,
    revision_asset,
    revision_hashes,
    stage_asset,
)
from .project import ProjectError, _file_signature, _json_bytes, _read_json, check_space, digest
from .rim_light import (
    RIM_ALGORITHM,
    RimArea,
    RimSettings,
    estimate_rim_work,
    make_rim_weight,
    rim_rgb_bytes,
    validate_rim,
    validate_rim_settings,
)

MAX_RIM_REQUEST_BYTES = 65_536
RIM_PREFIX = "effects/rim-light/"
RIM_SETTINGS_ROLE = RIM_PREFIX + "settings.json"
RIM_AREA_ROLE = RIM_PREFIX + "area.json"
RIM_WEIGHT_ROLE = RIM_PREFIX + "weight16.png"
RIM_ALPHA_ROLE = RIM_PREFIX + "alpha16.png"
RIM_PROTECTION_ROLE = RIM_PREFIX + "protection.png"
_ROLES = {
    RIM_SETTINGS_ROLE: "settings_sha256",
    RIM_AREA_ROLE: "area_sha256",
    RIM_WEIGHT_ROLE: "weight_sha256",
    RIM_ALPHA_ROLE: "alpha_sha256",
    RIM_PROTECTION_ROLE: "protection_sha256",
}
_TEXT_ROLES = {RIM_SETTINGS_ROLE, RIM_AREA_ROLE}
_RASTER_ROLES = _ROLES.keys() - _TEXT_ROLES
_CURRENT_ALPHA = "base_alpha16.png"
_CURRENT_LOCK = "supports/protection.png"
_MEMORY_LIMIT = 512 * 2**20


class RimApply(TypedDict):
    action: Literal["apply"]
    settings: RimSettings
    area: RimArea


class RimDisable(TypedDict):
    action: Literal["disable"]


type RimRequest = RimApply | RimDisable


class RimRecord(TypedDict):
    schema_version: Literal[1]
    algorithm: str
    developed_id: str
    width: int
    height: int
    settings: RimSettings
    stale: bool
    settings_sha256: str
    area_sha256: str
    weight_sha256: str
    alpha_sha256: str
    protection_sha256: str


@dataclass(frozen=True)
class RimOperands:
    record: RimRecord
    area: RimArea
    weight16: np.ndarray
    alpha16: np.ndarray
    protection: np.ndarray


def rim_enabled(record: Mapping[str, Any] | None) -> bool:
    return record is not None and record["settings"]["enabled"]


def _strict_rim_json(raw: bytes) -> dict[str, Any]:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ProjectError("Duplicate Rim Light JSON field")
        return value

    def finite(token: str) -> float:
        value = float(token)
        if not math.isfinite(value):
            raise ProjectError("Nonfinite Rim Light JSON number")
        return value

    try:
        value = json.loads(raw, object_pairs_hook=unique, parse_float=finite, parse_constant=finite)
    except ProjectError:
        raise
    except (ValueError, RecursionError) as error:
        raise ProjectError("Invalid Rim Light JSON") from error
    if not isinstance(value, dict):
        raise ProjectError("Rim Light JSON must be an object")
    return value


def parse_rim_request(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_RIM_REQUEST_BYTES:
        raise ProjectError("Rim Light JSON exceeds 65536 bytes")
    return _strict_rim_json(raw)


def read_rim_request_bytes(path: Path) -> bytes:
    with path.open("rb") as stream:
        return stream.read(MAX_RIM_REQUEST_BYTES + 1)


def validate_rim_request(value: Any, size_wh: tuple[int, int]) -> RimRequest:
    if isinstance(value, dict):
        if set(value) == {"action"} and value["action"] == "disable":
            return {"action": "disable"}
        if set(value) == {"action", "settings", "area"} and value["action"] == "apply":
            settings, area = validate_rim(value["settings"], value["area"], size_wh)
            if settings["enabled"] and not area["regions"]:
                raise ProjectError("Enabled Rim Light needs an authored stroke")
            return {"action": "apply", "settings": settings, "area": area}
    raise ProjectError("Rim Light requires Apply with complete settings and area or Disable alone")


def validate_rim_operation(value: Any, size_wh: tuple[int, int]) -> RimRequest:
    if (
        not isinstance(value, dict)
        or set(value)
        != {
            "schema_version",
            "kind",
            "developed_id",
            "base_revision",
            "inputs_digest",
            "scope_xyxy",
            "candidate_comparison",
            "rim_light",
        }
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 2
        or value["kind"] != "effects"
        or type(value["candidate_comparison"]) is not bool
        or not isinstance(value["base_revision"], str)
        or not re.fullmatch(r"rev-[0-9]{3,}", value["base_revision"])
        or any(
            not isinstance(value[name], str) or not re.fullmatch(r"[0-9a-f]{64}", value[name])
            for name in ("developed_id", "inputs_digest")
        )
    ):
        raise ProjectError("Rim Light requires an exclusive schema-2 effects operation")
    scope = value["scope_xyxy"]
    if (
        not isinstance(scope, list)
        or any(type(sample) is not int for sample in scope)
        or scope != [0, 0, *size_wh]
    ):
        raise ProjectError("Rim Light scope must cover the full native image")
    return validate_rim_request(value["rim_light"], size_wh)


def validate_rim_bindings(directory: Path, manifest: dict[str, Any]) -> None:
    """Check the closed namespace even when a revision validation cache is warm."""
    present = "rim_light" in manifest
    namespace = directory / RIM_PREFIX
    expected = {Path(name).name for name in _TEXT_ROLES} if present else set()
    local: set[str] = set()
    if namespace.exists() or namespace.is_symlink():
        if not present or namespace.resolve() != namespace or not namespace.is_dir():
            raise ProjectError("Invalid saved Rim Light namespace")
        for member in namespace.iterdir():
            if member.is_symlink() or not member.is_file():
                raise ProjectError("Invalid saved Rim Light member")
            local.add(member.name)
    if local != expected:
        raise ProjectError("Missing or unknown saved Rim Light members")
    for group, roles in (("files", _TEXT_ROLES), ("assets", _RASTER_ROLES)):
        declared = {
            name
            for name in manifest[group]
            if logical_revision_path(name).parts[:2] == ("effects", "rim-light")
        }
        if declared != (roles if present else set()):
            raise ProjectError("Missing, unknown or unbound saved Rim Light roles")


def require_prepared_rim(manifest: dict[str, Any], parent: dict[str, Any]) -> None:
    """A Prepare may change current guides but cannot rewrite its donor's saved Rim."""
    if "rim_light" not in manifest and "rim_light" not in parent:
        return
    hashes, parent_hashes = revision_hashes(manifest), revision_hashes(parent)
    if (
        ("rim_light" in manifest) != ("rim_light" in parent)
        or _json_bytes({"rim": manifest.get("rim_light")})
        != _json_bytes({"rim": parent.get("rim_light")})
        or any(hashes.get(role) != parent_hashes.get(role) for role in _ROLES)
    ):
        raise ProjectError("Prepared revision must preserve its immediate parent's Rim Light")


def validate_rim_parent(
    manifest: dict[str, Any],
    parent: dict[str, Any],
    operation: dict[str, Any] | None,
    size_wh: tuple[int, int],
) -> None:
    """Prove frozen operands descend from the immediate parent or its retained Apply."""
    record, previous = manifest.get("rim_light"), parent.get("rim_light")
    if "rim_light" not in manifest and "rim_light" not in parent and operation is None:
        return
    kind = manifest["kind"]
    if kind == "prepare":
        require_prepared_rim(manifest, parent)
        return
    if kind == "effects":
        for name in (_CURRENT_ALPHA, _CURRENT_LOCK, "foreground_rgb16.tif"):
            if manifest["assets"].get(name) != parent["assets"].get(name):
                raise ProjectError("Rim Light effects must preserve the completed base operands")
    if operation is not None:
        change = validate_rim_operation(operation, size_wh)
        if (
            kind != "effects"
            or parent.get("kind") not in {"matte", "repair", "effects"}
            or operation["base_revision"] != parent["revision"]
            or operation["developed_id"] != manifest["developed_id"]
            or operation["inputs_digest"] != manifest.get("inputs_digest")
            or operation["scope_xyxy"] != manifest.get("scope_xyxy")
        ):
            raise ProjectError("Rim Light request and saved revision identities differ")
        if change["action"] == "apply":
            hashes = revision_hashes(manifest)
            if (
                record is None
                or _json_bytes(record["settings"]) != _json_bytes(dict(change["settings"]))
                or record["area_sha256"] != digest(_json_bytes(dict(change["area"])))
                or record["alpha_sha256"] != hashes.get(_CURRENT_ALPHA)
                or record["protection_sha256"] != hashes.get(_CURRENT_LOCK)
            ):
                raise ProjectError("Saved Rim Light differs from the retained Apply")
            return
        if previous is None:
            raise ProjectError("Retained Rim Light Disable has no previously applied record")
        settings = dict(previous["settings"], enabled=False)
        previous = dict(previous, settings=settings, settings_sha256=digest(_json_bytes(settings)))
    if (
        record is None
        or previous is None
        or _json_bytes(dict(record, stale=False)) != _json_bytes(dict(previous, stale=False))
    ):
        raise ProjectError("Saved Rim Light differs from its inherited operands")


def rim_disk_bytes(size_wh: tuple[int, int]) -> int:
    width, height = size_wh
    return 3 * width * height + 2**20


def _loading_bytes(size_wh: tuple[int, int]) -> int:
    width, height = size_wh
    pixels = width * height
    monochrome = pillow_mask_decode_bytes(size_wh, "I;16")
    categorical = pillow_mask_decode_bytes(size_wh, "L")
    return max(3 * pixels + monochrome, 2 * pixels + categorical, 5 * pixels) + 2**20


def rim_selection_bytes(size_wh: tuple[int, int]) -> int:
    return _loading_bytes(size_wh) + rim_rgb_bytes(size_wh)


def preflight_rim_build(change: RimApply, size_wh: tuple[int, int]) -> None:
    width, height = size_wh
    estimate_rim_work(
        change["settings"],
        change["area"],
        size_wh,
        retained_bytes=0,
        additional_native_bytes=_loading_bytes(size_wh) + 6 * width * height,
    )


def _read_plane(path: Path, size_wh: tuple[int, int], *, categorical: bool) -> np.ndarray:
    modes = {"L"} if categorical else {"I;16", "I;16B", "I;16L"}
    with open_mask_pixels(path) as image:
        if image.size != size_wh or image.mode not in modes:
            raise ProjectError("Invalid native Rim Light plane precision or dimensions")
        values = np.array(image, dtype=np.uint8 if categorical else np.uint16)
    if not categorical:
        return values
    # Check categorical bytes with bounded scratch before converting to a boolean mask.
    samples = values.ravel()
    for start in range(0, samples.size, 65_536):
        block = samples[start : start + 65_536]
        if np.any((block != 0) & (block != 255)):
            raise ProjectError("Rim Light protection must be categorical 0/255")
    return values != 0


def read_rim_area(project: Path, directory: Path, manifest: dict[str, Any]) -> RimArea:
    record = manifest["rim_light"]
    path = revision_asset(project, directory, manifest, RIM_AREA_ROLE)
    raw = read_rim_request_bytes(path)
    _, area = validate_rim(
        record["settings"], parse_rim_request(raw), (record["width"], record["height"])
    )
    if raw != _json_bytes(dict(area)) or digest(raw) != record["area_sha256"]:
        raise ProjectError("Invalid canonical saved Rim Light area or hash")
    return area


type PlaneKey = tuple[Path, tuple[int, ...]]


@lru_cache(maxsize=64)
def _verify_geometry(
    alpha_key: PlaneKey,
    lock_key: PlaneKey,
    weight_key: PlaneKey,
    geometry: bytes,
    area_bytes: bytes,
    size_wh: tuple[int, int],
) -> bool:
    # The cache retains signatures and a verification witness, never decoded rasters.
    alpha = _read_plane(alpha_key[0], size_wh, categorical=False)
    protection = _read_plane(lock_key[0], size_wh, categorical=True)
    expected = make_rim_weight(alpha, protection, json.loads(geometry), json.loads(area_bytes))
    del alpha, protection
    saved = _read_plane(weight_key[0], size_wh, categorical=False)
    if not np.array_equal(expected, saved):
        raise ProjectError("Saved Rim Light weight differs from bound native geometry")
    if any(
        _file_signature(path) != signature for path, signature in (alpha_key, lock_key, weight_key)
    ):
        raise ProjectError("Saved Rim Light operands changed during validation")
    return bool(expected.any())


def validate_rim_revision(project: Path, directory: Path, manifest: dict[str, Any]) -> None:
    """Verify the canonical record and native geometry before cached revision return."""
    try:
        validate_rim_bindings(directory, manifest)
        prepared = manifest.get("kind") == "prepare"
        recipe_path = revision_asset(project, directory, manifest, "recipe.toml")
        recipe_raw = recipe_path.read_bytes()
        if digest(recipe_raw) != manifest["files"].get("recipe.toml"):
            raise ProjectError("Saved Rim Light recipe binding changed")
        recipe = tomllib.loads(recipe_raw.decode())
        if "rim_light" not in manifest:
            if "rim_light" in recipe:
                if not prepared:
                    raise ProjectError("Unbound effective Rim Light recipe settings")
                metadata = _read_json(project, "source.json")["metadata"]
                validate_rim_settings(recipe["rim_light"], (metadata["width"], metadata["height"]))
            return
        strict = _strict_rim_json((directory / "manifest.json").read_bytes())
        if _json_bytes(strict) != _json_bytes(manifest):
            raise ProjectError("Saved Rim Light manifest changed during validation")
        record = manifest["rim_light"]
        metadata = _read_json(project, "source.json")["metadata"]
        size = (metadata["width"], metadata["height"])
        if (
            not isinstance(record, dict)
            or set(record) != RimRecord.__required_keys__
            or type(record["schema_version"]) is not int
            or record["schema_version"] != 1
            or record["algorithm"] != RIM_ALGORITHM
            or record["developed_id"] != manifest["developed_id"]
            or type(record["width"]) is not int
            or type(record["height"]) is not int
            or (record["width"], record["height"]) != size
            or type(record["stale"]) is not bool
            or manifest.get("kind") not in {"prepare", "matte", "repair", "effects"}
        ):
            raise ProjectError("Invalid saved Rim Light identity, dimensions, algorithm or schema")
        settings = validate_rim_settings(record["settings"], size)
        raw = read_rim_request_bytes(
            revision_asset(project, directory, manifest, RIM_SETTINGS_ROLE)
        )
        hashes = revision_hashes(manifest)
        if (
            raw != _json_bytes(dict(settings))
            or raw != _json_bytes(record["settings"])
            or digest(raw) != hashes.get(RIM_SETTINGS_ROLE)
            or any(record[key] != hashes[role] for role, key in _ROLES.items())
        ):
            raise ProjectError("Invalid canonical saved Rim Light settings or operand binding")
        if not prepared:
            if not {_CURRENT_ALPHA, _CURRENT_LOCK} <= hashes.keys():
                raise ProjectError("Rim Light requires current alpha and hard protection")
            if raw != _json_bytes(dict(validate_rim_settings(recipe.get("rim_light"), size))):
                raise ProjectError("Rim Light effective recipe and saved settings differ")
            stale = settings["enabled"] and (
                record["alpha_sha256"] != hashes[_CURRENT_ALPHA]
                or record["protection_sha256"] != hashes[_CURRENT_LOCK]
            )
            if record["stale"] != stale:
                raise ProjectError("Saved Rim Light stale state differs from its dependencies")
        elif "rim_light" in recipe:
            validate_rim_settings(recipe["rim_light"], size)
        area = read_rim_area(project, directory, manifest)
        estimate_rim_work(
            settings, area, size, retained_bytes=0, additional_native_bytes=_loading_bytes(size)
        )

        def plane_key(role: str) -> PlaneKey:
            path = resolve_asset(project, manifest["assets"][role])
            return path, _file_signature(path)

        geometry = _json_bytes(dict(settings, enabled=False, amount=0.0))
        nonempty = _verify_geometry(
            plane_key(RIM_ALPHA_ROLE),
            plane_key(RIM_PROTECTION_ROLE),
            plane_key(RIM_WEIGHT_ROLE),
            geometry,
            _json_bytes(dict(area)),
            size,
        )
        if settings["enabled"] and not nonempty:
            raise ProjectError("Saved enabled Rim Light has no eligible rim")
    except ProjectError:
        raise
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
        raise ProjectError(f"Invalid saved Rim Light revision: {error}") from error


def stage_rim(
    project: Path,
    parent: str | None,
    stage: Path,
    assets: dict[str, AssetReference],
    manifest: dict[str, Any],
    request: RimRequest | None = None,
    *,
    alpha_role: str | None,
    lock_role: str,
    cancel: Callable[[], bool] | None = None,
) -> RimRecord | None:
    old: RimRecord | None = manifest.get("rim_light")
    if old is None and (request is None or request["action"] == "disable"):
        return None
    if parent is None or parent != manifest.get("revision"):
        raise ProjectError("Rim Light requires a bound donor revision")
    if alpha_role is None:
        if request is not None or old is None:
            raise ProjectError("Prepare can only inherit saved Rim Light")
        inherit_revision_files(project, parent, stage, assets, list(_ROLES))
        return old
    if request is not None and request["action"] == "apply":
        source = _read_json(project, "source.json")
        size = (source["metadata"]["width"], source["metadata"]["height"])
        preflight_rim_build(request, size)
        check_space(project, rim_disk_bytes(size))
        if manifest["developed_id"] != source["developed_id"] or manifest.get("kind") == "prepare":
            raise ProjectError("Rim Light needs a completed base on the same developed image")
        alpha = _read_plane(
            stage_asset(project, stage, assets, alpha_role), size, categorical=False
        )
        protection = _read_plane(
            stage_asset(project, stage, assets, lock_role), size, categorical=True
        )
        settings, area = request["settings"], request["area"]
        weight = make_rim_weight(alpha, protection, settings, area, cancel=cancel)
        if settings["enabled"] and not weight.any():
            raise ProjectError("No eligible rim in the authored strokes and light direction")
        (stage / RIM_PREFIX).mkdir(parents=True)
        raw_settings, raw_area = _json_bytes(dict(settings)), _json_bytes(dict(area))
        (stage / RIM_SETTINGS_ROLE).write_bytes(raw_settings)
        (stage / RIM_AREA_ROLE).write_bytes(raw_area)
        weight_path = stage / RIM_WEIGHT_ROLE
        Image.fromarray(weight).save(weight_path)
        # An effects stage inherits both inputs unchanged. Alias their immutable objects.
        assets[RIM_ALPHA_ROLE] = assets[alpha_role].copy()
        assets[RIM_PROTECTION_ROLE] = assets[lock_role].copy()
        return {
            "schema_version": 1,
            "algorithm": RIM_ALGORITHM,
            "developed_id": manifest["developed_id"],
            "width": size[0],
            "height": size[1],
            "settings": settings,
            "stale": False,
            "settings_sha256": digest(raw_settings),
            "area_sha256": digest(raw_area),
            "weight_sha256": _checksum(weight_path),
            "alpha_sha256": assets[RIM_ALPHA_ROLE]["sha256"],
            "protection_sha256": assets[RIM_PROTECTION_ROLE]["sha256"],
        }
    assert old is not None
    inherit_revision_files(project, parent, stage, assets, list(_ROLES))
    result = old.copy()
    if request is not None:
        result["settings"] = {**old["settings"], "enabled": False}
        raw = _json_bytes(dict(result["settings"]))
        (stage / RIM_SETTINGS_ROLE).write_bytes(raw)
        result["settings_sha256"] = digest(raw)
    result["stale"] = rim_enabled(result) and (
        _checksum(stage_asset(project, stage, assets, alpha_role)) != old["alpha_sha256"]
        or _checksum(stage_asset(project, stage, assets, lock_role)) != old["protection_sha256"]
    )
    return result


def read_rim(
    project: Path,
    directory: Path,
    manifest: dict[str, Any],
    *,
    current_alpha: np.ndarray | None = None,
    current_lock: np.ndarray | None = None,
) -> RimOperands | None:
    """Read the build-time planes, reusing supplied planes at matching bindings."""
    record: RimRecord | None = manifest.get("rim_light")
    if record is None:
        return None
    size = (record["width"], record["height"])
    if rim_selection_bytes(size) > _MEMORY_LIMIT:
        raise ProjectError("Rim Light operand loading and RGB selection exceed 512 MiB")
    area = read_rim_area(project, directory, manifest)
    alpha = current_alpha
    if (
        alpha is None
        or manifest["assets"].get(_CURRENT_ALPHA, {}).get("sha256") != record["alpha_sha256"]
    ):
        alpha = _read_plane(
            revision_asset(project, directory, manifest, RIM_ALPHA_ROLE), size, categorical=False
        )
    protection = current_lock
    if (
        protection is None
        or manifest["assets"].get(_CURRENT_LOCK, {}).get("sha256") != record["protection_sha256"]
    ):
        protection = _read_plane(
            revision_asset(project, directory, manifest, RIM_PROTECTION_ROLE),
            size,
            categorical=True,
        )
    weight = _read_plane(
        revision_asset(project, directory, manifest, RIM_WEIGHT_ROLE), size, categorical=False
    )
    return RimOperands(record, area, weight, alpha, protection)
