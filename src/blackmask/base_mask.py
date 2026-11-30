"""An independently selected, hash-bound base for later appearance work."""

import json
import os
import shutil
import stat
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .library import StorageConfig

from .background import DEFAULT_BACKGROUND
from .project import (
    ProjectError,
    _asset,
    _atomic_json,
    _directory,
    _json_bytes,
    _private_temporary_directory,
    _publish_new_directory,
    _read_json,
    _regular_file_details,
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


def ensure_base_previews(
    project: Path, selected: dict[str, Any], *, temporary_parent: Path | None = None
) -> Path:
    """Keep the source, neutral mask-on-black and same-scale pair together for the selected base."""
    from PIL import Image, ImageDraw

    from .export import render_black, saved_layers
    from .ingest import srgb_profile
    from .pixel_math import result_rgb8
    from .presentations import read_member_placement
    from .project import _sync_directory, _validate_assets

    views = project / "previews"
    binding = {
        key: selected[key]
        for key in (
            "capture_sha256",
            "working_source_sha256",
            "developed_id",
            "revision",
            "revision_manifest_sha256",
            "alpha16",
            "foreground_rgb16",
        )
    }
    names = ("source.png", "selected-mask.png", "source-and-selected-mask.png")
    placement = read_member_placement(project)
    transform = placement.record() if placement else None
    target = views / digest(_json_bytes({"binding": binding, "placement": transform}))
    for candidate in (views, target):
        if os.path.lexists(candidate / "pair.json"):
            receipt = _read_json(candidate, "pair.json")
            if receipt.get("binding") == binding and receipt.get("placement") == transform:
                files = receipt.get("files")
                if (
                    not isinstance(files, dict)
                    or set(files) != set(names)
                    or any(_regular_file_details(candidate, n)["sha256"] != files[n] for n in names)
                ):
                    raise ProjectError("Selected base preview files disagree with their receipt")
                return candidate
            if candidate == target:
                raise ProjectError(
                    "A different preview set occupies this selected base's destination"
                )
    with _directory(views, create=True):
        pass
    with _validation_scope():
        state = read_project(project)
        master, _ = _validate_assets(project, state)
        foreground, alpha, _ = saved_layers(
            project, selected["revision"], state["developed_id"], effects_off=True
        )
        check_space(project, master.nbytes * 5 + 8 * 1024**2)
        if placement:
            placement.layout(alpha)
        panels = []
        for values in (master, render_black(foreground, alpha)):
            panel = Image.fromarray(result_rgb8(values))
            if placement:
                placed = Image.new("RGB", placement.output_dimensions_wh)
                placed.paste(panel, placement.translation_xy)
                panel = placed
            panel.thumbnail((1120, 1120), Image.Resampling.LANCZOS)
            panels.append(panel)
    width, height = panels[0].size
    sheet = Image.new("RGB", (2 * width + 12, height + 32), "#171717")
    labels = ImageDraw.Draw(sheet)
    for x, panel, label in zip(
        (0, width + 12), panels, ("Source", "Selected mask on black"), strict=True
    ):
        sheet.paste(panel, (x, 32))
        labels.text((x + 3, 8), label, fill="white")
    scratch = views if temporary_parent is None else _root(temporary_parent)
    stage = _private_temporary_directory(scratch, ".pair-")
    try:
        for name, image in zip(names, (*panels, sheet), strict=True):
            with (stage / name).open("xb") as stream:
                image.save(stream, format="PNG", icc_profile=srgb_profile())
                stream.flush()
                os.fsync(stream.fileno())
        _atomic_json(
            stage / "pair.json",
            {
                "binding": binding,
                "placement": transform,
                "native_wh": selected["dimensions_wh"],
                "preview_wh": [width, height],
                "photo_rectangles": [
                    [0, 32, width, 32 + height],
                    [width + 12, 32, 2 * width + 12, 32 + height],
                ],
                "effect_view": "mask on black with appearance effects off",
                "files": {n: _regular_file_details(stage, n)["sha256"] for n in names},
            },
            replace_existing=False,
        )
        _sync_directory(stage)
        _publish_new_directory(stage, target)
    except BaseException as error:
        try:
            shutil.rmtree(stage)
        except FileNotFoundError:
            pass
        except OSError as cleanup_error:
            error.add_note(f"Unpublished preview stage retained at {stage}: {cleanup_error}")
        raise
    _sync_directory(views)
    if scratch != views:
        _sync_directory(scratch)
    return target


def select_base_mask(
    project: Path,
    revision: str,
    manifest_sha256: str,
    *,
    expected_record_sha256: str | None = None,
    effects_free_revision: str | None = None,
    storage_config: "StorageConfig | None" = None,
) -> dict[str, Any]:
    from .collection_context import validate_edit_target

    project = _root(project)
    validate_edit_target(project, storage_config)
    member = _read_json(project, "source.json").get("member")
    if member and member["kind"] != "bases":
        raise ProjectError("Use base-save to create a registered base from this working project")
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
            if _read_json(project, "source.json").get("member", {}).get("kind") == "bases":
                ensure_base_previews(project, selected)
            return {**selected, "record_sha256": digest(prior)}
        if os.path.lexists(project / "member-placement.json"):
            raise ProjectError("Create a new centered base to bind its placement to another mask")
        if (digest(prior) if prior is not None else None) != expected_record_sha256:
            raise ProjectError(
                "Base selection changed; verify and supply its current record SHA-256"
            )
        check_space(project, 1024**2)
        if _read_json(project, "source.json").get("member", {}).get("kind") == "bases":
            ensure_base_previews(project, selected)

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
