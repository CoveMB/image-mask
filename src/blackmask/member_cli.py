"""Command-line controls for named photo bases, projects and reviewed copies."""

import argparse
import os
from pathlib import Path
from typing import Any

from . import members
from .layout_migration import stage_photo
from .library import StorageConfig
from .project import ProjectError, _read_json, _regular_file_details, _root, capture_sha256


def add_commands(commands: Any) -> set[str]:
    names = {
        "members",
        "base-save",
        "branch",
        "feature",
        "member-resume",
        "layout-inspect",
        "layout-stage",
        "library-audit",
    }
    listing = commands.add_parser(
        "members", help="List the named bases and editable projects of a photo"
    )
    listing.add_argument("photo", type=Path)
    for verb, help_text in (
        ("base-save", "Save a named editable base"),
        ("branch", "Start an independent named project"),
    ):
        p = commands.add_parser(verb, help=help_text)
        p.add_argument("project", type=Path)
        p.add_argument("name")
        p.add_argument("--revision")
        p.add_argument("--manifest-sha256")
        if verb == "base-save":
            p.add_argument(
                "--center", action="store_true", help="Center the occupied mask at native scale"
            )
            p.add_argument("--expected-record-sha256")
            p.add_argument("--effects-free-revision")
    p = commands.add_parser(
        "feature", help="Use this named member in the photo's current Results view"
    )
    p.add_argument("project", type=Path)
    p = commands.add_parser(
        "member-resume", help="Resume a saved member publication for this photo"
    )
    p.add_argument("photo", type=Path)
    for verb in ("layout-inspect", "layout-stage"):
        p = commands.add_parser(
            verb,
            help="Verify a reviewed photo file map"
            if verb == "layout-inspect"
            else "Build and verify the photo in a separate configured Library",
        )
        p.add_argument("proposal", type=Path)
        p.add_argument("--inputs", type=Path, required=True)
        p.add_argument("--sha256", required=True)
    p = commands.add_parser(
        "library-audit",
        help="Inspect configured ownership, loose images, and explicitly selected old work roots",
    )
    p.add_argument("--scan", type=Path, action="append", default=[])
    return names


def _selected_photo(config: StorageConfig, path: Path) -> Path:
    path = _root(path)
    if path.parent != config.destination / "Photos":
        loc = members.member_location(path, config)
        if not loc:
            raise ProjectError(
                "Select a registered member or frozen photo in the configured Library"
            )
        path = loc[0]
    return path


def _is_operation_snapshot(member: Path, directory: Path) -> bool:
    parts = directory.relative_to(member).parts
    return (
        len(parts) == 3
        and parts[0] == "requests"
        and parts[1].startswith("matte-")
        and parts[2] == "inputs"
    ) or (len(parts) == 2 and parts[0] == "recovery" and parts[1].startswith("restore-"))


def audit_layout(config: StorageConfig, roots: list[Path]) -> dict[str, Any]:
    from .collection_context import workspace_binding

    issues = []
    owners = {}
    final_views: set[Path] = set()
    image_types = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".npy"}
    count = 0
    photos = _root(config.destination / "Photos")
    for photo in sorted(photos.iterdir()):
        if photo.name == ".DS_Store" and photo.is_file() and not photo.is_symlink():
            continue
        try:
            p = members.primary_member(photo)
            source = _read_json(p, "source.json")
            capture = capture_sha256(source)
            if capture in owners:
                issues.append({"path": str(photo), "reason": "duplicate_capture_owner"})
            owners[capture] = photo.name
            for item in photo.iterdir():
                if item.suffix.casefold() in image_types:
                    issues.append({"path": str(item), "reason": "loose_photo_asset"})
            if p == photo / "project":
                issues.append({"path": str(p), "reason": "legacy_single_project"})
                continue
            reg = members.photo_registry(photo)
            keys = {(e["kind"], e["name"]) for e in reg["members"]}
            for k, n in sorted(keys):
                member = photo / k / n
                members.member_location(member, config)
                count += 1
                for directory, children, files in os.walk(member, followlinks=False):
                    work = Path(directory)
                    children[:] = [
                        c
                        for c in children
                        if c
                        not in {
                            "assets",
                            "revisions",
                            "history",
                            "provenance",
                            "exports",
                            "previews",
                            "tiles",
                        }
                        and not (work / c).is_symlink()
                    ]
                    if (
                        work != member
                        and {"source.json", "state.json"}.issubset(files)
                        and not _is_operation_snapshot(member, work)
                    ):
                        issues.append({"path": str(work), "reason": "nested_unregistered_project"})
                        children.clear()
                if k == "projects":
                    for registration in (member / "finals").glob("*.json"):
                        target = (
                            config.destination
                            / "Results Preview"
                            / photo.name
                            / k
                            / n
                            / (registration.stem + ".png")
                        )
                        final_views.add(target)
                        try:
                            record = _read_json(registration.parent, registration.name)
                        except ProjectError as exc:
                            issues.append(
                                {
                                    "path": str(registration),
                                    "reason": "invalid_final_registration",
                                    "detail": str(exc),
                                }
                            )
                            continue
                        try:
                            if (
                                record.get("kind") != "accepted-project-final"
                                or record.get("capture_sha256") != capture
                                or record.get("project") != n
                                or _regular_file_details(target.parent, target.name)["sha256"]
                                != record.get("png_sha256")
                            ):
                                raise ProjectError("Final identity or PNG differs")
                        except (ValueError, OSError) as exc:
                            issues.append(
                                {
                                    "path": str(target),
                                    "reason": "missing_or_changed_final_preview",
                                    "detail": str(exc),
                                }
                            )
            for kind in members.KINDS:
                group = photo / kind
                if group.exists():
                    for child in _root(group).iterdir():
                        if (kind, child.name) not in keys and child.name != ".DS_Store":
                            issues.append({"path": str(child), "reason": "unregistered_member"})
            for name, reason in (
                ("project", "retained_legacy_project"),
                (members.PUBLICATION, "pending_member"),
            ):
                if os.path.lexists(photo / name):
                    issues.append({"path": str(photo / name), "reason": reason})
        except (ValueError, OSError) as exc:
            issues.append({"path": str(photo), "reason": str(exc)})
    binding = workspace_binding()
    if not roots and binding and binding[1].destination == config.destination:
        local = binding[0] / "local"
        if os.path.lexists(local):
            roots = [local]
    for root in roots:
        root = _root(root)
        for directory, children, files in os.walk(root, followlinks=False):
            path = Path(directory)
            children[:] = [
                c
                for c in children
                if c not in {".git", "recovery", "models", "evidence", "__pycache__"}
                and not (path / c).is_symlink()
            ]
            if "state.json" in files and "source.json" in files:
                try:
                    owner = owners.get(capture_sha256(_read_json(path, "source.json")))
                    if owner:
                        issues.append(
                            {
                                "path": str(path),
                                "reason": "standalone_collection_member",
                                "photo": owner,
                            }
                        )
                except ValueError as exc:
                    issues.append({"path": str(path), "reason": str(exc)})
                children[:] = []
            if path == root:
                for n in files:
                    if Path(n).suffix.casefold() in image_types:
                        issues.append({"path": str(path / n), "reason": "loose_image_or_mask_data"})
    gallery = config.destination / "Results Preview"
    for image in gallery.iterdir():
        if image.suffix.casefold() in image_types:
            issues.append({"path": str(image), "reason": "unfiled_legacy_gallery"})
    for image in gallery.glob("*/projects/*/*.png"):
        if image not in final_views:
            issues.append({"path": str(image), "reason": "unregistered_final_preview"})
    return {
        "status": "attention" if issues else "clean",
        "photos": len(owners),
        "members": count,
        "findings": issues,
    }


def run(a: argparse.Namespace, config: StorageConfig | None) -> dict[str, Any]:
    if config is None:
        raise ProjectError("Select the configured Library with --config")
    if a.command == "members":
        return members.photo_registry(_selected_photo(config, a.photo))
    if a.command == "member-resume":
        return {"project": str(members.resume_member(_selected_photo(config, a.photo), config))}
    if a.command == "library-audit":
        return audit_layout(config, a.scan)
    if a.command.startswith("layout-"):
        return stage_photo(
            config, a.inputs, a.proposal, a.sha256, dry_run=a.command == "layout-inspect"
        )
    if a.command == "feature":
        return members.set_featured(config, a.project)
    if a.command == "branch":
        return {
            "project": str(
                members.fork_member(
                    config,
                    a.project,
                    "projects",
                    a.name,
                    revision=a.revision,
                    manifest_sha256=a.manifest_sha256,
                )
            )
        }
    if not a.revision or not a.manifest_sha256:
        raise ProjectError("A base needs --revision and --manifest-sha256")
    base, pin = members.save_named_base(
        config,
        a.project,
        a.name,
        a.revision,
        a.manifest_sha256,
        centered=a.center,
        expected_record_sha256=a.expected_record_sha256,
        effects_free_revision=a.effects_free_revision,
    )
    return {"base": str(base), "selection": pin}
