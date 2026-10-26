#!/usr/bin/env python3
"""Learn per-channel sorting centroids from the model's spike events (the host's
job after a short calibration recording) and write them as a JSON file and as
the downlink command stream that loads them into the chip (rtl/dsp/sorter.sv)."""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fpgaxon_sim import sorting  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="out/dataset.npz")
    ap.add_argument("--json", default="out/centroids.json")
    ap.add_argument("--hex", default="out/centroids.hex")
    ap.add_argument("--n-ch", type=int, default=16)
    args = ap.parse_args()
    ev = np.load(args.dataset)["events"]
    cents = sorting.learn(ev, args.n_ch)
    with open(args.json, "w") as f:
        json.dump({str(k): v for k, v in cents.items()}, f)
    data = b"".join(sorting.commands(cents))
    with open(args.hex, "w") as f:
        f.write("\n".join(f"{b:02x}" for b in data) + "\n")
    print(f"{sum(len(v) for v in cents.values())} centroids on {len(cents)} channels, "
          f"{len(data)} downlink bytes -> {args.hex}")


if __name__ == "__main__":
    main()
