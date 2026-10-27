#!/usr/bin/env python3
"""Decoder stability across days.

Day 1 and day 2 record the same cells, but on day 2 preferred directions have
drifted (Perge et al. 2013: most units change within a day), the array has
moved by `--shift` um, and each cell's amplitude has changed by a few percent.
Decoders trained on day 1 are tested on day 2 without retraining, with only a
re-normalisation of the features (mean and scale from day 2's first minute, no
movement data needed), and against a decoder retrained on day 2.

    python3 sim/cross_day.py [--duration 60] [--pd-drift 20] [--shift 15]
"""
import argparse
import dataclasses
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fpgaxon_sim import afe, dsp_ref, evaluate, extracellular, network, task as task_mod  # noqa: E402
from fpgaxon_sim.config import ChipConfig, SimConfig  # noqa: E402


def session(pop, sim, chip, seed):
    rng = np.random.default_rng(seed)
    tk = task_mod.center_out(sim.duration_s, sim.dt_ms * 1e-3, rng)
    st, sn, beta = network.simulate(pop, tk, sim, rng)
    ext = extracellular.synthesize(pop, st, sn, beta, tk, sim, chip.fs, rng)
    codes, _ = afe.digitize(afe.frontend(ext["total_uv"], sim, chip.fs), sim)
    events, lfp, dbg = dsp_ref.run(codes, chip)
    return tk, events, dbg["sbp"]


def features(tk, events, sbp, chip, bin_s=0.05):
    n_bins = int(tk["t"][-1] / bin_s)
    dt = tk["t"][1] - tk["t"][0]
    idx = (np.arange(n_bins) * bin_s / dt + bin_s / dt / 2).astype(int)
    Y = tk["vel"][idx]
    S = evaluate._sbp_bins(sbp, chip.n_ch, chip.fs / chip.sbp_dec, bin_s, n_bins)
    C = evaluate._bin_counts(events, chip.n_ch, chip.fs, bin_s, n_bins)
    start = int(chip.warmup / chip.fs / bin_s) + 3
    return dict(sbp=S[start:], spikes=C[start:]), Y[start:]


def r2(Y, P):
    return 1 - ((Y - P) ** 2).sum(0) / ((Y - Y.mean(0)) ** 2).sum(0)


def run_kalman(F, Y, mu, sd, model):
    A, W, H, Q = model
    P = evaluate.kalman_run((F - mu) / sd, A, W, H, Q, 2, np.array([0.0, 0.0, 1.0]))
    return r2(Y, P)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=float, default=60.0)
    ap.add_argument("--pd-drift", type=float, default=20.0, help="rms change of preferred direction [deg]")
    ap.add_argument("--shift", type=float, default=15.0, help="array displacement [um]")
    ap.add_argument("--amp-jitter", type=float, default=0.1, help="per-cell amplitude change (log sd)")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "..", "out", "cross_day.json"))
    args = ap.parse_args()

    sim = SimConfig(duration_s=args.duration)
    chip = ChipConfig()
    pop1 = network.build_population(sim, np.random.default_rng(sim.seed))
    rng = np.random.default_rng(99)
    pop2 = dict(pop1)
    pop2["pd"] = (pop1["pd"] + np.deg2rad(args.pd_drift) * rng.standard_normal(len(pop1["pd"]))) % (2 * np.pi)
    d = rng.standard_normal(3)
    pop2["sites"] = pop1["sites"] + args.shift * d / np.linalg.norm(d)
    n = len(pop1["pos"])
    pop1["a0"] = sim.amp0_uv * np.exp(sim.amp0_sigma * rng.standard_normal(n))
    pop1["wave_j"] = rng.uniform(0.85, 1.15, n)
    pop2["a0"] = pop1["a0"] * np.exp(args.amp_jitter * rng.standard_normal(n))
    pop2["wave_j"] = pop1["wave_j"]

    print("day 1 ...", flush=True)
    F1, Y1 = features(*session(pop1, sim, chip, 11), chip)
    print("day 2 ...", flush=True)
    F2, Y2 = features(*session(pop2, sim, chip, 22), chip)

    res = {}
    n2 = len(Y2)
    tr2 = slice(0, int(0.7 * n2))
    te2 = slice(int(0.7 * n2), n2)
    cal = slice(0, int(0.3 * n2))   # day-2 neural data only (no movement) for re-normalisation
    for name in ("sbp", "spikes"):
        X1, X2 = F1[name], F2[name]
        mu1, sd1 = X1.mean(0), X1.std(0) + 1e-9
        m1 = evaluate.kalman_fit((X1 - mu1) / sd1, Y1, 2)
        fixed = run_kalman(X2[te2], Y2[te2], mu1, sd1, m1)
        mu2, sd2 = X2[cal].mean(0), X2[cal].std(0) + 1e-9
        renorm = run_kalman(X2[te2], Y2[te2], mu2, sd2, m1)
        mu3, sd3 = X2[tr2].mean(0), X2[tr2].std(0) + 1e-9
        m2 = evaluate.kalman_fit((X2[tr2] - mu3) / sd3, Y2[tr2], 2)
        retrain = run_kalman(X2[te2], Y2[te2], mu3, sd3, m2)
        res[name] = dict(day1_decoder=fixed.tolist(), renormalised=renorm.tolist(), retrained=retrain.tolist())
        print(f"{name:6s}  day-1 decoder on day 2: R2 {fixed[0]:5.2f} / {fixed[1]:5.2f}   "
              f"re-normalised: {renorm[0]:5.2f} / {renorm[1]:5.2f}   retrained: {retrain[0]:5.2f} / {retrain[1]:5.2f}")
    res["drift"] = dict(pd_deg=args.pd_drift, shift_um=args.shift, amp_jitter=args.amp_jitter)
    with open(args.out, "w") as f:
        json.dump(res, f, indent=1)


if __name__ == "__main__":
    main()
