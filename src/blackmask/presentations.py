"""Accepted project deliveries, exact placement replay and rebuildable Results projections."""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
from PIL import Image

from .assets import saved_asset
from .cloud_store import saved_cloud
from .effects import effects_stale, saved_shading, saved_spatial_fade
from .export import (
    _check_flat_delivery,
    _pixel_digest,
    _tiff_pixel_digest,
    load_result_finish,
    saved_layers,
)
from .framing import validate_presentation_size
from .library import StorageConfig
from .members import check_available, member_location, member_name
from .mist import saved_mist
from .pixel_math import result_rgb8
from .previews import _publish_gallery_bytes, _read_regular
from .project import (
    ProjectError,
    _atomic_json,
    _directory,
    _json_bytes,
    _open_regular_file,
    _private_temporary_directory,
    _publish_new_directory,
    _read_json,
    _regular_file_details,
    _sync_directory,
    _validation_scope,
    capture_sha256,
    check_space,
    digest,
    project_lock,
    read_project,
    read_revision,
)
from .series_framing import (
    SeriesLayout,
    estimate_series_resources,
    nonzero_alpha_bounds,
    preflight_series_stars,
    render_series,
    series_sampling_plan,
    validate_series_cloud_work,
)
from .stars import stars_active
from .stars_store import saved_stars

TIFF = "result_rgb16.tif"
PNG = "result_RGB8_VIEW.png"
FROZEN_KIND = "frozen-placed-presentation"
_RGB8 = Literal["ordinary", "backdrop-coordinate-dither-v1"]


@dataclass(frozen=True)
class Placement:
    """Native source coordinates map to output coordinates by this integer translation."""

    output_dimensions_wh: tuple[int, int]
    translation_xy: tuple[int, int]
    rgb8_encoding: _RGB8

    def __post_init__(self) -> None:
        validate_presentation_size(self.output_dimensions_wh)
        if (
            type(self.translation_xy) is not tuple
            or len(self.translation_xy) != 2
            or any(type(n) is not int for n in self.translation_xy)
            or self.rgb8_encoding not in {"ordinary", "backdrop-coordinate-dither-v1"}
        ):
            raise ProjectError(
                "Placement requires an integer translation and known RGB8 conversion"
            )

    def record(self) -> dict[str, Any]:
        return {
            "output_dimensions_wh": list(self.output_dimensions_wh),
            "translation_xy": list(self.translation_xy),
            "scale": 1,
            "sampling": "source-aligned-series-v1",
            "rgb8_encoding": self.rgb8_encoding,
        }

    def layout(self, alpha: np.ndarray) -> SeriesLayout:
        bounds = nonzero_alpha_bounds(alpha)
        if bounds is None:
            raise ProjectError("Placement requires a nonempty native alpha")
        x0, y0, x1, y1 = bounds
        dx, dy = self.translation_xy
        w, h = self.output_dimensions_wh
        left, top, right, bottom = x0 + dx, y0 + dy, x1 + dx, y1 + dy
        if not (0 <= left < right <= w and 0 <= top < bottom <= h):
            raise ProjectError("Placement clips nonzero native alpha")
        return SeriesLayout(
            bounds,
            (w, h),
            1.0,
            (float(dx), float(dy)),
            (left, top, right, bottom),
            (left, w - right, top, h - bottom),
            "saved-placement",
            x0 == 0 or y0 == 0 or x1 == alpha.shape[1] or y1 == alpha.shape[0],
        )


def member_placement_from_record(record: Any, developed_id: str) -> Placement:
    if (
        not isinstance(record, dict)
        or set(record)
        != {
            "schema_version",
            "kind",
            "output_dimensions_wh",
            "translation_xy",
            "scale",
            "rgb8_encoding",
            "developed_id",
            "source_revision",
            "revision_manifest_sha256",
        }
        or (
            type(record["schema_version"]) is not int
            or record["schema_version"] != 1
            or record["kind"] != "member-placement"
            or type(record["scale"]) not in (int, float)
            or record["scale"] != 1
            or record["rgb8_encoding"] not in {"ordinary", "backdrop dither"}
        )
        or not isinstance(record["source_revision"], str)
        or re.fullmatch(r"rev-[0-9]{3,}", record["source_revision"]) is None
        or not isinstance(record["revision_manifest_sha256"], str)
        or re.fullmatch(r"[0-9a-f]{64}", record["revision_manifest_sha256"]) is None
    ):
        raise ProjectError("Unsupported saved member placement")
    if developed_id != record["developed_id"]:
        raise ProjectError("Member placement belongs to another native development")
    dims, shift = record["output_dimensions_wh"], record["translation_xy"]
    if not all(isinstance(pair, list) and len(pair) == 2 for pair in (dims, shift)):
        raise ProjectError("Invalid saved member placement geometry")
    return Placement(
        (dims[0], dims[1]),
        (shift[0], shift[1]),
        "ordinary" if record["rgb8_encoding"] == "ordinary" else "backdrop-coordinate-dither-v1",
    )


def verify_member_placement_origin(project: Path, record: dict[str, Any]) -> None:
    revision = record["source_revision"]
    directory = saved_asset(project, f"revisions/{revision}")
    manifest = _read_json(directory, "manifest.json")
    if (
        manifest.get("developed_id") != record["developed_id"]
        or manifest.get("revision") != revision
        or manifest.get("complete") is not True
        or manifest.get("kind") not in ("matte", "repair", "effects")
        or _file_hash(directory, "manifest.json") != record["revision_manifest_sha256"]
    ):
        raise ProjectError("Member placement source revision changed")


def read_member_placement_data(project: Path) -> tuple[Placement, dict[str, Any]] | None:
    """Read the registered transform and its immutable native revision binding."""
    try:
        raw = _read_regular(project, "member-placement.json", 16384)
    except FileNotFoundError:
        return None
    try:
        record = json.loads(raw)
    except (ValueError, RecursionError) as error:
        raise ProjectError(f"Invalid saved member placement: {error}") from error
    placement = member_placement_from_record(
        record, _read_json(project, "source.json")["developed_id"]
    )
    verify_member_placement_origin(project, record)
    return placement, record


def read_member_placement(project: Path) -> Placement | None:
    """Resolve a member's saved transform to its originating native revision."""
    data = read_member_placement_data(project)
    if data is None:
        return None
    placement, record = data
    read_revision(project, record["source_revision"], record["developed_id"])
    return placement


def render_placed_result(
    project: Path,
    revision: str,
    placement: Placement,
) -> tuple[np.ndarray, np.ndarray]:
    """Return the editable revision's exact placed RGB16 and selected RGB8 conversion."""
    native, backdrop = _render_placed(project, revision, placement)
    return native, result_rgb8(native, backdrop_only=backdrop)


def _render_placed(
    project: Path, revision: str, placement: Placement
) -> tuple[np.ndarray, np.ndarray | None]:
    from .result_finish_store import preflight_result_finish

    state = read_project(project)
    foreground, alpha, manifest = saved_layers(project, revision, state["developed_id"])
    if effects_stale(manifest):
        raise ProjectError("Cannot replay a stale presentation")
    sampling = series_sampling_plan(placement.layout(alpha))
    directory = saved_asset(project, f"revisions/{revision}")
    w, h = placement.output_dimensions_wh
    dither = placement.rgb8_encoding == "backdrop-coordinate-dither-v1"
    native_size = (alpha.shape[1], alpha.shape[0])
    finish_bytes = preflight_result_finish(
        project, directory, manifest, native_size, (w, h), projected=not sampling.identity
    )
    stars = manifest.get("stars")
    if stars is not None and stars_active(stars["settings"]):
        preflight_series_stars(
            sampling,
            native_size,
            stars["settings"],
            algorithm=stars["algorithm"],
            retained_bytes=foreground.nbytes + alpha.nbytes + finish_bytes,
            additional_native_bytes=w * h if dither else 0,
        )
    if "cloud" in manifest:
        validate_series_cloud_work(
            sampling, (alpha.shape[1], alpha.shape[0]), manifest["cloud"]["settings"]
        )
    # In-memory renders still validate the allocation estimate.
    estimate_series_resources(
        sampling,
        retained_native_bytes=foreground.nbytes + alpha.nbytes,
        transparent=False,
        backdrop_selection=dither,
        spatial_fade_pixels=alpha.size if "spatial_fade" in manifest else 0,
        background_light="background_light" in manifest,
        background_pattern="background_pattern" in manifest,
        cloud_native_shape=alpha.shape if "cloud" in manifest else None,
        mist_native_shape=alpha.shape if "mist" in manifest else None,
        stars_grouped_relief=bool(
            manifest.get("stars", {}).get("settings", {}).get("relief", {}).get("enabled")
        ),
        result_finish_bytes=finish_bytes,
    )
    weight, opacity = saved_shading(project, revision, alpha, manifest)
    backdrop = np.empty((h, w), bool) if dither else None
    pixels = render_series(
        foreground,
        alpha,
        sampling,
        weight16=weight,
        opacity=opacity,
        spatial_fade=saved_spatial_fade(project, revision, alpha, manifest),
        background_settings=manifest.get("background", {}).get("settings"),
        background_light_settings=manifest.get("background_light", {}).get("settings"),
        background_pattern_settings=manifest.get("background_pattern", {}).get("settings"),
        mist=saved_mist(project, directory, manifest),
        cloud=saved_cloud(project, directory, manifest),
        stars=saved_stars(project, directory, manifest, alpha16=alpha),
        finish=load_result_finish(project, directory, manifest),
        backdrop_only=backdrop,
    )
    return pixels, backdrop


def _member(project: Path, config: StorageConfig) -> tuple[Path, str]:
    location = member_location(project, config)
    if location is None or location[1] != "projects":
        raise ProjectError("Accepted deliveries require a registered project member")
    return location[0], location[2]


def _final_key(revision: str, name: str | None) -> str:
    if not isinstance(revision, str) or not re.fullmatch(r"rev-[0-9]{3,}", revision):
        raise ProjectError("Invalid final revision")
    return revision if name is None else revision + "--" + member_name(name)


def _file_hash(directory: Path, name: str) -> str:
    return _regular_file_details(directory, name)["sha256"]


def _final_record(
    project: Path, config: StorageConfig, directory: Path, name: str | None
) -> dict[str, Any]:
    photo, member = _member(project, config)
    if directory.parent != saved_asset(project, "exports"):
        raise ProjectError("Final delivery must live in its registered project")
    source = _read_json(project, "source.json")
    raw = _read_regular(directory, "manifest.json", 16 * 1024**2)
    manifest = json.loads(raw)
    if manifest.get("draft") is not False or (
        manifest.get("mode") != "native" and manifest.get("presentation_accepted") is not True
    ):
        raise ProjectError("Final registration requires an accepted presentation")
    if manifest.get("presentation_name") != name:
        raise ProjectError("Final presentation name differs from its saved delivery")
    revision = manifest["revision"]
    _final_key(revision, name)
    if manifest["developed_id"] != source["developed_id"] or manifest[
        "revision_manifest_sha256"
    ] != _file_hash(project / "revisions" / revision, "manifest.json"):
        raise ProjectError("Final delivery has stale native bindings")
    if any(
        _file_hash(directory, file) != manifest["files"][file]["sha256"] for file in (TIFF, PNG)
    ):
        raise ProjectError("Final TIFF or PNG no longer matches its delivery")
    return {
        "schema_version": 1,
        "kind": "accepted-project-final",
        "photo": photo.name,
        "project": member,
        "capture_sha256": capture_sha256(source),
        "developed_id": manifest["developed_id"],
        "revision": revision,
        "revision_manifest_sha256": manifest["revision_manifest_sha256"],
        "presentation_name": name,
        "presentation_sha256": digest(
            _json_bytes(
                {
                    key: manifest[key]
                    for key in (
                        "mode",
                        "algorithm",
                        "settings",
                        "layout",
                        "margins",
                        "placement",
                        "source_rect_xyxy",
                        "output_dimensions_wh",
                    )
                    if key in manifest
                }
            )
        ),
        "directory": directory.name,
        "manifest_sha256": digest(raw),
        "png_sha256": manifest["files"][PNG]["sha256"],
        "tiff_sha256": manifest["files"][TIFF]["sha256"],
    }


def _project_final(
    project: Path, config: StorageConfig, record: dict[str, Any], key: str
) -> dict[str, Any]:
    photo, member = _member(project, config)
    directory = saved_asset(project, f"exports/{member_name(record['directory'])}")
    if record != _final_record(
        project, config, directory, record["presentation_name"]
    ) or key != _final_key(record["revision"], record["presentation_name"]):
        raise ProjectError("Invalid saved final registration")
    parent = config.destination / "Results Preview" / photo.name / "projects" / member
    target = parent / (key + ".png")
    with _directory(parent, create=True):
        pass
    try:
        if _file_hash(parent, target.name) != record["png_sha256"]:
            raise ProjectError("Final preview collision; existing output preserved")
        _sync_directory(parent)
    except FileNotFoundError:
        check_available(parent, target.name)

        def recheck() -> None:
            if (
                _member(project, config) != (photo, member)
                or _file_hash(directory, PNG) != record["png_sha256"]
            ):
                raise ProjectError("Final projection inputs changed")

        with _open_regular_file(directory, PNG) as (source, _):
            check_space(parent, os.fstat(source.fileno()).st_size)
            _publish_gallery_bytes(
                parent,
                target.name,
                source,
                recheck,
                replace_existing=False,
                expected_sha256=record["png_sha256"],
            )
    return {"status": "current", "path": str(target), "sha256": record["png_sha256"]}


def register_delivery_preview(
    project: Path,
    config: StorageConfig,
    directory: Path,
    name: str | None,
) -> dict[str, Any]:
    """Record one completed delivery under the caller's member writer lock, then project it."""
    try:
        record = _final_record(project, config, directory, name)
        key = _final_key(record["revision"], name)
        finals = saved_asset(project, "finals")
        with _directory(finals, create=True):
            pass
        filename = key + ".json"
        try:
            prior = json.loads(_read_regular(finals, filename, 16384))
        except FileNotFoundError:
            check_available(finals, filename)
            _atomic_json(finals / filename, record, replace_existing=False)
        else:
            if prior != record:
                # Asking for additional editable or diagnostic files can produce a new
                # export of the very same presentation. Keep its original final binding.
                fields = record.keys() - {"directory", "manifest_sha256"}
                if (
                    not isinstance(prior, dict)
                    or set(prior) != set(record)
                    or any(prior[k] != record[k] for k in fields)
                ):
                    raise ProjectError(
                        "This revision already has a different final under that name. Choose a separate presentation name."
                    )
                record = prior
        return _project_final(project, config, record, key)
    except (OSError, ValueError, TypeError, KeyError) as error:
        return {"status": "pending", "error": str(error), "directory": str(directory)}


def repair_final_previews(project: Path, config: StorageConfig) -> list[dict[str, Any]]:
    """Repair only this member's registered immutable finals, including prior accepted revisions."""
    with project_lock(project):
        _member(project, config)
        directory = saved_asset(project, "finals")
        try:
            with _directory(directory) as descriptor:
                names = sorted(os.listdir(descriptor))
        except FileNotFoundError:
            return []
        results = []
        for filename in names:
            if re.fullmatch(r"\.state-[a-z0-9_]+\.tmp", filename):
                continue  # Initial publication aliases and interrupted state diagnostics.
            if not filename.endswith(".json"):
                raise ProjectError("Unexpected file in final registrations")
            key = filename[:-5]
            try:
                record = json.loads(_read_regular(directory, filename, 16384))
                results.append(_project_final(project, config, record, key))
            except (OSError, ValueError, TypeError, KeyError) as error:
                results.append({"status": "pending", "final": key, "error": str(error)})
        return results


def _parse_frozen(
    approval_raw: bytes,
    geometry_raw: bytes,
) -> tuple[dict[str, Any], Placement, str, str]:
    approval, geometry = json.loads(approval_raw), json.loads(geometry_raw)
    if (
        not isinstance(approval, dict)
        or not isinstance(geometry, dict)
        or approval.get("status") != "accepted"
    ):
        raise ProjectError("A frozen presentation needs its original accepted receipt")
    if approval.get("kind") == "local presentation approval":
        if approval.get("placement_sha256") != digest(geometry_raw):
            raise ProjectError("Frozen placement is not the one named by the approval")
        scale, shift = geometry.get("scale"), geometry.get("source_to_output_translation_xy_px")
        revision, checksum = (
            approval.get("source_revision"),
            approval.get("source_revision_manifest_sha256"),
        )
        encoding: _RGB8 = "backdrop-coordinate-dither-v1"
    elif (
        geometry_raw == approval_raw
        and isinstance(approval.get("stars_settings"), dict)
        and isinstance(approval.get("stars_algorithm"), str)
    ):
        scale, shift = (
            geometry.get("native_to_centered_scale"),
            geometry.get("native_to_centered_translation_xy_px"),
        )
        revision, checksum = (
            approval.get("native_revision"),
            approval.get("native_revision_manifest_sha256"),
        )
        encoding = "ordinary"
    else:
        raise ProjectError("Unrecognized frozen presentation approval")
    if (
        type(scale) not in (int, float)
        or scale != 1
        or not isinstance(shift, list)
        or len(shift) != 2
        or any(
            type(n) not in (int, float) or not np.isfinite(n) or n != int(n) or abs(n) > 32768
            for n in shift
        )
    ):
        raise ProjectError("Frozen presentation requires unit scale and integer pixel translation")
    dims = geometry.get("output_dimensions_wh")
    if not isinstance(dims, list) or len(dims) != 2 or dims != approval.get("output_dimensions_wh"):
        raise ProjectError("Frozen canvas does not match its approval")
    files = approval.get("files_sha256")
    if (
        not isinstance(files, dict)
        or set(files) != {TIFF, PNG}
        or not isinstance(checksum, str)
        or any(
            not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value)
            for value in [checksum, *files.values()]
        )
        or not isinstance(revision, str)
        or not re.fullmatch(r"rev-[0-9]{3,}", revision)
    ):
        raise ProjectError("Incomplete frozen native or file identity")
    placement = Placement((dims[0], dims[1]), (int(shift[0]), int(shift[1])), encoding)
    return approval, placement, revision, checksum


def _frozen_record(
    project: Path,
    revision: str,
    name: str | None,
    approval_raw: bytes,
    geometry_raw: bytes,
) -> tuple[dict[str, Any], Placement]:
    approval, placement, old_revision, old_digest = _parse_frozen(approval_raw, geometry_raw)
    source = _read_json(project, "source.json")
    manifest = read_revision(project, revision, source["developed_id"])
    revision_dir = saved_asset(project, f"revisions/{revision}")
    manifest_digest = _file_hash(revision_dir, "manifest.json")
    if (old_revision, old_digest) != (revision, manifest_digest):
        from .legacy_checkpoint import checkpoint_mapping

        mapping = checkpoint_mapping(project, revision)
        expected = {
            "historical_revision": old_revision,
            "historical_manifest_sha256": old_digest,
            "checkpoint_revision": revision,
            "checkpoint_manifest_sha256": manifest_digest,
            "developed_id": source["developed_id"],
            "receipt_sha256": digest(approval_raw),
        }
        if not isinstance(mapping, dict) or any(mapping.get(k) != v for k, v in expected.items()):
            raise ProjectError("Frozen approval differs from the verified native checkpoint")
    if "stars_settings" in approval:
        stars = manifest.get("stars", {})
        if approval["stars_settings"] != stars.get("settings") or approval[
            "stars_algorithm"
        ] != stars.get("algorithm"):
            raise ProjectError("Frozen Stars controls differ from the native revision")
    file_hashes = {
        **approval["files_sha256"],
        "acceptance.json": digest(approval_raw),
        "placement.json": digest(geometry_raw),
        "recipe.toml": _file_hash(revision_dir, "recipe.toml"),
    }
    record = {
        "schema_version": 1,
        "kind": FROZEN_KIND,
        "mode": "saved-placement",
        "revision": revision,
        "developed_id": source["developed_id"],
        "revision_manifest_sha256": manifest_digest,
        "capture_sha256": capture_sha256(source),
        "historical_revision": old_revision,
        "historical_manifest_sha256": old_digest,
        "draft": False,
        "presentation_name": name,
        "presentation_accepted": True,
        "placement": placement.record(),
        "output_dimensions_wh": list(placement.output_dimensions_wh),
        "native_assets": {
            f"assets/developed/{source['developed_id']}.tif": source["developed_file_sha256"],
            **{ref["path"]: ref["sha256"] for ref in manifest["assets"].values()},
        },
        "files": {k: {"sha256": v} for k, v in file_hashes.items()},
    }
    return record, placement


def _delivery_name(record: dict[str, Any]) -> str:
    return record["revision"] + "-placed-" + digest(_json_bytes(record))


def validate_frozen_delivery(project: Path, directory: Path, claimed: dict[str, Any]) -> Placement:
    approval = _read_regular(directory, "acceptance.json", 1024**2)
    geometry = _read_regular(directory, "placement.json", 1024**2)
    record, placement = _frozen_record(
        project, claimed["revision"], claimed["presentation_name"], approval, geometry
    )
    if (
        claimed != record
        or directory.name != _delivery_name(record)
        or directory.parent != saved_asset(project, "exports")
    ):
        raise ProjectError("Frozen delivery identity no longer matches its native project")
    _check_flat_delivery(directory, {"manifest.json", *record["files"]})
    if _read_regular(directory, "manifest.json", 16 * 1024**2) != _json_bytes(record) or any(
        _file_hash(directory, file) != facts["sha256"] for file, facts in record["files"].items()
    ):
        raise ProjectError("Frozen delivery file digest changed")
    return placement


def _prove_pixels(project: Path, revision: str, placement: Placement, directory: Path) -> None:
    native, display = render_placed_result(project, revision, placement)
    if _pixel_digest(native) != _tiff_pixel_digest(
        directory / TIFF, placement.output_dimensions_wh
    ):
        raise ProjectError("Editable native controls do not reproduce the accepted RGB16 TIFF")
    with Image.open(directory / PNG, formats=["PNG"]) as image:
        if (
            image.mode != "RGB"
            or image.size != placement.output_dimensions_wh
            or not np.array_equal(display, np.asarray(image))
        ):
            raise ProjectError("Editable native controls do not reproduce the accepted RGB8 PNG")


@_validation_scope()
def replay_frozen_presentation(
    project: Path, config: StorageConfig, delivery_name: str
) -> dict[str, Any]:
    """Verify the two approved views from the destination alone, without changing them."""
    _member(project, config)
    directory = saved_asset(project, f"exports/{member_name(delivery_name)}")
    claimed = json.loads(_read_regular(directory, "manifest.json", 16 * 1024**2))
    placement = validate_frozen_delivery(project, directory, claimed)
    _prove_pixels(project, claimed["revision"], placement, directory)
    validate_frozen_delivery(project, directory, claimed)
    return {
        "directory": str(directory),
        "revision": claimed["revision"],
        "placement": placement.record(),
        "verified_rgb16": True,
        "verified_rgb8": True,
    }


def register_frozen_presentation(
    project: Path,
    config: StorageConfig,
    *,
    delivery: Path,
    receipt: Path,
    placement: Path,
    receipt_sha256: str,
    placement_sha256: str,
    revision: str,
    presentation_name: str | None = None,
) -> dict[str, Any]:
    """Adopt a separately approved delivery only after reproducing both exact pixel arrays."""
    if presentation_name is not None:
        presentation_name = member_name(presentation_name)
    with project_lock(project), _validation_scope():
        _member(project, config)
        approval_raw = _read_regular(receipt.parent, receipt.name, 1024**2)
        geometry_raw = _read_regular(placement.parent, placement.name, 1024**2)
        if (digest(approval_raw), digest(geometry_raw)) != (receipt_sha256, placement_sha256):
            raise ProjectError("Stale frozen approval or placement input")
        record, transform = _frozen_record(
            project, revision, presentation_name, approval_raw, geometry_raw
        )
        details = {key: _regular_file_details(delivery, key) for key in (PNG, TIFF)}
        if any(details[k]["sha256"] != record["files"][k]["sha256"] for k in details):
            raise ProjectError("Frozen files differ from the accepted receipt")
        exports = saved_asset(project, "exports")
        with _directory(exports, create=True):
            pass
        destination = exports / _delivery_name(record)
        if os.path.lexists(destination):
            validate_frozen_delivery(project, destination, record)
            _prove_pixels(project, revision, transform, destination)
        else:
            check_space(project, sum(v["size_bytes"] for v in details.values()) + 1024**2)
            stage = _private_temporary_directory(exports, ".placed-")
            try:
                for file in (PNG, TIFF):
                    with (
                        _open_regular_file(delivery, file) as (src, _),
                        (stage / file).open("xb") as dst,
                    ):
                        shutil.copyfileobj(src, dst, 1024**2)
                    if _file_hash(stage, file) != record["files"][file]["sha256"]:
                        raise ProjectError("Frozen source changed during copy")
                (stage / "acceptance.json").write_bytes(approval_raw)
                (stage / "placement.json").write_bytes(geometry_raw)
                (stage / "recipe.toml").write_bytes(
                    saved_asset(project, f"revisions/{revision}/recipe.toml").read_bytes()
                )
                (stage / "manifest.json").write_bytes(_json_bytes(record))
                _prove_pixels(project, revision, transform, stage)
                for file in (*record["files"], "manifest.json"):
                    with (stage / file).open("rb") as stream:
                        os.fsync(stream.fileno())
                _sync_directory(stage)
                if (
                    _frozen_record(
                        project, revision, presentation_name, approval_raw, geometry_raw
                    )[0]
                    != record
                    or _member(project, config)[1] != project.name
                    or _read_regular(receipt.parent, receipt.name, 1024**2) != approval_raw
                    or _read_regular(placement.parent, placement.name, 1024**2) != geometry_raw
                    or any(
                        _regular_file_details(delivery, file) != info
                        for file, info in details.items()
                    )
                ):
                    raise ProjectError("Stale native inputs before frozen delivery publication")
                _publish_new_directory(stage, destination)
            except (OSError, ValueError, TypeError, KeyError) as error:
                raise ProjectError(
                    f"Frozen presentation was not published; inspect {stage}: {error}"
                ) from error
        _sync_directory(exports)
        validate_frozen_delivery(project, destination, record)
        return {
            "directory": str(destination),
            "revision": revision,
            "final_preview": register_delivery_preview(
                project, config, destination, presentation_name
            ),
        }
