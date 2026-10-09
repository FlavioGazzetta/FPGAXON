# Model the analog front end and export digitized samples for RTL simulation.
"""Analog front end + ADC model: input-referred microvolts -> signed ADC codes.

The real AFE (amplifier, anti-alias filter, mux, ADC) would be a separate
mixed-signal die on a future SoC; on the FPGA prototype it is an external
SPI AFE chip read by rtl/afe/afe_spi_master.sv.
"""
import numpy as np
from scipy import signal


def frontend(total_uv, cfg, fs):
    """Amplifier passband: 1st-order high-pass at afe_fl_hz (blocks the electrode
    DC offset) and 2nd-order low-pass at afe_fh_hz (anti-alias). Filters start
    in steady state, as if the implant had been running."""
    out = np.empty_like(total_uv)
    hp = signal.butter(1, cfg.afe_fl_hz, "highpass", fs=fs, output="sos")
    lp = signal.butter(2, cfg.afe_fh_hz, "lowpass", fs=fs, output="sos")
    for ch in range(total_uv.shape[0]):
        x = total_uv[ch] - total_uv[ch, 0]
        y, _ = signal.sosfilt(hp, x, zi=np.zeros((1, 2)))
        y, _ = signal.sosfilt(lp, y, zi=signal.sosfilt_zi(lp) * y[0])
        out[ch] = y
    return out


def digitize(total_uv, cfg):
    lo = -(1 << (cfg.adc_bits - 1))
    hi = (1 << (cfg.adc_bits - 1)) - 1
    codes = np.clip(np.round(total_uv / cfg.lsb_uv), lo, hi).astype(np.int16)
    clipped = float(np.mean((codes == lo) | (codes == hi)))
    return codes, clipped


def write_hex(codes, path):
    """codes: (n_ch, n) int16 -> one 4-digit hex word per line, frame-major
    (ch0..chN-1 of frame 0, then frame 1, ...). Read by tb/tb_core.sv."""
    u = codes.T.astype(np.int16).view(np.uint16).ravel()
    with open(path, "w") as f:
        f.write("\n".join(f"{v:04x}" for v in u))
        f.write("\n")
