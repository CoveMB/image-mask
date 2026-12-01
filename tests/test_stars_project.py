"""Direct immutable stage fixtures. Operation publication is exercised separately."""

import copy
import json
import shutil
import tomllib

import numpy as np
import pytest
import tomli_w
from PIL import Image
from test_effects import fixture_project

from blackmask.assets import collect_stage_assets
from blackmask.project import ProjectError, _json_bytes, _validation_scope, digest, read_revision
from blackmask.recipe import Recipe

SIZE = (6, 4)
LOCK = "supports/protection.png"
ALPHA = "base_alpha16.png"
SETTINGS = "stars/settings.json"


def settings(*, enabled=True, lift=False, shade=False, seed=91):
    oval = {
        "type": "oval",
        "center_xy": [2.0, 1.0],
        "radii_xy": [1.0, 1.5],
        "rotation_degrees": 22.0,
        "softness": 0.25,
    }
    return {
        "enabled": enabled,
        "star_count": 192,
        "amount": 0.35,
        "seed": seed,
        "depth": {"amount": 0.0, "placement": "both"},
        "relief": {
            "enabled": lift or shade,
            "lift_ev": 0.2,
            "shade_ev": 0.2,
            "lift_oval": oval if lift else None,
            "shade_oval": oval if shade else None,
        },
    }


def test_stars_edit_validates_entire_inactive_list_and_recipe_roundtrip():
    from blackmask.stars_store import (
        stars_settings_from_recipe,
        stars_settings_to_recipe,
        validate_stars_request,
    )

    points = [
        {"id": f"test-{index}", "center_xy": [0.5, 1.0], "role": "background"}
        for index in range(64)
    ]
    draft = {
        "action": "edit",
        "schema_version": 1,
        "pattern": "keep",
        "view": "native",
        "settings": settings(enabled=False),
        "authored": points,
    }
    assert validate_stars_request(draft, SIZE)["authored"] == points
    with pytest.raises(ProjectError, match="Edit.*schema.version 1"):
        validate_stars_request(dict(draft, schema_version=2), SIZE)
    for bad in (
        points + [dict(points[0], id="unique")],
        [points[0], points[0]],
        [dict(points[0], center_xy=[True, 1])],
        [dict(points[0], center_xy=[float("inf"), 1])],
        [dict(points[0], profile_version=1)],
    ):
        with pytest.raises(ProjectError, match="Stars"):
            validate_stars_request(dict(draft, authored=bad), SIZE)
    effective = dict(
        draft["settings"], authored=[dict(point, profile_version=1) for point in points]
    )
    toml = tomli_w.dumps({"stars": stars_settings_to_recipe(effective)})
    assert stars_settings_from_recipe(tomllib.loads(toml)["stars"], SIZE) == effective


def test_saved_padding_validates_size_before_using_its_offset():
    from blackmask.stars import validate_stars_settings

    point = {
        "id": "padding",
        "center_xy": [-0.5, 1.25],
        "role": "background",
        "profile_version": 1,
        "placement": {
            "sha256": "a" * 64,
            "output_dimensions_wh": [9, 7],
            "translation_xy": [2, 1],
        },
    }
    config = dict(settings(), authored=[point])
    assert validate_stars_settings(config, SIZE) == config
    point["placement"].update(output_dimensions_wh=[10**401, 7], translation_xy=[10**400, 1])
    with pytest.raises(ProjectError, match="padding size"):
        validate_stars_settings(config, SIZE)


def save_manifest(directory, manifest):
    (directory / "manifest.json").write_bytes(_json_bytes(manifest))


def edit_file(directory, manifest, name, raw):
    (directory / name).write_bytes(raw)
    manifest["files"][name] = digest(raw)


def write_recipe(directory, manifest, value):
    from blackmask.stars_store import stars_settings_to_recipe

    recipe = tomllib.loads((directory / "recipe.toml").read_text())
    recipe.pop("stars", None)
    if value is not None:
        recipe["stars"] = stars_settings_to_recipe(value)
    raw = b"# pending recipe comments survive preparation\n" + tomli_w.dumps(recipe).encode()
    edit_file(directory, manifest, "recipe.toml", raw)
    return raw


def child(project, donor, kind, *, action=None, pending=None, lock_x=None):
    """Seal an owned stage using an actual matte's independent immutable operands."""
    from blackmask.project import _validate_revision_directory, revision_schema_for_effects
    from blackmask.stars_store import stage_stars

    revisions = project / "revisions"
    parent = donor["revision"]
    number = int(parent[4:]) + 1
    revision = f"rev-{number:03}"
    stage = revisions / (".effects-test" if kind == "effects" else ".prepare-test")
    shutil.copytree(revisions / parent, stage, ignore=shutil.ignore_patterns("stars"))
    manifest = copy.deepcopy(donor)
    manifest.pop("effects_reuse", None)
    manifest.update(
        revision=revision,
        parent=parent,
        parent_manifest_sha256=digest((revisions / parent / "manifest.json").read_bytes()),
        kind=kind,
        final_acceptable=kind != "prepare",
        inputs_digest=donor["draft_digest"],
    )
    manifest["files"].pop(SETTINGS, None)
    if lock_x is not None:
        pixels = np.zeros(SIZE[::-1], dtype=np.uint8)
        pixels[1, lock_x] = 255
        guides = json.loads((stage / "guides.json").read_bytes())
        guides["regions"] = [r for r in guides["regions"] if r["role"] != "lock"]
        guides["regions"].append(
            {
                "id": "partial",
                "role": "lock",
                "shape": "point",
                "xy": [lock_x, 1],
                "revision": parent,
            }
        )
        edit_file(stage, manifest, "guides.json", _json_bytes(guides))
        (stage / "supports").mkdir(exist_ok=True)
        Image.fromarray(pixels).save(stage / LOCK)
    record = stage_stars(
        project,
        parent,
        stage,
        manifest["assets"],
        donor,
        action,
        target_kind=kind,
        current_alpha_role=None if kind == "prepare" else ALPHA,
        current_lock_role=LOCK,
    )
    if record is not None:
        manifest["stars"] = record
        manifest["files"][SETTINGS] = digest((stage / SETTINGS).read_bytes())
    request = {
        "schema_version": 2,
        "kind": kind,
        "developed_id": donor["developed_id"],
        "base_revision": parent,
        "inputs_digest": manifest["inputs_digest"],
        "scope_xyxy": [0, 0, *SIZE],
    }
    if kind == "effects":
        request.update(candidate_comparison=True)
        request.update({"stars": action} if action else {"background": {"enabled": False}})
        if action and action["action"] == "apply":
            manifest["effects_reuse"] = {"inputs": {"stars_algorithm": record["algorithm"]}}
    edit_file(stage, manifest, "request.json", _json_bytes(request))
    write_recipe(stage, manifest, pending if kind == "prepare" else (record and record["settings"]))
    collect_stage_assets(project, stage, manifest["assets"])
    manifest["schema_version"] = revision_schema_for_effects(manifest)
    save_manifest(stage, manifest)
    assert (
        _validate_revision_directory(
            project, revision, manifest["developed_id"], str(stage.relative_to(project))
        )
        == manifest
    )
    path = revisions / revision
    stage.rename(path)
    return path, manifest


def read(project, manifest):
    return read_revision(project, manifest["revision"], manifest["developed_id"])


def apply_fixture(tmp_path, config):
    project, _, base = fixture_project(tmp_path)
    donor = read(project, base)
    directory, current = child(
        project, donor, "effects", action={"action": "apply", "settings": config}
    )
    return project, directory, current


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
def test_stars_toml_adapter_and_staged_validation(tmp_path, enabled, lift, shade):
    config = settings(enabled=enabled, lift=lift, shade=shade)
    project, directory, manifest = apply_fixture(tmp_path, config)
    actual = read(project, manifest)
    assert actual["schema_version"] == 4
    assert actual["stars"]["settings"] == config
    assert json.loads((directory / SETTINGS).read_bytes()) == config
    raw = tomllib.loads((directory / "recipe.toml").read_text())
    assert ("lift_oval" in raw["stars"]["relief"]) == lift
    assert ("shade_oval" in raw["stars"]["relief"]) == shade
    typed = Recipe.from_dict(raw, actual["developed_id"], dimensions_wh=SIZE)
    assert typed.stars == config
    assert tomllib.loads(tomli_w.dumps(typed.to_dict())) == raw


def test_off_record_binds_alpha_and_protection(tmp_path):
    from blackmask.stars_store import saved_stars

    project, directory, manifest = apply_fixture(tmp_path, settings(enabled=False))
    actual = read(project, manifest)
    assert actual["stars"]["alpha_sha256"] == actual["assets"][ALPHA]["sha256"]
    assert actual["stars"]["protection_sha256"] == actual["assets"][LOCK]["sha256"]
    assert saved_stars(project, directory, actual) is None


def test_schema_four_and_legacy_two_three():
    from blackmask.project import revision_schema_for_effects

    assert [
        revision_schema_for_effects(value)
        for value in ({}, {"cloud": {}}, {"stars": {}}, {"stars": {}, "cloud": {}})
    ] == [2, 3, 4, 4]
    assert "stars" not in Recipe("source").to_dict()


@pytest.mark.parametrize("replacement", [None, settings(seed=2)])
def test_completed_effective_recipe_agrees(tmp_path, replacement):
    project, directory, manifest = apply_fixture(tmp_path, settings())
    write_recipe(directory, manifest, replacement)
    save_manifest(directory, manifest)
    with pytest.raises(ProjectError, match="Stars"):
        read(project, manifest)


def test_initial_pending_recipe_requires_no_saved_record_and_completed_orphan_fails(tmp_path):
    project, _, base = fixture_project(tmp_path)
    for item in (base["revision"], "rev-001"):
        directory = project / "revisions" / item
        manifest = read_revision(project, item, base["developed_id"])
        write_recipe(directory, manifest, settings())
        save_manifest(directory, manifest)
        if item == "rev-001":
            assert "stars" not in read(project, manifest)
        else:
            with pytest.raises(ProjectError, match="Stars"):
                read(project, manifest)


@pytest.mark.parametrize(
    "raw",
    [
        b'{"stars":{"action":"disable","action":"disable"}}',
        b'{"v":1e999,"stars":{}}',
        b'{"v":-1e999}',
        b'{"v":NaN}',
        b'{"v":Infinity}',
        b"[]",
        b"{}" + b" " * 65535,
    ],
)
def test_strict_raw_stars_request(raw):
    from blackmask.stars_store import parse_stars_json

    with pytest.raises(ProjectError):
        parse_stars_json(raw)


def test_bounded_reopen_and_strict_json_ovals(tmp_path):
    from blackmask.stars_store import (
        parse_stars_json,
        read_stars_request_bytes,
        validate_stars_request,
    )

    path = tmp_path / "request"
    path.write_bytes(b"{}" + b" " * 90_000)
    assert len(read_stars_request_bytes(path)) == 65537
    assert parse_stars_json(path.read_bytes()[:65536]) == {}
    assert parse_stars_json(path.read_bytes(), bounded=False) == {}
    config = settings(enabled=False)
    del config["relief"]["lift_oval"]
    with pytest.raises(ProjectError):
        validate_stars_request({"action": "apply", "settings": config}, SIZE)


@pytest.mark.parametrize(
    "change",
    [
        "symlink",
        "extra",
        "settings_sha256",
        "alpha_sha256",
        "protection_sha256",
        "width",
        "developed_id",
        "algorithm",
    ],
)
def test_namespace_and_bindings_before_cached_return(tmp_path, change):
    project, directory, manifest = apply_fixture(tmp_path, settings())
    with _validation_scope():
        read(project, manifest)
        if change == "symlink":
            (directory / SETTINGS).rename(directory / "real.json")
            (directory / SETTINGS).symlink_to(directory / "real.json")
        elif change == "extra":
            (directory / "stars/extra").touch()
        else:
            manifest["stars"][change] = 2 if change == "width" else "0" * 64
            save_manifest(directory, manifest)
        with pytest.raises(ProjectError):
            read(project, manifest)


def substitute(directory, manifest, config):
    raw = _json_bytes(config)
    manifest["stars"].update(settings=config, settings_sha256=digest(raw))
    edit_file(directory, manifest, SETTINGS, raw)
    write_recipe(directory, manifest, config)
    save_manifest(directory, manifest)


def test_rehashed_substitution_rejected_against_raw_request(tmp_path):
    project, directory, manifest = apply_fixture(tmp_path, settings(enabled=False))
    substitute(directory, manifest, settings(enabled=False, seed=44))
    with pytest.raises(ProjectError, match="Stars"):
        read(project, manifest)


@pytest.mark.parametrize(
    "field,value",
    [
        ("base_revision", "rev-014"),
        ("scope_xyxy", [0, 0, 4, 4]),
        ("candidate_comparison", 1),
        ("kind", "prepare"),
        ("extra", "unbound"),
        ("inputs_digest", "0" * 64),
        ("developed_id", "0" * 64),
        ("schema_version", 2.0),
    ],
)
def test_strict_retained_effects_request_witness(tmp_path, field, value):
    project, directory, manifest = apply_fixture(tmp_path, settings())
    req = json.loads((directory / "request.json").read_bytes())
    req[field] = value
    edit_file(directory, manifest, "request.json", _json_bytes(req))
    save_manifest(directory, manifest)
    with pytest.raises(ProjectError):
        read(project, manifest)


def test_prepare_keeps_saved_A_and_pending_B(tmp_path):
    from blackmask.stars_store import saved_stars

    project, _, applied = apply_fixture(tmp_path, settings(lift=True))
    pending = settings(shade=True, seed=22)
    first_path, first = child(project, applied, "prepare", pending=pending, lock_x=1)
    path, second = child(project, first, "prepare", pending=pending, lock_x=2)
    for manifest in (first, second):
        verified = read(project, manifest)
        assert verified["stars"]["settings"] == applied["stars"]["settings"]
        assert verified["stars"]["alpha_sha256"] is None
        assert verified["stars"]["protection_sha256"] == verified["assets"][LOCK]["sha256"]
        assert ALPHA in verified["assets"]
    assert first["stars"]["protection_sha256"] != second["stars"]["protection_sha256"]
    assert (first_path / "recipe.toml").read_bytes() == (path / "recipe.toml").read_bytes()
    assert tomllib.loads((path / "recipe.toml").read_text())["stars"]["seed"] == 22
    assert saved_stars(project, path, second) is None
    _, matte = child(project, second, "matte")
    assert read(project, matte)["stars"]["alpha_sha256"] == matte["assets"][ALPHA]["sha256"]


@pytest.mark.parametrize("substitution", ["insert", "remove", "replace", "cycle", "parent_hash"])
def test_prepare_ancestry_retains_saved_settings(tmp_path, substitution):
    project, _, applied = apply_fixture(tmp_path, settings())
    base = (
        read_revision(project, applied["parent"], applied["developed_id"])
        if substitution == "insert"
        else applied
    )
    if substitution == "insert":
        # Reuse the already-present Stars record as an independently valid insertion.
        shutil.rmtree(project / "revisions" / applied["revision"])
    first_path, first = child(project, base, "prepare", pending=settings(seed=2))
    path, second = child(project, first, "prepare", pending=settings(seed=3))
    with _validation_scope():
        read(project, second)
        if substitution == "insert":
            for directory, item in ((first_path, first), (path, second)):
                (directory / "stars").mkdir()
                item["stars"] = dict(applied["stars"], alpha_sha256=None)
                edit_file(directory, item, SETTINGS, _json_bytes(item["stars"]["settings"]))
                item["schema_version"] = 4
        elif substitution == "remove":
            for directory, item in ((first_path, first), (path, second)):
                del item["stars"]
                item["files"].pop(SETTINGS)
                shutil.rmtree(directory / "stars")
                item["schema_version"] = 2
        elif substitution == "replace":
            for directory, item in ((first_path, first), (path, second)):
                substitute(directory, item, settings(seed=452))
        elif substitution == "cycle":
            first["parent"] = second["revision"]
        else:
            first["parent_manifest_sha256"] = "0" * 64
        save_manifest(first_path, first)
        second["parent_manifest_sha256"] = digest((first_path / "manifest.json").read_bytes())
        save_manifest(path, second)
        with pytest.raises(ProjectError, match="Stars"):
            read(project, second)


def test_prepare_preserves_canonical_settings_hash_including_signed_zero(tmp_path):
    project, _, applied = apply_fixture(tmp_path, settings())
    directory, prepared = child(project, applied, "prepare", pending=settings(seed=43))
    config = copy.deepcopy(applied["stars"]["settings"])
    config["depth"]["amount"] = -0.0
    assert config == applied["stars"]["settings"]
    assert _json_bytes(config) != _json_bytes(applied["stars"]["settings"])
    substitute(directory, prepared, config)
    with pytest.raises(ProjectError, match="Stars"):
        read(project, prepared)


@pytest.mark.parametrize("field", ["recipe", "guide_dimensions"])
def test_cached_read_validates_intermediate_prepare_witness(tmp_path, field):
    project, _, applied = apply_fixture(tmp_path, settings())
    first_path, first = child(project, applied, "prepare", pending=settings(seed=5))
    path, second = child(project, first, "prepare", pending=settings(seed=6))
    with _validation_scope():
        read(project, second)
        if field == "recipe":
            # The raw pending bytes belong to the parent even when the typed value is unchanged.
            with (first_path / "recipe.toml").open("ab") as stream:
                stream.write(b"\n# changed after validation\n")
        else:
            guides = json.loads((first_path / "guides.json").read_bytes())
            guides["width"] += 1
            edit_file(first_path, first, "guides.json", _json_bytes(guides))
            save_manifest(first_path, first)
            second["parent_manifest_sha256"] = digest((first_path / "manifest.json").read_bytes())
            save_manifest(path, second)
        with pytest.raises(ProjectError, match="Stars"):
            read(project, second)


def test_explicit_target_kind_with_inherited_alpha_asset(tmp_path):
    from blackmask.stars_store import stage_stars

    project, directory, current = apply_fixture(tmp_path, settings())
    for kind, alpha, lock in (
        ("prepare", ALPHA, LOCK),
        ("matte", None, LOCK),
        ("unknown", ALPHA, LOCK),
        ("repair", ALPHA, "trimap.png"),
    ):
        with pytest.raises(ProjectError, match="target"):
            stage_stars(
                project,
                current["revision"],
                directory,
                current["assets"],
                current,
                target_kind=kind,
                current_alpha_role=alpha,
                current_lock_role=lock,
            )


def test_disable_inherits_authored_settings_and_active_loader_uses_registered_planes(tmp_path):
    from blackmask.stars_store import saved_stars

    project, directory, current = apply_fixture(tmp_path, settings(lift=True, shade=True))
    operands = saved_stars(project, directory, read(project, current))
    assert operands.alpha16.dtype == np.uint16 and operands.alpha16.shape == SIZE[::-1]
    assert np.any(operands.alpha16 > 0)
    assert operands.protection.shape == SIZE[::-1]
    retained = saved_stars(
        project, directory, current, alpha16=operands.alpha16, protection=operands.protection
    )
    assert retained.alpha16 is operands.alpha16 and retained.protection is operands.protection
    path, disabled = child(project, current, "effects", action={"action": "disable"})
    assert read(project, disabled)["stars"]["settings"] == dict(
        current["stars"]["settings"], enabled=False
    )
    substitute(path, disabled, settings(enabled=False))
    with pytest.raises(ProjectError, match="Stars"):
        read(project, disabled)


def test_invalid_prepared_guide_object_fails_as_project_error(tmp_path):
    project, _, applied = apply_fixture(tmp_path, settings())
    directory, prepared = child(project, applied, "prepare")
    edit_file(directory, prepared, "guides.json", b"[]\n")
    save_manifest(directory, prepared)
    with pytest.raises(ProjectError, match="Stars"):
        read(project, prepared)


def test_retained_apply_reopen_is_bounded_and_unrelated_large_request_is_legacy(
    tmp_path, monkeypatch
):
    from pathlib import Path

    project, directory, applied = apply_fixture(tmp_path, settings())
    path = directory / "request.json"
    original = path.read_bytes()
    raw = original + b" " * 65_536
    edit_file(directory, applied, "request.json", raw)
    save_manifest(directory, applied)
    real_read = Path.read_bytes

    def reject_unbounded(self):
        assert self != path, "unbounded reopen of changed Stars request"
        return real_read(self)

    with monkeypatch.context() as scoped:
        scoped.setattr(Path, "read_bytes", reject_unbounded)
        with pytest.raises(ProjectError, match="65536"):
            read(project, applied)

    edit_file(directory, applied, "request.json", original)
    save_manifest(directory, applied)
    directory, inherited = child(project, applied, "effects")
    raw = (directory / "request.json").read_bytes() + b" " * 2_000_005
    edit_file(directory, inherited, "request.json", raw)
    save_manifest(directory, inherited)
    assert read(project, inherited)["stars"] == applied["stars"]


@pytest.mark.parametrize("wrong_pixels", [True, False])
def test_rehashed_prepare_protection_with_unchanged_lock_geometry(tmp_path, wrong_pixels):
    from blackmask.assets import revision_asset, store_asset

    project, _, applied = apply_fixture(tmp_path, settings())
    first_dir, first = child(project, applied, "prepare", pending=settings(), lock_x=3)
    directory, prepared = child(project, first, "prepare", pending=settings(seed=22))
    with Image.open(revision_asset(project, first_dir, first, LOCK)) as raster:
        original = np.array(raster)
    assert np.count_nonzero(original) == 1 and original[1, 3] == 255
    pixels = original.copy()
    if wrong_pixels:
        pixels[1, 3] = 0
        pixels[2, 2] = 255
    new_path = tmp_path / "reencoded.png"
    Image.fromarray(pixels).save(new_path, compress_level=0)
    new_ref = store_asset(project, new_path)
    assert new_ref["sha256"] != prepared["assets"][LOCK]["sha256"]
    with _validation_scope():
        read(project, prepared)
        # Valid edits to unrelated foreground guides and ID changes do not change lock geometry.
        guides = json.loads((directory / "guides.json").read_bytes())
        next(region for region in guides["regions"] if region["role"] == "lock")["id"] = "renamed"
        guides["regions"].append(
            {"id": "fg2", "role": "foreground", "shape": "point", "xy": [5, 3]}
        )
        edit_file(directory, prepared, "guides.json", _json_bytes(guides))
        prepared["assets"][LOCK] = new_ref
        prepared["stars"]["protection_sha256"] = new_ref["sha256"]
        save_manifest(directory, prepared)
        if wrong_pixels:
            with pytest.raises(ProjectError, match="Stars.*protection"):
                read(project, prepared)
        else:
            assert read(project, prepared)["stars"]["protection_sha256"] == new_ref["sha256"]


@pytest.mark.parametrize("wrong", ["stale", "distinct"])
def test_historical_changed_geometry_requires_current_mask(tmp_path, wrong):
    from blackmask.assets import store_asset

    project, _, applied = apply_fixture(tmp_path, settings())
    directory, prepared = child(project, applied, "prepare", lock_x=2)
    tip_dir, tip = child(project, prepared, "prepare", lock_x=4)
    ref = applied["assets"][LOCK]
    if wrong == "distinct":
        mask = np.zeros(SIZE[::-1], np.uint8)
        mask[2, 3] = 255
        wrong_path = tmp_path / "wrong.png"
        Image.fromarray(mask).save(wrong_path)
        ref = store_asset(project, wrong_path)
    with _validation_scope():
        read(project, tip)
        prepared["assets"][LOCK] = ref
        prepared["stars"]["protection_sha256"] = ref["sha256"]
        save_manifest(directory, prepared)
        tip["parent_manifest_sha256"] = digest((directory / "manifest.json").read_bytes())
        save_manifest(tip_dir, tip)
        with pytest.raises(ProjectError, match="protection"):
            read(project, tip)


@pytest.mark.parametrize("action", [None, {"action": "disable"}])
def test_historical_prepared_parent_cannot_supply_effects_alpha(tmp_path, action):
    project, _, applied = apply_fixture(tmp_path, settings())
    _, prepared = child(project, applied, "prepare")
    with pytest.raises(ProjectError, match="complete"):
        child(project, prepared, "effects", action=action)


@pytest.mark.parametrize("same_apply", [True, False])
def test_historical_effect_classification_requires_attested_bytes(tmp_path, same_apply):
    project, _, applied = apply_fixture(tmp_path, settings())
    action = {"action": "apply", "settings": settings()} if same_apply else None
    directory, duplicate = child(project, applied, "effects", action=action)
    _, tip = child(project, duplicate, "prepare")
    with _validation_scope():
        read(project, tip)
        path = directory / "request.json"
        path.write_bytes(b"{}" if same_apply else path.read_bytes() + b" ")
        with pytest.raises(ProjectError, match="request"):
            read(project, tip)


@pytest.mark.parametrize("malformed", [False, True])
def test_historical_large_unknown_request_is_bounded(tmp_path, malformed, monkeypatch):
    from pathlib import Path

    project, _, applied = apply_fixture(tmp_path, settings(enabled=False))
    directory, duplicate = child(project, applied, "effects")
    path = directory / "request.json"
    unrelated = json.loads(path.read_bytes())
    if malformed:
        duplicate["effects_reuse"] = None
        raw = b" " * 65536 + _json_bytes(unrelated)
    else:
        del unrelated["background"]
        raw = (
            _json_bytes(unrelated).rstrip()[:-1]
            + b"  " * 35000
            + rb', "s\u0074ars":{"action":"disable"}}'
        )
    edit_file(directory, duplicate, "request.json", raw)
    save_manifest(directory, duplicate)
    real_read = Path.read_bytes

    def forbid(self):
        assert self != path, "retained request reopened without a size bound"
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", forbid)
    with pytest.raises(ProjectError, match="65536|reuse"):
        read(project, duplicate)


@pytest.mark.parametrize("present", [True, False])
def test_historical_namespace_rejects_normalized_aliases(tmp_path, present):
    project, directory, applied = apply_fixture(tmp_path, settings())
    manifest = (
        applied if present else read_revision(project, applied["parent"], applied["developed_id"])
    )
    directory = project / "revisions" / manifest["revision"]
    if present:
        manifest["files"]["./stars//settings.json"] = manifest["files"][SETTINGS]
    else:
        manifest["assets"]["./stars/rogue.png"] = manifest["assets"][LOCK]
    save_manifest(directory, manifest)
    with pytest.raises(ProjectError, match="Stars"):
        read(project, manifest)


def test_historical_walk_hashes_each_distinct_bound_raster_once(tmp_path, monkeypatch):
    from collections import Counter

    from blackmask import assets

    project, _, applied = apply_fixture(tmp_path, settings(enabled=False))
    _, first = child(project, applied, "prepare", lock_x=3)
    _, completed = child(project, first, "matte")
    tip = completed
    for _ in range(4):
        _, tip = child(project, tip, "effects")
    calls = Counter()
    original = assets._checksum

    def count(path):
        calls[path] += 1
        return original(path)

    monkeypatch.setattr(assets, "_checksum", count)
    read(project, tip)
    for ref in (applied["assets"][LOCK], first["assets"][LOCK], tip["assets"][ALPHA]):
        assert calls[project / ref["path"]] == 1


def test_historical_categorical_validation_has_bounded_scan_tiles(tmp_path, monkeypatch):
    from blackmask import assets
    from blackmask.project import _file_signature

    path = tmp_path / "mask.png"
    data = np.zeros((870, 941), np.uint8)
    data[-1, -1] = 128
    Image.fromarray(data).save(path)
    original = np.isin
    shapes = []

    def observe(array, allowed):
        shapes.append(array.shape)
        return original(array, allowed)

    monkeypatch.setattr(np, "isin", observe)
    with pytest.raises(ProjectError, match="categorical"):
        assets._validate_role(path, LOCK, data.shape, _file_signature(path))
    assert shapes and all(max(shape) <= 512 for shape in shapes)


def test_historical_walk_admits_all_changed_masks_before_any_decode(tmp_path, monkeypatch):
    from blackmask import assets, stars_store

    project, _, applied = apply_fixture(tmp_path, settings())
    _, first = child(project, applied, "prepare", lock_x=2)
    _, second = child(project, first, "prepare", lock_x=3)
    _, tip = child(project, second, "prepare", lock_x=4)
    # Several tiny historical scans together exceed a single admission.
    monkeypatch.setattr(stars_store, "_MAX_HISTORY_VISITS", 90, raising=False)
    assets._validate_role.cache_clear()
    original = assets._validate_role

    def no_historical_decode(path, name, shape, signature):
        assert name not in {LOCK, ALPHA}, "geometry budget checked too late"
        return original(path, name, shape, signature)

    monkeypatch.setattr(assets, "_validate_role", no_historical_decode)
    with pytest.raises(ProjectError, match="budget"):
        read(project, tip)


@pytest.mark.parametrize(
    "shape",
    [
        {"shape": "rectangle", "xyxy": [2, 1, 6, 4]},
        {"shape": "point", "xy": [3, 2]},
        {"shape": "stroke", "points": [[0, 0], [5, 3], [1, 2]], "radius_px": 1},
        {"shape": "stroke", "points": [[0, 3]], "radius_px": 2},
    ],
)
def test_historical_clipped_geometry_matches_native_tiles(shape):
    from blackmask.guidance import _region_mask

    expected = _region_mask(shape, *SIZE)
    output = np.zeros(SIZE[::-1], np.bool_)
    for y0 in range(0, SIZE[1], 2):
        for x0 in range(0, SIZE[0], 2):
            box = (x0, y0, x0 + 2, y0 + 2)
            output[y0 : y0 + 2, x0 : x0 + 2] = _region_mask(shape, *SIZE, bounds=box)
    np.testing.assert_array_equal(output, expected)


@pytest.mark.parametrize(
    "tail", [b'{"bad": ["x",]}', b'{"x":"unterminated', b'{"n":1e}', rb'{"bad":"\k"}']
)
def test_historical_large_malformed_legacy_json_fails(tmp_path, tail):
    project, _, applied = apply_fixture(tmp_path, settings())
    directory, current = child(project, applied, "effects")
    edit_file(directory, current, "request.json", b" " * 66000 + tail)
    save_manifest(directory, current)
    with pytest.raises(ProjectError):
        read(project, current)


def test_historical_large_legacy_strings_and_nested_stars_remain_valid(tmp_path):
    project, _, applied = apply_fixture(tmp_path, settings())
    directory, current = child(project, applied, "effects")
    raw = ('{"label":"' + "x" * 2_000_001 + '","nested":[{"stars":false},true,null,2e-3]}').encode(
        "utf-16"
    )
    edit_file(directory, current, "request.json", raw)
    save_manifest(directory, current)
    assert read(project, current)["stars"] == applied["stars"]


@pytest.mark.parametrize("action", [None, {"action": "disable"}])
def test_historical_effects_manifest_rejects_prepared_base_independent_of_stager(tmp_path, action):
    project, _, applied = apply_fixture(tmp_path, settings())
    prepared_dir, prepared = child(project, applied, "prepare")
    _, complete = child(project, prepared, "matte")
    directory, effects = child(project, complete, "effects", action=action)
    effects["parent"] = prepared["revision"]
    effects["parent_manifest_sha256"] = digest((prepared_dir / "manifest.json").read_bytes())
    operation = json.loads((directory / "request.json").read_bytes())
    operation["base_revision"] = prepared["revision"]
    edit_file(directory, effects, "request.json", _json_bytes(operation))
    save_manifest(directory, effects)
    with pytest.raises(ProjectError, match="complete"):
        read(project, effects)


def test_historical_walk_revalidates_changed_shared_object_signature(tmp_path):
    project, _, applied = apply_fixture(tmp_path, settings())
    _, first = child(project, applied, "prepare", lock_x=2)
    _, tip = child(project, first, "prepare", lock_x=3)
    path = project / first["assets"][LOCK]["path"]
    with _validation_scope():
        read(project, tip)
        with path.open("ab") as stream:
            stream.write(b"changes the underlying PNG bytes")
        with pytest.raises(ProjectError, match="hash mismatch"):
            read(project, tip)


def test_historical_classified_stars_stops_after_one_bounded_read(tmp_path, monkeypatch):
    from blackmask import stars_store

    project, directory, applied = apply_fixture(tmp_path, settings())
    raw = (directory / "request.json").read_bytes() + b" " * (1 << 18)
    edit_file(directory, applied, "request.json", raw)
    save_manifest(directory, applied)

    def forbid_generic_scan(*args):
        pytest.fail("changed saved settings already require a Stars witness")

    monkeypatch.setattr(stars_store, "_large_effect_request_keys", forbid_generic_scan)
    with pytest.raises(ProjectError, match="65536"):
        read(project, applied)


def test_historical_namespace_normalizes_parent_components_at_intermediate_prepare(tmp_path):
    project, _, applied = apply_fixture(tmp_path, settings())
    directory, prepared = child(project, applied, "prepare")
    tip_dir, tip = child(project, prepared, "prepare")
    prepared["files"]["other/../stars/settings.json"] = prepared["files"][SETTINGS]
    save_manifest(directory, prepared)
    tip["parent_manifest_sha256"] = digest((directory / "manifest.json").read_bytes())
    save_manifest(tip_dir, tip)
    with pytest.raises(ProjectError, match="Stars"):
        read(project, tip)


@pytest.mark.parametrize("alias", ["absolute", "reenter"])
def test_stars_path_rule_is_identical_on_direct_and_descendant_reads(tmp_path, alias):
    project, _, applied = apply_fixture(tmp_path, settings())
    directory, prepared = child(project, applied, "prepare")
    tip_directory, tip = child(project, prepared, "prepare")
    name = (
        str(directory / SETTINGS)
        if alias == "absolute"
        else f"../{prepared['revision']}/{SETTINGS}"
    )
    prepared["files"][name] = prepared["files"][SETTINGS]
    save_manifest(directory, prepared)
    tip["parent_manifest_sha256"] = digest((directory / "manifest.json").read_bytes())
    save_manifest(tip_directory, tip)
    for candidate in (tip, prepared):
        with pytest.raises(ProjectError, match="path|Stars"):
            read(project, candidate)


def test_oversized_top_level_stars_key_stops_before_any_tail_read():
    from io import BytesIO

    from blackmask.stars_store import _large_effect_request_keys

    class NoRead(BytesIO):
        def read(self, size=-1):
            pytest.fail("oversized Stars body was already identified")

    prefix = b'{"s\\u0074ars":' + b" " * 65525
    assert len(prefix) >= 65537
    # A positive oversized classification only causes rejection. No digest or tail is needed.
    with pytest.raises(ProjectError, match="65536"):
        _large_effect_request_keys(NoRead(), prefix, "0" * 64)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", "utf-32"])
def test_large_generic_retained_surrogatepass_matches_json_loads(encoding):
    from io import BytesIO

    from blackmask.stars_store import _large_effect_request_keys

    raw = ('{"value":"' + "x" * 66000 + '\ud800"}').encode(encoding, errors="surrogatepass")
    assert json.loads(raw)["value"].endswith("\ud800")
    assert not _large_effect_request_keys(BytesIO(raw[65537:]), raw[:65537], digest(raw))


@pytest.mark.parametrize(
    "limit,token,valid",
    [
        (640, "7" * 640, True),
        (640, "-" + "7" * 641, False),
        (640, "7" * 645 + "e-340", True),
        (640, "7" * 645 + ".75", True),
        (0, "8" * 5000, True),
    ],
    ids=["at-limit", "integer-over", "exponent-over", "fraction-over", "unlimited"],
)
def test_large_generic_retained_integer_limit_matches_json_loads(limit, token, valid):
    import sys
    from io import BytesIO

    from blackmask.stars_store import _large_effect_request_keys

    previous = sys.get_int_max_str_digits()
    try:
        sys.set_int_max_str_digits(limit)
        raw = ('{"x":' + " " * 65530 + token + "}").encode()

        def classify():
            return _large_effect_request_keys(BytesIO(raw[65537:]), raw[:65537], digest(raw))

        if valid:
            assert "x" in json.loads(raw) and not classify()
        else:
            with pytest.raises(ValueError):
                json.loads(raw)
            with pytest.raises(ProjectError, match="digit"):
                classify()
    finally:
        sys.set_int_max_str_digits(previous)


def test_camera_and_tall_history_mask_budget_before_png_decode(tmp_path, monkeypatch):
    from blackmask import stars_store

    project, _, applied = apply_fixture(tmp_path, settings())
    first_dir, first = child(project, applied, "prepare", lock_x=2)
    second_dir, second = child(project, first, "prepare")
    # Certain estimates below need only dimensions and validated metadata, never these image pixels.
    second["assets"][LOCK] = applied["assets"][LOCK]
    original = stars_store._bound_guides

    def tiny_guides(project, directory, manifest, size):
        return original(project, directory, manifest, SIZE)

    monkeypatch.setattr(stars_store, "_bound_guides", tiny_guides)

    def plan(size):
        checks = stars_store._HistoryVerification(project, size, second["assets"][LOCK])
        checks.prepare_edge(second_dir, second, first_dir, first)

    plan((5000, 6000))  # Same 30 MP and 90 million conservative visits.
    with pytest.raises(ProjectError, match="budget"):
        plan((1, 30_000_000))


def test_mask_backing_accounts_for_mode_rows_and_owned_export_buffers():
    import struct

    from blackmask.assets import pillow_mask_decode_bytes

    size = (1, 2_097_152)
    for mode, bpp in (("L", 1), ("I;16", 2)):
        backing = pillow_mask_decode_bytes(size, mode, numpy_copy=False)
        full = pillow_mask_decode_bytes(size, mode)
        assert backing >= size[1] * (struct.calcsize("P") + bpp)
        assert full > backing
        assert full >= size[1] * (struct.calcsize("P") + 3 * bpp)
    assert pillow_mask_decode_bytes((6000, 4000), "L") < 128 * 2**20


@pytest.mark.parametrize("route", ["saved", "native"])
def test_tall_stars_operand_loaders_reject_before_resolving_assets(tmp_path, monkeypatch, route):
    from blackmask import export, stars_store

    size = (1, 60_000_000)
    manifest = {
        "stars": {
            "width": size[0],
            "height": size[1],
            "alpha_sha256": "a" * 64,
            "settings": settings(),
        }
    }

    def unexpected(*args, **kwargs):
        pytest.fail("operand would be loaded before geometry-aware memory admission")

    monkeypatch.setattr(stars_store, "revision_asset", unexpected)
    alpha = np.broadcast_to(np.uint16(0), size[::-1])
    with pytest.raises(ProjectError, match="512 MiB|memory"):
        if route == "saved":
            stars_store.saved_stars(tmp_path, tmp_path, manifest, alpha16=alpha)
        else:
            monkeypatch.setattr(stars_store, "saved_stars", unexpected)
            export.load_native_stars(
                tmp_path, tmp_path, manifest, alpha16=alpha, crops=[[0, 0, 1, 1]]
            )


@pytest.mark.parametrize("name", ["mist", "background_pattern"])
def test_retained_effect_request_keys_hashes_large_generic_and_only_reports_root(tmp_path, name):
    from blackmask.stars_store import retained_effect_request_keys

    path = tmp_path / "request.json"
    raw = _json_bytes({name: {}, "nested": {"stars": {}}}) + b" " * 2_000_005
    path.write_bytes(raw)
    assert retained_effect_request_keys(path, digest(raw)) == {name}
    with pytest.raises(ProjectError, match="changed"):
        retained_effect_request_keys(path, "5" * 64)


def test_retained_effect_request_keys_strictly_parses_short_stars(tmp_path):
    from blackmask.stars_store import retained_effect_request_keys

    path = tmp_path / "request.json"
    raw = b'{"stars":{"action":"disable","action":"disable"}}'
    path.write_bytes(raw)
    with pytest.raises(ProjectError, match="Duplicate"):
        retained_effect_request_keys(path, digest(raw))


@pytest.mark.parametrize("mode", ["L", "I;16"])
def test_scalar_png_pixels_skip_rich_ancillary_metadata_before_pillow(tmp_path, mode):
    import tracemalloc

    from PIL import PngImagePlugin

    from blackmask import assets
    from blackmask.project import _file_signature

    path = tmp_path / "rich.png"
    values = np.asarray([[0, 255], [255, 0]], dtype=np.uint8 if mode == "L" else np.uint16)
    extras = PngImagePlugin.PngInfo()
    extras.add_text("comment", "x" * (8 * 2**20))
    extras.add_text("compressed", "z" * 300_000, zip=True)
    extras.add_itxt("unicode", "雪" * 60_000, lang="ja", zip=True)
    extras.add(b"prIv", b"p" * (2 * 2**20), after_idat=True)
    for i in range(2048):
        extras.add_text("tiny" + str(i), "a")
    Image.fromarray(values).save(path, pnginfo=extras, icc_profile=b"icc" * 80_000)
    checksum = assets._checksum(path)

    def measure(call):
        tracemalloc.start()
        try:
            call()
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    def reference():
        with Image.open(path) as raster:
            np.testing.assert_array_equal(np.array(raster), values)
            assert raster.info["unicode"] == "雪" * 60_000 and raster.private_chunks

    reference_peak = measure(reference)

    def bounded():
        assets._validate_role(
            path, LOCK if mode == "L" else ALPHA, values.shape, _file_signature(path)
        )
        with assets.open_mask_pixels(path) as raster:
            np.testing.assert_array_equal(np.array(raster), values)
            assert not raster.info and not raster.private_chunks

    assert reference_peak > 8 * 2**20
    assert measure(bounded) < assets.pillow_mask_decode_bytes((2, 2), mode)
    assert assets._checksum(path) == checksum


def test_scalar_png_rejects_corrupt_skipped_metadata_before_image_allocation(tmp_path, monkeypatch):
    from PIL import PngImagePlugin

    from blackmask import assets

    path = tmp_path / "corrupt.png"
    extras = PngImagePlugin.PngInfo()
    extras.add_text("key", "sentinel")
    Image.new("L", (2, 2)).save(path, pnginfo=extras)
    path.write_bytes(path.read_bytes().replace(b"sentinel", b"changed!"))
    monkeypatch.setattr(Image.core, "new", lambda *a: pytest.fail("allocated raster before CRC"))
    with pytest.raises(ProjectError, match="CRC"), assets.open_mask_pixels(path) as raster:
        raster.load()


@pytest.mark.parametrize("default_image", [True, False])
def test_pixel_only_mask_preserves_apng_default_frame_and_closes_native_core(
    tmp_path, default_image
):
    from blackmask.assets import open_mask_pixels

    path = tmp_path / "animated.png"
    first = np.array([[255, 0], [0, 255]], dtype=np.uint8)
    Image.fromarray(first).save(
        path,
        save_all=True,
        append_images=[Image.fromarray(255 - first)],
        default_image=default_image,
        transparency=0,
    )
    with Image.open(path) as ordinary, open_mask_pixels(path) as raster:
        assert ordinary.is_animated
        assert ordinary.default_image == default_image
        np.testing.assert_array_equal(np.array(raster), np.array(ordinary))
    with pytest.raises(ValueError, match="closed"):
        raster.load()


@pytest.mark.parametrize("depth", [2, 4, 8, 16])
def test_pixel_only_mask_preserves_packed_interlaced_samples_many_idats(tmp_path, depth):
    import struct
    import zlib

    from blackmask.assets import open_mask_pixels

    path = tmp_path / "interlaced.png"

    def chunk(kind, payload):
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload))
        )

    # A single pixel is Adam7 pass one only. Its sample is left-aligned in the
    # packed scanline for sub-byte grayscale modes, with sixteen-bit big endian.
    sample = 32769 if depth == 16 else 1
    packed = struct.pack(">H", sample) if depth == 16 else bytes([sample << (8 - depth)])
    compressed = zlib.compress(b"\0" + packed)
    header = struct.pack(">IIBBBBB", 1, 1, depth, 0, 0, 0, 1)
    with path.open("wb") as target:
        target.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header))
        target.write(chunk(b"gAMA", struct.pack(">I", 100000)) + chunk(b"tRNS", b"\0\1"))
        for _ in range(4096):
            target.write(chunk(b"IDAT", b""))
        for byte in compressed:
            target.write(chunk(b"IDAT", bytes([byte])))
        target.write(chunk(b"IEND", b""))
    with Image.open(path) as ordinary, open_mask_pixels(path) as raster:
        expected = sample * (255 // (2**depth - 1)) if depth < 16 else sample
        assert ordinary.getpixel((0, 0)) == expected
        assert raster.mode == ordinary.mode
        assert raster.getpixel((0, 0)) == ordinary.getpixel((0, 0))


def test_cold_saved_stars_loader_exposes_no_original_png_to_pillow(tmp_path, monkeypatch):
    from pathlib import Path

    from blackmask import assets, stars_store

    project, directory, current = apply_fixture(tmp_path, settings())
    assets._validate_role.cache_clear()
    original = Image.open
    opens = []

    def pixel_view_only(fp, *args, **kwargs):
        assert not isinstance(fp, (Path, str)), "original metadata could reach Pillow"
        opens.append(fp)
        return original(fp, *args, **kwargs)

    monkeypatch.setattr(Image, "open", pixel_view_only)
    operands = stars_store.saved_stars(project, directory, current)
    assert operands is not None and len(opens) == 4
    assert all(stream.closed for stream in opens)
