"""Scoring what the chip picked up against the simulated ground truth."""
import numpy as np
from scipy import signal


def detection_stats(events, ext, thr_codes, chip, sim, n_frames):
    """Per-channel sensitivity for 'detectable' units and false-positive rate.

    A unit is detectable on a channel if its trough amplitude exceeds 1.2x
    that channel's operating threshold. A detection matches a spike when the
    trough lies within [-0.25 ms, +1 ms] of the reported crossing time."""
    n_ch = chip.n_ch
    amp = ext["amp"]
    s_t, s_n = ext["spk_samp"], ext["spk_nid"]
    inside = s_t < n_frames
    s_t, s_n = s_t[inside], s_n[inside]
    lo, hi = -int(0.25e-3 * chip.fs), int(1e-3 * chip.fs)
    rows = []
    armed = chip.warmup
    for ch in range(n_ch):
        thr_uv = float(np.median(thr_codes[ch, armed:n_frames])) * sim.lsb_uv
        e_ts = np.sort(events[events[:, 1] == ch, 0])
        det_units = np.nonzero(amp[ch] > 1.2 * thr_uv)[0]
        any_units = np.nonzero(amp[ch] > 0.5 * thr_uv)[0]

        def matched(spk_times):
            if len(e_ts) == 0 or len(spk_times) == 0:
                return np.zeros(len(spk_times), bool)
            j = np.searchsorted(e_ts, spk_times - hi)
            j = np.clip(j, 0, len(e_ts) - 1)
            d = spk_times - e_ts[j]
            return (d >= lo) & (d <= hi)

        gt = s_t[np.isin(s_n, det_units) & (s_t > armed)]
        sens = float(matched(gt).mean()) if len(gt) else np.nan
        # false positives: events with no spike of any nearby unit
        near = np.sort(s_t[np.isin(s_n, any_units)])
        if len(e_ts):
            j = np.clip(np.searchsorted(near, e_ts + lo), 0, max(len(near) - 1, 0))
            ok = np.zeros(len(e_ts), bool)
            if len(near):
                for jj in (j, np.clip(j + 1, 0, len(near) - 1)):
                    d = near[jj] - e_ts
                    ok |= (d >= lo) & (d <= hi)
            fp_rate = float((~ok).sum()) / ((n_frames - armed) / chip.fs)
        else:
            fp_rate = 0.0
        ev_rate = len(e_ts) / ((n_frames - armed) / chip.fs)
        # detector-independent view: sensitivity for units above fixed amplitudes
        by_amp = {}
        for a_uv in AMP_CLASSES_UV:
            u = np.nonzero(amp[ch] >= a_uv)[0]
            g = s_t[np.isin(s_n, u) & (s_t > armed)]
            by_amp[a_uv] = (int(matched(g).sum()), len(g))
        rows.append(dict(ch=ch, thr_uv=thr_uv, n_det_units=len(det_units),
                         sensitivity=sens, fp_hz=fp_rate, event_hz=ev_rate, by_amp=by_amp))
    return rows


AMP_CLASSES_UV = (50, 80, 120)


def sens_by_amplitude(rows):
    """Pooled over channels: fraction of spikes detected from units >= each amplitude."""
    out = {}
    for a in AMP_CLASSES_UV:
        hit = sum(r["by_amp"][a][0] for r in rows)
        tot = sum(r["by_amp"][a][1] for r in rows)
        out[a] = hit / tot if tot else float("nan")
    return out


def _bin_counts(events, n_ch, fs, bin_s, n_bins):
    B = np.zeros((n_bins, n_ch))
    if len(events):
        b = (events[:, 0] / fs / bin_s).astype(int)
        ok = b < n_bins
        np.add.at(B, (b[ok], events[ok, 1]), 1)
    return B


def _beta_power(lfp_frames, n_ch, lfp_fs, bin_s, n_bins):
    seqs = sorted(lfp_frames)
    L = np.stack([lfp_frames[s] for s in seqs], 1).astype(float)
    sos = signal.butter(3, [15, 25], "bandpass", fs=lfp_fs, output="sos")
    p = signal.sosfiltfilt(sos, L, axis=1) ** 2
    k = int(bin_s * lfp_fs)
    nb = min(n_bins, p.shape[1] // k)
    out = np.zeros((n_bins, n_ch))
    out[:nb] = p[:, : nb * k].reshape(n_ch, nb, k).mean(2).T
    return np.log(out + 1.0)


def _sbp_bins(sbp_frames, n_ch, sbp_fs, bin_s, n_bins):
    seqs = sorted(sbp_frames)
    S = np.stack([sbp_frames[s] for s in seqs], 0).astype(float)    # (n_sbp, n_ch)
    k = max(1, int(round(bin_s * sbp_fs)))
    nb = min(n_bins, S.shape[0] // k)
    out = np.zeros((n_bins, n_ch))
    out[:nb] = S[: nb * k].reshape(nb, k, n_ch).mean(1)
    return out


def kalman_fit(X, Y, lead):
    """Velocity Kalman filter (Wu et al. 2006). State x = [vx, vy, 1];
    observation z_t = H x_{t+lead} + q (activity leads movement), dynamics x_t = A x_{t-1} + w."""
    Xs = np.concatenate([Y, np.ones((len(Y), 1))], 1)
    Z = X[: len(X) - lead]
    S = Xs[lead:]
    H = np.linalg.lstsq(S, Z, rcond=None)[0].T
    Q = np.cov((Z - S @ H.T).T) + 1e-6 * np.eye(Z.shape[1])
    A = np.linalg.lstsq(Xs[:-1], Xs[1:], rcond=None)[0].T
    A[2] = [0, 0, 1]
    W = np.cov((Xs[1:] - Xs[:-1] @ A.T).T)
    W[2, :] = W[:, 2] = 0
    W[2, 2] = 1e-9
    return A, W, H, Q


def kalman_run(X, A, W, H, Q, lead, x0):
    """Filter: the estimate of x_t uses observations up to z_{t-lead}."""
    n = len(X)
    x = x0.copy()
    P = np.eye(3) * 1e-3
    out = np.zeros((n, 2))
    Qi = np.linalg.inv(Q)
    for t in range(n):
        x = A @ x
        P = A @ P @ A.T + W
        if t - lead >= 0:
            # information form keeps the 32-dim update cheap and stable
            Pi = np.linalg.inv(P) + H.T @ Qi @ H
            P = np.linalg.inv(Pi)
            x = x + P @ H.T @ Qi @ (X[t - lead] - H @ x)
        out[t] = x[:2]
    return out


def decode_velocity(events, lfp_frames, task, chip, bin_s=0.05, lags=3, train_frac=0.7, lam=100.0,
                    sbp_frames=None):
    dur = task["t"][-1]
    n_bins = int(dur / bin_s)
    dt = task["t"][1] - task["t"][0]
    idx = (np.arange(n_bins) * bin_s / dt + bin_s / dt / 2).astype(int)
    Y = task["vel"][idx]
    spikes = _bin_counts(events, chip.n_ch, chip.fs, bin_s, n_bins)
    beta = _beta_power(lfp_frames, chip.n_ch, chip.lfp_fs, bin_s, n_bins)

    def lagged(F):
        cols = [np.roll(F, l, 0) for l in range(lags)]
        X = np.concatenate(cols, 1)
        X[:lags] = 0
        return X

    results = {}
    start = int(chip.warmup / chip.fs / bin_s) + lags
    n_tr = start + int((n_bins - start) * train_frac)
    feats = [("spikes", spikes), ("spikes+lfp", np.concatenate([spikes, beta], 1))]
    if sbp_frames:
        sbp = _sbp_bins(sbp_frames, chip.n_ch, chip.fs / chip.sbp_dec, bin_s, n_bins)
        feats += [("sbp", sbp), ("spikes+sbp+lfp", np.concatenate([spikes, sbp, beta], 1))]
    for name, F in feats:
        X = lagged(F)
        mu, sd = X[start:n_tr].mean(0), X[start:n_tr].std(0) + 1e-9
        Xn = np.concatenate([(X - mu) / sd, np.ones((n_bins, 1))], 1)
        A = Xn[start:n_tr]
        Wt = np.linalg.solve(A.T @ A + lam * np.eye(A.shape[1]), A.T @ Y[start:n_tr])
        pred = Xn @ Wt
        te = slice(n_tr, n_bins)
        r2 = 1 - ((Y[te] - pred[te]) ** 2).sum(0) / ((Y[te] - Y[te].mean(0)) ** 2).sum(0)
        results[name] = dict(r2_vx=float(r2[0]), r2_vy=float(r2[1]), pred=pred)
    # Kalman filter on the best feature set (no history stacking: the filter carries it)
    lead = 2                                     # bins: 100 ms
    for name, F in feats:
        if name not in ("sbp", "spikes+sbp+lfp"):
            continue
        mu, sd = F[start:n_tr].mean(0), F[start:n_tr].std(0) + 1e-9
        Fn = (F - mu) / sd
        A, W, H, Q = kalman_fit(Fn[start:n_tr], Y[start:n_tr], lead)
        pred = kalman_run(Fn, A, W, H, Q, lead, np.array([0.0, 0.0, 1.0]))
        te = slice(n_tr, n_bins)
        r2 = 1 - ((Y[te] - pred[te]) ** 2).sum(0) / ((Y[te] - Y[te].mean(0)) ** 2).sum(0)
        results["kalman:" + name] = dict(r2_vx=float(r2[0]), r2_vy=float(r2[1]), pred=pred,
                                         model=dict(A=A, W=W, H=H, Q=Q, mu=mu, sd=sd, lead=lead,
                                                    bin_s=bin_s))
    results["Y"] = Y
    results["t"] = np.arange(n_bins) * bin_s
    results["test_start_s"] = n_tr * bin_s
    return results


def channel_curve(sbp_frames, task, chip, counts=(1, 2, 4, 8, 12, 16, 24, 32, 64), reps=6, bin_s=0.05,
                  train_frac=0.7, seed=0):
    """Held-out Kalman R^2 (mean of vx, vy) from SBP on random channel subsets."""
    rng = np.random.default_rng(seed)
    dur = task["t"][-1]
    n_bins = int(dur / bin_s)
    dt = task["t"][1] - task["t"][0]
    idx = (np.arange(n_bins) * bin_s / dt + bin_s / dt / 2).astype(int)
    Y = task["vel"][idx]
    F = _sbp_bins(sbp_frames, chip.n_ch, chip.fs / chip.sbp_dec, bin_s, n_bins)
    start = int(chip.warmup / chip.fs / bin_s) + 3
    n_tr = start + int((n_bins - start) * train_frac)
    out = {}
    for k in sorted({c for c in counts if c <= chip.n_ch} | {chip.n_ch}):
        r2s = []
        for _ in range(reps if k < chip.n_ch else 1):
            ch = rng.choice(chip.n_ch, k, replace=False)
            G = F[:, ch]
            mu, sd = G[start:n_tr].mean(0), G[start:n_tr].std(0) + 1e-9
            Gn = (G - mu) / sd
            A, W, H, Q = kalman_fit(Gn[start:n_tr], Y[start:n_tr], 2)
            pred = kalman_run(Gn, A, W, H, Q, 2, np.array([0.0, 0.0, 1.0]))
            te = slice(n_tr, n_bins)
            r2 = 1 - ((Y[te] - pred[te]) ** 2).sum(0) / ((Y[te] - Y[te].mean(0)) ** 2).sum(0)
            r2s.append(float(r2.mean()))
        out[int(k)] = (float(np.mean(r2s)), float(np.std(r2s)))
    return out


def feature_stats(events, ext, exc, chip, k_clusters=3, seed=0):
    """What the per-spike waveform features (trough, positive peak, width) are worth.
    Each event is labelled with the biggest ground-truth spike on its channel near the
    crossing. Returns cell-type separation by width and host-side sorting purity
    (k-means on the three features, per channel)."""
    from scipy.cluster.vq import kmeans2
    amp = ext["amp"]
    s_t, s_n = ext["spk_samp"], ext["spk_nid"]
    order = np.argsort(s_t)
    s_t, s_n = s_t[order], s_n[order]
    lo, hi = -int(0.25e-3 * chip.fs), int(1e-3 * chip.fs)
    lab = np.full(len(events), -1)
    for i, (ts, ch) in enumerate(events[:, :2]):
        a = np.searchsorted(s_t, ts + lo)
        b = np.searchsorted(s_t, ts + hi)
        if b > a:
            cand = s_n[a:b]
            j = cand[np.argmax(amp[ch, cand])]
            if amp[ch, j] > 40.0:
                lab[i] = j
    ok = lab >= 0
    width = events[ok, 4]
    is_exc = exc[lab[ok]]
    w_rs, w_fs = width[is_exc], width[~is_exc]
    best = 0.0
    for thr in range(1, 21):
        acc = 0.5 * ((w_rs >= thr).mean() if len(w_rs) else 0) + 0.5 * ((w_fs < thr).mean() if len(w_fs) else 0)
        best = max(best, acc)
    # sorting purity: per channel with enough labelled events
    pur_num, pur_den = 0, 0
    rng = np.random.default_rng(seed)
    for ch in range(chip.n_ch):
        m = ok & (events[:, 1] == ch)
        if m.sum() < 30:
            continue
        F = events[m][:, 2:5].astype(float)
        F = (F - F.mean(0)) / (F.std(0) + 1e-9)
        _, cl = kmeans2(F, k_clusters, minit="++", seed=int(rng.integers(1 << 31)))
        L = lab[m]
        for c in range(k_clusters):
            u = L[cl == c]
            if len(u):
                pur_num += np.bincount(u).max()
                pur_den += len(u)
    return dict(labelled=int(ok.sum()), n_events=int(len(events)),
                width_rs_median=float(np.median(w_rs)) if len(w_rs) else float("nan"),
                width_fs_median=float(np.median(w_fs)) if len(w_fs) else float("nan"),
                n_rs=int(len(w_rs)), n_fs=int(len(w_fs)),
                celltype_balanced_acc=float(best),
                sorting_purity=float(pur_num / pur_den) if pur_den else float("nan"))


def label_events(events, ext, chip, min_uv=40.0):
    """Ground-truth neuron for each event: the biggest simulated spike on its channel
    within [-0.25, +1] ms of the crossing (-1 if none above min_uv)."""
    amp = ext["amp"]
    order = np.argsort(ext["spk_samp"])
    s_t, s_n = ext["spk_samp"][order], ext["spk_nid"][order]
    lo, hi = -int(0.25e-3 * chip.fs), int(1e-3 * chip.fs)
    lab = np.full(len(events), -1)
    for i, (ts, ch) in enumerate(events[:, :2]):
        a = np.searchsorted(s_t, ts + lo)
        b = np.searchsorted(s_t, ts + hi)
        if b > a:
            cand = s_n[a:b]
            j = cand[np.argmax(amp[ch, cand])]
            if amp[ch, j] > min_uv:
                lab[i] = j
    return lab


def onchip_sorting(events, ext, chip):
    """Learn centroids on the first half of the recording (host), sort the second
    half with the chip's rule, and score purity against ground truth."""
    from . import sorting
    half = events[:, 0] < events[:, 0].max() / 2
    cents = sorting.learn(events[half], chip.n_ch)
    test = events[~half]
    units = sorting.assign(test, cents)
    lab = label_events(test, ext, chip)
    unsorted = np.zeros(len(test), np.int64)                      # one unit per channel
    return dict(purity=float(sorting.purity(test[:, 1], units, lab)),
                purity_unsorted=float(sorting.purity(test[:, 1], unsorted, lab)),
                n_centroids=int(sum(len(v) for v in cents.values())),
                sorted_frac=float((units != sorting.UNSORTED).mean()), centroids=cents)
