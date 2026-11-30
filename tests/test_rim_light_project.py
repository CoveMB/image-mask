"""Immutable Rim operands and normal operation, recovery, and ingress contracts."""

import json
import shutil
import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest
from test_effects import fixture_project
from test_matte_operations import StubSession, approve, run_matte
from test_operations import edits, request
from test_repair_operations import repair_guides, repair_request, run_repair
from test_stars_lifecycle import pending_recipe

from blackmask import operations
from blackmask.assets import revision_hashes
from blackmask.project import ProjectError, _json_bytes, digest, read_project, read_revision

SIZE = (6, 4)
SETTINGS = {"enabled": True, "amount": 0.75, "width_px": 2.0, "light_direction_degrees": 180.0}
AREA = {
    "regions": [
        {
            "id": "lit-edge",
            "role": "support",
            "shape": "stroke",
            "points": [[4, 0], [4, 3]],
            "radius_px": 3,
            "feather_px": 1,
        }
    ]
}


def rim_request(project, *, settings=SETTINGS, area=AREA, disable=False, candidate=True):
    return request(
        project,
        kind="effects",
        scope_xyxy=[0, 0, *SIZE],
        candidate_comparison=candidate,
        rim_light={"action": "disable"}
        if disable
        else {"action": "apply", "settings": settings, "area": area},
    )


def applied_rim(tmp_path):
    project, source, base = fixture_project(tmp_path)
    result = operations.apply_operation(project, rim_request(project))
    return project, source, base, result


def test_schema_5_precedence_and_closed_namespace(tmp_path):
    from itertools import combinations

    from blackmask.project import revision_schema_for_effects

    for count in range(4):
        for names in combinations(("cloud", "stars", "rim_light"), count):
            records = {name: {"settings": {"enabled": False}} for name in names}
            expected = 5 if "rim_light" in names else 4 if "stars" in names else 3 if names else 2
            assert revision_schema_for_effects(records) == expected

    project, _, base, result = applied_rim(tmp_path)
    manifest = read_revision(project, result["revision"], base["developed_id"])
    assert manifest["schema_version"] == 5
    assert read_revision(project, base["revision"], base["developed_id"])["schema_version"] == 2
    directory = project / "revisions" / result["revision"]
    (directory / "effects/rim-light/extra.json").write_text("{}")
    with pytest.raises(ProjectError, match="Rim"):
        read_revision(project, result["revision"], base["developed_id"])


def test_rim_apply_repeat_disable_restore_recovery(tmp_path):
    project, _, base = fixture_project(tmp_path)
    assert operations.apply_operation(project, rim_request(project, disable=True))["reused"]
    initial = read_revision(project, base["revision"], base["developed_id"])
    result = operations.apply_operation(project, rim_request(project, candidate=False))
    saved = read_revision(project, result["revision"], base["developed_id"])
    for role in ("foreground_rgb16.tif", "base_alpha16.png", "supports/protection.png"):
        assert saved["assets"][role] == initial["assets"][role]
    state = read_project(project)
    assert state["accepted_revision"] == base["revision"]
    repeat = operations.apply_operation(project, rim_request(project))
    assert repeat["reused"] and repeat["revision"] == result["revision"]
    with pytest.raises(ProjectError, match="candidate"):
        operations.apply_operation(project, rim_request(project, candidate=False))

    pending_cleanup = {"enabled": True, "strength": 0.15}
    pending_recipe(project, color_cleanup=pending_cleanup)
    off = operations.apply_operation(project, rim_request(project, disable=True))
    assert off["rim_light"]["settings"] == dict(SETTINGS, enabled=False)
    assert off["rim_light"]["stale"] is False
    for key in ("weight_sha256", "area_sha256", "alpha_sha256", "protection_sha256"):
        assert off["rim_light"][key] == saved["rim_light"][key]
    assert read_revision(project, off["revision"], base["developed_id"])["schema_version"] == 5
    assert tomllib.loads((project / "recipe.toml").read_text())["color_cleanup"] == pending_cleanup
    assert operations.apply_operation(project, rim_request(project, disable=True))["reused"]
    restored = operations.restore_revision(project, result["revision"], replace_drafts=True)
    assert restored["accepted_revision"] == base["revision"]
    assert saved["rim_light"]["settings"] == SETTINGS
    restored = operations.restore_revision(project, off["revision"], replace_drafts=True)
    assert restored["accepted_revision"] == base["revision"]
    assert tomllib.loads((project / "recipe.toml").read_text())["rim_light"] == dict(
        SETTINGS, enabled=False
    )


def test_failed_and_empty_rim_apply_preserve_state_and_pending_draft(tmp_path):
    project, _, base, applied = applied_rim(tmp_path)
    pending = pending_recipe(project, color_cleanup={"enabled": True, "strength": 0.22})
    state = read_project(project)
    output_root = project / "revisions"
    published = {path.name for path in output_root.glob("rev-*")}
    stages = set(output_root.glob(".effects-*"))
    dark_side = rim_request(project, settings=dict(SETTINGS, light_direction_degrees=0.0))
    with pytest.raises(ProjectError, match="No eligible rim"):
        operations.apply_operation(project, dark_side)
    assert set(output_root.glob(".effects-*")) == stages
    changed = rim_request(project, settings=dict(SETTINGS, amount=0.4))
    with (
        patch("blackmask.export.publish_artifacts", side_effect=OSError("synthetic interruption")),
        pytest.raises(OSError, match="synthetic interruption"),
    ):
        operations.apply_operation(project, changed)
    assert read_project(project) == state
    assert (project / "recipe.toml").read_bytes() == pending
    assert {path.name for path in output_root.glob("rev-*")} == published
    rerun = operations.apply_operation(project, changed)
    assert rerun["rim_light"]["settings"]["amount"] == 0.4
    assert read_project(project)["accepted_revision"] == base["revision"]
    assert (
        read_revision(project, applied["revision"], base["developed_id"])["rim_light"]
        == applied["rim_light"]
    )


def test_prepare_draft_differs_from_saved_rim(tmp_path):
    project, _, base, applied = applied_rim(tmp_path)
    pending = pending_recipe(project, rim_light=dict(SETTINGS, light_direction_degrees=20.0))
    prepared = operations.apply_operation(project, request(project))
    manifest = read_revision(project, prepared["revision"], base["developed_id"])
    directory = project / "revisions" / prepared["revision"]
    assert (directory / "recipe.toml").read_bytes() == pending
    assert manifest["rim_light"] == applied["rim_light"]
    saved = read_revision(project, applied["revision"], base["developed_id"])
    roles = {name for name in revision_hashes(saved) if name.startswith("effects/rim-light/")}
    assert len(roles) == 5
    assert all(revision_hashes(saved)[name] == revision_hashes(manifest)[name] for name in roles)


@pytest.mark.parametrize(
    "raw",
    [b'{"rim_light":{},"rim_light":{}}', b'{"value":1e10000}', b'{"value":NaN}', b"[]"],
)
def test_strict_rim_request(raw):
    from blackmask.rim_light_store import parse_rim_request

    with pytest.raises(ProjectError, match="Rim"):
        parse_rim_request(raw)


def test_bound_rim_request_bytes(tmp_path):
    from blackmask.rim_light_store import parse_rim_request, read_rim_request_bytes

    path = tmp_path / "request.json"
    payload = _json_bytes({"rim_light": {"action": "disable"}})
    path.write_bytes(payload.ljust(65_536, b" "))
    assert parse_rim_request(read_rim_request_bytes(path)) == json.loads(payload)
    path.write_bytes(payload.ljust(100_000, b" "))
    raw = read_rim_request_bytes(path)
    assert len(raw) == 65_537
    with pytest.raises(ProjectError, match="65536"):
        parse_rim_request(raw)


def test_reused_rim_never_reads_retained_request_without_limit(tmp_path, monkeypatch):
    project, _, _, applied = applied_rim(tmp_path)
    request_path = project / "revisions" / applied["revision"] / "request.json"
    original = Path.read_bytes

    def read_bytes(path):
        if path == request_path:
            raise AssertionError("Rim request reopened through an unbounded reader")
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    repeat = operations.apply_operation(project, rim_request(project))
    assert repeat["reused"] and repeat["revision"] == applied["revision"]


def _assert_only_rim_stale(project, base, applied, changed, dependency):
    from blackmask.effects import stale_effect_names
    from blackmask.export import export_project

    source_id = base["developed_id"]
    saved = read_revision(project, applied["revision"], source_id)
    current = read_revision(project, changed["revision"], source_id)
    for key, role in (("alpha", "base_alpha16.png"), ("protection", "supports/protection.png")):
        assert (current["assets"][role] != saved["assets"][role]) == (key == dependency)
    assert stale_effect_names(current) == ("Rim Light",)
    assert current["rim_light"]["stale"] is True
    with pytest.raises(ProjectError, match="Rim Light"):
        operations.accept_revision(project, changed["revision"])
    with pytest.raises(ProjectError, match="Rim Light"):
        export_project(project, revision=changed["revision"], draft=True)
    off = operations.apply_operation(project, rim_request(project, disable=True))
    assert stale_effect_names(off) == ()
    assert off["rim_light"]["stale"] is False
    for role in ("alpha_sha256", "protection_sha256", "weight_sha256"):
        assert off["rim_light"][role] == applied["rim_light"][role]
    delivery = export_project(project, revision=off["revision"], draft=True, variants=("editable",))
    directory = Path(delivery["directory"])
    if dependency == "alpha":
        assert (directory / "rim_alpha16.png").read_bytes() != (
            directory / "alpha16.png"
        ).read_bytes()
    else:
        assert (directory / "rim_alpha16.png").read_bytes() == (
            directory / "alpha16.png"
        ).read_bytes()


def test_rim_only_alpha_change_blocks_accept_and_export(tmp_path):
    import numpy as np

    project, _, base, applied = applied_rim(tmp_path)
    prepared = repair_guides(project, [2, 1, 4, 3])
    with patch.object(
        StubSession,
        "predict",
        side_effect=lambda rgb, guide, device: (np.full(guide.shape, 0.75), {}),
    ):
        changed = run_repair(project, repair_request(project, prepared, [0, 0, 6, 4], [2, 1, 4, 3]))
    _assert_only_rim_stale(project, base, applied, changed, "alpha")


def test_rim_only_lock_change_blocks_accept_and_export(tmp_path):
    project, _, base, applied = applied_rim(tmp_path)
    pending_recipe(project, rim_light=dict(SETTINGS, amount=0.25))
    first = operations.apply_operation(project, request(project))
    lock = {
        "id": "new-opaque-lock",
        "role": "lock",
        "shape": "rectangle",
        "xyxy": [5, 0, 6, 1],
        "revision": applied["revision"],
    }
    second = operations.apply_operation(
        project, request(project, guide_edits_file=edits(project, [lock]))
    )
    for revision in (first, second):
        saved = read_revision(project, revision["revision"], base["developed_id"])
        assert saved["rim_light"] == applied["rim_light"]
    approve(project, second)
    changed = run_matte(project)
    assert tomllib.loads((project / "recipe.toml").read_text())["rim_light"]["amount"] == 0.25
    assert changed["rim_light"]["settings"]["amount"] == SETTINGS["amount"]
    _assert_only_rim_stale(project, base, applied, changed, "protection")


@pytest.mark.parametrize("alteration", ["replace", "add", "remove"])
def test_two_hop_prepared_rim_substitution_rejected(tmp_path, alteration):
    from blackmask.effects import saved_effect_lock_layers
    from blackmask.project import _validation_scope
    from blackmask.repair import prepared_parent_layers

    project, _, base, applied = applied_rim(tmp_path)
    source_id = base["developed_id"]
    other_area = {"regions": [{**AREA["regions"][0], "points": [[4, 1]], "radius_px": 2}]}
    other = operations.apply_operation(
        project, rim_request(project, settings=dict(SETTINGS, width_px=3.0), area=other_area)
    )
    inherit = base if alteration == "add" else applied
    operations.restore_revision(project, inherit["revision"], replace_drafts=True)
    first = operations.apply_operation(project, request(project))
    second = operations.apply_operation(project, request(project))
    approve(project, second)
    first_dir, second_dir = (project / "revisions" / r["revision"] for r in (first, second))
    other_dir = project / "revisions" / other["revision"]
    frozen = read_revision(project, other["revision"], source_id)
    with _validation_scope():
        read_revision(project, second["revision"], source_id)
        for directory in (first_dir, second_dir):
            path = directory / "manifest.json"
            manifest = json.loads(path.read_bytes())
            namespace = directory / "effects/rim-light"
            if namespace.exists():
                shutil.rmtree(namespace)
            for group in ("files", "assets"):
                drop = [name for name in manifest[group] if name.startswith("effects/rim-light/")]
                for name in drop:
                    del manifest[group][name]
                if alteration != "remove":
                    manifest[group].update(
                        {
                            name: value
                            for name, value in frozen[group].items()
                            if name.startswith("effects/rim-light/")
                        }
                    )
            if alteration == "remove":
                manifest.pop("rim_light")
                manifest["schema_version"] = 2
            else:
                shutil.copytree(other_dir / "effects/rim-light", namespace)
                manifest["rim_light"] = frozen["rim_light"]
                manifest["schema_version"] = 5
            if directory == second_dir:
                manifest["parent_manifest_sha256"] = digest(
                    (first_dir / "manifest.json").read_bytes()
                )
            path.write_bytes(_json_bytes(manifest))
        for consumer in (read_revision, prepared_parent_layers, saved_effect_lock_layers):
            with pytest.raises(ProjectError, match="immediate parent's Rim Light"):
                consumer(project, second["revision"], source_id)
        with pytest.raises(ProjectError, match="immediate parent's Rim Light"):
            run_matte(project)


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        ("unbound-file", "Rim Light members"),
        ("symlink", "Rim Light member"),
        ("missing-asset", "Rim Light roles"),
        ("weight-hash", "Rim Light settings or operand binding"),
        ("weight-pixels", "Rim Light weight differs"),
        ("categorical", "Rim Light protection must be categorical"),
        ("dimensions", "Rim Light identity, dimensions"),
        ("stale", "Rim Light stale state"),
        ("orphan-recipe", "Unbound effective Rim Light recipe"),
    ],
)
def test_warm_rim_revision_rejects_operand_and_record_tampering(tmp_path, damage, message):
    import numpy as np
    from PIL import Image

    from blackmask.assets import store_asset
    from blackmask.project import _validation_scope
    from blackmask.rim_light_store import RIM_PROTECTION_ROLE, RIM_WEIGHT_ROLE

    project, _, base, applied = applied_rim(tmp_path)
    revision = applied["revision"]
    directory = project / "revisions" / revision
    path = directory / "manifest.json"
    namespace = directory / "effects/rim-light"
    with _validation_scope():
        manifest = read_revision(project, revision, base["developed_id"])
        record = manifest["rim_light"]
        if damage == "unbound-file":
            (namespace / "unexpected.json").write_text("{}")
        elif damage == "symlink":
            area = namespace / "area.json"
            target = tmp_path / "elsewhere.json"
            area.rename(target)
            area.symlink_to(target)
        elif damage == "missing-asset":
            del manifest["assets"][RIM_WEIGHT_ROLE]
        elif damage == "weight-hash":
            record["weight_sha256"] = "0" * 64
        elif damage in {"weight-pixels", "categorical"}:
            target = tmp_path / "substitute.png"
            if damage == "weight-pixels":
                Image.fromarray(np.zeros((4, 6), np.uint16)).save(target)
                role, key = RIM_WEIGHT_ROLE, "weight_sha256"
            else:
                Image.fromarray(np.full((4, 6), 1, np.uint8)).save(target)
                role, key = RIM_PROTECTION_ROLE, "protection_sha256"
            # A stale flag is correct for a replaced lock dependency. Validation
            # must still verify the contents instead of bypassing a stale effect.
            if damage == "categorical":
                record["stale"] = True
            manifest["assets"][role] = store_asset(project, target)
            record[key] = manifest["assets"][role]["sha256"]
        elif damage == "dimensions":
            record["width"] += 1
        elif damage == "stale":
            record["stale"] = True
        elif damage == "orphan-recipe":
            manifest.pop("rim_light")
            manifest["schema_version"] = 2
            shutil.rmtree(namespace)
            for group in ("files", "assets"):
                for name in list(manifest[group]):
                    if name.startswith("effects/rim-light/"):
                        del manifest[group][name]
        if damage not in {"unbound-file", "symlink"}:
            path.write_bytes(_json_bytes(manifest))
        with pytest.raises(ProjectError, match=message):
            read_revision(project, revision, base["developed_id"])


def test_staged_rim_review_and_reopened_native_crop_agree(tmp_path):
    import numpy as np

    from blackmask.export import saved_layers
    from blackmask.review import write_revision_overview

    project, _, base = fixture_project(tmp_path)
    with patch("blackmask.review.write_revision_overview", wraps=write_revision_overview) as writer:
        applied = operations.apply_operation(project, rim_request(project))
    after, before = writer.call_args_list
    new_rgb, new_alpha, _ = saved_layers(project, applied["revision"], base["developed_id"])
    old_rgb, old_alpha, _ = saved_layers(project, base["revision"], base["developed_id"])
    assert np.any(new_rgb[:, 5] != old_rgb[:, 5])
    for call, rgb, alpha in ((after, new_rgb, new_alpha), (before, old_rgb, old_alpha)):
        np.testing.assert_array_equal(call.args[2], rgb)
        np.testing.assert_array_equal(call.args[3], alpha)


def test_rim_apply_rechecks_consumed_draft_before_creating_stage(tmp_path, monkeypatch):
    from blackmask import effects

    project, _, _ = fixture_project(tmp_path)
    existing = set((project / "revisions").iterdir())
    state = (project / "state.json").read_bytes()
    original = effects._reused_effects_result

    def change_draft_after_consumption(*args, **kwargs):
        result = original(*args, **kwargs)
        recipe = project / "recipe.toml"
        recipe.write_bytes(recipe.read_bytes() + b"\n# intervening draft\n")
        return result

    monkeypatch.setattr(effects, "_reused_effects_result", change_draft_after_consumption)
    with pytest.raises(ProjectError, match="Stale effects input: recipe.toml"):
        operations.apply_operation(project, rim_request(project))
    assert set((project / "revisions").iterdir()) == existing
    assert (project / "state.json").read_bytes() == state
    assert (project / "recipe.toml").read_bytes().endswith(b"# intervening draft\n")


def test_rim_rebuild_admits_only_rendered_stars_rows(tmp_path, monkeypatch):
    import numpy as np
    from test_stars_lifecycle import stars_request
    from test_stars_project import settings

    from blackmask import export
    from blackmask.effects import stale_effect_names

    project, _, _ = fixture_project(tmp_path)
    stars = operations.apply_operation(
        project, stars_request(project, dict(settings(lift=True, shade=True), star_count=24))
    )
    operations.apply_operation(project, rim_request(project))
    prepared = repair_guides(project, [2, 1, 4, 3])
    with patch.object(
        StubSession,
        "predict",
        side_effect=lambda rgb, guide, device: (np.full(guide.shape, 0.75), {}),
    ):
        stale = run_repair(project, repair_request(project, prepared, [0, 0, *SIZE], [2, 1, 4, 3]))
    assert stale_effect_names(stale) == ("Rim Light",)
    visits = export.preflight_native_views(
        stars["stars"]["settings"],
        SIZE,
        [[0, 0, *SIZE]],
        algorithm=stars["stars"]["algorithm"],
    )
    assert visits > 0
    monkeypatch.setattr(export, "STARS_MAX_VISITS", visits)
    rebuilt = operations.apply_operation(project, rim_request(project))
    assert stale_effect_names(rebuilt) == ()
    assert rebuilt["stars"]["settings"] == stars["stars"]["settings"]
