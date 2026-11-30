"""Standalone adoption through the configured library's normal entry points."""

import hashlib
import json
import shutil
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image
from test_effects import fixture_project, shading_request
from test_library import command, configuration, inventory

from blackmask import adoption, library, operations, previews
from blackmask.assets import saved_asset
from blackmask.export import export_project
from blackmask.ingest import decode_source
from blackmask.project import ProjectError, load_developed, read_project, read_revision


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def adoption_fixture(tmp_path):
    standalone, _, base = fixture_project(tmp_path)
    selected = base["revision"]
    export_project(standalone, revision=selected)
    newest = operations.apply_operation(standalone, shading_request(standalone))["revision"]
    operations.restore_revision(standalone, selected, replace_drafts=True)
    config_path, destination = configuration(tmp_path)
    library.ensure_library(library.load_storage_config(config_path))
    capture = destination / "Inbox/source.tif"
    shutil.copyfile(tmp_path / "source.tif", capture)
    sidecar = capture.with_suffix(".xmp")
    sidecar.write_bytes(b"explicitly selected sidecar")
    arguments = (
        "--config",
        config_path,
        "adopt",
        capture,
        "--project",
        standalone,
        "--subject",
        "Adopted photo",
        "--capture-sha256",
        sha256(capture),
        "--revision",
        selected,
        "--manifest-sha256",
        sha256(standalone / "revisions" / selected / "manifest.json"),
        "--sidecar",
        sidecar,
    )
    return config_path, destination, capture, standalone, selected, newest, arguments


def test_adopt_saved_project_preserves_native_history_and_independent_base(tmp_path):
    config, destination, capture, standalone, selected, newest, arguments = adoption_fixture(
        tmp_path
    )
    original = capture.read_bytes()
    retained = inventory(standalone)
    original_state = read_project(standalone)
    assert original_state["working_revision"] == original_state["accepted_revision"] == selected
    assert newest != selected and original_state["latest_result_revision"] == newest

    completed = command(*arguments, cwd=tmp_path)
    assert completed.returncode == 0, completed.stderr
    project = (
        destination
        / "Photos"
        / ("P" + hashlib.sha256(original).hexdigest()[:12] + "_undated_Adopted photo")
        / "bases/mask"
    )
    assert json.loads(completed.stdout)["project"] == str(project)
    assert not capture.exists()
    assert (project.parents[1] / "original/source.tif").read_bytes() == original
    assert (
        project.parents[1] / "original/source.xmp"
    ).read_bytes() == b"explicitly selected sidecar"
    assert inventory(standalone) == retained

    reopened = command("--config", config, "open", "--project", project, "--headless", cwd=tmp_path)
    assert reopened.returncode == 0, reopened.stderr
    assert original_state.items() <= json.loads(reopened.stdout).items()
    assert len(list((destination / "Photos").iterdir())) == 1
    adopted = inventory(project)
    for name, (_, contents) in retained.items():
        if name not in {".writer.lock", "source.json"}:
            assert adopted[name][1] == contents, name
    source = json.loads((project / "source.json").read_bytes())
    assert source["original_path"] == "../../original/source.tif"
    assert source["developed_id"] == original_state["developed_id"]
    for path in sorted((project / "revisions").glob("rev-*")):
        read_revision(project, path.name, source["developed_id"])
    with Image.open(saved_asset(project, f"revisions/{selected}/base_alpha16.png")) as image:
        alpha = np.array(image)
        assert np.any((0 < alpha) & (alpha < 65535))

    lookup = command("--config", config, "base-mask", project, cwd=tmp_path)
    assert lookup.returncode == 0, lookup.stderr
    base = json.loads(lookup.stdout)
    assert base["revision"] == selected
    assert base["revision_manifest_sha256"] == sha256(
        project / "revisions" / selected / "manifest.json"
    )
    for asset in (base["alpha16"], base["foreground_rgb16"]):
        assert sha256(project / asset["path"]) == asset["sha256"]
    assert base["effects_free"]["revision"] == selected
    status = json.loads(reopened.stdout)["preview"]
    assert status["status"] == "current"
    assert status["revision"] == newest
    assert status["label"] == "Draft"
    gallery = destination / "Results Preview" / project.parents[1].name / "current.jpg"
    receipt = json.loads((project / "preview.json").read_bytes())
    assert receipt["jpeg_sha256"] == sha256(gallery)

    before_retry = inventory(destination)
    retried = command(*arguments, cwd=tmp_path)
    assert retried.returncode == 0, retried.stderr
    assert json.loads(retried.stdout)["project"] == str(project)
    assert inventory(destination) == before_retry

    storage = library.load_storage_config(config)
    for opacity in (0.17, 0.24):
        operations.restore_revision(
            project, base["effects_free"]["revision"], replace_drafts=True, storage_config=storage
        )
        result = operations.apply_operation(
            project, shading_request(project, opacity=opacity), storage_config=storage
        )
        assert result["revision"] != selected
        loaded = command("--config", config, "base-mask", project, cwd=tmp_path)
        assert loaded.returncode == 0, loaded.stderr
        assert json.loads(loaded.stdout) == base


def start_adoption(config_path, capture, standalone, selected):
    return adoption.adopt_photo(
        library.load_storage_config(config_path),
        capture,
        standalone,
        subject="Adopted photo",
        capture_sha256=sha256(capture),
        revision=selected,
        manifest_sha256=sha256(standalone / "revisions" / selected / "manifest.json"),
        sidecars=(capture.with_suffix(".xmp"),),
    )


def test_native_resume_uses_the_frozen_bundle_and_competing_import_returns_pending(tmp_path):
    config, dest, capture, standalone, selected, latest, arguments = adoption_fixture(tmp_path)
    original = capture.read_bytes()
    native_rename = library._exclusive_rename

    def stop_before_publication(source, destination, **kwargs):
        if source == Path("bundle"):
            raise OSError("interrupted at publication")
        return native_rename(source, destination, **kwargs)

    with (
        patch.object(library, "_exclusive_rename", side_effect=stop_before_publication),
        pytest.raises(OSError, match="interrupted at publication"),
    ):
        start_adoption(config, capture, standalone, selected)
    (pending,) = (dest / "Inbox/.imports").glob("*/import.json")
    assert not list((dest / "Photos").iterdir())
    assert not capture.exists()
    assert (pending.parent / "bundle/original/source.tif").read_bytes() == original

    duplicate = dest / "Inbox/duplicate.tif"
    duplicate.write_bytes(original)
    competed = command("--config", config, "import", duplicate, "--subject", "Other name")
    assert competed.returncode == 0, competed.stderr
    assert json.loads(competed.stdout)["pending"] == str(pending)
    assert duplicate.read_bytes() == original
    retried = command(*arguments)
    assert retried.returncode == 0, retried.stderr
    assert json.loads(retried.stdout)["pending"] == str(pending)

    standalone.rename(standalone.with_name("isolated-legacy"))
    resumed = command("--config", config, "import-resume", pending, cwd=tmp_path)
    assert resumed.returncode == 0, resumed.stderr
    project = Path(json.loads(resumed.stdout)["project"])
    assert [project.parents[1]] == list((dest / "Photos").iterdir())
    assert read_project(project)["latest_result_revision"] == latest
    assert (project.parents[1] / "original/source.tif").read_bytes() == original
    ordinary = command("--config", config, "import", duplicate, "--subject", "Duplicate")
    assert ordinary.returncode == 0, ordinary.stderr
    assert json.loads(ordinary.stdout)["project"] == str(project)
    assert duplicate.read_bytes() == original


@pytest.mark.parametrize("changed_draft", [False, True])
def test_resume_after_published_adoption_is_reopened(tmp_path, changed_draft):
    config, dest, capture, standalone, selected, latest, _ = adoption_fixture(tmp_path)
    save_json = library._atomic_json

    def stop_before_final_receipt(path, record, **kwargs):
        if path.name == "import.json" and record["phase"] == "published":
            raise OSError("interrupted after bundle publication")
        return save_json(path, record, **kwargs)

    with (
        patch.object(library, "_atomic_json", side_effect=stop_before_final_receipt),
        pytest.raises(OSError, match="interrupted after bundle publication"),
    ):
        start_adoption(config, capture, standalone, selected)
    (bundle,) = (dest / "Photos").iterdir()
    project = bundle / "bases/mask"
    (pending,) = (dest / "Inbox/.imports").glob("*/import.json")
    assert json.loads(pending.read_bytes())["phase"] == "moving"

    reopened = command("--config", config, "open", "--project", project, "--headless")
    assert reopened.returncode == 0, reopened.stderr
    assert json.loads(reopened.stdout)["preview"]["revision"] == latest
    receipt = (project / "preview.json").read_bytes()
    if changed_draft:
        draft = project / "guides.json"
        draft.write_bytes(draft.read_bytes() + b"\n")

    resumed = command("--config", config, "import-resume", pending)
    if changed_draft:
        assert resumed.returncode == 1 and "Frozen adoption project changed" in resumed.stderr
        assert json.loads(pending.read_bytes())["phase"] == "moving"
    else:
        assert resumed.returncode == 0, resumed.stderr
        assert json.loads(resumed.stdout)["project"] == str(project)
        assert json.loads(pending.read_bytes())["phase"] == "published"
    assert (project / "preview.json").read_bytes() == receipt
    assert [bundle] == list((dest / "Photos").iterdir())


def test_interrupted_copy_with_changed_project_keeps_its_attempt_and_inbox(tmp_path):
    config, dest, capture, standalone, selected, _, _ = adoption_fixture(tmp_path)
    original = capture.read_bytes()
    copy_file = adoption._copy_file

    def change_snapshot(source, destination):
        copied = copy_file(source, destination)
        if source == standalone / "README.md":
            source.write_text("A different standalone snapshot")
        return copied

    with (
        patch.object(adoption, "_copy_file", side_effect=change_snapshot),
        pytest.raises(ProjectError, match="changed during adoption"),
    ):
        start_adoption(config, capture, standalone, selected)
    assert capture.read_bytes() == original
    assert list((dest / "Inbox").glob(".adopt-*/bundle/bases/mask/README.md"))
    assert not list((dest / "Inbox/.imports").iterdir())
    assert not list((dest / "Photos").iterdir())
    assert start_adoption(config, capture, standalone, selected).is_dir()


def test_changed_inbox_file_after_reservation_and_low_space_preserve_inputs(tmp_path):
    config, dest, capture, standalone, selected, _, _ = adoption_fixture(tmp_path)
    original = capture.read_bytes()
    with (
        patch.object(adoption, "check_space", side_effect=ProjectError("Insufficient space")),
        pytest.raises(ProjectError, match="Insufficient space"),
    ):
        start_adoption(config, capture, standalone, selected)
    assert capture.read_bytes() == original
    assert not list((dest / "Inbox").glob(".adopt-*"))

    resume = adoption._resume_locked

    def change_capture(*args):
        capture.write_bytes(b"a replacement capture")
        return resume(*args)

    with (
        patch.object(adoption, "_resume_locked", side_effect=change_capture),
        pytest.raises(ProjectError, match="original changed"),
    ):
        start_adoption(config, capture, standalone, selected)
    assert capture.read_bytes() == b"a replacement capture"
    (pending,) = (dest / "Inbox/.imports").glob("*/import.json")
    assert not list((dest / "Photos").iterdir())
    capture.write_bytes(original)
    resumed = command("--config", config, "import-resume", pending)
    assert resumed.returncode == 0, resumed.stderr


def test_adoption_refuses_an_unrelated_owner_and_an_equal_pixel_distinct_capture(tmp_path):
    config, dest, capture, standalone, _, _, arguments = adoption_fixture(tmp_path)
    # A lossless container change preserves the TIFF pixel array and changes the full hash.
    capture.write_bytes(capture.read_bytes() + b"different container bytes")
    decoded, _ = decode_source(capture.read_bytes(), {})
    master, _ = load_developed(standalone, read_project(standalone)["developed_id"])
    assert np.array_equal(decoded, master)
    changed = list(arguments)
    changed[changed.index("--capture-sha256") + 1] = sha256(capture)
    held = command(*changed)
    assert held.returncode != 0 and "Distinct capture and saved working source" in held.stderr
    assert capture.is_file() and not list((dest / "Inbox/.imports").iterdir())

    shutil.copyfile(tmp_path / "source.tif", capture)
    imported = command("--config", config, "import", capture, "--subject", "Unrelated development")
    assert imported.returncode == 0, imported.stderr
    previous = inventory(dest)
    conflict = command(*arguments)
    assert conflict.returncode != 0 and "different import" in conflict.stderr
    assert inventory(dest) == previous


def test_distinct_capture_owns_photo_and_working_source_preserves_development(tmp_path):
    config, dest, capture, standalone, selected, latest, args = adoption_fixture(tmp_path)
    working = tmp_path / "source.tif"
    working_bytes = working.read_bytes()
    capture_bytes = working_bytes + b"camera container with different identity"
    capture.write_bytes(capture_bytes)
    camera_hash = sha256(capture)
    working_hash = sha256(working)
    arguments = list(args)
    arguments[arguments.index("--capture-sha256") + 1] = camera_hash
    completed = command(*arguments, "--working-source", working)
    assert completed.returncode == 0, completed.stderr
    project = Path(json.loads(completed.stdout)["project"])
    assert project.parents[1].name.startswith(f"P{camera_hash[:12]}_")
    assert (project.parents[1] / "original/source.tif").read_bytes() == capture_bytes
    assert (project / "working-source/source.tif").read_bytes() == working_bytes
    record = json.loads((project / "source.json").read_bytes())
    before = json.loads((standalone / "source.json").read_bytes())
    assert record["schema_version"] == 4
    assert record["capture_sha256"] == camera_hash
    assert record["source_sha256"] == working_hash
    assert record["original_path"] == "../../original/source.tif"
    assert record["working_source_path"] == "working-source/source.tif"
    assert record["metadata"] == before["metadata"]
    assert record["developed_id"] == before["developed_id"]
    assert read_project(project) == read_project(standalone)
    base = json.loads(command("--config", config, "base-mask", project).stdout)
    assert base["capture_sha256"] == camera_hash and base["working_source_sha256"] == working_hash
    assert base["revision"] == selected

    reopened = command("--config", config, "open", "--project", project, "--headless", cwd=tmp_path)
    assert reopened.returncode == 0, reopened.stderr
    assert json.loads(reopened.stdout)["preview"]["revision"] == latest
    assert json.loads((project / "preview.json").read_bytes())["source_sha256"] == camera_hash

    duplicate = dest / "Inbox/duplicate.tif"
    duplicate.write_bytes(capture_bytes)
    result = command("--config", config, "import", duplicate, "--subject", "Duplicate")
    assert result.returncode == 0 and json.loads(result.stdout)["project"] == str(project)
    assert duplicate.is_file()
    separate = dest / "Inbox/working-duplicate.tif"
    separate.write_bytes(working_bytes)
    result = command("--config", config, "import", separate, "--subject", "Separate capture")
    assert result.returncode == 0 and json.loads(result.stdout)["project"] != str(project)

    (project / "working-source/source.tif").write_bytes(b"source was changed")
    damaged = command("--config", config, "status", project)
    assert damaged.returncode != 0 and "working source" in damaged.stderr.lower()


def test_base_reselection_is_explicit_and_preserves_native_pointers(tmp_path):
    config, _, _, standalone, selected, latest, arguments = adoption_fixture(tmp_path)
    result = command(*arguments)
    assert result.returncode == 0, result.stderr
    project = Path(json.loads(result.stdout)["project"])
    prior_state = read_project(standalone)
    lookup = ("--config", config, "base-mask", project)
    base = json.loads(command(*lookup).stdout)
    change = (
        *lookup,
        "--select",
        latest,
        "--manifest-sha256",
        sha256(project / "revisions" / latest / "manifest.json"),
    )
    missing_confirmation = command(*change)
    assert missing_confirmation.returncode != 0
    assert json.loads(command(*lookup).stdout) == base
    revised = command(*change, "--expected-record-sha256", base["record_sha256"])
    assert revised.returncode == 0, revised.stderr
    new = json.loads(revised.stdout)
    assert new["revision"] == latest
    assert new["effects_free"]["revision"] == selected
    assert read_project(project) == prior_state


@pytest.mark.parametrize("point", ["_publish_gallery_bytes", "_atomic_json"])
def test_adopted_result_gallery_can_retry_from_saved_layers(tmp_path, point):
    config_path, destination, _, _, _, latest, arguments = adoption_fixture(tmp_path)
    adopted = command(*arguments)
    assert adopted.returncode == 0, adopted.stderr
    project = Path(json.loads(adopted.stdout)["project"])
    state = read_project(project)
    config = library.load_storage_config(config_path)
    native = inventory(project / "assets"), inventory(project / "revisions")
    with patch.object(previews, point, side_effect=OSError("gallery interruption")):
        assert previews.refresh_result_preview(project, config)["status"] == "pending"
    assert read_project(project) == state
    repaired = command("--config", config_path, "preview", "repair", project)
    assert repaired.returncode == 0, repaired.stderr
    current = previews.result_preview_status(project, config)
    assert current["status"] == "current" and current["revision"] == latest
    assert native == (inventory(project / "assets"), inventory(project / "revisions"))
    assert len(list((destination / "Results Preview").glob("*/current.jpg"))) == 1
