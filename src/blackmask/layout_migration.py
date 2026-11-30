"""Copy a digest-bound, reviewed photo map into a separate configured Library."""

from __future__ import annotations

import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any

from . import members
from .base_mask import BASE_MASK, ensure_base_previews, read_base_mask
from .library import StorageConfig, ensure_library, validate_library_project
from .project import (
    ProjectError,
    _atomic_bytes,
    _atomic_json,
    _directory,
    _exclusive_rename,
    _file_lock,
    _filename_component,
    _open_regular_file,
    _private_temporary_directory,
    _read_json,
    _regular_file_details,
    _root,
    _sync_directory,
    _validation_scope,
    check_space,
    digest,
    read_project,
    read_revision,
)


def _relative(value: object) -> Path:
    if not isinstance(value, str) or not value or value.startswith("/") or "\\" in value:
        raise ProjectError("Migration paths must be relative, normalized filenames")
    parts = value.split("/")
    for part in parts:
        _filename_component(part)
    return Path(*parts)


def _hex(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
        raise ProjectError("Migration requires the full expected SHA-256")
    return value


def _verified(path: Path, expected: str) -> None:
    if _regular_file_details(path.parent, path.name)["sha256"] != expected:
        raise ProjectError(f"Migration input hash differs: {path}")


def _read_proposal(path: Path, expected: str) -> tuple[dict[str, Any], bytes]:
    with _open_regular_file(path.parent, path.name) as (stream, _):
        raw = stream.read()
    if digest(raw) != _hex(expected):
        raise ProjectError("The reviewed migration proposal digest has changed")
    value = json.loads(raw)
    if (
        not isinstance(value, dict)
        or value.get("schema_version") != 1
        or value.get("kind") != "photo-layout-proposal"
    ):
        raise ProjectError("Unsupported photo layout proposal")
    return value, raw


def inspect_proposal(
    config: StorageConfig, inputs: Path, proposal: dict[str, Any], *, verify: bool = True
) -> dict[str, Any]:
    inputs = _root(inputs)
    if inputs.is_relative_to(config.destination) or config.destination.is_relative_to(inputs):
        raise ProjectError("Migration needs disjoint input and destination roots")
    folder = _filename_component(proposal["folder_basename"])
    camera = _hex(proposal["capture_sha256"])
    if not folder.startswith("P" + camera[:12] + "_"):
        raise ProjectError("Migration folder and full capture digest disagree")
    primary = members.member_key(proposal["primary"])
    entries = proposal["members"]
    keys = {members.member_key(e["member"]) for e in entries}
    if (
        len(keys) != len(entries)
        or primary not in keys
        or len({(k, members._fold(n)) for k, n in keys}) != len(keys)
    ):
        raise ProjectError("Duplicate member name or missing primary in proposal")
    for e in entries:
        _hex(e["source_record_sha256"])
        _hex(e["state_sha256"])
    destinations: dict[Path, str] = {}
    spellings: dict[str, Path] = {}
    file_count = 0
    for item in proposal["files"]:
        src, dst, expected = _relative(item["from"]), _relative(item["to"]), _hex(item["sha256"])
        if not (
            dst == Path(".DS_Store")
            or (len(dst.parts) == 2 and dst.parts[0] == "original")
            or (len(dst.parts) >= 3 and tuple(dst.parts[:2]) in keys)
        ):
            raise ProjectError(f"File is outside a declared member or original folder: {dst}")
        prior = destinations.setdefault(dst, expected)
        if prior != expected:
            raise ProjectError(f"Conflicting migration inputs for {dst}")
        for part in (dst, *dst.parents):
            key = unicodedata.normalize("NFC", str(part)).casefold()
            if spellings.setdefault(key, part) != part:
                raise ProjectError(f"Case or Unicode path collision at {dst}")
        if verify:
            _verified(inputs / src, expected)
        file_count += 1
    for value in proposal.get("directories", []):
        directory = _relative(value)
        if len(directory.parts) < 2 or tuple(directory.parts[:2]) not in keys:
            raise ProjectError("Directory outside a declared member")
        for parent in (directory, *directory.parents):
            folded = unicodedata.normalize("NFC", str(parent)).casefold()
            if spellings.setdefault(folded, parent) != parent or parent in destinations:
                raise ProjectError(f"Colliding migration directory at {directory}")
    if any(parent in destinations for item_path in destinations for parent in item_path.parents):
        raise ProjectError("A proposed file is also a directory")
    original = Path("original", _filename_component(proposal["original_filename"]))
    if destinations.get(original) != camera:
        raise ProjectError("Verified camera original missing from migration map")
    for side in proposal["sidecars"]:
        if destinations.get(Path("original", _filename_component(side["filename"]))) != _hex(
            side["sha256"]
        ):
            raise ProjectError("Verified sidecar missing from migration map")
    for e in entries:
        kind, name = members.member_key(e["member"])
        for fn, key in (("source.json", "source_record_sha256"), ("state.json", "state_sha256")):
            if destinations.get(Path(kind, name, fn)) != e[key]:
                raise ProjectError(f"Unbound native member input: {kind}/{name}/{fn}")
    return {
        "folder": folder,
        "capture_sha256": camera,
        "members": len(keys),
        "source_paths": file_count,
        "distinct_target_files": len(destinations),
        "input_hashes_verified": verify,
    }


def _copy_files(inputs: Path, photo: Path, proposal: dict[str, Any]) -> None:
    links: dict[tuple[str, int, int], Path] = {}
    copied: set[Path] = set()
    for item in proposal["files"]:
        src = inputs / _relative(item["from"])
        rel = _relative(item["to"])
        dst = photo / rel
        expected = _hex(item["sha256"])
        if dst in copied:
            _verified(src, expected)
            continue
        with _directory(dst.parent, create=True):
            pass
        info = src.lstat()
        group = "/".join(rel.parts[:2])
        key = (group, info.st_dev, info.st_ino)
        if info.st_nlink > 1 and key in links:
            _verified(src, expected)
            os.link(links[key], dst, follow_symlinks=False)
        else:
            members._clone_regular(src, dst)
            if info.st_nlink > 1:
                links[key] = dst
        _verified(dst, expected)
        copied.add(dst)
    # Keep explicitly listed empty directories without trusting undeclared traversal.
    for value in proposal.get("directories", []):
        rel = _relative(value)
        if len(rel.parts) < 2 or tuple(rel.parts[:2]) not in {
            members.member_key(e["member"]) for e in proposal["members"]
        }:
            raise ProjectError("Empty directory falls outside a declared member")
        with _directory(photo / rel, create=True):
            pass


def validate_migrated_photo(
    photo: Path, config: StorageConfig, *, all_revisions: bool = False
) -> list[dict[str, Any]]:
    photo = _root(photo)
    registry = members.photo_registry(photo)
    _verified(photo / "original" / registry["original_filename"], registry["capture_sha256"])
    for side in registry["sidecars"]:
        _verified(photo / "original" / side["filename"], side["sha256"])
    results = []
    for entry in registry["members"]:
        project = photo / entry["kind"] / entry["name"]
        with _validation_scope():
            validate_library_project(project, config)
            state = read_project(project)
            pin = read_base_mask(project) if (project / BASE_MASK).exists() else None
            if all_revisions:
                for path in sorted((project / "revisions").glob("rev-*/manifest.json")):
                    read_revision(project, path.parent.name, state["developed_id"])
        results.append(
            {
                "kind": entry["kind"],
                "name": entry["name"],
                "working": state["working_revision"],
                "accepted": state["accepted_revision"],
                "latest": state["latest_result_revision"],
                "base": pin["revision"] if pin else None,
            }
        )
    return results


def _retire_completed_stages(inbox: Path, photo: Path, proposal_sha256: str) -> None:
    """Discard only the empty, owned staging shells of this already verified transaction."""
    expected = {"sha256": proposal_sha256, "folder": photo.name}
    for stage in inbox.glob(".layout-*"):
        if stage.is_symlink() or not stage.is_dir():
            continue
        marker = stage / "proposal.json"
        photos = stage / "Photos"
        if (
            marker.is_symlink()
            or not marker.is_file()
            or photos.is_symlink()
            or not photos.is_dir()
        ):
            continue
        if any(photos.iterdir()):
            continue
        try:
            identity = _read_json(stage, "proposal.json")
        except ProjectError:
            continue
        if identity != expected:
            continue
        marker_stat = marker.lstat()
        aliases = [p for p in stage.iterdir() if p not in (marker, photos)]
        if any(
            not re.fullmatch(r"\.state-[a-z0-9_]+\.tmp", p.name)
            or not os.path.samestat(p.lstat(), marker_stat)
            for p in aliases
        ):
            continue
        for alias in aliases:
            alias.unlink()
        photos.rmdir()
        marker.unlink()
        stage.rmdir()
        _sync_directory(inbox)


def stage_photo(
    config: StorageConfig,
    inputs: Path,
    proposal_path: Path,
    expected_sha256: str,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Verify inputs, assemble a whole photo privately, then publish it once in a separate Library."""
    proposal, raw = _read_proposal(proposal_path, expected_sha256)
    info = inspect_proposal(config, inputs, proposal, verify=dry_run)
    if dry_run:
        return info
    from .collection_context import check_capture_destination

    check_capture_destination(config, info["capture_sha256"])
    ensure_library(config)
    photo = config.destination / "Photos" / info["folder"]
    with _file_lock(config.destination / ".import.lock", "Library import"):
        if os.path.lexists(photo):
            receipt = _read_json(photo, "layout-migration.json")
            if receipt.get("proposal_sha256") != expected_sha256:
                raise ProjectError(
                    "A different photo or migration occupies the target; original preserved"
                )
            for item in proposal["files"]:
                relative = _relative(item["to"])
                target = photo / relative
                if (
                    len(relative.parts) == 3
                    and relative.parts[2] == "source.json"
                    and _regular_file_details(target.parent, target.name)["sha256"]
                    != item["sha256"]
                ):
                    target = (
                        target.parent / "provenance/source-records" / (item["sha256"] + ".json")
                    )
                _verified(target, item["sha256"])
            verified = validate_migrated_photo(photo, config)
            if os.path.lexists(photo / "layout-proposal.json"):
                _verified(photo / "layout-proposal.json", expected_sha256)
            else:
                _atomic_bytes(photo / "layout-proposal.json", raw, replace_existing=False)
            _retire_completed_stages(config.destination / "Inbox", photo, expected_sha256)
            return dict(
                info,
                publication="verified-existing",
                members=verified,
                destination_hashes_verified=True,
            )
        unique = {_relative(item["to"]): _relative(item["from"]) for item in proposal["files"]}
        check_space(
            config.destination,
            sum((inputs / src).lstat().st_size for src in unique.values()) + 1024**2,
        )
        stage = _private_temporary_directory(config.destination / "Inbox", ".layout-")
        staged = stage / "Photos" / photo.name
        with _directory(staged, create=True):
            pass
        _atomic_json(
            stage / "proposal.json",
            {"sha256": expected_sha256, "folder": photo.name},
            replace_existing=False,
        )
        _copy_files(_root(inputs), staged, proposal)
        identity = {
            k: proposal[k]
            for k in ("folder_basename", "capture_sha256", "original_filename", "sidecars")
        }
        identity["photo_id"] = "P" + info["capture_sha256"][:12]
        registry = None
        registered = []
        for entry in proposal["members"]:
            kind, name = members.member_key(entry["member"])
            project = staged / kind / name
            _verified(project / "source.json", entry["source_record_sha256"])
            _verified(project / "state.json", entry["state_sha256"])
            rec = members.bind_staged_source(project, identity, kind, name)
            reg = members.member_entry(project, rec)
            if entry["member"] == proposal["primary"]:
                registry = members.initial_registry(rec, reg)
            registered.append(reg)
        assert registry is not None
        registry["members"] = registered
        _atomic_json(staged / members.REGISTRY, registry, replace_existing=False)
        results = validate_migrated_photo(staged, StorageConfig(stage, experiment=True))
        for expected, actual in zip(proposal["members"], results, strict=True):
            if any(
                actual[key] != expected[key] for key in ("working", "accepted", "latest", "base")
            ):
                raise ProjectError(f"Migration changed a saved pointer or base: {actual['name']}")
            if actual["kind"] == "bases":
                base = staged / "bases" / actual["name"]
                ensure_base_previews(base, read_base_mask(base))
        _atomic_json(
            staged / "layout-migration.json",
            {
                "schema_version": 1,
                "proposal_sha256": expected_sha256,
                "capture_sha256": info["capture_sha256"],
                "members": results,
            },
            replace_existing=False,
        )
        _atomic_bytes(staged / "layout-proposal.json", raw, replace_existing=False)
        for parent, _, _ in os.walk(staged, topdown=False):
            _sync_directory(Path(parent))
        _exclusive_rename(staged, photo)
        _sync_directory(photo.parent)
        _sync_directory(staged.parent)
        _retire_completed_stages(stage.parent, photo, expected_sha256)
        return dict(
            info, publication="published", members=results, destination_hashes_verified=True
        )
