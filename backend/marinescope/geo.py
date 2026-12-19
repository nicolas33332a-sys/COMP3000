"""Distances and positions on a spherical Earth.

All functions take longitude then latitude, in degrees (WGS84 values treated
as points on a sphere). The spherical approximation is within about 0.5% of
the ellipsoid, which is far finer than the 0.25-degree data grid.
"""

from __future__ import annotations

import numpy as np

EARTH_RADIUS_KM = 6371.0088  # mean Earth radius (IUGG)
KM_PER_NAUTICAL_MILE = 1.852  # exact, by definition


def haversine_km(lon1, lat1, lon2, lat2):
    """Great-circle distance in km. Accepts numbers or numpy arrays (broadcast)."""
    lon1, lat1, lon2, lat2 = (np.radians(np.asarray(v, dtype=float)) for v in (lon1, lat1, lon2, lat2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


def _to_vector(lon: float, lat: float) -> np.ndarray:
    lon, lat = np.radians(lon), np.radians(lat)
    return np.array([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)])


def point_along(lon1: float, lat1: float, lon2: float, lat2: float, fraction: float) -> tuple[float, float]:
    """The point a given fraction (0..1) of the way along the great circle from 1 to 2."""
    a, b = _to_vector(lon1, lat1), _to_vector(lon2, lat2)
    angle = np.arccos(np.clip(a @ b, -1.0, 1.0))
    if angle < 1e-12:  # the two points coincide
        return float(lon1), float(lat1)
    v = (np.sin((1 - fraction) * angle) * a + np.sin(fraction * angle) * b) / np.sin(angle)
    return float(np.degrees(np.arctan2(v[1], v[0]))), float(np.degrees(np.arcsin(np.clip(v[2], -1.0, 1.0))))
