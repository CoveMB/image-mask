"""Synthetic native Result composition, diagnostics and saved routes."""

import copy
import json
from pathlib import Path

import numpy as np
import pytest
import tifffile
from PIL import Image
from test_cloud import operands as cloud_operands
from test_effects import fixture_project
from test_exposure import exposure_request
from test_spatial_fade import operands as fade_operands
from test_stars_project import apply_fixture, child, settings

from blackmask import export, operations, review
from blackmask.background import uses_backdrop_dither
from blackmask.background_light import saved_backgrounds
from blackmask.cloud import blend_cloud_into_result
from blackmask.effects import saved_effect_lock_layers
from blackmask.mist import MistOperands, blend_mist_into_result
from blackmask.pixel_math import result_rgb8
from blackmask.previews import _render_latest
from blackmask.project import ProjectError, read_revision
from blackmask.spatial_fade import blend_background_float, spatial_fade_amount
from blackmask.stars import StarsOperands, blend_stars_into_result, make_star_catalog
from blackmask.stars_relief import apply_native_relief


def scene():
    width, height = 93, 75
    alpha = np.full((height, width), 32768, dtype=np.uint16)
    alpha[:, :17] = 0
    fg = np.full((height, width, 3), [31337, 40101, 50983], np.uint16)
    config = settings(lift=True)
    config["depth"]["amount"] = 1.0
    config["relief"]["lift_oval"].update(center_xy=[52, 35], radii_xy=[31, 17])
    protection = np.zeros_like(alpha, dtype=bool)
    protection[30:40, 38:46] = True
    stars = StarsOperands(
        config,
        make_star_catalog(config["seed"], (width, height)),
        (width, height),
        alpha,
        protection,
    )
    return fg, alpha, stars


def test_active_native_stars_requires_the_selected_alpha_view(monkeypatch):
    fg, alpha, stars = scene()
    region = np.s_[11:25, 9:23]
    cropped = stars.crop(9, 11, 23, 25)
    aligned = alpha[region]
    assert not aligned.flags.c_contiguous
    native = export.compose_native_result(fg, alpha.view(), stars=stars)
    np.testing.assert_array_equal(
        export.compose_native_result(fg[region], aligned.view(), stars=cropped), native[region]
    )

    def forbidden(*args, **kwargs):
        pytest.fail("admitted native Stars before checking alpha registration")

    monkeypatch.setattr(export, "preflight_native_stars", forbidden)
    for subject, mask, operands in [
        (fg, np.zeros_like(alpha), stars),
        (fg[region], alpha[11:25, 8:22], cropped),
        (fg[region], aligned.T, cropped),
        (fg[region], aligned.view(np.int16), cropped),
    ]:
        with pytest.raises(ProjectError, match="same.*alpha|authoritative alpha"):
            export.compose_native_result(subject, mask, stars=operands)

    # With both stages bypassed the subject uses its own selected alpha.
    detached = np.zeros_like(aligned)
    expected = export.render_black(fg[region], detached)
    for comparison, particles in [("all", True), ("relief", False)]:
        np.testing.assert_array_equal(
            export.compose_native_result(
                fg[region],
                detached,
                stars=cropped,
                stars_compare=comparison,
                include_particles=particles,
            ),
            expected,
        )


def test_stars_relief_freezes_spatial_fade_amount():
    fg, alpha, stars = scene()
    relieved = apply_native_relief(fg, stars)
    spatial = fade_operands({"enabled": True, "preserve_highlights": 1}, np.full_like(alpha, 49500))
    target = np.full_like(fg, 9801)
    shown = np.full_like(fg, 21137)
    amount = spatial_fade_amount(fg, alpha, spatial)
    assert np.any(amount != spatial_fade_amount(relieved, alpha, spatial))
    factor = alpha.astype(float)[..., None] / 65535
    expected = np.rint(
        blend_background_float(relieved, target, amount) * factor + shown * (1 - factor)
    ).astype(np.uint16)
    actual = export.compose_native_result(
        fg,
        alpha,
        background16=target,
        display_background16=shown,
        spatial_fade=spatial,
        fade_background16=target,
        stars=stars,
        include_particles=False,
    )
    np.testing.assert_array_equal(actual, expected)


@pytest.mark.parametrize("comparison", ["none", "all", "relief", "depth"])
def test_comparison_keeps_atmosphere_order_and_saved_settings(comparison):
    fg, alpha, stars = scene()
    original = copy.deepcopy(stars.settings)
    weight = np.full_like(alpha, 42132)
    cloud = cloud_operands(weight, alpha, np.zeros_like(alpha))
    mist = MistOperands(
        weight, np.zeros_like(alpha), {"enabled": True, "density": 0.7, "tint_srgb": "#193748"}
    )
    relieved = fg if comparison in ("all", "relief") else apply_native_relief(fg, stars)
    expected = export.render_black(relieved, alpha, weight, 0.6)
    blend_cloud_into_result(expected, cloud)
    blend_mist_into_result(expected, mist.density16, mist.clear16, mist.settings)
    if comparison != "all":
        config = copy.deepcopy(original)
        if comparison == "depth":
            config["depth"]["amount"] = 0
        particles = StarsOperands(
            config, stars.catalog, stars.native_size_wh, alpha, stars.protection
        )
        blend_stars_into_result(expected, particles, particles.native_viewport())
    actual = export.compose_native_result(
        fg, alpha, weight, 0.6, cloud=cloud, mist=mist, stars=stars, stars_compare=comparison
    )
    np.testing.assert_array_equal(actual, expected)
    assert stars.settings == original


def test_relief_only_has_distinct_result_panel(tmp_path):
    fg, alpha, stars = scene()
    config = dict(stars.settings, star_count=0)
    stars = StarsOperands(config, stars.catalog, stars.native_size_wh, alpha, stars.protection)
    black = export.render_black(fg, alpha)
    actual = export.compose_native_result(fg, alpha, stars=stars, black16=black)
    assert not np.shares_memory(black, actual)
    diagnostics = review.review_panels(fg, fg, alpha)
    with_stars = review.review_panels(fg, fg, alpha, stars=stars)
    for key in ("source", "black", "gray", "white", "alpha"):
        np.testing.assert_array_equal(with_stars[key], diagnostics[key])
    assert np.any(with_stars["result"] != diagnostics["result"])
    rec = review.write_revision_overview(
        tmp_path / "review", fg, fg, alpha, revision="r", developed_id="d", stars=stars
    )
    assert rec["panel_order"][-1] == "result"
    assert "result" in rec["crops"][0]["panel_boxes_xyxy"]


def test_native_routes_match_without_dither_change(tmp_path):
    fg, alpha, stars = scene()
    # A constant nearly halfway between two RGB8 codes makes dither measurable
    # outside particle support, on eligible (zero alpha) backdrop samples.
    backdrop = np.full_like(fg, 33 * 257 + 128)
    native = export.compose_native_result(fg, alpha, stars=stars, background16=backdrop)
    ordinary = result_rgb8(native)
    dithered = result_rgb8(native, backdrop_only=alpha == 0)
    assert np.any(ordinary[alpha == 0] != dithered[alpha == 0])
    x0, y0, x1, y1 = 3, 6, 72, 59
    for use_dither, expected in [(True, dithered), (False, ordinary)]:
        directory = tmp_path / str(use_dither)
        record = review.write_review(
            directory,
            fg,
            fg,
            alpha,
            revision="r",
            developed_id="d",
            stars=stars,
            crops=[[x0, y0, x1, y1]],
            background16=backdrop,
            dither_background=use_dither,
        )
        with Image.open(directory / record["crops"][0]["files"]["result_RGB8_VIEW"]) as photo:
            np.testing.assert_array_equal(np.asarray(photo), expected[y0:y1, x0:x1])
        with Image.open(directory / "contact_RGB8_VIEW.png") as photo:
            np.testing.assert_array_equal(
                np.asarray(photo)[:, -(x1 - x0) :], expected[y0:y1, x0:x1]
            )


def test_stars_preflight_before_operand_decode(tmp_path, monkeypatch):
    fg, alpha, stars = scene()
    manifest = {
        "stars": {
            "width": fg.shape[1],
            "height": fg.shape[0],
            "settings": stars.settings,
            "alpha_sha256": "a" * 64,
        }
    }
    monkeypatch.setattr("blackmask.stars._MAX_EXTRA", 1)
    with pytest.raises(ProjectError, match="memory"):
        export.load_native_stars(tmp_path, tmp_path, manifest, alpha16=alpha, crops=[[2, 1, 7, 5]])


def test_result_only_stage_and_lock_capture(tmp_path):
    project, directory, manifest = apply_fixture(tmp_path, settings(lift=True))
    revision, developed = manifest["revision"], manifest["developed_id"]
    fg, alpha, _ = saved_effect_lock_layers(project, revision, developed)
    base, parent_alpha, _ = export.saved_layers(project, manifest["parent"], developed)
    np.testing.assert_array_equal(fg, base)
    np.testing.assert_array_equal(alpha, parent_alpha)
    stars = export.load_native_stars(project, directory, manifest, alpha16=alpha)
    _, background = saved_backgrounds(project, directory, manifest)
    expected = export.compose_native_result(fg, alpha, background16=background, stars=stars)
    assert np.any(expected != export.render_background(base, alpha, background))
    actual, saved_alpha = export.render_saved_result_with_alpha(project, revision, developed)
    np.testing.assert_array_equal(actual, expected)
    np.testing.assert_array_equal(saved_alpha, alpha)
    gallery, _ = _render_latest(
        project, {"latest_result_revision": revision, "developed_id": developed}
    )
    np.testing.assert_array_equal(gallery, expected)
    crop = review.review_project(project, revision=revision, crops=[[1, 0, 6, 4]])
    path = Path(crop["manifest_file"])
    record = json.loads(path.read_text())
    png = path.parent / record["crops"][0]["files"]["result_RGB8_VIEW"]
    with Image.open(png) as photo:
        np.testing.assert_array_equal(
            np.asarray(photo),
            result_rgb8(
                expected,
                backdrop_only=alpha == 0
                if uses_backdrop_dither(manifest["background"]["settings"])
                else None,
            )[:, 1:],
        )
    delivery = export.export_project(
        project, revision=revision, draft=True, variants=("black", "transparent")
    )
    files = Path(delivery["directory"])
    np.testing.assert_array_equal(tifffile.imread(files / "result_rgb16.tif"), expected)
    np.testing.assert_array_equal(
        tifffile.imread(files / "black_rgb16.tif"), export.render_black(fg, alpha)
    )
    with Image.open(files / "transparent_RGBA8_VIEW.png") as photo:
        np.testing.assert_array_equal(np.asarray(photo), export.view_rgba(fg, alpha))


def test_relief_does_not_replace_local_exposure(tmp_path):
    project, _, parent = fixture_project(tmp_path)
    applied = operations.apply_operation(project, exposure_request(project, ev=0.65))
    donor = read_revision(project, applied["revision"], parent["developed_id"])
    directory, current = child(
        project, donor, "effects", action={"action": "apply", "settings": settings(lift=True)}
    )
    before, _, _ = export.saved_layers(project, donor["revision"], donor["developed_id"])
    fg, alpha, _ = export.saved_layers(project, current["revision"], current["developed_id"])
    np.testing.assert_array_equal(fg, before)
    assert current["local_exposure"] == donor["local_exposure"]
    stars = export.load_native_stars(project, directory, current, alpha16=alpha)
    actual = export.render_saved_result(project, current["revision"], current["developed_id"])
    _, background = saved_backgrounds(project, directory, current)
    np.testing.assert_array_equal(
        actual, export.compose_native_result(before, alpha, background16=background, stars=stars)
    )
    assert np.any(actual != export.render_background(before, alpha, background))


def test_contact_panel_admission_precedes_any_files(tmp_path, monkeypatch):
    from blackmask.stars import estimate_stars_resources

    fg, alpha, stars = scene()
    config = dict(stars.settings, star_count=0)
    stars = StarsOperands(config, stars.catalog, stars.native_size_wh, alpha, stars.protection)
    baseline = estimate_stars_resources(
        config,
        stars.native_size_wh,
        stars.native_viewport(),
        additional_native_bytes=2 * fg.nbytes + stars.protection.nbytes,
    )
    # Enough for one individual Result. Repeated rows require an additional
    # Result column both in the accumulated rows and the final packed sheet.
    monkeypatch.setattr("blackmask.stars._MAX_EXTRA", baseline.peak_extra_bytes + 1024)
    output = tmp_path / "review"
    with pytest.raises(ProjectError, match="memory"):
        review.write_review(
            output,
            fg,
            fg,
            alpha,
            developed_id="d",
            revision="r",
            stars=stars,
            crops=[[0, 0, *stars.size_wh]] * 3,
        )
    assert not output.exists()


def test_before_comparison_uses_authoritative_parent_pixels(tmp_path):
    project, _, current = apply_fixture(tmp_path, settings(lift=True))
    revision = current["revision"]
    native = review.review_project(
        project, revision=revision, crops=[[1, 0, 6, 4]], comparison=True, retain_native=True
    )
    record = json.loads(Path(native["comparison_manifest_file"]).read_text())
    assert record["panel_order"][-1] == "result"
    before = record["native_evidence"]["before"]
    assert before is not None
    before_path = project / before["manifest_file"]
    before_record = json.loads(before_path.read_text())
    assert before_record["revision"] == current["parent"]
    result, alpha = export.render_saved_result_with_alpha(
        project, current["parent"], current["developed_id"]
    )
    with Image.open(
        before_path.parent / before_record["crops"][0]["files"]["result_RGB8_VIEW"]
    ) as photo:
        np.testing.assert_array_equal(
            np.asarray(photo), result_rgb8(result, backdrop_only=alpha == 0)[:, 1:]
        )


@pytest.mark.parametrize("after_on", [True, False])
def test_overview_before_after_standard_and_relief_panels_align(tmp_path, after_on):
    fg, alpha, stars = scene()
    stars = StarsOperands(
        dict(stars.settings, star_count=0),
        stars.catalog,
        stars.native_size_wh,
        alpha,
        stars.protection,
    )
    review.write_revision_overview(
        tmp_path / "review",
        fg,
        fg,
        alpha,
        developed_id="d",
        revision="after",
        stars=stars if after_on else None,
    )
    review.write_revision_overview(
        tmp_path / "review-before",
        fg,
        fg,
        alpha,
        developed_id="d",
        revision="before",
        stars=None if after_on else stars,
        align_result=True,
    )
    after = json.loads((tmp_path / "review" / "manifest.json").read_text())
    before = json.loads((tmp_path / "review-before" / "manifest.json").read_text())
    assert after["panel_order"] == before["panel_order"]
    assert "result" in after["panel_order"]
    with Image.open(tmp_path / "preview.jpg") as photo:
        for item, active in [(after, after_on), (before, not after_on)]:
            boxes = item["crops"][0]["panel_boxes_xyxy"]
            black = np.asarray(photo.crop(boxes["black"])).astype(int)
            result = np.asarray(photo.crop(boxes["result"])).astype(int)
            # JPEG panel boundaries may differ, so compare an interior relief region.
            error = np.mean(np.abs(result[28:42, 48:58] - black[28:42, 48:58]))
            assert error > 1 if active else error < 1


def test_caller_owned_lock_is_retained_in_native_composer_budget(monkeypatch):
    from blackmask.stars import estimate_stars_resources

    fg, alpha, stars = scene()
    admitted = estimate_stars_resources(
        stars.settings,
        stars.native_size_wh,
        stars.native_viewport(),
        retained_bytes=fg.nbytes + alpha.nbytes + stars.protection.nbytes,
        additional_native_bytes=2 * fg.nbytes,
    )
    monkeypatch.setattr("blackmask.stars._MAX_EXTRA", admitted.peak_extra_bytes)
    # Supplied alpha and hard protection already belong to the caller.
    rendered = export.compose_native_result(fg, alpha, stars=stars)
    assert np.any(rendered != export.render_black(fg, alpha))


def test_crop_retains_support_of_near_particle_centered_outside(tmp_path):
    fg, alpha, stars = scene()
    fg[:] = 0
    # Put the near centre strictly to the left of the crop. Its Gaussian overlaps
    # the next aligned native pixel even though a center-in-crop catalog would omit it.
    point = stars.catalog.near
    index = int(np.argmax(point.x - np.floor(point.x)))
    x = int(np.floor(point.x[index])) + 1
    y = int(np.floor(point.y[index]))
    assert point.x[index] < x
    native = export.compose_native_result(fg, alpha, stars=stars)
    base = export.compose_native_result(fg, alpha, stars=stars, stars_compare="depth")
    assert np.any(native[y, x] != base[y, x])
    view = stars.crop(x, y, x + 1, y + 1)
    actual = export.compose_native_result(
        fg[y : y + 1, x : x + 1], alpha[y : y + 1, x : x + 1], stars=view
    )
    np.testing.assert_array_equal(actual, native[y : y + 1, x : x + 1])


def test_multi_crop_combined_work_is_rejected_before_decode(tmp_path):
    from blackmask.stars import STARS_ALGORITHM, StarViewport, estimate_stars_resources

    size = (800, 800)
    alpha = np.broadcast_to(np.uint16(65535), size)
    config = settings(lift=True)
    config.update(star_count=0)
    config["relief"]["lift_oval"].update(center_xy=[400, 400], radii_xy=[500, 500])
    one = estimate_stars_resources(config, size, StarViewport(size, (0, 0), (1, 1)))
    visits = one.relief_cell_visits + one.lock_pixel_visits
    assert 0 < visits < 100_000_000
    manifest = {
        "stars": {
            "width": 800,
            "height": 800,
            "settings": config,
            "alpha_sha256": "a" * 64,
            "algorithm": STARS_ALGORITHM,
        }
    }
    with pytest.raises(ProjectError, match="100 million"):
        export.load_native_stars(
            tmp_path,
            tmp_path,
            manifest,
            alpha16=alpha,
            crops=[[0, 0, *size]] * (100_000_000 // visits + 1),
        )


def test_saved_comparisons_and_particle_free_bases_use_saved_settings(tmp_path):
    config = settings(lift=True)
    config["depth"]["amount"] = 1
    project, directory, manifest = apply_fixture(tmp_path, config)
    revision, developed = manifest["revision"], manifest["developed_id"]
    before = (directory / "stars/settings.json").read_bytes()
    fg, alpha, _ = export.saved_layers(project, revision, developed)
    _, backdrop = saved_backgrounds(project, directory, manifest)
    stars = export.load_native_stars(project, directory, manifest, alpha16=alpha)
    for comparison in ("none", "all", "relief", "depth"):
        saved, returned_alpha = export.render_saved_result_with_alpha(
            project, revision, developed, stars_compare=comparison, include_particles=False
        )
        expected = export.compose_native_result(
            fg,
            alpha,
            background16=backdrop,
            stars=stars,
            stars_compare=comparison,
            include_particles=False,
        )
        np.testing.assert_array_equal(saved, expected)
        np.testing.assert_array_equal(returned_alpha, alpha)
    assert (directory / "stars/settings.json").read_bytes() == before
