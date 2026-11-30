"""Rim Light at normal viewer, comparison and foreground lock boundaries."""

import json
import sys
from http.client import HTTPConnection
from pathlib import Path

import numpy as np
import pytest
from test_background_pattern_viewer import png_pixels
from test_edge_refinement import edge_request, preview_pixels
from test_effects import fixture_project
from test_matte_operations import StubSession, approve, run_matte
from test_operations import edits, request
from test_repair_operations import repair_guides, repair_request, run_repair
from test_rim_light_project import AREA, SETTINGS, applied_rim, rim_request
from test_stars_lifecycle import viewer_action
from test_viewer import http, perform, running

from blackmask import operations
from blackmask.export import saved_layers
from blackmask.project import ProjectError, _json_bytes, read_project
from blackmask.review import review_panels


def test_rim_snapshot_compare_receipt_and_history(tmp_path):
    project, _, original = fixture_project(tmp_path)
    base, developed_id = original["revision"], original["developed_id"]
    with running(project) as server:
        state = server.snapshot()
        row = next(row for row in state["revisions"] if row["revision"] == base)
        assert state["rim_defaults"]["enabled"] is False
        assert row["rim_light"] is None and row["rim_area"] is None
        action = viewer_action(project, rim_request(project, candidate=False))
        assert http(server, "/api/action", "POST", action)[0] == 202
        with server.action_lock:
            assert server.action["error"] is None
            receipt = server.action["result"]
        revision = receipt["revision"]
        saved = server.snapshot()
        after = next(row for row in saved["revisions"] if row["revision"] == revision)
        assert receipt["base_manifest_sha256"] == row["revision_manifest_sha256"]
        assert receipt["revision_manifest_sha256"] == after["revision_manifest_sha256"]
        assert receipt["inputs_digest"] == saved["inputs_digest"]
        assert receipt["rim_light"] == after["rim_light"]
        assert receipt["rim_area"] == after["rim_area"] == AREA
        assert after["alpha_sha256"] == receipt["rim_light"]["alpha_sha256"]
        assert after["hard_protection_sha256"] == receipt["rim_light"]["protection_sha256"]
        assert read_project(project)["accepted_revision"] == base
        for panel in ("result", "black", "gray", "white"):
            path = f"/image/{panel}/{revision}/1,0,6,4"
            on, off = (png_pixels(server.image(path + suffix)) for suffix in ("", "/rim-off"))
            assert np.any(on[:, -1] != off[:, -1])
            np.testing.assert_array_equal(on[:, :-1], off[:, :-1])
            np.testing.assert_array_equal(
                off, png_pixels(server.image(path.replace(revision, base)))
            )
        for panel, identity in (("source", developed_id), ("alpha", revision)):
            path = f"/image/{panel}/{identity}/1,0,6,4"
            assert server.image(path) == server.image(path + "/rim-off")
        with pytest.raises(ProjectError, match="candidate"):
            server.execute(viewer_action(project, rim_request(project, candidate=False)))
        assert server.snapshot() == saved
    with running(project) as server:
        history = next(row for row in server.snapshot()["revisions"] if row["revision"] == revision)
        assert history == after


def test_rim_raw_cli_and_http_limits(tmp_path, monkeypatch, capsys):
    from blackmask.cli import main

    project, _, _ = fixture_project(tmp_path)
    operation = rim_request(project, disable=True)
    request_path = tmp_path / "rim.json"
    monkeypatch.setattr(
        sys, "argv", ["blackmask", "run", str(project), "--request", str(request_path)]
    )
    request_path.write_bytes(_json_bytes(operation).ljust(65_536, b" "))
    assert main() == 0
    assert json.loads(capsys.readouterr().out)["reused"]
    request_path.write_bytes(_json_bytes(operation).ljust(65_537, b" "))
    assert main() != 0
    assert "65536" in capsys.readouterr().err
    request_path.write_bytes(
        _json_bytes(operation).replace(
            b'"action":"disable"', b'"action":"disable","action":"disable"'
        )
    )
    assert main() != 0
    assert "Duplicate Rim Light" in capsys.readouterr().err
    with running(project) as server:
        action = _json_bytes(viewer_action(project, operation))
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        try:
            for body, expected_status in (
                (action.ljust(65_536, b" "), 202),
                (action.ljust(65_537, b" "), 400),
                (
                    action.replace(b'"action":"disable"', b'"action":"disable","action":"disable"'),
                    400,
                ),
            ):
                connection.request(
                    "POST",
                    "/api/action",
                    body,
                    {
                        "Host": f"127.0.0.1:{server.server_port}",
                        "Origin": server.origin,
                        "Content-Type": "application/json",
                        "X-Blackmask-Token": server.token,
                    },
                )
                response = connection.getresponse()
                payload = response.read()
                assert response.status == expected_status, payload
        finally:
            connection.close()


def test_oversized_escaped_rim_cli_key_avoids_unbounded_read(tmp_path, monkeypatch, capsys):
    from blackmask.cli import main

    project, _, _ = fixture_project(tmp_path)
    path = tmp_path / "oversized.json"
    path.write_bytes(b'{"notes":"' + b"x" * 131_072 + b'","rim_\\u006cight":{"action":"disable"}}')
    monkeypatch.setattr(sys, "argv", ["blackmask", "run", str(project), "--request", str(path)])
    original = Path.read_bytes

    def read_bytes(source):
        if source == path:
            raise AssertionError("Oversized Rim request entered the unbounded CLI reader")
        return original(source)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert main() == 1
    assert "Rim Light JSON exceeds 65536 bytes" in capsys.readouterr().err


def test_rim_snapshot_only_sends_working_strokes(tmp_path):
    project, _, _, first = applied_rim(tmp_path)
    second = operations.apply_operation(
        project, rim_request(project, settings=dict(SETTINGS, amount=0.4))
    )
    with running(project) as server:
        snapshot = server.snapshot()
    saved = {row["revision"]: row for row in snapshot["revisions"]}
    assert saved[first["revision"]]["rim_light"] == first["rim_light"]
    assert saved[first["revision"]]["rim_area"] is None
    assert saved[second["revision"]]["rim_light"] == second["rim_light"]
    assert saved[second["revision"]]["rim_area"] == AREA


@pytest.mark.parametrize(("other_effects", "repair"), [(False, False), (True, False), (True, True)])
def test_repair_captures_selected_rim_once(tmp_path, other_effects, repair):
    if other_effects:
        from test_shadow_fade import fade_request
        from test_texture_project import texture_fixture, texture_request

        project, _, base = texture_fixture(tmp_path)
        operations.apply_operation(project, texture_request(project))
        operations.apply_operation(project, fade_request(project, amount=0.25, preserve=0))
        applied = operations.apply_operation(project, rim_request(project))
    else:
        project, _, base, applied = applied_rim(tmp_path)
    revision, developed_id = applied["revision"], base["developed_id"]
    before, alpha, _ = saved_layers(project, revision, developed_id)
    pre_rim, _, _ = saved_layers(project, revision, developed_id, rim_off=True)
    assert np.any(before[1, 5] != pre_rim[1, 5])
    changes = [
        {
            "id": "selected-rim-rgb",
            "role": "lock",
            "shape": "rectangle",
            "xyxy": [5, 1, 6, 2],
            "revision": revision,
        }
    ]
    if repair:
        changes.append(
            {
                "id": "repair",
                "role": "support",
                "shape": "rectangle",
                "xyxy": [4, 0, 6, 4],
                "feather_px": 0,
            }
        )
    guide_edits = edits(project, changes)
    prepared = operations.apply_operation(project, request(project, guide_edits_file=guide_edits))
    approve(project, prepared)
    if repair:
        changed = run_repair(project, repair_request(project, prepared, [0, 0, 6, 4], [4, 0, 6, 4]))
    else:
        changed = run_matte(project)
    assert changed["rim_light"]["stale"] is True
    result, _, _ = saved_layers(project, changed["revision"], developed_id, effects_off=True)
    np.testing.assert_array_equal(result[1, 5], before[1, 5])
    assert np.any(result[1, 5] != pre_rim[1, 5])

    rebuilt = operations.apply_operation(project, rim_request(project, settings=SETTINGS))
    assert rebuilt["rim_light"]["stale"] is False
    for selectors in ({}, {"rim_off": True}, {"effects_off": True}):
        pixels, rebuilt_alpha, _ = saved_layers(
            project, rebuilt["revision"], developed_id, **selectors
        )
        np.testing.assert_array_equal(pixels[1, 5], before[1, 5])
        np.testing.assert_array_equal(rebuilt_alpha, alpha)
    on, _, _ = saved_layers(project, rebuilt["revision"], developed_id)
    off, _, _ = saved_layers(project, rebuilt["revision"], developed_id, rim_off=True)
    assert np.any(on[2, 5] != off[2, 5])


@pytest.mark.parametrize("level,stale", [(0.25, []), (0.75, ["Rim Light"])])
def test_edge_preview_keeps_base_pixels_and_reports_rim_only_potential_staleness(
    tmp_path,
    monkeypatch,
    level,
    stale,
):
    project, source, base, applied = applied_rim(tmp_path)
    developed_id = base["developed_id"]
    selected, alpha, _ = saved_layers(project, applied["revision"], developed_id)
    original, _, _ = saved_layers(project, base["revision"], developed_id, effects_off=True)
    assert np.any(selected[:, 5] != original[:, 5])
    repair_guides(project, [0, 0, 6, 4])
    state_path = project / "state.json"
    state_bytes = state_path.read_bytes()
    revision_paths = set((project / "revisions").iterdir())

    class Prediction(StubSession):
        def predict(self, rgb, trimap, device):
            return np.full(trimap.shape, level), {}

    monkeypatch.setattr(operations, "VitMatteSession", Prediction)
    with running(project) as server:
        server.model_cache = Path("explicit-synthetic-test-model")
        preview = perform(server, "edge-preview", **edge_request(server, crop=(0, 0, 6, 4)))
        assert preview["stale_effects"] == stale
        assert bool(preview["changed_pixels"]) == bool(stale)
        x0, y0, x1, y1 = preview["crop_xyxy"]
        assert x1 == 6  # The lit border is actually included in this evidence.
        crop = np.s_[y0:y1, x0:x1]
        _, provisional = server.edge_preview
        np.testing.assert_array_equal(provisional.before, alpha[crop])
        for side, plane in (("before", provisional.before), ("candidate", provisional.merged)):
            expected = review_panels(source[crop], original[crop], plane)
            for panel in ("black", "gray", "white"):
                np.testing.assert_array_equal(
                    preview_pixels(server, preview, side, panel), expected[panel]
                )
    assert state_path.read_bytes() == state_bytes
    assert set((project / "revisions").iterdir()) == revision_paths
