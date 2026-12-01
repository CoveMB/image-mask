"""One-project loopback review boundary; no filesystem URL routing or downloads."""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import re
import secrets
import threading
import time
import tomllib
import webbrowser
from collections import OrderedDict
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import numpy as np
import tifffile
from PIL import Image

from . import members, operations
from .assets import (
    open_mask_pixels,
    pillow_mask_decode_bytes,
    revision_asset,
    revision_hashes,
    saved_asset,
)
from .background import uses_backdrop_dither
from .background_pattern import (
    PatternOperands,
    PatternSettings,
    display_background,
    make_background_pattern,
    normalize_background_pattern,
    pattern_resource_bytes,
    pattern_visible,
    saved_pattern,
)
from .cloud import cloud_resource_bytes, cloud_visible
from .cloud_store import parse_cloud_json, read_cloud_area, saved_cloud, validate_cloud_request
from .export import (
    export_project,
    load_native_stars,
    load_result_finish,
    native_stars_preview_bytes,
    saved_layers,
)
from .framing import (
    FramingSaveUncertain,
    read_framing_preset,
    save_framing_preset,
)
from .guidance import coordinates
from .library import StorageConfig, validate_library_project
from .mist import (
    MAX_REQUEST_BYTES,
    PROTECTION_ROLE,
    parse_mist_json,
    read_mist_area,
    saved_mist,
    validate_mist_request,
)
from .project import (
    ProjectError,
    _json_bytes,
    _read_json,
    _root,
    _validate_assets,
    _validation_scope,
    accept_development,
    digest,
    read_project,
    read_revision,
)
from .review import review_panels
from .rim_light import default_rim_settings
from .rim_light_store import parse_rim_request, read_rim_area
from .series_framing import (
    SeriesSaveUncertain,
    _unique_object,
    parse_series_preset,
    portable_series_preset,
    read_series_settings,
    save_series_settings,
)
from .stars import (
    StarsOperands,
    StarViewport,
    default_stars_settings,
    particles_active,
    validate_stars_settings,
)
from .texture import TEXTURE_DEFAULTS, TEXTURE_PREFIX, parse_texture_json

_PATTERN_PREVIEW_MAX_BYTES = 2 * 1024**3
_SURFACE_IMPORT_PATH = "/api/surface-material-validate"
_SURFACE_DISCARD_PATH = "/api/surface-material-discard"
_FINISH_PREVIEW_PATH = "/api/result-finish-preview"
_STAR_SELECTION_PATH = "/api/stars-point/select"
_SURFACE_BODY_LIMIT = 12 * 2**20
_FINISH_FIELDS = ("surface_texture", "film_grain")

if TYPE_CHECKING:
    from .result_finish import ResultFinish
    from .surface_material import SurfaceMaterial


@dataclass(frozen=True)
class SurfaceDraftMaterial:
    owner: str
    generation: int
    token: str
    material: SurfaceMaterial


class ReviewServer(ThreadingHTTPServer):
    """Ephemeral server scoped to one validated project and one launch capability."""

    daemon_threads = True
    block_on_close = False

    def __init__(
        self,
        project: Path,
        model_cache: Path | None = None,
        sam_cache: Path | None = None,
        *,
        storage_config: StorageConfig | None = None,
        launch: ReviewServer | None = None,
    ):
        self.project = _root(project)
        read_project(self.project, validate_drafts=False)
        self.storage_config = storage_config
        validate_library_project(self.project, storage_config)
        self.model_cache = model_cache
        self.sam_cache = sam_cache
        self.token = secrets.token_urlsafe(32)
        self.action_lock = threading.Lock()
        self.framing_preview_lock = threading.Lock()
        self.surface_intake_lock = threading.Lock()
        self.surface_slot_lock = threading.Lock()
        self.surface_slot: SurfaceDraftMaterial | None = None
        self.surface_frozen: SurfaceMaterial | None = None
        self.surface_preview: SurfaceMaterial | None = None
        self.surface_generations: OrderedDict[str, int] = OrderedDict()
        self.action: dict[str, Any] = {"running": False, "error": None, "result": None}
        self.edge_preview: tuple[str, operations.EdgePreview] | None = None
        super().__init__(("127.0.0.1", 0), ReviewHandler)
        self.origin = f"http://127.0.0.1:{self.server_port}"
        self.host = f"127.0.0.1:{self.server_port}"
        self.launch = launch or self
        self.member_windows: dict[Path, ReviewServer] = {}
        self.member_windows_lock = threading.Lock()
        self.member_windows_closed = False
        self.member_handoffs: dict[str, tuple[str, float]] = {}

    def open_member(self, key: Any) -> str:
        location = members.member_location(self.project, self.storage_config)
        if location is None:
            raise ProjectError("Open a registered Library member first")
        kind, name = members.member_key(key)
        target = location[0] / kind / name
        # Membership is rechecked even for an existing window. Each member has its own
        # origin and capability so a stale tab cannot write into a different project.
        if members.member_location(target, self.storage_config) != (location[0], kind, name):
            raise ProjectError("Selected member does not belong to this photo")
        launch = self.launch
        with launch.member_windows_lock:
            if launch.member_windows_closed:
                raise ProjectError("This Library review window is closed")
            window = launch if target == launch.project else launch.member_windows.get(target)
            if window is None:
                window = ReviewServer(
                    target,
                    self.model_cache,
                    self.sam_cache,
                    storage_config=self.storage_config,
                    launch=launch,
                )
                try:
                    threading.Thread(target=window.serve_forever, daemon=True).start()
                except (OSError, RuntimeError) as error:
                    window.server_close()
                    raise ProjectError(f"Could not start the member window: {error}") from error
                launch.member_windows[target] = window
            now = time.monotonic()
            window.member_handoffs = {
                ticket: details
                for ticket, details in window.member_handoffs.items()
                if details[1] > now
            }
            if len(window.member_handoffs) >= 16:
                raise ProjectError("Too many pending member windows; retry after one minute")
            ticket = secrets.token_urlsafe(24)
            window.member_handoffs[ticket] = (self.origin, now + 60)
            return window.origin + "/open-member/" + ticket + "#" + window.token

    def consume_member_handoff(self, ticket: str, origin: str | None) -> bool:
        with self.launch.member_windows_lock:
            record = self.member_handoffs.get(ticket)
            if (
                record is None
                or record[1] < time.monotonic()
                or (origin is not None and origin != record[0])
            ):
                return False
            del self.member_handoffs[ticket]
            return True

    def server_close(self) -> None:
        if getattr(self, "launch", None) is self:
            with self.member_windows_lock:
                self.member_windows_closed = True
                windows = tuple(self.member_windows.values())
                self.member_windows.clear()
            for window in windows:
                window.shutdown()
                window.server_close()
        super().server_close()

    @_validation_scope()
    def snapshot(self) -> dict[str, Any]:
        from .effects import effects_stale

        # Capture action first: completion must never be paired with pre-action state.
        action = dict(self.action)
        # State pointers may advance during an active writer. Keep the established
        # action-first polling contract; only bind immutable source/revision bytes.
        captured = {"source.json": saved_asset(self.project, "source.json").read_bytes()}
        state = operations.operation_status(self.project, storage_config=self.storage_config)
        master, _ = _validate_assets(self.project, state, validate_drafts=False)
        height, width = master.shape[:2]
        state.update(
            dimensions_wh=[width, height],
            source_url=f"/image/source/{state['developed_id']}/0,0,{width},{height}",
        )
        state["action"] = action
        state["library_members"] = None
        state["stars_placement"] = None
        from .presentations import read_member_placement_data

        placement = None
        placement_error = None
        try:
            data = read_member_placement_data(self.project)
            if data is not None:
                placement, record = data
                read_revision(self.project, record["source_revision"], record["developed_id"])
                state["stars_placement"] = dict(
                    placement.record(), sha256=digest(_json_bytes(record))
                )
        except (OSError, ValueError, TypeError, KeyError) as error:
            placement = None
            placement_error = str(error)
        registered_member = members.member_location(self.project, self.storage_config)
        if registered_member:
            from .base_mask import BASE_MASK, read_base_mask

            photo, kind, name = registered_member
            registry = members.photo_registry(photo)
            state["library_members"] = {
                "current": {"kind": kind, "name": name},
                "featured": registry["featured"],
                "choices": [{"kind": e["kind"], "name": e["name"]} for e in registry["members"]],
                "selection": read_base_mask(self.project)
                if (self.project / BASE_MASK).exists()
                else None,
                "placement": placement.record() if placement else None,
                "placement_error": placement_error,
            }
        state.update(framing=None, framing_digest=None, framing_error=None)
        try:
            margins, preset_digest = read_framing_preset(
                self.project, state["developed_id"], (width, height)
            )
            state.update(framing=margins.to_dict(), framing_digest=preset_digest)
        except (OSError, ValueError, TypeError) as error:
            state["framing_error"] = str(error)
        state.update(series_settings=None, series_digest=None, series_error=None)
        try:
            settings, preset_digest = read_series_settings(
                self.project, state["developed_id"], (width, height)
            )
            state.update(series_settings=settings.to_dict(), series_digest=preset_digest)
        except (OSError, ValueError, TypeError) as error:
            state["series_error"] = str(error)
        state["draft_error"] = None
        try:
            state["inputs_digest"] = operations.draft_digest(self.project)
            state["guides"] = json.loads(saved_asset(self.project, "guides.json").read_bytes())
            state["recipe"] = tomllib.loads(saved_asset(self.project, "recipe.toml").read_text())
            read_project(self.project)
        except (OSError, ValueError, TypeError) as error:
            state["draft_error"] = str(error)
        try:
            state["pending"] = operations.pending_guidance(self.project)
        except ProjectError as error:
            state["pending"] = None
            state["draft_error"] = str(error)
        state["authoring_digest"] = operations.guidance_draft_digest(self.project)
        revisions = []
        for path in sorted(saved_asset(self.project, "revisions").glob("rev-*")):
            if re.fullmatch(r"rev-[0-9]{3,}", path.name):
                manifest, raw = self._validated_revision(path.name, state["developed_id"])
                captured[f"revisions/{path.name}/manifest.json"] = raw
                exposure_area = None
                if manifest.get("local_exposure", {}).get("area_sha256"):
                    exposure_area = json.loads(
                        saved_asset(
                            self.project, f"revisions/{path.name}/effects/exposure/area.json"
                        ).read_bytes()
                    )
                fade_area = None
                if manifest.get("shadow_fade", {}).get("area_sha256"):
                    fade_area = json.loads(
                        saved_asset(
                            self.project, f"revisions/{path.name}/effects/shadow-fade/area.json"
                        ).read_bytes()
                    )
                sharpening_area = None
                if manifest.get("local_sharpening", {}).get("area_sha256"):
                    sharpening_area = json.loads(
                        saved_asset(
                            self.project, f"revisions/{path.name}/effects/sharpening/area.json"
                        ).read_bytes()
                    )
                tone_curve = manifest.get("local_tone_curve")
                tone_curve_area = (
                    json.loads(
                        saved_asset(
                            self.project, f"revisions/{path.name}/effects/tone-curve/area.json"
                        ).read_bytes()
                    )
                    if tone_curve is not None and tone_curve["area_sha256"] is not None
                    else None
                )
                texture = manifest.get("local_texture")
                texture_state = {}
                if texture is not None:
                    location = f"revisions/{path.name}/"
                    texture_state = {
                        "local_texture": texture,
                        "texture_area": parse_texture_json(
                            saved_asset(
                                self.project, location + TEXTURE_PREFIX + "area.json"
                            ).read_bytes()
                        ),
                    }
                    if path.name == state["working_revision"]:
                        if texture["enabled"]:
                            alpha_current = not texture["stale"]
                        elif (
                            texture["alpha_sha256"] == revision_hashes(manifest)["base_alpha16.png"]
                        ):
                            alpha_current = True
                        else:
                            from .repair import scalar16

                            alpha_current = np.array_equal(
                                scalar16(saved_asset(self.project, location + "base_alpha16.png")),
                                scalar16(
                                    saved_asset(
                                        self.project, location + TEXTURE_PREFIX + "alpha16.png"
                                    )
                                ),
                            )
                        texture_state["texture_alpha_current"] = alpha_current
                reduction_areas = {}
                for target, version in (("spatial_fade", 2), ("shadow_fade", 3)):
                    if target in manifest:
                        reduction_areas[target] = (
                            json.loads(
                                saved_asset(
                                    self.project,
                                    f"revisions/{path.name}/effects/{target.replace('_', '-')}/reduction.json",
                                ).read_bytes()
                            )
                            if manifest[target]["schema_version"] == version
                            else {"schema_version": 1, "regions": []}
                        )
                exposure = dict(manifest.get("local_exposure", {"enabled": False, "stale": False}))
                if "local_exposure" in manifest and manifest["final_acceptable"]:
                    saved_review = json.loads(
                        saved_asset(
                            self.project, f"revisions/{path.name}/review/manifest.json"
                        ).read_bytes()
                    )
                    exposure["clipping"] = saved_review["local_exposure_clipping"]
                revisions.append(
                    {
                        "revision": path.name,
                        "kind": manifest["kind"],
                        "final_acceptable": manifest["final_acceptable"],
                        "has_alpha": "base_alpha16.png" in revision_hashes(manifest),
                        "candidates": [
                            {k: c[k] for k in ("id", "index", "score", "selected", "group_id")}
                            for c in manifest.get("candidates", [])
                        ],
                        "scope_xyxy": manifest.get("scope_xyxy"),
                        "draft_digest": manifest.get("draft_digest"),
                        "revision_manifest_sha256": digest(raw),
                        "color_cleanup": manifest.get(
                            "color_cleanup", {"enabled": False, "stale": False}
                        ),
                        "shading": manifest.get("shading", {"enabled": False, "stale": False}),
                        "local_exposure": exposure,
                        "exposure_area": exposure_area,
                        "shadow_fade": manifest.get(
                            "shadow_fade", {"enabled": False, "stale": False}
                        ),
                        "shadow_fade_area": fade_area,
                        "local_sharpening": manifest.get(
                            "local_sharpening", {"enabled": False, "stale": False}
                        ),
                        "sharpening_area": sharpening_area,
                        "local_tone_curve": tone_curve,
                        "tone_curve_area": tone_curve_area,
                        **texture_state,
                        "spatial_fade": manifest.get("spatial_fade"),
                        "fade_reduction_areas": reduction_areas,
                        "background": manifest.get("background"),
                        "background_light": manifest.get("background_light"),
                        "background_pattern": manifest.get("background_pattern"),
                        "stars": manifest.get("stars"),
                        "stars_pickable": bool(
                            manifest["final_acceptable"]
                            and "stars" in manifest
                            and particles_active(manifest["stars"]["settings"])
                            and not effects_stale(manifest)
                        ),
                        "rim_light": manifest.get("rim_light"),
                        "rim_area": read_rim_area(self.project, path, manifest)
                        if path.name == state["working_revision"] and "rim_light" in manifest
                        else None,
                        "alpha_sha256": revision_hashes(manifest).get("base_alpha16.png")
                        if manifest["final_acceptable"]
                        else None,
                        "cloud": manifest.get("cloud"),
                        "cloud_area": read_cloud_area(self.project, path, manifest)
                        if "cloud" in manifest
                        else None,
                        "mist": manifest.get("mist"),
                        "mist_area": read_mist_area(self.project, path, manifest)
                        if "mist" in manifest
                        else None,
                        **{kind: manifest.get(kind) for kind in _FINISH_FIELDS},
                        **{
                            kind + "_area": _read_json(path, kind.replace("_", "-") + "/area.json")
                            for kind in _FINISH_FIELDS
                            if kind in manifest and path.name == state["working_revision"]
                        },
                        "surface_material": _read_json(path, "surface-texture/material.json")
                        if "surface_texture" in manifest and path.name == state["working_revision"]
                        else None,
                        "hard_protection_sha256": revision_hashes(manifest)[PROTECTION_ROLE],
                        "tile_summary": {
                            k: manifest.get("model", {}).get(k)
                            for k in ("inferred_tiles", "reused_tiles")
                        },
                    }
                )
        state["revisions"] = revisions
        state["stars_defaults"] = default_stars_settings()
        state["rim_defaults"] = default_rim_settings((width, height))
        state["texture_defaults"] = TEXTURE_DEFAULTS
        from .film_grain import default_film_grain_settings
        from .surface_texture import default_surface_texture_settings

        state["film_grain_defaults"] = default_film_grain_settings()
        state["surface_texture_defaults"] = default_surface_texture_settings()
        if any(
            saved_asset(self.project, name).read_bytes() != raw for name, raw in captured.items()
        ):
            raise ProjectError("Stale snapshot source or revision manifest; retry")
        return state

    def _validated_revision(self, revision: str, developed_id: str) -> tuple[dict[str, Any], bytes]:
        if not isinstance(revision, str) or re.fullmatch(r"rev-[0-9]{3,}", revision) is None:
            raise ProjectError("Invalid saved revision identity")
        path = saved_asset(self.project, f"revisions/{revision}/manifest.json")
        raw = path.read_bytes()
        manifest = read_revision(self.project, revision, developed_id)
        if _json_bytes(json.loads(raw)) != _json_bytes(manifest) or path.read_bytes() != raw:
            raise ProjectError("Stale revision manifest; reload current project")
        return manifest, raw

    @staticmethod
    def _surface_owner(data: dict[str, Any]) -> tuple[str, int]:
        owner, generation = data.get("owner"), data.get("generation")
        if (
            not isinstance(owner, str)
            or re.fullmatch(r"[A-Za-z0-9_-]{22,128}", owner) is None
            or type(generation) is not int
            or not 0 <= generation < 2**53
        ):
            raise ValueError("Invalid Surface material owner or generation")
        return owner, generation

    def validate_surface_material(self, data: Any) -> dict[str, Any]:
        """Decode one bounded import while the HTTP intake gate is held."""
        from .surface_material import decode_surface_material

        if not isinstance(data, dict) or set(data) != {
            "owner",
            "generation",
            "display_name",
            "png_base64",
        }:
            raise ValueError("Invalid Surface material import fields")
        owner, generation = self._surface_owner(data)
        size_limit = 8 * 2**20
        encoded = data["png_base64"]
        if not isinstance(encoded, str) or len(encoded) > ((size_limit + 2) // 3) * 4:
            raise ValueError("Surface material exceeds 8 MiB encoded PNG limit")
        with self.surface_slot_lock:
            if self.surface_generations.get(owner, -1) >= generation:
                raise ProjectError("Surface material import was superseded")
            retained = {
                id(item): item
                for item in (
                    self.surface_frozen,
                    self.surface_preview,
                    self.surface_slot.material if self.surface_slot else None,
                )
                if item is not None
            }
            estimate = (80 * 2**20) + sum(
                len(item.canonical_png) + item.pixels16.nbytes for item in retained.values()
            )
            if estimate > 128 * 2**20:
                raise ValueError("Surface material intake exceeds its 128 MiB estimate")
        del retained
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as error:
            raise ValueError("Invalid Surface material base64") from error
        material = decode_surface_material(raw, display_name=data["display_name"])
        width, height = material.pixels16.shape[::-1]
        with Image.fromarray(material.pixels16) as image:
            preview = image.resize(
                (
                    max(1, width * min(160, max(width, height)) // max(width, height)),
                    max(1, height * min(160, max(width, height)) // max(width, height)),
                ),
                Image.Resampling.NEAREST,
            )
            with preview, io.BytesIO() as buffer:
                Image.fromarray(
                    np.rint(np.asarray(preview, dtype=np.float64) / 257).astype(np.uint8)
                ).save(buffer, format="PNG")
                viewing = base64.b64encode(buffer.getvalue()).decode("ascii")
        token = secrets.token_urlsafe(32)
        with self.surface_slot_lock:
            if self.surface_generations.get(owner, -1) >= generation:
                raise ProjectError("Surface material import was superseded")
            self.surface_slot = SurfaceDraftMaterial(owner, generation, token, material)
            self.surface_generations[owner] = generation
            self.surface_generations.move_to_end(owner)
            if len(self.surface_generations) > 64:
                self.surface_generations.popitem(last=False)
        return {
            "owner": owner,
            "generation": generation,
            "token": token,
            "canonical_png_sha256": material.descriptor["canonical_png_sha256"],
            "width": width,
            "height": height,
            "png_base64": viewing,
        }

    def discard_surface_material(self, data: Any) -> dict[str, bool]:
        if not isinstance(data, dict) or set(data) != {"owner", "generation", "token"}:
            raise ValueError("Invalid Surface material discard fields")
        owner, generation = self._surface_owner(data)
        with self.surface_slot_lock:
            slot = self.surface_slot
            if slot is None or (slot.owner, slot.generation, slot.token) != (
                owner,
                generation,
                data["token"],
            ):
                return {"discarded": False}
            self.surface_slot = None
            return {"discarded": True}

    def _freeze_finish_change(
        self, kind: str, change: Any
    ) -> tuple[dict[str, Any], SurfaceMaterial | None]:
        if not isinstance(change, dict):
            raise TypeError("Result finishing draft must be an object")
        material = change.get("material")
        if kind != "surface_texture" and "material" in change:
            raise ProjectError("Viewer material is only available for Surface texture")
        if not isinstance(material, dict):
            return change, None
        selector = material.get("kind")
        if (
            selector == "builtin"
            and set(material) == {"kind", "id"}
            or selector == "saved"
            and set(material) == {"kind", "canonical_png_sha256"}
        ):
            return change, None
        if selector != "token" or set(material) != {
            "kind",
            "owner",
            "generation",
            "token",
            "canonical_png_sha256",
        }:
            raise ProjectError(
                "Use a validated viewer material; file paths and provided material are CLI/internal only"
            )
        owner, generation = self._surface_owner(material)
        with self.surface_slot_lock:
            slot = self.surface_slot
            if (
                slot is None
                or (slot.owner, slot.generation, slot.token)
                != (owner, generation, material["token"])
                or slot.material.descriptor["canonical_png_sha256"]
                != material["canonical_png_sha256"]
            ):
                raise ProjectError(
                    "Viewer material changed or expired. Choose the grayscale PNG again."
                )
            return dict(
                change,
                material={
                    "kind": "provided",
                    "canonical_png_sha256": material["canonical_png_sha256"],
                },
            ), slot.material

    @_validation_scope()
    def preview_result_finish(self, data: Any) -> dict[str, Any]:
        from .effects import effects_stale
        from .result_finish import finish_resource_bytes
        from .result_finish_store import (
            finish_request_operands,
            preflight_result_finish,
            validate_finish_request,
        )
        from .surface_material import material_pyramid_bytes

        hashes = ("developed_id", "revision_manifest_sha256", "inputs_digest", "authoring_digest")
        if (
            not isinstance(data, dict)
            or set(data)
            != {*hashes, "effect_kind", "draft", "revision", "draft_version", "crop_xyxy", "view"}
            or data["effect_kind"] not in _FINISH_FIELDS
            or data["view"] not in ("result", "area")
            or type(data["draft_version"]) is not int
            or not 0 <= data["draft_version"] < 2**53
            or not isinstance(data["revision"], str)
            or re.fullmatch(r"rev-[0-9]{3,}", data["revision"]) is None
            or any(
                not isinstance(data[key], str) or re.fullmatch(r"[a-f0-9]{64}", data[key]) is None
                for key in hashes
            )
        ):
            raise ValueError("Invalid Result finishing preview fields")
        kind = data["effect_kind"]
        if not self.framing_preview_lock.acquire(blocking=False):
            raise ProjectError("Result finishing preview busy; retry after the current preview")
        try:
            draft, material = self._freeze_finish_change(kind, data["draft"])
            with self.surface_slot_lock:
                self.surface_preview = material
            revision = data["revision"]
            manifest_name = f"revisions/{revision}/manifest.json"
            captured = {
                name: saved_asset(self.project, name).read_bytes()
                for name in ("state.json", "source.json", manifest_name)
            }
            state = json.loads(captured["state.json"])
            source = json.loads(captured["source.json"])
            manifest = json.loads(captured[manifest_name])

            def recheck() -> None:
                if (
                    state["developed_id"] != data["developed_id"]
                    or source["developed_id"] != data["developed_id"]
                    or state["working_revision"] != revision
                    or digest(captured[manifest_name]) != data["revision_manifest_sha256"]
                    or operations.draft_digest(self.project) != data["inputs_digest"]
                    or operations.guidance_draft_digest(self.project) != data["authoring_digest"]
                    or any(
                        saved_asset(self.project, name).read_bytes() != raw
                        for name, raw in captured.items()
                    )
                ):
                    raise ProjectError(
                        "Stale Result finishing preview inputs; reload current project"
                    )
                self._freeze_finish_change(kind, data["draft"])

            recheck()
            if not manifest.get("final_acceptable") or effects_stale(manifest):
                raise ProjectError("Result finishing preview requires current complete appearance")
            native_size = (source["metadata"]["width"], source["metadata"]["height"])
            draft = validate_finish_request(
                kind, draft, data["developed_id"], native_size, viewer=True
            )
            if draft["action"] != "apply":
                raise ValueError("Result finishing preview needs a complete Apply draft")
            x0, y0, x1, y1 = coordinates(data["crop_xyxy"], *native_size, box=True)
            width, height = x1 - x0, y1 - y0
            longest = max(width, height)
            cap = min(1024, longest)
            display = (max(1, width * cap // longest), max(1, height * cap // longest))
            directory = saved_asset(self.project, f"revisions/{revision}")
            native_retained = 40 * native_size[0] * native_size[1] + 16 * 2**20
            if "cloud" in manifest and cloud_visible(manifest["cloud"]["settings"]):
                native_retained += cloud_resource_bytes(*native_size)
            if material is not None or draft.get("material", {}).get("kind") == "builtin":
                material_size = (512, 512) if material is None else material.pixels16.shape[::-1]
                native_retained += material_pyramid_bytes(material_size) + (
                    2**20
                    if material is None
                    else material.pixels16.nbytes + len(material.canonical_png)
                )

            def draft_finish_bytes(crop_size: tuple[int, int]) -> int:
                return finish_resource_bytes(
                    native_size,
                    crop_size,
                    retained_material_bytes=0,
                    pyramid_bytes=0,
                    rebuild_clear=bool(draft["clear_area"]["regions"]),
                    projected=False,
                )

            crop_bytes_per_pixel = 95
            crop_size = (width, height)
            retained = native_retained + crop_bytes_per_pixel * width * height
            preflight_result_finish(
                self.project,
                directory,
                manifest,
                native_size,
                crop_size,
                retained_bytes=retained,
            )
            if retained + draft_finish_bytes(crop_size) > _PATTERN_PREVIEW_MAX_BYTES:
                if (
                    native_retained + crop_bytes_per_pixel + draft_finish_bytes((1, 1))
                    > _PATTERN_PREVIEW_MAX_BYTES
                ):
                    raise ProjectError(
                        "Result finishing preview exceeds the 2 GiB estimate even at the smallest crop."
                    )
                raise ProjectError(
                    "Result finishing preview exceeds the 2 GiB estimate. Select a smaller crop."
                )
            checked, _ = self._validated_revision(revision, data["developed_id"])
            if checked != manifest:
                raise ProjectError("Stale Result finishing saved inputs")
            operands = finish_request_operands(
                self.project, directory, manifest, kind, draft, material_input=material
            )
            path = f"/image/result/{revision}/{x0},{y0},{x1},{y1}"
            png = self._image_png(
                path,
                result_size_wh=display,
                draft_finish=operands,
                finish_area=kind if data["view"] == "area" else None,
            )
            label = (
                "Unapplied Surface texture preview"
                if kind == "surface_texture"
                else "Unapplied Film grain preview"
            )
            if data["view"] == "area":
                label = (
                    "Affected area overlay · target, tonal weight and clearance · Amount excluded"
                )
            elif (
                not draft["settings"]["enabled"]
                or not draft["settings"]["amount"]
                or self._image_png(
                    path + "/" + kind.replace("_", "-") + "-off",
                    result_size_wh=display,
                    draft_finish=operands,
                )
                == png
            ):
                label += " · No visible effect"
            if display != (width, height):
                label += " · Reduced RGB8 view"
            self._validated_revision(revision, data["developed_id"])
            recheck()
            return {
                key: data[key]
                for key in (*hashes, "effect_kind", "revision", "draft_version", "view")
            } | {
                "crop_xyxy": [x0, y0, x1, y1],
                "display_dimensions_wh": list(display),
                "scale_xy": [display[0] / width, display[1] / height],
                "label": label,
                "png_base64": base64.b64encode(png).decode("ascii"),
            }
        finally:
            with self.surface_slot_lock:
                self.surface_preview = None
            self.framing_preview_lock.release()

    @_validation_scope()
    def create_appearance_recipe(self, data: Any) -> dict[str, Any]:
        return self._appearance_recipe(data, create=True)

    @_validation_scope()
    def validate_appearance_recipe(self, data: Any) -> dict[str, Any]:
        return self._appearance_recipe(data, create=False)

    @_validation_scope()
    def preview_appearance_layout(self, data: Any) -> dict[str, Any]:
        return self._appearance_recipe(data, create=False, layout_preview=True)

    def _appearance_recipe(
        self, data: Any, *, create: bool, layout_preview: bool = False
    ) -> dict[str, Any]:
        """Bounded read-only recipe transport with the same saved-target guard as previews."""
        from .appearance_recipes import (
            appearance_recipe_form_values,
            appearance_recipe_from_revision,
            parse_appearance_recipe,
            spatial_layout_proposal,
            spatial_layout_scalar_defaults,
        )
        from .export import validated_layer_inputs
        from .series_framing import nonzero_alpha_bounds

        required = {"developed_id", "revision", "revision_manifest_sha256"} | (
            {"name", "sections", "reference_shape_id", "include_reference"}
            if create
            else {"recipe_json"}
        )
        if layout_preview:
            required |= {
                "inputs_digest",
                "authoring_digest",
                "spatial_draft",
                "spatial_draft_version",
                "mode",
            }
        admitted = [required]
        if not create and not layout_preview:
            admitted.append(required | {"layout_defaults_shape"})
        if not isinstance(data, dict) or set(data) not in admitted:
            raise ValueError("Invalid appearance recipe structured fields")
        if layout_preview and (
            type(data["spatial_draft_version"]) is not int
            or data["spatial_draft_version"] < 0
            or data["mode"] not in ("add_arcs", "replace")
        ):
            raise ValueError("Invalid appearance layout mode or spatial draft version")
        revision, manifest_hash = data["revision"], data["revision_manifest_sha256"]
        if (
            (revision is None) != (manifest_hash is None)
            or (create or layout_preview)
            and revision is None
            or revision is not None
            and (
                not isinstance(revision, str)
                or re.fullmatch(r"rev-[0-9]{3,}", revision) is None
                or not isinstance(manifest_hash, str)
                or re.fullmatch(r"[a-f0-9]{64}", manifest_hash) is None
            )
            or not create
            and not isinstance(data["recipe_json"], str)
        ):
            raise ValueError("Invalid appearance recipe revision/hash pair or JSON text")
        if not self.framing_preview_lock.acquire(blocking=False):
            raise ProjectError("Appearance preview busy; retry after the current preview")
        try:
            captured = {
                name: saved_asset(self.project, name).read_bytes()
                for name in ("state.json", "source.json")
            }
            state = read_project(self.project, validate_drafts=False)
            if data["developed_id"] != state["developed_id"]:
                raise ProjectError("Stale appearance recipe source")
            binding = {
                "developed_id": state["developed_id"],
                "revision": revision,
                "revision_manifest_sha256": manifest_hash,
                "working_revision": state["working_revision"],
                "inputs_digest": operations.draft_digest(self.project),
                "authoring_digest": operations.guidance_draft_digest(self.project),
            }
            if layout_preview and (
                revision != state["working_revision"]
                or any(data[key] != binding[key] for key in ("inputs_digest", "authoring_digest"))
            ):
                raise ProjectError(
                    "Stale appearance layout: use the current working revision and drafts"
                )
            if revision is None:
                if state["working_revision"] is not None:
                    raise ProjectError("Stale appearance target: select the current saved revision")
            else:
                _, raw = self._validated_revision(revision, state["developed_id"])
                if digest(raw) != manifest_hash:
                    raise ProjectError("Stale appearance recipe revision manifest")
                captured[f"revisions/{revision}/manifest.json"] = raw
            result: dict[str, Any]
            if create:
                assert revision is not None
                result = {
                    "recipe_json": appearance_recipe_from_revision(
                        self.project,
                        revision,
                        manifest_hash,
                        data["name"],
                        data["sections"],
                        data["reference_shape_id"],
                        data["include_reference"],
                    ).decode("utf-8")
                }
            else:
                try:
                    recipe = parse_appearance_recipe(data["recipe_json"].encode("utf-8"))
                    converted_recipe = recipe
                    if "layout_defaults_shape" in data:
                        if (
                            recipe["schema_version"] != 2
                            or "spatial_layout" not in recipe["sections"]
                        ):
                            raise ValueError("Settings-only selection requires a v2 spatial layout")
                        defaults = spatial_layout_scalar_defaults(
                            recipe["sections"]["spatial_layout"], data["layout_defaults_shape"]
                        )
                        converted_recipe = {
                            **recipe,
                            "schema_version": 1,
                            "sections": {
                                key: value
                                for key, value in recipe["sections"].items()
                                if key != "spatial_layout"
                            }
                            | {"spatial_fade": defaults},
                        }
                    if layout_preview and "spatial_layout" not in recipe["sections"]:
                        raise ValueError("Choose a recipe containing a spatial layout")
                except (ValueError, UnicodeError) as error:
                    raise ValueError(str(error)) from error
                master, _ = _validate_assets(self.project, state, validate_drafts=False)
                height, width = master.shape[:2]
                bounds = None
                if revision is not None:
                    _, alpha, _ = validated_layer_inputs(
                        self.project, revision, state["developed_id"]
                    )
                    bounds = nonzero_alpha_bounds(alpha)
                if layout_preview:
                    if bounds is None:
                        raise ProjectError(
                            "A complete saved matte with nonzero alpha is required for layout"
                        )
                    layout = recipe["sections"]["spatial_layout"]
                    proposal = spatial_layout_proposal(
                        layout,
                        data["spatial_draft"],
                        bounds,
                        (width, height),
                        data["mode"],
                        [str(uuid4()) for _ in layout["arcs"]],
                    )
                    warnings = []
                    if data["mode"] == "add_arcs" and not proposal["arcs_enabled"]:
                        warnings.append("Target arc group is OFF; loading arcs will not enable it.")
                    result = {
                        "spatial_fade": proposal,
                        "warnings": warnings,
                        "spatial_draft_version": data["spatial_draft_version"],
                        "mode": data["mode"],
                    }
                else:
                    result = {
                        "recipe": recipe,
                        **appearance_recipe_form_values(converted_recipe, bounds, (width, height)),
                    }
            read_project(self.project, validate_drafts=False)
            if revision is not None:
                self._validated_revision(revision, state["developed_id"])
            if (
                any(
                    saved_asset(self.project, name).read_bytes() != raw
                    for name, raw in captured.items()
                )
                or operations.draft_digest(self.project) != binding["inputs_digest"]
                or operations.guidance_draft_digest(self.project) != binding["authoring_digest"]
            ):
                raise ProjectError(
                    "Stale appearance recipe target or drafts changed during validation"
                )
            return {**binding, **result}
        finally:
            self.framing_preview_lock.release()

    @_validation_scope()
    def generate_background_pattern(self, data: Any) -> dict[str, Any]:
        from .background_pattern_generation import default_pattern_seed, generate_background_pattern

        binding, native_wh, captured = self._pattern_target(data, {"style", "seed"})
        style = data["style"]
        seed = data["seed"]
        try:
            if seed is None:
                seed = default_pattern_seed(binding["developed_id"], style)
            shapes = generate_background_pattern(style, seed, *native_wh)
        except ProjectError as error:
            raise ValueError(str(error)) from error
        self._pattern_target(data, {"style", "seed"}, admitted=captured)
        return {**binding, "version": 1, "style": style, "seed": seed, "shapes": shapes}

    @_validation_scope()
    def preview_background_pattern(self, data: Any) -> dict[str, Any]:
        if not self.framing_preview_lock.acquire(blocking=False):
            raise ProjectError("Background pattern preview busy; retry after the current preview")
        try:
            fields = {"crop_xyxy", "background_pattern"}
            binding, native_wh, captured = self._pattern_target(data, fields)
            crop = coordinates(data["crop_xyxy"], *native_wh, box=True)
            try:
                settings = normalize_background_pattern(data["background_pattern"], *native_wh)
            except ProjectError as error:
                raise ValueError(str(error)) from error
            x0, y0, x1, y1 = crop
            width, height = x1 - x0, y1 - y0
            limit = min(1024, max(width, height))
            size = (
                max(1, width * limit // max(width, height)),
                max(1, height * limit // max(width, height)),
            )
            path = f"/image/result/{binding['revision']}/" + ",".join(map(str, crop))
            self._check_pattern_inputs(captured, binding["inputs_digest"])
            png = self._image_png(path, draft_pattern=settings, result_size_wh=size)
            self._pattern_target(data, fields, admitted=captured)
            return {
                **binding,
                "crop_xyxy": crop,
                "settings_sha256": digest(_json_bytes(dict(settings))),
                "png_base64": base64.b64encode(png).decode("ascii"),
                "display_dimensions_wh": list(size),
                "scale_xy": [size[0] / width, size[1] / height],
                "label": "RGB8 preview of unapplied Background pattern",
            }
        finally:
            self.framing_preview_lock.release()

    def _admit_pattern_preview(
        self, data: dict[str, Any], source: dict[str, Any], manifest: dict[str, Any]
    ) -> None:
        """Check bound metadata before project validation decodes the native master."""
        try:
            metadata = source["metadata"]
            native_wh = (metadata["width"], metadata["height"])
            if any(type(axis) is not int or axis < 1 for axis in native_wh):
                raise ProjectError("Invalid Background pattern source dimensions")
            x0, y0, x1, y1 = coordinates(data["crop_xyxy"], *native_wh, box=True)
            width, height = x1 - x0, y1 - y0
            # Account for decoded source, matte, backdrop and effect layers at
            # native size, then float64 review planes at crop size and RGB8 encoding.
            native_width, native_height = native_wh
            estimated_peak_bytes = (
                40 * native_width * native_height
                + 160 * width * height
                + pattern_resource_bytes(width, height)
                + 16 * 1024**2
            )
            if cloud_visible(manifest.get("cloud", {}).get("settings")):
                estimated_peak_bytes += cloud_resource_bytes(*native_wh)
            stars = manifest.get("stars")
            if stars is not None and estimated_peak_bytes <= _PATTERN_PREVIEW_MAX_BYTES:
                estimated_peak_bytes += native_stars_preview_bytes(
                    validate_stars_settings(stars["settings"], native_wh),
                    native_wh,
                    StarViewport((width, height), (x0, y0), (1, 1)),
                    algorithm=stars["algorithm"],
                )
            if estimated_peak_bytes > _PATTERN_PREVIEW_MAX_BYTES:
                raise ValueError(
                    "Background pattern preview exceeds the 2 GiB render budget. "
                    "Select a smaller crop and try again."
                )
            master = saved_asset(self.project, f"assets/developed/{data['developed_id']}.tif")
            with tifffile.TiffFile(master) as image:
                if image.pages[0].shape != (native_wh[1], native_wh[0], 3):
                    raise ProjectError("Background pattern source dimensions differ from master")
        except (KeyError, IndexError, TypeError, AttributeError) as error:
            raise ProjectError("Invalid saved Background pattern preview metadata") from error

    def _check_pattern_inputs(self, captured: dict[str, bytes], inputs_digest: str) -> None:
        if operations.draft_digest(self.project) != inputs_digest or any(
            saved_asset(self.project, name).read_bytes() != raw for name, raw in captured.items()
        ):
            raise ProjectError("Stale Background pattern working inputs; reload saved pattern")

    def _pattern_target(
        self,
        data: Any,
        fields: set[str],
        *,
        admitted: dict[str, bytes] | None = None,
    ) -> tuple[dict[str, str], tuple[int, int], dict[str, bytes]]:
        from .effects import effects_stale

        keys = ("developed_id", "revision", "revision_manifest_sha256", "inputs_digest")
        if (
            not isinstance(data, dict)
            or set(data) != set(keys) | fields
            or any(
                not isinstance(data[key], str) or re.fullmatch("[a-f0-9]{64}", data[key]) is None
                for key in ("developed_id", "revision_manifest_sha256", "inputs_digest")
            )
            or not isinstance(data["revision"], str)
            or re.fullmatch("rev-[0-9]{3,}", data["revision"]) is None
        ):
            raise ValueError("Invalid Background pattern request fields")
        revision = data["revision"]
        captured = {
            name: saved_asset(self.project, name).read_bytes()
            for name in ("state.json", "source.json")
        }
        state_metadata = json.loads(captured["state.json"])
        source = json.loads(captured["source.json"])
        if (
            not isinstance(state_metadata, dict)
            or not isinstance(source, dict)
            or data["developed_id"] != source.get("developed_id")
            or data["developed_id"] != state_metadata.get("developed_id")
            or revision != state_metadata.get("working_revision")
            or data["inputs_digest"] != operations.draft_digest(self.project)
        ):
            raise ProjectError("Stale Background pattern working inputs; reload saved pattern")
        manifest_name = f"revisions/{revision}/manifest.json"
        raw = saved_asset(self.project, manifest_name).read_bytes()
        captured[manifest_name] = raw
        if digest(raw) != data["revision_manifest_sha256"]:
            raise ProjectError("Stale Background pattern revision manifest; reload saved pattern")

        if admitted is not None:
            if captured != admitted:
                raise ProjectError("Stale Background pattern working inputs; reload saved pattern")
        elif "crop_xyxy" in fields:
            self._admit_pattern_preview(data, source, json.loads(raw))
        self._check_pattern_inputs(captured, data["inputs_digest"])
        state = read_project(self.project, validate_drafts=False)
        if data["developed_id"] != state["developed_id"] or revision != state["working_revision"]:
            raise ProjectError("Stale Background pattern working inputs; reload saved pattern")
        manifest, validated_raw = self._validated_revision(revision, state["developed_id"])
        if validated_raw != raw:
            raise ProjectError("Stale Background pattern revision manifest; reload saved pattern")
        if not manifest["final_acceptable"] or effects_stale(manifest):
            raise ProjectError(
                "Background pattern requires a complete working Result with current effects"
            )
        master, _ = _validate_assets(self.project, state, validate_drafts=False)
        self._check_pattern_inputs(captured, data["inputs_digest"])
        return {key: data[key] for key in keys}, (master.shape[1], master.shape[0]), captured

    @_validation_scope()
    def preview_star_point(self, data: Any) -> dict[str, Any]:
        """Classify a point against the bound working Result without editing the project."""
        from .presentations import member_placement_from_record
        from .stars import STARS_MAX_VISITS, validate_star_points
        from .stars_store import current_stars_placement, star_position_in_view

        if (
            not isinstance(data, dict)
            or set(data)
            != {"developed_id", "revision", "revision_manifest_sha256", "view", "center_xy"}
            or any(
                not isinstance(data[key], str) or re.fullmatch(r"[0-9a-f]{64}", data[key]) is None
                for key in ("developed_id", "revision_manifest_sha256")
            )
            or not isinstance(data["view"], str)
            or (data["view"] != "native" and re.fullmatch(r"[0-9a-f]{64}", data["view"]) is None)
        ):
            raise ValueError("Invalid Stars point preview")
        if not self.framing_preview_lock.acquire(blocking=False):
            raise ProjectError("Stars point preview busy")
        try:
            state = _read_json(self.project, "state.json")
            source = _read_json(self.project, "source.json")
            if (data["revision"], data["developed_id"]) != (
                state["working_revision"],
                source["developed_id"],
            ) or not state["working_revision"]:
                raise ProjectError("Stale Stars working Result")
            metadata = source["metadata"]
            size = metadata["width"], metadata["height"]
            point = validate_star_points(
                [{"id": "preview", "role": "background", "center_xy": data["center_xy"]}],
                size,
                saved=False,
            )[0]
            x, y = point["center_xy"]
            placement = current_stars_placement(self.project, data["view"])
            geometry = (
                None
                if placement is None
                else member_placement_from_record(placement, data["developed_id"])
            )
            native = star_position_in_view((x, y), size, geometry)
            placed = geometry is not None
            raster_passes = 2 + int(native and placed)
            matte_bytes = pillow_mask_decode_bytes(size, "I;16", numpy_copy=placed)
            lock_bytes = pillow_mask_decode_bytes(size, "L", numpy_copy=False) if native else 0
            layout_scratch = 128 * size[0] if placed else 0
            if (
                raster_passes * size[0] * size[1] > STARS_MAX_VISITS
                or matte_bytes + lock_bytes + layout_scratch > 512 * 2**20
            ):
                raise ProjectError("Stars point preview exceeds its work or memory budget")
            manifest, raw = self._validated_revision(data["revision"], data["developed_id"])
            if not manifest["final_acceptable"] or digest(raw) != data["revision_manifest_sha256"]:
                raise ProjectError("Stale Stars revision or incomplete Result")
            alpha, protected = 0, False
            directory = saved_asset(self.project, f"revisions/{data['revision']}")
            pixel = int(x), int(y)
            with open_mask_pixels(
                revision_asset(self.project, directory, manifest, "base_alpha16.png")
            ) as mask:
                if geometry is not None:
                    geometry.layout(np.array(mask, dtype=np.uint16))
                if native:
                    sample = mask.getpixel(pixel)
                    if type(sample) is not int:
                        raise ProjectError("Invalid Stars preview matte sample")
                    alpha = sample
            if native:
                with open_mask_pixels(
                    revision_asset(self.project, directory, manifest, PROTECTION_ROLE)
                ) as mask:
                    protected = bool(mask.getpixel(pixel))
            if (
                _read_json(self.project, "state.json")["working_revision"] != data["revision"]
                or saved_asset(
                    self.project, f"revisions/{data['revision']}/manifest.json"
                ).read_bytes()
                != raw
                or current_stars_placement(self.project, data["view"]) != placement
            ):
                raise ProjectError("Stale Stars point preview")
            return {
                "padding": not native,
                "alpha": alpha,
                "protected": protected,
                "suggested_role": "foreground" if alpha and not protected else "background",
            }
        finally:
            self.framing_preview_lock.release()

    @_validation_scope()
    def select_star_point(self, data: Any) -> dict[str, Any]:
        """Read a bounded page of the visible saved catalogue on the working Result."""
        from .effects import effects_stale
        from .presentations import member_placement_from_record
        from .stars import (
            MAX_STAR_SELECTION_OFFSET,
            STARS_MAX_VISITS,
            find_star_candidates,
            star_selection_visits,
            validate_star_points,
        )
        from .stars_store import current_stars_placement, saved_stars

        if (
            not isinstance(data, dict)
            or set(data)
            != {
                "developed_id",
                "revision",
                "revision_manifest_sha256",
                "inputs_digest",
                "view",
                "center_xy",
                "visible_xyxy",
                "screen_scale_xy",
                "offset",
            }
            or any(
                not isinstance(data[key], str) or re.fullmatch(r"[0-9a-f]{64}", data[key]) is None
                for key in ("developed_id", "revision_manifest_sha256", "inputs_digest")
            )
            or not isinstance(data["view"], str)
            or (data["view"] != "native" and re.fullmatch(r"[0-9a-f]{64}", data["view"]) is None)
            or not isinstance(data["revision"], str)
            or re.fullmatch(r"rev-[0-9]{3,}", data["revision"]) is None
            or type(data["offset"]) is not int
            or not 0 <= data["offset"] <= MAX_STAR_SELECTION_OFFSET
        ):
            raise ValueError("Invalid Stars selection request")
        scale = data["screen_scale_xy"]
        if (
            type(scale) is not list
            or len(scale) != 2
            or any(type(value) not in (int, float) or not 1e-6 <= value <= 16384 for value in scale)
        ):
            raise ValueError("Invalid Stars selection display scale")
        if not self.framing_preview_lock.acquire(blocking=False):
            raise ProjectError("Stars lookup busy; try again")
        try:
            revision, developed = data["revision"], data["developed_id"]
            paths = [
                saved_asset(self.project, name)
                for name in (
                    "state.json",
                    "source.json",
                    f"revisions/{revision}/manifest.json",
                )
            ]
            current, source_raw, raw = snapshot = tuple(path.read_bytes() for path in paths)
            state, source, metadata = json.loads(current), json.loads(source_raw), json.loads(raw)
            if (
                revision != state["working_revision"]
                or developed != state["developed_id"]
                or developed != source["developed_id"]
                or digest(raw) != data["revision_manifest_sha256"]
                or operations.draft_digest(self.project) != data["inputs_digest"]
            ):
                raise ProjectError("Stale Stars selection; reload the working Result")
            record = metadata.get("stars")
            if not metadata["final_acceptable"] or effects_stale(metadata) or record is None:
                raise ProjectError("Select star requires a working Result with current Stars")
            size = source["metadata"]["width"], source["metadata"]["height"]
            values = validate_stars_settings(record["settings"], size)
            if not particles_active(values):
                raise ProjectError("Select star requires visible saved Stars")
            point = validate_star_points(
                [{"id": "selection", "role": "background", "center_xy": data["center_xy"]}],
                size,
                saved=False,
            )[0]
            x, y = point["center_xy"]
            placement = current_stars_placement(self.project, data["view"])
            geometry = (
                None if placement is None else member_placement_from_record(placement, developed)
            )
            width, height = size if geometry is None else geometry.output_dimensions_wh
            dx, dy = (0, 0) if geometry is None else geometry.translation_xy
            visible = data["visible_xyxy"]
            if (
                type(visible) is not list
                or len(visible) != 4
                or any(type(value) not in (int, float) for value in visible)
                or not 0 <= visible[0] < visible[2] <= width
                or not 0 <= visible[1] < visible[3] <= height
            ):
                raise ValueError("Invalid Stars selection visible bounds")
            left, top, right, bottom = visible
            if not (left <= x + dx < right and top <= y + dy < bottom):
                raise ProjectError("Stars selection is outside the displayed Result")
            pixels = size[0] * size[1]
            work = star_selection_visits(values, size, record["algorithm"]) + (
                pixels if geometry else 0
            )
            matte_decode_bytes = pillow_mask_decode_bytes(size, "I;16")
            peak = max(
                matte_decode_bytes,
                2 * pixels + pillow_mask_decode_bytes(size, "L"),
                3 * pixels + (128 * size[0] if geometry else 0),
            )
            if metadata.get("local_exposure") is not None:
                # Cold validation retains three scalar16 planes while decoding the fourth.
                peak = max(peak, 6 * pixels + matte_decode_bytes)
            if work > STARS_MAX_VISITS or peak + 8 * 2**20 > 512 * 2**20:
                raise ProjectError("Stars selection exceeds its work or memory budget")
            manifest, checked = self._validated_revision(revision, developed)
            if checked != raw:
                raise ProjectError("Stale Stars selection revision")
            operands = saved_stars(self.project, paths[-1].parent, manifest)
            if operands is None:
                raise ProjectError("Select star requires an active saved Result")
            if geometry is not None:
                geometry.layout(operands.alpha16)
            matches = find_star_candidates(
                operands,
                (x, y),
                (left - dx, top - dy, right - dx, bottom - dy),
                (scale[0], scale[1]),
                data["offset"],
            )
            if (
                any(
                    path.read_bytes() != before
                    for path, before in zip(paths, snapshot, strict=True)
                )
                or operations.draft_digest(self.project) != data["inputs_digest"]
                or current_stars_placement(self.project, data["view"]) != placement
            ):
                raise ProjectError("Stale Stars selection; reload the working Result")
            return matches
        finally:
            self.framing_preview_lock.release()

    @_validation_scope()
    def preview_framing(self, data: Any, *, series_mode: bool = False) -> dict[str, Any]:
        """Read-only final-result preview; never author or publish native assets."""
        if (
            not isinstance(data, dict)
            or set(data)
            != {
                "developed_id",
                "revision",
                "revision_manifest_sha256",
                "settings" if series_mode else "margins",
            }
            or not isinstance(data["revision_manifest_sha256"], str)
            or re.fullmatch("[a-f0-9]{64}", data["revision_manifest_sha256"]) is None
        ):
            raise ValueError("Invalid framing preview structured fields")
        if not self.framing_preview_lock.acquire(blocking=False):
            raise ProjectError("Framing preview busy; retry after the current preview")
        try:
            captured = {
                name: saved_asset(self.project, name).read_bytes()
                for name in ("state.json", "source.json")
            }
            state = read_project(self.project, validate_drafts=False)
            if state["developed_id"] != data["developed_id"]:
                raise ProjectError("Stale framing preview source")
            manifest, raw = self._validated_revision(data["revision"], state["developed_id"])
            if digest(raw) != data["revision_manifest_sha256"]:
                raise ProjectError("Stale framing preview revision manifest")
            captured[f"revisions/{data['revision']}/manifest.json"] = raw
            from .review import render_presentation_preview

            source, _ = _validate_assets(self.project, state, validate_drafts=False)
            del source
            pixels, preview_record = render_presentation_preview(
                self.project,
                data["revision"],
                state["developed_id"],
                manifest,
                {"mode": "match-series" if series_mode else "add-margins", **data},
            )
            with io.BytesIO() as buffer:
                image = Image.fromarray(pixels)
                try:
                    image.save(buffer, format="PNG")
                finally:
                    image.close()
                png_base64 = base64.b64encode(buffer.getvalue()).decode("ascii")
            self._validated_revision(data["revision"], state["developed_id"])
            if any(
                saved_asset(self.project, name).read_bytes() != value
                for name, value in captured.items()
            ):
                raise ProjectError("Stale framing preview inputs changed while rendering")
            return {
                "developed_id": state["developed_id"],
                "revision": data["revision"],
                "revision_manifest_sha256": digest(raw),
                **{key: value for key, value in preview_record.items() if key != "mode"},
                "png_base64": png_base64,
            }
        finally:
            self.framing_preview_lock.release()

    @_validation_scope()
    def preview_spatial(self, data: Any) -> dict[str, Any]:
        return self._preview_spatial(data, reduction=False)

    @_validation_scope()
    def preview_fade_reduction(self, data: Any) -> dict[str, Any]:
        return self._preview_spatial(data, reduction=True)

    def _preview_spatial(self, data: Any, *, reduction: bool) -> dict[str, Any]:
        """Read one bound saved field/comparison under the existing bounded preview guard."""
        required = {"developed_id", "revision", "revision_manifest_sha256", "crop_xyxy", "view"}
        if reduction:
            required.add("target")
        if (
            not isinstance(data, dict)
            or data.get("view")
            not in (
                ("off", "coverage") if reduction else ("off", "combined", "effective", "selected")
            )
            or reduction
            and data.get("target") not in ("spatial_fade", "shadow_fade")
            or set(data)
            != required
            | ({"shape_id"} if data.get("view") == "selected" else set())
            | ({"panel"} if data.get("view") == "off" and "panel" in data else set())
            or data.get("view") == "off"
            and data.get("panel", "result") not in ("result", "black", "gray", "white")
            or not isinstance(data["revision_manifest_sha256"], str)
            or re.fullmatch(r"[a-f0-9]{64}", data["revision_manifest_sha256"]) is None
            or data["view"] == "selected"
            and not isinstance(data["shape_id"], str)
        ):
            raise ValueError("Invalid spatial preview identity, view or shape fields")
        if not self.framing_preview_lock.acquire(blocking=False):
            raise ProjectError("Spatial preview busy; retry after the current preview")
        try:
            captured = {
                name: saved_asset(self.project, name).read_bytes()
                for name in ("state.json", "source.json")
            }
            state = read_project(self.project, validate_drafts=False)
            if data["developed_id"] != state["developed_id"]:
                raise ProjectError("Stale spatial preview source")
            manifest, raw = self._validated_revision(data["revision"], state["developed_id"])
            if digest(raw) != data["revision_manifest_sha256"]:
                raise ProjectError("Stale spatial preview raw revision manifest")
            from .effects import effects_stale, saved_shading
            from .spatial_fade import combined_fade_weight, read_spatial_fade, spatial_fade_amount

            current: dict[str, Any] = {}
            if state["working_revision"]:
                current, current_raw = self._validated_revision(
                    state["working_revision"], state["developed_id"]
                )
                captured[f"revisions/{state['working_revision']}/manifest.json"] = current_raw
            stale = effects_stale(current) or effects_stale(manifest)
            foreground, alpha, loaded = saved_layers(
                self.project,
                data["revision"],
                state["developed_id"],
                effects_off=stale,
                shadow_reduction_off=reduction
                and data["target"] == "shadow_fade"
                and data["view"] == "off",
            )
            if loaded != manifest:
                raise ProjectError("Stale spatial preview layers")
            height, width = alpha.shape
            crop = coordinates(data["crop_xyxy"], width, height, box=True)
            x0, y0, x1, y1 = crop
            directory = saved_asset(self.project, f"revisions/{data['revision']}")
            saved = read_spatial_fade(self.project, directory, manifest, alpha)
            if reduction and data["target"] not in manifest:
                raise ProjectError("Fade reduction preview requires a saved selected effect")
            view = data["view"]
            label = "Saved geometric strength; protection and highlights excluded"
            if view == "off":
                from .background_light import saved_backgrounds
                from .spatial_fade import SpatialFadeOperands

                base_background, background = (
                    (None, None) if stale else saved_backgrounds(self.project, directory, manifest)
                )
                weight, opacity = saved_shading(
                    self.project, data["revision"], alpha, manifest, effects_off=stale
                )
                comparison_spatial = (
                    SpatialFadeOperands(
                        saved.weight16[y0:y1, x0:x1],
                        saved.protection[y0:y1, x0:x1],
                        saved.record,
                        saved.reduction16[y0:y1, x0:x1]
                        if data["target"] == "shadow_fade" and saved.reduction16 is not None
                        else None,
                    )
                    if reduction and saved is not None and not stale
                    else None
                )
                target = (
                    base_background[y0:y1, x0:x1]
                    if base_background is not None
                    else np.zeros_like(foreground[y0:y1, x0:x1])
                )
                pattern = saved_pattern(
                    self.project,
                    directory,
                    manifest,
                    off=stale or data.get("panel", "result") != "result",
                )
                mist = (
                    saved_mist(self.project, directory, manifest, effects_off=stale)
                    if data.get("panel", "result") == "result"
                    else None
                )
                cloud = (
                    saved_cloud(self.project, directory, manifest, effects_off=stale)
                    if data.get("panel", "result") == "result"
                    else None
                )
                stars = self._stars_crop(
                    directory,
                    manifest,
                    alpha,
                    crop,
                    effects_off=stale or data.get("panel", "result") != "result",
                    retained_bytes=foreground.nbytes,
                )
                pixels = review_panels(
                    foreground[y0:y1, x0:x1],
                    foreground[y0:y1, x0:x1],
                    alpha[y0:y1, x0:x1],
                    None if weight is None else weight[y0:y1, x0:x1],
                    opacity,
                    background16=None if background is None else background[y0:y1, x0:x1],
                    display_background16=display_background(
                        None if background is None else background[y0:y1, x0:x1],
                        pattern.crop(x0, y0, x1, y1) if pattern is not None else None,
                    ),
                    spatial_fade=comparison_spatial,
                    fade_background16=target if comparison_spatial is not None else None,
                    stars=stars,
                    cloud=cloud.crop(x0, y0, x1, y1) if cloud is not None else None,
                    mist=mist.crop(x0, y0, x1, y1) if mist is not None else None,
                    finish=load_result_finish(self.project, directory, manifest, effects_off=stale)
                    if data.get("panel", "result") == "result"
                    else None,
                    dither_background=data.get("panel", "result") == "result"
                    and (
                        uses_backdrop_dither(manifest.get("background", {}).get("settings"))
                        or pattern_visible(pattern.settings if pattern is not None else None)
                    ),
                    origin_xy=(x0, y0),
                )[data.get("panel", "result")]
                label = (
                    "Fade OFF; BASE comparison: all optional foreground effects and background OFF"
                    if stale
                    else "Fade OFF; cleanup, local exposure, Shadow fade and selected background retained"
                )
                if reduction:
                    target_label = (
                        "Shadow fade" if data["target"] == "shadow_fade" else "Fade into background"
                    )
                    label = f"Saved {target_label} reduction OFF; effect settings and other effects retained"
            elif view == "coverage":
                from .fade_reduction import read_fade_reduction

                reduction16 = read_fade_reduction(
                    self.project, directory, manifest, data["target"], alpha
                )
                pixels = (
                    np.zeros((y1 - y0, x1 - x0), np.uint8)
                    if reduction16 is None
                    else np.rint(reduction16[y0:y1, x0:x1].astype(np.float64) / 257).astype(
                        np.uint8
                    )
                )
                target_label = (
                    "Shadow fade" if data["target"] == "shadow_fade" else "Fade into background"
                )
                label = f"Saved {target_label} reduction coverage; unapplied draft excluded"
            elif view == "combined":
                pixels = (
                    np.zeros((y1 - y0, x1 - x0), np.uint8)
                    if saved is None
                    else np.rint(saved.weight16[y0:y1, x0:x1].astype(np.float64) / 257).astype(
                        np.uint8
                    )
                )
            elif view == "effective":
                from .spatial_fade import SpatialFadeOperands

                pixels = (
                    np.zeros((y1 - y0, x1 - x0), np.uint8)
                    if saved is None or stale
                    else np.rint(
                        spatial_fade_amount(
                            foreground[y0:y1, x0:x1],
                            alpha[y0:y1, x0:x1],
                            SpatialFadeOperands(
                                saved.weight16[y0:y1, x0:x1],
                                saved.protection[y0:y1, x0:x1],
                                saved.record,
                                None
                                if saved.reduction16 is None
                                else saved.reduction16[y0:y1, x0:x1],
                            ),
                        )
                        * 255
                    ).astype(np.uint8)
                )
                label = (
                    "Saved effective strength after explicit protection and highlight preservation"
                )
            else:
                pixels = np.zeros((y1 - y0, x1 - x0), np.uint8)
                if saved is None:
                    if data["shape_id"] != "oval":
                        raise ProjectError("Unknown spatial shape ID in this saved revision")
                else:
                    for start in range(y0, y1, 64):
                        stop = min(start + 64, y1)
                        x, y = np.meshgrid(np.arange(x0, x1) + 0.5, np.arange(start, stop) + 0.5)
                        pixels[start - y0 : stop - y0] = np.rint(
                            combined_fade_weight(
                                x, y, saved.record["settings"], shape_id=data["shape_id"]
                            )
                            * 255
                        ).astype(np.uint8)
            if stale:
                label += "; STALE appearance: effective strength zero and BASE comparisons; rebuild or disable"
            with io.BytesIO() as buffer:
                Image.fromarray(pixels).save(buffer, format="PNG")
                encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
            self._validated_revision(data["revision"], state["developed_id"])
            if saved_asset(
                self.project, f"revisions/{data['revision']}/manifest.json"
            ).read_bytes() != raw or any(
                saved_asset(self.project, name).read_bytes() != value
                for name, value in captured.items()
            ):
                raise ProjectError("Stale spatial preview inputs changed while rendering")
            return dict(data, label=label, png_base64=encoded)
        finally:
            self.framing_preview_lock.release()

    def validate_series_preset(self, data: Any) -> dict[str, Any]:
        if (
            not isinstance(data, dict)
            or set(data) != {"preset_json"}
            or not isinstance(data["preset_json"], str)
        ):
            raise ValueError("Portable series validation requires only preset_json text")
        settings = parse_series_preset(data["preset_json"].encode("utf-8"))
        return {
            "settings": settings.to_dict(),
            "preset_json": portable_series_preset(settings).decode("utf-8"),
        }

    def start_action(self, data: Any) -> None:
        if not isinstance(data, dict):
            raise ProjectError("Action must be a JSON object")
        action = data.get("action")
        fields = {
            "save": {"groups", "actions"},
            "prepare": {"scope_xyxy"},
            "development": set(),
            "trimap": {"revision"},
            "accept": {"revision"},
            "matte": set(),
            "effects": {"scope_xyxy", "candidate_comparison"},
            "repair": {"context_xyxy", "scope_xyxy", "reason", "merge_policy"},
            "edge-preview": {"edge_area", "request_id", "revision_manifest_sha256"},
            "edge-apply": {"preview_id"},
            "edge-discard": {"preview_id"},
            "restore": {"revision", "replace_drafts"},
            "resume": {"operation_id"},
            "preview-repair": set(),
            "member-base": {
                "name",
                "revision",
                "revision_manifest_sha256",
                "center",
                "expected_record_sha256",
            },
            "member-branch": {"name", "revision", "revision_manifest_sha256"},
            "member-feature": set(),
            "finals-repair": set(),
            "export": {"revision", "draft"},
            "comparison": {
                "revision",
                "revision_manifest_sha256",
                "crops",
                "retain_native",
                "presentation",
            },
            "framing-save": {"margins", "expected_digest"},
            "series-save": {"settings", "expected_digest"},
            "series-export": {
                "revision",
                "draft",
                "revision_manifest_sha256",
                "settings",
                "transparent",
            },
        }
        if action == "export":
            fields["export"] |= set(data) & {
                "framing",
                "framed_transparent",
                "variants",
                "revision_manifest_sha256",
            }
        if action == "series-export":
            fields["series-export"] |= set(data) & {"variants"}
        if action in {"export", "series-export"}:
            fields[action] |= set(data) & {"accept_presentation", "presentation_name"}
        if action == "edge-preview" and "edge_refinement" in data:
            fields["edge-preview"].add("edge_refinement")
        if action == "effects":
            optional = {
                "support_file",
                "color_cleanup",
                "shading",
                "shading_protection_file",
                "opacity_only",
                "local_exposure",
                "exposure_area",
                "exposure_protection_file",
                "exposure_amount_only",
                "shadow_fade",
                "local_sharpening",
                "local_tone_curve",
                "tone_curve_area",
                "tone_curve_protection_file",
                "tone_curve_settings_only",
                "local_texture",
                "texture_area",
                "texture_settings_only",
                "shadow_fade_area",
                "sharpening_area",
                "shadow_fade_protection_file",
                "sharpening_protection_file",
                "shadow_fade_amount_only",
                "sharpening_amount_only",
                "spatial_fade",
                "spatial_fade_protection_file",
                "fade_reduction",
                "background",
                "background_light",
                "background_pattern",
            }
            exclusive = next(
                (
                    field
                    for field in ("mist", "cloud", "stars", "rim_light", *_FINISH_FIELDS)
                    if field in data
                ),
                None,
            )
            fields["effects"] |= {exclusive} if exclusive else set(data) & optional
            if exclusive in _FINISH_FIELDS:
                if (
                    type(data.get("draft_version")) is not int
                    or not 0 <= data["draft_version"] < 2**53
                ):
                    raise ValueError("Invalid Result finishing draft version")
                fields["effects"].add("draft_version")
            if any(
                field in data
                for field in (
                    "spatial_fade",
                    "fade_reduction",
                    "background_light",
                    "background_pattern",
                    "local_tone_curve",
                    "local_texture",
                    "mist",
                    "cloud",
                    "stars",
                    "rim_light",
                    *_FINISH_FIELDS,
                )
            ):
                fields["effects"].add("revision_manifest_sha256")
        if action not in fields or set(data) != fields[action] | {
            "action",
            "authoring_digest",
            "developed_id",
            "base_revision",
            "inputs_digest",
        }:
            raise ProjectError("Invalid action or structured fields")
        if not self.action_lock.acquire(blocking=False):
            raise ProjectError("Viewer busy: wait for the current action")
        material = None
        try:
            if action == "effects":
                for kind in _FINISH_FIELDS:
                    if kind in data:
                        change, material = self._freeze_finish_change(kind, data[kind])
                        data = dict(data, **{kind: change})
                with self.surface_slot_lock:
                    self.surface_frozen = material
        except Exception:
            self.action_lock.release()
            raise
        self.action = {"running": True, "name": action, "error": None, "result": None}

        def run() -> None:
            try:
                self.action["result"] = (
                    self.execute(data, surface_material_input=material)
                    if material is not None
                    else self.execute(data)
                )
            except Exception as error:  # noqa: BLE001 - report all ordinary failures to the page.
                self.action["error"] = str(error).strip() or type(error).__name__
                if isinstance(error, (FramingSaveUncertain, SeriesSaveUncertain)):
                    self.action["result"] = error.visible
            finally:
                with self.surface_slot_lock:
                    self.surface_frozen = None
                self.action["running"] = False
                self.action_lock.release()

        try:
            threading.Thread(target=run, daemon=True).start()
        except RuntimeError:
            with self.surface_slot_lock:
                self.surface_frozen = None
            self.action["running"] = False
            self.action_lock.release()
            raise

    def execute(
        self, data: dict[str, Any], *, surface_material_input: SurfaceMaterial | None = None
    ) -> dict[str, Any]:
        action = data["action"]
        if action == "effects":
            for kind in _FINISH_FIELDS:
                if kind not in data:
                    continue
                from .result_finish_store import validate_finish_request

                locator = data[kind].get("material") if isinstance(data[kind], dict) else None
                if (
                    isinstance(locator, dict)
                    and locator.get("kind") not in ("builtin", "saved")
                    and (locator.get("kind") != "provided" or surface_material_input is None)
                ):
                    raise ProjectError(
                        "Viewer imports require a validated material. File paths are available through the CLI."
                    )
                source = _read_json(self.project, "source.json")
                metadata = source["metadata"]
                validate_finish_request(
                    kind,
                    data[kind],
                    source["developed_id"],
                    (metadata["width"], metadata["height"]),
                    viewer=True,
                )
            if "stars" in data or "rim_light" in data:
                from .effects import preflight_rim_operation, preflight_stars_operation

                operation = {
                    key: value
                    for key, value in data.items()
                    if key not in {"action", "authoring_digest", "revision_manifest_sha256"}
                }
                preflight = (
                    preflight_rim_operation if "rim_light" in data else preflight_stars_operation
                )
                preflight(self.project, dict(operation, kind="effects", schema_version=2))
            # Reject invalid or oversized geometry before reading the master.
            for field, validate in (
                ("mist", validate_mist_request),
                ("cloud", validate_cloud_request),
            ):
                if field in data:
                    source = _read_json(self.project, "source.json")
                    metadata = source["metadata"]
                    validate(
                        data[field], source["developed_id"], metadata["width"], metadata["height"]
                    )
        if (
            action in {"export", "series-export"}
            and "variants" in data
            and type(data["variants"]) is not list
        ):
            raise ProjectError("Export variants must be a list of distinct variant tokens")
        validate_library_project(self.project, self.storage_config)
        # Canonical processing owners recheck identities while holding their writer lock.
        if action == "save":
            return operations.save_guidance_draft(
                self.project,
                data,
                data["groups"],
                data["actions"],
                storage_config=self.storage_config,
            )
        if action == "prepare":
            return operations.prepare_guidance_draft(
                self.project,
                data,
                data["scope_xyxy"],
                model_cache=self.sam_cache,
                storage_config=self.storage_config,
            )
        state = read_project(self.project, validate_drafts=action != "restore")
        if (
            data["developed_id"] != state["developed_id"]
            or data["base_revision"] != state["working_revision"]
            or data["inputs_digest"] != operations.draft_digest(self.project)
            or data.get("authoring_digest") != operations.guidance_draft_digest(self.project)
        ):
            raise ProjectError("Stale viewer identity; reload current project")
        if action in {"member-base", "member-branch", "member-feature", "finals-repair"}:
            if self.storage_config is None or not members.member_location(
                self.project, self.storage_config
            ):
                raise ProjectError("Select a registered Library member")
            if action == "member-feature":
                return members.set_featured(self.storage_config, self.project)
            if action == "finals-repair":
                from .presentations import repair_final_previews

                return {"previews": repair_final_previews(self.project, self.storage_config)}
            if action == "member-base":
                if type(data["center"]) is not bool:
                    raise ProjectError("Center must be a boolean")
                target, pin = members.save_named_base(
                    self.storage_config,
                    self.project,
                    data["name"],
                    data["revision"],
                    data["revision_manifest_sha256"],
                    centered=data["center"],
                    expected_record_sha256=data["expected_record_sha256"],
                )
                return {
                    "member": {"kind": "bases", "name": target.name},
                    "revision": pin["revision"],
                }
            target = members.fork_member(
                self.storage_config,
                self.project,
                "projects",
                data["name"],
                revision=data["revision"],
                manifest_sha256=data["revision_manifest_sha256"],
            )
            return {"member": {"kind": "projects", "name": target.name}}
        pending = (
            operations.pending_guidance(self.project)
            if action in {"trimap", "matte", "repair", "accept", "effects"}
            else None
        )
        if pending and pending["current"] and pending["actions"]:
            raise ProjectError("Saved pending guidance requires preparation first")
        if action == "edge-preview":
            request_id = data["request_id"]
            if not isinstance(request_id, str) or re.fullmatch(r"[a-f0-9]{32}", request_id) is None:
                raise ProjectError("Invalid edge preview request identity")
            self.edge_preview = None
            if "edge_refinement" in data and not isinstance(data["edge_refinement"], dict):
                raise ProjectError("Invalid edge refinement options")
            preview = operations.preview_edge_repair(
                self.project,
                data,
                data["edge_area"],
                model_cache=self.model_cache,
                refinement=data.get("edge_refinement"),
                storage_config=self.storage_config,
            )
            preview_id = secrets.token_hex(16)
            self.edge_preview = (preview_id, preview)
            operation = json.loads(preview.operation)
            return {
                "request_id": request_id,
                "preview_id": preview_id,
                "edge_mode": operation["edge_refinement"]["mode"],
                "crop_xyxy": operation["context_xyxy"],
                "scope_xyxy": operation["scope_xyxy"],
                "changed_pixels": preview.changed_pixels,
                "stale_effects": preview.stale_effects,
            }
        if action in {"edge-apply", "edge-discard"}:
            record = self.edge_preview
            if record is None or data["preview_id"] != record[0]:
                raise ProjectError("Edge preview is unavailable; preview again")
            if action == "edge-discard":
                self.edge_preview = None
                return {"discarded": True}
            result = operations.apply_edge_repair(
                self.project, data, record[1], storage_config=self.storage_config
            )
            self.edge_preview = None
            return result
        if action == "development":
            return accept_development(
                self.project, data["developed_id"], storage_config=self.storage_config
            )
        if action == "comparison":
            from .review import review_project

            result = review_project(
                self.project,
                revision=data["revision"],
                crops=data["crops"],
                comparison=True,
                retain_native=data["retain_native"],
                presentation=data["presentation"],
                storage_config=self.storage_config,
                expected_identity=data,
            )
            # Return only this canonical action's bounded artifacts; never resolve a client path.
            from .previews import _read_regular

            path = Path(result["comparison_manifest_file"])
            try:
                raw = _read_regular(path.parent, "manifest.json", 16 * 1024**2)
                record = json.loads(raw)
                pixels = _read_regular(
                    path.parent, "comparison_RGB8_VIEW.jpg", 16 * 1024**2, jpeg=True
                )
                if digest(pixels) != record["files"][
                    "comparison_RGB8_VIEW.jpg"
                ] or raw != _read_regular(path.parent, "manifest.json", 16 * 1024**2):
                    raise ProjectError("Saved comparison changed before viewing")
                result["view"] = {
                    "jpeg_base64": base64.b64encode(pixels).decode("ascii"),
                    "manifest_json": raw.decode("utf-8"),
                }
            except (OSError, ValueError, KeyError, TypeError) as error:
                raise ProjectError(
                    f"Comparison saved at {path}, but its viewing copy is unavailable: {error}"
                ) from error
            return result
        if action == "trimap":
            return operations.accept_trimap(
                self.project,
                data["revision"],
                data["developed_id"],
                data["inputs_digest"],
                storage_config=self.storage_config,
            )
        if action == "accept":
            return operations.accept_revision(
                self.project, data["revision"], storage_config=self.storage_config
            )
        if action == "preview-repair":
            from .previews import refresh_result_preview

            if self.storage_config is None:
                raise ProjectError("Preview repair requires explicit library configuration")
            return refresh_result_preview(self.project, self.storage_config, expected_identity=data)
        if action == "restore":
            if type(data["replace_drafts"]) is not bool:
                raise ProjectError("replace_drafts must be a boolean")
            return operations.restore_revision(
                self.project,
                data["revision"],
                replace_drafts=data["replace_drafts"],
                expected_identity=data,
                storage_config=self.storage_config,
            )
        if action == "resume":
            return operations.resume_operation(
                self.project,
                data["operation_id"],
                model_cache=self.model_cache,
                storage_config=self.storage_config,
            )
        if action == "export":
            if type(data["draft"]) is not bool:
                raise ProjectError("draft must be a boolean")
            return export_project(
                self.project,
                storage_config=self.storage_config,
                accept_presentation=data.get("accept_presentation", False),
                presentation_name=data.get("presentation_name"),
                revision=data["revision"],
                draft=data["draft"],
                framing=data.get("framing"),
                framed_transparent=data.get("framed_transparent", False),
                variants=data.get("variants", ()),
                expected_developed_id=data["developed_id"]
                if "revision_manifest_sha256" in data
                else None,
                expected_revision_manifest_sha256=data.get("revision_manifest_sha256"),
            )
        if action == "framing-save":
            return save_framing_preset(
                self.project,
                data["margins"],
                storage_config=self.storage_config,
                expected_digest=data["expected_digest"],
                expected_developed_id=data["developed_id"],
            )
        if action == "series-save":
            return save_series_settings(
                self.project,
                data["settings"],
                storage_config=self.storage_config,
                expected_digest=data["expected_digest"],
                expected_developed_id=data["developed_id"],
            )
        if action == "series-export":
            if (
                not isinstance(data["revision"], str)
                or not data["revision"]
                or type(data["draft"]) is not bool
                or type(data["transparent"]) is not bool
            ):
                raise ProjectError(
                    "Series export requires an explicit selected revision and boolean variant/draft flags"
                )
            return export_project(
                self.project,
                storage_config=self.storage_config,
                accept_presentation=data.get("accept_presentation", False),
                presentation_name=data.get("presentation_name"),
                revision=data["revision"],
                draft=data["draft"],
                series=data["settings"],
                framed_transparent=data["transparent"],
                variants=data.get("variants", ()),
                expected_developed_id=data["developed_id"],
                expected_revision_manifest_sha256=data["revision_manifest_sha256"],
            )
        request = {
            "schema_version": 2,
            "kind": action,
            "developed_id": data["developed_id"],
            "base_revision": data["base_revision"],
            "inputs_digest": data["inputs_digest"],
        }
        if action == "effects":
            request.update(
                {
                    k: data[k]
                    for k in (
                        "scope_xyxy",
                        "support_file",
                        "color_cleanup",
                        "candidate_comparison",
                        "shading",
                        "shading_protection_file",
                        "opacity_only",
                        "local_exposure",
                        "exposure_area",
                        "exposure_protection_file",
                        "exposure_amount_only",
                        "shadow_fade",
                        "local_sharpening",
                        "local_tone_curve",
                        "tone_curve_area",
                        "tone_curve_protection_file",
                        "tone_curve_settings_only",
                        "local_texture",
                        "texture_area",
                        "texture_settings_only",
                        "shadow_fade_area",
                        "sharpening_area",
                        "shadow_fade_protection_file",
                        "sharpening_protection_file",
                        "shadow_fade_amount_only",
                        "sharpening_amount_only",
                        "spatial_fade",
                        "spatial_fade_protection_file",
                        "fade_reduction",
                        "background",
                        "background_light",
                        "background_pattern",
                        "mist",
                        "cloud",
                        "stars",
                        "rim_light",
                        *_FINISH_FIELDS,
                    )
                    if k in data
                }
            )
        if action == "repair":
            request.update(
                {k: data[k] for k in ("context_xyxy", "scope_xyxy", "reason", "merge_policy")}
            )
            request["support_file"] = (
                f"revisions/{state['working_revision']}/supports/support16.png"
            )
        bound_action = any(
            field in data
            for field in (
                "spatial_fade",
                "fade_reduction",
                "background_light",
                "background_pattern",
                "local_tone_curve",
                "local_texture",
                "mist",
                "cloud",
                "stars",
                "rim_light",
                *_FINISH_FIELDS,
            )
        )
        expected_manifest = data.get("revision_manifest_sha256") if bound_action else None
        if bound_action and (
            not isinstance(expected_manifest, str)
            or re.fullmatch(r"[a-f0-9]{64}", expected_manifest) is None
        ):
            raise ProjectError("Invalid effect action raw revision manifest identity")
        if bound_action:
            return operations.apply_operation(
                self.project,
                request,
                model_cache=self.model_cache,
                expected_revision_manifest_sha256=expected_manifest,
                expected_authoring_digest=data["authoring_digest"]
                if {
                    "local_tone_curve",
                    "local_texture",
                    "mist",
                    "cloud",
                    "stars",
                    "rim_light",
                    "background_pattern",
                    *_FINISH_FIELDS,
                }
                & request.keys()
                else None,
                storage_config=self.storage_config,
                surface_material_input=surface_material_input,
            )
        return operations.apply_operation(
            self.project, request, model_cache=self.model_cache, storage_config=self.storage_config
        )

    def edge_image(self, path: str) -> bytes:
        match = re.fullmatch(
            r"/edge-preview/([a-f0-9]{32})/(before|candidate)/(source|alpha|black|gray|white|area)",
            path,
        )
        record = self.edge_preview
        if match is None or record is None or match[1] != record[0]:
            raise FileNotFoundError("Unknown edge preview identity")
        _, side, panel = match.groups()
        preview = record[1]
        operation = json.loads(preview.operation)
        prefix = f"revisions/{operation['base_revision']}"
        if (
            any(
                digest(saved_asset(self.project, name).read_bytes()) != checksum
                for name, checksum in preview.bindings["snapshots"].items()
            )
            or digest(saved_asset(self.project, f"{prefix}/manifest.json").read_bytes())
            != preview.bindings["parent_manifest_sha256"]
            or operations.guidance_draft_digest(self.project)
            != preview.bindings["authoring_digest"]
        ):
            raise ProjectError("Stale edge preview; review the current project again")
        if panel == "area":
            pixels = np.zeros((*preview.support.shape, 4), dtype=np.uint8)
            pixels[preview.support != 0] = [64, 170, 255, 104]
            pixels[preview.protection] = [255, 96, 225, 144]
        else:
            pixels = review_panels(
                preview.source,
                preview.foreground,
                preview.before if side == "before" else preview.merged,
            )[panel]
        buffer = io.BytesIO()
        Image.fromarray(pixels).save(buffer, format="PNG")
        return buffer.getvalue()

    @_validation_scope()
    def image(self, path: str) -> bytes:
        return self._image_png(path)

    def _stars_crop(
        self,
        directory: Path,
        manifest: dict[str, Any],
        alpha: np.ndarray,
        crop: list[int],
        *,
        effects_off: bool,
        retained_bytes: int,
        comparison: str = "none",
    ) -> StarsOperands | None:
        operands = load_native_stars(
            self.project,
            directory,
            manifest,
            alpha16=alpha,
            crops=[crop],
            effects_off=effects_off,
            stars_compare=comparison,
            retained_bytes=retained_bytes,
        )
        return operands.crop(crop[0], crop[1], crop[2], crop[3]) if operands is not None else None

    def _image_png(
        self,
        path: str,
        *,
        draft_pattern: PatternSettings | None = None,
        result_size_wh: tuple[int, int] | None = None,
        draft_finish: ResultFinish | None = None,
        finish_area: str | None = None,
    ) -> bytes:
        state = read_project(self.project, validate_drafts=False)
        match = re.fullmatch(
            r"/image/(source|result|black|gray|white|alpha)/([a-f0-9]{64}|rev-[0-9]{3,})/"
            r"([0-9]+,[0-9]+,[0-9]+,[0-9]+)"
            r"(/base|/background-light-off|/background-pattern-off|/mist-off|/cloud-off|/stars-off|/stars-relief-off|/stars-depth-off|/exposure-off|/tone-curve-off|/texture-off|/surface-texture-off|/film-grain-off|/rim-off|/shadow-fade-off|/sharpening-off|/p(?:0|0.12|0.24))?",
            path,
        )
        if not match:
            raise FileNotFoundError("Unknown image identity")
        panel, identity, rectangle, base = match.groups()
        source, _ = _validate_assets(self.project, state, validate_drafts=False)
        height, width = source.shape[:2]
        x0, y0, x1, y1 = coordinates(
            [int(v) for v in rectangle.split(",")], width, height, box=True
        )
        if panel == "source":
            if identity != state["developed_id"]:
                raise FileNotFoundError("Wrong master identity")
            pixels = np.rint(source[y0:y1, x0:x1].astype(np.float64) / 257).astype(np.uint8)
        else:
            current = (
                read_revision(self.project, state["working_revision"], state["developed_id"])
                if state["working_revision"]
                else {}
            )
            from .effects import effects_stale, saved_shading, saved_spatial_fade

            stale = effects_stale(current)
            foreground, alpha, manifest = saved_layers(
                self.project,
                identity,
                state["developed_id"],
                effects_off=bool(base == "/base" or stale),
                sharpening_off=base == "/sharpening-off",
                exposure_off=base == "/exposure-off",
                tone_curve_off=base == "/tone-curve-off",
                texture_off=base == "/texture-off",
                rim_off=base == "/rim-off",
                shadow_fade_off=base == "/shadow-fade-off",
            )
            weight, opacity = saved_shading(
                self.project, identity, alpha, manifest, effects_off=bool(base == "/base" or stale)
            )
            spatial = saved_spatial_fade(
                self.project, identity, alpha, manifest, effects_off=bool(base == "/base" or stale)
            )
            from .spatial_fade import SpatialFadeOperands

            if base and base.startswith("/p") and weight is not None:
                opacity = float(base[2:])
            from .background_light import saved_backgrounds

            directory = saved_asset(self.project, f"revisions/{identity}")
            effects_off = base == "/base" or stale or effects_stale(manifest)
            pattern = None
            if draft_pattern is not None:
                if pattern_visible(draft_pattern):
                    pattern = PatternOperands(
                        draft_pattern,
                        make_background_pattern(
                            draft_pattern, (width, height), crop_xyxy=[x0, y0, x1, y1]
                        ),
                    )
            elif panel == "result" and not effects_off and base != "/background-pattern-off":
                saved = saved_pattern(self.project, directory, manifest)
                if saved is not None:
                    pattern = saved.crop(x0, y0, x1, y1)
            base_background, background = (
                saved_backgrounds(
                    self.project,
                    directory,
                    manifest,
                    light_off=base == "/background-light-off",
                )
                if (panel == "result" or spatial is not None) and not effects_off
                else (None, None)
            )
            mist = (
                saved_mist(
                    self.project,
                    directory,
                    manifest,
                    effects_off=effects_off or base == "/mist-off",
                )
                if panel == "result"
                else None
            )
            cloud = (
                saved_cloud(
                    self.project,
                    directory,
                    manifest,
                    effects_off=effects_off or base == "/cloud-off",
                )
                if panel == "result"
                else None
            )
            target = (
                base_background
                if base_background is not None
                else np.zeros_like(foreground)
                if spatial is not None
                else None
            )
            comparison = {
                "/stars-off": "all",
                "/stars-relief-off": "relief",
                "/stars-depth-off": "depth",
            }.get(base, "none")
            stars = self._stars_crop(
                directory,
                manifest,
                alpha,
                [x0, y0, x1, y1],
                comparison=comparison,
                effects_off=effects_off or panel != "result",
                retained_bytes=source.nbytes + foreground.nbytes,
            )
            finish = None
            if panel == "result" and not effects_off:
                finish = (
                    draft_finish
                    if draft_finish is not None
                    else load_result_finish(self.project, directory, manifest)
                )
            pixels = review_panels(
                source[y0:y1, x0:x1],
                foreground[y0:y1, x0:x1],
                alpha[y0:y1, x0:x1],
                None if weight is None else weight[y0:y1, x0:x1],
                opacity,
                background16=None
                if background is None or panel != "result"
                else background[y0:y1, x0:x1],
                display_background16=display_background(
                    None if background is None else background[y0:y1, x0:x1],
                    pattern,
                ),
                spatial_fade=None
                if spatial is None
                else SpatialFadeOperands(
                    spatial.weight16[y0:y1, x0:x1],
                    spatial.protection[y0:y1, x0:x1],
                    spatial.record,
                    None if spatial.reduction16 is None else spatial.reduction16[y0:y1, x0:x1],
                ),
                fade_background16=None if target is None else target[y0:y1, x0:x1],
                cloud=cloud.crop(x0, y0, x1, y1) if cloud is not None else None,
                mist=mist.crop(x0, y0, x1, y1) if mist is not None else None,
                stars=stars,
                stars_compare=comparison,
                finish=finish,
                surface_texture_off=base == "/surface-texture-off",
                film_grain_off=base == "/film-grain-off",
                finish_area=finish_area,
                result_only=panel == "result",
                dither_background=panel == "result"
                and (
                    uses_backdrop_dither(manifest.get("background", {}).get("settings"))
                    or pattern_visible(pattern.settings if pattern is not None else None)
                ),
                origin_xy=(x0, y0),
                result_size_wh=result_size_wh if result_size_wh != (x1 - x0, y1 - y0) else None,
            )[panel]
        with io.BytesIO() as buffer, Image.fromarray(pixels) as image:
            if result_size_wh is not None and image.size != result_size_wh:
                with image.resize(result_size_wh, Image.Resampling.LANCZOS) as reduced:
                    reduced.save(buffer, format="PNG")
            else:
                image.save(buffer, format="PNG")
            return buffer.getvalue()

    @_validation_scope()
    def mask(self, path: str) -> bytes:
        match = re.fullmatch(r"/mask/(rev-[0-9]{3,})/([A-Za-z0-9_-]+)", path)
        if not match:
            raise FileNotFoundError("Unknown mask identity")
        revision, label = match.groups()
        state = read_project(self.project, validate_drafts=False)
        manifest = read_revision(self.project, revision, state["developed_id"])
        names = {
            "trimap": "trimap.png",
            "support": "supports/support16.png",
            "lock": "supports/protection.png",
            "membership": "selected_membership.png",
            "proposal": "trimap_proposal.png",
            "boundary": "proposal_boundary.png",
        }
        names.update({c["id"]: c["mask_file"] for c in manifest.get("candidates", [])})
        name = names.get(label)
        if name is None or name not in revision_hashes(manifest):
            raise FileNotFoundError("Mask not in current validated revision")
        data = saved_asset(self.project, f"revisions/{revision}/{name}").read_bytes()
        if digest(data) != revision_hashes(manifest)[name]:
            raise ProjectError("Stale mask hash")
        with Image.open(io.BytesIO(data)) as image:
            array = np.array(image)
        if label == "support":
            array = np.rint(array.astype(np.float64) / 257).astype(np.uint8)
        buffer = io.BytesIO()
        Image.fromarray(array).save(buffer, format="PNG")
        return buffer.getvalue()


class ReviewHandler(BaseHTTPRequestHandler):
    server: ReviewServer

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, format: str, *args: Any) -> None:
        # Never log capability headers or current photo paths.
        pass

    def reply(self, status: int, body: bytes, content_type: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self' 'sha256-"
            + self.script_hash
            + "'; style-src 'unsafe-inline'; img-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    @property
    def script_hash(self) -> str:
        page = files("blackmask").joinpath("ui/review.html").read_bytes()
        script = page.split(b"<script>", 1)[1].split(b"</script>", 1)[0]
        return base64.b64encode(hashlib.sha256(script).digest()).decode()

    def allowed(self, private: bool) -> bool:
        if self.headers.get_all("Host") != [self.server.host]:
            return False
        origin = self.headers.get_all("Origin")
        if origin is not None and origin != [self.server.origin]:
            return False
        if self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            return False
        return not (private and self.headers.get_all("X-Blackmask-Token") != [self.server.token])

    def error(self, status: int, message: str) -> None:
        self.reply(status, json.dumps({"error": message}, allow_nan=False).encode())

    def do_GET(self) -> None:
        handoff = re.fullmatch(r"/open-member/([A-Za-z0-9_-]{32})", self.path)
        if handoff:
            # Cross-port top-level navigation is same-site in Chrome. Only this
            # one-use handoff can load the public HTML across two member origins.
            origins = self.headers.get_all("Origin") or []
            if (
                self.headers.get_all("Host") != [self.server.host]
                or len(origins) > 1
                or self.headers.get_all("Sec-Fetch-Dest") != ["document"]
                or self.headers.get_all("Sec-Fetch-Mode") != ["navigate"]
                or self.headers.get("Sec-Fetch-Site") not in {"same-site", "same-origin", "none"}
                or not self.server.consume_member_handoff(
                    handoff[1], origins[0] if origins else None
                )
            ):
                self.error(403, "Invalid or expired member navigation")
                return
            self.reply(
                200,
                files("blackmask").joinpath("ui/review.html").read_bytes(),
                "text/html; charset=utf-8",
            )
            return
        if not self.allowed(self.path not in {"/", "/coordinates.js"}):
            self.error(403, "Forbidden host, origin or capability")
            return
        try:
            if self.path == "/":
                self.reply(
                    200,
                    files("blackmask").joinpath("ui/review.html").read_bytes(),
                    "text/html; charset=utf-8",
                )
            elif self.path == "/coordinates.js":
                self.reply(
                    200,
                    files("blackmask").joinpath("ui/coordinates.js").read_bytes(),
                    "text/javascript; charset=utf-8",
                )
            elif self.path == "/api/state":
                self.reply(200, json.dumps(self.server.snapshot(), allow_nan=False).encode())
            elif placed := re.fullmatch(
                r"/placed/(rev-[0-9]{3,})(?:/([a-f0-9]{64})/([a-f0-9]{64}))?", self.path
            ):
                from .presentations import read_member_placement_data, render_placed_result

                registered = read_member_placement_data(self.server.project)
                if registered is None:
                    raise FileNotFoundError("This member has no saved placement")
                placement, record = registered
                read_revision(
                    self.server.project, record["source_revision"], record["developed_id"]
                )
                _, raw = self.server._validated_revision(placed[1], record["developed_id"])
                if placed[2] is not None and (
                    placed[2] != digest(_json_bytes(record)) or placed[3] != digest(raw)
                ):
                    raise ProjectError("Stale saved placement preview")
                _, pixels = render_placed_result(self.server.project, placed[1], placement)
                if (
                    saved_asset(
                        self.server.project, f"revisions/{placed[1]}/manifest.json"
                    ).read_bytes()
                    != raw
                ):
                    raise ProjectError("Saved placement Result changed during preview")
                view = Image.fromarray(pixels)
                view.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
                buffer = io.BytesIO()
                view.save(buffer, format="PNG")
                self.reply(200, buffer.getvalue(), "image/png")
            elif self.path.startswith("/image/"):
                self.reply(200, self.server.image(self.path), "image/png")
            elif self.path.startswith("/edge-preview/"):
                self.reply(200, self.server.edge_image(self.path), "image/png")
            elif self.path.startswith("/mask/"):
                self.reply(200, self.server.mask(self.path), "image/png")
            else:
                self.error(404, "Unknown route")
        except FileNotFoundError:
            self.error(404, "Unknown asset identity")
        except (OSError, ValueError, TypeError, KeyError) as error:
            self.error(409, str(error))

    def do_POST(self) -> None:
        if not self.allowed(True) or self.headers.get_all("Origin") != [self.server.origin]:
            self.error(403, "Forbidden host, origin or capability")
            return
        if self.path not in {
            "/api/action",
            "/api/open-member",
            "/api/framing-preview",
            "/api/series-preview",
            "/api/series-preset-validate",
            "/api/spatial-preview",
            "/api/fade-reduction-preview",
            "/api/appearance-recipe-create",
            "/api/appearance-recipe-validate",
            "/api/appearance-layout-preview",
            "/api/background-pattern-generate",
            "/api/background-pattern-preview",
            "/api/stars-point",
            _STAR_SELECTION_PATH,
            _SURFACE_IMPORT_PATH,
            _SURFACE_DISCARD_PATH,
            _FINISH_PREVIEW_PATH,
        }:
            self.error(404, "Unknown route")
            return
        if self.headers.get_all("Content-Type") != ["application/json"] or self.headers.get_all(
            "Transfer-Encoding"
        ):
            self.error(400, "Expected bounded application/json body")
            return
        importing = self.path == _SURFACE_IMPORT_PATH
        if importing and not self.server.surface_intake_lock.acquire(blocking=False):
            self.close_connection = True
            self.error(409, "Surface material intake busy")
            return
        try:
            lengths = self.headers.get_all("Content-Length")
            if not lengths or len(lengths) != 1 or not lengths[0].isdigit():
                raise ValueError("Missing/invalid body length")
            size = int(lengths[0])
            if not 0 < size <= (_SURFACE_BODY_LIMIT if importing else MAX_REQUEST_BYTES):
                self.error(413, "Body too large or empty")
                return
            if self.path in {"/api/stars-point", _STAR_SELECTION_PATH} and size > 4096:
                self.error(413, "Stars point preview body exceeds 4096 bytes")
                return
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError("Incomplete body")
            from .appearance_recipes import _unique_object as appearance_unique_object

            data = json.loads(
                body,
                object_pairs_hook=appearance_unique_object
                if self.path.startswith("/api/appearance-recipe-")
                or self.path == "/api/appearance-layout-preview"
                else _unique_object
                if self.path
                in {
                    "/api/action",
                    _SURFACE_IMPORT_PATH,
                    _SURFACE_DISCARD_PATH,
                    _FINISH_PREVIEW_PATH,
                }
                or self.path.startswith(
                    (
                        "/api/series-",
                        "/api/spatial-",
                        "/api/fade-reduction-",
                        "/api/background-pattern-",
                        "/api/stars-point",
                    )
                )
                else None,
                parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Nonfinite JSON")),
            )
            if self.path == "/api/open-member":
                self.reply(200, json.dumps({"url": self.server.open_member(data)}).encode())
            elif self.path == _SURFACE_IMPORT_PATH:
                self.reply(200, _json_bytes(self.server.validate_surface_material(data)))
            elif self.path == _SURFACE_DISCARD_PATH:
                self.reply(200, _json_bytes(self.server.discard_surface_material(data)))
            elif self.path == _FINISH_PREVIEW_PATH:
                self.reply(200, _json_bytes(self.server.preview_result_finish(data)))
            elif self.path == "/api/background-pattern-generate":
                result = self.server.generate_background_pattern(data)
                self.reply(200, json.dumps(result, allow_nan=False).encode())
            elif self.path == "/api/background-pattern-preview":
                result = self.server.preview_background_pattern(data)
                self.reply(200, json.dumps(result, allow_nan=False).encode())
            elif self.path == "/api/stars-point":
                result = self.server.preview_star_point(data)
                self.reply(200, json.dumps(result, allow_nan=False).encode())
            elif self.path == _STAR_SELECTION_PATH:
                self.reply(200, _json_bytes(self.server.select_star_point(data)))
            elif self.path == "/api/appearance-recipe-create":
                self.reply(
                    200,
                    json.dumps(
                        self.server.create_appearance_recipe(data), allow_nan=False
                    ).encode(),
                )
            elif self.path == "/api/appearance-recipe-validate":
                self.reply(
                    200,
                    json.dumps(
                        self.server.validate_appearance_recipe(data), allow_nan=False
                    ).encode(),
                )
            elif self.path == "/api/appearance-layout-preview":
                self.reply(
                    200,
                    json.dumps(
                        self.server.preview_appearance_layout(data), allow_nan=False
                    ).encode(),
                )
            elif self.path == "/api/fade-reduction-preview":
                result = self.server.preview_fade_reduction(data)
                self.reply(200, json.dumps(result, allow_nan=False).encode())
            elif self.path == "/api/spatial-preview":
                result = self.server.preview_spatial(data)
                self.reply(200, json.dumps(result, allow_nan=False).encode())
            elif self.path == "/api/framing-preview":
                result = self.server.preview_framing(data)
                self.reply(200, json.dumps(result, allow_nan=False).encode())
            elif self.path == "/api/series-preview":
                result = self.server.preview_framing(data, series_mode=True)
                self.reply(200, json.dumps(result, allow_nan=False).encode())
            elif self.path == "/api/series-preset-validate":
                self.reply(
                    200,
                    json.dumps(self.server.validate_series_preset(data), allow_nan=False).encode(),
                )
            else:
                if isinstance(data, dict) and "rim_light" in data:
                    data = parse_rim_request(body)
                elif isinstance(data, dict) and "stars" in data:
                    from .stars_store import parse_stars_json

                    data = parse_stars_json(body)
                elif isinstance(data, dict) and "cloud" in data:
                    data = parse_cloud_json(body)
                elif isinstance(data, dict) and "mist" in data:
                    data = parse_mist_json(body, request=True)
                elif isinstance(data, dict) and "local_texture" in data:
                    data = parse_texture_json(body)
                elif isinstance(data, dict) and (
                    data.get("action")
                    in {
                        "edge-preview",
                        "edge-apply",
                        "edge-discard",
                        "series-save",
                        "series-export",
                    }
                    or data.get("action") == "effects"
                    and any(
                        field in data
                        for field in (
                            "spatial_fade",
                            "fade_reduction",
                            "background_light",
                            "background_pattern",
                        )
                    )
                ):
                    data = json.loads(
                        body,
                        object_pairs_hook=_unique_object,
                        parse_constant=lambda value: (_ for _ in ()).throw(
                            ValueError("Nonfinite JSON")
                        ),
                    )
                self.server.start_action(data)
                self.reply(202, b'{"started":true}')
        except (OSError, ValueError, TypeError, KeyError, RecursionError) as error:
            conflict = "busy" in str(error).lower() or (
                self.path
                in {
                    "/api/framing-preview",
                    "/api/series-preview",
                    "/api/spatial-preview",
                    "/api/fade-reduction-preview",
                    "/api/appearance-recipe-create",
                    "/api/appearance-recipe-validate",
                    "/api/appearance-layout-preview",
                    "/api/background-pattern-generate",
                    "/api/background-pattern-preview",
                    "/api/stars-point",
                    _STAR_SELECTION_PATH,
                    _FINISH_PREVIEW_PATH,
                    _SURFACE_IMPORT_PATH,
                }
                and isinstance(error, ProjectError)
            )
            self.error(409 if conflict else 400, str(error))
        finally:
            if importing:
                self.server.surface_intake_lock.release()


def open_viewer(
    project: Path,
    model_cache: Path | None = None,
    sam_cache: Path | None = None,
    *,
    storage_config: StorageConfig | None = None,
) -> None:
    if storage_config is not None:
        operations.reopen_project_status(project, storage_config=storage_config)
    with ReviewServer(project, model_cache, sam_cache, storage_config=storage_config) as server:
        url = server.origin + "/#" + server.token
        print("Local review window: " + url, flush=True)
        webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
