"""Copy a digest-bound, reviewed photo map into a separate configured Library."""

from __future__ import annotations

import json
import os
import re
import stat
import unicodedata
from pathlib import Path
from typing import Any

from . import members
from .base_mask import BASE_MASK, ensure_base_previews, read_base_mask
from .library import StorageConfig, _existing_owner, ensure_library, validate_library_project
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


def _verify_revision_map(inputs: Path, files: dict[Path, Path], directories: list[Path]) -> None:
    from .adoption import _tree

    retained = {
        Path(*path.parts[:4])
        for path in (*files, *directories)
        if len(path.parts) >= 4
        and path.parts[2] == "revisions"
        and path.parts[3].startswith("rev-")
    }
    for revision in sorted(retained):
        manifest = files.get(revision / "manifest.json")
        if manifest is None:
            raise ProjectError(f"Retained revision is missing its declared manifest: {revision}")
        source_root = _root(inputs / manifest.parent)
        missing = (
            revision / name
            for name, info in _tree(source_root).items()
            if stat.S_ISREG(info.st_mode) and revision / name not in files
        )
        if omitted := next(missing, None):
            raise ProjectError(f"Retained revision file is missing from the proposal: {omitted}")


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
    sources: dict[Path, Path] = {}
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
        sources.setdefault(dst, src)
        for part in (dst, *dst.parents):
            key = unicodedata.normalize("NFC", str(part)).casefold()
            if spellings.setdefault(key, part) != part:
                raise ProjectError(f"Case or Unicode path collision at {dst}")
        if verify:
            _verified(inputs / src, expected)
        file_count += 1
    directories = [_relative(value) for value in proposal.get("directories", [])]
    for directory in directories:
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
    if verify:
        _verify_revision_map(inputs, sources, directories)
    return {
        "folder": folder,
        "capture_sha256": camera,
        "members": len(keys),
        "source_paths": file_count,
        "distinct_target_files": len(destinations),
        "input_hashes_verified": verify,
    }


def _mapped_target(photo: Path, relative: Path, expected: str) -> Path:
    target = photo / relative
    if (
        len(relative.parts) == 3
        and relative.name == "source.json"
        and _regular_file_details(target.parent, target.name)["sha256"] != expected
    ):
        return target.parent / "provenance/source-records" / (expected + ".json")
    return target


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
        group = "/".join(rel.parts[:2])
        if os.path.lexists(dst):
            verified = _mapped_target(photo, rel, expected)
            _verified(verified, expected)
            if os.path.lexists(src):
                info = src.lstat()
                if info.st_nlink > 1:
                    links.setdefault((group, info.st_dev, info.st_ino), verified)
        else:
            info = src.lstat()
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
                for revision in sorted((project / "revisions").glob("rev-*")):
                    read_revision(project, revision.name, state["developed_id"])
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


def _retained_stage(inbox: Path, folder: str, proposal_sha256: str) -> Path | None:
    expected = {"sha256": proposal_sha256, "folder": folder}
    matches = []
    for stage in inbox.glob(".layout-*"):
        if stage.is_symlink() or not stage.is_dir():
            continue
        try:
            record = _read_json(stage, "proposal.json")
        except ProjectError:
            continue
        if record == expected:
            photos = _root(stage / "Photos")
            if {entry.name for entry in photos.iterdir()} != {folder}:
                raise ProjectError(f"Unexpected retained migration contents; preserve {stage}")
            matches.append(_root(photos / folder))
    if len(matches) > 1:
        raise ProjectError(
            "Multiple retained stages match the proposal; preserve them for inspection"
        )
    return matches[0] if matches else None


def _write_bound(path: Path, data: bytes) -> None:
    if os.path.lexists(path):
        _verified(path, digest(data))
    else:
        _atomic_bytes(path, data, replace_existing=False)


def _check_stage_contents(stage: Path, approved: set[Path], directories: list[Path]) -> None:
    from .adoption import _tree

    allowed_dirs = set(directories) | {
        parent for path in approved.union(directories) for parent in path.parents
    }
    if os.path.lexists(stage / ".writer.lock"):
        raise ProjectError(f"Unexpected migration stage lock; preserve {stage}")
    entries = {Path(name): info for name, info in _tree(stage).items()}
    published_inodes = {
        (path.parent, info.st_dev, info.st_ino)
        for path, info in entries.items()
        if path in approved and stat.S_ISREG(info.st_mode)
    }
    for path, info in entries.items():
        allowed = allowed_dirs if stat.S_ISDIR(info.st_mode) else approved
        if path in allowed:
            continue
        if stat.S_ISREG(info.st_mode) and re.fullmatch(r"\.state-[a-z0-9_]+\.tmp", path.name):
            # The exclusive writer can leave a linked alias or complete bytes from
            # an attempt that stopped before publication. Verify either against
            # metadata already bound to the approved photo, in the same parent.
            if (path.parent, info.st_dev, info.st_ino) in published_inodes:
                continue
            candidates = [
                name
                for name, saved in entries.items()
                if name in approved
                and name.parent == path.parent
                and name.suffix == ".json"
                and stat.S_ISREG(saved.st_mode)
                and saved.st_size == info.st_size
            ]
            if candidates:
                parent = stage / path.parent
                expected = _regular_file_details(parent, path.name)["sha256"]
                if any(
                    _regular_file_details(parent, name.name)["sha256"] == expected
                    for name in candidates
                ):
                    continue
        raise ProjectError(f"Unexpected migration stage entry {path}; preserve {stage}")


def _prepare_base_previews(staged: Path, base: Path, mapped: set[Path]) -> set[Path]:
    scratch = staged.parent.parent
    preview = ensure_base_previews(base, read_base_mask(base), temporary_parent=scratch)
    files = {
        Path(name)
        for name in ("pair.json", "source.png", "selected-mask.png", "source-and-selected-mask.png")
    }
    for attempt in (base / "previews").glob(".pair-*"):
        relative = attempt.relative_to(staged)
        if (
            attempt.is_symlink()
            or not attempt.is_dir()
            or any(path.is_relative_to(relative) for path in mapped)
        ):
            continue
        # Older attempts rendered inside the photo tree. Keep a byte-identical
        # duplicate with the private transaction, and hold anything unverified.
        try:
            _check_stage_contents(attempt, files, [])
            for name in files:
                expected = _regular_file_details(preview, name.name)["sha256"]
                _verified(attempt / name, expected)
        except (OSError, ProjectError):
            continue
        _exclusive_rename(attempt, scratch / attempt.name)
        _sync_directory(attempt.parent)
        _sync_directory(scratch)
    return {preview.relative_to(staged) / path for path in files}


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
    inbox = config.destination / "Inbox"
    with _file_lock(config.destination / ".import.lock", "Library import"):
        if os.path.lexists(photo):
            receipt = _read_json(photo, "layout-migration.json")
            if receipt.get("proposal_sha256") != expected_sha256:
                raise ProjectError(
                    "A different photo or migration occupies the target; original preserved"
                )
            for item in proposal["files"]:
                relative = _relative(item["to"])
                _verified(_mapped_target(photo, relative, item["sha256"]), item["sha256"])
            verified = validate_migrated_photo(photo, config, all_revisions=True)
            _write_bound(photo / "layout-proposal.json", raw)
            _sync_directory(photo.parent)
            _retire_completed_stages(inbox, photo, expected_sha256)
            return dict(
                info,
                publication="verified-existing",
                members=verified,
                destination_hashes_verified=True,
            )
        if _existing_owner(config, info["capture_sha256"]) is not None:
            raise ProjectError(
                "This capture already has an owner or pending import in this Library"
            )
        inputs = _root(inputs)
        unique: dict[Path, Path] = {}
        for item in proposal["files"]:
            unique.setdefault(_relative(item["to"]), _relative(item["from"]))
        directories = [_relative(value) for value in proposal.get("directories", [])]
        _verify_revision_map(inputs, unique, directories)
        staged = _retained_stage(inbox, photo.name, expected_sha256)
        uncopied = [
            src
            for dst, src in unique.items()
            if staged is None or not os.path.lexists(staged / dst)
        ]
        if uncopied:
            check_space(
                config.destination,
                sum((inputs / src).lstat().st_size for src in uncopied) + 1024**2,
            )
        if staged is None:
            stage = _private_temporary_directory(inbox, ".layout-")
            staged = stage / "Photos" / photo.name
            with _directory(staged, create=True):
                pass
            _atomic_json(
                stage / "proposal.json",
                {"sha256": expected_sha256, "folder": photo.name},
                replace_existing=False,
            )
        _copy_files(inputs, staged, proposal)
        generated = {
            Path(members.REGISTRY),
            Path("layout-migration.json"),
            Path("layout-proposal.json"),
        }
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
            relative = Path(kind, name, "source.json")
            source = _mapped_target(staged, relative, entry["source_record_sha256"])
            _verified(source, entry["source_record_sha256"])
            _verified(project / "state.json", entry["state_sha256"])
            if source == project / "source.json":
                rec = members.bind_staged_source(project, identity, kind, name)
            else:
                rec = members.named_source(
                    _read_json(source.parent, source.name), identity, kind, name
                )
                _verified(project / "source.json", digest(_json_bytes(rec)))
            history = (
                project / "provenance/source-records" / (entry["source_record_sha256"] + ".json")
            )
            if os.path.lexists(history):
                _verified(history, entry["source_record_sha256"])
                generated.add(history.relative_to(staged))
            reg = members.member_entry(project, rec)
            if entry["member"] == proposal["primary"]:
                registry = members.initial_registry(rec, reg)
            registered.append(reg)
        assert registry is not None
        registry["members"] = registered
        _write_bound(staged / members.REGISTRY, _json_bytes(registry))
        results = validate_migrated_photo(
            staged, StorageConfig(staged.parent.parent, experiment=True), all_revisions=True
        )
        for expected, actual in zip(proposal["members"], results, strict=True):
            if any(
                actual[key] != expected[key] for key in ("working", "accepted", "latest", "base")
            ):
                raise ProjectError(f"Migration changed a saved pointer or base: {actual['name']}")
            if actual["kind"] == "bases":
                base = staged / "bases" / actual["name"]
                generated.update(
                    _prepare_base_previews(staged, base, set(unique).union(directories))
                )
        _write_bound(
            staged / "layout-migration.json",
            _json_bytes(
                {
                    "schema_version": 1,
                    "proposal_sha256": expected_sha256,
                    "capture_sha256": info["capture_sha256"],
                    "members": results,
                }
            ),
        )
        _write_bound(staged / "layout-proposal.json", raw)
        _check_stage_contents(staged, set(unique) | generated, directories)
        for parent, _, _ in os.walk(staged, topdown=False):
            _sync_directory(Path(parent))
        _exclusive_rename(staged, photo)
        _sync_directory(photo.parent)
        _sync_directory(staged.parent)
        _retire_completed_stages(inbox, photo, expected_sha256)
        return dict(
            info, publication="published", members=results, destination_hashes_verified=True
        )
