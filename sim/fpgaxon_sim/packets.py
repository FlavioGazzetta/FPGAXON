"""Uplink packet format produced by rtl/link/packetizer.sv (big-endian fields).

SPIKE (8 bytes):  A5 | 1c | ts[31:24] ts[23:16] ts[15:8] ts[7:0] | pk_hi pk_lo
                  c = channel (4 bits), ts = frame index of threshold crossing,
                  pk = signed peak (min) of spike-band signal in ADC codes.
LFP (4+2N bytes): 5A | 20 | seq_hi seq_lo | N x (lfp_hi lfp_lo)
                  seq = LFP frame counter (1 kHz), one int16 per channel.

The parser resynchronises on the sync+type pair. A production link would
add a CRC and byte stuffing (e.g. COBS) - see docs/architecture.md.
"""
import numpy as np

SPIKE_SYNC, SPIKE_TYPE = 0xA5, 0x10
LFP_SYNC, LFP_TYPE = 0x5A, 0x20


def spike_bytes(ts, ch, pk):
    pk &= 0xFFFF
    return bytes([SPIKE_SYNC, SPIKE_TYPE | ch, (ts >> 24) & 255, (ts >> 16) & 255,
                  (ts >> 8) & 255, ts & 255, pk >> 8, pk & 255])


def parse(data, n_ch):
    """Returns (events (n,3) [ts,ch,pk] sorted, lfp dict seq->int16[n_ch], n_bad_bytes)."""
    ev, lfp = [], {}
    i, bad = 0, 0
    L = 4 + 2 * n_ch
    while i < len(data):
        b0 = data[i]
        if b0 == SPIKE_SYNC and i + 8 <= len(data) and (data[i + 1] & 0xF0) == SPIKE_TYPE:
            ch = data[i + 1] & 0x0F
            ts = int.from_bytes(data[i + 2:i + 6], "big")
            pk = int.from_bytes(data[i + 6:i + 8], "big", signed=True)
            ev.append((ts, ch, pk))
            i += 8
        elif b0 == LFP_SYNC and i + L <= len(data) and data[i + 1] == LFP_TYPE:
            seq = int.from_bytes(data[i + 2:i + 4], "big")
            v = np.frombuffer(bytes(data[i + 4:i + L]), dtype=">i2").astype(np.int16)
            lfp[seq] = v
            i += L
        else:
            bad += 1
            i += 1
    events = np.array(ev, np.int64).reshape(-1, 3)
    if len(events):
        events = events[np.lexsort((events[:, 1], events[:, 0]))]
    return events, lfp, bad
