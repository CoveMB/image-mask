"""A trimmed synthetic history exercises native checkpoint integrity without private photos."""

import hashlib
import json
import shutil

import numpy as np
import pytest
from PIL import Image
from test_background_light import light_request
from test_effects import fixture_project, shading_request

from blackmask import legacy_checkpoint, operations
from blackmask.export import render_saved_result_with_alpha
from blackmask.ingest import write_developed
from blackmask.pixel_math import result_rgb8
from blackmask.project import ProjectError, _json_bytes, digest, read_project, read_revision


def save_json(path, value):
    raw = _json_bytes(value)
    path.write_bytes(raw)
    return digest(raw)


@pytest.fixture
def trimmed(tmp_path):
    project, _, _ = fixture_project(tmp_path)
    operations.apply_operation(project, shading_request(project))
    effect = operations.apply_operation(project, light_request(project))
    revision = effect["revision"]
    state = operations.accept_revision(project, revision)
    master = state["developed_id"]
    pixels, alpha = render_saved_result_with_alpha(project, revision, master)
    delivery = tmp_path / "delivery"
    delivery.mkdir()
    write_developed(delivery / "result_rgb16.tif", pixels)
    view = result_rgb8(pixels, backdrop_only=alpha == 0)
    Image.fromarray(view).save(delivery / "result_RGB8_VIEW.png")
    expected_pixels = {
        "native_rgb16": hashlib.sha256(pixels.tobytes()).hexdigest(),
        "centered_rgb16": hashlib.sha256(pixels.tobytes()).hexdigest(),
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
            "source_to_output_translation_xy_px": [0, 0],
            "output_dimensions_wh": [6, 4],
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
            "output_dimensions_wh": [6, 4],
            "files_sha256": files,
        },
    )
    return frozen, receipt, receipt_hash, manifest, expected_pixels


def test_verified_editable_checkpoint_keeps_history_and_rejects_tampering(
    trimmed, tmp_path, monkeypatch
):
    source, receipt, receipt_sha256, old, pixels = trimmed
    # The commit-pinned external executable is separately exercised in the private
    # rehearsal. This deterministic fixture injects independently calculated pixels.
    monkeypatch.setattr(legacy_checkpoint, "_old_engine", lambda *args: pixels)
    destination = tmp_path / "new"
    mapping = legacy_checkpoint.import_pre_stars_checkpoint(
        source,
        destination,
        receipt=receipt,
        receipt_sha256=receipt_sha256,
        legacy_reader=tmp_path,
    )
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
