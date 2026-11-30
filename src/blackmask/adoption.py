"""Prepare an existing standalone project for the native import transaction."""

import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import Any, NoReturn

import numpy as np

from . import members
from .base_mask import BASE_MASK, describe_base_mask, read_base_mask
from .ingest import decode_source
from .library import (
    StorageConfig,
    _check_result_preview_capacity,
    _development_settings,
    _existing_owner,
    _file_details,
    _identity,
    _import_project,
    _import_selection,
    _inspect_directory,
    _original_file,
    _read_import,
    _resume_locked,
    ensure_library,
)
from .project import (
    ProjectError,
    _atomic_json,
    _developed_identity,
    _directory,
    _exclusive_rename,
    _file_lock,
    _json_bytes,
    _private_temporary_directory,
    _read_json,
    _root,
    _sync_directory,
    _validate_imported_source,
    _validation_scope,
    check_space,
    digest,
    load_developed,
    read_project,
    read_revision,
)

ADOPTION = "adoption.json"
LEGACY_SOURCE = "standalone-source.json"
WORKING_SOURCE = "working-source"
_HASH_FIELDS = {"standalone_tree_sha256", "base_record_sha256", "managed_source_sha256"}


def _raise_walk_error(error: OSError) -> NoReturn:
    raise error


def _tree(project: Path) -> dict[str, os.stat_result]:
    entries = {}
    for directory, folders, files in os.walk(project, onerror=_raise_walk_error):
        parent = Path(directory)
        for name in folders + files:
            item = parent / name
            relative = item.relative_to(project).as_posix()
            info = item.lstat()
            if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                raise ProjectError(f"Adoption requires regular files and directories: {relative}")
            if relative == ".writer.lock":
                if not stat.S_ISREG(info.st_mode):
                    raise ProjectError("Invalid standalone writer lock")
                continue
            entries[relative] = info
    return dict(sorted(entries.items()))


def _tree_signature(entries: dict[str, os.stat_result]) -> dict[str, tuple[int, ...]]:
    return {
        name: (
            info.st_dev,
            info.st_ino,
            info.st_mode,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )
        for name, info in entries.items()
    }


def _copy_file(source: Path, destination: Path) -> str:
    hashed = hashlib.sha256()
    with (
        _original_file(source.parent, source.name) as (incoming, _),
        _directory(destination.parent) as parent,
    ):
        descriptor = os.open(
            destination.name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=parent,
        )
        with open(descriptor, "wb", closefd=True) as outgoing:
            os.fchmod(outgoing.fileno(), 0o600)
            for chunk in iter(lambda: incoming.read(1024**2), b""):
                hashed.update(chunk)
                outgoing.write(chunk)
            outgoing.flush()
            os.fsync(outgoing.fileno())
    return hashed.hexdigest()


def _tree_hash(
    project: Path,
    entries: dict[str, os.stat_result],
    *,
    copy_to: Path | None = None,
    staged: bool = False,
    published: bool = False,
) -> str:
    hashes: dict[str, str | None] = {}
    preview = entries.get("preview.json") if published else None
    for relative, info in entries.items():
        # An ordinary reopen can add the gallery receipt and its exclusive
        # publication hard link before recovery finalizes the import journal.
        if (
            preview is not None
            and stat.S_ISREG(preview.st_mode)
            and (
                relative == "preview.json"
                or (
                    re.fullmatch(r"\.state-[a-z0-9_]+\.tmp", relative)
                    and (info.st_dev, info.st_ino) == (preview.st_dev, preview.st_ino)
                )
            )
        ):
            continue
        if staged and (
            relative in {BASE_MASK, "source.json", WORKING_SOURCE}
            or relative.startswith(WORKING_SOURCE + "/")
        ):
            continue
        name = "source.json" if staged and relative == LEGACY_SOURCE else relative
        path = project / relative
        if stat.S_ISDIR(info.st_mode):
            if copy_to is not None:
                with _directory(copy_to / relative, create=True):
                    pass
            hashes[name] = None
        elif copy_to is not None:
            hashes[name] = _copy_file(path, copy_to / relative)
        else:
            hashes[name] = _file_details(path.parent, path.name)["sha256"]
    if _tree_signature(entries) != _tree_signature(_tree(project)):
        raise ProjectError(
            "Standalone or staged project changed during adoption; preserve and inspect it"
        )
    return digest(_json_bytes({"files": hashes}))


def _adoption_receipt(directory: Path) -> dict[str, Any]:
    with _original_file(directory, ADOPTION) as (stream, _):
        raw = stream.read(16385)
        if len(raw) > 16384:
            raise ProjectError("Adoption receipt exceeds its size limit")
    try:
        record = json.loads(raw)
    except ValueError as error:
        raise ProjectError(f"Invalid adoption receipt; preserve {directory}") from error
    if (
        not isinstance(record, dict)
        or set(record) != {"schema_version", *_HASH_FIELDS}
        or type(record["schema_version"]) is not int
        or record["schema_version"] != 1
        or any(
            not isinstance(record[key], str) or re.fullmatch(r"[0-9a-f]{64}", record[key]) is None
            for key in _HASH_FIELDS
        )
    ):
        raise ProjectError(f"Invalid adoption receipt; preserve {directory}")
    return record


def validate_staged_adoption(directory: Path, project: Path, *, published: bool = False) -> None:
    """Ordinary recovery can finish the same frozen adoption without its old project."""
    if not os.path.lexists(directory / ADOPTION):
        if os.path.lexists(project / LEGACY_SOURCE):
            raise ProjectError(f"Adoption receipt is missing; preserve {directory}")
        return
    receipt = _adoption_receipt(directory)
    source = _file_details(project, "source.json")["sha256"]
    base = read_base_mask(project)
    entries = _tree(project)
    source_record = _read_json(project, "source.json")
    expected_working = (
        {WORKING_SOURCE, source_record["working_source_path"]}
        if "working_source_path" in source_record
        else set()
    )
    if {name for name in entries if name.split("/", 1)[0] == WORKING_SOURCE} != expected_working:
        raise ProjectError(f"Unexpected working source files in adoption; preserve {directory}")
    snapshot = _tree_hash(project, entries, staged=True, published=published)
    if (
        snapshot != receipt["standalone_tree_sha256"]
        or base["record_sha256"] != receipt["base_record_sha256"]
        or source != receipt["managed_source_sha256"]
    ):
        raise ProjectError(f"Frozen adoption project changed; preserve {directory}")


def _prepare_project(
    standalone: Path,
    project: Path,
    entries: dict[str, os.stat_result],
    source: dict[str, Any],
    record: dict[str, Any],
    base: dict[str, Any],
    working_source: Path | None,
) -> dict[str, Any]:
    with _directory(project, create=True):
        pass
    tree_hash = _tree_hash(standalone, entries, copy_to=project)
    if _read_json(project, "source.json") != source:
        raise ProjectError("Standalone source changed during adoption")
    identity = _identity(record)
    filename = identity["original_filename"]
    managed = {
        **source,
        "original_path": f"../original/{filename}",
        "original_filename": filename,
        "library": {key: identity[key] for key in ("folder_basename", "photo_id", "sidecars")},
    }
    if working_source is not None:
        with _directory(project / WORKING_SOURCE, create=True):
            pass
        working_path = Path(WORKING_SOURCE, working_source.name)
        copied = project / working_path
        if _copy_file(working_source, copied) != source["source_sha256"]:
            raise ProjectError("Approved working source changed during adoption")
        master, _ = load_developed(project, source["developed_id"])
        raw = copied.read_bytes()
        if digest(raw) != source["source_sha256"]:
            raise ProjectError("Approved working source copy failed its hash check")
        pixels, metadata = decode_source(raw, record["development"])
        metadata["source_sha256"] = source["source_sha256"]
        if (
            not np.array_equal(pixels, master)
            or _developed_identity(pixels, metadata) != source["developed_id"]
        ):
            raise ProjectError(
                "Approved working source does not reproduce the saved RGB16 development"
            )
        managed.update(
            schema_version=3,
            capture_sha256=record["source_sha256"],
            working_source_path=working_path.as_posix(),
        )
    if record.get("schema_version") == 3:
        managed = members.named_source(
            managed,
            {**identity, "capture_sha256": record["source_sha256"]},
            *members.member_key(record["member"]),
        )
    _validate_imported_source(managed)
    _exclusive_rename(project / "source.json", project / LEGACY_SOURCE)
    _atomic_json(project / "source.json", managed)
    _atomic_json(project / BASE_MASK, base)

    with _validation_scope():
        state = read_project(project)
        for revision in sorted((project / "revisions").glob("rev-*")):
            read_revision(project, revision.name, state["developed_id"])
    return {
        "schema_version": 1,
        "standalone_tree_sha256": tree_hash,
        "managed_source_sha256": digest(_json_bytes(managed)),
        "base_record_sha256": digest(_json_bytes(base)),
    }


def _reuse_owner(
    owner: Path,
    directory: Path,
    selected: tuple[Path, ...],
    folder_name: str,
    standalone: Path,
    entries: dict[str, os.stat_result],
    base: dict[str, Any],
) -> Path:
    if not os.path.lexists(directory / ADOPTION):
        raise ProjectError(f"Existing library owner is a different import; preserve {owner}")
    receipt = _adoption_receipt(directory)
    record = _read_import(directory)
    for path, expected in zip(selected, record["files"], strict=False):
        if (
            os.path.lexists(path)
            and _file_details(path.parent, path.name)["sha256"] != expected["sha256"]
        ):
            raise ProjectError(f"Selected Inbox input changed: {path}")
    project = (
        _import_project(directory / "bundle", record) if owner.name == "import.json" else owner
    )
    current = read_base_mask(project)
    if (
        record["folder_basename"] != folder_name
        or [path.name for path in selected] != [item["filename"] for item in record["files"]]
        or _tree_hash(standalone, entries) != receipt["standalone_tree_sha256"]
        or current["record_sha256"] != receipt["base_record_sha256"]
        or current["record_sha256"] != digest(_json_bytes(base))
    ):
        raise ProjectError(
            f"Existing adoption does not match the frozen selection; preserve {owner}"
        )
    if record["phase"] != "published":
        validate_staged_adoption(directory, project, published=owner.name != "import.json")
    return owner


def adopt_photo(
    config: StorageConfig,
    source: Path,
    standalone: Path,
    *,
    subject: str,
    capture_sha256: str,
    revision: str,
    manifest_sha256: str,
    effects_free_revision: str | None = None,
    working_source: Path | None = None,
    capture_date: str | None = None,
    sidecars: tuple[Path, ...] = (),
) -> Path:
    """Move selected Inbox copies into a single managed owner with exact saved layers."""
    if not isinstance(capture_sha256, str) or re.fullmatch(r"[0-9a-f]{64}", capture_sha256) is None:
        raise ProjectError("Adoption requires the selected capture's full SHA-256")
    selected, name_suffix = _import_selection(config, source, subject, capture_date, sidecars)
    inbox = selected[0].parent
    standalone = _root(standalone)
    if standalone.is_relative_to(config.destination) or config.destination.is_relative_to(
        standalone
    ):
        raise ProjectError("Select a standalone project outside this configured library")
    entries = _tree(standalone)
    from .collection_context import check_capture_destination

    check_capture_destination(config, capture_sha256)
    if {BASE_MASK, LEGACY_SOURCE, WORKING_SOURCE, "preview.json"} & entries.keys():
        raise ProjectError(
            "Standalone project already has managed metadata; preserve and inspect it"
        )
    legacy = _read_json(standalone, "source.json")
    if "library" in legacy or "original_filename" in legacy:
        raise ProjectError(
            "Select a standalone project; the source already claims library ownership"
        )
    distinct = legacy["source_sha256"] != capture_sha256
    if distinct and working_source is None:
        raise ProjectError(
            "Distinct capture and saved working source require separate ownership; adoption held"
        )
    working_size = 0
    if working_source is not None:
        if not distinct:
            raise ProjectError(
                "A working source is only needed for distinct capture and development hashes"
            )
        working_source = Path(os.path.abspath(working_source))
        if working_source.is_relative_to(config.destination):
            raise ProjectError("Select the approved working source outside this configured library")
        working = _file_details(working_source.parent, working_source.name)
        if working["sha256"] != legacy["source_sha256"]:
            raise ProjectError("Approved working source does not match the saved source SHA-256")
        working_size = working["size_bytes"]
    development = _development_settings(legacy["metadata"]["development_options"])
    base = describe_base_mask(
        standalone, revision, manifest_sha256, effects_free_revision=effects_free_revision
    )
    base["capture_sha256"] = capture_sha256
    photo_id = "P" + capture_sha256[:12]
    folder_name = photo_id + name_suffix
    directory = inbox / ".imports" / photo_id

    with _file_lock(config.destination / ".import.lock", "Library import"):
        ensure_library(config)
        _check_result_preview_capacity(config, len(os.fsencode(folder_name)), named=True)
        owner = _existing_owner(config, capture_sha256)
        if owner is not None:
            return _reuse_owner(owner, directory, selected, folder_name, standalone, entries, base)
        details = [_file_details(inbox, path.name) for path in selected]
        if details[0]["sha256"] != capture_sha256:
            raise ProjectError("Inbox capture does not match the selected original SHA-256")
        if len({(item["device"], item["inode"]) for item in details}) != len(details):
            raise ProjectError("Original and sidecars must be distinct regular files")
        if os.path.lexists(directory):
            raise ProjectError(f"Import reservation collision; preserve {directory}")
        gallery = config.destination / "Results Preview" / folder_name
        if os.path.lexists(gallery) or os.path.lexists(gallery.with_name(folder_name + ".jpg")):
            raise ProjectError(f"Gallery destination already exists; preserve {gallery}")
        needed = sum(info.st_size for info in entries.values() if stat.S_ISREG(info.st_mode))
        check_space(inbox, needed + working_size + 1024**2)

        # Publish a native reservation only after its complete project exists. A
        # retry of an interrupted pre-reservation copy leaves that attempt intact.
        attempt = _private_temporary_directory(inbox, ".adopt-")
        bundle = attempt / "bundle"
        with _directory(bundle / "original", create=True):
            pass
        record = {
            "schema_version": 3,
            "member": {"kind": "bases", "name": "mask"},
            "kind": "photo-import",
            "photo_id": photo_id,
            "folder_basename": folder_name,
            "source_sha256": capture_sha256,
            "development": development,
            "phase": "moving",
            "files": [
                {key: item[key] for key in ("filename", "sha256", "size_bytes")} for item in details
            ],
        }
        project = _import_project(bundle, record)
        receipt = _prepare_project(
            standalone, project, entries, legacy, record, base, working_source
        )
        _atomic_json(attempt / ADOPTION, receipt, replace_existing=False)
        _atomic_json(attempt / "import.json", record, replace_existing=False)
        # Keep the reservation self-contained before any native recovery can find it.
        validate_staged_adoption(attempt, project)
        for parent, folders, _ in os.walk(attempt, topdown=False, onerror=_raise_walk_error):
            for name in folders:
                _inspect_directory(Path(parent) / name, missing=False)
            _sync_directory(Path(parent))
        _exclusive_rename(attempt, directory)
        _sync_directory(inbox)
        _sync_directory(directory.parent)
        return _resume_locked(config, directory)
