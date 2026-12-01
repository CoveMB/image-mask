import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from PIL import Image
from test_effects import fixture_project
from test_export import mode_arguments
from test_operations import request
from test_result_finish_project import SIZE, finish_request

from blackmask import export, operations
from blackmask.project import ProjectError, _json_bytes, digest

AUTHORED_CLEAR = {
    "regions": [
        {
            "id": "clear",
            "role": "support",
            "shape": "rectangle",
            "xyxy": [1, 1, 3, 3],
            "feather_px": 0,
        }
    ],
    "protection": [],
}


def write_bound_manifest(path, record):
    record["identity_sha256"] = digest(
        _json_bytes(
            {
                key: value
                for key, value in record.items()
                if key not in {"files", "editable_companion", "identity_sha256"}
            }
        )
    )
    path.write_bytes(_json_bytes(record))


@pytest.mark.parametrize("mode", ["native", "add-margins", "match-series"])
def test_detached_editable_result_finish_and_variants(tmp_path, mode):
    project, _, _ = fixture_project(tmp_path)
    options = {"variants": ("black", "transparent", "editable"), **mode_arguments(mode)}
    before = export.export_project(project, **options)
    material_file = tmp_path / "test tile.png"
    Image.fromarray(np.array([[0, 193, 411], [65535, 12000, 1800]], dtype=np.uint16)).save(
        material_file
    )
    change = {
        "action": "apply",
        "settings": {
            "amount": 1.0,
            "enabled": True,
            "blend_mode": "screen",
            "scale": 1.0,
            "rotation_degrees": 0.0,
            "offset_xy_px": [0, 0],
            "target": "entire",
            "tonal_blending": {"shadows": [0, 0], "highlights": [1, 1]},
        },
        "clear_area": {"regions": [], "protection": []},
        "material": {
            "kind": "png-file",
            "path": str(material_file),
            "source_encoded_sha256": digest(material_file.read_bytes()),
        },
    }
    result = operations.apply_operation(
        project,
        request(
            project,
            kind="effects",
            scope_xyxy=[0, 0, 6, 4],
            candidate_comparison=True,
            surface_texture=change,
        ),
    )
    material_file.unlink()
    options.update(revision=result["revision"], draft=True)
    delivery = export.export_project(project, **options)
    assert export.export_project(project, **options)["reused"]
    native = Path(delivery.get("editable_companion", delivery)["directory"])
    primary = Path(delivery["directory"])
    for name in ("black_rgb16.tif", "transparent_RGBA8_VIEW.png"):
        assert (primary / name).read_bytes() == (Path(before["directory"]) / name).read_bytes()
    detached = tmp_path / "detached"
    detached_native = tmp_path / "native"
    shutil.copytree(primary, detached)
    if mode == "native":
        detached_native = detached
    else:
        shutil.copytree(native, detached_native)
    project.rename(tmp_path / "unavailable-project")
    (tmp_path / "source.tif").rename(tmp_path / "unavailable-source.tif")
    replayed = export.replay_result_finish_delivery(detached, native_directory=detached_native)
    np.testing.assert_array_equal(replayed, export.read_rgb16(detached / "result_rgb16.tif"))
    manifest_path = detached / "manifest.json"
    original = manifest_path.read_bytes()
    record = json.loads(original)
    if mode == "native":
        assert "pre-finish RGB16 composition" in (detached / "README.txt").read_text()
        record["result_finish"]["material_dimensions_wh"] = [2, 2]
        error = "material dimensions differ from the bound descriptor"
    elif mode == "match-series":
        record["layout"]["translation_xy"][0] += 1
        error = "layout differs from the frozen request"
    else:
        record["result_finish"]["sampling"]["source_rect_xyxy"][0] += 1
        error = "presentation geometry differs"
    write_bound_manifest(manifest_path, record)
    with pytest.raises(ProjectError, match=error):
        export.replay_result_finish_delivery(detached, native_directory=detached_native)
    manifest_path.write_bytes(original)
    tile = detached_native / "surface_material16.png"
    tile.write_bytes(tile.read_bytes() + b"tampered")
    manifest = detached_native / "manifest.json"
    record = json.loads(manifest.read_bytes())
    record["files"][tile.name].update(sha256=digest(tile.read_bytes()), bytes=tile.stat().st_size)
    manifest.write_bytes(_json_bytes(record))
    with pytest.raises(ProjectError):
        export.replay_result_finish_delivery(detached, native_directory=detached_native)


def test_pattern_mist_and_both_finishes_share_saved_result_and_replay(tmp_path):
    from test_background_pattern_project import pattern_request
    from test_mist_project import EMPTY_AREA, mist_request

    from blackmask.film_grain import default_film_grain_settings
    from blackmask.surface_texture import default_surface_texture_settings

    project, _, _ = fixture_project(tmp_path)
    operations.apply_operation(project, pattern_request(project))
    mist = operations.apply_operation(project, mist_request(project, area=EMPTY_AREA))
    developed_id = mist["developed_id"]
    before = export.render_saved_result(project, mist["revision"], developed_id)
    grain = {
        "action": "apply",
        "settings": dict(default_film_grain_settings(), enabled=True, amount=0.7),
        "clear_area": EMPTY_AREA,
    }
    only_grain = operations.apply_operation(
        project,
        request(
            project,
            kind="effects",
            scope_xyxy=[0, 0, 6, 4],
            candidate_comparison=True,
            film_grain=grain,
        ),
    )
    surface = {
        "action": "apply",
        "settings": dict(default_surface_texture_settings(), enabled=True, amount=0.7),
        "clear_area": EMPTY_AREA,
        "material": {"kind": "builtin", "id": "fine-paper-v1"},
    }
    applied = operations.apply_operation(
        project,
        request(
            project,
            kind="effects",
            scope_xyxy=[0, 0, 6, 4],
            candidate_comparison=True,
            surface_texture=surface,
        ),
    )
    revision = applied["revision"]
    finished = export.render_saved_result(project, revision, developed_id)
    without_surface = export.render_saved_result_with_alpha(
        project, revision, developed_id, surface_texture_off=True
    )[0]
    without_grain = export.render_saved_result_with_alpha(
        project, revision, developed_id, film_grain_off=True
    )[0]
    np.testing.assert_array_equal(
        without_surface, export.render_saved_result(project, only_grain["revision"], developed_id)
    )
    assert np.any(finished != without_surface) and np.any(finished != without_grain)
    np.testing.assert_array_equal(
        before,
        export.render_saved_result_with_alpha(
            project, revision, developed_id, surface_texture_off=True, film_grain_off=True
        )[0],
    )
    output = Path(
        export.export_project(project, revision=revision, draft=True, variants=("editable",))[
            "directory"
        ]
    )
    np.testing.assert_array_equal(export.replay_result_finish_delivery(output), finished)


def test_native_finish_replay_accepts_width_beyond_the_framing_limit(tmp_path):
    width, height = 32769, 4
    source = np.full((height, width, 3), [20000, 30000, 40000], dtype=np.uint16)
    project, _, _ = fixture_project(tmp_path, source=source)
    grain = finish_request(project, "film_grain", scope=(0, 0, width, height))
    revision = operations.apply_operation(project, grain)["revision"]
    delivery = export.export_project(project, revision=revision, draft=True, variants=("editable",))
    folder = Path(delivery["directory"])
    replayed = export.replay_result_finish_delivery(folder)
    assert replayed.shape == (height, width, 3)
    np.testing.assert_array_equal(replayed, export.read_rgb16(folder / "result_rgb16.tif"))


def test_match_series_admits_identity_finish_under_the_native_clear_budget(tmp_path, monkeypatch):
    from blackmask import result_finish_store
    from blackmask.series_framing import SeriesSettings

    width, height = 60, 40
    source = np.full((height, width, 3), 30000, dtype=np.uint16)
    project, _, _ = fixture_project(tmp_path, source=source)
    grain = finish_request(project, "film_grain", scope=(0, 0, width, height))
    grain["film_grain"]["clear_area"] = AUTHORED_CLEAR
    revision = operations.apply_operation(project, grain)["revision"]

    # Enough for native Clear validation, too little for a projected Clear rebuild.
    monkeypatch.setattr(result_finish_store, "_RENDER_BYTES_LIMIT", 850_000)
    delivery = export.export_project(
        project,
        revision=revision,
        draft=True,
        series=SeriesSettings("Identity", width, height, 0, 0).to_dict(),
    )
    assert delivery["settings"]["output_width_px"] == width
    assert delivery["layout"]["scale"] == 1
    assert delivery["layout"]["translation_xy"] == [0, 0]


def test_finished_editable_admission_matches_replay_and_preserves_existing_exports(
    tmp_path, monkeypatch
):
    from blackmask import result_finish_replay, result_finish_store

    width, height = 60, 40
    source = np.full((height, width, 3), 30000, dtype=np.uint16)
    project, _, _ = fixture_project(tmp_path, source=source)
    grain = finish_request(project, "film_grain", scope=(0, 0, width, height))
    revision = operations.apply_operation(project, grain)["revision"]
    options = {"revision": revision, "draft": True}
    existing = export.export_project(project, **options, variants=("editable",))
    folder = Path(existing["directory"])
    np.testing.assert_array_equal(
        export.replay_result_finish_delivery(folder), export.read_rgb16(folder / "result_rgb16.tif")
    )

    # Between the writer-only estimate and the editable replay footprint.
    monkeypatch.setattr(result_finish_store, "_RENDER_BYTES_LIMIT", 720_000)
    monkeypatch.setattr(result_finish_replay, "_RENDER_LIMIT", 720_000)
    assert export.export_project(project, **options, variants=("editable",))["reused"]
    export.export_project(project, **options)
    prior = {path.name for path in (project / "exports").iterdir()}
    with pytest.raises(ProjectError, match="2 GiB"):
        export.export_project(project, **options, variants=("editable", "transparent"))
    assert {path.name for path in (project / "exports").iterdir()} == prior
    with pytest.raises(ProjectError, match="render estimate"):
        export.replay_result_finish_delivery(folder)


def test_placed_finish_replay_uses_identity_budget_and_checks_clear_area(tmp_path, monkeypatch):
    from test_member_presentations import write_placement
    from test_previews import generate, managed

    from blackmask import result_finish_replay

    _, storage, project = managed(tmp_path)
    generated = generate(project, storage)
    revision, developed = generated["revision"], generated["developed_id"]
    manifest = project / "revisions" / revision / "manifest.json"
    write_placement(
        project, revision, developed, digest(manifest.read_bytes()), translation_xy=(0, 0)
    )
    placement_path = project / "member-placement.json"
    placement = json.loads(placement_path.read_bytes())
    placement["output_dimensions_wh"] = list(SIZE)
    placement_path.write_bytes(_json_bytes(placement))

    grain = finish_request(project, "film_grain")
    grain["film_grain"]["clear_area"] = AUTHORED_CLEAR
    applied = operations.apply_operation(project, grain, storage_config=storage)["revision"]
    operations.accept_revision(project, applied, storage_config=storage)
    delivery = export.export_project(
        project, storage_config=storage, accept_presentation=True, variants=("editable",)
    )
    folder = Path(delivery["directory"])
    native = Path(delivery["editable_companion"]["directory"])
    assert delivery["mode"] == "saved-placement"
    estimate = result_finish_replay.finish_resource_bytes

    def budget(*args, projected, **kwargs):
        # Model a placement that can validate its Clear map but cannot afford a projected rebuild.
        if projected:
            return result_finish_replay._RENDER_LIMIT
        return estimate(*args, projected=projected, **kwargs)

    monkeypatch.setattr(result_finish_replay, "finish_resource_bytes", budget)
    replayed = export.replay_result_finish_delivery(folder, native_directory=native)
    np.testing.assert_array_equal(replayed, export.read_rgb16(folder / "result_rgb16.tif"))

    clear_path = native / "film_grain_clear16.png"
    with Image.open(clear_path) as image:
        clear = np.array(image)
    assert clear[1, 1] == 65535
    clear[1, 1] = 0
    Image.fromarray(clear).save(clear_path)
    checksum = digest(clear_path.read_bytes())
    manifest_path = native / "manifest.json"
    record = json.loads(manifest_path.read_bytes())
    record["files"][clear_path.name].update(sha256=checksum, bytes=clear_path.stat().st_size)
    record["result_finish"]["native_operands_sha256"][clear_path.name] = checksum
    grain_record = record["result_finish"]["effects"]["film_grain"]
    grain_record["clear_sha256"] = checksum
    record["effects"]["film_grain"]["record_sha256"] = digest(_json_bytes(grain_record))
    write_bound_manifest(manifest_path, record)
    with pytest.raises(ProjectError, match="Clear map differs from authored area"):
        export.replay_result_finish_delivery(native)


@pytest.mark.parametrize("enabled", [True, False])
def test_extended_stars_and_finish_bind_detached_appearance_operand(tmp_path, enabled):
    from test_stars_lifecycle import appearance_edit, per_star, stars_request
    from test_stars_project import settings

    project, _, _ = fixture_project(tmp_path)
    point = {"id": "warm", "center_xy": [3.5, 1.5], "role": "foreground"}
    adjusted = per_star({"domain": "authored", "id": "warm"}, 125, 72)
    operations.apply_operation(
        project, appearance_edit(project, dict(settings(), star_count=0), [point], [adjusted])
    )
    if not enabled:
        operations.apply_operation(project, stars_request(project, disable=True))
    finished = operations.apply_operation(project, finish_request(project, "film_grain"))[
        "revision"
    ]
    delivery = export.export_project(project, revision=finished, draft=True, variants=("editable",))
    path = Path(delivery["directory"])
    expected = export.read_rgb16(path / "result_rgb16.tif")
    np.testing.assert_array_equal(export.replay_result_finish_delivery(path), expected)
    manifest = path / "manifest.json"
    record = json.loads(manifest.read_bytes())
    assert record["export_version"] == "result-finish-v1"
    assert record["encoding"]["stars_appearance"] == record["stars"]["appearance_profile"]
    assert record["stars"]["settings"]["enabled"] is enabled
    write_bound_manifest(manifest, dict(record, encoding=[]))
    with pytest.raises(ProjectError, match="encoding"):
        export.replay_result_finish_delivery(path)
    record["stars"]["settings"]["appearance"]["overrides"][0]["warmth_percent"] = 30
    record["effects"]["stars"]["record_sha256"] = digest(_json_bytes(record["stars"]))
    write_bound_manifest(manifest, record)
    with pytest.raises(ProjectError, match="Stars.*(settings|operand)"):
        export.replay_result_finish_delivery(path)


def test_authored_stars_and_finish_use_one_editable_replay(tmp_path):
    from test_framing import margins
    from test_member_presentations import write_placement
    from test_stars_lifecycle import stars_edit
    from test_stars_project import settings

    project, _, base = fixture_project(tmp_path)
    developed, revision = base["developed_id"], base["revision"]
    revision_hash = digest((project / "revisions" / revision / "manifest.json").read_bytes())
    write_placement(project, revision, developed, revision_hash)
    view = digest(_json_bytes(json.loads((project / "member-placement.json").read_bytes())))
    point = {"id": "near-edge", "center_xy": [-0.003, 1.5], "role": "background"}
    operations.apply_operation(
        project, stars_edit(project, dict(settings(), star_count=0, amount=1), [point], view=view)
    )
    finished = operations.apply_operation(project, finish_request(project, "film_grain"))[
        "revision"
    ]
    options = {"revision": finished, "draft": True, "variants": ("editable",)}
    delivery = export.export_project(project, **options, framing=margins(2, 1, 1, 2))
    folder = Path(delivery["directory"])
    companion = Path(delivery["editable_companion"]["directory"])
    notes = (companion / "README.txt").read_text()
    assert "replay_result_finish_delivery" in notes and "BEGIN PYTHON REPLAY" not in notes
    expected = export.read_rgb16(folder / "result_rgb16.tif")
    assert (expected[2, 1] > 0).all()
    np.testing.assert_array_equal(
        export.replay_result_finish_delivery(folder, native_directory=companion), expected
    )
