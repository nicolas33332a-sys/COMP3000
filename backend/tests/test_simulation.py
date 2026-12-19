"""The simulated measurement history is correct and reproducible.

Uses a small SYNTHETIC grid (not NOAA data) whose values encode their own
position and day, so a reading can be checked exactly:
    value = 100 * day_index + 10 * lat_index + lon_index
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from marinescope.geo import KM_PER_NAUTICAL_MILE, haversine_km, point_along
from marinescope.scenario import ScenarioInput
from marinescope.simulation import NO_VALUE, OK, OUTSIDE_GRID, OUTSIDE_PERIOD, Grid, simulate

LAT = np.array([44.5, 45.5, 46.5, 47.5])  # 1-degree cells covering 44..48 N
LON = np.array([-11.5, -10.5, -9.5, -8.5])  # 1-degree cells covering 12..8 W
DATES = ["2024-06-01", "2024-06-02", "2024-06-03"]


def make_grid() -> Grid:
    sst = np.zeros((3, 4, 4))
    for t in range(3):
        for i in range(4):
            for j in range(4):
                sst[t, i, j] = 100 * t + 10 * i + j
    sst[:, 3, 3] = np.nan  # one "land" cell: lat 47..48, lon -9..-8
    return Grid(dates=DATES, lat=LAT, lon=LON, sst=sst)


BASE = {
    "name": "synthetic",
    "region": {"west": -12, "south": 44, "east": -8, "north": 48},
    "data_period": {"start_date": "2024-06-01", "end_date": "2024-06-03"},
    "vessel": {"name": "v", "speed_knots": 10, "departure_time": "2024-06-01T00:00:00Z"},
    # Due north along 10.5 W: stays in lon index 1, crosses lat cells 0, 1, 2.
    "waypoints": [{"lon": -10.5, "lat": 44.5}, {"lon": -10.5, "lat": 46.5}],
    "sampling": {"interval_minutes": 60, "noise_std_c": 0, "random_seed": 7},
}


def scenario(**changes) -> ScenarioInput:
    data = copy.deepcopy(BASE)
    for path, value in changes.items():
        target = data
        *parents, last = path.split("__")
        for key in parents:
            target = target[key]
        target[last] = value
    return ScenarioInput.model_validate(data)


def test_timing_spacing_and_endpoints():
    mission = simulate(scenario(), make_grid())
    readings = mission.readings

    # 2 degrees of latitude is about 222.4 km; at 10 knots (18.52 km/h) about 12 hours.
    assert mission.route_km == pytest.approx(222.39, abs=0.05)
    assert mission.duration_hours == pytest.approx(mission.route_km / (10 * KM_PER_NAUTICAL_MILE))
    assert len(readings) == int(mission.duration_hours) + 1  # one at departure, then hourly

    assert readings[0].time == datetime(2024, 6, 1, 0, 0, tzinfo=timezone.utc)
    assert all(b.time - a.time == timedelta(hours=1) for a, b in zip(readings, readings[1:]))
    assert (readings[0].lon, readings[0].lat) == pytest.approx((-10.5, 44.5))

    # Constant speed: every step covers the same distance, speed x interval.
    steps = [float(haversine_km(a.lon, a.lat, b.lon, b.lat)) for a, b in zip(readings, readings[1:])]
    assert steps == pytest.approx([10 * KM_PER_NAUTICAL_MILE] * len(steps), rel=1e-6)
    # The last reading is before the final waypoint, less than one step away from it.
    assert 0 <= float(haversine_km(readings[-1].lon, readings[-1].lat, -10.5, 46.5)) < 10 * KM_PER_NAUTICAL_MILE


def test_reading_is_the_value_of_the_cell_and_day_the_vessel_is_in():
    readings = simulate(scenario(), make_grid()).readings
    for reading in readings:
        lat_index = int(np.floor(reading.lat - 44))  # cells are 1 degree, starting at 44 N
        assert reading.status == OK
        assert reading.reference_c == 10 * lat_index + 1  # day 0, lon index 1
        assert reading.value_c == reading.reference_c  # no noise requested
    assert {int(r.reference_c) for r in readings} == {1, 11, 21}  # crossed three cells


def test_a_new_utc_day_reads_that_days_field():
    # Leave at 22:00: readings at 22:00 and 23:00 use day 1, later ones day 2.
    readings = simulate(scenario(vessel__departure_time="2024-06-01T22:00:00Z"), make_grid()).readings
    assert [r.reference_c // 100 for r in readings[:4]] == [0, 0, 1, 1]
    assert readings[2].time == datetime(2024, 6, 2, 0, 0, tzinfo=timezone.utc)


def test_departure_given_in_another_timezone_uses_the_utc_day():
    # 01:00 at +02:00 on 2 June is 23:00 UTC on 1 June.
    data = copy.deepcopy(BASE)
    data["vessel"]["departure_time"] = "2024-06-02T01:00:00+02:00"
    readings = simulate(ScenarioInput.model_validate(data), make_grid()).readings
    assert readings[0].time == datetime(2024, 6, 1, 23, 0, tzinfo=timezone.utc)
    assert readings[0].reference_c // 100 == 0 and readings[1].reference_c // 100 == 1


def test_same_scenario_gives_identical_readings_and_seed_changes_only_the_noise():
    grid = make_grid()
    noisy = scenario(sampling__noise_std_c=0.5)
    first, second = simulate(noisy, grid), simulate(noisy, grid)
    assert first.fingerprint() == second.fingerprint()
    assert first.readings == second.readings

    other_seed = simulate(scenario(sampling__noise_std_c=0.5, sampling__random_seed=8), grid)
    assert other_seed.fingerprint() != first.fingerprint()
    assert [(r.time, r.lon, r.lat, r.reference_c) for r in other_seed.readings] == [
        (r.time, r.lon, r.lat, r.reference_c) for r in first.readings
    ]
    assert [r.value_c for r in other_seed.readings] != [r.value_c for r in first.readings]


def test_noise_has_the_requested_size_and_is_kept_out_of_the_reference_value():
    # Long east-west-east route to collect many readings.
    readings = simulate(
        scenario(
            waypoints=[{"lon": -11.9, "lat": 44.5}, {"lon": -8.1, "lat": 44.5}, {"lon": -11.9, "lat": 45.5}],
            sampling__interval_minutes=5,
            sampling__noise_std_c=0.5,
        ),
        make_grid(),
    ).usable
    noise = np.array([r.value_c - r.reference_c for r in readings])
    assert len(noise) > 300
    assert noise.std() == pytest.approx(0.5, rel=0.15)
    assert abs(noise.mean()) < 0.1
    assert all(float(r.reference_c).is_integer() for r in readings)  # reference stays noise-free


def test_cell_without_a_value_gives_a_reading_without_a_value():
    # Sail east along 47.5 N into the "land" cell at lon index 3.
    mission = simulate(
        scenario(waypoints=[{"lon": -10.5, "lat": 47.5}, {"lon": -8.2, "lat": 47.5}]), make_grid()
    )
    on_land = [r for r in mission.readings if r.lon > -9]
    assert on_land and all(r.status == NO_VALUE and r.value_c is None and r.reference_c is None for r in on_land)
    assert all(r.status == OK for r in mission.readings if r.lon < -9)
    assert len(mission.usable) == len(mission.readings) - len(on_land)


def test_readings_after_the_data_period_are_marked_not_invented():
    # 2 knots: the 222 km leg takes about 60 hours, but only the first 24 hours are in the period.
    mission = simulate(
        scenario(vessel__speed_knots=2, data_period__end_date="2024-06-01"), make_grid()
    )
    inside = [r for r in mission.readings if r.time.date().isoformat() == "2024-06-01"]
    outside = [r for r in mission.readings if r.time.date().isoformat() > "2024-06-01"]
    assert len(inside) == 24 and all(r.status == OK for r in inside)
    assert outside and all(r.status == OUTSIDE_PERIOD and r.value_c is None for r in outside)


def test_position_outside_the_data_grid_is_marked():
    grid = make_grid()
    smaller = Grid(dates=grid.dates, lat=grid.lat[:2], lon=grid.lon, sst=grid.sst[:, :2, :])  # only 44..46 N
    mission = simulate(scenario(), smaller)
    assert all(r.status == OK for r in mission.readings if r.lat < 46)
    beyond = [r for r in mission.readings if r.lat > 46]
    assert beyond and all(r.status == OUTSIDE_GRID for r in beyond)


def test_cell_lookup_edges():
    grid = make_grid()
    assert grid.cell_index(-12.0, 44.0) == (0, 0)  # south-west corner belongs to the first cell
    assert grid.cell_index(-11.0, 45.0) == (1, 1)  # a shared edge belongs to the cell to the north-east
    assert grid.cell_index(-8.0, 48.0) == (3, 3)  # the outer north-east corner belongs to the last cell
    assert grid.cell_index(-12.01, 44.5) is None and grid.cell_index(-10.5, 48.01) is None


def test_great_circle_helpers():
    # One degree of latitude is about 111.19 km on this sphere; a quarter of the equator is 10007.5 km.
    assert float(haversine_km(0, 0, 0, 1)) == pytest.approx(111.195, abs=0.01)
    assert float(haversine_km(0, 0, 90, 0)) == pytest.approx(10007.56, abs=0.05)
    assert point_along(-10, 40, -10, 50, 0.5) == pytest.approx((-10, 45))
    assert point_along(-10, 40, -10, 50, 0.0) == pytest.approx((-10, 40))
    # Half-way along a great circle between two points at the same latitude lies north of it.
    lon, lat = point_along(-40, 50, 0, 50, 0.5)
    assert lon == pytest.approx(-20) and lat > 50
