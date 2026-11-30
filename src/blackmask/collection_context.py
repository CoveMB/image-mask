"""Route ordinary work in this collection to its explicitly bound Library."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from .project import ProjectError, _read_json, _regular_file_details, capture_sha256

if TYPE_CHECKING:
    from .library import StorageConfig


def workspace_binding() -> tuple[Path, StorageConfig] | None:
    from .library import load_storage_config

    checkout = Path(__file__).resolve().parents[2]
    binding = checkout / "config/storage.local.toml"
    if not (checkout / "pyproject.toml").is_file() or not os.path.lexists(binding):
        return None
    return checkout, load_storage_config(binding)


def known_capture(config: StorageConfig, sha256: str) -> Path | None:
    from .members import primary_member

    photos = config.destination / "Photos"
    if not photos.is_dir():
        return None
    candidates = list(photos.glob("P" + sha256[:12] + "_*"))
    if not candidates:
        return None
    if len(candidates) != 1:
        raise ProjectError("Ambiguous photo prefix in the bound collection")
    member = primary_member(candidates[0])
    if capture_sha256(_read_json(member, "source.json")) != sha256:
        raise ProjectError("Capture hash prefix collides in the bound collection")
    return member


def _bound_claim(config: StorageConfig, source_hash: str) -> Path | None:
    from .library import _check_import_locations, _read_import

    owner = known_capture(config, source_hash)
    if owner is not None:
        return owner
    directory = config.destination / "Inbox/.imports" / ("P" + source_hash[:12])
    if not os.path.lexists(directory):
        return None
    record = _read_import(directory)
    if record["source_sha256"] != source_hash:
        raise ProjectError("Bound Library import ID prefix collision; originals preserved")
    _check_import_locations(config, directory, record)
    return directory / "import.json"


def selected_config(
    path: Path | None, *, experiment: bool, target: Path | None, collection_command: bool
) -> StorageConfig | None:
    from .library import load_storage_config

    config = load_storage_config(path) if path else None
    if config is not None and experiment:
        return replace(config, experiment=True)
    binding = workspace_binding()
    if binding:
        checkout, bound = binding
        inside = target is not None and (
            target.absolute().is_relative_to(checkout)
            or target.absolute().is_relative_to(bound.destination)
        )
        if (
            config
            and config.destination != bound.destination
            and (config.destination.is_relative_to(checkout) or inside)
            and not experiment
        ):
            raise ProjectError(
                "This workspace has a bound Library; use --experiment for an isolated configuration"
            )
        if config is None and (inside or collection_command or experiment):
            config = bound
    return replace(config, experiment=experiment) if config is not None else None


def check_standalone(project: Path, source_hash: str, *, experiment: bool) -> None:
    binding = workspace_binding()
    if binding is None:
        return
    checkout, bound = binding
    project = project.absolute()
    if project.is_relative_to(bound.destination):
        raise ProjectError("An unregistered standalone cannot occupy the collection Library")
    if experiment:
        return
    claim = _bound_claim(bound, source_hash)
    if claim is not None:
        raise ProjectError(
            f"The bound Library already owns or has reserved this capture: {claim}. "
            "Open or resume it there, or choose --experiment for an isolated copy"
        )
    if project.is_relative_to(checkout):
        raise ProjectError(
            "Save collection work in the configured Library; standalone work requires --experiment"
        )


def check_creation(source: Path, project: Path, *, experiment: bool) -> None:
    if workspace_binding() is not None:
        check_standalone(
            project,
            _regular_file_details(source.parent, source.name)["sha256"],
            experiment=experiment,
        )


def check_capture_destination(config: StorageConfig, capture_hash: str) -> None:
    """A different config cannot acquire an existing collection capture by changing roots."""
    if config.experiment:
        return
    binding = workspace_binding()
    if (
        binding
        and config.destination != binding[1].destination
        and (
            config.destination.is_relative_to(binding[0])
            or _bound_claim(binding[1], capture_hash) is not None
        )
    ):
        raise ProjectError(
            "The bound Library already owns or has reserved this capture. "
            "Open or resume it there, or choose --experiment for an isolated copy"
        )


def validate_edit_target(project: Path, config: StorageConfig | None = None) -> None:
    """Validate older project-only editing APIs against the owning photo at their actual path."""
    from .library import StorageConfig, validate_library_project

    if config is None:
        source = _read_json(project, "source.json")
        if "library" in source:
            parent = project.parent.parent if source.get("schema_version") == 4 else project.parent
            if parent.parent.name == "Photos":
                config = StorageConfig(parent.parent.parent)
    validate_library_project(project, config)
