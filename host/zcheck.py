#!/usr/bin/env python3
"""Electrode impedance sweep: start it, read the IMPEDANCE packets, convert to ohms.

The chip measures every channel in turn at 1 kHz (50 ms each, so 0.8 s for 16
channels; recording pauses meanwhile) and sends {ch, I, Q} lock-in sums
(rtl/dsp/zmeas.sv). The host turns them into |Z| and phase with the
datasheet's current i = Cs dv/dt and a calibration from the physical model
(sim/fpgaxon_sim/impedance.py; on a real board: a known RC test load).

  python3 host/zcheck.py --write-hex out/zcheck_downlink.hex [--scale 1]
      downlink bytes that start a sweep (used by tb/tb_zcheck.sv)
  python3 host/zcheck.py --check out/zcheck_out.hex --log out/zcheck_log.txt
      simulation check: the chip's I, Q must equal the lock-in of the
      conversions the RHD model logged, and its gain must come out right
  python3 host/zcheck.py --serial /dev/ttyUSB1 [--scale 1]
      run a sweep on hardware and print the impedances
"""
import argparse
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sim"))
from fpgaxon_sim import impedance as Z, packets  # noqa: E402

LUT = Z.DAC_LUT.tolist()
PAIR = {(LUT[k - 1], LUT[k]): k for k in range(Z.N_PH)}


def report(imp, scale, cal):
    print(" ch     |Z| at 1 kHz   phase")
    out = {}
    for ch, i, q in imp:
        z = Z.to_ohms(i, q, scale, cal)
        v = abs(Z.volts(i, q)) * 1e6
        flag = "  saturated? use --scale 0" if v > 0.7 * Z.SAT_UV else ("  low signal, try --scale 3" if v < 50 else "")
        print(f" {ch:2d}  {abs(z) / 1e3:10.1f} kOhm  {np.angle(z, deg=True):6.1f} deg{flag}")
        out[ch] = z
    return out


def check(uplink, log, n_ch, scale):
    _, _, _, st = packets.parse(uplink, n_ch)
    rows = np.loadtxt(log, dtype=np.int64, ndmin=2)
    prev = 128
    ks = []
    for ch, dac, code in rows:      # DAC table phase of each logged conversion (from the step it follows)
        ks.append(PAIR.get((prev, dac), 0))
        prev = dac
    ks = np.array(ks)
    ok = st["crc_errors"] == 0 and st["bad_frames"] == 0 and len(st["imp"]) == n_ch
    amp = 2 * 127 * np.sin(np.pi / Z.N_PH)   # fundamental of the DAC step sequence, in DAC steps
    print(" ch   chip I        chip Q        model I       model Q     gain est / true")
    for ch, i, q in st["imp"]:
        m = rows[:, 0] == ch
        ei, eq = Z.lockin(rows[m, 2], ks[m])
        g = abs(Z.volts(i, q)) / (Z.LSB_UV * 1e-6) / amp
        true = 15 + 31 * ch
        good = (i, q) == (ei, eq) and abs(g / true - 1) < 0.01
        ok &= good
        print(f" {ch:2d}  {i:12d}  {q:12d}  {ei:12d}  {eq:12d}   {g:7.1f} / {true:4d}  {'' if good else 'MISMATCH'}")
    acks = [a for a in st["acks"] if a[0] == packets.REG_ZCHECK]
    ok &= acks == [(packets.REG_ZCHECK, 0x80 | scale)]
    print(f"impedance packets {len(st['imp'])}  ACK {acks}  CRC errors {st['crc_errors']}")
    print("RESULT:", "PASS - impedance lock-in is bit-exact with the Python model" if ok else "FAIL")
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scale", type=int, default=1, choices=(0, 1, 3))
    ap.add_argument("--pol", type=int, default=0, choices=(0, 1))
    ap.add_argument("--n-ch", type=int, default=16)
    ap.add_argument("--write-hex")
    ap.add_argument("--check")
    ap.add_argument("--log")
    ap.add_argument("--serial")
    ap.add_argument("--baud", type=int, default=1_000_000)
    args = ap.parse_args()
    cmd = packets.zcheck_command(args.scale, args.pol)
    if args.write_hex:
        with open(args.write_hex, "w") as f:
            f.write("\n".join(f"{b:02x}" for b in cmd) + "\n")
    if args.check:
        with open(args.check) as f:
            data = bytes(int(line, 16) for line in f if line.strip())
        sys.exit(0 if check(data, args.log, args.n_ch, args.scale) else 1)
    if args.serial:
        import serial  # pyserial
        cal = Z.calibrate(args.scale)
        s = serial.Serial(args.serial, args.baud, timeout=0.1)
        s.reset_input_buffer()
        s.write(cmd)
        rx = bytearray()
        t_end = time.time() + 0.06 * args.n_ch + 1.0
        while time.time() < t_end:
            rx += s.read(4096)
        _, _, _, st = packets.parse(bytes(rx), args.n_ch)
        report(sorted(st["imp"]), args.scale, cal)


if __name__ == "__main__":
    main()
