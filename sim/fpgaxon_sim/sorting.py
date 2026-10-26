"""On-chip spike sorting: nearest-centroid assignment (rtl/dsp/sorter.sv), and the
host side that learns the centroids.

Chip rule (bit-exact): each channel has up to K = 4 centroid slots
(peak, pos, width, valid). A spike with features (pk, pos, w) gets the unit
    argmin_k  |pk - c.pk| + |pos - c.pos| + W_SCALE * |w - c.w|     over valid slots
(lowest index on ties), or UNSORTED if the channel has no valid slot. The L1
metric needs no multiplier; W_SCALE = 16 puts one sample of width on the scale
of the amplitude features (ADC codes).
"""
import numpy as np

K_SLOTS = 4
W_SCALE = 16
UNSORTED = 0xFF


def assign(events, centroids):
    """events (n, 5) [ts, ch, pk, pos, w]; centroids: dict ch -> list of (pk, pos, w).
    Returns unit ids (n,) int64."""
    unit = np.full(len(events), UNSORTED, np.int64)
    for i, (_, ch, pk, pos, w) in enumerate(events):
        cs = centroids.get(int(ch), [])
        best, bd = UNSORTED, None
        for k, (cpk, cpos, cw) in enumerate(cs[:K_SLOTS]):
            d = abs(pk - cpk) + abs(pos - cpos) + W_SCALE * abs(w - cw)
            if bd is None or d < bd:
                best, bd = k, d
        unit[i] = best
    return unit


def learn(events, n_ch, k=3, min_events=30, seed=0):
    """Per-channel k-means in the chip's feature space (pk, pos, W_SCALE*w).
    Returns dict ch -> list of integer centroids (pk, pos, w)."""
    from scipy.cluster.vq import kmeans2
    rng = np.random.default_rng(seed)
    out = {}
    for ch in range(n_ch):
        e = events[events[:, 1] == ch]
        if len(e) < min_events:
            continue
        F = np.stack([e[:, 2], e[:, 3], W_SCALE * e[:, 4]], 1).astype(float)
        kk = min(k, K_SLOTS)
        C, lab = kmeans2(F, kk, minit="++", seed=int(rng.integers(1 << 31)))
        cs = [(int(round(c[0])), int(round(c[1])), int(round(c[2] / W_SCALE)))
              for j, c in enumerate(C) if (lab == j).any()]
        out[ch] = cs
    return out


def commands(centroids):
    """Downlink frames that load the centroids (packets.centroid_command)."""
    from . import packets
    fr = []
    for ch, cs in sorted(centroids.items()):
        for slot in range(K_SLOTS):
            if slot < len(cs):
                fr.append(packets.centroid_command(ch, slot, *cs[slot], valid=True))
            else:
                fr.append(packets.centroid_command(ch, slot, 0, 0, 0, valid=False))
    return fr


def purity(chans, units, labels):
    """Sorting purity: for each (channel, unit), the share of its events that come from
    its most common ground-truth neuron, pooled. Events without a label are ignored."""
    ok = (labels >= 0) & (units != UNSORTED)
    num, den = 0, 0
    for ch, u in set(zip(chans[ok].tolist(), units[ok].tolist())):
        m = ok & (chans == ch) & (units == u)
        num += np.bincount(labels[m]).max()
        den += int(m.sum())
    return num / den if den else float("nan")
