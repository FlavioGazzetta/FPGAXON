"""Bit-exact golden model of rtl/dsp/spike_dsp.sv (+ packet framing in packets.py).

Every operation here is integer arithmetic with the same widths, shifts
(Python >> on ints == Verilog >>> on signed), saturation and ordering as
the RTL. tb/tb_core.sv output must match this model byte-for-byte after
packet parsing (see check_rtl.py).

Optional common-average reference first (chip.car, rtl/dsp/car.sv):
    x = sat16(x - (sum_ch x >> log2(N_CH)))

Per channel, per sample x (int16):
    y1  = y1 - (y1 >> K_HP) + x  - x1p          # 1st-order high-pass
    h1  = sat16(y1)
    y2  = y2 - (y2 >> K_HP) + h1 - h1p          # 2nd stage -> 2nd-order HP
    hp  = sat16(y2)                              # spike band
    lp  = lp + x - (lp >> K_LP); lfp = sat16(lp >> K_LP)   # LFP band

  Noise: median of |hp| tracked with sign steps (Quiroga 2004: sigma =
  median|x| / 0.6745, robust to the spikes themselves). nm is Q4 fixed point:
    step = max(1, nm >> K_N)
    nm  += step if 16*|hp| > nm else -min(step, nm)
    thr  = (nm * THR_MULT) >> 8                  # THR_MULT Q4: 107 -> 6.69 x median = 4.5 sigma
  (thr uses nm *before* this sample's update)

  Detect: negative crossing hp < -thr, then track the minimum for WIN
          samples and emit (timestamp_of_crossing, ch, peak, pos_peak, width).
          Waveform features: k = sample index in the window (0 at the crossing);
          a new minimum restarts the search for the positive peak after it, so
          pos_peak = max of hp after the trough, width = its index - trough index
          (trough-to-peak width in samples: wide for pyramidal cells, narrow for
          fast-spiking interneurons).

  Spike-band power (Nason et al. 2020): sum |hp| over SBP_DEC frames, report
          min(sum >> SBP_SH, 65535) per channel once per bin.
"""
import numpy as np

NM_W = 22      # median tracker register width (Q4)
SBP_W = 24     # spike-band power accumulator width


def sat16(v):
    return np.clip(v, -32768, 32767)


def car(codes):
    """rtl/dsp/car.sv: x - (sum over channels >> log2(N)), saturated. N must be a power of 2."""
    n_ch = codes.shape[0]
    L = n_ch.bit_length() - 1
    assert 1 << L == n_ch, "CAR needs a power-of-two channel count"
    X = codes.astype(np.int64)
    mean = X.sum(0) >> L
    return sat16(X - mean[None, :]).astype(np.int16)


def run(codes, chip):
    """codes: (n_ch, n_frames) int16. Returns (events, lfp_frames, debug)
    events: int64 array (n_ev, 5) of [ts, ch, peak, pos_peak, width], sorted by (ts, ch)
    lfp_frames: dict seq -> int16 array (n_ch,)
    debug: hp, thr per sample and sbp: dict seq -> uint16 array (n_ch,)"""
    n_ch, n_frames = codes.shape
    X = (car(codes) if chip.car else codes).astype(np.int64)
    z = lambda: np.zeros(n_ch, np.int64)
    x1p, y1, h1p, y2, lp, nm, cnt, pk, sb = z(), z(), z(), z(), z(), z(), z(), z(), z()
    tp, mx, mp = z(), z(), z()
    K_HP, K_LP, K_N = chip.k_hp, chip.k_lp, chip.k_noise
    ev = []
    lfp_frames = {}
    sbp_frames = {}
    hp_out = np.zeros((n_ch, n_frames), np.int16)
    thr_out = np.zeros((n_ch, n_frames), np.int32)
    dec = 0
    seq = 0
    sdec = 0
    sseq = 0
    for f in range(n_frames):
        x = X[:, f]
        y1n = y1 - (y1 >> K_HP) + x - x1p
        h1 = sat16(y1n)
        y2n = y2 - (y2 >> K_HP) + h1 - h1p
        hp = sat16(y2n)
        lpn = lp + x - (lp >> K_LP)
        lfp = sat16(lpn >> K_LP)
        thr = (nm * chip.thr_mult) >> 8
        ahp = np.abs(hp)
        step = np.maximum(nm >> K_N, 1)
        nmn = np.where(ahp * 16 > nm, nm + step, nm - np.minimum(step, nm))

        armed = f >= chip.warmup
        idle = cnt == 0
        trig = idle & armed & (hp < -thr)
        k = chip.win + 1 - cnt                       # sample index in the window when not idle
        newmin = (~idle) & (hp < pk)
        newmax = (~idle) & ~newmin & (hp > mx)
        pk_n = np.where(~idle, np.minimum(pk, hp), np.where(trig, hp, pk))
        tp_n = np.where(newmin, k, np.where(trig, 0, tp))
        mx_n = np.where(newmin | newmax | trig, hp, mx)
        mp_n = np.where(newmin | newmax, k, np.where(trig, 0, mp))
        cnt_n = np.where(~idle, cnt - 1, np.where(trig, chip.win, 0))
        emit = (~idle) & (cnt_n == 0)
        if emit.any():
            for ch in np.nonzero(emit)[0]:
                ev.append(((f - chip.win) & 0xFFFFFFFF, ch, int(pk_n[ch]), int(mx_n[ch]),
                           int(mp_n[ch] - tp_n[ch])))

        sbn = sb + ahp
        if sdec == chip.sbp_dec - 1:
            sbp_frames[sseq & 0xFFFF] = np.minimum(sbn >> chip.sbp_sh, 0xFFFF).astype(np.uint16)
            sseq += 1
            sdec = 0
            sbn = np.zeros(n_ch, np.int64)
        else:
            sdec += 1

        if dec == chip.lfp_dec - 1:
            lfp_frames[seq & 0xFFFF] = lfp.astype(np.int16)
            seq += 1
            dec = 0
        else:
            dec += 1

        x1p, y1, h1p, y2, lp, nm, cnt, pk, sb = x, y1n, h1, y2n, lpn, nmn, cnt_n, pk_n, sbn
        tp, mx, mp = tp_n, mx_n, mp_n
        hp_out[:, f] = hp
        thr_out[:, f] = thr

    # register-width sanity (RTL widths)
    for name, v, w in (("y1", y1, 24), ("y2", y2, 24), ("lp", lp, 24)):
        assert np.all(np.abs(v) < (1 << (w - 1))), f"{name} overflow vs RTL width"
    assert np.all(nm < (1 << NM_W)), "nm overflow vs RTL width"
    assert chip.sbp_dec * 32768 < (1 << SBP_W), "SBP accumulator too narrow"
    events = np.array(ev, np.int64).reshape(-1, 5)
    if len(events):
        events = events[np.lexsort((events[:, 1], events[:, 0]))]
    return events, lfp_frames, dict(hp=hp_out, thr=thr_out, sbp=sbp_frames)
