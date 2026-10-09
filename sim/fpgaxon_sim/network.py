"""Spiking model of the motor-cortex tissue around the electrode tips.

- Izhikevich neurons: regular-spiking pyramidal cells (excitatory) and
  fast-spiking interneurons (inhibitory).
- A fraction of pyramidal cells are intrinsically bursting (Izhikevich IB),
  as many L5 thick-tufted cells are; bursts matter for detection because
  spike amplitude drops within a burst (see extracellular.py).
- Activity leads movement by 50-150 ms (Moran & Schwartz 1999).
- Pyramidal cells are cosine-tuned to hand velocity (Georgopoulos-style
  preferred directions, loosely clustered per cortical column) and also
  respond to speed.
- A shared ~20 Hz beta drive is present at rest and suppressed during
  movement (beta desynchronisation), so spikes phase-lock to the LFP.
- Sparse random recurrent connectivity with exponential synapses.
- Background synaptic bombardment is modelled as Ornstein-Uhlenbeck noise.

Positions are in micrometres in the array frame: x/y along the cortical
surface (array centred at 0,0) and z = depth below the pia (positive down).
"""
import numpy as np

RS = dict(a=0.02, b=0.2, c=-65.0, d=8.0)   # regular spiking (pyramidal)
IB = dict(a=0.02, b=0.2, c=-55.0, d=4.0)   # intrinsically bursting (L5 thick-tufted pyramidal)
FS = dict(a=0.10, b=0.2, c=-65.0, d=2.0)   # fast spiking (interneuron)


def electrode_sites(cfg):
    xs = (np.arange(cfg.cols) - (cfg.cols - 1) / 2) * cfg.pitch_um
    ys = (np.arange(cfg.rows) - (cfg.rows - 1) / 2) * cfg.pitch_um
    sites = np.array([(x, y, cfg.tip_depth_um) for y in ys for x in xs])
    return sites  # channel index = row * cols + col


def place_neurons(cfg, sites, rng):
    pos, home = [], []
    for s_idx, s in enumerate(sites):
        k = 0
        while k < cfg.neurons_per_site:
            p = rng.uniform(-1, 1, 3) * cfg.neighborhood_um
            r = np.linalg.norm(p)
            if cfg.min_dist_um <= r <= cfg.neighborhood_um:
                pos.append(s + p)
                home.append(s_idx)
                k += 1
    pos = np.array(pos)
    n = len(pos)
    exc = rng.random(n) < cfg.frac_exc
    return pos, np.array(home), exc


def build_population(cfg, rng):
    sites = electrode_sites(cfg)
    pos, home, exc = place_neurons(cfg, sites, rng)
    n = len(pos)
    burst = exc & (rng.random(n) < cfg.frac_ib)       # a share of L5 pyramids fire in bursts
    pick = lambda k: np.where(burst, IB[k], np.where(exc, RS[k], FS[k]))
    a = pick("a") * rng.uniform(0.9, 1.1, n)
    b = pick("b")
    c = pick("c") + np.where(exc & ~burst, rng.uniform(0, 5, n), 0)
    d = pick("d") - np.where(exc & ~burst, rng.uniform(0, 2, n), 0)
    # preferred directions: partially clustered around each tip (M1 has a
    # weak columnar organisation of PDs), von Mises spread around a site mean
    site_pd = rng.uniform(0, 2 * np.pi, len(sites))
    pd = (site_pd[home] + rng.vonmises(0.0, 1.5, n)) % (2 * np.pi)
    tune = np.where(exc, rng.uniform(3.0, 8.0, n), rng.uniform(1.0, 3.0, n))
    speed_gain = rng.uniform(0.0, 2.0, n)
    i_base = np.where(exc, rng.uniform(-3.5, -0.5, n), rng.uniform(0.0, 2.0, n))
    beta_gain = rng.uniform(0.5, 1.5, n)
    # M1 activity leads the movement it encodes (Moran & Schwartz 1999: ~100 ms)
    lead_s = rng.uniform(cfg.lead_ms[0], cfg.lead_ms[1], n) * 1e-3

    # sparse recurrent connectivity (each neuron receives K inputs)
    K = 20
    pre = rng.integers(0, n, (n, K))
    w = np.where(exc[pre], 0.6, -1.2) * rng.uniform(0.5, 1.5, (n, K))
    W = np.zeros((n, n))
    np.add.at(W, (np.repeat(np.arange(n), K), pre.ravel()), w.ravel())
    return dict(sites=sites, pos=pos, home=home, exc=exc, burst=burst, a=a, b=b, c=c, d=d, pd=pd,
                site_pd=site_pd, tune=tune, speed_gain=speed_gain, i_base=i_base, beta_gain=beta_gain,
                lead_s=lead_s, W=W)


def beta_drive(t, moving, rng, f0=20.0):
    """Bursty ~20 Hz drive; amplitude 1 at rest, ~0.25 during movement."""
    dt = t[1] - t[0]
    # slowly wandering frequency gives naturally bursty narrowband activity
    f = f0 + 2.0 * np.convolve(rng.standard_normal(len(t)), np.ones(400) / 20.0, "same")
    phase = 2 * np.pi * np.cumsum(f) * dt
    env = 1.0 - 0.75 * moving.astype(float)
    k = int(0.15 / dt)                               # 150 ms smoothing of the envelope
    env = np.convolve(env, np.ones(k) / k, "same")
    burst = 0.6 + 0.4 * np.sin(2 * np.pi * 1.3 * t + rng.uniform(0, 6.3))
    return env * burst * np.sin(phase)


def simulate(pop, task, cfg, rng):
    """Integrate the network. Returns spike times [s] and neuron ids."""
    dt = cfg.dt_ms
    dt_s = dt * 1e-3
    vel = task["vel"]
    vmax = np.max(np.linalg.norm(vel, axis=1)) + 1e-9
    beta = beta_drive(task["t"], task["moving"], rng)
    n = len(pop["pos"])
    nt = len(task["t"])

    v = -65.0 + rng.uniform(-5, 5, n)
    u = pop["b"] * v
    syn = np.zeros(n)
    ou = np.zeros(n)
    tau_syn, tau_ou, sig_ou = 5.0, 5.0, 6.0
    cpd, spd = np.cos(pop["pd"]), np.sin(pop["pd"])
    speed = np.linalg.norm(vel, axis=1) / vmax
    lead = np.round(pop["lead_s"] / dt_s).astype(int)

    spk_t, spk_n = [], []
    ou_k = np.sqrt(2 * dt / tau_ou) * sig_ou
    for k in range(nt):
        ou += -ou * dt / tau_ou + ou_k * rng.standard_normal(n)
        j = np.minimum(k + lead, nt - 1)           # each cell encodes the velocity it will produce
        drive_dir = pop["tune"] * (vel[j, 0] * cpd + vel[j, 1] * spd) / vmax
        I = (pop["i_base"] + drive_dir + pop["speed_gain"] * speed[j]
             + 1.5 * pop["beta_gain"] * beta[k] + syn + ou)
        for _ in range(2):  # two half-steps for numerical stability
            v += 0.5 * dt * (0.04 * v * v + 5 * v + 140 - u + I)
        u += dt * pop["a"] * (pop["b"] * v - u)
        fired = v >= 30.0
        syn -= syn * dt / tau_syn
        if fired.any():
            idx = np.nonzero(fired)[0]
            v[idx] = pop["c"][idx]
            u[idx] += pop["d"][idx]
            syn += pop["W"][:, idx].sum(1)
            spk_t.append(np.full(len(idx), k))
            spk_n.append(idx)
    if spk_t:
        st = np.concatenate(spk_t).astype(float)
        sn = np.concatenate(spk_n)
    else:
        st, sn = np.zeros(0), np.zeros(0, int)
    # sub-step jitter so spikes are not locked to the 0.5 ms grid
    st = (st + rng.random(len(st))) * dt_s
    order = np.argsort(st)
    return st[order], sn[order], beta
