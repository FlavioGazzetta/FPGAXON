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
    k_noise: int = 10       # noise estimator time constant: 2^k_noise samples (~51 ms)
    thr_mult: int = 90      # threshold = thr_mult/16 * mean|x|; 90/16 = 5.625 ~= 4.5 sigma
    win: int = 20           # peak-search / dead-time window [samples] (1 ms)
    warmup: int = 4096      # frames before detection is armed (~205 ms)
    lfp_dec: int = 20       # LFP decimation: 20 kHz -> 1 kHz
    fifo_depth: int = 64    # spike-event FIFO depth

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

    # --- Extracellular field: amp(r) = amp0 / (1 + (r/r0)^2) ---
    amp0_uv: float = 350.0
    r0_um: float = 35.0

    # --- Noise / LFP (microvolts, input referred) ---
    hash_uv: float = 6.0             # distant-neuron "hash", 300-5000 Hz
    thermal_uv: float = 3.0          # electrode + amplifier white noise
    beta_uv: float = 40.0            # 15-25 Hz beta, suppressed during movement
    pink_uv: float = 30.0            # 1/f background
    mrp_uv: float = 60.0             # movement-related potential
    gamma_uv: float = 4.0            # 70-150 Hz, scales with local firing
    mains_hz: float = 50.0
    mains_uv: float = 3.0
    offset_uv: float = 50.0          # residual electrode DC offset (+/-)

    # --- Analog front end / ADC ---
    lsb_uv: float = 0.195            # 16-bit ADC, input referred
    adc_bits: int = 16


def to_dict(*cfgs):
    out = {}
    for c in cfgs:
        out[type(c).__name__] = asdict(c)
    return out
