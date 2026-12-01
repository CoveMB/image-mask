import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from test_effects import fixture_project
from test_export import mode_arguments
from test_operations import request

from blackmask import export, operations
from blackmask.project import ProjectError, _json_bytes, digest


@pytest.mark.parametrize("mode", ["native", "add-margins", "match-series"])
def test_detached_editable_result_finish_and_variants(tmp_path, mode):
    project, _, _ = fixture_project(tmp_path)
    options = {"variants": ("black", "transparent", "editable"), **mode_arguments(mode)}
    before = export.export_project(project, **options)
    material_file = tmp_path / "test tile.png"
    from PIL import Image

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
