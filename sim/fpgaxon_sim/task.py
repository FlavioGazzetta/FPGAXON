"""Behavioural task: center-out reaching with minimum-jerk hand trajectories.

This is the "intent" the motor cortex encodes and that a decoder should
recover from what the chip records.
"""
import numpy as np

TRIAL_PHASES = (("hold", 0.5), ("out", 0.5), ("target", 0.3), ("back", 0.5), ("rest", 0.2))


def _min_jerk_vel(n, dist, T):
    s = np.linspace(0.0, 1.0, n, endpoint=False)
    return 30.0 * dist / T * s**2 * (1 - s) ** 2


def center_out(duration_s, dt_s, rng, reach_m=0.10, n_dirs=8):
    """Returns dict with t, vel (n,2) [m/s], pos (n,2) [m], moving (n,) bool,
    and a list of trials (start time, direction angle)."""
    n = int(round(duration_s / dt_s))
    vel = np.zeros((n, 2))
    moving = np.zeros(n, bool)
    trials = []
    i = 0
    while i < n:
        ang = 2 * np.pi * rng.integers(n_dirs) / n_dirs
        u = np.array([np.cos(ang), np.sin(ang)])
        trials.append((i * dt_s, float(ang)))
        for name, dur in TRIAL_PHASES:
            m = int(round(dur / dt_s))
            j = min(i + m, n)
            if name in ("out", "back"):
                v = _min_jerk_vel(m, reach_m, dur)[: j - i]
                sign = 1.0 if name == "out" else -1.0
                vel[i:j] = sign * v[:, None] * u[None, :]
                moving[i:j] = True
            i = j
            if i >= n:
                break
    pos = np.cumsum(vel, axis=0) * dt_s
    t = np.arange(n) * dt_s
    return {"t": t, "vel": vel, "pos": pos, "moving": moving, "trials": trials}
