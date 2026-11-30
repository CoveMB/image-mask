"""A trimmed synthetic history exercises native checkpoint integrity without private photos."""

import hashlib
import json
import shutil

import numpy as np
import pytest
from PIL import Image
from test_background import background_request
from test_background_light import light_request
from test_cloud_project import cloud_request
from test_effects import fixture_project, shading_request
from test_operations import request
from test_stars_project import settings as stars_settings

from blackmask import legacy_checkpoint, operations
from blackmask.export import render_saved_result_with_alpha
from blackmask.ingest import write_developed
from blackmask.pixel_math import result_rgb8
from blackmask.project import ProjectError, _json_bytes, digest, read_project, read_revision


def save_json(path, value):
    raw = _json_bytes(value)
    path.write_bytes(raw)
    return digest(raw)


def make_trimmed(tmp_path, effect_request=light_request, crop_left=0):
    project, _, _ = fixture_project(tmp_path)
    operations.apply_operation(project, shading_request(project))
    if crop_left:
        operations.apply_operation(project, background_request(project, variation=0))
    effect = operations.apply_operation(project, effect_request(project))
    revision = effect["revision"]
    state = operations.accept_revision(project, revision)
    master = state["developed_id"]
    pixels, alpha = render_saved_result_with_alpha(project, revision, master)
    delivery = tmp_path / "delivery"
    delivery.mkdir()
    # At unit scale an integer translation with this crop moves existing samples
    # unchanged. The display conversion starts at the new canvas origin.
    centered = pixels[:, crop_left:]
    assert not alpha[:, :crop_left].any()
    size = [centered.shape[1], centered.shape[0]]
    write_developed(delivery / "result_rgb16.tif", centered)
    view = result_rgb8(centered, backdrop_only=alpha[:, crop_left:] == 0)
    Image.fromarray(view).save(delivery / "result_RGB8_VIEW.png")
    expected_pixels = {
        "native_rgb16": hashlib.sha256(pixels.tobytes()).hexdigest(),
        "centered_rgb16": hashlib.sha256(centered.tobytes()).hexdigest(),
        "centered_rgb8": hashlib.sha256(view.tobytes()).hexdigest(),
    }
    frozen = tmp_path / "frozen"
    frozen.mkdir()
    for name in ("state.json", "source.json", "recipe.toml", "guides.json"):
        shutil.copyfile(project / name, frozen / name)
    shutil.copytree(project / "assets", frozen / "assets")
    directory = frozen / "revisions" / revision
    shutil.copytree(project / "revisions" / revision, directory)
    manifest = json.loads((directory / "manifest.json").read_bytes())
    # A historical fixture has no registered Stars writer algorithm or operands.
    for name in ("inputs/effects.json", "result.json"):
        value = json.loads((directory / name).read_bytes())
        if name == "inputs/effects.json":
            execution = value["execution"]
        else:
            execution = value["effects_reuse"]["execution"]
        execution["algorithms"].pop("stars", None)
        manifest["files"][name] = save_json(directory / name, value)
    manifest["effects_reuse"]["execution"]["algorithms"].pop("stars", None)
    old_hash = save_json(directory / "manifest.json", manifest)
    files = {p.name: digest(p.read_bytes()) for p in delivery.iterdir()}
    placement = save_json(
        delivery / "placement.json",
        {
            "look": "Synthetic",
            "source_revision": manifest["parent"],
            "draft_revision": revision,
            "revision_manifest_sha256": old_hash,
            "scale": 1,
            "source_to_output_translation_xy_px": [-crop_left, 0],
            "output_dimensions_wh": size,
            "files_sha256": files,
        },
    )
    receipt = delivery / "acceptance.json"
    receipt_hash = save_json(
        receipt,
        {
            "look": "Synthetic",
            "kind": "local presentation approval",
            "status": "accepted",
            "approval_recorded_at": "2026-01-01",
            "placement_file": "placement.json",
            "source_revision": revision,
            "source_revision_manifest_sha256": old_hash,
            "placement_sha256": placement,
            "output_dimensions_wh": size,
            "files_sha256": files,
        },
    )
    return frozen, receipt, receipt_hash, manifest, expected_pixels


@pytest.fixture
def trimmed(tmp_path):
    return make_trimmed(tmp_path)


def import_checkpoint(trimmed, tmp_path, monkeypatch):
    source, receipt, receipt_sha256, _, pixels = trimmed
    # Keep the external pinned-reader process outside these synthetic tests.
    monkeypatch.setattr(legacy_checkpoint, "_old_engine", lambda *args: pixels)
    destination = tmp_path / "new"
    mapping = legacy_checkpoint.import_pre_stars_checkpoint(
        source, destination, receipt=receipt, receipt_sha256=receipt_sha256, legacy_reader=tmp_path
    )
    return destination, mapping


def test_verified_editable_checkpoint_keeps_history_and_rejects_tampering(
    trimmed, tmp_path, monkeypatch
):
    source, _, _, old, pixels = trimmed
    destination, mapping = import_checkpoint(trimmed, tmp_path, monkeypatch)
    state = read_project(destination)
    assert state["accepted_revision"] != old["revision"]
    assert mapping == legacy_checkpoint.checkpoint_mapping(destination, state["accepted_revision"])
    assert mapping["pixels"] == pixels
    frozen = destination / "history/pre-stars/revisions" / old["revision"]
    assert (frozen / "manifest.json").read_bytes() == (
        source / "revisions" / old["revision"] / "manifest.json"
    ).read_bytes()
    native_dir = destination / "revisions" / state["accepted_revision"]
    native = read_revision(destination, native_dir.name, state["developed_id"])
    assert native["assets"] == old["assets"] and native["parent"] is None
    _, alpha = render_saved_result_with_alpha(destination, native_dir.name, state["developed_id"])
    with Image.open(source / old["assets"]["base_alpha16.png"]["path"]) as frozen_alpha:
        np.testing.assert_array_equal(alpha, np.asarray(frozen_alpha))
    protection_role = "effects/shading/protection16.png"
    with (
        Image.open(source / old["assets"][protection_role]["path"]) as before,
        Image.open(destination / native["assets"][protection_role]["path"]) as after,
    ):
        protected = np.asarray(before) != 0
        partial = (alpha > 0) & (alpha < 65535)
        assert (partial & protected).any() and (partial & ~protected).any()
        np.testing.assert_array_equal(np.asarray(before), np.asarray(after))
    with pytest.raises(ProjectError):
        read_project(source)
    verification = destination / "history/pre-stars/verification.json"
    original = verification.read_bytes()
    verification.write_bytes(b"{}")
    with pytest.raises(ProjectError, match="control-edit or restore evidence"):
        read_project(destination)
    verification.write_bytes(original)
    raw = (frozen / "request.json").read_bytes()
    (frozen / "request.json").write_bytes(
        raw.replace(b'"kind":"effects"', b'"stars":{},"kind":"effects"')
    )
    with pytest.raises(ProjectError, match="Historical checkpoint evidence"):
        read_project(destination)


@pytest.mark.parametrize(
    ("effect_request", "crop_left"),
    [(cloud_request, 0), (light_request, 1)],
    ids=["cloud-only", "non-identity-placement"],
)
def test_checkpoint_replays_editable_effect_and_registered_placement(
    tmp_path, monkeypatch, effect_request, crop_left
):
    trimmed = make_trimmed(tmp_path, effect_request, crop_left)
    _, _, _, old, pixels = trimmed
    if crop_left:
        assert pixels["native_rgb16"] != pixels["centered_rgb16"]
    destination, mapping = import_checkpoint(trimmed, tmp_path, monkeypatch)
    state = read_project(destination)
    revision = state["accepted_revision"]
    assert mapping["pixels"] == pixels
    assert legacy_checkpoint.checkpoint_mapping(destination, revision) == mapping
    current = read_revision(destination, revision, state["developed_id"])
    if effect_request is cloud_request:
        assert current["cloud"] == old["cloud"]
        assert "background_light" not in current
        verification = destination / "history/pre-stars/verification.json"
        proof = json.loads(verification.read_bytes())
        assert proof["edit_trial"]["control"] == "cloud.amount"
        proof["edit_trial"]["before"] = 0.15
        save_json(verification, proof)
        with pytest.raises(ProjectError, match="control-edit or restore evidence"):
            read_revision(destination, revision, state["developed_id"])


def test_checkpoint_descendants_require_bound_root_and_historical_evidence(
    trimmed, tmp_path, monkeypatch
):
    project, mapping = import_checkpoint(trimmed, tmp_path, monkeypatch)
    root, developed = mapping["checkpoint_revision"], mapping["developed_id"]
    light = read_revision(project, root, developed)["background_light"]["settings"]
    first = operations.apply_operation(
        project, light_request(project, settings=dict(light, brightness=0.35))
    )["revision"]
    second = operations.apply_operation(
        project, light_request(project, settings=dict(light, brightness=0.4))
    )["revision"]
    stars = operations.apply_operation(
        project,
        request(
            project,
            kind="effects",
            scope_xyxy=[0, 0, 6, 4],
            candidate_comparison=True,
            stars={"action": "apply", "settings": stars_settings()},
        ),
    )["revision"]
    descendants = (first, second, stars)
    assert (
        read_revision(project, stars, developed)["stars"]["algorithm"]
        == "linear-srgb-subject-aware-stars-v2"
    )
    for revision in descendants:
        assert read_revision(project, revision, developed)["revision"] == revision
    manifest = project / "revisions" / root / "manifest.json"
    original_manifest = manifest.read_bytes()
    manifest.write_bytes(original_manifest + b"\n")
    for revision in descendants:
        with pytest.raises(ProjectError, match="parent manifest binding"):
            read_revision(project, revision, developed)
    manifest.write_bytes(original_manifest)
    history = project / "history/pre-stars"
    verification = history / "verification.json"
    original_verification = verification.read_bytes()
    verification.write_bytes(b"{}")
    for revision in descendants:
        with pytest.raises(ProjectError, match="control-edit or restore evidence"):
            read_revision(project, revision, developed)
    verification.write_bytes(original_verification)
    history.rename(tmp_path / "removed-history")
    for revision in descendants:
        with pytest.raises(ProjectError):
            read_revision(project, revision, developed)
    (manifest.parent / "checkpoint.json").unlink()
    for revision in descendants:
        with pytest.raises(ProjectError):
            read_revision(project, revision, developed)


@pytest.mark.parametrize(
    "field",
    ["placement_sha256", "source_revision", "files_sha256"],
)
def test_checkpoint_rejects_malformed_receipt_before_publication(trimmed, tmp_path, field):
    source, receipt, _, _, _ = trimmed
    value = json.loads(receipt.read_bytes())
    del value[field]
    receipt_sha256 = save_json(receipt, value)
    destination = tmp_path / "bad-receipt"
    with pytest.raises(ProjectError, match="historical acceptance receipt"):
        legacy_checkpoint.import_pre_stars_checkpoint(
            source,
            destination,
            receipt=receipt,
            receipt_sha256=receipt_sha256,
            legacy_reader=tmp_path,
        )
    assert not destination.exists()


def test_checkpoint_mapping_rejects_parentless_matte_with_listed_proof(trimmed, tmp_path):
    _, receipt, receipt_sha256, _, _ = trimmed
    project = tmp_path / "project"
    state = read_project(project)
    revision = state["accepted_revision"]
    directory = project / "revisions" / "rev-002"
    matte = read_revision(project, directory.name, state["developed_id"])
    assert matte["kind"] == "matte" and revision != directory.name
    matte["files"]["checkpoint.json"] = save_json(
        directory / "checkpoint.json", {"receipt_sha256": receipt_sha256}
    )
    matte.update(parent=None, parent_manifest_sha256=None)
    save_json(directory / "manifest.json", matte)
    shutil.copytree(receipt.parent, project / "history/pre-stars/delivery")
    with pytest.raises(ProjectError, match="not a verified pre-Stars checkpoint"):
        legacy_checkpoint.checkpoint_mapping(project, directory.name)


def test_import_rejects_unverified_reader_without_publishing(trimmed, tmp_path):
    source, receipt, receipt_sha256, _, _ = trimmed
    reader = tmp_path / "reader"
    (reader / "blackmask").mkdir(parents=True)
    sentinel = tmp_path / "executed"
    (reader / "blackmask/__init__.py").write_text(f"open({str(sentinel)!r}, 'w').close()")
    destination = tmp_path / "bad"
    with pytest.raises(ProjectError, match="pinned commit"):
        legacy_checkpoint.import_pre_stars_checkpoint(
            source,
            destination,
            receipt=receipt,
            receipt_sha256=receipt_sha256,
            legacy_reader=reader,
        )
    assert not sentinel.exists() and not destination.exists()


def test_stars_cannot_be_relabelled_as_a_checkpoint(tmp_path):
    from test_stars_project import apply_fixture, settings

    project, directory, manifest = apply_fixture(tmp_path, settings())
    fake_proof = {"historical_revision": "rev-001"}
    manifest["files"]["checkpoint.json"] = save_json(directory / "checkpoint.json", fake_proof)
    manifest.update(parent=None, parent_manifest_sha256=None)
    save_json(directory / "manifest.json", manifest)
    with pytest.raises(ProjectError, match="without a bound parent"):
        read_revision(project, directory.name, manifest["developed_id"])
