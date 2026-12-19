"""The baseline reconstructions behave as inverse distance weighting should.

All inputs are small synthetic values chosen so the right answer is known.
"""

from __future__ import annotations

import numpy as np
import pytest

from marinescope.reconstruction import errors, idw, mean_field

GRID_LON = np.array([-10.0, -9.0, -8.0])
GRID_LAT = np.array([45.0, 46.0])


def test_cell_at_a_reading_takes_exactly_that_reading():
    field = idw([-10.0, -8.0], [45.0, 46.0], [12.0, 18.0], GRID_LON, GRID_LAT)
    assert field.shape == (2, 3)  # (lat, lon)
    assert field[0, 0] == 12.0  # lat 45, lon -10
    assert field[1, 2] == 18.0  # lat 46, lon -8


def test_estimates_stay_between_the_smallest_and_largest_reading():
    field = idw([-10.0, -8.0, -9.3], [45.0, 46.0, 45.2], [12.0, 18.0, 15.0], GRID_LON, GRID_LAT)
    assert field.min() >= 12.0 and field.max() <= 18.0


def test_identical_readings_give_a_flat_field():
    field = idw([-10.0, -8.5, -9.3], [45.0, 46.0, 45.2], [14.2, 14.2, 14.2], GRID_LON, GRID_LAT)
    assert field == pytest.approx(np.full((2, 3), 14.2))


def test_a_cell_equally_far_from_two_readings_gets_their_average():
    # Two readings on the same latitude, the middle cell half-way between them.
    field = idw([-10.0, -8.0], [45.0, 45.0], [10.0, 20.0], np.array([-9.0]), np.array([45.0]))
    assert field[0, 0] == pytest.approx(15.0, abs=1e-6)


def test_nearer_readings_count_for_more_and_power_sharpens_that():
    args = ([-10.0, -8.0], [45.0, 45.0], [10.0, 20.0], np.array([-9.5]), np.array([45.0]))
    # The cell is 3 times nearer the 10-degree reading: weights 9:1 for power 2.
    assert idw(*args, power=2)[0, 0] == pytest.approx((9 * 10 + 1 * 20) / 10, abs=0.01)
    assert idw(*args, power=1)[0, 0] == pytest.approx((3 * 10 + 1 * 20) / 4, abs=0.01)
    assert idw(*args, power=4)[0, 0] < idw(*args, power=2)[0, 0] < idw(*args, power=1)[0, 0]


def test_two_readings_in_the_same_place_are_averaged_not_divided_by_zero():
    field = idw([-10.0, -10.0], [45.0, 45.0], [12.0, 14.0], GRID_LON, GRID_LAT)
    assert field[0, 0] == pytest.approx(13.0)
    assert np.isfinite(field).all()


def test_idw_needs_a_reading():
    with pytest.raises(ValueError):
        idw([], [], [], GRID_LON, GRID_LAT)


def test_mean_field_is_the_mean_reading_everywhere():
    assert mean_field(np.array([12.0, 14.0, 19.0]), (2, 3)) == pytest.approx(np.full((2, 3), 15.0))


def test_errors_skip_cells_without_a_reference_value_and_respect_the_include_mask():
    reference = np.array([[10.0, 12.0, np.nan], [14.0, 16.0, 18.0]])
    estimate = np.array([[11.0, 12.0, 99.0], [12.0, 16.0, 21.0]])  # differences: +1, 0, (skipped), -2, 0, +3

    everything = errors(estimate, reference)
    assert everything.cells == 5
    assert everything.mae_c == pytest.approx((1 + 0 + 2 + 0 + 3) / 5)
    assert everything.rmse_c == pytest.approx(np.sqrt((1 + 0 + 4 + 0 + 9) / 5))
    assert everything.bias_c == pytest.approx((1 + 0 - 2 + 0 + 3) / 5)

    unvisited = np.array([[False, True, True], [True, True, False]])
    part = errors(estimate, reference, include=unvisited)
    assert part.cells == 3  # the NaN cell is still skipped
    assert part.mae_c == pytest.approx((0 + 2 + 0) / 3)
