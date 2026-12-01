import numpy as np

from blackmask import export, review
from blackmask.framing import Margins, frame_result, framed_geometry, framing_preview
from blackmask.pixel_math import result_rgb8
from blackmask.series_framing import (
    SeriesSettings,
    compute_series_layout,
    render_series,
    series_sampling_plan,
)


def screen_finish(alpha, protection):
    from blackmask.result_finish import SurfaceOperands
    from blackmask.surface_material import builtin_surface_material

    area = {"regions": [], "protection": []}
    settings = {
        "enabled": True,
        "amount": 0.5,
        "blend_mode": "screen",
        "scale": 1.0,
        "rotation_degrees": 0.0,
        "offset_xy_px": [0.0, 0.0],
        "target": "background",
        "tonal_blending": {"shadows": [0, 0], "highlights": [1, 1]},
    }
    clear = np.where(protection, 65535, 0).astype(np.uint16)
    return (
        SurfaceOperands(settings, clear, area, "d", builtin_surface_material("fine-paper-v1")),
        None,
        protection,
    )


def test_native_result_preserves_diagnostics_and_absolute_crop(tmp_path):
    source = np.full((24, 32, 3), (46002, 28802, 13896), dtype=np.uint16)
    alpha = np.full(source.shape[:2], 32768, dtype=np.uint16)
    alpha[:, :8] = 0
    protection = np.zeros_like(alpha, dtype=bool)
    protection[8:14, 14:20] = True
    ordinary = review.review_panels(source, source, alpha)
    finish = screen_finish(alpha, protection)
    finished = review.review_panels(source, source, alpha, finish=finish)
    for name in ("source", "alpha", "black", "gray", "white"):
        np.testing.assert_array_equal(ordinary[name], finished[name])
    assert np.any(finished["result"] != ordinary["result"])
    np.testing.assert_array_equal(finished["result"][protection], ordinary["result"][protection])
    region = np.s_[4:21, 5:29]
    crop = review.review_panels(
        source[region], source[region], alpha[region], finish=finish, origin_xy=(5, 4)
    )
    np.testing.assert_array_equal(crop["result"], finished["result"][region])
    black = export.render_black(source, alpha)
    bypass = export.compose_native_result(
        source, alpha, black16=black, finish=finish, surface_texture_off=True
    )
    np.testing.assert_array_equal(bypass, black)
    record = review.write_revision_overview(
        tmp_path / "review", source, source, alpha, revision="r", developed_id="d", finish=finish
    )
    assert record["panel_order"][-1] == "result"


def test_margins_copy_native_here_and_project_binary_lock_before_rgb8():
    source = np.zeros((73, 91, 3), dtype=np.uint16)
    alpha = np.zeros(source.shape[:2], dtype=np.uint16)
    protection = np.zeros_like(alpha, dtype=bool)
    margins = Margins(left_px=3, right_px=9, top_px=4, bottom_px=7)
    protection[2, 1] = True
    finish = screen_finish(alpha, protection)
    native = export.compose_native_result(source, alpha, finish=finish)
    framed = frame_result(native, None, margins, finish=finish)
    width, height, (x0, y0, x1, y1) = framed_geometry((91, 73), margins)
    np.testing.assert_array_equal(framed[y0:y1, x0:x1], native)
    assert np.any(framed[:y0] != 0)
    identity, _ = framing_preview(source, None, margins, finish=finish, finish_alpha16=alpha)
    assert identity.shape == (height, width, 3)
    np.testing.assert_array_equal(identity, result_rgb8(framed))

    reduced, meta = framing_preview(
        source, None, margins, max_edge=13, finish=finish, finish_alpha16=alpha
    )
    empty = screen_finish(alpha, np.zeros_like(protection))
    unlocked, _ = framing_preview(
        source, None, margins, max_edge=13, finish=empty, finish_alpha16=alpha
    )
    display_width, display_height = meta["display_dimensions_wh"]
    assert (x0 + 1) * display_width < width and (y0 + 2) * display_height < height
    snapped_y = height // (2 * display_height) - y0
    assert snapped_y != 2
    assert np.all(reduced[0, 0] == 0) and np.all(unlocked[0, 0] > 0)
    np.testing.assert_array_equal(reduced[0, 1], unlocked[0, 1])


def test_series_projects_rgb_lock_in_captured_background_outside_subject_support():
    source = np.full((80, 120, 3), [41000, 31000, 23000], dtype=np.uint16)
    alpha = np.zeros(source.shape[:2], dtype=np.uint16)
    alpha[20:60, 40:70] = 44000
    settings = SeriesSettings(
        output_width_px=51,
        output_height_px=41,
        side_margin_tenths_percent=350,
        minimum_vertical_margin_tenths_percent=100,
    )
    layout = compute_series_layout(alpha, settings)
    sampling = series_sampling_plan(layout)
    assert not sampling.identity
    column, row = 9, 20
    tx, ty = layout.translation_xy
    x = int((column + 0.5 - tx) / layout.scale) - 2
    y = int((row + 0.5 - ty) / layout.scale)
    assert 0 < x < 34 and 0 < y < len(alpha)
    protection = np.zeros_like(alpha, dtype=bool)
    unprotected = render_series(source, alpha, sampling, finish=screen_finish(alpha, protection))
    protection[y, x] = True
    protected = render_series(source, alpha, sampling, finish=screen_finish(alpha, protection))
    reference = render_series(source, alpha, sampling)
    assert np.all(unprotected[row, column] > reference[row, column])
    np.testing.assert_array_equal(protected[row, column], reference[row, column])
    assert np.any(protected != reference)


def test_reduced_series_finish_field_uses_selected_full_output_centres():
    from blackmask.film_grain import default_film_grain_settings
    from blackmask.result_finish import FinishEffectOperands, FinishGeometry, apply_result_finish

    source = np.full((32, 48, 3), [38000, 22000, 13000], dtype=np.uint16)
    alpha = np.full(source.shape[:2], 56000, dtype=np.uint16)
    settings = SeriesSettings(output_width_px=40, output_height_px=30)
    layout = compute_series_layout(alpha, settings)
    display_wh = (17, 13)
    sampling = series_sampling_plan(layout, display_dimensions_wh=display_wh)
    before = render_series(source, alpha, sampling)
    settings_grain = dict(default_film_grain_settings(), enabled=True, amount=1.0, size_px=5.0)
    grain = FinishEffectOperands(
        settings_grain, np.zeros_like(alpha), {"regions": [], "protection": []}, "d"
    )
    protection = np.zeros_like(alpha, dtype=bool)
    actual = render_series(source, alpha, sampling, finish=(None, grain, protection))
    tx, ty = layout.translation_xy

    def expected_centres(extent, samples, shift):
        chosen = [int((sample + 0.5) * extent / samples) for sample in range(samples)]
        return (np.array(chosen) + 0.5 - shift) / layout.scale

    x = expected_centres(40, 17, tx)
    y = expected_centres(30, 13, ty)
    empty_bounds = tuple((np.zeros(length, dtype=np.intp),) * 2 for length in display_wh)
    geometry = FinishGeometry(
        (48, 32), x, y, (40 / (17 * layout.scale), 30 / (13 * layout.scale)), empty_bounds
    )
    expected = apply_result_finish(
        before,
        np.zeros(before.shape[:2], dtype=np.float32),
        geometry,
        protection=protection,
        grain=grain,
    )
    np.testing.assert_array_equal(actual, expected)


def test_finish_review_preserves_diagnostics_with_bounded_composition(monkeypatch):
    source = np.full((513, 513, 3), (37001, 21134, 18073), dtype=np.uint16)
    alpha = np.full(source.shape[:2], 36123, dtype=np.uint16)
    ordinary = review.review_panels(source, source, alpha)
    finish = screen_finish(alpha, np.zeros_like(alpha, dtype=bool))
    render_black = review.render_black

    def bounded_black(foreground, matte, *args, **kwargs):
        assert matte.size <= 262_144, "Diagnostic compositing exceeded one bounded strip"
        return render_black(foreground, matte, *args, **kwargs)

    monkeypatch.setattr(review, "render_black", bounded_black)
    result = review.review_panels(source, source, alpha, finish=finish)
    for name in ("source", "black", "gray", "white", "alpha"):
        np.testing.assert_array_equal(result[name], ordinary[name])
