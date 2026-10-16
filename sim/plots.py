"""Diagnostic figures for run_sim.py."""
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402


def make_all(out, codes, dbg, events, ext, tk, dec, chip, sim):
    d = os.path.join(out, "plots")
    os.makedirs(d, exist_ok=True)
    fs = chip.fs
    lsb = sim.lsb_uv

    # 1) one channel: raw, spike band, threshold, detections, ground truth
    ch = int(np.argmax(ext["amp"].max(1)))
    t0 = int(1.0 * fs)
    n = int(0.25 * fs)
    sl = slice(t0, t0 + n)
    t = np.arange(t0, t0 + n) / fs * 1e3
    fig, ax = plt.subplots(3, 1, figsize=(11, 7), sharex=True)
    ax[0].plot(t, codes[ch, sl] * lsb, lw=0.6, color="#555")
    ax[0].set_ylabel("raw [uV]")
    ax[0].set_title(f"Channel {ch}: what the electrode sees and what the chip extracts")
    ax[1].plot(t, dbg["hp"][ch, sl] * lsb, lw=0.6, color="#1f5fa8")
    ax[1].plot(t, -dbg["thr"][ch, sl] * lsb, color="#c0392b", lw=1, label="adaptive threshold")
    e = events[(events[:, 1] == ch) & (events[:, 0] >= t0) & (events[:, 0] < t0 + n)]
    ax[1].plot(e[:, 0] / fs * 1e3, e[:, 2] * lsb, "v", color="#c0392b", ms=6, label="chip events")
    ax[1].set_ylabel("spike band [uV]")
    ax[1].legend(loc="lower right", fontsize=8)
    near = np.nonzero(ext["amp"][ch] > 15)[0]
    for k, nid in enumerate(near[np.argsort(-ext["amp"][ch, near])][:12]):
        s = ext["spk_samp"][(ext["spk_nid"] == nid)]
        s = s[(s >= t0) & (s < t0 + n)]
        ax[2].plot(s / fs * 1e3, np.full(len(s), k), "|", ms=8, color="k")
    ax[2].set_ylabel("ground-truth units\n(by amplitude)")
    ax[2].set_xlabel("time [ms]")
    fig.tight_layout()
    fig.savefig(os.path.join(d, "channel_trace.png"), dpi=120)
    plt.close(fig)

    # 2) raster of chip events with hand speed
    fig, ax = plt.subplots(2, 1, figsize=(11, 6), sharex=True, gridspec_kw=dict(height_ratios=[3, 1]))
    ax[0].plot(events[:, 0] / fs, events[:, 1], "|", ms=4, color="k")
    ax[0].set_ylabel("channel")
    ax[0].set_title("Chip spike events (multi-unit threshold crossings)")
    sp = np.linalg.norm(tk["vel"], axis=1)
    ax[1].plot(tk["t"], sp, color="#16a085")
    ax[1].set_ylabel("hand speed [m/s]")
    ax[1].set_xlabel("time [s]")
    ax[1].set_xlim(0, min(10, tk["t"][-1]))
    fig.tight_layout()
    fig.savefig(os.path.join(d, "raster.png"), dpi=120)
    plt.close(fig)

    # 3) decoding
    fig, ax = plt.subplots(2, 1, figsize=(11, 5), sharex=True)
    ts = dec["t"]
    m = ts >= dec["test_start_s"]
    best = "kalman:spikes+sbp+lfp" if "kalman:spikes+sbp+lfp" in dec else "spikes+lfp"
    for i, lab in enumerate(("vx", "vy")):
        ax[i].plot(ts[m], dec["Y"][m, i], color="k", lw=1.2, label="true")
        ax[i].plot(ts[m], dec[best]["pred"][m, i], color="#c0392b", lw=1,
                   label=f"Kalman, spikes + SBP + LFP (R2={dec[best]['r2_' + lab]:.2f})")
        ax[i].set_ylabel(f"{lab} [m/s]")
        ax[i].legend(loc="upper right", fontsize=8)
    ax[0].set_title("Held-out decoding of hand velocity from the chip's uplink")
    ax[1].set_xlim(ts[m][0], ts[m][0] + 15)
    ax[1].set_xlabel("time [s]")
    fig.tight_layout()
    fig.savefig(os.path.join(d, "decoding.png"), dpi=120)
    plt.close(fig)
