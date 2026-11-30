"""Photo ownership and named, independently editable Library members."""

from __future__ import annotations

import ctypes
import errno
import json
import os
import re
import shutil
import stat
import sys
import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .project import (
    ProjectError,
    _atomic_bytes,
    _atomic_json,
    _directory,
    _exclusive_rename,
    _file_lock,
    _filename_component,
    _json_bytes,
    _open_regular_file,
    _private_temporary_directory,
    _read_json,
    _regular_file_details,
    _root,
    _sync_directory,
    _validate_imported_source,
    _validation_scope,
    capture_sha256,
    check_space,
    digest,
    project_lock,
    read_project,
    read_revision,
)

if TYPE_CHECKING:
    from .library import StorageConfig

REGISTRY = "photo.json"
PUBLICATION = ".member-publication.json"
KINDS = ("bases", "projects")


def member_name(value: object) -> str:
    name = _filename_component(value)
    if (
        name.strip() != name
        or name.startswith(".")
        or name.casefold() in {"original", "bases", "projects", "photo.json"}
    ):
        raise ProjectError("Choose a visible, nonreserved member name without surrounding spaces")
    return name


def member_key(value: object) -> tuple[str, str]:
    if not isinstance(value, dict) or set(value) != {"kind", "name"} or value["kind"] not in KINDS:
        raise ProjectError("Invalid named photo member")
    return value["kind"], member_name(value["name"])


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def check_available(parent: Path, name: str) -> None:
    """Check the actual parent's limits and portable spelling before exclusive publication."""
    member_name(name)
    with _directory(parent) as directory:
        if len(os.fsencode(name)) > os.fpathconf(directory, "PC_NAME_MAX"):
            raise ProjectError("Member name exceeds its filesystem component limit")
        if any(_fold(existing) == _fold(name) for existing in os.listdir(directory)):
            raise ProjectError(
                f"Member destination exists or collides with an existing name: {name}"
            )


def _sha(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) is not None


def photo_registry(photo: Path) -> dict[str, Any]:
    return _registry_snapshot(photo)[0]


def _registry_snapshot(photo: Path) -> tuple[dict[str, Any], bytes]:
    try:
        with _open_regular_file(_root(photo), REGISTRY) as (stream, _):
            raw = stream.read()
        record = json.loads(raw)
        if not isinstance(record, dict):
            raise TypeError("expected object")
    except (OSError, ValueError, TypeError) as error:
        raise ProjectError(f"Invalid or incomplete {REGISTRY}: {error}") from error
    _check_registry(record, photo.name)
    return record, raw


def _check_registry(record: dict[str, Any], folder: str) -> None:
    if (
        type(record.get("schema_version")) is not int
        or record["schema_version"] != 1
        or record.get("kind") != "library-photo"
        or record.get("folder_basename") != folder
        or not _sha(record.get("capture_sha256"))
        or record.get("photo_id") != "P" + record["capture_sha256"][:12]
        or not folder.startswith(record["photo_id"] + "_")
        or not isinstance(record.get("members"), list)
        or not record["members"]
    ):
        raise ProjectError("Invalid Library photo registry or capture identity")
    _filename_component(record.get("original_filename"))
    sidecars = record.get("sidecars")
    if not isinstance(sidecars, list):
        raise ProjectError("Invalid Library sidecar list")
    owned = {_fold(record["original_filename"])}
    for side in sidecars:
        if (
            not isinstance(side, dict)
            or set(side) != {"filename", "sha256"}
            or not _sha(side["sha256"])
        ):
            raise ProjectError("Invalid Library sidecar identity")
        filename = _fold(_filename_component(side["filename"]))
        if filename in owned:
            raise ProjectError("Colliding original or sidecar names")
        owned.add(filename)
    keys: set[tuple[str, str]] = set()
    spellings: set[tuple[str, str]] = set()
    for entry in record["members"]:
        if not isinstance(entry, dict) or set(entry) != {"kind", "name", "source_record_sha256"}:
            raise ProjectError("Invalid registered Library member")
        kind, name = member_key({"kind": entry["kind"], "name": entry["name"]})
        if (kind, _fold(name)) in spellings or not _sha(entry["source_record_sha256"]):
            raise ProjectError("Ambiguous Library member or invalid source record digest")
        keys.add((kind, name))
        spellings.add((kind, _fold(name)))
    if any(member_key(record.get(key)) not in keys for key in ("primary", "featured")):
        raise ProjectError("Photo primary or featured member is unregistered")


def named_source(
    source: dict[str, Any], identity: dict[str, Any], kind: str, name: str
) -> dict[str, Any]:
    member = {"kind": kind, "name": name}
    member_key(member)
    record = dict(
        source,
        schema_version=4,
        member=member,
        original_filename=identity["original_filename"],
        original_path="../../original/" + identity["original_filename"],
        library={k: identity[k] for k in ("photo_id", "folder_basename", "sidecars")},
    )
    _validate_imported_source(record)
    if capture_sha256(record) != identity["capture_sha256"]:
        raise ProjectError("Member source does not belong to this capture")
    return record


def bind_staged_source(
    stage: Path, identity: dict[str, Any], kind: str, name: str
) -> dict[str, Any]:
    """Retain the exact former source record for historical requests and approvals."""
    old = (stage / "source.json").read_bytes()
    record = named_source(_read_json(stage, "source.json"), identity, kind, name)
    if old != _json_bytes(record):
        provenance = stage / "provenance/source-records"
        with _directory(provenance, create=True):
            pass
        prior = provenance / (digest(old) + ".json")
        if os.path.lexists(prior):
            if prior.is_symlink() or prior.read_bytes() != old:
                raise ProjectError("Historical source record collision")
        else:
            _atomic_bytes(prior, old, replace_existing=False)
        _atomic_json(stage / "source.json", record)
    return record


def member_entry(project: Path, source: dict[str, Any]) -> dict[str, str]:
    return {
        **source["member"],
        "source_record_sha256": _regular_file_details(project, "source.json")["sha256"],
    }


def initial_registry(source: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    record = {
        **source["library"],
        "original_filename": source["original_filename"],
        "capture_sha256": capture_sha256(source),
        "schema_version": 1,
        "kind": "library-photo",
        "primary": source["member"],
        "featured": source["member"],
        "members": [entry],
    }
    _check_registry(record, source["library"]["folder_basename"])
    return record


def member_location(project: Path, config: StorageConfig | None) -> tuple[Path, str, str] | None:
    project = _root(project)
    source = _read_json(project, "source.json")
    _validate_imported_source(source)
    if source.get("schema_version") != 4:
        if (
            config
            and project.is_relative_to(config.destination / "Photos")
            and ("library" not in source or project.parent.name in KINDS)
        ):
            raise ProjectError("Missing named or managed source binding at collection path")
        return None
    if config is None:
        raise ProjectError("Imported project writes require matching explicit --config FILE")
    from .collection_context import check_capture_destination

    check_capture_destination(config, capture_sha256(source))
    kind, name = member_key(source["member"])
    photo = config.destination / "Photos" / source["library"]["folder_basename"]
    if project != photo / kind / name:
        raise ProjectError("Project does not match the configured library and registered member")
    registry = photo_registry(photo)
    if (
        member_entry(project, source) not in registry["members"]
        or capture_sha256(source) != registry["capture_sha256"]
        or registry["original_filename"] != source["original_filename"]
        or any(registry.get(k) != source["library"][k] for k in ("photo_id", "sidecars"))
    ):
        raise ProjectError("Named member identity differs from its Library photo registry")
    return photo, kind, name


def primary_member(photo: Path) -> Path:
    if os.path.lexists(photo / REGISTRY):
        kind, name = member_key(photo_registry(photo)["primary"])
        return photo / kind / name
    return photo / "project"


def _clone_regular(source: Path, dest: Path) -> None:
    """Open without following links; create a distinct inode, even on clone-capable volumes."""
    from .adoption import _copy_file

    with (
        _open_regular_file(source.parent, source.name) as (incoming, _),
        _directory(dest.parent) as parent,
    ):
        if sys.platform == "darwin":
            libc = ctypes.CDLL(None, use_errno=True)
            if libc.fclonefileat(incoming.fileno(), parent, os.fsencode(dest.name), 0) == 0:
                return
            error = ctypes.get_errno()
            if error not in {errno.ENOTSUP, errno.EXDEV, errno.ENOSYS}:
                raise OSError(error, os.strerror(error), str(dest))
    _copy_file(source, dest)
    shutil.copystat(source, dest, follow_symlinks=False)


def copy_native(source: Path, destination: Path, *, branch: bool = False) -> None:
    """Snapshot native files through verified directories. Keep hard links only within the copy."""
    from .adoption import _tree, _tree_signature

    source = _root(source)
    with _directory(destination):
        pass
    if destination.is_relative_to(source) or source.is_relative_to(destination):
        raise ProjectError("A staged native copy must be separate from its source")
    included = {
        "assets",
        "revisions",
        "working-source",
        "state.json",
        "source.json",
        "recipe.toml",
        "guides.json",
        "history",
        "placement.json",
        "member-placement.json",
    }
    entries = _tree(source)
    checked = set()
    required = 0
    for relative, info in entries.items():
        if stat.S_ISREG(info.st_mode) and (not branch or relative.split("/", 1)[0] in included):
            identity = (info.st_dev, info.st_ino)
            if identity not in checked:
                required += info.st_size
                checked.add(identity)
    check_space(destination, required + 1024**2)
    links: dict[tuple[int, int], Path] = {}
    for relative, info in entries.items():
        if branch and relative.split("/", 1)[0] not in included:
            continue
        target = destination / relative
        if stat.S_ISDIR(info.st_mode):
            with _directory(target, create=True):
                pass
        else:
            key = (info.st_dev, info.st_ino)
            if info.st_nlink > 1 and key in links:
                os.link(links[key], target, follow_symlinks=False)
            else:
                _clone_regular(source / relative, target)
                if info.st_nlink > 1:
                    links[key] = target
    if _tree_signature(entries) != _tree_signature(_tree(source)):
        raise ProjectError("Native source changed during copy; staged attempt retained")


def _complete_publication(photo: Path, config: StorageConfig) -> Path:
    """Resume an exclusive tree rename followed by the registry commit point under the photo lock."""
    from .base_mask import read_base_mask
    from .collection_context import check_capture_destination

    tx = _read_json(photo, PUBLICATION)
    if (
        set(tx) != {"schema_version", "member", "stage", "before", "registry"}
        or type(tx["schema_version"]) is not int
        or tx["schema_version"] != 1
        or tx["before"] is not None
        and not _sha(tx["before"])
    ):
        raise ProjectError("Invalid member publication journal")
    kind, name = member_key(tx["member"])
    stage_name = tx["stage"]
    if not isinstance(stage_name, str) or not re.fullmatch(r"\.member-[a-zA-Z0-9_-]+", stage_name):
        raise ProjectError("Invalid member publication stage")
    after = tx["registry"]
    if not isinstance(after, dict):
        raise ProjectError("Invalid member publication registry")
    _check_registry(after, photo.name)
    check_capture_destination(config, after["capture_sha256"])
    stage = photo / stage_name
    target = photo / kind / name
    before = _registry_snapshot(photo)[1] if os.path.lexists(photo / REGISTRY) else None
    if (
        before != _json_bytes(after)
        and (digest(before) if before is not None else None) != tx["before"]
    ):
        raise ProjectError("Photo changed during member publication; preserve journal and stage")
    if os.path.lexists(stage) == os.path.lexists(target):
        raise ProjectError("Ambiguous member publication locations; preserve both paths")
    actual = _root(stage if os.path.lexists(stage) else target)
    s = _read_json(actual, "source.json")
    _validate_imported_source(s)
    if (
        s.get("member") != tx["member"]
        or capture_sha256(s) != after["capture_sha256"]
        or s["library"]["folder_basename"] != photo.name
        or member_entry(actual, s) not in after["members"]
    ):
        raise ProjectError("Staged member differs from its publication journal")
    with _validation_scope():
        read_project(actual)
        if kind == "bases":
            read_base_mask(actual)
    if actual == stage:
        for directory, _, _ in os.walk(stage, topdown=False):
            _sync_directory(Path(directory))
        check_available(target.parent, name)
        _exclusive_rename(stage, target)
    _sync_directory(target.parent)
    _sync_directory(photo)
    if before != _json_bytes(after):
        _atomic_json(photo / REGISTRY, after, replace_existing=before is not None)
    # Only a completed, generated transaction marker is removed.
    (photo / PUBLICATION).unlink()
    _sync_directory(photo)
    return target


def resume_member(photo: Path, config: StorageConfig | None = None) -> Path:
    from .library import StorageConfig

    photo = _root(photo)
    if config is None and photo.parent.name == "Photos":
        config = StorageConfig(photo.parent.parent)
    if config is None or photo.parent != config.destination / "Photos":
        raise ProjectError("Select a photo in the configured Library to resume its member")
    with _file_lock(photo / ".members.lock", "Photo members"):
        return _complete_publication(photo, config)


def publish_staged(
    config: StorageConfig,
    photo: Path,
    stage: Path,
    source: dict[str, Any],
    previous: tuple[dict[str, Any], bytes] | None,
) -> Path:
    """Caller holds the photo lock. Registry publication makes this exact member visible."""
    if stage.parent != photo:
        raise ProjectError("Member stage must belong to the target photo")
    entry = member_entry(stage, source)
    kind, name = member_key(source["member"])
    with _directory(photo / kind, create=True):
        pass
    check_available(photo / kind, name)
    if previous is None:
        after = initial_registry(source, entry)
        before_digest = None
    else:
        registry, raw = previous
        after = {**registry, "members": [*registry["members"], entry]}
        before_digest = digest(raw)
    _check_registry(after, photo.name)
    _atomic_json(
        photo / PUBLICATION,
        {
            "schema_version": 1,
            "member": source["member"],
            "stage": stage.name,
            "before": before_digest,
            "registry": after,
        },
        replace_existing=False,
    )
    return _complete_publication(photo, config)


def _seed_revision(stage: Path, revision: str, manifest_hash: str) -> None:
    """Start an independent branch at exact, saved editable inputs without inheriting acceptance."""
    from .effects import effects_stale

    state = _read_json(stage, "state.json")
    manifest = read_revision(stage, revision, state["developed_id"])
    if not manifest["final_acceptable"]:
        raise ProjectError("Select a complete editable revision for the new branch")
    directory = stage / "revisions" / revision
    if _regular_file_details(directory, "manifest.json")["sha256"] != manifest_hash:
        raise ProjectError("Branch revision manifest changed")
    for path in (directory, directory / "inputs"):
        recipe = (path / "recipe.toml").read_bytes()
        guides = (path / "guides.json").read_bytes()
        if digest(recipe + b"\0" + guides) == manifest["draft_digest"]:
            break
    else:
        raise ProjectError("Saved branch inputs do not reproduce the revision")
    _atomic_bytes(stage / "recipe.toml", recipe)
    _atomic_bytes(stage / "guides.json", guides)
    state.update(
        working_revision=revision,
        accepted_revision=None,
        latest_result_revision=None if effects_stale(manifest) else revision,
        status="review_needed",
    )
    _atomic_json(stage / "state.json", state)


def _center_placement(project: Path, pin: dict[str, Any]) -> dict[str, Any]:
    from .export import saved_layers
    from .series_framing import nonzero_alpha_bounds

    _, alpha, _ = saved_layers(project, pin["revision"], pin["developed_id"])
    bounds = nonzero_alpha_bounds(alpha)
    if bounds is None:
        raise ProjectError("Cannot center an empty selected mask")
    x0, y0, x1, y1 = bounds
    height, width = alpha.shape
    # Match canvas parity to the subject so that centering never resamples a photographed pixel.
    width -= (width - (x1 - x0)) % 2
    height -= (height - (y1 - y0)) % 2
    return {
        "schema_version": 1,
        "kind": "member-placement",
        "output_dimensions_wh": [width, height],
        "translation_xy": [(width - x1 - x0) // 2, (height - y1 - y0) // 2],
        "scale": 1.0,
        "rgb8_encoding": "ordinary",
        "developed_id": pin["developed_id"],
        "source_revision": pin["revision"],
        "revision_manifest_sha256": pin["revision_manifest_sha256"],
    }


def fork_member(
    config: StorageConfig,
    project: Path,
    kind: str,
    name: str,
    *,
    revision: str | None = None,
    manifest_sha256: str | None = None,
    effects_free_revision: str | None = None,
    centered: bool = False,
) -> Path:
    """Freeze a named base or fork independent work from a registered member and verified pin."""
    from .base_mask import BASE_MASK, describe_base_mask, ensure_base_previews, read_base_mask

    member_key({"kind": kind, "name": name})
    if (revision is None) != (manifest_sha256 is None):
        raise ProjectError("Select both a saved revision and its exact manifest SHA-256")
    if centered and kind != "bases":
        raise ProjectError("Center a named base before branching from it")
    project = _root(project)
    origin = member_location(project, config)
    if origin is None:
        raise ProjectError("Migrate the legacy photo before adding a named member")
    photo, origin_kind, _ = origin
    with (
        _file_lock(photo / ".members.lock", "Photo members"),
        project_lock(project),
        _validation_scope(),
    ):
        if os.path.lexists(photo / PUBLICATION):
            raise ProjectError("A member publication needs resume before another branch")
        registry, registry_bytes = _registry_snapshot(photo)
        source_pin = None
        if origin_kind == "bases":
            source_pin = read_base_mask(project)
        if kind == "projects" and source_pin is not None and revision is None:
            start = source_pin["effects_free"]
            if start is None:
                raise ProjectError(
                    "No verified effects-free start; choose an explicit saved revision and hash"
                )
            revision, manifest_sha256 = start["revision"], start["revision_manifest_sha256"]
        if revision is None and source_pin is not None:
            revision, manifest_sha256 = (
                source_pin["revision"],
                source_pin["revision_manifest_sha256"],
            )
        if revision is None or not isinstance(manifest_sha256, str) or not _sha(manifest_sha256):
            raise ProjectError("Select a saved revision and its exact manifest SHA-256")
        pin = (
            describe_base_mask(
                project, revision, manifest_sha256, effects_free_revision=effects_free_revision
            )
            if kind == "bases"
            else None
        )
        source = _read_json(project, "source.json")
        provenance = {
            "schema_version": 1,
            "kind": "member-origin",
            "parent": source["member"],
            "capture_sha256": capture_sha256(source),
            "developed_id": source["developed_id"],
            "revision": revision,
            "revision_manifest_sha256": manifest_sha256,
            "selected_base_record_sha256": source_pin["record_sha256"] if source_pin else None,
        }
        placement = _center_placement(project, pin) if centered and pin else None
        if not centered and os.path.lexists(project / "member-placement.json"):
            placement = _read_json(project, "member-placement.json")
        provenance["placement_sha256"] = digest(_json_bytes(placement)) if placement else None
        for existing in registry["members"]:
            if existing["kind"] == kind and _fold(existing["name"]) == _fold(name):
                found = photo / kind / existing["name"]
                if (
                    kind == "bases"
                    and existing["name"] == name
                    and (found / "origin.json").is_file()
                    and _read_json(found, "origin.json") == provenance
                    and pin is not None
                    and read_base_mask(found)["record_sha256"] == digest(_json_bytes(pin))
                ):
                    return found
                raise ProjectError(
                    "Named member already exists; choose a different name or explicitly update the base"
                )
        with _directory(photo / kind, create=True):
            pass
        check_available(photo / kind, name)
        check_space(photo, 1024**2)
        stage = _private_temporary_directory(photo, ".member-")
        copy_native(project, stage, branch=True)
        target_source = bind_staged_source(stage, registry, kind, name)
        _seed_revision(stage, revision, manifest_sha256)
        _atomic_json(stage / "origin.json", provenance, replace_existing=False)
        if placement is not None:
            _atomic_json(stage / "member-placement.json", placement)
        if pin:
            _atomic_json(stage / BASE_MASK, pin, replace_existing=False)
            read_base_mask(stage)
            ensure_base_previews(stage, pin)
        read_project(stage)
        return publish_staged(config, photo, stage, target_source, (registry, registry_bytes))


def set_featured(config: StorageConfig, project: Path) -> dict[str, Any]:
    from .previews import refresh_result_preview

    project = _root(project)
    location = member_location(project, config)
    if location is None:
        raise ProjectError("Choose a registered member to feature")
    photo, kind, name = location
    with (
        _file_lock(photo / ".members.lock", "Photo members"),
        _file_lock(photo / ".gallery.lock", "Photo gallery"),
    ):
        registry = photo_registry(photo)
        if os.path.lexists(photo / PUBLICATION):
            raise ProjectError("Resume pending membership before changing the photo gallery")
        featured = {"kind": kind, "name": name}
        if registry["featured"] != featured:
            if read_project(project)["latest_result_revision"] is None and os.path.lexists(
                config.destination / "Results Preview" / photo.name / "current.jpg"
            ):
                raise ProjectError(
                    "Generate a saved result before replacing the photo gallery's featured member"
                )
            _atomic_json(photo / REGISTRY, dict(registry, featured=featured))
    return refresh_result_preview(project, config)


def save_named_base(
    config: StorageConfig,
    project: Path,
    name: str,
    revision: str,
    manifest_sha256: str,
    *,
    expected_record_sha256: str | None = None,
    effects_free_revision: str | None = None,
    centered: bool = False,
) -> tuple[Path, dict[str, Any]]:
    from .base_mask import read_base_mask, select_base_mask

    project = _root(project)
    location = member_location(project, config)
    if location is None:
        raise ProjectError("Migrate the existing photo before saving a named base")
    if location[1:] == ("bases", name):
        if centered and not os.path.lexists(project / "member-placement.json"):
            raise ProjectError("Create a new centered base to bind its placement to another mask")
        record = select_base_mask(
            project,
            revision,
            manifest_sha256,
            storage_config=config,
            expected_record_sha256=expected_record_sha256,
            effects_free_revision=effects_free_revision,
        )
        return project, record
    if expected_record_sha256 is not None:
        raise ProjectError("Open the named base before updating its existing selection")
    base = fork_member(
        config,
        project,
        "bases",
        name,
        revision=revision,
        manifest_sha256=manifest_sha256,
        effects_free_revision=effects_free_revision,
        centered=centered,
    )
    return base, read_base_mask(base)
