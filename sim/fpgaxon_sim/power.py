"""Implant power, heat and battery budget.

Sources (see docs/literature.md):
  * RHD2000 supply current: 200 uA amplifier array + 7.6 uA/kHz per amplifier
    (upper cutoff) + 510 uA ADC + 2.14 uA per kS/s total sample rate (Intan datasheet).
  * Tissue heating through a Utah array: 0.029 degC per mW (Kim et al. 2007),
    so about 34 mW gives the usual 1 degC limit.
  * BLE throughput: 1.33 Mbit/s ideal on 2M PHY with a 247 B MTU (Nordic).

Estimates, NOT from the literature notes (marked est. in the output):
  * iCE40 UP5K dynamic power at 12 MHz for this design: 2 mW (the datasheet gives
    only the 75 uA standby current and points to Lattice's power calculator).
  * BLE SoC: 5.3 mA radio current at 3 V while transmitting (nRF52-class, DC/DC),
    plus 1.5 mA for its CPU at the duty cycle needed; link efficiency 50 %.
  * PMIC/regulator efficiency 85 %.
  * Battery: Li-ion coin cell of the modelled size (17.2 mm x 1.4 mm), 150 Wh/L.
"""
import math

K_DEG_PER_MW = 0.029
LIMIT_DEG = 1.0


def afe_ma(n_ch, f_hi_khz, total_ksps):
    """RHD2000 supply current in mA."""
    return (200 + 7.6 * f_hi_khz * n_ch + 510 + 2.14 * total_ksps) / 1000.0


def budget(n_ch=16, fs=20_000, f_hi_khz=7.5, uplink_bps=208_000, v_afe=3.3,
           fpga_mw=2.0, ble_tx_ma=5.3, ble_cpu_ma=1.5, ble_v=3.0, link_bps=1.33e6, link_eff=0.5,
           pmic_eff=0.85, cell_d_mm=17.2, cell_h_mm=1.4, wh_per_l=150.0):
    rows = []
    afe = afe_ma(n_ch, f_hi_khz, n_ch * fs / 1000.0) * v_afe
    rows.append(("AFE (RHD2000, datasheet formula)", afe, False))
    rows.append(("FPGA iCE40 UP5K core + IO (est.)", fpga_mw, True))
    duty = min(1.0, uplink_bps / (link_bps * link_eff))
    ble = (ble_tx_ma * duty + ble_cpu_ma) * ble_v
    rows.append((f"BLE SoC, radio {duty * 100:.0f}% duty (est.)", ble, True))
    load = sum(r[1] for r in rows)
    loss = load / pmic_eff - load
    rows.append(("Regulator losses (est.)", loss, True))
    total = load + loss
    dT = total * K_DEG_PER_MW
    vol_l = math.pi * (cell_d_mm / 2) ** 2 * cell_h_mm * 1e-6
    cap_mwh = vol_l * wh_per_l * 1000.0
    return dict(rows=rows, total_mw=total, delta_t=dT, margin_mw=LIMIT_DEG / K_DEG_PER_MW - total,
                battery_mwh=cap_mwh, runtime_h=cap_mwh / total)


def report(b):
    lines = [f"  {name:42s} {mw:6.2f} mW" for name, mw, _ in b["rows"]]
    lines.append(f"  {'total':42s} {b['total_mw']:6.2f} mW -> tissue +{b['delta_t']:.2f} degC "
                 f"(1 degC at {LIMIT_DEG / K_DEG_PER_MW:.0f} mW)")
    lines.append(f"  battery ~{b['battery_mwh']:.0f} mWh (est.) -> {b['runtime_h']:.1f} h per charge")
    return "\n".join(lines)
