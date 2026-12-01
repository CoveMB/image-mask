"""Independent sampling references and live-allocation checks for transformed Stars."""

import math
import weakref
from dataclasses import replace

import numpy as np
import pytest
from scipy.integrate import quad
from test_stars_relief import _linear, _operands, _oval, _srgb

from blackmask import framing
from blackmask import series_framing as series
from blackmask.background import make_background
from blackmask.export import compose_native_result
from blackmask.project import ProjectError
from blackmask.spatial_fade import SpatialFadeOperands
from blackmask.stars import (
    StarsOperands,
    StarViewport,
    blend_stars_into_result,
    default_stars_settings,
    estimate_stars_resources,
    make_star_catalog,
)


def plan(alpha, width, height):
    return series.series_sampling_plan(
        series.compute_series_layout(alpha, series.SeriesSettings("test", width, height, 0, 0))
    )


def authored_background(identifier, x, y, *, placed=False):
    point = {"id": identifier, "center_xy": [x, y], "role": "background", "profile_version": 1}
    if placed:
        point["placement"] = {
            "sha256": "f" * 64,
            "output_dimensions_wh": [1032, 1024],
            "translation_xy": [4, 0],
        }
    return point


def authored_background_operands(alpha, point):
    size = alpha.shape[::-1]
    settings = dict(
        default_stars_settings(), enabled=True, amount=1, star_count=0, authored=[point]
    )
    return StarsOperands(
        settings, make_star_catalog(settings["seed"], size), size, alpha, np.zeros_like(alpha, bool)
    )


@pytest.mark.parametrize("centre_x", [-0.25, 0.25])
def test_background_pin_crosses_the_capture_boundary_once(centre_x):
    size = (1024, 1024)
    y = 496
    alpha = np.zeros(size[::-1], np.uint16)
    alpha[y, 0] = 32768
    fg = np.zeros((*alpha.shape, 3), np.uint16)
    stars = authored_background_operands(
        alpha, authored_background("edge", centre_x, y + 0.5, placed=centre_x < 0)
    )
    native = compose_native_result(fg, alpha, stars=stars)
    margins = framing.Margins(4, 4, 0, 0)
    framed = framing.frame_result(native, None, margins, stars=stars)
    np.testing.assert_array_equal(framed[:, 4:1028], native)
    assert framed[y, 3, 0] > 0 and framed[y, 4, 0] > 0

    from blackmask.presentations import Placement

    layout = Placement((1032, 1024), (4, 0), "ordinary").layout(alpha)
    projected = series.render_series(fg, alpha, series.series_sampling_plan(layout), stars=stars)
    np.testing.assert_array_equal(projected, framed)


@pytest.mark.parametrize(("left", "step"), [(-0.55, 2.0), (-0.40, 0.75)])
def test_crossing_projection_integrates_partial_alpha_and_exterior_with_filter_lock(left, step):
    from test_stars import integral

    size, y = (1024, 1024), 496
    alpha = np.zeros(size[::-1], np.uint16)
    alpha[y, 0] = 32768
    point = authored_background("edge", -0.25, y + 0.5, placed=True)
    stars = authored_background_operands(alpha, point)
    view = StarViewport((1, 1), (left, y), (step, 1))
    support = tuple(np.array([n]) for n in (2, y, 3, y + 1))
    right = left + step
    # Translate the reference integration to a positive interval without a native clip.
    x_mass = integral(left + 10, right + 10, 9.75, 0.95, 20)
    occluded = integral(0, min(1, right), -0.25, 0.95, 3) * 32768 / 65535
    y_mass = integral(0, 1, 0.5, 0.95, 3)
    expected = round(_srgb(0.84 * (x_mass - occluded) * y_mass / step) * 65535)
    assert expected > 1000
    output = blend_stars_into_result(
        np.zeros((1, 1, 3), np.uint16), stars, view, subject_filter_bounds=support
    )
    np.testing.assert_array_equal(output[0, 0], [expected] * 3)
    stars.protection[y, 2] = True
    locked = blend_stars_into_result(
        np.full((1, 1, 3), 1234, np.uint16), stars, view, subject_filter_bounds=support
    )
    np.testing.assert_array_equal(locked[0, 0], [1234] * 3)


def test_series_identity_translation_and_output_gradient():
    alpha = np.full((24, 32), 22001, np.uint16)
    alpha[3:8, 7:9] = 0
    fg = np.full((*alpha.shape, 3), [43109, 5201, 61232], np.uint16)
    stars = _operands((32, 24), alpha=alpha, lift=_oval((15, 12), (8, 6)), count=192, amount=1)
    stars.protection[12, 15] = True
    bg = {"color_srgb": "#60301A", "variation": 0.9}
    sampling = plan(alpha, 40, 24)
    assert sampling.identity and sampling.layout.translation_xy == (4, 0)
    background = make_background((24, 40), bg)
    expected = background.copy()
    expected[:, 4:36] = compose_native_result(
        fg, alpha, background16=background[:, 4:36], stars=stars
    )
    plain = series.render_series(fg, alpha, sampling, background_settings=bg)
    actual = series.render_series(fg, alpha, sampling, background_settings=bg, stars=stars)
    np.testing.assert_array_equal(actual, expected)
    assert np.any(actual != plain)
    np.testing.assert_array_equal(actual[12, 19], plain[12, 19])


@pytest.mark.parametrize("mode", ["frozen-fade", "inward-shading"])
def test_resized_relief_uses_grouped_rgb_and_frozen_fade(mode):
    # The interior is constant. An interpolating Lanczos filter therefore gives its
    # float32 constant operand, independent of its particular kernel coefficients.
    alpha = np.full((24, 24), 31001, np.uint16)
    color = [52001, 25001, 41109]
    fg = np.full((24, 24, 3), color, np.uint16)
    stars = _operands((24, 24), alpha=alpha, lift=_oval((12, 12), (8, 8), softness=0.05))
    sampling = plan(alpha, 48, 48)
    bg = {"color_srgb": "#132537", "variation": 0.0}
    weights = np.full_like(alpha, 37117)
    if mode == "frozen-fade":
        fade = SpatialFadeOperands(
            weights,
            np.zeros_like(alpha, bool),
            {"enabled": True, "stale": False, "settings": {"preserve_highlights": 0.87}},
        )
        weight, opacity = None, 0.0
        t = max(
            0,
            min(
                1,
                (
                    sum(
                        w * _linear(c / 65535)
                        for w, c in zip([0.2126, 0.7152, 0.0722], color, strict=True)
                    )
                    - 0.1
                )
                / 0.65,
            ),
        )
        q = 37117 / 65535 * (1 - 0.87 * t * t * (3 - 2 * t))
        factor = 1.0
    else:
        fade, weight, opacity = None, weights, 0.63
        q = 0
        factor = 1 - 0.63 * 37117 / 65535
    cov = 31001 / 65535
    a = float(np.float32(cov))
    q = float(np.float32(cov * q)) / a
    linear = [_linear(float(np.float32(c * cov * factor)) / (a * 65535)) for c in color]
    gain = 1 + (math.sqrt(2) - 1) * (1 - max(linear))
    expected = []
    for source, back in zip(linear, [19, 37, 55], strict=True):
        changed = _srgb(source * gain * (1 - q) + _linear(back / 255) * q)
        expected.append(round(a * changed * 65535 + (1 - a) * back * 257))
    actual = series.render_series(
        fg,
        alpha,
        sampling,
        stars=stars,
        background_settings=bg,
        spatial_fade=fade,
        weight16=weight,
        opacity=opacity,
    )
    np.testing.assert_array_equal(actual[24, 24], expected)
    plain = series.render_series(
        fg,
        alpha,
        sampling,
        background_settings=bg,
        spatial_fade=fade,
        weight16=weight,
        opacity=opacity,
    )
    np.testing.assert_array_equal(actual[:5], plain[:5])


def test_projected_lock_union():
    a = np.full((24, 24), 65535, np.uint16)
    fg = np.full((24, 24, 3), [31307, 22771, 40201], np.uint16)
    stars = _operands((24, 24), alpha=a, lift=_oval((12, 12), (15, 15), softness=0.05))
    stars.protection[12, 12] = True
    p = plan(a, 48, 48)
    actual = series.render_series(fg, a, p, stars=stars)
    plain = series.render_series(fg, a, p)
    # The [14,14.5) optical footprint is disjoint from native lock x=12.
    # Its sampled subject still sees that cell through the Lanczos support.
    np.testing.assert_array_equal(actual[24, 28], plain[24, 28])
    np.testing.assert_array_equal(actual[24, 24], plain[24, 24])
    assert np.all(actual[24, 34] > plain[24, 34])


def test_margins_and_reduced_preview():
    a = np.full((6, 8), 65535, np.uint16)
    ordinary = np.full((6, 8, 3), 80 * 257, np.uint16)
    relieved = np.full_like(ordinary, 120 * 257)
    bg = np.full_like(ordinary, 12 * 257)
    stars = _operands((8, 6), alpha=a, lift=_oval((4, 3), (12, 12)))
    stars.protection[0, 0] = True
    # Canvas 12 x 6 => display 6 x 3. Pixel (1,0) samples (1,1);
    # native lock (0,0) is elsewhere in that same 2 x 2 optical footprint.
    # Both fully exterior columns retain their ordinary backdrop.
    actual, _ = framing.framing_preview(
        ordinary,
        bg,
        framing.Margins(2, 2, 0, 0),
        max_edge=6,
        stars=stars,
        relieved_native_rgb16=relieved,
    )
    np.testing.assert_array_equal(actual[0, :, 0], [12, 80, 120, 120, 120, 12])
    np.testing.assert_array_equal(actual[1, :, 0], [12, 120, 120, 120, 120, 12])


def test_reduced_margins_integrate_one_warm_padding_star_alongside_relief():
    from blackmask.pixel_math import result_rgb8

    size = (128, 128)
    alpha = np.full(size[::-1], 65535, np.uint16)
    starter = _operands(size, alpha=alpha, lift=_oval((64, 64), (200, 200)), count=0, amount=1)
    placement = {"sha256": "f" * 64, "output_dimensions_wh": [136, 128], "translation_xy": [8, 0]}
    point = dict(authored_background("padding", -0.25, 62.5), placement=placement)
    adjustment = {
        "target": {"domain": "authored", "id": "padding"},
        "size_percent": 200,
        "warmth_percent": 100,
    }
    config = dict(
        starter.settings,
        authored=[point],
        appearance={"profile_version": 1, "overrides": [adjustment]},
    )
    operand = replace(starter, settings=config)
    base = np.full((*alpha.shape, 3), 40 * 257, np.uint16)
    relieved = np.full_like(base, 80 * 257)
    output, geometry = framing.framing_preview(
        base,
        None,
        framing.Margins(8, 0, 0, 0),
        max_edge=68,
        stars=operand,
        relieved_native_rgb16=relieved,
    )
    assert geometry["display_dimensions_wh"] == [68, 64]
    # The projected padding sample covers [-2, 0] x [62, 64] in native space.
    sigma = 0.2375
    light = 0.84 * axis_quad(-2, 0, -0.25, sigma) * axis_quad(62, 64, 62.5, sigma) / 4
    expected = np.array(
        [[[round(_srgb(light * weight) * 65535) for weight in (1, 0.82, 0.22)]]], np.uint16
    )
    np.testing.assert_array_equal(output[31, 3], result_rgb8(expected)[0, 0])
    np.testing.assert_array_equal(output[31, 30], [80] * 3)
    assert operand.settings["appearance"]["overrides"] == [adjustment]


def test_grouped_relief_rejects_when_scalar_series_fits():
    # A 1800-square reduction of a large core is a valid conventional scalar
    # plan. Supply retained lock metadata, so the rejection isolates grouped RGB.
    n, out = 32000, 1800
    layout = series.SeriesLayout(
        (0, 0, n, n),
        (out, out),
        out / n,
        (0.0, 0.0),
        (0.0, 0.0, out, out),
        (0.0, 0.0, 0.0, 0.0),
        "side-margins-matched",
        True,
    )
    p = series.series_sampling_plan(layout)
    old = series.estimate_series_resources(p, retained_native_bytes=0, transparent=False)
    assert old["estimated_peak_bytes"] < 512 * 2**20
    stars = _operands((5, 5), lift=_oval((2, 2)))
    with pytest.raises(ProjectError, match="512 MiB"):
        series.preflight_series_stars(p, (n, n), stars.settings, decode_protection=False)


def test_grouped_live_intermediates_and_bounded_color_tiles(monkeypatch):
    a = np.full((128, 261), 49213, np.uint16)
    fg = np.full((*a.shape, 3), 35371, np.uint16)
    stars = _operands((261, 128), alpha=a, lift=_oval((130, 64), (20, 20)))
    p = plan(a, 800, 389)
    first, second = (p.x, p.y) if p.horizontal_first else (p.y, p.x)
    first_pass_shape = (second.core_length, first.output_length)
    refs: list[weakref.ReferenceType[np.ndarray]] = []
    maximum = 0
    actual_empty = np.empty

    def measured_empty(shape, *args, **kwargs):
        nonlocal maximum
        array = actual_empty(shape, *args, **kwargs)
        if shape == first_pass_shape and array.dtype == np.float32:
            refs.append(weakref.ref(array))
            maximum = max(
                maximum, sum(alive.nbytes for ref in refs if (alive := ref()) is not None)
            )
        return array

    monkeypatch.setattr(np, "empty", measured_empty)
    sizes = []

    def record(operands, viewport, bounds):
        sizes.append((bounds[2] - bounds[0], bounds[3] - bounds[1]))
        return original(operands, viewport, bounds)

    from blackmask.stars_relief import project_relief_weights as original

    monkeypatch.setattr(series, "project_relief_weights", record, raising=False)
    series.render_series(fg, a, p, stars=stars)
    assert maximum == 3 * 4 * math.prod(first_pass_shape)
    assert sizes and max(max(pair) for pair in sizes) <= 512
    admitted = series.preflight_series_stars(p, (261, 128), stars.settings, decode_protection=False)
    kernel = estimate_stars_resources(
        stars.settings,
        (261, 128),
        admitted.viewport,
        subject_filter_bounds=admitted.subject_filter_bounds,
    )
    assert admitted.estimate.peak_extra_bytes - kernel.peak_extra_bytes >= maximum * 2 // 3


def axis_quad(lo, hi, center, sigma):
    tail = math.exp(-4.5)
    low, high = max(lo, center - 3 * sigma), min(hi, center + 3 * sigma)
    if low >= high:
        return 0.0
    return quad(
        lambda x: (math.exp(-0.5 * ((x - center) / sigma) ** 2) - tail) / (1 - tail), low, high
    )[0]


def test_sub_native_footprint_and_correlated_far_occlusion():
    alpha = np.full((24, 32), 49151, np.uint16)
    alpha[:, :2] = 0
    alpha[-1, 0] = 1  # keeps the layout fixed, outside the selected support
    stars = _operands((32, 24), alpha=alpha, lift=_oval((31, 23)), count=1, amount=1)
    stars = replace(
        stars,
        settings=dict(
            stars.settings,
            relief=dict(stars.settings["relief"], enabled=False),
            depth={"placement": "far", "amount": 1.0},
        ),
    )
    source = np.zeros((24, 32, 3), np.uint16)
    p = plan(alpha, 45, 36)
    # Far point #2, near a native alpha boundary. The output also crosses the
    # top native border. Neither profile mass nor alpha is spatially uniform.
    left, right = 2 * 32 / 45, 3 * 32 / 45
    top, bottom = (1 - (36 - 24 * 45 / 32) / 2) * 32 / 45, (2 - (36 - 24 * 45 / 32) / 2) * 32 / 45
    assert left < 2 < right and top < 0 < bottom
    f = stars.catalog.far
    cx, cy, sigma = f.x[2], f.y[2], f.sigma[2]
    mass = axis_quad(left, 2, cx, sigma) + axis_quad(2, right, cx, sigma) * (1 - 49151 / 65535)
    emission = (
        f.intrinsic[2] * mass * axis_quad(0, bottom, cy, sigma) / ((right - left) * (bottom - top))
    )
    actual = series.render_series(source, alpha, p, stars=stars)
    assert actual[1, 2, 0] == round(_srgb(emission) * 65535) > 0


def test_margin_padding_center_receives_partial_particles_and_no_relief():
    from blackmask.stars import make_star_catalog

    alpha = np.full((128, 128), 65535, np.uint16)
    ordinary = np.zeros((128, 128, 3), np.uint16)
    relieved = np.full_like(ordinary, 80 * 257)
    stars = _operands((128, 128), alpha=alpha, lift=_oval((64, 64), (200, 200)), count=1, amount=1)
    stars = replace(
        stars, settings=dict(stars.settings, seed=24), catalog=make_star_catalog(24, (128, 128))
    )
    actual, geom = framing.framing_preview(
        ordinary,
        None,
        framing.Margins(7, 1, 0, 0),
        max_edge=34,
        stars=stars,
        relieved_native_rgb16=relieved,
    )
    assert geom["display_dimensions_wh"] == [34, 32]
    # Centre x=-1 in padding, rightmost one native column is visible. Use
    # numerical quadrature of the three ray components over its 4x4 footprint.
    d = stars.catalog.base
    cx, cy, sigma = d.x[0], d.y[0], d.sigma[0]
    emission = (
        d.intrinsic[0]
        / 16
        * sum(
            w * axis_quad(0, 1, cx, sigma * sx) * axis_quad(12, 16, cy, sigma * sy)
            for w, sx, sy in [(0.8, 1, 1), (0.1, 3, 0.16), (0.1, 0.16, 3)]
        )
    )
    assert actual[3, 1, 0] == round(round(_srgb(emission) * 65535) / 257) > 0
    assert actual[3, 2, 0] == 80
    assert not actual[:, 0].any()


@pytest.mark.parametrize("mode", ["match-series", "add-margins"])
def test_saved_presentation_admits_before_operand_decode(tmp_path, monkeypatch, mode):
    from test_stars_project import apply_fixture, settings

    from blackmask.review import render_presentation_preview

    project, _, m = apply_fixture(tmp_path, settings(lift=True))
    monkeypatch.setattr("blackmask.stars._MAX_EXTRA", 1)

    def cannot_decode(*args, **kwargs):
        pytest.fail("decoded before admission")

    monkeypatch.setattr("blackmask.stars_store.saved_stars", cannot_decode)
    presentation = (
        {"mode": mode, "settings": series.SeriesSettings("x", 16, 12, 0, 0).to_dict()}
        if mode == "match-series"
        else {"mode": mode, "margins": framing.Margins(0, 1, 0, 1).to_dict()}
    )
    with pytest.raises(ProjectError, match="512 MiB"):
        render_presentation_preview(project, m["revision"], m["developed_id"], m, presentation)


def test_series_work_limit_precedes_output_and_dither_selection(monkeypatch):
    alpha = np.full((64, 64), 65535, np.uint16)
    rgb = np.full((64, 64, 3), 21007, np.uint16)
    stars = _operands((64, 64), alpha=alpha, lift=_oval((32, 32), (100, 100)))
    p = plan(alpha, 2048, 2048)
    # A >4M-pixel oval with ~6x6 subject-filter support crosses the true
    # 100-million lock/work ceiling, despite the small native operands.
    selection = np.zeros(p.display_dimensions_wh[::-1], dtype=bool)

    def forbidden(*args, **kwargs):
        pytest.fail("allocated output or constructed resampling iterators before admission")

    monkeypatch.setattr("blackmask.background.make_background", forbidden)
    monkeypatch.setattr(series, "_plane_tiles", forbidden)
    with pytest.raises(ProjectError, match="100 million"):
        series.render_series(rgb, alpha, p, stars=stars, backdrop_only=selection)
    assert not selection.any()


def test_actual_projected_protection_reads_within_estimate():
    class ObservedLock(np.ndarray):
        visits = 0

        def __getitem__(self, key):
            value = super().__getitem__(key)
            ObservedLock.visits += np.size(value)
            return value

    alpha = np.full((13, 19), 27199, np.uint16)
    rgb = np.full((13, 19, 3), [29977, 19977, 5666], np.uint16)
    lock = np.zeros(alpha.shape, bool).view(ObservedLock)
    lock[7, 9] = True
    stars = _operands(
        (19, 13), alpha=alpha, protection=lock, lift=_oval((9, 6), (4, 3)), count=16, amount=0.8
    )
    p = plan(alpha, 46, 33)
    estimate = series.preflight_series_stars(p, (19, 13), stars.settings).estimate
    series.render_series(rgb, alpha, p, stars=stars)
    assert 0 < ObservedLock.visits <= estimate.lock_pixel_visits


def test_cancelled_relief_preserves_float_contributions_and_diagnostics():
    rng = np.random.default_rng(287)
    alpha = rng.integers(1, 65536, size=(17, 29), dtype=np.uint16)
    rgb = rng.integers(0, 65536, size=(17, 29, 3), dtype=np.uint16)
    oval = _oval((14, 8), (20, 11))
    stars = _operands((29, 17), alpha=alpha, lift=oval, shade=oval)
    p = plan(alpha, 53, 31)
    expected = series.render_series(rgb, alpha, p)
    np.testing.assert_array_equal(series.render_series(rgb, alpha, p, stars=stars), expected)
    active = _operands((29, 17), alpha=alpha, lift=oval, count=32, amount=1)
    for variant in ("black_background", "transparent"):
        if variant == "black_background":
            expected = series.render_series(rgb, alpha, p, black_background=True)
            actual = series.render_series(rgb, alpha, p, stars=active, black_background=True)
        else:
            expected = series.render_series(rgb, alpha, p, transparent=True)
            actual = series.render_series(rgb, alpha, p, stars=active, transparent=True)
        np.testing.assert_array_equal(actual, expected)


def test_saved_margin_preview_with_relief_cloud_and_mist(tmp_path):
    from test_cloud_delivery import _apply_cloud
    from test_effects import fixture_project
    from test_mist_project import EMPTY_AREA, mist_request
    from test_stars_lifecycle import stars_request
    from test_stars_project import settings

    from blackmask.export import render_saved_result_with_alpha
    from blackmask.operations import apply_operation
    from blackmask.pixel_math import result_rgb8
    from blackmask.project import read_revision
    from blackmask.review import render_presentation_preview

    project, _, _ = fixture_project(tmp_path)
    _apply_cloud(project, "#485859")
    before = apply_operation(project, mist_request(project, area=EMPTY_AREA))
    config = settings(lift=True)
    config.update(star_count=0)
    config["relief"].update(lift_ev=0.5, lift_oval=_oval((3, 2), (9, 8), softness=0.1))
    current = apply_operation(project, stars_request(project, config))
    revision, developed = current["revision"], current["developed_id"]
    manifest = read_revision(project, revision, developed)
    native, alpha = render_saved_result_with_alpha(project, revision, developed)
    ordinary, _ = render_saved_result_with_alpha(project, before["revision"], developed)
    assert np.any(native[1::2, 1::2] != ordinary[1::2, 1::2])
    for right in [4, 3194]:
        margins = framing.Margins(0, right, 0, 0)
        preview, geometry = render_presentation_preview(
            project,
            revision,
            developed,
            manifest,
            {"mode": "add-margins", "margins": margins.to_dict()},
        )
        if right == 4:
            expected = result_rgb8(native, backdrop_only=alpha == 0)
            assert geometry["display_dimensions_wh"] == [10, 4]
            np.testing.assert_array_equal(
                framing.frame_result(native, None, margins)[:, :6], native
            )
        else:
            expected = result_rgb8(native[1::2, 1::2], backdrop_only=alpha[1::2, 1::2] == 0)
            assert geometry["display_dimensions_wh"] == [1600, 2]
        np.testing.assert_array_equal(preview[:, : expected.shape[1]], expected)


def test_tall_native_protection_admitted_before_series_operand_decode(monkeypatch):
    # A tiny subject ROI does not make the additionally decoded full-native PNG
    # tiny. Pillow's row tables alone for each tall raster exceed a byte/pixel.
    p = plan(np.array([[65535]], np.uint16), 1, 1)
    from blackmask.stars import default_stars_settings

    settings = dict(default_stars_settings(), enabled=True, star_count=1)
    monkeypatch.setattr("blackmask.stars._MAX_EXTRA", 2 * 2**20)
    summary = series.preflight_series_stars(p, (1, 196608), settings, decode_protection=False)
    assert summary.estimate.peak_extra_bytes < 2 * 2**20
    with pytest.raises(ProjectError, match="memory"):
        series.preflight_series_stars(p, (1, 196608), settings)


@pytest.mark.parametrize("mode", ["add-margins", "match-series"])
def test_comparison_presentation_preflight_returns_all_actual_visit_bounds(mode):
    from blackmask.review import preflight_presentation_stars_visits

    alpha = np.full((20, 30), 32768, np.uint16)
    stars = _operands((30, 20), alpha=alpha, lift=_oval((12, 10), (8, 5)), count=10, amount=1)
    stars = replace(stars, settings=dict(stars.settings, depth={"amount": 1.0, "placement": "far"}))
    if mode == "match-series":
        settings = series.SeriesSettings("test", 2400, 1600, 0, 0)
        presentation = {"mode": mode, "settings": settings.to_dict()}
        layout = series.compute_series_layout(alpha, settings)
        sampling = series.series_sampling_plan(layout, display_dimensions_wh=(1600, 1066))
        projected = series.preflight_series_stars(sampling, (30, 20), stars.settings)
        estimates = [projected.estimate]
    else:
        from blackmask.stars import StarViewport

        margins = framing.Margins(0, 3170, 0, 0)
        presentation = {"mode": mode, "margins": margins.to_dict()}
        estimates = [
            estimate_stars_resources(
                dict(stars.settings, star_count=0), (30, 20), stars.native_viewport()
            ),
            estimate_stars_resources(
                stars.settings, (30, 20), StarViewport((1600, 10), (0, 0), (2, 2))
            ),
        ]
    expected = sum(
        e.profile_visits + e.alpha_intersections + e.relief_cell_visits + e.lock_pixel_visits
        for e in estimates
    )
    if mode == "add-margins":
        # The projection samples the already relieved native base using only optical locks.
        assert estimates[1].alpha_intersections > 0 and estimates[1].profile_visits > 0
        expected -= estimates[1].relief_cell_visits
    assert preflight_presentation_stars_visits(alpha, stars.settings, presentation) == expected > 0
    assert (
        preflight_presentation_stars_visits(
            alpha, dict(stars.settings, enabled=False), presentation
        )
        == 0
    )


def test_effective_native_preview_uses_exact_relief_and_scalar_bypasses():
    from blackmask.background import sample_background
    from blackmask.stars_relief import apply_native_relief

    rng = np.random.default_rng(27)
    alpha = rng.integers(1, 65535, size=(36, 46), dtype=np.uint16)
    fg = rng.integers(1, 65535, size=(36, 46, 3), dtype=np.uint16)
    alpha[9, 9] = 0
    fg[10, 10] = [65535, 52771, 43332]  # positive EV leaves max-linear white unchanged
    stars = _operands((46, 36), alpha=alpha, lift=_oval((18, 16), (18, 15), softness=0.4))
    stars.protection[14, 18] = True
    bg = {"color_srgb": "#607FAD", "variation": 0.8}
    # A doubled full series is displayed exactly at native sampling, offset one
    # output pixel on each side. Legacy filtering remains authoritative on bypass.
    params = series.SeriesSettings("test", 96, 72, 0, 0)
    p = series.series_sampling_plan(
        series.compute_series_layout(alpha, params), display_dimensions_wh=(48, 36)
    )
    assert not p.identity and p.layout.translation_xy == (2.0, 0.0)
    admission = series.preflight_series_stars(p, (46, 36), stars.settings, decode_protection=False)
    kernel = estimate_stars_resources(
        stars.settings,
        (46, 36),
        admission.viewport,
        subject_filter_bounds=admission.subject_filter_bounds,
    )
    # Both the straight native relief and the exact composited replacement
    # coexist with the scalar baseline. No three-channel resize is needed here.
    assert admission.estimate.peak_extra_bytes - kernel.peak_extra_bytes == 2 * fg.nbytes
    sampled_background = sample_background((72, 96), bg, (48, 36))[:, 1:47]
    spatial = SpatialFadeOperands(
        np.full_like(alpha, 30001),
        np.zeros_like(alpha, bool),
        {"enabled": True, "stale": False, "settings": {"preserve_highlights": 0.7}},
    )
    expected_native = compose_native_result(
        fg,
        alpha,
        background16=sampled_background,
        spatial_fade=spatial,
        fade_background16=sampled_background,
        stars=stars,
    )
    native_plain = compose_native_result(
        fg,
        alpha,
        background16=sampled_background,
        spatial_fade=spatial,
        fade_background16=sampled_background,
    )
    plain = series.render_series(fg, alpha, p, background_settings=bg, spatial_fade=spatial)
    actual = series.render_series(
        fg, alpha, p, background_settings=bg, spatial_fade=spatial, stars=stars
    )
    changed = np.any(apply_native_relief(fg, stars) != fg, axis=2)
    assert not changed[9, 9] and not changed[10, 10] and not changed[14, 18] and not changed[0, 0]
    same_input = np.all(plain[:, 1:47] == native_plain, axis=2)
    assert np.any(changed & same_input)
    np.testing.assert_array_equal(actual[:, 1:47][same_input], expected_native[same_input])
    np.testing.assert_array_equal(actual[:, 1:47][~changed], plain[:, 1:47][~changed])
    np.testing.assert_array_equal(actual[:, [0, -1]], plain[:, [0, -1]])


def test_nonbinary_scale_restores_native_grid_but_keeps_fractional_neighbor():
    from blackmask.review import _series_preview_sampling

    alpha = np.full((40, 1600), 36701, np.uint16)
    foreground = np.full((*alpha.shape, 3), [22105, 37114, 11404], np.uint16)
    stars = _operands((1600, 40), alpha=alpha, lift=_oval((800, 20), (9, 9), softness=0.05))
    stars.protection[20, 800] = True
    p = _series_preview_sampling(alpha, series.SeriesSettings("grid", 1640, 41, 0, 0))
    actual = series.render_series(foreground, alpha, p, stars=stars)
    expected = compose_native_result(foreground, alpha, stars=stars)
    np.testing.assert_array_equal(actual, expected)
    # A neighboring integer size is a real resize; a half-native-cell shift or
    # even a small intentionally supplied off-centre shift cannot be rounded away.
    for layout in [
        series.compute_series_layout(alpha, series.SeriesSettings("fraction", 1641, 41, 0, 0)),
        replace(p.layout, translation_xy=(0.5 * p.layout.scale, 0.0)),
        replace(p.layout, translation_xy=(1e-9, 0.0)),
    ]:
        neighbor = series.series_sampling_plan(layout, display_dimensions_wh=(1600, 40))
        vp = series.preflight_series_stars(neighbor, (1600, 40), stars.settings).viewport
        assert not vp.aligned
        if layout.translation_xy[0] > 1e-8 and layout.output_dimensions_wh == (1640, 41):
            plain = series.render_series(foreground, alpha, neighbor)
            adjusted = series.render_series(foreground, alpha, neighbor, stars=stars)
            np.testing.assert_array_equal(plain[20, 801], adjusted[20, 801])


def test_unit_gain_preserves_resized_saturated_rounding_ties():
    alpha = np.full((100, 100), 65535, np.uint16)
    fg = np.random.default_rng(1).integers(0, 65536, size=(100, 100, 3), dtype=np.uint16)
    fg[..., 0] = 65535
    p = plan(alpha, 123, 123)
    oval = _oval((50, 50), (200, 200), softness=0.05)
    lift = _operands((100, 100), alpha=alpha, lift=oval)
    plain = series.render_series(fg, alpha, p)
    adjusted = series.render_series(fg, alpha, p, stars=lift)
    np.testing.assert_array_equal(plain[15, 60], [65535, 27308, 65535])
    np.testing.assert_array_equal(adjusted[15, 60], plain[15, 60])
    np.testing.assert_array_equal(adjusted[8:-8, 8:-8], plain[8:-8, 8:-8])
    shade = _operands((100, 100), alpha=alpha, shade=oval)
    shaded = series.render_series(fg, alpha, p, stars=shade)
    assert np.all(shaded[15, 60] < plain[15, 60])
    # Tiny nonzero EV can also produce a numerically exact unit gain without a
    # saturated channel. Preserve the original floating sampler contribution.
    tiny = replace(
        lift, settings=dict(lift.settings, relief=dict(lift.settings["relief"], lift_ev=1e-20))
    )
    fg[..., 0] = 12001
    np.testing.assert_array_equal(
        series.render_series(fg, alpha, p, stars=tiny), series.render_series(fg, alpha, p)
    )


def test_reduced_camera_margin_budget_counts_native_relief_and_projected_locks_once():
    from blackmask.review import preflight_presentation_stars_visits
    from blackmask.stars import default_stars_settings

    def admission(width):
        settings = dict(default_stars_settings(), enabled=True, star_count=0)
        settings["relief"].update(
            enabled=True, lift_oval=_oval((width / 2, 2000), (width / 2, 2000), softness=0.5)
        )
        side = (6400 - width) // 2
        alpha = np.broadcast_to(np.uint16(65535), (4000, width))
        return preflight_presentation_stars_visits(
            alpha,
            settings,
            {"mode": "add-margins", "margins": framing.Margins(side, side, 0, 0).to_dict()},
        )

    # Aligned 4x4 display footprints, each costs one output check + 16 lock reads.
    assert admission(6000) == 3 * 6000 * 4000 + 1500 * 1000 * 17 == 97_500_000
    with pytest.raises(ProjectError, match="100 million"):
        admission(6200)


def test_direct_series_requires_one_authoritative_alpha_before_output():
    # Cropped, strided aliases with a nonzero offset are valid when every native
    # coordinate refers to the same element in both consumers.
    storage = np.full((65, 129), 65535, np.uint16)
    alpha = storage[1:, 1::2]
    fg = np.zeros((64, 64, 3), np.uint16)
    p = plan(alpha, 96, 96)
    stars = _operands((64, 64), alpha=alpha, lift=_oval((4, 4)), count=1, amount=1)
    stars = replace(
        stars,
        settings=dict(
            stars.settings,
            depth={"amount": 1.0, "placement": "far"},
            relief=dict(stars.settings["relief"], enabled=False),
        ),
    )
    actual = series.render_series(fg, alpha.view(), p, stars=stars)
    np.testing.assert_array_equal(actual, series.render_series(fg, alpha, p, stars=stars))
    for other in [np.zeros_like(alpha), alpha.copy(), alpha[:, ::-1]]:
        backdrop_only = np.zeros((96, 96), bool)
        with pytest.raises(ProjectError, match="same.*alpha|authoritative alpha"):
            series.render_series(
                fg, alpha, p, stars=replace(stars, alpha16=other), backdrop_only=backdrop_only
            )
        assert not backdrop_only.any()
