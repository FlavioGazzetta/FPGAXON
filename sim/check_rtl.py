#!/usr/bin/env python3
"""Compare the RTL uplink stream (tb/tb_core.sv) with the bit-exact model.

Usage: check_rtl.py [--samples out/samples.hex] [--rtl out/rtl_out.hex]
Exit status 0 only if spike events and LFP frames match exactly.
"""
import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import json  # noqa: E402

from fpgaxon_sim import dsp_ref, packets, sorting  # noqa: E402
from fpgaxon_sim.config import ChipConfig  # noqa: E402


def main():
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", default=os.path.join(root, "out", "samples.hex"))
    ap.add_argument("--rtl", default=os.path.join(root, "out", "rtl_out.hex"))
    ap.add_argument("--nocar", action="store_true", help="RTL ran with car_en = 0")
    ap.add_argument("--n-ch", type=int, default=16)
    ap.add_argument("--centroids", help="JSON of the centroids loaded into the chip's sorter")
    args = ap.parse_args()
    chip = ChipConfig(car=not args.nocar, n_ch=args.n_ch)

    with open(args.samples) as f:
        u = np.array([int(line, 16) for line in f if line.strip()], np.uint16)
    n_frames = len(u) // chip.n_ch
    codes = u[: n_frames * chip.n_ch].view(np.int16).reshape(n_frames, chip.n_ch).T

    ref_ev, ref_lfp, dbg = dsp_ref.run(codes, chip)
    cents = {}
    if args.centroids:
        with open(args.centroids) as f:
            cents = {int(k): [tuple(c) for c in v] for k, v in json.load(f).items()}
    ref_ev = np.concatenate([ref_ev, sorting.assign(ref_ev, cents)[:, None]], 1)
    ref_sbp = dbg["sbp"]
    with open(args.rtl) as f:
        data = bytes(int(line, 16) for line in f if line.strip())
    rtl_ev, rtl_lfp, rtl_sbp, st = packets.parse(data, chip.n_ch)
    bad = st["crc_errors"] + st["bad_frames"]
    want_acks = [(0x01, 0x0E)] if args.nocar else []
    if st["acks"] != want_acks:
        print(f"  MISMATCH in downlink ACKs: {st['acks']} expected {want_acks}")
        bad += 1

    ok = True
    print(f"frames: {n_frames}   uplink bytes: {len(data)}   packets: {st['packets']}   "
          f"CRC errors: {st['crc_errors']}   bad frames: {st['bad_frames']}")
    print(f"spike events: ref {len(ref_ev)}  rtl {len(rtl_ev)}")
    if len(ref_ev) != len(rtl_ev) or not np.array_equal(ref_ev, rtl_ev):
        ok = False
        r = {tuple(x) for x in ref_ev.tolist()}
        t = {tuple(x) for x in rtl_ev.tolist()}
        print("  MISMATCH: only in ref:", sorted(r - t)[:10], " only in rtl:", sorted(t - r)[:10])
    print(f"LFP frames:   ref {len(ref_lfp)}  rtl {len(rtl_lfp)}")
    if set(ref_lfp) != set(rtl_lfp):
        ok = False
        print("  MISMATCH in LFP sequence numbers")
    else:
        diff = [s for s in ref_lfp if not np.array_equal(ref_lfp[s], rtl_lfp[s])]
        if diff:
            ok = False
            s = diff[0]
            print(f"  MISMATCH in {len(diff)} LFP frames, first seq {s}: ref {ref_lfp[s]} rtl {rtl_lfp[s]}")
    print(f"SBP frames:   ref {len(ref_sbp)}  rtl {len(rtl_sbp)}")
    if set(ref_sbp) != set(rtl_sbp) or any(not np.array_equal(ref_sbp[k], rtl_sbp[k]) for k in ref_sbp):
        ok = False
        print("  MISMATCH in SBP frames")
    if bad:
        ok = False
    print("RESULT:", "PASS - RTL is bit-exact with the Python chip model" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
