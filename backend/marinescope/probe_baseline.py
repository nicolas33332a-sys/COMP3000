"""Feasibility probe (backlog MS-07): one simulated mission, reconstructed with IDW.

    python -m marinescope.probe_baseline

Uses the shared example scenario and the downloaded NOAA pilot subset. Writes
results.json and a figure to docs/evaluation/s01-baseline-probe/ (a local
folder that is not kept in Git) and prints the results.

This shows the data path works end to end and gives a first runtime. It is ONE
route in ONE two-week sample: it is not evidence about how accurate any method
is in general.
"""

from __future__ import annotations

import json
import platform
import statistics
import time
from dataclasses import asdict
from datetime import date
from pathlib import Path

import numpy as np

from . import config, reference
from .reconstruction import errors, idw, mean_field
from .scenario import ScenarioInput
from .simulation import Grid, simulate

EXAMPLE = config.REPO_ROOT / "contracts" / "scenario.example.json"
OUT_DIR = config.REPO_ROOT / "docs" / "evaluation" / "s01-baseline-probe"
TIMING_REPEATS = 50


def main() -> None:
    scenario = ScenarioInput.model_validate_json(EXAMPLE.read_text(encoding="utf-8"))
    data = reference.load()
    grid = Grid.from_reference(data)

    mission = simulate(scenario, grid)
    rerun_identical = simulate(scenario, grid).fingerprint() == mission.fingerprint()
    usable = mission.usable
    obs_lon = np.array([r.lon for r in usable])
    obs_lat = np.array([r.lat for r in usable])
    obs_value = np.array([r.value_c for r in usable])  # noisy values: all the methods may see

    durations = []
    for _ in range(TIMING_REPEATS):
        start = time.perf_counter()
        estimate = idw(obs_lon, obs_lat, obs_value, grid.lon, grid.lat)
        durations.append(time.perf_counter() - start)
    constant = mean_field(obs_value, estimate.shape)

    # Cells the vessel took at least one usable reading in.
    visited = np.zeros(estimate.shape, dtype=bool)
    for reading in usable:
        visited[grid.cell_index(reading.lon, reading.lat)] = True

    # The mission spans several UTC days but the baselines give one snapshot,
    # so compare that snapshot with the reference on each day of the mission.
    mission_days = sorted({r.time.date().isoformat() for r in usable})
    comparison = {}
    for day in mission_days:
        truth = grid.sst[grid.dates.index(day)]
        comparison[day] = {
            "idw_all_cells": asdict(errors(estimate, truth)),
            "idw_unvisited_cells": asdict(errors(estimate, truth, include=~visited)),
            "mean_of_readings_all_cells": asdict(errors(constant, truth)),
            "mean_of_readings_unvisited_cells": asdict(errors(constant, truth, include=~visited)),
        }

    statuses: dict[str, int] = {}
    for reading in mission.readings:
        statuses[reading.status] = statuses.get(reading.status, 0) + 1

    results = {
        "purpose": "Feasibility probe (MS-07). One mission, one region, one fortnight. Not accuracy evidence.",
        "run_on": date.today().isoformat(),
        "scenario": scenario.name,
        "reference_data": data.manifest["subset"]["file_name"],
        "mission": {
            "route_km": round(mission.route_km, 2),
            "duration_hours": round(mission.duration_hours, 2),
            "first_reading_utc": mission.readings[0].time.isoformat(),
            "last_reading_utc": mission.readings[-1].time.isoformat(),
            "planned_readings": len(mission.readings),
            "readings_by_status": statuses,
            "cells_visited": int(visited.sum()),
            "cells_with_reference_value": int((~np.isnan(grid.sst[0])).sum()),
            "noise_std_c_requested": scenario.sampling.noise_std_c,
            "noise_std_c_realised": round(float(np.std([r.value_c - r.reference_c for r in usable])), 4),
            "rerun_identical": rerun_identical,
            "fingerprint_sha256": mission.fingerprint(),
        },
        "reconstruction": {
            "methods": {
                "idw": "inverse distance weighting, power 2, great-circle distance, all readings, time ignored",
                "mean_of_readings": "the mean reading in every cell (uses no positions)",
            },
            "errors_by_reference_day_c": comparison,
        },
        "idw_runtime": {
            "grid_cells": int(estimate.size),
            "readings": len(usable),
            "repeats": TIMING_REPEATS,
            "median_ms": round(statistics.median(durations) * 1000, 3),
            "max_ms": round(max(durations) * 1000, 3),
            "machine": f"{platform.system()} {platform.release()}, {platform.processor()}",
            "python": platform.python_version(),
            "numpy": np.__version__,
        },
    }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8", newline="\n")
    _plot(grid, estimate, obs_lon, obs_lat, mission_days[0], OUT_DIR / "probe.png")
    print(json.dumps(results, indent=2))
    print(f"Wrote {OUT_DIR}")


def _plot(grid: Grid, estimate: np.ndarray, obs_lon, obs_lat, day: str, path: Path) -> None:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:  # matplotlib is in the optional "data" extra
        print("matplotlib not installed; skipping the figure")
        return

    truth = grid.sst[grid.dates.index(day)]
    shown = np.where(np.isnan(truth), np.nan, estimate)  # do not draw estimates over land
    step = float(grid.lat[1] - grid.lat[0])
    lon_e = np.append(grid.lon - step / 2, grid.lon[-1] + step / 2)
    lat_e = np.append(grid.lat - step / 2, grid.lat[-1] + step / 2)
    low, high = np.nanmin(truth), np.nanmax(truth)
    limit = float(np.nanmax(np.abs(shown - truth)))

    fig, axes = plt.subplots(1, 3, figsize=(16, 4.4), constrained_layout=True)
    panels = [
        (truth, f"Reference: NOAA OISST v2.1, {day}", "viridis", low, high, "SST (°C)"),
        (shown, "IDW reconstruction from the simulated readings", "viridis", low, high, "SST (°C)"),
        (shown - truth, "IDW minus reference", "RdBu_r", -limit, limit, "Difference (°C)"),
    ]
    for ax, (values, title, cmap_name, vmin, vmax, label) in zip(axes, panels):
        cmap = plt.get_cmap(cmap_name).copy()
        cmap.set_bad("#d9d9d9")
        mesh = ax.pcolormesh(lon_e, lat_e, np.ma.masked_invalid(values), cmap=cmap, vmin=vmin, vmax=vmax)
        fig.colorbar(mesh, ax=ax, label=label)
        ax.plot(obs_lon, obs_lat, ".", color="white", markeredgecolor="black", markersize=6, label="Reading positions")
        ax.set_title(title, fontsize=10)
        ax.set_xlabel("Longitude (°E)")
        ax.set_ylabel("Latitude (°N)")
        ax.set_aspect(1 / np.cos(np.deg2rad(grid.lat.mean())))
    axes[0].legend(loc="lower left", fontsize=8)
    fig.suptitle(
        "Feasibility probe: one simulated mission, one day shown. Illustrates the pipeline; not accuracy evidence.",
        fontsize=9,
    )
    fig.savefig(path, dpi=130)


if __name__ == "__main__":
    main()
