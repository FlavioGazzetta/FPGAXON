#!/usr/bin/env python3
"""Hardware-in-the-loop: replay simulated neural data through the chip.

The chip is switched to replay mode (ctrl bit 4) over the downlink, then each
frame of 16 ADC samples is sent as a CRC-protected command (20 | 16 x int16).
The chip processes them exactly as if they came from the front end, and its
uplink is compared with the bit-exact Python model.

  python3 host/hil.py --samples out/samples.hex --frames 6000 --write-hex out/downlink.hex
      writes the downlink byte stream (used by tb/tb_top.sv)
  python3 host/hil.py --samples out/samples.hex --frames 6000 --serial /dev/ttyUSB1 [--baud 3000000]
      runs it on an iCEBreaker and checks the result

At 1 Mbaud a frame takes 370 us, so replay runs at about 1/7 of real time; the
chip's processing does not depend on the sample rate.
"""
import argparse
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sim"))
from fpgaxon_sim import dsp_ref, packets, sorting  # noqa: E402
from fpgaxon_sim.config import ChipConfig  # noqa: E402

CTRL_REPLAY = 0x1F  # CAR, LFP, SBP, spikes, replay


def load_samples(path, n_ch, frames=None):
    with open(path) as f:
        u = np.array([int(line, 16) for line in f if line.strip()], np.uint16)
    n = len(u) // n_ch
    if frames:
        n = min(n, frames)
    return u[: n * n_ch].view(np.int16).reshape(n, n_ch).T


def downlink(codes):
    out = bytearray(packets.write_command(packets.REG_CTRL, CTRL_REPLAY))
    for f in range(codes.shape[1]):
        out += packets.samples_command(codes[:, f])
    return bytes(out)


def compare(codes, data, chip, expect_acks):
    ref_ev, ref_lfp, dbg = dsp_ref.run(codes, chip)
    ref_ev = np.concatenate([ref_ev, sorting.assign(ref_ev, {})[:, None]], 1)   # no centroids loaded
    ev, lfp, sbp, st = packets.parse(data, chip.n_ch)
    ok = (np.array_equal(ref_ev, ev) and set(ref_lfp) == set(lfp) and set(dbg["sbp"]) == set(sbp)
          and all(np.array_equal(ref_lfp[k], lfp[k]) for k in ref_lfp)
          and all(np.array_equal(dbg["sbp"][k], sbp[k]) for k in dbg["sbp"])
          and st["crc_errors"] == 0 and st["bad_frames"] == 0 and st["acks"] == expect_acks)
    print(f"frames {codes.shape[1]}  spikes ref {len(ref_ev)} chip {len(ev)}  LFP ref {len(ref_lfp)} "
          f"chip {len(lfp)}  SBP ref {len(dbg['sbp'])} chip {len(sbp)}  CRC errors {st['crc_errors']}  "
          f"ACKs {st['acks']}")
    print("RESULT:", "PASS - chip output is bit-exact with the Python model" if ok else "FAIL")
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--samples", required=True)
    ap.add_argument("--frames", type=int, default=6000)
    ap.add_argument("--write-hex")
    ap.add_argument("--serial")
    ap.add_argument("--baud", type=int, default=1_000_000)
    ap.add_argument("--check", help="uplink capture (hex, one byte per line) to compare")
    ap.add_argument("--n-ch", type=int, default=16)
    args = ap.parse_args()
    chip = ChipConfig(n_ch=args.n_ch)
    codes = load_samples(args.samples, chip.n_ch, args.frames)
    dl = downlink(codes)

    if args.write_hex:
        with open(args.write_hex, "w") as f:
            f.write("\n".join(f"{b:02x}" for b in dl) + "\n")
        print(f"wrote {len(dl)} downlink bytes for {codes.shape[1]} frames to {args.write_hex}")
    if args.check:
        with open(args.check) as f:
            data = bytes(int(line, 16) for line in f if line.strip())
        sys.exit(0 if compare(codes, data, chip, [(packets.REG_CTRL, CTRL_REPLAY)]) else 1)
    if args.serial:
        import serial  # pyserial
        s = serial.Serial(args.serial, args.baud, timeout=0.05)
        s.reset_input_buffer()
        rx = bytearray()
        t0 = time.time()
        for i in range(0, len(dl), 256):
            s.write(dl[i:i + 256])
            rx += s.read(s.in_waiting or 0)
        t_end = time.time() + 1.0
        while time.time() < t_end:
            rx += s.read(4096)
        print(f"sent {len(dl)} bytes in {time.time() - t0:.1f} s, received {len(rx)}")
        sys.exit(0 if compare(codes, bytes(rx), chip, [(packets.REG_CTRL, CTRL_REPLAY)]) else 1)


if __name__ == "__main__":
    main()
