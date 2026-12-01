"""Versioned portable Stars operands, publication guards and permanent delivery validation."""

import base64
import copy
import gzip
import io
import json
import math
import runpy
import shutil
import struct
import zlib
from pathlib import Path

import numpy as np
import pytest
import tifffile
from PIL import Image
from test_cloud_project import cloud_request
from test_effects import fixture_project
from test_export import mode_arguments
from test_exposure import exposure_request
from test_framing import protected_project
from test_mist_project import mist_request
from test_operations import request
from test_spatial_fade import spatial_request, spatial_settings
from test_stars import integral
from test_stars_lifecycle import appearance_edit, per_star, stars_edit, stars_request
from test_stars_project import settings
from test_stars_relief import _expected_rgb16, _linear, _srgb

from blackmask import export, operations
from blackmask.assets import saved_asset
from blackmask.cloud import CloudOperands, blend_cloud_into_result
from blackmask.ingest import write_developed
from blackmask.mist import blend_mist_into_result
from blackmask.project import ProjectError, _json_bytes, digest
from blackmask.repair import scalar16
from blackmask.spatial_fade import SpatialFadeOperands, blend_background_float, spatial_fade_amount


def config():
    value = settings(lift=True, shade=True)
    value["relief"]["shade_oval"] = copy.deepcopy(value["relief"]["shade_oval"])
    value["relief"]["lift_oval"].update(center_xy=[2, 2], radii_xy=[4, 3])
    value["relief"]["shade_oval"]["center_xy"] = [4, 1]
    value["depth"]["amount"] = 0.9
    return value


def deliver(project, revision, **options):
    return export.export_project(project, revision=revision, draft=True, **options)


def load_record(directory):
    return json.loads((directory / "manifest.json").read_bytes())


def historical_stars(tmp_path, version="v11"):
    fixture = Path(__file__).with_name("fixtures") / "stars-v1.json"
    capture = json.loads(fixture.read_bytes())[version]
    project = tmp_path / "project"
    project.mkdir(parents=True)
    files = json.loads(gzip.decompress(base64.b64decode(capture["project_gzip"])))
    for name, data in files.items():
        dest = project / name
        assert dest.resolve().is_relative_to(project)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(base64.b64decode(data))
    (tmp_path / "source.tif").write_bytes(base64.b64decode(capture["source"]))
    return project, capture


@pytest.mark.parametrize("version", ["v11", "v12"])
def test_legacy_stars_delivery_replays_original_pixels_and_notes(tmp_path, monkeypatch, version):
    project, capture = historical_stars(tmp_path, version)
    result = deliver(project, capture["revision"], variants=("editable",))
    directory = Path(result["directory"])
    record = load_record(directory)
    assert (
        record["export_version"] == record["encoding"]["version"] == f"requested-result-{version}"
    )
    assert record["stars"] == capture["record"]["stars"]
    assert export._delivery_notes(capture["record"]) == capture["notes"].encode()
    assert (directory / "README.txt").read_text() == capture["notes"]
    expected = export.read_rgb16(directory / "result_rgb16.tif")
    assert digest(expected.tobytes()) == capture["rgb16_sha256"]
    snippet = (
        capture["notes"].split("BEGIN PYTHON REPLAY\n", 1)[1].split("\nEND PYTHON REPLAY", 1)[0]
    )
    runner = tmp_path / "replay.py"
    runner.write_text(snippet)
    detached = tmp_path / "editable"
    shutil.copytree(directory, detached)
    project.rename(tmp_path / "offline")
    (tmp_path / "source.tif").unlink()
    monkeypatch.chdir(detached)
    np.testing.assert_array_equal(runpy.run_path(str(runner))["result"], expected)


def test_historical_v2_stars_effects_and_translated_delivery(tmp_path, monkeypatch):
    fixture = Path(__file__).with_name("fixtures") / "stars-v2.json"
    captured = json.loads(fixture.read_bytes())
    project, _, parent = protected_project(tmp_path)
    updated = operations.apply_operation(
        project,
        request(
            project,
            kind="effects",
            scope_xyxy=[0, 0, 6, 4],
            candidate_comparison=True,
            stars={"action": "apply", "settings": captured["settings"]},
        ),
    )
    assert updated["stars"]["algorithm"] == captured["algorithm"]
    native, alpha = export.render_saved_result_with_alpha(
        project, updated["revision"], updated["developed_id"]
    )
    donor = export.render_saved_result(project, parent["revision"], parent["developed_id"])
    locked = np.zeros_like(alpha, dtype=bool)
    locked[1, [2, 5]] = True
    np.testing.assert_array_equal(alpha[locked], [32768, 65535])
    np.testing.assert_array_equal(native[locked], donor[locked])
    assert np.any(native[~locked] != donor[~locked])
    assert digest(native.astype("<u2", copy=False).tobytes()) == captured["native_rgb16_sha256"]

    revision = updated["revision"]
    translated = Path(
        deliver(project, revision, variants=("editable",), **mode_arguments("add-margins"))[
            "directory"
        ]
    )
    framed = export.read_rgb16(translated / "result_rgb16.tif")
    np.testing.assert_array_equal(framed[2:6, 1:7], native)
    assert digest(framed.astype("<u2", copy=False).tobytes()) == captured["translated_rgb16_sha256"]

    detached = tmp_path / "editable"
    delivery = Path(deliver(project, revision, variants=("editable",))["directory"])
    shutil.copytree(delivery, detached)
    project.rename(tmp_path / "offline")
    (tmp_path / "source.tif").unlink()
    notes = (detached / "README.txt").read_text()
    replay = notes.split("BEGIN PYTHON REPLAY\n", 1)[1].split("\nEND PYTHON REPLAY", 1)[0]
    runner = tmp_path / "replay.py"
    runner.write_text(replay)
    monkeypatch.chdir(detached)
    np.testing.assert_array_equal(runpy.run_path(str(runner))["result"], native)


@pytest.mark.parametrize("appearance", [False, True])
def test_authored_padding_survives_native_companion_replay_and_framed_export(
    tmp_path, monkeypatch, appearance
):
    from test_framing import margins
    from test_member_presentations import write_placement

    project, _, parent = fixture_project(tmp_path)
    developed, revision = parent["developed_id"], parent["revision"]
    revision_hash = digest((project / "revisions" / revision / "manifest.json").read_bytes())
    write_placement(project, revision, developed, revision_hash)
    view = digest(_json_bytes(json.loads((project / "member-placement.json").read_bytes())))
    point = {"id": "near-edge", "center_xy": [-0.003, 1.5], "role": "background"}
    config = dict(settings(lift=appearance), star_count=0, amount=1)
    adjustment = per_star({"domain": "authored", "id": point["id"]}, 200, 100)
    change = (
        appearance_edit(project, config, [point], [adjustment], view=view)
        if appearance
        else stars_edit(project, config, [point], view=view)
    )
    applied = operations.apply_operation(project, change)
    options = {"variants": ("editable",), "framing": margins(2, 1, 1, 2)}
    oversized = margins(0, 11994, 0, 7996)
    with pytest.raises(ProjectError, match="512 MiB"):
        deliver(project, applied["revision"], variants=("editable",), framing=oversized)
    exports = project / "exports"
    assert not exports.exists() or not list(exports.iterdir())
    result = deliver(project, applied["revision"], **options)
    assert result["mode"] == "add-margins"
    directory = Path(result["directory"])
    record = load_record(directory)
    assert record["export_version"] == (
        "requested-result-v15" if appearance else "requested-result-v14"
    )
    assert record["stars"] == applied["stars"]
    framed = export.read_rgb16(directory / "result_rgb16.tif")
    assert (framed[2, 1] > 0).all() and (framed[2, 2] > 0).all()
    if appearance:
        plain = Path(deliver(project, revision, framing=options["framing"])["directory"])
        unlit = export.read_rgb16(plain / "result_rgb16.tif")[2, 1]
        base = np.array([_linear(sample / 65535) for sample in unlit])
        lit = np.array([_linear(sample / 65535) for sample in framed[2, 1]])
        light = (lit - base) / (1 - base)
        assert light[0] > light[1] > light[2] > 0
    companion = Path(result["editable_companion"]["directory"])
    expected = export.read_rgb16(companion / "result_rgb16.tif")
    np.testing.assert_array_equal(framed[1:5, 2:8], expected)
    assert (expected[1, 0] > 0).all()
    assert deliver(project, applied["revision"], **options)["reused"]
    notes = (companion / "README.txt").read_text()
    replay = notes.split("BEGIN PYTHON REPLAY\n", 1)[1].split("\nEND PYTHON REPLAY", 1)[0]
    detached = tmp_path / "outside-project"
    shutil.copytree(companion, detached)
    runner = tmp_path / "replay-authored.py"
    runner.write_text(replay)
    project.rename(tmp_path / "offline")
    (tmp_path / "source.tif").unlink()
    monkeypatch.chdir(detached)
    np.testing.assert_array_equal(runpy.run_path(str(runner))["result"], expected)


def test_off_stars_is_versioned_and_editable(tmp_path, monkeypatch):
    save = Image.Image.save

    def save_alpha_nondefault(image, fp, *args, **kwargs):
        if isinstance(fp, Path) and fp.name == "base_alpha16.png":
            kwargs["compress_level"] = 0
        return save(image, fp, *args, **kwargs)

    with monkeypatch.context() as setup:
        setup.setattr(Image.Image, "save", save_alpha_nondefault)
        project, _, base = fixture_project(tmp_path)
    operations.apply_operation(project, stars_request(project, config()))
    off = operations.apply_operation(project, stars_request(project, disable=True))
    output = Path(deliver(project, off["revision"], variants=("editable",))["directory"])
    record = load_record(output)
    assert record["export_version"] == record["encoding"]["version"] == "requested-result-v13"
    assert record["stars"] == off["stars"]
    assert json.loads((output / "stars_settings.json").read_bytes()) == dict(
        config(), enabled=False
    )
    original = saved_asset(project, f"revisions/{base['revision']}/base_alpha16.png").read_bytes()
    stream = io.BytesIO()
    Image.fromarray(scalar16(output / "alpha16.png")).save(stream, format="PNG")
    assert stream.getvalue() != original
    assert (output / "alpha16.png").read_bytes() == original
    assert (
        digest((output / "stars_hard_protection.png").read_bytes())
        == off["stars"]["protection_sha256"]
    )
    assert "scipy" in record["encoding"]["packages"] and "local_texture" not in record["effects"]
    baseline = Path(export.export_project(project)["directory"])
    np.testing.assert_array_equal(
        export.read_rgb16(output / "result_rgb16.tif"),
        export.read_rgb16(baseline / "result_rgb16.tif"),
    )


@pytest.mark.parametrize("mode", ["native", "add-margins", "match-series"])
def test_diagnostics_and_transparent_bypass_stars(tmp_path, mode):
    project, _, base = fixture_project(tmp_path)
    applied = operations.apply_operation(project, stars_request(project, config()))
    options = dict(variants=("black", "transparent", "editable"), **mode_arguments(mode))
    before = Path(deliver(project, base["revision"], **options)["directory"])
    after = deliver(project, applied["revision"], **options)
    output = Path(after["directory"])
    assert (output / "transparent_RGBA8_VIEW.png").read_bytes() == (
        before / "transparent_RGBA8_VIEW.png"
    ).read_bytes()
    np.testing.assert_array_equal(
        export.read_rgb16(output / "black_rgb16.tif"), export.read_rgb16(before / "black_rgb16.tif")
    )
    assert np.any(
        export.read_rgb16(output / "result_rgb16.tif")
        != export.read_rgb16(before / "result_rgb16.tif")
    )
    if mode == "add-margins":
        x, y, right, bottom = load_record(output)["source_rect_xyxy"]
        child = Path(after["editable_companion"]["directory"])
        np.testing.assert_array_equal(
            export.read_rgb16(output / "result_rgb16.tif")[y:bottom, x:right],
            export.read_rgb16(child / "result_rgb16.tif"),
        )
    assert deliver(project, applied["revision"], **options)["reused"]


def test_series_guard_precedes_stars_decode_and_companion_publication(tmp_path, monkeypatch):
    from blackmask import series_framing, stars_store

    project, _, _ = fixture_project(tmp_path)
    applied = operations.apply_operation(project, stars_request(project, config()))
    existing = Path(deliver(project, applied["revision"])["directory"])
    before = {p.name: p.read_bytes() for p in existing.iterdir()}

    def reject(sampling, native_wh, value, **kwargs):
        assert native_wh == (6, 4) and sampling.layout.output_dimensions_wh == (40, 50)
        assert value == config()
        raise ProjectError("reject actual Stars series geometry")

    def forbidden(*args, **kwargs):
        pytest.fail("allocated Stars/Series or published native companion before series preflight")

    monkeypatch.setattr(series_framing, "preflight_series_stars", reject)
    monkeypatch.setattr(stars_store, "saved_stars", forbidden)
    monkeypatch.setattr(series_framing, "render_series", forbidden)
    monkeypatch.setattr(export, "_export_native_locked", forbidden)
    with pytest.raises(ProjectError, match="reject actual Stars series geometry"):
        deliver(
            project, applied["revision"], variants=("editable",), **mode_arguments("match-series")
        )
    assert {p.name: p.read_bytes() for p in existing.iterdir()} == before
    assert list(existing.parent.iterdir()) == [existing]


@pytest.mark.parametrize("mode,primary_visits", [("add-margins", 72), ("match-series", 60)])
def test_framed_editable_stars_admits_only_missing_render_work(
    tmp_path, monkeypatch, mode, primary_visits
):
    from test_cache_management import inventory, predictions

    from blackmask import stars, stars_store

    project, _, _ = fixture_project(tmp_path)
    value = dict(settings(lift=True), star_count=0)
    value["relief"]["lift_oval"].update(center_xy=[3, 2], radii_xy=[6, 4])
    revision = operations.apply_operation(project, stars_request(project, value))["revision"]
    options = mode_arguments(mode)
    if mode == "match-series":
        # The positive alpha is 5x4. Translate it onto a 5x4 canvas at native scale.
        options["series"].update(
            output_width_px=5,
            output_height_px=4,
            side_margin_tenths_percent=0,
            minimum_vertical_margin_tenths_percent=0,
        )
    # One full oval: a relief cell, an optical lock and an output lock per pixel.
    native_visits = 3 * 6 * 4

    def budget(limit):
        monkeypatch.setattr(stars, "STARS_MAX_VISITS", limit)
        monkeypatch.setattr(export, "STARS_MAX_VISITS", limit)

    def forbidden(*args, **kwargs):
        pytest.fail("started a Stars operand or writer for an inadmissible pair")

    budget(primary_visits)
    standalone = deliver(project, revision, **options)
    assert not standalone["reused"] and "editable_companion" not in standalone
    assert predictions(project)
    preserved = inventory(project)
    directories = set((project / "exports").iterdir())
    budget(primary_visits + native_visits - 1)
    with monkeypatch.context() as guard:
        guard.setattr(stars_store, "saved_stars", forbidden)
        guard.setattr(export, "_write_delivery", forbidden)
        with pytest.raises(ProjectError, match="100 million"):
            deliver(project, revision, variants=("editable",), **options)
    assert inventory(project) == preserved
    assert set((project / "exports").iterdir()) == directories

    budget(primary_visits + native_visits)
    pair = deliver(project, revision, variants=("editable",), **options)
    assert not pair["reused"]
    child = Path(pair["editable_companion"]["directory"])
    primary = Path(pair["directory"])
    child_bytes, primary_bytes = inventory(child), inventory(primary)
    assert child_bytes and primary_bytes
    budget(0)
    with monkeypatch.context() as guard:
        guard.setattr(export, "_write_delivery", forbidden)
        reused = deliver(project, revision, variants=("editable",), **options)
    assert reused == {**pair, "reused": True}

    primary.rename(tmp_path / "original-primary")
    budget(primary_visits)
    with monkeypatch.context() as guard:
        guard.setattr(export, "_export_native_locked", forbidden)
        rebuilt = deliver(project, revision, variants=("editable",), **options)
    assert rebuilt == pair
    assert inventory(child) == child_bytes and inventory(primary) == primary_bytes


def test_camera_size_stars_delivery_uses_one_work_limit_for_both_views():
    from blackmask.series_framing import SeriesLayout, series_sampling_plan
    from blackmask.stars import StarViewport

    side = 4096
    size = (side, side)
    value = dict(settings(lift=True), star_count=0)
    value["relief"]["lift_oval"].update(center_xy=[side / 2, side / 2], radii_xy=[side, side])
    layout = SeriesLayout(
        (0, 0, *size),
        size,
        1.0,
        (0.0, 0.0),
        (0.0, 0.0, *size),
        (0.0, 0.0, 0.0, 0.0),
        "side-margins-matched",
        True,
    )
    sampling = series_sampling_plan(layout)
    retained = side * side * 8
    assert (
        export.preflight_native_stars(
            value,
            size,
            StarViewport(size, (0, 0), (1, 1)),
            retained_bytes=retained,
            additional_native_bytes=side * side,
        )
        == 3 * side * side
    )
    export._preflight_delivery_stars(
        value, size, sampling, retained_bytes=retained, needs_native_companion=False
    )
    # Each identity render fits at 50,331,648 visits. Together they need 100,663,296.
    with pytest.raises(ProjectError, match="Combined Stars delivery"):
        export._preflight_delivery_stars(
            value, size, sampling, retained_bytes=retained, needs_native_companion=True
        )


def reference_relief(foreground, alpha, locked, relief):
    def weight(oval, x, y):
        if oval is None:
            return 0
        dx, dy = x - oval["center_xy"][0], y - oval["center_xy"][1]
        rx, ry = oval["radii_xy"]
        angle = math.radians(oval["rotation_degrees"])
        c, s = math.cos(angle), math.sin(angle)
        r = math.hypot((dx * c + dy * s) / rx, (-dx * s + dy * c) / ry)
        z = min(1, max(0, (1 - r) / oval["softness"]))
        return z * z * (3 - 2 * z)

    relieved = foreground.copy()
    for y, x in np.ndindex(alpha.shape):
        ev = relief["lift_ev"] * weight(relief["lift_oval"], x, y) - relief["shade_ev"] * weight(
            relief["shade_oval"], x, y
        )
        if ev and alpha[y, x] and not locked[y, x]:
            relieved[y, x] = _expected_rgb16(foreground[y, x], ev)
    return relieved


def reference_particles(incoming, alpha, locked, value):
    # Scalar unit-cell reference, including the compact profile antiderivative
    # and the independent catalog domains. Uses no production Stars code.
    h, w = alpha.shape

    def integrated(x, y, centre_x, centre_y, sx, sy):
        return integral(x, x + 1, centre_x, sx, w) * integral(y, y + 1, centre_y, sy, h)

    # This tiny fixture fits the midpoint grid at full resolution.
    assert w <= 128 and h <= 128
    r = max(1.0, 0.4 * math.sqrt(float(alpha.sum()) / (65535 * math.pi)))
    survival = np.ones((h, w))
    mask = 2**32 - 1
    for name, count, salt in (
        ("base", value["star_count"], 0x53544152),
        ("near", 4, 0x4E454152),
        ("far", 12, 0x46415221),
    ):
        if name != "base" and value["depth"]["placement"] not in (name, "both"):
            continue
        for i in range(count):
            uniforms = []
            for channel in range(5):
                bits = ((i * 0x9E3779B1) ^ (channel * 0x85EBCA77) ^ value["seed"] ^ salt) & mask
                bits = ((bits ^ (bits >> 16)) * 0x7FEB352D) & mask
                bits = ((bits ^ (bits >> 15)) * 0x846CA68B) & mask
                uniforms.append(((bits ^ (bits >> 16)) + 0.5) / 2**32)
            u, v, us, ua, ticket = uniforms
            centre_x, centre_y = w * u, h * v
            if name == "base":
                sigma, amplitude = (
                    (0.40 + 0.50 * us, 0.40 + 0.60 * ua)
                    if i < 192
                    else (0.15 + 0.20 * us, 0.08 + 0.17 * ua)
                )
            elif name == "near":
                sigma, amplitude = 2 + 3 * us, 0.04 + 0.06 * ua
            else:
                sigma, amplitude = 0.75 + 1.25 * us, 0.08 + 0.12 * ua
            sigma *= min(w, h) / 1024
            components: list[tuple[float, float, float]] = [(1, 1, 1)]
            if name == "base" and i in (0, 64, 128):
                components = [(0.8, 1, 1), (0.1, 3, 0.16), (0.1, 0.16, 3)]
            front = 0.0
            centre = alpha[int(centre_y), int(centre_x)]
            if name != "far" and centre:
                coverage = vector_x = vector_y = 0.0
                for ring in range(8):
                    radius = r * math.sqrt((ring + 0.5) / 8)
                    for spoke in range(32):
                        angle = math.tau * (spoke + (ring % 2) / 2) / 32
                        dx, dy = math.cos(angle), math.sin(angle)
                        col = min(w - 1, max(0, math.floor(centre_x + radius * dx)))
                        row = min(h - 1, max(0, math.floor(centre_y + radius * dy)))
                        a = int(alpha[row, col]) / 65535
                        coverage += a
                        vector_x += a * dx
                        vector_y += a * dy

                def smooth(t):
                    z = min(1, max(0, t))
                    return z**2 * (3 - 2 * z)

                bias = math.hypot(vector_x, vector_y) / coverage if coverage else 0.0
                if ticket < 0.01 + 0.69 * smooth((0.85 - coverage / 256) / 0.50) * smooth(
                    (bias - 0.20) / 0.59
                ):
                    front = int(centre) / 65535
            energy = sum(k * sx * sy for k, sx, sy in components)
            for y, x in np.ndindex(alpha.shape):
                profile = sum(
                    k * integrated(x, y, centre_x, centre_y, sigma * sx, sigma * sy)
                    for k, sx, sy in components
                )
                visibility = 1 - alpha[y, x] / 65535
                mean = (1 - front) * visibility * profile
                if front:
                    core = integrated(x, y, centre_x, centre_y, sigma, sigma)
                    halo = integrated(x, y, centre_x, centre_y, 3 * sigma, 3 * sigma)
                    mean += front * energy * (0.8 * core + 0.2 / 9 * halo)
                strength = value["depth"]["amount"] if name != "base" else 1
                survival[y, x] *= 1 - value["amount"] * strength * amplitude * mean
    result = incoming.copy()
    for y, x in np.ndindex(alpha.shape):
        if survival[y, x] < 1 and not locked[y, x]:
            linear = [_linear(v / 65535) for v in incoming[y, x]]
            result[y, x] = [
                round(_srgb(v + (1 - v) * (1 - survival[y, x])) * 65535) for v in linear
            ]
    return result


def test_editable_native_replay_of_both_stages(tmp_path, monkeypatch):
    project, _, _ = fixture_project(tmp_path)
    operations.apply_operation(project, exposure_request(project))
    fade = dict(spatial_settings(6, 4), preserve_highlights=0.8)
    operations.apply_operation(project, spatial_request(project, fade, candidate=True))
    operations.apply_operation(project, cloud_request(project))
    operations.apply_operation(project, mist_request(project))
    applied = operations.apply_operation(project, stars_request(project, config()))
    original = Path(deliver(project, applied["revision"], variants=("editable",))["directory"])
    directory = tmp_path / "detached"
    shutil.copytree(original, directory)
    project.rename(tmp_path / "project-offline")
    (tmp_path / "source.tif").rename(tmp_path / "source-offline")

    def read(name):
        return json.loads((directory / name).read_bytes())

    def plane(name):
        return scalar16(directory / name)

    lock = np.asarray(Image.open(directory / "stars_hard_protection.png")) != 0
    alpha = plane("alpha16.png")
    f = export.read_rgb16(directory / "foreground_rgb16.tif")
    assert digest(f.tobytes()) == read("manifest.json")["pre_relief_pixel_sha256"]
    assert np.any(f != export.read_rgb16(directory / "unexposed_foreground_rgb16.tif"))
    value = read("stars_settings.json")
    relieved = reference_relief(f, alpha, lock, value["relief"])
    assert np.any(relieved != f)
    spatial = SpatialFadeOperands(
        plane("spatial_fade_weight16.png"),
        plane("spatial_fade_protection16.png") != 0,
        read("spatial_fade_settings.json"),
    )
    q = spatial_fade_amount(f, alpha, spatial)
    assert np.any(q != spatial_fade_amount(relieved, alpha, spatial))
    backdrop = export.read_rgb16(directory / "background_rgb16.tif")
    a = (alpha.astype(float) / 65535)[..., None]
    pre = np.rint(blend_background_float(relieved, backdrop, q) * a + backdrop * (1 - a)).astype(
        np.uint16
    )
    cloud = CloudOperands(
        plane("cloud_density16.png"),
        plane("cloud_light16.png"),
        plane("cloud_clear16.png"),
        read("cloud_settings.json"),
        read("cloud_area.json"),
        (6, 4),
    )
    cloudy = blend_cloud_into_result(pre.copy(), cloud)
    misty = blend_mist_into_result(
        cloudy.copy(),
        plane("mist_density16.png"),
        plane("mist_clear16.png"),
        read("mist_settings.json"),
    )
    rebuilt = reference_particles(misty, alpha, lock, value)
    assert np.any(cloudy != pre) and np.any(misty != cloudy) and np.any(rebuilt != misty)
    np.testing.assert_array_equal(rebuilt, export.read_rgb16(directory / "result_rgb16.tif"))
    # The portable recipe in the delivered notes executes using only delivered operands.
    notes = (directory / "README.txt").read_text()
    snippet = notes.split("BEGIN PYTHON REPLAY\n", 1)[1].split("\nEND PYTHON REPLAY", 1)[0]
    runner = tmp_path / "replay.py"
    runner.write_text(snippet)
    monkeypatch.chdir(directory)
    variables = runpy.run_path(str(runner))
    np.testing.assert_array_equal(rebuilt, variables["result"])


def refresh_request_claims(directory, record):
    pure = {
        k: v
        for k, v in record.items()
        if k not in {"identity_sha256", "files", "editable_companion"}
    }
    record["identity_sha256"] = digest(_json_bytes(pure))
    notes = directory / "README.txt"
    notes.write_bytes(export._delivery_notes(record))
    for name, metadata in record["files"].items():
        raw = (directory / name).read_bytes()
        metadata.update(sha256=digest(raw), bytes=len(raw))
    (directory / "manifest.json").write_bytes(_json_bytes(record))


@pytest.mark.parametrize(
    "damage",
    [
        "export_version",
        "encoding_version",
        "settings",
        "alpha",
        "protection",
        "foreground",
        "chain",
        "missing",
    ],
)
def test_rehashed_stars_substitution_blocks_reuse_inspect_and_clear(tmp_path, damage):
    project, _, _ = fixture_project(tmp_path)
    applied = operations.apply_operation(project, stars_request(project, config()))
    options = {"variants": ("editable",)}
    directory = Path(deliver(project, applied["revision"], **options)["directory"])
    assert operations.inspect_processing_cache(project)["blockers"] == []
    record = load_record(directory)
    if damage == "export_version":
        record["export_version"] = "requested-result-v10"
    elif damage == "encoding_version":
        record["encoding"]["version"] = "requested-result-v10"
    elif damage == "missing":
        del record["stars"], record["effects"]["stars"]
    elif damage == "chain":
        record["stars_compositing_chain"] = record["stars_compositing_chain"][::-1]
    elif damage == "foreground":
        path = directory / "foreground_rgb16.tif"
        rgb = export.read_rgb16(path)
        rgb[1, 1, 1] ^= 1000
        write_developed(path, rgb)
        record["pre_relief_pixel_sha256"] = digest(rgb.tobytes())
    else:
        filename, key = {
            "settings": ("stars_settings.json", "settings_sha256"),
            "alpha": ("alpha16.png", "alpha_sha256"),
            "protection": ("stars_hard_protection.png", "protection_sha256"),
        }[damage]
        path = directory / filename
        if damage == "settings":
            record["stars"]["settings"]["seed"] += 1
            path.write_bytes(_json_bytes(record["stars"]["settings"]))
        else:
            pixels = np.array(Image.open(path))
            pixels[1, 1] ^= 255
            Image.fromarray(pixels).save(path)
        record["stars"][key] = digest(path.read_bytes())
        record["effects"]["stars"]["record_sha256"] = digest(_json_bytes(record["stars"]))
    refresh_request_claims(directory, record)
    with pytest.raises(ProjectError):
        deliver(project, applied["revision"], **options)
    report = operations.inspect_processing_cache(project)
    assert report["blockers"]
    with pytest.raises(ProjectError, match="Processing context blocks clearing"):
        operations.clear_processing_cache(project, report["candidate_digest"])


@pytest.mark.parametrize("damage", ["missing", "redirect"])
def test_framed_cache_rebuilds_actual_native_child(tmp_path, damage):
    project, _, _ = fixture_project(tmp_path)
    applied = operations.apply_operation(project, stars_request(project, config()))
    options = dict(variants=("editable",), **mode_arguments("add-margins"))
    delivered = deliver(project, applied["revision"], **options)
    primary = Path(delivered["directory"])
    child = Path(delivered["editable_companion"]["directory"])
    other = Path(deliver(project, applied["revision"], variants=("black", "editable"))["directory"])
    assert operations.inspect_processing_cache(project)["blockers"] == []
    if damage == "missing":
        child.rename(tmp_path / "removed-child")
    else:
        other_record = load_record(other)
        record = load_record(primary)
        record["editable_companion_request"] = {
            "directory_name": other.name,
            "identity_sha256": other_record["identity_sha256"],
        }
        record["editable_companion"] = {
            "directory_name": other.name,
            "manifest_sha256": digest((other / "manifest.json").read_bytes()),
            "files_sha256": {k: v["sha256"] for k, v in other_record["files"].items()},
        }
        refresh_request_claims(primary, record)
    with pytest.raises(ProjectError):
        deliver(project, applied["revision"], **options)
    report = operations.inspect_processing_cache(project)
    assert report["blockers"]
    with pytest.raises(ProjectError, match="Processing context blocks clearing"):
        operations.clear_processing_cache(project, report["candidate_digest"])


def test_cache_checks_stars_only_selection_without_materializing_native_layers(
    tmp_path, monkeypatch
):
    project, _, _ = fixture_project(tmp_path)
    applied = operations.apply_operation(project, stars_request(project, config()))
    deliver(project, applied["revision"], variants=("editable",))

    def forbidden(*args, **kwargs):
        pytest.fail("cache opened full native render layers for a plain selected TIFF")

    monkeypatch.setattr(export, "validated_layer_inputs", forbidden)
    assert operations.inspect_processing_cache(project)["blockers"] == []


def test_rehashed_editable_pixel_substitution_without_changed_request(tmp_path):
    project, _, _ = fixture_project(tmp_path)
    applied = operations.apply_operation(project, stars_request(project, config()))
    output = Path(deliver(project, applied["revision"], variants=("editable",))["directory"])
    rgb = export.read_rgb16(output / "foreground_rgb16.tif")
    rgb[1, 2, 1] ^= 111
    write_developed(output / "foreground_rgb16.tif", rgb)
    refresh_request_claims(output, load_record(output))
    with pytest.raises(ProjectError, match="pre-relief pixels"):
        deliver(project, applied["revision"], variants=("editable",))
    assert "pre-relief pixels" in str(operations.inspect_processing_cache(project)["blockers"])


def test_cache_analytic_budget_rejects_before_foreground_selection(tmp_path, monkeypatch):
    from blackmask import effects

    project, _, _ = fixture_project(tmp_path)
    operations.apply_operation(project, exposure_request(project))
    applied = operations.apply_operation(project, stars_request(project, config()))
    output = Path(deliver(project, applied["revision"], variants=("editable",))["directory"])
    before = (output / "manifest.json").read_bytes()
    monkeypatch.setattr(export, "_CACHE_STARS_REPLAY_BUDGET", 1024, raising=False)

    def forbidden(*args, **kwargs):
        pytest.fail("cache allocated a selected native foreground before replay admission")

    monkeypatch.setattr(effects, "selected_foreground", forbidden)
    report = operations.inspect_processing_cache(project)
    assert "Stars cache" in str(report["blockers"])
    with pytest.raises(ProjectError, match="Stars cache"):
        operations.clear_processing_cache(project, report["candidate_digest"])
    assert (output / "manifest.json").read_bytes() == before


def test_rehashed_backdrop_substitution_rejected_before_detached_replay(tmp_path):
    project, _, _ = fixture_project(tmp_path)
    applied = operations.apply_operation(project, stars_request(project, config()))
    output = Path(deliver(project, applied["revision"], variants=("editable",))["directory"])
    path = output / "background_rgb16.tif"
    swapped = export.read_rgb16(path)
    swapped[0, 0, 1] ^= 725
    write_developed(path, swapped)
    refresh_request_claims(output, load_record(output))
    with pytest.raises(ProjectError):
        deliver(project, applied["revision"], variants=("editable",))
    assert operations.inspect_processing_cache(project)["blockers"]


def test_exact_mask_validation_avoids_unbounded_ancillary_decode(tmp_path, monkeypatch):
    project, _, _ = fixture_project(tmp_path)
    applied = operations.apply_operation(project, stars_request(project, config()))
    output = Path(deliver(project, applied["revision"], variants=("editable",))["directory"])
    original = Image.open

    def without_ancillary(fp, *args, **kwargs):
        if (
            isinstance(fp, Path)
            and fp.parent == output
            and fp.name in {"stars_hard_protection.png", "alpha16.png"}
        ):
            pytest.fail(
                "opened complete PNG ancillary data while validating byte-bound Stars operand"
            )
        return original(fp, *args, **kwargs)

    monkeypatch.setattr(Image, "open", without_ancillary)
    assert deliver(project, applied["revision"], variants=("editable",))["reused"]
    assert operations.inspect_processing_cache(project)["blockers"] == []


@pytest.mark.parametrize("has_stars", [False, True])
def test_compact_delivery_derives_presence_from_revision(tmp_path, has_stars):
    project, _, parent = fixture_project(tmp_path)
    applied = operations.apply_operation(project, stars_request(project, config()))
    revision, donor = (applied, parent) if has_stars else (parent, applied)
    directory = Path(deliver(project, revision["revision"])["directory"])
    other = Path(deliver(project, donor["revision"])["directory"])
    record, substitute = load_record(directory), load_record(other)
    for key in (
        "export_version",
        "encoding",
        "stars",
        "stars_compositing_chain",
        "pre_relief_pixel_sha256",
        "result_compositing",
        "effects",
    ):
        if key in substitute:
            record[key] = substitute[key]
        else:
            record.pop(key, None)
    refresh_request_claims(directory, record)
    with pytest.raises(ProjectError):
        deliver(project, revision["revision"])
    report = operations.inspect_processing_cache(project)
    assert report["blockers"]
    with pytest.raises(ProjectError):
        operations.clear_processing_cache(project, report["candidate_digest"])


def test_native_companion_admission_can_reject_a_fitting_projection(tmp_path, monkeypatch):
    from blackmask import stars_store

    project, _, _ = fixture_project(tmp_path)
    applied = operations.apply_operation(project, stars_request(project, config()))
    options = mode_arguments("match-series")
    flat = Path(deliver(project, applied["revision"], **options)["directory"])
    before = {p.name: p.read_bytes() for p in flat.iterdir()}

    def reject(value, size, crops, **kwargs):
        assert size == (6, 4) and crops == [[0, 0, 6, 4]]
        raise ProjectError("native companion exceeds native work limit")

    def forbidden(*args, **kwargs):
        pytest.fail("decoded Stars before checking native companion")

    monkeypatch.setattr(export, "preflight_native_views", reject)
    monkeypatch.setattr(stars_store, "saved_stars", forbidden)
    with pytest.raises(ProjectError, match="native companion exceeds"):
        deliver(project, applied["revision"], variants=("editable",), **options)
    assert list(flat.parent.iterdir()) == [flat]
    assert {p.name: p.read_bytes() for p in flat.iterdir()} == before


def check_intact_cache_clear(project):
    from test_cache_management import predictions

    predictions(project)
    report = operations.inspect_processing_cache(project)
    assert report["blockers"] == [] and report["candidates"]
    cleared = operations.clear_processing_cache(project, report["candidate_digest"])
    assert cleared["status"] == "cleared" and cleared["removed"]


def test_tiled_rgb16_native_delivery_reuse_and_cache(tmp_path, monkeypatch):
    original = tifffile.imwrite

    def tiled(path, data, *args, **kwargs):
        if data.dtype == np.uint16 and data.ndim == 3:
            kwargs.update(tile=(16, 16), byteorder=">")
        return original(path, data, *args, **kwargs)

    with monkeypatch.context() as setup:
        setup.setattr(tifffile, "imwrite", tiled)
        project, _, _ = fixture_project(tmp_path)
    revision = operations.apply_operation(project, stars_request(project, config()))["revision"]
    output = Path(deliver(project, revision, variants=("editable",))["directory"])
    assert deliver(project, revision, variants=("editable",))["reused"]
    pixels = export.read_rgb16(output / "foreground_rgb16.tif")
    assert digest(pixels.tobytes()) == load_record(output)["pre_relief_pixel_sha256"]
    check_intact_cache_clear(project)


@pytest.mark.parametrize(
    "shape,tile,byteorder", [((35, 49), (16, 16), ">"), ((3, 34001), (16, 256), "<")]
)
def test_tiff_pixel_digest_hashes_logical_raster_without_full_page(
    tmp_path, monkeypatch, shape, tile, byteorder
):
    from blackmask.ingest import srgb_profile

    pixels = np.random.default_rng(421).integers(0, 65536, size=(*shape, 3), dtype=np.uint16)
    path = tmp_path / "tiled.tif"
    profile = srgb_profile()
    tifffile.imwrite(
        path,
        pixels,
        photometric="rgb",
        tile=tile,
        byteorder=byteorder,
        extratags=[(34675, "B", len(profile), profile, False)],
    )
    decoded = tifffile.imread(path)
    original_read = tifffile.FileHandle.read

    def bounded_read(handle, size=-1, /):
        assert 0 <= size <= 65536
        return original_read(handle, size)

    def forbidden(*args, **kwargs):
        pytest.fail("materialized a complete RGB page")

    monkeypatch.setattr(tifffile.TiffPage, "asarray", forbidden)
    monkeypatch.setattr(tifffile.FileHandle, "read", bounded_read)
    assert export._tiff_pixel_digest(path, (shape[1], shape[0])) == digest(decoded.tobytes())


def test_packed_categorical_protection_in_stars_and_cloud_editable(tmp_path, monkeypatch):
    from test_matte_operations import approve, run_matte
    from test_operations import edits, request

    original = Image.Image.save

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    def packed(image, path, *args, **kwargs):
        if not isinstance(path, Path) or not path.as_posix().endswith("supports/protection.png"):
            return original(image, path, *args, **kwargs)
        pixels = np.asarray(image)
        assert set(np.unique(pixels)) <= {0, 255}
        h, w = pixels.shape
        rows = bytearray()
        for row in pixels:
            rows.append(0)
            for x in range(0, w, 2):
                rows.append(
                    ((int(row[x]) // 17) << 4) | (int(row[x + 1]) // 17 if x + 1 < w else 0)
                )
        path.write_bytes(
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 4, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows))
            + chunk(b"IEND", b"")
        )

    with monkeypatch.context() as setup:
        setup.setattr(Image.Image, "save", packed)
        project, _, parent = fixture_project(tmp_path)
        locks = edits(
            project,
            [
                {
                    "id": "subject-lock",
                    "role": "lock",
                    "shape": "point",
                    "xy": [2, 1],
                    "revision": parent["revision"],
                }
            ],
        )
        prepared = operations.apply_operation(project, request(project, guide_edits_file=locks))
        approve(project, prepared)
        run_matte(project)
    operations.apply_operation(project, cloud_request(project))
    applied = operations.apply_operation(project, stars_request(project, config()))
    revision = applied["revision"]
    original_lock = saved_asset(
        project, f"revisions/{revision}/supports/protection.png"
    ).read_bytes()
    output = Path(deliver(project, revision, variants=("editable",))["directory"])
    for name in ("stars_hard_protection.png", "cloud_hard_protection.png"):
        assert (output / name).read_bytes() == original_lock
        assert load_record(output)["files"][name]["precision_bits"] == original_lock[24] == 4
        with Image.open(output / name) as image:
            assert image.mode == "L" and set(np.unique(np.asarray(image))) == {0, 255}
    assert deliver(project, revision, variants=("editable",))["reused"]
    check_intact_cache_clear(project)


def test_stars_with_disabled_texture_validates_untextured_pixels_without_full_frame(
    tmp_path, monkeypatch
):
    from test_texture import SETTINGS
    from test_texture_project import texture_request

    project, _, _ = fixture_project(tmp_path)
    operations.apply_operation(project, texture_request(project))
    operations.apply_operation(
        project, texture_request(project, settings=SETTINGS | {"enabled": False}, mode="disable")
    )
    applied = operations.apply_operation(project, stars_request(project, config()))
    output = Path(deliver(project, applied["revision"], variants=("editable",))["directory"])
    path = output / "untextured_foreground_rgb16.tif"
    original = tifffile.TiffPage.asarray

    def forbid_full_member(page, *args, **kwargs):
        if page.parent.filehandle.path == str(path):
            pytest.fail("materialized the complete delivered untextured TIFF")
        return original(page, *args, **kwargs)

    monkeypatch.setattr(tifffile.TiffPage, "asarray", forbid_full_member)
    assert deliver(project, applied["revision"], variants=("editable",))["reused"]
    check_intact_cache_clear(project)
    altered = export.read_rgb16(output / "foreground_rgb16.tif")
    altered[1, 1, 1] ^= 231
    write_developed(path, altered)
    refresh_request_claims(output, load_record(output))
    with pytest.raises(ProjectError, match="Local texture input pixels"):
        deliver(project, applied["revision"], variants=("editable",))
    report = operations.inspect_processing_cache(project)
    assert "Local texture input pixels" in str(report["blockers"])
    with pytest.raises(ProjectError, match="Local texture input pixels"):
        operations.clear_processing_cache(project, report["candidate_digest"])


@pytest.mark.parametrize("separate", [False, True])
def test_tiff_pixel_digest_gapped_strips_and_decoded_sample_order(tmp_path, separate):
    from blackmask.ingest import srgb_profile

    # The shared RGB16 reader uses page.asarray()'s sample order. Keep that
    # order even for a page with three separately stored planes.
    data = np.random.default_rng(17).integers(0, 65536, (3, 7, 3), np.uint16)
    profile = srgb_profile()
    path = tmp_path / "gapped.tif"
    tifffile.imwrite(
        path,
        data,
        photometric="rgb",
        planarconfig="separate" if separate else "contig",
        rowsperstrip=1,
        byteorder=">",
        extratags=[(34675, "B", len(profile), profile, False)],
    )
    with tifffile.TiffFile(path, mode="r+") as tiff:
        page = tiff.pages[0]
        assert isinstance(page, tifffile.TiffPage)
        positions = []
        for start, count in zip(page.dataoffsets, page.databytecounts, strict=True):
            tiff.filehandle.seek(start)
            row = tiff.filehandle.read(count)
            tiff.filehandle.seek(0, 2)
            tiff.filehandle.write(b"\0" * 8)
            positions.append(tiff.filehandle.tell())
            tiff.filehandle.write(row)
        page.tags["StripOffsets"].overwrite(tuple(positions))
    decoded = export.read_rgb16(path)
    np.testing.assert_array_equal(data, decoded)
    assert export._tiff_pixel_digest(path, (7, 3)) == digest(decoded.tobytes())


def test_malformed_tiff_segment_table_is_a_delivery_validation_error(tmp_path):
    from test_cache_management import predictions

    from blackmask.ingest import srgb_profile

    project, _, _ = fixture_project(tmp_path)
    revision = operations.apply_operation(project, stars_request(project, config()))["revision"]
    output = Path(deliver(project, revision, variants=("editable",))["directory"])
    path = output / "foreground_rgb16.tif"
    pixels = export.read_rgb16(path)
    profile = srgb_profile()
    tifffile.imwrite(
        path,
        pixels,
        rowsperstrip=1,
        photometric="rgb",
        extratags=[(34675, "B", len(profile), profile, False)],
    )
    with tifffile.TiffFile(path, mode="r+") as tiff:
        page = tiff.pages[0]
        assert isinstance(page, tifffile.TiffPage)
        page.tags["StripOffsets"].overwrite(page.dataoffsets[:-1])
    refresh_request_claims(output, load_record(output))
    candidates = predictions(project)
    before = {p: p.read_bytes() for p in (*output.iterdir(), *candidates)}
    with pytest.raises(ProjectError, match="segment table"):
        deliver(project, revision, variants=("editable",))
    report = operations.inspect_processing_cache(project)
    assert "segment table" in str(report["blockers"])
    with pytest.raises(ProjectError, match="segment table"):
        operations.clear_processing_cache(project, report["candidate_digest"])
    assert all(path.read_bytes() == data for path, data in before.items())


def write_edge_tile(path, pixels, stored_wh, *, keep_nominal_bytecount=False):
    """Keep all logical pixels but encode the single boundary tile with explicit padding."""
    from blackmask.ingest import srgb_profile

    width, height = stored_wh
    tile = np.zeros((height, width, 3), dtype=">u2")
    tile[: pixels.shape[0], : pixels.shape[1]] = pixels
    profile = srgb_profile()
    tifffile.imwrite(
        path,
        pixels,
        tile=(16, 16),
        byteorder=">",
        photometric="rgb",
        extratags=[(34675, "B", len(profile), profile, False)],
    )
    with tifffile.TiffFile(path, mode="r+") as tiff:
        page = tiff.pages[0]
        assert isinstance(page, tifffile.TiffPage) and len(page.dataoffsets) == 1
        offset = page.dataoffsets[0]
        if not keep_nominal_bytecount:
            page.tags["TileByteCounts"].overwrite(tile.nbytes)
    with path.open("r+b") as stream:
        stream.seek(offset)
        stream.write(tile.tobytes())
        stream.truncate()


@pytest.mark.parametrize("stored_wh", [(6, 4), (16, 4), (16, 16), (16, 17), (16, 5)])
@pytest.mark.parametrize("keep_nominal_bytecount", [False, True])
def test_edge_tile_extent_agrees_with_recorded_tiff_decoder(
    tmp_path, stored_wh, keep_nominal_bytecount
):
    pixels = np.arange(4 * 6 * 3, dtype=np.uint16).reshape(4, 6, 3)
    path = tmp_path / "edge-tile.tif"
    write_edge_tile(path, pixels, stored_wh, keep_nominal_bytecount=keep_nominal_bytecount)
    if stored_wh == (16, 5):
        with pytest.raises(tifffile.TiffFileError):
            export.read_rgb16(path)
        with pytest.raises(ProjectError, match="tile extent"):
            export._tiff_pixel_digest(path, (6, 4))
    else:
        decoded = export.read_rgb16(path)
        np.testing.assert_array_equal(decoded, pixels)
        assert export._tiff_pixel_digest(path, (6, 4)) == digest(decoded.tobytes())


def test_unreadable_edge_tile_blocks_delivery_reuse_and_cache_clear(tmp_path):
    from test_cache_management import predictions

    project, _, _ = fixture_project(tmp_path)
    revision = operations.apply_operation(project, stars_request(project, config()))["revision"]
    output = Path(deliver(project, revision, variants=("editable",))["directory"])
    path = output / "foreground_rgb16.tif"
    write_edge_tile(path, export.read_rgb16(path), (16, 5))
    with pytest.raises(tifffile.TiffFileError):
        export.read_rgb16(path)
    refresh_request_claims(output, load_record(output))
    candidates = predictions(project)
    before = {p: p.read_bytes() for p in (*output.iterdir(), *candidates)}
    with pytest.raises(ProjectError, match="tile extent"):
        deliver(project, revision, variants=("editable",))
    report = operations.inspect_processing_cache(project)
    assert "tile extent" in str(report["blockers"])
    with pytest.raises(ProjectError, match="tile extent"):
        operations.clear_processing_cache(project, report["candidate_digest"])
    assert all(p.read_bytes() == raw for p, raw in before.items())
