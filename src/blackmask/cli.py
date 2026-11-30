"""Offline project/preparation commands; downloads only through explicit setup-model."""

import argparse
import json
import platform
import shutil
import sys
from importlib.metadata import version
from pathlib import Path
from typing import Any, TypedDict

import rawpy

from . import member_cli, members
from .adoption import adopt_photo
from .base_mask import read_base_mask, select_base_mask
from .collection_context import known_capture, selected_config
from .export import export_project
from .ingest import IngestError
from .library import (
    ensure_library,
    import_photo,
    resume_import,
    validate_library_project,
)
from .models import setup_sam, setup_vitmatte, verify_sam, verify_vitmatte
from .operations import (
    accept_revision,
    accept_trimap,
    apply_operation,
    clear_processing_cache,
    draft_digest,
    inspect_processing_cache,
    operation_status,
    reopen_project_status,
    resume_operation,
)
from .project import (
    ProjectError,
    _regular_file_details,
    accept_development,
    create_project,
    read_project,
)
from .review import review_cycle, review_project


class _RimOperationBytes(TypedDict, total=False):
    classified_rim_bytes: bytes


def doctor(path: Path, model_cache: Path | None = None, model: str = "sam") -> dict[str, Any]:
    return {
        "python": platform.python_version(),
        "machine": platform.machine(),
        "os": platform.platform(),
        "native_arm64_python312": platform.machine() == "arm64" and sys.version_info[:2] == (3, 12),
        "packages": {
            name: version(name) for name in ("numpy", "Pillow", "tifffile", "rawpy", "tomli-w")
        },
        "libraw": list(rawpy.libraw_version),
        "libraw_flags": rawpy.flags,
        "free_bytes": shutil.disk_usage(path).free,
        "reserve_bytes": 10 * 1024**3,
        "models": (verify_sam(model_cache) if model == "sam" else verify_vitmatte(model_cache))
        if model_cache is not None
        else f"pass --model-cache to verify pinned {'SAM' if model == 'sam' else 'ViTMatte'} assets",
        "auto_device": "cpu",
        "backend": "CPU float32 baseline; explicit MPS is diagnostic for SAM and ViTMatte",
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="blackmask")
    parser.add_argument(
        "--config",
        type=Path,
        help="Storage TOML; collection work defaults to the bound workspace Library",
    )
    parser.add_argument(
        "--experiment", action="store_true", help="Explicit standalone or isolated-Library work"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    member_commands = member_cli.add_commands(commands)
    commands.add_parser("library-init", help="Safely create the configured library folders")
    imported = commands.add_parser(
        "import", help="Move a selected Inbox original and declared sidecars"
    )
    imported.add_argument("source", type=Path)
    imported.add_argument("--subject", required=True)
    imported.add_argument("--project-name", default="original_edits")
    imported.add_argument("--capture-date")
    imported.add_argument("--sidecar", type=Path, action="append", default=[])
    imported.add_argument("--assume-srgb", action="store_true")
    imported.add_argument("--white-balance", choices=("camera", "daylight"), default="camera")
    imported.add_argument(
        "--jpeg-sdr-primary",
        action="store_true",
        help="Use only the verified SDR primary of a gain-map JPEG; omit HDR brightness",
    )
    imported_resume = commands.add_parser("import-resume", help="Resume one exact pending import")
    imported_resume.add_argument("pending", type=Path)
    adopted = commands.add_parser(
        "adopt", help="Move a matching Inbox capture with its saved project"
    )
    adopted.add_argument("source", type=Path)
    adopted.add_argument("--project", type=Path, required=True, help="Existing standalone project")
    adopted.add_argument("--subject", required=True)
    adopted.add_argument("--capture-date")
    adopted.add_argument("--sidecar", type=Path, action="append", default=[])
    adopted.add_argument("--capture-sha256", required=True)
    adopted.add_argument("--revision", required=True, help="Selected complete base mask revision")
    adopted.add_argument(
        "--manifest-sha256", required=True, help="Exact selected revision manifest digest"
    )
    adopted.add_argument("--effects-free-revision")
    adopted.add_argument(
        "--working-source",
        type=Path,
        help="Approved distinct working source that created the saved master",
    )
    base = commands.add_parser("base-mask", help="Verify or explicitly select a managed base mask")
    base.add_argument("project", type=Path)
    base.add_argument("--select", metavar="REVISION")
    base.add_argument("--manifest-sha256")
    base.add_argument("--expected-record-sha256", help="Current base record digest for reselection")
    base.add_argument("--effects-free-revision")
    opened = commands.add_parser(
        "open", help="Create/reopen a project and open its offline review window"
    )
    opened.add_argument("source", nargs="?", type=Path)
    opened.add_argument(
        "--project",
        type=Path,
        help="Existing member, or a destination for an explicit standalone experiment",
    )
    opened.add_argument("--subject", help="Subject for a new selected Inbox capture")
    opened.add_argument(
        "--headless",
        action="store_true",
        help="Validate/create and return JSON without a server/browser",
    )
    opened.add_argument(
        "--sam-cache", type=Path, help="Explicit local pinned SAM cache; no downloads"
    )
    opened.add_argument(
        "--model-cache", type=Path, help="Explicit local pinned model cache; no downloads"
    )
    opened.add_argument("--assume-srgb", action="store_true")
    opened.add_argument("--white-balance", choices=("camera", "daylight"), default="camera")
    opened.add_argument(
        "--jpeg-sdr-primary",
        action="store_true",
        help="Use only the verified SDR primary of a gain-map JPEG; omit HDR brightness",
    )
    accepted = commands.add_parser(
        "accept", help="Record trimap/final-photo approval or optional legacy development review"
    )
    accepted.add_argument("project", type=Path)
    choice = accepted.add_mutually_exclusive_group(required=True)
    choice.add_argument("--development", action="store_true")
    choice.add_argument("--revision")
    accepted.add_argument(
        "--trimap",
        action="store_true",
        help="Optionally review authoritative prepared trimap; requires revision/master/digest",
    )
    accepted.add_argument("--inputs-digest")
    accepted.add_argument("--developed-id", help="Identity of the master you inspected")
    checked = commands.add_parser("doctor", help="Report local preflight without downloading")
    checked.add_argument("--project", type=Path, default=Path.cwd())
    checked.add_argument("--model-cache", type=Path)
    checked.add_argument("--model", choices=("sam", "vitmatte"), default="sam")
    setup = commands.add_parser(
        "setup-model", help="Explicitly download hash-pinned public model assets"
    )
    setup.add_argument("--model-cache", type=Path, required=True)
    setup.add_argument("--model", choices=("sam", "vitmatte"), default="sam")
    running = commands.add_parser(
        "run",
        help="Prepare guidance, run matte or repair, or apply appearance from a typed request",
    )
    running.add_argument("project", type=Path)
    running.add_argument("--request", type=Path, required=True)
    running.add_argument("--model-cache", type=Path)
    reviewed = commands.add_parser(
        "review", help="Export same-native-crop RGB8 source/result/alpha viewing assets"
    )
    reviewed.add_argument("project", type=Path)
    reviewed.add_argument("--revision")
    reviewed.add_argument(
        "--cycle-request",
        type=Path,
        help="Explicit assisted cycle start/assessment/stop/status JSON",
    )
    reviewed.add_argument(
        "--crops", type=Path, help="JSON list of native half-open crop rectangles"
    )
    reviewed.add_argument(
        "--comparison",
        action="store_true",
        help="Save a lightweight comparison sheet and exact manifest",
    )
    reviewed.add_argument(
        "--retain-native",
        action="store_true",
        help="Also retain requested native inspection crops outside revisions",
    )
    reviewed.add_argument(
        "--presentation",
        type=Path,
        help="Explicit bound Add margins or Match series preview request JSON",
    )
    exported = commands.add_parser(
        "export", help="Export full-size selected Result RGB16 TIFF/PNG8 with recipe and manifest"
    )
    exported.add_argument("project", type=Path)
    exported.add_argument("--revision")
    exported.add_argument("--draft", action="store_true")
    exported.add_argument(
        "--accept-presentation",
        action="store_true",
        help=(
            "Register the selected presentation as a final. Use the member's saved placement "
            "when present and no margins or series preset is selected"
        ),
    )
    exported.add_argument("--presentation-name", help="Name for a distinct approved presentation")
    exported.add_argument(
        "--variant",
        action="append",
        default=[],
        choices=("black", "transparent", "editable"),
        help="Add an independent output; editable includes full native layers or a native editable companion for presentation exports",
    )
    presentation = exported.add_mutually_exclusive_group()
    presentation.add_argument(
        "--margins",
        nargs=4,
        type=int,
        metavar=("LEFT", "RIGHT", "TOP", "BOTTOM"),
        help="Create a separate framed presentation using nonnegative native pixel margins",
    )
    presentation.add_argument(
        "--series-preset",
        type=Path,
        help="Create a fixed-size resized presentation from a portable series JSON preset",
    )
    exported.add_argument(
        "--framed-transparent",
        action="store_true",
        help="Include a reduced-precision straight RGBA8 view; requires --margins or --series-preset",
    )
    restored = commands.add_parser(
        "restore", help="Restore saved working inputs; retain acceptance"
    )
    restored.add_argument("project", type=Path)
    restored.add_argument("--revision", required=True)
    restored.add_argument(
        "--replace-drafts",
        action="store_true",
        help="Explicitly replace unsaved drafts; retain prior bytes in recovery",
    )
    replayed = commands.add_parser("replay", help="Verify saved repair alpha without models/cache")
    replayed.add_argument("project", type=Path)
    replayed.add_argument("--revision", required=True)
    resumed = commands.add_parser("resume", help="Resume verified interrupted matte/repair work")
    resumed.add_argument("project", type=Path)
    resumed.add_argument("--operation", required=True)
    resumed.add_argument("--model-cache", type=Path)
    resumed.add_argument(
        "--source", type=Path, help="Optional moved capture; must match recorded hash"
    )
    status = commands.add_parser("status", help="Read recovery status without waiting for a writer")
    status.add_argument("project", type=Path)
    cache = commands.add_parser("cache", help="Inspect or explicitly clear expendable predictions")
    cache_actions = cache.add_subparsers(dest="cache_action", required=True)
    cache_inspect = cache_actions.add_parser("inspect", help="Read cache inventory without writes")
    cache_inspect.add_argument("project", type=Path)
    cache_clear = cache_actions.add_parser("clear", help="Clear the exact inspected eligible set")
    cache_clear.add_argument("project", type=Path)
    cache_clear.add_argument("--confirm", required=True, metavar="DIGEST")
    preview = commands.add_parser(
        "preview", help="Explicitly repair the latest native Result gallery"
    )
    preview.add_argument("action", choices=("repair", "finals-repair"))
    preview.add_argument("project", type=Path)
    arguments = parser.parse_args()
    try:
        if getattr(arguments, "project", None) is not None:
            arguments.project = arguments.project.absolute()
        collection_commands = member_commands | {"library-init", "import", "adopt", "import-resume"}
        config = selected_config(
            arguments.config,
            experiment=arguments.experiment,
            target=getattr(arguments, "project", None) or getattr(arguments, "source", None),
            collection_command=arguments.command in collection_commands
            or (
                arguments.command == "open"
                and (arguments.project is None or arguments.source is not None)
            ),
        )
        if arguments.command in {
            "accept",
            "run",
            "resume",
            "restore",
            "review",
            "export",
            "preview",
        }:
            validate_library_project(arguments.project, config)
        result: dict[str, Any]
        if arguments.command in member_commands:
            result = member_cli.run(arguments, config)
        elif arguments.command in {"library-init", "import", "import-resume", "adopt"}:
            if config is None:
                raise ProjectError("Library commands require an explicit --config FILE")
            if arguments.command == "library-init":
                ensure_library(config)
                result = {"destination": str(config.destination)}
            else:
                if arguments.command == "import-resume":
                    path = resume_import(config, arguments.pending)
                elif arguments.command == "adopt":
                    path = adopt_photo(
                        config,
                        arguments.source,
                        arguments.project,
                        subject=arguments.subject,
                        capture_date=arguments.capture_date,
                        sidecars=tuple(arguments.sidecar),
                        capture_sha256=arguments.capture_sha256,
                        revision=arguments.revision,
                        manifest_sha256=arguments.manifest_sha256,
                        effects_free_revision=arguments.effects_free_revision,
                        working_source=arguments.working_source,
                    )
                else:
                    path = import_photo(
                        config,
                        arguments.source,
                        subject=arguments.subject,
                        project_name=arguments.project_name,
                        capture_date=arguments.capture_date,
                        development={
                            "assume_srgb": arguments.assume_srgb,
                            "white_balance": arguments.white_balance,
                            **({"jpeg_sdr_primary": True} if arguments.jpeg_sdr_primary else {}),
                        },
                        sidecars=tuple(arguments.sidecar),
                    )
                result = (
                    {"status": "pending", "pending": str(path), "input_preserved": True}
                    if path.name == "import.json"
                    else {"status": "ready", "project": str(path)}
                )
                if arguments.command in {"import", "adopt"}:
                    result["input_preserved"] = arguments.source.exists()
        elif arguments.command == "base-mask":
            if arguments.select is None:
                if any(
                    (
                        arguments.manifest_sha256,
                        arguments.expected_record_sha256,
                        arguments.effects_free_revision,
                    )
                ):
                    raise ProjectError("Base selection options require --select REVISION")
                if config is not None:
                    validate_library_project(arguments.project, config)
                result = read_base_mask(arguments.project)
            else:
                if config is None or not arguments.manifest_sha256:
                    raise ProjectError(
                        "Base selection requires --config FILE and --manifest-sha256"
                    )
                validate_library_project(arguments.project, config)
                member = members.member_location(arguments.project, config)
                if member:
                    location, result = members.save_named_base(
                        config,
                        arguments.project,
                        member[2] if member[1] == "bases" else "mask",
                        arguments.select,
                        arguments.manifest_sha256,
                        expected_record_sha256=arguments.expected_record_sha256,
                        effects_free_revision=arguments.effects_free_revision,
                    )
                    result = dict(result, base=str(location))
                else:
                    result = select_base_mask(
                        arguments.project,
                        arguments.select,
                        arguments.manifest_sha256,
                        storage_config=config,
                        expected_record_sha256=arguments.expected_record_sha256,
                        effects_free_revision=arguments.effects_free_revision,
                    )
        elif arguments.command == "open":
            if arguments.source is not None:
                development = {
                    "assume_srgb": arguments.assume_srgb,
                    "white_balance": arguments.white_balance,
                    **({"jpeg_sdr_primary": True} if arguments.jpeg_sdr_primary else {}),
                }
                if arguments.project is None:
                    if config is None:
                        raise ProjectError(
                            "Select a configured Library or an explicit standalone project"
                        )
                    source = arguments.source.absolute()
                    arguments.project = known_capture(
                        config, _regular_file_details(source.parent, source.name)["sha256"]
                    )
                    if arguments.project is None:
                        if not arguments.subject:
                            raise ProjectError("Choose --subject to import a new Inbox capture")
                        arguments.project = import_photo(
                            config, source, subject=arguments.subject, development=development
                        )
                        if arguments.project.name == "import.json":
                            raise ProjectError(f"Import pending; resume {arguments.project}")
                else:
                    if config and not arguments.experiment:
                        raise ProjectError(
                            "Open a collection capture by its source, or reopen its registered member with --project; choose --experiment for standalone work"
                        )
                    create_project(
                        arguments.source,
                        arguments.project,
                        development,
                        experiment=arguments.experiment,
                    )
            if arguments.project is None:
                raise ProjectError("Choose a capture or an existing --project")
            validate_library_project(arguments.project, config)
            result = dict(
                read_project(arguments.project), inputs_digest=draft_digest(arguments.project)
            )
            from .previews import result_preview_status

            if config is not None and arguments.headless:
                result.update(reopen_project_status(arguments.project, storage_config=config))
            else:
                result["preview"] = result_preview_status(arguments.project, config)
                result["preview_pending"] = result["preview"]["status"] == "pending"
            if not arguments.headless:
                from .viewer import open_viewer

                open_viewer(
                    arguments.project,
                    arguments.model_cache or (config.vitmatte_cache if config else None),
                    arguments.sam_cache or (config.sam_cache if config else None),
                    storage_config=config,
                )
                return 0
        elif arguments.command == "accept":
            if arguments.trimap:
                if (
                    arguments.revision is None
                    or arguments.developed_id is None
                    or arguments.inputs_digest is None
                ):
                    raise ProjectError(
                        "Trimap approval requires --revision, --developed-id and --inputs-digest"
                    )
                result = accept_trimap(
                    arguments.project,
                    arguments.revision,
                    arguments.developed_id,
                    arguments.inputs_digest,
                    storage_config=config,
                )
            elif arguments.revision is not None:
                if arguments.inputs_digest is not None or arguments.developed_id is not None:
                    raise ProjectError(
                        "Final-photo acceptance uses --revision; trimap identity flags require --trimap"
                    )
                result = accept_revision(
                    arguments.project, arguments.revision, storage_config=config
                )
            else:
                if arguments.developed_id is None or arguments.inputs_digest is not None:
                    raise ProjectError("Development approval requires the inspected --developed-id")
                result = accept_development(
                    arguments.project, arguments.developed_id, storage_config=config
                )
        elif arguments.command == "setup-model":
            result = (
                setup_sam(arguments.model_cache)
                if arguments.model == "sam"
                else setup_vitmatte(arguments.model_cache)
            )
        elif arguments.command == "review":
            crops = json.loads(arguments.crops.read_bytes()) if arguments.crops else None
            if arguments.cycle_request:
                if (
                    arguments.revision
                    or arguments.crops
                    or arguments.comparison
                    or arguments.retain_native
                    or arguments.presentation
                ):
                    raise ProjectError(
                        "Cycle requests cannot be combined with crop/revision/comparison flags"
                    )
                result = review_cycle(
                    arguments.project,
                    json.loads(arguments.cycle_request.read_bytes()),
                    storage_config=config,
                )
            else:
                result = review_project(
                    arguments.project,
                    revision=arguments.revision,
                    crops=crops,
                    comparison=arguments.comparison,
                    retain_native=arguments.retain_native,
                    presentation=json.loads(arguments.presentation.read_bytes())
                    if arguments.presentation
                    else None,
                    storage_config=config,
                )
        elif arguments.command == "export":
            from .series_framing import read_series_preset_file

            result = export_project(
                arguments.project,
                storage_config=config,
                accept_presentation=arguments.accept_presentation,
                presentation_name=arguments.presentation_name,
                revision=arguments.revision,
                draft=arguments.draft,
                framing=dict(
                    zip(
                        ("left_px", "right_px", "top_px", "bottom_px"),
                        arguments.margins,
                        strict=True,
                    )
                )
                if arguments.margins is not None
                else None,
                framed_transparent=arguments.framed_transparent,
                variants=tuple(arguments.variant),
                series=read_series_preset_file(arguments.series_preset).to_dict()
                if arguments.series_preset is not None
                else None,
            )
        elif arguments.command == "restore":
            from .operations import restore_revision

            result = restore_revision(
                arguments.project,
                arguments.revision,
                replace_drafts=arguments.replace_drafts,
                storage_config=config,
            )
        elif arguments.command == "replay":
            from .repair import replay_repair

            alpha = replay_repair(arguments.project, arguments.revision)
            result = {
                "revision": arguments.revision,
                "exact_replay": True,
                "dimensions_wh": [alpha.shape[1], alpha.shape[0]],
                "model_calls": 0,
            }
        elif arguments.command == "resume":
            result = resume_operation(
                arguments.project,
                arguments.operation,
                model_cache=arguments.model_cache or (config.vitmatte_cache if config else None),
                source=arguments.source,
                storage_config=config,
            )
        elif arguments.command == "status":
            result = operation_status(arguments.project, storage_config=config)
        elif arguments.command == "cache":
            result = (
                inspect_processing_cache(arguments.project)
                if arguments.cache_action == "inspect"
                else clear_processing_cache(
                    arguments.project, arguments.confirm, storage_config=config
                )
            )
        elif arguments.command == "preview":
            from .previews import refresh_result_preview

            if config is None:
                raise ProjectError("Preview repair requires explicit --config FILE")
            if arguments.action == "finals-repair":
                from .presentations import repair_final_previews

                repairs = repair_final_previews(arguments.project, config)
                result = {
                    "status": "pending"
                    if any(r.get("status") == "pending" for r in repairs)
                    else "complete",
                    "previews": repairs,
                }
            else:
                result = refresh_result_preview(arguments.project, config)
        elif arguments.command == "run":
            from .stars_store import read_operation_request

            raw_request = read_operation_request(arguments.request)
            request = json.loads(raw_request)
            if not isinstance(request, dict):
                raise ProjectError("Operation request must be a JSON object")
            rim_bytes: _RimOperationBytes = {}
            if "rim_light" in request:
                from .rim_light_store import parse_rim_request

                request = parse_rim_request(raw_request)
                rim_bytes["classified_rim_bytes"] = raw_request
            elif "stars" in request:
                from .stars_store import parse_stars_json

                request = parse_stars_json(raw_request)
            elif "cloud" in request:
                from .cloud_store import parse_cloud_json

                request = parse_cloud_json(raw_request)
            elif "mist" in request:
                from .mist import parse_mist_json

                request = parse_mist_json(raw_request, request=True)
            elif "local_texture" in request:
                from .texture import parse_texture_json

                request = parse_texture_json(raw_request)
            result = apply_operation(
                arguments.project,
                request,
                model_cache=arguments.model_cache
                or (
                    (
                        config.sam_cache
                        if request.get("kind") == "prepare"
                        else config.vitmatte_cache
                    )
                    if config
                    else None
                ),
                request_file=arguments.request,
                classified_stars_bytes=raw_request if "stars" in request else None,
                storage_config=config,
                **rim_bytes,
            )
        else:
            result = doctor(
                arguments.project,
                arguments.model_cache
                or (
                    (config.sam_cache if arguments.model == "sam" else config.vitmatte_cache)
                    if config
                    else None
                ),
                arguments.model,
            )
        print(json.dumps(result, indent=2, allow_nan=False))
        return (
            1
            if (
                arguments.command == "preview"
                and result["status"] == "pending"
                or arguments.command == "cache"
                and result.get("status") == "partial"
                or arguments.command == "library-audit"
                and result.get("status") == "attention"
            )
            else 0
        )
    except (ProjectError, IngestError, OSError, ValueError, TypeError) as error:
        print(f"blackmask: {error}", file=sys.stderr)
        return 1
