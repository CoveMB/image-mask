import base64
import io
import json
import threading
from http.client import HTTPConnection

import pytest
from PIL import Image
from test_background import legacy_project
from test_cloud_project import cloud_request
from test_viewer import http, running

from blackmask import operations, viewer
from blackmask.film_grain import default_film_grain_settings
from blackmask.project import ProjectError
from blackmask.stars_store import read_operation_request
from blackmask.surface_texture import default_surface_texture_settings


def test_cli_finishing_envelope_has_exact_bounded_limit(tmp_path):
    path = tmp_path / "request.json"
    envelope = b'{"kind":"effects","film_grain":{"action":"disable"}}'
    bounded = envelope.ljust(2_000_000)
    path.write_bytes(bounded)
    assert read_operation_request(path) == bounded
    path.write_bytes(bounded + b" ")
    with pytest.raises(ProjectError, match="2000000"):
        read_operation_request(path)


def test_import_draft_token_is_bound_to_owner_and_generation(tmp_path):
    project, _ = legacy_project(tmp_path)
    buffer = io.BytesIO()
    Image.new("L", (2, 3), 88).save(buffer, format="PNG")
    body = {
        "owner": "A" * 34,
        "generation": 1,
        "display_name": "tile.png",
        "png_base64": base64.b64encode(buffer.getvalue()).decode(),
    }
    with running(project) as server:
        route = "/api/surface-material-validate"
        status, raw, _ = http(server, route, "POST", body)
        assert status == 200, raw
        a = json.loads(raw)
        assert (a["width"], a["height"]) == (2, 3)
        assert http(server, route, "POST", dict(body, generation=2, png_base64="bad!"))[0] == 400
        status, raw, _ = http(server, route, "POST", dict(body, generation=3))
        assert status == 200, raw
        b = json.loads(raw)
        assert a["token"] != b["token"]
        assert http(server, route, "POST", body)[0] == 409
        discard = "/api/surface-material-discard"
        status, raw, _ = http(
            server, discard, "POST", {k: a[k] for k in ("owner", "generation", "token")}
        )
        assert status == 200 and not json.loads(raw)["discarded"]
        status, raw, _ = http(
            server, discard, "POST", {k: b[k] for k in ("owner", "generation", "token")}
        )
        assert status == 200 and json.loads(raw)["discarded"]


def test_result_finish_preview_is_read_only_and_rejects_viewer_file_locator(tmp_path):
    project, before = legacy_project(tmp_path)
    with running(project) as server:
        state = server.snapshot()
        row = next(row for row in state["revisions"] if row["revision"] == before["revision"])
        draft = {
            "action": "apply",
            "settings": {
                "enabled": True,
                "amount": 0.5,
                "scale": 1,
                "rotation_degrees": 0,
                "offset_xy_px": [0, 0],
                "target": "background",
                "blend_mode": "screen",
                "tonal_blending": {"shadows": [0, 0], "highlights": [1, 1]},
            },
            "clear_area": {"regions": [], "protection": []},
            "material": {"kind": "builtin", "id": "fine-paper-v1"},
        }
        body = {
            "effect_kind": "surface_texture",
            "draft": draft,
            "revision": row["revision"],
            "revision_manifest_sha256": row["revision_manifest_sha256"],
            "developed_id": state["developed_id"],
            "inputs_digest": state["inputs_digest"],
            "authoring_digest": state["authoring_digest"],
            "crop_xyxy": [0, 0, 6, 4],
            "draft_version": 1,
            "view": "result",
        }
        status, raw, _ = http(server, "/api/result-finish-preview", "POST", body)
        assert status == 200, raw
        result = json.loads(raw)
        assert result["draft_version"] == 1 and result["display_dimensions_wh"] == [6, 4]
        assert server.snapshot()["working_revision"] == before["revision"]
        draft["material"] = {
            "kind": "png-file",
            "path": "/not/a/viewer/input",
            "source_encoded_sha256": "ab" * 32,
        }
        status, raw, _ = http(server, "/api/result-finish-preview", "POST", body)
        assert status == 409 and "viewer" in json.loads(raw)["error"].lower()


def test_result_finish_preview_limits_visible_cloud_and_distinguishes_native_budget(
    tmp_path, monkeypatch
):
    project, _ = legacy_project(tmp_path)
    monkeypatch.setattr(viewer, "_PATTERN_PREVIEW_MAX_BYTES", 16 * 2**20 + 12 * 2**10)
    with running(project) as server:
        validations = []
        validate_revision = server._validated_revision

        def track_validation(revision, developed_id):
            validations.append(revision)
            return validate_revision(revision, developed_id)

        monkeypatch.setattr(server, "_validated_revision", track_validation)

        def preview(crop):
            state = server.snapshot()
            revision = state["working_revision"]
            row = next(row for row in state["revisions"] if row["revision"] == revision)
            validations.clear()
            return http(
                server,
                "/api/result-finish-preview",
                "POST",
                {
                    "effect_kind": "film_grain",
                    "draft": {
                        "action": "apply",
                        "settings": dict(default_film_grain_settings(), enabled=True),
                        "clear_area": {"regions": [], "protection": []},
                    },
                    "revision": revision,
                    "revision_manifest_sha256": row["revision_manifest_sha256"],
                    "developed_id": state["developed_id"],
                    "inputs_digest": state["inputs_digest"],
                    "authoring_digest": state["authoring_digest"],
                    "crop_xyxy": crop,
                    "draft_version": 1,
                    "view": "result",
                },
            )

        assert preview([0, 0, 6, 4])[0] == 200
        operations.apply_operation(project, cloud_request(project))
        status, payload, _ = preview([0, 0, 6, 4])
        assert status == 409 and "smaller crop" in json.loads(payload)["error"], payload
        assert validations == []
        assert preview([0, 0, 2, 2])[0] == 200

        monkeypatch.setattr(viewer, "_PATTERN_PREVIEW_MAX_BYTES", 16 * 2**20 + 8 * 2**10)
        status, payload, _ = preview([0, 0, 1, 1])
        assert status == 409, payload
        assert "even at the smallest crop" in json.loads(payload)["error"]
        assert validations == []
        operations.apply_operation(project, cloud_request(project, disable=True))
        assert preview([0, 0, 1, 1])[0] == 200


def test_busy_and_duplicate_import_length_reject_before_body(tmp_path):
    project, _ = legacy_project(tmp_path)
    with running(project) as server:

        def response_status(*lengths):
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            try:
                connection.putrequest("POST", "/api/surface-material-validate")
                connection.putheader("Origin", server.origin)
                connection.putheader("X-Blackmask-Token", server.token)
                connection.putheader("Content-Type", "application/json")
                for length in lengths:
                    connection.putheader("Content-Length", str(length))
                connection.endheaders()
                return connection.getresponse().status
            finally:
                connection.close()

        assert response_status(500, 500) == 400
        with server.surface_intake_lock:
            assert response_status(500) == 409


def test_queued_surface_apply_keeps_its_frozen_material_after_another_import(tmp_path, monkeypatch):
    project, _ = legacy_project(tmp_path)
    with running(project) as server:

        def material(gray, owner):
            buffer = io.BytesIO()
            Image.new("L", (2, 3), gray).save(buffer, format="PNG")
            status, raw, _ = http(
                server,
                "/api/surface-material-validate",
                "POST",
                {
                    "owner": owner * 34,
                    "generation": 1,
                    "display_name": "tile.png",
                    "png_base64": base64.b64encode(buffer.getvalue()).decode(),
                },
            )
            assert status == 200, raw
            return json.loads(raw)

        chosen = material(23, "A")
        state = server.snapshot()
        revision = state["working_revision"]
        row = next(row for row in state["revisions"] if row["revision"] == revision)
        started, release = threading.Event(), threading.Event()
        execute = server.execute

        def wait_for_second_import(data, **kwargs):
            started.set()
            assert release.wait(5)
            return execute(data, **kwargs)

        monkeypatch.setattr(server, "execute", wait_for_second_import)
        action = {
            "action": "effects",
            "developed_id": state["developed_id"],
            "base_revision": revision,
            "inputs_digest": state["inputs_digest"],
            "authoring_digest": state["authoring_digest"],
            "revision_manifest_sha256": row["revision_manifest_sha256"],
            "draft_version": 1,
            "scope_xyxy": [0, 0, 6, 4],
            "candidate_comparison": True,
            "surface_texture": {
                "action": "apply",
                "settings": dict(default_surface_texture_settings(), enabled=True),
                "clear_area": {"regions": [], "protection": []},
                "material": {
                    "kind": "token",
                    **{
                        key: chosen[key]
                        for key in ("owner", "generation", "token", "canonical_png_sha256")
                    },
                },
            },
        }
        try:
            assert http(server, "/api/action", "POST", action)[0] == 202
            assert started.wait(3)
            other = material(119, "B")
        finally:
            release.set()
        assert chosen["canonical_png_sha256"] != other["canonical_png_sha256"]
        with server.action_lock:
            assert server.action["error"] is None, server.action
            result = server.action["result"]
        saved_revision = project / "revisions" / result["revision"]
        descriptor = json.loads((saved_revision / "surface-texture/material.json").read_bytes())
        assert descriptor["canonical_png_sha256"] == chosen["canonical_png_sha256"]
        assert chosen["token"].encode() not in (saved_revision / "request.json").read_bytes()
