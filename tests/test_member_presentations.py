"""Offline named-member final, gallery ownership and pixel replay contracts."""

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from test_background import background_request, scalar_background, scalar_composite
from test_library import SOURCE_ROOT
from test_library_adoption import adoption_fixture
from test_previews import generate, jpeg, managed, marker
from test_stars_lifecycle import stars_request

from blackmask import adoption, library, members, operations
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
    accepted["files_sha256"][PNG] = digest((frozen / PNG).read_bytes())
    approval.write_text(json.dumps(accepted))
    with pytest.raises((ProjectError, OSError)):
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
    member_placement = {
        "schema_version": 1,
        "kind": "member-placement",
        "output_dimensions_wh": [9, 7],
        "translation_xy": [2, 1],
        "scale": 1.0,
        "rgb8_encoding": "ordinary",
        "developed_id": state["developed_id"],
        "source_revision": revision,
        "revision_manifest_sha256": rhash,
    }
    (project / "member-placement.json").write_text(json.dumps(member_placement))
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
    member_placement["revision_manifest_sha256"] = "0" * 64
    (project / "member-placement.json").write_text(json.dumps(member_placement))
    with pytest.raises(ProjectError, match="revision changed"):
        export_project(project, storage_config=config)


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
