"""Offline named-member final, gallery ownership and pixel replay contracts."""

import json
import os
import subprocess
import sys
import threading
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
import pytest
from PIL import Image
from test_background import background_request, scalar_background, scalar_composite
from test_library import SOURCE_ROOT
from test_library_adoption import adoption_fixture
from test_previews import generate, jpeg, managed, marker
from test_stars_lifecycle import stars_request

from blackmask import adoption, library, members, operations, presentations
from blackmask.export import export_project, read_rgb16, saved_layers
from blackmask.ingest import write_developed
from blackmask.pixel_math import result_rgb8
from blackmask.presentations import (
    PNG,
    TIFF,
    Placement,
    read_member_placement,
    register_frozen_presentation,
    repair_final_previews,
)
from blackmask.previews import (
    DITHERED_GALLERY_ENCODING,
    _encode_preview,
    _identity,
    _render_latest,
    refresh_result_preview,
)
from blackmask.project import ProjectError, _json_bytes, digest, read_project
from blackmask.review import review_project
from blackmask.viewer import ReviewServer


def write_placement(
    project,
    revision,
    developed_id,
    revision_digest,
    *,
    translation_xy=(2, 1),
    output_dimensions_wh=(9, 7),
):
    (project / "member-placement.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "kind": "member-placement",
                "output_dimensions_wh": output_dimensions_wh,
                "translation_xy": translation_xy,
                "scale": 1.0,
                "rgb8_encoding": "ordinary",
                "developed_id": developed_id,
                "source_revision": revision,
                "revision_manifest_sha256": revision_digest,
            }
        )
    )


def test_same_number_finals_and_comparisons_remain_scoped_and_repairable(tmp_path):
    _, config, first = managed(tmp_path)
    revision = generate(first, config)["revision"]
    manifest_hash = digest((first / "revisions" / revision / "manifest.json").read_bytes())
    second = members.fork_member(
        config, first, "projects", "Second", revision=revision, manifest_sha256=manifest_hash
    )
    outputs = []
    for project in (first, second):
        operations.accept_revision(project, revision, storage_config=config)
        delivery = export_project(project, storage_config=config)
        projection = Path(delivery["final_preview"]["path"])
        assert projection == jpeg(config, project).parent / "projects" / project.name / (
            revision + ".png"
        )
        assert projection.read_bytes() == (Path(delivery["directory"]) / PNG).read_bytes()
        comparison = review_project(
            project, crops=[[0, 0, 2, 2]], comparison=True, storage_config=config
        )
        assert Path(comparison["comparison_manifest_file"]).parents[1].name == project.name
        outputs.append(projection)
    assert outputs[0] != outputs[1]
    current = jpeg(config, first)
    original = current.read_bytes()
    assert marker(current)["member"] == {"kind": "projects", "name": first.name}
    assert refresh_result_preview(second, config)["status"] == "not_featured"
    assert current.read_bytes() == original
    # Model the intact legacy owner after migration, before any replacement JPEG was needed.
    state = read_project(first)
    legacy_identity = _identity(first, state)
    pixels, alpha = _render_latest(first, state)
    legacy_jpeg, layout = _encode_preview(
        pixels,
        legacy_identity,
        alpha16=alpha if legacy_identity["encoding"] == DITHERED_GALLERY_ENCODING else None,
    )
    current.write_bytes(legacy_jpeg)
    assert members.set_featured(config, second)["status"] == "pending"
    assert current.read_bytes() == legacy_jpeg
    receipt = _json_bytes(dict(legacy_identity, **layout, jpeg_sha256=digest(legacy_jpeg)))
    (first / "preview.json").write_bytes(receipt)
    assert refresh_result_preview(second, config)["status"] == "current"
    assert (first / "preview.json").read_bytes() == receipt
    assert marker(current)["member"]["name"] == second.name
    kept = outputs[0].read_bytes()
    variant = export_project(first, storage_config=config, variants=("black",))
    assert variant["final_preview"]["path"] == str(outputs[0])
    outputs[1].unlink()
    assert repair_final_previews(first, config)[0]["status"] == "current"
    assert not outputs[1].exists()
    assert repair_final_previews(second, config)[0]["status"] == "current"
    assert outputs[0].read_bytes() == kept
    outputs[1].write_bytes(b"foreign collision")
    repeated = export_project(second, storage_config=config)
    assert repeated["final_preview"]["status"] == "pending"
    assert outputs[1].read_bytes() == b"foreign collision"
    assert (Path(repeated["directory"]) / TIFF).is_file()
    assert "final_preview" not in export_project(
        second, storage_config=config, revision=revision, draft=True
    )
    settings = {"left_px": 2, "top_px": 3, "right_px": 0, "bottom_px": 0}
    unapproved = export_project(first, storage_config=config, framing=settings)
    assert "final_preview" not in unapproved
    named = export_project(
        first,
        storage_config=config,
        accept_presentation=True,
        framing=settings,
        presentation_name="wide",
    )
    assert named["directory"] != unapproved["directory"]
    assert Path(named["final_preview"]["path"]).name == revision + "--wide.png"
    assert outputs[0].read_bytes() == kept


def test_final_registration_read_failure_preserves_completed_export(tmp_path, monkeypatch):
    _, config, project = managed(tmp_path)
    revision = generate(project, config)["revision"]
    operations.accept_revision(project, revision, storage_config=config)

    def unreadable(*args):
        raise OSError("final registration read failed")

    with monkeypatch.context() as patch:
        patch.setattr(presentations, "_final_record", unreadable)
        delivery = export_project(project, storage_config=config)
    assert delivery["final_preview"] == {
        "status": "pending",
        "directory": delivery["directory"],
        "error": "final registration read failed",
    }
    assert (Path(delivery["directory"]) / TIFF).is_file()
    assert export_project(project, storage_config=config)["final_preview"]["status"] == "current"


def test_final_preview_repair_continues_after_collision(tmp_path):
    _, config, project = managed(tmp_path)
    revision = generate(project, config)["revision"]
    operations.accept_revision(project, revision, storage_config=config)
    native = export_project(project, storage_config=config)
    named = export_project(
        project,
        storage_config=config,
        framing={"left_px": 1, "top_px": 0, "right_px": 0, "bottom_px": 0},
        accept_presentation=True,
        presentation_name="wide",
    )
    collision = Path(named["final_preview"]["path"])
    retry = Path(native["final_preview"]["path"])
    # Keep the candidate that sorts last missing, so the first error must be isolated.
    collision, retry = sorted((collision, retry))
    expected = retry.read_bytes()
    retry.unlink()
    collision.write_bytes(b"keep this collision")
    pending, repaired = repair_final_previews(project, config)
    assert pending["status"] == "pending"
    assert pending["final"] == collision.stem
    assert "collision" in pending["error"]
    assert repaired["path"] == str(retry)
    assert retry.read_bytes() == expected
    assert collision.read_bytes() == b"keep this collision"


def test_featured_jpeg_switch_survives_previous_owners_invalid_placement(tmp_path):
    _, config, first = managed(tmp_path)
    revision = generate(first, config)["revision"]
    developed_id = read_project(first)["developed_id"]
    manifest_digest = digest((first / "revisions" / revision / "manifest.json").read_bytes())
    second = members.fork_member(
        config, first, "projects", "Second", revision=revision, manifest_sha256=manifest_digest
    )
    write_placement(first, revision, developed_id, manifest_digest)
    assert refresh_result_preview(first, config)["status"] == "current"
    gallery = jpeg(config, first)
    assert marker(gallery)["member"]["name"] == first.name
    assert marker(gallery)["placement_sha256"]
    receipt = (first / "preview.json").read_bytes()
    write_placement(first, revision, developed_id, "0" * 64)

    assert members.set_featured(config, second)["status"] == "current"
    assert marker(gallery)["member"]["name"] == second.name
    assert (first / "preview.json").read_bytes() == receipt


@pytest.mark.parametrize("placement_error", ["revision changed", "Invalid saved member placement"])
def test_review_snapshot_keeps_native_state_when_placement_is_invalid(tmp_path, placement_error):
    _, config, project = managed(tmp_path)
    revision = generate(project, config)["revision"]
    developed_id = read_project(project)["developed_id"]
    if placement_error == "revision changed":
        write_placement(project, revision, developed_id, "0" * 64)
    else:
        (project / "member-placement.json").write_text("{")
    with ReviewServer(project, storage_config=config) as server:
        snapshot = server.snapshot()
        assert snapshot["working_revision"] == revision
        assert snapshot["source_url"].startswith(f"/image/source/{developed_id}/")
        assert snapshot["library_members"]["placement"] is None
        assert placement_error in snapshot["library_members"]["placement_error"]
        assert snapshot["preview"]["status"] == "pending"


def test_member_window_start_failure_can_be_retried(tmp_path, monkeypatch):
    _, config, first = managed(tmp_path)
    revision = generate(first, config)["revision"]
    manifest_digest = digest((first / "revisions" / revision / "manifest.json").read_bytes())
    second = members.fork_member(
        config, first, "projects", "Second", revision=revision, manifest_sha256=manifest_digest
    )
    key = {"kind": "projects", "name": second.name}

    def start_failure(self):
        raise RuntimeError("cannot start thread")

    with ReviewServer(first, storage_config=config) as server:
        with monkeypatch.context() as patch:
            patch.setattr(threading.Thread, "start", start_failure)
            try:
                with pytest.raises(ProjectError, match="cannot start thread"):
                    server.open_member(key)
            finally:
                # On the original code, shutdown would block forever on an unstarted server.
                child = server.member_windows.get(second)
                if child is not None:
                    server.member_windows.pop(second)
                    child.server_close()
                    pytest.fail("Unstarted member window was published")
        url = urlsplit(server.open_member(key))
        connection = HTTPConnection(url.hostname, url.port, timeout=3)
        try:
            connection.request(
                "GET",
                url.path,
                headers={
                    "Sec-Fetch-Dest": "document",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Site": "same-site",
                },
            )
            assert connection.getresponse().status == 200
        finally:
            connection.close()


def test_closed_launch_cannot_open_member_window(tmp_path):
    _, config, project = managed(tmp_path)
    with ReviewServer(project, storage_config=config) as server:
        server.server_close()
        with pytest.raises(ProjectError, match="closed"):
            server.open_member({"kind": "projects", "name": project.name})


def test_frozen_placement_reopens_without_historical_source_and_refuses_changed_pixels(tmp_path):
    config_path, config, project = managed(tmp_path)
    generate(project, config)
    revision = operations.apply_operation(
        project, background_request(project, color="#120708", variation=0.55), storage_config=config
    )["revision"]
    state = read_project(project)
    rhash = digest((project / "revisions" / revision / "manifest.json").read_bytes())
    foreground, alpha, _ = saved_layers(project, revision, state["developed_id"])
    canvas = scalar_background(7, 9, [18, 7, 8], 0.55)
    canvas[1:5, 2:8] = scalar_composite(foreground, alpha, canvas[1:5, 2:8])
    backdrop = np.ones((7, 9), bool)
    backdrop[1:5, 2:8] = alpha == 0
    expected = result_rgb8(canvas, backdrop_only=backdrop)
    assert np.any(expected != result_rgb8(canvas))
    frozen = tmp_path / "frozen"
    frozen.mkdir()
    write_developed(frozen / TIFF, canvas)
    Image.fromarray(expected).save(frozen / PNG)
    geometry = frozen / "placement.json"
    geometry.write_text(
        json.dumps(
            {
                "scale": 1,
                "source_to_output_translation_xy_px": [2.0, 1.0],
                "output_dimensions_wh": [9, 7],
            }
        )
    )
    approval = frozen / "acceptance.json"
    accepted = {
        "kind": "local presentation approval",
        "status": "accepted",
        "source_revision": revision,
        "source_revision_manifest_sha256": rhash,
        "placement_sha256": digest(geometry.read_bytes()),
        "output_dimensions_wh": [9, 7],
        "files_sha256": {n: digest((frozen / n).read_bytes()) for n in (TIFF, PNG)},
    }
    approval.write_text(json.dumps(accepted))

    def register():
        return register_frozen_presentation(
            project,
            config,
            delivery=frozen,
            placement=geometry,
            receipt=approval,
            revision=revision,
            receipt_sha256=digest(approval.read_bytes()),
            placement_sha256=digest(geometry.read_bytes()),
        )

    delivery = register()
    assert delivery["final_preview"]["status"] == "current"
    destination = Path(delivery["directory"])
    assert (destination / "acceptance.json").read_bytes() == approval.read_bytes()
    (frozen / PNG).write_bytes(b"changed")
    with pytest.raises(ProjectError, match="differ from the accepted receipt"):
        register()
    wrong_pixels = expected.copy()
    wrong_pixels[0, 0, 0] ^= 1
    Image.fromarray(wrong_pixels).save(frozen / PNG)
    accepted["files_sha256"][PNG] = digest((frozen / PNG).read_bytes())
    approval.write_text(json.dumps(accepted))
    with pytest.raises(ProjectError, match="do not reproduce the accepted RGB8 PNG"):
        register()
    frozen.rename(tmp_path / "unavailable")
    reopened = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            """import json
import sys
from pathlib import Path
from blackmask.library import load_storage_config
from blackmask.presentations import replay_frozen_presentation

project, config, delivery = sys.argv[1:]
print(json.dumps(replay_frozen_presentation(Path(project), load_storage_config(Path(config)), delivery)))
""",
            str(project),
            str(config_path),
            destination.name,
        ],
        cwd=tmp_path,
        env=dict(os.environ, PYTHONPATH=str(SOURCE_ROOT), HF_HUB_OFFLINE="1"),
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    replayed = json.loads(reopened.stdout)
    assert replayed["verified_rgb8"] and replayed["verified_rgb16"]
    assert read_project(project) == state
    write_placement(project, revision, state["developed_id"], rhash)
    assert read_member_placement(project) == Placement((9, 7), (2, 1), "ordinary")
    operations.accept_revision(project, revision, storage_config=config)
    exported = export_project(
        project, storage_config=config, accept_presentation=True, presentation_name="placed"
    )
    assert exported["mode"] == "saved-placement"
    np.testing.assert_array_equal(read_rgb16(Path(exported["directory"]) / TIFF), canvas)
    np.testing.assert_array_equal(
        np.asarray(Image.open(exported["final_preview"]["path"])), result_rgb8(canvas)
    )
    native = export_project(project, storage_config=config)
    assert native["mode"] == "native"
    assert read_rgb16(Path(native["directory"]) / TIFF).shape == foreground.shape
    write_placement(project, revision, state["developed_id"], rhash, translation_xy=(9, 1))
    assert export_project(project, storage_config=config)["directory"] == native["directory"]
    with pytest.raises(ProjectError, match="clips nonzero native alpha"):
        export_project(project, storage_config=config, accept_presentation=True)
    write_placement(project, revision, state["developed_id"], "0" * 64)
    assert export_project(project, storage_config=config)["directory"] == native["directory"]
    with pytest.raises(ProjectError, match="revision changed"):
        export_project(project, storage_config=config, accept_presentation=True)


def test_placed_render_does_not_require_publication_disk_space(tmp_path, monkeypatch):
    _, config, project = managed(tmp_path)
    revision = generate(project, config)["revision"]

    def disk_full(*args):
        raise OSError("publication reserve not available")

    monkeypatch.setattr(presentations, "check_space", disk_full)
    native, display = presentations.render_placed_result(
        project, revision, Placement((9, 7), (2, 1), "ordinary")
    )
    assert native.shape == display.shape == (7, 9, 3)


def test_adopted_stars_export_uses_only_its_digest_bound_historical_source(tmp_path):
    config_path, _, camera, standalone, base, _, _ = adoption_fixture(tmp_path)
    selected = operations.apply_operation(standalone, stars_request(standalone))["revision"]
    export_project(standalone, revision=selected, draft=True)
    assert operations.inspect_processing_cache(standalone)["blockers"] == []
    config = library.load_storage_config(config_path)
    project = adoption.adopt_photo(
        config,
        camera,
        standalone,
        subject="Retained Stars",
        capture_sha256=digest(camera.read_bytes()),
        revision=base,
        manifest_sha256=digest((standalone / "revisions" / base / "manifest.json").read_bytes()),
    )
    assert operations.inspect_processing_cache(project)["blockers"] == []
    (project / "standalone-source.json").write_text("{}")
    assert operations.inspect_processing_cache(project)["blockers"]


def test_legacy_frozen_stars_and_featured_member_survive_subject_aware_branch(
    tmp_path, monkeypatch
):
    import base64

    from test_library import configuration
    from test_stars_delivery import historical_stars
    from test_stars_lifecycle import V2

    standalone, capture = historical_stars(tmp_path / "legacy", "v12")
    v1 = capture["revision"]
    old = capture["record"]["stars"]
    old_hash = digest((standalone / "revisions" / v1 / "manifest.json").read_bytes())
    config_path, destination = configuration(tmp_path)
    config = library.load_storage_config(config_path)
    library.ensure_library(config)
    camera = destination / "Inbox/source.tif"
    camera.write_bytes((standalone.parent / "source.tif").read_bytes())
    base = adoption.adopt_photo(
        config,
        camera,
        standalone,
        subject="Stars history",
        capture_sha256=digest(camera.read_bytes()),
        revision=v1,
        manifest_sha256=old_hash,
    )
    donor = members.fork_member(
        config,
        base,
        "projects",
        "Legacy",
        revision=v1,
        manifest_sha256=old_hash,
    )
    operations.accept_revision(donor, v1, storage_config=config)
    write_placement(donor, v1, old["developed_id"], old_hash)
    members.set_featured(config, donor)
    featured = jpeg(config, donor).read_bytes()

    frozen = tmp_path / "frozen"
    frozen.mkdir()
    for name, data in capture["frozen"]["files"].items():
        (frozen / name).write_bytes(base64.b64decode(data))
    receipt = frozen / "acceptance.json"
    receipt.write_text(capture["frozen"]["receipt"])
    approval = digest(receipt.read_bytes())
    registered = register_frozen_presentation(
        donor,
        config,
        delivery=frozen,
        receipt=receipt,
        placement=receipt,
        receipt_sha256=approval,
        placement_sha256=approval,
        revision=v1,
        presentation_name="Legacy",
    )
    original = Path(registered["directory"])
    final = Path(registered["final_preview"]["path"])
    approved_preview = final.read_bytes()

    branch = members.fork_member(
        config,
        donor,
        "projects",
        "Glints",
        revision=v1,
        manifest_sha256=old_hash,
    )
    assert read_project(branch)["accepted_revision"] is None
    new = operations.apply_operation(
        branch,
        stars_request(branch, old["settings"]),
        storage_config=config,
    )
    assert new["stars"]["algorithm"] == V2
    assert new["preview"]["status"] == "not_featured"
    assert jpeg(config, donor).read_bytes() == featured and final.read_bytes() == approved_preview
    assert read_project(donor)["accepted_revision"] == v1
    assert presentations.replay_frozen_presentation(donor, config, original.name)["verified_rgb16"]
    with pytest.raises(ProjectError, match="verified pre-Stars checkpoint"):
        presentations._frozen_record(
            branch,
            new["revision"],
            None,
            receipt.read_bytes(),
            receipt.read_bytes(),
        )

    substituted = _json_bytes(
        dict(
            json.loads(receipt.read_bytes()),
            native_revision=new["revision"],
            native_revision_manifest_sha256=new["revision_manifest_sha256"],
        )
    )
    with pytest.raises(ProjectError, match="Frozen Stars controls differ"):
        presentations._frozen_record(branch, new["revision"], None, substituted, substituted)

    placed = read_member_placement(branch)
    assert placed == Placement((9, 7), (2, 1), "ordinary")
    with monkeypatch.context() as guarded:

        def reject(*args, **kwargs):
            assert kwargs["algorithm"] == V2
            raise ProjectError("reject before Stars lock decode")

        def forbidden(*args, **kwargs):
            pytest.fail("decoded Stars lock before saved-placement admission")

        guarded.setattr(presentations, "preflight_series_stars", reject)
        guarded.setattr(presentations, "saved_stars", forbidden)
        with pytest.raises(ProjectError, match="before Stars lock decode"):
            presentations.render_placed_result(branch, new["revision"], placed)

    draft = export_project(branch, revision=new["revision"], draft=True, storage_config=config)
    assert draft["mode"] == "native" and "final_preview" not in draft
    operations.accept_revision(branch, new["revision"], storage_config=config)
    options = {
        "storage_config": config,
        "accept_presentation": True,
        "variants": ("editable",),
        "presentation_name": "Glints placed",
    }
    delivery = export_project(branch, **options)
    assert delivery["mode"] == "saved-placement"
    companion = Path(delivery["editable_companion"]["directory"])
    primary = Path(delivery["directory"])
    record = json.loads((primary / "manifest.json").read_bytes())
    assert record["export_version"] == "requested-result-v13"
    assert json.loads((companion / "manifest.json").read_bytes())["stars"] == new["stars"]
    expected_rgb16, expected_rgb8 = presentations.render_placed_result(
        branch, new["revision"], placed
    )
    np.testing.assert_array_equal(read_rgb16(primary / TIFF), expected_rgb16)
    with Image.open(primary / PNG) as image:
        np.testing.assert_array_equal(np.asarray(image), expected_rgb8)
    np.testing.assert_array_equal(
        read_rgb16(companion / TIFF), read_rgb16(Path(draft["directory"]) / TIFF)
    )
    assert export_project(branch, **options)["reused"]
    assert jpeg(config, donor).read_bytes() == featured and final.read_bytes() == approved_preview
