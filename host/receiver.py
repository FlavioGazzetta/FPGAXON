#!/usr/bin/env python3
"""Host-side receiver for the FPGAXON uplink.

Reads the COBS-framed byte stream (one 00 byte ends each packet), checks each
packet's CRC, and keeps running statistics. With a decoder model from
sim/run_sim.py (out/decoder.npz) it decodes hand velocity online from the
spike-band power packets with the same Kalman filter used offline.

Sources:
  --serial /dev/ttyUSB1 [--baud 1000000]   live, from the iCEBreaker's UART (needs pyserial)
  --hex out/rtl_out.hex                     replay of the RTL testbench output
  --bin capture.bin                         replay of a raw capture

  --corrupt 1e-3   flip random bits at this rate per byte, to see the link recover
  --decoder out/decoder.npz
  --set thr=96 --set ctrl=0x0F --set mask=0x00FF   (with --serial) configure the chip first;
                                                   each write is confirmed by an ACK packet

Exit status is 0 when the stream parsed with no CRC errors (or, with --corrupt,
when every damaged packet was caught and the parser kept going).
"""
import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "sim"))
from fpgaxon_sim import impedance, packets  # noqa: E402


class StreamParser:
    """Incremental: feed() any chunk of bytes, get decoded packets back."""

    def __init__(self, n_ch):
        self.n_ch = n_ch
        self.buf = bytearray()
        self.stats = dict(bytes=0, packets=0, spikes=0, lfp=0, sbp=0, crc_errors=0, bad_frames=0,
                          lost_lfp=0, lost_sbp=0)
        self._last_seq = {}

    def _seq_gap(self, kind, seq):
        last = self._last_seq.get(kind)
        if last is not None:
            gap = (seq - last - 1) & 0xFFFF
            if gap < 1000:
                self.stats["lost_" + kind] += gap
        self._last_seq[kind] = seq

    def feed(self, data):
        self.stats["bytes"] += len(data)
        self.buf += data
        out = []
        while True:
            k = self.buf.find(0)
            if k < 0:
                break
            fr = bytes(self.buf[:k])
            del self.buf[:k + 1]
            if not fr:
                continue
            p = packets.cobs_decode(fr)
            if p is None or len(p) < 3:
                self.stats["bad_frames"] += 1
                continue
            body, crc = p[:-2], int.from_bytes(p[-2:], "big")
            if packets.crc16(body) != crc:
                self.stats["crc_errors"] += 1
                continue
            t = body[0]
            if t == packets.T_SPIKE and len(body) == 12:
                ts = int.from_bytes(body[2:6], "big")
                pk = int.from_bytes(body[6:8], "big", signed=True)
                pos = int.from_bytes(body[8:10], "big", signed=True)
                out.append(("spike", ts, body[1], pk, pos, body[10], body[11]))
                self.stats["spikes"] += 1
            elif t == packets.T_ACK and len(body) == 3:
                out.append(("ack", body[1], body[2]))
            elif t == packets.T_IMP and len(body) == 10:
                out.append(("imp", body[1], int.from_bytes(body[2:6], "big", signed=True),
                            int.from_bytes(body[6:10], "big", signed=True)))
            elif t in (packets.T_LFP, packets.T_SBP) and len(body) == 3 + 2 * self.n_ch:
                seq = int.from_bytes(body[1:3], "big")
                kind = "lfp" if t == packets.T_LFP else "sbp"
                dt = ">i2" if kind == "lfp" else ">u2"
                out.append((kind, seq, np.frombuffer(body[3:], dtype=dt).astype(np.int32)))
                self.stats[kind] += 1
                self._seq_gap(kind, seq)
            else:
                self.stats["bad_frames"] += 1
                continue
            self.stats["packets"] += 1
        return out


class OnlineKalman:
    """Kalman velocity decoder fed with SBP frames, one update per bin."""

    def __init__(self, path):
        m = np.load(path)
        self.A, self.W, self.H, self.Q = m["A"], m["W"], m["H"], m["Q"]
        self.mu, self.sd = m["mu"], m["sd"]
        self.lead = int(m["lead"])
        self.per_bin = int(round(float(m["bin_s"]) * float(m["sbp_fs"])))
        self.Qi = np.linalg.inv(self.Q)
        self.x = np.array([0.0, 0.0, 1.0])
        self.P = np.eye(3) * 1e-3
        self.acc, self.k = None, 0
        self.hist = []
        self.vel = []

    def add_sbp(self, frame):
        f = frame.astype(float)
        self.acc = f if self.acc is None else self.acc + f
        self.k += 1
        if self.k < self.per_bin:
            return None
        z = (self.acc / self.k - self.mu) / self.sd
        self.acc, self.k = None, 0
        self.hist.append(z)
        self.x = self.A @ self.x
        self.P = self.A @ self.P @ self.A.T + self.W
        if len(self.hist) > self.lead:
            zl = self.hist[-1 - self.lead]
            Pi = np.linalg.inv(self.P) + self.H.T @ self.Qi @ self.H
            self.P = np.linalg.inv(Pi)
            self.x = self.x + self.P @ self.H.T @ self.Qi @ (zl - self.H @ self.x)
        self.vel.append(self.x[:2].copy())
        return self.x[:2]


def config_frames(sets):
    """['thr=96', 'mask=0x00ff'] -> downlink frames (packets.write_command)."""
    out = []
    for item in sets:
        k, v = item.split("=")
        v = int(v, 0)
        if k == "thr":
            out.append(packets.write_command(packets.REG_THR, v))
        elif k == "ctrl":
            out.append(packets.write_command(packets.REG_CTRL, v))
        elif k == "zcheck":               # zcheck=1: impedance sweep with Cs 1 pF (0: 0.1, 3: 10)
            out.append(packets.zcheck_command(v))
        elif k == "mask":
            out += [packets.write_command(packets.REG_MASK_LO, v & 255),
                    packets.write_command(packets.REG_MASK_HI, v >> 8)]
        else:
            raise SystemExit(f"unknown register {k}")
    return out


def read_source(args):
    if args.ble:
        from ble_link import Link
        link = Link(args.ble)
        for fr in config_frames(args.set):
            link.write(fr)
        while True:
            yield link.rx.get()
    if args.serial:
        import serial  # pyserial
        s = serial.Serial(args.serial, args.baud, timeout=0.1)
        for fr in config_frames(args.set):
            s.write(fr)
        while True:
            yield s.read(4096)
    elif args.hex:
        with open(args.hex) as f:
            data = bytes(int(line, 16) for line in f if line.strip())
        for i in range(0, len(data), 512):
            yield data[i:i + 512]
    else:
        with open(args.bin, "rb") as f:
            while True:
                b = f.read(4096)
                if not b:
                    return
                yield b


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--serial")
    src.add_argument("--ble", nargs="?", const="FPGAXON", metavar="NAME", help="implant over Bluetooth (needs bleak)")
    src.add_argument("--hex")
    src.add_argument("--bin")
    ap.add_argument("--baud", type=int, default=1_000_000)
    ap.add_argument("--n-ch", type=int, default=16)
    ap.add_argument("--decoder", default=None)
    ap.add_argument("--corrupt", type=float, default=0.0, help="bit-flip probability per byte")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--set", action="append", default=[], metavar="REG=VALUE",
                    help="thr, ctrl, mask or zcheck; needs --serial or --ble")
    args = ap.parse_args()

    rng = np.random.default_rng(args.seed)
    parser = StreamParser(args.n_ch)
    kal = OnlineKalman(args.decoder) if args.decoder and os.path.exists(args.decoder) else None
    n_hit = 0
    zscale = 1
    for chunk in read_source(args):
        if args.corrupt > 0 and chunk:
            b = bytearray(chunk)
            hit = np.nonzero(rng.random(len(b)) < args.corrupt)[0]
            for i in hit:
                b[i] ^= 1 << int(rng.integers(8))
            n_hit += len(hit)
            chunk = bytes(b)
        for pkt in parser.feed(chunk):
            if pkt[0] == "ack":
                print(f"\nchip acknowledged register {pkt[1]:02x} = {pkt[2]:02x}")
                if pkt[1] == packets.REG_ZCHECK:
                    zscale = pkt[2] & 3
            if pkt[0] == "imp":
                z = impedance.to_ohms(pkt[2], pkt[3], zscale, impedance.calibrate(zscale))
                print(f"\nelectrode {pkt[1]:2d}: |Z| = {abs(z) / 1e3:.0f} kOhm at 1 kHz, {np.angle(z, deg=True):.0f} deg")
            if kal is not None and pkt[0] == "sbp":
                v = kal.add_sbp(pkt[2])
                if v is not None and args.serial and not args.quiet:
                    print(f"\rv = ({v[0]:+.3f}, {v[1]:+.3f}) m/s  packets {parser.stats['packets']}  "
                          f"CRC errors {parser.stats['crc_errors']}", end="", flush=True)
    st = parser.stats
    print(f"bytes {st['bytes']}  packets {st['packets']} (spike {st['spikes']}, LFP {st['lfp']}, "
          f"SBP {st['sbp']})  CRC errors {st['crc_errors']}  bad frames {st['bad_frames']}  "
          f"lost LFP {st['lost_lfp']}  lost SBP {st['lost_sbp']}")
    if args.corrupt > 0:
        print(f"corrupted {n_hit} bytes -> {st['crc_errors'] + st['bad_frames']} packets rejected, "
              f"parser resynchronised after every one")
    if kal is not None and kal.vel:
        v = np.array(kal.vel)
        print(f"decoded {len(v)} velocity bins online, |v| mean {np.linalg.norm(v, axis=1).mean():.3f} m/s")
    ok = st["packets"] > 0 and (args.corrupt > 0 or st["crc_errors"] + st["bad_frames"] == 0)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
