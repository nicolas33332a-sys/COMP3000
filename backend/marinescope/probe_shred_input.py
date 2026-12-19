"""Feasibility probe (backlog MS-07): can a SHRED-style network take our data?

    python -m marinescope.probe_shred_input

Needs PyTorch, which is NOT a dependency of the application:
    pip install torch --index-url https://download.pytorch.org/whl/cpu

SHRED (SHallow REcurrent Decoder) is a published architecture: a recurrent
network reads a short history of sensor readings and a small fully connected
decoder maps its final state to the whole field. This script builds that shape
of network at a tiny size, feeds it windows of our simulated readings and
checks that tensors of the right shape come out and that gradients flow.

It trains NOTHING and measures NO accuracy. The network has random weights.
The exact input layout for a moving sensor (which features, how positions are
encoded, how many lags) is an assumption here and must be checked against the
mobile-sensor SHRED paper before any real experiment.
"""

from __future__ import annotations

import json
import platform
import statistics
import time
from datetime import date

import numpy as np

from . import config, reference
from .scenario import ScenarioInput
from .simulation import Grid, simulate

EXAMPLE = config.REPO_ROOT / "contracts" / "scenario.example.json"
OUT_DIR = config.REPO_ROOT / "docs" / "evaluation" / "s01-shred-input-check"

LAGS = 8  # readings per input window (assumption for this check)
HIDDEN = 32
DECODER = 64
REPEATS = 50


def main() -> None:
    try:
        import torch
        from torch import nn
    except ImportError as error:
        raise SystemExit(f"PyTorch is not installed ({error}). See the top of this file.") from error

    torch.manual_seed(0)
    scenario = ScenarioInput.model_validate_json(EXAMPLE.read_text(encoding="utf-8"))
    grid = Grid.from_reference(reference.load())
    readings = simulate(scenario, grid).usable

    # Input: each sample is LAGS consecutive readings; each reading is (value, lon, lat).
    features = np.array([[r.value_c, r.lon, r.lat] for r in readings], dtype=np.float32)
    features = (features - features.mean(axis=0)) / features.std(axis=0)  # scale for the shape check only
    windows = np.stack([features[i : i + LAGS] for i in range(len(features) - LAGS + 1)])

    # Target: the reference field (cells that have a value) on the day of each window's last reading.
    has_value = ~np.isnan(grid.sst[0])
    targets = np.stack(
        [grid.sst[grid.dates.index(readings[i + LAGS - 1].time.date().isoformat())][has_value]
         for i in range(len(windows))]
    ).astype(np.float32)
    targets = (targets - targets.mean()) / targets.std()

    class TinyShred(nn.Module):
        def __init__(self, n_features: int, n_cells: int) -> None:
            super().__init__()
            self.recurrent = nn.LSTM(n_features, HIDDEN, num_layers=2, batch_first=True)
            self.decoder = nn.Sequential(nn.Linear(HIDDEN, DECODER), nn.ReLU(), nn.Linear(DECODER, n_cells))

        def forward(self, x):
            _, (hidden, _) = self.recurrent(x)
            return self.decoder(hidden[-1])  # final state of the last recurrent layer

    model = TinyShred(windows.shape[2], targets.shape[1])
    x, y = torch.from_numpy(windows), torch.from_numpy(targets)

    model.eval()
    forward_times = []
    with torch.no_grad():
        for _ in range(REPEATS):
            start = time.perf_counter()
            output = model(x)
            forward_times.append(time.perf_counter() - start)

    # One backward pass, only to confirm gradients reach every parameter. Not training.
    model.train()
    start = time.perf_counter()
    loss = nn.functional.mse_loss(model(x), y)
    loss.backward()
    backward_seconds = time.perf_counter() - start
    gradients_ok = all(p.grad is not None and torch.isfinite(p.grad).all() for p in model.parameters())

    results = {
        "purpose": "Shape and runtime check only (MS-07). Random weights, no training, no accuracy.",
        "run_on": date.today().isoformat(),
        "assumptions_to_check_against_the_paper": [
            f"{LAGS} consecutive readings per input window",
            "three features per reading: temperature, longitude, latitude",
            "target is the full field on the day of the window's last reading",
        ],
        "input": {"shape_samples_lags_features": list(windows.shape), "readings_available": len(readings)},
        "target": {"shape_samples_cells": list(targets.shape)},
        "model": {
            "recurrent": f"LSTM, 2 layers, hidden size {HIDDEN}",
            "decoder": f"Linear({HIDDEN}->{DECODER}), ReLU, Linear({DECODER}->{targets.shape[1]})",
            "parameters": sum(p.numel() for p in model.parameters()),
        },
        "forward": {
            "output_shape": list(output.shape),
            "output_matches_target_shape": list(output.shape) == list(targets.shape),
            "all_finite": bool(torch.isfinite(output).all()),
            "median_ms_for_all_samples": round(statistics.median(forward_times) * 1000, 3),
            "repeats": REPEATS,
        },
        "backward": {
            "gradients_reach_every_parameter": bool(gradients_ok),
            "one_pass_ms": round(backward_seconds * 1000, 2),
        },
        "environment": {
            "torch": torch.__version__,
            "device": "cpu",
            "cuda_available": bool(torch.cuda.is_available()),
            "threads": torch.get_num_threads(),
            "python": platform.python_version(),
            "machine": f"{platform.system()} {platform.release()}, {platform.processor()}",
        },
        "what_this_does_not_show": [
            "whether the model can learn anything from this data",
            f"whether {len(windows)} samples from one mission are remotely enough (they are not)",
            "training time for a real data set",
        ],
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
