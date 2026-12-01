"""Stars transactions through normal CLI, viewer, and immutable revision writers."""

import json
import sys
import tomllib
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
import tomli_w
from test_cloud_project import cloud_request
from test_effects import fixture_project
from test_matte_operations import StubSession, run_matte
from test_operations import edits, request
from test_repair_operations import repair_guides, repair_request
from test_stars_project import ALPHA, LOCK, SIZE, settings
from test_viewer import running

from blackmask import operations
from blackmask.cli import main
from blackmask.project import ProjectError, _json_bytes, digest, read_project, read_revision
from blackmask.stars_store import stars_settings_from_recipe, stars_settings_to_recipe
from blackmask.viewer import ReviewServer

V2 = "linear-srgb-subject-aware-stars-v2"


def stars_request(project, config=None, *, disable=False, candidate=True):
    return request(
        project,
        kind="effects",
        scope_xyxy=[0, 0, *SIZE],
        candidate_comparison=candidate,
        stars={"action": "disable"}
        if disable
        else {"action": "apply", "settings": config or settings()},
    )


def stars_edit(project, config, authored, *, pattern="keep", view="native", candidate=True):
    return request(
        project,
        kind="effects",
        scope_xyxy=[0, 0, *SIZE],
        candidate_comparison=candidate,
        stars={
            "action": "edit",
            "schema_version": 1,
            "pattern": pattern,
            "view": view,
            "settings": {
                key: value for key, value in config.items() if key not in {"authored", "appearance"}
            },
            "authored": authored,
        },
    )


def appearance_edit(project, config, authored, overrides, **options):
    operation = stars_edit(project, config, authored, **options)
    parent = project / "revisions" / operation["base_revision"] / "manifest.json"
    operation["stars"].update(
        schema_version=2,
        donor_manifest_sha256=digest(parent.read_bytes()),
        appearance={"profile_version": 1, "overrides": overrides},
    )
    return operation


def per_star(target, size=50, warmth=65):
    return {"target": target, "size_percent": size, "warmth_percent": warmth}


@pytest.mark.parametrize("contents", [b"{", b"[]"])
def test_stars_edit_preflight_reports_invalid_donor_as_project_error(tmp_path, contents):
    from blackmask.effects import preflight_stars_operation

    project, _, _ = fixture_project(tmp_path)
    operation = stars_edit(project, settings(), [], pattern="new")
    revision = operation["base_revision"]
    (project / "revisions" / revision / "manifest.json").write_bytes(contents)
    with pytest.raises(ProjectError, match=f"Invalid or incomplete revisions/{revision}/manifest"):
        preflight_stars_operation(project, operation)


def test_stars_generated_edit_admits_both_historical_operand_reads(tmp_path, monkeypatch):
    from blackmask import stars_store
    from blackmask.stars import star_points

    project, _, _ = fixture_project(tmp_path)
    config = dict(settings(seed=157), star_count=12)
    result = operations.apply_operation(project, stars_edit(project, config, [], pattern="new"))
    revision, developed = result["revision"], result["developed_id"]
    donor = read_revision(project, revision, developed)
    directory = project / "revisions" / revision
    point = next(star_points(stars_store.saved_stars(project, directory, donor)))
    assert point.glow
    request = appearance_edit(project, config, [], [per_star(point.target.record())])
    change = stars_store.validate_stars_operation(request, SIZE)
    edit = stars_store.effective_stars_edit(change, donor["stars"], SIZE, developed, None)
    assert len(edit.generated_targets) == 1
    # One witness, the generated selection scan, and one native read of each operand.
    required = 1 + stars_store.generated_edit_visits(edit, donor, SIZE) + 2 * SIZE[0] * SIZE[1]
    monkeypatch.setattr(stars_store, "_MAX_HISTORY_VISITS", required - 1)
    with pytest.raises(ProjectError, match="budget"):
        stars_store.preflight_stars_edit_history(
            project, directory, donor, edit, None, extended=True
        )
    monkeypatch.setattr(stars_store, "_MAX_HISTORY_VISITS", required)
    stars_store.preflight_stars_edit_history(project, directory, donor, edit, None, extended=True)


@pytest.mark.parametrize("generator", ["legacy", "subject", "varied"])
def test_single_star_edit_keeps_generator_and_reopens_through_cli(tmp_path, monkeypatch, generator):
    from test_stars_delivery import historical_stars

    from blackmask.stars import star_points
    from blackmask.stars_store import saved_stars

    if generator == "legacy":
        project, _ = historical_stars(tmp_path)
        state = read_project(project)
        donor = read_revision(project, state["working_revision"], state["developed_id"])
    else:
        project, _, _ = fixture_project(tmp_path)
        config = dict(settings(), star_count=30)
        donor = operations.apply_operation(
            project,
            stars_request(project, config)
            if generator == "subject"
            else stars_edit(project, config, [], pattern="new"),
        )
    developed = donor["developed_id"]
    revision = donor["revision"]
    donor = read_revision(project, revision, developed)
    directory = project / "revisions" / revision
    saved = saved_stars(project, directory, donor)
    points = list(star_points(saved))
    point = next(
        point
        for point in points
        if point.glow
        or (
            saved.alpha16[int(point.y), int(point.x)] == 0
            and not saved.protection[int(point.y), int(point.x)]
        )
    )
    target = {"domain": point.target.domain, "index": point.target.key}
    if point.target.anchor_xy is not None:
        target["anchor_xy"] = list(point.target.anchor_xy)
    adjustment = per_star(target)
    operation = appearance_edit(project, saved.settings, [], [adjustment])
    request_path = tmp_path / "appearance.json"
    request_path.write_bytes(_json_bytes(operation))
    monkeypatch.setattr(
        sys, "argv", ["blackmask", "run", str(project), "--request", str(request_path)]
    )
    assert main() == 0
    state = read_project(project)
    updated = read_revision(project, state["working_revision"], developed)
    record = updated["stars"]
    assert record["schema_version"] == 3 and not record["settings"]["authored"]
    assert record["algorithm"] == donor["stars"]["algorithm"]
    assert record["settings"]["seed"] == saved.settings["seed"]
    assert record["settings"]["appearance"]["overrides"] == [adjustment]
    new_dir = project / "revisions" / updated["revision"]
    assert [p.target for p in star_points(saved_stars(project, new_dir, updated))] == [
        p.target for p in points
    ]
    muted = operations.apply_operation(project, stars_request(project, disable=True))
    assert muted["stars"]["settings"] == dict(record["settings"], enabled=False)
    assert muted["stars"]["appearance_profile"] == record["appearance_profile"]
    legacy_config = {key: value for key, value in saved.settings.items() if key != "authored"}
    for old in (stars_request(project, legacy_config), stars_edit(project, saved.settings, [])):
        with pytest.raises(ProjectError, match="appearance"):
            operations.apply_operation(project, old)
    operations.restore_revision(project, updated["revision"], replace_drafts=True)
    assert read_project(project)["working_revision"] == updated["revision"]
    reset = operations.apply_operation(
        project, appearance_edit(project, saved.settings, [], [per_star(target, 100, 0)])
    )
    assert reset["stars"]["settings"]["appearance"]["overrides"] == []
    effective = tomllib.loads(
        (project / "revisions" / reset["revision"] / "recipe.toml").read_text()
    )
    assert (
        stars_settings_from_recipe(effective["stars"], saved.native_size_wh)
        == reset["stars"]["settings"]
    )


def test_foreground_appearance_rejects_swapped_valid_anchors_on_write_and_reopen(tmp_path):
    from test_stars_project import SETTINGS, edit_file, save_manifest, write_recipe

    from blackmask.project import _validation_scope
    from blackmask.stars import star_points
    from blackmask.stars_store import saved_stars

    project, _, _ = fixture_project(tmp_path)
    config = dict(settings(seed=157), star_count=12)
    donor = operations.apply_operation(project, stars_edit(project, config, [], pattern="new"))
    donor = read_revision(project, donor["revision"], donor["developed_id"])
    donor_dir = project / "revisions" / donor["revision"]
    first, second, *_ = star_points(saved_stars(project, donor_dir, donor))
    assert first.glow and second.glow
    correct = [
        {"domain": "foreground", "index": p.target.key, "anchor_xy": list(p.target.anchor_xy)}
        for p in (first, second)
    ]
    swapped = [
        dict(correct[0], anchor_xy=correct[1]["anchor_xy"]),
        dict(correct[1], anchor_xy=correct[0]["anchor_xy"]),
    ]
    state = (project / "state.json").read_bytes()
    revisions = set((project / "revisions").iterdir())
    for bad in (swapped, [{"domain": "base", "index": 0}]):
        operation = appearance_edit(project, config, [], [per_star(target) for target in bad])
        with pytest.raises(ProjectError, match="Stars.*target"):
            operations.apply_operation(project, operation)
        assert (project / "state.json").read_bytes() == state
        assert set((project / "revisions").iterdir()) == revisions
    operation = appearance_edit(project, config, [], [per_star(target) for target in correct])
    operation["stars"]["donor_manifest_sha256"] = "0" * 64
    with pytest.raises(ProjectError, match="Stars.*donor"):
        operations.apply_operation(project, operation)
    updated = operations.apply_operation(
        project, appearance_edit(project, config, [], [per_star(target) for target in correct])
    )
    folder = project / "revisions" / updated["revision"]
    manifest = read_revision(project, updated["revision"], donor["developed_id"])
    with _validation_scope():
        read_revision(project, updated["revision"], donor["developed_id"])
        forged = {"profile_version": 1, "overrides": [per_star(target) for target in swapped]}
        manifest["stars"]["settings"]["appearance"] = forged
        raw = _json_bytes(manifest["stars"]["settings"])
        edit_file(folder, manifest, SETTINGS, raw)
        manifest["stars"]["settings_sha256"] = digest(raw)
        write_recipe(folder, manifest, manifest["stars"]["settings"])
        retained = json.loads((folder / "request.json").read_bytes())
        retained["stars"]["appearance"] = forged
        manifest["effects_reuse"]["request"]["stars"]["appearance"] = forged
        edit_file(folder, manifest, "request.json", _json_bytes(retained))
        save_manifest(folder, manifest)
        with pytest.raises(ProjectError, match="Stars.*target"):
            read_revision(project, updated["revision"], donor["developed_id"])
    with pytest.raises(ProjectError, match="Stars.*target"):
        read_revision(project, updated["revision"], donor["developed_id"])


def test_dormant_appearance_and_new_pattern_preserve_surviving_authored_ids(tmp_path):
    from blackmask.export import render_saved_result
    from blackmask.stars import star_points
    from blackmask.stars_store import saved_stars

    project, _, base = fixture_project(tmp_path)
    developed = base["developed_id"]
    config = dict(settings(seed=157), star_count=12)
    point = {"id": "accent", "center_xy": [1.5, 1.5], "role": "background"}
    donor = operations.apply_operation(project, stars_edit(project, config, [point], pattern="new"))
    folder = project / "revisions" / donor["revision"]
    verified = read_revision(project, donor["revision"], developed)
    target = next(star_points(saved_stars(project, folder, verified))).target.record()
    automatic, authored = per_star(target), per_star({"domain": "authored", "id": "accent"})
    adjusted = operations.apply_operation(
        project, appearance_edit(project, config, [point], [automatic, authored])
    )
    disabled_count = operations.apply_operation(
        project,
        appearance_edit(project, dict(config, star_count=0), [point], [automatic, authored]),
    )
    assert disabled_count["stars"]["settings"]["appearance"]["overrides"] == [authored, automatic]
    with pytest.raises(ProjectError, match="active saved pattern"):
        operations.apply_operation(
            project, appearance_edit(project, config, [point], [per_star(target, 75), authored])
        )
    visible = operations.apply_operation(
        project, appearance_edit(project, config, [point], [automatic, authored])
    )
    np.testing.assert_array_equal(
        render_saved_result(project, visible["revision"], developed),
        render_saved_result(project, adjusted["revision"], developed),
    )
    next_config = dict(config, seed=158)
    with pytest.raises(ProjectError, match="new Stars pattern"):
        operations.apply_operation(
            project,
            appearance_edit(project, next_config, [point], [automatic, authored], pattern="new"),
        )
    rerolled = operations.apply_operation(
        project, appearance_edit(project, next_config, [point], [], pattern="new")
    )
    assert rerolled["stars"]["settings"]["appearance"]["overrides"] == [authored]
    removed = operations.apply_operation(project, appearance_edit(project, next_config, [], []))
    assert removed["stars"]["settings"]["appearance"]["overrides"] == []


@pytest.mark.parametrize("historical", [False, True])
def test_authored_native_edit_preserves_and_restores_donor_pixels(tmp_path, historical):
    from blackmask.export import render_saved_result, render_saved_result_with_alpha

    project, _, parent = fixture_project(tmp_path)
    config = dict(settings(), star_count=128 if historical else 0, amount=0.7)
    if historical:
        parent = operations.apply_operation(project, stars_request(project, config))
    developed = parent["developed_id"]
    baseline = render_saved_result(project, parent["revision"], developed)
    point = {"id": "single", "center_xy": [0.5, 1.5], "role": "background"}
    placed = operations.apply_operation(project, stars_edit(project, config, [point]))
    assert placed["stars"]["algorithm"] == (V2 if historical else "linear-srgb-varied-stars-v3")
    record = placed["stars"]
    assert record["settings"]["authored"] == [dict(point, profile_version=1)]
    assert read_revision(project, placed["revision"], developed)["stars"] == record
    updated = render_saved_result(project, placed["revision"], developed)
    expected_support = np.zeros(baseline.shape[:2], bool)
    expected_support[1, 0] = True
    assert (updated[expected_support] > baseline[expected_support]).all()
    np.testing.assert_array_equal(updated[~expected_support], baseline[~expected_support])
    np.testing.assert_array_equal(
        render_saved_result_with_alpha(
            project, placed["revision"], developed, stars_compare="depth"
        )[0],
        updated,
    )
    repeat = operations.apply_operation(project, stars_edit(project, config, [point]))
    assert repeat["reused"] and repeat["revision"] == placed["revision"]
    with pytest.raises(ProjectError, match="author|edit"):
        operations.apply_operation(project, stars_request(project, config))
    removed = operations.apply_operation(project, stars_edit(project, config, []))
    np.testing.assert_array_equal(
        render_saved_result(project, removed["revision"], developed), baseline
    )


def test_edit_pattern_and_master_controls_keep_authored_points(tmp_path):
    from blackmask.export import render_saved_result

    project, _, parent = fixture_project(tmp_path)
    point = {"id": "petal", "center_xy": [3.5, 1.5], "role": "foreground"}
    config = dict(settings(seed=2**32 - 1), star_count=0)
    first = operations.apply_operation(project, stars_edit(project, config, [point], pattern="new"))
    developed = parent["developed_id"]
    baseline = render_saved_result(project, parent["revision"], developed)
    authored = render_saved_result(project, first["revision"], developed)
    assert (authored[1, 3] > baseline[1, 3]).all()
    with pytest.raises(ProjectError, match="pattern|seed"):
        operations.apply_operation(project, stars_edit(project, dict(config, seed=0), [point]))
    changed = operations.apply_operation(
        project, stars_edit(project, dict(config, seed=0), [point], pattern="new")
    )
    assert changed["stars"]["settings"]["seed"] == 0
    assert changed["stars"]["settings"]["authored"] == first["stars"]["settings"]["authored"]
    np.testing.assert_array_equal(
        render_saved_result(project, changed["revision"], developed), authored
    )
    muted = operations.apply_operation(
        project, stars_edit(project, dict(config, seed=0, amount=0), [point])
    )
    off = operations.apply_operation(project, stars_request(project, disable=True))
    for result in (muted, off):
        assert result["stars"]["settings"]["authored"] == first["stars"]["settings"]["authored"]
        np.testing.assert_array_equal(
            render_saved_result(project, result["revision"], developed), baseline
        )


def test_padding_edit_is_bound_to_verified_placement_and_survives_reframing(tmp_path):
    from test_member_presentations import write_placement
    from test_stars_project import SETTINGS, edit_file, save_manifest, write_recipe

    project, _, parent = fixture_project(tmp_path)
    developed, revision = parent["developed_id"], parent["revision"]
    hashed = digest((project / "revisions" / revision / "manifest.json").read_bytes())
    write_placement(project, revision, developed, hashed)
    path = project / "member-placement.json"
    view = digest(_json_bytes(json.loads(path.read_bytes())))
    point = {"id": "padding", "center_xy": [-0.5, 1.25], "role": "background"}
    config = dict(settings(), star_count=0)
    with pytest.raises(ProjectError, match="placement|native"):
        operations.apply_operation(project, stars_edit(project, config, [point]))
    with pytest.raises(ProjectError, match="foreground|support"):
        operations.apply_operation(
            project, stars_edit(project, config, [dict(point, role="foreground")], view=view)
        )
    pending = stars_edit(project, config, [point], view=view)
    write_placement(project, revision, developed, hashed, translation_xy=(1, 1))
    with pytest.raises(ProjectError, match="placement"):
        operations.apply_operation(project, pending)
    write_placement(project, revision, developed, hashed)
    placed = operations.apply_operation(project, pending)
    recorded = placed["stars"]["settings"]["authored"][0]
    assert recorded["center_xy"] == [-0.5, 1.25]
    assert recorded["placement"]["translation_xy"] == [2, 1]
    write_placement(project, revision, developed, hashed, translation_xy=(1, 1))
    assert read_revision(project, placed["revision"], developed)["stars"] == placed["stars"]
    retained = operations.apply_operation(project, stars_edit(project, config, [point]))
    assert retained["stars"]["settings"]["authored"] == [recorded]
    origin = project / "revisions" / placed["revision"]
    manifest = json.loads((origin / "manifest.json").read_bytes())
    changed = digest(_json_bytes(json.loads(path.read_bytes())))
    forged = manifest["stars"]["settings"]
    forged["authored"][0]["placement"].update(sha256=changed, translation_xy=[1, 1])
    retained_request = json.loads((origin / "request.json").read_bytes())
    retained_request["stars"]["view"] = changed
    edit_file(origin, manifest, "request.json", _json_bytes(retained_request))
    edit_file(origin, manifest, SETTINGS, _json_bytes(forged))
    write_recipe(origin, manifest, forged)
    manifest["stars"]["settings_sha256"] = manifest["files"][SETTINGS]
    save_manifest(origin, manifest)
    with pytest.raises(ProjectError, match="placement witness"):
        read_revision(project, placed["revision"], developed)


def viewer_action(project, operation):
    return {
        **{k: v for k, v in operation.items() if k not in {"kind", "schema_version"}},
        "action": "effects",
        "revision_manifest_sha256": digest(
            (project / "revisions" / operation["base_revision"] / "manifest.json").read_bytes()
        ),
        "authoring_digest": operations.guidance_draft_digest(project),
    }


def pending_recipe(project, **changes):
    path = project / "recipe.toml"
    pending = (
        b"# editable draft\n"
        + tomli_w.dumps(dict(tomllib.loads(path.read_text()), **changes)).encode()
    )
    path.write_bytes(pending)
    return pending


@pytest.mark.parametrize("mixed", [False, True])
def test_legacy_stars_apply_upgrades_on_explicit_apply_only(tmp_path, mixed):
    from test_rim_light_project import rim_request
    from test_stars_delivery import historical_stars

    from blackmask.stars import STARS_ALGORITHM

    project, capture = historical_stars(tmp_path, "v12" if mixed else "v11")
    revision = capture["revision"]
    old = capture["record"]["stars"]
    developed = old["developed_id"]
    assert read_revision(project, revision, developed)["stars"]["algorithm"] == STARS_ALGORITHM
    if mixed:
        inherited = operations.apply_operation(project, rim_request(project, disable=True))
        assert inherited["stars"] == old
        assert (
            inherited["effects_reuse"]["execution"]["version"] == "validated-effects-v14-rim-light"
        )
    off = operations.apply_operation(project, stars_request(project, disable=True))
    assert off["stars"]["algorithm"] == STARS_ALGORITHM and not off["stars"]["settings"]["enabled"]
    new = operations.apply_operation(project, stars_request(project, old["settings"]))
    assert new["revision"] != revision and new["stars"]["algorithm"] == V2
    assert new["stars"]["settings"] == old["settings"]
    assert new["effects_reuse"]["inputs"]["stars_algorithm"] == V2
    assert new["effects_reuse"]["execution"]["version"] == "validated-effects-v15-subject-stars"
    if mixed:
        execution = new["effects_reuse"]["execution"]["algorithms"]
        assert execution["rim_light"] == new["rim_light"]["algorithm"]
    repeat = operations.apply_operation(project, stars_request(project, old["settings"]))
    assert repeat["reused"] and repeat["revision"] == new["revision"]
    rebuilt = operations.apply_operation(project, rim_request(project))
    assert rebuilt["stars"] == new["stars"] and "rim_light" in rebuilt
    assert rebuilt["effects_reuse"]["execution"]["version"] == "validated-effects-v15-subject-stars"
    assert read_revision(project, revision, developed)["stars"] == old


def test_new_stars_witness_survives_missing_runtime_and_prevents_substitution(
    tmp_path, monkeypatch
):
    from blackmask import effects
    from blackmask.stars import STARS_ALGORITHM

    monkeypatch.setattr(effects, "_effects_execution_identity", lambda: None)
    project, _, base = fixture_project(tmp_path)
    value = settings(enabled=False)
    first = operations.apply_operation(project, stars_request(project, value))
    assert first["stars"]["algorithm"] == V2
    assert first["effects_reuse"]["execution"] is None
    assert first["effects_reuse"]["inputs"]["stars_algorithm"] == V2
    next_apply = operations.apply_operation(project, stars_request(project, value))
    assert not next_apply["reused"] and next_apply["revision"] != first["revision"]
    path = project / "revisions" / next_apply["revision"] / "manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest["stars"]["algorithm"] = STARS_ALGORITHM
    path.write_bytes(_json_bytes(manifest))
    with pytest.raises(ProjectError, match="Stars algorithm"):
        read_revision(project, next_apply["revision"], base["developed_id"])


def test_apply_disable_repeat_restore_recovery(tmp_path):
    project, _, base = fixture_project(tmp_path)
    master = (tmp_path / "source.tif").read_bytes()
    original = read_revision(project, base["revision"], base["developed_id"])
    assert operations.apply_operation(project, stars_request(project, disable=True))["reused"]
    config = settings(lift=True, shade=True)
    with ReviewServer(project) as server:
        first = server.execute(
            viewer_action(project, stars_request(project, config, candidate=False))
        )
    identity = first["effects_reuse"]
    assert identity["request"]["stars"]["settings"] == config
    assert identity["execution"]["version"] == "validated-effects-v15-subject-stars"
    assert identity["execution"]["algorithms"]["stars"] == first["stars"]["algorithm"]
    assert "scipy" in identity["execution"]["packages"]
    current = read_revision(project, first["revision"], base["developed_id"])
    for role in (ALPHA, LOCK, "foreground_rgb16.tif"):
        assert current["assets"][role] == original["assets"][role]
    with pytest.raises(ProjectError, match="candidate"):
        operations.apply_operation(project, stars_request(project, config, candidate=False))
    repeat = operations.apply_operation(project, stars_request(project, config))
    assert repeat["reused"] and repeat["revision"] == first["revision"]
    assert repeat["base_manifest_sha256"] == first["revision_manifest_sha256"]
    off = operations.apply_operation(project, stars_request(project, disable=True))
    assert off["stars"]["settings"] == dict(config, enabled=False)
    assert read_revision(project, off["revision"], base["developed_id"])["schema_version"] == 4
    pending = pending_recipe(project, stars=stars_settings_to_recipe(settings(seed=500)))
    assert (
        operations.apply_operation(project, stars_request(project, disable=True))["revision"]
        == off["revision"]
    )
    assert (project / "recipe.toml").read_bytes() == pending
    restored = operations.restore_revision(project, first["revision"], replace_drafts=True)
    assert restored["accepted_revision"] == base["revision"]
    assert (Path(restored["recovery_directory"]) / "recipe.toml").read_bytes() == pending
    assert (
        stars_settings_from_recipe(
            tomllib.loads((project / "recipe.toml").read_text())["stars"], SIZE
        )
        == config
    )
    assert (tmp_path / "source.tif").read_bytes() == master


@pytest.mark.parametrize(
    "enabled,lift,shade",
    [
        (False, False, False),
        (True, False, False),
        (True, True, False),
        (True, False, True),
        (True, True, True),
        (False, True, True),
    ],
)
def test_stars_toml_apply_matte_restore_publication(tmp_path, enabled, lift, shade):
    project, _, base = fixture_project(tmp_path)
    config = settings(enabled=enabled, lift=lift, shade=shade)
    first = operations.apply_operation(project, stars_request(project, config))
    pending = pending_recipe(project, stars=stars_settings_to_recipe(settings(seed=634)))
    lock = {
        "role": "lock",
        "id": "partial",
        "shape": "rectangle",
        "xyxy": [2, 0, 3, 1],
        "revision": base["revision"],
    }
    prep = operations.apply_operation(
        project, request(project, guide_edits_file=edits(project, [lock]))
    )
    prep2 = operations.apply_operation(project, request(project))
    for item in (prep, prep2):
        directory = project / "revisions" / item["revision"]
        manifest = read_revision(project, item["revision"], base["developed_id"])
        assert manifest["stars"]["alpha_sha256"] is None
        assert manifest["stars"]["protection_sha256"] != first["stars"]["protection_sha256"]
        assert manifest["stars"]["settings"] == config
        assert (directory / "recipe.toml").read_bytes() == pending
    completed = run_matte(project)
    directory = project / "revisions" / completed["revision"]
    assert (directory / "inputs/recipe.toml").read_bytes() == pending
    assert (project / "recipe.toml").read_bytes() == pending
    assert tomllib.loads((directory / "recipe.toml").read_text())[
        "stars"
    ] == stars_settings_to_recipe(config)
    assert completed["stars"]["settings"] == config
    assert (
        completed["stars"]["alpha_sha256"]
        == read_revision(project, completed["revision"], base["developed_id"])["assets"][ALPHA][
            "sha256"
        ]
    )
    restored = operations.restore_revision(project, prep["revision"], replace_drafts=True)
    assert restored["accepted_revision"] == base["revision"]
    assert (project / "recipe.toml").read_bytes() == pending


@pytest.mark.parametrize("authored", [False, True, "appearance"])
def test_prepare_matte_repair_rebind_saved_stars(tmp_path, authored):
    project, _, base = fixture_project(tmp_path)
    config = settings(lift=True)
    point = {"id": "later-protected", "center_xy": [2.5, 0.5], "role": "foreground"}
    update = (
        appearance_edit(
            project,
            dict(config, star_count=0),
            [point],
            [per_star({"domain": "authored", "id": point["id"]}, 150, 80)],
        )
        if authored == "appearance"
        else (
            stars_edit(project, dict(config, star_count=0), [point])
            if authored
            else stars_request(project, config)
        )
    )
    applied = operations.apply_operation(project, update)
    pending = pending_recipe(project, stars=stars_settings_to_recipe(settings(seed=58, shade=True)))
    repair_guides(project, [1, 1, 5, 3])
    lock = {
        "id": "new-lock",
        "role": "lock",
        "shape": "rectangle",
        "xyxy": [2, 0, 3, 1],
        "revision": base["revision"],
    }
    prep = operations.apply_operation(
        project, request(project, guide_edits_file=edits(project, [lock]))
    )
    operation = repair_request(project, prep, [0, 0, 6, 4], [1, 1, 5, 3])
    from blackmask.review import write_revision_overview

    with (
        patch(
            "blackmask.review.write_revision_overview", wraps=write_revision_overview
        ) as overview,
        patch("blackmask.operations.VitMatteSession", StubSession),
        patch.object(
            StubSession,
            "predict",
            side_effect=lambda rgb, guide, device: (np.full(guide.shape, 0.625), {}),
        ),
    ):
        repaired = operations.apply_operation(project, operation, model_cache=Path("unused"))
    assert len(overview.call_args_list) == 2
    after, before = (call.kwargs["stars"] for call in overview.call_args_list)
    assert after.alpha16[2, 2] == 40959 and before.alpha16[2, 2] == 16384
    assert after.protection[0, 2] and not before.protection[0, 2]
    assert after.settings == before.settings == applied["stars"]["settings"]
    assert repaired["stars"]["settings"] == applied["stars"]["settings"]
    assert repaired["stars"]["alpha_sha256"] != applied["stars"]["alpha_sha256"]
    assert (project / "recipe.toml").read_bytes() == pending
    assert read_project(project)["accepted_revision"] == base["revision"]
    if authored:
        from blackmask.stars import blend_stars_into_result

        old = np.full((*before.alpha16.shape, 3), 24000, np.uint16)
        new = old.copy()
        blend_stars_into_result(old, before, before.native_viewport())
        blend_stars_into_result(new, after, after.native_viewport())
        assert (old[0, 2] > 24000).all()
        assert (new == 24000).all()


@pytest.mark.parametrize("visit_budget", [101, 108])
def test_foreground_edits_share_history_validation_for_unchanged_protection(
    tmp_path, monkeypatch, visit_budget
):
    from blackmask import assets, effects, stars_store

    project, _, base = fixture_project(tmp_path)
    config = dict(settings(), star_count=0)
    coordinates = ([2.5, 1.5], [3.5, 1.5], [2.5, 2.5])

    def move_star(centre):
        return stars_edit(
            project, config, [{"id": "petal", "center_xy": centre, "role": "foreground"}]
        )

    monkeypatch.setattr(stars_store, "_MAX_HISTORY_VISITS", visit_budget)
    first = operations.apply_operation(project, move_star(coordinates[0]))
    repaired = []
    for index, prediction in enumerate((0.5, 0.75)):
        prepared = repair_guides(project, [1, 1, 5, 3])
        operation = repair_request(project, prepared, [0, 0, *SIZE], [1, 1, 5, 3])
        with (
            patch("blackmask.operations.VitMatteSession", StubSession),
            patch.object(
                StubSession,
                "predict",
                side_effect=lambda rgb, guide, device, prediction=prediction: (
                    np.full(guide.shape, prediction),
                    {},
                ),
            ),
        ):
            repaired.append(
                operations.apply_operation(project, operation, model_cache=Path("unused"))
            )
        if index == 0:
            operations.apply_operation(project, move_star(coordinates[1]))
    assert len({item["stars"]["alpha_sha256"] for item in (first, *repaired)}) == 3
    assert len({item["stars"]["protection_sha256"] for item in (first, *repaired)}) == 1

    latest = move_star(coordinates[2])
    # Three 24-pixel mattes, one 24-pixel lock and six point samples cost 102 visits.
    if visit_budget == 101:
        state = (project / "state.json").read_bytes()
        with (
            patch.object(effects.tempfile, "mkdtemp", wraps=effects.tempfile.mkdtemp) as make_stage,
            pytest.raises(ProjectError, match="work/memory budget"),
        ):
            operations.apply_operation(project, latest)
        make_stage.assert_not_called()
        assert (project / "state.json").read_bytes() == state
        return
    moved = operations.apply_operation(project, latest)
    assets._validate_role.cache_clear()
    stars_store._cached_foreground_samples.cache_clear()
    saved = read_revision(project, moved["revision"], base["developed_id"])
    assert saved["stars"]["settings"]["authored"][0]["center_xy"] == coordinates[2]


def test_unrelated_pending_state_survives(tmp_path):
    project, _, _ = fixture_project(tmp_path)
    pending_cleanup = {"enabled": True, "strength": 0.15}
    pending_recipe(project, color_cleanup=pending_cleanup)
    first = operations.apply_operation(project, stars_request(project))
    assert tomllib.loads((project / "recipe.toml").read_text())["color_cleanup"] == pending_cleanup
    draft = settings(seed=77)
    pending_recipe(project, stars=stars_settings_to_recipe(draft))
    cloud = operations.apply_operation(project, cloud_request(project))
    assert cloud["stars"] == first["stars"]
    assert cloud["effects_reuse"]["execution"]["version"] == "validated-effects-v15-subject-stars"
    assert (
        stars_settings_from_recipe(
            tomllib.loads((project / "recipe.toml").read_text())["stars"], SIZE
        )
        == draft
    )


@pytest.mark.parametrize("route", ["viewer", "effects"])
@pytest.mark.parametrize("invalid", ["scope", "work"])
def test_stars_apply_rejects_before_native_load(tmp_path, route, invalid, monkeypatch):
    project, _, _ = fixture_project(tmp_path)
    operation = stars_request(project, settings(lift=True))
    action = viewer_action(project, operation)
    with ReviewServer(project) as server:
        if invalid == "scope":
            operation["scope_xyxy"] = action["scope_xyxy"] = [0, 0, 4, 2]
            match = "full native"
        else:
            path = project / "source.json"
            source = json.loads(path.read_bytes())
            source["metadata"].update(width=4200, height=4200)
            path.write_bytes(_json_bytes(source))
            operation["scope_xyxy"] = action["scope_xyxy"] = [0, 0, 4200, 4200]
            operation["stars"]["settings"]["relief"]["lift_oval"].update(
                center_xy=[2100, 2100], radii_xy=[4200, 4200]
            )
            operation["stars"]["settings"]["relief"]["shade_oval"] = operation["stars"]["settings"][
                "relief"
            ]["lift_oval"]
            match = "100 million"

        def forbidden(*args, **kwargs):
            pytest.fail("Decoded native project before Stars metadata admission")

        for name in [
            "blackmask.viewer.read_project",
            "blackmask.operations.read_project",
            "blackmask.project.load_developed",
            "blackmask.effects.read_project",
            "blackmask.export.saved_layers",
            "blackmask.effects.load_developed",
        ]:
            monkeypatch.setattr(name, forbidden)
        with pytest.raises(ProjectError, match=match):
            if route == "viewer":
                server.execute(action)
            else:
                operations.apply_operation(
                    project,
                    operation,
                    expected_revision_manifest_sha256=action["revision_manifest_sha256"],
                )


def test_stars_actual_cli_limits_and_changed_reopen(tmp_path, monkeypatch, capsys):
    project, _, base = fixture_project(tmp_path)
    operation = stars_request(project)
    path = tmp_path / "run.json"
    monkeypatch.setattr(sys, "argv", ["blackmask", "run", str(project), "--request", str(path)])
    raw = json.dumps(operation).encode()
    path.write_bytes(raw.replace(b'"stars":', b" " * 65536 + b'"stars":'))
    assert main() != 0 and "65536" in capsys.readouterr().err
    path.write_bytes(raw.replace(b'"seed":', b'"seed":5,"seed":'))
    assert main() != 0 and "Duplicate" in capsys.readouterr().err
    path.write_bytes(raw)

    def swap(*args, **kwargs):
        path.write_bytes(raw + b" ")
        return operations.apply_operation(*args, **kwargs)

    with patch("blackmask.cli.apply_operation", side_effect=swap):
        assert main() != 0 and "Stale" in capsys.readouterr().err
    assert read_project(project)["working_revision"] == base["revision"]
    point = {"id": "cli-point", "center_xy": [0.5, 1.5], "role": "background"}
    path.write_bytes(_json_bytes(stars_edit(project, dict(settings(), star_count=0), [point])))
    assert main() == 0
    edited = json.loads(capsys.readouterr().out)
    assert edited["stars"]["pattern_initialized"] is False
    assert edited["stars"]["settings"]["authored"] == [dict(point, profile_version=1)]
    # A real prepare accepts the existing generic local JSON transport above 2 MB.
    path.write_bytes(_json_bytes(request(project)) + b" " * 2_000_001)
    assert main() == 0
    result = json.loads(capsys.readouterr().out)
    assert read_revision(project, result["revision"], base["developed_id"])["kind"] == "prepare"


def test_stars_http_transport_and_strict_classification(tmp_path):
    project, _, _ = fixture_project(tmp_path)
    action = viewer_action(project, stars_request(project))
    raw = json.dumps(action).encode()
    with running(project) as server:
        for body, expected_status, message in (
            (raw.replace(b'"stars":', b" " * 65536 + b'"stars":'), 400, b"65536"),
            (raw.replace(b'"seed":', b'"seed":2,"seed":'), 400, b"Duplicate"),
            (b"", 413, b"large"),
            (raw, 202, b"started"),
        ):
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            conn.request(
                "POST",
                "/api/action",
                body,
                {
                    **({"Content-Length": "2000001"} if expected_status == 413 else {}),
                    "Origin": server.origin,
                    "Content-Type": "application/json",
                    "X-Blackmask-Token": server.token,
                },
            )
            response = conn.getresponse()
            assert response.status == expected_status and message in response.read()
            conn.close()
        assert server.action_lock.acquire(timeout=15)
        try:
            assert server.action["error"] is None
            assert server.action["result"]["stars"]["settings"] == settings()
        finally:
            server.action_lock.release()


def test_canonical_signed_zero_in_actual_apply_and_matte_recipe(tmp_path):
    project, _, _ = fixture_project(tmp_path)
    draft = settings(seed=51)
    pending_recipe(project, stars=stars_settings_to_recipe(draft))
    applied_config = settings(seed=51)
    applied_config["depth"]["amount"] = -0.0
    first = operations.apply_operation(project, stars_request(project, applied_config))
    pending = pending_recipe(project, stars=stars_settings_to_recipe(draft))
    operations.apply_operation(project, request(project))
    matte = run_matte(project)
    for item in (first, matte):
        path = project / "revisions" / item["revision"] / "recipe.toml"
        decoded = stars_settings_from_recipe(tomllib.loads(path.read_text())["stars"], SIZE)
        assert _json_bytes(decoded) == _json_bytes(applied_config)
    assert (project / "recipe.toml").read_bytes() == pending


@pytest.mark.parametrize("alteration", ["insert", "remove", "replace"])
@pytest.mark.parametrize("kind", ["matte", "repair"])
def test_matte_and_repair_reject_substituted_prepare_donor(tmp_path, alteration, kind):
    from test_stars_project import SETTINGS, edit_file, save_manifest

    project, _, base = fixture_project(tmp_path)
    config = settings(seed=92)
    applied = operations.apply_operation(project, stars_request(project, config))
    if alteration == "insert":
        operations.restore_revision(project, base["revision"], replace_drafts=True)
    pending = pending_recipe(project, stars=stars_settings_to_recipe(settings(seed=94)))
    first = repair_guides(project, [1, 1, 5, 3])
    second = operations.apply_operation(project, request(project))
    operation = (
        repair_request(project, second, [0, 0, 6, 4], [1, 1, 5, 3])
        if kind == "repair"
        else request(project, kind=kind)
    )
    previous_hash = None
    for item in (first, second):
        directory = project / "revisions" / item["revision"]
        record = json.loads((directory / "manifest.json").read_bytes())
        if alteration == "remove":
            del record["stars"]
            (directory / SETTINGS).unlink()
            (directory / "stars").rmdir()
            record["files"].pop(SETTINGS)
            record["schema_version"] = 2
        else:
            forged = settings(seed=98) if alteration == "replace" else config
            raw = _json_bytes(forged)
            (directory / "stars").mkdir(exist_ok=True)
            record["stars"] = dict(
                applied["stars"], settings=forged, settings_sha256=digest(raw), alpha_sha256=None
            )
            edit_file(directory, record, SETTINGS, raw)
            record["schema_version"] = 4
        if previous_hash:
            record["parent_manifest_sha256"] = previous_hash
        save_manifest(directory, record)
        previous_hash = digest((directory / "manifest.json").read_bytes())
    before = (project / "state.json").read_bytes()
    with pytest.raises(ProjectError, match="Stars"):
        operations.apply_operation(project, operation, model_cache=Path("unused"))
    assert (project / "state.json").read_bytes() == before
    assert (project / "recipe.toml").read_bytes() == pending


def test_interrupted_stars_publication_and_preview_recovery(tmp_path):
    from test_previews import generate, managed

    from blackmask.previews import refresh_result_preview

    _, config, project = managed(tmp_path)
    base = generate(project, config)
    operations.accept_revision(project, base["revision"], storage_config=config)
    before = (project / "state.json").read_bytes()
    request = stars_request(project, settings(seed=91, lift=True))
    with (
        patch("blackmask.effects.check_space", side_effect=ProjectError("synthetic low disk")),
        pytest.raises(ProjectError, match="low disk"),
    ):
        operations.apply_operation(project, request, storage_config=config)
    assert (project / "state.json").read_bytes() == before
    with patch("blackmask.previews._atomic_json", side_effect=OSError("failed preview receipt")):
        result = operations.apply_operation(project, request, storage_config=config)
    assert result["preview_pending"]
    saved = read_revision(project, result["revision"], base["developed_id"])
    assert saved["stars"] == result["stars"]
    assert read_project(project)["accepted_revision"] == base["revision"]
    assert refresh_result_preview(project, config)["status"] == "current"
    with (
        patch("blackmask.effects._atomic_json", side_effect=OSError("state unavailable")),
        pytest.raises(ProjectError, match="Stars publication.*visible revision.*state unavailable"),
    ):
        operations.apply_operation(
            project, stars_request(project, disable=True), storage_config=config
        )
    visible = max((project / "revisions").glob("rev-*")).name
    assert (
        read_revision(project, visible, base["developed_id"])["stars"]["settings"]["enabled"]
        is False
    )
    recovered = operations.restore_revision(
        project, visible, replace_drafts=True, storage_config=config
    )
    assert recovered["accepted_revision"] == base["revision"]


def test_stale_writer_manifest_and_authoring_and_request_rechecks(tmp_path):
    project, _, base = fixture_project(tmp_path)
    operation = stars_request(project)
    action = viewer_action(project, operation)
    state = (project / "state.json").read_bytes()
    for key, message in (
        ("expected_revision_manifest_sha256", "manifest"),
        ("expected_authoring_digest", "authoring"),
    ):
        with pytest.raises(ProjectError, match=message):
            operations.apply_operation(project, operation, **{key: "0" * 64})
    path = tmp_path / "request.json"
    path.write_bytes(_json_bytes(operation))
    from blackmask import effects

    real_stage = effects.stage_stars

    def race(*args, **kwargs):
        saved = real_stage(*args, **kwargs)
        path.write_bytes(b" " * 65537)
        return saved

    with (
        patch.object(effects, "stage_stars", side_effect=race),
        pytest.raises(ProjectError, match="Stale effects"),
    ):
        operations.apply_operation(
            project,
            operation,
            request_file=path,
            expected_revision_manifest_sha256=action["revision_manifest_sha256"],
            expected_authoring_digest=action["authoring_digest"],
        )
    assert (project / "state.json").read_bytes() == state
    assert read_project(project)["working_revision"] == base["revision"]


@pytest.mark.parametrize("hint", ["missing", "contradictory", "unrelated-large"])
def test_native_review_parent_uses_bound_request_through_bounded_reader(
    tmp_path, monkeypatch, hint
):
    from test_stars_project import apply_fixture, child, edit_file, save_manifest

    from blackmask.review import _native_review_parent

    project, directory, manifest = apply_fixture(tmp_path, settings())
    if hint == "unrelated-large":
        directory, manifest = child(project, manifest, "effects")
        raw = (directory / "request.json").read_bytes()
        edit_file(directory, manifest, "request.json", raw + b" " * 2_000_005)
        save_manifest(directory, manifest)
    elif hint == "contradictory":
        manifest["effects_reuse"]["request"] = {"background": {}}
        save_manifest(directory, manifest)
    validated = read_revision(project, manifest["revision"], manifest["developed_id"])
    request_path = directory / "request.json"
    read_bytes = Path.read_bytes

    def bounded_only(path):
        assert path != request_path, "unbounded retained request read"
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", bounded_only)
    parent = _native_review_parent(project, validated)
    if hint == "unrelated-large":
        assert parent is None
    else:
        assert parent["revision"] == manifest["parent"]


@pytest.mark.parametrize(
    "route,ceiling",
    [
        ("effects", 55),
        ("repair", 55),
        ("native-review", 55),
        ("retained-comparison", 109),
        ("presentation-comparison", 55),
        ("presentation-retained-comparison", 163),
    ],
)
def test_one_product_admits_all_stars_rows_before_first_render(
    tmp_path, monkeypatch, route, ceiling
):
    from blackmask import export, review, stars

    project, _, original = fixture_project(tmp_path)
    config = dict(settings(lift=True, shade=True), star_count=0)
    first = operations.apply_operation(project, stars_request(project, config))
    config["relief"]["lift_ev"] = 0.45
    if route == "effects":
        operation = stars_request(project, config)
    elif route == "repair":
        prep = repair_guides(project, [1, 1, 5, 3])
        operation = repair_request(project, prep, [0, 0, *SIZE], [1, 1, 5, 3])
    else:
        first = operations.apply_operation(project, stars_request(project, config))
    state = (project / "state.json").read_bytes()
    revisions = sorted(p.name for p in (project / "revisions").glob("rev-*"))
    monkeypatch.setattr(stars, "STARS_MAX_VISITS", ceiling)
    monkeypatch.setattr(export, "STARS_MAX_VISITS", ceiling)
    assert json.loads(state)["accepted_revision"] == original["revision"]
    presentation = None
    if route.startswith("presentation-"):
        presentation = {
            "mode": "add-margins",
            "developed_id": first["developed_id"],
            "revision": first["revision"],
            "revision_manifest_sha256": first["revision_manifest_sha256"],
            "margins": {"left_px": 1, "right_px": 0, "top_px": 0, "bottom_px": 0},
        }

    with (
        patch.object(
            review,
            "review_panels",
            side_effect=AssertionError("rendered before aggregate admission"),
        ),
        pytest.raises(ProjectError, match="100 million"),
    ):
        if route == "effects":
            operations.apply_operation(project, operation)
        elif route == "repair":
            with patch.object(operations, "VitMatteSession", StubSession):
                operations.apply_operation(project, operation, model_cache=Path("unused"))
        else:
            review.review_project(
                project,
                revision=first["revision"],
                crops=[[0, 0, *SIZE]],
                comparison=route.endswith("comparison"),
                retain_native="retained-comparison" in route,
                presentation=presentation,
            )
    assert (project / "state.json").read_bytes() == state
    assert sorted(p.name for p in (project / "revisions").glob("rev-*")) == revisions
    assert not list((project / "reviews").glob("**/manifest.json"))


def test_native_review_exact_admission_for_one_and_two_active_rows(tmp_path, monkeypatch):
    from blackmask import export, review, stars

    project, _, _ = fixture_project(tmp_path)
    config = dict(settings(lift=True, shade=True), star_count=0)
    monkeypatch.setattr(stars, "STARS_MAX_VISITS", 54)
    monkeypatch.setattr(export, "STARS_MAX_VISITS", 54)
    applied = operations.apply_operation(project, stars_request(project, config))
    assert applied["stars"]["settings"] == config
    config["relief"]["lift_ev"] = 0.45
    monkeypatch.setattr(stars, "STARS_MAX_VISITS", 108)
    monkeypatch.setattr(export, "STARS_MAX_VISITS", 108)
    applied = operations.apply_operation(project, stars_request(project, config))
    result = review.review_project(project, revision=applied["revision"], crops=[[0, 0, *SIZE]])
    assert json.loads(Path(result["manifest_file"]).read_bytes())["assets"]["before_manifest"]
    monkeypatch.setattr(stars, "STARS_MAX_VISITS", 162)
    monkeypatch.setattr(export, "STARS_MAX_VISITS", 162)
    args = {
        "revision": applied["revision"],
        "crops": [[0, 0, *SIZE]],
        "comparison": True,
        "retain_native": True,
    }
    saved = review.review_project(project, **args)
    # A verified cached sheet with native evidence performs no new Stars renders.
    monkeypatch.setattr(stars, "STARS_MAX_VISITS", 0)
    monkeypatch.setattr(export, "STARS_MAX_VISITS", 0)
    repeated = review.review_project(project, **args)
    assert repeated["reused"]
    assert repeated["comparison_manifest_file"] == saved["comparison_manifest_file"]
