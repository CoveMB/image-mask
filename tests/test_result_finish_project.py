"""Saved Result finishing through the ordinary project writer and readers."""

import json
import tomllib
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
import tomli_w
from PIL import Image
from test_effects import fixture_project
from test_matte_operations import approve, run_matte
from test_operations import edits, request
from test_stars_lifecycle import pending_recipe

from blackmask import operations
from blackmask.assets import revision_asset, revision_hashes, stage_asset
from blackmask.project import ProjectError, _json_bytes, digest, read_project, read_revision

SIZE = (6, 4)
LOCK = "supports/protection.png"
ALPHA = "base_alpha16.png"
MATERIAL = "surface-texture/material16.png"
DESCRIPTOR = "surface-texture/material.json"
SURFACE_CLEAR = "surface-texture/clear16.png"
TONES = {"shadows": [0, 0], "highlights": [1, 1]}
SURFACE = {
    "enabled": True,
    "amount": 0.5,
    "blend_mode": "screen",
    "scale": 1,
    "rotation_degrees": 0,
    "offset_xy_px": [0, 0],
    "target": "background",
    "tonal_blending": TONES,
}
GRAIN = {
    "enabled": True,
    "amount": 0.3,
    "size_px": 1.5,
    "roughness": 0.4,
    "seed": 1,
    "target": "entire",
    "tonal_blending": TONES,
}
BUILTIN = {"kind": "builtin", "id": "fine-paper-v1"}
AREA = {"regions": [], "protection": []}


def finish_request(
    project,
    kind="surface_texture",
    *,
    settings=None,
    material=None,
    disable=False,
    candidate=True,
    scope=(0, 0, *SIZE),
):
    change = {"action": "disable"}
    if not disable:
        change = {
            "action": "apply",
            "settings": settings
            if settings is not None
            else (SURFACE if kind == "surface_texture" else GRAIN),
            "clear_area": AREA,
        }
        if kind == "surface_texture":
            change["material"] = material if material is not None else BUILTIN
    return request(
        project,
        kind="effects",
        scope_xyxy=list(scope),
        candidate_comparison=candidate,
        **{kind: change},
    )


def cli_material(path, values=None):
    if values is None:
        values = np.array([[0, 3517, 65535], [800, 33281, 50538]], dtype=np.uint16)
    Image.fromarray(values).save(path)
    return {
        "kind": "png-file",
        "path": str(path),
        "source_encoded_sha256": digest(path.read_bytes()),
    }


def saved_manifest(project, result):
    directory = project / "revisions" / result["revision"]
    return directory, read_revision(project, result["revision"], result["developed_id"])


def test_finish_apply_reuse_and_off_keep_sibling_drafts_and_accepted_base(tmp_path):
    project, _, base = fixture_project(tmp_path)
    _, legacy = saved_manifest(project, base)
    assert (
        operations.apply_operation(project, finish_request(project, disable=True))["revision"]
        == base["revision"]
    )
    pending_cleanup = {"enabled": True, "strength": 0.24}
    pending_recipe(project, film_grain=GRAIN, color_cleanup=pending_cleanup)
    surface = operations.apply_operation(project, finish_request(project, candidate=False))
    directory, saved = saved_manifest(project, surface)
    assert saved["schema_version"] == 6 and legacy["schema_version"] == 2
    assert "film_grain" not in saved and not saved.get("color_cleanup", {}).get("enabled")
    for role in (ALPHA, LOCK, "foreground_rgb16.tif"):
        assert saved["assets"][role] == legacy["assets"][role]
    assert read_project(project)["accepted_revision"] == base["revision"]
    root = tomllib.loads((project / "recipe.toml").read_text())
    assert root["film_grain"] == GRAIN and root["color_cleanup"] == pending_cleanup
    assert "film_grain" not in tomllib.loads((directory / "recipe.toml").read_text())
    with pytest.raises(ProjectError, match="candidate"):
        operations.apply_operation(project, finish_request(project, candidate=False))
    repeat = operations.apply_operation(project, finish_request(project))
    assert repeat["reused"] and repeat["revision"] == surface["revision"]

    grain = operations.apply_operation(project, finish_request(project, "film_grain"))
    assert grain["surface_texture"] == saved["surface_texture"]
    pending_surface = dict(SURFACE, amount=0.61)
    pending_recipe(project, surface_texture=pending_surface)
    off = operations.apply_operation(project, finish_request(project, "film_grain", disable=True))
    assert off["surface_texture"] == saved["surface_texture"]
    assert off["film_grain"]["settings"] == dict(GRAIN, enabled=False)
    assert (
        tomllib.loads((project / "recipe.toml").read_text())["surface_texture"] == pending_surface
    )
    pending = pending_recipe(project, surface_texture=pending_surface)
    with pytest.raises(ProjectError, match="draft"):
        operations.restore_revision(project, surface["revision"])
    recovery = operations.restore_revision(project, surface["revision"], replace_drafts=True)
    assert recovery["accepted_revision"] == base["revision"]
    assert (Path(recovery["recovery_directory"]) / "recipe.toml").read_bytes() == pending
    assert "film_grain" not in tomllib.loads((project / "recipe.toml").read_text())


def test_sole_surface_disable_aligns_result_panel_for_both_reviews(tmp_path):
    project, _, _ = fixture_project(tmp_path)
    operations.apply_operation(project, finish_request(project))
    result = operations.apply_operation(project, finish_request(project, disable=True))
    directory, _ = saved_manifest(project, result)
    for review in ("review", "review-before"):
        panels = json.loads((directory / review / "manifest.json").read_bytes())["panel_order"]
        assert panels == ["source", "black", "gray", "white", "alpha", "result"]


def test_finish_preserves_current_rim_and_stars_execution_witnesses(tmp_path):
    from test_rim_light_project import rim_request
    from test_stars_lifecycle import stars_request
    from test_stars_project import settings

    project, _, base = fixture_project(tmp_path)
    rim = operations.apply_operation(project, rim_request(project))
    stars = operations.apply_operation(project, stars_request(project, settings(enabled=False)))
    finish = operations.apply_operation(project, finish_request(project, "film_grain"))
    _, manifest = saved_manifest(project, finish)
    execution = manifest["effects_reuse"]["execution"]
    upstream = stars["effects_reuse"]["execution"]
    assert execution["version"] == upstream["version"]
    assert execution["algorithms"] == upstream["algorithms"]
    assert execution["result_finish"]["version"] == "result-finish-v1"
    assert manifest["rim_light"] == rim["rim_light"]
    assert manifest["stars"] == stars["stars"]
    next_stars = operations.apply_operation(project, stars_request(project, settings(seed=19)))
    _, changed = saved_manifest(project, next_stars)
    assert changed["film_grain"] == finish["film_grain"]
    assert read_project(project)["accepted_revision"] == base["revision"]


def test_empty_clear_is_admitted_for_large_output_without_full_raster_rebuild(tmp_path):
    from blackmask.result_finish_store import preflight_result_finish

    project, _, _ = fixture_project(tmp_path)
    grain = operations.apply_operation(project, finish_request(project, "film_grain"))
    directory, manifest = saved_manifest(project, grain)
    estimate = preflight_result_finish(
        project, directory, manifest, (8000, 5000), (1200, 800), projected=True
    )
    assert 0 < estimate < 2 * 1024**3


def test_prepare_and_matte_rebind_saved_surface_to_new_partial_alpha_lock(tmp_path):
    project, _, base = fixture_project(tmp_path)
    applied = operations.apply_operation(project, finish_request(project))
    pending = pending_recipe(project, surface_texture=dict(SURFACE, amount=0.61), film_grain=GRAIN)
    lock = {
        "id": "new-lock",
        "role": "lock",
        "shape": "rectangle",
        "xyxy": [2, 1, 3, 2],
        "revision": base["revision"],
    }
    prepared = operations.apply_operation(
        project, request(project, guide_edits_file=edits(project, [lock]))
    )
    directory, manifest = saved_manifest(project, prepared)
    assert (directory / "recipe.toml").read_bytes() == pending
    assert manifest["surface_texture"]["settings"] == applied["surface_texture"]["settings"]
    assert "film_grain" not in manifest
    assert manifest["surface_texture"]["protection_sha256"] == revision_hashes(manifest)[LOCK]
    assert manifest["surface_texture"]["clear_sha256"] != applied["surface_texture"]["clear_sha256"]
    approve(project, prepared)
    matted = run_matte(project)
    directory, manifest = saved_manifest(project, matted)
    with Image.open(revision_asset(project, directory, manifest, SURFACE_CLEAR)) as image:
        clear = np.asarray(image)
        assert clear.dtype == np.uint16 and clear[1, 2] == 65535 and np.count_nonzero(clear) == 1
    with Image.open(revision_asset(project, directory, manifest, ALPHA)) as image:
        assert 0 < np.asarray(image)[1, 2] < 65535
    effective = tomllib.loads((directory / "recipe.toml").read_text())
    assert effective["surface_texture"] == applied["surface_texture"]["settings"]
    assert "film_grain" not in effective
    assert (project / "recipe.toml").read_bytes() == pending
    assert read_project(project)["accepted_revision"] == base["revision"]


def test_repair_alpha_change_preserves_analytic_finish_records(tmp_path):
    from test_matte_operations import StubSession
    from test_repair_operations import repair_guides, repair_request, run_repair

    project, _, base = fixture_project(tmp_path)
    grain = operations.apply_operation(project, finish_request(project, "film_grain"))
    prepared = repair_guides(project, [2, 1, 4, 3])
    with patch.object(
        StubSession,
        "predict",
        side_effect=lambda rgb, guide, device: (np.full(guide.shape, 0.75), {}),
    ):
        repaired = run_repair(
            project, repair_request(project, prepared, [0, 0, 6, 4], [2, 1, 4, 3])
        )
    _, before = saved_manifest(project, grain)
    _, after = saved_manifest(project, repaired)
    assert after["assets"][ALPHA] != before["assets"][ALPHA]
    assert after["film_grain"] == before["film_grain"]
    assert read_project(project)["accepted_revision"] == base["revision"]


def test_cli_import_retains_exact_request_and_canonical_tile_after_source_disappears(tmp_path):
    project, _, base = fixture_project(tmp_path)
    source = tmp_path / "local grain.png"
    material = cli_material(source)
    change = finish_request(project, material=material, candidate=False)
    operation_file = tmp_path / "surface-apply.json"
    raw = (json.dumps(change, indent=2) + "\n\n").encode()
    operation_file.write_bytes(raw)
    result = operations.apply_operation(project, change, request_file=operation_file)
    directory, manifest = saved_manifest(project, result)
    assert (directory / "request.json").read_bytes() == raw
    assert "inputs/local grain.png" not in revision_hashes(manifest)
    descriptor = json.loads((directory / DESCRIPTOR).read_bytes())
    assert (descriptor["width"], descriptor["height"]) == (3, 2)
    assert descriptor["source_encoded_sha256"] == material["source_encoded_sha256"]
    assert descriptor["canonical_png_sha256"] == manifest["surface_texture"]["material_sha256"]
    encoded = revision_asset(project, directory, manifest, MATERIAL).read_bytes()
    source.unlink()
    saved = {"kind": "saved", "canonical_png_sha256": digest(encoded)}
    recovered_repeat = operations.apply_operation(project, finish_request(project, material=saved))
    assert recovered_repeat["reused"] and recovered_repeat["revision"] == result["revision"]
    again = operations.apply_operation(
        project, finish_request(project, material=saved, settings=dict(SURFACE, amount=0.41))
    )
    directory, manifest = saved_manifest(project, again)
    assert revision_asset(project, directory, manifest, MATERIAL).read_bytes() == encoded
    assert read_project(project)["accepted_revision"] == base["revision"]


def test_same_canonical_pixels_keep_distinct_import_provenance(tmp_path):
    project, _, _ = fixture_project(tmp_path)
    values8 = np.array([[0, 20, 255], [12, 100, 200]], dtype=np.uint8)
    first = cli_material(tmp_path / "grayscale8.png", values8)
    second = cli_material(tmp_path / "grayscale16.png", values8.astype(np.uint16) * 257)
    initial = operations.apply_operation(project, finish_request(project, material=first))
    replacement = operations.apply_operation(project, finish_request(project, material=second))
    assert not replacement["reused"]
    assert (
        initial["surface_texture"]["material_sha256"]
        == replacement["surface_texture"]["material_sha256"]
    )
    assert (
        initial["surface_texture"]["material_descriptor_sha256"]
        != replacement["surface_texture"]["material_descriptor_sha256"]
    )


def test_staged_material_requires_explicit_descriptor_and_asset_role_geometry(tmp_path):
    project, _, base = fixture_project(tmp_path)
    imported = operations.apply_operation(
        project, finish_request(project, material=cli_material(tmp_path / "tile.png"))
    )
    directory, manifest = saved_manifest(project, imported)
    descriptor = json.loads((directory / DESCRIPTOR).read_bytes())
    stage = project / "revisions" / ".effects-test-material-role"
    (stage / "surface-texture").mkdir(parents=True)
    (stage / MATERIAL).write_bytes(
        revision_asset(project, directory, manifest, MATERIAL).read_bytes()
    )
    with pytest.raises(ProjectError, match="descriptor"):
        stage_asset(project, stage, {}, MATERIAL)
    assert (
        stage_asset(project, stage, {}, MATERIAL, material_descriptor=descriptor)
        == stage / MATERIAL
    )
    with pytest.raises(ProjectError, match="dimensions"):
        stage_asset(project, stage, {}, MATERIAL, material_descriptor=dict(descriptor, width=2))
    assert read_revision(project, base["revision"], base["developed_id"])["schema_version"] == 2


def test_legacy_revision_reopen_is_exact_and_rejects_orphan_finish_namespace(tmp_path):
    from blackmask.result_finish_store import read_result_finish

    project, _, base = fixture_project(tmp_path)
    directory, manifest = saved_manifest(project, base)
    original = (directory / "manifest.json").read_bytes()
    assert read_result_finish(project, directory, manifest) == (None, None, None)
    assert (directory / "manifest.json").read_bytes() == original
    (directory / "film-grain").mkdir()
    with pytest.raises(ProjectError, match="Film grain namespace"):
        read_revision(project, base["revision"], base["developed_id"])


def test_saved_child_cannot_omit_its_parents_only_finish(tmp_path):
    from test_background import background_request

    from blackmask.project import revision_schema_for_effects

    project, _, _ = fixture_project(tmp_path)
    operations.apply_operation(project, finish_request(project, "film_grain"))
    child = operations.apply_operation(project, background_request(project))
    directory, manifest = saved_manifest(project, child)
    del manifest["film_grain"]
    manifest["assets"].pop("film-grain/clear16.png")
    finish_namespace = directory / "film-grain"
    for file in finish_namespace.iterdir():
        manifest["files"].pop(f"film-grain/{file.name}")
        file.unlink()
    finish_namespace.rmdir()
    recipe = directory / "recipe.toml"
    settings = tomllib.loads(recipe.read_text())
    del settings["film_grain"]
    recipe.write_text(tomli_w.dumps(settings))
    manifest["files"]["recipe.toml"] = digest(recipe.read_bytes())
    manifest["schema_version"] = revision_schema_for_effects(manifest)
    (directory / "manifest.json").write_bytes(_json_bytes(manifest))

    with pytest.raises(ProjectError, match="Film grain was not carried forward"):
        read_revision(project, child["revision"], child["developed_id"])


@pytest.mark.parametrize("role", [LOCK, "film-grain/clear16.png"])
def test_finish_render_load_rejects_mask_replaced_after_validation(tmp_path, monkeypatch, role):
    from blackmask import result_finish_store

    project, _, _ = fixture_project(tmp_path)
    applied = operations.apply_operation(project, finish_request(project, "film_grain"))
    directory, manifest = saved_manifest(project, applied)
    affected = revision_asset(project, directory, manifest, role)
    read_bindings = result_finish_store._read_saved_bindings

    def replace_mask(*args):
        bindings = read_bindings(*args)
        dtype = np.uint8 if role == LOCK else np.uint16
        pixels = np.full(SIZE[::-1], np.iinfo(dtype).max, dtype=dtype)
        replacement = tmp_path / "replacement.png"
        Image.fromarray(pixels).save(replacement)
        replacement.replace(affected)
        return bindings

    monkeypatch.setattr(result_finish_store, "_read_saved_bindings", replace_mask)
    with pytest.raises(ProjectError, match="bound checksum"):
        result_finish_store.read_result_finish(project, directory, manifest)


@pytest.mark.parametrize(
    "fault",
    [
        "extra",
        "alias",
        "descriptor-size",
        "descriptor-norm",
        "material",
        "recipe",
        "duplicates",
        "wrong-role",
    ],
)
def test_off_surface_still_rejects_corrupt_operands_after_a_valid_read(tmp_path, fault):
    project, _, _ = fixture_project(tmp_path)
    applied = operations.apply_operation(
        project, finish_request(project, material=cli_material(tmp_path / "surface.png"))
    )
    off = operations.apply_operation(project, finish_request(project, disable=True))
    directory, manifest = saved_manifest(project, off)
    manifest_path = directory / "manifest.json"
    assert not manifest["surface_texture"]["settings"]["enabled"]
    assert (
        manifest["surface_texture"]["material_sha256"]
        == applied["surface_texture"]["material_sha256"]
    )
    asset_path = revision_asset(project, directory, manifest, MATERIAL)
    if fault == "extra":
        (directory / "surface-texture/extra.json").write_text("{}")
    elif fault == "alias":
        manifest["assets"]["./surface-texture//material16.png"] = manifest["assets"].pop(MATERIAL)
    elif fault.startswith("descriptor-"):
        path = directory / DESCRIPTOR
        value = json.loads(path.read_bytes())
        if fault == "descriptor-size":
            value["width"] = 2
        else:
            value["mean"] = 0.0
        replacement = _json_bytes(value)
        path.write_bytes(replacement)
        manifest["files"][DESCRIPTOR] = manifest["surface_texture"][
            "material_descriptor_sha256"
        ] = digest(replacement)
    elif fault == "material":
        asset_path.unlink()
    elif fault == "recipe":
        path = directory / "recipe.toml"
        value = tomllib.loads(path.read_text())
        value["surface_texture"]["amount"] = 0.1
        path.write_bytes(tomli_w.dumps(value).encode())
        manifest["files"]["recipe.toml"] = digest(path.read_bytes())
    elif fault == "wrong-role":
        manifest["assets"][ALPHA] = manifest["assets"][MATERIAL]
    raw = _json_bytes(manifest)
    if fault == "duplicates":
        raw = b'{"surface_texture":null,' + raw[1:]
    manifest_path.write_bytes(raw)
    with pytest.raises(ProjectError):
        read_revision(project, off["revision"], off["developed_id"])


def test_finish_request_rejects_untrusted_material_and_non_native_operation_scope(tmp_path):
    project, _, _ = fixture_project(tmp_path)
    before = (project / "state.json").read_bytes()
    for material in (
        {"kind": "provided", "canonical_png_sha256": "1" * 64},
        {"kind": "builtin", "id": "fine-paper-v1", "path": "/unreadable/test"},
        {"kind": "saved", "canonical_png_sha256": "0" * 64},
    ):
        with pytest.raises(ProjectError, match="material|Surface texture"):
            operations.apply_operation(project, finish_request(project, material=material))
    with pytest.raises(ProjectError, match="scope"):
        operations.apply_operation(project, finish_request(project, scope=(0, 0, 4, 4)))
    assert (project / "state.json").read_bytes() == before


def test_provided_material_is_bound_to_trusted_bytes_and_rejected_by_raw_cli(tmp_path):
    from blackmask.surface_material import decode_surface_material

    project, _, _ = fixture_project(tmp_path)
    source = tmp_path / "provided.png"
    cli_material(source)
    frozen = decode_surface_material(source.read_bytes(), display_name=source.name)
    canonical = frozen.descriptor["canonical_png_sha256"]
    change = finish_request(
        project, material={"kind": "provided", "canonical_png_sha256": canonical}
    )
    raw = tmp_path / "request.json"
    raw.write_bytes(_json_bytes(change))
    with pytest.raises(ProjectError, match="CLI cannot supply"):
        operations.apply_operation(project, change, request_file=raw)
    mismatched = finish_request(
        project, material={"kind": "provided", "canonical_png_sha256": "a" * 64}
    )
    with pytest.raises(ProjectError, match="matching trusted input"):
        operations.apply_operation(project, mismatched, surface_material_input=frozen)
    source.unlink()
    result = operations.apply_operation(project, change, surface_material_input=frozen)
    assert result["surface_texture"]["material_sha256"] == canonical


def test_finished_matte_resumes_completed_stage_without_applying_pending_draft(
    tmp_path, monkeypatch
):
    project, _, base = fixture_project(tmp_path)
    surface = operations.apply_operation(project, finish_request(project))
    pending = pending_recipe(project, film_grain=GRAIN, surface_texture=dict(SURFACE, amount=0.8))
    prepared = operations.apply_operation(project, request(project))
    approve(project, prepared)
    existing = set((project / "requests").iterdir())

    def interrupted(*args, **kwargs):
        raise OSError("simulated completed-stage interruption")

    with monkeypatch.context() as fault:
        fault.setattr(operations, "_publish_new_directory", interrupted)
        with pytest.raises(OSError, match="completed-stage interruption"):
            run_matte(project)
    (operation,) = set((project / "requests").iterdir()) - existing
    assert (operation / "completion.json").is_file()
    resumed = operations.resume_operation(project, operation.name)
    _, manifest = saved_manifest(project, resumed)
    assert manifest["surface_texture"] == surface["surface_texture"]
    assert "film_grain" not in manifest
    assert (project / "recipe.toml").read_bytes() == pending
    assert read_project(project)["accepted_revision"] == base["revision"]


@pytest.mark.parametrize("failure", ["space", "import-changed", "before-state", "after-state"])
def test_result_finish_publication_reports_observed_pointers_on_failures(
    tmp_path, monkeypatch, failure
):
    from blackmask import effects
    from blackmask import project as project_io
    from blackmask.export import publish_artifacts

    project, _, base = fixture_project(tmp_path)
    path = tmp_path / "input tile.png"
    change = finish_request(project, material=cli_material(path), candidate=False)
    state_path = project / "state.json"
    before = state_path.read_bytes()
    atomic_json = effects._atomic_json
    sync_directory = project_io._sync_directory

    def exhausted(*args):
        raise ProjectError("simulated low disk space")

    def mutate_on_publication(stage, destination):
        publish_artifacts(stage, destination)
        cli_material(path, np.arange(6, dtype=np.uint16).reshape((2, 3)))

    def fail_before_replace(target, *args, **kwargs):
        if target == state_path:
            raise OSError("simulated state-write failure")
        return atomic_json(target, *args, **kwargs)

    def fail_after_replace(target):
        if target == project and state_path.read_bytes() != before:
            raise OSError("simulated post-replacement directory sync")
        return sync_directory(target)

    if failure == "space":
        monkeypatch.setattr(effects, "check_space", exhausted)
        message = "low disk space"
    elif failure == "import-changed":
        monkeypatch.setattr("blackmask.export.publish_artifacts", mutate_on_publication)
        message = "material import changed"
    elif failure == "before-state":
        monkeypatch.setattr(effects, "_atomic_json", fail_before_replace)
        message = "state-write failure"
    else:
        monkeypatch.setattr(project_io, "_sync_directory", fail_after_replace)
        message = "directory durability is uncertain"
    with pytest.raises(ProjectError, match=message):
        operations.apply_operation(project, change)
    state = read_project(project)
    assert state["accepted_revision"] == base["revision"]
    if failure == "after-state":
        assert state["working_revision"] == state["latest_result_revision"] != base["revision"]
        assert read_revision(project, state["working_revision"], base["developed_id"])[
            "surface_texture"
        ]
    else:
        assert state_path.read_bytes() == before
    assert read_revision(project, base["revision"], base["developed_id"])["final_acceptable"]
