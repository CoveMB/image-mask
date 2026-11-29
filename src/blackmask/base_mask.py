"""An independently selected, hash-bound base for later appearance work."""

import json
import os
import stat
from pathlib import Path
from typing import Any

from .background import DEFAULT_BACKGROUND
from .project import (
    ProjectError,
    _asset,
    _atomic_json,
    _directory,
    _json_bytes,
    _read_json,
    _root,
    _validation_scope,
    capture_sha256,
    check_space,
    digest,
    project_lock,
    read_project,
    read_revision,
)

BASE_MASK = "collection-base-mask.json"


def _manifest_hash(project: Path, revision: str) -> str:
    return digest(_asset(project, f"revisions/{revision}/manifest.json").read_bytes())


def _unchanged_appearance(manifest: dict[str, Any]) -> bool:
    background = manifest.get("background", {}).get("settings", DEFAULT_BACKGROUND)
    if background not in (DEFAULT_BACKGROUND, {"color_srgb": "#000000", "variation": 0.0}):
        return False
    for record in manifest.values():
        if isinstance(record, dict) and (
            record.get("enabled") is True
            or (
                isinstance(record.get("settings"), dict)
                and record["settings"].get("enabled") is True
            )
        ):
            return False
    return True


def _matte_assets(manifest: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    if (
        manifest["kind"] not in {"matte", "repair", "effects"}
        or manifest.get("final_acceptable") is not True
    ):
        raise ProjectError("Select a complete saved mask revision")
    return manifest["assets"]["base_alpha16.png"], manifest["assets"]["foreground_rgb16.tif"]


def _effects_free(
    project: Path, manifest: dict[str, Any], explicit: str | None
) -> dict[str, str] | None:
    assets = _matte_assets(manifest)
    current = (
        read_revision(project, explicit, manifest["developed_id"])
        if explicit is not None
        else manifest
    )
    visited: set[str] = set()
    while current["revision"] not in visited and current["kind"] != "prepare":
        revision = current["revision"]
        if _matte_assets(current) == assets and _unchanged_appearance(current):
            return {
                "revision": revision,
                "revision_manifest_sha256": _manifest_hash(project, revision),
            }
        parent = current.get("parent")
        if explicit is not None or parent is None:
            break
        visited.add(revision)
        current = read_revision(project, parent, manifest["developed_id"])
    if explicit is not None:
        raise ProjectError(
            "Effects-free revision does not preserve the selected native mask and foreground"
        )
    return None


def describe_base_mask(
    project: Path, revision: str, manifest_sha256: str, *, effects_free_revision: str | None = None
) -> dict[str, Any]:
    """Validate the selected matte and its immutable operands without changing any pointers."""
    with _validation_scope():
        state = read_project(project)
        source = _read_json(project, "source.json")
        manifest = read_revision(project, revision, state["developed_id"])
        if _manifest_hash(project, revision) != manifest_sha256:
            raise ProjectError("Selected base manifest changed; verify the selection again")
        alpha, foreground = _matte_assets(manifest)
        metadata = source["metadata"]
        return {
            "schema_version": 1,
            "kind": "collection-base-mask",
            "capture_sha256": capture_sha256(source),
            "working_source_sha256": source["source_sha256"],
            "developed_id": state["developed_id"],
            "dimensions_wh": [metadata["width"], metadata["height"]],
            "revision": revision,
            "revision_manifest_sha256": manifest_sha256,
            "alpha16": alpha,
            "foreground_rgb16": foreground,
            "effects_free": _effects_free(project, manifest, effects_free_revision),
        }


def _read_base_bytes(project: Path) -> bytes:
    with _directory(project) as parent:
        descriptor = os.open(BASE_MASK, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with open(descriptor, "rb", closefd=True) as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 16384:
                raise ProjectError("Invalid collection base-mask record file")
            data = stream.read(16385)
    if len(data) > 16384:
        raise ProjectError("Collection base-mask record exceeds its size limit")
    return data


def _validate_base_bytes(project: Path, data: bytes) -> dict[str, Any]:
    try:
        record = json.loads(data)
        effects_free = record["effects_free"]
        current = describe_base_mask(
            project,
            record["revision"],
            record["revision_manifest_sha256"],
            effects_free_revision=effects_free["revision"] if effects_free is not None else None,
        )
        if _json_bytes(current) != _json_bytes(record):
            raise ProjectError("Collection base-mask identity or operands changed")
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ProjectError(f"Invalid collection base-mask record: {error}") from error
    return current


def read_base_mask(project: Path) -> dict[str, Any]:
    project = _root(project)
    data = _read_base_bytes(project)
    return {**_validate_base_bytes(project, data), "record_sha256": digest(data)}


def select_base_mask(
    project: Path,
    revision: str,
    manifest_sha256: str,
    *,
    expected_record_sha256: str | None = None,
    effects_free_revision: str | None = None,
) -> dict[str, Any]:
    project = _root(project)
    with project_lock(project):
        if "library" not in _read_json(project, "source.json"):
            raise ProjectError("Record the base on a managed photo project")
        try:
            prior = _read_base_bytes(project)
        except FileNotFoundError:
            prior = None
        if prior is not None:
            _validate_base_bytes(project, prior)
        selected = describe_base_mask(
            project, revision, manifest_sha256, effects_free_revision=effects_free_revision
        )
        if prior is not None and _json_bytes(selected) == _json_bytes(json.loads(prior)):
            return {**selected, "record_sha256": digest(prior)}
        if (digest(prior) if prior is not None else None) != expected_record_sha256:
            raise ProjectError(
                "Base selection changed; verify and supply its current record SHA-256"
            )
        check_space(project, 1024**2)

        def recheck() -> None:
            try:
                observed = _read_base_bytes(project)
            except FileNotFoundError:
                observed = None
            if observed != prior or selected != describe_base_mask(
                project, revision, manifest_sha256, effects_free_revision=effects_free_revision
            ):
                raise ProjectError("Base selection inputs changed during publication")

        _atomic_json(
            project / BASE_MASK,
            selected,
            replace_existing=prior is not None,
            validate_before_replace=recheck,
        )
        return {**selected, "record_sha256": digest(_json_bytes(selected))}
