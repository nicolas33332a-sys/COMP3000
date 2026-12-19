"""Simulate the readings a survey vessel would take along a scenario's route.

The model is deliberately simple and fully determined by the scenario:

* The vessel leaves the first waypoint at ``vessel.departure_time`` and sails
  the great-circle legs between waypoints at constant ``speed_knots``.
* It takes a reading at departure and then every ``interval_minutes`` until
  it reaches the last waypoint. (No extra reading is added on arrival.)
* A reading is the reference temperature of the grid cell the vessel is in,
  on the UTC day of the reading, plus Gaussian sensor noise with standard
  deviation ``noise_std_c`` drawn from a generator seeded by ``random_seed``.

The same scenario and data therefore always give the same readings.

Limits to state when using this: no currents, wind, turning or stops; one
value per cell per day (the reference is daily and 0.25 degrees); the
"sensor" samples an analysed field, not the real ocean.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone

import numpy as np

from .geo import KM_PER_NAUTICAL_MILE, haversine_km, point_along
from .scenario import ScenarioInput

# Why a planned reading has no value.
OK = "ok"
NO_VALUE = "no_value_in_cell"  # the reference has no SST there (land)
OUTSIDE_GRID = "outside_grid"
OUTSIDE_PERIOD = "outside_data_period"


@dataclass(frozen=True)
class Grid:
    """Reference field on a regular grid. sst[t, i, j] is at dates[t], lat[i], lon[j]."""

    dates: list[str]  # ISO UTC days
    lat: np.ndarray  # cell centres, ascending
    lon: np.ndarray  # cell centres, ascending, -180..180
    sst: np.ndarray  # degrees Celsius, NaN where there is no value

    @classmethod
    def from_reference(cls, reference) -> Grid:
        """Build from marinescope.reference.ReferenceData."""
        return cls(
            dates=reference.dates,
            lat=reference.sst.lat.values.astype(float),
            lon=reference.sst.lon.values.astype(float),
            sst=reference.sst.values.astype(float),
        )

    def cell_index(self, lon: float, lat: float) -> tuple[int, int] | None:
        """(i, j) of the cell containing the point, or None if it is outside the grid."""
        i = _containing(self.lat, lat)
        j = _containing(self.lon, lon)
        return None if i is None or j is None else (i, j)


def _containing(centres: np.ndarray, value: float) -> int | None:
    step = float(centres[1] - centres[0])
    index = int(np.floor((value - (centres[0] - step / 2)) / step))
    # A point exactly on the outer edge belongs to the last cell.
    if index == len(centres) and np.isclose(value, centres[-1] + step / 2):
        index -= 1
    return index if 0 <= index < len(centres) else None


@dataclass(frozen=True)
class Reading:
    index: int
    time: datetime  # UTC
    lon: float
    lat: float
    status: str
    #: What the model is allowed to see: reference value plus sensor noise.
    value_c: float | None
    #: The noise-free reference value. For evaluation only; never an input to reconstruction.
    reference_c: float | None


@dataclass(frozen=True)
class Mission:
    readings: list[Reading]
    route_km: float
    duration_hours: float

    @property
    def usable(self) -> list[Reading]:
        return [reading for reading in self.readings if reading.status == OK]

    def fingerprint(self) -> str:
        """SHA-256 of every reading, for checking that a rerun is identical."""
        rows = [{**asdict(reading), "time": reading.time.isoformat()} for reading in self.readings]
        return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def leg_lengths_km(scenario: ScenarioInput) -> np.ndarray:
    points = scenario.waypoints
    return np.array(
        [float(haversine_km(a.lon, a.lat, b.lon, b.lat)) for a, b in zip(points[:-1], points[1:])]
    )


def position_at(scenario: ScenarioInput, distance_km: float) -> tuple[float, float]:
    """Where the vessel is after sailing the given distance along the route."""
    points = scenario.waypoints
    for (a, b), length in zip(zip(points[:-1], points[1:]), leg_lengths_km(scenario)):
        if distance_km <= length:
            return point_along(a.lon, a.lat, b.lon, b.lat, distance_km / length)
        distance_km -= length
    return points[-1].lon, points[-1].lat


def simulate(scenario: ScenarioInput, grid: Grid) -> Mission:
    route_km = float(leg_lengths_km(scenario).sum())
    speed_km_per_hour = scenario.vessel.speed_knots * KM_PER_NAUTICAL_MILE
    duration_hours = route_km / speed_km_per_hour
    interval_hours = scenario.sampling.interval_minutes / 60

    count = int(np.floor(duration_hours / interval_hours + 1e-9)) + 1
    # One noise value per planned reading, drawn up front, so reading k always gets
    # the same noise whether or not other readings turn out to have a value.
    noise = np.random.default_rng(scenario.sampling.random_seed).normal(
        0.0, scenario.sampling.noise_std_c, size=count
    )

    departure = scenario.vessel.departure_time.astimezone(timezone.utc)
    readings = []
    for k in range(count):
        time = departure + timedelta(hours=k * interval_hours)
        lon, lat = position_at(scenario, k * interval_hours * speed_km_per_hour)
        day = time.date().isoformat()
        status, reference = OK, None
        if not (scenario.data_period.start_date <= time.date() <= scenario.data_period.end_date) or day not in grid.dates:
            status = OUTSIDE_PERIOD
        else:
            cell = grid.cell_index(lon, lat)
            if cell is None:
                status = OUTSIDE_GRID
            else:
                value = grid.sst[grid.dates.index(day), cell[0], cell[1]]
                if np.isnan(value):
                    status = NO_VALUE
                else:
                    reference = float(value)
        readings.append(
            Reading(
                index=k,
                time=time,
                lon=lon,
                lat=lat,
                status=status,
                value_c=None if reference is None else reference + float(noise[k]),
                reference_c=reference,
            )
        )
    return Mission(readings=readings, route_km=route_km, duration_hours=duration_hours)
