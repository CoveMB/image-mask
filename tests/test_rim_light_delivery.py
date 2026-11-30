"""Delivery versions, native replay, transforms, and permanent cache identity."""

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from test_previews import generate, managed
from test_rim_light_project import applied_rim, rim_request
from test_stars_delivery import deliver, load_record, mode_arguments, refresh_request_claims
from test_stars_lifecycle import stars_request

from blackmask import export, members, operations
from blackmask.ingest import write_developed
from blackmask.project import ProjectError, _json_bytes, digest
from blackmask.repair import scalar16
from blackmask.rim_light import apply_rim


def test_named_placed_rim_delivery_preserves_acceptance_and_native_operands(tmp_path):
    _, config, original = managed(tmp_path)
    starting_revision = generate(original, config)["revision"]
    starting_manifest = original / "revisions" / starting_revision / "manifest.json"
    base, _ = members.save_named_base(
        config,
        original,
        "centered_mask",
        starting_revision,
        digest(starting_manifest.read_bytes()),
        centered=True,
    )
    project = members.fork_member(config, base, "projects", "rim look")
    applied = operations.apply_operation(project, rim_request(project), storage_config=config)
    revision = applied["revision"]
    operations.accept_revision(project, revision, storage_config=config)
    options = {
        "storage_config": config,
        "variants": ("editable",),
        "presentation_name": "rim-final",
        "accept_presentation": True,
    }
    result = export.export_project(project, **options)
    output = Path(result["directory"])
    record = load_record(output)
    assert record["mode"] == "saved-placement"
    assert record["presentation_name"] == "rim-final" and record["presentation_accepted"]
    assert record["rim_light"] == applied["rim_light"]
    preview = result["final_preview"]
    assert preview["status"] == "current"
    assert Path(preview["path"]).name == revision + "--rim-final.png"
    assert Path(preview["path"]).read_bytes() == (output / "result_RGB8_VIEW.png").read_bytes()

    native = Path(result["editable_companion"]["directory"])
    pre_rim = export.read_rgb16(native / "pre_rim_foreground_rgb16.tif")
    selected = export.read_rgb16(native / "foreground_rgb16.tif")
    assert np.any(pre_rim != selected)
    assert record["pre_rim_pixel_sha256"] == digest(pre_rim.tobytes())
    assert record["selected_foreground_pixel_sha256"] == digest(selected.tobytes())
    assert export.export_project(project, **options)["reused"]
    assert operations.inspect_processing_cache(project)["blockers"] == []


def test_editable_pre_rim_replay_without_project(tmp_path):
    project, _, base, applied = applied_rim(tmp_path)
    output = Path(deliver(project, applied["revision"], variants=("editable",))["directory"])
    record = load_record(output)
    assert record["export_version"] == record["encoding"]["version"] == "requested-result-v12"
    assert record["rim_light"] == applied["rim_light"]
    assert record["encoding"]["packages"]["scipy"]
    pre_rim = export.read_rgb16(output / "pre_rim_foreground_rgb16.tif")
    weight = scalar16(output / "rim_weight16.png")
    alpha = scalar16(output / "rim_alpha16.png")
    with Image.open(output / "rim_hard_protection.png") as image:
        protection = np.asarray(image) != 0
    settings = json.loads((output / "rim_settings.json").read_bytes())
    result = apply_rim(pre_rim, alpha, protection, weight, settings)
    selected = export.read_rgb16(output / "foreground_rgb16.tif")
    assert np.any(pre_rim != selected)
    np.testing.assert_array_equal(result, selected)
    baseline, _, _ = export.saved_layers(project, base["revision"], base["developed_id"])
    np.testing.assert_array_equal(pre_rim, baseline)
    assert deliver(project, applied["revision"], variants=("editable",))["reused"]
    report = operations.inspect_processing_cache(project)
    assert report["blockers"] == []
    operations.clear_processing_cache(project, report["candidate_digest"])

    replacement = np.full_like(pre_rim, 12345)
    path = output / "pre_rim_foreground_rgb16.tif"
    write_developed(path, replacement)
    record["files"][path.name].update(sha256=digest(path.read_bytes()), bytes=path.stat().st_size)
    (output / "manifest.json").write_bytes(_json_bytes(record))
    with pytest.raises(ProjectError, match="pre-Rim"):
        deliver(project, applied["revision"], variants=("editable",))
    report = operations.inspect_processing_cache(project)
    assert any("pre-Rim" in str(blocker) for blocker in report["blockers"])
    with pytest.raises(ProjectError):
        operations.clear_processing_cache(project, report["candidate_digest"])


@pytest.mark.parametrize("mode", ["native", "add-margins", "match-series"])
def test_native_margins_series_and_transparent_rim(tmp_path, mode):
    project, _, base, applied = applied_rim(tmp_path)
    options = dict(variants=("black", "transparent", "editable"), **mode_arguments(mode))
    before = Path(deliver(project, base["revision"], **options)["directory"])
    result = deliver(project, applied["revision"], **options)
    after = Path(result["directory"])
    assert (before / "transparent_RGBA8_VIEW.png").read_bytes() != (
        after / "transparent_RGBA8_VIEW.png"
    ).read_bytes()
    assert np.any(
        export.read_rgb16(before / "black_rgb16.tif")
        != export.read_rgb16(after / "black_rgb16.tif")
    )
    if mode == "add-margins":
        x0, y0, x1, y1 = load_record(after)["source_rect_xyxy"]
        child = Path(result["editable_companion"]["directory"])
        np.testing.assert_array_equal(
            export.read_rgb16(after / "result_rgb16.tif")[y0:y1, x0:x1],
            export.read_rgb16(child / "result_rgb16.tif"),
        )
    elif mode == "match-series":
        from blackmask.series_framing import (
            compute_series_layout,
            render_series,
            series_sampling_plan,
            validate_series_settings,
        )

        foreground, alpha, manifest = export.saved_layers(
            project, applied["revision"], base["developed_id"]
        )
        settings = validate_series_settings(options["series"])
        layout = compute_series_layout(alpha, settings)
        independently_projected = render_series(
            foreground,
            alpha,
            series_sampling_plan(layout),
            background_settings=manifest["background"]["settings"],
        )
        np.testing.assert_array_equal(
            export.read_rgb16(after / "result_rgb16.tif"), independently_projected
        )
    assert deliver(project, applied["revision"], **options)["reused"]


def test_rim_delivery_versions_against_revision(tmp_path):
    project, _, base, _ = applied_rim(tmp_path)
    with_stars = operations.apply_operation(project, stars_request(project))
    off = operations.apply_operation(project, rim_request(project, disable=True))
    output = Path(deliver(project, off["revision"])["directory"])
    record = load_record(output)
    assert record["export_version"] == record["encoding"]["version"] == "requested-result-v13"
    assert record["stars"] == with_stars["stars"]
    assert record["rim_light"]["settings"]["enabled"] is False
    assert (
        load_record(Path(deliver(project, base["revision"])["directory"]))["export_version"]
        == "requested-result-v5"
    )
    assert not (output / "pre_rim_foreground_rgb16.tif").exists()
    record.pop("rim_light")
    refresh_request_claims(output, record)
    with pytest.raises(ProjectError):
        deliver(project, off["revision"])
    assert operations.inspect_processing_cache(project)["blockers"]


def test_delivered_foreground_intermediates_with_rim_and_stars(tmp_path):
    from test_exposure import exposure_request, rectangle
    from test_shadow_fade import fade_request
    from test_sharpening import sharpening_request
    from test_stars_delivery import config
    from test_texture_project import texture_fixture, texture_request
    from test_tone_curve import curve_request

    project, _, base = texture_fixture(tmp_path)
    developed_id = base["developed_id"]
    expected = {}
    full_area = {"regions": [rectangle("entire", [0, 0, 6, 4])], "protection": []}
    gentle_curve = [[2500, 2550]]
    stages = (
        ("unsharpened", base),
        ("unexposed", operations.apply_operation(project, sharpening_request(project))),
        (
            "uncurved",
            operations.apply_operation(project, exposure_request(project, ev=0.12, area=full_area)),
        ),
        (
            "untextured",
            operations.apply_operation(
                project, curve_request(project, points=gentle_curve, candidate=True, area=full_area)
            ),
        ),
        ("pre_rim", operations.apply_operation(project, texture_request(project))),
        ("unfaded", operations.apply_operation(project, rim_request(project))),
    )
    for name, step in stages:
        expected[name] = export.saved_layers(project, step["revision"], developed_id)[0]
    fade = operations.apply_operation(project, fade_request(project, amount=0.75, preserve=0.0))
    expected["foreground"] = export.saved_layers(project, fade["revision"], developed_id)[0]
    assert np.any(expected["pre_rim"] != expected["untextured"])
    assert np.any(expected["unfaded"] != expected["pre_rim"])
    assert np.any(expected["foreground"] != expected["unfaded"])

    stars = operations.apply_operation(project, stars_request(project, config()))
    variants = ("black", "transparent", "editable")
    native = Path(deliver(project, fade["revision"], variants=variants)["directory"])
    delivered = Path(deliver(project, stars["revision"], variants=variants)["directory"])
    for name, pixels in expected.items():
        filename = (
            f"{name}_foreground_rgb16.tif" if name != "foreground" else "foreground_rgb16.tif"
        )
        np.testing.assert_array_equal(export.read_rgb16(delivered / filename), pixels)
    mixed = load_record(delivered)
    assert mixed["export_version"] == mixed["encoding"]["version"] == "requested-result-v13"
    assert mixed["pre_relief_pixel_sha256"] == mixed["selected_foreground_pixel_sha256"]
    recovery = (delivered / "README.txt").read_text()
    assert "then exposure, Local tone curve, Local texture, Rim Light, Shadow fade" in recovery
    assert "Apply Local texture, then Rim Light, then Shadow fade next" in recovery
    assert "Apply saved Rim Light, then Shadow fade" in recovery
    for filename in ("black_rgb16.tif", "transparent_RGBA8_VIEW.png"):
        assert (delivered / filename).read_bytes() == (native / filename).read_bytes()
    assert np.any(
        export.read_rgb16(delivered / "result_rgb16.tif")
        != export.read_rgb16(native / "result_rgb16.tif")
    )


@pytest.mark.parametrize("member", ["alpha16.png", "foreground_rgb16.tif"])
def test_rim_editable_current_operands_are_independently_bound(tmp_path, member):
    project, _, _, applied = applied_rim(tmp_path)
    options = {"variants": ("editable",)}
    directory = Path(deliver(project, applied["revision"], **options)["directory"])
    path = directory / member
    if member.endswith(".png"):
        Image.fromarray(np.zeros((4, 6), np.uint16)).save(path)
    else:
        write_developed(path, np.full((4, 6, 3), 12345, np.uint16))
    record = load_record(directory)
    record["files"][member].update(sha256=digest(path.read_bytes()), bytes=path.stat().st_size)
    (directory / "manifest.json").write_bytes(_json_bytes(record))
    with pytest.raises(ProjectError, match="Rim Light"):
        deliver(project, applied["revision"], **options)
    assert operations.inspect_processing_cache(project)["blockers"]


def test_rehashed_rim_native_companion_still_binds_upstream_pixels(tmp_path):
    project, _, _, applied = applied_rim(tmp_path)
    options = dict(mode_arguments("add-margins"), variants=("editable",))
    exported = deliver(project, applied["revision"], **options)
    primary = Path(exported["directory"])
    companion = Path(exported["editable_companion"]["directory"])
    name = "pre_rim_foreground_rgb16.tif"
    plane = companion / name
    write_developed(plane, np.full((4, 6, 3), 12345, np.uint16))
    replacement_hash = digest(plane.read_bytes())
    child_record = load_record(companion)
    child_record["files"][name].update(sha256=replacement_hash, bytes=plane.stat().st_size)
    (companion / "manifest.json").write_bytes(_json_bytes(child_record))
    parent_record = load_record(primary)
    parent_record["editable_companion"]["files_sha256"][name] = replacement_hash
    parent_record["editable_companion"]["manifest_sha256"] = digest(_json_bytes(child_record))
    (primary / "manifest.json").write_bytes(_json_bytes(parent_record))
    with pytest.raises(ProjectError, match="pre-Rim"):
        deliver(project, applied["revision"], **options)
    assert operations.inspect_processing_cache(project)["blockers"]


def test_rim_series_resamples_native_foreground_with_partial_lock(tmp_path):
    from unittest.mock import patch

    from test_effects import fixture_project
    from test_matte_operations import StubSession, approve, run_matte
    from test_operations import edits, request

    from blackmask.series_framing import (
        compute_series_layout,
        render_series,
        series_sampling_plan,
        validate_series_settings,
    )

    with patch.object(
        StubSession,
        "predict",
        side_effect=lambda rgb, guide, device: (np.full(guide.shape, 0.75), {}),
    ):
        project, _, base = fixture_project(tmp_path)
        lock = {
            "id": "partial",
            "role": "lock",
            "shape": "rectangle",
            "xyxy": [1, 1, 2, 2],
            "revision": base["revision"],
        }
        prepared = operations.apply_operation(
            project, request(project, guide_edits_file=edits(project, [lock]))
        )
        approve(project, prepared)
        run_matte(project)
    area = {
        "regions": [
            {
                "id": "left-edge",
                "role": "support",
                "shape": "stroke",
                "points": [[1, 0], [1, 3]],
                "radius_px": 2,
                "feather_px": 1,
            }
        ]
    }
    applied = operations.apply_operation(project, rim_request(project, area=area))
    revision = applied["revision"]
    foreground, alpha, _ = export.saved_layers(project, revision, base["developed_id"])
    bypassed, _, _ = export.saved_layers(project, revision, base["developed_id"], rim_off=True)
    assert 32768 <= alpha[1, 1] < 65535
    np.testing.assert_array_equal(foreground[1, 1], bypassed[1, 1])
    assert np.any(foreground[2, 1] != bypassed[2, 1])
    options = mode_arguments("match-series")
    settings = validate_series_settings(options["series"])
    sampling = series_sampling_plan(compute_series_layout(alpha, settings))
    expected = render_series(foreground, alpha, sampling, black_background=True)
    directory = Path(deliver(project, revision, variants=("black",), **options)["directory"])
    np.testing.assert_array_equal(export.read_rgb16(directory / "black_rgb16.tif"), expected)
