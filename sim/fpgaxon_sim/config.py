"""Central configuration for the FPGAXON simulation.

`ChipConfig` mirrors the Verilog parameters in rtl/dsp/spike_dsp.sv and
rtl/top/fpgaxon_core.sv. If you change one, change the other (check_rtl.py will
catch a mismatch because the bit-exact comparison fails).
"""
from dataclasses import dataclass, asdict


@dataclass
class ChipConfig:
    n_ch: int = 16          # recording channels
    fs: int = 20_000        # sample rate per channel [Hz]
    k_hp: int = 4           # spike-band high-pass: 2x first-order, a = 1 - 2^-k_hp (~200 Hz each)
    k_lp: int = 6           # LFP low-pass: a = 1 - 2^-k_lp (~50 Hz)
    k_noise: int = 8        # median tracker step = estimate * 2^-k_noise (~13 ms time constant)
    thr_mult: int = 107     # threshold = thr_mult/16 * median|hp| = 6.69 x median = 4.5 sigma
    sbp_dec: int = 200      # spike-band power bin [frames] (10 ms -> 100 Hz)
    sbp_sh: int = 3         # SBP output = sum|hp| over the bin >> sbp_sh
    win: int = 20           # peak-search / dead-time window [samples] (1 ms)
    warmup: int = 4096      # frames before detection is armed (~205 ms)
    lfp_dec: int = 40       # LFP decimation: 20 kHz -> 500 Hz (LFP band is < 200 Hz)
    fifo_depth: int = 64    # spike-event FIFO depth
    car: bool = True        # common-average reference before filtering

    @property
    def lfp_fs(self) -> float:
        return self.fs / self.lfp_dec


@dataclass
class SimConfig:
    duration_s: float = 60.0
    seed: int = 1
    dt_ms: float = 0.5               # network integration step

    # --- Electrode array (4x4 penetrating, motor cortex layer 5) ---
    rows: int = 4
    cols: int = 4
    pitch_um: float = 400.0
    tip_depth_um: float = 1500.0     # below pial surface -> layer 5 of M1
    shank_len_um: float = 1500.0

    # --- Neural population ---
    neurons_per_site: int = 40       # neurons simulated in each tip's neighbourhood
    neighborhood_um: float = 180.0   # radius of that neighbourhood
    min_dist_um: float = 15.0        # no cell bodies inside the shank
    frac_exc: float = 0.8            # pyramidal (RS) vs fast-spiking interneurons
    frac_ib: float = 0.35            # share of pyramidal cells that are intrinsically bursting (L5)
    lead_ms: tuple = (100.0, 150.0)  # activity leads the velocity it encodes (Wu 2006: optimum 140-150 ms)

    # --- Extracellular field: amp(r) = A0 / (1 + (r/r0)^2)^(falloff/2) ---
    # A0 is drawn per cell (lognormal); the median gives ~60 uV at 50 um (Buzsaki 2004)
    amp0_uv: float = 182.0
    amp0_sigma: float = 0.5          # lognormal spread of A0 across cells
    r0_um: float = 35.0
    falloff: float = 2.0
    widen: float = 0.6               # waveform width grows by this factor ...
    widen_um: float = 150.0          # ... at this distance from the soma
    min_amp_uv: float = 1.0          # ignore simulated cells below this on a channel

    # --- Distant cells ("hash"): shot noise of shells beyond the neighbourhood ---
    far_r_max_um: float = 1000.0
    far_shells: int = 10
    far_density_mm3: float = 50000.0
    far_rate_hz: float = 2.0          # mean rate of distant cells; with thermal + common noise ~12 uV total (Lempka 2011)
    far_speed_mod: float = 0.6       # rate modulation with hand speed
    far_dir_mod: float = 0.3         # ... with velocity along the site's preferred direction
    far_beta_mod: float = 0.2        # ... with the beta rhythm
    far_pd_clust_um: float = 400.0   # PD clustering length scale

    # --- Chronic implant (Chestek 2011: -2.4 %/month amplitude; electrode loss) ---
    implant_months: float = 0.0
    amp_decline_per_month: float = 0.024
    dead_channels: tuple = ()        # electrodes that record only amplifier noise

    # --- Spike amplitude dynamics ---
    burst_depl: float = 0.2          # amplitude loss per spike within a burst
    burst_tau_ms: float = 20.0       # recovery time constant
    resp_um: float = 5.0             # micromotion: respiration
    resp_hz: float = 0.25
    heart_um: float = 2.0            # heartbeat pulsation
    heart_hz: float = 1.2
    drift_um_per_min: float = 5.0    # slow drift (random walk, rms after 1 min)

    # --- Noise, LFP, artifacts (microvolts, input referred) ---
    electrode_kohm: tuple = (100.0, 500.0)   # |Z| at 1 kHz, uniform across channels
    re_frac: float = 1.0             # Johnson noise of |Z|: 300 kOhm -> 6.2 uV (Lempka 2011 measured ~6 uV)
    amp_noise_uv: float = 2.4        # amplifier input-referred noise
    common_uv: float = 5.0           # noise shared by all channels (reference electrode, EMG pickup)
    beta_uv: float = 40.0            # 15-25 Hz beta, suppressed during movement
    pink_uv: float = 30.0            # 1/f background
    mrp_uv: float = 60.0             # movement-related potential
    gamma_uv: float = 4.0            # 70-150 Hz, scales with local firing
    mains_hz: float = 50.0
    mains_uv: float = 3.0
    offset_uv: float = 20000.0       # electrode DC offset (+/-), blocked by the AFE high-pass
    artifact_rate_hz: float = 0.1    # common-mode motion artifacts
    artifact_uv: float = 2000.0
    artifact_mismatch: float = 0.1   # per-channel gain spread of the artifact

    # --- Analog front end / ADC ---
    lsb_uv: float = 0.195            # 16-bit ADC, input referred
    adc_bits: int = 16
    afe_fl_hz: float = 1.0           # amplifier high-pass (AC coupling)
    afe_fh_hz: float = 7500.0        # amplifier low-pass / anti-alias


def to_dict(*cfgs):
    out = {}
    for c in cfgs:
        out[type(c).__name__] = asdict(c)
    return out
