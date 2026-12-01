"""Validated immutable operands and request boundaries for the two Result effects."""

from __future__ import annotations

import json
import math
import os
import re
import tomllib
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from PIL import Image

from .assets import (
    AssetReference,
    _checksum,
    inherit_revision_files,
    logical_revision_path,
    open_mask_pixels,
    revision_asset,
    revision_hashes,
    stage_asset,
)
from .guidance import coordinates
from .mist import PROTECTION_ROLE, make_mist_clear, validate_mist_area
from .project import (
    ProjectError,
    _asset,
    _file_signature,
    _json_bytes,
    _open_regular_file,
    _read_json,
    digest,
)
from .surface_material import MATERIAL_CANONICAL_LIMIT, MATERIAL_ENCODED_LIMIT

if TYPE_CHECKING:
    from .result_finish import ResultFinish
    from .surface_material import SurfaceMaterial

FINISH_EFFECTS = ("surface_texture", "film_grain")
FINISH_VERSION = "result-finish-v1"
MATERIAL_ROLE = "surface-texture/material16.png"
MATERIAL_DESCRIPTOR_ROLE = "surface-texture/material.json"
MAX_FINISH_REQUEST_BYTES = 2_000_000
_RENDER_BYTES_LIMIT = 2 * 1024**3
_LABELS = {"surface_texture": "Surface texture", "film_grain": "Film grain"}
_MATERIAL_BINDINGS = {
    MATERIAL_ROLE: "material_sha256",
    MATERIAL_DESCRIPTOR_ROLE: "material_descriptor_sha256",
}


def finish_label(kind: str) -> str:
    return _LABELS[kind]


def _prefix(kind: str) -> str:
    return kind.replace("_", "-")


def _members(kind: str) -> dict[str, str]:
    prefix = _prefix(kind)
    return {
        f"{prefix}/settings.json": "settings_sha256",
        f"{prefix}/area.json": "area_sha256",
        f"{prefix}/clear16.png": "clear_sha256",
        **(_MATERIAL_BINDINGS if kind == "surface_texture" else {}),
    }


def finish_settings(kind: str, value: Any, size_wh: tuple[int, int]) -> dict[str, Any]:
    if kind == "surface_texture":
        from .surface_texture import validate_surface_texture

        return validate_surface_texture(value, size_wh)
    if kind == "film_grain":
        from .film_grain import validate_film_grain

        return validate_film_grain(value)
    raise ProjectError("Unknown Result finishing effect")


def finish_algorithm(kind: str) -> str:
    if kind == "surface_texture":
        from .surface_texture import SURFACE_ALGORITHM

        return SURFACE_ALGORITHM
    if kind == "film_grain":
        from .film_grain import GRAIN_ALGORITHM

        return GRAIN_ALGORITHM
    raise ProjectError("Unknown Result finishing effect")


def _finish_area(kind: str, value: Any, developed_id: str, size: tuple[int, int]) -> dict[str, Any]:
    try:
        return validate_mist_area(value, developed_id, *size)
    except ProjectError as error:
        raise ProjectError(
            str(error).replace("Clear mist", f"{finish_label(kind)} Clear area")
        ) from error


def _sha256(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def parse_finish_json(raw: bytes, *, bounded: bool = True) -> dict[str, Any]:
    if bounded and len(raw) > MAX_FINISH_REQUEST_BYTES:
        raise ProjectError(f"Result finishing JSON exceeds {MAX_FINISH_REQUEST_BYTES} bytes")

    def unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ProjectError("Duplicate Result finishing JSON field")
        return result

    def reject_constant(value: str) -> None:
        raise ProjectError(f"Nonfinite Result finishing JSON value: {value}")

    def finite_float(value: str) -> float:
        number = float(value)
        if not math.isfinite(number):
            reject_constant(value)
        return number

    try:
        value = json.loads(
            raw,
            object_pairs_hook=unique_fields,
            parse_constant=reject_constant,
            parse_float=finite_float,
        )
    except (UnicodeError, RecursionError, json.JSONDecodeError) as error:
        raise ProjectError("Invalid Result finishing JSON") from error
    if not isinstance(value, dict):
        raise ProjectError("Result finishing JSON must be an object")
    return value


def read_finish_request_bytes(path: Path) -> bytes:
    with path.open("rb") as stream:
        return stream.read(MAX_FINISH_REQUEST_BYTES + 1)


def _surface_import_snapshot(path: Path) -> tuple[bytes, tuple[int, ...]]:
    def signature(info: os.stat_result) -> tuple[int, ...]:
        return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns

    try:
        with _open_regular_file(path.parent, path.name) as (stream, parent):
            before = signature(os.fstat(stream.fileno()))
            raw = stream.read(MATERIAL_ENCODED_LIMIT + 1)
            if (
                signature(os.fstat(stream.fileno())) != before
                or signature(os.stat(path.name, dir_fd=parent, follow_symlinks=False)) != before
            ):
                raise ProjectError("Surface texture material changed while reading")
    except OSError as error:
        raise ProjectError(
            "Surface texture import requires a regular nonsymlink PNG file"
        ) from error
    if len(raw) > MATERIAL_ENCODED_LIMIT:
        raise ProjectError("Surface texture material exceeds 8 MiB")
    return raw, before


def read_surface_import(
    project: Path, selector: dict[str, Any]
) -> tuple[SurfaceMaterial, Path, tuple[int, ...]]:
    """Freeze bounded CLI source bytes under the executing operation's writer lock."""
    from .surface_material import decode_surface_material

    path = project / selector["path"]
    if ".." in path.parts or not path.name:
        raise ProjectError("Invalid Surface texture material import path")
    raw, signature = _surface_import_snapshot(path)
    if digest(raw) != selector["source_encoded_sha256"]:
        raise ProjectError(
            "Surface texture material source_encoded_sha256 differs from imported bytes"
        )
    return decode_surface_material(raw, display_name=path.name), path, signature


def recheck_surface_import(path: Path, signature: tuple[int, ...], expected_sha256: str) -> None:
    try:
        raw, current = _surface_import_snapshot(path)
    except ProjectError as error:
        raise ProjectError(
            f"Stale Surface texture material import is unavailable: {error}"
        ) from error
    if current != signature or digest(raw) != expected_sha256:
        raise ProjectError("Stale Surface texture material import changed during Apply")


def normalized_finish_material(
    selector: dict[str, Any], descriptor: dict[str, Any]
) -> dict[str, Any]:
    """Replayable request identity uses frozen provenance instead of an external locator."""
    source = selector["kind"]
    if not (
        source == "builtin"
        and descriptor["source_kind"] == "builtin"
        and selector["id"] == descriptor["builtin_id"]
        or source == "png-file"
        and descriptor["source_kind"] == "png"
        and selector["source_encoded_sha256"] == descriptor["source_encoded_sha256"]
        or source in ("provided", "saved")
        and selector["canonical_png_sha256"] == descriptor["canonical_png_sha256"]
    ):
        raise ProjectError("Surface texture material provenance differs from its request")
    return dict(descriptor)


def validate_finish_request(
    kind: str, value: Any, developed_id: str, size_wh: tuple[int, int], *, viewer: bool = False
) -> dict[str, Any]:
    if kind not in FINISH_EFFECTS or not isinstance(value, dict):
        raise ProjectError("Invalid Result finishing effect request")
    if set(value) == {"action"} and value["action"] == "disable":
        return {"action": "disable"}
    keys = {"action", "settings", "clear_area"}
    if kind == "surface_texture":
        keys.add("material")
    if set(value) != keys or value.get("action") != "apply":
        raise ProjectError(
            f"{finish_label(kind)} requires complete Apply settings and Clear area or Disable alone"
        )
    change = {
        "action": "apply",
        "settings": finish_settings(kind, value["settings"], size_wh),
        "clear_area": _finish_area(kind, value["clear_area"], developed_id, size_wh),
    }
    if kind == "surface_texture":
        selector = value["material"]
        if not isinstance(selector, dict):
            raise ProjectError("Invalid Surface texture material selection")
        source = selector.get("kind")
        if not (
            source == "builtin"
            and set(selector) == {"kind", "id"}
            and selector["id"] == "fine-paper-v1"
            or source in ("saved", "provided")
            and set(selector) == {"kind", "canonical_png_sha256"}
            and _sha256(selector["canonical_png_sha256"])
            or source == "png-file"
            and not viewer
            and set(selector) == {"kind", "path", "source_encoded_sha256"}
            and isinstance(selector["path"], str)
            and selector["path"]
            and "\x00" not in selector["path"]
            and _sha256(selector["source_encoded_sha256"])
        ):
            raise ProjectError(
                "Invalid Surface texture material selector or unsupported file locator"
            )
        change["material"] = dict(selector)
    return change


def _native_size(project: Path) -> tuple[int, int]:
    metadata = _read_json(project, "source.json")["metadata"]
    return metadata["width"], metadata["height"]


def _bound_json(path: Path, expected: str) -> dict[str, Any]:
    raw = read_finish_request_bytes(path)
    value = parse_finish_json(raw)
    if digest(raw) != expected or raw != _json_bytes(value):
        raise ProjectError(f"Invalid canonical Result finishing binding for {path.name}")
    return value


def read_surface_material_descriptor(
    project: Path, directory: Path, manifest: dict[str, Any]
) -> dict[str, Any]:
    """Bind declared material content before its size is used by the shared asset reader."""
    from .surface_material import validate_surface_material_descriptor

    directory = _asset(project, str(directory)) if not directory.is_absolute() else directory
    if directory.resolve() != directory or not directory.is_relative_to(project / "revisions"):
        raise ProjectError("Invalid Surface texture revision directory")
    validate_finish_bindings(directory, manifest)
    record = manifest.get("surface_texture")
    reference = manifest.get("assets", {}).get(MATERIAL_ROLE)
    checksum = manifest.get("files", {}).get(MATERIAL_DESCRIPTOR_ROLE)
    if (
        not isinstance(record, dict)
        or not isinstance(reference, dict)
        or not _sha256(checksum)
        or checksum != record.get("material_descriptor_sha256")
        or not _sha256(record.get("material_sha256"))
        or reference.get("sha256") != record["material_sha256"]
    ):
        raise ProjectError("Missing or invalid saved Surface texture material binding")
    descriptor = validate_surface_material_descriptor(
        _bound_json(
            revision_asset(project, directory, manifest, MATERIAL_DESCRIPTOR_ROLE), checksum
        )
    )
    if descriptor["canonical_png_sha256"] != record["material_sha256"]:
        raise ProjectError("Saved Surface texture material hashes differ")
    return descriptor


def _read_material(path: Path, descriptor: dict[str, Any]) -> SurfaceMaterial:
    from .surface_material import read_surface_material

    with path.open("rb") as stream:
        raw = stream.read(MATERIAL_CANONICAL_LIMIT + 1)
    return read_surface_material(raw, descriptor)


def _material_bytes(descriptor: dict[str, Any] | None) -> tuple[int, int]:
    if descriptor is None:
        return 0, 0
    from .surface_material import material_pyramid_bytes

    size = descriptor["width"], descriptor["height"]
    retained = 2 * size[0] * size[1] + 2 * MATERIAL_CANONICAL_LIMIT
    return retained, material_pyramid_bytes(size)


def _preflight_finish(
    native_size_wh: tuple[int, int],
    output_size_wh: tuple[int, int],
    descriptor: dict[str, Any] | None,
    *,
    projected: bool = False,
    rebuild_clear: bool = False,
    retained_bytes: int = 0,
) -> int:
    from .result_finish import finish_resource_bytes

    material_bytes, pyramid_bytes = _material_bytes(descriptor)
    extra = finish_resource_bytes(
        native_size_wh,
        output_size_wh,
        retained_material_bytes=material_bytes,
        pyramid_bytes=pyramid_bytes,
        rebuild_clear=rebuild_clear,
        projected=projected,
    )
    if extra + retained_bytes > _RENDER_BYTES_LIMIT:
        raise ProjectError("Result finishing estimate exceeds the 2 GiB render budget")
    return extra


def _has_authored_clear(project: Path, directory: Path, manifest: dict[str, Any]) -> bool:
    return any(
        _bound_json(
            revision_asset(project, directory, manifest, f"{_prefix(kind)}/area.json"),
            manifest[kind]["area_sha256"],
        )["regions"]
        for kind in FINISH_EFFECTS
        if kind in manifest
    )


def preflight_result_finish(
    project: Path,
    directory: Path,
    manifest: dict[str, Any],
    native_size_wh: tuple[int, int],
    output_size_wh: tuple[int, int],
    *,
    projected: bool = False,
    retained_bytes: int = 0,
) -> int:
    if not any(kind in manifest for kind in FINISH_EFFECTS):
        return 0
    descriptor = (
        read_surface_material_descriptor(project, directory, manifest)
        if "surface_texture" in manifest
        else None
    )
    return _preflight_finish(
        native_size_wh,
        output_size_wh,
        descriptor,
        projected=projected,
        rebuild_clear=projected and _has_authored_clear(project, directory, manifest),
        retained_bytes=retained_bytes,
    )


def preflight_finish_action(
    project: Path,
    directory: Path,
    manifest: dict[str, Any],
    size_wh: tuple[int, int],
    material: SurfaceMaterial | None,
    *,
    rebuild_clear: bool,
    authored_clear: bool = False,
    retained_bytes: int = 0,
) -> int:
    descriptor = (
        read_surface_material_descriptor(project, directory, manifest)
        if "surface_texture" in manifest
        else None
    )
    rebuild = authored_clear or (
        rebuild_clear and _has_authored_clear(project, directory, manifest)
    )
    extra = _preflight_finish(
        size_wh, size_wh, descriptor, rebuild_clear=rebuild, retained_bytes=retained_bytes
    )
    if material is not None:
        # A before/after comparison may retain both old and replacement operands.
        material_bytes, _ = _material_bytes(descriptor)
        extra = max(
            extra,
            _preflight_finish(
                size_wh,
                size_wh,
                material.descriptor,
                rebuild_clear=rebuild,
                retained_bytes=retained_bytes + material_bytes,
            ),
        )
    return extra


def validate_finish_bindings(
    directory: Path, manifest: dict[str, Any], *, staged: bool = False
) -> None:
    """The text inventory must be closed even when immutable objects are already cached."""
    for kind in FINISH_EFFECTS:
        prefix = _prefix(kind)
        roles = _members(kind) if kind in manifest else {}
        text = {role for role in roles if role.endswith(".json")}
        rasters = {role for role in roles if role.endswith(".png")}
        declared = {}
        for field in ("files", "assets"):
            roles_in_namespace = set()
            for role in manifest.get(field, {}):
                if logical_revision_path(role).parts[:1] == (prefix,):
                    roles_in_namespace.add(role)
            declared[field] = roles_in_namespace
        if staged:
            valid_roles = declared["assets"] <= rasters and not declared["files"]
            local_roles = text | (rasters - declared["assets"])
        else:
            valid_roles = declared["assets"] == rasters and declared["files"] == text
            local_roles = text
        if not valid_roles:
            raise ProjectError(f"Missing, unknown or unbound {finish_label(kind)} roles")
        namespace = directory / prefix
        if namespace.exists() or namespace.is_symlink():
            if not local_roles or namespace.is_symlink() or not namespace.is_dir():
                raise ProjectError(f"Invalid {finish_label(kind)} namespace")
            actual = set()
            for member in namespace.iterdir():
                if member.is_symlink() or not member.is_file():
                    raise ProjectError(f"Invalid {finish_label(kind)} member")
                actual.add(f"{prefix}/{member.name}")
            if actual != local_roles:
                raise ProjectError(f"Invalid {finish_label(kind)} file inventory")
        elif local_roles:
            raise ProjectError(f"Missing {finish_label(kind)} namespace")


@dataclass(frozen=True)
class _FinishBinding:
    settings: dict[str, Any]
    area: dict[str, Any]
    clear: Path
    clear_sha256: str


def _read_protection(
    path: Path, size_wh: tuple[int, int], *, expected_sha256: str | None = None
) -> np.ndarray:
    with open_mask_pixels(path, expected_sha256=expected_sha256) as image:
        if image.size != size_wh or image.mode != "L":
            raise ProjectError("Invalid Result finishing native protection dimensions or precision")
        protection = np.array(image)
    for top in range(0, size_wh[1], 64):
        rows = protection[top : top + 64]
        if np.any((rows != 0) & (rows != 255)):
            raise ProjectError("Invalid categorical Result finishing protection")
    return protection != 0


def _read_clear(path: Path, size_wh: tuple[int, int], expected_sha256: str) -> np.ndarray:
    with open_mask_pixels(path, expected_sha256=expected_sha256) as image:
        if image.size != size_wh or image.mode not in {"I;16", "I;16B", "I;16L"}:
            raise ProjectError(
                "Saved Result finishing Clear map differs from native geometry or precision"
            )
        return np.array(image, dtype=np.uint16)


def _read_binding(
    kind: str,
    record: dict[str, Any],
    developed_id: str,
    size_wh: tuple[int, int],
    paths: dict[str, Path],
    hashes: dict[str, str],
) -> _FinishBinding:
    roles = _members(kind)
    if (
        not isinstance(record, dict)
        or set(record)
        != {
            "schema_version",
            "algorithm",
            "developed_id",
            "width",
            "height",
            "settings",
            "protection_sha256",
            *roles.values(),
        }
        or type(record["schema_version"]) is not int
        or record["schema_version"] != 1
        or record["algorithm"] != finish_algorithm(kind)
        or record["developed_id"] != developed_id
        or type(record["width"]) is not int
        or type(record["height"]) is not int
        or (record["width"], record["height"]) != size_wh
        or not _sha256(record["protection_sha256"])
        or record["protection_sha256"] != hashes.get(PROTECTION_ROLE)
        or any(
            not _sha256(record[field]) or record[field] != hashes.get(role)
            for role, field in roles.items()
        )
    ):
        raise ProjectError(f"Invalid saved {finish_label(kind)} record or operand binding")
    prefix = _prefix(kind)
    settings = finish_settings(kind, record["settings"], size_wh)
    stored_settings = _bound_json(paths[f"{prefix}/settings.json"], record["settings_sha256"])
    if _json_bytes(settings) != _json_bytes(stored_settings) or _json_bytes(
        settings
    ) != _json_bytes(record["settings"]):
        raise ProjectError(f"Invalid canonical saved {finish_label(kind)} settings")
    area = _finish_area(
        kind,
        _bound_json(paths[f"{prefix}/area.json"], record["area_sha256"]),
        developed_id,
        size_wh,
    )
    return _FinishBinding(settings, area, paths[f"{prefix}/clear16.png"], record["clear_sha256"])


@lru_cache(maxsize=128)
def _validate_clear_and_material(
    clear_path: Path,
    clear_signature: tuple[int, ...],
    clear_sha256: str,
    lock_path: Path,
    lock_signature: tuple[int, ...],
    lock_sha256: str,
    area_bytes: bytes,
    developed_id: str,
    size_wh: tuple[int, int],
    material_path: Path | None,
    material_signature: tuple[int, ...] | None,
    descriptor_bytes: bytes | None,
) -> None:
    area = parse_finish_json(area_bytes)
    protection = _read_protection(lock_path, size_wh, expected_sha256=lock_sha256)
    clear = _read_clear(clear_path, size_wh, clear_sha256)
    if not np.array_equal(clear, make_mist_clear(area, developed_id, protection)):
        raise ProjectError(
            "Saved Result finishing Clear map differs from authored area and protection"
        )
    if material_path is not None:
        assert descriptor_bytes is not None
        _read_material(material_path, parse_finish_json(descriptor_bytes))


def _retained_finish_action(
    project: Path,
    directory: Path,
    manifest: dict[str, Any],
    records: dict[str, Any],
    size: tuple[int, int],
    descriptor: dict[str, Any] | None,
) -> tuple[str | None, dict[str, Any] | None]:
    reuse = manifest.get("effects_reuse")
    if not isinstance(reuse, dict) or not isinstance(reuse.get("request"), dict):
        raise ProjectError("Missing Result finishing execution and request bindings")
    receipt = reuse.get("result_finish")
    if not isinstance(receipt, dict) or _json_bytes(receipt) != _json_bytes(records):
        raise ProjectError("Saved Result finishing records differ from the execution receipt")
    execution = reuse.get("execution")
    if execution is not None and (
        not isinstance(execution, dict)
        or execution.get("result_finish")
        != {
            "version": FINISH_VERSION,
            "algorithms": {name: finish_algorithm(name) for name in records},
        }
    ):
        raise ProjectError("Saved Result finishing algorithms differ from the execution identity")
    requested = [name for name in FINISH_EFFECTS if name in reuse["request"]]
    if not requested:
        return None, None
    if len(requested) != 1 or requested[0] not in records:
        raise ProjectError("Result finishing action must bind one saved record")
    name = requested[0]
    path = revision_asset(project, directory, manifest, "request.json")
    raw = read_finish_request_bytes(path)
    request = parse_finish_json(raw)
    if (
        digest(raw) != manifest["files"]["request.json"]
        or set(request)
        != {
            "schema_version",
            "kind",
            "developed_id",
            "base_revision",
            "inputs_digest",
            "scope_xyxy",
            "candidate_comparison",
            name,
        }
        or type(request["schema_version"]) is not int
        or request["schema_version"] != 2
        or type(request["candidate_comparison"]) is not bool
        or request["kind"] != "effects"
        or request["base_revision"] != manifest["parent"]
        or request["developed_id"] != manifest["developed_id"]
        or request["inputs_digest"] != manifest["inputs_digest"]
        or coordinates(request["scope_xyxy"], *size, box=True) != [0, 0, *size]
    ):
        raise ProjectError("Saved Result finishing request identity differs from its revision")
    change = validate_finish_request(name, request[name], manifest["developed_id"], size)
    normalized = dict(change)
    if change["action"] == "apply":
        current = records[name]
        if (
            _json_bytes(change["settings"]) != _json_bytes(current["settings"])
            or digest(_json_bytes(change["clear_area"])) != current["area_sha256"]
        ):
            raise ProjectError(
                "Saved Result finishing settings/area differ from the retained Apply"
            )
        if name == "surface_texture":
            assert descriptor is not None
            normalized["material"] = normalized_finish_material(change["material"], descriptor)
    if _json_bytes(normalized) != _json_bytes(reuse["request"][name]):
        raise ProjectError("Saved Result finishing request differs from its normalized binding")
    return name, change


def _finish_donor(project: Path, manifest: dict[str, Any], *, required: bool) -> dict[str, Any]:
    parent = manifest.get("parent")
    if (
        not isinstance(parent, str)
        or re.fullmatch(r"rev-[0-9]{3,}", parent) is None
        or parent == manifest["revision"]
    ):
        if not required:
            return {}
        raise ProjectError("Saved Result finishing requires a bound parent revision")
    try:
        raw = _asset(project, f"revisions/{parent}/manifest.json").read_bytes()
    except FileNotFoundError:
        if not required:
            return {}
        raise
    donor = json.loads(raw)
    if (
        not required
        and isinstance(donor, dict)
        and not any(kind in donor for kind in FINISH_EFFECTS)
    ):
        return {}
    if (
        not isinstance(donor, dict)
        or digest(raw) != manifest.get("parent_manifest_sha256")
        or donor.get("revision") != parent
        or donor.get("developed_id") != manifest["developed_id"]
        or donor.get("complete") is not True
    ):
        raise ProjectError("Saved Result finishing parent manifest differs from its binding")
    return donor


def _validate_finish_inheritance(
    project: Path,
    directory: Path,
    manifest: dict[str, Any],
    size: tuple[int, int],
    descriptor: dict[str, Any] | None,
) -> None:
    donor = _finish_donor(project, manifest, required=True)
    records = {name: manifest[name] for name in FINISH_EFFECTS if name in manifest}
    name, change = (
        _retained_finish_action(project, directory, manifest, records, size, descriptor)
        if manifest["kind"] == "effects"
        else (None, None)
    )
    for kind in FINISH_EFFECTS:
        prior = donor.get(kind)
        current = records.get(kind)
        if kind == name and change is not None and change["action"] == "apply":
            assert current is not None
            if (
                kind == "surface_texture"
                and change["material"]["kind"] == "saved"
                and (
                    prior is None
                    or any(prior.get(key) != current[key] for key in _MATERIAL_BINDINGS.values())
                )
            ):
                raise ProjectError("Saved Surface texture Apply substituted its parent material")
            continue
        if current is None and prior is None:
            continue
        if not isinstance(prior, dict) or current is None:
            raise ProjectError(
                f"Saved {finish_label(kind)} was not carried forward from its parent"
            )
        expected = dict(prior)
        if kind == name:
            expected["settings"] = dict(prior["settings"], enabled=False)
            expected["settings_sha256"] = digest(_json_bytes(expected["settings"]))
        if prior.get("protection_sha256") != current["protection_sha256"]:
            expected.update(
                protection_sha256=current["protection_sha256"], clear_sha256=current["clear_sha256"]
            )
        if _json_bytes(current) != _json_bytes(expected):
            raise ProjectError(f"Saved {finish_label(kind)} changed inherited settings or operands")


def _read_saved_bindings(
    project: Path, directory: Path, manifest: dict[str, Any]
) -> tuple[dict[str, _FinishBinding], Path | None, dict[str, Any] | None, Path | None]:
    directory = _asset(project, str(directory)) if not directory.is_absolute() else directory
    if directory.resolve() != directory or not directory.is_relative_to(project / "revisions"):
        raise ProjectError("Invalid Result finishing revision directory")
    validate_finish_bindings(directory, manifest)
    kinds = [kind for kind in FINISH_EFFECTS if kind in manifest]
    if not kinds:
        donor = _finish_donor(project, manifest, required=False)
        for kind in FINISH_EFFECTS:
            if kind in donor:
                raise ProjectError(
                    f"Saved {finish_label(kind)} was not carried forward from its parent"
                )
        if manifest.get("kind") == "prepare":
            return {}, None, None, None
    recipe_path = revision_asset(project, directory, manifest, "recipe.toml")
    recipe_raw = recipe_path.read_bytes()
    if digest(recipe_raw) != manifest["files"].get("recipe.toml"):
        raise ProjectError("Saved Result finishing recipe binding changed")
    recipe = tomllib.loads(recipe_raw.decode())
    if not kinds:
        if any(kind in recipe for kind in FINISH_EFFECTS):
            raise ProjectError("Unbound effective Result finishing recipe settings")
        return {}, None, None, None
    if manifest.get("kind") not in {"prepare", "matte", "repair", "effects"}:
        raise ProjectError("Invalid Result finishing revision kind")
    raw_manifest = (directory / "manifest.json").read_bytes()
    if _json_bytes(parse_finish_json(raw_manifest, bounded=False)) != _json_bytes(manifest):
        raise ProjectError("Result finishing manifest changed during validation")
    size = _native_size(project)
    descriptor = (
        read_surface_material_descriptor(project, directory, manifest)
        if "surface_texture" in manifest
        else None
    )
    _validate_finish_inheritance(project, directory, manifest, size, descriptor)
    _preflight_finish(
        size, size, descriptor, rebuild_clear=_has_authored_clear(project, directory, manifest)
    )
    material = (
        revision_asset(project, directory, manifest, MATERIAL_ROLE)
        if descriptor is not None
        else None
    )
    hashes = revision_hashes(manifest)
    lock = revision_asset(project, directory, manifest, PROTECTION_ROLE)
    bindings = {}
    for kind in FINISH_EFFECTS:
        if kind not in manifest:
            if kind in recipe and manifest["kind"] != "prepare":
                raise ProjectError(f"Unbound effective {finish_label(kind)} recipe settings")
            if kind in recipe:
                finish_settings(kind, recipe[kind], size)
            continue
        paths = {
            role: revision_asset(project, directory, manifest, role)
            for role in _members(kind)
            if role not in _MATERIAL_BINDINGS
        }
        binding = _read_binding(kind, manifest[kind], manifest["developed_id"], size, paths, hashes)
        if manifest["kind"] != "prepare" and _json_bytes(
            finish_settings(kind, recipe.get(kind), size)
        ) != _json_bytes(binding.settings):
            raise ProjectError(f"{finish_label(kind)} effective recipe and saved settings differ")
        if manifest["kind"] == "prepare" and kind in recipe:
            finish_settings(kind, recipe[kind], size)
        own_material = material if kind == "surface_texture" else None
        _validate_clear_and_material(
            binding.clear,
            _file_signature(binding.clear),
            binding.clear_sha256,
            lock,
            _file_signature(lock),
            hashes[PROTECTION_ROLE],
            _json_bytes(binding.area),
            manifest["developed_id"],
            size,
            own_material,
            _file_signature(own_material) if own_material is not None else None,
            _json_bytes(descriptor)
            if descriptor is not None and own_material is not None
            else None,
        )
        bindings[kind] = binding
    return bindings, lock, descriptor, material


def validate_result_finish_revision(
    project: Path, directory: Path, manifest: dict[str, Any]
) -> None:
    try:
        _read_saved_bindings(project, directory, manifest)
    except ProjectError:
        raise
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
        raise ProjectError(f"Invalid saved Result finishing revision: {error}") from error


def _operands(
    bindings: dict[str, _FinishBinding],
    developed_id: str,
    size: tuple[int, int],
    protection: np.ndarray,
    descriptor: dict[str, Any] | None,
    material: Path | None,
) -> ResultFinish:
    from .result_finish import FinishEffectOperands, SurfaceOperands

    surface, grain = None, None
    if "surface_texture" in bindings:
        assert material is not None and descriptor is not None
        saved = bindings["surface_texture"]
        surface = SurfaceOperands(
            saved.settings,
            _read_clear(saved.clear, size, saved.clear_sha256),
            saved.area,
            developed_id,
            _read_material(material, descriptor),
        )
    if "film_grain" in bindings:
        saved = bindings["film_grain"]
        grain = FinishEffectOperands(
            saved.settings,
            _read_clear(saved.clear, size, saved.clear_sha256),
            saved.area,
            developed_id,
        )
    return surface, grain, protection


def read_result_finish(project: Path, directory: Path, manifest: dict[str, Any]) -> ResultFinish:
    """Load exact saved operands, including OFF settings and hard protection."""
    try:
        bindings, lock, descriptor, material = _read_saved_bindings(project, directory, manifest)
        if not bindings:
            return None, None, None
        assert lock is not None
        size = _native_size(project)
        protection = _read_protection(
            lock, size, expected_sha256=revision_hashes(manifest)[PROTECTION_ROLE]
        )
        return _operands(bindings, manifest["developed_id"], size, protection, descriptor, material)
    except ProjectError:
        raise
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
        raise ProjectError(f"Invalid saved Result finishing operands: {error}") from error


def resolve_finish_material(
    project: Path,
    directory: Path,
    manifest: dict[str, Any],
    selector: dict[str, Any],
    *,
    material_input: SurfaceMaterial | None = None,
) -> SurfaceMaterial:
    """Resolve the three path-free sources from an already validated selector."""
    from .surface_material import SurfaceMaterial, builtin_surface_material

    source = selector["kind"]
    if source == "provided":
        if (
            not isinstance(material_input, SurfaceMaterial)
            or material_input.descriptor["canonical_png_sha256"] != selector["canonical_png_sha256"]
        ):
            raise ProjectError(
                "Surface texture provided material requires a matching trusted input"
            )
        return material_input
    if material_input is not None:
        raise ProjectError("Frozen Surface texture material requires the provided selector")
    if source == "builtin":
        return builtin_surface_material(selector["id"])
    if source == "saved":
        descriptor = read_surface_material_descriptor(project, directory, manifest)
        if descriptor["canonical_png_sha256"] != selector["canonical_png_sha256"]:
            raise ProjectError(
                "Saved Surface texture material is unavailable for the selected revision"
            )
        return _read_material(
            revision_asset(project, directory, manifest, MATERIAL_ROLE), descriptor
        )
    raise ProjectError("Unsupported Surface texture material source")


def finish_request_operands(
    project: Path,
    directory: Path,
    manifest: dict[str, Any],
    kind: str,
    change: dict[str, Any],
    *,
    material_input: SurfaceMaterial | None = None,
) -> ResultFinish:
    """Preview one validated draft alongside the other effect's saved state."""
    from .result_finish import FinishEffectOperands, SurfaceOperands

    size = _native_size(project)
    developed_id = manifest["developed_id"]
    change = validate_finish_request(kind, change, developed_id, size, viewer=True)
    material = None
    if change["action"] == "apply":
        if kind == "surface_texture":
            material = resolve_finish_material(
                project, directory, manifest, change["material"], material_input=material_input
            )
        elif material_input is not None:
            raise ProjectError("Film grain cannot carry frozen Surface texture material")
        preflight_finish_action(
            project,
            directory,
            manifest,
            size,
            material,
            rebuild_clear=False,
            authored_clear=bool(change["clear_area"]["regions"]),
        )
    elif material_input is not None:
        raise ProjectError("Disable cannot carry frozen Surface texture material")
    surface, grain, protection = read_result_finish(project, directory, manifest)
    if change["action"] == "disable":
        if kind == "surface_texture" and surface is not None:
            surface = replace(surface, settings=dict(surface.settings, enabled=False))
        if kind == "film_grain" and grain is not None:
            grain = replace(grain, settings=dict(grain.settings, enabled=False))
        return surface, grain, protection
    if protection is None:
        protection = _read_protection(
            revision_asset(project, directory, manifest, PROTECTION_ROLE),
            size,
            expected_sha256=revision_hashes(manifest)[PROTECTION_ROLE],
        )
    area, settings = change["clear_area"], change["settings"]
    clear = make_mist_clear(area, developed_id, protection)
    if material is not None:
        surface = SurfaceOperands(settings, clear, area, developed_id, material)
    else:
        grain = FinishEffectOperands(settings, clear, area, developed_id)
    return surface, grain, protection


def _write_clear(stage: Path, assets: dict[str, Any], role: str, clear: np.ndarray) -> str:
    Image.fromarray(clear).save(stage / role)
    assets.pop(role, None)
    return _checksum(stage / role)


def stage_result_finish(
    project: Path,
    parent_manifest: dict[str, Any] | None,
    stage: Path,
    assets: dict[str, Any],
    developed_id: str,
    native_size_wh: tuple[int, int],
    *,
    effect_kind: str | None,
    request: dict[str, Any] | None,
    material_input: SurfaceMaterial | None = None,
) -> dict[str, Any]:
    if (effect_kind is None) != (request is None) or (
        effect_kind is not None and effect_kind not in FINISH_EFFECTS
    ):
        raise ProjectError("A Result finishing request must identify exactly one effect")
    donor = parent_manifest or {}
    applying = request is not None and request["action"] == "apply"
    kinds = [kind for kind in FINISH_EFFECTS if kind in donor or (kind == effect_kind and applying)]
    if (material_input is not None) != (effect_kind == "surface_texture" and applying):
        raise ProjectError("Surface texture Apply requires only its own frozen canonical material")
    if not kinds:
        return {}
    parent = donor.get("revision")
    if (
        not isinstance(parent, str)
        or re.fullmatch(r"rev-[0-9]{3,}", parent) is None
        or donor.get("developed_id") != developed_id
    ):
        raise ProjectError("Result finishing requires a bound donor revision")
    old_path = _asset(project, f"revisions/{parent}")
    if _read_json(project, f"revisions/{parent}/manifest.json") != donor:
        raise ProjectError("Result finishing donor revision identity changed")
    lock = stage_asset(project, stage, assets, PROTECTION_ROLE)
    lock_hash = _checksum(lock)
    protection = None
    records = {}
    for kind in kinds:
        prior = donor.get(kind)
        prefix = _prefix(kind)
        clear_role = f"{prefix}/clear16.png"
        area_role = f"{prefix}/area.json"
        settings_role = f"{prefix}/settings.json"
        if kind == effect_kind and applying:
            assert request is not None
            settings = request["settings"]
            area = request["clear_area"]
            (stage / prefix).mkdir()
            if protection is None:
                protection = _read_protection(lock, native_size_wh)
            clear_hash = _write_clear(
                stage, assets, clear_role, make_mist_clear(area, developed_id, protection)
            )
            raw_settings, raw_area = _json_bytes(settings), _json_bytes(area)
            (stage / settings_role).write_bytes(raw_settings)
            (stage / area_role).write_bytes(raw_area)
            record = {
                "schema_version": 1,
                "algorithm": finish_algorithm(kind),
                "developed_id": developed_id,
                "width": native_size_wh[0],
                "height": native_size_wh[1],
                "settings": settings,
                "settings_sha256": digest(raw_settings),
                "area_sha256": digest(raw_area),
                "clear_sha256": clear_hash,
                "protection_sha256": lock_hash,
            }
            if kind == "surface_texture":
                assert material_input is not None
                descriptor = _json_bytes(material_input.descriptor)
                (stage / MATERIAL_DESCRIPTOR_ROLE).write_bytes(descriptor)
                (stage / MATERIAL_ROLE).write_bytes(material_input.canonical_png)
                stage_asset(
                    project,
                    stage,
                    assets,
                    MATERIAL_ROLE,
                    material_descriptor=material_input.descriptor,
                )
                record.update(
                    material_sha256=material_input.descriptor["canonical_png_sha256"],
                    material_descriptor_sha256=digest(descriptor),
                )
        else:
            assert prior is not None
            record = dict(prior)
            inherit_revision_files(project, parent, stage, assets, list(_members(kind)))
            if prior["protection_sha256"] != lock_hash:
                area = _finish_area(
                    kind,
                    _bound_json(
                        revision_asset(project, old_path, donor, area_role), prior["area_sha256"]
                    ),
                    developed_id,
                    native_size_wh,
                )
                if protection is None:
                    protection = _read_protection(lock, native_size_wh)
                record["clear_sha256"] = _write_clear(
                    stage, assets, clear_role, make_mist_clear(area, developed_id, protection)
                )
                record["protection_sha256"] = lock_hash
            if kind == effect_kind:
                settings = dict(prior["settings"], enabled=False)
                raw = _json_bytes(settings)
                (stage / settings_role).write_bytes(raw)
                record.update(settings=settings, settings_sha256=digest(raw))
        records[kind] = record
    return records


def read_staged_result_finish(
    project: Path,
    stage: Path,
    assets: dict[str, AssetReference],
    developed_id: str,
    records: dict[str, Any],
) -> ResultFinish:
    """Load unsealed operands with an explicit material-descriptor context."""
    validate_finish_bindings(stage, {"assets": assets, **records}, staged=True)
    if not records:
        return None, None, None
    from .surface_material import validate_surface_material_descriptor

    size = _native_size(project)
    lock = stage_asset(project, stage, assets, PROTECTION_ROLE)
    hashes = {PROTECTION_ROLE: _checksum(lock)}
    if "surface_texture" in records:
        record = records["surface_texture"]
        descriptor_path = stage_asset(project, stage, assets, MATERIAL_DESCRIPTOR_ROLE)
        descriptor = validate_surface_material_descriptor(
            _bound_json(descriptor_path, record["material_descriptor_sha256"])
        )
        material = stage_asset(
            project, stage, assets, MATERIAL_ROLE, material_descriptor=descriptor
        )
    else:
        descriptor = None
        material = None
    bindings = {}
    for kind, record in records.items():
        paths = {
            role: material if role == MATERIAL_ROLE else stage_asset(project, stage, assets, role)
            for role in _members(kind)
        }
        if any(path is None for path in paths.values()):
            raise ProjectError("Missing staged Surface texture material")
        bound_paths = {role: path for role, path in paths.items() if path is not None}
        hashes.update({role: _checksum(path) for role, path in bound_paths.items()})
        bindings[kind] = _read_binding(kind, record, developed_id, size, bound_paths, hashes)
    _preflight_finish(
        size,
        size,
        descriptor,
        rebuild_clear=any(binding.area["regions"] for binding in bindings.values()),
    )
    protection = _read_protection(lock, size, expected_sha256=hashes[PROTECTION_ROLE])
    surface, grain, _ = _operands(bindings, developed_id, size, protection, descriptor, material)
    for operands in (surface, grain):
        if operands is not None and not np.array_equal(
            operands.clear16, make_mist_clear(operands.area, developed_id, protection)
        ):
            raise ProjectError(
                "Staged Result finishing Clear map differs from its authored area and protection"
            )
    return surface, grain, protection
