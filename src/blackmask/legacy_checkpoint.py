"""Import a verified, self-contained pre-Stars effects revision into a new project.

The old approval and all old revisions remain historical evidence. A checkpoint is
an effects root with a distinct native identity. Ordinary effects edges still have
to validate their parents, including the first Stars operation on a checkpoint.
"""

import hashlib
import inspect
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from .adoption import _copy_file, _tree, _tree_hash, _tree_signature
from .assets import _checksum
from .project import (
    ProjectError,
    _asset,
    _json_bytes,
    _private_temporary_directory,
    _publish_new_directory,
    _root,
    _sync_directory,
    _validation_scope,
    check_space,
    digest,
    project_writer_busy,
    read_project,
    read_revision,
)
from .stars_store import parse_stars_json

READER_COMMIT = "5c278532938f7e851f7e38cfbdf4e99b8f9e88bc"
# SHA256 of the sorted {basename: SHA256(bytes)} map for the 38 committed .py files.
_READER_SHA256 = "dae788b286b6bac3d6595fbc8ce1a6662719d5c5b81eea9d6cc8090bfc0f7d53"
_HISTORY = Path("history/pre-stars")
_RECEIPT = "acceptance.json"
_PLACEMENT = "placement.json"
_TIFF = "result_rgb16.tif"
_PNG = "result_RGB8_VIEW.png"
_PROOF = "checkpoint.json"
_POINTERS = ("working_revision", "accepted_revision", "latest_result_revision")
_PIXELS = {"native_rgb16", "centered_rgb16", "centered_rgb8"}
# A native edit must exercise the ordinary reader before its verification report
# can exist. Only the import's own unpublished, private copies can enter this scope.
_PROVING = ContextVar[tuple[Path, ...]]("pre_stars_checkpoint_trial", default=())
_ENVELOPE = {
    "schema_version",
    "kind",
    "developed_id",
    "base_revision",
    "inputs_digest",
    "scope_xyxy",
    "candidate_comparison",
}
_LEGACY_MANIFEST_FIELDS = {
    "assets",
    "files",
    "complete",
    "compositing",
    "context_xyxy",
    "developed_id",
    "draft_digest",
    "effects_reuse",
    "final_acceptable",
    "foreground_asset",
    "inputs_digest",
    "kind",
    "model",
    "model_view_precision_bits",
    "output_precision_bits",
    "parent",
    "parent_manifest_sha256",
    "reused",
    "revision",
    "schema_version",
    "scope_xyxy",
    "status",
    "color_cleanup",
    "shading",
    "local_exposure",
    "local_sharpening",
    "local_tone_curve",
    "local_texture",
    "shadow_fade",
    "spatial_fade",
    "background",
    "background_light",
    "background_pattern",
    "mist",
    "cloud",
}


def _json(path: Path) -> dict[str, Any]:
    return parse_stars_json(path.read_bytes(), bounded=False)


def _hash(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def _revision(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"rev-[0-9]{3,}", value) is not None


def has_checkpoint_history(project: Path) -> bool:
    if os.path.lexists(project / _HISTORY):
        return True
    revisions = project / "revisions"
    # Checkpoint import moves all older revisions into history and starts above
    # rev-001. Its oldest native manifest still identifies the bound proof if
    # the historical directory and local proof file have both disappeared.
    if (revisions / "rev-001").is_dir():
        return False
    oldest = min(
        (path for path in revisions.iterdir() if _revision(path.name)),
        key=lambda path: int(path.name[4:]),
        default=None,
    )
    if oldest is None:
        return False
    if os.path.lexists(oldest / _PROOF):
        return True
    try:
        files = _json(_asset(oldest, "manifest.json")).get("files")
    except (OSError, ProjectError):
        # A trimmed ordinary project can lack an identifiable checkpoint root.
        return False
    return isinstance(files, dict) and _PROOF in files


def _reject_stars(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if any(part == "stars" or part.startswith("stars_") for part in key.lower().split("/")):
                raise ProjectError("Stars evidence cannot enter a pre-Stars checkpoint")
            _reject_stars(item)
    elif isinstance(value, list):
        for item in value:
            _reject_stars(item)


def _bound_document(directory: Path, name: str, hashes: dict[str, str]) -> dict[str, Any]:
    try:
        raw = _asset(directory, name).read_bytes()
    except OSError as error:
        raise ProjectError(f"Historical checkpoint evidence is unreadable: {name}") from error
    if digest(raw) != hashes.get(name):
        raise ProjectError(f"Historical checkpoint evidence differs: {name}")
    return parse_stars_json(raw, bounded=False)


def _historical_inputs(directory: Path, original: dict[str, Any], source: dict[str, Any]) -> None:
    """Accept the known pre-Stars effects writer with direct operands and no external locks."""
    from .effects import effects_stale
    from .stars_store import validate_stars_bindings

    _reject_stars(original)
    validate_stars_bindings(directory, original)
    if original.keys() - _LEGACY_MANIFEST_FIELDS:
        raise ProjectError("Unrecognized historical manifest fields cannot be checkpointed")
    files = original["files"]
    request = _bound_document(directory, "request.json", files)
    saved = _bound_document(directory, "inputs/effects.json", files)
    result = _bound_document(directory, "result.json", files)
    guides = _bound_document(directory, "guides.json", files)
    old_state = _bound_document(directory, "inputs/state.json", files)
    old_source = _bound_document(directory, "inputs/source.json", files)
    for document in (request, saved, result):
        _reject_stars(document)
    for role in ("recipe.toml", "inputs/recipe.toml"):
        raw = _asset(directory, role).read_bytes()
        if digest(raw) != files[role]:
            raise ProjectError("Historical recipe binding differs")
        _reject_stars(tomllib.loads(raw.decode()))
    # The retained operation may be different from the name of the final look.
    # Both known writers retain complete settings and all native raster dependencies.
    controls = set(request) - _ENVELOPE
    reuse = original["effects_reuse"]
    omitted = {"base_revision", "inputs_digest"}
    if "cloud" in controls:
        # The historical Cloud writer deliberately excluded this non-pixel choice
        # from reuse identity; the separately hashed full request still retains it.
        omitted.add("candidate_comparison")
        cloud = request["cloud"]
        if (
            cloud.get("action") != "apply"
            or cloud["settings"] != original["cloud"]["settings"]
            or cloud["area"] != _bound_document(directory, "cloud/area.json", files)
        ):
            raise ProjectError("Historical Cloud request differs from the saved editable controls")
    elif "background_light" in controls:
        from .background_light import normalized_background_light

        metadata = source["metadata"]
        light = normalized_background_light(
            request["background_light"], metadata["width"], metadata["height"]
        )
        if light != original["background_light"]["settings"]:
            raise ProjectError("Historical light request differs from the saved editable controls")
    if (
        original.get("kind") != "effects"
        or original.get("complete") is not True
        or original.get("final_acceptable") is not True
        or effects_stale(original)
        or original.get("schema_version") != (3 if "cloud" in original else 2)
        or not _revision(original.get("parent"))
        or not _hash(original.get("parent_manifest_sha256"))
        or request.get("schema_version") != 2
        or request.get("kind") != "effects"
        or type(request.get("candidate_comparison")) != bool
        or not _ENVELOPE <= request.keys()
        or controls not in ({"background_light"}, {"cloud"})
        or request["developed_id"] != original["developed_id"]
        or request["base_revision"] != original["parent"]
        or request["inputs_digest"] != original["inputs_digest"]
        or request["scope_xyxy"] != original["scope_xyxy"]
        or old_state["working_revision"] != original["parent"]
        or old_state["developed_id"] != original["developed_id"]
        or old_source != source
        or old_source["developed_id"] != original["developed_id"]
        or reuse["inputs"]["source"] != files["inputs/source.json"]
        or saved["inputs"]["locks"]
        or reuse["inputs"]["locks"]
        or any(region.get("role") == "lock" for region in guides["regions"])
        or saved["request"] != {k: v for k, v in request.items() if k not in omitted}
        or any(saved[k] != reuse[k] for k in ("schema_version", "request", "inputs", "execution"))
        or result["effects_reuse"] != reuse
        or any(result[k] != original[k] for k in ("kind", "parent", "revision", "developed_id"))
    ):
        raise ProjectError("Incomplete or ambiguous pre-Stars checkpoint inputs")


def _delivery(directory: Path, old: dict[str, Any], receipt_sha256: str) -> dict[str, Any]:
    """Bind the independent acceptance receipt to native revision and unit-scale registration."""
    receipt = _bound_document(directory, _RECEIPT, {_RECEIPT: receipt_sha256})
    placement_hash = receipt.get("placement_sha256")
    files = receipt.get("files_sha256")
    approval_time = receipt.get("approval_recorded_at")
    look = receipt.get("look")
    size = receipt.get("output_dimensions_wh")
    if (
        receipt.get("kind") != "local presentation approval"
        or receipt.get("status") != "accepted"
        or not isinstance(approval_time, str)
        or not approval_time
        or receipt.get("placement_file") != _PLACEMENT
        or receipt.get("source_revision") != old["revision"]
        or not _hash(receipt.get("source_revision_manifest_sha256"))
        or not _hash(placement_hash)
        or not isinstance(files, dict)
        or set(files) != {_TIFF, _PNG}
        or not all(map(_hash, files.values()))
        or not isinstance(look, str)
        or not look
        or not isinstance(size, list)
        or len(size) != 2
        or any(type(v) != int or v <= 0 for v in size)
    ):
        raise ProjectError("Invalid historical acceptance receipt")
    placement = _bound_document(directory, _PLACEMENT, {_PLACEMENT: receipt["placement_sha256"]})
    xy = placement.get("source_to_output_translation_xy_px")
    scale = placement.get("scale")
    if (
        placement.get("draft_revision") != old["revision"]
        or placement.get("source_revision") != old["parent"]
        or placement.get("look") != look
        or placement.get("revision_manifest_sha256") != receipt["source_revision_manifest_sha256"]
        or placement.get("files_sha256") != files
        or type(scale) not in (int, float)
        or scale != 1
        or not isinstance(xy, list)
        or len(xy) != 2
        or any(type(v) not in (int, float) or not math.isfinite(v) for v in xy)
        or placement.get("output_dimensions_wh") != size
        or any(type(v) != int for v in placement["output_dimensions_wh"])
    ):
        raise ProjectError("Unsupported or conflicting historical presentation registration")
    return placement


def _native_documents(
    old_directory: Path, old: dict[str, Any], revision: str, proof: dict[str, Any]
) -> dict[str, bytes]:
    result = _bound_document(old_directory, "result.json", old["files"])
    review = _bound_document(old_directory, "review/manifest.json", old["files"])
    if (
        review.get("revision") != old["revision"]
        or review.get("developed_id") != old["developed_id"]
    ):
        raise ProjectError("Historical review belongs to another revision")
    return {
        _PROOF: _json_bytes(proof),
        "request.json": _json_bytes(
            {
                "schema_version": 1,
                "kind": "pre-stars-checkpoint",
                "developed_id": old["developed_id"],
                "historical_revision": old["revision"],
                "historical_manifest_sha256": proof["historical_manifest_sha256"],
            }
        ),
        "result.json": _json_bytes(
            dict(result, revision=revision, parent=None, effects_reuse=None)
        ),
        "review/manifest.json": _json_bytes(dict(review, revision=revision)),
    }


def _native_manifest(
    old: dict[str, Any], revision: str, documents: dict[str, bytes]
) -> dict[str, Any]:
    return dict(
        old,
        revision=revision,
        parent=None,
        parent_manifest_sha256=None,
        effects_reuse=None,
        files={**old["files"], **{name: digest(raw) for name, raw in documents.items()}},
    )


def _trial_control(manifest: dict[str, Any]) -> tuple[str, str, float, float]:
    if "background_light" in manifest:
        effect, setting = "background_light", "brightness"
    elif "cloud" in manifest:
        effect, setting = "cloud", "amount"
    else:
        raise ProjectError("Historical checkpoint has no supported editable control")
    before = manifest[effect]["settings"][setting]
    return effect, setting, before, 0.0 if before else 0.5


def validate_checkpoint_root(project: Path, directory: Path, manifest: dict[str, Any]) -> None:
    """Validate an explicit parentless effects root against its frozen historical evidence."""
    proof = _bound_document(directory, _PROOF, manifest["files"])
    required = {
        "schema_version",
        "reader_commit",
        "historical_revision",
        "historical_manifest_sha256",
        "checkpoint_revision",
        "developed_id",
        "receipt_sha256",
        "state_sha256",
        "source_sha256",
        "pixels",
    }
    if (
        set(proof) != required
        or type(proof["schema_version"]) != int
        or proof["schema_version"] != 1
        or proof["reader_commit"] != READER_COMMIT
        or proof["developed_id"] != manifest["developed_id"]
        or not _revision(proof["historical_revision"])
        or proof["historical_revision"] == manifest["revision"]
        or proof["checkpoint_revision"] != manifest["revision"]
        or set(proof["pixels"]) != _PIXELS
        or not all(map(_hash, proof["pixels"].values()))
        or not all(
            _hash(proof[k])
            for k in (
                "state_sha256",
                "source_sha256",
                "receipt_sha256",
                "historical_manifest_sha256",
            )
        )
    ):
        raise ProjectError("Invalid pre-Stars checkpoint identity or reproduction evidence")
    history = _asset(project, str(_HISTORY))
    old_directory = _asset(history, f"revisions/{proof['historical_revision']}")
    old = _bound_document(
        old_directory, "manifest.json", {"manifest.json": proof["historical_manifest_sha256"]}
    )
    state = _bound_document(history, "state.json", {"state.json": proof["state_sha256"]})
    source = _bound_document(history, "source.json", {"source.json": proof["source_sha256"]})
    placement = _delivery(history / "delivery", old, proof["receipt_sha256"])
    if (
        old["revision"] != proof["historical_revision"]
        or old["developed_id"] != proof["developed_id"]
        or state["developed_id"] != old["developed_id"]
        or state["status"] != "accepted"
        or any(state[key] != old["revision"] for key in _POINTERS)
        or placement["revision_manifest_sha256"] != proof["historical_manifest_sha256"]
    ):
        raise ProjectError("Checkpoint historical state or accepted manifest differs")
    _historical_inputs(old_directory, old, source)
    expected = _native_manifest(
        old,
        manifest["revision"],
        _native_documents(old_directory, old, manifest["revision"], proof),
    )
    if _json_bytes(expected) != _json_bytes(manifest):
        raise ProjectError("Checkpoint differs from its exact derived native manifest")
    if project not in _PROVING.get():
        # Hash the actual manifest bytes so reformatting cannot impersonate the
        # exact candidate that passed the disposable edit and restore.
        verification = _json(_asset(history, "verification.json"))
        trial = verification.pop("edit_trial", None)
        effect, setting, before, after = _trial_control(manifest)
        if (
            verification
            != dict(proof, checkpoint_manifest_sha256=_checksum(directory / "manifest.json"))
            or not isinstance(trial, dict)
            or set(trial) != {"control", "before", "after", "trial_revision", "trial_native_rgb16"}
            or trial["control"] != f"{effect}.{setting}"
            or type(trial["before"]) not in (int, float)
            or trial["before"] != before
            or type(trial["after"]) not in (int, float)
            or trial["after"] != after
            or trial["trial_revision"] != f"rev-{int(manifest['revision'][4:]) + 1:03d}"
            or not _hash(trial["trial_native_rgb16"])
            or trial["trial_native_rgb16"] == proof["pixels"]["native_rgb16"]
        ):
            raise ProjectError("Incomplete native checkpoint control-edit or restore evidence")


def checkpoint_mapping(project: Path, revision: str) -> dict[str, Any]:
    """Resolve an explicit historical-to-native approval mapping, including its frozen outputs."""
    project = _root(project)
    manifest = read_revision(project, revision, _json(project / "source.json")["developed_id"])
    directory = project / "revisions" / revision
    if (
        manifest.get("kind") != "effects"
        or manifest.get("parent") is not None
        or _PROOF not in manifest["files"]
    ):
        raise ProjectError("Revision is not a verified pre-Stars checkpoint")
    proof = _bound_document(directory, _PROOF, manifest["files"])
    delivery = project / _HISTORY / "delivery"
    receipt = _bound_document(delivery, _RECEIPT, {_RECEIPT: proof["receipt_sha256"]})
    for name, expected in receipt["files_sha256"].items():
        if _checksum(_asset(delivery, name)) != expected:
            raise ProjectError("Frozen accepted presentation differs")
    return dict(proof, checkpoint_manifest_sha256=_checksum(directory / "manifest.json"))


def _replay_pixels(project, delivery):
    """Run unchanged with either engine. Never import old and new modules in the same process."""
    import hashlib
    import json
    from dataclasses import replace

    import numpy as np
    from PIL import Image

    from blackmask.cloud_store import saved_cloud
    from blackmask.effects import saved_shading, saved_spatial_fade
    from blackmask.export import read_rgb16, render_saved_result, saved_layers
    from blackmask.mist import saved_mist
    from blackmask.pixel_math import result_rgb8
    from blackmask.project import ProjectError, _validation_scope, read_project
    from blackmask.series_framing import (
        SeriesSettings,
        compute_series_layout,
        render_series,
        series_sampling_plan,
    )

    def pixels_hash(pixels):
        return hashlib.sha256(memoryview(np.ascontiguousarray(pixels)).cast("B")).hexdigest()

    placement = json.loads((delivery / "placement.json").read_bytes())
    with _validation_scope():
        state = read_project(project)
        revision, developed = state["working_revision"], state["developed_id"]
        native = pixels_hash(render_saved_result(project, revision, developed))
        foreground, alpha, manifest = saved_layers(project, revision, developed)
        weight, opacity = saved_shading(project, revision, alpha, manifest)
        spatial = saved_spatial_fade(project, revision, alpha, manifest)
        directory = project / "revisions" / revision
        width, height = placement["output_dimensions_wh"]
        layout = compute_series_layout(
            alpha, SeriesSettings(output_width_px=width, output_height_px=height)
        )
        dx, dy = map(float, placement["source_to_output_translation_xy_px"])
        x0, y0, x1, y1 = layout.subject_bounds_xyxy
        bounds = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)
        margins = (bounds[0], width - bounds[2], bounds[1], height - bounds[3])
        plan = series_sampling_plan(
            replace(
                layout,
                scale=1.0,
                translation_xy=(dx, dy),
                transformed_subject_bounds_xyxy=bounds,
                geometric_margins_lrtb_px=margins,
            )
        )
        backdrop = np.empty((height, width), dtype=bool)
        centered = render_series(
            foreground,
            alpha,
            plan,
            weight16=weight,
            opacity=opacity,
            spatial_fade=spatial,
            background_settings=manifest.get("background", {}).get("settings"),
            background_light_settings=manifest.get("background_light", {}).get("settings"),
            background_pattern_settings=manifest.get("background_pattern", {}).get("settings"),
            mist=saved_mist(project, directory, manifest),
            cloud=saved_cloud(project, directory, manifest),
            backdrop_only=backdrop,
        )
        if not np.array_equal(centered, read_rgb16(delivery / "result_rgb16.tif")):
            raise ProjectError("Accepted RGB16 presentation cannot be reproduced")
        with Image.open(delivery / "result_RGB8_VIEW.png", formats=["PNG"]) as image:
            if image.mode != "RGB" or image.size != (width, height):
                raise ProjectError("Invalid accepted RGB8 presentation")
            view = result_rgb8(centered, backdrop_only=backdrop)
            if not np.array_equal(view, np.asarray(image)):
                raise ProjectError("Accepted RGB8 presentation cannot be reproduced")
        return {
            "native_rgb16": native,
            "centered_rgb16": pixels_hash(centered),
            "centered_rgb8": pixels_hash(view),
        }


def _old_engine(reader: Path, scratch: Path, project: Path, delivery: Path) -> dict[str, str]:
    # Copy only the pinned .py files. Never import supplied __pycache__, extensions,
    # startup helpers or anything from the directory containing the supplied package.
    package = scratch / "blackmask"
    package.mkdir(mode=0o700)
    hashes = {}
    for module in sorted(_root(reader / "blackmask").glob("*.py")):
        hashes[module.name] = _copy_file(module, package / module.name)
    if digest(json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()) != _READER_SHA256:
        raise ProjectError(f"Legacy reader differs from pinned commit {READER_COMMIT}")
    # Only this installed module supplies Python text. All external names are argv data.
    bootstrap = (
        "import sys,json; from pathlib import Path\nsys.path.insert(0,sys.argv[1])\n"
        + inspect.getsource(_replay_pixels)
        + "\nprint(json.dumps(_replay_pixels(Path(sys.argv[2]), Path(sys.argv[3]))))"
    )
    process = subprocess.run(
        [sys.executable, "-I", "-B", "-c", bootstrap, str(scratch), str(project), str(delivery)],
        check=False,
        cwd=scratch,
        capture_output=True,
        text=True,
    )
    if process.returncode:
        raise ProjectError(f"Historical replay failed: {process.stderr.strip().splitlines()[-1:]}")
    return json.loads(process.stdout)


def _exercise_checkpoint(project: Path, scratch: Path, expected: dict[str, str]) -> dict[str, Any]:
    """Save a changed native control, reopen, restore the original and reproduce both products."""
    import numpy as np

    from .cloud_store import read_cloud_area
    from .export import render_saved_result
    from .operations import apply_operation, draft_digest, restore_revision

    trial = scratch / "edit-trial"
    shutil.copytree(project, trial)
    with _validation_scope():
        state = read_project(trial)
        revision, developed = state["working_revision"], state["developed_id"]
        manifest = read_revision(trial, revision, developed)
        effect, setting, before, after = _trial_control(manifest)
        updated = {**manifest[effect]["settings"], setting: after}
        control = (
            {
                "action": "apply",
                "settings": updated,
                "area": read_cloud_area(trial, trial / "revisions" / revision, manifest),
            }
            if effect == "cloud"
            else updated
        )
        changed = apply_operation(
            trial,
            {
                "schema_version": 2,
                "kind": "effects",
                "base_revision": revision,
                "developed_id": developed,
                "inputs_digest": draft_digest(trial),
                "scope_xyxy": manifest["scope_xyxy"],
                "candidate_comparison": True,
                effect: control,
            },
        )
    with _validation_scope():
        edited_state = read_project(trial)
        child = edited_state["working_revision"]
        edited = read_revision(trial, child, developed)
        if (
            child == revision
            or changed["revision"] != child
            or edited_state["accepted_revision"] != revision
            or edited.get(effect, {}).get("settings", {}).get(setting) != after
            or any(
                edited["assets"][key] != manifest["assets"][key]
                for key in (
                    "base_alpha16.png",
                    "supports/protection.png",
                    "supports/lock_values16.png",
                )
            )
        ):
            raise ProjectError(
                "Disposable native control edit failed to retain editable mask and protection"
            )
        pixels = np.ascontiguousarray(render_saved_result(trial, child, developed))
        changed_hash = hashlib.sha256(memoryview(pixels).cast("B")).hexdigest()
        if changed_hash == expected["native_rgb16"]:
            raise ProjectError("Disposable native control edit did not change the rendered result")
        restore_revision(trial, revision)
    if _replay_pixels(trial, trial / _HISTORY / "delivery") != expected:
        raise ProjectError("Restored editable checkpoint differs from historical rendering")
    return {
        "control": f"{effect}.{setting}",
        "before": before,
        "after": after,
        "trial_revision": child,
        "trial_native_rgb16": changed_hash,
    }


def import_pre_stars_checkpoint(
    source_project: Path,
    destination: Path,
    *,
    receipt: Path,
    receipt_sha256: str,
    legacy_reader: Path,
) -> dict[str, Any]:
    """Publish a new standalone staging copy only after both engines and a save/restore agree."""
    source = _root(source_project)
    destination = destination.absolute()
    parent = _root(destination.parent)
    if (
        os.path.lexists(destination)
        or destination.is_relative_to(source)
        or destination.is_relative_to(receipt.parent.absolute())
        or not _hash(receipt_sha256)
        or receipt.name != _RECEIPT
        or project_writer_busy(source)
    ):
        raise ProjectError(
            "Checkpoint requires a fresh staging destination and an idle frozen source"
        )
    entries = _tree(source)
    if (
        "history" in entries
        or "viewer-draft.json" in entries
        or any(
            key.startswith(("recovery/", "exports/", "requests/", "approvals/")) for key in entries
        )
    ):
        raise ProjectError("Unsupported live or additional state in historical checkpoint source")
    state = _json(source / "state.json")
    old_id = state["accepted_revision"]
    if (
        state["status"] != "accepted"
        or not _revision(old_id)
        or any(state[k] != old_id for k in _POINTERS)
    ):
        raise ProjectError(
            "Historical checkpoint requires unambiguous working/accepted/latest pointers"
        )
    old_directory = _asset(source, f"revisions/{old_id}")
    old = _json(old_directory / "manifest.json")
    source_record = _json(source / "source.json")
    if source_record.get("schema_version") != 2 or "library" in source_record:
        raise ProjectError("Checkpoint import requires a standalone historical source")
    _historical_inputs(old_directory, old, source_record)
    if any(
        _checksum(_asset(source, name)) != old["files"][name]
        for name in ("recipe.toml", "guides.json")
    ):
        raise ProjectError("Unsettled historical recipe or guides cannot be checkpointed")
    if old["revision"] != old_id or (source / "revisions" / old["parent"]).exists():
        raise ProjectError("Historical checkpoint requires a trimmed effects edge")
    revisions = [name for name in (source / "revisions").iterdir()]
    if any(not _revision(p.name) or not p.is_dir() for p in revisions):
        raise ProjectError("Unrecognized historical revision directory")
    new_id = f"rev-{max(int(path.name[4:]) for path in revisions) + 1:03d}"
    delivery_source = _root(receipt.parent)
    placement = _delivery(delivery_source, old, receipt_sha256)
    old_hash = _checksum(old_directory / "manifest.json")
    if placement["revision_manifest_sha256"] != old_hash:
        raise ProjectError("Historical receipt does not bind this manifest")
    size = sum(info.st_size for info in entries.values()) + sum(
        (delivery_source / name).stat().st_size for name in (_RECEIPT, _PLACEMENT, _TIFF, _PNG)
    )
    check_space(parent, 3 * size + 1024**3)
    with tempfile.TemporaryDirectory(dir=parent, prefix=".checkpoint-work-") as work:
        scratch = Path(work)
        stage = _private_temporary_directory(scratch, "project-")
        _tree_hash(source, entries, copy_to=stage)
        history = stage / _HISTORY
        delivery = history / "delivery"
        delivery.mkdir(mode=0o700, parents=True)
        for name in (_RECEIPT, _PLACEMENT, _TIFF, _PNG):
            _copy_file(delivery_source / name, delivery / name)
        staged_receipt = _bound_document(delivery, _RECEIPT, {_RECEIPT: receipt_sha256})
        for name in (_TIFF, _PNG):
            if _checksum(delivery / name) != staged_receipt["files_sha256"][name]:
                raise ProjectError("Frozen presentation bytes differ from their acceptance receipt")
        _delivery(delivery, old, receipt_sha256)
        pixels = _old_engine(legacy_reader, scratch, stage, delivery)
        for name in ("source.json", "state.json", "recipe.toml", "guides.json"):
            _copy_file(stage / name, history / name)
        (stage / "revisions").rename(history / "revisions")
        (stage / "revisions").mkdir(mode=0o700)
        historical = history / "revisions" / old_id
        native = stage / "revisions" / new_id
        shutil.copytree(historical, native)
        proof = {
            "schema_version": 1,
            "reader_commit": READER_COMMIT,
            "historical_revision": old_id,
            "historical_manifest_sha256": old_hash,
            "checkpoint_revision": new_id,
            "developed_id": old["developed_id"],
            "receipt_sha256": receipt_sha256,
            "state_sha256": _checksum(history / "state.json"),
            "source_sha256": _checksum(history / "source.json"),
            "pixels": pixels,
        }
        documents = _native_documents(historical, old, new_id, proof)
        for name, raw in documents.items():
            (native / name).write_bytes(raw)
        (native / "manifest.json").write_bytes(
            _json_bytes(_native_manifest(old, new_id, documents))
        )
        (stage / "state.json").write_bytes(
            _json_bytes(dict(state, **{k: new_id for k in _POINTERS}))
        )
        token = _PROVING.set((stage, scratch / "edit-trial"))
        try:
            if _replay_pixels(stage, delivery) != pixels:
                raise ProjectError("Native checkpoint differs from verified historical replay")
            exercise = _exercise_checkpoint(stage, scratch, pixels)
        finally:
            _PROVING.reset(token)
        mapping = dict(proof, checkpoint_manifest_sha256=_checksum(native / "manifest.json"))
        (history / "verification.json").write_bytes(_json_bytes(dict(mapping, edit_trial=exercise)))
        checkpoint_mapping(stage, new_id)
        if _tree_signature(_tree(source)) != _tree_signature(entries) or project_writer_busy(
            source
        ):
            raise ProjectError("Historical checkpoint source changed before publication")
        # A valid-but-partial tree must never appear under the requested destination.
        for folder, _, files in os.walk(stage, topdown=False):
            for name in files:
                with (Path(folder) / name).open("rb") as stream:
                    os.fsync(stream.fileno())
            _sync_directory(Path(folder))
        _publish_new_directory(stage, destination)
        _sync_directory(parent)
        return mapping
