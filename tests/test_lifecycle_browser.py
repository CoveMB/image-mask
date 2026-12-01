"""Real Chrome controls supplement the existing storage/reconstruction journey."""

import importlib.metadata
import json
import os
import re
import socket
import uuid
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path

import numpy as np
import pytest
import tifffile
from PIL import Image
from storage_journey_process import process_environment, running_process
from test_cache_management import inventory
from test_ingest import saved_raster
from test_library_storage_journey import assert_editable_native, imported_project

from blackmask.project import project_lock, read_project

pytestmark = pytest.mark.browser


def alpha(project, revision):
    with Image.open(saved_raster(project / f"revisions/{revision}/base_alpha16.png")) as image:
        return np.array(image)


def foreground(project, revision):
    return tifffile.imread(saved_raster(project / f"revisions/{revision}/foreground_rgb16.tif"))


def ready(page):
    from playwright.sync_api import expect

    # Use visible readiness without bypassing the shipped Content Security Policy.
    expect(page.locator("#shadingStatus")).to_have_text(
        re.compile(r"^(Viewed rev-\d+|Source RGB8|Alpha8).*"), timeout=10000
    )


def submit(page, control, action, *, keyboard=False, error=None):
    from playwright.sync_api import expect

    if action == "prepare":
        page.locator("#panel").select_option("source")
        ready(page)
    with page.expect_response(lambda response: response.url.endswith("/api/action")) as response:
        if keyboard:
            page.locator(control).press("Enter")
        else:
            page.locator(control).click()
    assert response.value.status == 202, response.value.text()
    submitted = response.value.request.timing
    acknowledged_at = submitted["startTime"] + submitted["responseStart"]

    def completed_action(state_response):
        # A poll already in flight can report the previous action with the same name.
        if (
            not state_response.url.endswith("/api/state")
            or state_response.request.timing["startTime"] < acknowledged_at
        ):
            return False
        state_action = state_response.json()["action"]
        return state_action.get("name") == action and not state_action["running"]

    completed = page.wait_for_event(
        "response",
        predicate=completed_action,
        timeout=60000,
    ).json()
    expect(page.locator("#matte")).to_be_enabled()
    if error:
        expect(page.locator("#message")).to_contain_text(error)
        assert error in completed["action"]["error"]
    else:
        assert completed["action"]["error"] is None, completed["action"]
        expect(page.locator("#message")).to_have_text("")
        expect(page.locator("#status")).to_contain_text(
            "working " + (completed["working_revision"] or "none")
        )
        ready(page)
    return completed["action"]["result"]


def guide(page, role, coordinates, *, shape="rectangle", revision=None):
    page.locator("#role").select_option(role)
    page.locator("#shape").select_option(shape)
    if revision:
        page.locator("#lockRevision").select_option(revision)
    page.locator("#geometry").fill(coordinates)
    page.locator("#geometry").press("Tab")
    page.keyboard.press("Enter")


@contextmanager
def browser_session(playwright, server, workspace, name, receipt):
    from playwright.sync_api import expect

    environment = process_environment(workspace)
    environment["TMPDIR"] = os.environ["TMPDIR"]
    environment["MAC_CHROMIUM_TMPDIR"] = os.environ["MAC_CHROMIUM_TMPDIR"]
    with playwright.chromium.launch_persistent_context(
        str(workspace / f"profile-{name}"),
        channel="chrome",
        headless=True,
        # macOS cannot nest sandbox profiles. This synthetic-only lane uses the
        # enclosing OS sandbox after its negative controls pass, by explicit approval.
        chromium_sandbox=False,
        timeout=30000,
        viewport={"width": 1280, "height": 960},
        downloads_path=str(workspace / "downloads"),
        env=environment,
        service_workers="block",
    ) as context:
        from playwright.sync_api import Error

        probe = context.new_page()
        with pytest.raises(Error, match="ERR_ACCESS_DENIED"):
            probe.goto("http://198.51.100.1/", timeout=10000)
        probe.close()
        receipt["browser_external_network_denied"] = True
        receipt["browser_version"] = context.browser.version
        receipt.setdefault("application_pids", []).append(server.pid)
        context.tracing.start(screenshots=True, snapshots=True)
        failures = []
        page = context.new_page()
        page.on("pageerror", lambda error: failures.append(str(error)))
        try:
            page.goto(server.origin + "/#" + server.token)
            expect(page.locator("#status")).to_contain_text("working")
            # Preparation has no complete Result; Source remains available.
            page.locator("#panel").select_option("source")
            ready(page)
            yield page
            assert failures == [], failures
        finally:
            page.screenshot(path=str(workspace / f"{name}.png"), full_page=True)
            context.tracing.stop(path=str(workspace / f"{name}-trace.zip"))


def require_browser_lane():
    if os.environ.get("BLACKMASK_BROWSER") != "1":
        pytest.skip("Real browser evidence not selected; use tests/run_browser.py after setup")
    missing_variables = [
        name for name in ("TMPDIR", "MAC_CHROMIUM_TMPDIR") if not os.environ.get(name)
    ]
    if missing_variables:
        pytest.fail(
            "Missing browser runner environment: "
            + ", ".join(missing_variables)
            + ". Use tests/run_browser.py.",
            pytrace=False,
        )
    with socket.socket() as connection:
        connection.settimeout(1)
        with pytest.raises(PermissionError):
            connection.connect(("198.51.100.1", 443))
    outside = Path("/private/tmp") / ("im-browser-denied-" + uuid.uuid4().hex)
    with pytest.raises(PermissionError):
        outside.write_bytes(b"must be denied")


def test_browser_background_pattern_keyboard_generation_preview_and_reopen(tmp_path):
    require_browser_lane()
    from playwright.sync_api import expect, sync_playwright

    config_file, _, project, _ = imported_project(tmp_path)
    receipt = {}
    with (
        sync_playwright() as playwright,
        running_process(project, config_file, tmp_path) as server,
        browser_session(playwright, server, tmp_path, "pattern", receipt) as page,
    ):
        base = submit(page, "#matte", "matte")["revision"]
        page.locator("#photoReviewed").check()
        submit(page, "#accept", "accept")
        page.locator("#panel").select_option("result")
        ready(page)
        page.locator("#patternAddWave").press("Enter")
        page.locator("#patternCenterX").fill("31.125")
        page.locator("#patternAddOval").press("Enter")
        page.locator("#patternCenterY").fill("17.5")
        page.locator("#patternTone1").fill("#090A0B")
        page.locator("#patternStrength").fill("23.625")
        page.locator("#patternIrregularity").fill("62.5")
        page.locator("#patternReverse").check()
        page.locator("#patternStyle").select_option("abstract")
        page.locator("#patternGenerate").press("Enter")
        expect(page.locator("#patternSeed")).to_contain_text("Proposed seed")
        seed = int(page.locator("#patternSeed").inner_text().split()[-1])
        page.locator("#patternNext").press("Enter")
        expect(page.locator("#patternSeed")).to_have_text(f"Proposed seed {(seed + 1) % 2**32}")
        page.locator("#patternCancel").press("Enter")
        expect(page.locator("#patternCenterY")).to_have_value("17.5")
        page.locator("#patternGenerate").press("Enter")
        expect(page.locator("#patternUse")).to_be_visible()
        page.locator("#patternNext").press("Enter")
        next_seed = (seed + 1) % 2**32
        expect(page.locator("#patternSeed")).to_have_text(f"Proposed seed {next_seed}")
        page.locator("#patternUse").press("Enter")
        expect(page.locator("#patternShapeToneControl")).to_be_hidden()
        page.locator("#patternCenterX").fill("29.375")
        page.locator("#patternRadiusX").fill("74.125")
        page.locator("#patternAddWave").press("Enter")
        expect(page.locator("#patternShapeToneControl")).to_be_visible()
        page.locator("#patternEnabled").check()
        page.locator("#patternPreview").press("Enter")
        expect(page.locator("#patternPreviewImage")).to_be_visible()
        page.wait_for_function("document.getElementById('patternPreviewImage').naturalWidth === 96")
        applied = submit(page, "#patternApply", "effects", keyboard=True)
        revision = applied["revision"]
        settings = applied["background_pattern"]["settings"]
        assert settings["generator"] == {"version": 1, "style": "abstract", "seed": next_seed}
        assert settings["shapes"][0]["center_xy"][0] == 29.375
        assert settings["shapes"][0]["type"] == "contour"
        assert settings["shapes"][0]["radii_xy"][0] == 74.125
        assert settings["shapes"][1]["type"] == "wave"
        assert settings["strength"] == 0.23625
        assert settings["irregularity"] == 0.625
        np.testing.assert_array_equal(alpha(project, base), alpha(project, revision))
        with page.expect_response(
            lambda response: response.url.endswith("/background-pattern-off")
        ) as comparison:
            page.locator("#patternCompare").check()
        assert comparison.value.status == 200
        page.reload()
        ready(page)
        expect(page.locator("#patternCenterX")).to_have_value("29.375")
        expect(page.locator("#patternStrength")).to_have_value("23.625")
        expect(page.locator("#patternIrregularity")).to_have_value("62.5")
        expect(page.locator("#patternStyle")).to_have_value("abstract")
        expect(page.locator("#patternStatus")).to_contain_text("Saved pattern ON")

        submit(page, "#prepare", "prepare")
        expect(page.locator("#patternGenerate")).to_be_disabled()
        page.locator("#viewRevision").select_option(revision)
        page.locator("#panel").select_option("result")
        expect(page.locator("#patternCompare")).to_be_enabled()
        with page.expect_response(
            lambda response: response.url.endswith("/background-pattern-off")
        ) as comparison:
            page.locator("#patternCompare").check()
        assert comparison.value.status == 200


def test_browser_cloud_colour_geometry_compare_and_reopen(tmp_path):
    require_browser_lane()
    from playwright.sync_api import expect, sync_playwright

    from blackmask.export import render_saved_result

    config_file, _, project, _ = imported_project(tmp_path)
    receipt = {}
    with sync_playwright() as playwright:
        with (
            running_process(project, config_file, tmp_path) as server,
            browser_session(playwright, server, tmp_path, "cloud", receipt) as page,
        ):
            base = submit(page, "#matte", "matte")["revision"]
            page.locator("#photoReviewed").check()
            submit(page, "#accept", "accept")
            page.locator("#panel").select_option("result")
            ready(page)
            expect(page.locator("#cloudEnabled")).not_to_be_checked()
            expect(page.locator("#cloudColor")).to_have_value("#282828")
            page.locator("#cloudColor").fill("#6c7884")
            hex_input = page.locator("#cloudHex")
            expect(hex_input).to_have_value("#6C7884")
            hex_input.fill("")
            hex_input.press_sequentially("#3a4B")
            expect(page.locator("#cloudApply")).to_be_disabled()
            expect(page.locator("#cloudValidation")).to_contain_text("six-digit #RRGGBB")
            hex_input.press_sequentially("5c")
            expect(page.locator("#cloudColor")).to_have_value("#3a4b5c")

            page.get_by_text("Cloud shape and light", exact=True).click()
            page.locator("#native").click()
            page.locator("#cloudPlaceCentre").press("Enter")
            canvas = page.locator("#canvas").bounding_box()
            assert canvas is not None
            page.mouse.click(
                canvas["x"] + canvas["width"] / 2 - 19, canvas["y"] + canvas["height"] / 2 - 14
            )
            centre = [
                float(page.locator("#cloudCenter" + axis).input_value()) for axis in ("X", "Y")
            ]
            assert centre == pytest.approx([29, 18], abs=0.6)
            page.get_by_text("Clear focal area", exact=True).click()
            page.locator("#cloudFocusEnabled").check()
            page.locator("#cloudFocusX").fill("55.25")
            page.locator("#cloudFocusRadiusX").fill("9.125")
            page.get_by_text("Cloud coverage and clear shapes", exact=True).click()
            page.locator("#cloudRectangle").fill("2,2,94,62")
            page.locator("#cloudAddRectangle").press("Enter")
            expect(page.locator("#cloudRegions option")).to_contain_text("Coverage · Rectangle")
            page.locator("#cloudAmount").fill("46.25")
            page.locator("#cloudEnabled").check()
            expect(page.locator("#cloudDraftStatus")).to_contain_text("Unapplied changes")
            applied = submit(page, "#cloudApply", "effects", keyboard=True)
            saved = applied["cloud"]["settings"]
            assert saved["tint_srgb"] == "#3A4B5C"
            assert saved["amount"] == 0.4625
            assert saved["center_xy"] == centre
            np.testing.assert_array_equal(alpha(project, applied["revision"]), alpha(project, base))
            with page.expect_response(
                lambda response: (
                    f"/image/result/{applied['revision']}/" in response.url
                    and response.url.endswith("/cloud-off")
                )
            ) as comparison:
                page.locator("#cloudCompare").check()
            assert comparison.value.status == 200
            expect(page.locator("#viewRevision")).to_have_value(applied["revision"])
            expect(page.locator("#cloudSavedStatus")).to_contain_text("Saved Cloud ON")
            expect(hex_input).to_have_value("#3A4B5C")
            off = submit(page, "#cloudDisable", "effects", keyboard=True)
            assert off["cloud"]["settings"] == dict(saved, enabled=False)
            expect(page.locator("#cloudCompare")).not_to_be_checked()
            page.locator("#cloudEnabled").check()
            page.locator("#cloudCandidate").check()
            restored = submit(page, "#cloudApply", "effects", keyboard=True)
            assert restored["cloud"] == applied["cloud"]

        with (
            running_process(project, config_file, tmp_path) as server,
            browser_session(playwright, server, tmp_path, "cloud-reopen", receipt) as page,
        ):
            expect(page.locator("#cloudSavedStatus")).to_contain_text("Saved Cloud ON")
            expect(page.locator("#cloudHex")).to_have_value("#3A4B5C")
            expect(page.locator("#cloudAmount")).to_have_value("46.25")
            expect(page.locator("#cloudFocusRadiusX")).to_have_value("9.125")
            expect(page.locator("#cloudRegions option")).to_contain_text("2, 2, 94, 62")
            page.locator("#panel").select_option("result")
            ready(page)
            page.locator("#exportEditable").check()
            exported = submit(page, "#exportDraft", "export")
            manifest = json.loads(Path(exported["manifest_file"]).read_bytes())
            assert manifest["cloud"] == restored["cloud"]
            assert manifest["revision"] == restored["revision"]
            developed_id = read_project(project)["developed_id"]
            pixels = tifffile.imread(Path(exported["directory"]) / "result_rgb16.tif")
            np.testing.assert_array_equal(
                pixels, render_saved_result(project, restored["revision"], developed_id)
            )
            assert np.any(pixels != render_saved_result(project, base, developed_id))
            assert read_project(project)["accepted_revision"] == base


def test_browser_controls_restart_and_offline_recovery(tmp_path):
    require_browser_lane()
    # Explicit browser runs fail, rather than skip, if setup or isolation is missing.
    from playwright.sync_api import expect, sync_playwright

    config_file, _config, project, pixels = imported_project(tmp_path)
    originals = inventory(project.parent / "original")
    source_assets = inventory(project / "assets")
    receipt = {
        "playwright_version": importlib.metadata.version("playwright"),
        "native_network_denied": True,
        "native_outside_write_denied": True,
    }
    try:
        with sync_playwright() as playwright:
            with (
                running_process(project, config_file, tmp_path) as server,
                browser_session(playwright, server, tmp_path, "initial", receipt) as page,
            ):
                first = submit(page, "#matte", "matte")["revision"]
                initial_alpha = alpha(project, first)
                assert np.all(initial_alpha[:, :8] == 0)
                assert np.all(initial_alpha[:, 88:] == 65535)
                assert initial_alpha[20, 30] == 32768
                page.locator("#crop").fill("10,8,50,40")
                page.locator("#cropApply").click()
                ready(page)
                page.locator("#native").click()
                page.locator("#canvas").focus()
                page.keyboard.press("+")
                page.keyboard.press("ArrowRight")
                page.keyboard.press("ArrowLeft")
                # 1:1 then one '+' gives 1.25 display pixels/native pixel.
                # Independent expected point (27,23) in the nonzero native crop.
                page.locator("#role").select_option("foreground")
                page.locator("#shape").select_option("point")
                canvas = page.locator("#canvas")
                canvas.scroll_into_view_if_needed()
                box = canvas.bounding_box()
                page.mouse.click(
                    box["x"] + box["width"] / 2 + (27.5 - 30) * 1.25,
                    box["y"] + box["height"] / 2 + (23.5 - 24) * 1.25,
                )
                guide(page, "background", "24,16,26,18")
                page.locator("#feather").fill("2")
                guide(page, "support", "20,10,40,30")
                guide(page, "lock", "30,20,31,21", revision=first)
                submit(page, "#save", "save", keyboard=True)
                page.locator("#scope").fill("20,10,40,30")
                page.locator("#context").fill("16,6,44,34")
                submit(page, "#prepare", "prepare")
                prepared = read_project(project)["working_revision"]
                assert np.array_equal(alpha(project, prepared), initial_alpha)
                guides = json.loads((project / "guides.json").read_bytes())["regions"]
                assert any(
                    item.get("xy") == [27, 23] and item["role"] == "foreground" for item in guides
                )
                assert any(
                    item.get("xyxy") == [24, 16, 26, 18] and item["role"] == "background"
                    for item in guides
                )
                assert any(
                    item["role"] == "support"
                    and item.get("xyxy") == [20, 10, 40, 30]
                    and item.get("feather_px") == 2
                    for item in guides
                )
                assert any(
                    item["role"] == "lock"
                    and item.get("xyxy") == [30, 20, 31, 21]
                    and item.get("revision") == first
                    for item in guides
                )
                with (
                    Image.open(
                        saved_raster(project / f"revisions/{prepared}/supports/support16.png")
                    ) as support_image,
                    Image.open(
                        saved_raster(project / f"revisions/{prepared}/supports/protection.png")
                    ) as protection_image,
                    Image.open(
                        saved_raster(project / f"revisions/{prepared}/supports/lock_values16.png")
                    ) as values_image,
                ):
                    support = np.array(support_image)
                    protection = np.array(protection_image)
                    assert support[23, 27] == 65535 and support[9, 19] == 0
                    assert np.any((support > 0) & (support < 65535))
                    assert protection[20, 30] == 255 and np.count_nonzero(protection) == 1
                    assert np.array(values_image)[20, 30] == 32768
                page.locator("#reason").fill("Synthetic browser preservation check")
                page.locator("#policy").select_option("replace")
                c = submit(page, "#repair", "repair")["revision"]
                repaired_alpha = alpha(project, c)
                assert np.all(repaired_alpha[16:18, 24:26] == 0)
                assert repaired_alpha[20, 30] == 32768
                assert repaired_alpha[23, 27] == 65535
                outside_scope = np.ones((64, 96), dtype=bool)
                outside_scope[10:30, 20:40] = False
                np.testing.assert_array_equal(
                    repaired_alpha[outside_scope], initial_alpha[outside_scope]
                )
                np.testing.assert_array_equal(foreground(project, c), pixels)

                page.locator("#panel").select_option("result")
                ready(page)
                page.locator("#shadingWidth").fill("3")
                page.locator("#shadingDirection").fill("90")
                page.locator("#shadingOpacity").fill("0.12")
                page.locator("#shadingScope").fill("20,10,40,30")
                page.locator("#shadingCandidate").check()
                a = submit(page, "#shadingApply", "effects")["revision"]
                page.locator("#photoReviewed").check()  # Synthetic control test only.
                submit(page, "#accept", "accept")
                accepted = inventory(project / "revisions" / a)
                page.locator("#exportEditable").check()
                accepted_export = submit(page, "#exportAccepted", "export")
                accepted_files = inventory(Path(accepted_export["directory"]))
                page.locator("#shadingOpacity").fill("0.24")
                b = submit(page, "#shadingOpacityApply", "effects")["revision"]
                draft_export = submit(page, "#exportDraft", "export")
                for result, revision, opacity in (
                    (accepted_export, a, 0.12),
                    (draft_export, b, 0.24),
                ):
                    manifest = json.loads(Path(result["manifest_file"]).read_bytes())
                    assert manifest["revision"] == revision
                    revision_root = project / "revisions" / revision
                    with Image.open(saved_raster(revision_root / "shadow_weight16.png")) as image:
                        weight = np.array(image)
                    background = tifffile.imread(
                        saved_raster(revision_root / "background/background_rgb16.tif")
                    )
                    expected = np.rint(
                        pixels.astype(float)
                        * (repaired_alpha.astype(float) / 65535)[..., None]
                        * (1 - opacity * weight.astype(float) / 65535)[..., None]
                        + background.astype(float)
                        * (1 - repaired_alpha.astype(float) / 65535)[..., None]
                    ).astype(np.uint16)
                    assert np.any(weight > 0) and weight[20, 30] == 0
                    assert_editable_native(
                        Path(result["directory"]),
                        pixels,
                        repaired_alpha,
                        weight,
                        background,
                        expected,
                        expected_opacity=opacity,
                    )
                assert not np.array_equal(
                    tifffile.imread(Path(accepted_export["directory"]) / "result_rgb16.tif"),
                    tifffile.imread(Path(draft_export["directory"]) / "result_rgb16.tif"),
                )
                page.locator("#framingLeft").fill("2")
                page.locator("#framingRight").fill("3")
                submit(page, "#framingSave", "framing-save")
                page.locator("#restoreRevision").select_option(c)
                page.locator("#replaceDrafts").check()
                submit(page, "#restore", "restore")
                # Export accepted A while comparison and working point elsewhere.
                page.locator("#viewRevision").select_option(b)
                ready(page)
                assert submit(page, "#exportAccepted", "export")["revision"] == a
                state = read_project(project)
                assert (
                    state["working_revision"],
                    state["accepted_revision"],
                    state["latest_result_revision"],
                ) == (c, a, b)
                expect(page.locator("#previewStatus")).to_contain_text("latest " + b)
                expect(page.locator("#previewStatus")).to_contain_text("Draft")
                saved = inventory(project)
            assert server.process.poll() is not None
            first_pid = server.pid
            with running_process(project, config_file, tmp_path) as server:
                assert server.pid != first_pid
                with browser_session(playwright, server, tmp_path, "reopened", receipt) as page:
                    assert inventory(project) == saved
                    expect(page.locator("#status")).to_contain_text(f"working {c} · accepted {a}")
                    expect(page.locator("#previewStatus")).to_contain_text("latest " + b)
                    expect(page.locator("#framingLeft")).to_have_value("2")
                    expect(page.locator("#framingRight")).to_have_value("3")
                    with project_lock(project):
                        expect(page.locator("#status")).to_contain_text(
                            "Project busy · another writer"
                        )
                        expect(page.locator("#matte")).to_be_disabled()
                        expect(page.locator("#save")).to_be_disabled()
                        page.locator("#panel").select_option("source")
                        ready(page)
                        page.locator("#canvas").screenshot(path=str(tmp_path / "busy-source.png"))
                    expect(page.locator("#matte")).to_be_enabled()
                    # A genuine second browser page changes saved authoring while this page is dirty.
                    guide(page, "unknown", "42,12", shape="point")
                    other = page.context.new_page()
                    other.goto(server.origin + "/#" + server.token)
                    ready(other)
                    guide(other, "unknown", "44,14", shape="point")
                    submit(other, "#save", "save")
                    pending = inventory(project)
                    page.locator("#save").click()
                    expect(page.locator("#message")).to_contain_text(
                        "Stale master, revision or draft inputs_digest"
                    )
                    assert inventory(project) == pending
                    expect(page.locator("#draftStatus")).to_contain_text("Stale authoring identity")
                    expect(page.locator("#regions")).to_contain_text("[42,12]")
                    page.once("dialog", lambda dialog: dialog.accept())
                    page.locator("#reload").click()
                    expect(page.locator("#draftStatus")).to_contain_text("Saved pending guides")
                    other.close()
                    # Restore B, author a new core/support, then repair makes shading stale.
                    page.locator("#restoreRevision").select_option(b)
                    page.locator("#replaceDrafts").check()
                    submit(page, "#restore", "restore")
                    guide(page, "background", "32,16,34,18")
                    submit(page, "#save", "save")
                    page.locator("#scope").fill("20,10,40,30")
                    page.locator("#context").fill("16,6,44,34")
                    submit(page, "#prepare", "prepare")
                    page.locator("#reason").fill("Synthetic offline stale-effect recovery")
                    submit(page, "#repair", "repair")
                    page.locator("#panel").select_option("result")
                    ready(page)
                    expect(page.locator("#shadingStatus")).to_contain_text("STALE")
                    submit(page, "#exportDraft", "export", error="Stale enabled")
                    submit(page, "#shadingDisable", "effects")
                    page.locator("#exportEditable").check()
                    recovered = submit(page, "#exportDraft", "export")
                    assert Path(recovered["manifest_file"]).is_file()
                    assert (
                        alpha(project, read_project(project)["working_revision"])[20, 30] == 32768
                    )
                    assert read_project(project)["accepted_revision"] == a
                    assert inventory(project / "revisions" / a) == accepted
                    assert inventory(Path(accepted_export["directory"])) == accepted_files
                    receipt.update(
                        revisions={
                            "working_before_recovery": c,
                            "accepted": a,
                            "latest_before_recovery": b,
                        },
                        recovered_export=recovered["manifest_file"],
                    )
            assert server.process.poll() is not None
        assert inventory(project.parent / "original") == originals
        final_assets = inventory(project / "assets")
        for name, value in source_assets.items():
            assert final_assets[name] == value
        receipt["completed"] = True
    finally:
        (tmp_path / "browser-receipt.json").write_text(json.dumps(receipt, indent=2))


def test_browser_stars_places_in_padding_and_petals_then_rerolls_and_exports(tmp_path):
    require_browser_lane()
    from unittest.mock import patch

    from playwright.sync_api import expect, sync_playwright
    from test_matte_operations import StubSession
    from test_operations import request
    from test_stars_project import settings
    from test_subject_stars import flower_alpha

    from blackmask import library, members, operations
    from blackmask.project import _json_bytes, digest

    config_file, _, source, _ = imported_project(tmp_path)
    config = library.load_storage_config(config_file)
    flower = flower_alpha((96, 64)) / 65535
    with (
        patch.object(operations, "VitMatteSession", StubSession),
        patch.object(StubSession, "predict", return_value=(flower, {"fixture": "flower"})),
    ):
        base = operations.apply_operation(
            source, request(source, kind="matte"), model_cache=tmp_path, storage_config=config
        )
    operations.accept_revision(source, base["revision"], storage_config=config)
    original = operations.apply_operation(
        source,
        request(
            source,
            kind="effects",
            scope_xyxy=[0, 0, 96, 64],
            candidate_comparison=False,
            stars={"action": "apply", "settings": dict(settings(), star_count=128)},
        ),
        storage_config=config,
    )
    operations.accept_revision(source, original["revision"], storage_config=config)
    project = members.fork_member(
        config,
        source,
        "projects",
        "Stars flower",
        revision=original["revision"],
        manifest_sha256=original["revision_manifest_sha256"],
    )
    revision = read_project(project)["working_revision"]
    assert revision
    manifest = project / "revisions" / revision / "manifest.json"
    (project / "member-placement.json").write_bytes(
        _json_bytes(
            {
                "schema_version": 1,
                "kind": "member-placement",
                "scale": 1,
                "rgb8_encoding": "ordinary",
                "developed_id": original["developed_id"],
                "source_revision": revision,
                "revision_manifest_sha256": digest(manifest.read_bytes()),
                "output_dimensions_wh": [128, 96],
                "translation_xy": [16, 16],
            }
        )
    )
    receipt: dict[str, object] = {}
    with (
        sync_playwright() as playwright,
        running_process(project, config_file, tmp_path) as server,
        browser_session(playwright, server, tmp_path, "stars-placement", receipt) as page,
    ):
        page.locator("#panel").select_option("result")
        ready(page)
        page.get_by_role("button", name="Open saved placement for Stars").click()
        image = page.locator("#libraryPlacedImage")
        expect(image).to_be_visible()
        page.wait_for_function("document.querySelector('#libraryPlacedImage').naturalWidth > 0")
        image.evaluate("(image) => Object.assign(image.style, {width:'480px', height:'168px'})")

        def place(x, y, *, letterbox=False):
            add = page.get_by_role("button", name="Add star here")
            add.press("Enter")
            expect(page.get_by_label("Star X (native pixels)")).to_be_focused()
            image.scroll_into_view_if_needed()
            box = image.bounding_box()
            assert box
            scale = min(box["width"] / 128, box["height"] / 96)
            left = box["x"] + (box["width"] - 128 * scale) / 2
            top = box["y"] + (box["height"] - 96 * scale) / 2
            if letterbox:
                page.mouse.click(box["x"] + 5, top + 40)
                expect(page.locator("#starsPoints option")).to_have_count(1)
            page.mouse.click(left + (x + 16) * scale, top + (y + 16) * scale)

        place(-6.5, 30.5, letterbox=True)
        expect(page.locator("#starsPointStatus")).to_contain_text("saved placement padding")
        expect(page.locator("#starsPlacedMarkers span")).to_have_count(1)
        place(50.5, 30.5)
        expect(page.locator("#starsPointStatus")).to_contain_text("In front")
        add = page.get_by_role("button", name="Add star here")
        add.press("Enter")
        page.get_by_label("Star X (native pixels)").fill("44.25")
        page.get_by_label("Star Y (native pixels)").fill("37.5")
        setter = page.get_by_role("button", name="Set star position")
        setter.press("Enter")
        expect(page.locator("#starsPointStatus")).to_contain_text("In front")
        page.get_by_label("Star X (native pixels)").fill("43.25")
        setter.press("Enter")
        expect(page.locator("#starsPointStatus")).to_contain_text("In front")
        expect(page.locator("#starsApply")).to_be_disabled()
        page.locator("#starsCandidate").check()
        held = []
        page.route("**/api/action", lambda route: held.append(route))
        with page.expect_request(lambda req: req.url.endswith("/api/action")):
            page.locator("#starsApply").press("Enter")
        expect(page.locator("#starsAmount")).to_be_enabled()
        page.locator("#starsAmount").fill("47")
        assert len(held) == 1
        with page.expect_response(
            lambda response: (
                response.url.endswith("/api/state")
                and response.json()["action"].get("name") == "effects"
                and not response.json()["action"]["running"]
                and response.json()["action"].get("result", {}).get("parent") == revision
            ),
            timeout=60000,
        ):
            held[0].continue_()
        page.unroute("**/api/action")
        expect(page.locator("#starsDraftStatus")).to_contain_text("Unapplied")
        expect(page.locator("#starsSavedStatus")).to_contain_text("Saved Stars ON")
        expect(page.locator("#starsCandidate")).to_be_enabled(timeout=20000)
        expect(page.locator("#starsAmount")).to_have_value("47")
        expect(page.locator("#starsApply")).to_be_disabled()
        pinned = json.loads(
            (
                project / "revisions" / read_project(project)["working_revision"] / "manifest.json"
            ).read_bytes()
        )["stars"]
        points = pinned["settings"]["authored"]
        assert pinned["algorithm"] == original["stars"]["algorithm"]
        assert [point["role"] for point in points] == ["background", "foreground", "foreground"]
        assert abs(points[0]["center_xy"][0] + 6.5) < 0.8
        assert points[2]["center_xy"] == [43.25, 37.5]
        page.locator("#starsPoints").select_option(points[1]["id"])
        page.get_by_role("button", name="Remove selected star").press("Enter")
        page.locator("#starsNextPattern").press("Enter")
        page.locator("#starsCandidate").check()
        rerolled = submit(page, "#starsApply", "effects", keyboard=True)
        assert rerolled["stars"]["algorithm"] == "linear-srgb-varied-stars-v3"
        assert rerolled["stars"]["settings"]["authored"] == [points[0], points[2]]
        page.reload()
        page.locator("#panel").select_option("result")
        ready(page)
        expect(page.locator("#starsPoints option")).to_have_count(3)
        page.locator("#exportEditable").check()
        exported = submit(page, "#exportDraft", "export")
        assert (
            json.loads(Path(exported["manifest_file"]).read_bytes())["stars"] == rerolled["stars"]
        )
    (tmp_path / "stars-placement-browser-receipt.json").write_text(json.dumps(receipt, indent=2))


def test_browser_selects_and_adjusts_one_generated_star_on_registered_result(tmp_path):
    require_browser_lane()
    from unittest.mock import patch

    from playwright.sync_api import expect, sync_playwright
    from test_matte_operations import StubSession
    from test_member_presentations import write_placement
    from test_operations import request
    from test_stars_project import settings
    from test_subject_stars import flower_alpha

    from blackmask import operations
    from blackmask.export import render_saved_result
    from blackmask.presentations import read_member_placement, render_placed_result
    from blackmask.project import digest

    config_file, config, project, _ = imported_project(tmp_path)
    flower = np.roll(flower_alpha((96, 64)), (4, -9), axis=(0, 1)) / 65535
    with (
        patch.object(operations, "VitMatteSession", StubSession),
        patch.object(
            StubSession, "predict", return_value=(flower, {"fixture": "asymmetric flower"})
        ),
    ):
        base = operations.apply_operation(
            project, request(project, kind="matte"), model_cache=tmp_path, storage_config=config
        )
    operations.accept_revision(project, base["revision"], storage_config=config)
    developed = base["developed_id"]
    original = operations.apply_operation(
        project,
        request(
            project,
            kind="effects",
            scope_xyxy=[0, 0, 96, 64],
            candidate_comparison=False,
            stars={
                "action": "edit",
                "schema_version": 1,
                "pattern": "new",
                "view": "native",
                "authored": [],
                "settings": dict(settings(seed=157), star_count=3, amount=0.95),
            },
        ),
        storage_config=config,
    )
    revision = original["revision"]
    operations.accept_revision(project, revision, storage_config=config)
    dimensions, translation = (1269, 309), (183, 71)
    path = project / "revisions" / revision / "manifest.json"
    write_placement(
        project,
        revision,
        developed,
        digest(path.read_bytes()),
        output_dimensions_wh=dimensions,
        translation_xy=translation,
    )
    _, plain = render_placed_result(project, base["revision"], read_member_placement(project))
    unlit = Image.fromarray(plain)
    unlit.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
    evidence = {}

    with (
        sync_playwright() as playwright,
        running_process(project, config_file, tmp_path) as server,
        browser_session(playwright, server, tmp_path, "stars-appearance", evidence) as page,
    ):
        result = page.locator("#panel")
        result.select_option("result")
        ready(page)
        select = page.get_by_role("button", name="Select star", exact=True)
        expect(select).to_be_enabled()
        with page.expect_response(lambda response: "/placed/" in response.url) as placed:
            page.get_by_role("button", name="Open saved placement for Stars").click()
        image = page.locator("#libraryPlacedImage")
        page.wait_for_function(
            "document.querySelector('#libraryPlacedImage').naturalWidth === 1200"
        )
        served = np.array(Image.open(BytesIO(placed.value.body())), dtype=np.int16)
        delta = (served - np.asarray(unlit, dtype=np.int16)).max(axis=2)
        row, col = np.unravel_index(delta.argmax(), delta.shape)
        assert delta[row, col] > 8
        image.evaluate("(image) => Object.assign(image.style, {width:'480px', height:'180px'})")
        select.press("Enter")
        image.scroll_into_view_if_needed()
        box = image.bounding_box()
        assert box
        scale = min(box["width"] / served.shape[1], box["height"] / served.shape[0])
        left = box["x"] + (box["width"] - served.shape[1] * scale) / 2
        top = box["y"] + (box["height"] - served.shape[0] * scale) / 2
        page.mouse.click(left + (col + 0.5) * scale, box["y"] + 5)
        expect(page.locator("#starsSelectionStatus")).to_contain_text("Click or tap")
        selector = lambda response: response.url.endswith("/api/stars-point/select")
        with page.expect_response(selector) as picked:
            page.mouse.click(left + (col + 0.5) * scale, top + (row + 0.5) * scale)
        point = picked.value.json()["candidates"][0]
        assert point["target"]["domain"] == "foreground"
        assert (
            abs((col + 0.5) * dimensions[0] / 1200 - translation[0] - point["center_xy"][0]) < 1.5
        )
        assert (
            abs(
                (row + 0.5) * dimensions[1] / served.shape[0]
                - translation[1]
                - point["center_xy"][1]
            )
            < 1.5
        )
        expect(page.locator("#starsPlacedMarkers span")).to_have_count(1)

        x, y = (
            page.get_by_label("Star X (native pixels)"),
            page.get_by_label("Star Y (native pixels)"),
        )
        find = page.get_by_role("button", name="Find star near X/Y")
        x.fill(str(point["center_xy"][0]))
        y.fill(str(point["center_xy"][1]))
        with page.expect_response(selector) as keyboard:
            find.press("Enter")
        assert keyboard.value.json()["candidates"][0]["target"] == point["target"]
        candidates = page.locator("#starsCandidates")
        expect(candidates).to_be_enabled()
        held = []
        page.route("**/api/stars-point/select", lambda route: held.append(route))
        with page.expect_request(lambda req: req.url.endswith("/api/stars-point/select")):
            find.press("Enter")
        expect(candidates).to_be_disabled()
        with page.expect_response(selector):
            held[0].continue_()
        page.unroute("**/api/stars-point/select")
        expect(candidates).to_be_enabled()
        size, warmth = (
            page.get_by_label("Size (%)", exact=True),
            page.get_by_label("Warmth (%)", exact=True),
        )
        expect(size).to_have_value("100")
        expect(warmth).to_have_value("0")
        size.press("Home")
        for _ in range(25):
            size.press("ArrowRight")
        warmth.press("End")
        expect(size).to_have_value("50")
        adjusted = submit(page, "#starsApply", "effects", keyboard=True)
        assert adjusted["stars"]["settings"]["appearance"]["overrides"] == [
            {"target": point["target"], "size_percent": 50, "warmth_percent": 100},
        ]
        native = render_saved_result(project, adjusted["revision"], developed)
        donor = render_saved_result(project, revision, developed)
        px, py = map(int, point["center_xy"])
        select_region = np.zeros(native.shape[:2], bool)
        select_region[max(0, py - 3) : py + 4, max(0, px - 3) : px + 4] = True
        np.testing.assert_array_equal(native[~select_region], donor[~select_region])
        assert native[py, px, 2] < donor[py, px, 2]
        assert adjusted["stars"]["alpha_sha256"] == original["stars"]["alpha_sha256"]

        page.reload()
        result.select_option("result")
        ready(page)
        page.locator("#zoom").fill("2")
        x.fill(str(px + 0.5))
        y.fill(str(py + 0.5))
        # A response event only observes headers. Wait until the page has used the body.
        page.evaluate("""() => {
          const fetch = window.fetch.bind(window);
          window.fetch = async (url, ...args) => {
            const response = await fetch(url, ...args);
            if (url === '/api/stars-point/select') {
              const read = response.json.bind(response);
              response.json = async () => {
                const body = await read();
                setTimeout(() => { window.starLookupSettled = true; }, 0);
                return body;
              };
            }
            return response;
          };
        }""")
        held = []
        page.route("**/api/stars-point/select", lambda route: held.append(route))
        with page.expect_request(lambda req: req.url.endswith("/api/stars-point/select")):
            find.press("Enter")
        x.fill("1")
        with page.expect_response(selector) as discarded:
            held[0].continue_()
        assert discarded.value.json()["candidates"][0]["target"] == point["target"]
        page.wait_for_function("window.starLookupSettled === true")
        page.unroute("**/api/stars-point/select")
        expect(size).to_be_disabled()
        expect(page.locator("#starsSelectedStatus")).to_be_empty()
        page.locator("#fit").click()
        ready(page)
        x.fill("0.5")
        y.fill("0.5")
        find.press("Enter")
        expect(page.locator("#starsSelectionStatus")).to_have_text("No star found nearby.")
        x.fill(str(px + 0.5))
        y.fill(str(py + 0.5))
        find.press("Enter")
        expect(size).to_have_value("50")
        expect(warmth).to_have_value("100")
        page.get_by_role("button", name="Reset selected star").press("Enter")
        expect(size).to_have_value("100")
        page.locator("#starsCandidate").check()
        reset = submit(page, "#starsApply", "effects", keyboard=True)
        assert reset["stars"]["settings"]["appearance"]["overrides"] == []
        np.testing.assert_array_equal(
            render_saved_result(project, reset["revision"], developed), donor
        )
        page.locator("#starsCompare").check()
        ready(page)
        expect(select).to_be_disabled()
    (tmp_path / "stars-appearance-browser-receipt.json").write_text(json.dumps(evidence, indent=2))


def test_browser_stars_keyboard_pointer_two_ovals_compare_and_reopen(tmp_path):
    require_browser_lane()
    from playwright.sync_api import expect, sync_playwright

    config_file, _, project, _ = imported_project(tmp_path)
    receipt: dict[str, object] = {}
    with sync_playwright() as playwright:
        with (
            running_process(project, config_file, tmp_path) as server,
            browser_session(playwright, server, tmp_path, "stars", receipt) as page,
        ):
            base = submit(page, "#matte", "matte")["revision"]
            page.locator("#photoReviewed").check()
            submit(page, "#accept", "accept")
            page.locator("#panel").select_option("result")
            ready(page)
            expect(page.locator("#starsEnabled")).not_to_be_checked()
            expect(page.locator("#starsCount")).to_have_value("192")
            page.locator("#starsEnabled").check()
            page.locator("#starsReliefEnabled").check()
            expect(page.locator("#starsApply")).to_be_disabled()
            page.locator("#starsAddOval").press("Enter")
            page.locator("#starsCenterX").fill("28")
            page.locator("#starsCenterY").fill("23")
            page.locator("#starsRadiusX").fill("13")
            page.locator("#starsRadiusY").fill("10")
            page.locator("#native").click()
            canvas = page.locator("#canvas")
            canvas.scroll_into_view_if_needed()
            bounds = canvas.bounding_box()
            assert bounds is not None
            # At native zoom, the centre of pixel (0,0) is half a pixel inside the image.
            x = bounds["x"] + bounds["width"] / 2 - 48 + 0.5
            y = bounds["y"] + bounds["height"] / 2 - 32 + 0.5
            page.mouse.move(x + 28, y + 23)
            page.mouse.down()
            page.mouse.move(x + 34, y + 27, steps=4)
            page.mouse.up()
            expect(page.locator("#starsCenterX")).to_have_value("34")
            expect(page.locator("#starsCenterY")).to_have_value("27")
            canvas.press("Shift+ArrowRight")
            canvas.press("]")
            expect(page.locator("#starsRadiusX")).to_have_value("14")
            expect(page.locator("#starsRotation")).to_have_value("1")
            page.locator("#starsRole").select_option("shade")
            expect(page.locator("#starsOvalStatus")).to_contain_text("Shade oval unconfigured")
            page.locator("#starsAddOval").press("Enter")
            page.locator("#starsCenterX").fill("63.25")
            page.locator("#starsRadiusY").fill("12.5")
            page.locator("#starsSoftness").fill("0.7")
            page.locator("#starsLiftEV").fill("0.35")
            page.locator("#starsShadeEV").fill("0.18")
            page.locator("#starsDepthAmount").fill("60")
            page.locator("#starsPlacement").select_option("far")
            page.locator("#starsSeed").fill("4294967295")
            page.locator("#starsNextPattern").press("Enter")
            expect(page.locator("#starsSeed")).to_have_value("0")
            applied = submit(page, "#starsApply", "effects", keyboard=True)
            saved = applied["stars"]["settings"]
            assert saved["depth"] == {"amount": 0.6, "placement": "far"}
            assert saved["relief"]["lift_oval"]["center_xy"] == [34, 27]
            assert saved["relief"]["lift_oval"]["rotation_degrees"] == 1
            assert saved["relief"]["shade_oval"]["center_xy"][0] == 63.25
            assert saved["relief"]["shade_oval"]["radii_xy"][1] == 12.5
            assert saved["relief"]["shade_oval"]["softness"] == 0.7
            assert saved["seed"] == 0
            revision = applied["revision"]
            np.testing.assert_array_equal(alpha(project, revision), alpha(project, base))
            np.testing.assert_array_equal(foreground(project, revision), foreground(project, base))
            page.locator("#starsAmount").fill("81")
            comparisons = (
                ("#starsCompare", "/stars-off"),
                ("#starsReliefCompare", "/stars-relief-off"),
                ("#starsDepthCompare", "/stars-depth-off"),
            )
            for control, suffix in comparisons:
                with page.expect_response(
                    lambda response, end=suffix: (
                        f"/image/result/{revision}/" in response.url and response.url.endswith(end)
                    )
                ) as result:
                    page.locator(control).check()
                assert result.value.status == 200
                for other, _ in comparisons:
                    if other != control:
                        expect(page.locator(other)).not_to_be_checked()
                expect(page.locator("#starsAmount")).to_have_value("81")
            expect(page.locator("#starsReload")).to_be_enabled()
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#starsReload").press("Enter")
            expect(page.locator("#starsAmount")).to_have_value("35")
            expect(page.locator("#starsDraftStatus")).to_be_empty()

        with (
            running_process(project, config_file, tmp_path) as server,
            browser_session(playwright, server, tmp_path, "stars-reopen", receipt) as page,
        ):
            expect(page.locator("#starsSavedStatus")).to_contain_text("Saved Stars ON")
            expect(page.locator("#starsCenterX")).to_have_value("34")
            expect(page.locator("#starsRadiusX")).to_have_value("14")
            expect(page.locator("#starsRotation")).to_have_value("1")
            page.locator("#starsRole").select_option("shade")
            expect(page.locator("#starsCenterX")).to_have_value("63.25")
            expect(page.locator("#starsRadiusY")).to_have_value("12.5")
            expect(page.locator("#starsDepthAmount")).to_have_value("60")
            expect(page.locator("#starsPlacement")).to_have_value("far")
            assert submit(page, "#starsDisable", "effects", keyboard=True)["stars"][
                "settings"
            ] == dict(saved, enabled=False)
            page.locator("#viewRevision").select_option(revision)
            ready(page)
            expect(page.locator("#starsApply")).to_be_disabled()
            expect(page.locator("#starsCompare")).to_be_enabled()


def test_browser_rim_keyboard_and_cropped_trace_compare_and_reopen(tmp_path):
    require_browser_lane()
    from playwright.sync_api import expect, sync_playwright

    config_file, _, project, _ = imported_project(tmp_path)
    receipt: dict[str, object] = {}
    with sync_playwright() as playwright:
        with (
            running_process(project, config_file, tmp_path) as server,
            browser_session(playwright, server, tmp_path, "rim", receipt) as page,
        ):
            base = submit(page, "#matte", "matte")["revision"]
            expect(page.locator("#rimEnabled")).not_to_be_checked()
            expect(page.locator("#rimAmount")).to_have_value("35")
            expect(page.locator("#rimDirection")).to_have_value("315")
            page.locator("#rimEnabled").check()
            page.locator("#rimAmount").fill("85")
            page.locator("#rimWidth").fill("3.25")
            page.locator("#rimDirection").fill("180")
            page.locator("#rimTrace").press("Enter")
            ready(page)
            page.locator("#rimPoints").fill("8,16\n8,23")
            page.locator("#rimAddStroke").press("Enter")
            page.locator("#rimClear").press("Enter")
            expect(page.locator("#rimPoints")).to_have_value("")
            expect(page.locator("#rimClear")).to_be_disabled()
            page.locator("#rimPoints").fill("8,15\n8,25")
            page.locator("#rimAddStroke").press("Enter")
            page.locator("#rimPoints").fill("8,16\n8,24")

            page.locator("#crop").fill("3,25,40,59")
            page.locator("#cropApply").click()
            ready(page)
            page.locator("#native").click()
            canvas = page.locator("#canvas")
            canvas.scroll_into_view_if_needed()
            bounds = canvas.bounding_box()
            assert bounds is not None
            # Pixel centres in the nonzero native crop at 1:1.
            x = bounds["x"] + bounds["width"] / 2 + 8.5 - 21.5
            y = bounds["y"] + bounds["height"] / 2 + 37.5 - 42
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x, y + 9, steps=4)
            page.mouse.up()
            expect(page.locator("#rimPoints")).to_have_value(
                re.compile(r"^8,37\n.*8,46$", re.DOTALL)
            )
            expect(page.locator("#rimApply")).to_be_disabled()
            page.locator("#rimCandidate").check()
            saved = submit(page, "#rimApply", "effects", keyboard=True)
            revision = saved["revision"]
            settings, area = saved["rim_light"]["settings"], saved["rim_area"]
            assert settings == {
                "enabled": True,
                "amount": 0.85,
                "width_px": 3.25,
                "light_direction_degrees": 180.0,
            }
            typed, traced = area["regions"]
            assert typed["points"] == [[8, 16], [8, 24]]
            assert traced["points"][0] == [8, 37] and traced["points"][-1] == [8, 46]
            assert (traced["radius_px"], traced["feather_px"]) == (7, 3)
            assert read_project(project)["accepted_revision"] is None
            np.testing.assert_array_equal(alpha(project, revision), alpha(project, base))
            np.testing.assert_array_equal(foreground(project, revision), foreground(project, base))
            expect(page.locator("#rimCandidate")).not_to_be_checked()
            expect(page.locator("#rimDraftStatus")).to_be_empty()

            page.locator("#rimAmount").fill("64")
            for panel in ("result", "black", "gray", "white"):
                route = f"/image/{panel}/{revision}/"
                with page.expect_response(
                    lambda response, path=route: (
                        path in response.url and not response.url.endswith("/rim-off")
                    )
                ) as normal:
                    page.locator("#panel").select_option(panel)
                with page.expect_response(
                    lambda response, path=route: (
                        path in response.url and response.url.endswith("/rim-off")
                    )
                ) as compared:
                    page.locator("#rimCompare").check()
                assert normal.value.status == compared.value.status == 200
                with (
                    Image.open(BytesIO(normal.value.body())) as image,
                    Image.open(BytesIO(compared.value.body())) as without_rim,
                ):
                    assert not np.array_equal(np.asarray(image), np.asarray(without_rim))
                expect(page.locator("#rimAmount")).to_have_value("64")
                ready(page)
                page.locator("#rimCompare").uncheck()
                ready(page)

            page.locator("#rimRemove").press("Enter")
            expect(page.locator("#rimStrokes").locator("option")).to_have_count(2)
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#rimReload").press("Enter")
            expect(page.locator("#rimAmount")).to_have_value("85")
            expect(page.locator("#rimStrokes").locator("option")).to_have_count(3)

        with (
            running_process(project, config_file, tmp_path) as server,
            browser_session(playwright, server, tmp_path, "rim-reopen", receipt) as page,
        ):
            expect(page.locator("#rimSavedStatus")).to_contain_text("Saved Rim Light ON")
            expect(page.locator("#rimPoints")).to_have_value("8,16\n8,24")
            disabled = submit(page, "#rimDisable", "effects", keyboard=True)
            assert disabled["rim_light"]["settings"] == dict(settings, enabled=False)
            assert disabled["rim_area"] == area
            page.locator("#viewRevision").select_option(revision)
            page.locator("#panel").select_option("result")
            ready(page)
            expect(page.locator("#rimApply")).to_be_disabled()
            expect(page.locator("#rimPoints")).to_be_disabled()
            expect(page.locator("#rimCompare")).to_be_enabled()


def test_browser_result_finish_import_preview_rebind_and_reopen(tmp_path):
    require_browser_lane()
    from playwright.sync_api import expect, sync_playwright

    from blackmask.export import read_rgb16, replay_result_finish_delivery

    config_file, _, project, _ = imported_project(tmp_path)
    tile = tmp_path / "material.png"
    Image.fromarray(np.array([[6000, 19283, 65535], [30000, 1638, 500]], dtype=np.uint16)).save(
        tile
    )
    receipt = {}
    with sync_playwright() as playwright:
        with (
            running_process(project, config_file, tmp_path) as server,
            browser_session(playwright, server, tmp_path, "result-finishing", receipt) as page,
        ):
            base = submit(page, "#matte", "matte")["revision"]
            page.locator("#photoReviewed").check()
            submit(page, "#accept", "accept")
            page.locator("#panel").select_option("result")
            ready(page)
            expect(page.locator("#surfaceTextureEnabled")).not_to_be_checked()
            expect(page.locator("#filmGrainEnabled")).not_to_be_checked()
            with page.expect_response(
                lambda response: response.url.endswith("/surface-material-validate")
            ) as imported:
                page.locator("#surfaceMaterialFile").set_input_files(tile)
            assert imported.value.ok, imported.value.text()
            expect(page.locator("#surfaceMaterialStatus")).to_contain_text("material.png · 3 × 2")
            page.locator("#surfaceTextureEnabled").check()
            page.locator("#surfaceTextureBlend").select_option("screen")
            page.locator("#surfaceTextureAmount").fill("50")
            page.locator("#surfaceTexturePreview").press("Enter")
            expect(
                page.get_by_text(re.compile(r"^Unapplied Surface texture preview"))
            ).to_be_visible()

            page.locator("#filmGrainEnabled").check()
            page.locator("#filmGrainAmount").fill("27")
            page.locator("#surfaceTextureControls").get_by_text("Clear texture", exact=True).click()
            page.locator("#surfaceTextureRectangle").fill("2,2,8,8")
            page.locator("#surfaceTextureAddRectangle").press("Enter")
            page.locator("#surfaceTextureAffectedArea").press("Enter")
            expect(
                page.get_by_text(re.compile(r"^Affected area overlay.*Amount excluded"))
            ).to_be_visible()
            assert read_project(project)["working_revision"] == base
            surface = submit(page, "#surfaceTextureApply", "effects", keyboard=True)
            with page.expect_response(
                lambda response: response.url.endswith("/surface-texture-off")
            ) as surface_off:
                page.locator("#surfaceTextureCompare").check()
            assert surface_off.value.status == 200
            expect(page.locator("#filmGrainAmount")).to_have_value("27")
            expect(page.locator("#filmGrainRebind")).to_be_enabled()
            page.locator("#filmGrainRebind").press("Enter")
            expect(page.locator("#filmGrainCandidate")).not_to_be_checked()
            page.locator("#filmGrainCandidate").check()
            page.locator("#filmGrainPreview").press("Enter")
            expect(page.get_by_text(re.compile(r"^Unapplied Film grain preview"))).to_be_visible()
            grain = submit(page, "#filmGrainApply", "effects", keyboard=True)
            assert grain["surface_texture"] == surface["surface_texture"]
            assert grain["film_grain"]["settings"]["amount"] == 0.27
            with page.expect_response(
                lambda response: response.url.endswith("/film-grain-off")
            ) as grain_off:
                page.locator("#filmGrainCompare").check()
            assert grain_off.value.status == 200
            expect(page.locator("#surfaceTextureCompare")).not_to_be_checked()

        with (
            running_process(project, config_file, tmp_path) as server,
            browser_session(
                playwright, server, tmp_path, "result-finishing-reopen", receipt
            ) as page,
        ):
            expect(page.locator("#surfaceTextureSavedStatus")).to_contain_text(
                "Saved Surface texture ON"
            )
            expect(page.locator("#surfaceMaterialStatus")).to_have_text("material.png")
            expect(page.locator("#filmGrainSavedStatus")).to_contain_text("Saved Film grain ON")
            page.locator("#exportBlack").check()
            page.locator("#exportTransparent").check()
            page.locator("#exportEditable").check()
            finished = submit(page, "#exportDraft", "export", keyboard=True)
            directory = Path(finished["directory"])
            np.testing.assert_array_equal(
                replay_result_finish_delivery(directory), read_rgb16(directory / "result_rgb16.tif")
            )
            assert (
                "without Surface texture and Film grain" in (directory / "README.txt").read_text()
            )
            assert read_project(project)["accepted_revision"] == base
