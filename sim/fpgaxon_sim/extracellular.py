"""What each electrode tip "hears".

  * spikes of the simulated nearby cells, with
      - amplitude falling off with distance,
      - waveforms that widen with distance (the extracellular medium and the
        cell's own geometry low-pass the signal far from the soma),
      - polarity that depends on where the tip sits relative to a pyramidal
        cell: near the soma the trough dominates, along the apical dendrite
        the return current adds a positive phase and shrinks the trough,
      - amplitude that drops within a burst (Na channel inactivation),
      - micromotion: the array moves relative to tissue with respiration,
        heartbeat and slow drift, so every unit's amplitude wobbles;
  * "hash": the shot noise of the thousands of distant cells (beyond the
    simulated neighbourhood). Their rates follow the same task, so the
    background itself carries movement information, which is what makes
    spike-band power (SBP) a useful decoding feature;
  * local field potential (beta, movement-related potential, 1/f, gamma),
    mains pickup, electrode thermal noise from its impedance, a DC offset,
    and occasional common-mode motion artifacts.

All voltages are in microvolts, input referred (before the AFE gain).
"""
import numpy as np
from scipy import signal

TEMPLATE_MS = 2.5
TROUGH_MS = 0.6      # trough position inside the template window
K_B = 1.380649e-23


def spike_template(fs, fast, rng, width=1.0, dend=0.0):
    """Extracellular waveform, soma trough normalised to -1 before the dendritic
    component is added. width >= 1 stretches it in time (distance), dend in
    [0, 1] adds the positive return-current phase seen along the apical dendrite."""
    n = int(TEMPLATE_MS * 1e-3 * fs)
    t = np.arange(n) / fs * 1e3 - TROUGH_MS  # ms, trough at 0
    j = rng.uniform(0.85, 1.15) if rng is not None else 1.0
    if fast:
        s1, tp, s2, beta = 0.07 * j, 0.25 * j, 0.12 * j, 0.45
    else:
        s1, tp, s2, beta = 0.12 * j, 0.45 * j, 0.25 * j, 0.35
    s1, tp, s2 = s1 * width, tp * width, s2 * width
    w = -np.exp(-0.5 * (t / s1) ** 2) + beta * np.exp(-0.5 * ((t - tp) / s2) ** 2)
    w = w / -w.min()
    if dend > 0:
        w = w + dend * 1.1 * np.exp(-0.5 * ((t + 0.05) / (1.8 * s1)) ** 2)
    return w


def amp_of_r(r, cfg, a0=None):
    r = np.maximum(r, cfg.min_dist_um)
    return (cfg.amp0_uv if a0 is None else a0) / (1.0 + (r / cfg.r0_um) ** 2) ** (cfg.falloff / 2.0)


def width_of_r(r, cfg):
    return 1.0 + cfg.widen * np.clip(r / cfg.widen_um, 0.0, 1.0)


def amplitude_matrix(pos, sites, cfg, a0=None):
    """amp[ch, neuron] in uV, nominal trough amplitude seen on each channel."""
    r = np.linalg.norm(pos[None, :, :] - sites[:, None, :], axis=2)
    return amp_of_r(r, cfg, None if a0 is None else a0[None, :])


def micromotion(t, cfg, rng):
    """Array displacement relative to tissue [um], (len(t), 3); z is the insertion axis.
    Respiration and heartbeat pulsations plus a slow random-walk drift."""
    ph = rng.uniform(0, 2 * np.pi, 2)
    z = (cfg.resp_um * np.sin(2 * np.pi * cfg.resp_hz * t + ph[0])
         + cfg.heart_um * np.sin(2 * np.pi * cfg.heart_hz * t + ph[1]))
    dt = t[1] - t[0]
    sd = cfg.drift_um_per_min / np.sqrt(60.0 / dt)       # random walk: drift_um after one minute (rms)
    drift = np.cumsum(rng.standard_normal((len(t), 3)) * sd, axis=0)
    d = drift
    d[:, 2] += z
    d[:, :2] += 0.3 * z[:, None] * np.array([0.6, 0.8])  # some lateral component
    return d


def burst_gain(spk_t, spk_n, cfg):
    """Per-spike amplitude factor from within-burst attenuation: each spike
    depletes the amplitude by `burst_depl`, recovering with `burst_tau_ms`."""
    g = np.ones(len(spk_t))
    order = np.lexsort((spk_t, spk_n))
    tau = cfg.burst_tau_ms * 1e-3
    prev_n, prev_t, dep = -1, 0.0, 0.0
    for k in order:
        n, t = spk_n[k], spk_t[k]
        if n != prev_n:
            dep = 0.0
        else:
            dep = dep * np.exp(-(t - prev_t) / tau)
        g[k] = 1.0 - dep
        dep = dep + cfg.burst_depl * (1.0 - dep)
        prev_n, prev_t = n, t
    return g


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


def far_population(pop, task, beta_hi, cfg, fs, n, rng):
    """Shot noise of distant cells, per channel, in spherical shells from the edge of
    the simulated neighbourhood out to far_r_max_um. Rates follow the task (speed,
    direction near the site's preferred direction, beta), with a lead like the
    simulated cells."""
    n_ch = len(pop["sites"])
    t_task = task["t"]
    vel = task["vel"]
    vmax = np.max(np.linalg.norm(vel, axis=1)) + 1e-9
    lead = int(round(0.1 / (t_task[1] - t_task[0])))
    vlead = np.concatenate([vel[lead:], np.repeat(vel[-1:], lead, 0)])
    speed = _resample_to(np.linalg.norm(vlead, axis=1) / vmax, t_task, n, fs)
    vx = _resample_to(vlead[:, 0] / vmax, t_task, n, fs)
    vy = _resample_to(vlead[:, 1] / vmax, t_task, n, fs)
    b = beta_hi / (np.abs(beta_hi).max() + 1e-12)

    edges = np.linspace(cfg.neighborhood_um, cfg.far_r_max_um, cfg.far_shells + 1)
    rmid = 0.5 * (edges[1:] + edges[:-1])
    n_cells = cfg.far_density_mm3 * 4 / 3 * np.pi * (edges[1:] ** 3 - edges[:-1] ** 3) * 1e-9
    a_s = amp_of_r(rmid, cfg)
    out = np.zeros((n_ch, n))
    for s in range(cfg.far_shells):
        tmpl = (0.8 * spike_template(fs, False, None, width_of_r(rmid[s], cfg), dend=0.15)
                + 0.2 * spike_template(fs, True, None, width_of_r(rmid[s], cfg)))
        clus = np.exp(-rmid[s] / cfg.far_pd_clust_um)        # PD clustering fades with distance
        for ch in range(n_ch):
            u = pop["site_pd"][ch]
            mod = (1.0 + cfg.far_speed_mod * speed
                   + cfg.far_dir_mod * clus * (vx * np.cos(u) + vy * np.sin(u))
                   + cfg.far_beta_mod * b)
            lam = n_cells[s] * cfg.far_rate_hz / fs * np.maximum(mod, 0.0)
            c = rng.poisson(lam).astype(float)
            # summed amplitude of c spikes, each with lognormal cell-to-cell spread
            imp = a_s[s] * (c + np.sqrt(c) * 0.35 * rng.standard_normal(n))
            out[ch] += signal.oaconvolve(imp, tmpl)[:n]
    return out


def synthesize(pop, spikes_t, spikes_n, beta, task, cfg, fs, rng):
    n_ch = len(pop["sites"])
    n = int(round(cfg.duration_s * fs))
    sites = pop["sites"]
    if "a0" in pop:                    # per-cell amplitude is a property of the cell (cross-day runs)
        a0 = pop["a0"].copy()
    else:
        a0 = cfg.amp0_uv * np.exp(cfg.amp0_sigma * rng.standard_normal(len(pop["pos"])))
    a0 *= (1.0 - cfg.amp_decline_per_month) ** cfg.implant_months
    amp = amplitude_matrix(pop["pos"], sites, cfg, a0)
    n_neur = len(pop["pos"])
    tlen = int(TEMPLATE_MS * 1e-3 * fs)
    trough = int(TROUGH_MS * 1e-3 * fs)

    spk_samp = np.round(spikes_t * fs).astype(int) - trough
    keep = (spk_samp >= 0) & (spk_samp + tlen < n)
    spk_samp, spk_nid, spk_t = spk_samp[keep], spikes_n[keep], spikes_t[keep]
    spk_gain = rng.uniform(0.95, 1.05, len(spk_samp)) * burst_gain(spk_t, spk_nid, cfg)

    # micromotion on a 1 kHz grid, looked up at each spike
    t_mm = np.arange(0, cfg.duration_s + 1e-3, 1e-3)
    disp = micromotion(t_mm, cfg, rng)
    d_spk = disp[np.minimum((spk_t * 1e3).astype(int), len(t_mm) - 1)]

    base_j = pop["wave_j"] if "wave_j" in pop else rng.uniform(0.85, 1.15, n_neur)   # per-cell waveform scale
    fast = ~pop["exc"]
    spikes_uv = np.zeros((n_ch, n))
    offs = np.arange(tlen)
    for ch in range(n_ch):
        rel = np.nonzero(amp[ch] > cfg.min_amp_uv)[0]
        if len(rel) == 0:
            continue
        T = np.zeros((n_neur, tlen))
        for i in rel:
            dv = pop["pos"][i] - sites[ch]
            r = np.linalg.norm(dv)
            # tip above the soma (smaller depth) of a pyramidal cell = along its apical dendrite
            dend = np.clip((dv[2] - 20.0) / 200.0, 0.0, 0.8) if pop["exc"][i] else 0.0
            T[i] = spike_template(fs, fast[i], None, width_of_r(r, cfg) * base_j[i], dend)
        m = np.isin(spk_nid, rel)
        sn = spk_nid[m]
        r_t = np.linalg.norm(pop["pos"][sn] - (sites[ch][None, :] + d_spk[m]), axis=1)
        a_t = amp_of_r(r_t, cfg, a0[sn]) * spk_gain[m]
        idx = (spk_samp[m][:, None] + offs[None, :]).ravel()
        vals = (a_t[:, None] * T[sn]).ravel()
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

    hash_ = far_population(pop, task, beta_hi, cfg, fs, n, rng)

    # electrode thermal noise from the real part of its impedance + amplifier noise
    z_kohm = rng.uniform(*cfg.electrode_kohm, n_ch)
    bw = cfg.afe_fh_hz
    e_th = np.sqrt(4 * K_B * 310.0 * cfg.re_frac * z_kohm * 1e3 * bw) * 1e6
    th_uv = np.sqrt(e_th ** 2 + cfg.amp_noise_uv ** 2)
    thermal = rng.standard_normal((n_ch, n)) * th_uv[:, None]

    offset = rng.uniform(-cfg.offset_uv, cfg.offset_uv, n_ch)[:, None]

    # common-mode motion artifacts (cable/head movement): fast edge, slow decay
    art = np.zeros(n)
    t_art = np.nonzero(rng.random(n) < cfg.artifact_rate_hz / fs)[0]
    tt = np.arange(int(0.2 * fs)) / fs
    for t0 in t_art:
        A = cfg.artifact_uv * rng.uniform(0.5, 1.5) * rng.choice([-1, 1])
        tau = rng.uniform(0.01, 0.05)
        w = A * (np.exp(-tt / tau) - np.exp(-tt / 2e-4))
        L = min(len(w), n - t0)
        art[t0:t0 + L] += w[:L]
    art_gain = rng.uniform(1 - cfg.artifact_mismatch, 1 + cfg.artifact_mismatch, n_ch)[:, None]

    common = _bandnoise(n, fs, 10.0, 7000.0, cfg.common_uv, rng)   # reference / EMG, same on all channels
    for ch in cfg.dead_channels:       # broken site: only the amplifier's own noise and pickup remain
        spikes_uv[ch] = 0.0
        lfp[ch] = 0.0
        hash_[ch] = 0.0

    total = (spikes_uv + lfp + hash_ + thermal + cfg.mains_uv * mains[None, :] + offset
             + art_gain * (art + common)[None, :])
    hp_band = signal.butter(2, 300.0, "highpass", fs=fs, output="sos")
    hash_rms = float(np.mean(signal.sosfilt(hp_band, hash_, axis=1).std(1)))
    return dict(total_uv=total, spikes_uv=spikes_uv, lfp_uv=lfp, noise_uv=hash_ + thermal,
                amp=amp, spk_samp=spk_samp + trough, spk_nid=spk_nid,
                artifact_samp=t_art, z_kohm=z_kohm, thermal_uv=th_uv, hash_rms_uv=hash_rms,
                disp_um=disp)
