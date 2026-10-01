"""What each electrode tip "hears": spikes of nearby cells, distant-cell hash,
local field potential, thermal noise, mains pickup, and DC offset.

All voltages are in microvolts, input referred (before the AFE gain).
"""
import numpy as np
from scipy import signal

TEMPLATE_MS = 2.0
TROUGH_MS = 0.5  # trough position inside the template window


def spike_template(fs, fast, rng):
    """Biphasic extracellular waveform, trough normalised to -1.
    Fast-spiking interneurons have narrower spikes than pyramidal cells."""
    n = int(TEMPLATE_MS * 1e-3 * fs)
    t = np.arange(n) / fs * 1e3 - TROUGH_MS  # ms, trough at 0
    j = rng.uniform(0.85, 1.15)
    if fast:
        s1, tp, s2, beta = 0.07 * j, 0.25 * j, 0.12 * j, 0.45
    else:
        s1, tp, s2, beta = 0.12 * j, 0.45 * j, 0.25 * j, 0.35
    w = -np.exp(-0.5 * (t / s1) ** 2) + beta * np.exp(-0.5 * ((t - tp) / s2) ** 2)
    return w / -w.min()


def amplitude_matrix(pos, sites, cfg):
    """amp[ch, neuron] in uV, trough amplitude seen on each channel."""
    r = np.linalg.norm(pos[None, :, :] - sites[:, None, :], axis=2)
    r = np.maximum(r, cfg.min_dist_um)
    return cfg.amp0_uv / (1.0 + (r / cfg.r0_um) ** 2)


def _bandnoise(n, fs, lo, hi, rms, rng, order=3):
    x = rng.standard_normal(n)
    if lo is None:
        sos = signal.butter(order, hi, "lowpass", fs=fs, output="sos")
    elif hi is None:
        sos = signal.butter(order, lo, "highpass", fs=fs, output="sos")
    else:
        sos = signal.butter(order, [lo, hi], "bandpass", fs=fs, output="sos")
    y = signal.sosfilt(sos, x)
    return y * (rms / (y.std() + 1e-12))


def _pink(n, rms, rng, alpha=2.0, f_knee_bins=20.0):
    """1/f^alpha power spectrum (cortical LFP is close to alpha=2 above a few Hz)."""
    X = np.fft.rfft(rng.standard_normal(n))
    f = np.arange(len(X), dtype=float)
    y = np.fft.irfft(X / (f_knee_bins**2 + f**2) ** (alpha / 4), n)
    return y * (rms / y.std())


def _resample_to(x_src, t_src, n, fs):
    t = np.arange(n) / fs
    return np.interp(t, t_src, x_src)


def synthesize(pop, spikes_t, spikes_n, beta, task, cfg, fs, rng):
    n_ch = len(pop["sites"])
    n = int(round(cfg.duration_s * fs))
    amp = amplitude_matrix(pop["pos"], pop["sites"], cfg)
    n_neur = len(pop["pos"])
    templates = np.stack([spike_template(fs, not pop["exc"][i], rng) for i in range(n_neur)])
    tlen = templates.shape[1]
    trough = int(TROUGH_MS * 1e-3 * fs)

    spk_samp = np.round(spikes_t * fs).astype(int) - trough
    keep = (spk_samp >= 0) & (spk_samp + tlen < n)
    spk_samp, spk_nid = spk_samp[keep], spikes_n[keep]
    spk_gain = rng.uniform(0.92, 1.08, len(spk_samp))  # spike-to-spike variability

    spikes_uv = np.zeros((n_ch, n))
    offs = np.arange(tlen)
    for ch in range(n_ch):
        rel = amp[ch, spk_nid] > 0.5
        if not rel.any():
            continue
        sn = spk_nid[rel]
        idx = (spk_samp[rel][:, None] + offs[None, :]).ravel()
        vals = ((amp[ch, sn] * spk_gain[rel])[:, None] * templates[sn]).ravel()
        spikes_uv[ch] = np.bincount(idx, weights=vals, minlength=n)

    # --- LFP ---
    t_task = task["t"]
    beta_hi = _resample_to(beta, t_task, n, fs)
    speed = np.linalg.norm(task["vel"], axis=1)
    speed = _resample_to(speed / (speed.max() + 1e-9), t_task, n, fs)
    sos = signal.butter(2, 3.0, "lowpass", fs=fs, output="sos")
    mrp = -signal.sosfilt(sos, speed)  # slow negative deflection during reaching
    mrp /= np.abs(mrp).max() + 1e-12

    pink_common = _pink(n, 1.0, rng)
    mains = np.sin(2 * np.pi * cfg.mains_hz * np.arange(n) / fs)

    # local firing-rate envelope -> high-gamma power
    rate_env = np.zeros((n_ch, n))
    k = int(0.05 * fs)
    for ch in range(n_ch):
        s = spk_samp[pop["home"][spk_nid] == ch]
        r = np.bincount(s, minlength=n).astype(float)
        rate_env[ch] = np.convolve(r, np.ones(k) / k, "same")
        rate_env[ch] /= rate_env[ch].mean() + 1e-12

    lfp = np.zeros((n_ch, n))
    for ch in range(n_ch):
        g = rng.uniform(0.8, 1.2)
        lfp[ch] = (cfg.beta_uv * g * beta_hi / (beta_hi.std() + 1e-12)
                   + cfg.mrp_uv * g * mrp
                   + cfg.pink_uv * (0.7 * pink_common + 0.3 * _pink(n, 1.0, rng))
                   + cfg.gamma_uv * rate_env[ch] * _bandnoise(n, fs, 70, 150, 1.0, rng))

    hash_ = np.stack([_bandnoise(n, fs, 300, 5000, cfg.hash_uv, rng) for _ in range(n_ch)])
    thermal = rng.standard_normal((n_ch, n)) * cfg.thermal_uv
    offset = rng.uniform(-cfg.offset_uv, cfg.offset_uv, n_ch)[:, None]

    total = spikes_uv + lfp + hash_ + thermal + cfg.mains_uv * mains[None, :] + offset
    return dict(total_uv=total, spikes_uv=spikes_uv, lfp_uv=lfp, noise_uv=hash_ + thermal,
                amp=amp, spk_samp=spk_samp + trough, spk_nid=spk_nid, templates=templates)
