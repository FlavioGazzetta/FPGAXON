"""Electrode impedance test with the RHD2000's on-chip current generator.

Datasheet (Intan RHD2000 series, "On-Chip AC Current Waveform Generator" and
"Electrode Impedance Test"):
  * an 8-bit DAC, 0 .. 255/256 x 1.225 V (4.785 mV per step), followed by a
    two-pole 10 kHz low-pass, drives the selected electrode through a series
    capacitor Cs = 0.1, 1 or 10 pF (register 5 Zcheck scale 00 / 01 / 11);
    i(t) = Cs dv/dt, so a 1 kHz full-scale sine gives 0.38 / 3.8 / 38 nA;
  * the SPI master must rewrite the DAC (register 6) at regular intervals;
  * register 5: D6 DAC power, D4:3 scale, D1 sel pol (RHD2216: 0 = in+, 1 = in-),
    D0 Zcheck en; register 7: amplifier select;
  * the amplifiers saturate beyond +-5.0 mV; amplifier + ESD + pad capacitance
    of about 12 pF (13 MOhm at 1 kHz) is in parallel with every electrode.

Chip side (bit-exact with rtl/afe/afe_spi_master.sv and rtl/dsp/zmeas.sv): the
DAC is rewritten once per 20 kS/s frame from a 20-entry sine table (1 kHz),
the selected channel is converted right after, and each sample x[n] with
table phase k[n] is demodulated by a lock-in over MEAS samples after SETTLE:
    I = sum x cos_k,  Q = sum x sin_k   (36-bit, reported >> 4 as int32)
Host side: V = 32 (Q + jI) / (127 MEAS) codes, Z = V / I_test, with one complex
calibration factor per Cs (measured once on a known RC test load).
"""
import numpy as np

N_PH = 20                       # samples per test period: 20 kS/s / 1 kHz
F_TEST = 1000.0
SETTLE = 200                    # samples discarded per channel (10 periods)
MEAS = 800                      # samples demodulated per channel (40 periods)
ACC_SHIFT = 4
DAC_LSB = 1.225 / 256           # V per DAC step
CS = {0: 0.1e-12, 1: 1.0e-12, 3: 10e-12}   # Zcheck scale code -> series capacitor
C_PAR = 12e-12                  # amplifier + ESD + pad capacitance at each input
SAT_UV = 5000.0                 # amplifier input range
LSB_UV = 0.195

_th = 2 * np.pi * np.arange(N_PH) / N_PH
DAC_LUT = np.round(128 + 127 * np.sin(_th)).astype(int)
COS_LUT = np.round(127 * np.cos(_th)).astype(int)
SIN_LUT = np.round(127 * np.sin(_th)).astype(int)


def reg5(scale, pol=0, on=True):
    """Register 5 value: DAC power, Zcheck scale, sel pol, Zcheck en."""
    return ((0x40 | (scale << 3) | (pol << 1) | 1) if on else 0x00)


def lockin(x, k):
    """Chip lock-in over one channel's samples x (int) with table phases k.
    Uses x[SETTLE:SETTLE+MEAS]; returns (I, Q) as the chip reports them."""
    x = np.asarray(x, np.int64)[SETTLE:SETTLE + MEAS]
    k = np.asarray(k)[SETTLE:SETTLE + MEAS]
    i = int((x * COS_LUT[k]).sum()) >> ACC_SHIFT
    q = int((x * SIN_LUT[k]).sum()) >> ACC_SHIFT
    return i, q


def volts(i, q):
    """Electrode voltage phasor (V) relative to the DAC sine, from the chip's I, Q."""
    return 2 * (1 << ACC_SHIFT) * (q + 1j * i) / (127 * MEAS) * LSB_UV * 1e-6


def test_current(scale):
    """Nominal test current phasor (A): i = Cs dv/dt of a 127-step DAC sine."""
    return 1j * 2 * np.pi * F_TEST * CS[scale] * 127 * DAC_LSB


def to_ohms(i, q, scale, cal=1.0):
    """Complex impedance at 1 kHz from the chip's I, Q (cal from calibrate())."""
    return volts(i, q) / test_current(scale) * cal


# ---------------------------------------------------------------------------
# physical model of the measurement (for the accuracy study and the calibration)
# ---------------------------------------------------------------------------
def electrode_z(z1k, alpha=0.8, rs=5e3):
    """Platinum microelectrode: spreading resistance rs in series with a constant
    phase element Zc (f / 1 kHz)^-alpha e^(-j pi alpha / 2), Zc chosen so that
    |Z(1 kHz)| = z1k. Returns Z(f) as a function."""
    c = np.cos(np.pi * alpha / 2)
    zc = -rs * c + np.sqrt(max((rs * c) ** 2 - rs ** 2 + z1k ** 2, 0.0))
    return lambda f: rs + zc * (np.asarray(f, float) / F_TEST) ** (-alpha) * np.exp(-0.5j * np.pi * alpha)


def waveform(z_fn, scale, clk_hz=12e6, delay_clks=37, f_hi=7500.0, f_lo=1.0, oversample=600):
    """Electrode voltage (uV) at the conversion instants, one per frame phase k = 0..19.
    The DAC steps at the end of the WRITE(6) word, the conversion samples one SPI
    word (delay_clks) later. Exact periodic steady state, computed by FFT over one
    1 ms period on a fine grid: staircase -> 2-pole 10 kHz filter -> Cs d/dt ->
    electrode || 12 pF -> amplifier band-pass (1st-order high-pass, 3rd-order
    Butterworth low-pass as in the datasheet)."""
    n = N_PH * oversample
    dt = 1.0 / (F_TEST * n)
    v = np.repeat(DAC_LUT * DAC_LSB, oversample)          # DAC steps at k * 50 us
    f = np.fft.rfftfreq(n, dt)
    s = 2j * np.pi * f
    wd = 2 * np.pi * 10e3
    h_dac = wd ** 2 / (s ** 2 + np.sqrt(2) * wd * s + wd ** 2)
    i_f = np.fft.rfft(v) * h_dac * s * CS[scale]
    ze = z_fn(np.maximum(f, 1e-3))
    zp = 1 / (s * C_PAR + 1e-30)
    zt = ze * zp / (ze + zp)
    zt[0] = 0
    wl, wh = 2 * np.pi * f_lo, 2 * np.pi * f_hi
    h_amp = (s / (s + wl)) * wh ** 3 / ((s + wh) * (s ** 2 + wh * s + wh ** 2))   # 3rd-order Butterworth (datasheet)
    ve = np.fft.irfft(i_f * zt * h_amp, n) * 1e6
    idx = (np.arange(N_PH) * oversample + int(round(delay_clks / clk_hz / dt))) % n
    return ve[idx]


def measure(z_fn, scale, noise_codes=None, rng=None, cal=1.0, **kw):
    """Simulated chip measurement of one electrode: periodic response + recorded
    background (noise_codes: neural data of that channel, ADC codes), amplifier
    saturation, ADC; returns (Z complex, I, Q, saturated)."""
    per = waveform(z_fn, scale, **kw)
    nt = SETTLE + MEAS
    k = np.arange(nt) % N_PH
    x = per[k]
    if noise_codes is not None:
        rng = rng or np.random.default_rng(0)
        o = int(rng.integers(0, max(1, len(noise_codes) - nt)))
        x = x + noise_codes[o:o + nt] * LSB_UV
    sat = bool(np.any(np.abs(x) >= SAT_UV))
    x = np.clip(x, -SAT_UV, SAT_UV)
    codes = np.clip(np.round(x / LSB_UV), -32768, 32767).astype(np.int64)
    i, q = lockin(codes, k)
    return to_ohms(i, q, scale, cal), i, q, sat


def calibrate(scale, z_ohm=None, r_ohm=10e3, **kw):
    """Complex correction for the staircase, the DAC filter, the amplifier and the
    sampling delay, from one bench measurement of a known test load: a resistor in
    series with a capacitor (|Z| = z_ohm at 1 kHz, mid-range for this Cs). An RC
    load behaves like a real (capacitive) electrode at the staircase harmonics;
    calibrating with a plain resistor instead leaves a -3 % bias on CPE electrodes."""
    z_ohm = z_ohm or {0: 3e6, 1: 300e3, 3: 30e3}[scale]
    c = 1 / (2 * np.pi * F_TEST * np.sqrt(z_ohm ** 2 - r_ohm ** 2))
    load = lambda f: r_ohm + 1 / (2j * np.pi * np.asarray(f, float) * c)  # noqa: E731
    z, _, _, _ = measure(load, scale, **kw)
    zt = load(F_TEST)
    zt = zt / (1 + 2j * np.pi * F_TEST * zt * C_PAR)    # the load is seen with the 12 pF across it
    return zt / z
