"""Bit-exact golden model of rtl/dsp/spike_dsp.sv (+ packet framing in packets.py).

Every operation here is integer arithmetic with the same widths, shifts
(Python >> on ints == Verilog >>> on signed), saturation and ordering as
the RTL. tb/tb_core.sv output must match this model byte-for-byte after
packet parsing (see check_rtl.py).

Per channel, per sample x (int16):
    y1  = y1 - (y1 >> K_HP) + x  - x1p          # 1st-order high-pass
    h1  = sat16(y1)
    y2  = y2 - (y2 >> K_HP) + h1 - h1p          # 2nd stage -> 2nd-order HP
    hp  = sat16(y2)                              # spike band
    lp  = lp + x - (lp >> K_LP); lfp = sat16(lp >> K_LP)   # LFP band
    thr = ((na >> K_N) * THR_MULT) >> 4          # uses noise state *before* update
    na  = na + |hp| - (na >> K_N)                # running mean of |hp| (x 2^K_N)
    detect: negative crossing hp < -thr, then track the minimum for WIN
            samples and emit (timestamp_of_crossing, ch, peak).
"""
import numpy as np


def sat16(v):
    return np.clip(v, -32768, 32767)


def run(codes, chip):
    """codes: (n_ch, n_frames) int16. Returns (events, lfp_frames, debug)
    events: int64 array (n_ev, 3) of [ts, ch, peak], sorted by (ts, ch)
    lfp_frames: dict seq -> int16 array (n_ch,)"""
    n_ch, n_frames = codes.shape
    X = codes.astype(np.int64)
    z = lambda: np.zeros(n_ch, np.int64)
    x1p, y1, h1p, y2, lp, na, cnt, pk = z(), z(), z(), z(), z(), z(), z(), z()
    K_HP, K_LP, K_N = chip.k_hp, chip.k_lp, chip.k_noise
    ev = []
    lfp_frames = {}
    hp_out = np.zeros((n_ch, n_frames), np.int16)
    thr_out = np.zeros((n_ch, n_frames), np.int32)
    dec = 0
    seq = 0
    for f in range(n_frames):
        x = X[:, f]
        y1n = y1 - (y1 >> K_HP) + x - x1p
        h1 = sat16(y1n)
        y2n = y2 - (y2 >> K_HP) + h1 - h1p
        hp = sat16(y2n)
        lpn = lp + x - (lp >> K_LP)
        lfp = sat16(lpn >> K_LP)
        thr = ((na >> K_N) * chip.thr_mult) >> 4
        nan = na + np.abs(hp) - (na >> K_N)

        armed = f >= chip.warmup
        idle = cnt == 0
        trig = idle & armed & (hp < -thr)
        pk_n = np.where(~idle, np.minimum(pk, hp), np.where(trig, hp, pk))
        cnt_n = np.where(~idle, cnt - 1, np.where(trig, chip.win, 0))
        emit = (~idle) & (cnt_n == 0)
        if emit.any():
            for ch in np.nonzero(emit)[0]:
                ev.append(((f - chip.win) & 0xFFFFFFFF, ch, int(pk_n[ch])))
        if dec == chip.lfp_dec - 1:
            lfp_frames[seq & 0xFFFF] = lfp.astype(np.int16)
            seq += 1
            dec = 0
        else:
            dec += 1

        x1p, y1, h1p, y2, lp, na, cnt, pk = x, y1n, h1, y2n, lpn, nan, cnt_n, pk_n
        hp_out[:, f] = hp
        thr_out[:, f] = thr

    # register-width sanity (RTL uses 24-bit y1/y2/lp, 27-bit na)
    for name, v, w in (("y1", y1, 24), ("y2", y2, 24), ("lp", lp, 24)):
        assert np.all(np.abs(v) < (1 << (w - 1))), f"{name} overflow vs RTL width"
    events = np.array(ev, np.int64).reshape(-1, 3)
    if len(events):
        events = events[np.lexsort((events[:, 1], events[:, 0]))]
    return events, lfp_frames, dict(hp=hp_out, thr=thr_out)
