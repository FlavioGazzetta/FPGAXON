#!/usr/bin/env python3
"""Accuracy of the on-chip electrode impedance test.

Each electrode is a spreading resistance + constant-phase element (Pt, alpha 0.8)
with |Z(1 kHz)| drawn log-normally around --median (kOhm). One lead is broken
(open: only the ~12 pF input capacitance remains) and one is shorted (5 kOhm).
The test runs through the physical model of the measurement
(fpgaxon_sim.impedance.waveform: DAC staircase, 10 kHz DAC filter, Cs, 12 pF,
amplifier band, sampling instant) with the recorded neural signal of that
channel as background, then the chip's bit-exact lock-in, then the host:
calibration (known RC test load), auto-ranging over Cs = 10, 1, 0.1 pF (largest
current whose response stays below 3.5 mV) and de-embedding of the 12 pF.

    python3 sim/zcheck_study.py [--median 300] [--n 16]
"""
import argparse
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fpgaxon_sim import impedance as Z  # noqa: E402

W = 2 * np.pi * Z.F_TEST


def deembed(z):
    """Remove the 12 pF amplifier/pad capacitance in parallel with the electrode."""
    y = 1 / z - 1j * W * Z.C_PAR
    return 1 / y if abs(y) > 1e-9 else complex(np.inf)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--median", type=float, default=300.0, help="median |Z| at 1 kHz [kOhm]")
    ap.add_argument("--sigma", type=float, default=0.6, help="log-normal spread")
    ap.add_argument("--n", type=int, default=16)
    ap.add_argument("--data", default=os.path.join(os.path.dirname(__file__), "..", "out", "dataset.npz"))
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "..", "out", "zcheck_study.json"))
    args = ap.parse_args()
    rng = np.random.default_rng(5)
    codes = np.load(args.data)["codes"] if os.path.exists(args.data) else None

    z1k = args.median * 1e3 * np.exp(args.sigma * rng.standard_normal(args.n))
    kind = ["ok"] * args.n
    kind[3], kind[11] = "open", "short"
    cal = {sc: Z.calibrate(sc) for sc in (0, 1, 3)}

    rows = []
    print(" ch  kind    true |Z|    Cs     measured   de-embedded   error  flag")
    for ch in range(args.n):
        if kind[ch] == "open":
            zf = lambda f: np.full(np.shape(f), 1e12, complex)     # noqa: E731
            true = np.inf
        elif kind[ch] == "short":
            zf = lambda f: np.full(np.shape(f), 5e3, complex)      # noqa: E731
            true = 5e3
        else:
            zf = Z.electrode_z(z1k[ch], alpha=0.8)
            true = abs(zf(Z.F_TEST))
        noise = codes[ch % codes.shape[0]].astype(float) if codes is not None else None
        res = {}
        for sc in (3, 1, 0):          # auto-range from the largest test current down
            zm, i, q, sat = Z.measure(zf, sc, noise_codes=noise, rng=rng, cal=cal[sc])
            v = abs(Z.volts(i, q)) * 1e6
            res[sc] = (zm, v)
            if v < 0.7 * Z.SAT_UV:
                break
        sc = min(res)                 # the last range tried
        zm = res[sc][0]
        over = res[sc][1] >= 0.7 * Z.SAT_UV   # even 0.1 pF saturates: |Z| > ~9 MOhm
        ze = complex(np.inf) if over else deembed(zm)
        flag = "OPEN -> mask" if over or abs(ze) > 5e6 else ("SHORT -> mask" if abs(ze) < 20e3 else "")
        err = (abs(ze) / true - 1) * 100 if np.isfinite(true) else float("nan")
        meas = "  over range" if over else f"{abs(zm) / 1e3:10.0f} k"
        print(f" {ch:2d}  {kind[ch]:5s}  {true / 1e3 if np.isfinite(true) else np.inf:8.0f} k  {Z.CS[sc] * 1e12:4.1f} pF "
              f"{meas}  {abs(ze) / 1e3:10.0f} k  {err:+6.1f} %  {flag}")
        rows.append(dict(ch=ch, kind=kind[ch], true=true if np.isfinite(true) else None, cs_pf=Z.CS[sc] * 1e12,
                         measured=None if over else abs(zm), deembedded=abs(ze) if np.isfinite(abs(ze)) else None,
                         phase_deg=float(np.angle(ze, deg=True)) if np.isfinite(abs(ze)) else None,
                         err_pct=None if np.isnan(err) else err, flag=flag))
    ok = [r for r in rows if r["kind"] == "ok"]
    e = np.array([abs(r["err_pct"]) for r in ok])
    flags_right = all((r["flag"] != "") == (r["kind"] != "ok") for r in rows)
    print(f"healthy electrodes: |error| median {np.median(e):.1f} %, max {e.max():.1f} %;  "
          f"open/short flagged correctly: {flags_right};  sweep time {3 * args.n * (Z.SETTLE + Z.MEAS) / 20e3:.1f} s max")
    with open(args.out, "w") as f:
        json.dump(dict(rows=rows, median_err_pct=float(np.median(e)), max_err_pct=float(e.max()),
                       flags_correct=flags_right), f, indent=1)


if __name__ == "__main__":
    main()
