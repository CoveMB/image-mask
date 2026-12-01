"""Strict ingress, immutable operands and inheritance witnesses for photo-specific Stars."""

import codecs
import hashlib
import json
import math
import re
import sys
import tempfile
import tomllib
from collections.abc import Iterator
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import chain
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, Literal

import numpy as np

from .assets import (
    _checksum,
    logical_revision_path,
    open_mask_pixels,
    pillow_mask_decode_bytes,
    revision_asset,
    revision_hashes,
    stage_asset,
)
from .guidance import _region_mask, _region_parts, validate_guides
from .mist import PROTECTION_ROLE
from .project import (
    ProjectError,
    _asset,
    _file_signature,
    _json_bytes,
    _read_json,
    digest,
    revision_schema_for_effects,
)
from .stars import (
    AUTHORED_STARS_PROFILE,
    MAX_AUTHORED_STARS,
    MAX_STARS_JSON_BYTES,
    STARS_ALGORITHM,
    STARS_APPEARANCE_PROFILE,
    SUBJECT_STARS_ALGORITHM,
    VARIED_STARS_ALGORITHM,
    Pair,
    StarsOperands,
    StarTarget,
    appearance_overrides,
    generated_star_active,
    make_star_catalog,
    star_centre_visible,
    star_in_native,
    star_points,
    star_selection_visits,
    stars_active,
    validate_star_points,
    validate_stars_algorithm,
    validate_stars_appearance,
    validate_stars_settings,
)

if TYPE_CHECKING:
    from .presentations import Placement

MAX_STARS_REQUEST_BYTES = MAX_STARS_JSON_BYTES
SETTINGS_ROLE = "stars/settings.json"
ALPHA_ROLE = "base_alpha16.png"
_KINDS = ("prepare", "effects", "matte", "repair")
_RECORD_FIELDS = {
    "schema_version",
    "algorithm",
    "developed_id",
    "width",
    "height",
    "settings",
    "settings_sha256",
    "alpha_sha256",
    "protection_sha256",
}


def target_stars_algorithm(
    change: dict[str, Any] | None, donor: dict[str, Any] | None
) -> str | None:
    if (
        change is not None
        and change["action"] in ("apply", "edit")
        and (donor or {}).get("schema_version") == 3
        and not extended_stars_edit(change)
    ):
        raise ProjectError("Use Stars Edit (schema version 2) to preserve per-star appearance")
    if change is not None and change["action"] == "apply":
        if donor is not None and donor.get("schema_version") == 2:
            raise ProjectError("Use Stars Edit (schema version 1) to preserve authored settings")
        return SUBJECT_STARS_ALGORITHM
    if change is not None and change["action"] == "edit":
        if donor is None or change["pattern"] == "new":
            return VARIED_STARS_ALGORITHM
        if change["settings"]["seed"] != donor["settings"]["seed"]:
            raise ProjectError("Keeping the Stars pattern requires the saved seed")
    return validate_stars_algorithm(donor["algorithm"]) if donor is not None else None


def stars_execution_version(algorithm: str, *, rim_present: bool, record_schema: int) -> str:
    if record_schema == 3:
        return "validated-effects-v17-star-appearance"
    if record_schema == 2:
        return "validated-effects-v16-authored-stars"
    if algorithm == SUBJECT_STARS_ALGORITHM:
        return "validated-effects-v15-subject-stars"
    return "validated-effects-v14-rim-light" if rim_present else "validated-effects-v13-stars"


def extended_stars_edit(change: dict[str, Any] | None) -> bool:
    return bool(change and change["action"] == "edit" and change["schema_version"] == 2)


def stars_record_schema(settings: dict[str, Any]) -> int:
    return 3 if "appearance" in settings else 2 if "authored" in settings else 1


def validate_stars_edit_donor(change: dict[str, Any] | None, manifest_sha256: str) -> None:
    if extended_stars_edit(change):
        assert change is not None
        if change["donor_manifest_sha256"] != manifest_sha256:
            raise ProjectError("Stale Stars appearance donor manifest; reload the selected Result")


def parse_stars_json(raw: bytes, *, bounded: bool = True) -> dict[str, Any]:
    if bounded and len(raw) > MAX_STARS_REQUEST_BYTES:
        raise ProjectError("Stars JSON exceeds 65536 bytes")

    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ProjectError("Duplicate Stars JSON field")
        return value

    def finite(token: str) -> float:
        value = float(token)
        if not math.isfinite(value):
            raise ProjectError("Nonfinite Stars JSON number")
        return value

    try:
        value = json.loads(raw, object_pairs_hook=unique, parse_float=finite, parse_constant=finite)
    except ProjectError:
        raise
    except (ValueError, RecursionError) as error:
        raise ProjectError("Invalid Stars JSON") from error
    if not isinstance(value, dict):
        raise ProjectError("Stars JSON must be an object")
    return value


def read_stars_request_bytes(path: Path) -> bytes:
    with path.open("rb") as stream:
        return stream.read(MAX_STARS_REQUEST_BYTES + 1)


def validate_stars_request(value: Any, native_size_wh: tuple[int, int]) -> dict[str, Any]:
    if isinstance(value, dict):
        if set(value) == {"action"} and value["action"] == "disable":
            return {"action": "disable"}
        if set(value) == {"action", "settings"} and value["action"] == "apply":
            settings = validate_stars_settings(value["settings"], native_size_wh)
            if "appearance" in settings:
                raise ProjectError("Per-star appearance requires Stars Edit (schema version 2)")
            if "authored" in settings:
                raise ProjectError("Authored points require Stars Edit (schema version 1)")
            return {
                "action": "apply",
                "settings": settings,
            }
        edit_fields = {
            "action",
            "schema_version",
            "pattern",
            "view",
            "settings",
            "authored",
        }
        version = value.get("schema_version")
        if type(version) is int and version == 2:
            edit_fields.update(("donor_manifest_sha256", "appearance"))
        if (
            set(value) == edit_fields
            and value["action"] == "edit"
            and type(version) is int
            and version in (1, 2)
            and value["pattern"] in ("keep", "new")
            and isinstance(value["view"], str)
            and (value["view"] == "native" or re.fullmatch(r"[0-9a-f]{64}", value["view"]))
        ):
            settings = validate_stars_settings(value["settings"], native_size_wh)
            if "authored" in settings:
                raise ProjectError("Stars Edit keeps authored and appearance outside its settings")
            normalized = dict(
                value,
                settings=settings,
                authored=validate_star_points(value["authored"], native_size_wh, saved=False),
            )
            if version == 2:
                checksum = value["donor_manifest_sha256"]
                if not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum):
                    raise ProjectError("Stars appearance needs the exact donor manifest SHA-256")
                normalized["appearance"] = validate_stars_appearance(
                    value["appearance"], native_size_wh, normalized["authored"], saved=False
                )
            return normalized
    raise ProjectError(
        "Stars requires a complete Apply, a complete Edit (schema version 1 or 2), or Disable alone"
    )


def current_stars_placement(project: Path, view: str) -> dict[str, Any] | None:
    if view == "native":
        return None
    from .presentations import read_member_placement_data

    registered = read_member_placement_data(project)
    if registered is None or digest(_json_bytes(registered[1])) != view:
        raise ProjectError("Stale Stars placement; reload the selected Result")
    return registered[1]


def star_position_in_view(
    centre: Pair, size: tuple[int, int], geometry: "Placement | None"
) -> bool:
    """Validate a centre in its selected view and report whether it is in the capture."""
    x, y = centre
    native = star_in_native(centre, size)
    if geometry is None:
        if not native:
            raise ProjectError("Stars point is outside the native Result without placement")
    else:
        dx, dy = geometry.translation_xy
        if not star_in_native((x + dx, y + dy), geometry.output_dimensions_wh):
            raise ProjectError("Stars point is outside the selected placement")
    return native


def _pattern_initialized(donor: dict[str, Any] | None, change: dict[str, Any] | None) -> bool:
    if donor is not None and donor.get("pattern_initialized", True):
        return True
    if change is not None and change["action"] == "edit":
        return change["pattern"] == "new" or bool(
            change["settings"]["enabled"] and change["settings"]["star_count"]
        )
    return False


@dataclass(frozen=True)
class StarsEdit:
    settings: dict[str, Any]
    foreground_centres: tuple[Pair, ...]
    placed_changes: bool
    generated_targets: frozenset[StarTarget]


def effective_stars_edit(
    change: dict[str, Any],
    donor: dict[str, Any] | None,
    size: tuple[int, int],
    developed_id: str,
    placement: dict[str, Any] | None,
    *,
    alpha16: np.ndarray | None = None,
) -> StarsEdit:
    """Resolve edit intent using the donor and placement captured by the writer."""
    from .presentations import member_placement_from_record

    view = change["view"]
    if view != ("native" if placement is None else digest(_json_bytes(placement))):
        raise ProjectError("Stars edit disagrees with its registered placement witness")
    geometry = None if placement is None else member_placement_from_record(placement, developed_id)
    previous = {
        point["id"]: point for point in (donor or {}).get("settings", {}).get("authored", ())
    }
    points, new_foreground = [], []
    placed_changes = False
    for draft in change["authored"]:
        old = previous.get(draft["id"])
        if old is not None and all(old[key] == value for key, value in draft.items()):
            points.append(old)
            continue
        x, y = draft["center_xy"]
        native = star_position_in_view((x, y), size, geometry)
        if geometry is not None and not placed_changes:
            if alpha16 is not None:
                geometry.layout(alpha16)
            placed_changes = True
        point = dict(draft, profile_version=1)
        if not native:
            assert geometry is not None
            if draft["role"] != "background":
                raise ProjectError("Stars foreground points require native subject support")
            point["placement"] = {
                "sha256": view,
                "output_dimensions_wh": list(geometry.output_dimensions_wh),
                "translation_xy": list(geometry.translation_xy),
            }
        if draft["role"] == "foreground":
            new_foreground.append((x, y))
        points.append(point)
    settings = dict(change["settings"], authored=points)
    generated_targets = set()
    if extended_stars_edit(change):
        overrides = appearance_overrides(change)
        old = appearance_overrides((donor or {}).get("settings", {}))
        if change["pattern"] == "new" and any(target.domain != "authored" for target in overrides):
            raise ProjectError("A new Stars pattern cannot carry generated appearance targets")
        touched_authored = set()
        for target, entry in overrides.items():
            if entry == old.get(target) or (
                target in old and (entry["size_percent"], entry["warmth_percent"]) == (100, 0)
            ):
                continue
            if target.domain == "authored":
                touched_authored.add(target.key)
            else:
                generated_targets.add(target)
        for point in points:
            if point["id"] in touched_authored:
                x, y = point["center_xy"]
                star_position_in_view((x, y), size, geometry)
        if geometry is not None and not placed_changes and (touched_authored or generated_targets):
            if alpha16 is not None:
                geometry.layout(alpha16)
            placed_changes = True
        if change["pattern"] == "new":
            surviving_ids = {point["id"] for point in points}
            overrides = {
                target: entry
                for target, entry in old.items()
                if target.domain == "authored" and target.key in surviving_ids
            } | overrides
        settings["appearance"] = {"profile_version": 1, "overrides": list(overrides.values())}
    return StarsEdit(
        validate_stars_settings(settings, size),
        tuple(new_foreground),
        placed_changes,
        frozenset(generated_targets),
    )


def validate_stars_operation(operation: Any, native_size_wh: tuple[int, int]) -> dict[str, Any]:
    """Validate the full saved or incoming schema-2 envelope before using its settings."""
    if (
        not isinstance(operation, dict)
        or set(operation)
        != {
            "schema_version",
            "kind",
            "developed_id",
            "base_revision",
            "inputs_digest",
            "scope_xyxy",
            "candidate_comparison",
            "stars",
        }
        or type(operation["schema_version"]) is not int
        or operation["schema_version"] != 2
        or operation["kind"] != "effects"
        or type(operation["candidate_comparison"]) is not bool
        or not isinstance(operation["base_revision"], str)
        or not re.fullmatch(r"rev-[0-9]{3,}", operation["base_revision"])
        or any(
            not isinstance(operation[name], str)
            or not re.fullmatch(r"[0-9a-f]{64}", operation[name])
            for name in ("developed_id", "inputs_digest")
        )
    ):
        raise ProjectError("Stars requires an exclusive schema-2 effects operation")
    scope = operation["scope_xyxy"]
    if (
        not isinstance(scope, list)
        or any(type(v) is not int for v in scope)
        or scope != [0, 0, *native_size_wh]
    ):
        raise ProjectError("Stars scope must cover the full native image")
    change = validate_stars_request(operation["stars"], native_size_wh)
    if len(_json_bytes(operation)) > MAX_STARS_REQUEST_BYTES:
        raise ProjectError("Stars request exceeds 65536 bytes")
    return change


def stars_settings_to_recipe(settings: dict[str, Any]) -> dict[str, Any]:
    """TOML has no null; only the two explicitly nullable oval keys may be omitted."""
    relief = dict(settings["relief"])
    for key in ("lift_oval", "shade_oval"):
        if relief[key] is None:
            del relief[key]
    return dict(settings, relief=relief)


def stars_settings_from_recipe(value: Any, native_size_wh: tuple[int, int]) -> dict[str, Any]:
    if isinstance(value, dict) and isinstance(value.get("relief"), dict):
        value = dict(value, relief={"lift_oval": None, "shade_oval": None, **value["relief"]})
    return validate_stars_settings(value, native_size_wh)


def validate_stars_bindings(directory: Path, manifest: dict[str, Any]) -> None:
    expected = {SETTINGS_ROLE} if "stars" in manifest else set()
    namespace = directory / "stars"
    local = set()
    if namespace.exists() or namespace.is_symlink():
        if not expected or namespace.is_symlink() or not namespace.is_dir():
            raise ProjectError("Invalid saved Stars namespace")
        for member in namespace.iterdir():
            if member.is_symlink() or not member.is_file():
                raise ProjectError("Invalid saved Stars member")
            local.add(f"stars/{member.name}")
    for group, roles in (("files", expected), ("assets", set())):
        names = manifest.get(group)
        if not isinstance(names, dict):
            raise ProjectError("Invalid saved Stars revision roles")
        declared = set()
        for name in names:
            try:
                relative = logical_revision_path(name)
            except ProjectError as error:
                raise ProjectError("Invalid saved Stars revision asset path") from error
            if relative.parts[0] == "stars":
                declared.add(name)
        if declared != roles:
            raise ProjectError("Missing, unknown or unbound saved Stars roles")
    if local != expected:
        raise ProjectError("Missing or unknown saved Stars members")


def _bound_guides(
    project: Path, directory: Path, manifest: dict[str, Any], size: tuple[int, int]
) -> dict[str, Any]:
    raw = revision_asset(project, directory, manifest, "guides.json").read_bytes()
    if digest(raw) != manifest["files"].get("guides.json"):
        raise ProjectError("Invalid Stars guide byte binding")
    return validate_guides(json.loads(raw), manifest["developed_id"], *size)


def _lock_shapes(guides: dict[str, Any]) -> set[bytes]:
    # Categorical support depends on native geometry, independently of guide IDs,
    # ordering and which saved alpha supplied a lock's retained pixel values.
    return {
        _json_bytes({k: v for k, v in region.items() if k not in {"id", "role", "revision"}})
        for region in guides["regions"]
        if region["role"] == "lock"
    }


_MAX_HISTORY_VISITS = 100_000_000
_HISTORY_TILE = 512
type RasterKey = tuple[str, str, str]


def _tiles(size: tuple[int, int]) -> Iterator[tuple[int, int, int, int]]:
    width, height = size
    for top in range(0, height, _HISTORY_TILE):
        for left in range(0, width, _HISTORY_TILE):
            yield left, top, min(left + _HISTORY_TILE, width), min(top + _HISTORY_TILE, height)


@lru_cache(maxsize=128)
def _verify_equal_protection(
    first: Path,
    first_signature: tuple[int, ...],
    second: Path,
    second_signature: tuple[int, ...],
    size: tuple[int, int],
) -> None:
    """Hash-validated PNGs may encode the same categorical pixels differently."""
    with open_mask_pixels(first) as old, open_mask_pixels(second) as new:
        if old.size != size or new.size != size or old.mode != "L" or new.mode != "L":
            raise ProjectError("Invalid Stars historical protection precision or dimensions")
        for box in _tiles(size):
            if old.crop(box).tobytes() != new.crop(box).tobytes():
                raise ProjectError("Stars protection changed with unchanged lock geometry")
    if _file_signature(first) != first_signature or _file_signature(second) != second_signature:
        raise ProjectError("Stars protection changed while checking native pixels")


@lru_cache(maxsize=128)
def _verify_changed_protection(
    path: Path,
    signature: tuple[int, ...],
    guide_path: Path,
    guide_hash: str,
    developed_id: str,
    size: tuple[int, int],
) -> None:
    raw = guide_path.read_bytes()
    if digest(raw) != guide_hash:
        raise ProjectError("Stars guide bytes changed while verifying protection")
    guides = validate_guides(json.loads(raw), developed_id, *size)
    locks = [item for item in guides["regions"] if item["role"] == "lock"]
    with open_mask_pixels(path) as current:
        if current.size != size or current.mode != "L":
            raise ProjectError("Invalid Stars historical protection precision or dimensions")
        for box in _tiles(size):
            left, top, right, bottom = box
            expected = np.zeros((bottom - top, right - left), dtype=bool)
            for region in locks:
                _region_mask(region, *size, bounds=box, out=expected)
            if not np.array_equal(expected, np.asarray(current.crop(box)) != 0):
                raise ProjectError(
                    "Stars protection disagrees with the current guide-lock geometry"
                )
    if _file_signature(path) != signature:
        raise ProjectError("Stars protection changed while checking current guides")


def _verify_foreground_samples(
    path: Path,
    signature: tuple[int, ...],
    positions: tuple[tuple[int, int], ...],
    *,
    is_alpha: bool,
) -> None:
    with open_mask_pixels(path) as raster:
        if any(bool(raster.getpixel(xy)) != is_alpha for xy in positions):
            raise ProjectError("Saved Stars edit placed a foreground point without subject support")
    if _file_signature(path) != signature:
        raise ProjectError("Stars operands changed during foreground placement verification")


_cached_foreground_samples = lru_cache(maxsize=128)(_verify_foreground_samples)


def _generated_field(
    manifest: dict[str, Any], targets: frozenset[StarTarget], size: tuple[int, int]
) -> tuple[str, int]:
    """Check the exact donor's active domains before grouping its catalogue scan."""
    from .effects import effects_stale

    record = manifest.get("stars")
    if record is None or record["alpha_sha256"] is None or effects_stale(manifest):
        raise ProjectError("Stars appearance targets require the current saved Stars Result")
    settings = validate_stars_settings(record["settings"], size)
    algorithm = validate_stars_algorithm(record["algorithm"])
    if not settings["enabled"] or not settings["amount"] or not settings["star_count"]:
        raise ProjectError("Stars appearance targets require an active saved pattern")
    if any(not generated_star_active(target, settings, algorithm) for target in targets):
        raise ProjectError("Stars appearance target is outside the saved pattern")
    return algorithm, settings["seed"]


def _catalogue_lookup_settings(seed: int, targets: set[StarTarget]) -> dict[str, Any]:
    from .stars import default_stars_settings

    # Within one seed and native operand pair the catalogue and v2 fractions have
    # stable prefixes. Validate the required domains on each donor separately.
    count = max((int(t.key) + 1 for t in targets if t.domain in ("base", "foreground")), default=1)
    near = any(target.domain == "near" for target in targets)
    far = any(target.domain == "far" for target in targets)
    return dict(
        default_stars_settings(),
        enabled=True,
        seed=seed,
        star_count=count,
        depth={
            "amount": float(near or far),
            "placement": "both" if near and far else "near" if near else "far",
        },
    )


def _verify_catalogue_selection(
    operands: StarsOperands, witnesses: AbstractSet[tuple[StarTarget, "Placement | None"]]
) -> None:
    targets = {target for target, _ in witnesses}
    centres = {
        point.target: (point.x, point.y)
        for point in star_points(operands)
        if point.target in targets and star_centre_visible(point, operands)
    }
    if centres.keys() != targets:
        raise ProjectError("Stars appearance target is missing or hidden in the saved pattern")
    for target, geometry in witnesses:
        star_position_in_view(centres[target], operands.native_size_wh, geometry)


def verify_generated_stars_edit(
    edit: StarsEdit,
    manifest: dict[str, Any],
    alpha16: np.ndarray,
    protection: np.ndarray,
    placement: dict[str, Any] | None,
) -> None:
    from .presentations import member_placement_from_record

    if not edit.generated_targets:
        return
    size = alpha16.shape[1], alpha16.shape[0]
    algorithm, seed = _generated_field(manifest, edit.generated_targets, size)
    geometry = (
        None
        if placement is None
        else member_placement_from_record(placement, manifest["developed_id"])
    )
    operands = StarsOperands(
        _catalogue_lookup_settings(seed, set(edit.generated_targets)),
        make_star_catalog(seed, size, algorithm=algorithm),
        size,
        alpha16,
        protection,
        algorithm=algorithm,
    )
    _verify_catalogue_selection(operands, {(target, geometry) for target in edit.generated_targets})


def generated_edit_visits(edit: StarsEdit, manifest: dict[str, Any], size: tuple[int, int]) -> int:
    if not edit.generated_targets:
        return 0
    algorithm, seed = _generated_field(manifest, edit.generated_targets, size)
    settings = _catalogue_lookup_settings(seed, set(edit.generated_targets))
    return star_selection_visits(settings, size, algorithm)


def _verify_history_catalogue(
    alpha_source: tuple[Path, tuple[int, ...]],
    lock_source: tuple[Path, tuple[int, ...]],
    size: tuple[int, int],
    algorithm: str,
    seed: int,
    witnesses: frozenset[tuple[StarTarget, "Placement | None"]],
    layouts: frozenset["Placement"],
) -> None:
    alpha = _read_stars_plane(alpha_source[0], size, alpha=True)
    protection = _read_stars_plane(lock_source[0], size, alpha=False)
    for geometry in layouts:
        geometry.layout(alpha)
    operands = StarsOperands(
        _catalogue_lookup_settings(seed, {target for target, _ in witnesses}),
        make_star_catalog(seed, size, algorithm=algorithm),
        size,
        alpha,
        protection,
        algorithm=algorithm,
    )
    _verify_catalogue_selection(operands, witnesses)
    if any(_file_signature(path) != signature for path, signature in (alpha_source, lock_source)):
        raise ProjectError("Stars native operand changed during catalogue verification")


_cached_history_catalogue = lru_cache(maxsize=32)(_verify_history_catalogue)


@dataclass
class _HistoryVerification:
    """Collect native operand reads during text validation; admit the whole walk before decode."""

    project: Path
    size: tuple[int, int]
    current_protection: dict[str, str] | None
    visits: int = 0
    peak_raster_bytes: int = 0
    sample_count: int = 0
    rasters: dict[RasterKey, Path] = field(default_factory=dict)
    equal_masks: set[tuple[RasterKey, RasterKey]] = field(default_factory=set)
    changed_masks: dict[tuple[RasterKey, str], tuple[Path, str]] = field(default_factory=dict)
    foreground_points: dict[RasterKey, set[tuple[int, int]]] = field(default_factory=dict)
    catalogues: dict[
        tuple[RasterKey, RasterKey, str, int], set[tuple[StarTarget, "Placement | None"]]
    ] = field(default_factory=dict)
    layouts: dict[RasterKey, set["Placement"]] = field(default_factory=dict)

    def charge(self, visits: int, live_bytes: int) -> None:
        self.visits += visits
        self.peak_raster_bytes = max(self.peak_raster_bytes, live_bytes)
        # Allow for the collected Python coordinate pairs, set slots and sorted references.
        if (
            self.visits > _MAX_HISTORY_VISITS
            or self.peak_raster_bytes + 256 * self.sample_count > 512 * 2**20
        ):
            raise ProjectError(
                "Stars historical protection verification exceeds its work/memory budget"
            )

    def bind(self, directory: Path, manifest: dict[str, Any], role: str) -> RasterKey:
        reference = manifest["assets"][role]
        key = (role, reference["path"], reference["sha256"])
        if directory.name.startswith(".") and (directory / role).is_file():
            raise ProjectError("Unsealed local raster obscures the saved Stars binding")
        if key not in self.rasters:
            self.rasters[key] = directory
            # The tip's ordinary categorical role check is already baseline. Each different
            # historical L mask can require a cold Pillow decode and a tiled categorical scan.
            if role == PROTECTION_ROLE and reference != self.current_protection:
                pixels = self.size[0] * self.size[1]
                self.charge(
                    pixels,
                    pillow_mask_decode_bytes(self.size, "L", numpy_copy=False)
                    + 16 * _HISTORY_TILE**2
                    + 4 * 2**20,
                )
        return key

    def prepare_edge(
        self, directory: Path, manifest: dict[str, Any], parent_dir: Path, donor: dict[str, Any]
    ) -> None:
        current_key = self.bind(directory, manifest, PROTECTION_ROLE)
        parent_key = self.bind(parent_dir, donor, PROTECTION_ROLE)
        current_guides = _bound_guides(self.project, directory, manifest, self.size)
        old_guides = _bound_guides(self.project, parent_dir, donor, self.size)
        width, height = self.size
        pixels = width * height
        if _lock_shapes(current_guides) == _lock_shapes(old_guides):
            comparison = (parent_key, current_key)
            if current_key != parent_key and comparison not in self.equal_masks:
                self.charge(
                    2 * pixels,
                    2 * pillow_mask_decode_bytes(self.size, "L", numpy_copy=False) + 4 * 2**20,
                )
                self.equal_masks.add(comparison)
            return
        # Reconstruct even when a changed guide retained the same PNG reference.
        guide_hash = manifest["files"]["guides.json"]
        witness = (current_key, guide_hash)
        if witness in self.changed_masks:
            return
        tiles_count = ((width + _HISTORY_TILE - 1) // _HISTORY_TILE) * (
            (height + _HISTORY_TILE - 1) // _HISTORY_TILE
        )
        # The single decoded L image remains live while canonical segment arithmetic owns
        # its bounded integer/float64 coordinate, distance, boolean and comparison tiles.
        self.charge(
            pixels,
            pillow_mask_decode_bytes(self.size, "L", numpy_copy=False)
            + 96 * _HISTORY_TILE**2
            + 4 * 2**20,
        )
        for region in current_guides["regions"]:
            if region["role"] == "lock":
                for (x0, y0, x1, y1), _ in _region_parts(region, width, height):
                    self.charge((x1 - x0) * (y1 - y0) + tiles_count, 0)
        self.changed_masks[witness] = (directory / "guides.json", manifest["developed_id"])

    def add_foreground_points(
        self, directory: Path, manifest: dict[str, Any], centres: tuple[Pair, ...]
    ) -> None:
        if not centres:
            return
        pixels = {(math.floor(x), math.floor(y)) for x, y in centres}
        rasters: tuple[tuple[str, Literal["I;16", "L"]], ...] = (
            (ALPHA_ROLE, "I;16"),
            (PROTECTION_ROLE, "L"),
        )
        for role, mode in rasters:
            key = self.bind(directory, manifest, role)
            if key not in self.foreground_points:
                self.charge(
                    self.size[0] * self.size[1],
                    pillow_mask_decode_bytes(self.size, mode, numpy_copy=False) + 2**20,
                )
                self.foreground_points[key] = set()
            positions = self.foreground_points[key]
            new = pixels - positions
            self.sample_count += len(new)
            self.charge(len(new), 0)
            positions.update(new)

    def add_edit(
        self,
        directory: Path,
        manifest: dict[str, Any],
        edit: StarsEdit,
        placement: dict[str, Any] | None,
        *,
        extended: bool,
    ) -> None:
        from .presentations import member_placement_from_record

        self.add_foreground_points(directory, manifest, edit.foreground_centres)
        geometry = (
            member_placement_from_record(placement, manifest["developed_id"])
            if extended and edit.placed_changes and placement is not None
            else None
        )
        if geometry is not None:
            alpha_key = self.bind(directory, manifest, ALPHA_ROLE)
            layouts = self.layouts.setdefault(alpha_key, set())
            if geometry not in layouts:
                self.sample_count += 1
                self.charge(0, 0)
                layouts.add(geometry)
        if edit.generated_targets:
            algorithm, seed = _generated_field(manifest, edit.generated_targets, self.size)
            alpha_key = self.bind(directory, manifest, ALPHA_ROLE)
            lock_key = self.bind(directory, manifest, PROTECTION_ROLE)
            witnesses = self.catalogues.setdefault((alpha_key, lock_key, algorithm, seed), set())
            new = {(target, geometry) for target in edit.generated_targets} - witnesses
            self.sample_count += len(new)
            self.charge(len(new), 0)
            witnesses.update(new)

    def admit_edit_scans(self) -> None:
        pixels = math.prod(self.size)
        alpha_bytes = pillow_mask_decode_bytes(self.size, "I;16")
        # A layout can reuse its alpha from the first catalogue that reads it.
        catalogue_alphas = {key[0] for key in self.catalogues}
        for alpha_key, geometries in self.layouts.items():
            self.charge(
                (len(geometries) + int(alpha_key not in catalogue_alphas)) * pixels,
                max(alpha_bytes, 3 * pixels + 128 * self.size[0] + 4 * 2**20),
            )
        for (_, _, algorithm, seed), witnesses in self.catalogues.items():
            settings = _catalogue_lookup_settings(seed, {target for target, _geometry in witnesses})
            self.charge(
                2 * pixels + star_selection_visits(settings, self.size, algorithm),
                max(alpha_bytes, 2 * pixels + pillow_mask_decode_bytes(self.size, "L"), 3 * pixels)
                + 4 * 2**20,
            )

    def verify(self) -> None:
        paths: dict[RasterKey, tuple[Path, tuple[int, ...]]] = {}
        for key, directory in self.rasters.items():
            role, name, checksum = key
            manifest = {"assets": {role: {"path": name, "sha256": checksum}}}
            signature = _file_signature(_asset(self.project, name))
            path = revision_asset(self.project, directory, manifest, role)
            if _file_signature(path) != signature:
                raise ProjectError("Stars native operand changed while resolving its role")
            paths[key] = (path, signature)
        for first, second in self.equal_masks:
            _verify_equal_protection(*paths[first], *paths[second], self.size)
        for (key, guide_hash), (guide_path, developed_id) in self.changed_masks.items():
            _verify_changed_protection(*paths[key], guide_path, guide_hash, developed_id, self.size)
        for key, positions in self.foreground_points.items():
            # Typical edits reuse cached evidence. Large accumulated sets never enter the cache.
            verify = (
                _cached_foreground_samples
                if len(positions) <= MAX_AUTHORED_STARS
                else _verify_foreground_samples
            )
            verify(*paths[key], tuple(sorted(positions)), is_alpha=key[0] == ALPHA_ROLE)
        layouts = self.layouts.copy()
        for (alpha_key, lock_key, algorithm, seed), witnesses in self.catalogues.items():
            witness_layouts = frozenset(layouts.pop(alpha_key, ()))
            # Cache bounded witness successes, with both exact asset signatures.
            verify_catalogue = (
                _cached_history_catalogue
                if len(witnesses) + len(witness_layouts) <= MAX_AUTHORED_STARS
                else _verify_history_catalogue
            )
            verify_catalogue(
                paths[alpha_key],
                paths[lock_key],
                self.size,
                algorithm,
                seed,
                frozenset(witnesses),
                witness_layouts,
            )
        for alpha_key, geometries in layouts.items():
            alpha = _read_stars_plane(paths[alpha_key][0], self.size, alpha=True)
            for geometry in geometries:
                geometry.layout(alpha)
            del alpha
        if any(_file_signature(path) != signature for path, signature in paths.values()):
            raise ProjectError("Stars native operand changed during historical verification")


def _record_settings(
    project: Path,
    directory: Path,
    manifest: dict[str, Any],
    size: tuple[int, int],
    checks: _HistoryVerification,
) -> dict[str, Any] | None:
    validate_stars_bindings(directory, manifest)
    prepared = manifest.get("kind") == "prepare"
    recipe_raw = revision_asset(project, directory, manifest, "recipe.toml").read_bytes()
    if digest(recipe_raw) != manifest["files"].get("recipe.toml"):
        raise ProjectError("Saved revision hash mismatch: Stars recipe.toml")
    recipe = tomllib.loads(recipe_raw.decode())
    if prepared:
        _bound_guides(project, directory, manifest, size)
        if "stars" in recipe:
            stars_settings_from_recipe(recipe["stars"], size)
    if "stars" not in manifest:
        if not prepared and "stars" in recipe:
            raise ProjectError("Unbound saved Stars recipe settings")
        return None
    record = manifest["stars"]
    if (
        not isinstance(record, dict)
        or set(record)
        != (
            _RECORD_FIELDS | {"pattern_initialized"}
            if record.get("schema_version") == 2
            else _RECORD_FIELDS | {"pattern_initialized", "appearance_profile"}
            if record.get("schema_version") == 3
            else _RECORD_FIELDS
        )
        or type(record["schema_version"]) is not int
        or record["schema_version"] not in (1, 2, 3)
        or record["developed_id"] != manifest["developed_id"]
        or type(record["width"]) is not int
        or type(record["height"]) is not int
        or (record["width"], record["height"]) != size
        or manifest.get("kind") not in _KINDS
    ):
        raise ProjectError("Invalid saved Stars identity, dimensions, algorithm or schema")
    algorithm = validate_stars_algorithm(record["algorithm"])
    settings = validate_stars_settings(record["settings"], size)
    if (
        record["schema_version"] != stars_record_schema(settings)
        or (algorithm == VARIED_STARS_ALGORITHM and record["schema_version"] < 2)
        or (record["schema_version"] >= 2 and type(record["pattern_initialized"]) is not bool)
        or (
            record["schema_version"] == 3
            and record["appearance_profile"] != STARS_APPEARANCE_PROFILE
        )
    ):
        raise ProjectError("Invalid saved Stars algorithm or authored schema")
    raw = read_stars_request_bytes(revision_asset(project, directory, manifest, SETTINGS_ROLE))
    hashes = revision_hashes(manifest)
    if (
        raw != _json_bytes(settings)
        or raw != _json_bytes(record["settings"])
        or record["settings_sha256"] != digest(raw)
        or record["settings_sha256"] != hashes.get(SETTINGS_ROLE)
    ):
        raise ProjectError("Invalid canonical saved Stars settings or hash")
    roles = [(PROTECTION_ROLE, "protection_sha256")]
    if prepared:
        if record["alpha_sha256"] is not None:
            raise ProjectError("Prepared Stars must have a null alpha binding")
    else:
        roles.append((ALPHA_ROLE, "alpha_sha256"))
        if _json_bytes(stars_settings_from_recipe(recipe.get("stars"), size)) != raw:
            raise ProjectError("Stars effective recipe and saved settings differ")
    for role, key in roles:
        if role not in manifest["assets"] or record[key] != hashes[role]:
            raise ProjectError(f"Stars operand differs from the saved {role} binding")
        checks.bind(directory, manifest, role)
    return settings


_FINISH_REQUEST_KEYS = frozenset({"surface_texture", "film_grain"})
_REVIEW_EFFECT_KEYS = (
    frozenset({"stars", "mist", "background_pattern", "rim_light"}) | _FINISH_REQUEST_KEYS
)
_MAX_EFFECT_KEY_LENGTH = max(map(len, _REVIEW_EFFECT_KEYS))


def _large_json_tokens(characters: Iterator[str]) -> Iterator[str]:
    """Classify JSON tokens without retaining long keys, strings or numeric literals."""
    c = next(characters, "")
    while c:
        if c in " \r\n\t":
            c = next(characters, "")
            continue
        if c in "{}[],:":
            yield c
        elif c == '"':
            short_literal: list[str] | None = []
            for c in characters:
                if c == '"':
                    break
                if c == "\\":
                    c = next(characters, "")
                    if c == "u":
                        digits = "".join(next(characters, "") for _ in range(4))
                        if not re.fullmatch("[0-9a-fA-F]{4}", digits):
                            raise ProjectError("Invalid saved request Unicode escape")
                        c = chr(int(digits, 16))
                    elif c and c in '"\\/bfnrt':
                        # None of these escapes can spell part of a recognized effect key.
                        c = "\x00"
                    else:
                        raise ProjectError("Invalid saved request string escape")
                elif ord(c) < 32:
                    raise ProjectError("Invalid control character in saved request")
                if short_literal is not None:
                    if len(short_literal) == _MAX_EFFECT_KEY_LENGTH:
                        short_literal = None
                    else:
                        short_literal.append(c)
            else:
                raise ProjectError("Incomplete saved request string")
            literal = "".join(short_literal) if short_literal is not None else ""
            yield literal if literal in _REVIEW_EFFECT_KEYS else "string"
        elif c == "-" or c in "0123456789":
            if c == "-":
                c = next(characters, "")
                if c == "I":
                    if "".join(next(characters, "") for _ in range(7)) != "nfinity":
                        raise ProjectError("Invalid saved request number")
                    yield "scalar"
                    c = next(characters, "")
                    continue
            integer_digits = 0
            if c == "0":
                integer_digits = 1
                c = next(characters, "")
            elif c and c in "123456789":
                while c and c in "0123456789":
                    integer_digits += 1
                    c = next(characters, "")
            else:
                raise ProjectError("Invalid saved request number")
            if c == ".":
                integer_digits = 0
                c = next(characters, "")
                if not c or c not in "0123456789":
                    raise ProjectError("Invalid saved request fraction")
                while c and c in "0123456789":
                    c = next(characters, "")
            if c and c in "eE":
                integer_digits = 0
                c = next(characters, "")
                if c and c in "+-":
                    c = next(characters, "")
                if not c or c not in "0123456789":
                    raise ProjectError("Invalid saved request exponent")
                while c and c in "0123456789":
                    c = next(characters, "")
            digit_limit = sys.get_int_max_str_digits()
            if digit_limit and integer_digits > digit_limit:
                raise ProjectError("Saved request integer exceeds the configured digit limit")
            yield "scalar"
            continue
        else:
            # The original generic JSON decoder accepts these nonfinite constants.
            suffix = {"t": "rue", "f": "alse", "n": "ull", "N": "aN", "I": "nfinity"}.get(c)
            if suffix is None or "".join(next(characters, "") for _ in suffix) != suffix:
                raise ProjectError("Invalid saved request literal")
            yield "scalar"
        c = next(characters, "")


def _large_effect_request_keys(
    stream: BinaryIO,
    prefix: bytes,
    expected_hash: str | None,
    *,
    snapshot: BinaryIO | None = None,
) -> frozenset[str]:
    """Classify bounded reads, optionally hashing or retaining the exact bytes."""
    from .result_finish_store import MAX_FINISH_REQUEST_BYTES

    checksum = hashlib.sha256() if expected_hash is not None else None
    decoder = codecs.getincrementaldecoder(json.detect_encoding(prefix))(errors="surrogatepass")
    total_bytes = 0
    keys: set[str] = set()

    def check_finish_limit() -> None:
        if total_bytes > MAX_FINISH_REQUEST_BYTES and keys & _FINISH_REQUEST_KEYS:
            raise ProjectError(f"Result finishing JSON exceeds {MAX_FINISH_REQUEST_BYTES} bytes")

    def decoded_chunks() -> Iterator[str]:
        nonlocal total_bytes
        data = prefix
        while data:
            total_bytes += len(data)
            check_finish_limit()
            if checksum is not None:
                checksum.update(data)
            if snapshot is not None:
                snapshot.write(data)
            yield decoder.decode(data)
            data = stream.read(MAX_STARS_REQUEST_BYTES)
        yield decoder.decode(b"", final=True)

    tokens = _large_json_tokens(chain.from_iterable(decoded_chunks()))
    if next(tokens, None) != "{":
        raise ProjectError("Saved effects request must be a JSON object")
    # Each open container retains only its parser state, bounded like the original
    # recursive generic JSON decoder. No decoded payload is constructed.
    stack = ["object-first"]
    for token in tokens:
        if not stack:
            raise ProjectError("Trailing saved request JSON")
        state = stack[-1]
        if state in ("object-first", "key"):
            if state == "object-first" and token == "}":
                stack.pop()
            elif token == "string" or token in _REVIEW_EFFECT_KEYS:
                if len(stack) == 1 and token in _REVIEW_EFFECT_KEYS:
                    if token == "stars":
                        # A positive classification always rejects this oversized body.
                        # Do not read its remaining bytes, even for the checksum.
                        raise ProjectError("Stars JSON exceeds 65536 bytes")
                    if token == "rim_light":
                        raise ProjectError("Rim Light JSON exceeds 65536 bytes")
                    keys.add(token)
                    check_finish_limit()
                stack[-1] = "colon"
            else:
                raise ProjectError("Invalid saved request object key")
        elif state == "colon":
            if token != ":":
                raise ProjectError("Missing saved request colon")
            stack[-1] = "object-value"
        elif state in ("object-end", "array-end"):
            if token == ("}" if state == "object-end" else "]"):
                stack.pop()
            elif token == ",":
                stack[-1] = "key" if state == "object-end" else "array-value"
            else:
                raise ProjectError("Invalid saved request separator")
        elif state == "array-first" and token == "]":
            stack.pop()
        else:
            stack[-1] = "object-end" if state == "object-value" else "array-end"
            if token in ("{", "["):
                if len(stack) >= sys.getrecursionlimit():
                    raise ProjectError("Saved request nesting is too deep")
                stack.append("object-first" if token == "{" else "array-first")
            elif token not in ("scalar", "string") and token not in _REVIEW_EFFECT_KEYS:
                raise ProjectError("Invalid saved request value")
    if stack or (checksum is not None and checksum.hexdigest() != expected_hash):
        raise ProjectError("Incomplete or changed saved effects request")
    return frozenset(keys)


def read_operation_request(path: Path) -> bytes:
    """Reject oversized bounded effects before decoding the generic CLI envelope."""
    with path.open("rb") as stream:
        prefix = stream.read(MAX_STARS_REQUEST_BYTES + 1)
        if len(prefix) <= MAX_STARS_REQUEST_BYTES:
            return prefix
        # Keep the originally classified bytes so a rewrite cannot turn the
        # generic fallback into an unbounded read of a different request.
        with tempfile.TemporaryFile() as snapshot:
            _large_effect_request_keys(stream, prefix, None, snapshot=snapshot)
            snapshot.seek(0)
            return snapshot.read()


def _read_retained_effect_request(
    path: Path,
    expected_sha256: str,
    *,
    known_stars: bool = False,
    known_rim: bool = False,
) -> tuple[frozenset[str], dict[str, Any] | None]:
    """Return hash-attested keys and the strict bounded Stars or Rim envelope, if present."""
    with path.open("rb") as stream:
        raw = stream.read(MAX_STARS_REQUEST_BYTES + 1)
        if len(raw) > MAX_STARS_REQUEST_BYTES:
            if known_stars:
                raise ProjectError("Stars JSON exceeds 65536 bytes")
            if known_rim:
                raise ProjectError("Rim Light JSON exceeds 65536 bytes")
            return _large_effect_request_keys(stream, raw, expected_sha256), None
    if digest(raw) != expected_sha256:
        raise ProjectError("Changed saved effects request hash")
    generic = json.loads(raw)
    if not isinstance(generic, dict):
        raise ProjectError("Invalid saved effects request")
    keys = _REVIEW_EFFECT_KEYS.intersection(generic)
    if known_stars and "stars" not in keys:
        raise ProjectError("Missing Stars operation in retained request")
    if known_rim and "rim_light" not in keys:
        raise ProjectError("Missing Rim Light operation in retained request")
    if "rim_light" in keys:
        from .rim_light_store import parse_rim_request

        return keys, parse_rim_request(raw)
    return keys, parse_stars_json(raw) if "stars" in keys else None


def retained_effect_request_keys(path: Path, expected_sha256: str) -> frozenset[str]:
    """Return the attested top-level effect flags used by native review."""
    try:
        keys, _ = _read_retained_effect_request(path, expected_sha256)
        return keys
    except ProjectError:
        raise
    except (OSError, ValueError, RecursionError) as error:
        raise ProjectError(f"Invalid retained effects request: {error}") from error


def _effects_request(
    project: Path,
    directory: Path,
    manifest: dict[str, Any],
    donor: dict[str, Any],
    size: tuple[int, int],
    *,
    changed_settings: bool,
) -> dict[str, Any] | None:
    path = revision_asset(project, directory, manifest, "request.json")
    reuse = manifest.get("effects_reuse", {})
    legacy_null_reuse = reuse is None and "stars" not in manifest and not changed_settings
    if legacy_null_reuse:
        reuse = {}
    if not isinstance(reuse, dict) or not isinstance(reuse.get("request", {}), dict):
        raise ProjectError("Invalid saved effects reuse request")
    keys, operation = _read_retained_effect_request(
        path,
        manifest["files"]["request.json"],
        known_stars=changed_settings or "stars" in reuse.get("request", {}),
        known_rim="rim_light" in reuse.get("request", {}),
    )
    from .rim_light_store import validate_rim_parent

    validate_rim_parent(manifest, donor, operation if "rim_light" in keys else None, size)
    if "rim_light" in keys:
        return None
    if operation is None:
        return None
    if legacy_null_reuse:
        raise ProjectError("Invalid saved effects reuse request")
    change = validate_stars_operation(operation, size)
    if (
        operation["developed_id"] != manifest["developed_id"]
        or operation["base_revision"] != manifest.get("parent")
        or operation["inputs_digest"] != manifest.get("inputs_digest")
        or operation["scope_xyxy"] != manifest.get("scope_xyxy")
    ):
        raise ProjectError("Stars request and saved revision identities differ")
    return change


def _validate_algorithm_edge(
    manifest: dict[str, Any], donor: dict[str, Any], change: dict[str, Any] | None
) -> None:
    reuse = manifest.get("effects_reuse")
    if reuse is None:
        reuse = {}
    if not isinstance(reuse, dict) or not isinstance(reuse.get("inputs", {}), dict):
        raise ProjectError("Invalid saved Stars algorithm witness")
    inputs = reuse.get("inputs", {})
    applying = change is not None and change["action"] in ("apply", "edit")
    editing = change is not None and change["action"] == "edit"
    witnessed = "stars_algorithm" in inputs
    target = target_stars_algorithm(change, donor.get("stars"))
    if (witnessed and (not applying or inputs["stars_algorithm"] != target)) or (
        editing and not witnessed
    ):
        raise ProjectError("Invalid saved Stars algorithm Apply witness")
    expected = STARS_ALGORITHM if applying and not witnessed else target
    record = manifest.get("stars", {})
    algorithm = record.get("algorithm")
    if algorithm != expected:
        raise ProjectError(
            "Saved Stars algorithm differs from the bound parent or retained request"
        )
    execution = reuse.get("execution")
    schema = record.get("schema_version", 1)
    authored = schema >= 2
    if authored and record["pattern_initialized"] != _pattern_initialized(
        donor.get("stars"), change
    ):
        raise ProjectError("Saved Stars seed initialization differs from the bound edit")
    if (
        execution is not None
        and algorithm is not None
        and (
            not isinstance(execution, dict)
            or not isinstance(execution.get("algorithms"), dict)
            or execution["algorithms"].get("stars") != algorithm
            or execution["algorithms"].get("authored_stars")
            != (AUTHORED_STARS_PROFILE if authored else None)
            or execution["algorithms"].get("stars_appearance")
            != (STARS_APPEARANCE_PROFILE if schema == 3 else None)
            or execution.get("version")
            != stars_execution_version(
                algorithm, rim_present="rim_light" in manifest, record_schema=schema
            )
        )
    ):
        raise ProjectError("Saved Stars algorithm differs from the execution identity")


def _plan_history(project: Path, directory: Path, manifest: dict[str, Any]) -> _HistoryVerification:
    from .legacy_checkpoint import has_checkpoint_history, validate_checkpoint_root
    from .rim_light_store import validate_rim_bindings, validate_rim_parent

    source = _read_json(project, "source.json")
    size = (source["metadata"]["width"], source["metadata"]["height"])
    checks = _HistoryVerification(project, size, manifest["assets"].get(PROTECTION_ROLE))
    seen: set[str] = set()
    checkpoint_ancestry: bool | None = None
    while True:
        revision = manifest["revision"]
        if revision in seen:
            raise ProjectError("Cycle in saved Stars inheritance")
        seen.add(revision)
        if (
            manifest.get("developed_id") != source["developed_id"]
            or type(manifest.get("schema_version")) is not int
            or manifest["schema_version"] != revision_schema_for_effects(manifest)
            or manifest.get("complete") is not True
        ):
            raise ProjectError("Invalid Stars revision source, schema or completeness")
        current = _record_settings(project, directory, manifest, size, checks)
        if current is not None:
            strict = parse_stars_json((directory / "manifest.json").read_bytes(), bounded=False)
            if _json_bytes(strict) != _json_bytes(manifest):
                raise ProjectError("Stars manifest changed during validation")
        kind = manifest.get("kind")
        parent = manifest.get("parent")
        if parent is None:
            if current is None:
                _validate_algorithm_edge(manifest, {}, None)
            if kind == "effects" and current is None and "checkpoint.json" in manifest["files"]:
                validate_checkpoint_root(project, directory, manifest)
                break
            if checkpoint_ancestry:
                raise ProjectError("Missing bound pre-Stars checkpoint root")
            if (
                current is not None
                or "rim_light" in manifest
                or kind == "effects"
                or (kind == "prepare" and manifest.get("parent_manifest_sha256") is not None)
            ):
                raise ProjectError("Initial prepare cannot inherit Stars without a bound parent")
            break
        if (
            not isinstance(parent, str)
            or re.fullmatch(r"rev-[0-9]{3,}", parent) is None
            or parent in seen
        ):
            raise ProjectError("Invalid or cyclic Stars parent revision")
        parent_dir = _asset(project, f"revisions/{parent}")
        raw = _asset(project, f"revisions/{parent}/manifest.json").read_bytes()
        donor = json.loads(raw)
        if not isinstance(donor, dict):
            raise ProjectError("Invalid Stars parent manifest")
        change = None
        if kind == "effects":
            inherited = donor.get("stars", {})
            if not isinstance(inherited, dict):
                raise ProjectError("Invalid Stars parent record")
            change = _effects_request(
                project,
                directory,
                manifest,
                donor,
                size,
                changed_settings=(
                    manifest.get("stars", {}).get("settings_sha256")
                    != inherited.get("settings_sha256")
                ),
            )
        _validate_algorithm_edge(manifest, donor, change)
        # Ordinary legacy effects can end this walk. Checkpoint descendants must
        # also bind every intervening edge back to the historical evidence.
        if (
            current is None
            and change is None
            and "stars" not in donor
            and "rim_light" not in manifest
            and "rim_light" not in donor
            and kind != "prepare"
            and donor.get("kind") != "prepare"
        ):
            if checkpoint_ancestry is None:
                checkpoint_ancestry = has_checkpoint_history(project)
            if not checkpoint_ancestry:
                break
        if (
            donor.get("revision") != parent
            or donor.get("developed_id") != source["developed_id"]
            or donor.get("complete") is not True
            or digest(raw) != manifest.get("parent_manifest_sha256")
        ):
            raise ProjectError("Invalid Stars parent manifest binding")
        validate_stars_edit_donor(change, digest(raw))
        if kind != "effects":
            validate_rim_parent(manifest, donor, None, size)
        if "rim_light" in manifest or "rim_light" in donor:
            validate_rim_bindings(parent_dir, donor)
        if (
            kind == "effects"
            and (current is not None or change is not None)
            and donor.get("kind") not in ("effects", "matte", "repair")
        ):
            raise ProjectError("Stars effects require a complete base")
        expected: dict[str, Any] | None
        if change is not None and change["action"] == "edit":
            from .presentations import verify_member_placement_origin

            placement = (
                (manifest.get("effects_reuse") or {}).get("inputs", {}).get("stars_placement")
            )
            edit = effective_stars_edit(
                change, donor.get("stars"), size, source["developed_id"], placement
            )
            expected = edit.settings
            if placement is not None:
                verify_member_placement_origin(project, placement)
            checks.add_edit(
                parent_dir, donor, edit, placement, extended=extended_stars_edit(change)
            )
        elif change is not None and change["action"] == "apply":
            expected = change["settings"]
        else:
            inherited = donor.get("stars")
            if inherited is not None and not isinstance(inherited, dict):
                raise ProjectError("Invalid inherited Stars record")
            expected = inherited["settings"] if inherited is not None else None
            if change is not None and expected is not None:
                expected = dict(expected, enabled=False)
        # A JSON-number equality check would silently conflate -0.0 with 0.0.
        if _json_bytes({"settings": current}) != _json_bytes({"settings": expected}):
            raise ProjectError("Saved Stars differ from the bound parent or the retained request")
        if kind == "prepare" and current is not None:
            checks.prepare_edge(directory, manifest, parent_dir, donor)
        if kind == "effects" and current is not None:
            for role in (PROTECTION_ROLE, ALPHA_ROLE):
                if manifest["assets"].get(role) != donor.get("assets", {}).get(role):
                    raise ProjectError(
                        "Stars effects changed the complete base alpha or protection"
                    )
        directory, manifest = parent_dir, donor
    return checks


def _check_stars_history(
    project: Path,
    directory: Path,
    manifest: dict[str, Any],
    *,
    pending: StarsEdit | None = None,
    placement: dict[str, Any] | None = None,
    extended: bool = False,
) -> None:
    try:
        checks = _plan_history(project, directory, manifest)
        if pending is not None:
            checks.add_edit(directory, manifest, pending, placement, extended=extended)
        checks.admit_edit_scans()
        if pending is None:
            checks.verify()
    except ProjectError:
        raise
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
        raise ProjectError(f"Invalid saved Stars revision: {error}") from error


def validate_stars_revision(project: Path, directory: Path, manifest: dict[str, Any]) -> None:
    """Validate Stars and prepare/inheritance witnesses before read-validation cache reuse."""
    _check_stars_history(project, directory, manifest)


def preflight_stars_edit_history(
    project: Path,
    directory: Path,
    manifest: dict[str, Any],
    edit: StarsEdit,
    placement: dict[str, Any] | None,
    *,
    extended: bool,
) -> None:
    """Admit a pending edit's cold history budget before creating its stage."""
    # An Effects edge preserves the donor's alpha and protection bindings.
    _check_stars_history(
        project, directory, manifest, pending=edit, placement=placement, extended=extended
    )


def stage_stars(
    project: Path,
    parent_revision_id: str | None,
    stage: Path,
    assets: dict[str, Any],
    manifest: dict[str, Any],
    request: dict[str, Any] | None = None,
    *,
    target_kind: str,
    current_alpha_role: str | None,
    current_lock_role: str,
    placement: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    prepared = target_kind == "prepare"
    if (
        target_kind not in _KINDS
        or current_lock_role != PROTECTION_ROLE
        or current_alpha_role != (None if prepared else ALPHA_ROLE)
        or (request is not None and target_kind != "effects")
    ):
        raise ProjectError("Invalid Stars target kind, request or current operand roles")
    old = manifest.get("stars")
    if old is None and request is None:
        return None
    if target_kind == "effects" and manifest.get("kind") not in ("matte", "effects", "repair"):
        raise ProjectError("Stars effects require a complete base")
    if parent_revision_id is None or parent_revision_id != manifest.get("revision"):
        raise ProjectError("Stars requires a bound donor revision")
    source = _read_json(project, "source.json")
    size = (source["metadata"]["width"], source["metadata"]["height"])
    if source["developed_id"] != manifest.get("developed_id"):
        raise ProjectError("Stars cannot transfer across developed sources")
    if old is not None:
        validate_stars_algorithm(old["algorithm"])
        if old["developed_id"] != source["developed_id"] or (old["width"], old["height"]) != size:
            raise ProjectError("Invalid Stars donor dimensions or developed source")
    change = validate_stars_request(request, size) if request is not None else None
    algorithm = target_stars_algorithm(change, old)
    if change is not None and change["action"] == "edit":
        settings = effective_stars_edit(
            change, old, size, source["developed_id"], placement
        ).settings
    elif change is not None and change["action"] == "apply":
        settings = change["settings"]
    elif old is None:
        return None
    else:
        settings = validate_stars_settings(old["settings"], size)
        if change is not None:
            settings["enabled"] = False
    assert algorithm is not None

    def bound_hash(role: str) -> str:
        path = stage_asset(project, stage, assets, role)
        with open_mask_pixels(path) as raster:
            expected_modes = ("L",) if role == current_lock_role else ("I;16", "I;16L", "I;16B")
            if raster.size != size or raster.mode not in expected_modes:
                raise ProjectError(f"Invalid Stars native precision or size for {role}")
        return _checksum(path)

    protection_hash = bound_hash(current_lock_role)
    alpha_hash = bound_hash(current_alpha_role) if current_alpha_role is not None else None
    raw = _json_bytes(settings)
    if len(raw) > MAX_STARS_REQUEST_BYTES:
        raise ProjectError("Saved Stars settings exceed 65536 bytes")
    schema = stars_record_schema(settings)
    (stage / "stars").mkdir()
    (stage / SETTINGS_ROLE).write_bytes(raw)
    return {
        "schema_version": schema,
        **({"pattern_initialized": _pattern_initialized(old, change)} if schema >= 2 else {}),
        **({"appearance_profile": STARS_APPEARANCE_PROFILE} if schema == 3 else {}),
        "algorithm": algorithm,
        "developed_id": source["developed_id"],
        "width": size[0],
        "height": size[1],
        "settings": settings,
        "settings_sha256": digest(raw),
        "protection_sha256": protection_hash,
        "alpha_sha256": alpha_hash,
    }


def _read_stars_plane(path: Path, size: tuple[int, int], *, alpha: bool) -> np.ndarray:
    with open_mask_pixels(path) as raster:
        modes = ("I;16", "I;16B", "I;16L") if alpha else ("L",)
        if raster.size != size or raster.mode not in modes:
            raise ProjectError("Invalid Stars native alpha or protection dimensions/precision")
        return np.array(raster, dtype=np.uint16 if alpha else np.uint8)


def saved_stars(
    project: Path,
    directory: Path,
    manifest: dict[str, Any],
    *,
    effects_off: bool = False,
    alpha16: np.ndarray | None = None,
    protection: np.ndarray | None = None,
) -> StarsOperands | None:
    """Read active authoritative operands from a validated revision or its owned stage."""
    record = manifest.get("stars")
    if (
        effects_off
        or record is None
        or manifest.get("kind") == "prepare"
        or record["alpha_sha256"] is None
        or not stars_active(record["settings"])
    ):
        return None
    size = (record["width"], record["height"])
    settings = record["settings"]
    pixels = size[0] * size[1]
    # Pillow, its byte export and the owning ndarray can briefly coexist during decode.
    decode_peak = max(
        pillow_mask_decode_bytes(size, "I;16") if alpha16 is None else 0,
        (2 * pixels if alpha16 is None else 0) + pillow_mask_decode_bytes(size, "L")
        if protection is None
        else 0,
    )
    if decode_peak + 2**20 > 512 * 2**20:
        raise ProjectError("Stars operand loading exceeds 512 MiB")
    if alpha16 is None:
        alpha16 = _read_stars_plane(
            revision_asset(project, directory, manifest, ALPHA_ROLE), size, alpha=True
        )
    if protection is None:
        protection = _read_stars_plane(
            revision_asset(project, directory, manifest, PROTECTION_ROLE), size, alpha=False
        )
    return StarsOperands(
        settings,
        make_star_catalog(settings["seed"], size, algorithm=record["algorithm"]),
        size,
        alpha16,
        protection,
        algorithm=record["algorithm"],
    )
