"""Baseline reconstructions of a temperature field from sparse readings.

Two simple, non-learned methods that later models must be compared against:

* ``idw`` - inverse distance weighting: each cell is a weighted average of the
  readings, with weight 1 / distance^power. Near a reading the estimate is
  close to that reading; far from all readings it tends to their average.
* ``mean_field`` - every cell gets the mean of the readings. It uses no
  position information at all, so it shows how much IDW gains from position.

Both use only the readings' positions and (noisy) values. Neither sees the
reference field. Both ignore the time of each reading: a mission that lasts
several days is treated as one snapshot. That is a known simplification.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .geo import haversine_km


def idw(
    obs_lon: np.ndarray,
    obs_lat: np.ndarray,
    obs_value: np.ndarray,
    grid_lon: np.ndarray,
    grid_lat: np.ndarray,
    power: float = 2.0,
) -> np.ndarray:
    """Estimate a (lat, lon) field from readings by inverse distance weighting."""
    obs_lon, obs_lat, obs_value = (np.asarray(v, dtype=float) for v in (obs_lon, obs_lat, obs_value))
    if obs_value.size == 0:
        raise ValueError("IDW needs at least one reading")
    cell_lon, cell_lat = np.meshgrid(grid_lon, grid_lat)  # both shaped (lat, lon)
    # distance[c, k]: from cell c to reading k
    distance = haversine_km(cell_lon.reshape(-1, 1), cell_lat.reshape(-1, 1), obs_lon, obs_lat)

    on_reading = distance < 1e-6  # a reading exactly at a cell centre
    with np.errstate(divide="ignore"):
        weight = 1.0 / distance**power
    weight[on_reading.any(axis=1)] = 0.0  # those cells use only the coincident reading(s)
    weight[on_reading] = 1.0
    estimate = (weight * obs_value).sum(axis=1) / weight.sum(axis=1)
    return estimate.reshape(cell_lon.shape)


def mean_field(obs_value: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """The no-position baseline: the mean reading everywhere."""
    return np.full(shape, float(np.mean(obs_value)))


@dataclass(frozen=True)
class Errors:
    cells: int
    mae_c: float
    rmse_c: float
    bias_c: float  # mean of (estimate - reference); positive means too warm


def errors(estimate: np.ndarray, reference: np.ndarray, include: np.ndarray | None = None) -> Errors:
    """Compare an estimate with the reference over cells that have a reference value.

    ``include`` optionally narrows the comparison further, e.g. to cells the
    vessel never visited.
    """
    use = ~np.isnan(reference)
    if include is not None:
        use &= include
    difference = estimate[use] - reference[use]
    return Errors(
        cells=int(use.sum()),
        mae_c=float(np.abs(difference).mean()),
        rmse_c=float(np.sqrt((difference**2).mean())),
        bias_c=float(difference.mean()),
    )
