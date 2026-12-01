import numpy as np
import pytest

from blackmask.tonal_blending import tonal_weight, validate_tonal_blending


@pytest.mark.parametrize(
    "value",
    [
        {"shadows": [0, 0], "highlights": [1, 1], "target": "entire"},
        {"shadows": [0, 0]},
        {"shadows": [False, 0], "highlights": [1, 1]},
        {"shadows": [0, float("nan")], "highlights": [1, 1]},
        {"shadows": [0, 0], "highlights": [1, float("inf")]},
        {"shadows": [-0.1, 0], "highlights": [1, 1]},
        {"shadows": [0.2, 0.1], "highlights": [0.8, 0.9]},
        {"shadows": [0, 0.7], "highlights": [0.6, 0.9]},
        {"shadows": [0, 0.1], "highlights": [0.9, 0.8]},
        {"shadows": [0, 0], "highlights": [1, 1.1]},
        {"shadows": [0], "highlights": [1, 1]},
    ],
)
def test_tonal_controls_reject_invalid_settings(value):
    with pytest.raises(ValueError):
        validate_tonal_blending(value)


def test_tonal_ramps_and_hard_steps_have_exact_endpoints():
    brightness = np.array([0, 0.1, 0.15, 0.2, 0.5, 0.8, 0.85, 0.9, 1])
    settings = {"shadows": [0.1, 0.2], "highlights": [0.8, 0.9]}
    got = tonal_weight(brightness, settings)
    np.testing.assert_allclose(got, [0, 0, 0.5, 1, 1, 1, 0.5, 0, 0], atol=1e-14)
    np.testing.assert_array_equal(got[[0, 1, 3, 4, 5, 7, 8]], [0, 0, 1, 1, 1, 0, 0])
    assert got.dtype == np.float64

    hard = validate_tonal_blending({"shadows": [0.2, 0.2], "highlights": [0.8, 0.8]})
    np.testing.assert_array_equal(tonal_weight(brightness, hard), [0, 0, 0, 1, 1, 1, 0, 0, 0])
    all_tones = validate_tonal_blending({"shadows": [0, 0], "highlights": [1, 1]})
    assert all(type(value) is float for pair in all_tones.values() for value in pair)
    np.testing.assert_array_equal(tonal_weight(np.array([0.0, 1.0]), all_tones), [1, 1])


def test_subnormal_tonal_range_saturates_without_numeric_overflow():
    settings = {"shadows": [0.0, np.nextafter(0.0, 1.0).item()], "highlights": [1.0, 1.0]}
    with np.errstate(over="raise"):
        np.testing.assert_array_equal(tonal_weight(np.array([0.0, 0.5, 1.0]), settings), [0, 1, 1])
